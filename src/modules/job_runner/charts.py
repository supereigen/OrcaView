# -*- coding: utf-8 -*-
"""job_runner.charts —— 精密科研仪器级高 DPI 实时监控图表与矢量图标（纯 Qt 6 QPainter）。

美学与工艺要点（Swiss Lab × Nature × OriginPro）：
- 精密科研坐标系：四边极细围框、外伸 3.5px 刻度短线、极细虚线辅助网格、淡蓝微白绘图腔；
- 柔和发光多层曲线：底层宽柔光晕 + 锐利主曲线 + 柔和纵向面积渐变，层次通透；
- 悬停同步光晕标点 + 点击选步黑曜石浮标（`#0F172A` 深色微胶囊 + 彩色圆点 + 锐利等宽数值）；
- 零第三方依赖，附带 2× 高 DPI 仪器顶栏线性矢量图标绘制函数 `make_nav_icon`。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QIcon, QLinearGradient, QPainter,
    QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from core import ui_tokens as T
from core.i18n import tr
from .units import ENERGY, SYMBOL, difference, fmt, ratio

# 极简出版级单色墨阶色板（纯炭墨为主，仅以鼠尾草绿标示收敛 YES、学术正红标示未收敛 NO）
COL_INK = T.CHART_INK
COL_INK_SOFT = T.TEXT_2
COL_BLUE = T.CHART_INK
COL_GRAPHITE = T.CHART_INK
COL_INDIGO = T.TEXT
COL_TEAL = T.CHART_INK
COL_SKY = T.TEXT
COL_EMERALD = T.SUCCESS_HOVER
COL_TOL_OK = T.CHART_TOL_OK
COL_TOL_NO = T.CHART_TOL_NO
COL_AMBER = T.DANGER_TEXT
COL_VIOLET = T.TEXT_2
COL_ROSE = T.DANGER_TEXT
COL_SLATE = T.TEXT_MUTED
_SUP = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _log_sup(k: int) -> str:
    return "10" + str(k).translate(_SUP)


def make_nav_icon(name: str, color: str = T.TEXT_MUTED, size: int = 15) -> QIcon:
    """绘制 2× 高 DPI 极细线性矢量图标（24×24 逻辑坐标系，空心极简工艺）。"""
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(float(dpr))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = size / 24.0
    p.scale(s, s)
    ink = QColor(color)
    pen = QPen(ink, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name == "opt":
        # 下降收敛曲线 + 终点圆点
        path = QPainterPath(QPointF(3.5, 5.5))
        path.cubicTo(8.0, 15.5, 13.0, 17.5, 20.0, 18.0)
        p.drawPath(path)
        p.drawLine(QPointF(3.5, 19.5), QPointF(20.5, 19.5))
        p.setBrush(ink)
        p.drawEllipse(QPointF(19.5, 17.8), 1.6, 1.6)
    elif name == "nmr":
        path = QPainterPath(QPointF(2.,19.))
        for x,y in ((6,19),(7,14),(8,19),(11,19),(13,3),(15,19),(17,19),(18,10),(19,19),(22,19)):
            path.lineTo(x,y)
        p.drawPath(path)
    elif name in ("scf","response"):
        # 阻尼振荡波形
        path = QPainterPath(QPointF(3.0, 12.0))
        for x, y in ((6.5, 5.5), (10.0, 17.5), (13.5, 8.5), (17.0, 14.5), (21.0, 12.0)):
            path.lineTo(x, y)
        p.drawPath(path)
    elif name == "resources":
        # 芯片 / 资源仪表
        p.drawRoundedRect(QRectF(6.0, 6.0, 12.0, 12.0), 2.2, 2.2)
        p.drawRect(QRectF(9.5, 9.5, 5.0, 5.0))
        for pos in (9.0, 15.0):
            p.drawLine(QPointF(pos, 3.0), QPointF(pos, 6.0))
            p.drawLine(QPointF(pos, 18.0), QPointF(pos, 21.0))
            p.drawLine(QPointF(3.0, pos), QPointF(6.0, pos))
            p.drawLine(QPointF(18.0, pos), QPointF(21.0, pos))
    elif name == "log":
        # 终端提示符 >_
        p.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 15.0), 2.5, 2.5)
        path = QPainterPath(QPointF(7.5, 9.5))
        path.lineTo(10.8, 12.2)
        path.lineTo(7.5, 14.9)
        p.drawPath(path)
        p.drawLine(QPointF(12.8, 14.9), QPointF(16.8, 14.9))
    elif name == "play":
        # 极简线性空心三角（参考 Swiss 仪器按钮）
        path = QPainterPath(QPointF(7.5, 5.4))
        path.lineTo(18.2, 12.0)
        path.lineTo(7.5, 18.6)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "stop":
        # 极简线性空心方框
        p.drawRoundedRect(QRectF(6.8, 6.8, 10.4, 10.4), 1.8, 1.8)
    elif name == "cube":
        # 三维分子视图图标
        p.drawEllipse(QPointF(12.0, 7.0), 2.4, 2.4)
        p.drawEllipse(QPointF(6.5, 16.5), 2.2, 2.2)
        p.drawEllipse(QPointF(17.5, 16.5), 2.2, 2.2)
        p.drawLine(QPointF(10.6, 9.1), QPointF(7.8, 14.4))
        p.drawLine(QPointF(13.4, 9.1), QPointF(16.2, 14.4))
    elif name == "folder":
        path = QPainterPath(QPointF(3.5, 7.0))
        path.lineTo(9.2, 7.0)
        path.lineTo(11.2, 9.5)
        path.lineTo(20.5, 9.5)
        path.lineTo(20.5, 18.5)
        path.lineTo(3.5, 18.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "sync":
        # 双弧形循环箭头（同步 / 重新载入）
        rect = QRectF(5.0, 5.0, 14.0, 14.0)
        upper = QPainterPath()
        upper.arcMoveTo(rect, 200.0)
        upper.arcTo(rect, 200.0, -150.0)
        p.drawPath(upper)
        lower = QPainterPath()
        lower.arcMoveTo(rect, 20.0)
        lower.arcTo(rect, 20.0, -150.0)
        p.drawPath(lower)
        head_u = QPainterPath(QPointF(15.6, 4.4))
        head_u.lineTo(18.6, 7.2)
        head_u.lineTo(14.9, 8.6)
        p.drawPath(head_u)
        head_l = QPainterPath(QPointF(8.4, 19.6))
        head_l.lineTo(5.4, 16.8)
        head_l.lineTo(9.1, 15.4)
        p.drawPath(head_l)
    elif name == "irc":
        # 反应能垒弧线 + 顶部过渡态顶点圆点
        path = QPainterPath(QPointF(3.2, 16.5))
        path.cubicTo(7.5, 16.5, 9.2, 6.0, 12.0, 6.0)
        path.cubicTo(14.8, 6.0, 16.5, 18.2, 20.8, 18.2)
        p.drawPath(path)
        p.setBrush(ink)
        p.drawEllipse(QPointF(12.0, 6.0), 1.8, 1.8)
    elif name == "scan":
        # 势能面扫描波形 + 采样节点
        path = QPainterPath(QPointF(3.2, 14.5))
        path.cubicTo(7.0, 5.5, 10.5, 18.0, 14.5, 9.0)
        path.cubicTo(17.0, 5.0, 19.0, 13.0, 20.8, 14.0)
        p.drawPath(path)
        p.setBrush(ink)
        for px, py in ((6.2, 10.0), (14.2, 9.4), (20.4, 13.8)):
            p.drawEllipse(QPointF(px, py), 1.4, 1.4)
    elif name == "neb":
        # 弹性带离散珠链曲线
        path = QPainterPath(QPointF(3.5, 16.5))
        path.quadTo(12.0, 4.5, 20.5, 15.5)
        p.drawPath(path)
        p.setBrush(ink)
        for px, py in ((3.5, 16.5), (8.2, 10.6), (12.0, 8.2), (16.0, 10.4), (20.5, 15.5)):
            p.drawEllipse(QPointF(px, py), 1.5, 1.5)
    elif name == "freq":
        # 三条尖锐红外吸收峰线
        p.drawLine(QPointF(3.0, 19.0), QPointF(21.0, 19.0))
        p.drawLine(QPointF(7.0, 19.0), QPointF(7.0, 9.0))
        p.drawLine(QPointF(12.0, 19.0), QPointF(12.0, 5.0))
        p.drawLine(QPointF(17.0, 19.0), QPointF(17.0, 12.0))
    elif name == "esd":
        path = QPainterPath(QPointF(2, 18))
        path.cubicTo(6, 18, 6, 7, 9, 7)
        path.cubicTo(12, 7, 11, 16, 14, 16)
        path.cubicTo(17, 16, 17, 3, 19, 3)
        path.quadTo(20, 3, 22, 18)
        p.drawPath(path)
    elif name == "tddft":
        # 电子激发能阶跃迁箭线
        p.drawLine(QPointF(4.0, 18.5), QPointF(20.0, 18.5))
        p.drawLine(QPointF(4.0, 10.5), QPointF(20.0, 10.5))
        p.drawLine(QPointF(4.0, 6.0), QPointF(20.0, 6.0))
        p.drawLine(QPointF(12.0, 18.5), QPointF(12.0, 6.5))
        p.drawLine(QPointF(9.5, 9.0), QPointF(12.0, 6.2))
        p.drawLine(QPointF(14.5, 9.0), QPointF(12.0, 6.2))
    elif name == "md":
        # 分子动力学热力学时间波纹
        path = QPainterPath(QPointF(3.0, 12.0))
        for x, y in ((5.8, 7.0), (8.6, 16.5), (11.4, 8.5), (14.2, 15.5), (17.0, 9.5), (21.0, 12.0)):
            path.lineTo(x, y)
        p.drawPath(path)

    p.end()
    return QIcon(pm)


def _font(pt: float = 8.0, bold: bool = False, mono: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(T.MONO_FAMILIES if mono else T.FONT_FAMILIES)
    f.setPointSizeF(pt)
    if bold:
        f.setBold(True)
    return f


def _rgba(hex_color: str, alpha: int) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


def _nice_ticks(lo: float, hi: float, count: int = 4, *, integer: bool = False) -> list[float]:
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return [lo] if math.isfinite(lo) else [0.0]
    span = hi - lo
    raw = span / max(1, count)
    mag = 10.0 ** math.floor(math.log10(raw))
    step = mag
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * mag:
            step = m * mag
            break
    if integer:
        step = max(1.0, math.ceil(step))
    start = math.ceil(lo / step - 1e-9) * step
    ticks: list[float] = []
    v = start
    while v <= hi + step * 1e-6 and len(ticks) < 20:
        ticks.append(0.0 if abs(v) < 1e-12 else v)
        v += step
    return ticks


def _visible_indices(xs, ys, xmin, xmax, width):
    """Bound paint work to two extrema per pixel. Keep the full series for picking."""
    count = min(len(xs), len(ys))
    pixels = max(80, int(width))
    if count <= 2 * pixels or xmax <= xmin:
        return range(count)
    x = np.asarray(xs[:count], dtype=float)
    if not np.isfinite(x).all() or (np.diff(x) < 0).any():
        return range(count)  # Nonmonotonic paths must keep their drawing order.
    lo = max(0, int(x.searchsorted(xmin)) - 1)
    hi = min(count, int(x.searchsorted(xmax, side="right")) + 1)
    if hi - lo <= 2 * pixels:
        return range(lo, hi)
    cols = np.clip((x[lo:hi] - xmin) * (pixels / (xmax - xmin)), 0, pixels - 1).astype(int)
    starts = np.r_[0, np.flatnonzero(np.diff(cols)) + 1]
    y = np.asarray(ys[lo:hi], dtype=float)
    lengths = np.diff(np.r_[starts, len(y)])
    positions = np.arange(len(y))
    def extrema(op):
        targets = np.repeat(op.reduceat(y, starts), lengths)
        return np.minimum.reduceat(np.where(y == targets, positions, len(y)), starts)
    if not np.isfinite(y).all():
        return range(lo, hi)
    return np.unique(np.r_[0, extrema(np.minimum), extrema(np.maximum), len(y) - 1]) + lo


@dataclass
class _LineSeries:
    name: str
    xs: list[float]
    ys: list[float]
    color: str
    width: float = 2.0
    dashed: bool = False
    fill: bool = False
    markers: bool = True
    point_colors: list[str] | None = None
    y_axis: int = 1


@dataclass
class _BarItem:
    x: float
    height: float
    color: str
    label: str = ""


class DisplacementMap(QWidget):
    """Compact numbered gradient steps. Large jobs are grouped by pixel budget."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._started, self._total, self._finished = 0, 0, False

    def set_progress(self, started: int, total: int, finished: bool):
        self._started, self._total, self._finished = started, total, finished
        self.update()

    def paintEvent(self, _ev):
        if not self._total:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(12, 10, -12, -10)
        cols = min(self._total, max(1, int(area.width() / 52)))
        capacity = cols * max(1, int(area.height() / 38))
        stride = max(1, math.ceil(self._total / capacity))
        cells = math.ceil(self._total / stride)
        rows = math.ceil(cells / cols)
        w, h = min(76., area.width() / cols), min(56., area.height() / rows)
        top = area.center().y() - rows * h / 2
        left = area.center().x() - cols * w / 2
        p.setFont(_font(8.5, mono=True))
        for i in range(cells):
            start = i * stride + 1
            end = min(start + stride - 1, self._total)
            done = end < self._started or (self._finished and end <= self._started)
            active = not done and start <= self._started <= end
            rect = QRectF(left + i % cols * w, top + i // cols * h, w, h).adjusted(3, 3, -3, -3)
            p.setPen(QPen(QColor(T.ACCENT if active else T.LINE), 1))
            p.setBrush(QColor(T.ACCENT if active else T.SUCCESS_SOFT if done else T.SURFACE_SUNKEN))
            p.drawRoundedRect(rect, 5, 5)
            p.setPen(QColor(T.SURFACE if active else T.SUCCESS_HOVER if done else T.TEXT_MUTED))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(start))
        p.end()


