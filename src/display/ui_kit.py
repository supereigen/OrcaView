# -*- coding: utf-8 -*-
"""display.ui_kit —— ORCA View 2.0 统一界面组件库（「精密实验室」）。

架构约束：仅依赖标准库、PySide6 与 core.ui_tokens（禁止 import app/modules/parsing）。
所有色值、字号、圆角、尺寸均取自 core.ui_tokens，保证跨面板视觉一致与高 DPI 锐利。
"""
from __future__ import annotations

import html
import math
import re
from typing import Iterable

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt,
    QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontDatabase, QFontMetrics, QIcon, QKeyEvent, QPainter,
    QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton, QFrame, QGraphicsDropShadowEffect, QGridLayout,
    QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QStyledItemDelegate,
    QToolButton, QVBoxLayout, QWidget,
)

from core import ui_tokens as T

_KBD_RE = re.compile(r"\[([^\[\]\n]{1,24})\]")


# ---------------------------------------------------------------- 字体 / 阴影 / 富文本

def _qt_weight(weight: int | None) -> QFont.Weight:
    if weight is None or weight <= 400:
        return QFont.Weight.Normal
    if weight <= 500:
        return QFont.Weight.Medium
    if weight <= 600:
        return QFont.Weight.DemiBold
    return QFont.Weight.Bold


def make_font(size_pt: float = T.FONT_BODY, weight: int | None = None,
              *, mono: bool = False) -> QFont:
    """构建统一字体，优先匹配已安装的系统候选字体族。"""
    candidates = T.MONO_FAMILIES if mono else T.FONT_FAMILIES
    try:
        installed = set(QFontDatabase.families())
        ordered = [name for name in candidates if name in installed] or list(candidates)
    except Exception:  # noqa: BLE001
        ordered = list(candidates)
    font = QFont()
    try:
        font.setFamilies(ordered)
    except AttributeError:
        font.setFamily(ordered[0])
    font.setPointSizeF(float(size_pt))
    if weight is not None:
        font.setWeight(_qt_weight(weight))
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def apply_shadow(widget: QWidget, blur: int = T.SHADOW_BLUR,
                 dy: int = T.SHADOW_OFFSET_Y) -> QGraphicsDropShadowEffect:
    """为浮层/悬浮胶囊挂载柔和自然投影。"""
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(float(blur))
    eff.setOffset(0.0, float(dy))
    r, g, b, a = T.SHADOW_RGBA
    eff.setColor(QColor(r, g, b, a))
    widget.setGraphicsEffect(eff)
    return eff


def rich_kbd(text: str) -> str:
    """将 `[Esc]` 等方括号按键提示转为内联键帽 HTML，其余文本安全转义。"""
    if not text:
        return ""
    parts: list[str] = []
    pos = 0
    chip_style = (
        f"background-color:{T.SURFACE}; color:{T.TEXT_2}; "
        f"border:1px solid {T.LINE_STRONG}; border-radius:4px; "
        f"padding:0px 4px; font-size:8pt; font-weight:600;"
    )
    for m in _KBD_RE.finditer(text):
        if m.start() > pos:
            parts.append(html.escape(text[pos:m.start()]))
        key_txt = html.escape(m.group(1))
        parts.append(f'<span style="{chip_style}">&nbsp;{key_txt}&nbsp;</span>')
        pos = m.end()
    if pos < len(text):
        parts.append(html.escape(text[pos:]))
    return "".join(parts).replace("\n", "<br/>")


# ---------------------------------------------------------------- 通用线性图标

