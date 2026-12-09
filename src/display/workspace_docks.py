# -*- coding: utf-8 -*-
"""display.workspace_docks —— 悬浮工具卡片、互斥抽屉调度与统一页眉。

- 左侧建模/点群/表面/原子群统一使用精巧悬浮卡片（FloatingToolCard），紧贴左侧主工具栏垂直居中，
  不挤压 3D 画布，允许用户自由旋转与框选三维分子；
- 右侧检查器仍以单 dock 停靠于右侧，不出现 Qt 原生 tabify 截断标签。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QDockWidget, QFrame, QHBoxLayout, QLabel, QMainWindow,
    QScrollArea, QSizeGrip, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import tr
from .ui_kit import IconButton, PanelHeader, apply_shadow, draw_line_icon, make_font


def configure_workspace(window: QMainWindow) -> None:
    """配置工作区：禁用强制标签堆叠，保持清爽布局。"""
    window.setDockOptions(QMainWindow.DockOption.AnimatedDocks)


def install_panel_header(
    dock: QDockWidget,
    title: str,
    subtitle: str | None = None,
    *,
    show_close: bool = True,
) -> PanelHeader:
    """为 QDockWidget 安装统一 48px PanelHeader（仅有标题、可选副标题与 × 关闭）。"""
    header = PanelHeader(title, subtitle, dock, show_close=show_close)
    header.close_requested.connect(dock.close)
    dock.setTitleBarWidget(header)
    dock.setStyleSheet(
        f"QDockWidget {{ background: {T.SURFACE}; border: none; }}"
    )
    dock._panel_header = header
    dock._set_collapsed = lambda _collapsed=False: None
    dock._is_collapsed = lambda: False
    return header


def activate_dock(
    window: QMainWindow,
    dock: QDockWidget,
    preferred_area: Qt.DockWidgetArea,
    *,
    width: int | None = None,
) -> None:
    """互斥展开指定停靠区的 dock：隐藏同区其他非浮动 dock，并确保合理默认宽度。"""
    area = window.dockWidgetArea(dock)
    if area == Qt.DockWidgetArea.NoDockWidgetArea:
        area = preferred_area
        window.addDockWidget(area, dock)

    if not dock.isFloating():
        for peer in window.findChildren(QDockWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if peer is dock or peer.isFloating() or peer.isHidden():
                continue
            if window.dockWidgetArea(peer) == area:
                peer.hide()

    dock.show()
    dock.raise_()

    if not dock.isFloating():
        default_w = width or (
            T.DRAWER_W if area == Qt.DockWidgetArea.LeftDockWidgetArea else T.INSPECTOR_W
        )
        cur_w = dock.width()
        if cur_w < T.DRAWER_MIN_W or width is not None:
            QTimer.singleShot(
                0,
                lambda w=window, d=dock, tw=default_w: (
                    w.resizeDocks([d], [tw], Qt.Orientation.Horizontal)
                    if (w is not None and d is not None and not d.isHidden() and not d.isFloating())
                    else None
                ),
            )


class FloatingToolCard(QFrame):
    """精巧可拖动悬浮工具卡片（挂载于 3D 画布左侧中部，不挤压视口且不阻断画布操作）。

    提供与 QDockWidget 一致的常用方法（widget / setWidget / hide / show / close /
    isHidden / isFloating / visibilityChanged），供原子群、点群、分子表面共用。
    """

    visibilityChanged = Signal(bool)

    _LEFT_MARGIN = 12
    _BOTTOM_MARGIN = 12

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        *,
        width: int = 256,
        anchor: str = "left",
        external: bool = False,
    ):
        super().__init__(parent)
        self.setObjectName("floatingToolCard")
        self.setProperty("floatingCard", True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._preferred_width = int(width)
        self._anchor = anchor if anchor in ("left", "bottom") else "left"
        self._external = bool(external)
        if self._external:
            self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
            self.setWindowTitle(title)
            self.setMinimumWidth(min(520, self._preferred_width))
            self.setMinimumHeight(220)
            self.resize(self._preferred_width, 276)
            self.setStyleSheet(
                "QFrame[floatingCard=\"true\"] { background: #FFFFFF; border-radius: 10px;"
                " border: 1.5px solid #CBD5E1; }"
            )
        elif self._anchor == "left":
            self.setFixedWidth(self._preferred_width)
            self.setStyleSheet(
                "QFrame[floatingCard=\"true\"] { background: #FFFFFF; border-radius: 12px;"
                " border: 1px solid #E5E7EB; border-bottom: 2px solid #D9DFE8; }"
            )
        else:
            self.setMinimumWidth(min(480, self._preferred_width))
            self.resize(self._preferred_width, 280)
            self.setStyleSheet(
                "QFrame[floatingCard=\"true\"] { background: #FFFFFF; border-radius: 12px;"
                " border: 1px solid #E5E7EB; border-bottom: 2px solid #D9DFE8; }"
            )

        self._host: QWidget | None = None
        self._content: QWidget | None = None
        self._drag_origin: QPoint | None = None
        self._user_pos: QPoint | None = None
        self.geometry_source = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 2)
        outer.setSpacing(0)

        # 30px 极简可拖动标题栏
        self._header = QFrame(self)
        self._header.setObjectName("floatingCardHeader")
        self._header.setFixedHeight(32)
        self._header.setCursor(Qt.CursorShape.OpenHandCursor)
        self._header.setStyleSheet(
            f"QFrame#floatingCardHeader {{ background: transparent; border: none;"
            f" border-bottom: 1px solid {T.LINE}; }}"
        )
        hrow = QHBoxLayout(self._header)
        hrow.setContentsMargins(12, 0, 6, 0)
        hrow.setSpacing(4)

        self._title_lbl = QLabel(title, self._header)
        self._title_lbl.setFont(make_font(9.0, 600))
        self._title_lbl.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        self._title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hrow.addWidget(self._title_lbl, 1)

        self._actions_box = QHBoxLayout()
        self._actions_box.setContentsMargins(0, 0, 0, 0)
        self._actions_box.setSpacing(2)
        hrow.addLayout(self._actions_box)

        self.close_button = IconButton(
            draw_line_icon("close", 13, T.TEXT_3), "关闭", self._header, size=22
        )
        self.close_button.clicked.connect(self.hide)
        hrow.addWidget(self.close_button)
        outer.addWidget(self._header)

        self._body_lay = QVBoxLayout()
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        self._body_lay.setSpacing(0)
        outer.addLayout(self._body_lay, 1)

        if self._external:
            grip_row = QHBoxLayout()
            grip_row.setContentsMargins(0, 0, 2, 2)
            grip_row.setSpacing(0)
            grip_row.addStretch(1)
            grip = QSizeGrip(self)
            grip.setFixedSize(12, 12)
            grip_row.addWidget(grip, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
            outer.addLayout(grip_row)

        self._header.installEventFilter(self)
        self.hide()

    def add_action(self, widget: QWidget) -> None:
        self._actions_box.addWidget(widget)

    def setWidget(self, widget: QWidget) -> None:
        if self._content is not None:
            self._body_lay.removeWidget(self._content)
            self._content.setParent(None)
        self._content = widget
        widget.setParent(self)
        self._body_lay.addWidget(widget, 1)
        if not self._external:
            self.adjustSize()

    def widget(self) -> QWidget | None:
        return self._content

    def isFloating(self) -> bool:
        return True

    def attach_to(self, host: QWidget) -> None:
        if self._external:
            owner = host.window() if host is not None else None
            self._host = host
            if owner is not None and self.parentWidget() is not owner:
                was_vis = not self.isHidden()
                self.setParent(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
                if was_vis:
                    self.show()
            if self._user_pos is None:
                self.reposition()
            return
        if self._host is not None and self._host is not host:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
        self._host = host
        self.setParent(host)
        host.installEventFilter(self)
        self.reposition()

    def detach(self, fallback_parent: QWidget | None = None) -> None:
        if self._host is not None:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
            self._host = None
        self.hide()
        if not self._external:
            self.setParent(fallback_parent)

    def reposition(self) -> None:
        if self._external:
            if self._user_pos is not None:
                self.move(self._user_pos)
                if not self.isHidden():
                    self.raise_()
                return
            owner = (self._host.window() if self._host is not None else None) or self.parentWidget()
            screen = (owner.screen() if owner is not None else None) or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
            w = self._preferred_width
            h = max(268, min(330, self.sizeHint().height() + 14))
            if avail is not None:
                w = min(w, max(480, avail.width() - 32))
            self.resize(w, h)
            if owner is not None and avail is not None:
                fg = owner.frameGeometry()
                # 优先摆在主窗口正下方或右侧外部，尽量完全不遮挡主窗口中央分子
                below_y = fg.bottom() + 10
                right_x = fg.right() + 10
                if below_y + h <= avail.bottom() - 4:
                    x = max(avail.left() + 8, min(fg.center().x() - w // 2, avail.right() - w - 8))
                    y = below_y
                elif right_x + w <= avail.right() - 4:
                    x = right_x
                    y = max(avail.top() + 8, min(fg.center().y() - h // 2, avail.bottom() - h - 8))
                else:
                    # 屏幕空间较紧时贴屏幕底沿放置，且仍可随时自由拖到窗口外任意位置
                    x = max(avail.left() + 8, min(fg.center().x() - w // 2, avail.right() - w - 8))
                    y = max(avail.top() + 8, avail.bottom() - h - 12)
                self.move(x, y)
            if not self.isHidden():
                self.raise_()
            return

        host = self._host or self.parentWidget()
        if host is None:
            return
        if self._anchor == "bottom":
            target_w = min(self._preferred_width, max(360, host.width() - 24))
            max_h = max(220, min(360, host.height() - 32))
            hint_h = max(254, min(max_h, self.sizeHint().height() + 10))
            self.resize(target_w, hint_h)
        else:
            max_h = max(160, host.height() - 28)
            hint_h = min(max_h, self.sizeHint().height())
            self.resize(self.width(), hint_h)
        if self._user_pos is not None:
            x = max(8, min(self._user_pos.x(), max(8, host.width() - self.width() - 8)))
            y = max(8, min(self._user_pos.y(), max(8, host.height() - self.height() - 8)))
        elif self._anchor == "bottom":
            x = max(12, (host.width() - self.width()) // 2)
            y = max(12, host.height() - self.height() - self._BOTTOM_MARGIN)
        else:
            x = self._LEFT_MARGIN
            y = max(12, (host.height() - self.height()) // 2)
        self.move(x, y)
        if not self.isHidden():
            self.raise_()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._external or self._user_pos is None:
            self.reposition()
        self.raise_()
        self.visibilityChanged.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.visibilityChanged.emit(False)

    def eventFilter(self, obj, event) -> bool:
        et = event.type()
        if not self._external and obj is self._host and et in (QEvent.Type.Resize, QEvent.Type.Show):
            self.reposition()
        elif obj is self._header:
            if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                base = self.frameGeometry().topLeft() if self._external else self.pos()
                self._drag_origin = event.globalPosition().toPoint() - base
                self._header.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
            if et == QEvent.Type.MouseMove and self._drag_origin is not None:
                pos = event.globalPosition().toPoint() - self._drag_origin
                if not self._external:
                    host = self._host or self.parentWidget()
                    if host is not None:
                        pos = QPoint(
                            max(6, min(pos.x(), max(6, host.width() - self.width() - 6))),
                            max(6, min(pos.y(), max(6, host.height() - self.height() - 6))),
                        )
                self._user_pos = pos
                self.move(pos)
                return True
            if et == QEvent.Type.MouseButtonRelease and self._drag_origin is not None:
                self._drag_origin = None
                self._header.setCursor(Qt.CursorShape.OpenHandCursor)
                return True
        return super().eventFilter(obj, event)


class LightDirectionPad(QWidget):
    """56×56 px 二维球面光位拖拽圆盘（单击/拖拽实时调节主光方向，双击归位当前预设光位）。"""

    directionChanged = Signal(float, float)
    resetRequested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        size: int = 56,
        default_xy: tuple[float, float] = (-0.36, 0.42),
    ):
        super().__init__(parent)
        self.setFixedSize(int(size), int(size))
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._default_xy = (float(default_xy[0]), float(default_xy[1]))
        self._kx, self._ky = self._clamp_xy(*self._default_xy)
        self._dragging = False
        self.setToolTip(tr("拖动圆点调节主光球面方向；双击恢复预设光位"))

    @staticmethod
    def _clamp_xy(kx: float, ky: float) -> tuple[float, float]:
        x = float(kx)
        y = float(ky)
        r = (x * x + y * y) ** 0.5
        if r > 0.90:
            s = 0.90 / r
            x *= s
            y *= s
        return x, y

    def direction_xy(self) -> tuple[float, float]:
        return (self._kx, self._ky)

    def set_default_xy(self, kx: float, ky: float) -> None:
        self._default_xy = self._clamp_xy(kx, ky)

    def set_direction_xy(self, kx: float, ky: float, *, emit: bool = False) -> None:
        nx, ny = self._clamp_xy(kx, ky)
        if abs(nx - self._kx) < 1e-4 and abs(ny - self._ky) < 1e-4:
            return
        self._kx, self._ky = nx, ny
        self.update()
        if emit:
            self.directionChanged.emit(self._kx, self._ky)

    def _update_from_pos(self, pos: QPointF) -> None:
        cx = self.width() * 0.5
        cy = self.height() * 0.5
        rad = max(8.0, min(cx, cy) - 5.0)
        kx = (float(pos.x()) - cx) / rad
        ky = -(float(pos.y()) - cy) / rad
        self.set_direction_xy(kx, ky, emit=True)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_from_pos(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._update_from_pos(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.set_direction_xy(*self._default_xy, emit=True)
            self.resetRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() * 0.5
        cy = self.height() * 0.5
        rad = max(8.0, min(cx, cy) - 4.0)

        hx = cx + self._kx * rad
        hy = cy - self._ky * rad

        grad = QRadialGradient(QPointF(hx, hy), rad * 1.45, QPointF(hx, hy))
        grad.setColorAt(0.0, QColor(T.SURFACE))
        grad.setColorAt(0.42, QColor(T.ACCENT_SOFT))
        grad.setColorAt(0.84, QColor(T.PRESSED))
        grad.setColorAt(1.0, QColor(T.LINE_STRONG))
        p.setPen(QPen(QColor(T.LINE_STRONG), 1.1))
        p.setBrush(grad)
        p.drawEllipse(QPointF(cx, cy), rad, rad)

        grid_pen = QPen(QColor(T.LINE_STRONG), 0.8, Qt.PenStyle.DotLine)
        p.setPen(grid_pen)
        p.drawLine(QPointF(cx - rad + 3.0, cy), QPointF(cx + rad - 3.0, cy))
        p.drawLine(QPointF(cx, cy - rad + 3.0), QPointF(cx, cy + rad - 3.0))

        p.setPen(QPen(QColor(T.ACCENT), 1.1))
        p.drawLine(QPointF(cx, cy), QPointF(hx, hy))

        p.setPen(QPen(QColor(T.SURFACE), 1.5))
        p.setBrush(QColor(T.ACCENT))
        p.drawEllipse(QPointF(hx, hy), 4.3, 4.3)
        p.end()


class RightFlushSubSidebar(QFrame):
    """紧贴右侧主面板左边缘向左展开的次级抽屉（浮于 3D 画布右缘之上，零视口挤压、零 FBO 重分配）。"""

    visibilityChanged = Signal(bool)

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        *,
        width: int = 252,
    ):
        super().__init__(parent)
        self.setObjectName("rightFlushSubSidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._fixed_width = int(width)
        self.setFixedWidth(self._fixed_width)
        self.setStyleSheet(
            f"QFrame#rightFlushSubSidebar {{ background: {T.SURFACE};"
            f" border-top: 1px solid {T.LINE_STRONG};"
            f" border-left: 1px solid {T.LINE_STRONG};"
            f" border-bottom: 1px solid {T.LINE_STRONG};"
            " border-right: none;"
            " border-top-left-radius: 10px;"
            " border-bottom-left-radius: 10px;"
            " border-top-right-radius: 0px;"
            " border-bottom-right-radius: 0px; }"
        )
        apply_shadow(self, blur=20, dy=3)

        self._host: QWidget | None = None
        self._content: QWidget | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 0, 1)
        outer.setSpacing(0)

        self._header = QFrame(self)
        self._header.setObjectName("rightSubSidebarHeader")
        self._header.setFixedHeight(34)
        self._header.setStyleSheet(
            f"QFrame#rightSubSidebarHeader {{ background: {T.SURFACE_ALT}; border: none;"
            f" border-bottom: 1px solid {T.LINE};"
            " border-top-left-radius: 9px; }"
        )
        hrow = QHBoxLayout(self._header)
        hrow.setContentsMargins(11, 0, 6, 0)
        hrow.setSpacing(4)

        self._title_lbl = QLabel(title, self._header)
        self._title_lbl.setFont(make_font(9.0, 600))
        self._title_lbl.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        hrow.addWidget(self._title_lbl, 1)

        self.close_button = IconButton(
            draw_line_icon("close", 13, T.TEXT_3), tr("关闭"), self._header, size=22
        )
        self.close_button.clicked.connect(self.hide)
        hrow.addWidget(self.close_button)
        outer.addWidget(self._header)

        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            f"QScrollArea {{ background: {T.SURFACE}; border: none; }}"
            f"QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px 1px; }}"
            f"QScrollBar::handle:vertical {{ background: {T.LINE_STRONG}; border-radius: 3px; min-height: 24px; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )
        outer.addWidget(self._scroll, 1)
        self.hide()

    def setTitle(self, title: str) -> None:
        self._title_lbl.setText(title)

    def setWidget(self, widget: QWidget | None) -> None:
        if self._content is widget:
            return
        old = self._scroll.takeWidget()
        if old is not None:
            old.hide()
        self._content = widget
        if widget is not None:
            self._scroll.setWidget(widget)
            widget.show()
        self.reposition()

    def clear_widget(self) -> None:
        old = self._scroll.takeWidget()
        if old is not None:
            old.hide()
        self._content = None

    def widget(self) -> QWidget | None:
        return self._content

    def attach_to(self, host: QWidget | None) -> None:
        if host is None:
            return
        if self._host is not None and self._host is not host:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
        self._host = host
        if self.parentWidget() is not host:
            self.setParent(host)
        host.installEventFilter(self)
        self.reposition()

    def detach(self, fallback_parent: QWidget | None = None) -> None:
        if self._host is not None:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
            self._host = None
        self.hide()
        self.clear_widget()
        self.setParent(fallback_parent)

    def reposition(self) -> None:
        host = self._host or self.parentWidget()
        if host is None:
            return
        hw = max(1, int(host.width()))
        hh = max(1, int(host.height()))
        content_h = self._content.sizeHint().height() if self._content is not None else 360
        desired_h = content_h + self._header.height() + 6
        max_h = max(180, hh - 12)
        target_h = min(max_h, max(220, desired_h))
        self.resize(self._fixed_width, target_h)
        # 右边界与 host 右缘 (即右侧主栏左边框) 0px 严丝合缝贴齐，底部与右侧主栏底部对齐
        x = max(0, hw - self.width())
        y = max(6, hh - target_h - 6)
        self.move(x, y)
        if not self.isHidden():
            self.raise_()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.reposition()
        self.raise_()
        self.visibilityChanged.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.visibilityChanged.emit(False)

    def eventFilter(self, obj, event) -> bool:
        if obj is self._host and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.reposition()
        return super().eventFilter(obj, event)
