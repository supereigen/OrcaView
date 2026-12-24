# -*- coding: utf-8 -*-
"""科研工作流工具栏与计算结果快捷菜单。"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QIcon, QPainter
from PySide6.QtWidgets import (
    QDockWidget, QFrame, QGridLayout, QHBoxLayout, QMenu, QScrollArea,
    QToolButton, QVBoxLayout, QWidget, QWidgetAction,
)

from core import ui_tokens as T
from core.i18n import tr
from .icons import make_tool_icon


RAIL_GROUPS = (
    (("mol_info", "基本信息"), ("save", "保存结构 (Ctrl+S)")),
    (("editor", "分子编辑"), ("atom_groups", "原子群"), ("symmetry", "点群与对称性")),
    (("results", "计算结果"),),
    (("job_submit", "创建输入文件"), ("job_runner", "计算监控")),
    (("surfaces", tr("分子表面", _lang="zh_CN")),),
)

# 兼容导出顺序
PRIMARY_TOOLS = (
    ("save", "保存结构", "保存当前结构（Ctrl+S）。"),
    ("mol_info", "基本信息", "查看分子组成、电荷、自旋多重度和点群。"),
    ("editor", "分子编辑", "进入或退出分子编辑。"),
    ("atom_groups", "原子群", "命名、编辑并重新选取一组原子。"),
    ("symmetry", "点群", "识别点群，查看和调整分子对称性。"),
    ("results", "计算结果", "展开当前文件的分析入口。"),
    ("job_submit", "创建输入文件", "配置计算参数，生成 ORCA 输入文件。"),
    ("job_runner", "计算监控", "打开或恢复监控。悬停可查看任务并固定到画布旁。"),
    ("surfaces", "分子表面", "显示分子表面或加载密度文件。"),
)

RESULT_TOOLS = (
    ("opt", "优化与反应路径"), ("vib", "振动频率"), ("spectra", "光谱"),
    ("charges", "电荷布居"), ("bond_orders", "键级分析"), ("orbitals", "分子轨道"), ("surfaces", tr("分子表面", _lang="zh_CN")),
    ("thermo", "热化学"),
    ("md", "分子动力学"), ("em", "电磁性质"), ("compute", "计算详情"),
    ("input", "还原输入"),
)

_DOCK_QSS = "QDockWidget#chemToolDock { background: #FFFFFF; border: none; }"

_RAIL_QSS = """
QFrame#chemSidebar {
    background: #FFFFFF;
    border: none;
}
QFrame#railCapsule {
    background: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 12px;
}
QFrame#railDivider {
    background: #F1F5F9;
    border: none;
}
QFrame#railCapsule QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0;
}
QFrame#railCapsule QToolButton[railActive="false"]:hover:enabled:!checked {
    background: #F1F5F9;
}
QFrame#railCapsule QToolButton[railActive="true"],
QFrame#railCapsule QToolButton:checked {
    background: #EBF2FF;
    border: 1px solid #93B4FA;
}
"""

_RESULT_FLYOUT_QSS = f"""
QMenu#resultFlyout {{
    background: {T.SURFACE};
    border: 1px solid {T.LINE};
    border-radius: 10px;
    padding: 0;
}}
QScrollArea#resultScroll,
QScrollArea#resultScroll > QWidget#qt_scrollarea_viewport,
QWidget#resultRow {{
    background: {T.SURFACE};
    border: none;
    border-radius: 10px;
    padding: 0;
}}
QMenu#resultFlyout QToolButton[toolbtn="true"] {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0;
}}
QMenu#resultFlyout QToolButton[toolbtn="true"]:hover:enabled {{
    background: #EBF2FF;
    border-color: {T.ACCENT_RING};
}}
QMenu#resultFlyout QToolButton[toolbtn="true"]:pressed:enabled {{
    background: #DBEAFE;
    border-color: {T.ACCENT_RING};
}}
QMenu#resultFlyout QToolButton[toolbtn="true"]:disabled {{
    background: transparent;
    border-color: transparent;
}}
"""


def _flyout_icon(key: str, size: int = 20) -> QIcon:
    """高 DPI 图标：禁用态统一以 35% 柔和透明度绘制，零文字纯图标横排。"""
    icon = make_tool_icon(key, size)
    muted = icon.pixmap(QSize(size, size), 2.0)
    painter = QPainter(muted)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(muted.rect(), QColor(17, 24, 39, 82))
    painter.end()
    icon.addPixmap(muted, QIcon.Mode.Disabled)
    return icon


class _RailButton(QToolButton):
    def __init__(self, act_id: str, label: str, parent: QWidget):
        super().__init__(parent)
        self.act_id = act_id
        self.setProperty("toolbtn", True)
        self.setProperty("railActive", False)
        self.setText(label)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.setFixedSize(36, 36)
        size = 22 if act_id in ("mol_info", "editor", "job_submit", "surfaces") else 20
        self.setIcon(make_tool_icon(act_id, size))
        self.setIconSize(QSize(size, size))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_active(self, active: bool) -> None:
        if self.property("railActive") != active:
            self.setProperty("railActive", active)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def is_active(self) -> bool:
        return self.property("railActive") or self.isChecked()


class ChemToolSidebar(QFrame):
    """在左侧停靠区垂直居中显示五组工具。"""

    action_triggered = Signal(str)

    def __init__(self, parent=None, *, hover_delay_ms: int = 500):
        super().__init__(parent)
        self.setObjectName("chemSidebar")
        self.setFixedWidth(56)
        self.setStyleSheet(_RAIL_QSS)
        self._dock: QDockWidget | None = None
        self._buttons: dict[str, _RailButton] = {}
        self._active_left: str | None = None

        capsule = QFrame(self)
        capsule.setObjectName("railCapsule")
        capsule.setFixedWidth(44)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(capsule, 0, Qt.AlignmentFlag.AlignCenter)

        self._primary_grid = QGridLayout(capsule)
        self._primary_grid.setContentsMargins(3, 5, 3, 5)
        self._primary_grid.setSpacing(3)
        row = 0
        for group in RAIL_GROUPS:
            if row:
                divider = QFrame(capsule)
                divider.setObjectName("railDivider")
                divider.setFixedSize(16, 1)
                self._primary_grid.addWidget(divider, row, 0, Qt.AlignmentFlag.AlignHCenter)
                row += 1
            for act_id, label in group:
                btn = _RailButton(act_id, label, capsule)
                if act_id == "editor":
                    btn.setCheckable(True)
                    btn.toggled.connect(self.set_editor_expanded)
                btn.clicked.connect(lambda checked=False, key=act_id: self.action_triggered.emit(key))
                self._primary_grid.addWidget(btn, row, 0, Qt.AlignmentFlag.AlignHCenter)
                self._buttons[act_id] = btn
                row += 1

        # 兼容保留横向结果飞出菜单
        self._result_menu = QMenu(self)
        self._result_menu.setObjectName("resultFlyout")
        self._result_menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
        self._result_menu.setStyleSheet(_RESULT_FLYOUT_QSS)
        self._result_menu.aboutToHide.connect(self._suppress_anchor_replay)
        self._result_scroll = QScrollArea()
        self._result_scroll.setObjectName("resultScroll")
        self._result_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._result_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        row_widget = QWidget()
        row_widget.setObjectName("resultRow")
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(5, 4, 5, 4)
        row_layout.setSpacing(3)
        self._result_buttons: dict[str, QToolButton] = {}
        for key, label in RESULT_TOOLS:
            btn = QToolButton()
            btn.setProperty("toolbtn", True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            btn.setIcon(_flyout_icon(key, 20))
            btn.setIconSize(QSize(20, 20))
            btn.setFixedSize(36, 34)
            btn.setToolTip(label)
            btn.setAccessibleName(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._choose_result(k))
            row_layout.addWidget(btn)
            self._result_buttons[key] = btn
        row_widget.adjustSize()
        self._result_scroll.setWidget(row_widget)
        action = QWidgetAction(self._result_menu)
        action.setDefaultWidget(self._result_scroll)
        self._result_menu.addAction(action)
        self.set_results_available(())

    def button_widget(self, act_id: str) -> QWidget | None:
        return self._buttons.get(act_id)

    def set_active(self, act_id: str | None) -> None:
        """切换左侧工具高亮，同时保留独立的检查器状态。"""
        for key, btn in self._buttons.items():
            if key not in ("mol_info", "save") or key in (self._active_left, act_id):
                btn.set_active(key == act_id)
        self._active_left = act_id

    def active_action(self) -> str | None:
        return self._active_left

    def set_item_active(self, act_id: str, active: bool) -> None:
        btn = self._buttons.get(act_id)
        if btn is not None:
            btn.set_active(bool(active))

    def _choose_result(self, key: str):
        self._result_menu.close()
        self.action_triggered.emit("result_" + key)

    def _suppress_anchor_replay(self):
        anchor = self._buttons["results"]
        self._result_menu.setAttribute(
            Qt.WidgetAttribute.WA_NoMouseReplay,
            anchor.underMouse() or anchor.rect().contains(anchor.mapFromGlobal(QCursor.pos())),
        )

    def close_results(self):
        self._result_menu.close()

    def set_results_available(self, available):
        self._last_results_available = set(available or ())
        avail = self._last_results_available
        for key, label in RESULT_TOOLS:
            btn = self._result_buttons[key]
            enabled = key in avail
            btn.setEnabled(enabled)
            tlabel = tr(label)
            reason = "" if enabled else tr("当前文档未提供此项结果。")
            btn.setAccessibleName(tlabel)
            btn.setToolTip(tlabel if enabled else f"{tlabel} · {reason}")

    def retranslate_ui(self) -> None:
        """切换语言后刷新左侧工具栏与横向结果飞出菜单的全部提示文案。"""
        for group in RAIL_GROUPS:
            for act_id, label in group:
                btn = self._buttons.get(act_id)
                if btn is not None:
                    tlabel = tr(label)
                    btn.setText(tlabel)
                    btn.setToolTip(tlabel)
                    btn.setAccessibleName(tlabel)
        self.set_results_available(getattr(self, "_last_results_available", ()))

    def show_results(self):
        if self._result_menu.isVisible():
            self.close_results()
            return
        anchor = self._buttons["results"]
        pos = anchor.mapToGlobal(QPoint(anchor.width() + 8, -3))
        bounds = anchor.screen().availableGeometry()
        if self._dock and not self._dock.isFloating():
            window = self.window()
            bounds = bounds.intersected(window.rect().translated(window.mapToGlobal(QPoint())))
        row = self._result_scroll.widget().sizeHint()
        left_anchor = pos.x() - anchor.width() - 8
        right_space = bounds.right() + 1 - pos.x()
        left_space = left_anchor - bounds.left()
        open_left = row.width() > right_space and left_space > right_space
        space = left_space if open_left else right_space
        width = min(row.width(), max(86, space), bounds.width())
        if open_left:
            pos.setX(left_anchor - width - 8)
        pos.setX(max(bounds.left(), min(pos.x(), bounds.right() + 1 - width)))
        bar = self._result_scroll.horizontalScrollBar()
        scroll_height = bar.sizeHint().height() if width < row.width() else 0
        popup_size = QSize(width, row.height() + scroll_height)
        self._result_scroll.setFixedSize(popup_size)
        self._result_menu.setFixedSize(popup_size)
        self._result_menu.popup(pos)

    def set_editor_expanded(self, expanded: bool):
        btn = self._buttons["editor"]
        if btn.isChecked() != expanded:
            was_blocked = btn.blockSignals(True)
            btn.setChecked(expanded)
            btn.blockSignals(was_blocked)
        btn.setAccessibleName(tr("退出分子编辑") if expanded else tr("进入分子编辑"))
        if expanded:
            self.set_active("editor")
        elif self._active_left == "editor":
            self.set_active(None)

    def set_action_enabled(self, act_id: str, enabled: bool):
        btn = self._buttons.get(act_id)
        if btn is not None:
            btn.setEnabled(bool(enabled))

    @classmethod
    def create_dock(cls, parent=None, *, title: str = "",
                    hover_delay_ms: int = 500) -> tuple[QDockWidget, "ChemToolSidebar"]:
        """构建无标题栏、贴左固定的 56px 活动栏。"""
        dock = QDockWidget("", parent)
        dock.setObjectName("chemToolDock")
        dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea)
        dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        empty_title = QWidget(dock)
        empty_title.setFixedHeight(0)
        dock.setTitleBarWidget(empty_title)
        sidebar = cls(dock, hover_delay_ms=hover_delay_ms)
        sidebar._dock = dock
        dock.setWidget(sidebar)
        dock.setStyleSheet(_DOCK_QSS)
        return dock, sidebar