def draw_line_icon(name: str, size: int = T.ICON_SIZE, color: str = T.TEXT_2) -> QIcon:
    """生成 2x 高 DPI 线性矢量图标（24×24 逻辑坐标系，描边 1.6px 圆角线帽）。"""
    known = {
        "close", "chevron_up", "chevron_down", "chevron_left", "chevron_right", "more", "plus", "search",
        "info", "check", "eye", "eye_off", "undo", "redo", "reset_view",
        "cursor", "box_select", "lasso", "trash", "save", "sparkle",
        "settings", "help", "dock_in", "pop_out", "globe", "sliders",
        "cpu", "mouse", "folder", "wrench", "history", "reverse",
    }
    if name not in known:
        return QIcon()

    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(float(dpr))

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = size / 24.0
    p.scale(scale, scale)

    ink = QColor(color)
    pen = QPen(ink, 1.65, Qt.PenStyle.SolidLine,
               Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name == "close":
        p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
        p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))

    elif name == "reverse":
        for _ in range(2):
            p.drawLine(QPointF(3, 8), QPointF(21, 8))
            p.drawLine(QPointF(17, 4), QPointF(21, 8))
            p.translate(24, 24)
            p.rotate(180)

    elif name in ("chevron_up", "chevron_down"):
        if name == "chevron_up":
            p.translate(0, 24)
            p.scale(1, -1)
        path = QPainterPath(QPointF(6.5, 9.5))
        path.lineTo(12.0, 15.0)
        path.lineTo(17.5, 9.5)
        p.drawPath(path)

    elif name == "chevron_left":
        path = QPainterPath(QPointF(14.5, 6.5))
        path.lineTo(9.0, 12.0)
        path.lineTo(14.5, 17.5)
        p.drawPath(path)

    elif name == "chevron_right":
        path = QPainterPath(QPointF(9.5, 6.5))
        path.lineTo(15.0, 12.0)
        path.lineTo(9.5, 17.5)
        p.drawPath(path)

    elif name == "history":
        p.drawEllipse(QPointF(12, 12), 9, 9)
        p.drawLine(QPointF(12, 6.5), QPointF(12, 12))
        p.drawLine(QPointF(12, 12), QPointF(16, 14.5))

    elif name == "more":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        for x in (6.5, 12.0, 17.5):
            p.drawEllipse(QPointF(x, 12.0), 1.45, 1.45)

    elif name == "plus":
        p.drawLine(QPointF(12.0, 5.5), QPointF(12.0, 18.5))
        p.drawLine(QPointF(5.5, 12.0), QPointF(18.5, 12.0))

    elif name == "search":
        p.drawEllipse(QPointF(10.8, 10.8), 5.8, 5.8)
        p.drawLine(QPointF(15.2, 15.2), QPointF(19.5, 19.5))

    elif name == "info":
        p.drawEllipse(QPointF(12.0, 12.0), 8.2, 8.2)
        p.drawLine(QPointF(12.0, 11.2), QPointF(12.0, 16.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(12.0, 8.2), 1.05, 1.05)

    elif name == "check":
        path = QPainterPath(QPointF(5.5, 12.5))
        path.lineTo(10.0, 17.0)
        path.lineTo(18.8, 7.5)
        p.drawPath(path)

    elif name == "eye":
        path = QPainterPath(QPointF(3.0, 12.0))
        path.quadTo(12.0, 4.2, 21.0, 12.0)
        path.quadTo(12.0, 19.8, 3.0, 12.0)
        p.drawPath(path)
        p.drawEllipse(QPointF(12.0, 12.0), 2.7, 2.7)

    elif name == "eye_off":
        path = QPainterPath(QPointF(3.0, 12.0))
        path.quadTo(12.0, 4.8, 21.0, 12.0)
        path.quadTo(12.0, 19.2, 3.0, 12.0)
        p.drawPath(path)
        p.drawLine(QPointF(4.8, 19.2), QPointF(19.2, 4.8))

    elif name == "undo":
        path = QPainterPath(QPointF(9.0, 6.5))
        path.lineTo(4.8, 10.5)
        path.lineTo(9.0, 14.5)
        p.drawPath(path)
        arc = QPainterPath(QPointF(5.4, 10.5))
        arc.lineTo(14.5, 10.5)
        arc.cubicTo(19.5, 10.5, 19.5, 18.0, 14.0, 18.0)
        arc.lineTo(9.5, 18.0)
        p.drawPath(arc)

    elif name == "redo":
        path = QPainterPath(QPointF(15.0, 6.5))
        path.lineTo(19.2, 10.5)
        path.lineTo(15.0, 14.5)
        p.drawPath(path)
        arc = QPainterPath(QPointF(18.6, 10.5))
        arc.lineTo(9.5, 10.5)
        arc.cubicTo(4.5, 10.5, 4.5, 18.0, 10.0, 18.0)
        arc.lineTo(14.5, 18.0)
        p.drawPath(arc)

    elif name == "reset_view":
        p.drawArc(QRectF(4.8, 4.8, 14.4, 14.4), 35 * 16, 285 * 16)
        p.drawLine(QPointF(18.0, 5.2), QPointF(18.3, 9.6))
        p.drawLine(QPointF(18.3, 9.6), QPointF(13.9, 9.2))

    elif name == "cursor":
        path = QPainterPath(QPointF(6.0, 4.5))
        path.lineTo(6.0, 18.2)
        path.lineTo(9.8, 14.6)
        path.lineTo(13.2, 19.8)
        path.lineTo(15.4, 18.6)
        path.lineTo(12.2, 13.5)
        path.lineTo(17.5, 13.2)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "box_select":
        dash_pen = QPen(ink, 1.55, Qt.PenStyle.DashLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(dash_pen)
        p.drawRoundedRect(QRectF(4.5, 4.5, 15.0, 15.0), 2.2, 2.2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(9.5, 10.0), 1.6, 1.6)
        p.drawEllipse(QPointF(14.5, 14.0), 1.6, 1.6)

    elif name == "lasso":
        # 自由形状套索：不规则手绘虚线闭合圈 + 左下垂落的绳尾与绳结（避免与放大镜圆环混淆）
        dash_pen = QPen(ink, 1.5, Qt.PenStyle.DashLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        dash_pen.setDashPattern([2.2, 1.6])
        p.setPen(dash_pen)
        loop = QPainterPath(QPointF(7.4, 15.4))
        loop.cubicTo(3.4, 13.4, 3.8, 6.6, 9.0, 5.0)
        loop.cubicTo(12.4, 4.0, 14.6, 6.4, 17.0, 5.6)
        loop.cubicTo(20.6, 4.6, 21.4, 10.4, 19.0, 12.6)
        loop.cubicTo(16.6, 14.8, 12.8, 13.2, 11.0, 15.0)
        loop.cubicTo(9.9, 16.0, 8.6, 16.0, 7.4, 15.4)
        p.drawPath(loop)
        p.setPen(pen)
        tail = QPainterPath(QPointF(7.4, 15.4))
        tail.cubicTo(5.0, 16.8, 8.6, 18.4, 6.6, 20.2)
        p.drawPath(tail)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(6.2, 20.6), 1.45, 1.45)

    elif name == "trash":
        p.drawLine(QPointF(4.8, 7.0), QPointF(19.2, 7.0))
        p.drawLine(QPointF(9.5, 4.5), QPointF(14.5, 4.5))
        path = QPainterPath(QPointF(6.5, 7.0))
        path.lineTo(7.4, 18.6)
        path.quadTo(7.5, 19.8, 8.8, 19.8)
        path.lineTo(15.2, 19.8)
        path.quadTo(16.5, 19.8, 16.6, 18.6)
        path.lineTo(17.5, 7.0)
        p.drawPath(path)
        p.drawLine(QPointF(10.2, 10.5), QPointF(10.2, 16.2))
        p.drawLine(QPointF(13.8, 10.5), QPointF(13.8, 16.2))

    elif name == "save":
        tray = QPainterPath(QPointF(4.4, 14.2))
        tray.lineTo(4.4, 17.4)
        tray.quadTo(4.4, 19.2, 6.2, 19.2)
        tray.lineTo(17.8, 19.2)
        tray.quadTo(19.6, 19.2, 19.6, 17.4)
        tray.lineTo(19.6, 14.2)
        p.drawPath(tray)
        p.drawLine(QPointF(12.0, 5.0), QPointF(12.0, 14.8))
        p.drawLine(QPointF(8.6, 11.6), QPointF(12.0, 15.0))
        p.drawLine(QPointF(15.4, 11.6), QPointF(12.0, 15.0))

    elif name == "sparkle":
        path = QPainterPath(QPointF(12.0, 3.5))
        path.quadTo(12.6, 11.4, 20.5, 12.0)
        path.quadTo(12.6, 12.6, 12.0, 20.5)
        path.quadTo(11.4, 12.6, 3.5, 12.0)
        path.quadTo(11.4, 11.4, 12.0, 3.5)
        p.drawPath(path)

    elif name == "settings":
        # 现代极简齿轮图标
        p.drawEllipse(QPointF(12.0, 12.0), 3.1, 3.1)
        p.drawEllipse(QPointF(12.0, 12.0), 6.2, 6.2)
        for k in range(8):
            th = math.radians(k * 45.0)
            x1 = 12.0 + 6.4 * math.cos(th)
            y1 = 12.0 + 6.4 * math.sin(th)
            x2 = 12.0 + 8.9 * math.cos(th)
            y2 = 12.0 + 8.9 * math.sin(th)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    elif name == "help":
        # 圆形问号图标
        p.drawEllipse(QPointF(12.0, 12.0), 8.4, 8.4)
        qpath = QPainterPath(QPointF(9.4, 9.6))
        qpath.cubicTo(9.4, 7.4, 14.6, 7.4, 14.6, 9.8)
        qpath.cubicTo(14.6, 11.4, 12.0, 11.8, 12.0, 13.7)
        p.drawPath(qpath)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(12.0, 16.7), 1.15, 1.15)

    elif name == "dock_in":
        # 停靠回面板图标（外框 + 向右停靠箭头）
        p.drawRoundedRect(QRectF(4.0, 5.0, 16.0, 14.0), 2.2, 2.2)
        p.drawLine(QPointF(14.0, 5.0), QPointF(14.0, 19.0))
        p.drawLine(QPointF(7.0, 12.0), QPointF(11.6, 12.0))
        p.drawLine(QPointF(9.6, 9.8), QPointF(11.8, 12.0))
        p.drawLine(QPointF(9.6, 14.2), QPointF(11.8, 12.0))

    elif name == "pop_out":
        # 弹出独立窗口图标
        p.drawRoundedRect(QRectF(4.5, 8.0, 11.5, 11.5), 2.0, 2.0)
        p.drawLine(QPointF(11.5, 12.5), QPointF(19.0, 5.0))
        p.drawLine(QPointF(14.5, 5.0), QPointF(19.0, 5.0))
        p.drawLine(QPointF(19.0, 5.0), QPointF(19.0, 9.5))

    elif name == "globe":
        p.drawEllipse(QPointF(12.0, 12.0), 8.0, 8.0)
        p.drawEllipse(QPointF(12.0, 12.0), 3.6, 8.0)
        p.drawLine(QPointF(4.4, 12.0), QPointF(19.6, 12.0))

    elif name == "sliders":
        for y, kx in ((7.5, 9.0), (12.0, 15.0), (16.5, 10.5)):
            p.drawLine(QPointF(4.5, y), QPointF(19.5, y))
            p.setBrush(QColor(T.SURFACE))
            p.drawEllipse(QPointF(kx, y), 2.1, 2.1)
            p.setBrush(Qt.BrushStyle.NoBrush)

    elif name == "cpu":
        p.drawRoundedRect(QRectF(7.0, 7.0, 10.0, 10.0), 1.8, 1.8)
        for v in (9.5, 14.5):
            p.drawLine(QPointF(v, 4.0), QPointF(v, 7.0))
            p.drawLine(QPointF(v, 17.0), QPointF(v, 20.0))
            p.drawLine(QPointF(4.0, v), QPointF(7.0, v))
            p.drawLine(QPointF(17.0, v), QPointF(20.0, v))

    elif name == "mouse":
        p.drawRoundedRect(QRectF(7.0, 4.0, 10.0, 16.0), 5.0, 5.0)
        p.drawLine(QPointF(12.0, 7.2), QPointF(12.0, 10.4))

    elif name == "folder":
        path = QPainterPath(QPointF(4.0, 7.0))
        path.lineTo(9.5, 7.0)
        path.lineTo(11.3, 9.2)
        path.lineTo(20.0, 9.2)
        path.lineTo(20.0, 18.2)
        path.lineTo(4.0, 18.2)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "wrench":
        p.drawLine(QPointF(6.5, 17.5), QPointF(14.5, 9.5))
        p.drawArc(QRectF(12.5, 4.0, 7.5, 7.5), 40 * 16, 260 * 16)

    elif name == "refresh":
        p.drawArc(QRectF(4.5, 4.5, 15.0, 15.0), 30 * 16, 130 * 16)
        p.drawArc(QRectF(4.5, 4.5, 15.0, 15.0), 210 * 16, 130 * 16)
        # 顶部右侧与底部左侧箭头
        p.drawLine(QPointF(18.8, 5.2), QPointF(18.6, 8.6))
        p.drawLine(QPointF(18.8, 8.6), QPointF(15.4, 8.2))
        p.drawLine(QPointF(5.2, 18.8), QPointF(5.4, 15.4))
        p.drawLine(QPointF(5.2, 15.4), QPointF(8.6, 15.8))

    p.end()
    return QIcon(pm)


# ---------------------------------------------------------------- 按钮族

class IconButton(QToolButton):
    """28×28 透明底线性图标按钮，支持悬停、按下与可选中态。"""

    def __init__(self, icon: QIcon | None = None, tooltip: str = "",
                 parent: QWidget | None = None, *, size: int = T.ICON_BUTTON):
        super().__init__(parent)
        self.setObjectName("uiIconButton")
        if icon is not None:
            self.setIcon(icon)
        icon_dim = max(14, min(T.ICON_SIZE, size - 8))
        self.setIconSize(QSize(icon_dim, icon_dim))
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)
        if tooltip:
            self.setToolTip(tooltip)
        self.setStyleSheet(
            f"QToolButton#uiIconButton {{"
            f"  background: transparent; border: none; border-radius: {T.RADIUS_CONTROL}px;"
            f"  padding: 0px; color: {T.TEXT_2};"
            f"}}"
            f"QToolButton#uiIconButton:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
            f"QToolButton#uiIconButton:pressed {{ background: {T.PRESSED}; }}"
            f"QToolButton#uiIconButton:checked {{"
            f"  background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
            f"  border: 1px solid {T.ACCENT_RING};"
            f"}}"
            f"QToolButton#uiIconButton:disabled {{ background: transparent; color: {T.TEXT_3}; }}"
            f"QToolButton#uiIconButton::menu-indicator {{ image: none; width: 0px; }}"
        )


