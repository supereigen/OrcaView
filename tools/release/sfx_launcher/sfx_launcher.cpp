// ORCA View Native Win32 Self-Extracting Launcher (OVSFX001)
//
// First launch: verifies SHA-256 of embedded chunked LZMS/XPRESS_HUFF payload,
// atomically extracts `_internal\` right beside the executable (or falls back to
// `%LOCALAPPDATA%\ORCA-View\runtime\<hash>\_internal\` if the exe folder is
// read-only), and launches `_internal\ORCA-View.exe` with forwarded arguments.
//
// Subsequent launches: validates `_internal\.ov_sfx_manifest` against embedded
// SHA-256 and launches `_internal\ORCA-View.exe` immediately (~15 ms overhead).

#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX

#include <windows.h>
#include <bcrypt.h>
#include <commctrl.h>
#include <compressapi.h>
#include <shlobj.h>

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#pragma comment(lib, "user32.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "shell32.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "cabinet.lib")
#pragma comment(lib, "bcrypt.lib")

namespace {

constexpr char kTrailerMagic[8] = {'O', 'V', 'S', 'F', 'X', '0', '0', '1'};
constexpr char kArchiveMagic[8] = {'O', 'V', 'A', 'R', '0', '0', '0', '1'};
constexpr uint32_t kMaxChunkRaw = 64u * 1024u * 1024u;
constexpr uint32_t kMaxChunkComp = 128u * 1024u * 1024u;
constexpr uint32_t kMaxFiles = 100000u;
constexpr uint16_t kMaxPathUtf8 = 1024u;
constexpr wchar_t kManifestFile[] = L".ov_sfx_manifest";
constexpr wchar_t kEntryExe[] = L"ORCA-View.exe";

constexpr UINT WM_SFX_PROGRESS = WM_APP + 101;
constexpr UINT WM_SFX_DONE = WM_APP + 102;

#pragma pack(push, 1)
struct SfxTrailer {
    char magic[8];
    uint64_t payload_offset;
    uint64_t payload_size;
    uint64_t unpacked_bytes;
    uint8_t payload_sha256[32];
};

struct ArchiveHeader {
    char magic[8];
    uint32_t chunk_count;
    uint32_t alg_id;
};
#pragma pack(pop)

static_assert(sizeof(SfxTrailer) == 64, "SfxTrailer must be 64 bytes");
static_assert(sizeof(ArchiveHeader) == 16, "ArchiveHeader must be 16 bytes");

std::wstring to_hex_lower(const uint8_t* data, size_t len) {
    static constexpr wchar_t kHex[] = L"0123456789abcdef";
    std::wstring out;
    out.reserve(len * 2);
    for (size_t i = 0; i < len; ++i) {
        out.push_back(kHex[(data[i] >> 4) & 0xF]);
        out.push_back(kHex[data[i] & 0xF]);
    }
    return out;
}

std::wstring get_self_exe_path() {
    std::vector<wchar_t> buf(512);
    for (;;) {
        DWORD n = GetModuleFileNameW(nullptr, buf.data(), static_cast<DWORD>(buf.size()));
        if (n == 0) return L"";
        if (n < buf.size() - 1) return std::wstring(buf.data(), n);
        if (buf.size() >= 32768) return L"";
        buf.resize(buf.size() * 2);
    }
}

std::wstring dir_name(const std::wstring& path) {
    size_t pos = path.find_last_of(L"\\/");
    if (pos == std::wstring::npos) return L".";
    if (pos == 2 && path[1] == L':') return path.substr(0, 3);
    return path.substr(0, pos);
}

std::wstring join_path(const std::wstring& a, const std::wstring& b) {
    if (a.empty()) return b;
    if (b.empty()) return a;
    if (a.back() == L'\\' || a.back() == L'/') return a + b;
    return a + L"\\" + b;
}

bool file_exists(const std::wstring& p) {
    DWORD attr = GetFileAttributesW(p.c_str());
    return attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY);
}

bool dir_exists(const std::wstring& p) {
    DWORD attr = GetFileAttributesW(p.c_str());
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY);
}

bool is_reparse_point(const std::wstring& p) {
    DWORD attr = GetFileAttributesW(p.c_str());
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_REPARSE_POINT) != 0;
}

bool is_abs_path(const std::wstring& p) {
    if (p.size() >= 3 && ((p[0] >= L'A' && p[0] <= L'Z') || (p[0] >= L'a' && p[0] <= L'z')) &&
        p[1] == L':' && (p[2] == L'\\' || p[2] == L'/')) {
        return true;
    }
    return p.size() >= 3 && p[0] == L'\\' && p[1] == L'\\';
}

bool ensure_dirs(const std::wstring& dir) {
    if (dir.empty()) return false;
    if (dir_exists(dir)) return !is_reparse_point(dir);
    size_t start = 0;
    if (dir.size() >= 3 && dir[1] == L':' && (dir[2] == L'\\' || dir[2] == L'/')) {
        start = 3;
    } else if (dir.size() >= 2 && dir[0] == L'\\' && dir[1] == L'\\') {
        // UNC \\server\share\...
        size_t s1 = dir.find(L'\\', 2);
        if (s1 == std::wstring::npos) return false;
        size_t s2 = dir.find(L'\\', s1 + 1);
        if (s2 == std::wstring::npos) return false;
        start = s2 + 1;
    }
    for (size_t i = start; i <= dir.size(); ++i) {
        if (i == dir.size() || dir[i] == L'\\' || dir[i] == L'/') {
            if (i > start) {
                std::wstring sub = dir.substr(0, i);
                if (is_reparse_point(sub)) return false;
                if (!CreateDirectoryW(sub.c_str(), nullptr)) {
                    DWORD err = GetLastError();
                    if (err != ERROR_ALREADY_EXISTS) return false;
                    if (is_reparse_point(sub)) return false;
                }
            }
        }
    }
    return dir_exists(dir) && !is_reparse_point(dir);
}