class _CanvasChart(QWidget):
    """精密科研交互画布（多层发光曲线、悬停同步光晕、黑曜石选步浮标）。"""

    hoverReadout = Signal(str)
    hoverXChanged = Signal(object)
    pointSelected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(112)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._xlabel = ""
        self._ylabel = ""
        self._empty_msg = tr("等待计算数据…")
        self._series: list[_LineSeries] = []
        self._bars: list[_BarItem] = []
        self._bar_width: float = 0.56
        self._x_tick_labels: dict[int, str] | None = None
        self._hlines: list[tuple[float, str, str, bool]] = []
        self._vlines: list[tuple[float, str, str]] = []
        self._hband: tuple[float, float, str] | None = None
        self._highlight_pt: tuple[float, float, str] | None = None
        self._show_legend: bool = False
        self._y_mode: str = "linear"
        self._x_integer: bool = False
        self._y_fixed: tuple[float, float] | None = None
        self._y2_fixed: tuple[float, float] | None = None
        self._selectable: bool = False
        self._opt_box_style: bool = False
        self._corner_note: tuple[str, str] | None = None
        self._zero_end_pt: tuple[float, float] | None = None

        self._xmin, self._xmax = 0.0, 1.0
        self._ymin, self._ymax = 0.0, 1.0
        self._y2min, self._y2max = 0.0, 1.0
        self._auto_bounds = (0.0, 1.0, 0.0, 1.0)
        self._zoomed = False
        self._auto_y2 = (0.0, 1.0)
        self._box_start: QPointF | None = None
        self._box_end: QPointF | None = None
        self._press_pos: QPointF | None = None
        self._drag_last: QPointF | None = None
        self._dragged: bool = False
        self._hover_x: float | None = None
        self._selected_x: float | None = None

    def set_sync_x(self, x: float | None) -> None:
        if self._hover_x != x:
            self._hover_x = x
            self.update()

    def set_selected_x(self, x: float | None) -> None:
        if self._selected_x != x:
            self._selected_x = x
            self.update()

    def _selected_callout(self) -> tuple[float, float, str, str] | None:
        return None

    def _nearest_selectable_step(self, x: float) -> int | None:
        return None

    def _y_ticks_and_step(self) -> tuple[list[float], float]:
        if self._y_mode == "log_sci":
            y0_i = math.floor(self._ymin)
            y1_i = math.ceil(self._ymax)
            span_i = max(1, y1_i - y0_i)
            stride = max(1, math.ceil(span_i / 5))
            y_ticks = [
                float(k) for k in range(y0_i, y1_i + 1, stride)
                if self._ymin - 0.01 <= k <= self._ymax + 0.01
            ]
            return y_ticks, float(stride)
        y_ticks = _nice_ticks(self._ymin, self._ymax, count=4)
        y_step = (y_ticks[1] - y_ticks[0]) if len(y_ticks) >= 2 else 1.0
        return y_ticks, y_step

    def _has_y2(self) -> bool:
        return any(s.y_axis == 2 and bool(s.xs) for s in self._series)

    def _y2_ticks_and_step(self) -> tuple[list[float], float]:
        y2_ticks = _nice_ticks(self._y2min, self._y2max, count=4)
        y2_step = (y2_ticks[1] - y2_ticks[0]) if len(y2_ticks) >= 2 else 1.0
        return y2_ticks, y2_step

    @staticmethod
    def _fmt_y2_tick(v: float, step: float) -> str:
        if abs(v) >= 1.e5:
            return f"{v:.2e}"
        if step < 1.0:
            return f"{v:.1f}"
        return f"{v:.0f}"

    def _plot_rect(self) -> QRectF:
        left = 46.0
        right = 10.0
        if self._has_data():
            y_ticks, y_step = self._y_ticks_and_step()
            fm = QFontMetricsF(_font(7.2, mono=True))
            max_w = 0.0
            for yt in y_ticks:
                txt = self._fmt_y_tick(yt, y_step)
                if txt:
                    max_w = max(max_w, fm.horizontalAdvance(txt))
            left = max(42.0, min(92.0, max_w + 14.0))
            if self._has_y2():
                y2_ticks, y2_step = self._y2_ticks_and_step()
                max_w2 = 0.0
                for yt2 in y2_ticks:
                    txt2 = self._fmt_y2_tick(yt2, y2_step)
                    if txt2:
                        max_w2 = max(max_w2, fm.horizontalAdvance(txt2))
                right = max(44.0, min(86.0, max_w2 + 14.0))
        top = 6.0
        bottom = 20.0
        w = max(20.0, self.width() - left - right)
        h = max(20.0, self.height() - top - bottom)
        return QRectF(left, top, w, h)

    def _to_screen(self, x: float, y: float, r: QRectF) -> QPointF:
        dx = (self._xmax - self._xmin) or 1.0
        dy = (self._ymax - self._ymin) or 1.0
        sx = r.left() + (x - self._xmin) / dx * r.width()
        sy = r.bottom() - (y - self._ymin) / dy * r.height()
        return QPointF(sx, sy)

    def _to_screen_y2(self, x: float, y: float, r: QRectF) -> QPointF:
        dx = (self._xmax - self._xmin) or 1.0
        dy2 = (self._y2max - self._y2min) or 1.0
        sx = r.left() + (x - self._xmin) / dx * r.width()
        sy = r.bottom() - (y - self._y2min) / dy2 * r.height()
        return QPointF(sx, sy)

    def _to_data(self, pt: QPointF, r: QRectF) -> tuple[float, float]:
        dx = (self._xmax - self._xmin) or 1.0
        dy = (self._ymax - self._ymin) or 1.0
        x = self._xmin + (pt.x() - r.left()) / max(1.0, r.width()) * dx
        y = self._ymin + (r.bottom() - pt.y()) / max(1.0, r.height()) * dy
        return x, y

    def _has_data(self) -> bool:
        return any(bool(s.xs) for s in self._series) or bool(self._bars)

    def _compute_bounds(self) -> None:
        xs: list[float] = []
        ys: list[float] = []
        ys2: list[float] = []
        for s in self._series:
            xs.extend(s.xs)
            if s.y_axis == 2:
                ys2.extend(s.ys)
            else:
                ys.extend(s.ys)
        for b in self._bars:
            xs.append(b.x)
            ys.append(0.0)
            ys.append(b.height)
        for yv, _, _, _ in self._hlines:
            if math.isfinite(yv):
                ys.append(yv)

        if not xs or (not ys and not ys2):
            self._auto_bounds = (0.0, 1.0, 0.0, 1.0)
            self._auto_y2 = (0.0, 1.0)
            self.reset_view()
            return
        if not ys:
            ys = [0.0, 1.0]

        x0, x1 = min(xs), max(xs)
        if self._bars:
            pad_x = max(0.55, self._bar_width * 0.9)
            x0 -= pad_x
            x1 += pad_x
        elif x1 <= x0:
            x0 -= 0.5
            x1 += 0.5
        else:
            pad_x = (x1 - x0) * 0.06
            x0 -= pad_x
            x1 += pad_x

        if self._y_fixed is not None:
            y0, y1 = self._y_fixed
        else:
            y0, y1 = min(ys), max(ys)
            if y1 <= y0:
                d = max(1e-4, abs(y0) * 0.1) if y0 != 0 else 1.0
                y0 -= d
                y1 += d
            else:
                pad_y = (y1 - y0) * 0.16
                if self._bars and y0 >= 0:
                    y0 = 0.0
                    y1 += pad_y
                else:
                    y0 -= pad_y
                    y1 += pad_y

        old_y2 = self._y2min, self._y2max
        if self._y2_fixed is not None:
            self._y2min, self._y2max = self._y2_fixed
        elif ys2:
            lo2, hi2 = min(ys2), max(ys2)
            if hi2 <= lo2:
                self._y2min, self._y2max = (0.0, max(1.0, hi2 + 1.0)) if lo2 >= 0 else (lo2 - 1.0, hi2 + 1.0)
            else:
                self._y2min = 0.0 if lo2 >= 0 else lo2 - (hi2 - lo2) * 0.12
                self._y2max = hi2 + (hi2 - lo2) * 0.16
        else:
            self._y2min, self._y2max = 0.0, 1.0

        self._auto_y2 = self._y2min, self._y2max
        self._auto_bounds = (max(0., x0), max(1e-9, x1), y0, y1)
        if self._zoomed:
            self._y2min, self._y2max = old_y2
        else:
            self._xmin, self._xmax, self._ymin, self._ymax = self._auto_bounds

    def reset_view(self) -> None:
        self._zoomed = False
        self._box_start = self._box_end = None
        self._press_pos = self._drag_last = None
        self._y2min, self._y2max = self._auto_y2
        self._xmin, self._xmax, self._ymin, self._ymax = self._auto_bounds
        self.update()

    def _fmt_y_tick(self, v: float, step: float) -> str:
        if self._y_mode == "log_sci":
            exp = int(round(v))
            if abs(v - exp) > 0.08:
                return ""
            if self._opt_box_style:
                return _log_sup(exp)
            return "1" if exp == 0 else f"1e{exp}"
        if abs(v) >= 1e4 or (0 < abs(v) < 1e-3):
            return f"{v:.1e}"
        if step < 0.001:
            return f"{v:.5f}"
        if step < 0.01:
            return f"{v:.4f}"
        if step < 0.1:
            return f"{v:.2f}"
        if step < 1.0:
            return f"{v:.1f}"
        return f"{v:.0f}"

    def _fmt_x_tick(self, v: float) -> str:
        if self._x_tick_labels is not None:
            iv = int(round(v))
            if abs(v - iv) < 0.05 and iv in self._x_tick_labels:
                lbl = self._x_tick_labels[iv]
                return lbl if len(lbl) <= 8 else lbl[:7] + "…"
            return ""
        if self._x_integer:
            return str(int(round(v))) if abs(v - round(v)) < 0.05 else ""
        if abs(v - round(v)) < 1e-6:
            return f"{int(round(v))}"
        return f"{v:.1f}"

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(T.SURFACE))

        r = self._plot_rect()
        if not self._has_data():
            p.setPen(QPen(QColor(T.LINE), 1.0))
            p.setBrush(QColor(T.SURFACE_ALT))
            p.drawRoundedRect(r, 5, 5)
            p.setPen(QColor(T.TEXT_3))
            p.setFont(_font(8.2))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._empty_msg)
            p.end()
            return

        y_ticks, y_step = self._y_ticks_and_step()
        if self._x_tick_labels is not None:
            x_ticks = [float(k) for k in sorted(self._x_tick_labels.keys())]
        else:
            x_ticks = _nice_ticks(self._xmin, self._xmax, count=5, integer=self._x_integer)

        p.save()
        p.setClipRect(r)

        # 微浅蓝白科学画腔
        p.fillRect(r, QColor(T.SURFACE))

        # 极轻辅助网格（对数模式叠加 2/3/5/7 次级网格，与主界面优化曲线一致）
        if self._opt_box_style and self._y_mode == "log_sci":
            span_y = self._ymax - self._ymin
            if span_y <= 4.5:
                p.setPen(QPen(QColor(T.SURFACE_SUNKEN), 1.0, Qt.PenStyle.SolidLine))
                for k in range(int(math.floor(self._ymin)), int(math.ceil(self._ymax)) + 1):
                    for sub in (2, 3, 5, 7):
                        yv = k + math.log10(sub)
                        if self._ymin <= yv <= self._ymax:
                            sy_sub = self._to_screen(self._xmin, yv, r).y()
                            p.drawLine(QPointF(r.left(), sy_sub), QPointF(r.right(), sy_sub))
        p.setPen(QPen(QColor(T.BORDER_SUBTLE), 1.0, Qt.PenStyle.SolidLine))
        for yt in y_ticks:
            sy = self._to_screen(self._xmin, yt, r).y()
            p.drawLine(QPointF(r.left(), sy), QPointF(r.right(), sy))
        for xt in x_ticks:
            sx = self._to_screen(xt, self._ymin, r).x()
            p.drawLine(QPointF(sx, r.top()), QPointF(sx, r.bottom()))

        # 水平阈值线 + 自动避让磨砂微标签（随收敛状态呈淡翠绿或琥珀虚线，多条阈值自动避让图例与彼此）
        placed_pills: list[QRectF] = []
        legend_guard: QRectF | None = None
        if self._show_legend:
            vis_l = [s for s in self._series if s.name and s.xs]
            if vis_l:
                fm_l = QFontMetricsF(_font(7.0))
                lw = max(fm_l.horizontalAdvance(s.name) for s in vis_l) + 26.0
                lh = len(vis_l) * 13.5 + 10.0
                legend_guard = QRectF(r.right() - lw - 6.0, r.top() + 3.0, lw + 4.0, lh + 4.0)

        for yv, col, lbl, dashed in self._hlines:
            sy = self._to_screen(self._xmin, yv, r).y()
            p.setPen(QPen(_rgba(col, 200), 1.1, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine))
            p.drawLine(QPointF(r.left(), sy), QPointF(r.right(), sy))
            if lbl:
                p.setFont(_font(6.8, bold=True, mono=True))
                fm = QFontMetricsF(p.font())
                tw = fm.horizontalAdvance(lbl) + 8.0
                th = fm.height() + 2.5
                py_above = max(r.top() + 3.0, min(r.bottom() - th - 2.0, sy - th - 2.4))
                py_below = max(r.top() + 3.0, min(r.bottom() - th - 2.0, sy + 2.4))
                candidates = [
                    QRectF(r.left() + 6.0, py_above, tw, th),
                    QRectF(r.right() - tw - 6.0, py_above, tw, th),
                    QRectF(r.left() + 6.0, py_below, tw, th),
                    QRectF(r.right() - tw - 6.0, py_below, tw, th),
                ]

                def _clearance(cand: QRectF) -> float:
                    if legend_guard is not None and cand.intersects(legend_guard):
                        return -500.0
                    for prev_r in placed_pills:
                        if cand.adjusted(-2.0, -2.0, 2.0, 2.0).intersects(prev_r):
                            return -400.0
                    best = 1e9
                    for s in self._series:
                        for px, py in zip(s.xs, s.ys):
                            pt = self._to_screen(px, py, r)
                            dx = max(cand.left() - pt.x(), 0.0, pt.x() - cand.right())
                            dy = max(cand.top() - pt.y(), 0.0, pt.y() - cand.bottom())
                            best = min(best, math.hypot(dx, dy))
                    return best

                pill_r = max(candidates, key=_clearance)
                placed_pills.append(pill_r)
                p.setPen(QPen(_rgba(col, 62), 0.85))
                p.setBrush(_rgba(T.SURFACE, 238))
                p.drawRoundedRect(pill_r, 3.5, 3.5)
                p.setPen(QColor(col))
                p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, lbl)

        # 垂直算法切换线（DIIS → SOSCF）
        for xv, col, lbl in self._vlines:
            sx = self._to_screen(xv, self._ymin, r).x()
            p.setPen(QPen(_rgba(col, 150), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(sx, r.top()), QPointF(sx, r.bottom()))
            if lbl:
                p.setFont(_font(6.8, bold=True, mono=True))
                fm = QFontMetricsF(p.font())
                tw = fm.horizontalAdvance(lbl) + 8.0
                th = fm.height() + 2.5
                px = min(r.right() - tw - 4.0, sx + 4.0)
                pill_r = QRectF(px, r.top() + 4.0, tw, th)
                p.setPen(QPen(_rgba(col, 60), 0.85))
                p.setBrush(_rgba(T.SURFACE_ALT, 240))
                p.drawRoundedRect(pill_r, 3.5, 3.5)
                p.setPen(QColor(col))
                p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, lbl)

        # 选中步精致中性灰虚线参考线
        callout = self._selected_callout()
        if callout is not None:
            sx_sel = self._to_screen(callout[0], self._ymin, r).x()
            if r.left() <= sx_sel <= r.right():
                p.setPen(QPen(QColor(T.TEXT_3), 1.05, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(sx_sel, r.top()), QPointF(sx_sel, r.bottom()))

        # 柱状图（高级炭墨阶渐变）
        if self._bars:
            y_zero = self._to_screen(self._xmin, 0.0, r).y()
            dx_span = (self._xmax - self._xmin) or 1.0
            bw_px = max(3.5, min(32.0, (self._bar_width / dx_span) * r.width()))
            p.setPen(Qt.PenStyle.NoPen)
            for b in self._bars:
                pt = self._to_screen(b.x, b.height, r)
                top_y = min(y_zero, pt.y())
                bh = max(1.5, abs(y_zero - pt.y()))
                br = QRectF(pt.x() - bw_px / 2.0, top_y, bw_px, bh)
                bg = QLinearGradient(br.left(), br.top(), br.left(), br.bottom())
                bg.setColorAt(0.0, _rgba(b.color, 225))
                bg.setColorAt(1.0, _rgba(b.color, 165))
                p.setBrush(QBrush(bg))
                p.drawRoundedRect(br, 2.5, 2.5)

        # 出版级锐利炭墨折线 + 清晰节点（支持左右双 Y 轴）
        for s in self._series:
            if not s.xs:
                continue
            to_pt = self._to_screen_y2 if s.y_axis == 2 else self._to_screen
            indices = _visible_indices(s.xs, s.ys, self._xmin, self._xmax, r.width())
            pts = [to_pt(s.xs[i], s.ys[i], r) for i in indices]
            if not pts:
                continue
            if s.fill and len(pts) >= 2:
                fill_path = QPainterPath(QPointF(pts[0].x(), r.bottom()))
                for pt in pts:
                    fill_path.lineTo(pt)
                fill_path.lineTo(QPointF(pts[-1].x(), r.bottom()))
                fill_path.closeSubpath()
                grad = QLinearGradient(0, r.top(), 0, r.bottom())
                grad.setColorAt(0.0, _rgba(s.color, 11))
                grad.setColorAt(1.0, _rgba(s.color, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(grad))
                p.drawPath(fill_path)

            path = QPainterPath(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)

            p.setPen(QPen(
                QColor(s.color), max(1.55, s.width - 0.25),
                Qt.PenStyle.DashLine if s.dashed else Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin,
            ))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

            if s.markers and len(pts) <= 80:
                rad = 2.7 if len(pts) <= 28 else 2.0
                for i, pt in enumerate(pts):
                    idx = indices[i]
                    pcol = s.point_colors[idx] if (s.point_colors and idx < len(s.point_colors)) else s.color
                    if s.point_colors is not None:
                        p.setPen(QPen(QColor(T.SURFACE), 1.15))
                        p.setBrush(QColor(pcol))
                    else:
                        p.setPen(QPen(QColor(pcol), 1.45))
                        p.setBrush(QColor(T.SURFACE))
                    p.drawEllipse(pt, rad, rad)

        # 全局最低点炭黑实心标记
        if self._highlight_pt is not None:
            hx, hy, hcol = self._highlight_pt
            hpt = self._to_screen(hx, hy, r)
            p.setPen(QPen(QColor(T.SURFACE), 1.3))
            p.setBrush(QColor(hcol))
            p.drawEllipse(hpt, 3.2, 3.2)

        # 悬停细灰虚线准星 + 悬停点微圈
        if self._hover_x is not None and (callout is None or abs(self._hover_x - callout[0]) > 1e-4):
            sx = self._to_screen(self._hover_x, self._ymin, r).x()
            if r.left() <= sx <= r.right():
                p.setPen(QPen(QColor(T.LINE_STRONG), 1.0, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(sx, r.top()), QPointF(sx, r.bottom()))
                for s in self._series:
                    if not s.xs:
                        continue
                    bi = min(range(len(s.xs)), key=lambda i: abs(s.xs[i] - self._hover_x))
                    if abs(s.xs[bi] - self._hover_x) < 0.6:
                        to_pt = self._to_screen_y2 if s.y_axis == 2 else self._to_screen
                        hp = to_pt(s.xs[bi], s.ys[bi], r)
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(_rgba(s.color, 34))
                        p.drawEllipse(hp, 5.4, 5.4)

        # 选中点精致圆环 + 紧凑纯黑炭墨浮标
        if callout is not None:
            cx_sel, cy_sel, ctext, ccol = callout
            spt = self._to_screen(cx_sel, cy_sel, r)
            if r.left() - 6 <= spt.x() <= r.right() + 6:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_rgba(ccol, 36))
                p.drawEllipse(spt, 7.2, 7.2)
                p.setPen(QPen(QColor(T.SURFACE), 1.6))
                p.setBrush(QColor(ccol))
                p.drawEllipse(spt, 3.8, 3.8)

                p.setFont(_font(7.0, bold=True, mono=True))
                fm = QFontMetricsF(p.font())
                tw = fm.horizontalAdvance(ctext) + 18.0
                th = fm.height() + 4.8
                bx = spt.x() + 9.0
                if bx + tw > r.right() - 4.0:
                    bx = spt.x() - tw - 9.0
                bx = max(r.left() + 4.0, min(bx, r.right() - tw - 4.0))
                by = spt.y() - th - 6.0
                if by < r.top() + 4.0:
                    by = spt.y() + 8.0
                by = max(r.top() + 4.0, min(by, r.bottom() - th - 4.0))
                br = QRectF(bx, by, tw, th)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(24, 24, 27, 232))
                p.drawRoundedRect(br, 4.5, 4.5)
                dot_in = QColor(T.LINE) if ccol == COL_INK else QColor(ccol)
                p.setBrush(dot_in)
                p.drawEllipse(QPointF(br.left() + 7.5, br.center().y()), 2.4, 2.4)
                p.setPen(QColor(T.SURFACE_ALT))
                p.drawText(
                    QRectF(br.left() + 12.5, br.top(), br.width() - 15.0, br.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    ctext,
                )

        # 末步 0 标记（与主页面 |E - E(last)| log 图一致）
        if self._zero_end_pt is not None:
            zx, zy = self._zero_end_pt
            zpt = self._to_screen(zx, zy, r)
            if r.left() <= zpt.x() <= r.right() and r.top() <= zpt.y() <= r.bottom():
                p.setFont(_font(7.6))
                p.setPen(QColor(T.TEXT))
                p.drawText(
                    QRectF(zpt.x() - 12.0, min(r.bottom() - 15.0, zpt.y() - 8.0), 22.0, 14.0),
                    Qt.AlignmentFlag.AlignCenter,
                    "0",
                )

        # 左下角末步数值 / 阈值 / 比值标注（与主页面收敛图一致）
        if self._corner_note is not None:
            ln1, ln2 = self._corner_note
            if ln1 or ln2:
                p.setFont(_font(7.4, mono=True))
                fm_c = QFontMetricsF(p.font())
                tw_c = max(fm_c.horizontalAdvance(ln1), fm_c.horizontalAdvance(ln2)) + 10.0
                th_c = fm_c.height() * 2.0 + 6.0
                ax_c = r.left() + 6.0
                ay_c = r.bottom() - th_c - 4.0
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_rgba(T.SURFACE, 210))
                p.drawRoundedRect(QRectF(ax_c, ay_c, tw_c, th_c), 3.0, 3.0)
                p.setPen(QColor(T.TEXT))
                p.drawText(
                    QRectF(ax_c + 4.0, ay_c + 2.0, tw_c - 8.0, fm_c.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    ln1,
                )
                p.drawText(
                    QRectF(ax_c + 4.0, ay_c + 2.0 + fm_c.height(), tw_c - 8.0, fm_c.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    ln2,
                )

        p.restore()

        # 坐标轴边框：优化曲线采用与主页面一致的四边科学出版封闭框，其它图保持极简 L 形轴
        if self._opt_box_style:
            p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
        else:
            p.setPen(QPen(QColor(T.LINE), 1.0))
            p.drawLine(QPointF(r.left(), r.bottom()), QPointF(r.right(), r.bottom()))
            p.drawLine(QPointF(r.left(), r.top()), QPointF(r.left(), r.bottom()))
            if self._has_y2():
                p.drawLine(QPointF(r.right(), r.top()), QPointF(r.right(), r.bottom()))

        # 外伸 3.5px 刻度线 + 等宽刻度数值
        p.setFont(_font(7.2, mono=True))
        for yt in y_ticks:
            txt = self._fmt_y_tick(yt, y_step)
            if not txt:
                continue
            sy = self._to_screen(self._xmin, yt, r).y()
            p.setPen(QPen(QColor(T.TEXT_3), 1.0))
            p.drawLine(QPointF(r.left() - 3.5, sy), QPointF(r.left(), sy))
            p.setPen(QColor(T.TEXT_MUTED))
            p.drawText(
                QRectF(2, sy - 7, r.left() - 8, 14),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                txt,
            )
        if self._has_y2():
            y2_ticks, y2_step = self._y2_ticks_and_step()
            for yt2 in y2_ticks:
                txt2 = self._fmt_y2_tick(yt2, y2_step)
                if not txt2:
                    continue
                sy2 = self._to_screen_y2(self._xmin, yt2, r).y()
                p.setPen(QPen(QColor(T.TEXT_3), 1.0))
                p.drawLine(QPointF(r.right(), sy2), QPointF(r.right() + 3.5, sy2))
                p.setPen(QColor(T.TEXT_2))
                p.drawText(
                    QRectF(r.right() + 6, sy2 - 7, max(20.0, self.width() - r.right() - 8), 14),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    txt2,
                )
        for xt in x_ticks:
            txt = self._fmt_x_tick(xt)
            if not txt:
                continue
            sx = self._to_screen(xt, self._ymin, r).x()
            p.setPen(QPen(QColor(T.TEXT_3), 1.0))
            p.drawLine(QPointF(sx, r.bottom()), QPointF(sx, r.bottom() + 3.5))
            p.setPen(QColor(T.TEXT_MUTED))
            p.drawText(
                QRectF(sx - 28, r.bottom() + 4, 56, 14),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                txt,
            )

        if self._show_legend:
            vis = [s for s in self._series if s.name and s.xs]
            if vis:
                p.setFont(_font(7.0))
                fm = QFontMetricsF(p.font())
                row_h = 13.5
                max_w = max(fm.horizontalAdvance(s.name) for s in vis)
                box_w = max_w + 22.0
                box_h = len(vis) * row_h + 6.0
                lr = QRectF(r.right() - box_w - 5, r.top() + 5, box_w, box_h)
                p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
                p.setBrush(_rgba(T.SURFACE, 236))
                p.drawRoundedRect(lr, 5, 5)
                for idx, s in enumerate(vis):
                    cy = lr.top() + 3 + idx * row_h + row_h / 2.0
                    p.setPen(QPen(QColor(s.color), 2.0, Qt.PenStyle.DashLine if s.dashed else Qt.PenStyle.SolidLine))
                    p.drawLine(QPointF(lr.left() + 5, cy), QPointF(lr.left() + 14, cy))
                    p.setPen(QColor(T.TEXT_2))
                    p.drawText(
                        QRectF(lr.left() + 18, cy - row_h / 2.0, max_w + 4, row_h),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        s.name,
                    )

        if self._box_start is not None and self._box_end is not None:
            box = QRectF(self._box_start, self._box_end).normalized().intersected(r)
            tint = QColor(T.ACCENT)
            tint.setAlpha(34)
            p.setPen(QPen(QColor(T.ACCENT), 1.2, Qt.PenStyle.DashLine))
            p.setBrush(tint)
            p.drawRect(box)
        p.end()

    # ------------------------------------------------------------ 交互

    def _set_view(self, x0, x1, y0, y1) -> None:
        # Zoom and pan share the same limits, including both resource chart ordinates.
        if x1 <= x0 or y1 <= y0 or not all(map(math.isfinite, (x0, x1, y0, y1))):
            return
        ax, bx, ay, by = self._auto_bounds
        if self._y_mode == "log_sci" and (y0 < -300 or y1 > 300):
            return
        if not (1e-7 <= (x1 - x0) / max(1e-30, bx - ax) <= 1e4 and
                1e-7 <= (y1 - y0) / max(1e-30, by - ay) <= 1e4):
            return
        if self._has_y2():
            slope = (self._y2max - self._y2min) / (self._ymax - self._ymin)
            self._y2max = self._y2min + (y1 - self._ymin) * slope
            self._y2min += (y0 - self._ymin) * slope
        self._xmin, self._xmax = max(0., x0), x1 - min(0., x0)
        self._ymin, self._ymax = y0, y1
        self._zoomed = True
        self.update()

    def wheelEvent(self, ev) -> None:
        r = self._plot_rect()
        delta = ev.angleDelta().y() or ev.pixelDelta().y()
        if not self._has_data() or not r.contains(ev.position()) or not delta:
            ev.ignore()
            return
        cx, cy = self._to_data(ev.position(), r)
        factor = 0.82 ** max(-4., min(4., delta / 120.))
        self._set_view(cx + (self._xmin - cx) * factor, cx + (self._xmax - cx) * factor,
                       cy + (self._ymin - cy) * factor, cy + (self._ymax - cy) * factor)
        ev.accept()

    def mousePressEvent(self, ev) -> None:
        if ev.button()==Qt.RightButton and not self._plot_rect().contains(ev.position()):
            self.reset_view()
            ev.accept()
            return
        if self._has_data() and self._plot_rect().contains(ev.position()):
            if ev.button() == Qt.MouseButton.RightButton:
                self._box_start = self._box_end = ev.position()
                self.setCursor(Qt.CursorShape.CrossCursor)
                ev.accept()
                return
            if ev.button() == Qt.MouseButton.LeftButton:
                self._press_pos = self._drag_last = ev.position()
                self._dragged = False
                ev.accept()
                return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position()
        r = self._plot_rect()
        if self._box_start is not None:
            self._box_end = pos
            self.update()
            ev.accept()
            return
        if self._drag_last is not None and self._press_pos is not None:
            if self._dragged or (pos - self._press_pos).manhattanLength() >= 4.:
                self._dragged = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                dx = (self._drag_last.x() - pos.x()) / r.width() * (self._xmax - self._xmin)
                dy = (pos.y() - self._drag_last.y()) / r.height() * (self._ymax - self._ymin)
                self._drag_last = pos
                self._set_view(self._xmin + dx, self._xmax + dx, self._ymin + dy, self._ymax + dy)
                ev.accept()
                return
        if self._has_data() and r.contains(pos):
            if self._selectable and self._drag_last is None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            dx, dy = self._to_data(pos, r)
            self._on_hover(dx, dy)
            self.hoverXChanged.emit(self._hover_x)
            self.update()
        else:
            if self._drag_last is None:
                self.unsetCursor()
            if self._hover_x is not None:
                self._hover_x = None
                self.hoverXChanged.emit(None)
                self.update()
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.RightButton and self._box_start is not None:
            r = self._plot_rect()
            box = QRectF(self._box_start, ev.position()).normalized().intersected(r)
            clicked=(ev.position()-self._box_start).manhattanLength()<5
            self._box_start = self._box_end = None
            self.unsetCursor()
            if clicked:
                from display.plot_menu import reset_at
                reset_at(self,ev.position(),r,self.reset_view)
            elif box.width() >= 5 and box.height() >= 5:
                x0, y0 = self._to_data(box.bottomLeft(), r)
                x1, y1 = self._to_data(box.topRight(), r)
                self._set_view(x0, x1, y0, y1)
            self.update()
            ev.accept()
            return
        if ev.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            was_drag = self._dragged
            self._press_pos = None
            self._drag_last = None
            self._dragged = False
            self.unsetCursor()
            if not was_drag and self._selectable and self._has_data():
                r = self._plot_rect()
                if r.contains(ev.position()):
                    dx, _dy = self._to_data(ev.position(), r)
                    step = self._nearest_selectable_step(dx)
                    if step is not None:
                        self.pointSelected.emit(step)
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self.reset_view()
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)

    def leaveEvent(self, ev) -> None:
        self.unsetCursor()
        if self._hover_x is not None:
            self._hover_x = None
            self.hoverXChanged.emit(None)
            self.update()
        super().leaveEvent(ev)

    def _on_hover(self, x: float, y: float) -> None:
        self._hover_x = None


# ---------------------------------------------------------------- 几何优化 6 联图组件


class EnergyPlot(_CanvasChart):
    """Raw E, signed differences and a separately selectable magnitude plot."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.energies = []
        self._cycles = []
        self._unit = "kcal"
        self._reference = "magnitude"
        self._log = True
        self._x_integer = self._selectable = self._opt_box_style = True
        self._empty_msg = tr("等待能量数据…")
        self.final_steps = set()
        self._values = []

    def configure(self, unit, reference, log):
        if (unit, reference, log) != (self._unit, self._reference, self._log):
            self._zoomed = False
        self._unit, self._reference, self._log = unit, reference, log
        self._redraw()

    def set_unit(self, unit):
        if unit in ENERGY:
            self.configure(unit, self._reference, self._log)

    def update_energies(self, energies, cycles=None):
        self.energies = list(energies or [])
        self._cycles = ([int(i) for i in cycles] if cycles and len(cycles) == len(self.energies)
                        else list(range(1, len(self.energies)+1)))
        self._redraw()

    def _redraw(self):
        self._series, self._values, self._zero_end_pt = [], [], None
        self._highlight_pt = self._y_fixed = None
        self._y_mode = "linear"
        if self.energies:
            arr = np.asarray(self.energies)
            ref = {"first": arr[0], "min": arr.min(), "absolute": 0.}.get(self._reference, arr[-1])
            change = (arr-ref)*ENERGY[self._unit]
            if self._reference == "magnitude":
                change = np.abs(change)
            self._values = change.tolist()
            xs = list(map(float,self._cycles))
            if self._log and np.min(change) >= 0:
                self._y_mode = "log_sci"
                pos = change[change > 0]
                floor = max(1.e-300, float(pos.min())/4) if pos.size else 1.e-6
                ys = np.log10(np.where(change > 0,change,floor)).tolist()
                if 0. in self._values:
                    idx = self._values.index(0.)
                    self._zero_end_pt = (xs[idx],ys[idx])
                self._y_fixed = (min(ys)-.45, max(ys)+.45)
            else:
                ys = self._values
            colors = [COL_EMERALD if c in self.final_steps else T.ACCENT for c in self._cycles]
            self._series = [_LineSeries(tr("能量"),xs,ys,T.ACCENT,width=1.65,markers=True,
                                        point_colors=colors)]
        self._compute_bounds()
        self.update()

    def _ys(self):
        return self._series[0].ys if self._series else []

    def _nearest_selectable_step(self, x):
        return min(self._cycles,key=lambda c:abs(c-x),default=None)

    def value_at_step(self, step):
        if step not in self._cycles:
            return None
        i = self._cycles.index(step)
        e = self.energies[i]
        return e, difference(e,self.energies[i-1],self._unit) if i else None

    def label(self, step):
        return tr("最终求能") if step in self.final_steps else f"#{step}"

    def _selected_callout(self):
        if self._selected_x is None or self._selected_x not in self._cycles:
            return None
        step = int(self._selected_x)
        i = self._cycles.index(step)
        label = f"{self.label(step)}  {fmt(self._values[i], 6)} {SYMBOL[self._unit]}"
        return float(step), self._ys()[i], label, T.ACCENT

    def _on_hover(self, x, y):
        step = self._nearest_selectable_step(x)
        if step is None:
            return
        i = self._cycles.index(step)
        self._hover_x = float(step)
        e, de = self.value_at_step(step)
        unit = SYMBOL[self._unit]
        line = f"{self.label(step)} · E = {e:.9f} Eh · {self.ordinate()} = {fmt(self._values[i],6)} {unit}"
        if de is not None:
            line += f" · {tr('相邻步')} ΔE = {fmt(de,5,signed=True)} {unit}"
        self.hoverReadout.emit(line)

    def ordinate(self):
        return {"magnitude": "|E−Eₙ|", "absolute": "E", "min": "E−Eₘᵢₙ",
                "first": "E−E₁", "last": "E−Eₙ"}[self._reference]


class OptMetricPlot(_CanvasChart):
    """The printed value, its tolerance and the dimensionless quotient stay separate."""
    def __init__(self, metric_key, display_name, color=COL_INDIGO, parent=None):
        super().__init__(parent)
        self.metric_key, self.display_name, self._color = metric_key, display_name, color
        self._x_integer = self._selectable = self._opt_box_style = True
        self._empty_msg = tr("等待 {name}…",name=display_name)
        self._pts, self._display, self._plot_y = [], {}, {}
        self._unit, self._factor, self._log, self._ratio = "a.u.", 1., True, True

    def configure(self, unit, log, ratio_mode, cartesian):
        self._unit = SYMBOL[unit] if self.metric_key == "energy_change" else (
            ("Eh/Bohr" if "grad" in self.metric_key else "Bohr") if cartesian else "a.u.")
        self._factor = ENERGY[unit] if self.metric_key == "energy_change" else 1.
        if (log, ratio_mode) != (self._log, self._ratio):
            self._zoomed = False
        self._log, self._ratio = log, ratio_mode

    def update_cycles(self, cycles):
        self._pts, self._display, self._plot_y = [], {}, {}
        latest = None
        for row in cycles or []:
            info = (row.get("criteria") or {}).get(self.metric_key)
            if not info or info.get("value") is None:
                continue
            val = float(info["value"]) * self._factor
            tol = info.get("tol")
            tol = float(tol)*self._factor if tol is not None and tol > 0 and math.isfinite(tol) else None
            q = ratio(val,tol)
            passed = info.get("converged") if q is not None else None
            cycle = int(row["cycle"])
            self._pts.append((cycle,val,tol,passed))
            if not self._ratio or q is not None:
                self._display[cycle] = q if self._ratio else val
            latest = info
        self._series, self._hlines = [], []
        self._zero_end_pt = self._hband = self._y_fixed = self._corner_note = None
        self._y_mode = "linear"
        if self._display:
            values = list(self._display.values())
            use_log = self._log and min(values) >= 0
            if use_log:
                self._y_mode = "log_sci"
            floor = max(1.e-300,min((v for v in values if v>0),default=.004)/4)
            def coordinate(v):
                return math.log10(v if v > 0 else floor) if use_log else v
            self._plot_y = {i:coordinate(v) for i,v in self._display.items()}
            xs,ys,colors = [],[],[]
            limits = []
            for i, val, tol, ok in self._pts:
                if i not in self._plot_y:
                    continue
                xs.append(float(i))
                ys.append(self._plot_y[i])
                if self._display[i] == 0 and use_log:
                    self._zero_end_pt = xs[-1],ys[-1]
                colors.append(T.TEXT_MUTED if ok is None else COL_EMERALD if ok else COL_ROSE)
                if tol is not None:
                    limits.append((i,coordinate(1. if self._ratio else tol)))
            self._series = [_LineSeries(self.display_name,xs,ys,T.TEXT_2,width=1.45,
                                        markers=True,point_colors=colors)]
            if limits:
                if len({v for _,v in limits}) == 1 and len(limits)==len(xs):
                    level = limits[0][1]
                    self._hlines = [(level,T.WARNING,"",True)]
                    if not use_log and not self._ratio and self.metric_key=="energy_change":
                        self._hlines.append((-level,T.WARNING,"",True))
                else:
                    self._series.append(_LineSeries(tr("阈值"),[i for i,_ in limits],
                                                    [v for _,v in limits],T.WARNING,dashed=True))
            if use_log:
                bounds = ys + [v for _,v in limits]
                self._y_fixed = min(bounds)-.4, max(bounds)+.4
        self._compute_bounds()
        self.update()
        return latest

    def _nearest_selectable_step(self, x):
        return min(self._plot_y, key=lambda i:abs(i-x), default=None)

    def value_at_step(self, step):
        return next(((v,t,ok) for i,v,t,ok in self._pts if i==step), None)

    def _selected_callout(self):
        step = self._selected_x
        if step is None or step not in self._plot_y:
            return None
        v,t,ok = self.value_at_step(step)
        text = (f"|v|/tol = {self._display[step]:.4g}" if self._ratio
                else f"{fmt(v,sci=True)} {self._unit}")
        return float(step),self._plot_y[step],text,T.TEXT_2 if ok is None else COL_EMERALD if ok else COL_ROSE

    def _on_hover(self, x, y):
        i = self._nearest_selectable_step(x)
        if i is None:
            return
        self._hover_x = float(i)
        v,t,ok = self.value_at_step(i)
        flag = "—" if ok is None else "YES" if ok else "NO"
        self.hoverReadout.emit(f"#{i} · {self.display_name} {fmt(v,sci=True)} {self._unit}"
                               f" · {tr('阈值')} {fmt(t,sci=True)} {self._unit}"
                               f" · |v|/tol {fmt(ratio(v,t),4)} · {flag}")


class ScfSinglePlot(_CanvasChart):
    """单指标 SCF 实时监控曲线（kind: 'energy' | 'delta_e' | 'density' | 'residual'）。"""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._rows: list[dict] = []
        self._x_integer = True
        self._y_mode = "log_sci"
        self._show_legend = kind in ("density", "residual")
        self._empty_msg = tr("等待 SCF 迭代…")

    def _segments(self, key, label, color, dashed):
        """Break traces on gaps and changes in solver, even if a field reappears."""
        xs, ys = [], []
        previous = None
        plotted = False
        for row in [*self._rows,None]:
            value = row.get(key) if row else None
            algo = row.get("algo") if row else None
            if xs and (value is None or algo != previous):
                self._series.append(_LineSeries(label, xs, ys, color, width=1.85,
                                                dashed=dashed,markers=True))
                plotted = True
                xs, ys = [], []
            if value is not None:
                x = float(row["iter"])
                xs.append(x)
                ys.append(math.log10(abs(value)) if value else -15.)
                if value == 0:
                    self._zero_end_pt = x, ys[-1]
            previous = algo
        return plotted

    def update_scf(self, rows: list[dict], tols: dict[str, float] | None = None) -> None:
        self._rows = list(rows or [])
        self._series = []
        self._hlines = []
        self._vlines = []
        self._y_fixed = None
        self._zero_end_pt = None

        if not self._rows:
            self._compute_bounds()
            self.update()
            return

        tmap = self._tols = tols or {}
        prev_algo = None
        for r in self._rows:
            algo = r.get("algo")
            if prev_algo and algo and algo != prev_algo:
                self._vlines.append((float(r["iter"]) - 0.5, COL_VIOLET, f"→ {algo}"))
            prev_algo = algo

        if self._kind == "energy":
            pts_e = [(float(r["iter"]), float(r["energy"])) for r in self._rows if r.get("energy") is not None]
            if pts_e:
                xs = [p[0] for p in pts_e]
                e_last = pts_e[-1][1]
                diffs = [abs(p[1] - e_last) for p in pts_e]
                pos_diffs = [d for d in diffs if d > 0.0]
                floor = max(1e-16, (min(pos_diffs) / 4.0) if pos_diffs else 1e-12)
                ys = [math.log10(d if d > 0.0 else floor) for d in diffs]
                self._series = [
                    _LineSeries(tr("|E - E末|"), xs, ys, COL_INK, width=1.9, fill=False, markers=True)
                ]
                y_lo = min(ys) - 0.35
                y_hi = max(ys) + 0.35
                # TolE tests adjacent iterations, never the difference to the last row.
                if y_hi - y_lo < 0.8:
                    y_lo, y_hi = y_lo - 0.5, y_hi + 0.5
                self._y_fixed = (y_lo, y_hi)
                self._zero_end_pt = (xs[-1], ys[-1])
        elif self._kind == "delta_e":
            xs, ys = [], []
            for r in self._rows:
                de = r.get("delta_e")
                if de is not None and abs(de) > 0:
                    xs.append(float(r["iter"]))
                    ys.append(math.log10(max(1e-14, abs(de))))
            if xs:
                self._series = [_LineSeries("|ΔE|", xs, ys, COL_INK, width=1.9, fill=False, markers=True)]
                tol_e = tmap.get("tol_e")
                if tol_e is not None and tol_e > 0:
                    self._hlines = [(math.log10(float(tol_e)), T.WARNING, f"TolE {float(tol_e):.0e} Eh", True)]
        elif self._kind == "density":
            has_rms = False
            has_max = False
            for key, lbl, col, dashed in (
                ("rms_dp", "RMSDP", COL_INK, False),
                ("max_dp", "MaxDP", COL_SLATE, True),
            ):
                if self._segments(key,lbl,col,dashed):
                    if key == "rms_dp":
                        has_rms = True
                    else:
                        has_max = True
            if has_rms and tmap.get("tol_rms_dp"):
                trms = float(tmap["tol_rms_dp"])
                if trms > 0:
                    self._hlines.append((math.log10(trms), T.WARNING, f"RMS {trms:.0e}", True))
            if has_max and tmap.get("tol_max_dp"):
                tmax = float(tmap["tol_max_dp"])
                if tmax > 0:
                    self._hlines.append((math.log10(tmax), COL_TOL_OK, f"Max {tmax:.0e}", True))
        else:
            has_diis = False
            has_grad = False
            for key, lbl, col, dashed in (
                ("diis_err", "DIISErr", COL_INK, False),
                ("max_grad", "MaxGrad", COL_INK_SOFT, True),
            ):
                if self._segments(key,lbl,col,dashed):
                    if key == "diis_err":
                        has_diis = True
                    else:
                        has_grad = True
            if has_diis and tmap.get("tol_diis"):
                td = float(tmap["tol_diis"])
                if td > 0:
                    lbl_d = f"DIIS {td:.0e}" if has_grad else f"Tol {td:.0e}"
                    self._hlines.append((math.log10(td), T.WARNING, lbl_d, True))
            if has_grad and tmap.get("tol_grad"):
                tg = float(tmap["tol_grad"])
                if tg > 0:
                    lbl_g = f"Grad {tg:.0e}" if has_diis else f"Tol {tg:.0e}"
                    col_g = COL_TOL_OK if has_diis else T.WARNING
                    self._hlines.append((math.log10(tg), col_g, lbl_g, True))

        self._compute_bounds()
        self.update()

    def _on_hover(self, x: float, y: float) -> None:
        if not self._rows:
            return
        best = min(self._rows, key=lambda r: abs(r["iter"] - x))
        self._hover_x = float(best["iter"])
        parts = [f"Iter {best['iter']} ({best.get('algo', 'SCF')})", f"E = {best['energy']:.7f} Eh"]
        if self._kind == "energy":
            last = next((r["energy"] for r in reversed(self._rows) if r.get("energy") is not None),None)
            if last is not None:
                parts.append(f"|E−Eₙ| = {fmt(abs(best['energy']-last),sci=True)} Eh")
        else:
            fields = {"delta_e":[("delta_e","ΔE","tol_e"," Eh")],
                      "density":[("rms_dp","RMSDP","tol_rms_dp",""),("max_dp","MaxDP","tol_max_dp","")],
                      "residual":[("diis_err","DIISErr","tol_diis",""),("max_grad","MaxGrad","tol_grad","")]}
            for key,label,tkey,unit in fields.get(self._kind,()):
                if best.get(key) is not None:
                    text = f"{label} = {fmt(best[key],sci=True)}{unit}"
                    tol = self._tols.get(tkey)
                    if tol and tol>0:
                        text += f" · {tkey} = {tol:.2e}{unit}"
                    parts.append(text)
        self.hoverReadout.emit(" · ".join(parts))


# ---------------------------------------------------------------- 资源时序与模块内存图表


class ResourceLinePlot(_CanvasChart):
    """单一维度实时资源时序图（kind: 'cpu' | 'mem' | 'disk_io' | 'scratch'）。"""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._mem_mode = "host_pct"
        self.memory_kind = "RSS"
        self._disk_mode = "io"
        self._t: list[float] = []
        self._s1: list[float] = []
        self._s2: list[float] = []
        self._s3: list[float] = []
        self._s4: list[float] = []
        self._budget_mb: float | None = None
        self._empty_msg = tr("正在采集…")

    def reset_series(self) -> None:
        self._t.clear()
        self._s1.clear()
        self._s2.clear()
        self._s3.clear()
        self._s4.clear()
        self._redraw()

    def set_mem_mode(self, mode: str) -> None:
        self._mem_mode = mode
        self._redraw()

    def set_disk_mode(self, mode: str) -> None:
        if mode in ("io", "scratch") and mode != self._disk_mode:
            self._disk_mode = mode
            self._zoomed = False
            self._redraw()

    def set_budget(self, maxcore_mb: float | None, nprocs: int | None) -> None:
        if maxcore_mb and maxcore_mb > 0:
            self._budget_mb = float(maxcore_mb) * max(1, int(nprocs or 1))
        else:
            self._budget_mb = None

    def append_point(
        self,
        t_sec: float,
        v1: float,
        v2: float = 0.0,
        v3: float = 0.0,
        v4: float = 0.0,
        *, redraw: bool = True,
    ) -> None:
        self._t.append(float(t_sec))
        self._s1.append(float(v1))
        self._s2.append(float(v2))
        self._s3.append(float(v3))
        self._s4.append(float(v4))
        if len(self._t) > 300:
            del self._t[:-300]
            del self._s1[:-300]
            del self._s2[:-300]
            del self._s3[:-300]
            del self._s4[:-300]
        if redraw:
            self._redraw()

    def _redraw(self) -> None:
        self._series = []
        self._hlines = []
        self._y_fixed = None
        self._y2_fixed = None

        if not self._t:
            self._compute_bounds()
            self.update()
            return

        if self._kind == "cpu":
            self._show_legend = True
            self._y_fixed = (0.0, 102.0)
            self._series = [
                _LineSeries(tr("整机 CPU %"), self._t, self._s1, COL_SLATE, width=1.6, dashed=True, markers=False),
                _LineSeries("ORCA CPU %", self._t, self._s2, COL_INK, width=1.9, fill=True, markers=False),
            ]
        elif self._kind == "mem":
            self._show_legend = True
            self._series = [
                _LineSeries(tr("整机占用 %"), self._t, self._s1, COL_SLATE, width=1.65, dashed=True, markers=False, y_axis=1),
                _LineSeries(tr("ORCA 占用 MiB"), self._t, self._s2, COL_INK, width=1.9, fill=True, markers=False, y_axis=2),
            ]
            self._y_fixed = (0.0, 102.0)
            ymax = max(self._s2 or [10.0]) * 1.25 + 5.0
            self._y2_fixed = (0.0, max(16.0, ymax))
        elif self._kind == "disk_io":
            self._show_legend = True
            self._series = [
                _LineSeries(tr("读速 MiB/s"), self._t, self._s1, T.ACCENT, width=1.9, fill=True, markers=False, y_axis=1),
                _LineSeries(tr("写速 MiB/s"), self._t, self._s2, COL_TOL_NO, width=1.9, markers=False, y_axis=1),
                _LineSeries(tr("累计读 MiB"), self._t, self._s3, COL_EMERALD, width=1.8, dashed=True, markers=False, y_axis=2),
                _LineSeries(tr("累计写 MiB"), self._t, self._s4, T.WARNING, width=1.8, dashed=True, markers=False, y_axis=2),
            ]
            peak_rate = max(max(self._s1 or [0.0]), max(self._s2 or [0.0]))
            peak_tot = max(max(self._s3 or [0.0]), max(self._s4 or [0.0]))
            self._y_fixed = (0.0, max(1.0, peak_rate * 1.25 + 0.5))
            self._y2_fixed = (0.0, max(1.0, peak_tot * 1.2 + 0.5))
        else:
            self._show_legend = False
            self._series = [
                _LineSeries(tr("暂存 MiB"), self._t, self._s1, COL_INK, width=1.9, fill=True, markers=False)
            ]
            ymax = max(self._s1 or [1.0]) * 1.25 + 1.0
            self._y_fixed = (0.0, ymax)

        if getattr(self, "host_only", False):
            self._series = self._series[:1] if self._kind in ("cpu","mem") else []
            self._y2_fixed = None
        self._compute_bounds()
        self.update()

    def _on_hover(self, x: float, y: float) -> None:
        if not self._t:
            return
        idx = min(range(len(self._t)), key=lambda i: abs(self._t[i] - x))
        self._hover_x = self._t[idx]
        if self._kind == "cpu":
            self.hoverReadout.emit(
                tr("t = {t:.0f}s · 整机 CPU {v:.0f}% · ORCA CPU {o:.0f}%",
                   t=self._t[idx], v=self._s1[idx], o=self._s2[idx])
            )
        elif self._kind == "mem":
            self.hoverReadout.emit(
                tr("t = {t:.0f}s · 整机内存 {v:.0f}% · ORCA {kind} {o:.1f} MiB",kind=self.memory_kind,
                   t=self._t[idx], v=self._s1[idx], o=self._s2[idx])
            )
        elif self._kind == "disk_io":
            rt = f"{self._s3[idx] / 1024.0:.2f} GiB" if self._s3[idx] >= 1024.0 else f"{self._s3[idx]:.1f} MiB"
            wt = f"{self._s4[idx] / 1024.0:.2f} GiB" if self._s4[idx] >= 1024.0 else f"{self._s4[idx]:.1f} MiB"
            self.hoverReadout.emit(
                tr("t = {t:.0f}s · ORCA 读速 {r:.2f} MiB/s · 写速 {w:.2f} MiB/s · 累计读 {rt} · 累计写 {wt}").format(
                    t=self._t[idx], r=self._s1[idx], w=self._s2[idx], rt=rt, wt=wt,
                )
            )
        else:
            self.hoverReadout.emit(tr("t = {t:.0f}s · 作业暂存 {v:.1f} MiB",
                   t=self._t[idx], v=self._s1[idx]))


class MemoryModulePlot(_CanvasChart):
    """Module peak figures in the MB units printed by ORCA."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[dict] = []
        self._empty_msg = tr("暂无模块内存报告")

    def update_memory(self, memory: list[dict], maxcore_mb: float | None = None) -> None:
        agg: dict[str, float] = {}
        order: list[str] = []
        for item in memory or []:
            mod = str(item.get("module") or "")
            mb = item.get("mb")
            if not mod or mb is None:
                continue
            if mod not in agg:
                order.append(mod)
                agg[mod] = float(mb)
            else:
                agg[mod] = max(agg[mod], float(mb))

        self._items = [{"module": m, "mb": agg[m]} for m in order]
        self._bars = []
        self._hlines = []
        self._x_tick_labels = None

        if not self._items:
            self._compute_bounds()
            self.update()
            return

        self._x_tick_labels = {i: it["module"] for i, it in enumerate(self._items)}
        for i, it in enumerate(self._items):
            col = COL_BLUE
            self._bars.append(_BarItem(float(i), it["mb"], col, it["module"]))

        # MaxCore is a per-process budget with a different accounting scope.
        self._compute_bounds()
        self.update()

    def _on_hover(self, x: float, y: float) -> None:
        if not self._items:
            return
        idx = max(0, min(len(self._items) - 1, int(round(x))))
        it = self._items[idx]
        self._hover_x = float(idx)
        self.hoverReadout.emit(tr("模块 {module} · 峰值内存 {mb:.1f} MB", module=it["module"], mb=it["mb"]))


# ---------------------------------------------------------------- 多任务通用 Swiss-Lab 图表


class ProfileLinePlot(_CanvasChart):
    """通用精密单线/双线轮廓图（适配 IRC 路径、Scan PES、NEB MEP、MD 轨迹等，支持 kcal/Eh 切换与选点）。"""

    def __init__(
        self,
        *,
        selectable: bool = False,
        x_integer: bool = True,
        empty_msg: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._opt_box_style = True
        self._selectable = bool(selectable)
        self._x_integer = bool(x_integer)
        self._empty_msg = empty_msg or tr("等待计算数据…")
        self._points: list[dict] = []
        self._unit = "kcal"
        self._ref_mode = "min"  # "min" | "first" | "zero"
        self._step_ids: list[int] = []
        self._xs: list[float] = []
        self._val_label = "E"

    def set_unit(self, unit: str) -> None:
        if unit in ENERGY and unit != self._unit:
            self._unit = unit
            self._zoomed = False
            self._redraw()

    def set_profile(
        self,
        points: list[dict],
        *,
        series_name: str = "Value",
        val_label: str = "E",
        ref_mode: str = "min",
        x_integer: bool | None = None,
        show_zero_hline: bool = False,
        x_tick_labels: dict[int, str] | None = None,
    ) -> None:
        """points 每项含: x (float), step (int), raw_eh (float|None), y (float), label (str), marker_color (str|None), highlight (bool)."""
        self._points = list(points or [])
        self._val_label = val_label
        self._ref_mode = ref_mode
        if x_integer is not None:
            self._x_integer = bool(x_integer)
        self._show_zero_hline = bool(show_zero_hline)
        self._x_tick_labels = x_tick_labels
        self._series_name = series_name
        self._redraw()

    def _compute_ys(self) -> list[float]:
        if not self._points:
            return []
        if "raw_eh" in self._points[0] and self._points[0].get("raw_eh") is not None:
            raws = [float(pt["raw_eh"]) for pt in self._points]
            if self._ref_mode == "zero":
                ref = 0.
            elif self._ref_mode == "first":
                ref = raws[0]
            elif self._ref_mode == "ts":
                ts_vals = [float(pt["raw_eh"]) for pt in self._points if pt.get("is_ts")]
                ref = ts_vals[0] if ts_vals else raws[0]
            else:
                ref = min(raws)
            self._reference_eh = ref
            return [difference(r, ref, self._unit) for r in raws]
        return [float(pt.get("y", 0.0)) for pt in self._points]

    def _redraw(self) -> None:
        self._series = []
        self._hlines = []
        self._vlines = []
        self._highlight_pt = None
        self._xs = []
        self._step_ids = []

        if not self._points:
            self._compute_bounds()
            self.update()
            return

        xs = [float(pt.get("x", i + 1)) for i, pt in enumerate(self._points)]
        ys = self._compute_ys()
        self._xs = xs
        self._step_ids = [int(pt.get("step", i + 1)) for i, pt in enumerate(self._points)]
        pcols = [
            str(pt.get("marker_color") or T.ACCENT)
            for pt in self._points
        ]
        self._series = [
            _LineSeries(
                getattr(self, "_series_name", self._val_label),
                xs,
                ys,
                T.ACCENT,
                width=1.75,
                fill=True,
                markers=True,
                point_colors=pcols,
            )
        ]

        if getattr(self, "_show_zero_hline", False):
            self._hlines.append((0.0, COL_SLATE, "0", True))

        for pt, xv, yv in zip(self._points, xs, ys):
            if pt.get("vline"):
                self._vlines.append((xv, str(pt.get("vline_color") or COL_TOL_NO), str(pt["vline"])))
            if pt.get("highlight"):
                self._highlight_pt = (xv, yv, str(pt.get("marker_color") or COL_ROSE))

        self._compute_bounds()
        self.update()

    def value_at_step(self, step: int) -> tuple[dict, float] | None:
        ys = self._compute_ys()
        for pt, yv in zip(self._points, ys):
            if int(pt.get("step", -1)) == int(step):
                return pt, yv
        return None

    def _nearest_selectable_step(self, x: float) -> int | None:
        if not self._xs:
            return None
        bi = min(range(len(self._xs)), key=lambda i: abs(self._xs[i] - x))
        return int(self._step_ids[bi])

    def _selected_callout(self) -> tuple[float, float, str, str] | None:
        if self._selected_x is None or not self._xs:
            return None
        target = int(round(self._selected_x))
        ys = self._compute_ys()
        for i, sid in enumerate(self._step_ids):
            if sid == target:
                pt = self._points[i]
                lbl = str(pt.get("short_lbl") or f"#{sid}")
                if pt.get("raw_eh") is not None:
                    txt = f"{lbl} · ΔE {self.rel_text(ys[i])}"
                else:
                    txt = f"{lbl} · {ys[i]:.4g} {self._val_label}"
                return self._xs[i], ys[i], txt, T.ACCENT
        return None

    @property
    def unit_text(self):
        return SYMBOL[self._unit]

    def rel_text(self, y):
        return fmt(y, 6 if self._unit=="eh" else 4, signed=True)+" "+self.unit_text

    def hover_text(self, pt, y):
        label = " · ".join(x for x in (pt.get("label"),pt.get("detail")) if x)
        if pt.get("raw_eh") is not None:
            return f"{label} · E {pt['raw_eh']:.8f} Eh · ΔE {self.rel_text(y)}"
        return pt.get("hover") or f"{label} · {self._val_label} = {y:.5g}"

    def _on_hover(self, x, y):
        if not self._xs:
            return
        bi = min(range(len(self._xs)),key=lambda i:abs(self._xs[i]-x))
        self._hover_x = self._xs[bi]
        self.hoverReadout.emit(self.hover_text(self._points[bi],self._series[0].ys[bi]))


class ThresholdMetricPlot(_CanvasChart):
    """对数刻度收敛判据曲线（虚线收敛限 + 达标绿点/未达标红点，适配 IRC/NEB/Scan 内部收敛）。"""

    def __init__(self, *, empty_msg: str = "", selectable: bool = False, parent=None):
        super().__init__(parent)
        self._opt_box_style = True
        self._y_mode = "log_sci"
        self._x_integer = True
        self._selectable = bool(selectable)
        self._empty_msg = empty_msg or tr("等待收敛指标…")
        self.quantity_unit = ""
        self._values_by_step = {}
        self._items: list[dict] = []
        self._xs: list[float] = []
        self._step_ids: list[int] = []

    def set_metrics(
        self,
        series_specs: list[dict],
        *,
        hlines: list[tuple[float, str, str]] | None = None,
        corner_note: tuple[str, str] | None = None,
        show_legend: bool = False,
    ) -> None:
        """series_specs 每项: name, xs, step_ids, raw_vals, tol (float|None), color (str), dashed (bool)."""
        self._series = []
        self._hlines = []
        self._values_by_step = {}
        self._zero_end_pt = None
        self._items = list(series_specs or [])
        self._show_legend = bool(show_legend)
        self._corner_note = corner_note
        self._xs = []
        self._step_ids = []

        ys_all: list[float] = []
        for idx_s, sp in enumerate(self._items):
            xs: list[float] = []
            ys: list[float] = []
            sids: list[int] = []
            pcols: list[str] = []
            tol = sp.get("tol")
            for xv, sid, raw_v in zip(sp.get("xs", ()), sp.get("step_ids", sp.get("xs", ())), sp.get("raw_vals", ())):
                if raw_v is None:
                    continue
                v = abs(float(raw_v))
                lv = math.log10(v) if v>0 else -15.
                if v == 0:
                    self._zero_end_pt = float(xv), lv
                xs.append(float(xv))
                ys.append(lv)
                sids.append(int(sid))
                ys_all.append(lv)
                if tol is not None and tol > 0:
                    pcols.append(COL_EMERALD if v <= float(tol) else COL_AMBER)
                else:
                    pcols.append(str(sp.get("color") or COL_GRAPHITE))
                self._values_by_step.setdefault(int(sid),[]).append(
                    (float(xv),lv,float(raw_v),sp.get("short_name") or sp.get("name"),pcols[-1],tol))
            if xs:
                self._series.append(
                    _LineSeries(
                        str(sp.get("name") or ""),
                        xs,
                        ys,
                        str(sp.get("color") or COL_GRAPHITE),
                        width=1.65,
                        dashed=bool(sp.get("dashed", False)),
                        markers=True,
                        point_colors=pcols,
                    )
                )

        self._step_ids = sorted(self._values_by_step)
        self._xs = [self._values_by_step[i][0][0] for i in self._step_ids]
        for y_raw, col, lbl in (hlines or []):
            if y_raw is not None and float(y_raw) > 0:
                ly = math.log10(float(y_raw))
                self._hlines.append((ly, col, lbl, True))
                ys_all.append(ly)

        if ys_all:
            self._y_fixed = (min(ys_all) - 0.38, max(ys_all) + 0.38)
        else:
            self._y_fixed = None

        self._compute_bounds()
        self.update()

    def _nearest_selectable_step(self, x: float) -> int | None:
        if not self._xs or not self._selectable:
            return None
        bi = min(range(len(self._xs)), key=lambda i: abs(self._xs[i] - x))
        return int(self._step_ids[bi])

    def _selected_callout(self) -> tuple[float, float, str, str] | None:
        if self._selected_x is None or not self._xs or not self._series:
            return None
        target = int(round(self._selected_x))
        choices = self._values_by_step.get(target)
        if not choices:
            return None
        x, y, value, name, color, _ = choices[0]
        return x,y,f"#{target} · {name} {fmt(value,sci=True)} {self.quantity_unit}".rstrip(),color

    def _on_hover(self, x, y):
        if not self._xs:
            return
        bi = min(range(len(self._xs)), key=lambda i: abs(self._xs[i]-x))
        self._hover_x = self._xs[bi]
        step = self._step_ids[bi]
        parts = [f"#{step}"]
        for _,_,value,name,_,tol in self._values_by_step[step]:
            item = f"{name} = {fmt(value,sci=True)} {self.quantity_unit}".rstrip()
            if tol is not None and tol>0:
                item += f" · {tr('阈值')} {fmt(tol,sci=True)} {self.quantity_unit}".rstrip()
            parts.append(item)
        self.hoverReadout.emit(" · ".join(parts))


class StickSpectrumPlot(_CanvasChart):
    """棒状光谱图（适配 IR 振动光谱与 TD-DFT 电子吸收谱，虚频自动标红）。"""

    def __init__(self, *, empty_msg: str = "", parent=None):
        super().__init__(parent)
        self._opt_box_style = True
        self._empty_msg = empty_msg or tr("等待光谱数据…")
        self._sticks: list[dict] = []

    def set_sticks(self, sticks: list[dict], *, bar_width: float = 16.0) -> None:
        """sticks 每项含: x (float), y (float), color (str), hover (str)."""
        self._sticks = sorted(list(sticks or []), key=lambda d: float(d.get("x", 0.0)))
        self._bars = []
        self._hlines = []
        self._vlines = []
        if not self._sticks:
            self._compute_bounds()
            self.update()
            return
        xs = [float(d["x"]) for d in self._sticks]
        span = max(xs) - min(xs)
        self._bar_width = max(bar_width*.04, span * 0.012) if span > 0 else bar_width
        for d in self._sticks:
            self._bars.append(
                _BarItem(float(d["x"]), float(d["y"]), str(d.get("color") or COL_INK))
            )
        self._compute_bounds()
        self.update()

    def _nearest_selectable_step(self,x):
        if not self._sticks:
            return None
        return min(self._sticks,key=lambda s:abs(s["x"]-x)).get("step")

    def _selected_callout(self):
        if self._selected_x is None:
            return None
        for row in self._sticks:
            if row.get("step")==self._selected_x:
                return row["x"],row["y"],f"{row['label']} · f={row['y']:.4g}",row["color"]
        return None

    def _on_hover(self, x: float, y: float) -> None:
        if not self._sticks:
            return
        best = min(self._sticks, key=lambda d: abs(float(d["x"]) - x))
        self._hover_x = float(best["x"])
        self.hoverReadout.emit(str(best.get("hover") or f"{best['x']:.1f} : {best['y']:.3f}"))
