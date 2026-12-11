# -*- coding: utf-8 -*-
"""display.settings_dialog —— ORCA View 商业级系统设置中心（5 分区 + 实时生效 + 中英双语）。

架构约束：仅依赖标准库、PySide6、core（settings / ui_tokens / i18n）与 display.ui_kit，
禁止 import app / modules / parsing / file_output。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QScrollArea, QSlider, QSpinBox, QStackedWidget, QVBoxLayout,
    QWidget,
)

from core import i18n, settings
from core import ui_tokens as T
from core.i18n import tr
from .ui_kit import (
    DangerButton, FormGrid, PrimaryButton, SecondaryButton, Section,
    ToggleSwitch, draw_line_icon, make_font,
)


def _exe_candidates(directory: str, stem: str) -> list[str]:
    names = [f"{stem}.exe", stem] if sys.platform == "win32" else [stem, f"{stem}.exe"]
    return [os.path.join(directory, n) for n in names]


def _probe_orca_dir(directory: str) -> dict[str, bool]:
    """检测目录中是否存在 orca / orca_2mkl / orca_plot 可执行程序。"""
    d = str(directory or "").strip()
    if not d or not os.path.isdir(d):
        return {"orca": False, "orca_2mkl": False, "orca_plot": False}
    return {
        tool: any(os.path.isfile(p) for p in _exe_candidates(d, tool))
        for tool in ("orca", "orca_2mkl", "orca_plot")
    }


def _auto_detect_orca_dir() -> str:
    """无外部依赖探测本机 ORCA 安装目录：已保存设置 -> 环境变量 -> PATH -> 常见目录。"""
    saved = settings.resolve_orca_dir()
    if saved and _probe_orca_dir(saved)["orca"]:
        return saved
    for env_key in ("ORCA_DIR", "ORCA_HOME", "ORCA_PATH"):
        val = str(os.environ.get(env_key, "") or "").strip()
        if not val:
            continue
        cand = os.path.dirname(val) if os.path.isfile(val) else val
        if os.path.isdir(cand) and _probe_orca_dir(cand)["orca"]:
            return cand
    which_orca = shutil.which("orca")
    if which_orca:
        cand = os.path.dirname(os.path.abspath(which_orca))
        if _probe_orca_dir(cand)["orca"]:
            return cand
    roots = (
        ["D:\\Apps", "C:\\Apps", "E:\\Apps", "C:\\", "D:\\", "E:\\", "F:\\", "C:\\Program Files"]
        if sys.platform == "win32" else ["/opt", "/usr/local"]
    )
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            for entry in sorted(os.scandir(root), key=lambda e: e.name.lower(), reverse=True):
                if entry.is_dir() and "orca" in entry.name.lower():
                    if _probe_orca_dir(entry.path)["orca"]:
                        return entry.path
        except OSError:
            continue
    return ""


def _format_bytes(nbytes: int) -> str:
    val = float(max(0, int(nbytes)))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} GB"


def _open_folder_in_os(path: str, parent: QWidget | None = None) -> None:
    target = str(path or "").strip()
    if not target or not os.path.isdir(target):
        QMessageBox.warning(parent, tr("设置"), tr("无法打开目录：{path}", path=target or "—"))
        return
    try:
        if sys.platform == "win32":
            os.startfile(target)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
    except OSError:
        QMessageBox.warning(parent, tr("设置"), tr("无法打开目录：{path}", path=target))


class _NavItem:
    def __init__(self, key: str, icon_name: str, label_zh: str):
        self.key = key
        self.icon_name = icon_name
        self.label_zh = label_zh


_NAV_ITEMS: tuple[_NavItem, ...] = (
    _NavItem("general", "globe", "常规与语言"),
    _NavItem("display", "sliders", "三维显示"),
    _NavItem("orca", "cpu", "ORCA 与计算"),
    _NavItem("interaction", "mouse", "交互与快捷键"),
    _NavItem("storage", "folder", "导出与缓存"),
)


class SettingsDialog(QDialog):
    """商业级统一系统设置中心（左导航 + 右分区表单 + 应用 / 确定 / 恢复默认）。"""

    settings_applied = Signal(dict)

    def __init__(self, parent: QWidget | None = None, *, initial_tab: str = "general"):
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setMinimumSize(740, 490)
        self.resize(820, 550)
        self._bg_hex = "#FFFFFF"
        self._tab_keys = [item.key for item in _NAV_ITEMS]
        self._build_ui()
        self._load_from_settings()
        self.open_tab(initial_tab)

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"QDialog#settingsDialog {{ background: {T.SURFACE}; }}"
            f"QListWidget#settingsNav {{ background: {T.CHROME}; border: none;"
            f" border-right: 1px solid {T.LINE}; padding: 10px 8px; outline: none; }}"
            f"QListWidget#settingsNav::item {{ color: {T.TEXT_2}; border-radius: {T.RADIUS_CONTROL}px;"
            " padding: 9px 10px; margin-bottom: 3px; font-size: 12.5px; }"
            f"QListWidget#settingsNav::item:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
            f"QListWidget#settingsNav::item:selected {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
            " font-weight: 600; }"
            f"QScrollArea#settingsScroll {{ background: {T.SURFACE}; border: none; }}"
            f"QLineEdit, QComboBox, QSpinBox {{ background: {T.SURFACE}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE_STRONG}; border-radius: {T.RADIUS_CONTROL}px;"
            " padding: 3px 8px; min-height: 24px; }"
            f"QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {T.ACCENT}; }}"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.nav = QListWidget(self)
        self.nav.setObjectName("settingsNav")
        self.nav.setFixedWidth(210)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setIconSize(QSize(16, 16))
        self.nav.setSpacing(1)
        for item in _NAV_ITEMS:
            li = QListWidgetItem(draw_line_icon(item.icon_name, 16, T.TEXT_2), tr(item.label_zh))
            li.setData(Qt.ItemDataRole.UserRole, item.key)
            self.nav.addItem(li)
        self.nav.currentRowChanged.connect(self._on_nav_changed)
        body.addWidget(self.nav)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._wrap_scroll(self._build_general_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_display_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_orca_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_interaction_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_storage_page()))
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)

        footer = QFrame(self)
        footer.setObjectName("settingsFooter")
        footer.setStyleSheet(
            f"QFrame#settingsFooter {{ background: {T.CHROME}; border-top: 1px solid {T.LINE}; }}"
        )
        frow = QHBoxLayout(footer)
        frow.setContentsMargins(16, 10, 16, 10)
        frow.setSpacing(8)
        self.btn_reset = DangerButton(tr("恢复默认设置"), footer)
        self.btn_reset.clicked.connect(self._on_reset_clicked)
        frow.addWidget(self.btn_reset)
        frow.addStretch(1)
        self.btn_cancel = SecondaryButton(tr("取消"), footer)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_apply = SecondaryButton(tr("应用"), footer)
        self.btn_apply.clicked.connect(self._apply_changes)
        self.btn_ok = PrimaryButton(tr("确定"), footer)
        self.btn_ok.clicked.connect(self._accept_changes)
        frow.addWidget(self.btn_cancel)
        frow.addWidget(self.btn_apply)
        frow.addWidget(self.btn_ok)
        outer.addWidget(footer)

        self.setWindowTitle(tr("设置"))

    @staticmethod
    def _wrap_scroll(widget: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setObjectName("settingsScroll")
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setWidget(widget)
        return sc

    @staticmethod
    def _make_page() -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        page.setStyleSheet(f"background: {T.SURFACE};")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 18, 24, 20)
        lay.setSpacing(18)
        return page, lay

    # ------------------------------------------------------------ Tab 0: 常规与语言

    def _build_general_page(self) -> QWidget:
        page, lay = self._make_page()

        self._sec_lang = Section(tr("语言与单位"), parent=page)
        fg = FormGrid(self._sec_lang, label_width=176)

        self.combo_lang = QComboBox(page)
        for code, label in i18n.LANGUAGES:
            self.combo_lang.addItem(f"{label} ({code})", code)
        fg.add_row(tr("界面语言"), self.combo_lang)

        self.combo_font_size = QComboBox(page)
        for lbl_tr, pt in (
            (tr("紧凑 (9.5 pt)"), 9.5),
            (tr("标准 (10.5 pt，默认)"), 10.5),
            (tr("偏大 (11.5 pt)"), 11.5),
            (tr("大号 (12.5 pt)"), 12.5),
            (tr("特大 (14.0 pt)"), 14.0),
        ):
            self.combo_font_size.addItem(lbl_tr, pt)
        fg.add_row(tr("界面字号"), self.combo_font_size)

        win_box = QWidget(page)
        win_col = QVBoxLayout(win_box)
        win_col.setContentsMargins(0, 0, 0, 0)
        win_col.setSpacing(6)
        self.combo_win_preset = QComboBox(win_box)
        for lbl_tr, wh in (
            (tr("标准 1000 × 640（默认）"), (1000, 640)),
            (tr("适中 1120 × 720"), (1120, 720)),
            (tr("大窗 1248 × 792"), (1248, 792)),
            (tr("宽屏 1440 × 900"), (1440, 900)),
            (tr("高清大屏 1600 × 960"), (1600, 960)),
            (tr("自定义"), None),
        ):
            self.combo_win_preset.addItem(lbl_tr, wh)
        self.combo_win_preset.currentIndexChanged.connect(self._on_win_preset_changed)
        win_col.addWidget(self.combo_win_preset)

        win_custom_row = QHBoxLayout()
        win_custom_row.setContentsMargins(0, 0, 0, 0)
        win_custom_row.setSpacing(6)
        self.spin_win_w = QSpinBox(win_box)
        self.spin_win_w.setRange(800, 3840)
        self.spin_win_w.setSingleStep(20)
        self.spin_win_w.setSuffix(" px")
        self.spin_win_w.valueChanged.connect(self._sync_win_preset_from_spins)
        self.spin_win_h = QSpinBox(win_box)
        self.spin_win_h.setRange(540, 2160)
        self.spin_win_h.setSingleStep(20)
        self.spin_win_h.setSuffix(" px")
        self.spin_win_h.valueChanged.connect(self._sync_win_preset_from_spins)
        lbl_x = QLabel("×", win_box)
        lbl_x.setStyleSheet(f"color: {T.TEXT_2};")
        self.btn_use_cur_win = SecondaryButton(tr("读取当前窗口"), win_box)
        self.btn_use_cur_win.clicked.connect(self._fill_current_window_size)
        win_custom_row.addWidget(self.spin_win_w, 1)
        win_custom_row.addWidget(lbl_x)
        win_custom_row.addWidget(self.spin_win_h, 1)
        win_custom_row.addWidget(self.btn_use_cur_win)
        win_col.addLayout(win_custom_row)
        fg.add_row(tr("默认窗口尺寸"), win_box)

        self.lbl_lang_hint = QLabel(
            tr("主界面、设置中心与主要结果分析面板支持英文；建模器、作业监控与输入生成器暂仅提供中文"),
            page,
        )
        self.lbl_lang_hint.setWordWrap(True)
        self.lbl_lang_hint.setFont(make_font(T.FONT_CAPTION))
        self.lbl_lang_hint.setStyleSheet(f"color: {T.TEXT_3};")
        fg.add_full(self.lbl_lang_hint)

        self.combo_energy_unit = QComboBox(page)
        for lbl_zh, key in (
            ("Hartree (Eh)", "Eh"),
            ("电子伏特 (eV)", "eV"),
            ("千卡/摩尔 (kcal/mol)", "kcal/mol"),
        ):
            self.combo_energy_unit.addItem(tr(lbl_zh), key)
        fg.add_row(tr("能量显示单位"), self.combo_energy_unit)

        self.combo_length_unit = QComboBox(page)
        for lbl_zh, key in (("埃 (Å)", "A"), ("玻尔 (Bohr)", "bohr")):
            self.combo_length_unit.addItem(tr(lbl_zh), key)
        fg.add_row(tr("长度显示单位"), self.combo_length_unit)

        self._sec_lang.addWidget(fg)
        lay.addWidget(self._sec_lang)

        self._sec_doc = Section(tr("文档"), parent=page)
        self.chk_auto_show_results = ToggleSwitch(tr("打开文件时自动显示结果面板（优化曲线等）"), page)
        self.chk_auto_show_results.setToolTip(
            tr("开启后，打开 .out 等计算结果文件时自动展开右侧优化曲线、振动、轨道、电荷等结果面板")
        )
        self._sec_doc.addWidget(self.chk_auto_show_results)
        self.chk_confirm_unsaved = ToggleSwitch(tr("关闭前提示未保存修改"), page)
        self._sec_doc.addWidget(self.chk_confirm_unsaved)
        self.chk_watch_files = ToggleSwitch(tr("自动加载已打开文件的外部更新"), page)
        self.chk_watch_files.setToolTip(
            tr("默认开启：当已打开文件被外部程序（如正在运行的 ORCA）更新后，自动重载结构并同步刷新右侧结果展示")
        )
        self._sec_doc.addWidget(self.chk_watch_files)
        self.chk_startup_disclaimer = ToggleSwitch(tr("启动时显示免责声明"), page)
        self.chk_startup_disclaimer.setToolTip(tr("每次启动软件时显示项目免责声明窗口"))
        self._sec_doc.addWidget(self.chk_startup_disclaimer)
        lay.addWidget(self._sec_doc)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 1: 三维显示

    def _build_display_page(self) -> QWidget:
        page, lay = self._make_page()

        self._sec_mol = Section(tr("分子外观"), parent=page)
        fg = FormGrid(self._sec_mol, label_width=176)

        self.combo_preset = QComboBox(page)
        self.combo_preset.setIconSize(QSize(26, 14))
        self._loaded_preset: str = "motong"
        self._preset_dirty: bool = False
        from display.icons import make_skeleton_icon
        from vendor.orcaview.molecule import SKELETON_PRESETS
        for key, spec in SKELETON_PRESETS.items():
            self.combo_preset.addItem(make_skeleton_icon(key, spec=spec), tr(spec["label"]), key)
            self.combo_preset.setItemData(self.combo_preset.count() - 1, spec.get("tip", ""), Qt.ItemDataRole.ToolTipRole)
        self.combo_preset.activated.connect(lambda _i=0: setattr(self, "_preset_dirty", True))
        fg.add_row(tr("默认骨架样式"), self.combo_preset)

        self.combo_mesh_quality = QComboBox(page)
        for lbl_zh, key in (
            ("流畅", "balanced"),
            ("标准", "high"),
            ("高清", "ultra"),
            ("极致", "extreme"),
        ):
            self.combo_mesh_quality.addItem(tr(lbl_zh), key)
        fg.add_row(tr("网格精细度"), self.combo_mesh_quality)

        bg_row_w = QWidget(page)
        bg_row = QHBoxLayout(bg_row_w)
        bg_row.setContentsMargins(0, 0, 0, 0)
        bg_row.setSpacing(6)
        self.btn_bg_swatch = QPushButton(bg_row_w)
        self.btn_bg_swatch.setFixedSize(56, 26)
        self.btn_bg_swatch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bg_swatch.clicked.connect(self._pick_bg_color)
        self.lbl_bg_hex = QLabel("#FFFFFF", bg_row_w)
        self.lbl_bg_hex.setFont(make_font(T.FONT_CAPTION, mono=True))
        self.lbl_bg_hex.setStyleSheet(f"color: {T.TEXT_2};")
        btn_white = SecondaryButton(tr("白色"), bg_row_w)
        btn_white.setFixedHeight(26)
        btn_white.clicked.connect(lambda: self._set_bg_hex("#FFFFFF"))
        btn_dark = SecondaryButton(tr("深色"), bg_row_w)
        btn_dark.setFixedHeight(26)
        btn_dark.clicked.connect(lambda: self._set_bg_hex("#101418"))
        bg_row.addWidget(self.btn_bg_swatch)
        bg_row.addWidget(self.lbl_bg_hex)
        bg_row.addStretch(1)
        bg_row.addWidget(btn_white)
        bg_row.addWidget(btn_dark)
        fg.add_row(tr("画布背景色"), bg_row_w)

        self.chk_axes = ToggleSwitch(tr("显示左下角 XYZ 坐标轴"), page)
        fg.add_full(self.chk_axes)
        self.chk_nonbonded = ToggleSwitch(tr("默认显示氢键与非共价接触"), page)
        fg.add_full(self.chk_nonbonded)
        self.chk_table_coloring = ToggleSwitch(tr("表格数值按化学意义着色"), page)
        self.chk_table_coloring.setToolTip(
            tr("对 IR/Raman/UV-Vis 强度、原子电荷、键级与化学位移等列表数值按化学惯例着色（如弱峰蓝→强峰红、负电荷红/正电荷蓝）")
        )
        fg.add_full(self.chk_table_coloring)
        self._sec_mol.addWidget(fg)
        lay.addWidget(self._sec_mol)

        self._sec_orb = Section(tr("轨道显示"), parent=page)
        ofg = FormGrid(self._sec_orb, label_width=176)
        self.combo_orb_preset = QComboBox(page)
        for lbl_txt, key in (
            (tr("半透红蓝（默认）"), "semi_red_blue"),
            (tr("经典红蓝"), "classic_glossy"),
            (tr("钴蓝珊瑚（0.0.11 经典）"), "cobalt_coral_glass"),
            (tr("青绿清漆"), "soft_artistic"),
            (tr("青黄高光"), "bright_cy"),
            (tr("靛灰丝绒"), "modern_cool"),
        ):
            self.combo_orb_preset.addItem(lbl_txt, key)
        ofg.add_row(tr("默认轨道样式"), self.combo_orb_preset)

        self.combo_orb_quality = QComboBox(page)
        for lbl_txt, key in (
            (tr("低 (0.20 Å)"), "low"),
            (tr("中 (0.12 Å · 默认)"), "medium"),
            (tr("高 (0.08 Å)"), "high"),
            (tr("极细 (0.055 Å)"), "ultra_high"),
        ):
            self.combo_orb_quality.addItem(lbl_txt, key)
        ofg.add_row(tr("默认轨道网格精度"), self.combo_orb_quality)
        self._sec_orb.addWidget(ofg)
        lay.addWidget(self._sec_orb)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 2: ORCA 与计算

    def _build_orca_page(self) -> QWidget:
        page, lay = self._make_page()

        self._sec_orca_dir = Section(tr("ORCA 安装目录"), parent=page)
        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        self.edit_orca_dir = QLineEdit(page)
        self.edit_orca_dir.setPlaceholderText("C:\\orca_6_0_0")
        self.edit_orca_dir.textChanged.connect(self._refresh_orca_probe)
        btn_browse = SecondaryButton(tr("浏览…"), page)
        btn_browse.clicked.connect(self._browse_orca_dir)
        btn_detect = SecondaryButton(tr("自动探测"), page)
        btn_detect.clicked.connect(self._auto_detect_orca_clicked)
        btn_open = SecondaryButton(tr("打开目录"), page)
        btn_open.clicked.connect(lambda: _open_folder_in_os(self.edit_orca_dir.text().strip(), self))
        dir_row.addWidget(self.edit_orca_dir, 1)
        dir_row.addWidget(btn_browse)
        dir_row.addWidget(btn_detect)
        dir_row.addWidget(btn_open)
        self._sec_orca_dir.addLayout(dir_row)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        self._orca_badges: dict[str, QLabel] = {}
        for tool in ("orca", "orca_2mkl", "orca_plot"):
            lbl = QLabel(f"{tool}: —", page)
            lbl.setFont(make_font(T.FONT_CAPTION, 600))
            self._orca_badges[tool] = lbl
            badge_row.addWidget(lbl)
        badge_row.addStretch(1)
        self._sec_orca_dir.addLayout(badge_row)

        ext_fg = FormGrid(self._sec_orca_dir, label_width=190)
        self.edit_wsl_orca_dir = QLineEdit(page)
        self.edit_wsl_orca_dir.setPlaceholderText("/opt/orca")
        ext_fg.add_row(tr("WSL ORCA 路径"), self.edit_wsl_orca_dir)

        nbo_wrap = QWidget(page)
        nbo_row = QHBoxLayout(nbo_wrap)
        nbo_row.setContentsMargins(0, 0, 0, 0)
        nbo_row.setSpacing(6)
        self.edit_nbo_path = QLineEdit(nbo_wrap)
        self.edit_nbo_path.setPlaceholderText("D:\\NBO7\\bin\\nbo7.exe")
        btn_nbo_browse = SecondaryButton(tr("浏览…"), nbo_wrap)
        btn_nbo_browse.clicked.connect(self._browse_nbo_path)
        nbo_row.addWidget(self.edit_nbo_path, 1)
        nbo_row.addWidget(btn_nbo_browse)
        ext_fg.add_row(tr("外部 NBO 程序路径"), nbo_wrap)
        self._sec_orca_dir.addWidget(ext_fg)
        lay.addWidget(self._sec_orca_dir)

        self._sec_calc = Section(tr("计算默认值"), parent=page)
        cfg = FormGrid(self._sec_calc, label_width=190)

        self.combo_auto_molden = QComboBox(page)
        for lbl_zh, key in (
            ("生成 .molden（推荐）", "molden"),
            ("生成 .molden.input", "molden.input"),
            ("不自动生成", ""),
        ):
            self.combo_auto_molden.addItem(tr(lbl_zh), key)
        cfg.add_row(tr("计算后自动生成 Molden"), self.combo_auto_molden)

        self.spin_nprocs = QSpinBox(page)
        self.spin_nprocs.setRange(1, 256)
        cfg.add_row(tr("默认 CPU 核数"), self.spin_nprocs)

        self.spin_maxcore = QSpinBox(page)
        self.spin_maxcore.setRange(256, 65536)
        self.spin_maxcore.setSingleStep(100)
        self.spin_maxcore.setSuffix(" MB")
        cfg.add_row(tr("默认单核内存 (MB)"), self.spin_maxcore)

        self._sec_calc.addWidget(cfg)
        lay.addWidget(self._sec_calc)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 3: 交互与快捷键

    def _build_interaction_page(self) -> QWidget:
        page, lay = self._make_page()

        self._sec_mouse = Section(tr("鼠标设置"), parent=page)
        fg = FormGrid(self._sec_mouse, label_width=190)
        self.chk_invert_zoom = ToggleSwitch(tr("反转滚轮缩放方向"), page)
        fg.add_full(self.chk_invert_zoom)

        speed_w = QWidget(page)
        sp_row = QHBoxLayout(speed_w)
        sp_row.setContentsMargins(0, 0, 0, 0)
        sp_row.setSpacing(8)
        self.slider_zoom_speed = QSlider(Qt.Orientation.Horizontal, speed_w)
        self.slider_zoom_speed.setRange(50, 200)
        self.slider_zoom_speed.setSingleStep(10)
        self.lbl_zoom_speed = QLabel("1.0×", speed_w)
        self.lbl_zoom_speed.setFixedWidth(44)
        self.lbl_zoom_speed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_zoom_speed.setFont(make_font(T.FONT_CAPTION, 600, mono=True))
        self.lbl_zoom_speed.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        self.slider_zoom_speed.valueChanged.connect(
            lambda v: self.lbl_zoom_speed.setText(f"{v / 100.0:.1f}×")
        )
        sp_row.addWidget(self.slider_zoom_speed, 1)
        sp_row.addWidget(self.lbl_zoom_speed)
        fg.add_row(tr("滚轮缩放灵敏度"), speed_w)
        self._sec_mouse.addWidget(fg)
        lay.addWidget(self._sec_mouse)

        self._sec_modeling = Section(tr("分子建模"), parent=page)
        mfg = FormGrid(self._sec_modeling, label_width=190)
        self.chk_vsepr_relax = ToggleSwitch(tr("新增原子时自动按 VSEPR 调整配位构型"), page)
        self.chk_vsepr_relax.setToolTip(
            tr("向已有中心原子添加新化学键时，自动将非成环取代基微调为合理的 VSEPR 配位几何；关闭后保持原构型原子位置不变")
        )
        mfg.add_full(self.chk_vsepr_relax)

        triad_w = QWidget(page)
        tr_row = QHBoxLayout(triad_w)
        tr_row.setContentsMargins(0, 0, 0, 0)
        tr_row.setSpacing(8)
        self.slider_triad_scale = QSlider(Qt.Orientation.Horizontal, triad_w)
        self.slider_triad_scale.setRange(50, 160)
        self.slider_triad_scale.setSingleStep(5)
        self.slider_triad_scale.setPageStep(10)
        self.slider_triad_scale.setToolTip(tr("调节分子建模模式下三维万向节的屏幕显示大小（默认 100%）"))
        self.lbl_triad_scale = QLabel("100%", triad_w)
        self.lbl_triad_scale.setFixedWidth(44)
        self.lbl_triad_scale.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_triad_scale.setFont(make_font(T.FONT_CAPTION, 600, mono=True))
        self.lbl_triad_scale.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        self.slider_triad_scale.valueChanged.connect(
            lambda v: self.lbl_triad_scale.setText(f"{v}%")
        )
        tr_row.addWidget(self.slider_triad_scale, 1)
        tr_row.addWidget(self.lbl_triad_scale)
        mfg.add_row(tr("三维万向节尺寸"), triad_w)

        self._sec_modeling.addWidget(mfg)
        lay.addWidget(self._sec_modeling)

        self._sec_keys = Section(tr("鼠标与快捷键速查表"), parent=page)
        card = QFrame(page)
        card.setStyleSheet(
            f"QFrame {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE};"
            f" border-radius: {T.RADIUS_TILE}px; }}"
        )
        grid = QGridLayout(card)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)

        shortcuts = (
            ("左键拖动", "绕分子重心自由旋转"),
            ("Shift + 左键 / 中键拖动", "平移视图"),
            ("滚轮", "以鼠标位置为中心缩放"),
            ("Ctrl + 左键单击 / 左右拖动", "单击多选原子；左右拖动在平面内滚转分子（禁用上下缩放）"),
            ("双击原子 / 空白", "双击选中所属完整孤立分子（Ctrl+双击追加/取消）；双击空白清空选择"),
            ("Alt + Shift + 左键拖动（建模）", "正对原子时单独移动该原子；空白处无效果"),
            ("Ctrl + Alt + 左键拖动（建模）", "位于孤立分子片段区域时单独旋转该分子"),
            ("Ctrl+A / Ctrl+C / Ctrl+V（建模）", "全选 / 跨标签页复制 / 粘贴分子片段"),
            ("Ctrl+O / Ctrl+N / Ctrl+S", "打开 / 新建 / 保存"),
            ("Ctrl+H / Ctrl+Shift+H", "隐藏选中原子 / 显示全部"),
        )
        for r, (key_zh, desc_zh) in enumerate(shortcuts):
            kl = QLabel(tr(key_zh), card)
            kl.setFont(make_font(T.FONT_CAPTION, 600))
            kl.setStyleSheet(
                f"color: {T.TEXT}; background: {T.SURFACE}; border: 1px solid {T.LINE_STRONG};"
                " border-radius: 4px; padding: 2px 7px;"
            )
            dl = QLabel(tr(desc_zh), card)
            dl.setWordWrap(True)
            dl.setFont(make_font(T.FONT_CAPTION))
            dl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
            grid.addWidget(kl, r, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            grid.addWidget(dl, r, 1, Qt.AlignmentFlag.AlignVCenter)
        self._sec_keys.addWidget(card)
        lay.addWidget(self._sec_keys)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 4: 导出与缓存

    def _build_storage_page(self) -> QWidget:
        page, lay = self._make_page()

        self._sec_exp = Section(tr("图像导出"), parent=page)
        fg = FormGrid(self._sec_exp, label_width=176)

        self.combo_export_fmt = QComboBox(page)
        for lbl, key in (("PNG", "png"), ("TIFF", "tiff"), ("JPEG", "jpg"), ("BMP", "bmp")):
            self.combo_export_fmt.addItem(lbl, key)
        self.combo_export_fmt.currentIndexChanged.connect(self._sync_export_trans_state)
        fg.add_row(tr("默认导出格式"), self.combo_export_fmt)

        self.combo_export_res = QComboBox(page)
        for lbl_zh, key in (
            ("2400 × 1800 (4:3 出版标准)", "2400x1800"),
            ("3840 × 2160 (4K)", "3840x2160"),
            ("3600 × 2400 (3:2)", "3600x2400"),
            ("2000 × 2000 (1:1)", "2000x2000"),
            ("1920 × 1080 (1080p)", "1920x1080"),
        ):
            self.combo_export_res.addItem(tr(lbl_zh), key)
        fg.add_row(tr("默认输出分辨率"), self.combo_export_res)

        self.chk_export_trans = ToggleSwitch(tr("默认启用透明背景"), page)
        fg.add_full(self.chk_export_trans)
        self.chk_export_ssaa = ToggleSwitch(tr("默认启用 2× 超采样抗锯齿"), page)
        fg.add_full(self.chk_export_ssaa)

        edir_w = QWidget(page)
        edir_row = QHBoxLayout(edir_w)
        edir_row.setContentsMargins(0, 0, 0, 0)
        edir_row.setSpacing(6)
        self.edit_export_dir = QLineEdit(edir_w)
        self.edit_export_dir.setPlaceholderText(tr("默认与当前文件同目录"))
        btn_ebrowse = SecondaryButton(tr("浏览…"), edir_w)
        btn_ebrowse.clicked.connect(self._browse_export_dir)
        btn_eclear = SecondaryButton(tr("清除"), edir_w)
        btn_eclear.clicked.connect(lambda: self.edit_export_dir.setText(""))
        edir_row.addWidget(self.edit_export_dir, 1)
        edir_row.addWidget(btn_ebrowse)
        edir_row.addWidget(btn_eclear)
        fg.add_row(tr("默认导出目录"), edir_w)

        self._sec_exp.addWidget(fg)
        lay.addWidget(self._sec_exp)

        self._sec_cache = Section(tr("缓存"), parent=page)
        cfg = FormGrid(self._sec_cache, label_width=176)
        clim_w = QWidget(page)
        clim_row = QHBoxLayout(clim_w)
        clim_row.setContentsMargins(0, 0, 0, 0)
        clim_row.setSpacing(8)
        self.spin_cache_limit = QSpinBox(clim_w)
        self.spin_cache_limit.setRange(512, 131072)
        self.spin_cache_limit.setSingleStep(1024)
        self.spin_cache_limit.setSuffix(" MB")
        self.lbl_cache_limit_gb = QLabel("20.0 GB", clim_w)
        self.lbl_cache_limit_gb.setFont(make_font(T.FONT_CAPTION, 600, mono=True))
        self.lbl_cache_limit_gb.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
        self.spin_cache_limit.valueChanged.connect(
            lambda mb: self.lbl_cache_limit_gb.setText(f"{mb / 1024.0:.1f} GB")
        )
        clim_row.addWidget(self.spin_cache_limit)
        clim_row.addWidget(self.lbl_cache_limit_gb)
        clim_row.addStretch(1)
        cfg.add_row(tr("缓存上限 (MB)"), clim_w)

        self.lbl_cache_usage = QLabel("—", page)
        self.lbl_cache_usage.setFont(make_font(T.FONT_BODY, 600, mono=True))
        self.lbl_cache_usage.setStyleSheet(f"color: {T.TEXT};")
        cfg.add_row(tr("缓存用量"), self.lbl_cache_usage)
        self._sec_cache.addWidget(cfg)

        cbtn_row = QHBoxLayout()
        cbtn_row.setSpacing(8)
        self.btn_clear_orb_cache = SecondaryButton(tr("清理轨道缓存"), page)
        self.btn_clear_orb_cache.clicked.connect(lambda: self._clear_cache_clicked("orbitals"))
        self.btn_clear_all_cache = DangerButton(tr("清理全部缓存"), page)
        self.btn_clear_all_cache.clicked.connect(lambda: self._clear_cache_clicked(None))
        self.btn_open_cache = SecondaryButton(tr("打开缓存目录"), page)
        self.btn_open_cache.clicked.connect(lambda: _open_folder_in_os(settings.cache_root(), self))
        cbtn_row.addWidget(self.btn_clear_orb_cache)
        cbtn_row.addWidget(self.btn_clear_all_cache)
        cbtn_row.addWidget(self.btn_open_cache)
        cbtn_row.addStretch(1)
        self._sec_cache.addLayout(cbtn_row)
        lay.addWidget(self._sec_cache)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ 公共方法与数据同步

    def open_tab(self, tab_key: str) -> None:
        idx = self._tab_keys.index(tab_key) if tab_key in self._tab_keys else 0
        self.nav.setCurrentRow(idx)
        self.stack.setCurrentIndex(idx)

    def _on_nav_changed(self, row: int) -> None:
        if 0 <= row < self.stack.count():
            self.stack.setCurrentIndex(row)
            if self._tab_keys[row] == "storage":
                self._refresh_cache_usage()
            elif self._tab_keys[row] == "orca":
                self._refresh_orca_probe()

    def _set_bg_hex(self, color_hex: str) -> None:
        c = QColor(str(color_hex or "#FFFFFF"))
        if not c.isValid():
            c = QColor("#FFFFFF")
        self._bg_hex = c.name().upper()
        self.lbl_bg_hex.setText(self._bg_hex)
        self.btn_bg_swatch.setStyleSheet(
            f"QPushButton {{ background: {self._bg_hex}; border: 1px solid {T.LINE_STRONG};"
            f" border-radius: {T.RADIUS_CONTROL}px; }}"
        )

    def _pick_bg_color(self) -> None:
        c = QColorDialog.getColor(QColor(self._bg_hex), self, tr("选择画布背景色"))
        if c.isValid():
            self._set_bg_hex(c.name())

    def _browse_orca_dir(self) -> None:
        cur = self.edit_orca_dir.text().strip() or _auto_detect_orca_dir()
        d = QFileDialog.getExistingDirectory(self, tr("选择 ORCA 安装目录"), cur)
        if d:
            self.edit_orca_dir.setText(d)

    def _browse_nbo_path(self) -> None:
        cur = self.edit_nbo_path.text().strip() or "C:\\"
        fp, _ = QFileDialog.getOpenFileName(
            self, tr("选择外部 NBO 可执行程序"), cur, tr("可执行程序 (*.exe);;所有文件 (*)")
        )
        if fp:
            self.edit_nbo_path.setText(fp)

    def _auto_detect_orca_clicked(self) -> None:
        found = _auto_detect_orca_dir()
        if found:
            self.edit_orca_dir.setText(found)
        else:
            QMessageBox.information(self, tr("ORCA 安装目录"), tr("未找到 ORCA 安装目录。"))

    def _browse_export_dir(self) -> None:
        cur = self.edit_export_dir.text().strip() or str(settings.get("last_dir", "") or "")
        d = QFileDialog.getExistingDirectory(self, tr("选择默认导出目录"), cur)
        if d:
            self.edit_export_dir.setText(d)

    def _refresh_orca_probe(self) -> None:
        status = _probe_orca_dir(self.edit_orca_dir.text().strip())
        for tool, ok in status.items():
            lbl = self._orca_badges[tool]
            lbl.setText(f"{tool}: {tr('已找到') if ok else tr('未找到')}")
            if ok:
                lbl.setStyleSheet(
                    "background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0;"
                    " border-radius: 5px; padding: 2px 8px;"
                )
            else:
                lbl.setStyleSheet(
                    "background: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA;"
                    " border-radius: 5px; padding: 2px 8px;"
                )

    def _sync_export_trans_state(self) -> None:
        fmt = str(self.combo_export_fmt.currentData() or "png")
        supports_alpha = fmt in ("png", "tiff")
        self.chk_export_trans.setEnabled(supports_alpha)
        if not supports_alpha:
            self.chk_export_trans.setChecked(False)

    def _refresh_cache_usage(self) -> None:
        nbytes, count = settings.cache_usage()
        self.lbl_cache_usage.setText(tr("{size} · {count} 个文件", size=_format_bytes(nbytes), count=count))

    def _clear_cache_clicked(self, subdir: str | None) -> None:
        prompt = tr("是否清理磁盘上的轨道网格与等值面缓存？") if subdir else tr("是否清理磁盘上的全部计算缓存？")
        ans = QMessageBox.question(
            self, tr("缓存"), prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans == QMessageBox.StandardButton.Yes:
            settings.clear_cache(subdir)
            self._refresh_cache_usage()

    def _on_win_preset_changed(self, _idx: int = 0) -> None:
        wh = self.combo_win_preset.currentData()
        if isinstance(wh, tuple) and len(wh) == 2:
            self.spin_win_w.blockSignals(True)
            self.spin_win_h.blockSignals(True)
            self.spin_win_w.setValue(int(wh[0]))
            self.spin_win_h.setValue(int(wh[1]))
            self.spin_win_w.blockSignals(False)
            self.spin_win_h.blockSignals(False)

    def _sync_win_preset_from_spins(self, _v: int = 0) -> None:
        cur = (int(self.spin_win_w.value()), int(self.spin_win_h.value()))
        idx = self.combo_win_preset.findData(cur)
        self.combo_win_preset.blockSignals(True)
        self.combo_win_preset.setCurrentIndex(idx if idx >= 0 else self.combo_win_preset.count() - 1)
        self.combo_win_preset.blockSignals(False)

    def _fill_current_window_size(self) -> None:
        host = self.parentWidget()
        if host is not None:
            self.spin_win_w.setValue(max(800, min(3840, int(host.width()))))
            self.spin_win_h.setValue(max(540, min(2160, int(host.height()))))

    @staticmethod
    def _select_combo(combo: QComboBox, value) -> None:
        idx = combo.findData(value)
        combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _load_from_settings(self) -> None:
        self._select_combo(self.combo_lang, i18n.get_language())
        cur_fs = round(float(settings.get("ui_font_size", T.FONT_BODY_DEFAULT) or T.FONT_BODY_DEFAULT), 1)
        idx_fs = self.combo_font_size.findData(cur_fs)
        self.combo_font_size.setCurrentIndex(idx_fs if idx_fs >= 0 else 1)
        win_w = max(800, min(3840, int(settings.get("window_width", 1000) or 1000)))
        win_h = max(540, min(2160, int(settings.get("window_height", 640) or 640)))
        self.spin_win_w.blockSignals(True)
        self.spin_win_h.blockSignals(True)
        self.spin_win_w.setValue(win_w)
        self.spin_win_h.setValue(win_h)
        self.spin_win_w.blockSignals(False)
        self.spin_win_h.blockSignals(False)
        self._sync_win_preset_from_spins()
        self._select_combo(self.combo_energy_unit, str(settings.get("energy_unit", "Eh")))
        self._select_combo(self.combo_length_unit, str(settings.get("length_unit", "A")))
        self.chk_auto_show_results.setChecked(bool(settings.get("auto_show_results_on_open", True)))
        self.chk_confirm_unsaved.setChecked(bool(settings.get("confirm_unsaved_on_close", True)))
        self.chk_watch_files.setChecked(bool(settings.get("auto_detect_file_changes", True)))
        self.chk_startup_disclaimer.setChecked(bool(settings.get("show_startup_disclaimer", True)))

        app_cfg = settings.get("appearance", {})
        app_dict = dict(app_cfg) if isinstance(app_cfg, dict) else {}
        cur_preset = str(app_dict.get("preset", "motong"))
        self._select_combo(self.combo_preset, cur_preset)
        self._loaded_preset = str(self.combo_preset.currentData() or "motong")
        self._preset_dirty = False
        raw_q = str(settings.get("mesh_quality", "high") or "high")
        if raw_q == "smooth":
            raw_q = "balanced"
        self._select_combo(self.combo_mesh_quality, raw_q)
        self._set_bg_hex(str(app_dict.get("bg") or settings.get("bg_color", "#FFFFFF")))
        self.chk_axes.setChecked(bool(settings.get("show_axes", True)))
        self.chk_nonbonded.setChecked(bool(settings.get("show_nonbonded", False)))
        self.chk_table_coloring.setChecked(bool(settings.get("table_value_coloring", True)))
        self._select_combo(self.combo_orb_preset, str(settings.get("orbital_classic_preset", "cobalt_coral_glass")))
        raw_oq = str(settings.get("orbital_quality", "medium") or "medium")
        if raw_oq == "ultra":
            raw_oq = "ultra_high"
        self._select_combo(self.combo_orb_quality, raw_oq)

        self.edit_orca_dir.setText(settings.resolve_orca_dir())
        self.edit_wsl_orca_dir.setText(str(settings.get("wsl_orca_dir", "") or ""))
        self.edit_nbo_path.setText(str(settings.get("nbo_exe_path", "") or ""))
        self._refresh_orca_probe()
        self._select_combo(self.combo_auto_molden, str(settings.get("auto_molden", "molden")))
        self.spin_nprocs.setValue(int(settings.get("default_nprocs", 16) or 16))
        self.spin_maxcore.setValue(int(settings.get("default_maxcore_mb", 1500) or 1500))

        self.chk_invert_zoom.setChecked(bool(settings.get("mouse_invert_zoom", False)))
        speed = float(settings.get("mouse_zoom_speed", 1.0) or 1.0)
        self.slider_zoom_speed.setValue(int(round(max(0.5, min(2.0, speed)) * 100)))
        self.lbl_zoom_speed.setText(f"{self.slider_zoom_speed.value() / 100.0:.1f}×")
        self.chk_vsepr_relax.setChecked(bool(settings.get("vsepr_auto_relax", True)))
        triad_sc = float(settings.get("triad_scale", 1.0) or 1.0)
        self.slider_triad_scale.setValue(int(round(max(0.5, min(1.6, triad_sc)) * 100)))
        self.lbl_triad_scale.setText(f"{self.slider_triad_scale.value()}%")

        self._select_combo(self.combo_export_fmt, str(settings.get("export_format", "png")))
        self._select_combo(self.combo_export_res, str(settings.get("export_resolution", "2400x1800")))
        self.chk_export_trans.setChecked(bool(settings.get("export_transparent", False)))
        self._sync_export_trans_state()
        self.chk_export_ssaa.setChecked(bool(settings.get("export_ssaa", True)))
        self.edit_export_dir.setText(str(settings.get("export_dir", "") or ""))
        self.spin_cache_limit.setValue(int(settings.get("cache_limit_mb", 20480) or 20480))
        self.lbl_cache_limit_gb.setText(f"{self.spin_cache_limit.value() / 1024.0:.1f} GB")
        self._refresh_cache_usage()

    def _collect_payload(self) -> dict:
        fmt = str(self.combo_export_fmt.currentData() or "png")
        return {
            "language": str(self.combo_lang.currentData() or "zh_CN"),
            "ui_font_size": float(self.combo_font_size.currentData() or T.FONT_BODY_DEFAULT),
            "window_width": int(self.spin_win_w.value()),
            "window_height": int(self.spin_win_h.value()),
            "energy_unit": str(self.combo_energy_unit.currentData() or "Eh"),
            "length_unit": str(self.combo_length_unit.currentData() or "A"),
            "auto_show_results_on_open": bool(self.chk_auto_show_results.isChecked()),
            "confirm_unsaved_on_close": bool(self.chk_confirm_unsaved.isChecked()),
            "auto_detect_file_changes": bool(self.chk_watch_files.isChecked()),
            "show_startup_disclaimer": bool(self.chk_startup_disclaimer.isChecked()),
            "display_preset": str(self.combo_preset.currentData() or "motong"),
            "mesh_quality": str(self.combo_mesh_quality.currentData() or "high"),
            "bg_color": self._bg_hex,
            "show_axes": bool(self.chk_axes.isChecked()),
            "show_nonbonded": bool(self.chk_nonbonded.isChecked()),
            "table_value_coloring": bool(self.chk_table_coloring.isChecked()),
            "orbital_classic_preset": str(self.combo_orb_preset.currentData() or "cobalt_coral_glass"),
            "orbital_quality": str(self.combo_orb_quality.currentData() or "medium"),
            "orca_dir": self.edit_orca_dir.text().strip(),
            "wsl_orca_dir": self.edit_wsl_orca_dir.text().strip(),
            "nbo_exe_path": self.edit_nbo_path.text().strip(),
            "auto_molden": str(self.combo_auto_molden.currentData() or ""),
            "default_nprocs": int(self.spin_nprocs.value()),
            "default_maxcore_mb": int(self.spin_maxcore.value()),
            "mouse_invert_zoom": bool(self.chk_invert_zoom.isChecked()),
            "mouse_zoom_speed": round(self.slider_zoom_speed.value() / 100.0, 2),
            "vsepr_auto_relax": bool(self.chk_vsepr_relax.isChecked()),
            "triad_scale": round(self.slider_triad_scale.value() / 100.0, 2),
            "export_format": fmt,
            "export_resolution": str(self.combo_export_res.currentData() or "2400x1800"),
            "export_transparent": bool(self.chk_export_trans.isChecked()) and fmt in ("png", "tiff"),
            "export_ssaa": bool(self.chk_export_ssaa.isChecked()),
            "export_dir": self.edit_export_dir.text().strip(),
            "cache_limit_mb": int(self.spin_cache_limit.value()),
        }

    def sync_from_settings(self) -> None:
        """仅同步外观/显示相关控件（外部通过右键/显示设置弹窗改样式时保留其余未应用编辑）。"""
        app_cfg = settings.get("appearance", {})
        app_dict = dict(app_cfg) if isinstance(app_cfg, dict) else {}
        cur_preset = str(app_dict.get("preset", "motong"))
        self.combo_preset.blockSignals(True)
        self._select_combo(self.combo_preset, cur_preset)
        self.combo_preset.blockSignals(False)
        self._loaded_preset = str(self.combo_preset.currentData() or "motong")
        self._preset_dirty = False

        raw_q = str(settings.get("mesh_quality", "high") or "high")
        if raw_q == "smooth":
            raw_q = "balanced"
        self.combo_mesh_quality.blockSignals(True)
        self._select_combo(self.combo_mesh_quality, raw_q)
        self.combo_mesh_quality.blockSignals(False)

        self._set_bg_hex(str(app_dict.get("bg") or settings.get("bg_color", "#FFFFFF")))
        self.chk_axes.blockSignals(True)
        self.chk_axes.setChecked(bool(settings.get("show_axes", True)))
        self.chk_axes.blockSignals(False)
        self.chk_nonbonded.blockSignals(True)
        self.chk_nonbonded.setChecked(bool(settings.get("show_nonbonded", False)))
        self.chk_nonbonded.blockSignals(False)
        self.chk_table_coloring.blockSignals(True)
        self.chk_table_coloring.setChecked(bool(settings.get("table_value_coloring", True)))
        self.chk_table_coloring.blockSignals(False)

    def _apply_changes(self) -> dict:
        from vendor.orcaview.molecule import resolve_preset_appearance

        payload = self._collect_payload()
        for key, val in payload.items():
            if key in ("language", "display_preset"):
                continue
            settings.set(key, val)
        app_cfg = settings.get("appearance", {})
        base_app = dict(app_cfg) if isinstance(app_cfg, dict) else {}
        preset_changed = (
            bool(getattr(self, "_preset_dirty", False))
            or payload["display_preset"] != getattr(self, "_loaded_preset", None)
            or base_app.get("preset") != payload["display_preset"]
            or "atom_scale" not in base_app
        )
        if preset_changed:
            app_dict = resolve_preset_appearance(
                payload["display_preset"],
                bg=payload["bg_color"],
                base=base_app,
            )
        else:
            app_dict = dict(base_app)
            app_dict["preset"] = payload["display_preset"]
            app_dict["bg"] = payload["bg_color"]
        settings.set("appearance", app_dict)
        self._loaded_preset = payload["display_preset"]
        self._preset_dirty = False
        payload["appearance"] = dict(app_dict)

        prev_lang = i18n.get_language()
        i18n.set_language(payload["language"], persist=True)
        if payload["language"] != prev_lang:
            self.retranslate_ui()
        self.settings_applied.emit(payload)
        return payload

    def _accept_changes(self) -> None:
        self._apply_changes()
        self.accept()

    def _on_reset_clicked(self) -> None:
        ans = QMessageBox.question(
            self,
            tr("恢复默认设置"),
            tr("是否将本对话框中的设置恢复为默认值？选择「应用」或「确定」后保存。"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._select_combo(self.combo_lang, "zh_CN")
        self._select_combo(self.combo_font_size, T.FONT_BODY_DEFAULT)
        self.spin_win_w.setValue(1248)
        self.spin_win_h.setValue(792)
        self._select_combo(self.combo_energy_unit, "Eh")
        self._select_combo(self.combo_length_unit, "A")
        self.chk_auto_show_results.setChecked(True)
        self.chk_confirm_unsaved.setChecked(True)
        self.chk_watch_files.setChecked(True)
        self.chk_startup_disclaimer.setChecked(True)
        self._select_combo(self.combo_preset, "motong")
        self._preset_dirty = True
        self._select_combo(self.combo_mesh_quality, "high")
        self._set_bg_hex("#FFFFFF")
        self.chk_axes.setChecked(True)
        self.chk_nonbonded.setChecked(False)
        self.chk_table_coloring.setChecked(True)
        self._select_combo(self.combo_orb_preset, "classic_glossy")
        self._select_combo(self.combo_orb_quality, "medium")
        self._select_combo(self.combo_auto_molden, "molden")
        self.spin_nprocs.setValue(16)
        self.spin_maxcore.setValue(1500)
        self.chk_invert_zoom.setChecked(False)
        self.slider_zoom_speed.setValue(100)
        self.chk_vsepr_relax.setChecked(True)
        self.slider_triad_scale.setValue(100)
        self._select_combo(self.combo_export_fmt, "png")
        self._select_combo(self.combo_export_res, "2400x1800")
        self.chk_export_trans.setChecked(False)
        self._sync_export_trans_state()
        self.chk_export_ssaa.setChecked(True)
        self.edit_export_dir.setText("")
        self.spin_cache_limit.setValue(20480)

    def retranslate_ui(self) -> None:
        """切换语言时原地刷新对话框全部可见文案，保留未保存输入。"""
        cur_tab = self._tab_keys[max(0, self.nav.currentRow())]
        snap = self._collect_payload()
        self.setWindowTitle(tr("设置"))
        for idx, item in enumerate(_NAV_ITEMS):
            self.nav.item(idx).setText(tr(item.label_zh))
        self.btn_reset.setText(tr("恢复默认设置"))
        self.btn_cancel.setText(tr("取消"))
        self.btn_apply.setText(tr("应用"))
        self.btn_ok.setText(tr("确定"))
        # 重建页面以完整翻译所有标签与选项，同时无损还原当前输入值
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()
        self.stack.addWidget(self._wrap_scroll(self._build_general_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_display_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_orca_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_interaction_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_storage_page()))
        self._apply_snapshot_to_widgets(snap)
        self.open_tab(cur_tab)

    def _apply_snapshot_to_widgets(self, snap: dict) -> None:
        self._select_combo(self.combo_lang, snap["language"])
        self._select_combo(self.combo_font_size, snap.get("ui_font_size", T.FONT_BODY_DEFAULT))
        self.spin_win_w.setValue(int(snap.get("window_width", 1248)))
        self.spin_win_h.setValue(int(snap.get("window_height", 792)))
        self._sync_win_preset_from_spins()
        self._select_combo(self.combo_energy_unit, snap["energy_unit"])
        self._select_combo(self.combo_length_unit, snap["length_unit"])
        self.chk_auto_show_results.setChecked(bool(snap.get("auto_show_results_on_open", True)))
        self.chk_confirm_unsaved.setChecked(snap["confirm_unsaved_on_close"])
        self.chk_watch_files.setChecked(snap["auto_detect_file_changes"])
        self.chk_startup_disclaimer.setChecked(snap["show_startup_disclaimer"])
        self._select_combo(self.combo_preset, snap["display_preset"])
        self._select_combo(self.combo_mesh_quality, snap["mesh_quality"])
        self._set_bg_hex(snap["bg_color"])
        self.chk_axes.setChecked(snap["show_axes"])
        self.chk_nonbonded.setChecked(snap["show_nonbonded"])
        self.chk_table_coloring.setChecked(snap["table_value_coloring"])
        self._select_combo(self.combo_orb_preset, snap["orbital_classic_preset"])
        self._select_combo(self.combo_orb_quality, snap["orbital_quality"])
        self.edit_orca_dir.setText(snap["orca_dir"])
        self.chk_vsepr_relax.setChecked(bool(snap.get("vsepr_auto_relax", True)))
        self.slider_triad_scale.setValue(
            int(round(max(0.5, min(1.6, float(snap.get("triad_scale", 1.0) or 1.0))) * 100))
        )
        self.lbl_triad_scale.setText(f"{self.slider_triad_scale.value()}%")
        self._refresh_orca_probe()
        self._select_combo(self.combo_auto_molden, snap["auto_molden"])
        self.spin_nprocs.setValue(snap["default_nprocs"])
        self.spin_maxcore.setValue(snap["default_maxcore_mb"])
        self.chk_invert_zoom.setChecked(snap["mouse_invert_zoom"])
        self.slider_zoom_speed.setValue(int(round(snap["mouse_zoom_speed"] * 100)))
        self._select_combo(self.combo_export_fmt, snap["export_format"])
        self._select_combo(self.combo_export_res, snap["export_resolution"])
        self.chk_export_trans.setChecked(snap["export_transparent"])
        self._sync_export_trans_state()
        self.chk_export_ssaa.setChecked(snap["export_ssaa"])
        self.edit_export_dir.setText(snap["export_dir"])
        self.spin_cache_limit.setValue(snap["cache_limit_mb"])
        self._refresh_cache_usage()
