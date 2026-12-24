# -*- coding: utf-8 -*-
"""app.setup_wizard —— ORCA View 交互式安装向导（类 Windows 11 初始化风格）。

向导流程（共 5 步）：
1. 法律免责与开源协议（滚动至底部解锁勾选框 + 开源性质二选一确认题）；
2. 安装路径（默认 C:\\Program Files\\ORCA View）与快捷方式 / PATH 选项；
3. ORCA 路径、SSH 集群监控与默认计算资源（可选，可暂时跳过）；
4. 文件类型默认关联（列出全部支持的量子化学与分子结构格式，写入 HKCU 用户类）；
5. 安装进度、自动提权复制（若目标目录需管理员权限）、卸载入口注册与启动。
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from app.splash import (
    DEVELOPERS,
    EMAIL_GUAN,
    EMAIL_HAN,
    LEGAL_AGREEMENT_TEXT,
    REPO_DISPLAY,
    REPO_URL,
    _draw_logo_pixmap,
    _read_license_name_fast,
)
from app import theme
from app.theme import app_icon
from core import get_version, settings, ui_tokens as T
from core.i18n import attach_retranslator, get_language, set_language, tr
from core.tasks import run_in_background
from shiboken6 import isValid

__version__ = get_version()

# 支持关联的全部文件扩展名（后缀, 简体描述, 默认是否勾选）
def _file_associations():
    return (
        (".out", tr("ORCA 计算输出文件"), True),
        (".inp", tr("ORCA 计算输入文件"), True),
        (".xyz", tr("XYZ 分子坐标与轨迹"), True),
        (".molden", tr("Molden 分子轨道文件"), True),
        (".cube", tr("Cube 电子密度 / ESP 格点"), True),
        (".gbw", tr("ORCA 波函数二进制文件"), True),
        (".hess", tr("ORCA 解析 Hessian 频率文件"), True),
        (".com", tr("量子化学输入文件"), True),
        (".log", tr("量子化学计算输出日志"), True),
        (".trj", tr("分子动力学 / 优化轨迹"), True),
        (".opt", tr("几何优化轨迹文件"), True),
        (".engrad", tr("能量与梯度文件"), True),
        (".cif", tr("CIF 晶体结构文件"), True),
        (".mol", tr("MDL Mol 结构文件"), True),
        (".sdf", tr("SDF 多分子结构文件"), True),
        (".pdb", tr("PDB 生物大分子结构"), False),
    )


SUPPORTED_FILE_ASSOCS = _file_associations()

_PROG_ID = "ORCAView.Document"
_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def default_install_dir() -> str:
    """默认安装目录：C:\\Program Files\\ORCA View。"""
    pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
    return os.path.join(pf, "ORCA View")


def detect_orca_installation() -> str:
    """无模块依赖地自动探测本机 ORCA 安装目录（支持多版本智能发现）。"""
    from core.orca_discovery import detect_best_orca_dir
    return detect_best_orca_dir(prefer_local=True)


def detect_wsl_orca_installation() -> str:
    """无阻塞探测 WSL 子系统中常见的 ORCA 安装目录（支持多发行版多版本，未安装或超时返回空串）。"""
    from core.orca_discovery import detect_best_wsl_orca
    wsl_dir, _distro = detect_best_wsl_orca()
    return wsl_dir


def _agreement_text():
    if get_language() != "en_US":
        return LEGAL_AGREEMENT_TEXT
    return f"""I. Free and open-source software
1. OrcaView is a free, noncommercial, open-source desktop project jointly founded and maintained by quantum chemistry enthusiasts Mengyang Han (@WilliamWhite080808, Tsinghua University) and Haozong Guan (@supereigen, Guizhou University). The source is available at {REPO_URL}.
2. The source and binaries are available under the MIT License. Individuals, universities, research institutions and businesses may download, install, use, study and develop the software without license or subscription fees, subject to the MIT License and third-party component licenses. Institutional names identify the authors only and imply no institutional position or endorsement.

II. Independence from ORCA
1. OrcaView is an independent third-party visualization and analysis tool. It has no affiliation, agency, authorization, sponsorship, joint development, commercial partnership or official endorsement involving FACCTs GmbH, the Max Planck Institute for Coal Research (MPI-KOFO) or the ORCA development team.
2. References to ORCA and related file formats describe compatible quantum chemistry input and output formats. All trademarks, copyrights and other intellectual property belong to their respective owners.
3. OrcaView does not include, bundle or distribute ORCA executables (orca, orca_2mkl, orca_plot and others), libraries, proprietary basis data or other restricted ORCA files. To run calculations or convert wavefunctions, users must register and obtain ORCA through its official channels and comply with the ORCA end user license agreement.

III. Scientific accuracy and limitation of liability
1. The software and all visualization, modeling, spectrum fitting, orbital, electrostatic surface and thermochemical results are provided as is, without any express or implied warranty, including merchantability, fitness for a particular purpose or freedom from defects.
2. Quantum chemistry and scientific publication require high numerical accuracy. Independently verify all research data, figures, coordinates and thermochemical quantities against original outputs and authoritative computational software before use or presentation.
3. To the fullest extent permitted by applicable law, developers and contributors assume no liability in contract, tort (including negligence) or otherwise for any direct, indirect, incidental, special or consequential losses from use or inability to use this software, including data loss, interrupted calculations, equipment failures and academic or commercial losses.

IV. Intellectual property, privacy and rights concerns
1. This local desktop tool does not independently collect, upload or transmit molecular structures, calculation results or personal information to third parties.
2. Third-party open-source libraries retain their respective licenses. The installation includes THIRD_PARTY_NOTICES.md and the licenses directory.
3. If any name, icon, code, documentation or other content raises copyright, trademark, patent, other rights or compliance concerns, contact us by email or through GitHub Issues with supporting documentation. Once verified, affected material will be promptly removed, replaced or corrected.

