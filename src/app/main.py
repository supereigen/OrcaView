# -*- coding: utf-8 -*-
"""ORCA View —— UI 壳（PySide6）。只做调度，不含业务逻辑。

文件中心：拖入 .xyz / .out / .molden → sniff 识别 → 分发渲染。
"""
from __future__ import annotations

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
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
    QSlider, QSplitter, QStackedWidget, QStatusBar, QTableWidget, QTableWidgetItem,
    QTabBar, QTabWidget, QVBoxLayout, QWidget,
)

from core import get_version, i18n, settings, sniff, ui_tokens as T
from core.logs import swallowed
from core.i18n import tr
from core.elements import atomic_mass, hill_formula, lookup
from core.tasks import run_in_background
from app import theme
from app.analysis_mixin import AnalysisMixin
from app.v2_bridge_mixin import V2BridgeMixin
from display.left_toolbar import ChemToolSidebar

APP_NAME = "ORCA View"
VERSION = get_version()

# ---- 现代浅色主题（色值集中在 app/theme.py；行为活化能：跟随电脑默认白色） ----
BG = theme.BG
BG_2 = theme.SURFACE
BORDER = theme.BORDER
TXT = theme.TXT
TXT_DIM = theme.TXT_DIM
ACCENT = theme.ACCENT
VIEW_BG = "#FFFFFF"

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

        title = QLabel("ORCA View")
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


