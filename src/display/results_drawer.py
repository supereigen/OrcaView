# -*- coding: utf-8 -*-
"""计算结果的两列紧凑入口，可作为悬浮卡或嵌入式抽屉使用。"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QFrame, QGridLayout, QScrollArea, QSizePolicy, QToolButton, QWidget

from core import ui_tokens as T
from core.i18n import tr
from .icons import make_tool_icon
from .ui_kit import Popover, make_font


RESULT_TOOLS = (
    ("opt", "优化路径"), ("vib", "振动频率"), ("spectra", "光谱"),
    ("orbitals", "分子轨道"), ("surfaces", tr("分子表面", _lang="zh_CN")), ("charges", "电荷布局"), ("bond_orders", "键级"),
    ("thermo", "热化学"), ("md", "MD 轨迹"), ("em", "电磁性质"),
    ("compute", "计算详情"), ("input", "还原输入"),
)

_RESULT_QSS = f"""
QToolButton#resultChip {{
    background: {T.SURFACE};
    color: {T.TEXT};
    border: 1px solid {T.LINE};
    border-radius: 8px;
    padding: 0 6px;
}}
QToolButton#resultChip:hover:enabled, QToolButton#resultChip:focus:enabled {{
    background: #EBF2FF;
    border-color: {T.ACCENT_RING};
    color: {T.ACCENT};
}}
QToolButton#resultChip:disabled {{
    background: transparent;
    border: 1px solid transparent;
    color: rgba(17, 24, 39, 89);
}}
"""


def _result_icon(key: str) -> QIcon:
    icon = make_tool_icon(key, 16)
    # 保留高 DPI 轮廓，禁用时图标与文字均以 35% 不透明度绘制。
    muted = icon.pixmap(QSize(16, 16), 2.0)
    painter = QPainter(muted)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(muted.rect(), QColor(17, 24, 39, 89))
    painter.end()
    icon.addPixmap(muted, QIcon.Mode.Disabled)
    return icon


class ResultsDrawer(QScrollArea):
    """可嵌入的结果网格，同时保留旧抽屉的滚动区域接口。"""

    result_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        content = QWidget()
        content.setStyleSheet(_RESULT_QSS)
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self._buttons: dict[str, QToolButton] = {}
        for index, (key, label) in enumerate(RESULT_TOOLS):
            button = QToolButton(content)
            button.setObjectName("resultChip")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setText(label)
            button.setAccessibleName(label)
            button.setFont(make_font(T.FONT_LABEL))
            button.setIcon(_result_icon(key))
            button.setIconSize(QSize(16, 16))
            button.setFixedHeight(34)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda checked=False, k=key: self.result_selected.emit(k))
            self._buttons[key] = button
            grid.addWidget(button, index // 2, index % 2)
        self.setWidget(content)
        content.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        self.set_available(())

    def set_available(self, available) -> None:
        keys = set(available or ())
        for key, button in self._buttons.items():
            enabled = key in keys
            button.setEnabled(enabled)
            button.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)


class ResultsPopover(Popover):
    """锚定到工具按钮的结果卡，选中分析项后立即关闭。"""

    result_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._surface.setFixedWidth(268)
        self._surface.setStyleSheet(
            f"QFrame#popoverSurface {{ background: {T.SURFACE};"
            " border: 1px solid #E5E7EB; border-radius: 12px; }"
        )
        shadow = self._surface.graphicsEffect()
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(15, 23, 42, 26))
        self.body.setContentsMargins(12, 12, 12, 12)
        self._result_scroll = ResultsDrawer(self)
        self._result_scroll.setFixedHeight(self._result_scroll.widget().sizeHint().height())
        self.body.addWidget(self._result_scroll)
        self._buttons = self._result_scroll._buttons
        self._result_scroll.result_selected.connect(self._select_result)

    def set_available(self, available) -> None:
        self._result_scroll.set_available(available)

    def _select_result(self, key: str) -> None:
        self.result_selected.emit(key)
        self.close()