bool remove_tree(const std::wstring& path) {
    DWORD attr = GetFileAttributesW(path.c_str());
    if (attr == INVALID_FILE_ATTRIBUTES) return true;
    // Never recurse through junctions or symbolic links: unlink reparse points as leaves only.
    if (attr & FILE_ATTRIBUTE_REPARSE_POINT) {
        if (attr & FILE_ATTRIBUTE_DIRECTORY) {
            return RemoveDirectoryW(path.c_str()) != 0;
        }
        return DeleteFileW(path.c_str()) != 0;
    }
    if (!(attr & FILE_ATTRIBUTE_DIRECTORY)) {
        SetFileAttributesW(path.c_str(), FILE_ATTRIBUTE_NORMAL);
        return DeleteFileW(path.c_str()) != 0;
    }
    WIN32_FIND_DATAW fd{};
    HANDLE hFind = FindFirstFileW(join_path(path, L"*").c_str(), &fd);
    bool ok = true;
    if (hFind != INVALID_HANDLE_VALUE) {
        do {
            if (wcscmp(fd.cFileName, L".") == 0 || wcscmp(fd.cFileName, L"..") == 0) continue;
            std::wstring child = join_path(path, fd.cFileName);
            if (fd.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) {
                bool rm_ok = (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)
                                 ? (RemoveDirectoryW(child.c_str()) != 0)
                                 : (DeleteFileW(child.c_str()) != 0);
                if (!rm_ok) ok = false;
            } else if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
                if (!remove_tree(child)) ok = false;
            } else {
                SetFileAttributesW(child.c_str(), FILE_ATTRIBUTE_NORMAL);
                if (!DeleteFileW(child.c_str())) ok = false;
            }
        } while (FindNextFileW(hFind, &fd));
        FindClose(hFind);
    }
    SetFileAttributesW(path.c_str(), FILE_ATTRIBUTE_NORMAL);
    if (!RemoveDirectoryW(path.c_str())) ok = false;
    return ok;
}

bool read_all_file(const std::wstring& path, std::string& out, size_t max_bytes = 65536) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER sz{};
    bool ok = false;
    if (GetFileSizeEx(h, &sz) && sz.QuadPart >= 0 && static_cast<uint64_t>(sz.QuadPart) <= max_bytes) {
        out.resize(static_cast<size_t>(sz.QuadPart));
        DWORD got = 0;
        if (sz.QuadPart == 0 || (ReadFile(h, out.data(), static_cast<DWORD>(sz.QuadPart), &got, nullptr) &&
                                 got == static_cast<DWORD>(sz.QuadPart))) {
            ok = true;
        }
    }
    CloseHandle(h);
    return ok;
}

bool write_all_file(const std::wstring& path, const void* data, size_t len) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    const uint8_t* ptr = static_cast<const uint8_t*>(data);
    size_t rem = len;
    while (rem > 0) {
        DWORD chunk = static_cast<DWORD>(std::min<size_t>(rem, 16u * 1024u * 1024u));
        DWORD written = 0;
        if (!WriteFile(h, ptr, chunk, &written, nullptr) || written != chunk) {
            CloseHandle(h);
            return false;
        }
        ptr += written;
        rem -= written;
    }
    CloseHandle(h);
    return true;
}

std::wstring extract_args_after_exe(const wchar_t* cmdline) {
    if (!cmdline) return L"";
    const wchar_t* p = cmdline;
    while (*p == L' ' || *p == L'\t') ++p;
    if (*p == L'"') {
        ++p;
        while (*p && *p != L'"') ++p;
        if (*p == L'"') ++p;
    } else {
        while (*p && *p != L' ' && *p != L'\t') ++p;
    }
    while (*p == L' ' || *p == L'\t') ++p;
    return std::wstring(p);
}

bool args_contain_flag(const std::wstring& args, const wchar_t* flag) {
    size_t flen = wcslen(flag);
    size_t pos = 0;
    while ((pos = args.find(flag, pos)) != std::wstring::npos) {
        bool left_ok = (pos == 0 || args[pos - 1] == L' ' || args[pos - 1] == L'\t');
        size_t end = pos + flen;
        bool right_ok = (end == args.size() || args[end] == L' ' || args[end] == L'\t' || args[end] == L'=');
        if (left_ok && right_ok) return true;
        pos += flen;
    }
    return false;
}

bool is_reserved_dos_name(const std::wstring& seg) {
    std::wstring base = seg;
    size_t dot = base.find(L'.');
    if (dot != std::wstring::npos) base = base.substr(0, dot);
    std::wstring upper;
    upper.reserve(base.size());
    for (wchar_t ch : base) {
        upper.push_back((ch >= L'a' && ch <= L'z') ? static_cast<wchar_t>(ch - L'a' + L'A') : ch);
    }
    if (upper == L"CON" || upper == L"PRN" || upper == L"AUX" || upper == L"NUL") return true;
    if (upper.size() == 4 &&
        (upper.rfind(L"COM", 0) == 0 || upper.rfind(L"LPT", 0) == 0)) {
        wchar_t d = upper[3];
        if ((d >= L'1' && d <= L'9') || d == L'\u00B9' || d == L'\u00B2' || d == L'\u00B3') {
            return true;
        }
    }
    return false;
}

bool sanitize_rel_path(const std::string& utf8, std::wstring& out_rel) {
    if (utf8.empty() || utf8.size() > kMaxPathUtf8) return false;
    for (unsigned char c : utf8) {
        if (c == 0 || c < 0x20 || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|') {
            return false;
        }
    }
    int wlen = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8.data(),
                                   static_cast<int>(utf8.size()), nullptr, 0);
    if (wlen <= 0) return false;
    std::wstring wide(static_cast<size_t>(wlen), L'\0');
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8.data(),
                            static_cast<int>(utf8.size()), wide.data(), wlen) != wlen) {
        return false;
    }
    if (wide.front() == L'/' || wide.front() == L'\\' || wide.back() == L'/' || wide.back() == L'\\') {
        return false;
    }

    std::wstring clean;
    clean.reserve(wide.size());
    size_t start = 0;
    while (start < wide.size()) {
        size_t sep = wide.find_first_of(L"/\\", start);
        size_t end = (sep == std::wstring::npos) ? wide.size() : sep;
        if (end == start) return false;  // empty segment ("a//b")
        std::wstring seg = wide.substr(start, end - start);
        if (seg == L"." || seg == L"..") return false;
        if (seg.back() == L'.' || seg.back() == L' ') return false;
        if (is_reserved_dos_name(seg)) return false;
        if (!clean.empty()) clean.push_back(L'\\');
        clean += seg;
        if (sep == std::wstring::npos) break;
        start = sep + 1;
    }
    if (clean.empty()) return false;
    out_rel = std::move(clean);
    return true;
}