class MainWindow(V2BridgeMixin, AnalysisMixin, QMainWindow):
    def __init__(self):
        super().__init__()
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
        self._shortcut_new = QShortcut(QKeySequence.New, self)
        self._shortcut_new.activated.connect(self._new_document)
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
        self._vib_timer.setInterval(20)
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
        self.lbl_symmetry = QPushButton("")
        self.lbl_symmetry.setFlat(True)
        self.lbl_symmetry.setFixedHeight(20)
        self.lbl_symmetry.setCursor(Qt.PointingHandCursor)
        self.lbl_symmetry.setToolTip(tr("当前点群与建模对称性约束状态"))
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
        """按设置应用默认启动窗口尺寸（默认 1248×792，即原 1040×660 的 1.2 倍，并自适应屏幕居中）。"""
        raw_w = width if width is not None else settings.get("window_width", 1248)
        raw_h = height if height is not None else settings.get("window_height", 792)
        try:
            target_w = max(800, min(3840, int(raw_w or 1000)))
        except (TypeError, ValueError):
            target_w = 1000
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
        box = QMessageBox(self)
        box.setWindowTitle("未保存的修改")
        box.setText("当前结构已修改但尚未保存，退出前是否保存？")
        box.setIcon(QMessageBox.Question)
        btn_save = box.addButton("保存 / 另存为…", QMessageBox.AcceptRole)
        btn_discard = box.addButton("不保存", QMessageBox.DestructiveRole)
        btn_cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(btn_save)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_cancel:
            return False
        if clicked is btn_discard:
            return True
        # 用户选择保存：若在保存对话框里点取消，则中止关闭防止误丢修改
        if doc_idx is not None and doc_idx != self._active and 0 <= doc_idx < len(self._docs):
            self._tabbar.setCurrentIndex(doc_idx)
        saved = self._save_current_structure(force_dialog=True)
        return bool(saved)

    def closeEvent(self, event):
        """关闭主窗口前检测未保存修改，并一并关闭所有子窗口。"""
        if not self._confirm_unsaved():
            event.ignore()
            return
        cb = getattr(self, "_i18n_cb", None)
        if cb is not None:
            i18n.unregister_listener(cb)
        if getattr(self, "_v2_priority_panel", None) is not None and hasattr(self._v2_priority_panel, "close_all_detached"):
            try:
                self._v2_priority_panel.close_all_detached()
            except Exception:  # noqa: BLE001
                swallowed("app.main.closeEvent")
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
        from display.ui_kit import GhostButton, IconButton, PrimaryButton, draw_line_icon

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
        self.btn_tools = GhostButton(tr("工具 ▾"))
        self.tools_menu = QMenu(self)
        self._tools_actions: list[tuple[object, str]] = []

        def _add_tool_act(zh_label: str, slot):
            act = self.tools_menu.addAction(tr(zh_label), slot)
            self._tools_actions.append((act, zh_label))
            return act

        _add_tool_act("结果汇总…", self._open_results_table)
        self.tools_menu.addSeparator()
        _add_tool_act("启动 ORCA 计算并监控…", self._launch_and_monitor_orca)
        _add_tool_act("作业监控…", self._open_job_monitor)
        for title, key in (("任务队列与调度…", "scheduler"), ("进程管理…", "processes"), ("批处理…", "batch")):
            _add_tool_act(title, lambda checked=False, k=key: self._on_sidebar_action(k))
        self.tools_menu.addSeparator()
        _add_tool_act("orca_2mkl（GBW 转 Molden 轨道）…", self._open_orca_2mkl)
        _add_tool_act("orca_plot（GBW 生成 Cube 格点）…", self._open_orca_plot)
        _add_tool_act("orca_2aim（GBW 转 WFN/WFX）…", self._open_orca_2aim)
        _add_tool_act("orca_2json（GBW 转 JSON）…", self._open_orca_2json)
        _add_tool_act("orca_mapspc（光谱展宽导出）…", self._open_orca_mapspc)
        self.btn_tools.setMenu(self.tools_menu)
        row.addWidget(self.btn_tools, 0, Qt.AlignVCenter)

        # 2) 系统设置中心入口
        self.btn_settings = GhostButton(tr("设置"))
        self.btn_settings.setIcon(draw_line_icon("settings", 15, T.TEXT_2))
        self.btn_settings.setIconSize(QtCore.QSize(15, 15))
        self.btn_settings.setToolTip(tr("设置"))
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
        dlg = SettingsDialog(self, initial_tab=initial_tab)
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

        if persist:
            try:
                settings.set("appearance", dict(resolved))
                settings.set("appearance_rev", APPEARANCE_REV)
                if show_axes is not None:
                    settings.set("show_axes", bool(show_axes))
                if show_nonbonded is not None:
                    settings.set("show_nonbonded", bool(show_nonbonded))
            except Exception:  # noqa: BLE001
                swallowed("app.main._sync_appearance_to_all_views")

        canvases: list = []
        seen_ids: set[int] = set()
        for d in getattr(self, "_docs", ()):
            cv = d.get("canvas")
            if cv is not None and id(cv) not in seen_ids:
                seen_ids.add(id(cv))
                canvases.append(cv)
            holder = d.get("holder")
            if holder is not None and resolved.get("bg"):
                try:
                    holder.setStyleSheet(f"background: {resolved['bg']};")
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")
        if getattr(self, "canvas", None) is not None and id(self.canvas) not in seen_ids:
            seen_ids.add(id(self.canvas))
            canvases.append(self.canvas)

        patch = {k: resolved[k] for k in DEFAULT_APPEARANCE if k in resolved}
        for cv in canvases:
            if cv is not skip_canvas:
                try:
                    cv.set_appearance(persist=False, **patch)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")
                if show_axes is not None and hasattr(cv, "set_show_axes"):
                    try:
                        cv.set_show_axes(bool(show_axes))
                    except Exception:  # noqa: BLE001
                        swallowed("app.main._sync_appearance_to_all_views")
                if show_nonbonded is not None and hasattr(cv, "set_show_nonbonded"):
                    try:
                        cv.set_show_nonbonded(bool(show_nonbonded))
                    except Exception:  # noqa: BLE001
                        swallowed("app.main._sync_appearance_to_all_views")

        if getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None:
            try:
                self._editor_vc.apply_appearance(
                    dict(resolved),
                    material=preset_material(preset_key),
                    show_axes=show_axes,
                )
            except Exception:  # noqa: BLE001
                swallowed("app.main._sync_appearance_to_all_views")
            if getattr(self, "_edit_container", None) is not None and resolved.get("bg"):
                try:
                    self._edit_container.setStyleSheet(
                        f"QWidget#editContainer {{ background: {resolved['bg']}; }}"
                    )
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")

        for d in getattr(self, "_docs", ()):
            orb_p = d.get("orbital_panel")
            if orb_p is not None and orb_p is not skip_orbital and hasattr(orb_p, "sync_skeleton_preset"):
                try:
                    orb_p.sync_skeleton_preset(preset_key)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")
            orb_w = d.get("orbital_win")
            if orb_w is not None and hasattr(orb_w, "sync_skeleton_preset"):
                try:
                    orb_w.sync_skeleton_preset(preset_key)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")
        for orb_w in getattr(self, "_orbital_windows", ()):
            if orb_w is not None and hasattr(orb_w, "sync_skeleton_preset"):
                try:
                    orb_w.sync_skeleton_preset(preset_key)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")

        surf_dock = getattr(self, "_structure_panels", {}).get("surfaces")
        if surf_dock is not None:
            surf_w = surf_dock.widget() if hasattr(surf_dock, "widget") else None
            if surf_w is not None and surf_w is not skip_surface and hasattr(surf_w, "sync_skeleton_preset"):
                try:
                    surf_w.sync_skeleton_preset(preset_key)
                except Exception:  # noqa: BLE001
                    swallowed("app.main._sync_appearance_to_all_views")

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

    def _on_appearance_dialog_changed(self, _change: dict) -> None:
        """显示设置弹窗实时微调回调：镜像同步至编辑画布、其他标签页、轨道/表面面板与系统设置。"""
        canvas = self.canvas
        if canvas is None:
            return
        self._sync_appearance_to_all_views(
            appearance=dict(canvas.appearance),
            show_axes=getattr(canvas, "_show_axes", None),
            show_nonbonded=getattr(canvas, "_show_nonbonded", None),
            persist=True,
            skip_canvas=canvas,
        )

    def _apply_settings_payload(self, payload: dict) -> None:
        """将设置中心的修改即时同步到全部打开标签、编辑态画布、轨道/表面面板与主窗口。"""
        if not isinstance(payload, dict):
            return
        mesh_q = payload.get("mesh_quality")
        if mesh_q and mesh_q != getattr(self, "_quality", None):
            self._on_quality(str(mesh_q))
        self._sync_appearance_to_all_views(
            preset=payload.get("display_preset"),
            appearance=payload.get("appearance"),
            bg=payload.get("bg_color"),
            show_axes=payload.get("show_axes"),
            show_nonbonded=payload.get("show_nonbonded"),
            persist=True,
            from_settings_dialog=True,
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
                new_w = int(payload.get("window_width", settings.get("window_width", 1248)) or 1248)
                new_h = int(payload.get("window_height", settings.get("window_height", 792)) or 792)
            except (TypeError, ValueError):
                new_w, new_h = 1248, 792
            is_max_fn = getattr(self, "isMaximized", None)
            apply_geo_fn = getattr(self, "_apply_default_window_geometry", None)
            if (
                callable(apply_geo_fn)
                and (new_w, new_h) != getattr(self, "_applied_window_pref", None)
                and not (callable(is_max_fn) and is_max_fn())
            ):
                apply_geo_fn(width=new_w, height=new_h)
        if "triad_scale" in payload and getattr(self, "_editing", False):
            vc = getattr(self, "_editor_vc", None)
            if vc is not None and hasattr(vc, "gimbal_active") and vc.gimbal_active():
                vc._update_gimbal()
        self._apply_file_watch_setting()
        if "auto_show_results_on_open" in payload and getattr(self, "_v2_priority_dock", None) is not None:
            doc = self._doc_by_path(None)
            if bool(payload["auto_show_results_on_open"]) and doc is not None and doc.get("loaded"):
                doc.pop("_results_manually_closed", None)
                self._refresh_v2_priority_panel(self._meta, doc=doc)
        if hasattr(self, "_refresh_all_table_colors"):
            self._refresh_all_table_colors()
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
        self.btn_tools.setText(tr("工具 ▾"))
        self.btn_settings.setText(tr("设置"))
        self.btn_settings.setToolTip(tr("设置"))
        self.btn_help.setToolTip(tr("帮助"))
        self.btn_open.setText(tr("打开文件"))
        self._btn_new_tab.setToolTip(tr("新建空白分子 (Ctrl+N)"))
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
        cur_status = self.lbl_status.text()
        if cur_status in ("就绪", "Ready"):
            self.lbl_status.setText(tr("就绪"))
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

    def _launch_and_monitor_orca(self) -> None:
        """无黑框启动 ORCA 计算并实时监控收敛信息、内存与磁盘读写。"""
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        start_dir = settings.get("last_dir", "")
        cur_path = ""
        if self._doc and getattr(self._doc, "get", None):
            cur_path = str(self._doc.get("path") or "")
        if cur_path and os.path.isfile(cur_path):
            start_dir = os.path.dirname(cur_path)

        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("选择 ORCA 输入文件以启动计算"),
            cur_path if cur_path.lower().endswith(".inp") and os.path.isfile(cur_path) else start_dir,
            tr("ORCA 输入文件 (*.inp);;所有文件 (*)"),
        )
        if not path:
            return
        settings.set("last_dir", os.path.dirname(os.path.abspath(path)))

        p = Path(path).resolve()
        out_p = p.with_suffix(".out")
        gbw_p = p.with_suffix(".gbw")
        if out_p.exists() or gbw_p.exists():
            ans = QMessageBox.question(
                self,
                tr("检测到已有计算文件"),
                tr("目录中已存在同名 .out 或 .gbw 文件：\n{name}\n\n"
                   "选择「是」直接打开已有输出实时监控；选择「否」取消，以免误覆盖已有计算结果。").format(
                    name=p.name
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._show_job_monitor(str(out_p if out_p.exists() else p), require_start=False)
            return

        try:
            self._show_job_monitor(str(p), require_start=True)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self,
                tr("启动 ORCA 计算失败"),
                str(exc),
            )

    def _open_job_monitor(self) -> None:
        """作业监控（4.8）：选 .inp 启动 ORCA 并监控，或选 .out 仅监控。"""
        from PySide6.QtWidgets import QFileDialog
        last = settings.get("last_dir", "")
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择作业输入 / 输出"), last,
            tr("ORCA 文件 (*.inp *.out);;所有文件 (*)"))
        if not path:
            return
        self._show_job_monitor(path)

    def _show_job_monitor(self, path, *, require_start=False):
        from modules.job_runner import JobRunnerWindow
        from pathlib import Path

        path = str(Path(path).resolve())
        output = str(Path(path).with_suffix(".out")) if path.lower().endswith(".inp") else path
        for window in list(self._child_windows):
            if isinstance(window, JobRunnerWindow):
                # 清理已关闭且非运行状态的旧监控窗，避免定时器停转复用与内存滞留
                if not window.isVisible() and not window._is_running():
                    self._untrack_child_window(window)
                    window.deleteLater()
                    continue
                if window.output_path == output:
                    if require_start:
                        raise FileExistsError("此作业已打开，请使用新的输入文件名。")
                    window.show()
                    window.raise_()
                    window.activateWindow()
                    return
        if not require_start and Path(output).is_file():
            path = output
        if path.lower().endswith(".inp"):
            if not self._ensure_orca_dir(require_2mkl=False, reason=f"提交 ORCA 计算 {os.path.basename(path)}"):
                self.lbl_status.setText("已取消提交计算：未指定 ORCA 安装目录")
                return
        win = JobRunnerWindow(
            path,
            parent=self,
            auto_start=False,
            on_open_result=self.open_file,
            on_sync_result=self._sync_from_job_monitor,
            on_select_step=self._select_step_from_job_monitor,
        )
        if require_start:
            try:
                win.start_orca(raise_error=True)
            except OSError:
                win.close()
                win.deleteLater()
                raise
        elif path.lower().endswith(".inp"):
            win.start_orca()
        self._track_child_window(win, delete_on_close=False)
        win.show()
        win.raise_()
        self.lbl_status.setText(f"已打开作业监控：{os.path.basename(path)}")

    def _run_generated_job(self, path):
        self._show_job_monitor(path, require_start=True)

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
                        lines = fh.read().splitlines()
                    n = int(lines[0].split()[0])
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
            cyc = fr.get("opt_cycle")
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

    def reload_document(
        self,
        path: str,
        *,
        steal_focus: bool = True,
        target_opt_step: int | None = None,
    ) -> bool:
        """从磁盘重新载入同名文档（作业监控「同步」与外部修改提示共用）。

        未打开时直接打开；已打开时在原标签位置释放旧缓存并重新解析最新内容，保留当前三维视角。
        返回是否已发起载入。
        """
        if not path or not os.path.isfile(path):
            self.lbl_status.setText(f"文件不存在，无法同步：{path}")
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
            self.lbl_status.setText(f"{doc['title']} 正在载入，请稍后再同步")
            return False
        is_active = idx == self._active
        editor_dirty = bool(
            is_active and getattr(self, "_editing", False)
            and self._editor_vc is not None and getattr(self._editor_vc, "_edited", False)
        )
        if editor_dirty or doc.get("edited") or doc.get("dirty"):
            ans = QMessageBox.question(
                self, "重新载入文档",
                f"「{doc['title']}」存在尚未保存的结构编辑。\n重新载入最新文件将丢弃这些编辑，是否继续？",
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
        if prev_result_tab:
            keep["active_result_tab"] = prev_result_tab
            keep["_user_picked_right_tab"] = True
            keep["_reload_preferred_tab"] = prev_result_tab
        if doc.get("_results_manually_closed"):
            keep["_results_manually_closed"] = True
        if target_opt_step is not None:
            keep["_pending_monitor_step"] = int(target_opt_step)
        elif doc.get("_pending_monitor_step") is not None:
            keep["_pending_monitor_step"] = int(doc["_pending_monitor_step"])
        if key.lower().endswith(".gbw"):
            # GBW 标签重新走新鲜度检查：同名 .molden 旧于 .gbw 时重新调用 orca_2mkl 转换
            keep["kind"] = sniff.KIND_GBW
        elif doc.get("molden_path"):
            keep["molden_path"] = doc["molden_path"]
        else:
            sniffed = sniff.sniff(key)
            if sniffed != sniff.KIND_UNKNOWN:
                keep["kind"] = sniffed
        check_path = keep.get("molden_path") or key
        if keep["kind"] != sniff.KIND_GBW and not self._reload_precheck(check_path, keep["kind"]):
            self.lbl_status.setText(f"「{doc['title']}」尚未写入完整的分子结构，已保留当前视图，请稍后再同步")
            return False

        if is_active:
            self._close_structure_panels()
            self._stop_vibration()
            if getattr(self, "frame_dot_strip", None) is not None:
                self.frame_dot_strip.pause()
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
        self.lbl_status.setText(f"正在同步载入最新文件：{doc['title']}")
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
                f"检测到外部更新，已自动刷新「{doc['title']}」与结果面板（可在「设置 → 常规」关闭）"
            )
        else:
            doc["_declined_sig"] = sig

    def _kill_orca(self) -> None:
        """orca_kill：无黑框杀所有 orca.exe 进程。"""
        import subprocess
        CREATE_NO_WINDOW = 0x08000000
        try:
            subprocess.run(["taskkill", "/F", "/IM", "orca.exe"],
                           creationflags=CREATE_NO_WINDOW,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10)
            self.lbl_status.setText("已向全部 orca.exe 进程发送终止信号")
        except Exception as exc:  # noqa: BLE001
            self.lbl_status.setText(f"终止 ORCA 进程失败：{exc}")

    def _list_orca(self) -> None:
        """orps：无黑框列出运行中的 orca.exe 进程。"""
        import subprocess
        CREATE_NO_WINDOW = 0x08000000
        try:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq orca.exe"],
                                 capture_output=True, text=True,
                                 creationflags=CREATE_NO_WINDOW, timeout=10)
            lines = [ln for ln in out.stdout.splitlines() if "orca" in ln.lower()]
            if not lines:
                QMessageBox.information(self, "ORCA 进程", "当前没有运行中的 orca.exe")
            else:
                QMessageBox.information(self, "ORCA 进程", "\n".join(lines))
        except Exception as exc:  # noqa: BLE001
            self.lbl_status.setText(f"查看 ORCA 进程失败：{exc}")

    def _detect_orca_dir(self) -> str:
        """探测 ORCA 安装目录：设置 → 环境变量 → PATH → 常见路径。"""
        from modules.job_runner.runner import detect_orca_dir
        return detect_orca_dir()

    def _configure_orca_dir(self) -> str:
        """弹出目录选择对话框设置 ORCA 安装目录并持久化。"""
        from PySide6.QtWidgets import QFileDialog
        cur = self._detect_orca_dir() or ""
        d = QFileDialog.getExistingDirectory(self, "选择 ORCA 安装目录（包含 orca.exe / orca_2mkl.exe）", cur)
        if not d:
            return ""
        settings.set("orca_dir", d)
        self.lbl_status.setText(f"已设置 ORCA 安装目录：{d}")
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
        msg = (
            f"{reason + '需要调用 ' if reason else '当前操作需要调用 '}{need}，"
            f"但尚未在系统配置或环境变量中检测到 ORCA 安装目录。\n\n"
            f"是否立即选择本机 ORCA 安装目录？"
        )
        ans = QMessageBox.question(
            self, "需要指定 ORCA 安装目录", msg,
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes,
        )
        if ans != QMessageBox.Yes:
            return ""
        while True:
            d = QFileDialog.getExistingDirectory(
                self, f"请选择包含 {need} 的 ORCA 安装目录", found or ""
            )
            if not d:
                return ""
            if _valid(d):
                settings.set("orca_dir", d)
                self.lbl_status.setText(f"已配置 ORCA 安装目录：{d}")
                return d
            retry = QMessageBox.warning(
                self, "目录未包含 ORCA 程序",
                f"所选目录中未找到 {need}：\n{d}\n\n请重新选择正确的 ORCA 安装目录。",
                QMessageBox.Retry | QMessageBox.Cancel, QMessageBox.Retry,
            )
            if retry != QMessageBox.Retry:
                return ""

    def _open_orca_plot(self) -> None:
        """orca_plot：图形化配置并非交互驱动生成密度/轨道 Gaussian .cube。"""
        from app.orca_tools import run_orca_plot_dialog
        run_orca_plot_dialog(self)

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
            d = QFileDialog.getExistingDirectory(self, "选择 ORCA 安装目录")
            if not d:
                return
            settings.set("orca_dir", d)
        subprocess.Popen(["explorer", d])
        self.lbl_status.setText(f"ORCA 目录：{d}")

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
            last_atoms = frames[-1].get("atoms") or []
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
                        preset_calc: str | None = None):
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
        structure = {
            "symbols": symbols,
            "coords": np.asarray(coords, dtype=np.float64),
            "charge": self._meta.get("charge") if self._meta.get("charge") is not None else 0,
            "mult": self._meta.get("multiplicity") or 1,
            "initial_route": self._meta.get("route") or "",
            "initial_task": self._meta.get("task") or "",
            "orca_version": "" if self._editing else (self._meta.get("orca_version") or ""),
            "initial_symmetry": sym_sess.orca_symmetry_keyword() if sym_sess is not None else "",
            "atom_groups": atom_groups,
            "selected_atoms": selected_atoms,
            "source_path": str(source) if source else "",
            "saved_job_state": (doc or {}).get("job_submit_state"),
        }
        if source:
            structure["suggested_input"] = (
                str(source) if source.suffix.lower() == ".inp"
                else str(source.with_name(f"{source.stem}_job.inp"))
            )
        dlg = build_dialog(
            self, structure,
            run_requested=self._run_generated_job,
            pick_atoms=self._pick_atoms_from_viewport,
            initial_tab=initial_tab,
        )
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
        if code == QDialog.DialogCode.Accepted and hasattr(dlg, "saved_path"):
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
                chosen, sel_filter = QFileDialog.getSaveFileName(
                    self, title, default, filter_map.get(chosen_fmt, filter_map["png"]),
                )
                if not chosen:
                    return None
                if not _P(chosen).suffix:
                    uf = (sel_filter or "").upper()
                    ext_pick = (
                        "png" if "PNG" in uf else
                        "tiff" if "TIFF" in uf else
                        "jpg" if "JPEG" in uf else
                        "bmp" if "BMP" in uf else
                        chosen_fmt or "png"
                    )
                    chosen = f"{chosen}.{ext_pick}"
                target_path = chosen
                overwrite = True
                auto_inc = False
            else:
                target_path = default
                overwrite = False
                auto_inc = True
        else:
            target_path = str(path)
            overwrite = True
            auto_inc = False

        fmt = file_output.normalize_format("", target_path) or chosen_fmt or "png"
        transparent_bg = bool(transparent_bg) and fmt in ("png", "tiff")

        # 固定出版尺寸的高清离屏超采样渲染（突出原子细节与高光，不受屏幕分辨率制约）
        payload = active_canvas.native
        try:
            if hasattr(active_canvas, "render_high_res"):
                arr = active_canvas.render_high_res(
                    export_w, export_h,
                    transparent=transparent_bg,
                    supersample=supersample,
                    enhance_detail=enhance_detail,
                )
            elif editing_vc is not None and hasattr(editing_vc, "render_high_res"):
                arr = editing_vc.render_high_res(
                    export_w, export_h,
                    transparent=transparent_bg,
                    supersample=supersample,
                )
            else:
                arr = active_canvas.render(
                    size=(export_w, export_h),
                    bgcolor=(0.0, 0.0, 0.0, 0.0) if transparent_bg else None,
                )
            if arr is not None and getattr(arr, "size", 0) > 0:
                payload = np.ascontiguousarray(arr, dtype=np.uint8)
        except Exception:  # noqa: BLE001
            payload = active_canvas.native

        res = file_output.export_image(
            target_path, payload, fmt=fmt, overwrite=overwrite,
            auto_increment=auto_inc, dpi=300,
        )
        if res.ok:
            self.lbl_status.setText(
                f"已导出高清图像（{export_w}×{export_h} · 300 DPI）：{res.path}"
            )
            return res.path
        self.lbl_status.setText(f"图像导出失败：{res.message}")
        if ask_path and path is None:
            QMessageBox.warning(self, tr("导出失败"), res.message)
        return None

    def _export_svg(self) -> None:
        """出版级矢量导出（SVG，经 file_output 统一调度）。"""
        import file_output
        from PySide6.QtWidgets import QFileDialog
        if self.canvas is None or not len(self.canvas.symbols):
            return
        default = (os.path.splitext(self._current_path)[0] + ".svg") if self._current_path else "orca_view.svg"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 SVG 矢量图", default, "SVG (*.svg)")
        if not path:
            return
        bonds, orders = self.canvas._current_bonds()
        scene = {
            "symbols": list(self.canvas.symbols),
            "coords": self.canvas.coords,
            "camera": self.canvas.view.camera,
            "bonds": bonds,
            "bond_orders": orders,
            "appearance": dict(self.canvas.appearance),
        }
        res = file_output.export_vector(path, scene, fmt="svg", overwrite=True)
        self.lbl_status.setText(f"已导出 SVG：{res.path}" if res.ok else f"SVG 导出失败：{res.message}")

    def _export_pdf(self) -> None:
        """出版级矢量导出（PDF，经 file_output 统一调度）。"""
        import file_output
        from PySide6.QtWidgets import QFileDialog
        if self.canvas is None or not len(self.canvas.symbols):
            return
        default = (os.path.splitext(self._current_path)[0] + ".pdf") if self._current_path else "orca_view.pdf"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 PDF 矢量图", default, "PDF (*.pdf)")
        if not path:
            return
        bonds, orders = self.canvas._current_bonds()
        scene = {
            "symbols": list(self.canvas.symbols),
            "coords": self.canvas.coords,
            "camera": self.canvas.view.camera,
            "bonds": bonds,
            "bond_orders": orders,
            "appearance": dict(self.canvas.appearance),
        }
        res = file_output.export_vector(path, scene, fmt="pdf", overwrite=True)
        self.lbl_status.setText(f"已导出 PDF：{res.path}" if res.ok else f"PDF 导出失败：{res.message}")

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

    # ---------------------------------------------------------------- 文件

    def _pick_file(self):
        from PySide6.QtWidgets import QFileDialog
        last = settings.get("last_dir", "")
        paths, _ = QFileDialog.getOpenFileNames(
            self, "打开结构或 ORCA 文件", last,
            "ORCA / 结构文件 (*.out *.inp *.xyz *.trj *.mol *.sdf *.sd *.mol2 *.pdb *.ent "
            "*.cif *.mmcif *.cml *.gjf *.com *.mae *.c3xml *.c3d *.c3t *.cc1 *.cc2 "
            "*.alc *.ct *.mcm *.msm *.smd *.sml *.mop *.mopin *.int *.gro *.vasp "
            "*.cdxml *.cdx *.molden *.cube *.gbw *.hess *.log *.txt);;所有文件 (*)")
        if paths:
            self.open_files(paths)

    def _add_file_tab(self, path: str) -> int | None:
        """为文件创建（或定位已有）标签页，不立即触发载入，供批量拖入与单文件打开复用。"""
        kind = sniff.sniff(path)
        if kind == sniff.KIND_UNKNOWN:
            self.lbl_status.setText(f"无法识别文件类型：{os.path.basename(path)}")
            return None

        key = os.path.abspath(path)
        for i, doc in enumerate(self._docs):
            if doc["path"] == key:
                return i

        doc = {"path": key, "kind": kind, "title": os.path.basename(path),
               "orbital_win": None, "frame_idx": 0, "vib_offsets": {}}
        self._docs.append(doc)
        return self._add_chrome_tab(doc["title"], key)

    def open_file(self, path: str):
        # 编辑模式下打开新文件：先退出编辑（编辑结果已回写当前文档），再打开
        if getattr(self, "_editing", False):
            self._exit_edit_mode()
        idx = self._add_file_tab(path)
        if idx is None:
            return
        self._refresh_document_tab_names()
        self._tab_strip.show()
        doc = self._docs[idx]
        if idx == self._active:
            if not doc.get("loaded") and not doc.get("loading"):
                self._activate_doc(idx)
            return
        # 切到新标签会触发 _on_tab_changed → 加载
        self._tabbar.setCurrentIndex(idx)
        if self._active != idx:
            self._on_tab_changed(idx)

    def _add_chrome_tab(self, title: str, tooltip: str) -> int:
        """向顶部 Chrome 标签栏添加一页，并挂载清晰可见的 × 关闭按钮。"""
        idx = self._tabbar.addTab(title)
        self._tabbar.setTabToolTip(idx, tooltip)
        btn = QPushButton("×")
        btn.setFixedSize(16, 16)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("关闭此标签页")
        btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {TXT_DIM}; border: none;"
            " border-radius: 8px; font-size: 12px; font-weight: 600; padding: 0px 0px 1px 0px; }"
            " QPushButton:hover { background: #E2E8F0; color: #DC2626; }")

        def _on_close(_checked=False, b=btn):
            for ti in range(self._tabbar.count()):
                if self._tabbar.tabButton(ti, QTabBar.RightSide) is b:
                    self._close_doc(ti)
                    return

        btn.clicked.connect(_on_close)
        self._tabbar.setTabButton(idx, QTabBar.RightSide, btn)
        return idx

    def _doc_by_path(self, path: str) -> dict | None:
        if not path:
            idx = getattr(self, "_active", -1)
            if 0 <= idx < len(self._docs):
                return self._docs[idx]
            return None
        key = os.path.abspath(path)
        for d in self._docs:
            if d["path"] == key:
                return d
        return None

    def _refresh_document_tab_names(self) -> None:
        from pathlib import Path

        groups = {}
        for idx, doc in enumerate(self._docs):
            groups.setdefault(doc["title"].casefold(), []).append((idx, doc))
        for group in groups.values():
            def context(doc):
                parts = Path(doc["path"]).parent.parts if doc["path"] else ()
                if len(parts) >= 3 and parts[-3].startswith("ORCA_"):
                    molecule, sep, tag = parts[-1].rpartition("_")
                    if sep and len(tag) == 10 and all(c in "0123456789abcdef" for c in tag.lower()):
                        return (*parts[:-2], f"{parts[-2]} {molecule}", tag)
                return parts

            full = [context(doc) for _, doc in group]
            short = [parts[:-1] if len(parts) >= 2 and len(parts[-1]) == 10
                     and all(c in "0123456789abcdef" for c in parts[-1].lower()) else parts
                     for parts in full]
            for (idx, doc), parts, raw in zip(group, short, full):
                title = doc["title"]
                if len(group) > 1 and parts:
                    short_parts = parts
                    parents = short
                    if short.count(parts) > 1:
                        parts, parents = raw, full
                    depth = next((n for n in range(1, len(parts) + 1)
                                  if sum(p[-n:] == parts[-n:] for p in parents) == 1), len(parts))
                    suffix_parts = parts[-depth:]
                    if parts != short_parts and depth == 1:
                        suffix_parts = parts[-2:]
                    suffix = " / ".join(suffix_parts)
                    title = f"{suffix} · {title}"
                self._tabbar.setTabText(idx, title)

    def _save_active_state(self):
        """切换标签前快照当前文档的全部视图/分析状态（不销毁画布/曲线，切回时秒切）。"""
        idx = getattr(self, "_active", -1)
        if not (0 <= idx < len(self._docs)):
            return
        doc = self._docs[idx]
        if not doc.get("loaded"):
            return
        # 暂停正在跑的振动定时器（不清空用户已设的偏移量）
        if getattr(self, "_vib_timer", None) is not None and self._vib_timer.isActive():
            self._vib_timer.stop()
            if self.canvas is not None and getattr(self, "vib_panel", None) is not None:
                self.vib_panel.set_playing(False)
                self._on_vibration_changed()
        doc["frame_idx"] = getattr(self, "_frame_idx", 0)
        doc["frames"] = getattr(self, "_frames", [])
        doc["meta"] = getattr(self, "_meta", {})
        doc["vib_modes"] = getattr(self, "_vib_modes", [])
        doc["vib_base"] = getattr(self, "_vib_base", None)
        doc["vib_active"] = getattr(self, "_vib_active", None)
        doc["vib_signature"] = getattr(self, "_vib_signature", None)
        doc["status_text"] = self.lbl_status.text()
        doc["stats_text"] = self.lbl_stats.text()
        doc["window_title"] = self.windowTitle()
        if getattr(self, "spectra_panel", None) is not None:
            doc["has_spectra"] = not self.spectra_panel.isHidden()
        if getattr(self, "opt_dock", None) is not None:
            doc["has_opt"] = (doc.get("opt_widget") is not None
                              and not self.opt_dock.isHidden())
            if doc["has_opt"]:
                doc["opt_collapsed"] = self.opt_dock._is_collapsed()
                doc["opt_width"] = self.opt_dock.width()
        if getattr(self, "vib_panel", None) is not None:
            try:
                doc["vib_offsets"] = dict(self.vib_panel.offsets)
            except Exception:  # noqa: BLE001
                doc["vib_offsets"] = {}

    def _trim_process_memory(self) -> None:
        """显式处理延迟销毁的 Qt/OpenGL 对象，触发 GC 并向操作系统归还空闲内存。"""
        try:
            from PySide6.QtCore import QEvent
            QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        except Exception:  # noqa: BLE001
            swallowed("app.main._trim_process_memory")
        gc.collect()
        gc.collect()
        if sys.platform == "win32" and os.environ.get("ORCAVIEW_TRIM_WORKING_SET"):
            # 换出整个工作集会让下一次交互明显卡顿，仅在显式开启时执行
            try:
                import ctypes
                ctypes.windll.kernel32.SetProcessWorkingSetSize(-1, -1, -1)
            except Exception:  # noqa: BLE001
                swallowed("app.main._trim_process_memory")

    def _dispose_doc_widgets(self, doc: dict) -> None:
        """关闭标签页时彻底释放该页的 3D 画布 / 轨道缓存 / 数据面板 / 能量曲线，避免内存泄漏。"""
        if getattr(self, "_v2_priority_panel", None) is not None and hasattr(self._v2_priority_panel, "dispose_owner"):
            try:
                self._v2_priority_panel.dispose_owner(id(doc))
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        win = doc.get("orbital_win")
        if win is not None:
            try:
                win.close()
                win.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        orb_p = doc.get("orbital_panel")
        if orb_p is not None:
            sub = getattr(self, "_orbital_sub_sidebar", None)
            if sub is not None and sub.widget() is getattr(orb_p, "advanced_widget", None):
                sub.detach(self._workspace)
            try:
                orb_p.stop_background()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
            if getattr(self, "_v2_priority_panel", None) is not None:
                idx_m = self._v2_priority_panel.tabs.indexOf(orb_p)
                if idx_m >= 0:
                    self._v2_priority_panel.tabs.removeTab(idx_m)
            try:
                orb_p.setParent(None)
                orb_p.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        group_dock = doc.pop("group_dock", None)
        if group_dock is not None:
            doc.pop("view_groups")._closed = True
            if hasattr(group_dock, "detach"):
                group_dock.detach(None)
            else:
                group_dock.hide()
                self._workspace.removeDockWidget(group_dock)
            group_dock.deleteLater()
        canvas = doc.get("canvas")
        if canvas is not None:
            for card in list(getattr(self, "_structure_panels", {}).values()):
                if getattr(card, "_host", None) is getattr(canvas, "native", None) and hasattr(card, "detach"):
                    card.detach(self._workspace)
            try:
                if hasattr(canvas, "dispose"):
                    canvas.dispose()
                else:
                    canvas.set_surface(None)
                    canvas.close()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        holder = doc.get("holder")
        if holder is not None and self._canvas_stack is not None:
            try:
                self._canvas_stack.removeWidget(holder)
                holder.setParent(None)
                holder.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        bundle = doc.get("spectra_bundle")
        if bundle is not None:
            if getattr(self, "_v2_priority_panel", None) is not None:
                for tid in ("vib", "nmr", "raman", "uvvis"):
                    w_tab = bundle.get({"vib": "vib_panel", "nmr": "nmr_table",
                                        "raman": "raman_table", "uvvis": "uv_table"}[tid])
                    if w_tab is not None:
                        idx_t = self._v2_priority_panel.tabs.indexOf(w_tab)
                        if idx_t >= 0:
                            self._v2_priority_panel.tabs.removeTab(idx_t)
            if getattr(self, "_spectra_stack", None) is not None:
                try:
                    self._spectra_stack.removeWidget(bundle["body"])
                    bundle["body"].setParent(None)
                    bundle["body"].deleteLater()
                except Exception:  # noqa: BLE001
                    swallowed("app.main._dispose_doc_widgets")
            for k in ("vib_panel", "nmr_table", "raman_table", "uv_table", "thermo_table"):
                w_sub = bundle.get(k)
                if w_sub is not None:
                    try:
                        w_sub.setParent(None)
                        w_sub.deleteLater()
                    except Exception:  # noqa: BLE001
                        swallowed("app.main._dispose_doc_widgets")
            bundle.clear()
        opt_w = doc.get("opt_widget")
        if opt_w is not None:
            if getattr(self, "_v2_priority_panel", None) is not None:
                idx_o = self._v2_priority_panel.tabs.indexOf(opt_w)
                if idx_o >= 0:
                    self._v2_priority_panel.tabs.removeTab(idx_o)
            try:
                opt_w.setParent(None)
                opt_w.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        ov_w = doc.get("_overview_widget")
        if ov_w is not None:
            if getattr(self, "_v2_priority_panel", None) is not None:
                idx_ov = self._v2_priority_panel.tabs.indexOf(ov_w)
                if idx_ov >= 0:
                    self._v2_priority_panel.tabs.removeTab(idx_ov)
            if getattr(self, "_overview_widget", None) is ov_w:
                self._overview_widget = None
            try:
                ov_w.setParent(None)
                ov_w.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        # 断开文档字典全部强引用（含 meta / frames / vib_modes / load_result）
        doc.clear()

    def _on_tab_changed(self, idx: int):
        if idx < 0 or idx >= len(self._docs) or idx == self._active:
            return
        if getattr(self, "_editing", False):
            self._exit_edit_mode()
        self._save_active_state()
        self._active = idx
        self._activate_doc(idx)

    def _on_tab_moved(self, source: int, destination: int):
        active = self._doc_by_path(None)
        self._docs.insert(destination, self._docs.pop(source))
        if active is not None:
            self._active = next(i for i, doc in enumerate(self._docs) if doc is active)

    def _close_doc(self, idx: int):
        if not self._confirm_unsaved(doc_idx=idx):
            return
        if idx == getattr(self, "_active", -1) and getattr(self, "_editing", False):
            self._exit_edit_mode()
        active = self._doc_by_path(None)
        closing_active = 0 <= idx < len(self._docs) and self._docs[idx] is active
        if closing_active:
            self._close_structure_panels()
        if closing_active and getattr(self, "frame_dot_strip", None) is not None:
            self.frame_dot_strip.pause()
        if 0 <= idx < len(self._docs):
            doc = self._docs.pop(idx)
            self._dispose_doc_widgets(doc)
        self._tabbar.blockSignals(True)
        self._tabbar.removeTab(idx)
        self._refresh_document_tab_names()
        self._check_composite_thermo_pairs()
        if self._docs:
            new_idx = (min(idx, len(self._docs) - 1) if closing_active else
                       next(i for i, item in enumerate(self._docs) if item is active))
            self._tabbar.setCurrentIndex(new_idx)
            self._tabbar.blockSignals(False)
            self._active = new_idx
            if closing_active:
                self._activate_doc(new_idx)
            elif not self._editing:
                self._refresh_v2_priority_panel(self._meta)
        else:
            self._tabbar.blockSignals(False)
            self._hide_loading()
            self._active = -1
            self._tab_strip.hide()
            self._sidebar_dock.hide()
            self._stop_vibration()
            self._clear_opt_widget()
            if getattr(self, "_v2_priority_panel", None) is not None:
                self._v2_priority_panel.clear_tabs()
            if getattr(self, "_v2_priority_dock", None) is not None:
                self._v2_priority_dock.hide()
            if getattr(self, "spectra_panel", None) is not None:
                self.spectra_panel.hide()
            if getattr(self, "frame_bar", None) is not None:
                self.frame_bar.hide()
            self.canvas = None
            self._holder = None
            self.colorbar = None
            self.vib_panel = None
            self.nmr_table = None
            self.raman_table = None
            self.uv_table = None
            self.thermo_table = None
            self._current_path = None
            self._meta = {}
            self._frames = []
            self._vib_modes = []
            self._vib_base = None
            self._vib_active = None
            self._opt_win = None
            self._body_stack.setCurrentWidget(self._page)
            self.setWindowTitle(f"{APP_NAME} {VERSION}")
            self.lbl_status.setText("当前无打开文档")
            self.lbl_stats.setText("")
            if hasattr(self, "lbl_symmetry"):
                self.lbl_symmetry.hide()
        QTimer.singleShot(50, self._trim_process_memory)

    def _hibernate_excess_background_tabs(self, *, active_doc: dict | None = None) -> None:
        """当已打开的三维文档标签数 > 4 时，自动将最久未激活的后台标签页重型二级 VBO 休眠（保留最近 4 页热缓存）。"""
        docs_3d = [d for d in self._docs if d.get("loaded") and d.get("canvas") is not None]
        if len(docs_3d) <= 4:
            return
        inactive = [d for d in docs_3d if d is not active_doc]
        inactive.sort(key=lambda d: int(d.get("_last_active_seq", 0)))
        for old_doc in inactive[:-3]:
            cv = old_doc.get("canvas")
            if cv is not None and hasattr(cv, "hibernate_secondary_buffers"):
                try:
                    cv.hibernate_secondary_buffers()
                except Exception:  # noqa: BLE001
                    swallowed("app.main._hibernate_excess_background_tabs")

    def _activate_doc(self, idx: int):
        if not (0 <= idx < len(self._docs)):
            return
        if getattr(self, "frame_dot_strip", None) is not None:
            self.frame_dot_strip.pause()
        doc = self._docs[idx]
        self._tab_touch_seq = getattr(self, "_tab_touch_seq", 0) + 1
        doc["_last_active_seq"] = self._tab_touch_seq
        self._close_structure_panels()
        self._sidebar.close_results()
        spectrum = getattr(self, "_spectrum_win", None)
        if spectrum is not None and spectrum.isVisible():
            spectrum.hide()
        if self._v2_priority_dock is not None:
            self._v2_priority_dock.hide()
        self._hide_orbital_sub_sidebar(collapse_panel=True)
        if getattr(self, "_v2_priority_panel", None) is not None and hasattr(self._v2_priority_panel, "set_owner"):
            self._v2_priority_panel.set_owner(id(doc))
        appearance_dialog = getattr(self, "_appearance_dlg", None)
        if appearance_dialog is not None:
            appearance_dialog.close()
        self._hide_loading()

        # ---- 缓存切换快路径：该标签页已缓存 GPU 画布/数据/曲线/轨道面板，直接切栈 ----
        if doc.get("loaded") and doc["kind"] != sniff.KIND_CUBE:
            if hasattr(self, "_sync_results_spinner"):
                self._sync_results_spinner(doc)
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            if self.canvas is not None and hasattr(self.canvas, "restore_secondary_buffers"):
                self.canvas.restore_secondary_buffers()
            self._hibernate_excess_background_tabs(active_doc=doc)
            self._current_path = doc["path"] or None
            self._meta = doc.get("meta") or {}
            self._frames = doc.get("frames") or []
            frame_idx = int(doc.get("frame_idx", 0))
            self._vib_modes = doc.get("vib_modes") or []
            self._vib_base = doc.get("vib_base")
            self._vib_active = doc.get("vib_active")
            self._vib_signature = doc.get("vib_signature")
            self._opt_win = doc.get("opt_widget")
            self._set_frames(self._frames)
            if self._frames:
                self._frame_idx = min(frame_idx, len(self._frames) - 1)
                self._update_frame_label()
            if getattr(self, "spectra_panel", None) is not None:
                self.spectra_panel.hide()
            self._refresh_v2_priority_panel(self._meta, doc=doc)
            self.lbl_status.setText(doc.get("status_text") or doc["title"])
            self.lbl_stats.setText(doc.get("stats_text") or "")
            self.setWindowTitle(doc.get("window_title") or f"{APP_NAME} — {doc['title']}")
            if self.canvas is not None:
                from core.atom_groups import frozen_atom_indices
                self.canvas.set_frozen_atoms(
                    frozen_atom_indices(doc.get("atom_groups"), len(self.canvas.symbols))
                )
            if doc["kind"] == "blank" and not (self.canvas and len(self.canvas.symbols)):
                self._enter_edit_mode()
            return

        if doc["kind"] == "blank":
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            self._stop_vibration()
            self._clear_opt_widget()
            if getattr(self, "_v2_priority_panel", None) is not None:
                self._v2_priority_panel.clear_tabs()
            if getattr(self, "_v2_priority_dock", None) is not None:
                self._v2_priority_dock.hide()
            if getattr(self, "spectra_panel", None) is not None:
                self.spectra_panel.hide()
            self._current_path = None
            self._meta = {}
            self._frames = []
            self._vib_modes = []
            self._set_frames([])
            self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
            self.canvas.load_structure([], np.zeros((0, 3)), self._quality)
            self._set_header("")
            doc["loaded"] = True
            doc["has_spectra"] = False
            doc["has_opt"] = False
            doc["status_text"] = doc["title"]
            doc["stats_text"] = ""
            doc["window_title"] = self.windowTitle()
            self._enter_edit_mode()
            return
        if doc["kind"] == "pasted":
            if "pasted_result" in doc:
                finish, result, error = doc.pop("pasted_result")
                finish(result, error)
                return
            if doc.get("loading"):
                self._on_v2_progress(
                    doc.get("_progress_pct", 15),
                    doc.get("_progress_stage") or tr("正在解析并生成三维分子构象…"),
                    owner_doc=doc,
                )
            return
        path = doc["path"]
        if doc["kind"] == sniff.KIND_MOLDEN:
            path = doc.get("molden_path", path)
            if "molden_result" in doc:
                finish, result, error = doc.pop("molden_result")
                finish(result, error)
                return
            if doc.get("loading"):
                self._on_v2_progress(
                    doc.get("_progress_pct", 3),
                    doc.get("_progress_stage") or f"正在解析轨道文件 {doc['title']} …",
                    owner_doc=doc,
                )
                return
            doc["loading"] = True
            doc["_file_sig"] = self._file_signature(doc.get("path"))
            self._on_v2_progress(3, f"正在解析轨道文件 {doc['title']} …", owner_doc=doc)
            from modules.orbital_viewer.molden import parse_molden
            from modules.structure_viewer.viewer import precompute_structure_buffers

            quality_snap = settings.get("mesh_quality", "high")
            app_snap = settings.get("appearance", {})
            app_snap = dict(app_snap) if isinstance(app_snap, dict) else {}

            def _load_molden(p):
                parsed = parse_molden(
                    p,
                    progress=lambda pct, st: self._emit_v2_progress(min(84, pct), st, doc=doc),
                )
                self._emit_v2_progress(88, f"正在构建分子三维结构网格（{len(parsed.atoms)} 原子）…", doc=doc)
                pre = precompute_structure_buffers(parsed.symbols, parsed.coords, quality_snap, app_snap)
                self._emit_v2_progress(97, "正在准备分子轨道面板…", doc=doc)
                return parsed, pre

            def _molden_done(res, err):
                doc["loading"] = False
                if not any(item is doc for item in self._docs):
                    self._sync_v2_progress_visibility()
                    return
                if self._doc_by_path(None) is not doc:
                    doc["molden_result"] = (_molden_done, res, err)
                    self._sync_v2_progress_visibility()
                    return
                if err is not None or res is None:
                    self._sync_v2_progress_visibility()
                    self.lbl_status.setText(f"轨道文件解析失败：{err}")
                    return
                parsed, pre = res
                settings.set("last_dir", os.path.dirname(path))
                if self._workspace is None:
                    self._build_view()
                self._body_stack.setCurrentWidget(self._workspace)
                self._ensure_doc_views(doc)
                self._current_path = doc["path"]
                self._meta = {}
                self._frames = []
                self._vib_modes = []
                self._set_frames([])
                self._show_spectra({})
                self._clear_opt_widget()

                self._quality = quality_snap
                self.canvas.set_surface_context(source_path=path, charges=None)
                self.canvas.load_structure(parsed.symbols, parsed.coords, quality_snap, precomputed=pre)
                self._restore_reload_camera(doc)
                # 等待三维画布首帧真正绘出后再收起加载遮罩，消除大分子 .molden 切入时的短暂白屏与闪烁
                self._reveal_after_first_frame(self.canvas)
                self.panel.set_quality(quality_snap)
                self.panel.set_elements(parsed.symbols)
                self.panel.show_selection("")

                counts: dict[str, int] = {}
                for s in parsed.symbols:
                    counts[s] = counts.get(s, 0) + 1
                formula = hill_formula(counts)
                self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
                self._set_header(formula, n_atoms=len(parsed.symbols), n_faces=self.canvas.face_count)
                self.lbl_status.setText(
                    f"{doc['title']} · {len(parsed.atoms)} 原子 · {len(parsed.orbitals)} 条分子轨道"
                )
                self._attach_orbital_panel(doc, path, parsed, select_tab=False)
                doc["loaded"] = True
                self._save_active_state()

            run_in_background(_load_molden, (path,), on_done=_molden_done)
            return

        if doc["kind"] == sniff.KIND_CUBE:
            win = doc.get("orbital_win")
            if win is not None:
                try:
                    win.show()
                    win.raise_()
                except Exception:  # noqa: BLE001
                    win = None
            if win is None:
                if doc.get("loading"):
                    self._show_loading(
                        doc.get("_progress_stage") or f"正在解析格点文件 {doc['title']} …",
                        pct=doc.get("_progress_pct", 8),
                        doc=doc,
                    )
                    return
                doc["loading"] = True
                cube_sig = self._file_signature(path)
                self._show_loading(f"正在解析格点文件 {doc['title']} …", doc=doc)
                from modules.density_viewer import open_window as open_cube, parse_cube

                def _load_cube(p):
                    self._emit_v2_progress(25, f"读取三维格点数据：{os.path.basename(p)}", doc=doc)
                    c = parse_cube(p)
                    self._emit_v2_progress(95, "准备 ESP 静电势等值面…", doc=doc)
                    return c

                def _cube_done(cube_obj, err):
                    doc["loading"] = False
                    self._sync_v2_progress_visibility()
                    if not any(item is doc for item in self._docs):
                        return   # 标签已关闭：不再弹出孤立的 ESP 窗口
                    if err is not None or cube_obj is None:
                        self.lbl_status.setText(f"cube 解析失败：{err}")
                        return
                    w = open_cube(path, parent=None, cube=cube_obj)
                    doc["orbital_win"] = w
                    doc["_file_sig"] = cube_sig
                    self._track_child_window(w, delete_on_close=True)
                    self.lbl_status.setText(f"已打开 ESP 表面：{doc['title']}")

                run_in_background(_load_cube, (path,), on_done=_cube_done)
                return
            self.lbl_status.setText(f"已打开 ESP 表面：{doc['title']}")
            return

        if doc["kind"] == sniff.KIND_GBW:
            # 拖入 .gbw → 检测或自动弹窗引导选择 ORCA 目录 → orca_2mkl 转 molden → 在当前标签原位加载分子与轨道
            if doc.get("loading"):
                self._on_v2_progress(
                    doc.get("_progress_pct", 15),
                    doc.get("_progress_stage") or f"正在调用 orca_2mkl 转换 {doc['title']} …",
                    owner_doc=doc,
                )
                return
            # 若同目录已有同名 .molden / .molden.input 且新于 .gbw，直接原位载入避免重复转换
            from pathlib import Path as _P
            gbw_p = _P(path)
            existing_m = None
            for cand in (gbw_p.with_suffix(".molden"), _P(str(gbw_p.with_suffix("")) + ".molden.input")):
                if cand.is_file() and cand.stat().st_mtime >= gbw_p.stat().st_mtime - 1.0:
                    existing_m = str(cand)
                    break
            if existing_m:
                doc["kind"] = sniff.KIND_MOLDEN
                doc["molden_path"] = os.path.abspath(existing_m)
                self._activate_doc(idx)
                return

            orca_dir = self._ensure_orca_dir(
                require_2mkl=True, reason=f"转换波函数文件 {doc['title']}"
            )
            if not orca_dir:
                self.lbl_status.setText("已取消 GBW 转换：未指定 ORCA 安装目录")
                return

            doc["loading"] = True
            self._on_v2_progress(15, f"正在调用 orca_2mkl 转换 {doc['title']} …", owner_doc=doc)
            from modules.job_runner.runner import run_orca_2mkl

            def _gbw_convert(p, od):
                return run_orca_2mkl(p, orca_dir=od, molden_mode="molden")

            def _gbw_ready(molden_path, err):
                doc["loading"] = False
                if not any(item is doc for item in self._docs):
                    self._sync_v2_progress_visibility()
                    return
                active = self._doc_by_path(None) is doc
                if err is not None or not molden_path or not os.path.isfile(molden_path):
                    self._sync_v2_progress_visibility()
                    if active:
                        self.lbl_status.setText(
                            f"GBW 转换 Molden 失败：{err or 'orca_2mkl 未生成输出文件，请检查 .gbw 是否完整'}"
                        )
                    return
                doc["kind"] = sniff.KIND_MOLDEN
                doc["molden_path"] = os.path.abspath(molden_path)
                if active:
                    self._activate_doc(self._active)
                else:
                    self._sync_v2_progress_visibility()

            run_in_background(_gbw_convert, (path, orca_dir), on_done=_gbw_ready)
            return

        self._current_path = None
        self.canvas = None
        self._meta = {}
        self._frames = []
        self._vib_modes = []
        self._vib_active = None
        self.lbl_stats.clear()
        self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
        self._body_stack.setCurrentWidget(self._page)
        self.lbl_status.setText(f"载入中：{doc['title']}")
        if "load_result" in doc:
            ready, result, error = doc.pop("load_result")
            ready(path, result, error)
            return
        if doc.get("preview_loaded") and doc.get("loading_results"):
            if "preview_pending" in doc:
                prev_data = doc.pop("preview_pending")
                self._out_preview_ready(path, prev_data, doc)
                return
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            self._current_path = path
            self._meta = doc.get("meta") or {}
            self.lbl_status.setText(doc.get("status_text") or tr("正在加载计算结果…"))
            self.lbl_stats.setText(doc.get("stats_text") or "")
            self.setWindowTitle(doc.get("window_title") or f"{APP_NAME} — {doc['title']}")
            if hasattr(self, "_sync_results_spinner"):
                self._sync_results_spinner(doc)
            return
        if doc.get("loading"):
            self._show_loading(
                doc.get("_progress_stage") or f"正在载入 {doc['title']} …",
                pct=doc.get("_progress_pct", 8),
                doc=doc,
            )
            return
        doc["loading"] = True
        doc["preview_loaded"] = False
        doc["loading_results"] = False
        doc.pop("_preview_geom_sig", None)
        doc.pop("_preview_rendered", None)
        doc.pop("preview_pending", None)
        load_gen = int(doc.get("_load_gen", 0)) + 1
        doc["_load_gen"] = load_gen
        doc["_file_sig"] = self._file_signature(doc.get("path"))
        self._show_loading(f"正在载入 {doc['title']} …", doc=doc)

        quality_snap = settings.get("mesh_quality", "high")
        app_snap = settings.get("appearance", {})
        app_snap = dict(app_snap) if isinstance(app_snap, dict) else {}

        if doc["kind"] == sniff.KIND_ORCA_OUT:
            def _peek_loader(p):
                import parsing
                preview = parsing.quick_peek_orca_out(p)
                if isinstance(preview, dict) and preview.get("geometry"):
                    from modules.structure_viewer.viewer import precompute_structure_buffers
                    syms = [a["symbol"] for a in preview["geometry"]]
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in preview["geometry"]], dtype=np.float64)
                    preview["_precomputed_mesh"] = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                return preview

            def _full_loader(p, prev_sig):
                import parsing
                data = parsing.parse_file(
                    p, write_json=True, async_write=True,
                    progress=lambda pct, st: self._emit_v2_progress(min(92, pct), st, doc=doc),
                )
                if isinstance(data, dict) and data.get("geometry"):
                    syms = [a["symbol"] for a in data["geometry"]]
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in data["geometry"]], dtype=np.float64)
                    same_geom = (
                        prev_sig is not None
                        and tuple(syms) == prev_sig[0]
                        and crds.shape == prev_sig[1].shape
                        and np.allclose(crds, prev_sig[1], atol=1e-4)
                    )
                    if not same_geom:
                        self._emit_v2_progress(94, tr("正在构建分子三维结构网格…"), doc=doc)
                        from modules.structure_viewer.viewer import precompute_structure_buffers
                        data["_precomputed_mesh"] = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                    self._emit_v2_progress(98, tr("正在整理分析结果…"), doc=doc)
                return data

            def _full_done(result, error):
                if doc.get("_load_gen") != load_gen:
                    return
                doc["loading"] = False
                doc["loading_results"] = False
                doc.pop("preview_pending", None)
                if not any(item is doc for item in self._docs):
                    self._sync_v2_progress_visibility()
                    return
                if self._doc_by_path(None) is doc:
                    self._out_ready(path, result, error)
                else:
                    doc["load_result"] = (self._out_ready, result, error)
                    self._sync_v2_progress_visibility()

            def _peek_done(preview, _perr):
                if doc.get("_load_gen") != load_gen or not any(item is doc for item in self._docs):
                    self._sync_v2_progress_visibility()
                    return
                prev_sig = None
                if isinstance(preview, dict) and preview.get("geometry"):
                    syms = tuple(a["symbol"] for a in preview["geometry"])
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in preview["geometry"]], dtype=np.float64)
                    prev_sig = (syms, crds)
                    doc["loading"] = False
                    doc["preview_loaded"] = True
                    doc["loading_results"] = True
                    doc["_results_pct"] = 8
                    doc["_results_stage"] = tr("正在解析优化曲线与计算详情…")
                    doc["_preview_geom_sig"] = prev_sig
                    if self._doc_by_path(None) is doc:
                        self._out_preview_ready(path, preview, doc)
                    else:
                        doc["preview_pending"] = preview
                        self._sync_v2_progress_visibility()
                run_in_background(_full_loader, (path, prev_sig), on_done=_full_done)

            run_in_background(_peek_loader, (path,), on_done=_peek_done)
            return

        if doc["kind"] == sniff.KIND_ORCA_HESS:
            def loader(p):
                import parsing
                data = parsing.parse_file(
                    p, write_json=True, async_write=True,
                    progress=lambda pct, st: self._emit_v2_progress(min(82, pct), st, doc=doc),
                )
                pre = None
                if isinstance(data, dict) and data.get("geometry"):
                    self._emit_v2_progress(86, f"正在构建分子三维结构网格（{len(data['geometry'])} 原子）…", doc=doc)
                    from modules.structure_viewer.viewer import precompute_structure_buffers
                    syms = [a["symbol"] for a in data["geometry"]]
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in data["geometry"]], dtype=np.float64)
                    pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                    data["_precomputed_mesh"] = pre
                    self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return data
            ready = self._out_ready
        elif doc["kind"] == sniff.KIND_ORCA_INP:
            def loader(p):
                self._emit_v2_progress(35, f"解析 ORCA 输入文件：{os.path.basename(p)}", doc=doc)
                from modules.structure_viewer.io import _read_text, load as load_structure, read_orca_inp_meta
                from modules.structure_viewer.viewer import precompute_structure_buffers
                struct = load_structure(p)
                meta = read_orca_inp_meta(_read_text(p))
                self._emit_v2_progress(75, f"正在构建分子三维结构网格（{len(struct.atoms)} 原子）…", doc=doc)
                syms = [a.symbol for a in struct.atoms]
                crds = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
                pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return struct, meta, pre
            ready = self._inp_ready
        elif doc["kind"] == sniff.KIND_STRUCTURE_2D:
            def loader(p):
                self._emit_v2_progress(25, f"转换二维结构为三维构象：{os.path.basename(p)}", doc=doc)
                from modules.structure_editor.structure2d import import_2d
                from modules.structure_viewer.model import Atom, Structure
                from modules.structure_viewer.viewer import precompute_structure_buffers
                ed_struct, _mol2d = import_2d(Path(p).read_bytes(), filename=p)
                struct = Structure([Atom(a.symbol, float(a.x), float(a.y), float(a.z)) for a in ed_struct.atoms])
                self._emit_v2_progress(78, f"正在构建分子三维结构网格（{len(struct.atoms)} 原子）…", doc=doc)
                syms = [a.symbol for a in struct.atoms]
                crds = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
                pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return struct, pre, []
            ready = self._structure_ready
        else:
            def loader(p):
                self._emit_v2_progress(35, f"读取结构文件：{os.path.basename(p)}", doc=doc)
                from modules.structure_viewer.io import load as load_structure
                from modules.structure_viewer.viewer import precompute_structure_buffers
                from parsing.structure_formats import parse_structure_file
                struct = load_structure(p)
                xyz_frames = []
                try:
                    frs = parse_structure_file(p).get("frames") or []
                    if len(frs) > 1:
                        xyz_frames = frs
                except Exception:  # noqa: BLE001
                    xyz_frames = []
                self._emit_v2_progress(75, f"正在构建分子三维结构网格（{len(struct.atoms)} 原子）…", doc=doc)
                syms = [a.symbol for a in struct.atoms]
                crds = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
                pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return struct, pre, xyz_frames
            ready = self._structure_ready

        def loaded(result, error):
            doc["loading"] = False
            if not any(item is doc for item in self._docs):
                self._sync_v2_progress_visibility()
                return
            if self._doc_by_path(None) is doc:
                ready(path, result, error)
            else:
                doc["load_result"] = (ready, result, error)
                self._sync_v2_progress_visibility()

        run_in_background(loader, (path,), on_done=loaded)

    def _out_preview_ready(self, path: str, preview: dict, doc: dict | None = None) -> None:
        """阶段 1（秒开分子）：立即渲染三维分子并撤去全屏遮罩，右侧结果区转圈加载完整分析结果。"""
        if not preview or not preview.get("geometry"):
            return
        settings.set("last_dir", os.path.dirname(path))
        self._current_path = path
        self._meta = preview
        self._vib_base = None
        self._vib_active = None
        self._frames = []

        symbols = [a["symbol"] for a in preview["geometry"]]
        coords = np.array([[a["x"], a["y"], a["z"]] for a in preview["geometry"]], dtype=np.float64)

        if self._workspace is None:
            self._build_view()
        self._body_stack.setCurrentWidget(self._workspace)
        self._set_frames([])
        self._clear_opt_widget()
        if getattr(self, "_v2_priority_panel", None) is not None:
            self._v2_priority_panel.clear_tabs()
        if doc is None:
            doc = self._doc_by_path(path)
        if doc is not None:
            self._ensure_doc_views(doc)
        precomputed = preview.pop("_precomputed_mesh", None)
        quality = settings.get("mesh_quality", "high")
        self._quality = quality
        self.canvas.set_surface_context(source_path=path, charges=None)
        self.canvas.load_structure(symbols, coords, quality, precomputed=precomputed)
        self.panel.set_quality(quality)
        self.panel.set_elements(symbols)
        self.panel.show_selection("")
        self._restore_reload_camera(doc)

        counts: dict[str, int] = {}
        for s in symbols:
            counts[s] = counts.get(s, 0) + 1
        formula = hill_formula(counts)
        e = preview.get("final_energy")
        energy_txt = f"E = {e:.8f} Eh" if e is not None else ""
        self._set_header(
            formula, preview.get("charge"), preview.get("multiplicity"), energy_txt,
            n_atoms=len(symbols),
        )
        ver = preview.get("orca_version") or "?"
        self.setWindowTitle(f"{APP_NAME} — {os.path.basename(path)}")
        self.lbl_status.setText(
            f"{os.path.basename(path)} · ORCA {ver} · {tr('正在加载计算结果…')}"
        )
        if doc is not None:
            doc["_preview_rendered"] = True
            doc["meta"] = preview
            doc["status_text"] = self.lbl_status.text()
            doc["stats_text"] = self.lbl_stats.text()
            doc["window_title"] = self.windowTitle()

        if hasattr(self, "_refresh_v2_priority_panel"):
            self._refresh_v2_priority_panel(preview, doc=doc)
        if hasattr(self, "_sync_results_spinner"):
            self._sync_results_spinner(doc)
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        self._reveal_after_first_frame(self.canvas)

    def _out_ready(self, path, data, err):
        """.out 路线：中间 JSON -> 渲染（geometry 字段）。"""
        doc = self._doc_by_path(path)
        if doc is not None:
            doc["loading_results"] = False
        if hasattr(self, "_sync_results_spinner"):
            self._sync_results_spinner(doc)
        if err is not None or not data or not data.get("geometry"):
            self._hide_loading()
            self.lbl_status.setText(
                f"解析失败：{err or '输出文件中没有几何块'}")
            return
        settings.set("last_dir", os.path.dirname(path))
        self._current_path = path
        self._meta = data
        self._vib_base = None
        self._vib_active = None
        self._update_memory()

        symbols = [a["symbol"] for a in data["geometry"]]
        coords = np.array([[a["x"], a["y"], a["z"]] for a in data["geometry"]])

        if self._workspace is None:
            self._build_view()
        self._body_stack.setCurrentWidget(self._workspace)
        if doc is not None:
            self._ensure_doc_views(doc)
        precomputed = data.pop("_precomputed_mesh", None)
        quality = settings.get("mesh_quality", "high")
        self._quality = quality
        self.canvas.set_surface_context(source_path=path, charges=data.get("charges"))
        prev_sig = doc.get("_preview_geom_sig") if doc is not None else None
        skip_mesh_reload = bool(
            doc is not None
            and doc.get("_preview_rendered")
            and prev_sig is not None
            and tuple(symbols) == prev_sig[0]
            and coords.shape == prev_sig[1].shape
            and np.allclose(coords, prev_sig[1], atol=1e-4)
        )
        if not skip_mesh_reload:
            self.canvas.load_structure(symbols, coords, quality, precomputed=precomputed)
            self.panel.set_quality(quality)
            self.panel.set_elements(symbols)
            self.panel.show_selection("")
        if doc is not None:
            doc.pop("_preview_geom_sig", None)
            doc.pop("_preview_rendered", None)

        counts = {}
        for s in symbols:
            counts[s] = counts.get(s, 0) + 1
        formula = hill_formula(counts)

        # 帧导航（多帧分子：优化轨迹 / IRC / 扫描 / 频率位移）
        frames = data.get("frames") or []
        for f in frames:
            f.setdefault("energy", None)
        self._set_frames(frames)
        pending_step = None
        if doc is not None:
            pending_step = doc.pop("_pending_monitor_step", None)
        pending_map = getattr(self, "_pending_monitor_steps", None)
        if pending_map:
            popped = pending_map.pop(self._same_file_key(path), None)
            if pending_step is None:
                pending_step = popped
        if frames:
            target_f = (
                self._resolve_opt_step_frame(frames, int(pending_step))
                if pending_step is not None
                else None
            )
            if target_f is not None:
                self._frame_idx = -1
                self._goto_frame(target_f)
            else:
                self._frame_idx = len(frames) - 1
                self._update_frame_label()
                if pending_step is not None and doc is not None:
                    doc["_pending_path_step"] = int(pending_step)

        # 光谱面板（NMR 位移 / 振动频率）
        self._show_spectra(data)

        self.setWindowTitle(f"{APP_NAME} — {os.path.basename(path)}")

        # 底部信息条：分子式 / 电荷 / 多重度 / route / E / 收敛 / 原子 / 面（能量放回底栏）
        e = data.get("final_energy")
        energy_txt = f"最终 E = {e:.8f} Eh" if e is not None else ""
        conv = "已收敛" if data.get("converged") else ""
        extra = " · ".join(x for x in [energy_txt, conv] if x)
        self._set_header(formula, data.get("charge"), data.get("multiplicity"), extra,
                         n_atoms=len(symbols))

        ver = data.get("orca_version") or "?"
        task = data.get("task") or "?"
        self.lbl_status.setText(
            f"{os.path.basename(path)} · ORCA {ver} · {task}")
        # opt / TS / IRC / SCAN / NEB 任务：自动弹出能量曲线；非此类任务则清空隐藏旧曲线避免残留
        if (data.get("is_opt") or data.get("is_ts") or data.get("is_irc")
                or data.get("is_scan") or data.get("is_neb")):
            self._open_optviewer(path)
        else:
            self._clear_opt_widget()

        self._restore_doc_state(path)
        # 该文档若被编辑过，用编辑结果覆盖刚重载的原始几何（切标签回来不丢编辑）
        self._apply_edited_doc(path)
        if doc is not None:
            doc["loaded"] = True
            self._save_active_state()
        self._check_composite_thermo_pairs()
        self._refresh_v2_priority_panel(self._meta)
        self._restore_reload_camera(doc)
        if getattr(self, "_v2_overlay", None) is not None and not self._v2_overlay.isHidden():
            self._v2_overlay.raise_()
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        # 等三维画布真正完成首帧绘制后再收起加载遮罩，彻底消除「上传 GPU 渲染」后的白屏空窗
        self._reveal_after_first_frame(self.canvas)

    def _inp_ready(self, path, result, err):
        """ORCA .inp 输入文件路线：解析几何 + route/电荷/多重度。"""
        if err is not None or not result:
            self._hide_loading()
            self.lbl_status.setText(f"解析失败：{err or '无法解析输入文件'}")
            return
        if len(result) == 3:
            struct, meta, precomputed = result
        else:
            struct, meta = result
            precomputed = None
        self._structure_ready(path, (struct, precomputed), None)
        self._meta = dict(meta or {})
        counts = {}
        for a in struct.atoms:
            counts[a.symbol] = counts.get(a.symbol, 0) + 1
        formula = hill_formula(counts)
        self._set_header(
            formula,
            self._meta.get("charge"),
            self._meta.get("multiplicity"),
            self._meta.get("route") or "",
            n_atoms=len(struct.atoms),
        )
        self.lbl_status.setText(f"{os.path.basename(path)} · ORCA 输入")
        doc = self._doc_by_path(path)
        if doc is not None:
            doc["loaded"] = True
            self._save_active_state()
        self._refresh_v2_priority_panel(self._meta)
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        self._reveal_after_first_frame(self.canvas)

    def _structure_ready(self, path, struct, err):
        if err is not None:
            self._hide_loading()
            self.lbl_status.setText(f"解析失败：{err}")
            return
        settings.set("last_dir", os.path.dirname(path))
        self._current_path = path
        self._meta = {}
        self._vib_base = None
        self._vib_active = None
        self._update_memory()

        xyz_frames = []
        if isinstance(struct, tuple):
            if len(struct) == 3:
                struct, precomputed, xyz_frames = struct
            elif len(struct) == 2:
                struct, precomputed = struct
            else:
                precomputed = None
        else:
            precomputed = None
        symbols = [a.symbol for a in struct.atoms]
        coords = np.array([[a.x, a.y, a.z] for a in struct.atoms])

        # 首次载入：建立 3D 布局；随后按标签独立画布缓存
        if self._workspace is None:
            self._build_view()
        self._body_stack.setCurrentWidget(self._workspace)
        doc = self._doc_by_path(path)
        if doc is not None:
            self._ensure_doc_views(doc)

        quality = settings.get("mesh_quality", "high")
        self._quality = quality
        self.canvas.set_surface_context(source_path=path, charges=None)
        self.canvas.load_structure(symbols, coords, quality, precomputed=precomputed)
        self.panel.set_quality(quality)
        self.panel.set_elements(symbols)
        self.panel.show_selection("")

        # 单帧或多帧 .xyz 轨迹（多帧默认停留在最后一步）
        counts = {}
        for s in symbols:
            counts[s] = counts.get(s, 0) + 1
        formula = hill_formula(counts)
        for f in xyz_frames:
            f.setdefault("energy", None)
        self._set_frames(xyz_frames)
        if xyz_frames:
            self._frame_idx = len(xyz_frames) - 1
            self._update_frame_label()
        self._show_spectra({})
        self._clear_opt_widget()

        self.setWindowTitle(f"{APP_NAME} — {os.path.basename(path)}")
        self._set_header(formula, n_atoms=len(symbols))
        self.lbl_status.setText(os.path.basename(path))
        self.lbl_stats.setText("")
        # 该文档若被编辑过，用编辑结果覆盖刚重载的原始几何
        self._apply_edited_doc(path)
        if doc is not None:
            doc["loaded"] = True
            self._save_active_state()
        self._refresh_v2_priority_panel(self._meta)
        self._restore_reload_camera(doc)
        if getattr(self, "_v2_overlay", None) is not None and not self._v2_overlay.isHidden():
            self._v2_overlay.raise_()
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        self._reveal_after_first_frame(self.canvas)

    def _restore_doc_state(self, path: str):
        """切换标签后恢复该文档保存的帧位置与振动偏移。"""
        doc = self._doc_by_path(path)
        if not doc:
            return
        if doc.get("frame_idx"):
            try:
                self._goto_frame(int(doc["frame_idx"]))
            except Exception:  # noqa: BLE001
                swallowed("app.main._restore_doc_state")
        offs = doc.get("vib_offsets")
        if offs and getattr(self, "vib_panel", None) is not None \
                and getattr(self, "_vib_modes", None):
            self.vib_panel.offsets = dict(offs)
            self.vib_panel.set_modes(self._vib_modes)
            self._on_vibration_changed()

    # ---------------------------------------------------------------- 3D 视图（嵌套工作区）

    def _build_view(self):
        """构建内嵌工作区 QMainWindow：所有 dock（振动/能量曲线/构建/测量）均位于顶栏与 Chrome 标签栏之下！"""
        if self._workspace is not None:
            return
        ws = QMainWindow()
        ws.setWindowFlags(Qt.Widget)
        ws.setStyleSheet(f"QMainWindow {{ background: {BG}; }}")
        from display.workspace_docks import configure_workspace
        configure_workspace(ws)
        self._workspace = ws

        ws_center = QWidget()
        ws_lay = QVBoxLayout(ws_center)
        ws_lay.setContentsMargins(0, 0, 0, 0)
        ws_lay.setSpacing(0)
        self._ws_layout = ws_lay
        ws.setCentralWidget(ws_center)

        # 顶部信息条已移除（老板要求：信息全放底栏，避免顶部粗体重复占位）
        self.header = QLabel("")

        # 多标签 3D 画布栈：每页独立 GPU 画布，切标签 < 10 ms 秒切且保留视角/选中/隐藏状态
        self._canvas_stack = QStackedWidget()
        ws_lay.addWidget(self._canvas_stack, 1)

        # 帧导航条（多帧分子才显示）
        self._build_frame_bar()
        ws_lay.addWidget(self.frame_bar)

        # 创建每文档数据面板组件池（不作为左侧独立 dock 停靠，全部统一由右侧顶部标签页呈现）
        self._build_spectra_panel()
        self._build_analysis_dock()

        # 右栏默认宽度 = 内容最适宽度
        QTimer.singleShot(0, self._apply_default_dock_widths)

        # 隐藏兼容 panel 对象（按需导入 StructurePanel，降低冷启动耗时）
        from modules.structure_viewer import StructurePanel
        self.panel = StructurePanel()
        self.panel.qualityChanged.connect(self._on_quality)
        self.panel.labelsToggled.connect(self._on_labels)
        self.panel.resetViewRequested.connect(self._on_reset)

        self._body_stack.addWidget(ws)
        self._body_stack.setCurrentWidget(ws)

    def _create_canvas_holder(self):
        """创建一个独立的 3D 画布容器（StructureCanvas + ColorBar），绑定全部主窗口回调。"""
        from vendor.orcaview.colorbar import ColorBar
        holder = QWidget()
        holder.setStyleSheet(f"background: {VIEW_BG};")
        h = QHBoxLayout(holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        from modules.structure_viewer import StructureCanvas
        canvas = StructureCanvas(bg=VIEW_BG)
        h.addWidget(canvas.native, 1)

        colorbar = ColorBar()
        colorbar.clearRequested.connect(self._clear_color)
        colorbar.doubleClicked.connect(self._on_viewport_colorbar_double_clicked)
        colorbar.hide()
        h.addWidget(colorbar)

        canvas.selection_changed = self._on_selection_changed
        canvas.edit_requested = self._enter_edit_mode
        canvas.save_requested = self._save_current_structure
        canvas.appearance_requested = self._open_appearance_dialog
        canvas.settings_requested = lambda: self._open_settings("display")
        canvas.preset_changed_requested = self._on_preset_selected
        canvas.quality_requested = self._on_quality
        canvas.results_menu_requested = self._populate_results_menu
        canvas.export_requested = self._export_view
        canvas.export_svg_requested = self._export_svg
        canvas.export_pdf_requested = self._export_pdf
        canvas.job_submit_requested = self._open_job_submit
        canvas.help_requested = self._open_help_guide
        canvas.surface_status_changed = lambda message: (
            self.lbl_status.setText(message) if self.canvas is canvas else None)

        def _on_surface_colorbar(info, cb=colorbar, cv=canvas):
            if info is None:
                if cv._attr_colors is None:
                    cb.hide()
                return
            from vendor.orcaview.colormap import get_esp_lut
            if len(info) >= 4:
                vmax, title, unit, cmap_key = info[0], info[1], info[2], info[3]
            else:
                vmax, title, unit = info
                cmap_key = "bwr"
            cb.set_data(get_esp_lut(cmap_key), -vmax, vmax, title=title, unit=unit)
            cb.show()

        canvas.surface_colorbar_changed = _on_surface_colorbar
        return holder, canvas, colorbar

    def _ensure_doc_views(self, doc: dict) -> None:
        """为文档分配并切换到其专属的 3D 画布与数据面板（首次创建，后续直接秒切）。"""
        self._sidebar_dock.show()
        if doc.get("holder") is None:
            holder, canvas, colorbar = self._create_canvas_holder()
            self._canvas_stack.addWidget(holder)
            doc["holder"] = holder
            doc["canvas"] = canvas
            doc["colorbar"] = colorbar
        if doc.get("spectra_bundle") is None:
            bundle = self._create_spectra_bundle()
            self._spectra_stack.addWidget(bundle["body"])
            doc["spectra_bundle"] = bundle

        self._holder = doc["holder"]
        self.canvas = doc["canvas"]
        self.colorbar = doc["colorbar"]
        self._canvas_stack.setCurrentWidget(doc["holder"])
        self._refresh_selection_tools()
        self._bind_spectra_bundle(doc["spectra_bundle"])

    def _build_frame_bar(self):
        self.frame_bar = QWidget()
        self.frame_bar.setStyleSheet(
            f"background: {theme.SURFACE}; border-top: 1px solid {BORDER};")
        fl = QHBoxLayout(self.frame_bar)
        fl.setContentsMargins(10, 4, 10, 4)
        fl.setSpacing(6)
        # v2.0 显示模块：底部点线图式帧切换器（点击任意圆点直接跳转对应结构帧）
        from display.frame_strip import FrameDotStrip
        self.frame_dot_strip = FrameDotStrip(self.frame_bar)
        self.frame_dot_strip.frame_selected.connect(
            lambda idx: self._goto_frame(idx, playback=self.frame_dot_strip.is_playing()))
        self.frame_dot_strip.playback_changed.connect(self._on_frame_playback_changed)
        self.btn_prev = self.frame_dot_strip.btn_prev
        self.btn_next = self.frame_dot_strip.btn_next
        self.lbl_frame = self.frame_dot_strip.lbl_info
        fl.addWidget(self.frame_dot_strip, 1)
        self.frame_bar.hide()

    # ---------------------------------------------------------------- 右侧分析 dock

    @staticmethod
    def _attach_collapsible_title(dock: QDockWidget, title: str) -> None:
        """为 QDockWidget 装上统一 48px PanelHeader（仅保留标题与 × 关闭）。"""
        from display.workspace_docks import install_panel_header
        install_panel_header(dock, title)

    def _build_analysis_dock(self):
        """右侧统一单栏结果 dock（所有功能栏均以顶部标签页切换，不上下拆分成折叠板块）。"""
        parent = self._workspace or self
        # 保留隐藏兼容属性，防止外部旧测试或代码访问报错，但绝不作为独立 dock 停靠
        self.results_dock = QDockWidget("结果 / 性质", parent)
        self.results_dock.hide()
        self.top_pane = QWidget()
        self.top_pane_layout = QVBoxLayout(self.top_pane)
        self.top_pane_layout.setContentsMargins(0, 0, 0, 0)
        self.results_dock.setWidget(self.top_pane)

        self.opt_dock = QDockWidget(tr("优化曲线"), parent)
        self.opt_dock.hide()
        self.opt_pane = QWidget()
        self.opt_pane_layout = QVBoxLayout(self.opt_pane)
        self.opt_pane_layout.setContentsMargins(0, 0, 0, 0)
        self._opt_stack = QStackedWidget()
        self.opt_pane_layout.addWidget(self._opt_stack)
        self.opt_dock.setWidget(self.opt_pane)

        self.analysis_dock = self.results_dock
        self.bottom_pane = QWidget()
        self._ensure_v2_priority_dock()

    def _sync_analysis_dock(self):
        """右侧统一结果栏由 PriorityResultPanel 控制显隐，保持旧占位 dock 隐藏。"""
        if getattr(self, "results_dock", None) is not None:
            self.results_dock.hide()
        if getattr(self, "opt_dock", None) is not None:
            self.opt_dock.hide()
        if getattr(self, "_v2_priority_dock", None) is not None and getattr(self, "_v2_priority_panel", None) is not None:
            has_tabs = bool(self._v2_priority_panel.available_tab_ids())
            if not has_tabs:
                self._v2_priority_dock.hide()

    def _apply_default_dock_widths(self):
        """给右侧统一结果 dock 设最适默认宽度（约 380px）。"""
        ws = getattr(self, "_workspace", None)
        if ws is None:
            return
        try:
            dock = getattr(self, "_v2_priority_dock", None)
            if dock is not None and not dock.isHidden():
                ws.resizeDocks([dock], [335], Qt.Horizontal)
        except Exception:  # noqa: BLE001
            swallowed("app.main._apply_default_dock_widths")

    def _size_opt_dock(self, width=None):
        self._ensure_right_dock_width(width or 335)

    @staticmethod
    def _pane_hint(layout, text: str):
        lbl = QLabel(text)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #98A2B3; font-size: 10px; padding: 14px 10px;")
        layout.addWidget(lbl)

    # ---------------------------------------------------------------- 载入进度

    def _build_loading_overlay(self):
        """画面中心「载入中」进度条覆盖层（加载期间显示，避免用户以为卡死）。"""
        if getattr(self, "_loading_overlay", None) is not None:
            return
        host = self._body_stack
        ov = QWidget(host)
        ov.setAttribute(Qt.WA_TransparentForMouseEvents)
        host.installEventFilter(self)
        ov.setObjectName("loadingOverlay")
        ov.setStyleSheet("QWidget#loadingOverlay { background: #F8FAFC; }")
        lay = QVBoxLayout(ov)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(10)
        card = QLabel("载入中…")
        card.setAlignment(Qt.AlignCenter)
        card.setStyleSheet(
            "background:#FFFFFF; border:1px solid #E4E7EC; border-radius:10px;"
            "padding:16px 26px; font-size:14px; font-weight:600; color:#0F172A;")
        lay.addWidget(card, 0, Qt.AlignCenter)
        bar = QProgressBar()
        bar.setRange(0, 0)          # 不确定进度（来回滚动）
        bar.setFixedWidth(200)
        bar.setTextVisible(False)
        lay.addWidget(bar, 0, Qt.AlignCenter)
        ov.hide()
        self._loading_overlay = ov
        self._loading_host = host

    def _show_loading(self, stage: str = "正在载入文件…", pct: int = 8, doc: dict | None = None):
        # 统一复用 v2.0 确定进度遮罩（非阻塞刷新，立即交还 Qt 事件循环，避免拖放/OpenGL 同步重绘卡顿）
        self._on_v2_progress(pct, stage, owner_doc=doc)
        if getattr(self, "_v2_overlay", None) is not None and not self._v2_overlay.isHidden():
            self._v2_overlay.update()

    def eventFilter(self, watched, event):
        if (watched is getattr(self, "_loading_host", None)
                and event.type() == QtCore.QEvent.Resize
                and getattr(self, "_loading_overlay", None) is not None):
            self._loading_overlay.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def _hide_loading(self):
        self._hide_v2_progress()
        if getattr(self, "_loading_overlay", None) is not None:
            self._loading_overlay.hide()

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
        """Ctrl+S / 保存结构：.out 等非直接可写源默认弹保存路径对话框（支持 .inp / .xyz）。"""
        from pathlib import Path as _P
        from PySide6.QtWidgets import QFileDialog
        from modules.structure_editor.io import write_inp, write_xyz
        from modules.structure_editor.model import Atom, Structure

        doc = self._doc_by_path(self._current_path)

        # 编辑模式下保存的是编辑器里的结构
        if getattr(self, "_editing", False) and self._editor_vc is not None:
            try:
                out = self._editor_vc._save(force_dialog=force_dialog)
            except OSError as exc:
                self.lbl_status.setText(f"保存失败：{exc}")
                return None
            if out is not None:
                if doc is not None:
                    doc["dirty"] = False
                    doc["saved_path"] = str(out)
                    self._refresh_watch_baseline(doc, out)
                self.lbl_status.setText(f"已保存：{out}")
            return out

        if self.canvas is None or not len(self.canvas.symbols):
            return None

        src = _P(self._current_path) if self._current_path else None
        src_ext = src.suffix.lower() if src is not None else ""
        saved_path = _P(doc["saved_path"]) if (doc and doc.get("saved_path")) else None
        if saved_path is None and src is not None and src_ext in (".xyz", ".inp"):
            saved_path = src

        need_dialog = force_dialog or saved_path is None or src_ext not in (".xyz", ".inp")
        if need_dialog:
            if src_ext == ".out" or src is None:
                default_ext = ".inp"
                filters = "ORCA 输入文件 (*.inp);;XYZ 结构文件 (*.xyz)"
            else:
                default_ext = ".xyz"
                filters = "XYZ 结构文件 (*.xyz);;ORCA 输入文件 (*.inp)"
            if saved_path is not None:
                default_name = str(saved_path)
            elif src is not None:
                default_name = str(src.with_suffix(default_ext))
            else:
                default_name = os.path.join(os.path.expanduser("~"), f"structure{default_ext}")
            chosen, selected_filter = QFileDialog.getSaveFileName(
                self, "保存结构", default_name, filters)
            if not chosen:
                return None
            out = _P(chosen)
            if not out.suffix:
                out = out.with_suffix(".inp" if ".inp" in (selected_filter or "") else ".xyz")
        else:
            out = saved_path

        struct = Structure([Atom(s, float(c[0]), float(c[1]), float(c[2]))
                            for s, c in zip(self.canvas.symbols, self.canvas.coords)])
        try:
            if out.suffix.lower() == ".inp":
                write_inp(struct, out, parse_data=getattr(self, "_meta", None))
            else:
                write_xyz(struct, out)
        except OSError as exc:
            self.lbl_status.setText(f"保存失败：{exc}")
            return None

        if doc is not None:
            doc["dirty"] = False
            doc["saved_path"] = str(out)
            self._refresh_watch_baseline(doc, out)
        self.lbl_status.setText(f"已保存：{out}")
        return out

    # ---------------------------------------------------------------- 帧导航

    def _set_frames(self, frames: list[dict]) -> None:
        self._frames = frames or []
        self._frame_idx = 0
        if getattr(self, "frame_dot_strip", None) is not None:
            self.frame_dot_strip.configure(len(self._frames), 0, labels=self._frame_labels())
        if len(self._frames) > 1:
            self.frame_bar.show()
            self._update_frame_label()
        else:
            self.frame_bar.hide()

    def _frame_labels(self) -> list[str]:
        return [f"E={frame['energy']:.6f} Eh" if frame.get("energy") is not None else ""
                for frame in self._frames]

    def _on_frame_playback_changed(self, playing: bool) -> None:
        if self.canvas is not None:
            if playing:
                self._stop_vibration()
            self.canvas.set_animation_mode(playing)

    def _goto_frame(self, idx: int, *, playback: bool = False) -> None:
        if not self._frames or self.canvas is None or self._editing:
            return
        if not playback:
            self.frame_dot_strip.pause()
            self._stop_vibration()
        idx = max(0, min(len(self._frames) - 1, int(idx)))
        if idx != self._frame_idx:
            self._frame_idx = idx
            frame = self._frames[idx]
            symbols = [a["symbol"] for a in frame["atoms"]]
            coords = np.array([[a["x"], a["y"], a["z"]] for a in frame["atoms"]])
            self.canvas.load_structure(symbols, coords, self._quality,
                                       preserve_view=True, refit=not playback)
            if getattr(self, "_overview_widget", None) is not None or "overview" in self._structure_panels:
                self._overview_timer.start()
        self._update_frame_label()

    def _update_frame_label(self):
        opt = getattr(self, "_opt_win", None)
        doc = self._doc_by_path(None) or {}
        if opt is not None and doc.get("opt_widget") is opt:
            if doc.get("curve_frames"):
                opt.highlight(self._frame_idx)
            elif not opt.is_path:
                opt.highlight(doc.get("frame_to_step", {}).get(self._frame_idx, -1))
        if self._frames:
            if getattr(self, "frame_dot_strip", None) is not None:
                self.frame_dot_strip.set_current(self._frame_idx)
            else:
                self.lbl_frame.setText(f"帧 {self._frame_idx + 1} / {len(self._frames)}")
        if getattr(self, "vib_panel", None) is not None:
            self.vib_panel.set_motion_available(
                not self._frames or self._frame_idx == len(self._frames) - 1)

    # ---------------------------------------------------------------- 结构 morph

    def _animation_canvas_visible(self) -> bool:
        return (self.canvas is not None and not self.isMinimized()
                and self.canvas.native.isVisible())

    def _play_morph(self):
        """首帧→末帧平滑插值动画（结构 morph，任务书 4.9）。"""
        if len(self._frames) < 2:
            return
        self.frame_dot_strip.pause()
        self._stop_vibration()
        src = np.array([[a["x"], a["y"], a["z"]] for a in self._frames[0]["atoms"]],
                       dtype=np.float64)
        dst = np.array([[a["x"], a["y"], a["z"]] for a in self._frames[-1]["atoms"]],
                       dtype=np.float64)
        if src.shape != dst.shape:
            self.lbl_status.setText("首末帧原子数不一致，无法 morph")
            return
        self._morph_src, self._morph_dst = src, dst
        self._morph_n = 60
        self._morph_i = 0
        self._morph_timer = QTimer(self)
        self._morph_timer.setInterval(30)
        self._morph_timer.timeout.connect(self._morph_tick)
        self._morph_timer.start()
        self.lbl_status.setText("播放 morph 动画（首帧→末帧）…")

    def _morph_tick(self):
        if not self._animation_canvas_visible():
            return
        self._morph_i += 1
        if self._morph_i >= self._morph_n:
            self._stop_morph()
            return
        t = self._morph_i / self._morph_n
        self.canvas.set_coords(self._morph_src + (self._morph_dst - self._morph_src) * t)
        self.lbl_frame.setText(f"morph {self._morph_i}/{self._morph_n}")

    def _stop_morph(self):
        if getattr(self, "_morph_timer", None) is not None:
            self._morph_timer.stop()
            self._morph_timer.deleteLater()
            self._morph_timer = None
        # 停在末帧并同步帧导航
        if getattr(self, "_morph_dst", None) is not None and self.canvas is not None:
            self.canvas.set_coords(self._morph_dst)
        self._frame_idx = len(self._frames) - 1
        self._update_frame_label()
        self.lbl_status.setText("morph 结束（末帧）")

    def _set_header(self, formula: str, charge=None, multiplicity=None, extra: str = "",
                    n_atoms: int | None = None, n_faces: int | None = None) -> None:
        """底部信息条（原顶栏粗体信息已移除，全放底栏）：分子式/电荷/多重度/route/E/收敛 + 原子/面。"""
        parts = [formula] if formula else []
        if charge is not None:
            parts.append(f"电荷 {charge}")
        if multiplicity is not None:
            parts.append(f"多重度 {multiplicity}")
        if extra:
            parts.append(extra)
        if n_atoms is not None:
            parts.append(f"{n_atoms} 原子")
        if n_faces is not None:
            parts.append(f"{n_faces:,} 面")
        self.lbl_stats.setText("  ·  ".join(parts))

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
        title = f"未命名 {self._blank_seq}"
        doc = {"path": "", "kind": "blank", "title": title,
               "orbital_win": None, "frame_idx": 0, "vib_offsets": {}}
        self._docs.append(doc)
        idx = self._add_chrome_tab(title, "新建空白文档")
        self._tab_strip.show()
        self._tabbar.setCurrentIndex(idx)
        if self._tabbar.currentIndex() == idx and getattr(self, "_active", -1) != idx:
            self._on_tab_changed(idx)

    def _paste_from_clipboard(self):
        """全局 Ctrl+V：文本输入控件保留原生文本粘贴；建模画布或主窗粘贴 ChemDraw / 2D / SMILES / 3D 结构。"""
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
        title = tr("粘贴结构 {n}").format(n=self._blank_seq)
        doc = {
            "path": "",
            "kind": "pasted",
            "title": title,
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

        quality_snap = settings.get("mesh_quality", "high")
        app_snap = settings.snapshot()

        def _convert(k: str, raw: bytes | str):
            self._emit_v2_progress(35, tr("正在生成三维分子构象…"), doc=doc)
            bonds: list[tuple[int, int, int]] = []
            charge = 0
            if k in ("mol3d", "xyz"):
                from parsing.structure_formats import parse_structure_text
                ext = ".mol" if k == "mol3d" else ".xyz"
                parsed = parse_structure_text(str(raw), ext=ext)
                ats = (parsed.get("frames") or [{}])[-1].get("atoms") or []
                syms = [a["symbol"] for a in ats]
                crds = np.array([[a["x"], a["y"], a["z"]] for a in ats], dtype=np.float64)
                bonds = list(parsed.get("bonds") or [])
            else:
                from modules.structure_editor.structure2d import import_2d
                fname_map = {
                    "cdx": "clipboard.cdx",
                    "cdxml": "clipboard.cdxml",
                    "mdlct": "clipboard.mdlct",
                    "mol2d": "clipboard.mol",
                }
                ed_struct, _mol2d = import_2d(raw, filename=fname_map.get(k))
                syms = [a.symbol for a in ed_struct.atoms]
                crds = np.array([[a.x, a.y, a.z] for a in ed_struct.atoms], dtype=np.float64)
                bonds = [(i, j, o) for (i, j), o in ed_struct.bonds.items()]
                charge = int(getattr(ed_struct, "net_charge", 0) or 0)
            if not syms:
                raise ValueError(tr("剪贴板结构未包含有效原子"))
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
            if self._doc_by_path(None) is not doc:
                doc["pasted_result"] = (_finish, result, err)
                self._sync_v2_progress_visibility()
                return
            self._hide_loading()
            if err is not None or not result:
                self.lbl_status.setText(tr("粘贴结构失败：{err}").format(err=err or ""))
                return
            syms, crds, bonds, pre, charge = result
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            quality = settings.get("mesh_quality", "high")
            self._quality = quality
            self._current_path = None
            self._meta = {"charge": charge, "multiplicity": 1} if charge else {}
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
            self._set_frames([])
            self._show_spectra({})
            self._clear_opt_widget()
            counts = {}
            for s in syms:
                counts[s] = counts.get(s, 0) + 1
            formula = hill_formula(counts)
            self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
            self._set_header(formula, charge if charge else None, 1 if charge else None, n_atoms=len(syms))
            self.lbl_status.setText(f"{doc['title']} · {tr('已从剪贴板导入')}")
            self.lbl_stats.setText("")
            doc["loaded"] = True
            self._save_active_state()
            self._refresh_v2_priority_panel(self._meta, doc=doc)
            if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
                self.canvas.native.update()
            self._reveal_after_first_frame(self.canvas)

        run_in_background(_convert, (kind, payload), on_done=_finish)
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
            self.lbl_status.setText("请先打开分子结构")
            return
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
        vc.job_submit_requested = lambda: self._job_submit_for(vc)
        vc.open_files_requested = self._pick_file
        vc.inspect_internals = self._open_internals
        vc.appearance_requested = self._open_appearance_dialog
        vc.settings_requested = lambda: self._open_settings("display")
        vc.preset_changed_requested = self._on_preset_selected
        vc.quality_requested = self._on_quality
        vc.save_requested = self._save_current_structure
        vc.export_requested = self._export_view
        vc.set_label_mode(self.canvas.label_mode)
        vc._rebuild()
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
            self._v2_priority_dock.hide()
        if getattr(self, "analysis_dock", None) is not None:
            self.analysis_dock.hide()

        # 精确同步原画布视角与像素比例（含布局生效后二次校准，彻底杜绝进入编辑时分子缩小/跳角）
        copy_camera_state(src_cam, vc.view.camera)
        vc._refresh_lighting()

        def _match_edit_scale(target_vc=vc, target_ppa=old_ppa):
            if getattr(target_vc, "_closed", False) or target_ppa <= 1e-6:
                return
            w, h = target_vc.canvas.size
            if w < 120 or h < 120:
                return
            cur_ppa = measure_px_per_angstrom(target_vc.view)
            if cur_ppa > 1e-6 and abs(cur_ppa - target_ppa) / target_ppa > 0.005:
                target_vc.view.camera.scale_factor = float(target_vc.view.camera.scale_factor) * (cur_ppa / target_ppa)
                target_vc._refresh_lighting()

        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, _match_edit_scale)
        QTimer.singleShot(50, _match_edit_scale)

        # 右下角信息条保持原样不动，仅左下角状态提示切换为「编辑模式」
        self._view_stats_before_edit = self.lbl_stats.text()
        self.lbl_status.setText("编辑模式")
        self._editing = True
        self._editor_vc = vc
        vc.status_changed = self._on_editor_status
        vc.selection_tools_changed = self._refresh_selection_tools
        doc_cur = self._doc_by_path(None)
        vc._symmetry_session = doc_cur.get("symmetry_session") if doc_cur else None
        vc.symmetry_geometry_changed = self._on_editor_symmetry_changed
        self._refresh_selection_tools()
        self._refresh_symmetry_status_bar()
        vc.canvas.native.setFocus()
        if getattr(self, "_sidebar", None) is not None:
            self._sidebar.set_editor_expanded(True)
        palette = vc.builder_dock()
        palette.attach_to(vc.canvas.native)
        palette.visibilityChanged.connect(
            lambda vis: (self._hide_left_floating_cards(except_widget=palette) if vis else None,
                         self._sync_rail_active())
        )
        palette.show()
        self._sync_rail_active()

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

    def _exit_edit_mode(self):
        """完成编辑：把编辑结果写回查看画布（并记住到当前文档），无损恢复视角与查看模式。"""
        if not getattr(self, "_editing", False):
            return
        from display.viewport3d import copy_camera_state, measure_px_per_angstrom

        vc = self._editor_vc
        vc._finish_gimbal_interaction()
        self._close_structure_panels()
        vc._live_end()
        vc.status_changed = None
        vc.selection_tools_changed = None
        vc.symmetry_geometry_changed = None
        vc.atom_groups_changed = None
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
        for d in self._docs:
            gd = d.get("group_dock")
            if gd is not None and hasattr(gd, "detach") and getattr(gd, "_host", None) is vc.canvas.native:
                gd.detach(self._workspace)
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
        if edited and self.canvas is not None:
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
            self.lbl_status.setText("已应用编辑")
        else:
            self.lbl_stats.setText(self._view_stats_before_edit)
            self.lbl_status.setText("已退出编辑模式")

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
                if cv is None or target_ppa <= 1e-6:
                    return
                w, h = cv.size
                if w < 120 or h < 120:
                    return
                cur_ppa = measure_px_per_angstrom(cv.view)
                if cur_ppa > 1e-6 and abs(cur_ppa - target_ppa) / target_ppa > 0.005:
                    cv.view.camera.scale_factor = float(cv.view.camera.scale_factor) * (cur_ppa / target_ppa)
                    cv._refresh_lighting()

            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, _match_view_scale)
            QTimer.singleShot(50, _match_view_scale)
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
            if getattr(vc, "_saved_path", None) is not None:
                doc["saved_path"] = str(vc._saved_path)
        self._editing = False
        self._editor_vc = None
        vc._group_dock = None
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
        self._set_header(hill_formula(counts))
        self.lbl_stats.setText("")

    def _job_submit_for(self, vc) -> None:
        if not vc.struct.n_atoms:
            self.lbl_status.setText("请先创建分子结构")
            return
        self._generate_input([atom.symbol for atom in vc.struct.atoms],
                             [atom.position for atom in vc.struct.atoms])

    def _attach_orbital_panel(self, doc: dict, path: str, parsed, *, select_tab: bool = True):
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

        def _on_surfs(surfs, pos_col, neg_col, opacity, cv=canvas):
            if cv is not None:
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
        panel.progressChanged.connect(
            lambda pct, st, d=doc: self._on_v2_progress(pct, st)
            if self._doc_by_path(None) is d else None
        )
        panel.progressFinished.connect(self._sync_v2_progress_visibility)

        if canvas is not None:
            canvas.orbitals_cleared_by_surface = lambda p=panel: p.set_orbitals_shown(False, emit=False)

        doc["orbitals_activated"] = False
        doc["orbital_panel"] = panel
        doc["orbital_path"] = os.path.abspath(path)
        if self._doc_by_path(None) is doc:
            self._refresh_v2_priority_panel(self._meta, doc=doc)
            if select_tab:
                self._show_result_tab("orbitals")
                if not doc.get("orbitals_activated"):
                    doc["orbitals_activated"] = True
                    panel.activate_initial()
        return panel

    def _open_orbitals(self, path: str):
        """解析 .molden 并直接在当前主画面显示分子轨道（不另开独立窗口）。"""
        from modules.orbital_viewer.molden import parse_molden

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

        name = os.path.basename(path)
        active_doc["_loading_orbitals"] = True
        self._on_v2_progress(3, f"正在解析轨道文件 {name} …", owner_doc=active_doc)

        def _work(p):
            return parse_molden(
                p,
                progress=lambda pct, st: self._emit_v2_progress(min(94, pct), st, doc=active_doc),
            )

        def _done(parsed, err):
            active_doc["_loading_orbitals"] = False
            self._sync_v2_progress_visibility()
            if err is not None or parsed is None:
                self.lbl_status.setText(f"轨道文件解析失败：{err}")
                return
            # 若与当前文档原子组成一致，直接原位渲染在当前画布上；否则作为新标签页在主窗口内打开
            cur_doc = self._doc_by_path(None)
            same_mol = (
                cur_doc is active_doc
                and self.canvas is not None
                and list(self.canvas.symbols) == list(parsed.symbols)
            )
            if same_mol:
                # 同步精确轨道坐标以确保等值面与骨架坐标完全对齐
                if np.allclose(self.canvas.coords, parsed.coords, atol=1e-2):
                    pass
                else:
                    self.canvas.load_structure(parsed.symbols, parsed.coords, self._quality, preserve_view=True)
                self._attach_orbital_panel(cur_doc, path, parsed, select_tab=True)
                self.lbl_status.setText(
                    f"已加载分子轨道：{name}（{len(parsed.atoms)} 原子 · {len(parsed.orbitals)} 轨道）"
                )
                settings.set("last_dir", os.path.dirname(path))
            else:
                self.open_file(path)

        run_in_background(_work, (path,), on_done=_done)

    # ---------------------------------------------------------------- 面板回调

    def _on_quality(self, name: str):
        settings.set("mesh_quality", name)
        self._quality = name
        canvases: list = []
        seen_ids: set[int] = set()
        for d in getattr(self, "_docs", ()):
            cv = d.get("canvas")
            if cv is not None and id(cv) not in seen_ids:
                seen_ids.add(id(cv))
                canvases.append(cv)
        if getattr(self, "canvas", None) is not None and id(self.canvas) not in seen_ids:
            seen_ids.add(id(self.canvas))
            canvases.append(self.canvas)
        for cv in canvases:
            if hasattr(cv, "set_mesh_quality"):
                cv.set_mesh_quality(name)
            elif len(cv.symbols):
                cv._quality = name
                if hasattr(cv, "_rebuild_meshes"):
                    cv._rebuild_meshes()
                    cv.update()
                else:
                    cv.load_structure(
                        cv.symbols, cv.coords, name, preserve_view=True,
                        bond_overrides=cv.bond_overrides)
        for d in getattr(self, "_docs", ()):
            op = d.get("orbital_panel")
            if op is not None and hasattr(op, "sync_from_canvas"):
                op.sync_from_canvas(d.get("canvas"), mesh_quality=name)
        if getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None:
            try:
                self._editor_vc.apply_appearance(quality=name)
            except Exception:  # noqa: BLE001
                swallowed("app.main._on_quality")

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