def _setup_action_button(btn: QPushButton, obj_name: str, qss: str,
                         weight: int | None = None) -> None:
    btn.setObjectName(obj_name)
    btn.setFont(make_font(T.FONT_BODY, weight))
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setStyleSheet(qss)
    btn.setFixedHeight(T.CONTROL_H)


class PrimaryButton(QPushButton):
    """品牌蓝主操作按钮。"""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        _setup_action_button(
            self, "uiPrimaryBtn",
            f"QPushButton#uiPrimaryBtn {{"
            f"  background: {T.ACCENT}; color: #FFFFFF; border: 1px solid {T.ACCENT};"
            f"  border-radius: {T.RADIUS_CONTROL}px; padding: 0 14px;"
            f"  min-height: {T.CONTROL_H - 2}px; font-weight: 600;"
            f"}}"
            f"QPushButton#uiPrimaryBtn:hover {{ background: {T.ACCENT_HOVER}; border-color: {T.ACCENT_HOVER}; }}"
            f"QPushButton#uiPrimaryBtn:pressed {{ background: {T.ACCENT_PRESSED}; border-color: {T.ACCENT_PRESSED}; }}"
            f"QPushButton#uiPrimaryBtn:disabled {{ background: {T.LINE_STRONG}; border-color: {T.LINE_STRONG}; color: #FFFFFF; }}",
            weight=600,
        )


