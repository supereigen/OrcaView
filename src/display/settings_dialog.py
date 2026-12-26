# -*- coding: utf-8 -*-
"""display.settings_dialog —— ORCA View 商业级系统设置中心（5 分区 + 实时生效 + 中英双语）。

架构约束：仅依赖标准库、PySide6、core（settings / ui_tokens / i18n）与 display.ui_kit，
禁止 import app / modules / parsing / file_output。
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from shiboken6 import isValid
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget,
)

from core import get_version, i18n, orca_discovery, settings, updater
from core import ui_tokens as T
from core.i18n import tr
from core.tasks import run_in_background
from .progress_overlay import estimated_fill
from .ui_kit import (
    DangerButton, FormGrid, PrimaryButton, SecondaryButton, Section,
    ToggleSwitch, draw_line_icon, make_font,
)


def _exe_candidates(directory: str, stem: str) -> list[str]:
    names = [f"{stem}.exe", stem] if sys.platform == "win32" else [stem, f"{stem}.exe"]
    return [os.path.join(directory, n) for n in names]


def _probe_orca_dir(directory: str) -> dict[str, bool]:
    """检测目录中是否存在 orca / orca_2mkl / orca_plot 可执行程序。"""
    return orca_discovery.probe_orca_dir(directory, allow_win_on_posix=True)


def _auto_detect_orca_dir() -> str:
    """智能探测本机 ORCA 安装目录（委托给 core.orca_discovery，支持 Linux / WSL / Windows 多版本）。"""
    return orca_discovery.detect_best_orca_dir(prefer_local=True)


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


_NAV_ITEMS: tuple[tuple[str, str], ...] = (
    ("general", "globe"),
    ("display", "sliders"),
    ("orca", "cpu"),
    ("interaction", "mouse"),
    ("storage", "folder"),
    ("update", "refresh"),
)


def _nav_title(key: str) -> str:
    return {
        "general": tr("常规与语言"),
        "display": tr("三维显示"),
        "orca": tr("ORCA 与计算"),
        "interaction": tr("交互与快捷键"),
        "storage": tr("保存、导出与缓存"),
        "update": tr("检查更新"),
    }.get(key, key)


class _UpdateSignals(QObject):
    """后台检查更新/下载线程向对话框主线程传递状态的信号桥。"""

    check_finished = Signal(object)
    check_failed = Signal(str)
    download_progress = Signal(int, int)
    download_finished = Signal(str)
    download_failed = Signal(str)


class SettingsDialog(QDialog):
    """商业级统一系统设置中心（左导航 + 右分区表单 + 应用 / 确定 / 恢复默认）。"""

    settings_applied = Signal(dict)

    def __init__(self, parent: QWidget | None = None, *, initial_tab: str = "general"):
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setMinimumSize(740, 490)
        self.resize(820, 550)
        self._bg_hex = T.SURFACE
        self._tab_keys = [key for key, _ in _NAV_ITEMS]
        self._last_update_result: updater.UpdateCheckResult | None = None
        self._update_checking: bool = False
        self._update_downloading: bool = False
        self._update_cancel_event: threading.Event | None = None
        self._preparing_update: threading.Event | None = None
        self.finished.connect(self._cancel_update_work)
        self._update_signals = _UpdateSignals(self)
        self._update_signals.check_finished.connect(self._on_update_check_done)
        self._update_signals.check_failed.connect(self._on_update_check_failed)
        self._update_signals.download_progress.connect(self._on_update_download_progress)
        self._update_signals.download_finished.connect(self._on_update_download_done)
        self._update_signals.download_failed.connect(self._on_update_download_failed)
        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.setInterval(200)
        self._probe_timer.timeout.connect(self._run_probe)
        self._cache_generation = 0
        self._clearing_cache = False
        self._discovered_orca: list[orca_discovery.OrcaInstallation] = []
        self._build_ui()
        self._load_from_settings()
        self._applied = self._collect_payload(draft=True)
        if not any(self._applied["ssh_profile"][key] for key in ("host", "user", "key_path")):
            self._applied["ssh_profile"] = {}
        self.open_tab(initial_tab)
        i18n.attach_retranslator(self, static=False)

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
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setIconSize(QSize(16, 16))
        self.nav.setSpacing(1)
        for key, icon_name in _NAV_ITEMS:
            li = QListWidgetItem(draw_line_icon(icon_name, 16, T.TEXT_2), _nav_title(key))
            li.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(li)
        self._fit_nav()
        self.nav.currentRowChanged.connect(self._on_nav_changed)
        body.addWidget(self.nav)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._wrap_scroll(self._build_general_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_display_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_orca_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_interaction_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_storage_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_update_page()))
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
            (tr("标准 1100 × 640（默认）"), (1100, 640)),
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
            tr("主界面、设置中心与主要结果分析面板支持英文；分子编辑器、作业监控与输入生成器暂仅提供中文"),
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

    def _open_display_layers(self):
        if self.display_layers_requested:
            self.display_layers_requested()
        else:
            from .style_editor import edit_defaults
            edit_defaults(self)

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
            self.combo_preset.setItemData(self.combo_preset.count() - 1, tr(spec.get("tip", "")), Qt.ItemDataRole.ToolTipRole)
        self.combo_preset.activated.connect(lambda _i=0: setattr(self, "_preset_dirty", True))
        fg.add_row(tr("默认骨架样式"), self.combo_preset)
        self.display_layers_requested = None
        self.display_layers = QPushButton(tr("着色、分组与视图…"), page)
        self.display_layers.setAutoDefault(False)
        self.display_layers.clicked.connect(self._open_display_layers)
        fg.add_row(tr("当前结构"),self.display_layers)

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
        bg_row_w.setMinimumHeight(T.CONTROL_H + 6)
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
        self._view_options = {
            "view_detail": ToggleSwitch(tr("按缩放调整大分子球体细节（实验性）"), page),
            "view_ssao": ToggleSwitch(tr("屏幕空间环境光遮蔽（实验性）"), page),
        }
        self._view_options["view_detail"].setToolTip(
            tr("正交远景使用简化球体，放大后恢复网格。带预计算阴影的样式和高清导出保留网格。"))
        self._view_options["view_ssao"].setToolTip(
            tr("用深度信息增强相邻表面的阴影。显存不足时恢复标准绘制。"))
        for switch in self._view_options.values():
            fg.add_full(switch)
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
            (tr("低 (0.16 Å)"), "low"),
            (tr("中 (0.08 Å · 默认)"), "medium"),
            (tr("高 (0.05 Å)"), "high"),
            (tr("极细 (0.035 Å)"), "ultra_high"),
        ):
            self.combo_orb_quality.addItem(lbl_txt, key)
        ofg.add_row(tr("默认轨道网格精度"), self.combo_orb_quality)
        self.chk_orb_gpu = ToggleSwitch(tr("使用 OpenCL 求值和提取等值面（实验性）"), page)
        self.chk_orb_gpu.setToolTip(tr("重启后生效。设备不支持或显存不足时自动使用 CPU。"))
        ofg.add_full(self.chk_orb_gpu)
        self._view_options["view_oit"] = ToggleSwitch(tr("轨道顺序无关透明（实验性）"), page)
        self._view_options["view_oit"].setToolTip(
            tr("混合相互遮挡的半透明轨道。剖切和高清导出沿用标准绘制。"))
        self._view_options["adaptive_preview"] = ToggleSwitch(tr("自适应轨道预览网格（实验性）"), page)
        self._view_options["adaptive_preview"].setToolTip(
            tr("仅在大网格预览时减少远离原子的采样点，最终结果仍按指定步长计算。"))
        ofg.add_full(self._view_options["view_oit"])
        ofg.add_full(self._view_options["adaptive_preview"])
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
        self.edit_orca_dir.setPlaceholderText("C:\\ORCA_6_1_1" if sys.platform == "win32" else "/opt/orca")
        self.edit_orca_dir.textChanged.connect(self._refresh_orca_probe)
        btn_browse = SecondaryButton(tr("浏览…"), page)
        btn_browse.clicked.connect(self._browse_orca_dir)
        self._detect_button = btn_detect = SecondaryButton(tr("自动探测"), page)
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

        self._lbl_orca_versions = QLabel("", page)
        self._lbl_orca_versions.setWordWrap(True)
        self._lbl_orca_versions.setFont(make_font(T.FONT_CAPTION))
        self._lbl_orca_versions.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        self._lbl_orca_versions.setVisible(False)
        self._sec_orca_dir.addWidget(self._lbl_orca_versions)

        ext_fg = FormGrid(self._sec_orca_dir, label_width=190)

        ver_wrap = QWidget(page)
        ver_row = QHBoxLayout(ver_wrap)
        ver_row.setContentsMargins(0, 0, 0, 0)
        ver_row.setSpacing(6)
        self.combo_orca_versions = QComboBox(ver_wrap)
        self.combo_orca_versions.setMinimumWidth(220)
        self.combo_orca_versions.activated.connect(self._on_orca_version_activated)
        self._btn_sync_wave = SecondaryButton(tr("同步到波函数转换"), ver_wrap)
        self._btn_sync_wave.clicked.connect(self._sync_discovered_to_wave_tools)
        self._btn_sync_wave.setEnabled(False)
        ver_row.addWidget(self.combo_orca_versions, 1)
        ver_row.addWidget(self._btn_sync_wave)
        ext_fg.add_row(tr("已检测版本"), ver_wrap)

        wsl_wrap = QWidget(page)
        wsl_row = QHBoxLayout(wsl_wrap)
        wsl_row.setContentsMargins(0, 0, 0, 0)
        wsl_row.setSpacing(6)
        self.edit_wsl_orca_dir = QLineEdit(wsl_wrap)
        self.edit_wsl_orca_dir.setPlaceholderText("/opt/orca")
        self._detect_wsl_button = SecondaryButton(tr("自动探测"), wsl_wrap)
        self._detect_wsl_button.clicked.connect(self._auto_detect_wsl_clicked)
        wsl_row.addWidget(self.edit_wsl_orca_dir, 1)
        wsl_row.addWidget(self._detect_wsl_button)

        self.edit_wsl_distro = QLineEdit(page)
        self.edit_wsl_distro.setPlaceholderText(tr("留空使用默认发行版"))
        if sys.platform == "win32":
            ext_fg.add_row(tr("WSL ORCA 路径"), wsl_wrap)
            ext_fg.add_row(tr("WSL 发行版"), self.edit_wsl_distro)
        else:
            wsl_wrap.setVisible(False)
            self.edit_wsl_distro.setVisible(False)

        nbo_wrap = QWidget(page)
        nbo_row = QHBoxLayout(nbo_wrap)
        nbo_row.setContentsMargins(0, 0, 0, 0)
        nbo_row.setSpacing(6)
        self.edit_nbo_path = QLineEdit(nbo_wrap)
        self.edit_nbo_path.setPlaceholderText(
            "D:\\NBO7\\bin\\nbo7.exe" if sys.platform == "win32" else "/opt/nbo7/bin/nbo7.i4.exe"
        )
        btn_nbo_browse = SecondaryButton(tr("浏览…"), nbo_wrap)
        btn_nbo_browse.clicked.connect(self._browse_nbo_path)
        nbo_row.addWidget(self.edit_nbo_path, 1)
        nbo_row.addWidget(btn_nbo_browse)
        ext_fg.add_row(tr("外部 NBO 程序路径"), nbo_wrap)
        self._sec_orca_dir.addWidget(ext_fg)
        lay.addWidget(self._sec_orca_dir)

        from .ssh_profile import SSHProfileEditor
        ssh_section = Section(tr("超算集群 · SSH"), parent=page)
        ssh_note = QLabel(tr("连接信息与脚本保存在本机。只监控文件时无需配置调度器。"), page)
        ssh_note.setWordWrap(True)
        ssh_section.addWidget(ssh_note)
        self.ssh_editor = SSHProfileEditor(ssh_section)
        ssh_section.addWidget(self.ssh_editor)
        from .cluster_settings import ClusterEditor
        self.cluster_editor = ClusterEditor(self.ssh_editor, ssh_section)
        ssh_section.addWidget(self.cluster_editor)
        lay.addWidget(ssh_section)

        from .wave_tools import ToolManager
        wave_section = Section(tr("波函数转换"), parent=page)
        self.wave_tools = ToolManager(wave_section, self.cluster_editor)
        wave_section.addWidget(self.wave_tools)
        lay.addWidget(wave_section)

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

    def _configure_toolbar_items(self, key, factory):
        if factory:
            options = self.toolbar_options
            extra = {"fragments": options.draft["quick_fragments"]} if key == "quick_elements" else {}
            dlg = factory(options.value()[key], self, **extra)
            if dlg.exec():
                options.draft[key] = dlg.value()
                if key == "quick_elements":
                    options.draft["quick_fragments"] = dlg.quick_fragments
                options.dirty = True
            dlg.deleteLater()

    def _configure_wheel(self):
        self._configure_toolbar_items("favorites", getattr(self, "wheel_dialog", None))

    def _configure_elements(self):
        self._configure_toolbar_items("quick_elements", getattr(self, "elements_dialog", None))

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

        from display.editor_toolbar import ToolbarOptions

        self._sec_modeling = Section(tr("分子编辑"), parent=page)
        self.toolbar_options = ToolbarOptions(self._sec_modeling)
        self.toolbar_options.edit_favorites.connect(self._configure_wheel)
        self.toolbar_options.edit_elements.connect(self._configure_elements)
        self.toolbar_options.edit_fragments.connect(
            lambda: self._configure_toolbar_items("fragment_bar", getattr(self, "fragments_dialog", None)))
        self._sec_modeling.addWidget(self.toolbar_options)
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
        self.slider_triad_scale.setToolTip(tr("调节分子编辑模式下三维万向节的屏幕显示大小（默认 100%）"))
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
            (tr("左键拖动"), tr("绕分子重心自由旋转")),
            (tr("Shift + 左键 / 中键拖动"), tr("平移视图")),
            (tr("滚轮"), tr("以鼠标位置为中心缩放")),
            (tr("Ctrl + 左键单击 / 左右拖动"), tr("单击多选原子；左右拖动在平面内滚转分子（禁用上下缩放）")),
            (tr("双击原子 / 空白"), tr("双击选中所属完整孤立分子（Ctrl+双击追加/取消）；双击空白清空选择")),
            (tr("Alt + Shift + 左键拖动（分子编辑）"), tr("正对原子时单独移动该原子；空白处无效果")),
            (tr("Ctrl + Alt + 左键拖动（分子编辑）"), tr("位于孤立分子片段区域时单独旋转该分子")),
            ("Ctrl+A / Ctrl+X", tr("全选 / 剪切选中的原子（分子编辑）")),
            ("Ctrl+C / Ctrl+V", tr("跨标签页复制 / 粘贴分子片段")),
            ("Ctrl+W / Ctrl+Tab", tr("关闭当前标签页 / 切换至下一标签页")),
            ("Ctrl+O / Ctrl+N / Ctrl+S", tr("打开 / 新建 / 保存")),
            ("Ctrl+H / Ctrl+Shift+H", tr("隐藏选中原子 / 显示全部")),
        )
        for r, (key_text, description) in enumerate(shortcuts):
            kl = QLabel(key_text, card)
            kl.setFont(make_font(T.FONT_CAPTION, 600))
            kl.setStyleSheet(
                f"color: {T.TEXT}; background: {T.SURFACE}; border: 1px solid {T.LINE_STRONG};"
                " border-radius: 4px; padding: 2px 7px;"
            )
            dl = QLabel(description, card)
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

        from .save_preferences import SavePreferences
        self.save_options = SavePreferences(page)
        lay.addWidget(self.save_options)

        self._sec_exp = Section(tr("图像导出"), parent=page)
        fg = FormGrid(self._sec_exp, label_width=176)

        self.combo_export_fmt = QComboBox(page)
        for lbl, key in (("PNG", "png"), ("TIFF", "tiff"), ("JPEG", "jpg"), ("BMP", "bmp")):
            self.combo_export_fmt.addItem(lbl, key)
        self.combo_export_fmt.currentIndexChanged.connect(self._sync_export_trans_state)
        fg.add_row(tr("默认导出格式"), self.combo_export_fmt)

        self.combo_export_res = QComboBox(page)
        for lbl_zh, key in (
            (tr("当前构图 · 长边 3000 px"), "aspect"),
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

    # ------------------------------------------------------------ Tab 5: 检查更新

    def _build_update_page(self) -> QWidget:
        page, lay = self._make_page()

        self._sec_update = Section(tr("版本与更新"), parent=page)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        cur_ver = get_version()
        self.lbl_cur_version = QLabel(f"OrcaView v{cur_ver}", page)
        self.lbl_cur_version.setFont(make_font(T.FONT_TITLE, 700))
        self.lbl_cur_version.setStyleSheet(f"color: {T.TEXT};")
        top_row.addWidget(self.lbl_cur_version)

        mode = updater.detect_install_mode()
        mode_text = {
            "portable": tr("便携免安装版"),
            "installed": tr("安装程序版"),
            "source": tr("源码运行"),
        }.get(mode, tr("安装程序版"))
        self.lbl_install_mode = QLabel(mode_text, page)
        self.lbl_install_mode.setFont(make_font(T.FONT_CAPTION, 600))
        self.lbl_install_mode.setStyleSheet(
            f"background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
            f" border: 1px solid {T.ACCENT_BORDER}; border-radius: 5px; padding: 2px 8px;"
        )
        top_row.addWidget(self.lbl_install_mode)
        top_row.addStretch(1)

        self.btn_check_updates = PrimaryButton(tr("检查更新"), page)
        self.btn_check_updates.clicked.connect(self._on_check_updates_clicked)
        top_row.addWidget(self.btn_check_updates)
        self._sec_update.addLayout(top_row)

        self.lbl_update_status = QLabel(
            tr("点击「检查更新」获取 GitHub 上的最新版本与安装包。"),
            page,
        )
        self.lbl_update_status.setWordWrap(True)
        self.lbl_update_status.setFont(make_font(T.FONT_BODY))
        self.lbl_update_status.setStyleSheet(f"color: {T.TEXT_2};")
        self._sec_update.addWidget(self.lbl_update_status)

        self.update_card = QFrame(page)
        self.update_card.setObjectName("updateInfoCard")
        self.update_card.setStyleSheet(
            f"QFrame#updateInfoCard {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE};"
            f" border-radius: {T.RADIUS_TILE}px; }}"
        )
        card_lay = QVBoxLayout(self.update_card)
        card_lay.setContentsMargins(14, 12, 14, 12)
        card_lay.setSpacing(8)

        self.lbl_remote_ver = QLabel("", self.update_card)
        self.lbl_remote_ver.setWordWrap(True)
        self.lbl_remote_ver.setFont(make_font(T.FONT_BODY, 600))
        self.lbl_remote_ver.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        card_lay.addWidget(self.lbl_remote_ver)

        self.txt_release_notes = QPlainTextEdit(self.update_card)
        self.txt_release_notes.setReadOnly(True)
        self.txt_release_notes.setFixedHeight(140)
        self.txt_release_notes.setStyleSheet(
            f"QPlainTextEdit {{ background: {T.SURFACE}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE}; border-radius: {T.RADIUS_CONTROL}px; padding: 6px 8px; }}"
        )
        card_lay.addWidget(self.txt_release_notes)

        asset_fg = FormGrid(self.update_card, label_width=130)
        self.combo_update_asset = QComboBox(self.update_card)
        asset_fg.add_row(tr("更新安装包"), self.combo_update_asset)
        card_lay.addWidget(asset_fg)

        self.update_progress_wrap = QWidget(self.update_card)
        prog_col = QVBoxLayout(self.update_progress_wrap)
        prog_col.setContentsMargins(0, 2, 0, 2)
        prog_col.setSpacing(4)
        self._estimate_timer = QTimer(self)
        self._estimate_timer.setInterval(200)
        self._estimate_timer.timeout.connect(self._advance_update_bar)
        self.prog_update = QProgressBar(self.update_progress_wrap)
        self.prog_update.setRange(0, 100)
        self.prog_update.setValue(0)
        self.prog_update.setTextVisible(False)
        self.prog_update.setFixedHeight(8)
        self.lbl_update_progress = QLabel("", self.update_progress_wrap)
        self.lbl_update_progress.setFont(make_font(T.FONT_CAPTION, mono=True))
        self.lbl_update_progress.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        prog_col.addWidget(self.prog_update)
        prog_col.addWidget(self.lbl_update_progress)
        self.update_progress_wrap.setVisible(False)
        card_lay.addWidget(self.update_progress_wrap)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_download_update = PrimaryButton(tr("一键下载并更新"), self.update_card)
        self.btn_download_update.clicked.connect(self._on_download_update_clicked)
        self.btn_cancel_download = SecondaryButton(tr("取消下载"), self.update_card)
        self.btn_cancel_download.clicked.connect(self._on_cancel_download_clicked)
        self.btn_cancel_download.setVisible(False)
        self.btn_open_releases_page = SecondaryButton(tr("前往 Releases 页面"), self.update_card)
        self.btn_open_releases_page.clicked.connect(self._on_open_releases_page_clicked)
        act_row.addWidget(self.btn_download_update)
        act_row.addWidget(self.btn_cancel_download)
        act_row.addStretch(1)
        act_row.addWidget(self.btn_open_releases_page)
        card_lay.addLayout(act_row)

        self.update_card.setVisible(False)
        self._sec_update.addWidget(self.update_card)
        lay.addWidget(self._sec_update)

        self._sec_update_pref = Section(tr("更新偏好"), parent=page)
        self.chk_update_prerelease = ToggleSwitch(tr("检查更新时包含内测版（Pre-release）"), page)
        self._sec_update_pref.addWidget(self.chk_update_prerelease)
        self.lbl_update_hint = QLabel(
            tr("下载安装包时将自动校验文件大小与 SHA-256 哈希，仅从 GitHub 官方发布源获取。"),
            page,
        )
        self.lbl_update_hint.setWordWrap(True)
        self.lbl_update_hint.setFont(make_font(T.FONT_CAPTION))
        self.lbl_update_hint.setStyleSheet(f"color: {T.TEXT_3};")
        self._sec_update_pref.addWidget(self.lbl_update_hint)
        lay.addWidget(self._sec_update_pref)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ 更新检查与下载逻辑

    def _advance_update_bar(self) -> None:
        elapsed = time.monotonic() - self._update_started
        value = (75 + int(estimated_fill(0., elapsed) * .14) if self._preparing_update is not None
                 else int(estimated_fill(2., elapsed) * .7))
        self.prog_update.setValue(max(self.prog_update.value(), value))
        if self._preparing_update is not None:
            label = tr("正在解压并等待更新程序就绪…")
            self.lbl_update_progress.setText(f"{label}  {int(elapsed)//60:02d}:{int(elapsed)%60:02d}")

    def _start_update_bar(self) -> None:
        if not self._estimate_timer.isActive():
            self._update_started = time.monotonic()
            self.prog_update.setValue(75 if self._preparing_update is not None else 2)
            self._estimate_timer.start()

    def _sync_update_busy_state(self) -> None:
        busy_chk = bool(getattr(self, "_update_checking", False))
        preparing = self._preparing_update is not None
        busy_dl = self._update_downloading or preparing
        self.btn_check_updates.setEnabled(not busy_chk and not busy_dl)
        self.btn_check_updates.setText(tr("正在检查…") if busy_chk else tr("检查更新"))
        has_asset = self.combo_update_asset.count() > 0 and self.combo_update_asset.currentData() is not None
        self.combo_update_asset.setEnabled(not busy_dl)
        self.btn_download_update.setEnabled((not busy_chk) and (not busy_dl) and has_asset)
        if preparing:
            self._start_update_bar()
            self._advance_update_bar()
        elif not busy_dl:
            self._estimate_timer.stop()
        self.btn_download_update.setText(tr("正在准备更新…") if preparing else
                                         tr("正在下载…") if busy_dl else tr("一键下载并更新"))
        self.btn_cancel_download.setText(tr("取消更新") if preparing else tr("取消下载"))
        self.btn_cancel_download.setVisible(busy_dl)
        self.update_progress_wrap.setVisible(busy_dl)

    def _on_check_updates_clicked(self) -> None:
        if self._update_checking or self._update_downloading or self._preparing_update is not None:
            return
        self._update_checking = True
        self.lbl_update_status.setStyleSheet(f"color: {T.TEXT_2};")
        self.lbl_update_status.setText(tr("正在连接 GitHub 检查最新版本…"))
        self._sync_update_busy_state()

        include_pre = bool(self.chk_update_prerelease.isChecked())
        cur_ver = get_version()
        signals = self._update_signals

        def _worker():
            try:
                res = updater.check_for_updates(
                    current_version=cur_ver,
                    include_prerelease=include_pre,
                )
                signals.check_finished.emit(res)
            except Exception as exc:  # noqa: BLE001
                signals.check_failed.emit(str(exc))

        threading.Thread(target=_worker, daemon=True, name="ov-update-check").start()

    def _render_update_result(self, res: updater.UpdateCheckResult) -> None:
        self._last_update_result = res
        if not res.latest_version and not res.release_name:
            self.lbl_update_status.setStyleSheet(f"color: {T.TEXT_2};")
            self.lbl_update_status.setText(tr("暂未查询到可用的发布版本。"))
            self.update_card.setVisible(False)
            self._sync_update_busy_state()
            return

        ver_tag = f"v{res.latest_version}" if res.latest_version else res.release_name
        pub_date = res.published_at[:10] if res.published_at else ""
        if res.has_update:
            self.lbl_update_status.setStyleSheet(f"color: {T.ACCENT}; font-weight: 600;")
            self.lbl_update_status.setText(
                tr("发现 {version} 的新构建", version=ver_tag)
                if res.latest_version == res.current_version else
                tr("发现新版本 {latest}（当前 v{current}）", latest=ver_tag, current=res.current_version)
            )
            self.btn_download_update.setText(tr("一键下载并更新"))
        else:
            self.lbl_update_status.setStyleSheet(f"color: {T.SUCCESS_HOVER}; font-weight: 600;")
            self.lbl_update_status.setText(
                tr("当前已是最新版本（v{current}）", current=res.current_version)
            )

        pre_tag = f" · {tr('内测版')}" if res.is_prerelease else ""
        date_tag = f" · {pub_date}" if pub_date else ""
        self.lbl_remote_ver.setText(f"{res.release_name or ver_tag}{pre_tag}{date_tag}")
        self.txt_release_notes.setPlainText(res.notes or tr("暂无更新说明。"))

        self.combo_update_asset.clear()
        in_place = sys.platform == "win32" and updater.detect_install_mode() != "source"
        for asset in res.assets:
            if in_place and (asset != res.preferred_asset or not asset.sha256 or not asset.name.lower().endswith(".zip")):
                continue
            sz_txt = _format_bytes(asset.size) if asset.size > 0 else "—"
            self.combo_update_asset.addItem(tr("原位更新 · {size}", size=sz_txt) if in_place else f"{asset.name} ({sz_txt})", asset)
        if in_place and not self.combo_update_asset.count():
            self.lbl_update_status.setText(tr("此版本缺少可用于原位更新的压缩包。"))
        if res.preferred_asset is not None:
            for idx in range(self.combo_update_asset.count()):
                if self.combo_update_asset.itemData(idx) == res.preferred_asset:
                    self.combo_update_asset.setCurrentIndex(idx)
                    break

        self.update_card.setVisible(True)
        self._sync_update_busy_state()

    def _on_update_check_done(self, res: updater.UpdateCheckResult) -> None:
        self._update_checking = False
        self._render_update_result(res)

    def _on_update_check_failed(self, err: str) -> None:
        self._update_checking = False
        self.lbl_update_status.setStyleSheet(f"color: {T.DANGER};")
        self.lbl_update_status.setText(tr("检查更新失败：{err}", err=err))
        self._sync_update_busy_state()

    def _on_download_update_clicked(self) -> None:
        if self._update_downloading or self._update_checking or self._preparing_update is not None:
            return
        asset = self.combo_update_asset.currentData()
        if not isinstance(asset, updater.ReleaseAsset):
            return
        self._update_downloading = True
        cancel_evt = threading.Event()
        self._update_cancel_event = cancel_evt
        self.prog_update.setRange(0, 100)
        self._start_update_bar()
        self.lbl_update_progress.setText(tr("正在连接下载服务器…"))
        self._sync_update_busy_state()

        signals = self._update_signals

        def _worker():
            try:
                path = updater.download_asset(
                    asset,
                    progress_cb=lambda done, total: signals.download_progress.emit(int(done), int(total)),
                    cancel_event=cancel_evt,
                )
                signals.download_finished.emit(str(path))
            except Exception as exc:  # noqa: BLE001
                signals.download_failed.emit(str(exc))

        threading.Thread(target=_worker, daemon=True, name="ov-update-download").start()

    def _cancel_update_work(self) -> None:
        if self._preparing_update is not None:
            self._preparing_update.set()
        if self._update_cancel_event is not None:
            self._update_cancel_event.set()

    def _on_cancel_download_clicked(self) -> None:
        self._cancel_update_work()
        self.lbl_update_progress.setText(tr("已取消") if self._preparing_update else tr("正在取消下载…"))

    def _on_update_download_progress(self, downloaded: int, total: int) -> None:
        if total > 0:
            pct = max(0, min(100, int(round(downloaded * 100.0 / total))))
            self._estimate_timer.stop()
            in_place = sys.platform == "win32" and getattr(sys, "frozen", False)
            value = min(int(pct * .74), 74) if in_place else min(pct, 99)
            self.prog_update.setValue(max(self.prog_update.value(), value))
            self.lbl_update_progress.setText(
                f"{_format_bytes(downloaded)} / {_format_bytes(total)} ({pct}%)"
            )
        else:
            if not self._estimate_timer.isActive():
                self._update_started = time.monotonic()
                self._estimate_timer.start()
            self.lbl_update_progress.setText(_format_bytes(downloaded))

    def _on_update_download_done(self, file_path: str) -> None:
        self._update_downloading = False
        cancelled = self._update_cancel_event is not None and self._update_cancel_event.is_set()
        self._update_cancel_event = None
        if cancelled:
            self._sync_update_busy_state()
            self.lbl_update_status.setText(tr("已取消"))
            return

        p = Path(file_path)
        mode = updater.detect_install_mode()
        if sys.platform == "win32" and mode in ("portable", "installed") and p.suffix.lower() == ".zip":
            self._estimate_timer.stop()
            self._prepare_portable_update(p)
            return
        self._sync_update_busy_state()
        self.lbl_update_status.setText(tr("更新包已保存至：{path}", path=file_path))
        if QMessageBox.question(self, tr("检查更新"),
                tr("更新包已下载并校验完成（{name}），是否立即打开所在文件夹？", name=p.name),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
            updater.open_updates_folder(p.parent)

    def _prepare_portable_update(self, path: Path) -> None:
        cancelled = self._preparing_update = threading.Event()
        self._sync_update_busy_state()

        def ready(pending, error):
            if not isValid(self) or cancelled.is_set():
                if pending is not None:
                    pending.cancel()
                if isValid(self):
                    self._preparing_update = None
                    self._sync_update_busy_state()
                    self.lbl_update_status.setText(tr("更新包已保存至：{path}", path=path))
                return
            self._preparing_update = None
            self._sync_update_busy_state()
            if error is not None:
                self.lbl_update_status.setStyleSheet(f"color: {T.DANGER};")
                self.lbl_update_status.setText(tr("无法启动更新：{err}", err=error))
                QMessageBox.warning(self, tr("检查更新"), self.lbl_update_status.text())
                return
            self._close_and_update(path, pending)

        run_in_background(updater.begin_portable_update, (path,), on_done=ready)

    def _close_and_update(self, path: Path, pending) -> None:
        host = self.parentWidget()
        try:
            if host is not None:
                if not host.close():  # e.g. the user cancelled the unsaved-work prompt
                    self.lbl_update_status.setText(tr("更新包已保存至：{path}", path=path))
                    return
            else:
                self.accept()
            pending.apply()
            pending = None
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(None, tr("检查更新"), tr("无法启动更新：{err}", err=exc))
            return
        finally:
            if pending is not None:
                pending.cancel()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _on_update_download_failed(self, err: str) -> None:
        self._update_downloading = False
        self._update_cancel_event = None
        self._sync_update_busy_state()
        self.lbl_update_status.setStyleSheet(f"color: {T.DANGER};")
        self.lbl_update_status.setText(tr("下载更新失败：{err}", err=err))

    def _on_open_releases_page_clicked(self) -> None:
        url = self._last_update_result.html_url if self._last_update_result is not None else updater.RELEASES_PAGE_URL
        try:
            safe_url = updater.validate_github_url(url)
        except Exception:  # noqa: BLE001
            safe_url = updater.RELEASES_PAGE_URL
        QDesktopServices.openUrl(QUrl(safe_url))

    # ------------------------------------------------------------ 公共方法与数据同步

    def open_tab(self, tab_key: str) -> None:
        idx = self._tab_keys.index(tab_key) if tab_key in self._tab_keys else 0
        self.nav.setCurrentRow(idx)
        self.stack.setCurrentIndex(idx)

    def _fit_nav(self):
        labels = [self.nav.item(i).text() for i in range(self.nav.count())]
        extent = max((self.nav.fontMetrics().horizontalAdvance(t) for t in labels),default=0)
        self.nav.setFixedWidth(max(210,min(252,extent+80)))
        for i,label in enumerate(labels):
            self.nav.item(i).setToolTip(label)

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
        cur = self.edit_orca_dir.text().strip()
        d = QFileDialog.getExistingDirectory(self, tr("选择 ORCA 安装目录"), cur)
        if d:
            self.edit_orca_dir.setText(d)

    def _browse_nbo_path(self) -> None:
        default_dir = "C:\\" if sys.platform == "win32" else str(Path.home())
        cur = self.edit_nbo_path.text().strip() or default_dir
        flt = tr("可执行程序 (*.exe);;所有文件 (*)") if sys.platform == "win32" else tr("所有文件 (*)")
        fp, _ = QFileDialog.getOpenFileName(
            self, tr("选择外部 NBO 可执行程序"), cur, flt
        )
        if fp:
            self.edit_nbo_path.setText(fp)

    def _refresh_orca_versions_combo(self, *, select_current: bool = True) -> None:
        if not hasattr(self, "combo_orca_versions") or not isValid(self.combo_orca_versions):
            return
        english = i18n.get_language() == "en_US"
        with QSignalBlocker(self.combo_orca_versions):
            self.combo_orca_versions.clear()
            if not self._discovered_orca:
                self.combo_orca_versions.addItem(
                    tr("点击「自动探测」扫描本机与 WSL 中的全部 ORCA 版本"), None
                )
                self._btn_sync_wave.setEnabled(False)
                self._lbl_orca_versions.setText("")
                self._lbl_orca_versions.setVisible(False)
                return
            for inst in self._discovered_orca:
                self.combo_orca_versions.addItem(inst.display_label(english=english), inst)
            if select_current:
                cur_local = os.path.normcase(self.edit_orca_dir.text().strip().rstrip("/\\"))
                cur_wsl = self.edit_wsl_orca_dir.text().strip().rstrip("/")
                matched = -1
                for idx, inst in enumerate(self._discovered_orca):
                    if inst.env == "wsl":
                        if cur_wsl and inst.path.rstrip("/") == cur_wsl:
                            matched = idx
                            break
                    elif cur_local and os.path.normcase(inst.path.rstrip("/\\")) == cur_local:
                        matched = idx
                        break
                if matched >= 0:
                    self.combo_orca_versions.setCurrentIndex(matched)
        self._btn_sync_wave.setEnabled(any(inst.has_2mkl for inst in self._discovered_orca))
        n_total = len(self._discovered_orca)
        n_wsl = sum(1 for inst in self._discovered_orca if inst.env == "wsl")
        n_mnt = sum(1 for inst in self._discovered_orca if inst.env == "windows_mnt")
        if n_wsl:
            msg = tr(
                "已检测到 {total} 个 ORCA 版本（含 {wsl} 个 WSL 版本），切换下拉列表可直接选用。",
                total=n_total, wsl=n_wsl,
            )
        elif n_mnt:
            msg = tr(
                "已检测到 {total} 个 ORCA 版本（含 {mnt} 个 Windows 挂载版本），切换下拉列表可直接选用。",
                total=n_total, mnt=n_mnt,
            )
        else:
            msg = tr("已检测到 {total} 个 ORCA 版本，切换下拉列表可直接选用。", total=n_total)
        self._lbl_orca_versions.setText(msg)
        self._lbl_orca_versions.setVisible(True)

    def _on_orca_version_activated(self, index: int) -> None:
        inst = self.combo_orca_versions.itemData(index)
        if not isinstance(inst, orca_discovery.OrcaInstallation):
            return
        if inst.env == "wsl":
            self.edit_wsl_orca_dir.setText(inst.path)
            if inst.distro:
                self.edit_wsl_distro.setText(inst.distro)
        else:
            self.edit_orca_dir.setText(inst.path)

    def _auto_detect_orca_clicked(self) -> None:
        button = self._detect_button
        previous = self.edit_orca_dir.text()
        button.setEnabled(False)
        self._lbl_orca_versions.setText(tr("正在扫描本机与 WSL 中的 ORCA 版本…"))
        self._lbl_orca_versions.setVisible(True)

        def done(found, _err):
            if not isValid(self) or not isValid(button) or button is not self._detect_button:
                return
            button.setEnabled(True)
            items = list(found) if found else []
            if items:
                self._discovered_orca = items
                if previous == self.edit_orca_dir.text():
                    best_local = (
                        next((i for i in items if i.env == "local" and i.has_orca), None)
                        or next((i for i in items if i.env != "wsl" and i.has_orca), None)
                    )
                    if best_local is not None:
                        self.edit_orca_dir.setText(best_local.path)
                best_wsl = next((i for i in items if i.env == "wsl" and i.has_orca), None)
                if best_wsl is not None and not self.edit_wsl_orca_dir.text().strip():
                    self.edit_wsl_orca_dir.setText(best_wsl.path)
                    if best_wsl.distro and not self.edit_wsl_distro.text().strip():
                        self.edit_wsl_distro.setText(best_wsl.distro)
                self._refresh_orca_versions_combo(select_current=True)
            else:
                self._discovered_orca = []
                self._refresh_orca_versions_combo()
                if self.isVisible():
                    QMessageBox.information(self, tr("ORCA 安装目录"), tr("未找到 ORCA 安装目录。"))

        run_in_background(
            lambda: orca_discovery.discover_orca_installations(include_wsl=True, include_windows_mnt=True),
            on_done=done,
        )

    def _auto_detect_wsl_clicked(self) -> None:
        button = self._detect_wsl_button
        button.setEnabled(False)

        def done(found, _err):
            if not isValid(self) or not isValid(button) or button is not self._detect_wsl_button:
                return
            button.setEnabled(True)
            items = list(found) if found else []
            if items:
                best = items[0]
                self.edit_wsl_orca_dir.setText(best.path)
                if best.distro:
                    self.edit_wsl_distro.setText(best.distro)
                # 合并 WSL 探测结果进缓存列表，保留已有本机条目
                non_wsl = [i for i in self._discovered_orca if i.env != "wsl"]
                self._discovered_orca = non_wsl + items
                self._refresh_orca_versions_combo(select_current=True)
            elif self.isVisible():
                QMessageBox.information(self, tr("WSL ORCA 路径"), tr("未在 WSL 中找到 ORCA 安装目录。"))

        run_in_background(orca_discovery.discover_wsl_installations, on_done=done)

    def _sync_discovered_to_wave_tools(self) -> None:
        from core import wave

        existing_keys: set[tuple[str, str, str]] = set()
        existing_names: set[str] = set()
        for rec in self.wave_tools.records:
            existing_names.add(rec.name)
            norm = rec.path.replace("\\", "/").rstrip("/").lower()
            existing_keys.add((rec.mode, norm, rec.distro))
            existing_keys.add((rec.mode, os.path.dirname(norm).rstrip("/"), rec.distro))

        added = 0
        for inst in self._discovered_orca:
            if not inst.has_2mkl:
                continue
            mode = "wsl" if inst.env == "wsl" else "local"
            exe_name = (
                "orca_2mkl.exe"
                if (sys.platform == "win32" and mode == "local") or inst.env == "windows_mnt"
                else "orca_2mkl"
            )
            if mode == "wsl":
                tool_path = f"{inst.path.rstrip('/')}/{exe_name}"
            else:
                tool_path = os.path.join(inst.path, exe_name)
            norm_tool = tool_path.replace("\\", "/").rstrip("/").lower()
            norm_dir = inst.path.replace("\\", "/").rstrip("/").lower()
            distro = inst.distro if mode == "wsl" else ""
            if (mode, norm_tool, distro) in existing_keys or (mode, norm_dir, distro) in existing_keys:
                continue

            base_name = f"ORCA {inst.version}" if inst.version else (inst.variant or "ORCA")
            if inst.variant and inst.variant.lower() != f"orca{inst.version.replace('.', '')}":
                candidate = f"{base_name} ({inst.variant})"
            else:
                candidate = base_name
            if mode == "wsl":
                candidate = f"{candidate} [WSL]"
            elif inst.env == "windows_mnt":
                candidate = f"{candidate} [Win]"
            name = candidate
            suffix = 2
            while name in existing_names:
                name = f"{candidate} #{suffix}"
                suffix += 1
            existing_names.add(name)
            existing_keys.add((mode, norm_tool, distro))
            existing_keys.add((mode, norm_dir, distro))
            self.wave_tools.records.append(
                wave.Tool(name=name, mode=mode, path=tool_path, version=inst.version, distro=distro)
            )
            added += 1

        self.wave_tools.refresh(self.wave_tools.default)
        if added > 0:
            self.wave_tools.feedback.setText(
                tr("已同步 {count} 个 ORCA 版本到波函数转换工具列表。", count=added)
            )
        else:
            self.wave_tools.feedback.setText(tr("已检测到的 ORCA 版本均已在波函数转换工具列表中。"))

    def _browse_export_dir(self) -> None:
        cur = self.edit_export_dir.text().strip() or str(settings.get("last_dir", "") or "")
        d = QFileDialog.getExistingDirectory(self, tr("选择默认导出目录"), cur)
        if d:
            self.edit_export_dir.setText(d)

    def _refresh_orca_probe(self) -> None:
        self._probe_timer.start()

    def _run_probe(self):
        edit = self.edit_orca_dir
        directory = edit.text().strip()

        def done(status, _err):
            if (isValid(self) and edit is self.edit_orca_dir and isValid(edit)
                    and directory == edit.text().strip() and status):
                self._show_probe(status)
        run_in_background(_probe_orca_dir, (directory,), on_done=done)

    def _show_probe(self, status):
        for tool, ok in status.items():
            lbl = self._orca_badges[tool]
            lbl.setText(f"{tool}: {tr('已找到') if ok else tr('未找到')}")
            if ok:
                lbl.setStyleSheet(
                    f"background: {T.SUCCESS_SOFT}; color: {T.SUCCESS_HOVER}; border: 1px solid {T.SUCCESS_BORDER};"
                    " border-radius: 5px; padding: 2px 8px;"
                )
            else:
                lbl.setStyleSheet(
                    f"background: {T.DANGER_SOFT}; color: {T.DANGER_TEXT}; border: 1px solid {T.DANGER_BORDER};"
                    " border-radius: 5px; padding: 2px 8px;"
                )

    def _sync_export_trans_state(self) -> None:
        fmt = str(self.combo_export_fmt.currentData() or "png")
        supports_alpha = fmt in ("png", "tiff")
        self.chk_export_trans.setEnabled(supports_alpha)
        if not supports_alpha:
            self.chk_export_trans.setChecked(False)

    def _refresh_cache_usage(self) -> None:
        self._cache_generation += 1
        generation = self._cache_generation
        self.lbl_cache_usage.setText("…")
        self.btn_clear_all_cache.setEnabled(not self._clearing_cache)
        self.btn_clear_orb_cache.setEnabled(not self._clearing_cache)
        if self._clearing_cache:
            return

        def done(result, _err):
            if not isValid(self) or self._cache_generation != generation:
                return
            if not result:
                self.lbl_cache_usage.setText("—")
                return
            nbytes, count = result
            self.lbl_cache_usage.setText(tr("{size} · {count} 个文件", size=_format_bytes(nbytes), count=count))
        run_in_background(settings.cache_usage, on_done=done)

    def _clear_cache_clicked(self, subdir: str | None) -> None:
        prompt = tr("是否清理磁盘上的轨道网格与等值面缓存？") if subdir else tr("是否清理磁盘上的全部计算缓存？")
        ans = QMessageBox.question(
            self, tr("缓存"), prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._clearing_cache = True
            self._refresh_cache_usage()

            def done(_result, _err):
                if isValid(self):
                    self._clearing_cache = False
                    self._refresh_cache_usage()
            run_in_background(settings.clear_cache, (subdir,), on_done=done)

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
        win_w = max(800, min(3840, int(settings.get("window_width", 1100) or 1100)))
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
        self.chk_update_prerelease.setChecked(bool(settings.get("update_include_prerelease", True)))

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
        self._select_combo(self.combo_orb_preset, str(settings.get("orbital_classic_preset", "semi_red_blue")))
        from vendor.orcaview.grid import orbital_quality
        self._select_combo(self.combo_orb_quality, orbital_quality(str(settings.get("orbital_quality"))))
        self.chk_orb_gpu.setChecked(settings.get("orbital_gpu", False) is True)
        for key, switch in self._view_options.items():
            switch.setChecked(settings.get(key, False) is True)

        # Opening Display must not synchronously probe drives or network paths.
        path = str(settings.get("orca_dir") or settings.get("orca_exe") or settings.get("orca_path") or "")
        if os.path.basename(path).lower() in {"orca.exe", "orca_2mkl.exe", "orca", "orca_2mkl"}:
            path = os.path.dirname(path)
        self.edit_orca_dir.setText(path)
        self.edit_wsl_orca_dir.setText(str(settings.get("wsl_orca_dir", "") or ""))
        self.edit_wsl_distro.setText(str(settings.get("wsl_distro", "") or ""))
        raw_insts = settings.get("orca_installations", [])
        self._discovered_orca = [
            inst for raw in (raw_insts if isinstance(raw_insts, list) else [])
            if (inst := orca_discovery.OrcaInstallation.load(raw)) is not None
        ]
        self._refresh_orca_versions_combo(select_current=True)
        self.edit_nbo_path.setText(str(settings.get("nbo_exe_path", "") or ""))
        self.ssh_editor.set_data(settings.get("ssh_profile", {}))
        self.cluster_editor.set_data(settings.get("ssh_scheduler", {}), settings.get("ssh_presets", {}))
        self.wave_tools.load(settings.get("wave_tools", []), settings.get("wave_default", ""))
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
        self._select_combo(self.combo_export_res, str(settings.get("export_resolution", "aspect")))
        self.chk_export_trans.setChecked(bool(settings.get("export_transparent", False)))
        self._sync_export_trans_state()
        self.chk_export_ssaa.setChecked(bool(settings.get("export_ssaa", True)))
        self.save_options.load(settings)
        self.edit_export_dir.setText(str(settings.get("export_dir", "") or ""))
        self.spin_cache_limit.setValue(int(settings.get("cache_limit_mb", 20480) or 20480))
        self.lbl_cache_limit_gb.setText(f"{self.spin_cache_limit.value() / 1024.0:.1f} GB")

    def _collect_payload(self, *, draft=False) -> dict:
        from dataclasses import asdict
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
            "update_include_prerelease": bool(self.chk_update_prerelease.isChecked()),
            "display_preset": str(self.combo_preset.currentData() or "motong"),
            "mesh_quality": str(self.combo_mesh_quality.currentData() or "high"),
            "bg_color": self._bg_hex,
            "show_axes": bool(self.chk_axes.isChecked()),
            "show_nonbonded": bool(self.chk_nonbonded.isChecked()),
            "table_value_coloring": bool(self.chk_table_coloring.isChecked()),
            "orbital_classic_preset": str(self.combo_orb_preset.currentData() or "semi_red_blue"),
            "orbital_gpu": self.chk_orb_gpu.isChecked(),
            **{key: switch.isChecked() for key, switch in self._view_options.items()},
            "orbital_quality": str(self.combo_orb_quality.currentData() or "medium"),
            "orca_dir": self.edit_orca_dir.text().strip(),
            "wsl_orca_dir": self.edit_wsl_orca_dir.text().strip(),
            "wsl_distro": self.edit_wsl_distro.text().strip(),
            "orca_installations": [inst.payload() for inst in self._discovered_orca],
            "nbo_exe_path": self.edit_nbo_path.text().strip(),
            "ssh_scheduler": self.cluster_editor.value().payload(draft=draft),
            "ssh_presets": dict(self.cluster_editor.saved),
            "wave_tools": [tool.payload() for tool in self.wave_tools.records],
            "wave_default": self.wave_tools.default,
            "ssh_profile": asdict(self.ssh_editor.profile()) if draft else self.ssh_editor.payload(),
            "auto_molden": str(self.combo_auto_molden.currentData() or ""),
            "default_nprocs": int(self.spin_nprocs.value()),
            "default_maxcore_mb": int(self.spin_maxcore.value()),
            "mouse_invert_zoom": bool(self.chk_invert_zoom.isChecked()),
            "mouse_zoom_speed": round(self.slider_zoom_speed.value() / 100.0, 2),
            "vsepr_auto_relax": bool(self.chk_vsepr_relax.isChecked()),
            "editor_toolbar": self.toolbar_options.value(),
            "triad_scale": round(self.slider_triad_scale.value() / 100.0, 2),
            "export_format": fmt,
            "export_resolution": str(self.combo_export_res.currentData() or "2400x1800"),
            "export_transparent": bool(self.chk_export_trans.isChecked()) and fmt in ("png", "tiff"),
            "export_ssaa": bool(self.chk_export_ssaa.isChecked()),
            "export_dir": self.edit_export_dir.text().strip(),
            **self.save_options.values(),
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
        current = self._collect_payload(draft=True)
        for key in ("display_preset", "mesh_quality", "bg_color", "show_axes",
                    "show_nonbonded", "table_value_coloring"):
            self._applied[key] = current[key]

    def _apply_changes(self) -> dict:
        from vendor.orcaview.molecule import resolve_preset_appearance

        from core.ssh_monitor import SSHError
        try:
            payload = self._collect_payload()
        except SSHError as exc:
            QMessageBox.warning(self, tr("提示"), str(exc))
            return {}
        changed = {k: v for k, v in payload.items() if self._applied.get(k) != v}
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
        # The dialog returns the whole snapshot, but only changed controls
        # should invalidate live views. Apply all display changes in one pass.
        if preset_changed or "bg_color" in changed:
            changed.update(appearance=dict(app_dict), display_preset=payload["display_preset"],
                           bg_color=payload["bg_color"])
        options = ("view_detail", "view_ssao", "view_oit")
        if any(k in changed for k in options):
            changed.update({k: payload[k] for k in options})
        extras = self.toolbar_options.commit_extras()
        changed.update(extras)
        persisted = dict(payload, **extras)
        persisted["appearance"] = dict(app_dict)
        persisted.pop("display_preset", None)
        if settings.update(persisted) is False:
            QMessageBox.warning(self, tr("设置"), tr("无法保存设置，请检查文件权限和可用空间后重试。"))
            return {}
        self._applied = dict(payload)
        payload.update(extras)
        self._loaded_preset = payload["display_preset"]
        self._preset_dirty = False
        payload["appearance"] = dict(app_dict)

        prev_lang = i18n.get_language()
        if payload["language"] != prev_lang:
            i18n.set_language(payload["language"], persist=False)
        self.settings_applied.emit(changed)
        return payload

    def _accept_changes(self) -> None:
        if self._apply_changes():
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
        self.ssh_editor.set_data({})
        self.cluster_editor.set_data({}, {})
        self.wave_tools.load([], "")
        self._select_combo(self.combo_lang, "zh_CN")
        self._select_combo(self.combo_font_size, T.FONT_BODY_DEFAULT)
        self.spin_win_w.setValue(1100)
        self.spin_win_h.setValue(640)
        self._select_combo(self.combo_energy_unit, "Eh")
        self._select_combo(self.combo_length_unit, "A")
        self.chk_auto_show_results.setChecked(True)
        self.chk_confirm_unsaved.setChecked(True)
        self.chk_watch_files.setChecked(True)
        self.chk_startup_disclaimer.setChecked(True)
        self.chk_update_prerelease.setChecked(True)
        self._select_combo(self.combo_preset, "motong")
        self._preset_dirty = True
        self._select_combo(self.combo_mesh_quality, "high")
        self._set_bg_hex("#FFFFFF")
        self.chk_axes.setChecked(True)
        self.chk_nonbonded.setChecked(False)
        self.chk_table_coloring.setChecked(True)
        self._select_combo(self.combo_orb_preset, "semi_red_blue")
        self._select_combo(self.combo_orb_quality, "medium")
        self.chk_orb_gpu.setChecked(False)
        for key, switch in self._view_options.items():
            switch.setChecked(False)
        self._select_combo(self.combo_auto_molden, "molden")
        self.spin_nprocs.setValue(16)
        self.spin_maxcore.setValue(1500)
        self.chk_invert_zoom.setChecked(False)
        self.slider_zoom_speed.setValue(100)
        self.chk_vsepr_relax.setChecked(True)
        self.toolbar_options.set_value({})
        self.toolbar_options.dirty = True
        self.slider_triad_scale.setValue(100)
        self._select_combo(self.combo_export_fmt, "png")
        self._select_combo(self.combo_export_res, "aspect")
        self.chk_export_trans.setChecked(False)
        self._sync_export_trans_state()
        self.chk_export_ssaa.setChecked(True)
        self.edit_export_dir.setText("")
        self.save_options.load({})
        self.spin_cache_limit.setValue(20480)

    def on_language_changed(self) -> None:
        self._select_combo(self.combo_lang, i18n.get_language())
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        """切换语言时原地刷新对话框全部可见文案，保留未保存输入。"""
        cur_tab = self._tab_keys[max(0, self.nav.currentRow())]
        scroll = [self.stack.widget(i).verticalScrollBar().value() for i in range(self.stack.count())]
        toolbar_dirty = self.toolbar_options.dirty
        style_selected = self.toolbar_options.style_selected
        homes = set(self.toolbar_options.homes)
        snap = self._collect_payload(draft=True)
        loaded, dirty = self._loaded_preset, self._preset_dirty
        self.setWindowTitle(tr("设置"))
        for idx, (key, _icon_name) in enumerate(_NAV_ITEMS):
            self.nav.item(idx).setText(_nav_title(key))
        self._fit_nav()
        self.btn_reset.setText(tr("恢复默认设置"))
        self.btn_cancel.setText(tr("取消"))
        self.btn_apply.setText(tr("应用"))
        self.btn_ok.setText(tr("确定"))
        # 重建页面以完整翻译所有标签与选项，同时无损还原当前输入值
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self.stack.addWidget(self._wrap_scroll(self._build_general_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_display_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_orca_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_interaction_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_storage_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_update_page()))
        self._apply_snapshot_to_widgets(snap)
        self._loaded_preset, self._preset_dirty = loaded, dirty
        if self._last_update_result is not None:
            self._render_update_result(self._last_update_result)
        self.toolbar_options.homes = homes
        self.toolbar_options.dirty = toolbar_dirty
        self.toolbar_options.style_selected = style_selected
        self.toolbar_options._show_side()
        self.open_tab(cur_tab)
        for i, value in enumerate(scroll):
            if value:
                area = self.stack.widget(i)
                QTimer.singleShot(0, area, lambda a=area, v=value: a.verticalScrollBar().setValue(v))

    def _apply_snapshot_to_widgets(self, snap: dict) -> None:
        self._select_combo(self.combo_lang, snap["language"])
        self._select_combo(self.combo_font_size, snap.get("ui_font_size", T.FONT_BODY_DEFAULT))
        self.spin_win_w.setValue(int(snap.get("window_width", 1100)))
        self.spin_win_h.setValue(int(snap.get("window_height", 640)))
        self._sync_win_preset_from_spins()
        self._select_combo(self.combo_energy_unit, snap["energy_unit"])
        self._select_combo(self.combo_length_unit, snap["length_unit"])
        self.chk_auto_show_results.setChecked(bool(snap.get("auto_show_results_on_open", True)))
        self.chk_confirm_unsaved.setChecked(snap["confirm_unsaved_on_close"])
        self.chk_watch_files.setChecked(snap["auto_detect_file_changes"])
        self.chk_startup_disclaimer.setChecked(snap["show_startup_disclaimer"])
        self.chk_update_prerelease.setChecked(bool(snap.get("update_include_prerelease", True)))
        self._select_combo(self.combo_preset, snap["display_preset"])
        self._select_combo(self.combo_mesh_quality, snap["mesh_quality"])
        self._set_bg_hex(snap["bg_color"])
        self.chk_axes.setChecked(snap["show_axes"])
        self.chk_nonbonded.setChecked(snap["show_nonbonded"])
        self.chk_table_coloring.setChecked(snap["table_value_coloring"])
        self._select_combo(self.combo_orb_preset, snap["orbital_classic_preset"])
        self._select_combo(self.combo_orb_quality, snap["orbital_quality"])
        self.chk_orb_gpu.setChecked(snap["orbital_gpu"])
        for key, switch in self._view_options.items():
            switch.setChecked(snap.get(key, False) is True)
        self.edit_orca_dir.setText(snap["orca_dir"])
        self.edit_wsl_orca_dir.setText(snap.get("wsl_orca_dir", ""))
        self.edit_wsl_distro.setText(snap.get("wsl_distro", ""))
        raw_insts = snap.get("orca_installations", [])
        self._discovered_orca = [
            inst for raw in (raw_insts if isinstance(raw_insts, list) else [])
            if (inst := orca_discovery.OrcaInstallation.load(raw)) is not None
        ]
        self._refresh_orca_versions_combo(select_current=True)
        self.edit_nbo_path.setText(snap.get("nbo_exe_path", ""))
        self.ssh_editor.set_data(snap.get("ssh_profile"))
        self.cluster_editor.set_data(snap.get("ssh_scheduler"), snap.get("ssh_presets"))
        self.wave_tools.load(snap.get("wave_tools", []), snap.get("wave_default", ""))
        self.toolbar_options.set_value(snap.get("editor_toolbar", {}))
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
        self.save_options.load(snap)
        self.spin_cache_limit.setValue(snap["cache_limit_mb"])
        self._refresh_cache_usage()
