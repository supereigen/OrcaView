"""A draggable divider with two direction-specific input actions."""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSplitter, QSplitterHandle, QToolButton, QVBoxLayout

from core import ui_tokens as T
from core.i18n import tr


class _Arrow(QToolButton):
    def __init__(self, direction, help_text, parent):
        super().__init__(parent)
        self._direction = direction
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(24, 28)
        self.setAutoRaise(True)
        self.setToolTip(help_text)
        self.setAccessibleName(help_text)
        self.setFocusPolicy(Qt.StrongFocus)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        active = self.isEnabled() and (self.underMouse() or self.hasFocus() or self.isDown())
        ink = T.ACCENT if self.isEnabled() else T.TEXT_MUTED
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(T.ACCENT_SOFT if active else T.SURFACE))
        painter.drawRoundedRect(self.rect().adjusted(1, 2, -1, -2), 6, 6)
        painter.setPen(QPen(QColor(ink), 1.9 if active else 1.55, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.translate(12., 14. + float(self.isDown()))
        painter.scale(self._direction, 1.)
        painter.drawLine(QPointF(-6., 0.), QPointF(6., 0.))
        for y in (-4.5, 4.5):
            painter.drawLine(QPointF(1.5, y), QPointF(6., 0.))
        painter.end()


class _Divider(QSplitterHandle):
    def __init__(self, parent):
        super().__init__(Qt.Horizontal, parent)
        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch()
        self.to_form = _Arrow(-1, tr("从预览同步到左侧设置"), self)
        self.to_preview = _Arrow(1, tr("按左侧设置重新生成预览，将替换手动编辑的内容"), self)
        layout.addWidget(self.to_form)
        layout.addWidget(self.to_preview)
        layout.addStretch()

    def paintEvent(self, event):
        painter = QPainter(self)
        x, mid = self.width()//2, self.height()//2
        painter.fillRect(0, 0, x, self.height(), QColor(T.SURFACE))
        painter.fillRect(x, 0, self.width()-x, self.height(), QColor(T.SURFACE_SUNKEN))
        painter.setPen(QColor(T.LINE))
        painter.drawLine(x, 0, x, mid - 32)
        painter.drawLine(x, mid + 32, x, self.height())
        painter.end()


class PreviewSplitter(QSplitter):
    def __init__(self, parent):
        super().__init__(Qt.Horizontal, parent)
        self.setHandleWidth(24)
        self.setChildrenCollapsible(False)

    def createHandle(self):
        return _Divider(self)
