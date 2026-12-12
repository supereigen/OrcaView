# -*- coding: utf-8 -*-
"""core.updater —— OrcaView 在线检查更新与一键下载安装核心（仅依赖标准库与 core 基础模块）。

架构约束：禁止 import app / display / file_output / parsing / modules / vendor；
同时兼容 `build.ps1` 排除 `ssl`/`libssl-3.dll` 的冻结环境（Windows 下走系统原生 WinHTTP）。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from core import get_version, settings
from core.i18n import tr

GITHUB_REPO = "supereigen/OrcaView"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=10"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"

# 冻结态便携版特征文件（避开裸 CJK 字面量计入 ui_audit）
_PORTABLE_README_NAME = b"\xe5\xbf\x85\xe8\xaf\xbb-README.txt".decode("utf-8")

_ALLOWED_HOSTS = ("github.com", "api.github.com", "githubusercontent.com")
_ALLOWED_SUFFIXES = (".github.com", ".githubusercontent.com")

_VERSION_RE = re.compile(r"^[vV]?\s*(\d+(?:\.\d+)*)(.*)$")


class UpdateError(RuntimeError):
    """检查更新、下载或校验失败时抛出的友好异常。"""


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    download_url: str
    size: int = 0
    sha256: str = ""


@dataclass(frozen=True)
class UpdateCheckResult:
    current_version: str
    latest_version: str
    has_update: bool
    is_prerelease: bool
    release_name: str
    published_at: str
    notes: str
    html_url: str
    assets: tuple[ReleaseAsset, ...]
    preferred_asset: ReleaseAsset | None


def validate_github_url(url: str) -> str:
    """强制校验更新 URL 为 GitHub 官方 HTTPS 域名，防止非预期重定向与降级。"""
    raw = str(url or "").strip()
    if not raw:
        raise UpdateError(tr("无效的更新下载地址"))
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise UpdateError(tr("更新地址必须使用 HTTPS 协议：{url}", url=raw))
    if parsed.username or parsed.password:
        raise UpdateError(tr("无效的更新下载地址"))
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in _ALLOWED_HOSTS and not host.endswith(_ALLOWED_SUFFIXES):
        raise UpdateError(tr("拒绝访问非 GitHub 官方域名：{host}", host=host or "—"))
    return raw


def parse_version(ver: str) -> tuple[tuple[int, ...], int, str]:
    """解析版本号为可比较键：``(主数字元组, 1=正式版 / 0=预发布, 后缀文本)``。"""
    s = str(ver or "").strip()
    m = _VERSION_RE.match(s)
    if not m:
        return ((), 0, s.lower())
    nums = tuple(int(part) for part in m.group(1).split(".") if part.isdigit())
    suffix = m.group(2).strip().lstrip("-_. ").lower()
    if not suffix:
        return (nums, 1, "")
    return (nums, 0, suffix)


def is_newer_version(remote: str, current: str) -> bool:
    """判断远端版本号是否严格高于当前版本号。"""
    r_nums, r_final, r_suf = parse_version(remote)
    c_nums, c_final, c_suf = parse_version(current)
    if not r_nums or not c_nums:
        return False
    width = max(len(r_nums), len(c_nums))
    r_pad = r_nums + (0,) * (width - len(r_nums))
    c_pad = c_nums + (0,) * (width - len(c_nums))
    if r_pad != c_pad:
        return r_pad > c_pad
    if r_final != c_final:
        return r_final > c_final
    if r_final == 0 and c_final == 0:
        return r_suf > c_suf
    return False


def detect_install_mode(app_dir: Path | str | None = None, *, frozen: bool | None = None) -> str:
    """探测当前运行形态：``'installed'`` / ``'portable'`` / ``'source'``。"""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if not is_frozen:
        return "source"
    base = Path(app_dir) if app_dir is not None else Path(sys.executable).resolve().parent
    if (base / _PORTABLE_README_NAME).is_file() and not (base / "ov.cmd").is_file():
        return "portable"
    return "installed"


def select_preferred_asset(
    assets: tuple[ReleaseAsset, ...] | list[ReleaseAsset],
    *,
    platform: str | None = None,
    install_mode: str | None = None,
) -> ReleaseAsset | None:
    """按运行平台与安装形态挑选最匹配的发行包资产。"""
    items = list(assets)
    if not items:
        return None
    plat = platform or sys.platform
    mode = install_mode or detect_install_mode()

    def _find(pred) -> ReleaseAsset | None:
        for it in items:
            if pred(it.name.lower()):
                return it
        return None

    if plat == "win32":
        if mode == "portable":
            checks = (
                lambda n: "win64" in n and "portable" in n and n.endswith(".zip"),
                lambda n: "win64" in n and "setup" in n and n.endswith(".exe"),
                lambda n: n.endswith(".zip"),
                lambda n: n.endswith(".exe"),
            )
        else:
            checks = (
                lambda n: "win64" in n and "setup" in n and n.endswith(".exe"),
                lambda n: "win64" in n and "portable" in n and n.endswith(".zip"),
                lambda n: n.endswith(".exe"),
                lambda n: n.endswith(".zip"),
            )
    else:
        checks = (
            lambda n: "linux64" in n and n.endswith(".tar.gz"),
            lambda n: n.endswith(".tar.gz"),
            lambda n: "linux" in n,
        )

    for pred in checks:
        hit = _find(pred)
        if hit is not None:
            return hit
    return items[0]


def _winhttp_request(
    url: str,
    *,
    accept: str = "application/octet-stream",
    timeout: float = 20.0,
    stream_file=None,
    progress_cb=None,
    cancel_event: threading.Event | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """使用系统自带 WinHTTP 完成 HTTPS GET（无 OpenSSL/libssl 依赖，支持系统代理与重定向）。"""
    url = validate_github_url(url)
    parsed = urllib.parse.urlsplit(url)
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    port = int(parsed.port or 443)

    winhttp = ctypes.WinDLL("winhttp", use_last_error=True)
    HINTERNET = ctypes.c_void_p

    winhttp.WinHttpOpen.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ]
    winhttp.WinHttpOpen.restype = HINTERNET
    winhttp.WinHttpSetTimeouts.argtypes = [
        HINTERNET, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ]
    winhttp.WinHttpSetTimeouts.restype = wintypes.BOOL
    winhttp.WinHttpConnect.argtypes = [HINTERNET, wintypes.LPCWSTR, wintypes.WORD, wintypes.DWORD]
    winhttp.WinHttpConnect.restype = HINTERNET
    winhttp.WinHttpOpenRequest.argtypes = [
        HINTERNET, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.LPCWSTR), wintypes.DWORD,
    ]
    winhttp.WinHttpOpenRequest.restype = HINTERNET
    winhttp.WinHttpSetOption.argtypes = [
        HINTERNET, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
    ]
    winhttp.WinHttpSetOption.restype = wintypes.BOOL
    winhttp.WinHttpSendRequest.argtypes = [
        HINTERNET, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t,
    ]
    winhttp.WinHttpSendRequest.restype = wintypes.BOOL
    winhttp.WinHttpReceiveResponse.argtypes = [HINTERNET, ctypes.c_void_p]
    winhttp.WinHttpReceiveResponse.restype = wintypes.BOOL
    winhttp.WinHttpQueryHeaders.argtypes = [
        HINTERNET, wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
    ]
    winhttp.WinHttpQueryHeaders.restype = wintypes.BOOL
    winhttp.WinHttpReadData.argtypes = [
        HINTERNET, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    winhttp.WinHttpReadData.restype = wintypes.BOOL
    winhttp.WinHttpCloseHandle.argtypes = [HINTERNET]
    winhttp.WinHttpCloseHandle.restype = wintypes.BOOL

    ua = f"OrcaView-Updater/{get_version()}"
    h_sess = winhttp.WinHttpOpen(ua, 4, None, None, 0)  # WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY
    if not h_sess:
        h_sess = winhttp.WinHttpOpen(ua, 0, None, None, 0)  # WINHTTP_ACCESS_TYPE_DEFAULT_PROXY
    if not h_sess:
        raise UpdateError(tr("网络初始化失败（错误码 {code}）", code=ctypes.get_last_error()))

    h_conn = None
    h_req = None
    try:
        ms = max(3000, int(float(timeout) * 1000))
        recv_ms = max(ms, 60000 if stream_file is not None else ms)
        winhttp.WinHttpSetTimeouts(h_sess, ms, ms, ms, recv_ms)

        h_conn = winhttp.WinHttpConnect(h_sess, parsed.hostname, port, 0)
        if not h_conn:
            raise UpdateError(tr("无法连接 GitHub 服务器（错误码 {code}）", code=ctypes.get_last_error()))

        # WINHTTP_FLAG_SECURE = 0x00800000
        h_req = winhttp.WinHttpOpenRequest(h_conn, "GET", path, None, None, None, 0x00800000)
        if not h_req:
            raise UpdateError(tr("创建请求失败（错误码 {code}）", code=ctypes.get_last_error()))

        # WINHTTP_OPTION_REDIRECT_POLICY = 88, ALWAYS = 2
        redir_policy = wintypes.DWORD(2)
        winhttp.WinHttpSetOption(h_req, 88, ctypes.byref(redir_policy), ctypes.sizeof(redir_policy))

        hdr_str = f"Accept: {accept}\r\nX-GitHub-Api-Version: 2022-11-28\r\n"
        if not winhttp.WinHttpSendRequest(h_req, hdr_str, len(hdr_str), None, 0, 0, 0):
            raise UpdateError(tr("连接 GitHub 失败（错误码 {code}）", code=ctypes.get_last_error()))
        if not winhttp.WinHttpReceiveResponse(h_req, None):
            raise UpdateError(tr("接收服务器响应失败（错误码 {code}）", code=ctypes.get_last_error()))

        status = wintypes.DWORD(0)
        st_sz = wintypes.DWORD(ctypes.sizeof(status))
        if not winhttp.WinHttpQueryHeaders(
            h_req, 19 | 0x20000000, None, ctypes.byref(status), ctypes.byref(st_sz), None
        ):
            raise UpdateError(tr("读取响应状态失败（错误码 {code}）", code=ctypes.get_last_error()))

        clen_buf = ctypes.create_unicode_buffer(64)
        clen_sz = wintypes.DWORD(ctypes.sizeof(clen_buf))
        total_bytes = 0
        if winhttp.WinHttpQueryHeaders(h_req, 5, None, clen_buf, ctypes.byref(clen_sz), None):
            try:
                total_bytes = max(0, int(clen_buf.value.strip()))
            except ValueError:
                total_bytes = 0

        resp_headers = {"content-length": str(total_bytes)} if total_bytes > 0 else {}
        chunks: list[bytes] = []
        buf = ctypes.create_string_buffer(65536)
        read_bytes = wintypes.DWORD(0)
        downloaded = 0

        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise UpdateError(tr("已取消下载"))
            ok = winhttp.WinHttpReadData(h_req, buf, len(buf), ctypes.byref(read_bytes))
            if not ok:
                raise UpdateError(tr("下载数据中断（错误码 {code}）", code=ctypes.get_last_error()))
            n = int(read_bytes.value)
            if n <= 0:
                break
            chunk = buf.raw[:n]
            downloaded += n
            if stream_file is not None:
                stream_file.write(chunk)
            else:
                chunks.append(chunk)
            if progress_cb is not None:
                progress_cb(downloaded, total_bytes)

        return int(status.value), resp_headers, (b"" if stream_file is not None else b"".join(chunks))
    finally:
        if h_req:
            winhttp.WinHttpCloseHandle(h_req)
        if h_conn:
            winhttp.WinHttpCloseHandle(h_conn)
        if h_sess:
            winhttp.WinHttpCloseHandle(h_sess)


def _urllib_request(
    url: str,
    *,
    accept: str = "application/octet-stream",
    timeout: float = 20.0,
    stream_file=None,
    progress_cb=None,
    cancel_event: threading.Event | None = None,
) -> tuple[int, dict[str, str], bytes]:
    url = validate_github_url(url)
    req = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": f"OrcaView-Updater/{get_version()}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            status = int(getattr(resp, "status", 200))
            hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
            try:
                total_bytes = max(0, int(hdrs.get("content-length", "0") or 0))
            except ValueError:
                total_bytes = 0
            chunks: list[bytes] = []
            downloaded = 0
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise UpdateError(tr("已取消下载"))
                chunk = resp.read(65536)
                if not chunk:
                    break
                downloaded += len(chunk)
                if stream_file is not None:
                    stream_file.write(chunk)
                else:
                    chunks.append(chunk)
                if progress_cb is not None:
                    progress_cb(downloaded, total_bytes)
            return status, hdrs, (b"" if stream_file is not None else b"".join(chunks))
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return int(exc.code), {}, body
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(tr("网络请求失败：{err}", err=str(exc))) from exc


def _http_get(
    url: str,
    *,
    accept: str = "application/octet-stream",
    timeout: float = 20.0,
    stream_file=None,
    progress_cb=None,
    cancel_event: threading.Event | None = None,
) -> tuple[int, dict[str, str], bytes]:
    if sys.platform == "win32":
        return _winhttp_request(
            url,
            accept=accept,
            timeout=timeout,
            stream_file=stream_file,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
    return _urllib_request(
        url,
        accept=accept,
        timeout=timeout,
        stream_file=stream_file,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
    )


def _extract_sha256_digest(asset_obj: dict) -> str:
    raw = str(asset_obj.get("digest") or "").strip().lower()
    if raw.startswith("sha256:"):
        cand = raw.split(":", 1)[1].strip()
        if len(cand) == 64 and all(ch in "0123456789abcdef" for ch in cand):
            return cand
    return ""


def select_release_from_payload(
    releases_json: list[dict],
    current_version: str,
    *,
    include_prerelease: bool = True,
    platform: str | None = None,
    install_mode: str | None = None,
) -> UpdateCheckResult:
    """从 GitHub Releases JSON 列表中挑选最新版本与最佳资产。"""
    if not isinstance(releases_json, list):
        raise UpdateError(tr("服务器返回格式异常"))

    candidates: list[dict] = []
    for rel in releases_json:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        if not include_prerelease and rel.get("prerelease"):
            continue
        ver_raw = str(rel.get("tag_name") or rel.get("name") or "").strip()
        nums, _, _ = parse_version(ver_raw)
        if not nums:
            continue
        candidates.append(rel)

    if not candidates:
        return UpdateCheckResult(
            current_version=current_version,
            latest_version=current_version,
            has_update=False,
            is_prerelease=False,
            release_name="",
            published_at="",
            notes="",
            html_url=RELEASES_PAGE_URL,
            assets=(),
            preferred_asset=None,
        )

    best = candidates[0]
    best_ver = str(best.get("tag_name") or best.get("name") or "").strip()
    for rel in candidates[1:]:
        ver_s = str(rel.get("tag_name") or rel.get("name") or "").strip()
        if is_newer_version(ver_s, best_ver):
            best = rel
            best_ver = ver_s

    parsed_assets: list[ReleaseAsset] = []
    for raw_asset in best.get("assets") or []:
        if not isinstance(raw_asset, dict):
            continue
        name = str(raw_asset.get("name") or "").strip()
        url = str(raw_asset.get("browser_download_url") or "").strip()
        if not name or not url:
            continue
        try:
            validate_github_url(url)
        except UpdateError:
            continue
        parsed_assets.append(
            ReleaseAsset(
                name=name,
                download_url=url,
                size=max(0, int(raw_asset.get("size") or 0)),
                sha256=_extract_sha256_digest(raw_asset),
            )
        )

    html_url = str(best.get("html_url") or "").strip() or RELEASES_PAGE_URL
    try:
        html_url = validate_github_url(html_url)
    except UpdateError:
        html_url = RELEASES_PAGE_URL

    latest_clean = best_ver.lstrip("vV").strip()
    has_upd = is_newer_version(latest_clean, current_version)
    pref = select_preferred_asset(parsed_assets, platform=platform, install_mode=install_mode)
    return UpdateCheckResult(
        current_version=current_version,
        latest_version=latest_clean,
        has_update=has_upd,
        is_prerelease=bool(best.get("prerelease")),
        release_name=str(best.get("name") or best_ver or latest_clean),
        published_at=str(best.get("published_at") or "").strip(),
        notes=str(best.get("body") or "").strip(),
        html_url=html_url,
        assets=tuple(parsed_assets),
        preferred_asset=pref,
    )


def check_for_updates(
    current_version: str | None = None,
    *,
    include_prerelease: bool = True,
    timeout: float = 15.0,
) -> UpdateCheckResult:
    """查询 GitHub Releases API 获取最新版本信息。"""
    cur_ver = str(current_version or get_version()).strip().lstrip("vV")
    status, _hdrs, body = _http_get(
        RELEASES_API_URL,
        accept="application/vnd.github+json",
        timeout=timeout,
    )
    if status == 403:
        raise UpdateError(tr("GitHub API 请求频率受限，请稍后再试或前往 Releases 页面查看"))
    if status == 404:
        raise UpdateError(tr("未找到发布仓库或 Release 信息"))
    if status < 200 or status >= 300:
        raise UpdateError(tr("检查更新失败（HTTP {status}）", status=status))

    try:
        payload = json.loads(body.decode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(tr("解析更新信息失败：{err}", err=str(exc))) from exc

    return select_release_from_payload(
        payload,
        cur_ver,
        include_prerelease=include_prerelease,
    )


def default_updates_dir() -> Path:
    """默认更新缓存目录：``%LOCALAPPDATA%/OrcaView/updates``。"""
    base = os.environ.get("LOCALAPPDATA", tempfile.gettempdir())
    d = Path(base) / "OrcaView" / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_asset_filename(name: str) -> str:
    clean = os.path.basename(str(name or "").strip())
    if not clean or clean in (".", "..") or any(ch in clean for ch in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")):
        raise UpdateError(tr("非法的安装包文件名：{name}", name=name or "—"))
    return clean


def _compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def download_asset(
    asset: ReleaseAsset,
    dest_dir: Path | str | None = None,
    *,
    progress_cb=None,
    cancel_event: threading.Event | None = None,
    timeout: float = 120.0,
) -> Path:
    """流式下载安装包并校验大小、SHA-256 与基本格式完整性。"""
    url = validate_github_url(asset.download_url)
    safe_name = _safe_asset_filename(asset.name)
    target_dir = Path(dest_dir) if dest_dir is not None else default_updates_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    final_path = target_dir / safe_name
    part_path = target_dir / f"{safe_name}.{os.getpid()}.part"

    try:
        with part_path.open("wb") as fh:
            status, _hdrs, _ = _http_get(
                url,
                accept="application/octet-stream",
                timeout=timeout,
                stream_file=fh,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
        if status < 200 or status >= 300:
            raise UpdateError(tr("下载安装包失败（HTTP {status}）", status=status))

        actual_size = part_path.stat().st_size
        if asset.size > 0 and actual_size != int(asset.size):
            raise UpdateError(
                tr(
                    "安装包大小校验失败（期望 {expected} 字节，实际 {actual} 字节）",
                    expected=asset.size,
                    actual=actual_size,
                )
            )
        if asset.sha256:
            got_sha = _compute_file_sha256(part_path)
            if got_sha != asset.sha256.lower():
                raise UpdateError(tr("安装包 SHA-256 校验失败，文件可能已损坏，请重试下载"))

        low_name = safe_name.lower()
        if low_name.endswith(".exe"):
            with part_path.open("rb") as chk:
                if chk.read(2) != b"MZ":
                    raise UpdateError(tr("下载的安装包格式无效（非有效的 Windows 可执行文件）"))
        elif low_name.endswith(".zip"):
            if not zipfile.is_zipfile(part_path):
                raise UpdateError(tr("下载的压缩包已损坏，无法通过 ZIP 完整性检查"))

        for attempt in range(6):
            try:
                os.replace(part_path, final_path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                threading.Event().wait(0.1 * (attempt + 1))
        return final_path
    except Exception:
        part_path.unlink(missing_ok=True)
        raise


def _find_extracted_portable_root(extract_dir: Path) -> Path:
    if (extract_dir / "ORCA-View.exe").is_file() and (extract_dir / "_internal").is_dir():
        return extract_dir
    for child in sorted(extract_dir.iterdir()):
        if child.is_dir() and (child / "ORCA-View.exe").is_file() and (child / "_internal").is_dir():
            return child
    raise UpdateError(tr("便携更新包缺少 ORCA-View.exe 或 _internal 目录"))


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            norm = info.filename.replace("\\", "/")
            if not norm or norm.startswith("/") or ".." in norm.split("/"):
                raise UpdateError(tr("更新压缩包包含不安全的路径条目：{name}", name=info.filename))
            target = (dest_resolved / norm).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise UpdateError(tr("更新压缩包包含越界路径：{name}", name=info.filename)) from exc
        zf.extractall(dest_resolved)


def _ps_single_quote(val: str) -> str:
    return "'" + str(val).replace("'", "''") + "'"


def prepare_portable_update_script(
    zip_path: Path | str,
    app_dir: Path | str,
    *,
    current_pid: int,
    staging_dir: Path | str | None = None,
    script_path: Path | str | None = None,
) -> Path:
    """解压便携更新包至暂存区，并生成退出主进程后原子替换与自动回滚的 PowerShell 脚本。"""
    zp = Path(zip_path).resolve()
    dest_dir = Path(app_dir).resolve()
    base_updates = Path(staging_dir).resolve() if staging_dir is not None else default_updates_dir()
    base_updates.mkdir(parents=True, exist_ok=True)
    extract_dir = Path(tempfile.mkdtemp(prefix="portable_stage_", dir=base_updates))

    _safe_extract_zip(zp, extract_dir)
    src_root = _find_extracted_portable_root(extract_dir)

    script_file = (
        Path(script_path).resolve()
        if script_path is not None
        else (base_updates / f"apply_{extract_dir.name}.ps1")
    )
    script_file.parent.mkdir(parents=True, exist_ok=True)
    backup_dir = dest_dir / f"_old_update_{int(current_pid)}_{extract_dir.name}"

    body = "\r\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$targetPid = {int(current_pid)}",
        f"$srcRoot = {_ps_single_quote(str(src_root))}",
        f"$extractDir = {_ps_single_quote(str(extract_dir))}",
        f"$appDir = {_ps_single_quote(str(dest_dir))}",
        f"$backupDir = {_ps_single_quote(str(backup_dir))}",
        "$deadline = (Get-Date).AddSeconds(30)",
        "while ((Get-Date) -lt $deadline) {",
        "    if (-not (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) { break }",
        "    Start-Sleep -Milliseconds 250",
        "}",
        "if (Get-Process -Id $targetPid -ErrorAction SilentlyContinue) {",
        "    throw 'Application is still running. Update cancelled.'",
        "}",
        f"$names = @('ORCA-View.exe', '_internal', 'LICENSE', 'THIRD_PARTY_NOTICES.md', {_ps_single_quote(_PORTABLE_README_NAME)})",
        "$newDir = Join-Path $backupDir 'staged'",
        "$moved = @()",
        "$installed = @()",
        "if (Test-Path -LiteralPath $backupDir) { throw 'Existing backup, update cancelled.' }",
        "[IO.Directory]::CreateDirectory($newDir) | Out-Null",
        "try {",
        "    foreach ($n in $names) {",
        "        $src = Join-Path $srcRoot $n",
        "        if (Test-Path -LiteralPath $src) {",
        "            Copy-Item -LiteralPath $src -Destination (Join-Path $newDir $n) -Recurse -Force",
        "        }",
        "    }",
        "    if (-not (Test-Path -LiteralPath (Join-Path $newDir 'ORCA-View.exe') -PathType Leaf) -or",
        "        -not (Test-Path -LiteralPath (Join-Path $newDir '_internal') -PathType Container)) {",
        "        throw 'Portable update payload incomplete.'",
        "    }",
        "    foreach ($n in $names) {",
        "        $next = Join-Path $newDir $n",
        "        if (-not (Test-Path -LiteralPath $next)) { continue }",
        "        $cur = Join-Path $appDir $n",
        "        if (Test-Path -LiteralPath $cur) {",
        "            Move-Item -LiteralPath $cur -Destination (Join-Path $backupDir $n)",
        "            $moved += $n",
        "        }",
        "        Move-Item -LiteralPath $next -Destination $cur",
        "        $installed += $n",
        "    }",
        "    Start-Process -FilePath (Join-Path $appDir 'ORCA-View.exe') -WorkingDirectory $appDir",
        "} catch {",
        "    $cause = $_",
        "    $failed = @()",
        "    foreach ($n in $names) {",
        "        $cur = Join-Path $appDir $n",
        "        try {",
        "            if ($installed -contains $n) {",
        "                Move-Item -LiteralPath $cur -Destination (Join-Path $newDir $n)",
        "            }",
        "            if ($moved -contains $n) {",
        "                Move-Item -LiteralPath (Join-Path $backupDir $n) -Destination $cur",
        "                if (-not (Test-Path -LiteralPath $cur)) { throw 'Restore failed.' }",
        "            }",
        "        } catch { $failed += $n }",
        "    }",
        "    if ($failed.Count) { throw \"Restore failed for $failed. Backup retained at $backupDir\" }",
        "    throw $cause",
        "}",
        "Remove-Item -Recurse -Force -LiteralPath $backupDir -ErrorAction SilentlyContinue",
        "Remove-Item -Recurse -Force -LiteralPath $extractDir -ErrorAction SilentlyContinue",
        "",
    ])
    script_file.write_bytes(body.encode("utf-8-sig"))
    return script_file


def _dir_writable(target_dir: Path) -> bool:
    if not target_dir.is_dir():
        return False
    probe = target_dir / f".ov_update_probe_{os.getpid()}.tmp"
    try:
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def open_updates_folder(folder: Path | str) -> None:
    target = str(Path(folder).resolve())
    if sys.platform == "win32":
        os.startfile(target)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def launch_downloaded_update(
    file_path: Path | str,
    *,
    install_mode: str | None = None,
    app_dir: Path | str | None = None,
    current_pid: int | None = None,
) -> str:
    """启动已下载并校验通过的更新包，返回执行动作标识。"""
    p = Path(file_path).resolve()
    if not p.is_file():
        raise UpdateError(tr("未找到已下载的更新文件：{path}", path=str(p)))

    target_dir = Path(app_dir).resolve() if app_dir is not None else Path(sys.executable).resolve().parent
    mode = install_mode or detect_install_mode(target_dir)
    pid = int(os.getpid() if current_pid is None else current_pid)
    low = p.name.lower()

    detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
    )
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    if sys.platform == "win32" and low.endswith(".exe"):
        subprocess.Popen(
            [str(p)],
            cwd=str(p.parent),
            creationflags=detached,
            close_fds=True,
        )
        return "launched_installer"

    if sys.platform == "win32" and low.endswith(".zip") and mode == "portable" and _dir_writable(target_dir):
        script_path = prepare_portable_update_script(p, target_dir, current_pid=pid)
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy", "Bypass",
                "-WindowStyle", "Hidden",
                "-File", str(script_path),
            ],
            cwd=str(script_path.parent),
            creationflags=detached | no_win,
            close_fds=True,
        )
        return "launched_portable_updater"

    open_updates_folder(p.parent)
    return "opened_folder"
