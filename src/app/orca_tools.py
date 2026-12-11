# -*- coding: utf-8 -*-
"""app.orca_tools —— ORCA 官方配套转换与后处理实用工具图形化调用封装。

支持：
1. orca_2mkl  — GBW / QRO / UNO 波函数转换为 Molden / 扩展 Molden / MKL（可选立即载入预览）
2. orca_plot  — 非交互管道驱动生成电子密度 / 自旋密度 / 指定分子轨道 Gaussian .cube 格点
3. orca_2aim  — GBW 转换为 WFN / WFX 拓扑波函数文件（供 QTAIM / ELF / Multiwfn 使用）
4. orca_2json — ORCA 6 GBW 转换为标准 JSON 波函数与积分数据文件
5. orca_mapspc — 从 .out / .hess 展宽导出官方 .dat / .stk 光谱数据文件

同时兼容本机 Windows `orca_dir` 与 WSL 子系统 `wsl_orca_dir`。
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from core import settings, ui_tokens as T
from core.i18n import tr
from core.tasks import run_in_background

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def win_to_wsl_path(win_path: str) -> str:
    """将 Windows 绝对路径（含盘符、\\\\?\\ 前缀或 \\\\wsl.localhost\\ 路径）转换为 WSL Linux 路径。"""
    raw = str(win_path or "").strip()
    if raw.startswith("\\\\?\\"):
        raw = raw[4:]
    norm = raw.replace("\\", "/")
    m_wsl = re.match(r"^//(?:wsl\.localhost|wsl\$)/[^/]+(/.*)$", norm, flags=re.IGNORECASE)
    if m_wsl:
        return m_wsl.group(1) or "/"
    p = os.path.abspath(raw).replace("\\", "/")
    m = re.match(r"^([A-Za-z]):/(.*)$", p)
    if m:
        return f"/mnt/{m.group(1).lower()}/{m.group(2)}"
    return p


def resolve_orca_tool_runner(parent, tool_stem: str, ensure_orca_dir_cb=None) -> tuple[str, str] | None:
    """定位指定 ORCA 工具（如 'orca_2mkl'），返回 ('win', exe_path) 或 ('wsl', linux_bin_path)。"""
    from modules.job_runner.runner import detect_orca_dir

    win_dir = detect_orca_dir()
    if win_dir and os.path.isdir(win_dir):
        cand = os.path.abspath(os.path.join(win_dir, f"{tool_stem}.exe"))
        if os.path.isfile(cand):
            return ("win", cand)
        cand_plain = os.path.abspath(os.path.join(win_dir, tool_stem))
        if os.path.isfile(cand_plain):
            return ("win", cand_plain)

    wsl_dir = str(settings.get("wsl_orca_dir", "") or "").strip().rstrip("/")
    if wsl_dir and os.name == "nt" and shutil.which("wsl.exe"):
        return ("wsl", f"{wsl_dir}/{tool_stem}")

    if callable(ensure_orca_dir_cb):
        picked_dir = ensure_orca_dir_cb(
            require_2mkl=(tool_stem == "orca_2mkl"),
            reason=tr("调用 {tool}").format(tool=tool_stem),
        )
        if picked_dir:
            cand = os.path.abspath(os.path.join(picked_dir, f"{tool_stem}.exe"))
            if os.path.isfile(cand):
                return ("win", cand)
            cand_plain = os.path.abspath(os.path.join(picked_dir, tool_stem))
            if os.path.isfile(cand_plain):
                return ("win", cand_plain)
            QMessageBox.warning(
                parent,
                tr("未找到工具程序"),
                tr("在所选 ORCA 目录中未找到 {exe}：\n{dir}").format(
                    exe=f"{tool_stem}.exe", dir=picked_dir
                ),
            )
    return None


def _decode_pipe_bytes(raw: bytes | None) -> str:
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        import locale

        enc = locale.getpreferredencoding(False) or "utf-8"
        return raw.decode(enc, errors="replace")


def _run_tool_cmd(
    mode: str,
    bin_path: str,
    args: list[str],
    *,
    cwd: str,
    stdin_text: str | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess:
    if mode == "wsl":
        wsl_cwd = win_to_wsl_path(cwd)
        quoted_args = " ".join(shlex.quote(a) for a in args)
        sh_cmd = f"cd {shlex.quote(wsl_cwd)} && {shlex.quote(bin_path)} {quoted_args}"
        cmd = ["wsl.exe", "-e", "sh", "-c", sh_cmd]
        run_cwd = cwd if os.path.isdir(cwd) else None
    else:
        cmd = [os.path.abspath(bin_path), *args]
        run_cwd = cwd
    stdin_bytes = stdin_text.encode("utf-8") if stdin_text is not None else None
    raw_res = subprocess.run(
        cmd,
        cwd=run_cwd,
        input=stdin_bytes,
        text=False,
        capture_output=True,
        timeout=timeout,
        creationflags=_NO_WIN if os.name == "nt" else 0,
        check=False,
    )
    return subprocess.CompletedProcess(
        args=raw_res.args,
        returncode=raw_res.returncode,
        stdout=_decode_pipe_bytes(raw_res.stdout),
        stderr=_decode_pipe_bytes(raw_res.stderr),
    )


def companion_file_for_current(current_path: str | None, exts: tuple[str, ...]) -> str:
    """若当前打开文档本身或其同目录同名文件匹配目标后缀，返回该路径供弹窗自动预填。"""
    if not current_path:
        return ""
    p = Path(current_path)
    low = p.suffix.lower()
    if low in exts and p.is_file():
        return str(p)
    stem_base = p.name
    for tail in (".molden.input", ".molden", ".orcaview.json", ".out", ".log", ".inp", ".xyz", ".hess", ".gbw"):
        if stem_base.lower().endswith(tail):
            stem_base = stem_base[: -len(tail)]
            break
    for ext in exts:
        cand = p.parent / f"{stem_base}{ext}"
        if cand.is_file():
            return str(cand)
    return ""


def _make_file_picker_row(
    dlg: QDialog,
    initial_path: str,
    dialog_title: str,
    file_filter: str,
) -> tuple[QWidget, QLineEdit]:
    wrap = QWidget(dlg)
    row = QHBoxLayout(wrap)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    edit = QLineEdit(initial_path, wrap)
    edit.setMinimumWidth(280)
    btn = QPushButton(tr("浏览…"), wrap)

    def _pick():
        start_dir = str(Path(edit.text().strip()).parent) if edit.text().strip() else str(settings.get("last_dir", "") or "")
        fp, _ = QFileDialog.getOpenFileName(dlg, dialog_title, start_dir, file_filter)
        if fp:
            edit.setText(fp)

    btn.clicked.connect(_pick)
    row.addWidget(edit, 1)
    row.addWidget(btn)
    return wrap, edit


def run_orca_2mkl_dialog(main_win) -> None:
    """图形化运行 orca_2mkl：将 .gbw / .qro / .uno 转为 .molden.input / .emolden / .mkl。"""
    runner = resolve_orca_tool_runner(main_win, "orca_2mkl", main_win._ensure_orca_dir)
    if runner is None:
        return
    mode, bin_path = runner
    prefill = companion_file_for_current(getattr(main_win, "_current_path", None), (".gbw", ".qro", ".uno", ".uco"))

    dlg = QDialog(main_win)
    dlg.setWindowTitle(tr("orca_2mkl — 波函数转 Molden 轨道文件"))
    dlg.setMinimumWidth(460)
    lay = QVBoxLayout(dlg)
    lay.setSpacing(10)

    desc = QLabel(
        tr("调用 ORCA 官方 orca_2mkl 工具将二进制波函数（.gbw / .qro / .uno）转换为可视化轨道文件。"),
        dlg,
    )
    desc.setWordWrap(True)
    desc.setStyleSheet(f"color: {T.TEXT_2}; font-size: 12px;")
    lay.addWidget(desc)

    form = QFormLayout()
    form.setSpacing(8)
    fp_row, edit_fp = _make_file_picker_row(
        dlg, prefill, tr("选择波函数文件"), tr("ORCA 波函数 (*.gbw *.qro *.uno *.uco);;所有文件 (*)")
    )
    form.addRow(tr("波函数文件："), fp_row)

    combo_fmt = QComboBox(dlg)
    combo_fmt.addItem(tr("标准 Molden (.molden.input，推荐)"), "-molden")
    combo_fmt.addItem(tr("扩展 Molden (-emolden)"), "-emolden")
    combo_fmt.addItem(tr("Molekel 格式 (-mkl)"), "-mkl")
    form.addRow(tr("输出格式："), combo_fmt)

    chk_load = QCheckBox(tr("转换完成后立即在三维窗口载入分子与轨道"), dlg)
    chk_load.setChecked(True)
    form.addRow("", chk_load)
    lay.addLayout(form)

    btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
    btns.button(QDialogButtonBox.Ok).setText(tr("开始转换"))
    btns.button(QDialogButtonBox.Cancel).setText(tr("取消"))
    btns.accepted.connect(dlg.accept)
    btns.rejected.connect(dlg.reject)
    lay.addWidget(btns)

    if dlg.exec() != QDialog.Accepted:
        return
    src_path = Path(edit_fp.text().strip())
    if not src_path.is_file():
        QMessageBox.warning(main_win, tr("文件不存在"), tr("请选择有效的波函数文件。"))
        return

    flag = str(combo_fmt.currentData() or "-molden")
    want_open = bool(chk_load.isChecked())
    cwd = str(src_path.parent)
    is_gbw = src_path.suffix.lower() == ".gbw"
    out_ext = ".molden.input" if "molden" in flag else ".mkl"
    if is_gbw:
        base_arg = src_path.stem
        cli_args = [base_arg, flag]
    else:
        base_arg = src_path.name
        cli_args = [src_path.stem, flag, "-anyorbs", base_arg]
    expected_out = src_path.with_name(f"{src_path.stem}{out_ext}")

    main_win.lbl_status.setText(tr("正在运行 orca_2mkl：{name} …").format(name=src_path.name))

    def _work():
        res = _run_tool_cmd(mode, bin_path, cli_args, cwd=cwd)
        out_file = expected_out
        if not out_file.is_file():
            alt = src_path.with_suffix(".molden")
            if alt.is_file():
                out_file = alt
        if res.returncode != 0 and not out_file.is_file():
            err_msg = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
            raise RuntimeError(err_msg[-400:])
        return str(out_file)

    def _done(out_str, err):
        if err is not None or not out_str:
            main_win.lbl_status.setText(tr("orca_2mkl 转换失败"))
            QMessageBox.warning(main_win, tr("orca_2mkl 转换失败"), str(err))
            return
        main_win.lbl_status.setText(tr("已生成：{path}").format(path=out_str))
        if want_open and os.path.isfile(out_str) and out_str.lower().endswith((".molden", ".input")):
            main_win.open_file(out_str)

    run_in_background(_work, on_done=_done)


def run_orca_plot_dialog(main_win) -> None:
    """图形化非交互驱动 orca_plot：从 .gbw 一键生成电子密度 / 自旋密度 / 分子轨道 Gaussian .cube。"""
    runner = resolve_orca_tool_runner(main_win, "orca_plot", main_win._ensure_orca_dir)
    if runner is None:
        return
    mode, bin_path = runner
    prefill = companion_file_for_current(getattr(main_win, "_current_path", None), (".gbw",))

    dlg = QDialog(main_win)
    dlg.setWindowTitle(tr("orca_plot — GBW 生成 Cube 格点文件"))
    dlg.setMinimumWidth(460)
    lay = QVBoxLayout(dlg)
    lay.setSpacing(10)

    desc = QLabel(
        tr("后台自动驱动 orca_plot 生成标准 Gaussian .cube 格点文件（无需命令行交互输入）。"),
        dlg,
    )
    desc.setWordWrap(True)
    desc.setStyleSheet(f"color: {T.TEXT_2}; font-size: 12px;")
    lay.addWidget(desc)

    form = QFormLayout()
    form.setSpacing(8)
    fp_row, edit_fp = _make_file_picker_row(
        dlg, prefill, tr("选择 .gbw 波函数文件"), tr("ORCA 波函数 (*.gbw);;所有文件 (*)")
    )
    form.addRow(tr("GBW 文件："), fp_row)

    combo_kind = QComboBox(dlg)
    combo_kind.addItem(tr("总电子密度 (Electron Density)"), ("2", False))
    combo_kind.addItem(tr("自旋密度 (Spin Density)"), ("3", False))
    combo_kind.addItem(tr("指定分子轨道波函数 ψ (MO)"), ("1", True))
    form.addRow(tr("物理量类型："), combo_kind)

    mo_wrap = QWidget(dlg)
    mo_row = QHBoxLayout(mo_wrap)
    mo_row.setContentsMargins(0, 0, 0, 0)
    mo_row.setSpacing(8)
    spin_mo = QSpinBox(mo_wrap)
    spin_mo.setRange(0, 99999)
    spin_mo.setValue(0)
    spin_mo.setPrefix("MO #")
    combo_op = QComboBox(mo_wrap)
    combo_op.addItem(tr("Alpha (0)"), "0")
    combo_op.addItem(tr("Beta (1)"), "1")
    mo_row.addWidget(spin_mo, 1)
    mo_row.addWidget(combo_op, 1)
    form.addRow(tr("轨道编号与自旋："), mo_wrap)

    def _sync_mo_vis(_i=0):
        _, is_mo = combo_kind.currentData() or ("2", False)
        mo_wrap.setEnabled(bool(is_mo))

    combo_kind.currentIndexChanged.connect(_sync_mo_vis)
    _sync_mo_vis()

    combo_grid = QComboBox(dlg)
    for lbl_g, ng in (
        (tr("快速预览 (80 × 80 × 80)"), 80),
        (tr("标准精度 (100 × 100 × 100，推荐)"), 100),
        (tr("精细出版 (120 × 120 × 120)"), 120),
        (tr("超细格点 (160 × 160 × 160)"), 160),
    ):
        combo_grid.addItem(lbl_g, ng)
    combo_grid.setCurrentIndex(1)
    form.addRow(tr("三维网格点数："), combo_grid)

    chk_open = QCheckBox(tr("生成完成后立即在三维窗口打开该 .cube 文件"), dlg)
    chk_open.setChecked(True)
    form.addRow("", chk_open)
    lay.addLayout(form)

    btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
    btns.button(QDialogButtonBox.Ok).setText(tr("生成 Cube"))
    btns.button(QDialogButtonBox.Cancel).setText(tr("取消"))
    btns.accepted.connect(dlg.accept)
    btns.rejected.connect(dlg.reject)
    lay.addWidget(btns)

    if dlg.exec() != QDialog.Accepted:
        return
    src_path = Path(edit_fp.text().strip())
    if not src_path.is_file():
        QMessageBox.warning(main_win, tr("文件不存在"), tr("请选择有效的 .gbw 文件。"))
        return

    ptype, is_mo = combo_kind.currentData() or ("2", False)
    mo_idx = int(spin_mo.value())
    mo_op = str(combo_op.currentData() or "0")
    ngrid = int(combo_grid.currentData() or 100)
    want_open = bool(chk_open.isChecked())
    cwd = str(src_path.parent)

    # ORCA orca_plot 交互菜单序列：1=选类型, [2=轨道号, 3=自旋], 4=网格数, 5->7=Gaussian Cube, 11=生成, 12=退出
    cmds = ["1", ptype]
    if is_mo:
        cmds.extend(["2", str(mo_idx), "3", mo_op])
    cmds.extend(["4", str(ngrid), "5", "7", "11", "12", ""])
    stdin_payload = "\n".join(cmds)
    t_before = time.time() - 1.0

    main_win.lbl_status.setText(tr("正在运行 orca_plot 生成 Cube：{name} …").format(name=src_path.name))

    def _work():
        res = _run_tool_cmd(mode, bin_path, [src_path.name, "-i"], cwd=cwd, stdin_text=stdin_payload)
        cubes = sorted(
            (p for p in src_path.parent.glob(f"{src_path.stem}*.cube") if p.stat().st_mtime >= t_before),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not cubes:
            err_msg = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
            raise RuntimeError(err_msg[-400:] or tr("未检测到新生成的 .cube 文件"))
        return str(cubes[0])

    def _done(cube_str, err):
        if err is not None or not cube_str:
            main_win.lbl_status.setText(tr("orca_plot 生成失败"))
            QMessageBox.warning(main_win, tr("orca_plot 生成失败"), str(err))
            return
        main_win.lbl_status.setText(tr("已生成 Cube：{path}").format(path=cube_str))
        if want_open and os.path.isfile(cube_str):
            main_win.open_file(cube_str)

    run_in_background(_work, on_done=_done)


def run_orca_simple_gbw_tool(main_win, tool_stem: str) -> None:
    """运行单参数 GBW 转换工具：orca_2aim（导出 WFN/WFX）或 orca_2json（导出 JSON）。"""
    runner = resolve_orca_tool_runner(main_win, tool_stem, main_win._ensure_orca_dir)
    if runner is None:
        return
    mode, bin_path = runner
    prefill = companion_file_for_current(getattr(main_win, "_current_path", None), (".gbw",))
    start_target = prefill or str(settings.get("last_dir", "") or "")
    gbw, _ = QFileDialog.getOpenFileName(
        main_win,
        tr("{tool} — 选择 .gbw 波函数文件").format(tool=tool_stem),
        start_target,
        tr("ORCA 波函数 (*.gbw);;所有文件 (*)"),
    )
    if not gbw:
        return
    src_path = Path(gbw)
    cwd = str(src_path.parent)
    main_win.lbl_status.setText(tr("正在运行 {tool}：{name} …").format(tool=tool_stem, name=src_path.name))
    t_before = time.time() - 1.0

    def _work():
        res = _run_tool_cmd(mode, bin_path, [src_path.stem], cwd=cwd)
        exts = (".wfx", ".wfn") if tool_stem == "orca_2aim" else (".json",)
        found = [
            src_path.with_suffix(ext)
            for ext in exts
            if src_path.with_suffix(ext).is_file() and src_path.with_suffix(ext).stat().st_mtime >= t_before
        ]
        if not found:
            found = [src_path.with_suffix(ext) for ext in exts if src_path.with_suffix(ext).is_file()]
        if res.returncode != 0 and not found:
            err_msg = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
            raise RuntimeError(err_msg[-400:])
        return ", ".join(str(p) for p in found) if found else str(src_path.parent)

    def _done(out_paths, err):
        if err is not None:
            main_win.lbl_status.setText(tr("{tool} 执行失败").format(tool=tool_stem))
            QMessageBox.warning(main_win, tr("{tool} 执行失败").format(tool=tool_stem), str(err))
            return
        main_win.lbl_status.setText(tr("{tool} 已导出：{paths}").format(tool=tool_stem, paths=out_paths))

    run_in_background(_work, on_done=_done)


def run_orca_mapspc_dialog(main_win) -> None:
    """图形化运行 orca_mapspc：从 .out / .hess 导出官方展宽谱图文件 (.dat / .stk)。"""
    runner = resolve_orca_tool_runner(main_win, "orca_mapspc", main_win._ensure_orca_dir)
    if runner is None:
        return
    mode, bin_path = runner
    prefill = companion_file_for_current(getattr(main_win, "_current_path", None), (".out", ".log", ".hess"))

    dlg = QDialog(main_win)
    dlg.setWindowTitle(tr("orca_mapspc — 官方光谱展宽数据导出"))
    dlg.setMinimumWidth(450)
    lay = QVBoxLayout(dlg)
    lay.setSpacing(10)

    desc = QLabel(
        tr("调用 ORCA 官方 orca_mapspc 从输出文件或 Hessian 文件生成展宽曲线 (.dat) 与离散棒谱 (.stk)。"),
        dlg,
    )
    desc.setWordWrap(True)
    desc.setStyleSheet(f"color: {T.TEXT_2}; font-size: 12px;")
    lay.addWidget(desc)

    form = QFormLayout()
    form.setSpacing(8)
    fp_row, edit_fp = _make_file_picker_row(
        dlg, prefill, tr("选择 ORCA 输出或 Hessian 文件"), tr("ORCA 输出 / Hessian (*.out *.log *.hess);;所有文件 (*)")
    )
    form.addRow(tr("源文件："), fp_row)

    combo_spec = QComboBox(dlg)
    for lbl_s, code in (
        (tr("IR — 红外光谱"), "IR"),
        (tr("RAMAN — 拉曼光谱"), "RAMAN"),
        (tr("ABS — 紫外-可见吸收光谱"), "ABS"),
        (tr("CD — 电子圆二色谱 (ECD)"), "CD"),
        (tr("VCD — 振动圆二色谱"), "VCD"),
        (tr("SOCABS — 旋轨耦合吸收光谱"), "SOCABS"),
        (tr("XAS — X 射线吸收光谱"), "XAS"),
    ):
        combo_spec.addItem(lbl_s, code)
    form.addRow(tr("光谱类型："), combo_spec)

    combo_unit = QComboBox(dlg)
    combo_unit.addItem(tr("波数 cm⁻¹ (-cm)"), "-cm")
    combo_unit.addItem(tr("电子伏特 eV (-eV)"), "-eV")
    form.addRow(tr("横轴单位："), combo_unit)

    spin_w = QDoubleSpinBox(dlg)
    spin_w.setRange(0.01, 5000.0)
    spin_w.setDecimals(2)
    spin_w.setValue(20.0)
    form.addRow(tr("半峰宽 (FWHM)："), spin_w)
    lay.addLayout(form)

    btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
    btns.button(QDialogButtonBox.Ok).setText(tr("导出谱图数据"))
    btns.button(QDialogButtonBox.Cancel).setText(tr("取消"))
    btns.accepted.connect(dlg.accept)
    btns.rejected.connect(dlg.reject)
    lay.addWidget(btns)

    if dlg.exec() != QDialog.Accepted:
        return
    src_path = Path(edit_fp.text().strip())
    if not src_path.is_file():
        QMessageBox.warning(main_win, tr("文件不存在"), tr("请选择有效的 .out 或 .hess 文件。"))
        return

    spec_code = str(combo_spec.currentData() or "IR")
    unit_flag = str(combo_unit.currentData() or "-cm")
    fwhm_val = f"{float(spin_w.value()):g}"
    cwd = str(src_path.parent)
    cli_args = [src_path.name, spec_code, unit_flag, f"-w{fwhm_val}"]
    main_win.lbl_status.setText(tr("正在运行 orca_mapspc ({code})…").format(code=spec_code))

    def _work():
        res = _run_tool_cmd(mode, bin_path, cli_args, cwd=cwd)
        dat_candidates = list(src_path.parent.glob(f"{src_path.name}*.dat"))
        if res.returncode != 0 and not dat_candidates:
            err_msg = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
            raise RuntimeError(err_msg[-400:])
        return str(dat_candidates[0]) if dat_candidates else str(src_path.parent)

    def _done(out_str, err):
        if err is not None:
            main_win.lbl_status.setText(tr("orca_mapspc 导出失败"))
            QMessageBox.warning(main_win, tr("orca_mapspc 导出失败"), str(err))
            return
        main_win.lbl_status.setText(tr("orca_mapspc 已导出：{path}").format(path=out_str))

    run_in_background(_work, on_done=_done)