Contact the developers
Mengyang Han (@WilliamWhite080808) — {EMAIL_HAN}
Haozong Guan (@supereigen) — {EMAIL_GUAN}
GitHub Issues — {REPO_URL}/issues"""


def _format_legal_agreement_html() -> str:
    """将法律免责声明与开源许可条款排版为清晰易读的段落富文本。"""
    import html as _html
    blocks: list[str] = []
    for raw_line in _agreement_text().splitlines():
        s = raw_line.strip()
        if not s or set(s) <= {"="}:
            continue
        esc = _html.escape(s)
        if s == LEGAL_AGREEMENT_TEXT.splitlines()[0]:
            continue
        if s.startswith(("I. ","II. ","III. ","IV. ","Contact the developers")) or s.startswith((tr("一、"), tr("二、"), tr("三、"), tr("四、"),tr("联系开发者"))):
            blocks.append(
                f"<p style='margin:10px 0 4px 0; font-size:13px; font-weight:700; color:{T.TEXT};'>{esc}</p>"
            )
        elif s[0].isdigit() and len(s) > 2 and s[1] == ".":
            blocks.append(
                f"<p style='margin:3px 0; font-size:12.5px; line-height:158%; color:{T.TEXT_2};'>{esc}</p>"
            )
        else:
            blocks.append(
                f"<p style='margin:2px 0 2px 12px; font-size:12px; line-height:152%; color:{T.TEXT_2};'>{esc}</p>"
            )
    return "".join(blocks)
def _has_orca_binary(directory: str) -> bool:
    if not directory or not os.path.isdir(directory):
        return False
    for name in ("orca.exe", "orca", "orca_2mkl.exe", "orca_2mkl"):
        if os.path.isfile(os.path.join(directory, name)):
            return True
    return False


def _orca_tool_status(directory: str) -> list[tuple[str, bool]]:
    if not directory or not os.path.isdir(directory):
        return [("orca.exe", False), ("orca_2mkl.exe", False), ("orca_plot.exe", False)]
    return [
        (name, os.path.isfile(os.path.join(directory, name)))
        for name in ("orca.exe", "orca_2mkl.exe", "orca_plot.exe")
    ]


def _resolve_payload_layout(payload_dir: str) -> tuple[Path | None, Path | None]:
    """解析待安装载荷布局，返回 ``(exe_path, internal_dir_or_flat_dir)``。

    支持两种打包布局：
    - ZIP 布局：``<payload>/ORCA-View.exe`` + ``<payload>/_internal/``；
    - SFX 布局：``<stage>/ORCA-View.exe`` 与全部运行库位于同一目录（此时 ``internal_dir == stage``）。
    """
    candidates: list[Path] = []
    if payload_dir:
        candidates.append(Path(payload_dir).resolve())
    if getattr(sys, "frozen", False):
        exe_p = Path(sys.executable).resolve()
        candidates.append(exe_p.parent)
    else:
        repo_build = Path(__file__).resolve().parents[2] / "build"
        candidates.append(repo_build)

    for base in candidates:
        if not base.is_dir():
            continue
        exe = base / "ORCA-View.exe"
        internal = base / "_internal"
        if exe.is_file() and internal.is_dir():
            return exe, internal
        if exe.is_file():
            return exe, base
    return None, None


def _dir_is_writable(target_dir: Path) -> bool:
    """探测当前进程是否可直接向目标目录（或其最近已存在父目录）写入。"""
    probe_dir = target_dir
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent
    if not probe_dir.exists():
        return False
    marker = probe_dir / f".ov_write_probe_{os.getpid()}.tmp"
    try:
        marker.write_bytes(b"ok")
        marker.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _copy_payload_files(
    exe_src: Path,
    internal_src: Path,
    install_dir: Path,
    *,
    progress_cb=None,
) -> None:
    """将主程序与运行库复制到 ``install_dir``，遇到权限不足时自动通过 UAC 提权完成复制。"""
    flat_sfx = exe_src.parent.resolve() == internal_src.resolve()
    license_src_root = exe_src.parent
    main_exe_src = exe_src
    if flat_sfx and (internal_src / "_install_main.exe").is_file():
        main_exe_src = internal_src / "_install_main.exe"

    if _dir_is_writable(install_dir):
        _copy_payload_direct(main_exe_src, internal_src, install_dir, flat_sfx, license_src_root, progress_cb)
        return

    if os.name != "nt":
        raise PermissionError(tr("当前无权写入目标安装目录：{path}").format(path=install_dir))

    if progress_cb:
        progress_cb(25, tr("目标目录位于系统程序目录，请在弹出的授权窗口中点击「是」…"))

    script_lines = [
        "$ErrorActionPreference = 'Stop'",
        f"$dest = {_ps_quote(str(install_dir))}",
        f"$destInternal = Join-Path $dest '_internal'",
        "New-Item -ItemType Directory -Force -Path $dest | Out-Null",
        "New-Item -ItemType Directory -Force -Path $destInternal | Out-Null",
        f"Copy-Item -LiteralPath {_ps_quote(str(main_exe_src))} -Destination (Join-Path $dest 'ORCA-View.exe') -Force",
    ]
    if flat_sfx:
        script_lines.append(
            f"Get-ChildItem -LiteralPath {_ps_quote(str(internal_src))} -Force | "
            "Where-Object { $_.Name -notin @('ORCA-View.exe', '_install_main.exe', '.ov_sfx_manifest') } | "
            "ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destInternal -Recurse -Force }"
        )
    else:
        script_lines.append(
            f"Get-ChildItem -LiteralPath {_ps_quote(str(internal_src))} -Force | "
            "ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destInternal -Recurse -Force }"
        )
    for extra in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        cand = license_src_root / extra
        if not cand.is_file():
            cand = internal_src / extra
        if cand.is_file():
            script_lines.append(
                f"Copy-Item -LiteralPath {_ps_quote(str(cand))} -Destination (Join-Path $dest {_ps_quote(extra)}) -Force"
            )
    ov_cmd = "@echo off\r\nstart \"\" \"%~dp0ORCA-View.exe\" %*\r\n"
    script_lines.append(
        f"[System.IO.File]::WriteAllText((Join-Path $dest 'ov.cmd'), {_ps_quote(ov_cmd)}, [System.Text.Encoding]::ASCII)"
    )

    tmp_ps1 = Path(tempfile.gettempdir()) / f"orcaview_install_{os.getpid()}.ps1"
    tmp_ps1.write_text("\r\n".join(script_lines) + "\r\n", encoding="utf-8-sig")
    try:
        rc = _run_elevated_powershell(tmp_ps1)
        if rc != 0:
            raise PermissionError(tr("管理员授权被取消或写入失败（错误码 {code}），可改选其他目录重试。").format(code=rc))
    finally:
        tmp_ps1.unlink(missing_ok=True)
    if progress_cb:
        progress_cb(72, tr("核心程序文件已就位…"))


def _copy_payload_direct(
    exe_src: Path,
    internal_src: Path,
    install_dir: Path,
    flat_sfx: bool,
    license_src_root: Path,
    progress_cb=None,
) -> None:
    install_dir.mkdir(parents=True, exist_ok=True)
    dest_internal = install_dir / "_internal"
    dest_internal.mkdir(parents=True, exist_ok=True)

    if progress_cb:
        progress_cb(18, tr("正在复制主程序 ORCA-View.exe …"))
    shutil.copy2(exe_src, install_dir / "ORCA-View.exe")

    entries = [p for p in internal_src.rglob("*") if p.is_file()]
    if flat_sfx:
        entries = [
            p for p in entries
            if p.name.lower() not in ("orca-view.exe", "_install_main.exe", ".ov_sfx_manifest")
        ]
    total = max(1, len(entries))
    for idx, src_file in enumerate(entries, start=1):
        rel = src_file.relative_to(internal_src)
        dst_file = dest_internal / rel
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)
        if progress_cb and (idx == total or idx % 20 == 0):
            pct = 20 + int(52 * idx / total)
            progress_cb(pct, tr("正在复制运行组件 ({done}/{total})…").format(done=idx, total=total))

    for extra in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        cand = license_src_root / extra
        if not cand.is_file():
            cand = internal_src / extra
        if cand.is_file():
            shutil.copy2(cand, install_dir / extra)

    (install_dir / "ov.cmd").write_text('@echo off\r\nstart "" "%~dp0ORCA-View.exe" %*\r\n', encoding="ascii")


def _run_elevated_powershell(ps1_path: Path) -> int:
    """通过 Win32 ShellExecuteExW(runas) 启动提权 PowerShell 并等待其完成。"""
    import ctypes
    from ctypes import Structure, byref, c_int, c_void_p, c_wchar_p, sizeof
    from ctypes.wintypes import DWORD, HANDLE, HINSTANCE, HWND

    class _SHELLEXECUTEINFOW(Structure):
        _fields_ = [
            ("cbSize", DWORD),
            ("fMask", DWORD),
            ("hwnd", HWND),
            ("lpVerb", c_wchar_p),
            ("lpFile", c_wchar_p),
            ("lpParameters", c_wchar_p),
            ("lpDirectory", c_wchar_p),
            ("nShow", c_int),
            ("hInstApp", HINSTANCE),
            ("lpIDList", c_void_p),
            ("lpClass", c_wchar_p),
            ("hkeyClass", c_void_p),
            ("dwHotKey", DWORD),
            ("hIcon", HANDLE),
            ("hProcess", HANDLE),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = ctypes.c_bool
    kernel32.WaitForSingleObject.argtypes = [HANDLE, DWORD]
    kernel32.WaitForSingleObject.restype = DWORD
    kernel32.GetExitCodeProcess.argtypes = [HANDLE, ctypes.POINTER(DWORD)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_bool
    kernel32.CloseHandle.argtypes = [HANDLE]
    kernel32.CloseHandle.restype = ctypes.c_bool

    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = sizeof(_SHELLEXECUTEINFOW)
    sei.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = "powershell.exe"
    sei.lpParameters = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{ps1_path}"'
    sei.nShow = 0  # SW_HIDE
    if not shell32.ShellExecuteExW(byref(sei)):
        return int(ctypes.get_last_error() or 1)
    try:
        kernel32.WaitForSingleObject(sei.hProcess, 0xFFFFFFFF)
        code = DWORD(0)
        kernel32.GetExitCodeProcess(sei.hProcess, byref(code))
        return int(code.value)
    finally:
        if sei.hProcess:
            kernel32.CloseHandle(sei.hProcess)


def register_file_associations(exe_path: Path, extensions: list[str]) -> list[str]:
    """在 HKCU\\Software\\Classes 下为选定扩展名注册默认打开方式（零管理员依赖）。"""
    if os.name != "nt" or not extensions:
        return []
    import ctypes
    import winreg

    registered: list[str] = []
    exe_str = str(exe_path.resolve())
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{_PROG_ID}") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "OrcaView Quantum Chemistry File")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{_PROG_ID}\DefaultIcon") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe_str}",0')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{_PROG_ID}\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe_str}" "%1"')

    for ext in extensions:
        clean = ext.strip().lower()
        if not clean.startswith("."):
            clean = "." + clean
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{clean}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, _PROG_ID)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{clean}\OpenWithProgids") as k:
            winreg.SetValueEx(k, _PROG_ID, 0, winreg.REG_NONE, b"")
        registered.append(clean)

    try:
        ctypes.WinDLL("shell32").SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:  # noqa: BLE001
        pass
    return registered


def _add_to_user_path(install_dir: Path) -> None:
    if os.name != "nt":
        return
    import ctypes
    import winreg

    target = str(install_dir.resolve())
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
        try:
            cur, reg_type = winreg.QueryValueEx(k, "Path")
        except FileNotFoundError:
            cur, reg_type = "", winreg.REG_EXPAND_SZ
        parts = [p.strip() for p in str(cur).split(";") if p.strip()]
        if not any(os.path.normcase(p) == os.path.normcase(target) for p in parts):
            parts.append(target)
            winreg.SetValueEx(k, "Path", 0, reg_type, ";".join(parts))
    try:
        ctypes.WinDLL("user32").SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None)
    except Exception:  # noqa: BLE001
        pass


def _create_shortcut(lnk_path: Path, target_exe: Path, description: str) -> None:
    if os.name != "nt":
        return
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell;"
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk_path))});"
        f"$sc.TargetPath = {_ps_quote(str(target_exe))};"
        f"$sc.WorkingDirectory = {_ps_quote(str(target_exe.parent))};"
        f"$sc.IconLocation = {_ps_quote(str(target_exe) + ',0')};"
        f"$sc.Description = {_ps_quote(description)};"
        "$sc.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=_NO_WIN, timeout=10, check=False)


def _register_uninstall_entry(install_dir: Path, exe_path: Path, exe_src: Path,
                              internal_src: Path, *, created: bool) -> None:
    if os.name != "nt":
        return
    import winreg

    from app.installed_files import write_uninstaller
    inst_str = str(install_dir.resolve())
    command = write_uninstaller(Path(settings.data_root()), install_dir, exe_src,
                                internal_src, created=created)

    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ORCAView",
    ) as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "OrcaView")
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, __version__)
        winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "OrcaView Open Source Contributors")
        winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, inst_str)
        winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, f'"{exe_path.resolve()}",0')
        winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, command)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


class _InstallSignals(QtCore.QObject):
    progress = QtCore.Signal(int, str)
    finished = QtCore.Signal(bool, str, str)


class SetupWizard(QtWidgets.QDialog):
    """ORCA View 交互式安装向导（类 Windows 11 OOBE 页面逻辑）。"""

    def __init__(self, payload_dir: str = "", parent=None):
        super().__init__(parent)
        self._payload_dir = payload_dir
        self._scrolled_to_bottom = False
        self._installing = False
        self._installed_exe = ""
        self._probe_generation = 0
        self._probe_timer = QtCore.QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.setInterval(200)
        self._probe_timer.timeout.connect(self._check_orca_path)
        self._signals = _InstallSignals(self)
        self._signals.progress.connect(self._on_install_progress)
        self._signals.finished.connect(self._on_install_finished)

        self.setWindowTitle(tr("OrcaView 安装向导 v{ver}").format(ver=__version__))
        self.setWindowIcon(app_icon())
        space=self.screen().availableGeometry()
        self.resize(min(880,space.width()-40),min(704,space.height()-64))
        self.setMinimumSize(620,430)
        app_inst = QtWidgets.QApplication.instance()
        if app_inst is not None:
            try:
                app_inst.styleHints().setColorScheme(QtCore.Qt.ColorScheme.Light)
            except Exception:  # noqa: BLE001
                pass
        self.setStyleSheet(self._build_qss())

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header())

        self.stack = QtWidgets.QStackedWidget(self)
        for page in (
            self._build_page_agreement(),
            self._build_page_install_dir(),
            self._build_page_orca_dir(),
            self._build_page_file_assoc(),
            self._build_page_progress(),
        ):
            scroll = QtWidgets.QScrollArea(self.stack)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        root.addWidget(self.stack, 1)

        root.addWidget(self._build_footer())
        self._go_to(0)
        attach_retranslator(self)

    def on_language_changed(self):
        self.setWindowTitle(tr("OrcaView 安装向导 v{ver}", ver=__version__))
        self._license_label.setText(self._license_caption())
        self.lbl_hdr_sub.setText(
            tr("版本 v{ver} · 独立开源量子化学可视化与建模分析软件", ver=__version__)
        )
        for ext, label, _ in _file_associations():
            self._assoc_checks[ext].setText(f"{ext}   —   {tr(label)}")
        self._update_assoc_count_label()
        if self.stack.currentIndex() == 0:
            read = self._scrolled_to_bottom
            self.txt_legal.setHtml(_format_legal_agreement_html())
            if read:
                self.txt_legal.verticalScrollBar().setValue(
                    self.txt_legal.verticalScrollBar().maximum()
                )
            self._sync_agreement_gate()

    @staticmethod
    def _build_qss() -> str:
        return f"""
        QDialog {{ background: {T.CHROME}; color: {T.TEXT}; }}
        QWidget {{ color: {T.TEXT}; }}
        QLabel {{ background: transparent; border: none; }}
        QFrame#setupHeader {{
            background: {T.SURFACE};
            border-bottom: 1px solid {T.LINE};
        }}
        QFrame#setupFooter {{
            background: {T.SURFACE};
            border-top: 1px solid {T.LINE};
        }}
        QFrame#setupCard {{
            background: {T.SURFACE};
            border: 1px solid {T.LINE};
            border-radius: 10px;
        }}
        QFrame#attrBanner {{
            background: {T.SURFACE};
            border: 1px solid {T.LINE};
            border-radius: 10px;
        }}
        QFrame#quizCard {{
            background: {T.SURFACE};
            border: 1px solid {T.LINE_STRONG};
            border-radius: 10px;
        }}
        QScrollArea, QScrollArea > QWidget#qt_scrollarea_viewport, QWidget#setupScrollInner {{
            background: {T.SURFACE};
            border: none;
        }}
        QFrame#assocItem {{
            background: {T.SURFACE};
            border: 1px solid {T.BORDER_SUBTLE};
            border-radius: 7px;
        }}
        QFrame#assocItem:hover {{
            background: {T.SURFACE_ALT};
            border-color: {T.ACCENT_BORDER};
        }}
        QTextEdit#legalBox {{
            background: {T.SURFACE};
            border: 1px solid {T.LINE};
            border-radius: 9px;
            padding: 8px 12px;
            color: {T.TEXT};
            font-size: 12.5px;
        }}
        QLineEdit, QSpinBox {{
            background: {T.SURFACE};
            border: 1px solid {T.LINE_STRONG};
            border-radius: 7px;
            padding: 5px 10px;
            min-height: 20px;
            color: {T.TEXT};
            font-size: 12.5px;
        }}
        QLineEdit:focus, QSpinBox:focus {{ border-color: {T.ACCENT}; }}
        QPushButton {{
            background: {T.SURFACE};
            color: {T.TEXT};
            border: 1px solid {T.LINE_STRONG};
            border-radius: 7px;
            padding: 7px 16px;
            font-size: 13px;
            font-weight: 500;
        }}
        QPushButton:hover {{ background: {T.HOVER}; }}
        QPushButton#btnPrimary {{
            background: {T.ACCENT};
            color: {T.SURFACE};
            border: 1px solid {T.ACCENT};
            font-weight: 600;
        }}
        QPushButton#btnPrimary:hover {{ background: {T.ACCENT_HOVER}; }}
        QPushButton#btnPrimary:disabled {{
            background: {T.LINE_STRONG};
            border-color: {T.LINE_STRONG};
            color: {T.TEXT_3};
        }}
        QPushButton#btnSkip {{
            background: transparent;
            color: {T.TEXT_2};
            border: 1px solid {T.LINE};
        }}
        QPushButton#btnSkip:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}
        QCheckBox, QRadioButton {{
            spacing: 9px;
            font-size: 13px;
            color: {T.TEXT};
        }}
        QProgressBar {{
            background: {T.SURFACE_SUNKEN};
            border: 1px solid {T.LINE};
            border-radius: 6px;
            height: 12px;
            text-align: center;
        }}
        QProgressBar::chunk {{
            background: {T.ACCENT};
            border-radius: 5px;
        }}
        """

    def _build_header(self) -> QtWidgets.QFrame:
        hdr = QtWidgets.QFrame(self)
        hdr.setObjectName("setupHeader")
        lay = QtWidgets.QHBoxLayout(hdr)
        lay.setContentsMargins(24, 16, 24, 14)
        lay.setSpacing(14)

        icon_lbl = QtWidgets.QLabel(hdr)
        icon_lbl.setPixmap(_draw_logo_pixmap(44))
        icon_lbl.setFixedSize(46, 46)
        lay.addWidget(icon_lbl)

        text_col = QtWidgets.QVBoxLayout()
        text_col.setSpacing(2)
        self.lbl_hdr_title = QtWidgets.QLabel(tr("OrcaView 安装向导"), hdr)
        self.lbl_hdr_title.setStyleSheet(f"font-size: 17px; font-weight: 700; color: {T.TEXT};")
        self.lbl_hdr_sub = QtWidgets.QLabel(
            tr("版本 v{ver} · 独立开源量子化学可视化与建模分析软件").format(ver=__version__),
            hdr,
        )
        self.lbl_hdr_sub.setStyleSheet(f"font-size: 12px; color: {T.TEXT_2};")
        text_col.addWidget(self.lbl_hdr_title)
        self.lbl_hdr_sub.setWordWrap(True)
        text_col.addWidget(self.lbl_hdr_sub)
        lay.addLayout(text_col, 1)

        self._step_pills: list[QtWidgets.QLabel] = []
        step_names = [
            tr("1 协议确认"),
            tr("2 安装路径"),
            tr("3 其他配置"),
            tr("4 文件关联"),
            tr("5 安装"),
        ]
        pill_row = QtWidgets.QHBoxLayout()
        pill_row.setSpacing(6)
        for name in step_names:
            lb = QtWidgets.QLabel(name, hdr)
            lb.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self._step_pills.append(lb)
            pill_row.addWidget(lb)
        text_col.addLayout(pill_row)
        self.language = QtWidgets.QComboBox(hdr)
        self.language.addItem("简体中文", "zh_CN")
        self.language.addItem("English", "en_US")
        self.language.setProperty("literalText", True)
        self.language.setCurrentIndex(max(0, self.language.findData(get_language())))
        self.language.currentIndexChanged.connect(
            lambda i: set_language(self.language.itemData(i), persist=False) if i >= 0 else None
        )
        lay.addWidget(self.language)
        return hdr

    def _build_page_agreement(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(26, 16, 26, 12)
        lay.setSpacing(10)

        # 上半部分对齐启动后免责声明窗口（DisclaimerDialog）的极简署名与项目元信息层次
        dev_card = QtWidgets.QFrame(page)
        dev_card.setObjectName("attrBanner")
        dlay = QtWidgets.QVBoxLayout(dev_card)
        dlay.setContentsMargins(18, 12, 18, 12)
        dlay.setSpacing(8)

        a_style = f"color: {T.ACCENT}; text-decoration: none;"
        sep_dot = f"&nbsp;&nbsp;<span style='color:{T.TEXT_3};'>·</span>&nbsp;&nbsp;"
        lic_name = _read_license_name_fast()

        top_meta = QtWidgets.QHBoxLayout()
        top_meta.setContentsMargins(0, 0, 0, 0)
        top_meta.setSpacing(10)
        lbl_sec = QtWidgets.QLabel(tr("项目署名与开源许可"), dev_card)
        lbl_sec.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {T.TEXT};")
        def license_caption():
            return (
            f"<span style='color:{T.TEXT_MUTED};'>{tr('开源协议')}</span>&nbsp;&nbsp;{lic_name}"
            f"{sep_dot}"
            f"<span style='color:{T.TEXT_MUTED};'>{tr('源码仓库')}</span>&nbsp;&nbsp;"
            f"<a href='{REPO_URL}' style='{a_style}'>{REPO_DISPLAY}</a>")
        self._license_caption = license_caption
        self._license_label = lbl_lic = QtWidgets.QLabel(license_caption(),dev_card)
        lbl_lic.setOpenExternalLinks(True)
        lbl_lic.setStyleSheet(f"font-size: 12px; color: {T.TEXT};")
        top_meta.addWidget(lbl_sec)
        top_meta.addStretch(1)
        top_meta.addWidget(lbl_lic)
        dlay.addLayout(top_meta)

        hline = QtWidgets.QFrame(dev_card)
        hline.setFixedHeight(1)
        hline.setStyleSheet(f"background: {T.BORDER_SUBTLE}; border: none;")
        dlay.addWidget(hline)

        meta_grid = QtWidgets.QGridLayout()
        meta_grid.setContentsMargins(0, 2, 0, 0)
        meta_grid.setHorizontalSpacing(16)
        meta_grid.setVerticalSpacing(6)

        k_dev = QtWidgets.QLabel(tr("开发者"), dev_card)
        k_dev.setStyleSheet(f"font-size: 12px; color: {T.TEXT_MUTED};")
        meta_grid.addWidget(k_dev, 0, 0, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)

        dev_rows_html = "<div style='line-height:155%;'>" + "<br>".join(
            f"<span style='color:{T.TEXT}; font-weight:600;'>{d['name']}</span>&nbsp;&nbsp;"
            f"<a href='{d['github']}' style='{a_style}'>{d['handle']}</a>"
            f"&nbsp;&nbsp;<span style='color:{T.TEXT_MUTED};'>({d['affiliation']})</span>"
            for d in DEVELOPERS
        ) + "</div>"
        lbl_dev = QtWidgets.QLabel(dev_rows_html, dev_card)
        lbl_dev.setOpenExternalLinks(True)
        lbl_dev.setStyleSheet(f"font-size: 12.5px; color: {T.TEXT};")
        meta_grid.addWidget(lbl_dev, 0, 1)

        k_mail = QtWidgets.QLabel(tr("联系邮箱"), dev_card)
        k_mail.setStyleSheet(f"font-size: 12px; color: {T.TEXT_MUTED};")
        meta_grid.addWidget(k_mail, 1, 0, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)

        lbl_mail = QtWidgets.QLabel(
            f"<a href='mailto:{EMAIL_HAN}' style='{a_style}'>{EMAIL_HAN}</a>"
            f"{sep_dot}"
            f"<a href='mailto:{EMAIL_GUAN}' style='{a_style}'>{EMAIL_GUAN}</a>",
            dev_card,
        )
        lbl_mail.setOpenExternalLinks(True)
        lbl_mail.setStyleSheet(f"font-size: 12px; color: {T.TEXT};")
        meta_grid.addWidget(lbl_mail, 1, 1)
        meta_grid.setColumnStretch(1, 1)
        dlay.addLayout(meta_grid)
        lay.addWidget(dev_card)

        self.txt_legal = QtWidgets.QTextEdit(page)
        self.txt_legal.setObjectName("legalBox")
        self.txt_legal.setReadOnly(True)
        self.txt_legal.setMinimumHeight(115)
        self.txt_legal.setHtml(_format_legal_agreement_html())
        self.txt_legal.verticalScrollBar().valueChanged.connect(self._on_legal_scrolled)
        lay.addWidget(self.txt_legal, 1)

        # 确认选框 1：滑到底部解锁
        agree_row = QtWidgets.QHBoxLayout()
        self.chk_agree = QtWidgets.QCheckBox(
            tr("我已完整阅读、知晓并认可上述免责声明与开源协议的全部条款"),
            page,
        )
        self.chk_agree.setEnabled(False)
        self.chk_agree.toggled.connect(self._sync_agreement_gate)
        agree_row.addWidget(self.chk_agree)
        agree_row.addStretch(1)
        self.lbl_scroll_hint = QtWidgets.QLabel(tr("↓ 请先将协议滚动至最底部"), page)
        self.lbl_scroll_hint.setStyleSheet(f"font-size: 12px; color: {T.WARNING}; font-weight: 600;")
        agree_row.addWidget(self.lbl_scroll_hint)
        lay.addLayout(agree_row)

        # 确认选框 2：单选认知确认题
        quiz = QtWidgets.QFrame(page)
        quiz.setObjectName("quizCard")
        qlay = QtWidgets.QVBoxLayout(quiz)
        qlay.setContentsMargins(16, 12, 16, 12)
        qlay.setSpacing(7)

        q_title = QtWidgets.QLabel(
            tr("安装前确认题：请问是否可以将 OrcaView 视为 ORCA 程序的官方发布程序？"),
            quiz,
        )
        q_title.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {T.TEXT};")
        qlay.addWidget(q_title)

        self._quiz_group = QtWidgets.QButtonGroup(self)
        self.rb_quiz_yes = QtWidgets.QRadioButton(
            tr("是，OrcaView 是由 ORCA 官方团队发布的配套程序"),
            quiz,
        )
        self.rb_quiz_no = QtWidgets.QRadioButton(
            tr("否，OrcaView 是由量子化学爱好者开发的第三方免费开源程序，与 ORCA 官方无任何背书、授权或合作关系"),
            quiz,
        )
        self._quiz_group.addButton(self.rb_quiz_yes, 1)
        self._quiz_group.addButton(self.rb_quiz_no, 2)
        self.rb_quiz_yes.toggled.connect(self._sync_agreement_gate)
        self.rb_quiz_no.toggled.connect(self._sync_agreement_gate)
        qlay.addWidget(self.rb_quiz_yes)
        qlay.addWidget(self.rb_quiz_no)

        self.lbl_quiz_feedback = QtWidgets.QLabel("", quiz)
        self.lbl_quiz_feedback.setStyleSheet(f"font-size: 12px; color: {T.TEXT_2};")
        qlay.addWidget(self.lbl_quiz_feedback)
        lay.addWidget(quiz)

        QtCore.QTimer.singleShot(80, self._check_scroll_needed)
        return page

    def _build_page_install_dir(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(32, 26, 32, 20)
        lay.setSpacing(14)

        head = QtWidgets.QLabel(tr("选择安装位置"), page)
        head.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {T.TEXT};")
        sub = QtWidgets.QLabel(
            tr("安装程序将把 OrcaView 及所需运行库安装至以下目录（默认位于 C 盘 Program Files 目录）。"),
            page,
        )
        sub.setWordWrap(True)
        sub.setStyleSheet(f"font-size: 13px; color: {T.TEXT_2};")
        lay.addWidget(head)
        lay.addWidget(sub)

        card = QtWidgets.QFrame(page)
        card.setObjectName("setupCard")
        clay = QtWidgets.QVBoxLayout(card)
        clay.setContentsMargins(18, 16, 18, 16)
        clay.setSpacing(10)

        lbl_dir = QtWidgets.QLabel(tr("目标安装目录"), card)
        lbl_dir.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {T.TEXT};")
        clay.addWidget(lbl_dir)

        row = QtWidgets.QHBoxLayout()
        self.edit_install_dir = QtWidgets.QLineEdit(default_install_dir(), card)
        btn_browse = QtWidgets.QPushButton(tr("浏览…"), card)
        btn_browse.clicked.connect(self._browse_install_dir)
        row.addWidget(self.edit_install_dir, 1)
        row.addWidget(btn_browse)
        clay.addLayout(row)

        hint = QtWidgets.QLabel(
            tr("提示：安装到 C:\\Program Files 时系统会弹出一次管理员授权确认；也可自由选择其他路径。"),
            card,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"font-size: 12px; color: {T.TEXT_3};")
        clay.addWidget(hint)
        lay.addWidget(card)

        opt_card = QtWidgets.QFrame(page)
        opt_card.setObjectName("setupCard")
        olay = QtWidgets.QVBoxLayout(opt_card)
        olay.setContentsMargins(18, 14, 18, 14)
        olay.setSpacing(9)
        self.chk_desktop = QtWidgets.QCheckBox(tr("在桌面创建 OrcaView 快捷方式"), opt_card)
        self.chk_desktop.setChecked(True)
        self.chk_startmenu = QtWidgets.QCheckBox(tr("在「开始」菜单创建快捷方式与卸载入口"), opt_card)
        self.chk_startmenu.setChecked(True)
        self.chk_add_path = QtWidgets.QCheckBox(tr("将 ov 命令加入当前用户 PATH（可在终端直接用 ov 打开文件）"), opt_card)
        self.chk_add_path.setChecked(True)
        olay.addWidget(self.chk_desktop)
        olay.addWidget(self.chk_startmenu)
        olay.addWidget(self.chk_add_path)
        lay.addWidget(opt_card)
        lay.addStretch(1)
        return page

    def _build_page_orca_dir(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(28, 16, 28, 10)
        lay.setSpacing(8)

        head = QtWidgets.QLabel(tr("其他配置（可选）"), page)
        head.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {T.TEXT};")
        sub = QtWidgets.QLabel(
            tr("按需配置常用外部程序与默认计算参数；未配置项可留空或点击「暂时跳过」，日后可在「设置」中随时调整。"),
            page,
        )
        sub.setWordWrap(True)
        sub.setStyleSheet(f"font-size: 13.5px; color: {T.TEXT_2};")
        lay.addWidget(head)
        lay.addWidget(sub)

        scroll = QtWidgets.QScrollArea(page)
        scroll.setObjectName("swCfgScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea#swCfgScroll { background: transparent; border: none; }")
        if scroll.viewport() is not None:
            scroll.viewport().setObjectName("swCfgViewport")
            scroll.viewport().setStyleSheet("QWidget#swCfgViewport { background: transparent; border: none; }")
        inner = QtWidgets.QWidget(scroll)
        inner.setObjectName("swCfgInner")
        inner.setStyleSheet("QWidget#swCfgInner { background: transparent; }")
        slay = QtWidgets.QVBoxLayout(inner)
        slay.setContentsMargins(0, 2, 2, 2)
        slay.setSpacing(8)

        def _make_cfg_card(title_txt: str, desc_txt: str) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
            c = QtWidgets.QFrame(inner)
            c.setObjectName("setupCard")
            cl = QtWidgets.QVBoxLayout(c)
            cl.setContentsMargins(15, 9, 15, 9)
            cl.setSpacing(4)
            lt = QtWidgets.QLabel(title_txt, c)
            lt.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {T.TEXT};")
            ld = QtWidgets.QLabel(desc_txt, c)
            ld.setWordWrap(True)
            ld.setStyleSheet(f"font-size: 12px; color: {T.TEXT_MUTED};")
            cl.addWidget(lt)
            cl.addWidget(ld)
            return c, cl

        # 1. Windows 本机 ORCA 路径
        c_orca, l_orca = _make_cfg_card(
            tr("本机 ORCA 路径（Windows）"),
            tr("用于输入文件一键提交运行，以及调用 orca_2mkl（GBW 转 Molden）、orca_plot 等波函数转换工具。"),
        )
        row_orca = QtWidgets.QHBoxLayout()
        row_orca.setSpacing(8)
        self.edit_orca_dir = QtWidgets.QLineEdit(str(settings.get("orca_dir") or ""), c_orca)
        self.edit_orca_dir.setPlaceholderText(tr("例如 C:\\ORCA 或 D:\\ORCA（可留空）"))
        self.edit_orca_dir.textChanged.connect(self._refresh_orca_status)
        btn_pick = QtWidgets.QPushButton(tr("浏览…"), c_orca)
        btn_pick.clicked.connect(self._browse_orca_dir)
        self._detect_button = btn_auto = QtWidgets.QPushButton(tr("自动检测"), c_orca)
        btn_auto.clicked.connect(self._auto_detect_orca)
        row_orca.addWidget(self.edit_orca_dir, 1)
        row_orca.addWidget(btn_pick)
        row_orca.addWidget(btn_auto)
        l_orca.addLayout(row_orca)
        self.lbl_orca_status = QtWidgets.QLabel("", c_orca)
        self.lbl_orca_status.setWordWrap(True)
        l_orca.addWidget(self.lbl_orca_status)
        slay.addWidget(c_orca)

        # 2. WSL / Linux ORCA 路径
        c_wsl, l_wsl = _make_cfg_card(
            tr("WSL 子系统 ORCA 路径（Linux）"),
            tr("在 Windows Subsystem for Linux 中安装 Linux 版 ORCA 时配置，供跨子系统调用计算与波函数转换工具。"),
        )
        row_wsl = QtWidgets.QHBoxLayout()
        row_wsl.setSpacing(8)
        self.edit_wsl_orca_dir = QtWidgets.QLineEdit(
            str(settings.get("wsl_orca_dir", "") or "").strip(), c_wsl
        )
        self.edit_wsl_orca_dir.setPlaceholderText(tr("例如 /opt/orca 或 /home/user/orca_6_0_0（可留空）"))
        self._wsl_button = btn_wsl_detect = QtWidgets.QPushButton(tr("探测 WSL"), c_wsl)
        btn_wsl_detect.clicked.connect(self._auto_detect_wsl_orca)
        row_wsl.addWidget(self.edit_wsl_orca_dir, 1)
        row_wsl.addWidget(btn_wsl_detect)
        l_wsl.addLayout(row_wsl)
        self.lbl_wsl_status = QtWidgets.QLabel("", c_wsl)
        self.lbl_wsl_status.hide()
        l_wsl.addWidget(self.lbl_wsl_status)
        slay.addWidget(c_wsl)

        from display.ssh_profile import SSHProfileEditor
        c_ssh, l_ssh = _make_cfg_card(
            tr("超算集群 · SSH（可选）"),
            tr("用于远程计算监控。只保存连接信息和密钥路径，提交脚本可稍后在设置中配置。"),
        )
        self.ssh_editor = SSHProfileEditor(c_ssh)
        l_ssh.addWidget(self.ssh_editor)
        slay.addWidget(c_ssh)

        # 4. 默认计算资源配额与轨道自动生成
        c_res, l_res = _make_cfg_card(
            tr("默认计算资源与轨道文件生成"),
            tr("生成 ORCA 输入文件与本地队列调度时自动填入的默认并行核数、单核内存配额及计算后自动转存 .molden 开关。"),
        )
        row_res = QtWidgets.QHBoxLayout()
        row_res.setSpacing(10)
        lbl_np = QtWidgets.QLabel(tr("默认核数"), c_res)
        lbl_np.setStyleSheet(f"font-size: 12.5px; color: {T.TEXT_2};")
        self.spin_setup_nprocs = QtWidgets.QSpinBox(c_res)
        self.spin_setup_nprocs.setRange(1, 256)
        default_np = int(settings.get("default_nprocs", min(16, max(2, os.cpu_count() or 8))) or 16)
        self.spin_setup_nprocs.setValue(default_np)
        self.spin_setup_nprocs.setSuffix(tr(" 核"))

        lbl_mc = QtWidgets.QLabel(tr("单核内存"), c_res)
        lbl_mc.setStyleSheet(f"font-size: 12.5px; color: {T.TEXT_2};")
        self.spin_setup_maxcore = QtWidgets.QSpinBox(c_res)
        self.spin_setup_maxcore.setRange(256, 65536)
        self.spin_setup_maxcore.setSingleStep(250)
        self.spin_setup_maxcore.setValue(int(settings.get("default_maxcore_mb", 1500) or 1500))
        self.spin_setup_maxcore.setSuffix(" MB")

        self.chk_setup_molden = QtWidgets.QCheckBox(tr("计算完成后自动生成 .molden"), c_res)
        self.chk_setup_molden.setChecked(bool(settings.get("auto_molden", "molden")))

        row_res.addWidget(lbl_np)
        row_res.addWidget(self.spin_setup_nprocs)
        row_res.addSpacing(8)
        row_res.addWidget(lbl_mc)
        row_res.addWidget(self.spin_setup_maxcore)
        row_res.addSpacing(12)
        row_res.addWidget(self.chk_setup_molden)
        row_res.addStretch(1)
        l_res.addLayout(row_res)
        slay.addWidget(c_res)

        slay.addStretch(1)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)
        self._refresh_orca_status()
        return page

    def _build_page_file_assoc(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(28, 20, 28, 16)
        lay.setSpacing(12)

        head = QtWidgets.QLabel(tr("默认文件类型绑定"), page)
        head.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {T.TEXT};")
        sub = QtWidgets.QLabel(
            tr("勾选希望默认使用 OrcaView 打开的量子化学与分子结构文件类型："),
            page,
        )
        sub.setWordWrap(True)
        sub.setStyleSheet(f"font-size: 14.5px; color: {T.TEXT_2}; padding-top: 2px;")
        lay.addWidget(head)
        lay.addWidget(sub)

        btn_bar = QtWidgets.QHBoxLayout()
        btn_bar.setSpacing(8)
        b_rec = QtWidgets.QPushButton(tr("恢复推荐"), page)
        b_all = QtWidgets.QPushButton(tr("全选"), page)
        b_none = QtWidgets.QPushButton(tr("全不选"), page)
        b_rec.clicked.connect(lambda: self._set_assoc_preset("recommended"))
        b_all.clicked.connect(lambda: self._set_assoc_preset("all"))
        b_none.clicked.connect(lambda: self._set_assoc_preset("none"))
        btn_bar.addWidget(b_rec)
        btn_bar.addWidget(b_all)
        btn_bar.addWidget(b_none)
        btn_bar.addStretch(1)
        self.lbl_assoc_count = QtWidgets.QLabel("", page)
        self.lbl_assoc_count.setStyleSheet(f"font-size: 12.5px; color: {T.TEXT_MUTED}; font-weight: 600;")
        btn_bar.addWidget(self.lbl_assoc_count)
        lay.addLayout(btn_bar)

        card = QtWidgets.QFrame(page)
        card.setObjectName("setupCard")
        scroll = QtWidgets.QScrollArea(card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setStyleSheet(f"QScrollArea {{ background: {T.SURFACE}; border: none; }}")
        if scroll.viewport() is not None:
            scroll.viewport().setStyleSheet(f"background: {T.SURFACE}; border: none;")
        inner = QtWidgets.QWidget(scroll)
        inner.setObjectName("setupScrollInner")
        inner.setStyleSheet(f"QWidget#setupScrollInner {{ background: {T.SURFACE}; }}")
        grid = QtWidgets.QGridLayout(inner)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        self._assoc_checks: dict[str, QtWidgets.QCheckBox] = {}
        for idx, (ext, desc, default_on) in enumerate(_file_associations()):
            item_box = QtWidgets.QFrame(inner)
            item_box.setObjectName("assocItem")
            ilay = QtWidgets.QHBoxLayout(item_box)
            ilay.setContentsMargins(10, 7, 10, 7)
            ilay.setSpacing(6)
            cb = QtWidgets.QCheckBox(f"{ext}   —   {tr(desc)}", item_box)
            cb.setChecked(default_on)
            cb.setStyleSheet(f"font-size: 13px; color: {T.TEXT}; background: transparent;")
            cb.toggled.connect(self._update_assoc_count_label)
            ilay.addWidget(cb, 1)
            self._assoc_checks[ext] = cb
            grid.addWidget(item_box, idx // 2, idx % 2)
        scroll.setWidget(inner)

        card_lay = QtWidgets.QVBoxLayout(card)
        card_lay.setContentsMargins(4, 4, 4, 4)
        card_lay.addWidget(scroll)
        lay.addWidget(card, 1)
        self._update_assoc_count_label()
        return page

    def _build_page_progress(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(36, 36, 36, 24)
        lay.setSpacing(14)

        self.lbl_prog_title = QtWidgets.QLabel(tr("正在安装 OrcaView…"), page)
        self.lbl_prog_title.setStyleSheet(f"font-size: 19px; font-weight: 700; color: {T.TEXT};")
        self.lbl_prog_status = QtWidgets.QLabel(tr("正在准备安装环境…"), page)
        self.lbl_prog_status.setWordWrap(True)
        self.lbl_prog_status.setStyleSheet(f"font-size: 13px; color: {T.TEXT_2};")

        self.prog_bar = QtWidgets.QProgressBar(page)
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setValue(0)
        self.prog_bar.setTextVisible(False)

        self.lbl_summary = QtWidgets.QLabel("", page)
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet(f"font-size: 13px; color: {T.TEXT_2};")

        self.chk_launch_now = QtWidgets.QCheckBox(tr("安装完成后立即启动 OrcaView"), page)
        self.chk_launch_now.setChecked(True)
        self.chk_launch_now.hide()

        lay.addWidget(self.lbl_prog_title)
        lay.addWidget(self.lbl_prog_status)
        lay.addWidget(self.prog_bar)
        lay.addWidget(self.lbl_summary)
        lay.addWidget(self.chk_launch_now)
        lay.addStretch(1)
        return page

    def _build_footer(self) -> QtWidgets.QFrame:
        ftr = QtWidgets.QFrame(self)
        ftr.setObjectName("setupFooter")
        lay = QtWidgets.QHBoxLayout(ftr)
        lay.setContentsMargins(24, 12, 24, 12)
        lay.setSpacing(10)

        self.btn_cancel = QtWidgets.QPushButton(tr("取消"), ftr)
        self.btn_cancel.clicked.connect(self.reject)
        lay.addWidget(self.btn_cancel)

        lay.addStretch(1)

        self.btn_back = QtWidgets.QPushButton(tr("上一步"), ftr)
        self.btn_back.clicked.connect(self._on_back)
        lay.addWidget(self.btn_back)

        self.btn_skip = QtWidgets.QPushButton(tr("暂时跳过"), ftr)
        self.btn_skip.setObjectName("btnSkip")
        self.btn_skip.clicked.connect(self._on_skip_orca)
        self.btn_skip.hide()
        lay.addWidget(self.btn_skip)

        self.btn_next = QtWidgets.QPushButton(tr("下一步"), ftr)
        self.btn_next.setObjectName("btnPrimary")
        self.btn_next.clicked.connect(self._on_next)
        lay.addWidget(self.btn_next)
        return ftr

    # ---------------------------------------------------------------- 交互与门禁

    def _check_scroll_needed(self) -> None:
        sb = self.txt_legal.verticalScrollBar()
        if sb.maximum() <= 4:
            self._unlock_agreement_checkbox()

    def _on_legal_scrolled(self, value: int) -> None:
        sb = self.txt_legal.verticalScrollBar()
        if value >= sb.maximum() - 8:
            self._unlock_agreement_checkbox()

    def _unlock_agreement_checkbox(self) -> None:
        if self._scrolled_to_bottom:
            return
        self._scrolled_to_bottom = True
        self.chk_agree.setEnabled(True)
        self.lbl_scroll_hint.setText(tr("✓ 已阅读至协议底部，可勾选确认"))
        self.lbl_scroll_hint.setStyleSheet(f"font-size: 12px; color: {T.SUCCESS}; font-weight: 600;")
        self._sync_agreement_gate()

    def _sync_agreement_gate(self) -> None:
        if self.rb_quiz_yes.isChecked():
            self.lbl_quiz_feedback.setText(
                tr("回答不正确：OrcaView 并非 ORCA 官方发布程序，而是第三方免费开源软件，请重新选择。")
            )
            self.lbl_quiz_feedback.setStyleSheet(f"font-size: 12px; color: {T.DANGER}; font-weight: 600;")
        elif self.rb_quiz_no.isChecked():
            self.lbl_quiz_feedback.setText(tr("✓ 回答正确：感谢确认 OrcaView 的第三方开源属性。"))
            self.lbl_quiz_feedback.setStyleSheet(f"font-size: 12px; color: {T.SUCCESS}; font-weight: 600;")
        else:
            self.lbl_quiz_feedback.setText(tr("请选择正确选项后继续安装。"))
            self.lbl_quiz_feedback.setStyleSheet(f"font-size: 12px; color: {T.TEXT_3};")

        if self.stack.currentIndex() == 0:
            ok = self._scrolled_to_bottom and self.chk_agree.isChecked() and self.rb_quiz_no.isChecked()
            self.btn_next.setEnabled(ok)

    def _browse_install_dir(self) -> None:
        picked = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            tr("选择 OrcaView 安装目录"),
            self.edit_install_dir.text().strip() or default_install_dir(),
        )
        if picked:
            if os.path.basename(picked).lower() != "orca view":
                picked = os.path.join(picked, "ORCA View")
            self.edit_install_dir.setText(picked)

    def _browse_orca_dir(self) -> None:
        picked = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            tr("选择 ORCA 安装目录"),
            self.edit_orca_dir.text().strip() or r"C:\\",
        )
        if picked:
            self.edit_orca_dir.setText(picked)

    def _detect_async(self, button, editor, probe, apply):
        previous = editor.text()
        generation = self._probe_generation
        button.setEnabled(False)

        def done(found, _err):
            if not isValid(self) or not isValid(button):
                return
            button.setEnabled(True)
            if (generation == self._probe_generation and self.stack.currentIndex() == 2
                    and previous == editor.text()):
                apply(found)
        run_in_background(probe, on_done=done)

    def _auto_detect_orca(self) -> None:
        self._detect_async(self._detect_button, self.edit_orca_dir, detect_orca_installation,
                           self._show_detected_orca)

    def _show_detected_orca(self, found) -> None:
        if found:
            self.edit_orca_dir.setText(found)
        else:
            self.lbl_orca_status.setText(
                tr("未在常见路径自动检测到 ORCA，可手动浏览选择，或点击「暂时跳过」。")
            )
            self.lbl_orca_status.setStyleSheet(f"font-size: 12px; color: {T.WARNING};")

    def _auto_detect_wsl_orca(self) -> None:
        self._detect_async(self._wsl_button, self.edit_wsl_orca_dir, detect_wsl_orca_installation,
                           self._show_detected_wsl)

    def _show_detected_wsl(self, found) -> None:
        if found:
            self.edit_wsl_orca_dir.setText(found)
            self.lbl_wsl_status.setText(tr("已探测到 WSL ORCA 目录：{path}").format(path=found))
            self.lbl_wsl_status.setStyleSheet(f"font-size: 12px; color: {T.SUCCESS}; font-weight: 600;")
        else:
            self.lbl_wsl_status.setText(tr("未在默认 WSL 发行版中探测到 ORCA，可手动填写 Linux 路径或留空。"))
            self.lbl_wsl_status.setStyleSheet(f"font-size: 12px; color: {T.TEXT_3};")
        self.lbl_wsl_status.show()

    def _update_assoc_count_label(self) -> None:
        if hasattr(self, "lbl_assoc_count") and hasattr(self, "_assoc_checks"):
            sel = sum(1 for cb in self._assoc_checks.values() if cb.isChecked())
            self.lbl_assoc_count.setText(
                tr("已选 {sel} / {tot} 项").format(sel=sel, tot=len(self._assoc_checks))
            )

    def _refresh_orca_status(self) -> None:
        d = self.edit_orca_dir.text().strip()
        if not d:
            self.lbl_orca_status.setText(tr("未填写（可留空跳过，安装后随时在设置中配置）。"))
            self.lbl_orca_status.setStyleSheet(f"font-size: 12px; color: {T.TEXT_3};")
            return
        self._probe_timer.start()

    def _check_orca_path(self):
        directory = self.edit_orca_dir.text().strip()
        if not directory:
            return

        def done(status, _err):
            if isValid(self) and directory == self.edit_orca_dir.text().strip() and status:
                self._show_tool_status(status)
        run_in_background(_orca_tool_status, (directory,), on_done=done)

    def _show_tool_status(self, st):
        found_cnt = sum(1 for _, ok in st if ok)
        badges = " · ".join(f"{'✓' if ok else '✗'} {name}" for name, ok in st)
        if found_cnt > 0:
            self.lbl_orca_status.setText(tr("已识别 ORCA 工具：{badges}").format(badges=badges))
            self.lbl_orca_status.setStyleSheet(f"font-size: 12px; color: {T.SUCCESS}; font-weight: 600;")
        else:
            self.lbl_orca_status.setText(
                tr("该目录中未找到 orca.exe / orca_2mkl.exe（{badges}），请确认目录或点击「暂时跳过」。").format(
                    badges=badges
                )
            )
            self.lbl_orca_status.setStyleSheet(f"font-size: 12px; color: {T.WARNING};")

    def _set_assoc_preset(self, mode: str) -> None:
        defaults = {ext: default_on for ext, _d, default_on in SUPPORTED_FILE_ASSOCS}
        for ext, cb in self._assoc_checks.items():
            if mode == "all":
                cb.setChecked(True)
            elif mode == "none":
                cb.setChecked(False)
            else:
                cb.setChecked(defaults.get(ext, False))

    def selected_extensions(self) -> list[str]:
        return [ext for ext, cb in self._assoc_checks.items() if cb.isChecked()]

    def _go_to(self, idx: int) -> None:
        self._probe_generation += 1
        self.stack.setCurrentIndex(idx)
        self.language.setEnabled(idx==0)
        if idx == 2 and not getattr(self, "_probed_once", False):
            self._probed_once = True
            if not self.edit_orca_dir.text():
                self._auto_detect_orca()
        for i, pill in enumerate(self._step_pills):
            if i == idx:
                pill.setStyleSheet(
                    f"background: {T.ACCENT}; color: {T.SURFACE}; border-radius: 10px;"
                    " padding: 3px 9px; font-size: 11px; font-weight: 600;"
                )
            elif i < idx:
                pill.setStyleSheet(
                    f"background: {T.ACCENT_SOFT}; color: {T.ACCENT}; border-radius: 10px;"
                    " padding: 3px 9px; font-size: 11px; font-weight: 600;"
                )
            else:
                pill.setStyleSheet(
                    f"background: {T.SURFACE_SUNKEN}; color: {T.TEXT_3}; border-radius: 10px;"
                    " padding: 3px 9px; font-size: 11px;"
                )

        self.btn_back.setVisible(0 < idx < 4)
        self.btn_skip.setVisible(idx == 2)
        if idx == 0:
            self.btn_next.setText(tr("下一步"))
            self._sync_agreement_gate()
        elif idx in (1, 2):
            self.btn_next.setText(tr("下一步"))
            self.btn_next.setEnabled(True)
        elif idx == 3:
            self.btn_next.setText(tr("开始安装"))
            self.btn_next.setEnabled(True)
        else:
            self.btn_next.setText(tr("完成"))
            self.btn_next.setEnabled(False)
            self.btn_cancel.setEnabled(False)

    def _on_back(self) -> None:
        cur = self.stack.currentIndex()
        if cur > 0 and not self._installing:
            self._go_to(cur - 1)

    def _on_skip_orca(self) -> None:
        self.edit_orca_dir.clear()
        if hasattr(self, "edit_wsl_orca_dir"):
            self.edit_wsl_orca_dir.clear()
        self.ssh_editor.set_data({})
        self._go_to(3)

    def _on_next(self) -> None:
        cur = self.stack.currentIndex()
        if cur == 0:
            if not (self._scrolled_to_bottom and self.chk_agree.isChecked() and self.rb_quiz_no.isChecked()):
                return
            self._go_to(1)
        elif cur == 1:
            target = Path(self.edit_install_dir.text().strip())
            if not target.is_absolute() or target.resolve().parent == target.resolve() or target.is_file():
                QtWidgets.QMessageBox.warning(self, tr("提示"), tr("请指定有效的安装目录。"))
                return
            self._go_to(2)
        elif cur == 2:
            from core.ssh_monitor import SSHError
            try:
                self.ssh_editor.payload()
            except SSHError as exc:
                QtWidgets.QMessageBox.warning(self, tr("提示"), str(exc))
                return
            self._go_to(3)
        elif cur == 3:
            self._start_install()
        elif cur == 4 and not self._installing:
            if self.chk_launch_now.isChecked() and self._installed_exe and os.path.isfile(self._installed_exe):
                subprocess.Popen([self._installed_exe], cwd=os.path.dirname(self._installed_exe))
            self.accept()

    # ---------------------------------------------------------------- 后台安装执行

    def _start_install(self) -> None:
        chosen_language = get_language()
        self._installing = True
        self._go_to(4)
        target_dir = Path(self.edit_install_dir.text().strip())
        orca_dir = self.edit_orca_dir.text().strip()
        wsl_orca_dir = self.edit_wsl_orca_dir.text().strip()
        ssh_profile = self.ssh_editor.payload()
        def_nprocs = int(self.spin_setup_nprocs.value())
        def_maxcore = int(self.spin_setup_maxcore.value())
        want_molden = "molden" if self.chk_setup_molden.isChecked() else ""
        exts = self.selected_extensions()
        want_desktop = self.chk_desktop.isChecked()
        want_startmenu = self.chk_startmenu.isChecked()
        want_path = self.chk_add_path.isChecked()

        def _worker() -> None:
            try:
                self._signals.progress.emit(6, tr("正在定位安装包程序文件…"))
                exe_src, internal_src = _resolve_payload_layout(self._payload_dir)
                if exe_src is None or internal_src is None:
                    raise FileNotFoundError(tr("未找到 ORCA-View.exe 安装载荷，请确认安装包完整。"))

                created = not target_dir.exists()
                _copy_payload_files(
                    exe_src,
                    internal_src,
                    target_dir,
                    progress_cb=lambda pct, msg: self._signals.progress.emit(pct, msg),
                )
                installed_exe = target_dir / "ORCA-View.exe"

                self._signals.progress.emit(78, tr("正在写入配置参数…"))
                prefs = dict(language=chosen_language,default_nprocs=def_nprocs, default_maxcore_mb=def_maxcore,
                             auto_molden=want_molden, auto_detect_file_changes=True,
                             auto_show_results_on_open=True, setup_completed_version=__version__)
                if orca_dir:
                    prefs["orca_dir"] = orca_dir
                if wsl_orca_dir:
                    prefs["wsl_orca_dir"] = wsl_orca_dir
                if ssh_profile:
                    prefs["ssh_profile"] = ssh_profile
                settings.update(prefs)

                if exts:
                    self._signals.progress.emit(84, tr("正在绑定 {n} 项文件类型关联…").format(n=len(exts)))
                    register_file_associations(installed_exe, exts)

                if want_path:
                    self._signals.progress.emit(89, tr("正在将 ov 命令添加到用户 PATH…"))
                    _add_to_user_path(target_dir)

                if want_desktop and os.name == "nt":
                    self._signals.progress.emit(92, tr("正在创建桌面快捷方式…"))
                    desk = Path(os.environ.get("USERPROFILE", "")) / "Desktop" / "ORCA View.lnk"
                    _create_shortcut(desk, installed_exe, "OrcaView Quantum Chemistry Visualizer")

                if want_startmenu and os.name == "nt":
                    self._signals.progress.emit(95, tr("正在创建开始菜单快捷方式与卸载入口…"))
                    sm = (
                        Path(os.environ.get("APPDATA", ""))
                        / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "ORCA View"
                        / "ORCA View.lnk"
                    )
                    _create_shortcut(sm, installed_exe, "OrcaView Quantum Chemistry Visualizer")
                    _register_uninstall_entry(target_dir, installed_exe, exe_src, internal_src, created=created)

                summary = tr(
                    "安装目录：{dir}\n"
                    "ORCA 路径：{orca}\n"
                    "已关联文件类型：{exts}"
                ).format(
                    dir=str(target_dir),
                    orca=orca_dir or tr("已跳过（可随时在软件设置中配置）"),
                    exts=", ".join(exts) if exts else tr("未关联"),
                )
                self._signals.progress.emit(100, tr("OrcaView v{ver} 已安装完成！").format(ver=__version__))
                self._signals.finished.emit(True, str(installed_exe), summary)
            except Exception as exc:  # noqa: BLE001
                self._signals.finished.emit(False, "", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_install_progress(self, pct: int, msg: str) -> None:
        self.prog_bar.setValue(max(0, min(100, int(pct))))
        self.lbl_prog_status.setText(msg)

    def _on_install_finished(self, ok: bool, exe_path: str, detail: str) -> None:
        self._installing = False
        if ok:
            self._installed_exe = exe_path
            self.lbl_prog_title.setText(tr("安装已完成"))
            self.lbl_summary.setText(detail)
            self.chk_launch_now.show()
            self.btn_next.setText(tr("完成"))
            self.btn_next.setEnabled(True)
            self.btn_cancel.setEnabled(False)
        else:
            self.lbl_prog_title.setText(tr("安装未能完成"))
            self.lbl_prog_status.setText(detail)
            self.lbl_prog_status.setStyleSheet(f"font-size: 13px; color: {T.DANGER};")
            self.btn_back.setVisible(True)
            self.btn_cancel.setEnabled(True)
            self.btn_next.setText(tr("重试"))
            self.btn_next.setEnabled(True)


def run_setup_wizard(app: QtWidgets.QApplication | None = None, payload_dir: str = "") -> int:
    """运行 OrcaView 交互式安装向导。"""
    if app is None:
        app = QtWidgets.QApplication(sys.argv)
    try:
        theme.apply(app)
    except Exception:  # noqa: BLE001
        pass
    wiz = SetupWizard(payload_dir=payload_dir)
    wiz.show()
    return 0 if wiz.exec() == QtWidgets.QDialog.DialogCode.Accepted else 1
