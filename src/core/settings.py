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
    "window_width": 1000,          # 默认启动主窗口宽度 (px，较旧版 1248 缩小约五分之一)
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
    "wsl_orca_dir": "",            # WSL / Linux 子系统内 ORCA 目录（如 /opt/orca）
    "nbo_exe_path": "",            # 外部 NBO 可执行程序路径（可选）
    "auto_molden": "molden",
    "default_nprocs": 16,
    "default_maxcore_mb": 1500,
    "orbital_classic_preset": "semi_red_blue",
    "orbital_quality": "medium",
    "mouse_invert_zoom": False,
    "mouse_zoom_speed": 1.0,
    "export_format": "png",        # png | tiff | jpg | bmp
    "export_resolution": "2400x1800",
    "export_transparent": False,
    "export_ssaa": True,
    "export_dir": "",
    "cache_limit_mb": 20480,       # 20 GB
}

_PATH = None


def _path() -> str:
    global _PATH
    if _PATH is None:
        base = os.environ.get("LOCALAPPDATA", tempfile.gettempdir())
        folder = os.path.join(base, "OrcaView")
        os.makedirs(folder, exist_ok=True)
        _PATH = os.path.join(folder, "settings.json")
    return _PATH


def cache_dir(*parts: str) -> str:
    """集中式缓存目录：%LOCALAPPDATA%/OrcaView/cache/<parts>/，自动建目录。

    所有大块缓存（解析分片 JSON、轨道网格 .npz 等）统一归置于此，
    不再污染被打开文件所在的目录。
    """
    base = os.environ.get("LOCALAPPDATA", tempfile.gettempdir())
    d = os.path.join(base, "OrcaView", "cache", *parts)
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


def _load_data() -> dict:
    p = _path()
    try:
        st = os.stat(p)
        key = (p, st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _CACHE["key"] == key and isinstance(_CACHE["data"], dict):
        return dict(_CACHE["data"])
    try:
        with open(p, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError:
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


def set(key: str, value) -> None:  # noqa: A001 —— 对外 API 就叫 set
    """写一个设置（立即原子落盘）。"""
    data = _load_data()
    data[key] = value
    data["defaults_rev"] = _DEFAULTS_REV
    _write_data(data)   # 设置写不进去不致命，静默


def data_root() -> str:
    """返回应用数据根目录（%LOCALAPPDATA%/OrcaView）。"""
    return os.path.dirname(_path())


def cache_root() -> str:
    """返回集中缓存根目录（%LOCALAPPDATA%/OrcaView/cache）。"""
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


def enforce_cache_limit(limit_mb: int) -> tuple[int, int]:
    """按「最久未使用优先」删除缓存文件，使缓存总量不超过上限，返回 (释放字节, 删除文件数)。"""
    root = cache_root()
    entries = []
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            fp = os.path.join(dirpath, fn)
            try:
                st = os.stat(fp)
            except OSError:
                continue
            total += st.st_size
            entries.append((max(st.st_atime, st.st_mtime), st.st_size, fp))
    limit = max(0, int(limit_mb)) * 1024 * 1024
    freed = removed = 0
    if total <= limit:
        return 0, 0
    for _t, size, fp in sorted(entries):
        if total - freed <= limit:
            break
        try:
            os.remove(fp)
            freed += size
            removed += 1
        except OSError:
            continue
    return freed, removed


def clear_cache(subdir: str | None = None) -> tuple[int, int]:
    """安全清理缓存目录中的衍生缓存文件（绝不触碰 settings.json），返回 (freed_bytes, removed_files)。"""
    import shutil

    root = cache_dir(subdir) if subdir else cache_root()
    freed_bytes = 0
    removed_files = 0
    if not os.path.isdir(root):
        return 0, 0
    for entry in os.scandir(root):
        try:
            if entry.is_file(follow_symlinks=False):
                sz = entry.stat(follow_symlinks=False).st_size
                os.remove(entry.path)
                freed_bytes += sz
                removed_files += 1
            elif entry.is_dir(follow_symlinks=False):
                for dp, _dn, fns in os.walk(entry.path):
                    for fn in fns:
                        try:
                            freed_bytes += os.path.getsize(os.path.join(dp, fn))
                            removed_files += 1
                        except OSError:
                            pass
                shutil.rmtree(entry.path, ignore_errors=True)
        except OSError:
            pass
    return freed_bytes, removed_files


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
    for k in preserve_keys:
        v = get(k, None)
        if v is not None:
            kept[k] = v
    fresh = dict(_DEFAULTS)
    fresh["defaults_rev"] = _DEFAULTS_REV
    fresh.update(kept)
    _write_data(fresh)
