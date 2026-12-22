# -*- coding: utf-8 -*-
"""core.orca_discovery —— 跨平台多版本 ORCA 自动发现引擎（Windows / Linux / WSL，零 Qt 依赖）。

设计要点：
1. 统一识别本机（Windows / Linux / macOS）与 WSL 发行版中的全部 ORCA 安装目录与版本号；
2. 识别并跳过诸如 `~/Apps/bin/orca` 一类的多版本提示/包装 Shell 脚本（含 `#!` 且无配套工具），
   同时解析脚本内引用的安装根目录以发现真实 ORCA 安装目录；
3. 在 Linux/WSL 非交互式启动（如桌面图标或 WSLg）下额外读取 `~/.bashrc`、`~/.profile`、`~/.zshrc`
   中的 `PATH` 与 `ORCA_*` 声明，避免因 `.bashrc` 非交互提前返回导致漏检；
4. 在 WSL 内部运行时优先原生 Linux ORCA（`env="local"`），同时将挂载盘上的 Windows ORCA 标为
   `env="windows_mnt"` 作为次级候选项；在 Windows 上自动枚举 WSL 发行版中的全部 ORCA 版本。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from . import settings

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_ENV_KEYS = ("ORCA_DIR", "ORCA_HOME", "ORCA_PATH", "ORCA_ROOT", "ORCA_BIN")
_COMPANION_STEMS = ("orca_2mkl", "orca_plot", "orca_scf", "orca_gtoint", "orca_mapspc")
_SHELL_RC_FILES = (".bashrc", ".bash_profile", ".profile", ".zshrc")
_WSL_SKIP_DISTROS = frozenset({"docker-desktop", "docker-desktop-data"})

# 匹配目录名中的 ORCA 版本：ORCA_7.0.0 / orca-6.1.1 / orca_6_0_1_linux_x86-64 / orca611 / orca700g
_VER_SEP_RE = re.compile(r"orca[\s._-]*v?(\d+)[._](\d+)(?:[._](\d+))?", re.IGNORECASE)
_VER_COMPACT_RE = re.compile(r"orca[\s._-]*v?([2-9])(\d)(\d)(?![0-9])", re.IGNORECASE)
_VER_MAJOR_RE = re.compile(r"orca[\s._-]*v?([2-9])(?![0-9])", re.IGNORECASE)
_RC_PATH_RE = re.compile(r"""(?:^|[;\s])(?:export\s+)?(PATH|ORCA_DIR|ORCA_HOME|ORCA_PATH|ORCA_ROOT|ORCA_BIN)\s*=\s*["']?([^"'\r\n#]+)["']?""")
_WRAPPER_DIR_RE = re.compile(r"""(?:/[A-Za-z0-9._+-]+){2,6}""")


@dataclass(frozen=True)
class OrcaInstallation:
    path: str
    version: str = ""
    env: str = "local"         # "local" | "wsl" | "windows_mnt"
    distro: str = ""           # WSL 发行版名称（Windows 侧探测 WSL 时填充）
    has_orca: bool = False
    has_2mkl: bool = False
    has_plot: bool = False
    source: str = ""           # "settings" | "env" | "path" | "shell_rc" | "scan" | "wsl"
    variant: str = ""          # 目录短名，区分同版本多构建（如 orca700 vs orca700g）

    def payload(self) -> dict:
        return asdict(self)

    @classmethod
    def load(cls, data: object) -> OrcaInstallation | None:
        if not isinstance(data, dict):
            return None
        path = str(data.get("path") or "").strip()
        if not path:
            return None
        env = str(data.get("env") or "local").strip()
        if env not in ("local", "wsl", "windows_mnt"):
            env = "local"
        return cls(
            path=path,
            version=str(data.get("version") or "").strip(),
            env=env,
            distro=str(data.get("distro") or "").strip(),
            has_orca=bool(data.get("has_orca", False)),
            has_2mkl=bool(data.get("has_2mkl", False)),
            has_plot=bool(data.get("has_plot", False)),
            source=str(data.get("source") or "").strip(),
            variant=str(data.get("variant") or "").strip(),
        )

    def display_label(self, *, english: bool = False) -> str:
        from .i18n import tr
        ver_str = f"ORCA {self.version}" if self.version else "ORCA"
        norm_p = self.path.replace("\\", "/").rstrip("/")
        base = norm_p.rsplit("/", 1)[-1] if norm_p else ""
        var_part = f" · {self.variant or base}" if (self.variant or base) else ""
        if self.env == "wsl":
            env_tag = f"WSL: {self.distro}" if self.distro else "WSL"
        elif self.env == "windows_mnt":
            env_tag = "Windows mount" if english else tr("Windows 挂载")
        else:
            env_tag = "Local" if english else tr("本机")
        return f"{ver_str} [{env_tag}{var_part}] — {self.path}"


def is_running_in_wsl() -> bool:
    """判断当前进程是否运行在 WSL Linux 子系统内。"""
    if sys.platform != "linux":
        return False
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    try:
        proc_ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
        return "microsoft" in proc_ver or "wsl" in proc_ver
    except OSError:
        return False


def version_key(version: str) -> tuple[int, int, int]:
    """将版本串转为可排序三元组，未知版本返回 (0, 0, 0)。"""
    nums = re.findall(r"\d+", str(version or ""))
    if not nums:
        return (0, 0, 0)
    parts = [int(n) for n in nums[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def infer_orca_version(path: str) -> tuple[str, str]:
    """从目录路径推断 (语义版本号, 变体短名)。例：'/home/u/Apps/orca700g' -> ('7.0.0', 'orca700g')。"""
    p = str(path or "").strip().replace("\\", "/").rstrip("/")
    if not p:
        return "", ""
    parts = [seg for seg in p.split("/") if seg]
    base = parts[-1] if parts else ""
    parent = parts[-2] if len(parts) >= 2 else ""
    targets = [base] if base.lower() != "bin" else [parent, base]
    variant = parent if base.lower() == "bin" and parent else base
    for name in targets:
        m = _VER_SEP_RE.search(name)
        if m:
            maj, mn, pat = m.group(1), m.group(2), m.group(3) or "0"
            return f"{int(maj)}.{int(mn)}.{int(pat)}", variant
        m = _VER_COMPACT_RE.search(name)
        if m:
            return f"{int(m.group(1))}.{int(m.group(2))}.{int(m.group(3))}", variant
        m = _VER_MAJOR_RE.search(name)
        if m:
            return f"{int(m.group(1))}.0.0", variant
    return "", variant


def _is_shebang_script(file_path: str) -> bool:
    """判断文件是否以 `#!` 开头（Shell/Python 包装脚本，非原生 ORCA 二进制）。"""
    try:
        with open(file_path, "rb") as fh:
            return fh.read(2) == b"#!"
    except OSError:
        return False


def _extract_wrapper_dirs(script_path: str) -> list[str]:
    """从 ORCA 包装脚本中只读提取引用的真实安装根目录候选（最多读取前 16 KiB）。"""
    out: list[str] = []
    try:
        raw = Path(script_path).read_bytes()[:16384].decode("utf-8", errors="ignore")
    except OSError:
        return out
    seen: set[str] = set()
    for m in _WRAPPER_DIR_RE.finditer(raw):
        cand = m.group(0).rstrip("/")
        if cand in seen or cand.startswith(("/usr/bin", "/bin/", "/dev/", "/proc/", "/tmp")):
            continue
        seen.add(cand)
        if os.path.isdir(cand):
            out.append(cand)
    return out


def _exe_candidates(directory: str, stem: str, *, allow_win_on_posix: bool = False) -> list[str]:
    if os.name == "nt":
        names = (f"{stem}.exe", stem)
    elif allow_win_on_posix:
        names = (stem, f"{stem}.exe")
    else:
        names = (stem,)
    return [os.path.join(directory, n) for n in names]


def _find_tool_file(directory: str, stem: str, *, allow_win_on_posix: bool = False) -> str:
    for cand in _exe_candidates(directory, stem, allow_win_on_posix=allow_win_on_posix):
        if os.path.isfile(cand):
            return cand
    return ""


def probe_orca_dir(directory: str, *, allow_win_on_posix: bool = False) -> dict[str, bool]:
    """检测目录中是否存在真实的 orca / orca_2mkl / orca_plot 程序。

    自动过滤只有 `#!` 帮助/路由包装脚本而无任何 ORCA 配套二进制的目录（如 `~/Apps/bin`）。
    """
    d = str(directory or "").strip()
    if not d or not os.path.isdir(d):
        return {"orca": False, "orca_2mkl": False, "orca_plot": False}

    orca_fp = _find_tool_file(d, "orca", allow_win_on_posix=allow_win_on_posix)
    mkl_fp = _find_tool_file(d, "orca_2mkl", allow_win_on_posix=allow_win_on_posix)
    plot_fp = _find_tool_file(d, "orca_plot", allow_win_on_posix=allow_win_on_posix)

    has_companion = bool(mkl_fp or plot_fp) or any(
        bool(_find_tool_file(d, st, allow_win_on_posix=allow_win_on_posix))
        for st in _COMPANION_STEMS[2:]
    )
    has_orca = bool(orca_fp)
    if has_orca and not has_companion and _is_shebang_script(orca_fp):
        has_orca = False
    return {
        "orca": has_orca,
        "orca_2mkl": bool(mkl_fp),
        "orca_plot": bool(plot_fp),
    }


def _canonical_dir(path: str) -> str:
    try:
        real = os.path.realpath(path)
    except OSError:
        real = os.path.abspath(path)
    return os.path.normcase(real.rstrip("/\\"))


def _is_windows_mount_path(path: str) -> bool:
    if sys.platform != "linux":
        return False
    norm = path.replace("\\", "/")
    return bool(re.match(r"^/mnt/[a-zA-Z](/|$)", norm))


def _windows_fixed_drives() -> list[str]:
    if os.name != "nt":
        return []
    drives: list[str] = []
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        mask = kernel32.GetLogicalDrives()
        for idx in range(26):
            if mask & (1 << idx):
                root = f"{chr(ord('A') + idx)}:\\"
                if kernel32.GetDriveTypeW(root) == 3:  # DRIVE_FIXED
                    drives.append(root)
    except Exception:  # noqa: BLE001
        drives = [f"{ch}:\\" for ch in ("C", "D", "E", "F") if os.path.isdir(f"{ch}:\\")]
    return drives


def _parse_shell_rc_paths(home: Path) -> list[str]:
    """只读扫描 Linux/macOS Shell 初始化脚本中的 PATH 与 ORCA_* 路径声明。"""
    found: list[str] = []
    seen: set[str] = set()
    home_str = str(home)
    for rc_name in _SHELL_RC_FILES:
        rc = home / rc_name
        if not rc.is_file():
            continue
        try:
            text = rc.read_text(encoding="utf-8", errors="ignore")[:65536]
        except OSError:
            continue
        for match in _RC_PATH_RE.finditer(text):
            var_name, raw_val = match.group(1), match.group(2).strip()
            expanded = raw_val.replace("$HOME", home_str).replace("${HOME}", home_str)
            pieces = expanded.split(":") if var_name == "PATH" else [expanded]
            for piece in pieces:
                p = piece.strip().strip("\"'")
                if not p or p.startswith("$"):
                    continue
                p = os.path.expanduser(p)
                if p not in seen and os.path.isdir(p):
                    seen.add(p)
                    found.append(p)
    return found


def _scan_orca_children(root: str, *, depth: int = 2) -> list[str]:
    """扫描目录中名称含 orca 的子目录（受控深度，跳过隐藏目录与符号链接循环）。"""
    results: list[str] = []
    if not root or not os.path.isdir(root):
        return results

    def _walk(cur: str, rem: int) -> None:
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if name.startswith(".") and name.lower() not in (".local",):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=True)
            except OSError:
                continue
            if not is_dir:
                continue
            low = name.lower()
            if "orca" in low and "view" not in low:
                results.append(entry.path)
                sub_bin = os.path.join(entry.path, "bin")
                if os.path.isdir(sub_bin):
                    results.append(sub_bin)
                if rem > 1:
                    _walk(entry.path, rem - 1)
            elif rem > 1 and low in ("apps", "software", "programs", "chem", "quantchem", "opt", "local", "bin"):
                _walk(entry.path, rem - 1)

    _walk(root, max(1, depth))
    return results


def _decode_wsl_list(raw: bytes) -> list[str]:
    """解码 `wsl.exe -l -q` 输出（Windows 上常为 UTF-16LE，兼容 UTF-8）。"""
    if not raw:
        return []
    if b"\x00" in raw:
        text = raw.decode("utf-16-le", errors="ignore")
    else:
        text = raw.decode("utf-8", errors="ignore")
    distros: list[str] = []
    for line in text.replace("\ufeff", "").splitlines():
        name = line.strip().lstrip("*").strip()
        if not name or name.lower() in _WSL_SKIP_DISTROS:
            continue
        if re.fullmatch(r"[\w .-]+", name):
            distros.append(name)
    return distros


def list_wsl_distros() -> list[str]:
    """Windows 侧列出已安装的可用 WSL 发行版名称列表。"""
    if os.name != "nt" or not shutil.which("wsl.exe"):
        return []
    try:
        proc = subprocess.run(
            ["wsl.exe", "-l", "-q"],
            capture_output=True,
            timeout=3.0,
            creationflags=_NO_WIN,
            check=False,
        )
        if proc.returncode != 0:
            return []
        return _decode_wsl_list(proc.stdout or b"")
    except Exception:  # noqa: BLE001
        return []


_WSL_PROBE_SCRIPT = r"""
emit_dir() {
  d="$1"
  [ -d "$d" ] || return 0
  ho=0; hm=0; hp=0
  [ -f "$d/orca_2mkl" ] && hm=1
  [ -f "$d/orca_plot" ] && hp=1
  if [ -f "$d/orca" ]; then
    if [ "$hm" = "1" ] || [ "$hp" = "1" ] || [ -f "$d/orca_scf" ]; then
      ho=1
    else
      head -c 2 "$d/orca" 2>/dev/null | grep -q '^#!' || ho=1
    fi
  fi
  if [ "$ho" = "1" ] || [ "$hm" = "1" ]; then
    printf '%s|%s|%s|%s\n' "$d" "$ho" "$hm" "$hp"
  fi
}

