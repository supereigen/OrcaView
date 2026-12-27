# -*- coding: utf-8 -*-
"""core.settings —— 设置读写（JSON 文件，一行代码存取）。

存 %LOCALAPPDATA%/OrcaView/settings.json（或仓库旁 .settings.json 兜底）。
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time

_DEFAULTS_REV = 5
_LEGACY_DEFAULTS_V1 = {
    "auto_molden": "molden.input",
    "default_nprocs": 4,
    "default_maxcore_mb": 2000,
    "cache_limit_mb": 2048,
}
_LEGACY_DEFAULTS_V2 = {
    "auto_detect_file_changes": False,
    "orbital_classic_preset": "classic_glossy",
}
_LEGACY_DEFAULTS_V3 = {
    "orbital_classic_preset": "cobalt_coral_glass",
}
_LEGACY_DEFAULTS_V4 = {
    "window_width": 1248,
    "window_height": 792,
}

_DEFAULTS = {
    "language": "zh_CN",           # zh_CN | en_US
    "ui_font_size": 10.5,          # 全局界面正文字号 (pt)：9.5 / 10.5 / 11.5 / 12.5 / 14.0
    "window_width": 1100,          # 默认启动主窗口宽度 (px)
    "window_height": 640,          # 默认启动主窗口高度 (px，较旧版 792 缩小约五分之一)
    "energy_unit": "Eh",           # Eh | eV | kcal/mol
    "length_unit": "A",            # A | bohr
    "confirm_unsaved_on_close": True,
    "show_startup_disclaimer": True,     # 启动时显示免责声明窗口（窗口内可勾选“下次启动时不显示”）
    "update_include_prerelease": True,   # 检查更新时包含内测版（Pre-release）
    "auto_show_results_on_open": True,   # 打开文件时自动展开优化曲线等结果面板（默认开启，开机首启弹窗可调）
    "vib_vectors_on": True,              # 振动分析：显示三维位移箭头
    "vib_arrow_scale": 1.0,              # 振动分析：位移箭头长度倍率
    "auto_detect_file_changes": True,    # 自动检测已打开文件的外部修改并自动热重载（默认开启）
    "mesh_quality": "high",        # smooth | balanced | high | ultra
    "show_axes": True,
    "show_nonbonded": False,
    "table_value_coloring": True,        # 表格数值按化学意义渐变着色（IR/Raman/UV/电荷/键级/NMR）
    "last_dir": "",
    "bg_color": "#FFFFFF",
    "orca_dir": "",
    "orca_installations": [],      # 自动发现/已保存的多版本 ORCA 列表
    "wsl_orca_dir": "",            # WSL / Linux 子系统内 ORCA 目录（如 /opt/orca 或 /home/user/Apps/orca700）
    "wsl_distro": "",              # Windows 侧调用 WSL 时的目标发行版名称（留空用默认发行版）
    "wave_tools": [],
    "wave_default": "",
    "wave_last": "",
    "ssh_scheduler": {},
    "ssh_presets": {},
    "ssh_profile": {},             # 仅主机、端口、用户名、本地密钥路径和临时副本选项
    "nbo_exe_path": "",            # 外部 NBO 可执行程序路径（可选）
    "auto_molden": "molden",
    "default_nprocs": 16,
    "default_maxcore_mb": 1500,
    "orbital_classic_preset": "semi_red_blue",
    "orbital_quality": "medium",
    "orbital_gpu": False,
    "view_detail": False,
    "view_oit": False,
    "view_ssao": False,
    "adaptive_preview": False,
    "mouse_invert_zoom": False,
    "mouse_zoom_speed": 1.0,
    "export_format": "png",        # png | tiff | jpg | bmp
    "export_resolution": "aspect",
    "export_transparent": False,
    "export_ssaa": True,
    "export_dir": "",
    "show_inp_save_preview": True,
    "save_direct_when_named": True,
    "save_folder_priority": ["current", "recent", "fixed"],
    "fixed_input_directory": "",
    "last_input_directory": "",
    "cache_limit_mb": 20480,       # 20 GB
}

_PATH = None


def _settings_base() -> str:
    """设置文件所在目录。

    Windows 沿用 %LOCALAPPDATA%/OrcaView（行为不变）；
    Linux/macOS 走 XDG：$XDG_CONFIG_HOME/orcaview（回退 ~/.config/orcaview）。
    早期实现直接回退到临时目录，导致 Linux 上设置随 /tmp 清理而丢失，已修正。
    """
    env = os.environ.get("LOCALAPPDATA")
    if env:
        return os.path.join(env, "OrcaView")
    if os.name == "posix":
        home = os.path.expanduser("~")
        cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
        return os.path.join(cfg, "orcaview")
    return os.path.join(tempfile.gettempdir(), "OrcaView")


def _cache_base() -> str:
    """缓存根目录（与设置分离，遵循 XDG_CACHE_HOME）。"""
    env = os.environ.get("LOCALAPPDATA")
    if env:
        return os.path.join(env, "OrcaView", "cache")
    if os.name == "posix":
        home = os.path.expanduser("~")
        cdir = os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache")
        return os.path.join(cdir, "orcaview", "cache")
    return os.path.join(tempfile.gettempdir(), "OrcaView", "cache")


def _path() -> str:
    global _PATH
    if _PATH is None:
        folder = _settings_base()
        os.makedirs(folder, exist_ok=True)
        _PATH = os.path.join(folder, "settings.json")
    return _PATH


def cache_dir(*parts: str) -> str:
    """集中式缓存目录：<缓存根>/<parts>/，自动建目录。

    所有大块缓存（解析分片 JSON、轨道网格 .npz 等）统一归置于此，
    不再污染被打开文件所在的目录。
    """
    d = os.path.join(_cache_base(), *parts)
    os.makedirs(d, exist_ok=True)
    return d


def source_cache_key(source_path) -> str:
    """源文件对应的稳定缓存子目录名（绝对路径哈希），避免同名文件跨目录冲突。"""
    import hashlib
    key = os.path.normcase(os.path.abspath(str(source_path)))   # 同一路径大小写不同不再生成两份缓存
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:12]


_CACHE: dict = {"key": None, "data": None}


def _write_data(data: dict) -> bool:
    """原子写盘：同目录唯一临时文件 + os.replace，写盘中途崩溃也不会留下半截 JSON。"""
    p = _path()
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        for attempt in range(5):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:   # 杀毒 / 索引进程短暂占用
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    _CACHE["key"] = None
    return True


def _quarantine(p: str) -> None:
    """无法解析的设置文件改名留档（不直接覆盖），便于用户找回。"""
    try:
        os.replace(p, f"{p}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    except OSError:
        pass


_settings_lock = threading.RLock()


def _load_data(*, strict=False) -> dict:
    p = _path()
    try:
        st = os.stat(p)
        key = (p, st.st_mtime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        return {}
    except OSError:
        if strict:
            raise
        return {}
    if _CACHE["key"] == key and isinstance(_CACHE["data"], dict):
        return dict(_CACHE["data"])
    try:
        with open(p, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError:
        if strict:
            raise
        return {}
    except (ValueError, UnicodeDecodeError):   # JSONDecodeError 是 ValueError 的子类
        _quarantine(p)
        return {}
    if not isinstance(data, dict):
        _quarantine(p)
        return {}

    try:
        rev = int(data.get("defaults_rev", 1) or 1)
    except (TypeError, ValueError):
        rev = 1
    if rev < _DEFAULTS_REV:
        if rev < 2:
            for k, old_val in _LEGACY_DEFAULTS_V1.items():
                if k in data and data[k] == old_val:
                    data[k] = _DEFAULTS[k]
        if rev < 3:
            for k, old_val in _LEGACY_DEFAULTS_V2.items():
                if k in data and data[k] == old_val:
                    data[k] = _DEFAULTS[k]
        if rev < 4:
            for k, old_val in _LEGACY_DEFAULTS_V3.items():
                if k in data and data[k] == old_val:
                    data[k] = _DEFAULTS[k]
        if rev < 5:
            for k, old_val in _LEGACY_DEFAULTS_V4.items():
                if k in data and data[k] == old_val:
                    data[k] = _DEFAULTS[k]
        data["defaults_rev"] = _DEFAULTS_REV
        _write_data(data)
        return data
    _CACHE["key"] = key
    _CACHE["data"] = dict(data)
    return data


def get(key: str, default=None):
    """读一个设置；没有就给 default（不写盘）。内存缓存按文件 mtime / 大小失效。"""
    data = _load_data()
    if key in data:
        val = data[key]
        # 缓存中的嵌套对象不外泄：调用方就地修改返回值不会污染缓存
        return copy.deepcopy(val) if isinstance(val, (dict, list)) else val
    return _DEFAULTS.get(key, default)


def set(key: str, value) -> bool:  # noqa: A001
    return update({key: value})


def update(values: dict) -> bool:
    """Serialize read-modify-write across threads and independent application windows."""
    from PySide6.QtCore import QLockFile
    with _settings_lock:
        try:
            lock = QLockFile(_path() + ".lock")
            if not lock.tryLock(500):
                return False
            try:
                data = _load_data(strict=True)
                if all(key in data and data[key] == val for key, val in values.items()):
                    return True
                data.update(values)
                data["defaults_rev"] = _DEFAULTS_REV
                return _write_data(data)
            finally:
                lock.unlock()
        except OSError:
            return False


def data_root() -> str:
    """返回应用数据根目录（Windows: %LOCALAPPDATA%/OrcaView；Linux: ~/.config/orcaview）。"""
    return os.path.dirname(_path())


def cache_root() -> str:
    """返回集中缓存根目录（Windows: %LOCALAPPDATA%/OrcaView/cache；Linux: ~/.cache/orcaview/cache）。"""
    return cache_dir()


def cache_usage(subdir: str | None = None) -> tuple[int, int]:
    """统计缓存目录总字节数与文件数，返回 (total_bytes, file_count)。"""
    root = cache_dir(subdir) if subdir else cache_root()
    total_bytes = 0
    file_count = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            fp = os.path.join(dirpath, fn)
            try:
                total_bytes += os.path.getsize(fp)
                file_count += 1
            except OSError:
                pass
    return total_bytes, file_count


from contextlib import contextmanager

_wave_users = 0
_wave_lock = threading.RLock()
_wave_handles = {}


def _wave_lease(root, *, cleaning):
    """OS locks vanish on process exit. The lock file is outside the evictable tree."""
    path=os.path.abspath(os.fspath(root)).rstrip(os.sep)+".wave-lock"
    if os.name=="nt":
        # Share delete access on the coordination file only. A profile can
        # be retired even if a Qt wrapper is awaiting deferred destruction.
        import ctypes as ct
        from ctypes import wintypes as wt
        import msvcrt
        create=ct.WinDLL("kernel32",use_last_error=True).CreateFileW
        create.argtypes=(wt.LPCWSTR,wt.DWORD,wt.DWORD,ct.c_void_p,wt.DWORD,wt.DWORD,wt.HANDLE)
        create.restype=wt.HANDLE
        native=create(path,0xc0000000,0x7,None,4,0x80,None)
        if native==ct.c_void_p(-1).value:
            raise ct.WinError(ct.get_last_error())
        try:
            fd=msvcrt.open_osfhandle(native,os.O_RDWR|os.O_BINARY)
        except OSError:
            ct.windll.kernel32.CloseHandle(wt.HANDLE(native))
            raise
        handle=os.fdopen(fd,"r+b")
    else:
        handle=open(path,"a+b")
    try:
        if os.name=="nt":
            import msvcrt
            # Readers use separate byte ranges. A cleaner must lock the whole range.
            handle.seek(0 if cleaning else 1+os.getpid()%1073741823)
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK if cleaning else msvcrt.LK_LOCK,
                            1073741824 if cleaning else 1)
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB if cleaning else fcntl.LOCK_SH)
        return handle
    except Exception:
        handle.close()
        raise


def hold_wave_files(owner):
    """One process lease per workspace until its last task or lazy reader is gone."""
    import weakref
    global _wave_users
    root=os.path.abspath(cache_root())
    with _wave_lock:
        if root not in _wave_handles:
            _wave_handles[root]=[_wave_lease(root,cleaning=False),0]
        _wave_handles[root][1]+=1
        _wave_users+=1

    def release():
        global _wave_users
        with _wave_lock:
            _wave_users-=1
            row=_wave_handles[root]
            row[1]-=1
            if not row[1]:
                _wave_handles.pop(root)[0].close()
    weakref.finalize(owner,release)


@contextmanager
def _eligible_cache(root):
    handle=None
    wave=os.path.normcase(os.path.abspath(os.path.join(root,"wave")))
    protected=True
    with _wave_lock:
        try:
            if not _wave_users:
                try:
                    handle=_wave_lease(root,cleaning=True)
                    protected=any(f.endswith((".remote",".part")) for _,_,files in os.walk(wave) for f in files)
                except OSError:
                    protected=True
            def eligible(path):
                candidate=os.path.normcase(os.path.abspath(path))
                return not (candidate.endswith((".remote",".part")) or os.path.islink(path) or
                            protected and (candidate==wave or candidate.startswith(wave+os.sep)))
            yield eligible
        finally:
            if handle:
                handle.close()


def _prune_cache(limit, subdir=None):
    root=cache_root()
    tree=cache_dir(subdir) if subdir else root
    if os.path.commonpath((os.path.realpath(tree),os.path.realpath(root)))!=os.path.realpath(root):
        return 0,0
    entries=[]
    total=0
    for folder,dirs,files in os.walk(tree):
        dirs[:]=[d for d in dirs if not os.path.islink(os.path.join(folder,d)) and not
                 getattr(os.path,"isjunction",lambda x:False)(os.path.join(folder,d))]
        for name in files:
            path=os.path.join(folder,name)
            try:
                st=os.stat(path,follow_symlinks=False)
            except OSError:
                continue
            total+=st.st_size
            entries.append((max(st.st_mtime_ns,st.st_atime_ns),path,st))
    freed=removed=0
    if limit is not None and total<=limit:
        return 0,0
    with _eligible_cache(root) as eligible:
        for _,path,st in sorted(entries):
            if limit is not None and total-freed<=limit:
                break
            if not eligible(path):
                continue
            try:
                current=os.stat(path,follow_symlinks=False)
                if (st.st_ino,st.st_size,st.st_mtime_ns)!=(current.st_ino,current.st_size,current.st_mtime_ns):
                    continue
                os.remove(path)
                freed+=st.st_size
                removed+=1
            except OSError:
                continue
    return freed,removed


def enforce_cache_limit(limit_mb: int) -> tuple[int, int]:
    return _prune_cache(max(0,int(limit_mb))*1024*1024)


def clear_cache(subdir: str | None = None) -> tuple[int, int]:
    return _prune_cache(None,subdir)


def resolve_orca_dir() -> str:
    """规范解析 ORCA 目录：优先 orca_dir，自动兼容历史别名 orca_exe / orca_path 并回迁至 orca_dir。"""
    for key in ("orca_dir", "orca_exe", "orca_path"):
        val = str(get(key, "") or "").strip()
        if not val:
            continue
        cand = os.path.dirname(val) if os.path.isfile(val) else val
        if os.path.isdir(cand):
            if key != "orca_dir":
                set("orca_dir", cand)
            return cand
    return ""


def reset_defaults(preserve_keys: tuple[str, ...] = ("last_dir",)) -> None:
    """将用户设置重置为默认值（可保留指定键如上次打开目录）。"""
    kept = {}
    for k in (*preserve_keys, "startup_preferences_seen", "editor_toolbar_confirmed"):
        v = get(k, None)
        if v is not None:
            kept[k] = v
    fresh = dict(_DEFAULTS)
    fresh["defaults_rev"] = _DEFAULTS_REV
    fresh.update(kept)
    _write_data(fresh)