def _current_boot_epoch() -> int:
    """返回当前系统开机时间戳（秒），用于「每次开机首次启动弹出一次」。"""
    import time as _time
    try:
        if sys.platform == "win32":
            import ctypes
            up_ms = ctypes.windll.kernel32.GetTickCount64()
            return int(round(_time.time() - float(up_ms) / 1000.0))
    except Exception:  # noqa: BLE001
        pass
    return 0


def show_boot_preferences_prompt(win, *, force: bool = False):
    """每次开机首次启动时弹出：让用户选择打开结果文件时的默认面板展示方式与界面语言。"""
    boot_ts = _current_boot_epoch()
    saved_ts = settings.get("boot_prefs_prompt_epoch", None)
    if not force and boot_ts > 0 and isinstance(saved_ts, (int, float)) and abs(boot_ts - int(saved_ts)) <= 120:
        return None

    from PySide6.QtWidgets import QButtonGroup, QRadioButton
    from core import ui_tokens as T

    saved_lang = settings._load_data().get("language")
    init_lang = "zh_CN" if saved_lang == "zh_CN" else "en_US"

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
    rb_lang_en = QRadioButton(dlg)
    rb_lang_zh = QRadioButton(tr("简体中文", _lang=init_lang), dlg)
    rb_lang_en.setChecked(init_lang == "en_US")
    rb_lang_zh.setChecked(init_lang == "zh_CN")
    grp_lang.addButton(rb_lang_en)
    grp_lang.addButton(rb_lang_zh)
    lay.addWidget(rb_lang_en)
    lay.addWidget(rb_lang_zh)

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
        rb_lang_en.setText(tr("English（默认）", _lang=lang))
        rb_lang_zh.setText(tr("简体中文", _lang=lang))
        btn_set.setText(tr("前往设置…", _lang=lang))
        btn_ok.setText(tr("确定", _lang=lang))
        dlg.adjustSize()

    _refresh_texts(init_lang)
    rb_lang_en.toggled.connect(lambda checked: _refresh_texts("en_US") if checked else None)
    rb_lang_zh.toggled.connect(lambda checked: _refresh_texts("zh_CN") if checked else None)

    def _save_choice(open_settings: bool = False):
        auto_on = bool(rb_show.isChecked())
        chosen_lang = "en_US" if rb_lang_en.isChecked() else "zh_CN"
        settings.set("auto_show_results_on_open", auto_on)
        settings.set("external_reload_hint_shown", True)
        if boot_ts > 0:
            settings.set("boot_prefs_prompt_epoch", boot_ts)
        i18n.set_language(chosen_lang, persist=True)
        if hasattr(win, "_retranslate_ui"):
            win._retranslate_ui()
        dlg.accept()
        if open_settings and hasattr(win, "_open_settings"):
            win._open_settings("general")

    btn_ok.clicked.connect(lambda: _save_choice(False))
    btn_set.clicked.connect(lambda: _save_choice(True))
    dlg.rejected.connect(lambda: (
        settings.set("external_reload_hint_shown", True),
        settings.set("boot_prefs_prompt_epoch", boot_ts) if boot_ts > 0 else None,
    ))
    dlg.destroyed.connect(lambda *_: setattr(win, "_boot_prefs_dialog", None))
    win._boot_prefs_dialog = dlg
    dlg.show()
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