class Sha256Hasher {
public:
    Sha256Hasher() = default;
    ~Sha256Hasher() { cleanup(); }

    bool init() {
        if (BCryptOpenAlgorithmProvider(&alg_, BCRYPT_SHA256_ALGORITHM, nullptr, 0) != 0) return false;
        DWORD obj_len = 0, cb = 0;
        if (BCryptGetProperty(alg_, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&obj_len),
                              sizeof(obj_len), &cb, 0) != 0) {
            return false;
        }
        obj_.resize(obj_len);
        if (BCryptCreateHash(alg_, &hash_, obj_.data(), obj_len, nullptr, 0, 0) != 0) return false;
        return true;
    }

    bool update(const void* data, size_t len) {
        const uint8_t* p = static_cast<const uint8_t*>(data);
        while (len > 0) {
            ULONG step = static_cast<ULONG>(std::min<size_t>(len, 16u * 1024u * 1024u));
            if (BCryptHashData(hash_, const_cast<PUCHAR>(p), step, 0) != 0) return false;
            p += step;
            len -= step;
        }
        return true;
    }

    bool finish(uint8_t out[32]) {
        return BCryptFinishHash(hash_, out, 32, 0) == 0;
    }

private:
    void cleanup() {
        if (hash_) { BCryptDestroyHash(hash_); hash_ = nullptr; }
        if (alg_) { BCryptCloseAlgorithmProvider(alg_, 0); alg_ = nullptr; }
    }

    BCRYPT_ALG_HANDLE alg_ = nullptr;
    BCRYPT_HASH_HANDLE hash_ = nullptr;
    std::vector<UCHAR> obj_;
};

bool read_file_exact(HANDLE h, void* dst, size_t len) {
    uint8_t* p = static_cast<uint8_t*>(dst);
    size_t rem = len;
    while (rem > 0) {
        DWORD want = static_cast<DWORD>(std::min<size_t>(rem, 16u * 1024u * 1024u));
        DWORD got = 0;
        if (!ReadFile(h, p, want, &got, nullptr) || got == 0) return false;
        p += got;
        rem -= got;
    }
    return true;
}

class ChunkedReader {
public:
    ChunkedReader(HANDLE hFile, uint64_t payload_offset, uint64_t payload_size, Sha256Hasher& hasher)
        : h_(hFile), offset_(payload_offset), remaining_(payload_size), hasher_(hasher) {}

    ~ChunkedReader() {
        if (decomp_) CloseDecompressor(decomp_);
    }

    bool init(std::wstring& err) {
        LARGE_INTEGER pos{};
        pos.QuadPart = static_cast<LONGLONG>(offset_);
        if (!SetFilePointerEx(h_, pos, nullptr, FILE_BEGIN)) {
            err = L"无法定位内置数据包起始位置。";
            return false;
        }
        ArchiveHeader hdr{};
        if (!read_payload(&hdr, sizeof(hdr))) {
            err = L"读取内置数据包头失败。";
            return false;
        }
        if (memcmp(hdr.magic, kArchiveMagic, sizeof(kArchiveMagic)) != 0) {
            err = L"内置数据包头标识无效。";
            return false;
        }
        if (hdr.chunk_count == 0 || hdr.chunk_count > 100000u) {
            err = L"内置数据包分块数异常。";
            return false;
        }
        if (hdr.alg_id != COMPRESS_ALGORITHM_LZMS && hdr.alg_id != COMPRESS_ALGORITHM_XPRESS_HUFF) {
            err = L"不支持的压缩算法标识。";
            return false;
        }
        chunk_total_ = hdr.chunk_count;
        if (!CreateDecompressor(static_cast<DWORD>(hdr.alg_id), nullptr, &decomp_)) {
            err = L"初始化系统解压引擎失败（cabinet.dll）。";
            return false;
        }
        return true;
    }

    bool read_exact(void* dst, size_t n, std::wstring& err) {
        uint8_t* out = static_cast<uint8_t*>(dst);
        size_t rem = n;
        while (rem > 0) {
            if (buf_pos_ == buf_.size()) {
                if (!next_chunk(err)) return false;
            }
            size_t avail = buf_.size() - buf_pos_;
            size_t take = std::min(avail, rem);
            memcpy(out, buf_.data() + buf_pos_, take);
            buf_pos_ += take;
            out += take;
            rem -= take;
        }
        return true;
    }

    bool copy_to_file(HANDLE hOut, uint64_t n, uint64_t& written_total,
                      const std::atomic<bool>& cancelled, std::wstring& err) {
        uint64_t rem = n;
        while (rem > 0) {
            if (cancelled.load()) {
                err = L"已取消初始化。";
                return false;
            }
            if (buf_pos_ == buf_.size()) {
                if (!next_chunk(err)) return false;
            }
            size_t avail = buf_.size() - buf_pos_;
            DWORD take = static_cast<DWORD>(std::min<uint64_t>(avail, std::min<uint64_t>(rem, 4u * 1024u * 1024u)));
            DWORD written = 0;
            if (!WriteFile(hOut, buf_.data() + buf_pos_, take, &written, nullptr) || written != take) {
                err = L"写入运行环境文件失败（磁盘空间不足或权限受限）。";
                return false;
            }
            buf_pos_ += take;
            rem -= take;
            written_total += take;
        }
        return true;
    }

    bool verify_eof(std::wstring& err) {
        if (buf_pos_ != buf_.size() || chunk_idx_ != chunk_total_ || remaining_ != 0) {
            err = L"内置数据包结构不完整或存在未解析尾部数据。";
            return false;
        }
        return true;
    }

private:
    bool read_payload(void* dst, size_t n) {
        if (n > remaining_) return false;
        if (!read_file_exact(h_, dst, n)) return false;
        remaining_ -= n;
        return hasher_.update(dst, n);
    }

