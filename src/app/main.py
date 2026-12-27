# -*- coding: utf-8 -*-
"""ORCA View —— UI 壳（PySide6）。只做调度，不含业务逻辑。

文件中心：拖入 .xyz / .out / .molden → sniff 识别 → 分发渲染。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from modules.structure_viewer import StructureCanvas, StructurePanel

import gc
import os
import sys

# 限制底层 BLAS/OpenMP 默认线程内存池，防止多核主机启动即预留数百 MB 私有提交内存
for _blas_var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_blas_var, "2")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import math

import numpy as np
from PySide6 import QtCore
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (QColor, QDragEnterEvent, QDropEvent, QKeySequence,
                           QShortcut)
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QComboBox, QDialog, QDockWidget,
    QFileIconProvider, QHBoxLayout, QHeaderView, QLabel, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton,
    QSlider, QSplitter, QStackedWidget, QStatusBar, QTableWidget, QTableWidgetItem,
    QTabBar, QTabWidget, QVBoxLayout, QWidget,
)

from core import get_version, i18n, settings, sniff, ui_tokens as T
from core.logs import swallowed
from core.i18n import tr
from core.elements import atomic_mass, hill_formula, lookup
from core.tasks import run_in_background
from core.cancellation import CancellationToken
from app import theme
from app.analysis_mixin import AnalysisMixin
from app.v2_bridge_mixin import V2BridgeMixin
from display.left_toolbar import ChemToolSidebar


# ---- 现代浅色主题（色值集中在 app/theme.py；行为活化能：跟随电脑默认白色） ----
BG_2 = theme.SURFACE
TXT = theme.TXT
ACCENT = theme.ACCENT

# dock 标题栏高度：足够容纳 12px 中文标题（「优化曲线（opt）」纵向完整显示，绝不被裁切/缩扁）
_DOCK_TITLE_H = 52
_OPT_DOCK_DEFAULT_WIDTH = 360


class _DockTitle(QWidget):
    def sizeHint(self):
        size = super().sizeHint()
        size.setHeight(_DOCK_TITLE_H)
        return size

    def minimumSizeHint(self):
        return QtCore.QSize(0, _DOCK_TITLE_H)


class DropArea(QWidget):
    """中央空态：精致 hero（芳香环图标 + 标题 + 副标题 + 主次按钮），拖入时淡蓝高亮。"""

    def __init__(self, parent_win):
        super().__init__()
        self.win = parent_win
        self.setAcceptDrops(True)
        self.setObjectName("dropArea")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._build()
        self._set_idle()

    def _build(self):
        from display.ui_kit import PrimaryButton, SecondaryButton
        from core import ui_tokens as T

        v = QVBoxLayout(self)
        v.setAlignment(Qt.AlignCenter)
        v.setSpacing(0)

        icon = QLabel()
        icon.setAlignment(Qt.AlignCenter)
        icon.setPixmap(theme.hero_icon(72))
        icon.setStyleSheet("background: transparent; border: none;")
        v.addWidget(icon)
        v.addSpacing(20)

        title = QLabel(APP_NAME)
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(
            f"font-size: 24px; font-weight: 700; color: {T.TEXT};"
            " letter-spacing: 0.3px; background: transparent; border: none;")
        v.addWidget(title)
        v.addSpacing(10)

        self._lbl_hint = QLabel(tr("拖入量子化学文件  ·  Ctrl+O 打开  ·  Ctrl+N 新建  ·  Ctrl+V 粘贴结构"))
        self._lbl_hint.setAlignment(Qt.AlignCenter)
        self._lbl_hint.setStyleSheet(
            f"font-size: 12px; color: {T.TEXT_3}; background: transparent; border: none;")
        v.addWidget(self._lbl_hint)
        v.addSpacing(22)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.setAlignment(Qt.AlignCenter)

        self._btn_open = PrimaryButton(tr("打开文件"))
        self._btn_open.clicked.connect(self.win._pick_file)
        btn_row.addWidget(self._btn_open)

        self._btn_new = SecondaryButton(tr("新建分子"))
        self._btn_new.clicked.connect(self.win._new_document)
        btn_row.addWidget(self._btn_new)
        v.addLayout(btn_row)

    def retranslate_ui(self) -> None:
        self._lbl_hint.setText(tr("拖入量子化学文件  ·  Ctrl+O 打开  ·  Ctrl+N 新建  ·  Ctrl+V 粘贴结构"))
        self._btn_open.setText(tr("打开文件"))
        self._btn_new.setText(tr("新建分子"))

    def _set_idle(self):
        self.setStyleSheet("QWidget#dropArea { background: transparent; }")

    def _set_hover(self):
        from core import ui_tokens as T
        self.setStyleSheet(
            f"QWidget#dropArea {{ background: {T.ACCENT_SOFT};"
            f" border: 1.5px dashed {T.ACCENT_RING}; border-radius: 14px; }}")

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._set_hover()

    def dragLeaveEvent(self, e):
        self._set_idle()

    def dropEvent(self, e: QDropEvent):
        self._set_idle()
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            e.acceptProposedAction()
            QTimer.singleShot(0, lambda ps=urls: self.win.open_files(ps))



from app.window_constants import (
    APP_NAME,
    BG,
    BORDER,
    TXT_DIM,
    VERSION,
    VIEW_BG,
)
from app.document_tabs import DocumentTabsMixin
from app.document_loading import DocumentLoadingMixin
from app.workspace import WorkspaceMixin
from app.playback import PlaybackMixin
from app.monitoring import MonitoringMixin


def _external_job_writer(output):
    from modules.job_runner.runner import _active_writer
    return _active_writer(output)


def _validate_queued_input(text):
    from modules.job_submit.basis_advice import input_issues
    from modules.job_submit.builder import validate_centers
    if issue := input_issues(text):
        raise ValueError(issue[1])
    validate_centers(text)


class MainWindow(
    DocumentTabsMixin,
    DocumentLoadingMixin,
    WorkspaceMixin,
    PlaybackMixin,
    MonitoringMixin,
    V2BridgeMixin,
    AnalysisMixin,
    QMainWindow,
):
    def __init__(self):
        super().__init__()
        from core.job_files import register_probe
        register_probe(_external_job_writer, _validate_queued_input)
        self._init_v2_bridge()
        self.setWindowTitle(f"{APP_NAME} {VERSION}")
        self._apply_default_window_geometry()
        self.setStyleSheet(
            "QMainWindow { background: #FFFFFF; }"
            " QMainWindow::separator { background: transparent; width: 2px; height: 2px; }"
            " QMainWindow::separator:hover { background: #CBD5E1; }"
        )
        self.setAcceptDrops(True)   # 载入文件后，拖到窗口任意位置也能换文件
        self._shortcut_open = QShortcut(QKeySequence.Open, self)
        self._shortcut_open.activated.connect(self._pick_file)
        self._shortcut_save = QShortcut(QKeySequence.Save, self)
        self._shortcut_save.activated.connect(self._save_current_structure)
        self._shortcut_save_as = QShortcut(QKeySequence("Ctrl+Shift+S"), self)
        self._shortcut_save_as.activated.connect(lambda: self._save_current_structure(force_dialog=True))
        self._shortcut_new = QShortcut(QKeySequence.New, self)
        self._shortcut_new.activated.connect(self._new_document)
        self._shortcut_close_tab = QShortcut(QKeySequence("Ctrl+W"), self)
        self._shortcut_close_tab.setAutoRepeat(False)
        self._shortcut_close_tab.activated.connect(self._close_current_tab)
        self._shortcut_next_tab = QShortcut(QKeySequence("Ctrl+Tab"), self)
        self._shortcut_next_tab.activated.connect(self._next_document_tab)
        self._shortcut_cut = QShortcut(QKeySequence("Ctrl+X"), self)
        self._shortcut_cut.setAutoRepeat(False)
        self._shortcut_cut.activated.connect(self._cut_to_clipboard)
        self._shortcut_paste = QShortcut(QKeySequence.Paste, self)
        self._shortcut_paste.activated.connect(self._paste_from_clipboard)
        self._shortcut_hide = QShortcut(QKeySequence("Ctrl+H"), self)
        self._shortcut_hide.activated.connect(self._shortcut_hide_atoms)
        self._shortcut_unhide = QShortcut(QKeySequence("Ctrl+Shift+H"), self)
        self._shortcut_unhide.activated.connect(self._shortcut_unhide_atoms)

        self.canvas: StructureCanvas | None = None
        self.panel: StructurePanel | None = None
        # D-06 单窗口合并：编辑模式状态（不再开独立编辑器窗口）
        self._editing: bool = False
        self._editor_vc = None           # 当前编辑模式下的 ViewerCanvas
        self._toolbar_chooser = None
        self._edit_container: QWidget | None = None  # 编辑画布容器（主窗口中央）
        self._orbital_windows: list = []  # 进程内打开的轨道查看器（防 GC）
        self._child_windows: list = []    # 所有子窗口（轨道/光谱/ESP/作业监控），主窗口关闭时一起关
        self._current_path: str | None = None
        self._frames: list[dict] = []
        self._frame_idx: int = 0
        self._quality: str = "high"
        self._meta: dict = {}

        # 振动状态（单模/双模叠加共用）
        self._vib_modes: list = []
        self._vib_base: np.ndarray | None = None
        self._vib_active: tuple | None = None
        self._vib_signature: tuple | None = None
        self._vib_t: float = 0.0
        self._vib_timer = QTimer(self)
        self._vib_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._vib_timer.setInterval(16)
        self._vib_timer.timeout.connect(self._vibration_tick)

        root = QWidget()
        self.setCentralWidget(root)
        self._layout = QVBoxLayout(root)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self._docs: list[dict] = []
        self._active: int = -1
        self._blank_seq: int = 0

        self._build_topbar()

        # 顶栏下方独立 QMainWindow 壳层：左侧居中悬浮胶囊主工具栏 + 纯白中央工作区
        self._body_shell = QMainWindow(root)
        self._body_shell.setWindowFlags(Qt.Widget)
        self._body_shell.setStyleSheet(
            "QMainWindow { background: #FFFFFF; }"
            "QMainWindow::separator { background: transparent; width: 0px; height: 0px; }"
        )

        # 主体栈：Page 0 = 空态 Hero，Page 1 = 内部 _workspace
        self._body_stack = QStackedWidget()
        self._workspace: QMainWindow | None = None
        self._canvas_stack: QStackedWidget | None = None

        self._page = QWidget()
        self._page.setObjectName("page")
        page_lay = QVBoxLayout(self._page)
        page_lay.setContentsMargins(24, 20, 24, 20)
        page_lay.setSpacing(0)
        self.drop_area = DropArea(self)
        page_lay.addWidget(self.drop_area, 1)
        self._body_stack.addWidget(self._page)

        self._body_shell.setCentralWidget(self._body_stack)
        self._sidebar_dock, self._sidebar = ChemToolSidebar.create_dock(self._body_shell, title="")
        self._sidebar.action_triggered.connect(self._on_sidebar_action)
        self._sidebar._result_menu.aboutToHide.connect(
            lambda: QTimer.singleShot(0, self._sync_rail_active)
        )
        self._body_shell.addDockWidget(Qt.LeftDockWidgetArea, self._sidebar_dock)
        self._sidebar_dock.hide()
        QTimer.singleShot(0, lambda: self._body_shell.resizeDocks([self._sidebar_dock], [self._sidebar.sizeHint().width()], Qt.Horizontal))
        self._layout.addWidget(self._body_shell, 1)

        sb = QStatusBar()
        sb.setSizeGripEnabled(False)
        sb.setContentsMargins(4, 0, 6, 1)
        self.setStatusBar(sb)
        self.lbl_status = QLabel(tr("就绪"))
        self.lbl_status.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_symmetry = QPushButton("")
        self.lbl_symmetry.setFlat(True)
        self.lbl_symmetry.setFixedHeight(20)
        self.lbl_symmetry.setCursor(Qt.PointingHandCursor)
        self.lbl_symmetry.setToolTip(tr("当前点群与分子编辑对称性约束状态"))
        self.lbl_symmetry.setStyleSheet(
            f"QPushButton {{ color: {T.ACCENT}; background: {T.ACCENT_SOFT}; border: 1px solid {T.ACCENT_BORDER};"
            " border-radius: 10px; font-size: 11px; font-weight: 600; min-height: 0px; max-height: 20px;"
            " padding: 0px 10px; margin: 0px 4px; }"
            f"QPushButton:hover {{ background: {T.HOVER}; border-color: {T.ACCENT_RING}; }}"
        )
        self.lbl_symmetry.clicked.connect(lambda: self._on_sidebar_action("symmetry"))
        self.lbl_symmetry.hide()
        self.lbl_stats = QLabel("")
        self.lbl_status.setStyleSheet(f"color: {TXT_DIM}; font-size: 11px; padding: 0px 10px;")
        self.lbl_stats.setStyleSheet(f"color: {TXT_DIM}; font-size: 11px; padding: 0px 12px;")
        sb.addWidget(self.lbl_status, 1)
        sb.addPermanentWidget(self.lbl_symmetry)
        sb.addPermanentWidget(self.lbl_stats)
        self.lbl_qt = QLabel(f"Qt {QtCore.qVersion()}")
        self.lbl_qt.hide()
        # 外部修改检测（设置中心开启后每 2 秒采样当前文档文件指纹）
        self._file_change_prompt_open = False
        self._file_watch_timer = QTimer(self)
        self._file_watch_timer.setInterval(2000)
        self._file_watch_timer.timeout.connect(self._check_external_file_changes)
        self._apply_file_watch_setting()
        self._install_gl_surface_warmup(root)
        self._i18n_cb = self._retranslate_ui
        i18n.register_listener(self._i18n_cb)
        if i18n.get_language() != "zh_CN":
            self._retranslate_ui()

    def _install_gl_surface_warmup(self, host: QWidget) -> None:
        """在主窗口首次显示前挂一个隐藏的 QOpenGLWidget，使顶层窗口直接以 OpenGL 合成表面创建。

        否则首次拖入文件、第一个三维画布出现时，Qt 需要销毁并重建整个顶层原生窗口来切换表面类型，
        表现为载入完成瞬间整窗闪烁一下并空白片刻。
        """
        try:
            from PySide6.QtGui import QGuiApplication
            if QGuiApplication.platformName() in ("offscreen", "minimal"):
                return
            from PySide6.QtOpenGLWidgets import QOpenGLWidget
        except Exception:  # noqa: BLE001
            return
        warm = QOpenGLWidget(host)
        warm.setObjectName("glSurfaceWarmup")
        warm.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        warm.setFixedSize(1, 1)
        warm.hide()
        self._gl_surface_warmup = warm

    def _apply_default_window_geometry(self, *, width: int | None = None, height: int | None = None) -> None:
        """按设置应用默认启动窗口尺寸（默认 1100×640，并自适应屏幕居中）。"""
        raw_w = width if width is not None else settings.get("window_width", 1100)
        raw_h = height if height is not None else settings.get("window_height", 640)
        try:
            target_w = max(800, min(3840, int(raw_w or 1100)))
        except (TypeError, ValueError):
            target_w = 1100
        try:
            target_h = max(540, min(2160, int(raw_h or 640)))
        except (TypeError, ValueError):
            target_h = 640
        self._applied_window_pref = (target_w, target_h)
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = min(target_w, max(800, avail.width() - 32))
            h = min(target_h, max(540, avail.height() - 32))
            self.resize(w, h)
            self.move(
                avail.x() + max(0, (avail.width() - w) // 2),
                avail.y() + max(0, (avail.height() - h) // 2),
            )
        else:
            self.resize(target_w, target_h)

    # ---------------------------------------------------------------- 关闭

    def _has_unsaved_changes(self, doc_idx: int | None = None) -> bool:
        """判断目标文档（或全窗口）是否存在尚未保存的结构修改。"""
        if doc_idx is not None:
            if 0 <= doc_idx < len(self._docs):
                if self._docs[doc_idx].get("dirty"):
                    return True
                if (doc_idx == self._active and getattr(self, "_editing", False)
                        and self._editor_vc is not None and getattr(self._editor_vc, "_dirty", False)):
                    return True
            return False
        if (getattr(self, "_editing", False) and self._editor_vc is not None
                and getattr(self._editor_vc, "_dirty", False)):
            return True
        return any(d.get("dirty") for d in getattr(self, "_docs", []))

    def _confirm_unsaved(self, doc_idx: int | None = None) -> bool:
        """存在未保存修改时弹出「保存 / 另存为… · 不保存 · 取消」提示。返回 True 表示允许关闭。"""
        if not settings.get("confirm_unsaved_on_close", True):
            return True
        if not self._has_unsaved_changes(doc_idx):
            return True
        if doc_idx is None:
            indices = [self._active] + [i for i in range(len(self._docs)) if i != self._active]
            return all(self._confirm_unsaved(i) for i in indices if i >= 0)
        doc = self._docs[doc_idx]
        box = QMessageBox(self)
        box.setWindowTitle(tr("未保存的修改"))
        box.setTextFormat(Qt.PlainText)
        box.setText(tr("是否保存对 {name} 的修改？", name=doc.get("path") or doc.get("title") or tr("未命名")))
        box.setIcon(QMessageBox.Question)
        btn_save = box.addButton(tr("保存 / 另存为…"), QMessageBox.AcceptRole)
        btn_discard = box.addButton(tr("不保存"), QMessageBox.DestructiveRole)
        box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(btn_save)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_discard:
            return True
        if clicked is not btn_save:
            return False
        if doc_idx != self._active:
            self._tabbar.setCurrentIndex(doc_idx)
        if self._doc_by_path(None) is not doc:
            return False
        return bool(self._save_current_structure(force_dialog=True))

    def closeEvent(self, event):
        """关闭主窗口前检测未保存修改，并一并关闭所有子窗口。"""
        if not self._confirm_unsaved():
            event.ignore()
            return
        if getattr(self, "_toolbar_chooser", None) is not None:
            self._toolbar_chooser.reject()
        from app.wave_tasks import WaveTask
        for task in self.findChildren(WaveTask):
            task.stop(dispose=True)
        for doc in self._docs:
            if doc.get("_load_token"):
                doc["_load_token"].cancel()
            if pending := doc.pop("_reload_token", None):
                pending.cancel()
            doc.pop("_next_reload", None)
            doc.pop("_queued_snapshot", None)
            if (panel := doc.get("orbital_panel")) is not None:
                from shiboken6 import isValid
                if isValid(panel) and not getattr(panel, "_closed", False):
                    panel.stop_background()
        cb = getattr(self, "_i18n_cb", None)
        if cb is not None:
            i18n.unregister_listener(cb)
        if getattr(self, "_v2_priority_panel", None) is not None and hasattr(self._v2_priority_panel, "close_all_detached"):
            try:
                self._v2_priority_panel.close_all_detached()
            except Exception:  # noqa: BLE001
                swallowed("app.main.closeEvent")
        if self._monitor_hub is not None:
            self._monitor_hub.shutdown()
        for w in list(getattr(self, "_child_windows", [])) + \
                list(getattr(self, "_orbital_windows", [])):
            try:
                w.close()
            except Exception:  # noqa: BLE001
                swallowed("app.main.closeEvent")
        for attr in ("_opt_win", "_spectrum_win"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.close()
                except Exception:  # noqa: BLE001
                    swallowed("app.main.closeEvent")
        super().closeEvent(event)

    # ---------------------------------------------------------------- 内存

    @staticmethod
    def _process_memory_mb() -> float | None:
        """当前进程工作集（Windows GetProcessMemoryInfo）；失败返回 None。"""
        try:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            c = PMC()
            c.cb = ctypes.sizeof(PMC)
            psapi = ctypes.WinDLL("psapi")
            k32 = ctypes.WinDLL("kernel32")
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            ok = psapi.GetProcessMemoryInfo(
                k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
            return (c.WorkingSetSize / 1048576.0) if ok else None
        except Exception:  # noqa: BLE001 —— 非 Windows/受限环境静默降级
            return None

    def _update_memory(self):
        # 贯彻奥卡姆剃刀：状态栏不再展示内存噪声（ORCA 峰值内存归入「分子性质」查看）
        pass

    def _build_topbar(self):
        """统一 44px 应用顶栏：品牌 + 嵌入式文档标签 + 新建 + 幽灵工具菜单 + 打开主按钮。"""
        from PySide6.QtWidgets import QFrame
        from core import ui_tokens as T
        from display.ui_kit import IconButton, PrimaryButton, draw_line_icon
        from display.icons import make_tool_icon

        bar = QWidget()
        bar.setObjectName("toolbar")
        bar.setFixedHeight(38)
        bar.setStyleSheet(
            f"QWidget#toolbar {{ background: {T.CHROME}; border: none; "
            f"border-bottom: 1px solid {T.LINE}; }}"
        )
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 5, 14, 0)
        row.setSpacing(8)

        icon = QLabel()
        icon.setPixmap(theme.hero_icon(20))
        icon.setStyleSheet("background: transparent; border: none;")
        row.addWidget(icon, 0, Qt.AlignVCenter)

        brand = QLabel(APP_NAME)
        brand.setToolTip(f"{APP_NAME} v{VERSION}")
        brand.setStyleSheet(
            f"font-size: 13.5px; font-weight: 700; color: {T.TEXT};"
            " letter-spacing: 0.2px; background: transparent; border: none;")
        row.addWidget(brand, 0, Qt.AlignVCenter)

        ver_badge = QLabel(f"v{VERSION}")
        ver_badge.setToolTip(f"{APP_NAME} v{VERSION}")
        ver_badge.setStyleSheet(
            f"font-size: 10.5px; font-weight: 600; color: {T.TEXT_2};"
            f" background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE};"
            " border-radius: 8px; padding: 1px 6px;")
        row.addWidget(ver_badge, 0, Qt.AlignVCenter)

        # 内嵌文档标签区（仅在有打开文档时显示）
        self._tab_strip = QWidget(bar)
        self._tab_strip.setObjectName("tabStrip")
        self._tab_strip.setStyleSheet("QWidget#tabStrip { background: transparent; border: none; }")
        tab_row = QHBoxLayout(self._tab_strip)
        tab_row.setContentsMargins(6, 0, 4, 0)
        tab_row.setSpacing(4)

        sep = QFrame(self._tab_strip)
        sep.setFixedSize(1, 18)
        sep.setStyleSheet(f"background: {T.LINE_STRONG}; border: none;")
        tab_row.addWidget(sep, 0, Qt.AlignVCenter)
        tab_row.addSpacing(4)

        self._tabbar = QTabBar()
        self._tabbar.setObjectName("docTabs")
        self._tabbar.setExpanding(False)
        self._tabbar.setMovable(True)
        self._tabbar.setTabsClosable(False)
        self._tabbar.setDrawBase(False)
        self._tabbar.setElideMode(Qt.ElideRight)
        self._tabbar.setUsesScrollButtons(True)
        self._tabbar.setStyleSheet(
            "QTabBar { background: transparent; border: none; }"
            f" QTabBar::tab {{ background: transparent; color: {T.TEXT_2};"
            "  height: 33px; padding: 0px 8px 0px 12px; margin-right: 2px;"
            "  max-width: 230px; min-width: 108px;"
            "  border: 1px solid transparent; border-bottom: none;"
            "  border-top-left-radius: 8px; border-top-right-radius: 8px; font-size: 12px; }"
            f" QTabBar::tab:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
            f" QTabBar::tab:selected {{ background: {T.SURFACE}; color: {T.TEXT}; font-weight: 600;"
            f"  border-color: {T.LINE}; margin-bottom: -1px; }}"
        )
        self._tabbar.currentChanged.connect(self._on_tab_changed)
        self._tabbar.tabMoved.connect(self._on_tab_moved)
        tab_row.addWidget(self._tabbar, 0, Qt.AlignBottom)

        # 与整条顶栏共享同一水平中线（y = 5..38 内垂直居中）
        self._btn_new_tab = IconButton(
            draw_line_icon("plus", 15, T.TEXT_2), tr("新建空白分子 (Ctrl+N)"), self._tab_strip, size=28
        )
        self._btn_new_tab.clicked.connect(self._new_document)
        tab_row.addWidget(self._btn_new_tab, 0, Qt.AlignVCenter)
        tab_row.addStretch(1)

        self._tab_strip.hide()
        mid_host = QWidget(bar)
        mid_host.setObjectName("mwMidHost")
        mid_host.setStyleSheet("QWidget#mwMidHost { background: transparent; border: none; }")
        mid_lay = QHBoxLayout(mid_host)
        mid_lay.setContentsMargins(0, 0, 0, 0)
        mid_lay.setSpacing(0)
        mid_lay.addWidget(self._tab_strip, 1)
        row.addWidget(mid_host, 1)

        # 1) 工具菜单（仅保留真正的计算/批量实用工具，按职能分组）
        self.btn_tools = IconButton(make_tool_icon("tools", 20), tr("工具"), bar, size=30)
        self.btn_tools.setFixedWidth(42)
        self.btn_tools.setIconSize(QtCore.QSize(32, 20))
        self.btn_tools.setAccessibleName(tr("工具"))
        self.btn_tools.setPopupMode(self.btn_tools.ToolButtonPopupMode.InstantPopup)
        self.tools_menu = QMenu(self)
        self._tools_actions: list[tuple[object, str]] = []

        def _add_tool_act(zh_label: str, slot):
            act = self.tools_menu.addAction(tr(zh_label), slot)
            self._tools_actions.append((act, zh_label))
            return act

        _add_tool_act("结果汇总…", self._open_results_table)
        self.tools_menu.addSeparator()
        _add_tool_act("启动 ORCA 计算并监控…", self._launch_and_monitor_orca)
        _add_tool_act("计算监控…", self._open_job_monitor)
        for title, key in (("任务队列与调度…", "scheduler"), ("进程管理…", "processes"), ("批处理…", "batch")):
            _add_tool_act(title, lambda checked=False, k=key: self._on_sidebar_action(k))
        self.tools_menu.addSeparator()
        _add_tool_act("orca_2mkl（GBW 转 Molden 轨道）…", self._open_orca_2mkl)
        _add_tool_act("从超算加载轨道", self._open_cluster_orbitals)
        self._wave_retry = None
        self._wave_retry_action = _add_tool_act("继续上次转换…", self._retry_wave)
        self._wave_retry_action.setVisible(False)
        _add_tool_act("orca_plot（GBW 生成 Cube 格点）…", self._open_orca_plot)
        _add_tool_act("orca_2aim（GBW 转 WFN/WFX）…", self._open_orca_2aim)
        _add_tool_act("orca_2json（GBW 转 JSON）…", self._open_orca_2json)
        _add_tool_act("orca_mapspc（光谱展宽导出）…", self._open_orca_mapspc)
        self.btn_tools.setMenu(self.tools_menu)
        row.addWidget(self.btn_tools, 0, Qt.AlignVCenter)

        # 2) 系统设置中心入口
        self.btn_settings = IconButton(make_tool_icon("settings", 20), tr("设置"), bar, size=30)
        self.btn_settings.setIconSize(QtCore.QSize(20, 20))
        self.btn_settings.setAccessibleName(tr("设置"))
        self.btn_settings.clicked.connect(lambda: self._open_settings("general"))
        row.addWidget(self.btn_settings, 0, Qt.AlignVCenter)

        # 3) 帮助入口（圆形问号按钮 + 精简菜单）
        self.btn_help = IconButton(draw_line_icon("help", 17, T.TEXT_2), tr("帮助"), bar, size=30)
        self.btn_help.setPopupMode(self.btn_help.ToolButtonPopupMode.InstantPopup)
        self.help_menu = QMenu(self)
        self._help_actions: list[tuple[object, str]] = []

        def _add_help_act(zh_label: str, slot):
            act = self.help_menu.addAction(tr(zh_label), slot)
            self._help_actions.append((act, zh_label))
            return act

        _add_help_act("使用说明与快捷键…", self._open_help_guide)
        _add_help_act("检查 ORCA 环境…", lambda: self._open_settings("orca"))
        _add_help_act("打开数据与缓存目录…", self._open_data_dir)
        self.help_menu.addSeparator()
        _add_help_act("关于 OrcaView", self._show_about)
        self.btn_help.setMenu(self.help_menu)
        row.addWidget(self.btn_help, 0, Qt.AlignVCenter)

        # 4) 主操作按钮
        self.btn_open = PrimaryButton(tr("打开文件"))
        self.btn_open.clicked.connect(self._pick_file)
        row.addWidget(self.btn_open, 0, Qt.AlignVCenter)
        self._layout.addWidget(bar)

    def _open_settings(self, initial_tab: str = "general") -> None:
        from display.settings_dialog import SettingsDialog
        chooser = getattr(self, "_toolbar_chooser", None)
        if chooser is not None:
            chooser.reject()
        existing = getattr(self, "_settings_dlg", None)
        if existing is not None:
            try:
                existing.open_tab(initial_tab)
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return
            except RuntimeError:
                self._settings_dlg = None
        from modules.structure_editor.element_bar import ElementPreferences
        from modules.structure_editor.fragment_bar import FragmentBarPreferences
        from modules.structure_editor.wheel_tools import WheelPreferences
        dlg = SettingsDialog(self, initial_tab=initial_tab)
        from app.style_session import open_current
        dlg.display_layers_requested = lambda: open_current(self)
        dlg.wheel_dialog = WheelPreferences
        dlg.elements_dialog = ElementPreferences
        dlg.fragments_dialog = FragmentBarPreferences
        dlg.settings_applied.connect(self._apply_settings_payload)
        self._settings_dlg = dlg
        self._track_child_window(dlg, delete_on_close=True)
        dlg.destroyed.connect(lambda _o=None: setattr(self, "_settings_dlg", None))
        dlg.show()
        dlg.raise_()

    def _sync_appearance_to_all_views(
        self,
        *,
        preset: str | None = None,
        appearance: dict | None = None,
        bg: str | None = None,
        show_axes: bool | None = None,
        show_nonbonded: bool | None = None,
        persist: bool = True,
        skip_canvas=None,
        skip_orbital=None,
        skip_surface=None,
        from_settings_dialog: bool = False,
        view_options: dict | None = None,
        quality: str | None = None,
    ) -> None:
        """统一将三维外观样式即时同步到所有打开标签、编辑态画布、轨道/表面面板与设置中心。"""
        from vendor.orcaview.molecule import (
            SKELETON_PRESETS, preset_material, resolve_preset_appearance,
        )
        from modules.structure_viewer.viewer import APPEARANCE_REV, DEFAULT_APPEARANCE

        saved = settings.get("appearance", {})
        base = dict(DEFAULT_APPEARANCE)
        if isinstance(saved, dict):
            base.update(saved)

        if isinstance(appearance, dict) and appearance:
            resolved = dict(base)
            resolved.update(appearance)
            preset_key = str(preset or resolved.get("preset") or base.get("preset") or "motong")
            if preset and preset in SKELETON_PRESETS and preset != resolved.get("preset"):
                resolved = resolve_preset_appearance(preset, bg=bg or resolved.get("bg"), base=resolved)
            elif bg:
                resolved["bg"] = str(bg)
        elif preset and preset in SKELETON_PRESETS:
            preset_key = str(preset)
            resolved = resolve_preset_appearance(preset_key, bg=bg or base.get("bg"), base=base)
        else:
            preset_key = str(base.get("preset", "motong"))
            resolved = dict(base)
            if bg:
                resolved["bg"] = str(bg)

        if preset_key not in SKELETON_PRESETS:
            preset_key = "motong"
        resolved["preset"] = preset_key

        style_changed = bool(preset or appearance or bg)
        if quality:
            self._quality = quality
        if persist:
            prefs = {}
            if style_changed:
                prefs.update(appearance=dict(resolved), appearance_rev=APPEARANCE_REV)
            if show_axes is not None:
                prefs["show_axes"] = bool(show_axes)
            if show_nonbonded is not None:
                prefs["show_nonbonded"] = bool(show_nonbonded)
            if quality:
                prefs["mesh_quality"] = quality
            settings.update(prefs)

        canvases: list = []
        seen_ids: set[int] = set()
        for d in getattr(self, "_docs", ()):
            cv = d.get("canvas")
            if cv is not None and id(cv) not in seen_ids:
                seen_ids.add(id(cv))
                canvases.append(cv)
            holder = d.get("holder")
            if style_changed and holder is not None and resolved.get("bg"):
                try:
                    css = f"background: {resolved['bg']};"
                    if holder.styleSheet() != css:
                        holder.setStyleSheet(css)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")
        if getattr(self, "canvas", None) is not None and id(self.canvas) not in seen_ids:
            seen_ids.add(id(self.canvas))
            canvases.append(self.canvas)

        patch = {k: resolved[k] for k in DEFAULT_APPEARANCE if style_changed and k in resolved}
        for cv in canvases:
            if cv is skip_canvas:
                continue
            try:
                if hasattr(cv, "apply_display_settings"):
                    cv.apply_display_settings(patch, quality=quality, options=view_options,
                                              axes=show_axes, nonbonded=show_nonbonded)
                else:
                    if quality and hasattr(cv, "set_mesh_quality"):
                        cv.set_mesh_quality(quality)
                    if view_options and hasattr(cv, "set_view_options"):
                        cv.set_view_options(view_options, rebuild=not patch)
                    if patch:
                        cv.set_appearance(persist=False, **patch)
                    if show_axes is not None and hasattr(cv, "set_show_axes"):
                        cv.set_show_axes(bool(show_axes))
                    if show_nonbonded is not None and hasattr(cv, "set_show_nonbonded"):
                        cv.set_show_nonbonded(bool(show_nonbonded))
            except Exception:  # noqa: BLE001
                swallowed("app.main._sync_appearance_to_all_views")

        if (style_changed or quality or show_axes is not None) and getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None:
            try:
                self._editor_vc.apply_appearance(
                    dict(resolved) if style_changed else None,
                    material=preset_material(preset_key) if style_changed else None,
                    show_axes=show_axes, quality=quality,
                )
                container = getattr(self, "_edit_container", None)
                if style_changed and container is not None and resolved.get("bg"):
                    css = f"QWidget#editContainer {{ background: {resolved['bg']}; }}"
                    if container.styleSheet() != css:
                        container.setStyleSheet(css)
            except Exception:  # noqa: BLE001
                swallowed("app.main._sync_appearance_to_all_views")

        for d in getattr(self, "_docs", ()):
            orb_p = d.get("orbital_panel")
            if quality and hasattr(orb_p, "sync_from_canvas"):
                orb_p.sync_from_canvas(d.get("canvas"), mesh_quality=quality)
            if style_changed and orb_p is not None and orb_p is not skip_orbital and hasattr(orb_p, "sync_skeleton_preset"):
                try:
                    orb_p.sync_skeleton_preset(preset_key)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")
        windows = [d.get("orbital_win") for d in getattr(self, "_docs", ())]
        windows.extend(getattr(self, "_orbital_windows", ()))
        for orb_w in windows:
            if orb_w is None or id(orb_w) in seen_ids:
                continue
            seen_ids.add(id(orb_w))
            try:
                canvas = getattr(orb_w, "canvas", None)
                if view_options and hasattr(canvas, "set_view_options"):
                    canvas.set_view_options(view_options)
                if style_changed and hasattr(orb_w, "sync_skeleton_preset"):
                    orb_w.sync_skeleton_preset(preset_key)
            except Exception:  # noqa: BLE001
                swallowed("app.main._sync_appearance_to_all_views")

        surf_dock = getattr(self, "_structure_panels", {}).get("surfaces")
        if style_changed and surf_dock is not None:
            surf_w = surf_dock.widget() if hasattr(surf_dock, "widget") else None
            if surf_w is not None and surf_w is not skip_surface and hasattr(surf_w, "sync_skeleton_preset"):
                try:
                    surf_w.sync_skeleton_preset(preset_key)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")

        quick = getattr(self, "_appearance_dlg", None)
        if quick is not None and skip_canvas is None and hasattr(quick, "sync_controls"):
            quick.sync_controls()
        if not from_settings_dialog and getattr(self, "_settings_dlg", None) is not None:
            try:
                if hasattr(self._settings_dlg, "sync_from_settings"):
                    self._settings_dlg.sync_from_settings()
            except Exception:  # noqa: BLE001
                swallowed("app.main._sync_appearance_to_all_views")

    def _on_preset_selected(self, preset_key: str) -> None:
        """从右键骨架样式菜单快捷切换预设：全窗口联动并持久化。"""
        if not preset_key:
            return
        self._sync_appearance_to_all_views(preset=str(preset_key), persist=True)

    def _on_appearance_dialog_changed(self, change: dict) -> None:
        """Mirror the source canvas without rebuilding it twice."""
        canvas = change["source"]
        self._sync_appearance_to_all_views(
            appearance=dict(canvas.appearance) if "appearance_patch" in change else None,
            show_axes=change.get("show_axes"),
            show_nonbonded=change.get("show_nonbonded"),
            skip_canvas=canvas,
        )

    def _apply_settings_payload(self, payload: dict) -> None:
        """将设置中心的修改即时同步到全部打开标签、编辑态画布、轨道/表面面板与主窗口。"""
        if not isinstance(payload, dict):
            return
        options = {k: payload[k] for k in ("view_detail", "view_ssao", "view_oit") if k in payload}
        if options or payload.keys() & {"mesh_quality", "appearance", "display_preset", "bg_color",
                                       "show_axes", "show_nonbonded"}:
            self._sync_appearance_to_all_views(
                preset=payload.get("display_preset"),
                appearance=payload.get("appearance"),
                bg=payload.get("bg_color"),
                show_axes=payload.get("show_axes"),
                show_nonbonded=payload.get("show_nonbonded"),
                quality=payload.get("mesh_quality"),
                persist=False, from_settings_dialog=True, view_options=options,
            )
        if "ui_font_size" in payload:
            from app import theme as _theme
            _theme.apply_font_size(QApplication.instance(), float(payload["ui_font_size"]))
            panel = getattr(self, "_v2_priority_panel", None)
            if panel is not None:
                for tab_btn in getattr(panel, "_tab_buttons", {}).values():
                    if hasattr(tab_btn, "_update_width"):
                        tab_btn._update_width()
                    tab_btn.update()
        if "window_width" in payload or "window_height" in payload:
            try:
                new_w = int(payload.get("window_width", settings.get("window_width", 1100)) or 1100)
                new_h = int(payload.get("window_height", settings.get("window_height", 640)) or 640)
            except (TypeError, ValueError):
                new_w, new_h = 1100, 640
            is_max_fn = getattr(self, "isMaximized", None)
            apply_geo_fn = getattr(self, "_apply_default_window_geometry", None)
            if (
                callable(apply_geo_fn)
                and (new_w, new_h) != getattr(self, "_applied_window_pref", None)
                and not (callable(is_max_fn) and is_max_fn())
            ):
                apply_geo_fn(width=new_w, height=new_h)
        if ("editor_toolbar" in payload or "editor_toolbar_positions" in payload) and getattr(self, "_editing", False):
            self._editor_vc.builder_dock().configure()
        if "triad_scale" in payload and getattr(self, "_editing", False):
            vc = getattr(self, "_editor_vc", None)
            if vc is not None and hasattr(vc, "gimbal_active") and vc.gimbal_active():
                vc._update_gimbal()
        if "auto_detect_file_changes" in payload:
            self._apply_file_watch_setting()
        if "auto_show_results_on_open" in payload and getattr(self, "_v2_priority_dock", None) is not None:
            doc = self._doc_by_path(None)
            if bool(payload["auto_show_results_on_open"]) and doc is not None and doc.get("loaded"):
                doc.pop("_results_manually_closed", None)
                doc.pop("_results_collapsed",None)
                self._refresh_v2_priority_panel(self._meta, doc=doc)
        if "table_value_coloring" in payload and hasattr(self, "_refresh_all_table_colors"):
            self._refresh_all_table_colors()
        if "language" in payload:
            self._retranslate_ui()

    def _open_data_dir(self) -> None:
        import subprocess
        target = settings.data_root()
        if sys.platform == "win32":
            os.startfile(target)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])

    def _retranslate_ui(self) -> None:
        """切换语言后原地刷新主窗口顶栏、菜单、空态、侧栏与检查器标签。"""
        self.btn_tools.setToolTip(tr("工具"))
        self.btn_tools.setAccessibleName(tr("工具"))
        self.btn_settings.setAccessibleName(tr("设置"))
        self.btn_settings.setToolTip(tr("设置"))
        self.btn_help.setToolTip(tr("帮助"))
        self.btn_open.setText(tr("打开文件"))
        self._btn_new_tab.setToolTip(tr("新建空白分子 (Ctrl+N)"))
        from PySide6.QtWidgets import QTabBar
        for i in range(self._tabbar.count()):
            close_button = self._tabbar.tabButton(i, QTabBar.RightSide)
            if close_button is not None:
                close_button.setToolTip(tr("关闭此标签页 (Ctrl+W)"))
        for act, zh in getattr(self, "_tools_actions", ()):
            act.setText(tr(zh))
        for act, zh in getattr(self, "_help_actions", ()):
            act.setText(tr(zh))
        if hasattr(self, "drop_area") and hasattr(self.drop_area, "retranslate_ui"):
            self.drop_area.retranslate_ui()
        if hasattr(self, "_sidebar") and hasattr(self._sidebar, "retranslate_ui"):
            self._sidebar.retranslate_ui()
        if getattr(self, "_v2_priority_panel", None) is not None and hasattr(self._v2_priority_panel, "retranslate_ui"):
            self._v2_priority_panel.retranslate_ui()
        for idx, doc in enumerate(self._docs):
            canvas=doc.get("canvas")
            if getattr(canvas,"refresh_display_legend",None) and getattr(canvas,"display_state",None):
                canvas.refresh_display_legend()
            if doc.get("_header_fields"):
                header = self._header_text(*doc["_header_fields"])
                if doc.get("stats_text"):
                    doc["stats_text"] = header
                if idx == self._active and self.lbl_stats.text():
                    self.lbl_stats.setText(header)
                if idx == self._active and self._editing and getattr(self, "_view_stats_before_edit", ""):
                    self._view_stats_before_edit = header
            if doc.get("kind")=="blank" and "_blank_no" in doc and not doc.get("saved_path"):
                name = tr("未命名 {n}",n=doc["_blank_no"])
                doc.update(title=name,window_title=f"{APP_NAME} — {name}")
                self._tabbar.setTabText(idx,name)
                self._tabbar.setTabToolTip(idx,tr("新建空白文档"))
                if idx==self._active:
                    self.setWindowTitle(doc["window_title"])
            if "_paste_no" not in doc or doc.get("saved_path"):
                continue
            old = doc["title"]
            title = tr("粘贴结构 {n}", n=doc["_paste_no"])
            if old == title:
                continue
            doc["title"] = title
            self._tabbar.setTabText(idx, title)
            self._tabbar.setTabToolTip(idx, title)
            if doc.get("window_title") == f"{APP_NAME} — {old}":
                doc["window_title"] = f"{APP_NAME} — {title}"
                if idx == self._active and not self._editing:
                    self.setWindowTitle(doc["window_title"])
            # Only translate our generated completion message, never a later edit or error.
            status = doc.get("_paste_status")
            if status:
                doc["_paste_status"] = f"{title} · {tr('已从剪贴板导入')}"
                if doc.get("status_text") == status:
                    doc["status_text"] = doc["_paste_status"]
                if idx == self._active and self.lbl_status.text() == status:
                    self.lbl_status.setText(doc["_paste_status"])
        cur_status = self.lbl_status.text()
        notice = getattr(self, "_monitor_notice", None)
        if notice and cur_status == notice[0]:
            self._announce_monitor(notice[1], remote=notice[2])
        elif (cur_status.startswith(("原子着色", "Atom colors ·")) and self.canvas is not None
                and self.canvas._attr_colors is not None):
            doc = self._doc_by_path(None) or {}
            charge_panel = doc.get("_charge_widget")
            if charge_panel is not None and charge_panel.chk_color_atoms.isChecked():
                charge_panel._emit_color()
            elif getattr(self, "_last_charge_color_args", None) and self._last_charge_color_args[0]=="kind":
                self._reapply_last_charge_color()
        elif cur_status in ("就绪", "Ready"):
            self.lbl_status.setText(tr("就绪"))
        elif cur_status in ("已应用编辑", "Edits applied"):
            self.lbl_status.setText(tr("已应用编辑"))
        elif cur_status in ("编辑模式", "Edit Mode"):
            self.lbl_status.setText(tr("编辑模式"))
        elif cur_status in ("已退出编辑模式", "Exited Edit Mode"):
            self.lbl_status.setText(tr("已退出编辑模式"))

    # ---------------------------------------------------------------- ORCA 工具

    def _track_child_window(self, window, *, delete_on_close: bool = True) -> None:
        """登记子窗口并在关闭/销毁时自动解除强引用，避免长会话内存与 OpenGL 上下文泄漏。"""
        if window is None:
            return
        if delete_on_close:
            window.setAttribute(Qt.WA_DeleteOnClose, True)
        if window not in self._child_windows:
            self._child_windows.append(window)
        try:
            window.destroyed.connect(lambda _obj=None, w=window: self._untrack_child_window(w))
        except Exception:  # noqa: BLE001
            swallowed("app.main._track_child_window")

    def _untrack_child_window(self, window) -> None:
        try:
            self._child_windows.remove(window)
        except ValueError:
            pass
        try:
            self._orbital_windows.remove(window)
        except ValueError:
            pass
        if getattr(self, "_results_table", None) is window:
            self._results_table = None
        for d in getattr(self, "_docs", ()):
            if d.get("orbital_win") is window:
                d["orbital_win"] = None

    def _open_results_table(self):
        from modules.results_table import build_dialog

        window = getattr(self, "_results_table", None)
        if window is None:
            window = build_dialog(self)
            window.filesRequested.connect(self._load_results_table)
            window.fileOpened.connect(self.open_file)
            self._results_table = window
            self._track_child_window(window, delete_on_close=False)
            paths = [doc["path"] for doc in self._docs if doc["kind"] == sniff.KIND_ORCA_OUT]
            if paths:
                self._load_results_table(paths)
        window.show()
        window.raise_()

    def _load_results_table(self, paths):
        from parsing.orca_out import parse

        window = self._results_table
        paths = list(dict.fromkeys(os.path.abspath(path) for path in paths))
        window.set_loading(len(paths))

        def collect():
            results = []
            for path in paths:
                try:
                    if sniff.sniff(path) != sniff.KIND_ORCA_OUT:
                        raise ValueError("无法识别为 ORCA 输出")
                    raw = parse(path)
                    keys = ("task", "final_energy", "thermochemistry", "frequencies",
                            "converged", "terminated_normally", "is_opt", "uvvis")
                    results.append((path, {key: raw.get(key) for key in keys}, None))
                except (OSError, ValueError) as exc:
                    results.append((path, None, str(exc)))
            return results

        def ready(results, error):
            window.add_results(results or [(path, None, str(error)) for path in paths])

        run_in_background(collect, (), on_done=ready)


    # ---------------------------------------------------------------- 同名文档重新载入与外部修改检测

    @staticmethod
    def _file_signature(path) -> tuple[int, int] | None:
        """文件指纹（修改时间纳秒 + 字节数）；文件不存在时返回 None。"""
        if not path:
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (int(st.st_mtime_ns), int(st.st_size))

    def _restore_reload_camera(self, doc) -> None:
        """重新载入同名文档后无损还原用户原先的三维视角。"""
        if not doc or self.canvas is None:
            return
        if doc.get("_reload_display") and not doc.get("_preview_rendered"):
            from .style_tracking import apply_reload
            apply_reload(self,doc)
        snap = doc.pop("_reload_camera", None)
        if not snap:
            return
        from display.viewport3d import restore_camera
        if restore_camera(self.canvas.view.camera, snap):
            if hasattr(self.canvas, "cancel_autofit"):
                self.canvas.cancel_autofit()
            self.canvas._refresh_lighting()

    @staticmethod
    def _same_file_key(path) -> str:
        """文件身份键：解析联接点 / 符号链接并忽略大小写，用于判定不同写法是否指向同一文件。"""
        try:
            return os.path.normcase(os.path.realpath(os.path.abspath(path)))
        except (OSError, ValueError):
            return os.path.normcase(os.path.abspath(path))

    @staticmethod
    def _file_contains(path: str, needles: tuple[bytes, ...], chunk: int = 1 << 20) -> bool:
        """分块扫描文件，判断是否包含任一字节串（大小写不敏感）。"""
        keys = [n.lower() for n in needles]
        tail = max(len(k) for k in keys) - 1
        prev = b""
        try:
            with open(path, "rb") as fh:
                while True:
                    block = fh.read(chunk)
                    if not block:
                        return False
                    buf = (prev + block).lower()
                    if any(k in buf for k in keys):
                        return True
                    prev = buf[-tail:] if tail > 0 else b""
        except OSError:
            return False

    def _reload_precheck(self, path: str, kind: str) -> bool:
        """重新载入前确认新文件已包含可解析的几何，避免作业刚截断重写时丢弃现有视图。"""
        if kind == sniff.KIND_ORCA_HESS:
            # 需完整的原子块与频率（按文件自身编码解析），避免作业改写中途替换掉现有视图
            try:
                from parsing.hess import parse_hess
                d = parse_hess(path)
            except (OSError, ValueError):
                return False
            return bool(d.get("geometry")) and bool(d.get("frequencies"))
        if kind == sniff.KIND_FCHK:
            return self._file_contains(path, (b"Alpha MO coefficients",))
        if kind in (sniff.KIND_ORCA_OUT, sniff.KIND_MOLDEN):
            # 检索词按文件自身编码（含 UTF-16）编码后再查找，避免 UTF-16 输出永远预检失败
            from core.textio import detect_encoding, encode_needle
            try:
                with open(path, "rb") as fh:
                    _dec, search, _rep = detect_encoding(fh.read(4096))
            except OSError:
                return False
            needle = ("CARTESIAN COORDINATES (ANGSTROEM)" if kind == sniff.KIND_ORCA_OUT
                      else "[Atoms]")
            return self._file_contains(path, (encode_needle(needle, search),))
        if kind == sniff.KIND_STRUCTURE_XYZ:
            if path.lower().endswith(".xyz"):
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                        lines = [fh.readline(),fh.readline()]
                        n=int(lines[0].split()[0])
                        for _ in range(n):
                            row=fh.readline()
                            if not row:
                                break
                            lines.append(row)
                    if n <= 0:
                        return False
                    # 兼容标准 XYZ（首行后第 2 行为注释，原子自第 3 行起）与 Tinker XYZ（原子自第 2 行起）
                    p1 = lines[1].split() if len(lines) > 1 else []
                    start_row = 1 if (len(p1) >= 5 and p1[0] == "1") else 2
                    return len([ln for ln in lines[start_row:start_row + n] if ln.split()]) == n
                except (OSError, ValueError, IndexError):
                    return False
            try:
                from parsing.structure_formats import parse_structure_file
                res = parse_structure_file(path)
                return bool(res.get("frames") and res["frames"][0].get("atoms"))
            except (OSError, ValueError, KeyError, IndexError):
                return False
        try:
            return os.path.getsize(path) > 0
        except OSError:
            return False

    @staticmethod
    def _resolve_opt_step_frame(doc_or_frames, opt_step: int) -> int | None:
        """将监控面板 1-based 优化步编号映射到主窗口帧索引；若该步尚未载入主窗口则返回 None。"""
        frames = (
            doc_or_frames.get("frames")
            if isinstance(doc_or_frames, dict)
            else doc_or_frames
        ) or []
        if not frames:
            return None
        target = int(opt_step)
        has_cycle_tags = False
        matched_idx: int | None = None
        for i, fr in enumerate(frames):
            cyc = fr.get("opt_cycle", fr.get("opt_final_step"))
            if cyc is not None:
                try:
                    cyc_i = int(cyc)
                except (TypeError, ValueError):
                    continue
                has_cycle_tags = True
                if cyc_i == target:
                    matched_idx = i
        if matched_idx is not None:
            return matched_idx
        if not has_cycle_tags:
            if 1 <= target <= len(frames):
                return target - 1
        return None

    def _sync_from_job_monitor(self, path: str, target_opt_step: int | None = None) -> bool:
        """供作业监控「实时同步」及完成自动打开调用：静默热重载文档且不抢夺监控窗口键盘焦点。"""
        return self.reload_document(
            path,
            steal_focus=False,
            target_opt_step=target_opt_step,
        )

    def _select_step_from_job_monitor(
        self,
        path: str,
        opt_step: int,
        live_sync: bool = False,
    ) -> bool:
        """监控窗口选步联动：已存在对应帧则立即切换；未开实时同步且该帧尚未载入主窗口时自动同步一次并定位。"""
        if not path:
            return False
        ident = self._same_file_key(path)
        pending_map = getattr(self, "_pending_monitor_steps", None)
        if pending_map is None:
            pending_map = {}
            self._pending_monitor_steps = pending_map

        idx = next(
            (i for i, d in enumerate(self._docs) if d.get("path") and self._same_file_key(d["path"]) == ident),
            None,
        )
        if idx is None:
            if not os.path.isfile(path):
                return False
            pending_map[ident] = int(opt_step)
            self.open_file(os.path.abspath(path))
            return True

        doc = self._docs[idx]
        if self._doc_is_busy(doc):
            doc["_pending_monitor_step"] = int(opt_step)
            pending_map[ident] = int(opt_step)
            return True

        if idx != self._active:
            self._tabbar.setCurrentIndex(idx)
            if self._active != idx:
                self._on_tab_changed(idx)

        f_idx = self._resolve_opt_step_frame(doc, int(opt_step))
        if f_idx is not None:
            self._goto_frame(f_idx)
            return True

        # 当前主窗口尚未包含该帧（例如未开启实时同步时新产生的优化步）：自动触发一次单次同步并在载入后跳转该步
        pending_map[ident] = int(opt_step)
        return self.reload_document(
            path,
            steal_focus=False,
            target_opt_step=int(opt_step),
        )

    def _prepare_replacement(self,doc,path,kind,steal_focus,target_opt_step):
        """Parse into an isolated snapshot. Only a still-current, valid result may replace the tab."""
        from shiboken6 import isValid
        if doc.get("_reload_token"):
            doc["_next_reload"]=(path,steal_focus,target_opt_step)
            return True
        token=doc["_reload_token"]=CancellationToken()
        mirror=doc.get("_ssh_mirror")
        quality=settings.get("mesh_quality","high")
        appearance=dict(settings.get("appearance",{}))
        original=self._file_signature(path)
        old=doc.get("meta") or {}
        # Only share immutable geometry descriptors with the parser worker.
        from app.style_tracking import atom_keys
        old_atoms=old.get("geometry") or []
        identity=atom_keys(old_atoms) if old_atoms else None
        source_origin=old.get("origin") or {}
        prior=np.array([[a[k] for k in "xyz"] for a in old_atoms]) if old_atoms else None
        def load():
            import parsing
            from modules.structure_viewer.viewer import precompute_structure_buffers
            if kind==sniff.KIND_STRUCTURE_XYZ:
                from modules.structure_viewer.io import load_frames
                struct,frames=load_frames(path,strict=True)
                if not struct.atoms:
                    raise ValueError
                symbols=[a.symbol for a in struct.atoms]
                coords=np.asarray([[a.x,a.y,a.z] for a in struct.atoms],dtype=float)
                if not np.isfinite(coords).all():
                    raise ValueError
                return struct,precompute_structure_buffers(symbols,coords,quality,appearance),frames
            data=parsing.parse_file(path,write_json=mirror is None,use_cache=mirror is None,async_write=True)
            if not data.get("geometry") or (kind==sniff.KIND_ORCA_HESS and not data.get("frequencies")):
                raise ValueError
            atoms=data["geometry"]
            symbols=[a["symbol"] for a in atoms]
            coords=np.asarray([[a["x"],a["y"],a["z"]] for a in atoms],dtype=float)
            if not np.isfinite(coords).all():
                raise ValueError
            if kind == sniff.KIND_GAUSSIAN_OUT:
                from core.fchk import companion
                data["_associated_wave"] = companion(path, data)
            origin=data.get("origin") or {}
            if (prior is not None and kind==sniff.KIND_ORCA_OUT and
                    identity==atom_keys(atoms) and np.array_equal(coords,prior)
                    and all(source_origin.get(k)==origin.get(k) for k in ("job","run"))
                    and all(data.get(k)==old.get(k) for k in ("source_ids","xyz_labels","isotope_masses","nuclear_charges"))):
                data["_mesh_reuse"]=True
            else:
                data["_precomputed_mesh"]=precompute_structure_buffers(symbols,coords,quality,appearance)
            return data

        def done(result,error):
            if not isValid(self) or doc.get("_reload_token") is not token or token.cancelled():
                return
            doc.pop("_reload_token",None)
            pending=doc.pop("_next_reload",None)
            active=self._doc_by_path(None) is doc
            if pending and (self._file_signature(path)!=original or pending[2]!=target_opt_step):
                self.reload_document(pending[0],steal_focus=pending[1],target_opt_step=pending[2])
                return
            if error or not result or self._file_signature(path)!=original:
                if active:
                    self.lbl_status.setText(tr("文件仍在写入或结构不完整，已保留当前视图。"))
                return
            if (not active and not steal_focus) or (not active and self._editing):

                # Never activate or discard the state of an inactive tab on a timer.
                doc["_queued_snapshot"]=(original,result,kind,target_opt_step)
                return
            # Make the user decision about dirty edits against the latest state.
            self.reload_document(path,steal_focus=steal_focus,target_opt_step=target_opt_step,
                                 _prepared=(original,result,kind))
        run_in_background(load,on_done=done,token=token)
        return True

    def reload_document(
        self,
        path: str,
        *,
        steal_focus: bool = True,
        target_opt_step: int | None = None,
        _prepared=None,
    ) -> bool:
        """从磁盘重新载入同名文档（作业监控「同步」与外部修改提示共用）。

        未打开时直接打开；已打开时在原标签位置释放旧缓存并重新解析最新内容，保留当前三维视角。
        返回是否已发起载入。
        """
        if not path or not os.path.isfile(path):
            self.lbl_status.setText(tr("文件不存在，无法同步：{path}",path=path))
            return False
        key = os.path.abspath(path)
        ident = self._same_file_key(key)
        if target_opt_step is not None:
            pending_map = getattr(self, "_pending_monitor_steps", None)
            if pending_map is None:
                pending_map = {}
                self._pending_monitor_steps = pending_map
            pending_map[ident] = int(target_opt_step)
        idx = next((i for i, d in enumerate(self._docs)
                    if d.get("path") and self._same_file_key(d["path"]) == ident), None)
        if idx is None:
            self.open_file(key)
            if steal_focus:
                self.raise_()
                self.activateWindow()
            return True
        doc = self._docs[idx]
        key = doc["path"]
        if self._doc_is_busy(doc):
            self.lbl_status.setText(tr("{name} 正在载入，请稍后再同步",name=doc["title"]))
            return False
        is_active = idx == self._active
        kind=doc.get("kind")
        if _prepared is None and kind in (sniff.KIND_ORCA_OUT,sniff.KIND_GAUSSIAN_OUT,sniff.KIND_ORCA_HESS,sniff.KIND_STRUCTURE_XYZ):
            if (doc.get("dirty") or doc.get("edited") or is_active and self._editing) and not steal_focus:
                self.lbl_status.setText(tr("已保留未保存的编辑，请手动同步。"))
                return False
            return self._prepare_replacement(doc,key,kind,steal_focus,target_opt_step)
        if _prepared is not None and self._file_signature(key)!=_prepared[0]:
            return False
        editor_dirty = bool(
            is_active and getattr(self, "_editing", False)
            and self._editor_vc is not None and getattr(self._editor_vc, "_edited", False)
        )
        if editor_dirty or doc.get("edited") or doc.get("dirty"):
            if not steal_focus:
                return False
            ans = QMessageBox.question(
                self, tr("重新载入文档"),
                tr("重新载入「{name}」将丢弃未保存的编辑。是否继续？",name=doc["title"]),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
            )
            if ans != QMessageBox.Yes:
                return False
        if is_active and getattr(self, "_editing", False):
            self._exit_edit_mode()

        cam_snap = None
        canvas = doc.get("canvas")
        if canvas is not None and len(getattr(canvas, "symbols", ())):
            from display.viewport3d import snapshot_camera
            cam_snap = snapshot_camera(canvas.view.camera)
        prev_result_tab = None
        if is_active and getattr(self, "_v2_priority_panel", None) is not None:
            prev_result_tab = self._v2_priority_panel.current_tab_id() or None
        if not prev_result_tab:
            prev_result_tab = doc.get("active_result_tab") or None
        keep = {
            "path": key,
            "kind": doc.get("kind"),
            "title": doc.get("title") or os.path.basename(key),
        }
        if doc.get("_ssh_mirror"):
            keep["_ssh_mirror"] = doc["_ssh_mirror"]
            keep["_ssh_context"] = doc.get("_ssh_context")
        if prev_result_tab:
            keep["active_result_tab"] = prev_result_tab
            keep["_user_picked_right_tab"] = True
            keep["_reload_preferred_tab"] = prev_result_tab
        if doc.get("_results_manually_closed"):
            keep["_results_manually_closed"] = True
        if doc.get("_results_collapsed"):
            keep["_results_collapsed"] = doc["_results_collapsed"]
        if target_opt_step is not None:
            keep["_pending_monitor_step"] = int(target_opt_step)
        elif doc.get("_pending_monitor_step") is not None:
            keep["_pending_monitor_step"] = int(doc["_pending_monitor_step"])
        if _prepared is not None:
            sig,result,kind=_prepared
            keep["kind"]=kind
            keep["_file_sig"]=sig
            keep["load_result"]=(self._structure_ready if kind==sniff.KIND_STRUCTURE_XYZ else self._out_ready,result,None)
            frame=self._frame_idx if is_active else doc.get("frame_idx",0)
            if frame is not None and frame>=0 and target_opt_step is None:
                keep["_reload_frame"]=frame
        elif key.lower().endswith(".gbw"):
            # GBW 标签重新走新鲜度检查：同名 .molden 旧于 .gbw 时重新调用 orca_2mkl 转换
            keep["kind"] = sniff.KIND_GBW
        elif doc.get("molden_path"):
            keep["molden_path"] = doc["molden_path"]
        else:
            sniffed = sniff.sniff(key)
            if sniffed != sniff.KIND_UNKNOWN:
                keep["kind"] = sniffed
        check_path = keep.get("molden_path") or key
        if _prepared is None and keep["kind"] != sniff.KIND_GBW and not self._reload_precheck(check_path, keep["kind"]):
            self.lbl_status.setText(tr("「{name}」结构尚未写完，已保留当前视图。",name=doc["title"]))
            return False

        if is_active:
            self._close_structure_panels()
            self._stop_vibration()
            if getattr(self, "frame_dot_strip", None) is not None:
                self.frame_dot_strip.pause()
        if is_active and getattr(self,"_appearance_dlg",None) is not None:
            self._appearance_dlg.close()
        from .style_tracking import capture_reload
        keep["_reload_display"]=capture_reload(canvas,doc)
        if (_prepared is not None and is_active and isinstance(result,dict)
                and result.pop("_mesh_reuse",False) and canvas is not None
                and all(doc.get(k) is not None for k in ("canvas","holder","colorbar"))
                and not (doc.get("dirty") or doc.get("edited") or doc.get("orbital_panel")
                         or canvas.bond_overrides or getattr(canvas,"_surface_kind",None) not in (None,"","off","none")
                         or getattr(canvas,"_attr_colors",None) is not None or getattr(canvas,"_vib_active",False))
                and tuple(canvas.symbols)==tuple(a["symbol"] for a in result["geometry"])
                and np.array_equal(canvas.coords,[[a[k] for k in "xyz"] for a in result["geometry"]])):
            for field in ("canvas","holder","colorbar"):
                keep[field]=doc.pop(field)
            keep["_preview_rendered"]=True
            keep["_preview_geom_sig"]=(tuple(canvas.symbols),canvas.coords.copy())
            canvas.set_custom_atom_labels(None)
            canvas.set_dipole(None)
        self._dispose_doc_widgets(doc)
        doc.update(keep)
        doc.update({"orbital_win": None, "frame_idx": 0, "vib_offsets": {}})
        if cam_snap:
            doc["_reload_camera"] = cam_snap
        if is_active:
            self.canvas = None
            self._holder = None
            self._opt_win = None
            self._activate_doc(idx)
        else:
            self._tabbar.setCurrentIndex(idx)
            if self._active != idx:
                self._on_tab_changed(idx)
        if steal_focus:
            self.raise_()
            self.activateWindow()
        if _prepared is None:
            self.lbl_status.setText(tr("正在同步载入最新文件：{name}",name=doc["title"]))
        return True

    def _refresh_watch_baseline(self, doc, saved_path) -> None:
        """程序内保存回被监视的同一文件后刷新指纹基线，避免把自身保存误报为外部修改（另存为其他路径不受影响）。"""
        if not doc or not doc.get("path") or not saved_path:
            return
        if self._same_file_key(str(saved_path)) == self._same_file_key(doc["path"]):
            doc["_file_sig"] = self._file_signature(doc["path"])
            doc.pop("_pending_sig", None)

    def _apply_file_watch_setting(self) -> None:
        """按设置启停外部修改自动热重载（默认开启）。"""
        timer = getattr(self, "_file_watch_timer", None)
        if timer is None:
            return
        if bool(settings.get("auto_detect_file_changes", True)):
            for d in self._docs:
                if d.get("loaded") and d.get("path"):
                    d["_file_sig"] = d.get("_file_sig") or self._file_signature(d["path"])
            if not timer.isActive():
                timer.start()
        else:
            timer.stop()

    def _check_external_file_changes(self) -> None:
        """周期检查当前文档的磁盘文件；默认自动静默热重载结构与全部结果展示（可在设置中关闭）。"""
        if getattr(self, "_file_change_prompt_open", False):
            return
        if not bool(settings.get("auto_detect_file_changes", True)):
            self._file_watch_timer.stop()
            return
        if QApplication.activeModalWidget() is not None:
            return
        if QApplication.mouseButtons() != Qt.NoButton:
            return
        if getattr(self, "_picking_atoms_active", False):
            return
        doc = self._doc_by_path(None)
        if not doc or self._doc_is_busy(doc) or not doc.get("path"):
            return
        if not (doc.get("loaded") or (doc.get("kind") == sniff.KIND_CUBE and doc.get("orbital_win") is not None)):
            return
        watch_path = doc["path"]
        sig = self._file_signature(watch_path)
        if sig is None:
            return
        base = doc.get("_file_sig")
        if base is None:
            doc["_file_sig"] = sig
            return
        if sig == base or sig == doc.get("_declined_sig"):
            doc.pop("_pending_sig", None)
            return
        # 防抖：同一指纹连续两次采样一致（写入暂停）后再自动同步，避免 ORCA 写入半行时重载
        if doc.get("_pending_sig") != sig:
            doc["_pending_sig"] = sig
            return
        doc.pop("_pending_sig", None)
        if self.reload_document(watch_path):
            doc["_file_sig"] = sig
            self.lbl_status.setText(
                tr("文件有变化，已刷新「{name}」和结果面板。",name=doc["title"])
            )
        else:
            doc["_declined_sig"] = sig

    def _kill_orca(self) -> None:
        """orca_kill：无黑框终止全部 ORCA 进程（Windows taskkill / Linux SIGTERM）。"""
        from modules.job_runner.runner import kill_orca_processes
        try:
            killed = kill_orca_processes()
        except Exception as exc:  # noqa: BLE001
            self.lbl_status.setText(tr("终止 ORCA 进程失败：{error}",error=exc))
            return
        if sys.platform == "win32":
            self.lbl_status.setText(tr("已向全部 orca.exe 进程发送终止信号"))
        else:
            self.lbl_status.setText(
                tr("已向 {killed} 个运行中的 ORCA 进程发送终止信号", killed=killed)
                if killed else tr("当前没有运行中的 ORCA 进程")
            )

    def _list_orca(self) -> None:
        """orps：无黑框列出运行中的 ORCA 进程（Windows tasklist / Linux /proc）。"""
        from modules.job_runner.runner import list_orca_processes
        try:
            rows = list_orca_processes()
        except Exception as exc:  # noqa: BLE001
            self.lbl_status.setText(tr("查看 ORCA 进程失败：{error}",error=exc))
            return
        if not rows:
            QMessageBox.information(self, tr("ORCA 进程"), tr("当前没有运行中的 ORCA 进程"))
            return
        QMessageBox.information(
            self, tr("ORCA 进程"), "\n".join(f"PID {pid}  {name}" for pid, name in rows)
        )

    def _detect_orca_dir(self) -> str:
        """探测 ORCA 安装目录：设置 → 环境变量 → PATH → 常见路径。"""
        from modules.job_runner.runner import detect_orca_dir
        return detect_orca_dir()

    def _configure_orca_dir(self) -> str:
        """弹出目录选择对话框设置 ORCA 安装目录并持久化。"""
        from PySide6.QtWidgets import QFileDialog
        cur = self._detect_orca_dir() or ""
        d = QFileDialog.getExistingDirectory(self, tr("选择 ORCA 安装目录（包含 orca.exe / orca_2mkl.exe）"), cur)
        if not d:
            return ""
        settings.set("orca_dir", d)
        self.lbl_status.setText(tr("已设置 ORCA 安装目录：{path}",path=d))
        return d

    def _ensure_orca_dir(self, *, require_2mkl: bool = False, reason: str = "") -> str:
        """确保已定位有效 ORCA 目录；若未找到则自动弹窗引导用户选择安装路径。"""
        from PySide6.QtWidgets import QFileDialog
        from modules.job_runner.runner import detect_orca_dir, orca_2mkl_exe, orca_exe

        def _valid(d: str) -> bool:
            if not d or not os.path.isdir(d):
                return False
            return bool(orca_2mkl_exe(d)) if require_2mkl else bool(orca_exe(d))

        found = detect_orca_dir()
        if _valid(found):
            return found

        need = "orca_2mkl.exe" if require_2mkl else "orca.exe"
        msg=tr("未找到 {exe}。现在选择 ORCA 安装目录？",exe=need)
        ans = QMessageBox.question(
            self, tr("查找 ORCA"), msg,
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes,
        )
        if ans != QMessageBox.Yes:
            return ""
        while True:
            d = QFileDialog.getExistingDirectory(
                self, tr("选择包含 {exe} 的目录",exe=need), found or ""
            )
            if not d:
                return ""
            if _valid(d):
                settings.set("orca_dir", d)
                self.lbl_status.setText(tr("ORCA 目录 · {path}",path=d))
                return d
            retry = QMessageBox.warning(
                self, tr("查找 ORCA"),
                tr("目录中没有 {exe}。请重新选择。",exe=need),
                QMessageBox.Retry | QMessageBox.Cancel, QMessageBox.Retry,
            )
            if retry != QMessageBox.Retry:
                return ""

    def _open_orca_plot(self) -> None:
        """orca_plot：图形化配置并非交互驱动生成密度/轨道 Gaussian .cube。"""
        from app.orca_tools import run_orca_plot_dialog
        run_orca_plot_dialog(self)

    def _retry_wave(self):
        from app.wave_tasks import start
        if self._wave_retry:
            req, detail, site = self._wave_retry
            start(self, req, manual=True, error=detail, fixed_site=site)

    def _open_cluster_orbitals(self):
        from app.wave_tasks import remote_dialog
        remote_dialog(self)

    def _open_orca_2mkl(self) -> None:
        """orca_2mkl：将 .gbw/.qro/.uno 转换为 .molden.input/.mkl 并可一键载入预览。"""
        from app.orca_tools import run_orca_2mkl_dialog
        run_orca_2mkl_dialog(self)

    def _open_orca_2aim(self) -> None:
        """orca_2aim：将 .gbw 转换为 .wfn / .wfx 拓扑分析波函数文件。"""
        from app.orca_tools import run_orca_simple_gbw_tool
        run_orca_simple_gbw_tool(self, "orca_2aim")

    def _open_orca_2json(self) -> None:
        """orca_2json：将 ORCA 6 .gbw 转换为标准 .json 波函数与积分数据文件。"""
        from app.orca_tools import run_orca_simple_gbw_tool
        run_orca_simple_gbw_tool(self, "orca_2json")

    def _open_orca_mapspc(self) -> None:
        """orca_mapspc：从 .out / .hess 导出官方展宽谱图文件 (.dat / .stk)。"""
        from app.orca_tools import run_orca_mapspc_dialog
        run_orca_mapspc_dialog(self)

    def _open_orca_dir(self) -> None:
        """在资源管理器里打开 ORCA 安装目录（找不到则让用户选）。"""
        import subprocess
        d = self._detect_orca_dir()
        if not d:
            from PySide6.QtWidgets import QFileDialog
            d = QFileDialog.getExistingDirectory(self, tr("选择 ORCA 安装目录"))
            if not d:
                return
            settings.set("orca_dir", d)
        subprocess.Popen(["explorer", d])
        self.lbl_status.setText(tr("ORCA 目录：{path}",path=d))

    def _extract_last_step_geometry(self, doc: dict | None = None) -> tuple[list[str], np.ndarray]:
        """提取用于生成输入文件的分子坐标：始终优先提取结构优化或轨迹的最后一步（平衡态）坐标。"""
        active_doc = self._doc_by_path(None)
        if doc is None:
            doc = active_doc
        is_active = (doc is active_doc)
        if is_active and self._editing and self._editor_vc is not None:
            vc = self._editor_vc
            return (
                [atom.symbol for atom in vc.struct.atoms],
                np.array([atom.position for atom in vc.struct.atoms], dtype=np.float64),
            )
        if doc is not None and doc.get("edited"):
            ed = doc["edited"]
            syms = list(ed.get("symbols") or [])
            crds = np.asarray(ed.get("coords") or [], dtype=np.float64)
            if syms and crds.size:
                return syms, crds
        frames = (self._frames if is_active else None) or ((doc or {}).get("frames") or [])
        if frames:
            meta=(self._meta if is_active else (doc or {}).get("meta")) or {}
            pick=-1
            if meta.get("is_md") or any(f.get("record") or f.get("label")=="SADDLE POINT" for f in frames):
                pick=getattr(self,"_frame_idx",-1) if is_active else doc.get("frame_idx",-1)
                if not 0<=pick<len(frames):
                    pick=-1
            last_atoms = frames[pick].get("atoms") or []
            if last_atoms:
                return (
                    [a["symbol"] for a in last_atoms],
                    np.array([[a["x"], a["y"], a["z"]] for a in last_atoms], dtype=np.float64),
                )
        meta_geom = (
            ((self._meta or {}).get("geometry") if is_active else None)
            or (((doc or {}).get("meta") or {}).get("geometry"))
        )
        if meta_geom:
            return (
                [a["symbol"] for a in meta_geom],
                np.array([[a["x"], a["y"], a["z"]] for a in meta_geom], dtype=np.float64),
            )
        if is_active and self._vib_base is not None and self.canvas is not None and len(self.canvas.symbols):
            return list(self.canvas.symbols), np.array(self._vib_base, dtype=np.float64, copy=True)
        canvas = (self.canvas if is_active else None) or ((doc or {}).get("canvas"))
        if canvas is not None and len(canvas.symbols):
            return list(canvas.symbols), np.array(canvas.coords, dtype=np.float64, copy=True)
        return [], np.zeros((0, 3), dtype=np.float64)

    def _edit_save_draft(self, doc, struct, text, *, changed=False):
        """Open the regular input editor, including a changed Cartesian geometry."""
        if self._doc_by_path(None) is not doc:
            return
        from modules.structure_editor.io import read_orca_inp
        import re
        draft = text.removeprefix("\ufeff")
        if changed and re.search(r"(?im)^[ \t]*\*[ \t]*xyz\b", draft):
            try:
                edited = read_orca_inp(draft)
            except (IndexError, ValueError, OSError):
                pass
            else:
                if edited.atoms:
                    struct = edited
        self._generate_input([atom.symbol for atom in struct.atoms],
                             [atom.position for atom in struct.atoms],
                             save_draft=draft, draft_edited=changed)

    def _edit_recovered_input(self, doc, text: str) -> None:
        # A detached result panel can belong to a different document.
        idx = next((i for i, item in enumerate(self._docs) if item is doc), None)
        if idx is None or not text.strip():
            return
        if idx != self._active:
            self._tabbar.setCurrentIndex(idx)
        if self._doc_by_path(None) is not doc:
            return
        symbols, coords = self._extract_last_step_geometry(doc)
        # Inline Cartesian input should keep its original geometry, even after an optimization.
        # Never follow an external xyzfile reference just to open this editor.
        import re
        first = re.search(r"(?im)^[ \t]*\*[ \t]*(xyzfile|xyz)\b", text)
        if first and first[1].lower() == "xyz":
            from modules.structure_viewer.io import read_orca_inp
            try:
                original = read_orca_inp(text)
            except (ValueError, IndexError):
                pass
            else:
                if original.atoms:
                    symbols = [atom.symbol for atom in original.atoms]
                    coords = [[atom.x, atom.y, atom.z] for atom in original.atoms]
        if symbols:
            self._generate_input(symbols, coords, restored_input=text)

    def _open_job_submit(self, *, initial_tab: str | None = None,
                         queue_mode: str | None = None,
                         preset_calc: str | None = None) -> None:
        if self._editing and self._editor_vc is not None:
            if not self._editor_vc.struct.n_atoms:
                self.lbl_status.setText(tr("请先创建分子结构"))
                return
            syms, crds = self._extract_last_step_geometry()
            self._generate_input(
                syms, crds, initial_tab=initial_tab,
                queue_mode=queue_mode, preset_calc=preset_calc,
            )
            return
        if self.canvas is None or not len(self.canvas.symbols):
            self.lbl_status.setText(tr("请先打开分子结构"))
            return
        syms, crds = self._extract_last_step_geometry()
        self._generate_input(
            syms, crds, initial_tab=initial_tab,
            queue_mode=queue_mode, preset_calc=preset_calc,
        )

    def _generate_input(self, symbols, coords, *, initial_tab: str | None = None,
                        queue_mode: str | None = None,
                        preset_calc: str | None = None,
                        restored_input: str | None = None, vibration_geometry=False,
                        save_draft: str | None = None, draft_edited=False):
        from pathlib import Path
        from modules.job_submit import build_dialog

        source = Path(self._current_path) if self._current_path else None
        doc = self._doc_by_path(None)
        sym_sess = doc.get("symmetry_session") if doc else None
        atom_groups = (
            dict(self._editor_vc.struct.atom_groups)
            if (self._editing and self._editor_vc is not None)
            else dict((doc or {}).get("atom_groups") or {})
        )
        selected_atoms = (
            list(self._editor_vc._selected)
            if (self._editing and self._editor_vc is not None)
            else (list(self.canvas.selected) if self.canvas is not None else [])
        )
        from core.orca_coordinates import editor_metadata
        electronic = (editor_metadata(self._editor_vc.struct, self._editor_vc._parse_data)
                      if self._editing and self._editor_vc else self._meta)
        structure = {
            "symbols": symbols,
            "coords": np.asarray(coords, dtype=np.float64),
            "charge": electronic.get("charge") or 0,
            "mult": electronic.get("multiplicity") or 1,
            "initial_route": self._meta.get("route") or "",
            "initial_task": self._meta.get("task") or "",
            "orca_version": "" if self._editing else (self._meta.get("orca_version") or ""),
            "initial_symmetry": sym_sess.orca_symmetry_keyword() if sym_sess is not None else "",
            "atom_groups": atom_groups,
            "selected_atoms": selected_atoms,
            "source_path": str(source) if source else "",
            "transient_source": bool((doc or {}).get("_ssh_mirror")),
            "saved_job_state": None if vibration_geometry else (doc or {}).get("job_submit_state"),
            "vibration_geometry": vibration_geometry,
            "external_geometry": electronic.get("external_geometry"),
            "record_specific": bool(getattr(self,"_frames",None) and 0<=self._frame_idx<len(self._frames)
                                    and self._frames[self._frame_idx].get("record")),
            "geometry_edited": bool(self._editing or (doc or {}).get("edited")),
            "restored_input": restored_input,
            "save_draft": save_draft, "draft_edited": draft_edited,
            "source_input": (self._meta.get("input_echo") or
                             ("! " + self._meta["route"] if self._meta.get("route") else ""))
                            if source and source.suffix.lower() in (".out", ".log") else "",
        }
        from core.orca_coordinates import attributes, fields, inline

        if self._meta.get("program") == "Gaussian":
            structure.update(initial_route="",initial_task="",orca_version="",source_input="",
                             initial_symmetry="",external_geometry=None)
        raw = save_draft or restored_input or structure["source_input"]
        try:
            known = electronic
            if raw and (restored_input or save_draft or not structure["geometry_edited"]):
                centers = inline(raw)
                if centers:
                    known = attributes(centers)
            labels, tails = fields(known, symbols)
        except ValueError as exc:
            if restored_input or save_draft:
                # Retain the raw text for deliberate edits, never substitute a different geometry.
                structure["geometry_warning"] = str(exc)
            else:
                self.lbl_status.setText(str(exc))
                return
        else:
            if labels != list(symbols) or any(tails):
                structure.update(xyz_labels=labels, xyz_annotations=tails)
        if source:
            structure["suggested_input"] = (
                str(source) if source.suffix.lower() == ".inp"
                else str(source.with_name(f"{source.stem}_job.inp"))
            )
        def launch_input(path, *, overwrite=None):
            progress=getattr(dlg,"_launch_progress",None)
            if progress:
                progress.defer_monitor=True
            return self._run_generated_job(path,overwrite=overwrite,progress=progress)
        dlg = build_dialog(
            self, structure,
            run_requested=launch_input,
            cluster_monitor=self._open_remote_output,
            pick_atoms=self._pick_atoms_from_viewport,
            initial_tab=initial_tab,
        )
        dlg._source_doc = doc

        def input_saved(path):
            from app.save_preview import bind_target
            if doc is not None and any(item is doc for item in self._docs):
                baseline = None
                if self._doc_by_path(None) is doc:
                    from modules.structure_editor.io import geometry_snapshot
                    if self._editing and self._editor_vc is not None:
                        baseline = geometry_snapshot(self._editor_vc.struct,self._editor_vc._parse_data)
                    elif self.canvas is not None:
                        baseline = (tuple((el,*map(float,coord)) for el,coord in
                                          zip(self.canvas.symbols,self.canvas.coords)),
                                    self._meta.get("charge"),self._meta.get("multiplicity"))
                bind_target(self,doc,path,generated=True,snapshot=baseline,written_stamp=getattr(dlg,"_written_stamp",None))
        if hasattr(dlg,"inputSaved"):
            dlg.inputSaved.connect(input_saved)
        if preset_calc and hasattr(dlg, "apply_calc_preset"):
            dlg.apply_calc_preset(preset_calc)
        if queue_mode and hasattr(dlg, "_seg_queue_mode"):
            dlg._seg_queue_mode.set_current(queue_mode, emit=True)
        from PySide6.QtWidgets import QDialog
        from modules.job_submit.dialog import _run_pickable_dialog
        code = _run_pickable_dialog(dlg)
        if doc is not None:
            if getattr(dlg, "_memory_cleared_by_reset", False):
                doc.pop("job_submit_state", None)
            elif code == QDialog.DialogCode.Accepted or getattr(dlg, "_user_modified_any", False):
                doc["job_submit_state"] = dlg.export_memory_state()
        if code==QDialog.DialogCode.Accepted and hasattr(dlg,"saved_path"):
            if getattr(dlg,"_run_started",False):
                if not getattr(dlg,"_monitor_failed",False):
                    self.lbl_status.setText(tr("计算已启动 · {name}",name=os.path.basename(dlg.saved_path)))
                    self._handoff_submitted(dlg)
            else:
                self.lbl_status.setText(tr("已生成输入文件：{p}").format(p=dlg.saved_path))

    def _pick_atoms_from_viewport(
        self,
        *,
        mode: str = "ordered",
        count: int | None = None,
        initial: list[int] | None = None,
        title: str = "请在三维视图中点选原子",
        parent_dialogs: list | None = None,
    ) -> list[int] | None:
        """临时隐藏作业提交对话框，在主三维视口中直接点选/框选原子后恢复对话框。"""
        if getattr(self, "_picking_atoms_active", False):
            return None
        if self._editing and self._editor_vc is not None:
            target = self._editor_vc
            host = target.canvas.native
            symbols = list(target._symbols)
            coords = np.asarray(target._coords, dtype=np.float64)
        elif self.canvas is not None and len(self.canvas.symbols):
            target = self.canvas
            host = self.canvas.native
            symbols = list(self.canvas.symbols)
            coords = np.asarray(self.canvas.coords, dtype=np.float64)
        else:
            return None

        from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt
        from PySide6.QtWidgets import QApplication, QWidget
        from display.pick_banner import PickAtomsBanner
        from modules.job_submit.builder import measure_internal_coord

        self._picking_atoms_active = True
        hidden_dialogs = [
            d for d in (parent_dialogs or ())
            if d is not None and d.isVisible()
        ]
        state = {"picked": list(initial or ()), "result": None}
        loop = QEventLoop(self)
        banner = PickAtomsBanner(host)

        def _format_detail(picked: list[int]) -> tuple[str, bool]:
            if mode == "ordered":
                need = int(count or 2)
                chain = " → ".join(
                    f"{i + 1}({symbols[i]})" for i in picked if 0 <= i < len(symbols)
                )
                extra = ""
                if len(picked) == need and need in (2, 3, 4):
                    kind = {2: "B", 3: "A", 4: "D"}[need]
                    val = measure_internal_coord(coords, kind, picked)
                    if val is not None:
                        if kind == "B":
                            extra = f" ｜ 当前键长：{val:.3f} Å"
                        elif kind == "A":
                            extra = f" ｜ 当前键角：{val:.2f}°"
                        else:
                            extra = f" ｜ 当前二面角：{val:.2f}°"
                if chain:
                    detail = f"已选 {len(picked)}/{need}：{chain}{extra}"
                else:
                    detail = f"已选 0/{need}：左键点选原子（拖动旋转、滚轮缩放、Shift 拖动平移）"
                return detail, (len(picked) == need)
            if picked:
                preview = ", ".join(
                    f"{i + 1}({symbols[i]})" for i in picked[:8] if 0 <= i < len(symbols)
                )
                if len(picked) > 8:
                    preview += f" … 等共 {len(picked)} 个"
                detail = f"已选 {len(picked)} 个原子：{preview}（左键切换 / 右键或 Ctrl 拖动框选）"
            else:
                detail = "已选 0 个原子：左键点选或右键 / Ctrl 拖动框选（左键拖动旋转）"
            return detail, True

        def _sync_banner():
            detail, can_ok = _format_detail(state["picked"])
            banner.set_state(
                title=title,
                detail=detail,
                can_confirm=can_ok,
                can_undo=bool(state["picked"]),
            )
            self.lbl_status.setText(f"{title} — {detail}")

        def _on_pick_changed(new_picked: list[int]):
            state["picked"] = list(new_picked)
            _sync_banner()

        def _confirm():
            _, can_ok = _format_detail(state["picked"])
            if not can_ok:
                return
            state["result"] = list(state["picked"])
            if loop.isRunning():
                loop.quit()

        def _cancel():
            state["result"] = None
            if loop.isRunning():
                loop.quit()

        def _undo():
            if state["picked"]:
                state["picked"] = state["picked"][:-1]
                target.update_external_pick(state["picked"])
                _sync_banner()

        def _clear():
            if state["picked"]:
                state["picked"] = []
                target.update_external_pick([])
                _sync_banner()

        banner.confirmed.connect(_confirm)
        banner.cancelled.connect(_cancel)
        banner.undo_requested.connect(_undo)
        banner.clear_requested.connect(_clear)

        # 点选期间锁定主窗口其余控件，防止切换标签/新建文件/切帧导致几何快照失效
        locked_widgets: list = []
        for attr in ("_topbar", "_tabbar", "_sidebar", "_v2_left_rail",
                     "_v2_priority_dock", "_v2_priority_panel",
                     "_frame_strip", "lbl_symmetry"):
            w = getattr(self, attr, None)
            if w is not None and hasattr(w, "isEnabled") and w.isEnabled():
                locked_widgets.append(w)
        hidden_overlays: list = []
        if self._editing and self._editor_vc is not None:
            for attr in ("_builder_dock", "_measure_panel"):
                ov = getattr(self._editor_vc, attr, None)
                if ov is not None and ov.isVisible():
                    hidden_overlays.append(ov)

        allowed_mod_keys = {
            Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta,
        }

        class _PickKeyFilter(QObject):
            def eventFilter(_f, watched, event):
                et = event.type()
                if watched is host and et == QEvent.Type.Resize:
                    banner.reposition()
                    return False
                if watched is self and et == QEvent.Type.Close:
                    _cancel()
                    return False
                if et in (QEvent.Type.Shortcut, QEvent.Type.ShortcutOverride):
                    # 点选期间屏蔽所有主窗口快捷键（如 Ctrl+N / Ctrl+O / Ctrl+W）
                    event.accept()
                    return True
                if et == QEvent.Type.KeyPress:
                    key = event.key()
                    if key == Qt.Key.Key_Escape:
                        _cancel()
                        return True
                    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                        _confirm()
                        return True
                    if key == Qt.Key.Key_Backspace:
                        _undo()
                        return True
                    if key in allowed_mod_keys:
                        return False
                    return True
                if et in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick, QEvent.Type.Wheel):
                    if isinstance(watched, QWidget):
                        if watched is host or watched is banner or banner.isAncestorOf(watched):
                            return False
                        if self.isAncestorOf(watched) or watched is self:
                            return True
                return False

        key_filter = _PickKeyFilter(self)
        app = QApplication.instance()
        try:
            for d in hidden_dialogs:
                d.hide()
            for w in locked_widgets:
                w.setEnabled(False)
            for ov in hidden_overlays:
                ov.hide()
            self.raise_()
            self.activateWindow()
            host.setFocus()

            target.begin_external_pick(mode, count, state["picked"], _on_pick_changed)
            state["picked"] = list(getattr(target, "_ext_pick", {}).get("picked") or [])
            _sync_banner()
            banner.show()
            banner.raise_()

            if app is not None:
                app.installEventFilter(key_filter)
            self.installEventFilter(key_filter)
            host.installEventFilter(key_filter)
            loop.exec()
        finally:
            try:
                if app is not None:
                    app.removeEventFilter(key_filter)
                self.removeEventFilter(key_filter)
                host.removeEventFilter(key_filter)
            except Exception:  # noqa: BLE001
                swallowed("app.main.eventFilter")
            try:
                target.end_external_pick()
            except Exception:  # noqa: BLE001
                swallowed("app.main.eventFilter")
            banner.hide()
            banner.deleteLater()
            for ov in hidden_overlays:
                try:
                    ov.show()
                except Exception:  # noqa: BLE001
                    swallowed("app.main.eventFilter")
            for w in locked_widgets:
                try:
                    w.setEnabled(True)
                except Exception:  # noqa: BLE001
                    swallowed("app.main.eventFilter")
            self._picking_atoms_active = False
            for d in reversed(hidden_dialogs):
                try:
                    d.show()
                    d.raise_()
                    d.activateWindow()
                except Exception:  # noqa: BLE001
                    swallowed("app.main.eventFilter")
        return state["result"]

    def _export_view(self, _checked: bool = False, *, path: str | None = None,
                     ask_path: bool = True, default_transparent: bool | None = None) -> str | None:
        """导出当前三维画布图像（含分子轨道/表面/着色），经由 file_output 统一写出。"""
        import file_output
        if isinstance(_checked, str) and path is None:
            path = _checked
        editing_vc = self._editor_vc if getattr(self, "_editing", False) else None
        active_canvas = editing_vc.canvas if editing_vc is not None else self.canvas
        if active_canvas is None:
            return None
        from pathlib import Path as _P
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from app.dialogs import ask_highres_export_options

        has_orb = bool(editing_vc is None and getattr(active_canvas, "has_orbitals", False))
        suffix_tag = ""
        doc = self._doc_by_path(None)
        if has_orb and doc is not None and doc.get("orbital_panel") is not None:
            suffix_tag = f"_{doc['orbital_panel'].current_orbital_tag()}"

        opts = {}
        export_w, export_h = 2400, 1800
        chosen_fmt = str(settings.get("export_format", "png") or "png").lower()
        transparent_bg = (
            bool(settings.get("export_transparent", False))
            if default_transparent is None
            else bool(default_transparent)
        )
        enhance_detail = bool(settings.get("export_ssaa", True))
        supersample = 2 if enhance_detail else 1

        if path is None:
            export_dir = str(settings.get("export_dir", "") or "").strip()
            if ask_path:
                opts = ask_highres_export_options(
                    self, has_orbitals=has_orb,
                    default_transparent=default_transparent,
                )
                if opts is None:
                    return None
                chosen_fmt = str(opts.get("format") or "png").lower()
                export_w = opts["width"]
                export_h = opts["height"]
                enhance_detail = opts["enhance_detail"]
                supersample = opts["supersample"]
                transparent_bg = opts["transparent"]

            if export_dir and os.path.isdir(export_dir):
                stem = _P(self._current_path).stem if self._current_path else "orca_view"
                default = str(_P(export_dir) / f"{stem}{suffix_tag}.{chosen_fmt}")
            elif self._current_path:
                src = _P(self._current_path)
                default = str(src.with_name(f"{src.stem}{suffix_tag}.{chosen_fmt}"))
            else:
                default = str(_P(os.path.expanduser("~")) / f"orca_view{suffix_tag}.{chosen_fmt}")

            if ask_path:
                title = tr("导出带轨道的高清图像") if has_orb else tr("导出高清分子图像")
                filter_map = {
                    "png": "PNG (*.png);;TIFF (*.tiff);;JPEG (*.jpg);;BMP (*.bmp)",
                    "tiff": "TIFF (*.tiff);;PNG (*.png);;JPEG (*.jpg);;BMP (*.bmp)",
                    "jpg": "JPEG (*.jpg);;PNG (*.png);;TIFF (*.tiff);;BMP (*.bmp)",
                    "bmp": "BMP (*.bmp);;PNG (*.png);;TIFF (*.tiff);;JPEG (*.jpg)",
                }
                from display.save_guard import pick_output
                chosen, guard = pick_output(
                    self, title, default, filter_map.get(chosen_fmt, filter_map["png"]),
                    suffixes=("." + chosen_fmt, ".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp"))
                if not chosen:
                    return None
                target_path = chosen
                overwrite = True
                auto_inc = False
            else:
                target_path = default
                guard = None
                overwrite = False
                auto_inc = True
        else:
            from core.file_guard import Target
            target_path = str(path)
            guard = Target.capture(target_path)
            overwrite = True
            auto_inc = False

        fmt = file_output.normalize_format("", target_path) or chosen_fmt or "png"
        transparent_bg = bool(transparent_bg) and fmt in ("png", "tiff")

        # 固定出版尺寸的高清离屏超采样渲染（突出原子细节与高光，不受屏幕分辨率制约）
        if opts.get("renderer")=="cpu":
            from app.publication import start
            start(self,active_canvas,doc,target_path,opts,fmt,transparent_bg, target=guard, increment=auto_inc)
            return None
        payload = None
        try:
            if hasattr(active_canvas, "render_high_res"):
                arr = active_canvas.render_high_res(
                    export_w, export_h,
                    transparent=transparent_bg,
                    supersample=supersample,
                    enhance_detail=enhance_detail,
                    **({"white":True} if opts.get("white") and editing_vc is None else {}),
                )
            elif editing_vc is not None and hasattr(editing_vc, "render_high_res"):
                arr = editing_vc.render_high_res(
                    export_w, export_h,
                    transparent=transparent_bg,
                    supersample=supersample,
                )
            else:
                from vendor.orcaview.style_layers import clean_export
                with clean_export(editing_vc or active_canvas):
                    arr = active_canvas.render(
                        size=(export_w, export_h),
                        bgcolor=(0.0, 0.0, 0.0, 0.0) if transparent_bg else None,
                    )
            if arr is None or not getattr(arr,"size",0):
                raise ValueError(tr("导出失败"))
            payload=np.ascontiguousarray(arr,dtype=np.uint8)
            surface=getattr(active_canvas,"_surface_result",None)
            if surface and getattr(active_canvas,"_surface_kind",None)=="esp" and "scale" in surface:
                from vendor.orcaview.publication import legend_image
                payload=legend_image(payload,(surface["scale"],active_canvas._esp_unit,surface["legend_lut"]),
                                     opts.get("legend","right"),opts.get("legend_size",1.))
            from display import style_legend
            key=style_legend.capture(editing_vc or active_canvas)
            payload=style_legend.composite(payload,key,left=bool(surface) and opts.get("legend","right")=="right")
        except Exception as exc:
            self.lbl_status.setText(tr("图像导出失败：{message}",message=exc))
            if ask_path:
                QMessageBox.warning(self,tr("导出失败"),str(exc))
            return None

        def save():
            return file_output.export_image(target_path,payload,fmt=fmt,overwrite=overwrite,
                                            auto_increment=auto_inc,dpi=300,target=guard)
        def saved(res,error):
            from shiboken6 import isValid
            if not isValid(self) or self._doc_by_path(None) is not doc:
                return
            if res and res.ok:
                self.lbl_status.setText(tr("高清图像已保存到 {path}",path=res.path))
            else:
                reason=str(error or res.message)
                self.lbl_status.setText(tr("图像导出失败：{message}",message=reason))
                if ask_path and path is None:
                    QMessageBox.warning(self,tr("导出失败"),reason)
        if payload.nbytes >= 2*1024*1024 and path is None:
            self.lbl_status.setText(tr("正在保存高清图像…"))
            run_in_background(save,on_done=saved)
            return None
        res=save()
        saved(res,None)
        return res.path if res.ok else None

    def _export_svg(self) -> None:
        self._export_structure_vector("svg")

    def _export_pdf(self) -> None:
        self._export_structure_vector("pdf")

    def _export_structure_vector(self,fmt):
        import file_output
        from display.save_guard import pick_output
        canvas=self.canvas
        if canvas is None or not len(canvas.symbols):
            return
        if (canvas.has_orbitals or canvas._surface_kind or canvas._dipole_arrow is not None
                or canvas.appearance.get("publication") or canvas._attr_colors is not None):
            self.lbl_status.setText(tr("当前图层或光照需要使用位图导出。"))
            return
        tag=fmt.upper()
        default=(os.path.splitext(self._current_path)[0] if self._current_path else "orca_view")+"."+fmt
        path,guard=pick_output(self,tr("导出 {fmt} 矢量图",fmt=tag),default,f"{tag} (*.{fmt})")
        if not path or canvas is not self.canvas:
            return
        bonds,orders=canvas._display_raw or canvas._current_bonds()
        scene=dict(symbols=list(canvas.symbols),coords=canvas.coords,camera=canvas.view.camera,
                   bonds=bonds,bond_orders=orders,appearance=canvas.vector_appearance())
        result=file_output.export_vector(path,scene,fmt=fmt,overwrite=True,target=guard)
        self.lbl_status.setText(tr("已导出：{path}",path=result.path) if result.ok else
                                tr("图像导出失败：{message}",message=result.message))

    @staticmethod
    def _style_btn(btn: QPushButton, primary=False):
        btn.setCursor(Qt.PointingHandCursor)
        if primary:
            btn.setStyleSheet(f"""
                QPushButton {{ background: {ACCENT}; color: #FFFFFF; border: 1px solid {ACCENT};
                    border-radius: 4px; padding: 6px 16px; font-size: 12px; font-weight: 600; }}
                QPushButton:hover {{ background: {theme.ACCENT_HOVER}; border-color: {theme.ACCENT_HOVER}; }}
                QPushButton:pressed {{ background: {theme.ACCENT_PRESSED}; }}
            """)
        else:
            btn.setStyleSheet(f"""
                QPushButton {{ background: {theme.SURFACE}; color: {TXT};
                    border: 1px solid {theme.BORDER_STRONG};
                    border-radius: 4px; padding: 5px 12px; font-size: 12px; }}
                QPushButton:hover {{ background: #F3F6FC; border-color: #B9C6DB; }}
                QPushButton:pressed {{ background: {theme.ACCENT_SOFT}; border-color: {ACCENT}; }}
            """)

    # ---------------------------------------------------------------- 拖放

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e: QDropEvent):
        paths = [url.toLocalFile() for url in e.mimeData().urls() if url.isLocalFile()]
        if paths:
            e.acceptProposedAction()
            QTimer.singleShot(0, lambda ps=paths: self.open_files(ps))


    # ---------------------------------------------------------------- 载入进度

    def _show_loading(self, stage: str = "正在载入文件…", pct: int = 8, doc: dict | None = None):
        # 统一复用 v2.0 确定进度遮罩（非阻塞刷新，立即交还 Qt 事件循环，避免拖放/OpenGL 同步重绘卡顿）
        self._on_v2_progress(pct, stage, owner_doc=doc)
        if getattr(self, "_v2_overlay", None) is not None and not self._v2_overlay.isHidden():
            self._v2_overlay.update()

    def _hide_loading(self):
        self._hide_v2_progress()

    # ---------------------------------------------------------------- 光谱面板

    def _open_appearance_dialog(self):
        """右键「显示设置…」：背景/配色/原子大小/键粗细/键颜色 + 氢键显示，查看/编辑双模式即时生效。"""
        canvas = self.canvas
        if canvas is None:
            self._open_settings("display")
            return
        if getattr(self, "_appearance_dlg", None) is not None:
            self._appearance_dlg.close()
        from app.dialogs import open_appearance_dialog
        dlg = open_appearance_dialog(
            self, canvas,
            style_btn_fn=self._style_btn,
            reopen_fn=self._open_appearance_dialog,
            on_changed=self._on_appearance_dialog_changed,
            nonbonded_supported=not bool(getattr(self, "_editing", False)),
        )
        self._appearance_dlg = dlg
        if dlg is not None:
            dlg.finished.connect(
                lambda _: setattr(self, "_appearance_dlg", None)
                if self._appearance_dlg is dlg else None
            )

    def _save_current_structure(self, _checked=False, *, force_dialog: bool = False):
        from app.save_preview import save_current
        return save_current(self, force_dialog=force_dialog)

    def _set_header(self, formula: str, charge=None, multiplicity=None, extra: str = "",
                    n_atoms: int | None = None, n_faces: int | None = None) -> None:
        """底部信息条（原顶栏粗体信息已移除，全放底栏）：分子式/电荷/多重度/route/E/收敛 + 原子/面。"""
        fields = (formula, charge, multiplicity, extra, n_atoms, n_faces)
        doc = self._doc_by_path(None)
        if doc is not None:
            doc["_header_fields"] = fields
        self.lbl_stats.setText(self._header_text(*fields))

    @staticmethod
    def _header_text(formula, charge, multiplicity, extra, n_atoms, n_faces):
        from core.elements import display_formula
        parts = [display_formula(formula)] if formula else []
        if charge is not None:
            parts.append(tr("电荷 {q}", q=charge))
        if multiplicity is not None:
            parts.append(tr("多重度 {m}", m=multiplicity))
        if extra:
            parts.append(" · ".join(tr(item) for item in extra.split(" · ")))
        if n_atoms is not None:
            parts.append(tr("{n} 原子", n=n_atoms))
        if n_faces is not None:
            parts.append(tr("{n} 面", n=f"{n_faces:,}"))
        return "  ·  ".join(parts)

    def _set_canvas_selection_mode(self, mode):
        if self._editing:
            self._editor_vc._set_tool_mode(mode)
        elif self.canvas is not None:
            self.canvas.set_selection_tool(mode)

    def _refresh_selection_tools(self):
        mode = ""
        count = 0
        if self._editing and self._editor_vc is not None:
            vc = self._editor_vc
            cur = None if vc._place_mode or vc._atom_tool or vc.measure_mode or vc.gimbal_active() else vc._tool_mode
            if cur is not None and self.canvas is not None:
                self.canvas._tool_mode = cur
            mode = cur or ""
            count = len(vc._selected)
            pal = getattr(vc, "_builder_dock", None)
            if pal is not None and hasattr(pal, "sync_selection_mode"):
                pal.sync_selection_mode(mode, count)
        elif self.canvas is not None:
            mode = self.canvas._tool_mode
            count = len(self.canvas.selected)
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        gd = doc.get("group_dock") if doc else None
        if gd is not None and gd.widget() is not None and hasattr(gd.widget(), "sync_selection_mode"):
            gd.widget().sync_selection_mode(mode, count)
        if hasattr(self, "_refresh_symmetry_status_bar"):
            self._refresh_symmetry_status_bar()

    def _on_selection_changed(self):
        self._refresh_selection_tools()
        if self.canvas is not None and self.panel is not None:
            self.panel.show_selection(self.canvas.selection_info())

    def _new_document(self):
        """Ctrl+N / 顶栏「+」：像 Chrome 一样新增一个独立空白标签页（不覆盖已有页面）。"""
        if getattr(self, "_editing", False):
            self._exit_edit_mode()
        self._blank_seq += 1
        title = tr("未命名 {n}", n=self._blank_seq)
        doc = {"path": "", "kind": "blank", "title": title, "_blank_no": self._blank_seq,
               "orbital_win": None, "frame_idx": 0, "vib_offsets": {}}
        self._docs.append(doc)
        idx = self._add_chrome_tab(title, tr("新建空白文档"))
        self._tab_strip.show()
        self._tabbar.setCurrentIndex(idx)
        if self._tabbar.currentIndex() == idx and getattr(self, "_active", -1) != idx:
            self._on_tab_changed(idx)

    def _cut_to_clipboard(self):
        """Leave text, tables and dialogs in charge of their own selection."""
        from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QComboBox,
                                       QLineEdit, QPlainTextEdit, QTextEdit)
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QPlainTextEdit, QTextEdit)):
            if not focus.isReadOnly():
                focus.cut()
            return
        if isinstance(focus, (QAbstractItemView, QAbstractSpinBox, QComboBox)):
            return
        vc = getattr(self, "_editor_vc", None)
        if self._editing and vc is not None and not getattr(self, "_picking_atoms_active", False):
            vc._cut_selection()

    def _paste_from_clipboard(self):
        """全局 Ctrl+V：文本输入控件保留原生文本粘贴；分子编辑画布或主窗粘贴 ChemDraw / 2D / SMILES / 3D 结构。"""
        if QApplication.activeModalWidget() is not None:
            return
        fw = QApplication.focusWidget()
        if fw is not None:
            from PySide6.QtWidgets import (
                QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit,
            )
            if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
                if hasattr(fw, "paste") and not getattr(fw, "isReadOnly", lambda: False)():
                    fw.paste()
                return
            if isinstance(fw, QComboBox) and fw.isEditable():
                le = fw.lineEdit()
                if le is not None:
                    le.paste()
                return
        if getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None:
            self._editor_vc._paste()
            return
        from modules.structure_editor.structure2d import read_clipboard_structure
        detected = read_clipboard_structure(QApplication.clipboard())
        if detected is None:
            self.lbl_status.setText(tr("剪贴板中未检测到可识别的化学结构"))
            return
        kind, payload = detected
        self._open_pasted_structure(kind, payload)

    def _open_pasted_structure(self, kind: str, payload: bytes | str) -> dict:
        """异步转换剪贴板化学结构并在新标签页打开（不覆盖已有计算结果标签页）。"""
        self._blank_seq += 1
        title = tr("粘贴结构 {n}", n=self._blank_seq)
        quality_snap = settings.get("mesh_quality", "high")
        appearance = settings.get("appearance", {})
        app_snap = dict(appearance) if isinstance(appearance, dict) else {}
        token = CancellationToken()
        doc = {
            "path": "",
            "kind": "pasted",
            "_paste_no": self._blank_seq,
            "title": title,
            "_opening": True,
            "_load_token": token,
            "orbital_win": None,
            "frame_idx": 0,
            "vib_offsets": {},
            "loading": True,
            "_progress_pct": 15,
            "_progress_stage": tr("正在解析并生成三维分子构象…"),
        }
        self._docs.append(doc)
        idx = self._add_chrome_tab(title, title)
        self._tab_strip.show()
        self._tabbar.setCurrentIndex(idx)
        if self._tabbar.currentIndex() == idx and getattr(self, "_active", -1) != idx:
            self._on_tab_changed(idx)

        def _convert(k: str, raw: bytes | str):
            from modules.structure_editor.structure2d import structure_from_clipboard_payload
            self._emit_v2_progress(35, tr("正在生成三维分子构象…"), doc=doc)
            structure = structure_from_clipboard_payload(k, raw)
            if not structure.n_atoms:
                raise ValueError(tr("剪贴板结构未包含有效原子"))
            syms = [atom.symbol for atom in structure.atoms]
            crds = np.asarray([atom.position for atom in structure.atoms], dtype=np.float64)
            bonds = structure.bond_overrides()
            charge = int(getattr(structure, "net_charge", 0) or 0)
            self._emit_v2_progress(75, tr("正在构建分子三维网格…"), doc=doc)
            from modules.structure_viewer.viewer import precompute_structure_buffers
            pre = precompute_structure_buffers(
                syms, crds, quality_snap, app_snap, bond_overrides=bonds,
            )
            self._emit_v2_progress(96, tr("准备显示…"), doc=doc)
            return syms, crds, bonds, pre, charge

        def _finish(result, err):
            doc["loading"] = False
            if not any(item is doc for item in self._docs):
                self._sync_v2_progress_visibility()
                return
            if err is not None or result is None:
                detail = tr(str(err)) if err else tr("剪贴板结构未包含有效原子")
                self._file_open_failed(doc, tr("粘贴结构失败：{err}", err=detail))
                return
            if self._doc_by_path(None) is not doc:
                doc["pasted_result"] = (_finish, result, None)
                self._sync_v2_progress_visibility()
                return
            try:
                _show_structure(result)
            except Exception as exc:  # A failed canvas must not strand a pending tab.
                swallowed("app.main._open_pasted_structure")
                self._file_open_failed(doc, tr("粘贴结构失败：{err}", err=tr(str(exc))))

        def _show_structure(result):
            syms, crds, bonds, pre, charge = result
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            quality = settings.get("mesh_quality", "high")
            self._quality = quality
            self._current_path = None
            from core.elements import lookup
            electrons = sum(int(lookup(s)["z"]) for s in syms) - charge
            self._meta = {"charge": charge, "multiplicity": 1 + electrons % 2}
            self._vib_base = None
            self._vib_active = None
            self._update_memory()
            self.canvas.set_surface_context(source_path="", charges=None)
            self.canvas.load_structure(
                syms, crds, quality, bond_overrides=bonds, precomputed=pre,
            )
            self.panel.set_quality(quality)
            self.panel.set_elements(syms)
            self.panel.show_selection("")
            self._stop_vibration()
            self._vib_modes = []
            self._set_frames([])
            self._clear_opt_widget()
            counts = {}
            for s in syms:
                counts[s] = counts.get(s, 0) + 1
            formula = hill_formula(counts)
            self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
            self._set_header(formula, charge, self._meta["multiplicity"], n_atoms=len(syms))
            doc["_paste_status"] = f"{doc['title']} · {tr('已从剪贴板导入')}"
            self.lbl_status.setText(doc["_paste_status"])
            doc.pop("_opening", None)
            doc["loaded"] = True
            self._save_active_state()
            # A quick conversion can finish before the delayed overlay is due.
            # Never let that pending timer cover an already rendered structure.
            if self._v2_overlay.isHidden():
                self._hide_loading()
            self._reveal_after_first_frame(self.canvas, on_ready=_show_overview)

        def _show_overview():
            if self._doc_by_path(None) is doc and not self._editing:
                self._refresh_v2_priority_panel(self._meta, doc=doc)

        try:
            run_in_background(_convert, (kind, payload), on_done=_finish, token=token)
        except Exception as exc:
            _finish(None, exc)
        return doc

    def _edit_from(self, symbols, coords):
        """把指定结构加载到主窗口并进入编辑模式（供轨道/ESP 窗口右键「编辑结构」用）。"""
        if self.canvas is None or not len(symbols):
            return
        self._stop_vibration()
        self.canvas.load_structure(list(symbols), np.asarray(coords, dtype=np.float64),
                                   self._quality)
        self.panel.set_elements(list(symbols))
        self.panel.show_selection("")
        self._enter_edit_mode()

    def _enter_edit_mode(self, _path=None):
        """D-06 单窗口合并：不另开编辑器窗口；编辑能力（builder / 测量 / 属性 /
        加删原子）作为主窗口的可跳出 QDockWidget 直接进主窗口。"""
        if getattr(self, "_editing", False):
            return
        if self.canvas is None:
            self.lbl_status.setText(tr("请先打开分子结构"))
            return
        if getattr(self, "_appearance_dlg", None) is not None:
            self._appearance_dlg.close()
        if self.canvas.has_orbitals:
            self.canvas.clear_orbital_surfaces()
        self._hide_orbital_sub_sidebar(collapse_panel=True)
        self.frame_dot_strip.pause()
        self._stop_vibration()

        from modules.structure_editor.model import Atom, Structure
        from modules.structure_editor.viewer import _open_window
        from vendor.orcaview.molecule import preset_material
        from display.viewport3d import copy_camera_state, measure_px_per_angstrom

        # 进入编辑前记录原查看画布精确视角、像素/Å 缩放比例与外观样式，确保切换零缩放突变、零视角跳动
        src_cam = self.canvas.view.camera
        old_ppa = measure_px_per_angstrom(self.canvas.view)
        src_appearance = dict(getattr(self.canvas, "appearance", {}) or {})
        src_material = preset_material(getattr(self.canvas, "display_preset", "motong"))

        # 把当前查看画布上的结构交给编辑器（不重读文件：多帧/振动瞬间也能编辑）；dock 全部挂在 _workspace 内！
        struct = Structure([Atom(s, float(x), float(y), float(z))
                            for s, (x, y, z) in
                            zip(self.canvas.symbols, self.canvas.coords)])
        from core.orca_coordinates import restore_centers
        restore_centers(struct, self._meta)
        if getattr(self.canvas,"explicit_graph",False):
            for bond in struct.bonds():
                struct.set_bond_order(bond.i,bond.j,0)
        base_style=getattr(self.canvas,"display_state",None)
        if base_style is not None and base_style.symbols==tuple(self.canvas.symbols):
            for atom,uid in zip(struct.atoms,base_style.ids):
                atom._display_uid=uid
        for i, j, order in self.canvas.bond_overrides:
            struct.set_bond_order(i, j, order)
        doc = self._doc_by_path(self._current_path)
        if doc is not None:
            from copy import deepcopy
            struct.atom_groups = deepcopy(doc.get("atom_groups", {}))
            for atom_idx, direction, *order in (doc.get("edited") or {}).get("open_valences", ()):
                if 0 <= atom_idx < struct.n_atoms:
                    struct.add_open_valences(atom_idx, [direction], order[0] if order else 1)
        _win, vc = _open_window(self._current_path or None, parent=self._workspace,
                                struct=struct)
        # 继承主窗口渲染精度 + 外观样式 + 已保存路径 + 隐藏原子状态 + 解析元数据
        vc._quality = self._quality
        vc._appearance_override = src_appearance
        vc._material_override = src_material
        if doc is not None and doc.get("saved_path"):
            from pathlib import Path as _P
            vc._saved_path = _P(doc["saved_path"])
        if getattr(self.canvas, "_hidden", None):
            vc._hidden = set(self.canvas._hidden)
        vc._selected = [i for i in self.canvas.selected if i not in vc._hidden]
        vc._tool_mode = self.canvas._tool_mode
        vc.open_atom_groups = self._open_atom_groups
        if doc is not None:
            self._bind_editor_groups(doc, vc)
            vc.atom_groups_changed = lambda groups, d=doc: self._on_editor_atom_groups_changed(d, groups)
        vc._parse_data = getattr(self, "_meta", None)
        vc._source_frame = self._frame_idx if self._frames else (doc or {}).get("edited_frame")
        vc.job_submit_requested = lambda: self._job_submit_for(vc)
        vc.open_files_requested = self._pick_file
        vc.inspect_internals = self._open_internals
        vc.appearance_requested = self._open_appearance_dialog
        if doc is not None:
            from app.style_session import attach
            vc.display_state=base_style
            attach(self,doc,vc)
        vc.settings_requested = lambda: self._open_settings("display")
        vc.preset_changed_requested = self._on_preset_selected
        vc.quality_requested = self._on_quality
        vc.overlay_hit_test = self._monitor_overlay_at
        vc.save_requested = self._save_current_structure
        vc.export_requested = self._export_view
        vc.set_label_mode(self.canvas.label_mode)
        vc._rebuild()
        if base_style is not None and doc is not None:
            vc.refresh_display_legend()
        vc._refresh_builder()

        # 编辑画布切进 _canvas_stack（保持顶栏与 Chrome 标签栏始终在最上方）
        edit_bg = str(src_appearance.get("bg") or VIEW_BG)
        self._edit_container = QWidget()
        self._edit_container.setObjectName("editContainer")
        self._edit_container.setStyleSheet(f"QWidget#editContainer {{ background: {edit_bg}; }}")
        el = QHBoxLayout(self._edit_container)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(0)
        el.addWidget(vc.canvas.native, 1)
        self._canvas_stack.addWidget(self._edit_container)
        self._canvas_stack.setCurrentWidget(self._edit_container)

        # 编辑期间保持顶部 Chrome 标签栏常驻（随时切页/新建），隐藏查看模式右侧结果栏/帧条
        self.frame_bar.hide()
        if getattr(self, "spectra_panel", None) is not None:
            self.spectra_panel.hide()
        if getattr(self, "_v2_priority_dock", None) is not None:
            if hasattr(self._v2_priority_panel,"grip"):
                self._v2_priority_panel.grip.set_collapsed(False)
            self._v2_priority_dock.hide()
        if getattr(self, "analysis_dock", None) is not None:
            self.analysis_dock.hide()

        # 精确同步原画布视角与像素比例（含布局生效后二次校准，彻底杜绝进入编辑时分子缩小/跳角）
        copy_camera_state(src_cam, vc.view.camera)
        vc._refresh_lighting()

        def _match_edit_scale(target_vc=vc, target_ppa=old_ppa):
            if (getattr(target_vc, "_closed", False) or target_ppa <= 1e-6
                    or self._editor_vc is not target_vc or not self._canvas_alive(target_vc.canvas)):
                return
            w, h = target_vc.canvas.size
            if w < 120 or h < 120:
                return
            cur_ppa = measure_px_per_angstrom(target_vc.view)
            if cur_ppa > 1e-6 and abs(cur_ppa - target_ppa) / target_ppa > 0.005:
                target_vc.view.camera.scale_factor = float(target_vc.view.camera.scale_factor) * (cur_ppa / target_ppa)
                target_vc._refresh_lighting()

        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self, _match_edit_scale)
        QTimer.singleShot(50, self, _match_edit_scale)

        # 右下角信息条保持原样不动，仅左下角状态提示切换为「编辑模式」
        self._view_stats_before_edit = self.lbl_stats.text()
        self.lbl_status.setText(tr("编辑模式"))
        self._editing = True
        self._editor_vc = vc
        vc.status_changed = self._on_editor_status
        vc.selection_tools_changed = self._refresh_selection_tools
        doc_cur = self._doc_by_path(None)
        vc._symmetry_session = doc_cur.get("symmetry_session") if doc_cur else None
        vc.symmetry_geometry_changed = self._on_editor_symmetry_changed
        self._refresh_selection_tools()
        self._refresh_symmetry_status_bar()
        if getattr(self, "_sidebar", None) is not None:
            self._sidebar.set_editor_expanded(True)
        palette = vc.builder_dock()
        palette.attach_to(vc.canvas.native)
        palette.visibilityChanged.connect(
            lambda vis: (self._hide_left_floating_cards(except_widget=palette) if vis else None,
                         self._sync_rail_active())
        )
        palette.elementsChanged.connect(self._sync_element_preferences)
        palette.show()
        # Enter placement without simulating a click or updating recent elements.
        vc._enter_place_mode("element")
        self._attach_companions(doc_cur)
        self._sync_rail_active()
        self._offer_editor_toolbar(vc)

    def _sync_element_preferences(self, items):
        # A modeless settings window must not undo a later inline customization.
        dlg = getattr(self, "_settings_dlg", None)
        if dlg is not None:
            dlg.toolbar_options.draft.update(items)
            dlg._applied["editor_toolbar"].update(items)

    def _offer_editor_toolbar(self, vc):
        from display.editor_toolbar import CHOSEN, LAYOUT_KEY, ToolbarChooser

        if settings.get(CHOSEN) is True or getattr(self, "_toolbar_chooser", None) is not None:
            return
        if settings.get("editor_toolbar_chosen") or settings.get("editor_recent_items"):
            settings.set(CHOSEN, True)
            return
        dlg = self._toolbar_chooser = ToolbarChooser(self)

        def finish(result):
            self._toolbar_chooser = None
            if result == QDialog.Accepted and self._editor_vc is vc:
                options = dlg.options
                if settings.update({CHOSEN: True, LAYOUT_KEY: options.value(), **options.commit_extras()}) is False:
                    QMessageBox.warning(self, tr("设置"), tr("无法保存设置，请检查文件权限和可用空间后重试。"))
                    dlg.deleteLater()
                    return
                vc.builder_dock().configure()
                other = getattr(self, "_settings_dlg", None)
                if other is not None and not other.toolbar_options.dirty:
                    other.toolbar_options.set_value(options.value())
                    other._applied[LAYOUT_KEY] = options.value()
            dlg.deleteLater()

        dlg.finished.connect(finish)
        dlg.open()
        # Closing with Escape or the window close button retains the current style.
        settings.set(CHOSEN, True)
        dlg.raise_()
        dlg.activateWindow()

    def _on_editor_atom_groups_changed(self, doc, groups):
        """编辑模式下原子群/冻结状态变更时实时回写 doc 真源，消除双副本割裂。"""
        if doc is None:
            return
        from copy import deepcopy
        from core.atom_groups import frozen_atom_indices
        doc["atom_groups"] = deepcopy(groups or {})
        cv = doc.get("canvas")
        if cv is not None and hasattr(cv, "_frozen_atoms"):
            cv._frozen_atoms = frozen_atom_indices(doc["atom_groups"], len(cv.symbols))

    def _on_editor_status(self, status: str):
        from collections import Counter

        vc = self._editor_vc
        if "overview" in self._structure_panels:
            self._overview_timer.start()
        self.lbl_status.setText(status)
        # 未实际增删改动原子前，绝不篡改右下角状态栏信息
        if getattr(vc, "_edited", False):
            symbols = Counter(atom.symbol for atom in vc.struct.atoms)
            self._set_header(
                hill_formula(symbols) if symbols else "",
                n_atoms=vc.struct.n_atoms,
            )

    def _canvas_alive(self, canvas):
        from shiboken6 import isValid
        if not isValid(self) or canvas is None or getattr(canvas, "_backend", None) is None:
            return False
        try:
            native = canvas.native
            return native is not None and isValid(native)
        except (RuntimeError, AttributeError):
            return False

    def _exit_edit_mode(self):
        """完成编辑：把编辑结果写回查看画布（并记住到当前文档），无损恢复视角与查看模式。"""
        if not getattr(self, "_editing", False):
            return
        from display.viewport3d import copy_camera_state, measure_px_per_angstrom

        if getattr(self, "_appearance_dlg", None) is not None:
            self._appearance_dlg.close()
        vc = self._editor_vc
        if getattr(self, "_toolbar_chooser", None) is not None:
            self._toolbar_chooser.reject()
        vc.builder_dock().cancel_gesture()
        vc._finish_gimbal_interaction()
        self._close_structure_panels(keep_companions=True)
        vc._live_end()
        vc.status_changed = None
        vc.selection_tools_changed = None
        vc.symmetry_geometry_changed = None
        vc.atom_groups_changed = None
        vc.display_requested = vc.refresh_display_legend = None
        edit_label_mode = vc.label_mode

        # 销毁编辑画布前保存精确视角与像素/Å 缩放比例
        edit_cam = vc.view.camera
        edit_ppa = measure_px_per_angstrom(vc.view)
        cam_snap = {
            "center": tuple(float(x) for x in edit_cam.center),
            "scale_factor": float(edit_cam.scale_factor),
            "depth_value": float(getattr(edit_cam, "depth_value", 500.0)),
            "yaw": float(getattr(edit_cam, "yaw", 35.0)),
            "pitch": float(getattr(edit_cam, "pitch", -12.0)),
            "quat": getattr(edit_cam, "_quaternion", None),
        }

        vc._closed = True
        overrides = vc.struct.bond_overrides()
        symbols = [a.symbol for a in vc.struct.atoms]
        coords = np.array([[a.x, a.y, a.z] for a in vc.struct.atoms],
                          dtype=np.float64).reshape(-1, 3)

        # 仅在确实编辑过结构时才清旧帧/旧振动模式，否则保留当前文档的分析面板
        edited = vc._edited
        if edited:
            self._stop_vibration()
            self._vib_modes = []
            if getattr(self, "vib_panel", None) is not None:
                self.vib_panel.set_modes([])
            self._set_frames([])

        # 换回当前标签的查看画布（先将悬浮工具卡从编辑画布摘离防止随容器销毁）
        for w_ed in (getattr(vc, "_builder_dock", None), getattr(vc, "_measure_panel", None)):
            if w_ed is not None:
                if hasattr(w_ed, "detach"):
                    w_ed.detach(None)
                else:
                    w_ed.hide()
                    w_ed.setParent(None)
        if self._edit_container is not None and self._canvas_stack is not None:
            self._canvas_stack.removeWidget(self._edit_container)
            self._edit_container.deleteLater()
            self._edit_container = None
        if self._holder is not None and self._canvas_stack is not None:
            self._canvas_stack.setCurrentWidget(self._holder)
        self._tab_strip.setVisible(bool(self._docs))
        self.frame_bar.setVisible(len(self._frames) > 1)
        self._restore_aux_panels()
        if getattr(self, "_sidebar", None) is not None:
            self._sidebar.set_editor_expanded(False)

        # 从 _workspace 移除编辑 dock（builder，以及兼容旧独立测量 dock）
        dock_host = self._workspace or self
        for dock in (getattr(vc, "_builder_dock", None),
                     getattr(vc, "_measure_panel", None)):
            if isinstance(dock, QDockWidget):
                try:
                    dock_host.removeDockWidget(dock)
                    dock.setParent(None)
                    dock.deleteLater()
                except Exception:  # noqa: BLE001
                    swallowed("app.main._exit_edit_mode")

        # 编辑结果回写查看画布 + 无损恢复编辑态视角与像素比例（零缩放跳动）
        state=getattr(vc,"display_state",None)
        if self.canvas is not None and state is not None:
            state.rebind(symbols,vc.display_ids())
            self.canvas.display_state=state
            if not edited:
                self.canvas.apply_display_state(state)
            if vc.display_preset!=self.canvas.display_preset:
                self.canvas.set_display_preset(vc.display_preset,persist=False)
            if self.canvas.refresh_display_legend:
                self.canvas.refresh_display_legend()
        if edited and self.canvas is not None:
            self.canvas.explicit_graph=False
            self.canvas.set_attribute_colors(None)
            self.canvas.set_dipole(None)
            self._hide_colorbar()
            self.canvas.load_structure(symbols, coords, self._quality, bond_overrides=overrides)
            self.panel.set_elements(symbols)
            self.panel.show_selection("")
            counts: dict = {}
            for s in symbols:
                counts[s] = counts.get(s, 0) + 1
            self._set_header(hill_formula(counts), n_atoms=len(symbols), n_faces=self.canvas.face_count)
            self.lbl_status.setText(tr("已应用编辑"))
        else:
            self.lbl_stats.setText(self._view_stats_before_edit)
            self.lbl_status.setText(tr("已退出编辑模式"))

        if self.canvas is not None:
            from vispy.util.quaternion import Quaternion
            vcam = self.canvas.view.camera
            vcam.center = cam_snap["center"]
            vcam.scale_factor = cam_snap["scale_factor"]
            vcam.depth_value = cam_snap["depth_value"]
            vcam.yaw = cam_snap["yaw"]
            vcam.pitch = cam_snap["pitch"]
            if cam_snap["quat"] is not None:
                q = cam_snap["quat"]
                vcam._quaternion = Quaternion(float(q.w), float(q.x), float(q.y), float(q.z))
            vcam.view_changed()
            self.canvas._refresh_lighting()

            def _match_view_scale(cv=self.canvas, target_ppa=edit_ppa):
                if (cv is not self.canvas or self._editing or target_ppa <= 1e-6
                        or not self._canvas_alive(cv)):
                    return
                w, h = cv.size
                if w < 120 or h < 120:
                    return
                cur_ppa = measure_px_per_angstrom(cv.view)
                if cur_ppa > 1e-6 and abs(cur_ppa - target_ppa) / target_ppa > 0.005:
                    cv.view.camera.scale_factor = float(cv.view.camera.scale_factor) * (cur_ppa / target_ppa)
                    cv._refresh_lighting()

            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self, _match_view_scale)
            QTimer.singleShot(50, self, _match_view_scale)
        doc = self._doc_by_path(self._current_path)
        if doc is not None:
            from copy import deepcopy
            doc["atom_groups"] = deepcopy(vc.struct.atom_groups)
            self._bind_editor_groups(doc, None)
            if edited:
                doc["edited"] = {"symbols": list(symbols), "coords": coords.tolist(),
                                 "bond_overrides": overrides,
                                 "open_valences": list(vc.struct.bond_sites)}
                doc["dirty"] = vc._dirty
                doc["edited_frame"] = vc._source_frame
                if (doc.get("job_submit_state") or {}).get("session_input"):
                    doc.pop("job_submit_state", None)
                from core.orca_coordinates import editor_metadata

                fresh = editor_metadata(vc.struct, vc._parse_data)
                for key in (
                    "charge",
                    "multiplicity",
                    "xyz_labels",
                    "xyz_annotations",
                    "isotope_masses",
                    "nuclear_charges",
                ):
                    if key in fresh:
                        self._meta[key] = fresh[key]
                doc["meta"] = self._meta
            if getattr(vc, "_saved_path", None) is not None:
                doc["saved_path"] = str(vc._saved_path)
        self._editing = False
        self._editor_vc = None
        vc._group_dock = None
        self._attach_companions(doc)
        if self.canvas is not None:
            from core.atom_groups import frozen_atom_indices
            self.canvas.selected = list(vc._selected)
            hidden_changed = self.canvas._hidden != vc._hidden
            self.canvas._hidden = set(vc._hidden)
            if doc is not None:
                self.canvas._frozen_atoms = frozen_atom_indices(
                    doc.get("atom_groups"), len(self.canvas.symbols)
                )
                if doc.get("group_dock") is not None:
                    self.canvas.group_highlights = doc["group_dock"].widget().highlighted_indices()
            if hidden_changed:
                self.canvas._rebuild_meshes()
                self.canvas._schedule_surface()
            self.canvas.set_label_mode(edit_label_mode)
            self.canvas._draw_selection()
            self.canvas.native.setFocus()
        self._refresh_selection_tools()

    def _restore_aux_panels(self):
        """退出编辑后恢复右侧统一结果栏与帧导航条的显隐（按当前文档数据）。"""
        if getattr(self, "spectra_panel", None) is not None:
            self.spectra_panel.hide()
        doc = self._doc_by_path(None)
        self._refresh_v2_priority_panel(self._meta, doc=doc)
        if getattr(self, "frame_bar", None) is not None:
            self.frame_bar.setVisible(len(self._frames) > 1)

    def _apply_edited_doc(self, path: str):
        """切回被编辑过的文档时，用编辑结果覆盖重载的原始几何。"""
        doc = self._doc_by_path(path)
        if not doc or not doc.get("edited"):
            return
        ed = doc["edited"]
        syms = ed.get("symbols") or []
        coords = np.asarray(ed.get("coords") or [], dtype=np.float64)
        if not syms or self.canvas is None:
            return
        self.canvas.load_structure(syms, coords, self._quality,
                                   bond_overrides=ed.get("bond_overrides") or ())
        self.panel.set_elements(syms)
        self.panel.show_selection("")
        counts: dict = {}
        for s in syms:
            counts[s] = counts.get(s, 0) + 1
        self._set_header(hill_formula(counts), n_atoms=len(syms))

    def _job_submit_for(self, vc) -> None:
        if not vc.struct.n_atoms:
            self.lbl_status.setText(tr("请先创建分子结构"))
            return
        symbols = [atom.symbol for atom in vc.struct.atoms]
        coords = [atom.position for atom in vc.struct.atoms]
        if self._editor_vc is vc:
            self._exit_edit_mode()
        self._generate_input(symbols, coords)

    def _attach_orbital_panel(self, doc: dict, path: str, parsed, *, select_tab: bool = True, mount=True, auto_molden=False):
        """将分子轨道控制面板挂载至当前文档的右侧统一标签页，并直接在主 3D 画布渲染轨道。"""
        from modules.orbital_viewer import build_panel

        old = doc.get("orbital_panel")
        if old is not None:
            sub = getattr(self, "_orbital_sub_sidebar", None)
            if sub is not None and sub.widget() is getattr(old, "advanced_widget", None):
                sub.detach(self._workspace)
            try:
                old.stop_background()
            except Exception:  # noqa: BLE001
                swallowed("app.main._attach_orbital_panel")
            if getattr(self, "_v2_priority_panel", None) is not None:
                idx_old = self._v2_priority_panel.tabs.indexOf(old)
                if idx_old >= 0:
                    self._v2_priority_panel.tabs.removeTab(idx_old)
            old.deleteLater()

        canvas = doc.get("canvas") or self.canvas
        panel = build_panel(path, molden=parsed)
        panel._restore_orbital = doc.pop("_wave_selection", None)

        panel.set_auto_molden(str(path) if auto_molden else "")

        doc.pop("_frame_orbitals", None)

        def _on_surfs(surfs, pos_col, neg_col, opacity, cv=canvas):
            if cv is None or doc.get("orbital_panel") is not panel:
                return
            doc.pop("_frame_orbitals", None)
            if surfs and not self._orbital_geometry_matches(cv.symbols, cv.coords, parsed):
                doc["_frame_orbitals"] = (surfs, pos_col, neg_col, opacity)
                cv.clear_orbital_surfaces()
                return
            cv.set_orbital_surfaces(surfs, pos_color=pos_col, neg_color=neg_col, opacity=opacity)

        def _on_op(opacity, cv=canvas):
            if cv is not None:
                cv.set_orbital_opacity(opacity)

        def _on_pal(pos_col, neg_col, cv=canvas):
            if cv is not None:
                cv.set_orbital_colors(pos_col, neg_col)

        def _on_atoms(show, cv=canvas):
            if cv is not None:
                cv.show_atoms(show)

        def _on_style(style_key, cv=canvas):
            if cv is not None and hasattr(cv, "set_orbital_style"):
                cv.set_orbital_style(style_key)

        def _on_skel(preset_key, cv=canvas, p=panel):
            if not preset_key:
                return
            if getattr(p, "_initializing_style", False):
                # 首次激活轨道页不覆写当前画布骨架样式（默认保持陶瓷球棍或用户所选全局样式）
                cur = getattr(cv, "display_preset", None) if cv is not None else None
                if cur and hasattr(p, "sync_skeleton_preset"):
                    p.sync_skeleton_preset(str(cur))
                return
            self._sync_appearance_to_all_views(
                preset=str(preset_key), persist=True, skip_orbital=p,
            )

        panel.surfacesReady.connect(_on_surfs)
        panel.opacityChanged.connect(_on_op)
        panel.paletteChanged.connect(_on_pal)
        panel.surfaceStyleChanged.connect(_on_style)
        panel.skeletonPresetChanged.connect(_on_skel)
        panel.atomsVisibilityChanged.connect(_on_atoms)
        panel.moreToggled.connect(lambda _on, d=doc: self._sync_orbital_sub_sidebar() if self._doc_by_path(None) is d else None)
        panel.meshQualityRequested.connect(self._on_quality)
        panel.projectionFovRequested.connect(
            lambda fov, cv=canvas: cv.set_projection_fov(fov) if (cv is not None and hasattr(cv, "set_projection_fov")) else None
        )
        panel.depthCueRequested.connect(
            lambda on, st, cv=canvas: cv.set_depth_cue_params(on, st) if (cv is not None and hasattr(cv, "set_depth_cue_params")) else None
        )
        panel.studioLightRequested.connect(
            lambda cfg, cv=canvas: cv.set_studio_light(
                rig=cfg.get("rig"),
                key_xy=cfg.get("key_xy"),
                ambient_scale=cfg.get("ambient_scale"),
                spec_gain=cfg.get("spec_gain"),
            ) if (cv is not None and hasattr(cv, "set_studio_light")) else None
        )
        panel.aoStrengthRequested.connect(
            lambda val, cv=canvas: cv.set_orbital_ao_strength(val) if (cv is not None and hasattr(cv, "set_orbital_ao_strength")) else None
        )
        panel.materialParamsRequested.connect(
            lambda cfg, cv=canvas: cv.set_orbital_material_params(
                shininess=cfg.get("shininess"),
                transmode=cfg.get("transmode"),
                outline=cfg.get("outline"),
            ) if (cv is not None and hasattr(cv, "set_orbital_material_params")) else None
        )
        panel.clipPlaneRequested.connect(
            lambda on, pct, cv=canvas: cv.set_orbital_clip_plane(on, pct) if (cv is not None and hasattr(cv, "set_orbital_clip_plane")) else None
        )
        panel.resetAdvancedRequested.connect(
            lambda cv=canvas: cv.reset_orbital_advanced_render() if (cv is not None and hasattr(cv, "reset_orbital_advanced_render")) else None
        )
        if hasattr(panel, "sync_from_canvas"):
            panel.sync_from_canvas(canvas, mesh_quality=self._quality)
        panel.exportImageRequested.connect(lambda: self._export_view(ask_path=True))
        panel.exportTransparentRequested.connect(
            lambda: self._export_view(ask_path=True, default_transparent=True)
        )
        def orbital_progress(pct, stage):
            if self._doc_by_path(None) is doc and doc.get("orbital_panel") is panel:
                self._show_task_hint(panel, panel._eval_seq, stage, pct)

        panel.progressChanged.connect(orbital_progress)
        panel.progressFinished.connect(lambda ok: self._show_task_hint(
            panel, panel._eval_seq if ok else None, None, 100 if ok else -1))

        if canvas is not None:
            canvas.orbitals_cleared_by_surface = lambda p=panel: p.set_orbitals_shown(False, emit=False)

        doc["orbitals_activated"] = False
        doc["orbital_panel"] = panel
        doc["orbital_path"] = os.path.abspath(path)
        if mount:
            page = doc.pop("orbital_page", None)
            if page is not None:
                page.deleteLater()
        if mount and self._doc_by_path(None) is doc:
            self._refresh_v2_priority_panel(self._meta, doc=doc)
            if select_tab:
                self._show_result_tab("orbitals")
                if not doc.get("orbitals_activated"):
                    doc["orbitals_activated"] = True
                    panel.activate_initial()
        return panel

    def _open_orbitals(self, path: str):
        """解析 .molden 并直接在当前主画面显示分子轨道（不另开独立窗口）。"""
        active_doc = self._doc_by_path(None)
        if active_doc is None or self.canvas is None or not len(self.canvas.symbols):
            self.open_file(path)
            return

        # 当前文档已挂载同一份 .molden 面板：直接切到右侧「分子轨道」标签并确保显示
        if (active_doc.get("orbital_panel") is not None
                and active_doc.get("orbital_path") == os.path.abspath(path)):
            self._show_result_tab("orbitals")
            active_doc["orbital_panel"].set_orbitals_shown(True, emit=True)
            return

        self._load_orbital_into_current_doc(active_doc, path)

    def _on_quality(self, name: str):
        if name != self._quality:
            self._sync_appearance_to_all_views(quality=name)

    def _on_labels(self, on: bool):
        if getattr(self, "_editing", False) and self._editor_vc is not None:
            self._editor_vc.show_labels(on)
        if self.canvas is not None:
            self.canvas.show_labels(on)

    def _on_reset(self):
        if getattr(self, "_editing", False) and self._editor_vc is not None:
            self._editor_vc._fit_camera()
            self._editor_vc.canvas.update()
        elif self.canvas is not None and len(self.canvas.symbols):
            self.canvas.reset_view()
            self.canvas.update()

    def _shortcut_hide_atoms(self):
        """Ctrl+H：隐藏当前选中原子（95% 透明幽灵且鼠标穿透，查看/编辑双模式通用）。"""
        if getattr(self, "_editing", False) and self._editor_vc is not None:
            self._editor_vc._hide_selected()
        elif self.canvas is not None:
            self.canvas.hide_selected()
            self._refresh_selection_tools()

    def _shortcut_unhide_atoms(self):
        """Ctrl+Shift+H：恢复显示全部已隐藏原子（查看/编辑双模式通用）。"""
        if getattr(self, "_editing", False) and self._editor_vc is not None:
            self._editor_vc._unhide_all()
        elif self.canvas is not None:
            self.canvas.unhide_all()
            self._refresh_selection_tools()

    def _show_about(self):
        from app.splash import DisclaimerDialog
        en = (i18n.get_language() == "en_US")
        existing = getattr(self, "_about_dialog", None)
        if existing is not None:
            try:
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return
            except RuntimeError:
                pass
        dlg = DisclaimerDialog(
            self.window(),
            english=en,
            show_checkbox=False,
            window_title=tr("关于 OrcaView"),
            notices_path=_legal_file("THIRD_PARTY_NOTICES.md"),
        )
        dlg.destroyed.connect(lambda *_: setattr(self, "_about_dialog", None))
        self._about_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()


def _legal_file(name: str) -> str | None:
    """许可证 / 第三方声明文件：冻结包在 _MEIPASS 与 exe 同目录，源码运行在仓库根。"""
    cands = []
    if getattr(sys, "frozen", False):
        cands += [os.path.join(getattr(sys, "_MEIPASS", ""), name),
                  os.path.join(os.path.dirname(sys.executable), name)]
    here = os.path.dirname(os.path.abspath(__file__))
    cands.append(os.path.join(os.path.dirname(os.path.dirname(here)), name))
    return next((c for c in cands if c and os.path.isfile(c)), None)


def show_startup_disclaimer(win, *, force: bool = False):
    """主窗口之上弹出免责声明窗口（非模态，须手动关闭）；勾选“下次启动时不显示”后写入设置。"""
    if not force and not bool(settings.get("show_startup_disclaimer", True)):
        return None
    from app.splash import DisclaimerDialog
    dlg = DisclaimerDialog(win, english=(i18n.get_language() == "en_US"))

    def _remember(_result=None):
        if dlg.hide_next_time():
            settings.set("show_startup_disclaimer", False)

    dlg.finished.connect(_remember)
    dlg.destroyed.connect(lambda *_: setattr(win, "_disclaimer_dialog", None))
    win._disclaimer_dialog = dlg
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


def show_boot_preferences_prompt(win, *, force: bool = False):
    """Ask once per user profile, including a dismissal without changes."""
    existing = getattr(win, "_boot_prefs_dialog", None)
    if existing is not None and existing.isVisible():
        return existing
    prefs = settings._load_data()
    if not force and (prefs.get("startup_preferences_seen") or prefs.get("boot_prefs_prompt_epoch")
                      or prefs.get("external_reload_hint_shown")):
        if not prefs.get("startup_preferences_seen"):
            settings.set("startup_preferences_seen", True)
        return None

    from PySide6.QtWidgets import QButtonGroup, QRadioButton
    from core import ui_tokens as T

    saved_lang = settings._load_data().get("language")
    init_lang = "en_US" if saved_lang == "en_US" else "zh_CN"

    dlg = QDialog(win)
    dlg.setObjectName("bootPrefsDialog")
    dlg.setWindowTitle(tr("启动显示偏好 — OrcaView", _lang=init_lang))
    dlg.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
    dlg.setModal(False)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    dlg.setFixedWidth(520)

    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(24, 20, 24, 18)
    lay.setSpacing(10)

    title_style = f"font-size: 13.5px; font-weight: 700; color: {T.TEXT};"

    lbl_desc = QLabel(dlg)
    lbl_desc.setWordWrap(True)
    lbl_desc.setStyleSheet(title_style)
    lay.addWidget(lbl_desc)

    cur_auto = bool(settings.get("auto_show_results_on_open", True))
    grp_results = QButtonGroup(dlg)
    rb_show = QRadioButton(dlg)
    rb_hide = QRadioButton(dlg)
    rb_show.setChecked(cur_auto)
    rb_hide.setChecked(not cur_auto)
    grp_results.addButton(rb_show)
    grp_results.addButton(rb_hide)
    lay.addWidget(rb_show)
    lay.addWidget(rb_hide)

    lay.addSpacing(8)

    lbl_lang_title = QLabel(dlg)
    lbl_lang_title.setWordWrap(True)
    lbl_lang_title.setStyleSheet(title_style)
    lay.addWidget(lbl_lang_title)

    grp_lang = QButtonGroup(dlg)
    rb_lang_zh = QRadioButton(dlg)
    rb_lang_en = QRadioButton(dlg)
    rb_lang_zh.setChecked(init_lang == "zh_CN")
    rb_lang_en.setChecked(init_lang == "en_US")
    grp_lang.addButton(rb_lang_zh)
    grp_lang.addButton(rb_lang_en)
    lay.addWidget(rb_lang_zh)
    lay.addWidget(rb_lang_en)

    lay.addSpacing(6)

    btn_row = QHBoxLayout()
    btn_row.addStretch(1)
    btn_set = QPushButton(dlg)
    btn_set.setCursor(Qt.PointingHandCursor)
    btn_ok = QPushButton(dlg)
    btn_ok.setDefault(True)
    btn_ok.setCursor(Qt.PointingHandCursor)
    btn_ok.setStyleSheet(
        f"QPushButton {{ background: {T.ACCENT}; color: {T.SURFACE}; border: 1px solid {T.ACCENT};"
        f" border-radius: {T.RADIUS_CONTROL}px; padding: 5px 20px; font-weight: 600; }}"
        f"QPushButton:hover {{ background: {T.ACCENT_HOVER}; }}"
    )
    btn_row.addWidget(btn_set)
    btn_row.addWidget(btn_ok)
    lay.addLayout(btn_row)

    def _refresh_texts(lang: str) -> None:
        dlg.setWindowTitle(tr("启动显示偏好 — OrcaView", _lang=lang))
        lbl_desc.setText(
            tr("请选择打开 ORCA 计算结果文件时，是否自动展开右侧结果面板（优化曲线、振动、轨道、电荷等）：", _lang=lang)
        )
        rb_show.setText(tr("打开文件时自动显示结果面板（优化曲线、频率、电荷等）（默认）", _lang=lang))
        rb_hide.setText(tr("仅显示三维分子结构，需要查看结果时再手动展开", _lang=lang))
        lbl_lang_title.setText(tr("请选择界面显示语言：", _lang=lang))
        rb_lang_zh.setText(tr("简体中文（默认）", _lang=lang))
        rb_lang_en.setText(tr("English", _lang=lang))
        btn_set.setText(tr("前往设置…", _lang=lang))
        btn_ok.setText(tr("确定", _lang=lang))
        dlg.adjustSize()

    _refresh_texts(init_lang)
    rb_lang_en.toggled.connect(lambda checked: _refresh_texts("en_US") if checked else None)
    rb_lang_zh.toggled.connect(lambda checked: _refresh_texts("zh_CN") if checked else None)

    def _save_choice(open_settings: bool = False):
        auto_on = bool(rb_show.isChecked())
        chosen_lang = "en_US" if rb_lang_en.isChecked() else "zh_CN"
        if settings.update({"auto_show_results_on_open": auto_on, "startup_preferences_seen": True,
                            "language": chosen_lang}) is False:
            QMessageBox.warning(dlg, tr("设置"), tr("无法保存设置，请检查文件权限和可用空间后重试。", _lang=chosen_lang))
            return
        i18n.set_language(chosen_lang, persist=False)
        if hasattr(win, "_retranslate_ui"):
            win._retranslate_ui()
        dlg.accept()
        if open_settings and hasattr(win, "_open_settings"):
            win._open_settings("general")

    btn_ok.clicked.connect(lambda: _save_choice(False))
    btn_set.clicked.connect(lambda: _save_choice(True))
    dlg.destroyed.connect(lambda *_: setattr(win, "_boot_prefs_dialog", None))
    win._boot_prefs_dialog = dlg
    dlg.show()
    settings.set("startup_preferences_seen", True)
    dlg.raise_()
    dlg.activateWindow()
    return dlg


def run_app(app: QApplication | None = None, splash=None):
    from core.logs import setup_logging
    setup_logging()
    if app is None:
        app = QApplication(sys.argv)

    verify_out = None
    file_args: list[str] = []
    it = iter(sys.argv[1:])
    for tok in it:
        if tok == "--verify-shot":
            verify_out = next(it, None)
        elif os.path.isfile(tok):
            file_args.append(tok)

    if splash is None and not verify_out:
        from app.splash import StartupSplash
        splash = StartupSplash(VERSION)
        splash.show()
        splash.set_status(35, "正在加载界面主题…")

    theme.apply(app)
    app.setApplicationName(APP_NAME)
    if splash is not None:
        splash.set_status(72, "正在初始化工作区…")

    win = MainWindow()
    entered = {"done": False}

    def _enter_main():
        if entered["done"]:
            return
        entered["done"] = True
        if splash is not None:
            splash.set_status(100, "启动完成")
        win.show()
        win.raise_()
        win.activateWindow()
        if splash is not None:
            splash.close()
        if file_args:
            QTimer.singleShot(0, lambda ps=list(file_args): win.open_files(ps))
        def _run_startup_prompts():
            disc = show_startup_disclaimer(win)
            if disc is not None:
                disc.destroyed.connect(lambda *_: QTimer.singleShot(80, lambda: show_boot_preferences_prompt(win)))
            else:
                show_boot_preferences_prompt(win)

        QTimer.singleShot(120, _run_startup_prompts)
        # 后台静默预热解析模块，让首次拖入 .out 文件更快响应
        def _warm_parsing():
            try:
                import parsing  # noqa: F401
                from modules.structure_viewer import viewer  # noqa: F401
            except Exception:  # noqa: BLE001
                swallowed("app.main._warm_parsing")
        run_in_background(_warm_parsing)
        try:
            limit_mb = int(settings.get("cache_limit_mb", 20480) or 0)
        except (TypeError, ValueError):
            limit_mb = 0
        if limit_mb > 0:
            run_in_background(settings.enforce_cache_limit, (limit_mb,))

    if splash is not None and not verify_out:
        splash.dismissed.connect(_enter_main)
        # 加载卡片只承担进度反馈：主窗口就绪即进入（免责声明改为主窗口之上的独立窗口）
        splash.set_status(96, "正在打开主界面…")
        _enter_main()
    else:
        win.show()
        if file_args:
            QTimer.singleShot(0, lambda ps=list(file_args): win.open_files(ps))

    # PyInstaller --splash：仅当存在 _PYI_SPLASH_IPC 时关闭启动画面，避免无 splash 时 stderr 报错
    if "_PYI_SPLASH_IPC" in os.environ:
        try:
            import pyi_splash
            pyi_splash.close()
        except Exception:  # noqa: BLE001
            swallowed("app.main._warm_parsing")

    if verify_out:
        def _capture_and_quit():
            from PySide6.QtCore import QPoint
            from PySide6.QtGui import QImage, QPainter
            target_win = win
            target_canvas = win.canvas
            if win._child_windows:
                cw = win._child_windows[-1]
                if getattr(cw, "canvas", None) is not None and cw.isVisible():
                    target_win = cw
                    target_canvas = cw.canvas
            pix = target_win.grab()
            if target_canvas is not None and getattr(target_canvas, "native", None) is not None:
                try:
                    arr = np.ascontiguousarray(target_canvas.render(), dtype=np.uint8)
                    h, w, ch = arr.shape
                    fmt = QImage.Format_RGBA8888 if ch == 4 else QImage.Format_RGB888
                    qimg = QImage(arr.data, w, h, w * ch, fmt).copy()
                    pos = target_canvas.native.mapTo(target_win, QPoint(0, 0))
                    painter = QPainter(pix)
                    painter.drawImage(pos.x(), pos.y(), qimg.scaled(
                        target_canvas.native.width(), target_canvas.native.height()))
                    for child in target_canvas.native.children():
                        if hasattr(child, "isVisible") and child.isVisible() and hasattr(child, "grab"):
                            cpix = child.grab()
                            cpos = child.mapTo(target_win, QPoint(0, 0))
                            painter.drawPixmap(cpos, cpix)
                    painter.end()
                except Exception:  # noqa: BLE001
                    swallowed("app.main._capture_and_quit")
            pix.save(verify_out)
            win.close()
            app.quit()

        QTimer.singleShot(5500, _capture_and_quit)

    sys.exit(app.exec())


def main():
    run_app()


if __name__ == "__main__":
    main()