class SecondaryButton(QPushButton):
    """白底描边次操作按钮。"""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        _setup_action_button(
            self, "uiSecondaryBtn",
            f"QPushButton#uiSecondaryBtn {{"
            f"  background: {T.SURFACE}; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG};"
            f"  border-radius: {T.RADIUS_CONTROL}px; padding: 0 14px;"
            f"  min-height: {T.CONTROL_H - 2}px;"
            f"}}"
            f"QPushButton#uiSecondaryBtn:hover {{ background: {T.HOVER}; border-color: {T.LINE_STRONG}; }}"
            f"QPushButton#uiSecondaryBtn:pressed {{ background: {T.PRESSED}; }}"
            f"QPushButton#uiSecondaryBtn:checked {{"
            f"  background: {T.ACCENT_SOFT}; border-color: {T.ACCENT_RING};"
            f"  color: {T.ACCENT}; font-weight: 600;"
            f"}}"
            f"QPushButton#uiSecondaryBtn:disabled {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT_3}; border-color: {T.LINE}; }}",
        )


class GhostButton(QPushButton):
    """无描边幽灵按钮。"""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        _setup_action_button(
            self, "uiGhostBtn",
            f"QPushButton#uiGhostBtn {{"
            f"  background: transparent; color: {T.TEXT_2}; border: none;"
            f"  border-radius: {T.RADIUS_CONTROL}px; padding: 0 10px;"
            f"  min-height: {T.CONTROL_H}px;"
            f"}}"
            f"QPushButton#uiGhostBtn:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
            f"QPushButton#uiGhostBtn:pressed {{ background: {T.PRESSED}; color: {T.TEXT}; }}"
            f"QPushButton#uiGhostBtn:disabled {{ background: transparent; color: {T.TEXT_3}; }}"
            f"QPushButton#uiGhostBtn::menu-indicator {{ image: none; width: 0px; }}",
        )


class DangerButton(QPushButton):
    """危险操作按钮（红字，悬停浅红底）。"""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        _setup_action_button(
            self, "uiDangerBtn",
            f"QPushButton#uiDangerBtn {{"
            f"  background: transparent; color: {T.DANGER}; border: 1px solid transparent;"
            f"  border-radius: {T.RADIUS_CONTROL}px; padding: 0 12px;"
            f"  min-height: {T.CONTROL_H - 2}px; font-weight: 500;"
            f"}}"
            f"QPushButton#uiDangerBtn:hover {{ background: {T.DANGER_SOFT}; border-color: {T.DANGER_SOFT}; }}"
            f"QPushButton#uiDangerBtn:pressed {{ background: #FEE2E2; }}"
            f"QPushButton#uiDangerBtn:disabled {{ background: transparent; color: {T.TEXT_3}; }}",
        )


# ---------------------------------------------------------------- 抽屉页眉 / 分区 / 卡片

class PanelHeader(QWidget):
    """抽屉与检查器统一标题栏（48 px，底部 1px 细线，仅保留操作按钮与 × 关闭）。"""

    close_requested = Signal()

    def __init__(self, title: str, subtitle: str | None = None,
                 parent: QWidget | None = None, *, show_close: bool = True):
        super().__init__(parent)
        self.setObjectName("uiPanelHeader")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(T.PANEL_HEADER_H)
        self.setStyleSheet(
            f"QWidget#uiPanelHeader {{ background: {T.SURFACE}; border-bottom: 1px solid {T.LINE}; }}"
        )

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(T.PANEL_PAD_H, 0, T.SPACE_3, 0)
        self._row.setSpacing(T.SPACE_2)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(1)
        text_box.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self._title_lbl = QLabel(title, self)
        self._title_lbl.setFont(make_font(T.FONT_TITLE, 600))
        self._title_lbl.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        self._title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_box.addWidget(self._title_lbl)

        self._sub_lbl = QLabel(subtitle or "", self)
        self._sub_lbl.setFont(make_font(T.FONT_CAPTION))
        self._sub_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
        self._sub_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._sub_lbl.setVisible(bool(subtitle))
        text_box.addWidget(self._sub_lbl)

        self._row.addLayout(text_box, 1)

        self._actions_box = QHBoxLayout()
        self._actions_box.setContentsMargins(0, 0, 0, 0)
        self._actions_box.setSpacing(T.SPACE_1)
        self._row.addLayout(self._actions_box, 0)

        self.close_button = IconButton(draw_line_icon("close", 16, T.TEXT_2), "关闭面板", self)
        self.close_button.clicked.connect(self.close_requested.emit)
        self.close_button.setVisible(show_close)
        self._row.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        hint.setHeight(T.PANEL_HEADER_H)
        return hint

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        hint.setHeight(T.PANEL_HEADER_H)
        return hint

    def set_title(self, title: str) -> None:
        self._title_lbl.setText(title)

    def set_subtitle(self, subtitle: str | None) -> None:
        self._sub_lbl.setText(subtitle or "")
        self._sub_lbl.setVisible(bool(subtitle))

    def add_action(self, widget: QWidget) -> None:
        self._actions_box.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)


