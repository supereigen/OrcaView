// ORCA View Setup Launcher Wrapper (for ZIP distribution)
// Locates `_payload\ORCA-View.exe` beside itself and starts the interactive Setup wizard.

#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX

#include <windows.h>
#include <string>
#include <vector>

namespace {

std::wstring get_self_path() {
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
    return path.substr(0, pos);
}

bool file_exists(const std::wstring& path) {
    DWORD a = GetFileAttributesW(path.c_str());
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

}  // namespace

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    std::wstring self = get_self_path();
    if (self.empty()) return 1;
    std::wstring base = dir_name(self);

    std::wstring payload = base + L"\\_payload";
    std::wstring exe = payload + L"\\ORCA-View.exe";
    if (!file_exists(exe)) {
        payload = base;
        exe = base + L"\\ORCA-View.exe";
    }
    if (!file_exists(exe)) {
        MessageBoxW(nullptr,
                    L"未找到安装载荷文件 _payload\\ORCA-View.exe。\n请先完整解压整个 ZIP 压缩包后再运行安装程序。",
                    L"ORCA View 安装程序",
                    MB_ICONERROR | MB_OK);
        return 2;
    }

    std::wstring cmd = L"\"" + exe + L"\" --setup --payload-dir \"" + payload + L"\"";
    std::vector<wchar_t> cmd_mut(cmd.begin(), cmd.end());
    cmd_mut.push_back(L'\0');

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(exe.c_str(), cmd_mut.data(), nullptr, nullptr, FALSE, 0,
                        nullptr, payload.c_str(), &si, &pi)) {
        MessageBoxW(nullptr,
                    (L"无法启动安装向导：\n" + exe).c_str(),
                    L"ORCA View 安装程序",
                    MB_ICONERROR | MB_OK);
        return 3;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