    bool next_chunk(std::wstring& err) {
        if (chunk_idx_ >= chunk_total_) {
            err = L"内置数据包意外提前结束。";
            return false;
        }
        uint32_t meta[2] = {0, 0};
        if (!read_payload(meta, sizeof(meta))) {
            err = L"读取分块头失败。";
            return false;
        }
        uint32_t raw_size = meta[0];
        uint32_t comp_size = meta[1];
        if (raw_size == 0 || raw_size > kMaxChunkRaw || comp_size == 0 || comp_size > kMaxChunkComp) {
            err = L"分块长度超出安全阈值。";
            return false;
        }
        comp_buf_.resize(comp_size);
        if (!read_payload(comp_buf_.data(), comp_size)) {
            err = L"读取压缩分块数据失败。";
            return false;
        }
        buf_.resize(raw_size);
        SIZE_T out_size = 0;
        if (!Decompress(decomp_, comp_buf_.data(), comp_size, buf_.data(), raw_size, &out_size) ||
            out_size != raw_size) {
            err = L"解压运行环境数据块失败（程序文件可能已损坏）。";
            return false;
        }
        buf_pos_ = 0;
        ++chunk_idx_;
        return true;
    }

    HANDLE h_;
    uint64_t offset_;
    uint64_t remaining_;
    Sha256Hasher& hasher_;
    DECOMPRESSOR_HANDLE decomp_ = nullptr;
    uint32_t chunk_total_ = 0;
    uint32_t chunk_idx_ = 0;
    std::vector<uint8_t> comp_buf_;
    std::vector<uint8_t> buf_;
    size_t buf_pos_ = 0;
};

bool read_trailer(HANDLE hSelf, SfxTrailer& out, std::wstring& err) {
    LARGE_INTEGER sz{};
    if (!GetFileSizeEx(hSelf, &sz) || sz.QuadPart < static_cast<LONGLONG>(sizeof(SfxTrailer))) {
        err = L"无法读取可执行文件大小。";
        return false;
    }
    uint64_t total = static_cast<uint64_t>(sz.QuadPart);
    LARGE_INTEGER seek{};
    seek.QuadPart = static_cast<LONGLONG>(total - sizeof(SfxTrailer));
    if (!SetFilePointerEx(hSelf, seek, nullptr, FILE_BEGIN) || !read_file_exact(hSelf, &out, sizeof(out))) {
        err = L"无法读取单文件包尾校验头。";
        return false;
    }
    if (memcmp(out.magic, kTrailerMagic, sizeof(kTrailerMagic)) != 0) {
        err = L"当前可执行文件未封装运行环境数据（缺少 OVSFX001 标识）。";
        return false;
    }
    uint64_t max_end = total - sizeof(SfxTrailer);
    if (out.payload_offset >= max_end || out.payload_size == 0 ||
        out.payload_size > max_end - out.payload_offset ||
        out.payload_offset + out.payload_size != max_end) {
        err = L"单文件包尾偏移量校验失败，文件可能被截断。";
        return false;
    }
    return true;
}

bool manifest_matches(const std::wstring& internal_dir, const std::wstring& sha_hex) {
    if (!file_exists(join_path(internal_dir, kEntryExe))) return false;
    std::string txt;
    if (!read_all_file(join_path(internal_dir, kManifestFile), txt)) return false;
    std::string needle = "sha256=";
    for (wchar_t ch : sha_hex) needle.push_back(static_cast<char>(ch));
    size_t pos = txt.find(needle);
    if (pos == std::string::npos) return false;
    size_t end = pos + needle.size();
    return end == txt.size() || txt[end] == '\r' || txt[end] == '\n';
}

std::wstring get_fallback_runtime_parent(const std::wstring& sha_hex) {
    PWSTR local_app = nullptr;
    std::wstring base;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_LocalAppData, 0, nullptr, &local_app)) && local_app) {
        base = local_app;
        CoTaskMemFree(local_app);
    }
    if (!is_abs_path(base)) {
        wchar_t tmp[MAX_PATH]{};
        if (GetTempPathW(MAX_PATH, tmp) > 0) base = tmp;
    }
    if (!is_abs_path(base)) return L"";
    return join_path(join_path(join_path(base, L"ORCA-View"), L"runtime"), sha_hex.substr(0, 12));
}