class Section(QWidget):
    """面板语义分区：低调小型标题 + 右侧可选动作 + 内容区。"""

    def __init__(self, title: str | None = None, trailing: QWidget | None = None,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("uiSection")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(T.ITEM_GAP)

        self._hdr = QWidget(self)
        hdr_row = QHBoxLayout(self._hdr)
        hdr_row.setContentsMargins(0, 0, 0, 0)
        hdr_row.setSpacing(T.SPACE_2)

        self._title_lbl = QLabel(title or "", self._hdr)
        f = make_font(T.FONT_SECTION, 600)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, T.SECTION_LETTER_SPACING)
        self._title_lbl.setFont(f)
        self._title_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
        hdr_row.addWidget(self._title_lbl, 1, Qt.AlignmentFlag.AlignVCenter)

        if trailing is not None:
            hdr_row.addWidget(trailing, 0, Qt.AlignmentFlag.AlignVCenter)
        self._hdr.setVisible(bool(title) or trailing is not None)
        outer.addWidget(self._hdr)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(T.ITEM_GAP)
        outer.addLayout(self.body)

    def set_title(self, title: str) -> None:
        self._title_lbl.setText(title)
        self._hdr.setVisible(bool(title))

    def addWidget(self, widget: QWidget, stretch: int = 0) -> None:
        self.body.addWidget(widget, stretch)

    def addLayout(self, layout) -> None:
        self.body.addLayout(layout)


class Card(QFrame):
    """圆角白底容器卡片，支持激活态高亮描边。"""

    def __init__(self, parent: QWidget | None = None, *, pad: int = T.SPACE_3):
        super().__init__(parent)
        self.setObjectName("uiCard")
        self._active = False
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(pad, pad, pad, pad)
        self.body.setSpacing(T.ITEM_GAP)
        self._apply_style()

    def _apply_style(self) -> None:
        if self._active:
            self.setStyleSheet(
                f"QFrame#uiCard {{ background: {T.ACCENT_SOFT}; "
                f"border: 1.5px solid {T.ACCENT_RING}; border-radius: {T.RADIUS_TILE}px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#uiCard {{ background: {T.SURFACE}; "
                f"border: 1px solid {T.LINE}; border-radius: {T.RADIUS_TILE}px; }}"
            )

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if self._active == active:
            return
        self._active = active
        self._apply_style()

    def is_active(self) -> bool:
        return self._active


# ---------------------------------------------------------------- 键值属性栅格与表单栅格