for p in $(printf '%s' "$ORCA_DIR:$ORCA_HOME:$ORCA_PATH:$PATH" | tr ':' '\n'); do
  case "$p" in /mnt/[a-zA-Z]/*|"") continue ;; esac
  emit_dir "$p"
done

for base in "$HOME" "$HOME/Apps" "$HOME/apps" "$HOME/Software" "$HOME/software" "$HOME/opt" "$HOME/.local" /opt /usr/local /software; do
  [ -d "$base" ] || continue
  for d in "$base"/*[oO][rR][cC][aA]* "$base"/*[oO][rR][cC][aA]*/bin; do
    [ -d "$d" ] || continue
    case "$d" in *[Vv][Ii][Ee][Ww]*) continue ;; esac
    emit_dir "$d"
  done
done
"""


def discover_wsl_installations(*, distros: list[str] | None = None, timeout: float = 4.0) -> list[OrcaInstallation]:
    """Windows 侧自动枚举全部 WSL 发行版中的所有 ORCA 安装版本。"""
    if os.name != "nt" or not shutil.which("wsl.exe"):
        return []
    targets = list(distros) if distros is not None else list_wsl_distros()
    if not targets:
        targets = [""]

    found: dict[tuple[str, str], OrcaInstallation] = {}
    for distro in targets[:4]:
        cmd = ["wsl.exe"]
        if distro:
            cmd.extend(["-d", distro])
        cmd.extend(["-e", "sh", "-c", _WSL_PROBE_SCRIPT])
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_NO_WIN,
                check=False,
            )
        except Exception:  # noqa: BLE001
            continue
        if proc.returncode != 0:
            continue
        for raw in (proc.stdout or "").splitlines():
            parts = raw.strip().split("|")
            if len(parts) != 4:
                continue
            dpath, ho, hm, hp = parts[0].strip(), parts[1] == "1", parts[2] == "1", parts[3] == "1"
            if not dpath.startswith("/") or not (ho or hm):
                continue
            key = (distro, dpath.rstrip("/"))
            if key in found:
                continue
            ver, variant = infer_orca_version(dpath)
            found[key] = OrcaInstallation(
                path=dpath.rstrip("/"),
                version=ver,
                env="wsl",
                distro=distro,
                has_orca=ho,
                has_2mkl=hm,
                has_plot=hp,
                source="wsl",
                variant=variant,
            )
    return sort_installations(list(found.values()))


def sort_installations(items: list[OrcaInstallation]) -> list[OrcaInstallation]:
    """排序规则：本机优先 → WSL → Windows 挂载；完整套件优先；版本号从高到低。"""
    env_rank = {"local": 0, "wsl": 1, "windows_mnt": 2}
    return sorted(
        items,
        key=lambda it: (
            env_rank.get(it.env, 9),
            0 if (it.has_orca and it.has_2mkl) else (1 if it.has_orca else 2),
            tuple(-x for x in version_key(it.version)),
            it.path.lower(),
        ),
    )


def discover_orca_installations(
    *,
    include_wsl: bool = True,
    include_windows_mnt: bool = True,
    extra_roots: list[str] | None = None,
) -> list[OrcaInstallation]:
    """全面发现本机（以及 WSL）中所有可用的 ORCA 版本目录，按优先级与版本号去重排序。"""
    in_wsl = is_running_in_wsl()
    results: dict[tuple[str, str, str], OrcaInstallation] = {}

    def _register(path: str, source: str, *, allow_win_on_posix: bool = False) -> None:
        raw = str(path or "").strip()
        if not raw:
            return
        if os.path.isfile(raw):
            raw = os.path.dirname(raw)
        if not os.path.isdir(raw):
            return
        is_win_mnt = _is_windows_mount_path(raw)
        if is_win_mnt and not include_windows_mnt:
            return
        allow_win = allow_win_on_posix or is_win_mnt
        status = probe_orca_dir(raw, allow_win_on_posix=allow_win)
        if not (status["orca"] or status["orca_2mkl"]):
            # 若命中包装脚本目录，顺着脚本里的根目录线索继续查找真实 ORCA 目录
            wrapper = _find_tool_file(raw, "orca", allow_win_on_posix=False)
            if wrapper and _is_shebang_script(wrapper):
                for hinted in _extract_wrapper_dirs(wrapper):
                    for sub in _scan_orca_children(hinted, depth=2):
                        _register(sub, "shell_rc")
            return
        canon = _canonical_dir(raw)
        env_kind = "windows_mnt" if is_win_mnt else "local"
        key = (env_kind, "", canon)
        if key in results:
            return
        ver, variant = infer_orca_version(raw)
        results[key] = OrcaInstallation(
            path=os.path.abspath(raw),
            version=ver,
            env=env_kind,
            distro="",
            has_orca=status["orca"],
            has_2mkl=status["orca_2mkl"],
            has_plot=status["orca_plot"],
            source=source,
            variant=variant,
        )

    # 1. 已保存设置与历史记录
    saved_dir = settings.resolve_orca_dir()
    if saved_dir:
        _register(saved_dir, "settings", allow_win_on_posix=in_wsl)
    for rec in settings.get("orca_installations", []) or []:
        inst = OrcaInstallation.load(rec)
        if inst and inst.env in ("local", "windows_mnt"):
            _register(inst.path, "settings", allow_win_on_posix=in_wsl)
    for rec in settings.get("wave_tools", []) or []:
        if isinstance(rec, dict) and rec.get("mode") == "local" and rec.get("path"):
            _register(str(rec["path"]), "settings", allow_win_on_posix=in_wsl)

    # 2. 环境变量
    for env_key in _ENV_KEYS:
        val = str(os.environ.get(env_key, "") or "").strip()
        if not val:
            continue
        for piece in val.split(os.pathsep):
            _register(piece, "env", allow_win_on_posix=in_wsl)

    # 3. 当前 PATH 与 which（自动展开符号链接和包装脚本）
    for cmd in ("orca", "orca_2mkl"):
        found = shutil.which(cmd)
        if found:
            _register(os.path.dirname(os.path.abspath(found)), "path", allow_win_on_posix=in_wsl)
            try:
                resolved = os.path.realpath(found)
                if resolved != found:
                    _register(os.path.dirname(resolved), "path", allow_win_on_posix=in_wsl)
            except OSError:
                pass
    for entry in (os.environ.get("PATH") or "").split(os.pathsep):
        if entry and "orca" in entry.lower() and "view" not in entry.lower():
            _register(entry, "path", allow_win_on_posix=in_wsl)

    # 4. 平台常规目录 + Linux/WSL Shell RC 扫描
    home = Path.home()
    scan_roots: list[str] = list(extra_roots or [])
    if os.name == "nt":
        for drv in _windows_fixed_drives():
            scan_roots.append(drv)
            for sub in ("Apps", "Program Files", "Program Files (x86)", "Software", "Chem", "QuantChem", "Programs"):
                cand = os.path.join(drv, sub)
                if os.path.isdir(cand):
                    scan_roots.append(cand)
        for sub in (str(home), str(home / "Apps"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            if sub and os.path.isdir(sub):
                scan_roots.append(sub)
    else:
        for rc_dir in _parse_shell_rc_paths(home):
            _register(rc_dir, "shell_rc")
        for sub in (
            str(home),
            str(home / "Apps"),
            str(home / "apps"),
            str(home / "Software"),
            str(home / "software"),
            str(home / "Programs"),
            str(home / "opt"),
            str(home / "local"),
            str(home / ".local"),
            str(home / ".local" / "opt"),
            "/opt",
            "/usr/local",
            "/usr/local/apps",
            "/usr/local/software",
            "/software",
            "/apps",
        ):
            if os.path.isdir(sub):
                scan_roots.append(sub)
        if in_wsl and include_windows_mnt:
            for drv in ("c", "d", "e", "f"):
                base = f"/mnt/{drv}"
                if not os.path.isdir(base):
                    continue
                for sub in ("", "Apps", "Program Files", "Software"):
                    cand = os.path.join(base, sub) if sub else base
                    if os.path.isdir(cand):
                        scan_roots.append(cand)

    visited_roots: set[str] = set()
    for root in scan_roots:
        norm = _canonical_dir(root)
        if norm in visited_roots:
            continue
        visited_roots.add(norm)
        for cand in _scan_orca_children(root, depth=2):
            _register(cand, "scan", allow_win_on_posix=in_wsl)

    # 5. Windows 侧自动探测 WSL 发行版中的多版本 ORCA
    if include_wsl and os.name == "nt":
        saved_wsl = str(settings.get("wsl_orca_dir", "") or "").strip().rstrip("/")
        saved_distro = str(settings.get("wsl_distro", "") or "").strip()
        wsl_found = discover_wsl_installations()
        for inst in wsl_found:
            results[("wsl", inst.distro, inst.path)] = inst
        if saved_wsl.startswith("/") and not any(
            k[0] == "wsl" and k[2] == saved_wsl for k in results
        ):
            ver, variant = infer_orca_version(saved_wsl)
            results[("wsl", saved_distro, saved_wsl)] = OrcaInstallation(
                path=saved_wsl,
                version=ver,
                env="wsl",
                distro=saved_distro,
                has_orca=True,
                has_2mkl=True,
                has_plot=False,
                source="settings",
                variant=variant,
            )

    return sort_installations(list(results.values()))


def detect_best_orca_dir(*, prefer_local: bool = True) -> str:
    """返回最佳本机 ORCA 目录（优先已配置的有效目录，否则取发现列表中最高版本）。"""
    saved = settings.resolve_orca_dir()
    if saved and probe_orca_dir(saved, allow_win_on_posix=is_running_in_wsl())["orca"]:
        return saved
    found = discover_orca_installations(include_wsl=not prefer_local, include_windows_mnt=True)
    for inst in found:
        if inst.has_orca and (not prefer_local or inst.env != "wsl"):
            return inst.path
    for inst in found:
        if inst.has_2mkl and (not prefer_local or inst.env != "wsl"):
            return inst.path
    return ""


def find_best_orca_exe() -> str | None:
    """定位最佳本机 `orca` / `orca.exe` 绝对路径。"""
    d = detect_best_orca_dir(prefer_local=True)
    if not d:
        return None
    exe = _find_tool_file(d, "orca", allow_win_on_posix=is_running_in_wsl() or _is_windows_mount_path(d))
    return exe or None


def detect_best_wsl_orca() -> tuple[str, str]:
    """Windows 侧返回最佳 WSL ORCA 的 (linux_dir, distro)；未找到返回 ('', '')。"""
    saved = str(settings.get("wsl_orca_dir", "") or "").strip().rstrip("/")
    saved_distro = str(settings.get("wsl_distro", "") or "").strip()
    if saved.startswith("/"):
        return saved, saved_distro
    found = discover_wsl_installations()
    for inst in found:
        if inst.has_orca or inst.has_2mkl:
            return inst.path, inst.distro
    return "", ""


def match_orca_2mkl_for_version(
    version: str,
    installations: list[OrcaInstallation] | None = None,
) -> OrcaInstallation | None:
    """根据计算输出版本号（如 '6.1.1' 或 '5.0.4'）匹配最合适的已安装 ORCA（含 orca_2mkl）。"""
    items = installations if installations is not None else discover_orca_installations(include_wsl=True)
    usable = [it for it in items if it.has_2mkl]
    if not usable:
        return None
    want = version_key(version)
    if want == (0, 0, 0):
        return usable[0]
    exact = [it for it in usable if version_key(it.version) == want]
    if exact:
        return exact[0]
    same_minor = [it for it in usable if version_key(it.version)[:2] == want[:2]]
    if same_minor:
        return same_minor[0]
    same_major = [it for it in usable if version_key(it.version)[0] == want[0]]
    if same_major:
        return same_major[0]
    return None