bool probe_writable_dir(const std::wstring& parent_dir) {
    if (!is_abs_path(parent_dir) || !ensure_dirs(parent_dir)) return false;
    wchar_t probe_name[96];
    swprintf_s(probe_name, L".ov_probe_%lu_%llu.tmp",
               static_cast<unsigned long>(GetCurrentProcessId()),
               static_cast<unsigned long long>(GetTickCount64()));
    std::wstring probe = join_path(parent_dir, probe_name);
    HANDLE h = CreateFileW(probe.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                           FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    CloseHandle(h);
    return true;
}

bool verify_payload_sha256_prepass(HANDLE hSelf, const SfxTrailer& trailer,
                                   const std::atomic<bool>& cancelled, std::wstring& err) {
    Sha256Hasher hasher;
    if (!hasher.init()) {
        err = L"初始化系统 SHA-256 校验组件失败。";
        return false;
    }
    LARGE_INTEGER pos{};
    pos.QuadPart = static_cast<LONGLONG>(trailer.payload_offset);
    if (!SetFilePointerEx(hSelf, pos, nullptr, FILE_BEGIN)) {
        err = L"无法定位内置数据包进行预校验。";
        return false;
    }
    std::vector<uint8_t> buf(2u * 1024u * 1024u);
    uint64_t rem = trailer.payload_size;
    while (rem > 0) {
        if (cancelled.load()) {
            err = L"已取消初始化。";
            return false;
        }
        size_t want = static_cast<size_t>(std::min<uint64_t>(rem, buf.size()));
        if (!read_file_exact(hSelf, buf.data(), want)) {
            err = L"读取内置数据包校验流失败。";
            return false;
        }
        if (!hasher.update(buf.data(), want)) {
            err = L"计算 SHA-256 摘要失败。";
            return false;
        }
        rem -= want;
    }
    uint8_t digest[32]{};
    if (!hasher.finish(digest) || memcmp(digest, trailer.payload_sha256, 32) != 0) {
        err = L"程序文件完整性校验失败（SHA-256 不匹配），请重新下载安装包。";
        return false;
    }
    return true;
}

struct ExtractContext {
    std::wstring self_exe;
    SfxTrailer trailer{};
    std::wstring sha_hex;
    std::wstring target_internal;
    HWND hwnd_ui = nullptr;
    std::atomic<bool> cancelled{false};
    bool ok = false;
    std::wstring error_msg;
};

void post_progress(HWND hwnd, int pct) {
    if (hwnd) {
        PostMessageW(hwnd, WM_SFX_PROGRESS, static_cast<WPARAM>(std::clamp(pct, 0, 100)), 0);
    }
}

bool do_extract_locked(ExtractContext& ctx) {
    if (ctx.cancelled.load()) {
        ctx.error_msg = L"已取消初始化。";
        return false;
    }
    // Re-check inside mutex in case a concurrent launch just completed extraction.
    if (manifest_matches(ctx.target_internal, ctx.sha_hex)) {
        post_progress(ctx.hwnd_ui, 100);
        return true;
    }

    // Never overwrite or delete an existing `_internal` that is not owned by this launcher.
    if (dir_exists(ctx.target_internal) &&
        (is_reparse_point(ctx.target_internal) || !file_exists(join_path(ctx.target_internal, kManifestFile)))) {
        ctx.error_msg = L"目标目录已存在非单文件启动器管理的 _internal 文件夹，已中止覆盖以保护现有文件。";
        return false;
    }

    std::wstring parent_dir = dir_name(ctx.target_internal);
    if (!is_abs_path(parent_dir) || !ensure_dirs(parent_dir)) {
        ctx.error_msg = L"无法创建运行环境目录：" + parent_dir;
        return false;
    }

    HANDLE hSelf = CreateFileW(ctx.self_exe.c_str(), GENERIC_READ, FILE_SHARE_READ,
                               nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (hSelf == INVALID_HANDLE_VALUE) {
        ctx.error_msg = L"无法打开自身可执行文件进行读取。";
        return false;
    }

    // Verify full compressed payload SHA-256 BEFORE decompressing or touching disk.
    if (!verify_payload_sha256_prepass(hSelf, ctx.trailer, ctx.cancelled, ctx.error_msg)) {
        CloseHandle(hSelf);
        return false;
    }
    post_progress(ctx.hwnd_ui, 4);

    DWORD pid = GetCurrentProcessId();
    std::wstring staging;
    for (int attempt = 0; attempt < 8; ++attempt) {
        wchar_t tmp_name[96];
        swprintf_s(tmp_name, L"_internal.staging.%lu.%llu_%d",
                   static_cast<unsigned long>(pid),
                   static_cast<unsigned long long>(GetTickCount64()),
                   attempt);
        std::wstring cand = join_path(parent_dir, tmp_name);
        if (CreateDirectoryW(cand.c_str(), nullptr)) {
            staging = std::move(cand);
            break;
        }
    }
    if (staging.empty()) {
        CloseHandle(hSelf);
        ctx.error_msg = L"无法独占创建临时解压目录。";
        return false;
    }

    Sha256Hasher hasher;
    if (!hasher.init()) {
        CloseHandle(hSelf);
        remove_tree(staging);
        ctx.error_msg = L"初始化系统 SHA-256 校验组件失败。";
        return false;
    }

    ChunkedReader reader(hSelf, ctx.trailer.payload_offset, ctx.trailer.payload_size, hasher);
    if (!reader.init(ctx.error_msg)) {
        CloseHandle(hSelf);
        remove_tree(staging);
        return false;
    }

    uint32_t file_count = 0;
    if (!reader.read_exact(&file_count, sizeof(file_count), ctx.error_msg)) {
        CloseHandle(hSelf);
        remove_tree(staging);
        return false;
    }
    if (file_count == 0 || file_count > kMaxFiles) {
        CloseHandle(hSelf);
        remove_tree(staging);
        ctx.error_msg = L"内置文件数量异常。";
        return false;
    }

    uint64_t written_total = 0;
    uint64_t budget_rem = ctx.trailer.unpacked_bytes;
    uint64_t denom = std::max<uint64_t>(1, ctx.trailer.unpacked_bytes);
    int last_pct = 4;

    for (uint32_t i = 0; i < file_count; ++i) {
        if (ctx.cancelled.load()) {
            CloseHandle(hSelf);
            remove_tree(staging);
            ctx.error_msg = L"已取消初始化。";
            return false;
        }
        uint16_t path_len = 0;
        uint64_t file_size = 0;
        if (!reader.read_exact(&path_len, sizeof(path_len), ctx.error_msg) ||
            !reader.read_exact(&file_size, sizeof(file_size), ctx.error_msg)) {
            CloseHandle(hSelf);
            remove_tree(staging);
            return false;
        }
        if (path_len == 0 || path_len > kMaxPathUtf8) {
            CloseHandle(hSelf);
            remove_tree(staging);
            ctx.error_msg = L"内置文件路径长度无效。";
            return false;
        }
        if (file_size > budget_rem) {
            CloseHandle(hSelf);
            remove_tree(staging);
            ctx.error_msg = L"内置文件体积超出清单校验预算，已中止释放。";
            return false;
        }
        budget_rem -= file_size;
        std::string path_utf8(path_len, '\0');
        if (!reader.read_exact(path_utf8.data(), path_len, ctx.error_msg)) {
            CloseHandle(hSelf);
            remove_tree(staging);
            return false;
        }
        std::wstring rel;
        if (!sanitize_rel_path(path_utf8, rel)) {
            CloseHandle(hSelf);
            remove_tree(staging);
            ctx.error_msg = L"检测到不安全的归档路径，已中止释放。";
            return false;
        }
        std::wstring dst = join_path(staging, rel);
        std::wstring dst_parent = dir_name(dst);
        if (!ensure_dirs(dst_parent)) {
            CloseHandle(hSelf);
            remove_tree(staging);
            ctx.error_msg = L"无法创建子目录：" + dst_parent;
            return false;
        }

        HANDLE hOut = CreateFileW(dst.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                                  FILE_ATTRIBUTE_NORMAL, nullptr);
        if (hOut == INVALID_HANDLE_VALUE) {
            CloseHandle(hSelf);
            remove_tree(staging);
            ctx.error_msg = L"无法独占创建目标文件：" + rel;
            return false;
        }
        bool copy_ok = reader.copy_to_file(hOut, file_size, written_total, ctx.cancelled, ctx.error_msg);
        CloseHandle(hOut);
        if (!copy_ok) {
            CloseHandle(hSelf);
            remove_tree(staging);
            return false;
        }

        int pct = 4 + static_cast<int>(std::min<uint64_t>(92, (written_total * 92) / denom));
        if (pct != last_pct) {
            last_pct = pct;
            post_progress(ctx.hwnd_ui, pct);
        }
    }

    if (!reader.verify_eof(ctx.error_msg)) {
        CloseHandle(hSelf);
        remove_tree(staging);
        return false;
    }
    CloseHandle(hSelf);

    uint8_t digest[32]{};
    if (!hasher.finish(digest) || memcmp(digest, ctx.trailer.payload_sha256, 32) != 0) {
        remove_tree(staging);
        ctx.error_msg = L"程序文件完整性校验失败（SHA-256 不匹配），请重新下载安装包。";
        return false;
    }
    if (written_total != ctx.trailer.unpacked_bytes) {
        remove_tree(staging);
        ctx.error_msg = L"释放总字节数与校验清单不一致，已回滚。";
        return false;
    }

    std::string manifest_body = "sha256=";
    for (wchar_t ch : ctx.sha_hex) manifest_body.push_back(static_cast<char>(ch));
    manifest_body += "\nentry=ORCA-View.exe\n";
    if (!write_all_file(join_path(staging, kManifestFile), manifest_body.data(), manifest_body.size())) {
        remove_tree(staging);
        ctx.error_msg = L"写入运行环境清单文件失败。";
        return false;
    }

    post_progress(ctx.hwnd_ui, 98);

    auto move_with_retry = [](const std::wstring& src, const std::wstring& dst) -> bool {
        for (int attempt = 0; attempt < 12; ++attempt) {
            if (MoveFileExW(src.c_str(), dst.c_str(), MOVEFILE_WRITE_THROUGH)) return true;
            DWORD err = GetLastError();
            if (err != ERROR_ACCESS_DENIED && err != ERROR_SHARING_VIOLATION) return false;
            Sleep(100);
        }
        return false;
    };

    // Atomic swap into `<parent>\_internal`
    std::wstring backup;
    bool had_old = dir_exists(ctx.target_internal);
    if (had_old) {
        wchar_t old_name[64];
        swprintf_s(old_name, L"_internal.old.%lu", static_cast<unsigned long>(pid));
        backup = join_path(parent_dir, old_name);
        remove_tree(backup);
        if (!move_with_retry(ctx.target_internal, backup)) {
            remove_tree(staging);
            ctx.error_msg = L"检测到已有 ORCA View 正在运行，请先关闭旧窗口后重新启动以更新运行环境。";
            return false;
        }
    }

    if (!move_with_retry(staging, ctx.target_internal)) {
        if (had_old && !backup.empty()) {
            move_with_retry(backup, ctx.target_internal);
        }
        remove_tree(staging);
        ctx.error_msg = L"无法将运行环境目录就位至 _internal，请检查目录权限或安全软件拦截。";
        return false;
    }

    if (had_old && !backup.empty()) {
        remove_tree(backup);
    }

    post_progress(ctx.hwnd_ui, 100);
    return true;
}

bool extract_with_mutex(ExtractContext& ctx) {
    // Serialize concurrent launches targeting the same runtime folder.
    uint64_t h = 14695981039346656037ull;
    for (wchar_t ch : ctx.target_internal) {
        wchar_t lo = (ch >= L'A' && ch <= L'Z') ? static_cast<wchar_t>(ch - L'A' + L'a') : ch;
        h ^= static_cast<uint64_t>(lo);
        h *= 1099511628211ull;
    }
    wchar_t mtx_name[96];
    swprintf_s(mtx_name, L"Local\\ORCAViewSFX_%016llx", static_cast<unsigned long long>(h));
    HANDLE hMtx = CreateMutexW(nullptr, FALSE, mtx_name);
    if (!hMtx) {
        ctx.error_msg = L"无法创建并发初始化互斥锁。";
        return false;
    }
    bool acquired = false;
    for (int slice = 0; slice < 1800; ++slice) {
        if (ctx.cancelled.load()) {
            CloseHandle(hMtx);
            ctx.error_msg = L"已取消初始化。";
            return false;
        }
        DWORD wr = WaitForSingleObject(hMtx, 100);
        if (wr == WAIT_OBJECT_0 || wr == WAIT_ABANDONED) {
            acquired = true;
            break;
        }
        if (wr != WAIT_TIMEOUT) {
            CloseHandle(hMtx);
            ctx.error_msg = L"等待并发互斥锁失败。";
            return false;
        }
    }
    if (!acquired) {
        CloseHandle(hMtx);
        ctx.error_msg = L"等待另一实例完成运行环境初始化超时。";
        return false;
    }
    bool ok = do_extract_locked(ctx);
    ReleaseMutex(hMtx);
    CloseHandle(hMtx);
    return ok;
}

// ---------------- Lightweight Native Win32 Progress Dialog ----------------

struct UiState {
    ExtractContext* ctx = nullptr;
    HANDLE h_worker = nullptr;
    HWND lbl_sub = nullptr;
    HWND prog = nullptr;
    HFONT font_title = nullptr;
    HFONT font_body = nullptr;
    HBRUSH bg_brush = nullptr;
};

DWORD WINAPI extract_worker_thread(LPVOID param) {
    auto* ctx = static_cast<ExtractContext*>(param);
    ctx->ok = extract_with_mutex(*ctx);
    if (ctx->hwnd_ui) {
        PostMessageW(ctx->hwnd_ui, WM_SFX_DONE, ctx->ok ? 1 : 0, 0);
    }
    return ctx->ok ? 0 : 1;
}

LRESULT CALLBACK progress_wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    auto* st = reinterpret_cast<UiState*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    switch (msg) {
        case WM_CREATE: {
            auto* cs = reinterpret_cast<CREATESTRUCTW*>(lp);
            st = static_cast<UiState*>(cs->lpCreateParams);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(st));
            st->ctx->hwnd_ui = hwnd;
            st->bg_brush = CreateSolidBrush(RGB(255, 255, 255));

            HDC hdc = GetDC(hwnd);
            int dpi = hdc ? GetDeviceCaps(hdc, LOGPIXELSY) : 96;
            if (hdc) ReleaseDC(hwnd, hdc);
            auto sc = [dpi](int px) { return MulDiv(px, dpi, 96); };

            st->font_title = CreateFontW(-sc(16), 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE,
                                         DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                         CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Microsoft YaHei UI");
            st->font_body = CreateFontW(-sc(12), 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
                                        DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                                        CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Microsoft YaHei UI");

            HWND lbl_t = CreateWindowExW(0, L"STATIC",
#ifdef ORCA_VIEW_SFX_SETUP_MODE
                                         L"ORCA View 安装程序",
#else
                                         L"ORCA View",
#endif
                                         WS_CHILD | WS_VISIBLE,
                                         sc(22), sc(16), sc(360), sc(24), hwnd, nullptr, nullptr, nullptr);
            SendMessageW(lbl_t, WM_SETFONT, reinterpret_cast<WPARAM>(st->font_title), TRUE);

            st->lbl_sub = CreateWindowExW(0, L"STATIC",
#ifdef ORCA_VIEW_SFX_SETUP_MODE
                                          L"正在准备安装程序与运行文件… (0%)",
#else
                                          L"首次运行：正在释放运行环境至 _internal … (0%)",
#endif
                                          WS_CHILD | WS_VISIBLE,
                                          sc(22), sc(46), sc(376), sc(20), hwnd, nullptr, nullptr, nullptr);
            SendMessageW(st->lbl_sub, WM_SETFONT, reinterpret_cast<WPARAM>(st->font_body), TRUE);

            st->prog = CreateWindowExW(0, PROGRESS_CLASSW, nullptr,
                                       WS_CHILD | WS_VISIBLE | PBS_SMOOTH,
                                       sc(22), sc(74), sc(376), sc(18), hwnd, nullptr, nullptr, nullptr);
            SendMessageW(st->prog, PBM_SETRANGE32, 0, 100);
            SendMessageW(st->prog, PBM_SETPOS, 0, 0);

            st->h_worker = CreateThread(nullptr, 0, extract_worker_thread, st->ctx, 0, nullptr);
            if (!st->h_worker) {
                st->ctx->error_msg = L"无法启动初始化后台线程。";
                st->ctx->ok = false;
                PostMessageW(hwnd, WM_SFX_DONE, 0, 0);
            }
            return 0;
        }
        case WM_CTLCOLORSTATIC: {
            HDC hdc = reinterpret_cast<HDC>(wp);
            SetBkColor(hdc, RGB(255, 255, 255));
            SetTextColor(hdc, (reinterpret_cast<HWND>(lp) == (st ? st->lbl_sub : nullptr))
                                  ? RGB(71, 85, 105)
                                  : RGB(15, 23, 42));
            return reinterpret_cast<LRESULT>(st ? st->bg_brush : GetStockObject(WHITE_BRUSH));
        }
        case WM_SFX_PROGRESS: {
            if (st) {
                int pct = static_cast<int>(wp);
                SendMessageW(st->prog, PBM_SETPOS, static_cast<WPARAM>(pct), 0);
                wchar_t msg_buf[128];
#ifdef ORCA_VIEW_SFX_SETUP_MODE
                if (pct >= 98) {
                    wcscpy_s(msg_buf, L"正在启动 ORCA View 安装向导…");
                } else {
                    swprintf_s(msg_buf, L"正在准备安装程序与运行文件… (%d%%)", pct);
                }
#else
                if (pct >= 98) {
                    wcscpy_s(msg_buf, L"正在校验并启动 ORCA View …");
                } else {
                    swprintf_s(msg_buf, L"首次运行：正在释放运行环境至 _internal … (%d%%)", pct);
                }
#endif
                SetWindowTextW(st->lbl_sub, msg_buf);
            }
            return 0;
        }
        case WM_SFX_DONE: {
            DestroyWindow(hwnd);
            return 0;
        }
        case WM_CLOSE: {
            if (st && st->ctx) st->ctx->cancelled.store(true);
            return 0;
        }
        case WM_DESTROY: {
            if (st) {
                if (st->font_title) DeleteObject(st->font_title);
                if (st->font_body) DeleteObject(st->font_body);
                if (st->bg_brush) DeleteObject(st->bg_brush);
            }
            PostQuitMessage(0);
            return 0;
        }
        default:
            return DefWindowProcW(hwnd, msg, wp, lp);
    }
}

bool run_extract_with_ui(HINSTANCE hInst, ExtractContext& ctx) {
    INITCOMMONCONTROLSEX icc{sizeof(icc), ICC_PROGRESS_CLASS};
    InitCommonControlsEx(&icc);

    const wchar_t* cls_name = L"ORCAViewSFXProgressWnd";
    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = progress_wnd_proc;
    wc.hInstance = hInst;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.hIcon = LoadIconW(hInst, MAKEINTRESOURCEW(1));
    wc.hbrBackground = reinterpret_cast<HBRUSH>(GetStockObject(WHITE_BRUSH));
    wc.lpszClassName = cls_name;
    RegisterClassExW(&wc);

    HDC hdc = GetDC(nullptr);
    int dpi = hdc ? GetDeviceCaps(hdc, LOGPIXELSY) : 96;
    if (hdc) ReleaseDC(nullptr, hdc);
    int w = MulDiv(424, dpi, 96);
    int h = MulDiv(136, dpi, 96);
    int sx = GetSystemMetrics(SM_CXSCREEN);
    int sy = GetSystemMetrics(SM_CYSCREEN);

    UiState st{};
    st.ctx = &ctx;
    HWND hwnd = CreateWindowExW(
        WS_EX_APPWINDOW,
        cls_name,
#ifdef ORCA_VIEW_SFX_SETUP_MODE
        L"ORCA View — 安装程序初始化",
#else
        L"ORCA View — 首次运行初始化",
#endif
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU,
        (sx - w) / 2, (sy - h) / 2, w, h,
        nullptr, nullptr, hInst, &st);
    if (!hwnd) {
        return extract_with_mutex(ctx);
    }
    ShowWindow(hwnd, SW_SHOWNORMAL);
    UpdateWindow(hwnd);

    MSG msg{};
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (st.h_worker) {
        WaitForSingleObject(st.h_worker, INFINITE);
        CloseHandle(st.h_worker);
        st.h_worker = nullptr;
    }
    return ctx.ok;
}

}  // namespace

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE, PWSTR, int) {
    std::wstring self_exe = get_self_exe_path();
    if (self_exe.empty()) return 1;
    std::wstring self_dir = dir_name(self_exe);
    std::wstring args = extract_args_after_exe(GetCommandLineW());
    bool silent = args_contain_flag(args, L"--verify-shot") || args_contain_flag(args, L"--silent");
    bool wait_child = silent || args_contain_flag(args, L"--wait");
    if (!wait_child) {
        wchar_t env_wait[8]{};
        if (GetEnvironmentVariableW(L"ORCA_VIEW_SFX_WAIT", env_wait, 8) > 0 && env_wait[0] == L'1') {
            wait_child = true;
        }
    }

    HANDLE hSelf = CreateFileW(self_exe.c_str(), GENERIC_READ, FILE_SHARE_READ,
                               nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hSelf == INVALID_HANDLE_VALUE) {
        if (!silent) MessageBoxW(nullptr, L"无法读取可执行文件。", L"ORCA View", MB_ICONERROR);
        return 2;
    }
    SfxTrailer trailer{};
    std::wstring err;
    bool trailer_ok = read_trailer(hSelf, trailer, err);
    CloseHandle(hSelf);
    if (!trailer_ok) {
        if (!silent) MessageBoxW(nullptr, err.c_str(), L"ORCA View", MB_ICONERROR);
        return 3;
    }

    std::wstring sha_hex = to_hex_lower(trailer.payload_sha256, 32);
    std::wstring local_internal = join_path(self_dir, L"_internal");
    std::wstring fallback_parent = get_fallback_runtime_parent(sha_hex);
    std::wstring fallback_internal = fallback_parent.empty() ? L"" : join_path(fallback_parent, L"_internal");

    std::wstring active_internal;
    bool ready = false;
#ifdef ORCA_VIEW_SFX_SETUP_MODE
    if (!fallback_internal.empty() && manifest_matches(fallback_internal, sha_hex)) {
        active_internal = fallback_internal;
        ready = true;
    }
#else
    if (manifest_matches(local_internal, sha_hex)) {
        active_internal = local_internal;
        ready = true;
    } else if (!fallback_internal.empty() && manifest_matches(fallback_internal, sha_hex)) {
        active_internal = fallback_internal;
        ready = true;
    }
#endif

    if (!ready) {
#ifdef ORCA_VIEW_SFX_SETUP_MODE
        if (!fallback_internal.empty()) {
            active_internal = fallback_internal;
        } else if (probe_writable_dir(self_dir)) {
            active_internal = local_internal;
        } else {
            if (!silent) MessageBoxW(nullptr, L"无法确定可写的安装暂存目录。", L"ORCA View 安装程序", MB_ICONERROR);
            return 4;
        }
#else
        // Prefer creating `_internal` right beside the single EXE unless read-only or occupied by a non-SFX folder.
        bool local_foreign = dir_exists(local_internal) &&
                             (is_reparse_point(local_internal) || !file_exists(join_path(local_internal, kManifestFile)));
        bool can_use_local = !local_foreign && probe_writable_dir(self_dir);
        if (can_use_local) {
            active_internal = local_internal;
        } else if (!fallback_internal.empty()) {
            active_internal = fallback_internal;
        } else {
            if (!silent) MessageBoxW(nullptr, L"无法确定可写的运行环境目录。", L"ORCA View", MB_ICONERROR);
            return 4;
        }
#endif

        ExtractContext ctx{};
        ctx.self_exe = self_exe;
        ctx.trailer = trailer;
        ctx.sha_hex = sha_hex;
        ctx.target_internal = active_internal;

        bool ok = silent ? extract_with_mutex(ctx) : run_extract_with_ui(hInst, ctx);
        if (!ok) {
            wchar_t err_log[MAX_PATH]{};
            if (GetEnvironmentVariableW(L"ORCA_VIEW_SFX_ERR_LOG", err_log, MAX_PATH) > 0 && err_log[0]) {
                int u8len = WideCharToMultiByte(CP_UTF8, 0, ctx.error_msg.c_str(), -1, nullptr, 0, nullptr, nullptr);
                if (u8len > 1) {
                    std::string u8(static_cast<size_t>(u8len), '\0');
                    int written = WideCharToMultiByte(CP_UTF8, 0, ctx.error_msg.c_str(), -1, u8.data(), u8len, nullptr, nullptr);
                    if (written > 1) {
                        write_all_file(err_log, u8.data(), static_cast<size_t>(written - 1));
                    }
                }
            }
            if (!silent && !ctx.cancelled.load()) {
                MessageBoxW(nullptr, ctx.error_msg.c_str(), L"ORCA View — 初始化失败", MB_ICONERROR);
            }
            return 4;
        }
        if (ctx.cancelled.load()) {
            return 0;
        }
    }

    SetEnvironmentVariableW(L"ORCA_VIEW_LAUNCHER_EXE", self_exe.c_str());

    std::wstring child_exe = join_path(active_internal, kEntryExe);
    std::wstring child_cmd = L"\"" + child_exe + L"\"";
#ifdef ORCA_VIEW_SFX_SETUP_MODE
    child_cmd += L" --setup --payload-dir \"" + active_internal + L"\"";
#endif
    if (!args.empty()) {
        child_cmd += L" ";
        child_cmd += args;
    }
    std::vector<wchar_t> cmd_mut(child_cmd.begin(), child_cmd.end());
    cmd_mut.push_back(L'\0');

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(child_exe.c_str(), cmd_mut.data(), nullptr, nullptr, FALSE, 0,
                        nullptr, nullptr, &si, &pi)) {
        if (!silent) {
            MessageBoxW(nullptr,
                        (L"无法启动主程序：\n" + child_exe).c_str(),
                        L"ORCA View", MB_ICONERROR);
        }
        return 5;
    }

    DWORD exit_code = 0;
    if (wait_child) {
        WaitForSingleObject(pi.hProcess, INFINITE);
        GetExitCodeProcess(pi.hProcess, &exit_code);
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return static_cast<int>(exit_code);
}