class PropertyGrid(QWidget):
    """两列只读属性表（左标签定宽次要色，右值可选择复制）。"""

    def __init__(self, parent: QWidget | None = None, *, label_width: int = T.FORM_LABEL_W):
        super().__init__(parent)
        self._label_width = label_width
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(T.SPACE_3)
        self._grid.setVerticalSpacing(2)
        self._grid.setColumnStretch(1, 1)
        self._rows: dict[str, QWidget] = {}
        self._count = 0

    def add_row(self, label: str, value) -> QWidget:
        lbl = QLabel(label, self)
        lbl.setFixedWidth(self._label_width)
        lbl.setWordWrap(True)
        lbl.setMinimumHeight(26)
        lbl.setFont(make_font(T.FONT_BODY))
        lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        if isinstance(value, QWidget):
            val_w = value
        else:
            val_w = QLabel(str(value), self)
            val_w.setMinimumHeight(26)
            val_w.setFont(make_font(T.FONT_BODY))
            val_w.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
            val_w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val_w.setWordWrap(True)
            val_w.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self._grid.addWidget(lbl, self._count, 0, Qt.AlignmentFlag.AlignTop)
        self._grid.addWidget(val_w, self._count, 1, Qt.AlignmentFlag.AlignVCenter)
        self._rows[label] = val_w
        self._count += 1
        return val_w

    def set_value(self, label: str, value: str) -> None:
        widget = self._rows.get(label)
        if isinstance(widget, QLabel):
            widget.setText(str(value))

    def clear(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._rows.clear()
        self._count = 0


def align_field_labels(labels, *, floor=0, limit=176):
    """Fit one logical column independently of field and group visibility."""
    labels = list(labels)

    def width(label):
        return max(
            (label.fontMetrics().horizontalAdvance(line) for line in label.text().splitlines()),
            default=0,
        )

    common = min(limit, max([floor] + [width(label) + 8 for label in labels]))
    for label in labels:
        label.setWordWrap(width(label) > common - 2)
        if label.minimumWidth() != common or label.maximumWidth() != common:
            label.setFixedWidth(common)
    return common


class FormGrid(QWidget):
    """表单两列栅格（左标签 84px，右控件伸展且统一 30px 最小高度）。"""

    def __init__(self, parent: QWidget | None = None, *, label_width: int = T.FORM_LABEL_W):
        super().__init__(parent)
        self._label_width = label_width
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(T.ITEM_GAP)
        self._grid.setColumnStretch(1, 1)
        self._count = 0

    def add_row(self, label: str, widget: QWidget) -> None:
        lbl = QLabel(label, self)
        lbl.setFixedWidth(self._label_width)
        lbl.setProperty("formCaption",True)
        lbl.setFont(make_font(T.FONT_BODY))
        lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if widget.minimumHeight() < T.CONTROL_H:
            widget.setMinimumHeight(T.CONTROL_H)
        self._grid.addWidget(lbl, self._count, 0)
        self._grid.addWidget(widget, self._count, 1)
        self._count += 1

    def add_full(self, widget: QWidget) -> None:
        self._grid.addWidget(widget, self._count, 0, 1, 2)
        self._count += 1


# ---------------------------------------------------------------- 建模工具卡片

class ToolTile(QToolButton):
    """自绘建模工具卡：上方图标、下方标签、右上角快捷键角标。"""

    def __init__(self, icon: QIcon | None, label: str, shortcut: str | None = None,
                 parent: QWidget | None = None, *, checkable: bool = True):
        super().__init__(parent)
        if icon is not None:
            self.setIcon(icon)
        self.setText(label)
        self._shortcut = shortcut or ""
        self._hovered = False
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(T.TOOL_TILE_W - 10, T.TOOL_TILE_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(T.TOOL_TILE_H)

    def sizeHint(self) -> QSize:
        return QSize(T.TOOL_TILE_W, T.TOOL_TILE_H)

    def set_shortcut_text(self, shortcut: str | None) -> None:
        self._shortcut = shortcut or ""
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if not self.isEnabled():
            p.setOpacity(0.42)

        checked = self.isChecked()
        down = self.isDown()
        rect = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)

        if checked:
            bg = QColor(T.ACCENT_SOFT)
            border = QColor(T.ACCENT_RING)
            border_w = 1.5
            txt_color = QColor(T.ACCENT)
            sc_color = QColor(T.ACCENT)
        elif down:
            bg = QColor(T.PRESSED)
            border = QColor(T.LINE_STRONG)
            border_w = 1.0
            txt_color = QColor(T.TEXT)
            sc_color = QColor(T.TEXT_3)
        elif self._hovered and self.isEnabled():
            bg = QColor(T.HOVER)
            border = QColor(T.LINE_STRONG)
            border_w = 1.0
            txt_color = QColor(T.TEXT)
            sc_color = QColor(T.TEXT_3)
        else:
            bg = QColor(T.SURFACE)
            border = QColor(T.LINE)
            border_w = 1.0
            txt_color = QColor(T.TEXT)
            sc_color = QColor(T.TEXT_3)

        p.setPen(QPen(border, border_w))
        p.setBrush(bg)
        p.drawRoundedRect(rect, T.RADIUS_TILE, T.RADIUS_TILE)

        w, h = self.width(), self.height()

        # 快捷键角标（右上角）
        if self._shortcut:
            p.setFont(make_font(7.2, 600 if checked else 500))
            p.setPen(sc_color)
            p.drawText(QRectF(4, 3, w - 9, 14),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                       self._shortcut)

        # 图标（居中偏上）
        icon = self.icon()
        if not icon.isNull():
            icon_sz = 22
            ix = int(round((w - icon_sz) / 2.0))
            iy = max(7, int(round(h * 0.16)))
            mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
            icon.paint(p, QRect(ix, iy, icon_sz, icon_sz), Qt.AlignmentFlag.AlignCenter, mode)

        # 标签（居中偏下）
        lbl_font = make_font(T.FONT_CAPTION, 600 if checked else 400)
        p.setFont(lbl_font)
        p.setPen(txt_color)
        fm = QFontMetrics(lbl_font)
        elided = fm.elidedText(self.text(), Qt.TextElideMode.ElideRight, max(20, w - 10))
        p.drawText(QRectF(5, h - 22, w - 10, 17),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                   elided)
        p.end()


# ---------------------------------------------------------------- 分段控件与检查器胶囊标签

class _SegmentButton(QPushButton):
    """分段控件与胶囊标签内部按键。"""

    def __init__(self, key: str, label: str, icon: QIcon | None = None,
                 parent: QWidget | None = None, *, pad_h: int = 8):
        super().__init__(label, parent)
        self.key = key
        self.setObjectName("uiSegmentBtn")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if icon is not None and not icon.isNull():
            self.setIcon(icon)
            self.setIconSize(QSize(15, 15))
        self.setFont(make_font(T.FONT_CAPTION))
        self._pad_h = pad_h
        self._apply(False)

    def _apply(self, active: bool) -> None:
        self.setFont(make_font(T.FONT_CAPTION, 600 if active else 400))
        if active:
            self.setStyleSheet(
                f"QPushButton#uiSegmentBtn {{"
                f"  background: {T.SURFACE}; color: {T.TEXT}; font-weight: 600;"
                f"  border: 1px solid {T.LINE_STRONG}; border-radius: {T.RADIUS_CONTROL}px;"
                f"  padding: 0 {self._pad_h}px;"
                f"}}"
            )
        else:
            self.setStyleSheet(
                f"QPushButton#uiSegmentBtn {{"
                f"  background: transparent; color: {T.TEXT_2};"
                f"  border: 1px solid transparent; border-radius: {T.RADIUS_CONTROL}px;"
                f"  padding: 0 {self._pad_h}px;"
                f"}}"
                f"QPushButton#uiSegmentBtn:hover {{ color: {T.TEXT}; background: rgba(255,255,255,0.55); }}"
                f"QPushButton#uiSegmentBtn:disabled {{ color: {T.TEXT_3}; }}"
            )


class SegmentedControl(QFrame):
    """等宽分段选择器（轨道下沉，选中项白底抬升）。支持 `allow_deselect` 再次点击取消。"""

    currentChanged = Signal(str)

    def __init__(self, items: Iterable[tuple], parent: QWidget | None = None,
                 *, allow_deselect: bool = False, compact: bool = False):
        super().__init__(parent)
        self.setObjectName("uiSegmentedTrack")
        self._allow_deselect = bool(allow_deselect)
        self._compact = bool(compact)
        self._current = ""
        self._btns: dict[str, _SegmentButton] = {}
        self._order: list[str] = []

        h = T.CONTROL_H_COMPACT if compact else T.CONTROL_H
        self.setFixedHeight(h)
        self.setStyleSheet(
            f"QFrame#uiSegmentedTrack {{"
            f"  background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE};"
            f"  border-radius: {T.RADIUS_TILE}px;"
            f"}}"
        )

        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(2)

        for entry in items:
            key = str(entry[0])
            label = str(entry[1])
            icon = entry[2] if len(entry) >= 3 else None
            btn = _SegmentButton(key, label, icon, self, pad_h=6 if compact else 8)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            btn.clicked.connect(lambda _=False, k=key: self._on_click(k))
            row.addWidget(btn, 1)
            self._btns[key] = btn
            self._order.append(key)

        if self._order and not self._allow_deselect:
            self.set_current(self._order[0], emit=False)

    def current(self) -> str:
        return self._current

    def set_current(self, key: str, emit: bool = False) -> None:
        key = str(key or "")
        if key and key not in self._btns:
            return
        if not key and key not in self._btns and not self._allow_deselect:
            return
        changed = (self._current != key)
        self._current = key
        for k, btn in self._btns.items():
            active = (k == key)
            btn.blockSignals(True)
            btn.setChecked(active)
            btn.blockSignals(False)
            btn._apply(active)
        if emit and changed:
            self.currentChanged.emit(self._current)

    def take_button(self, key: str, parent: QWidget) -> QPushButton:
        """Show an auxiliary action outside the track, retaining selection state."""
        button = self._btns[key]
        self.layout().removeWidget(button)
        button.setParent(parent)
        return button

    def set_item_enabled(self, key: str, enabled: bool) -> None:
        btn = self._btns.get(key)
        if btn is not None:
            btn.setEnabled(bool(enabled))

    def set_item_tooltip(self, key: str, text: str) -> None:
        btn = self._btns.get(key)
        if btn is not None:
            btn.setToolTip(text)

    def set_item_label(self, key: str, text: str) -> None:
        btn = self._btns.get(key)
        if btn is not None:
            btn.setText(str(text))

    def _on_click(self, key: str) -> None:
        if key == self._current:
            if self._allow_deselect:
                self.set_current("", emit=True)
            else:
                # 保持选中视觉
                btn = self._btns[key]
                btn.blockSignals(True)
                btn.setChecked(True)
                btn.blockSignals(False)
            return
        self.set_current(key, emit=True)


class _WheelHScrollArea(QScrollArea):
    """隐藏滚动条且支持滚轮横移的横向滚动容器。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y() or event.angleDelta().x()
        bar = self.horizontalScrollBar()
        if delta and bar.maximum() > 0:
            bar.setValue(bar.value() - int(delta * 0.6))
            event.accept()
            return
        super().wheelEvent(event)


class SegmentedTabs(QFrame):
    """检查器胶囊标签栏：轨道下沉、段宽自适应文字、滚轮横移无滚动箭头。"""

    currentChanged = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("uiSegmentedTabs")
        self.setFixedHeight(T.CONTROL_H + 2)
        self.setStyleSheet(
            f"QFrame#uiSegmentedTabs {{"
            f"  background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE};"
            f"  border-radius: {T.RADIUS_TILE}px;"
            f"}}"
        )
        outer = QHBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 2)
        outer.setSpacing(0)

        self._scroll = _WheelHScrollArea(self)
        self._scroll.setObjectName("ukSegScroll")
        self._scroll.setStyleSheet("QScrollArea#ukSegScroll { background: transparent; border: none; }")
        self._inner = QWidget()
        self._inner.setObjectName("ukSegInner")
        self._inner.setStyleSheet("QWidget#ukSegInner { background: transparent; border: none; }")
        self._row = QHBoxLayout(self._inner)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(2)
        self._row.addStretch(1)
        self._scroll.setWidget(self._inner)
        outer.addWidget(self._scroll, 1)

        self._keys: list[str] = []
        self._btns: dict[str, _SegmentButton] = {}
        self._current = ""

    def keys(self) -> list[str]:
        return list(self._keys)

    def current(self) -> str:
        return self._current

    def add_tab(self, key: str, label: str) -> None:
        self.insert_tab(len(self._keys), key, label)

    def insert_tab(self, index: int, key: str, label: str) -> None:
        if key in self._btns:
            self.set_tab_text(key, label)
            return
        idx = max(0, min(int(index), len(self._keys)))
        btn = _SegmentButton(key, label, None, self._inner, pad_h=10)
        btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        btn.clicked.connect(lambda _=False, k=key: self.set_current(k, emit=True))
        self._keys.insert(idx, key)
        self._btns[key] = btn
        self._row.insertWidget(idx, btn)
        if not self._current:
            self.set_current(key, emit=False)

    def remove_tab(self, key: str) -> None:
        btn = self._btns.pop(key, None)
        if btn is None:
            return
        idx = self._keys.index(key)
        self._keys.remove(key)
        self._row.removeWidget(btn)
        btn.hide()
        btn.deleteLater()
        if self._current == key:
            self._current = ""
            if self._keys:
                nxt = self._keys[min(idx, len(self._keys) - 1)]
                self.set_current(nxt, emit=True)

    def clear(self) -> None:
        for key in list(self._keys):
            btn = self._btns.pop(key)
            self._row.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self._keys.clear()
        self._current = ""

    def set_tab_text(self, key: str, label: str) -> None:
        btn = self._btns.get(key)
        if btn is not None:
            btn.setText(label)

    def set_current(self, key: str, emit: bool = False) -> None:
        if key not in self._btns:
            return
        changed = (self._current != key)
        self._current = key
        for k, btn in self._btns.items():
            active = (k == key)
            btn.blockSignals(True)
            btn.setChecked(active)
            btn.blockSignals(False)
            btn._apply(active)
        self._scroll.ensureWidgetVisible(self._btns[key], 16, 0)
        if emit and changed:
            self.currentChanged.emit(key)


# ---------------------------------------------------------------- 开关 / 快捷键胶囊 / 情境提示条

class ToggleSwitch(QAbstractButton):
    """32×18 平滑自绘拨动开关 + 右侧文字，API 兼容 QCheckBox。"""

    _TRACK_W = 32
    _TRACK_H = 18
    _GAP = 8

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setText(text)
        self.setFont(make_font(T.FONT_BODY))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 0.0
        self._hovered = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(T.ANIM_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.toggled.connect(self._start_anim)

    def _on_anim(self, val) -> None:
        self._pos = float(val)
        self.update()

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        # Programmatic preset changes block outward notifications, but the
        # painted thumb must always track the underlying button state.
        if self.signalsBlocked():
            self._anim.stop()
            self._pos = float(self.isChecked())
            self.update()

    def _start_anim(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        if self.isVisible():
            self._anim.stop()
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._pos = target
            self.update()

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        txt_w = fm.horizontalAdvance(self.text()) if self.text() else 0
        w = self._TRACK_W + (self._GAP + txt_w + 4 if txt_w else 0)
        h = max(self._TRACK_H + 6, fm.height() + 4)
        return QSize(w, h)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)

        cy = self.height() / 2.0
        ty = cy - self._TRACK_H / 2.0
        track = QRectF(0.0, ty, float(self._TRACK_W), float(self._TRACK_H))

        c_off = QColor(T.LINE_STRONG)
        c_on = QColor(T.ACCENT_HOVER if self._hovered else T.ACCENT)
        t = max(0.0, min(1.0, self._pos))
        bg = QColor(
            int(c_off.red() + (c_on.red() - c_off.red()) * t),
            int(c_off.green() + (c_on.green() - c_off.green()) * t),
            int(c_off.blue() + (c_on.blue() - c_off.blue()) * t),
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(track, self._TRACK_H / 2.0, self._TRACK_H / 2.0)

        knob_d = self._TRACK_H - 4.0
        kx = 2.0 + t * (self._TRACK_W - knob_d - 4.0)
        p.setBrush(QColor(T.SURFACE))
        p.drawEllipse(QRectF(kx, ty + 2.0, knob_d, knob_d))

        if self.text():
            p.setFont(self.font())
            p.setPen(QColor(T.TEXT if self.isEnabled() else T.TEXT_3))
            text_rect = QRectF(self._TRACK_W + self._GAP, 0.0,
                               max(0.0, self.width() - self._TRACK_W - self._GAP),
                               float(self.height()))
            p.drawText(text_rect,
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       self.text())
        p.end()


class KbdChip(QLabel):
    """内联快捷键胶囊。"""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("uiKbdChip")
        self.setFont(make_font(8.0, 600))
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            f"QLabel#uiKbdChip {{"
            f"  background: {T.SURFACE}; color: {T.TEXT_2};"
            f"  border: 1px solid {T.LINE_STRONG}; border-radius: 4px;"
            f"  padding: 1px 5px;"
            f"}}"
        )


class HintBar(QFrame):
    """面板底部情境提示条，自动将 `[Esc]` 等渲染为内联键帽。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("uiHintBar")
        self._raw = ""
        self.setStyleSheet(
            f"QFrame#uiHintBar {{"
            f"  background: {T.SURFACE_SUNKEN}; border: none; border-top: 1px solid {T.LINE};"
            f"}}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(T.PANEL_PAD_H, 8, T.PANEL_PAD_H, 8)
        row.setSpacing(T.SPACE_2)

        icon_lbl = QLabel(self)
        icon_lbl.setPixmap(draw_line_icon("info", 15, T.TEXT_3).pixmap(15, 15))
        icon_lbl.setFixedSize(16, 16)
        icon_lbl.setStyleSheet("background: transparent; border: none;")
        row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)

        self._lbl = QLabel("", self)
        self._lbl.setFont(make_font(T.FONT_CAPTION))
        self._lbl.setTextFormat(Qt.TextFormat.RichText)
        self._lbl.setWordWrap(True)
        self._lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        row.addWidget(self._lbl, 1)
        self.hide()

    def set_hint(self, text: str) -> None:
        self._raw = text or ""
        if not self._raw.strip():
            self._lbl.setText("")
            self.hide()
            return
        self._lbl.setText(rich_kbd(self._raw))
        self.show()

    def text(self) -> str:
        return self._raw


# ---------------------------------------------------------------- 浮层基类与空态

class Popover(QFrame):
    """无边框圆角阴影浮层基类，支持自动防越界定位、Esc/外部点击关闭。"""

    closed = Signal()
    _SHADOW_MARGIN = 16

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setObjectName("uiPopover")
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.setAttribute(Qt.WA_NoMouseReplay)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("QFrame#uiPopover { background: transparent; border: none; }")

        outer = QVBoxLayout(self)
        m = self._SHADOW_MARGIN
        outer.setContentsMargins(m, m, m, m)
        outer.setSpacing(0)

        self._surface = QFrame(self)
        self._surface.setObjectName("popoverSurface")
        self._surface.setStyleSheet(
            f"QFrame#popoverSurface {{"
            f"  background: {T.SURFACE}; border: 1px solid {T.LINE};"
            f"  border-radius: {T.RADIUS_POPOVER}px;"
            f"}}"
        )
        apply_shadow(self._surface)
        outer.addWidget(self._surface)

        self.body = QVBoxLayout(self._surface)
        self.body.setContentsMargins(T.PANEL_PAD_H, T.PANEL_PAD_H, T.PANEL_PAD_H, T.PANEL_PAD_H)
        self.body.setSpacing(T.SPACE_3)

    def open_at(self, anchor: QWidget, side: str = "right", offset: int = 8) -> None:
        """在锚点控件旁打开浮层，自动翻转/约束在屏幕可用范围内。"""
        self.adjustSize()
        size = self.sizeHint()
        m = self._SHADOW_MARGIN
        top_left = anchor.mapToGlobal(QPoint(0, 0))
        ar = QRect(top_left, anchor.size())

        screen = anchor.screen() or self.screen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        vis_w = size.width() - 2 * m
        vis_h = size.height() - 2 * m

        if side == "right":
            vx = ar.right() + offset
            if vx + vis_w > avail.right() - 4 and ar.left() - offset - vis_w >= avail.left() + 4:
                vx = ar.left() - offset - vis_w
            vy = ar.top()
        elif side == "left":
            vx = ar.left() - offset - vis_w
            if vx < avail.left() + 4 and ar.right() + offset + vis_w <= avail.right() - 4:
                vx = ar.right() + offset
            vy = ar.top()
        elif side == "bottom":
            vx = ar.left()
            vy = ar.bottom() + offset
            if vy + vis_h > avail.bottom() - 4 and ar.top() - offset - vis_h >= avail.top() + 4:
                vy = ar.top() - offset - vis_h
        else:  # top
            vx = ar.left()
            vy = ar.top() - offset - vis_h
            if vy < avail.top() + 4 and ar.bottom() + offset + vis_h <= avail.bottom() - 4:
                vy = ar.bottom() + offset

        vx = max(avail.left() + 4, min(vx, avail.right() - vis_w - 4))
        vy = max(avail.top() + 4, min(vy, avail.bottom() - vis_h - 4))
        self.move(vx - m, vy - m)
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.closed.emit()


class EmptyState(QWidget):
    """居中空态提示（图标 + 标题 + 说明）。"""

    def __init__(self, icon: QIcon | None, title: str, hint: str = "",
                 parent: QWidget | None = None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(T.SPACE_4, T.SPACE_6, T.SPACE_4, T.SPACE_6)
        v.setSpacing(T.SPACE_2)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)

        if icon is not None and not icon.isNull():
            ic = QLabel(self)
            ic.setPixmap(icon.pixmap(36, 36))
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic.setStyleSheet("background: transparent; border: none;")
            v.addWidget(ic)

        t_lbl = QLabel(title, self)
        t_lbl.setFont(make_font(T.FONT_LABEL, 600))
        t_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t_lbl.setWordWrap(True)
        t_lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        v.addWidget(t_lbl)

        if hint:
            h_lbl = QLabel(hint, self)
            h_lbl.setFont(make_font(T.FONT_CAPTION))
            h_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            h_lbl.setWordWrap(True)
            h_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
            v.addWidget(h_lbl)


class ValueColorDelegate(QStyledItemDelegate):
    """在 Fusion + QSS 表格中显式绘制单元格化学意义浅色底纹（避免 QSS ::item 规则屏蔽 BackgroundRole）。"""

    def paint(self, painter: QPainter, option, index) -> None:
        from PySide6.QtWidgets import QStyle
        if not (option.state & QStyle.StateFlag.State_Selected):
            bg = index.data(Qt.ItemDataRole.BackgroundRole)
            color = bg.color() if isinstance(bg, QBrush) and bg.style() != Qt.BrushStyle.NoBrush else (
                bg if isinstance(bg, QColor) else None
            )
            if color is not None and color.isValid() and color.alpha() > 0:
                painter.save()
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                rect = option.rect.adjusted(3, 2, -3, -2)
                painter.drawRoundedRect(rect, 4, 4)
                painter.restore()
        super().paint(painter, option, index)
