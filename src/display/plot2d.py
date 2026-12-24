# -*- coding: utf-8 -*-
"""display.plot2d —— 统一 Origin 级 2D 科学绘图控件（纯 Qt 6 QPainter，零 matplotlib）。

供优化曲线、光谱图、内存变化曲线、MD 能量/温度曲线、实时监控曲线统一复用：
- Origin 级样式定制（PlotStyle）：轴线宽、曲线线宽、棒谱线宽、刻度线长/线宽/方向/频次、
  坐标轴标签格式（如 %.1f / %.2e / %.3g）、网格线开关与样式、X 轴反转（IR/NMR）、线型（line/step/stick/scatter）；
- 交互：左键框选放大（多级视图栈）、右键退回、中键平移、滚轮/Ctrl+滚轮缩放、双击还原、
  悬停显示数据点数值、左键点击数据点发射 `point_clicked(int)` 信号（驱动 3D 跳帧）；
- 矢量导出支持：`render_to_painter(painter, rect)` 供 `file_output.export_vector(..., fmt='pdf')` 直接渲染真矢量 PDF。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QMainWindow, QWidget


@dataclass
class PlotStyle:
    bg_color: str = "#FFFFFF"
    axis_color: str = "#334155"
    grid_color: str = "#E2E8F0"
    text_color: str = "#0F172A"
    dim_color: str = "#64748B"
    axis_width: float = 1.2
    curve_width: float = 1.8
    stick_width: float = 1.2
    tick_direction: str = "out"      # out | in | both
    tick_length: float = 5.0
    tick_width: float = 1.1
    tick_count_x: int = 6
    tick_count_y: int = 5
    tick_interval_x: float = 0.0     # >0 时按固定间隔出现刻度
    tick_interval_y: float = 0.0
    x_label_fmt: str = "%.4g"
    y_label_fmt: str = "%.4g"
    show_grid_x: bool = True
    show_grid_y: bool = True
    grid_style: str = "solid"        # solid | dash | dot
    invert_x: bool = False
    link_type: str = "line"          # line | step


@dataclass
class PlotSeries:
    name: str
    xs: list[float]
    ys: list[float]
    color: str = "#2563EB"
    mode: str = "line"               # line | step | stick | scatter
    width: float | None = None
    marker_radius: float = 3.2
    show_markers: bool = False


def _nice_step(span: float, target: int = 5) -> float:
    if span <= 0 or not math.isfinite(span):
        return 1.0
    raw = span / max(1, target)
    mag = 10.0 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * mag:
            return m * mag
    return 10.0 * mag


def _fmt_tick(val: float, fmt: str, step: float | None = None) -> str:
    if fmt in ("", "auto", "%.4g") and step is not None and 0.0 < step < 0.05:
        dec = min(6, max(2, -int(math.floor(math.log10(step))) + 1))
        return f"{val:.{dec}f}"
    try:
        return fmt % val
    except Exception:  # noqa: BLE001
        return f"{val:.4g}"


from core.i18n import tr


class ScientificPlotWidget(QWidget):
    """统一 2D 科学绘图控件。"""

    point_clicked = Signal(int)

    def __init__(self, parent=None, *, style: PlotStyle | None = None,
                 wheel_needs_ctrl: bool = False):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(180)
        self.style_cfg = style or PlotStyle()
        self._wheel_needs_ctrl = wheel_needs_ctrl
        self.title = ""
        self.xlabel = ""
        self.ylabel = ""
        self.series: list[PlotSeries] = []
        self.hlines: list[tuple[float, str, str]] = []  # (y, color, label)
        self.selected_index: int | None = None
        self.hover_index: int | None = None

        self._xmin, self._xmax = 0.0, 1.0
        self._ymin, self._ymax = 0.0, 1.0
        self._views: list[tuple[float, float, float, float]] = []
        self._drag_mode: str | None = None
        self._press_pos: QPointF | None = None
        self._pan_last: QPointF | None = None
        self._box_rect: QRectF | None = None
        self._is_popout: bool = False
        self._popout_windows: list[QMainWindow] = []
        self.setToolTip(tr("交互式数据曲线"))

    def set_plot(self, series: list[PlotSeries], *, title: str = "",
                 xlabel: str = "", ylabel: str = "",
                 hlines: list[tuple[float, str, str]] | None = None):
        self.series = list(series)
        self.title = title
        self.xlabel = xlabel
        self.ylabel = ylabel
        self.hlines = list(hlines or [])
        self._views.clear()
        self.reset_view()
        self.update()

    def set_selected_index(self, idx: int | None):
        self.selected_index = idx
        self.update()

    def reset_view(self):
        xs_all = [x for s in self.series for x in s.xs if math.isfinite(x)]
        ys_all = [y for s in self.series for y in s.ys if math.isfinite(y)]
        for yv, _, _ in self.hlines:
            if math.isfinite(yv):
                ys_all.append(yv)
        if not xs_all or not ys_all:
            self._xmin, self._xmax, self._ymin, self._ymax = 0.0, 1.0, 0.0, 1.0
            return
        x0, x1 = min(xs_all), max(xs_all)
        y0, y1 = min(ys_all), max(ys_all)
        dx = (x1 - x0) * 0.05 if x1 > x0 else 1.0
        dy = (y1 - y0) * 0.12 if y1 > y0 else 1.0
        top_pad = (y1 - y0) * (0.18 if self.hlines else 0.12) if y1 > y0 else 1.0
        self._xmin, self._xmax = x0 - dx, x1 + dx
        self._ymin, self._ymax = y0 - dy, y1 + top_pad

    def _plot_rect(self, bounds: QRectF | None = None) -> QRectF:
        b = bounds if bounds is not None else QRectF(self.rect())
        top = 28.0 if self.title else 14.0
        span_y = abs(self._ymax - self._ymin)
        left_pad = 86.0 if (0.0 < span_y < 0.05) else 70.0
        return QRectF(b.left() + left_pad, b.top() + top,
                      max(40.0, b.width() - left_pad - 20.0),
                      max(40.0, b.height() - top - 42.0))

    def _x_to_px(self, x: float, r: QRectF) -> float:
        span = max(1e-12, self._xmax - self._xmin)
        t = (x - self._xmin) / span
        if self.style_cfg.invert_x:
            t = 1.0 - t
        return r.left() + t * r.width()

    def _px_to_x(self, px: float, r: QRectF) -> float:
        t = (px - r.left()) / max(1.0, r.width())
        if self.style_cfg.invert_x:
            t = 1.0 - t
        return self._xmin + t * (self._xmax - self._xmin)

    def _y_to_px(self, y: float, r: QRectF) -> float:
        span = max(1e-12, self._ymax - self._ymin)
        return r.bottom() - (y - self._ymin) / span * r.height()

    def _px_to_y(self, py: float, r: QRectF) -> float:
        return self._ymax - (py - r.top()) / max(1.0, r.height()) * (self._ymax - self._ymin)

    def _grid_pen(self) -> QPen:
        st = self.style_cfg.grid_style
        pen = QPen(QColor(self.style_cfg.grid_color), 1.0)
        if st == "dash":
            pen.setStyle(Qt.DashLine)
        elif st == "dot":
            pen.setStyle(Qt.DotLine)
        return pen

    def render_to_painter(self, p: QPainter, bounds: QRectF) -> None:
        """把当前图表完整绘制到任意 QPainter（同时支持屏幕显示与真矢量 PDF/SVG 导出）。"""
        cfg = self.style_cfg
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.fillRect(bounds, QColor(cfg.bg_color))

        r = self._plot_rect(bounds)
        f = self.font()
        f.setPointSize(8)
        p.setFont(f)

        if self.title:
            tf = self.font()
            tf.setPointSize(9)
            tf.setBold(True)
            p.setFont(tf)
            p.setPen(QColor(cfg.text_color))
            p.drawText(QRectF(r.left(), bounds.top() + 4, r.width(), 20),
                       Qt.AlignLeft | Qt.AlignVCenter, self.title)
            p.setFont(f)

        if not self.series:
            p.setPen(QColor(cfg.dim_color))
            p.drawText(r, Qt.AlignCenter, "暂无数据")
            p.restore()
            return

        # Y 刻度与网格
        ystep = (cfg.tick_interval_y if cfg.tick_interval_y > 0
                 else _nice_step(self._ymax - self._ymin, cfg.tick_count_y))
        y = math.ceil(self._ymin / ystep) * ystep
        guard = 0
        while y <= self._ymax + 1e-9 and guard < 200:
            guard += 1
            py = self._y_to_px(y, r)
            if r.top() - 1 <= py <= r.bottom() + 1:
                if cfg.show_grid_y:
                    p.setPen(self._grid_pen())
                    p.drawLine(QPointF(r.left(), py), QPointF(r.right(), py))
                p.setPen(QPen(QColor(cfg.axis_color), cfg.tick_width))
                if cfg.tick_direction in ("out", "both"):
                    p.drawLine(QPointF(r.left() - cfg.tick_length, py), QPointF(r.left(), py))
                if cfg.tick_direction in ("in", "both"):
                    p.drawLine(QPointF(r.left(), py), QPointF(r.left() + cfg.tick_length, py))
                p.setPen(QColor(cfg.dim_color))
                p.drawText(QRectF(bounds.left() + 2, py - 8, r.left() - bounds.left() - 10, 16),
                           Qt.AlignRight | Qt.AlignVCenter, _fmt_tick(y, cfg.y_label_fmt, ystep))
            y += ystep

        # X 刻度与网格
        xstep = (cfg.tick_interval_x if cfg.tick_interval_x > 0
                 else _nice_step(self._xmax - self._xmin, cfg.tick_count_x))
        x = math.ceil(self._xmin / xstep) * xstep
        guard = 0
        while x <= self._xmax + 1e-9 and guard < 200:
            guard += 1
            px = self._x_to_px(x, r)
            if r.left() - 1 <= px <= r.right() + 1:
                if cfg.show_grid_x:
                    p.setPen(self._grid_pen())
                    p.drawLine(QPointF(px, r.top()), QPointF(px, r.bottom()))
                p.setPen(QPen(QColor(cfg.axis_color), cfg.tick_width))
                if cfg.tick_direction in ("out", "both"):
                    p.drawLine(QPointF(px, r.bottom()), QPointF(px, r.bottom() + cfg.tick_length))
                if cfg.tick_direction in ("in", "both"):
                    p.drawLine(QPointF(px, r.bottom() - cfg.tick_length), QPointF(px, r.bottom()))
                p.setPen(QColor(cfg.dim_color))
                p.drawText(QRectF(px - 34, r.bottom() + 6, 68, 16),
                           Qt.AlignHCenter | Qt.AlignTop, _fmt_tick(x, cfg.x_label_fmt, xstep))
            x += xstep

        # 坐标轴边框
        p.setPen(QPen(QColor(cfg.axis_color), cfg.axis_width))
        p.drawRect(r)

        # 参考横线
        p.save()
        p.setClipRect(r)
        for yv, col, lbl in self.hlines:
            py = self._y_to_px(yv, r)
            if r.top() <= py <= r.bottom():
                pen = QPen(QColor(col), 1.2, Qt.DashLine)
                p.setPen(pen)
                p.drawLine(QPointF(r.left(), py), QPointF(r.right(), py))
                if lbl:
                    p.setPen(QColor(col))
                    ty = (py + 2.0) if (py - r.top() < 16.0) else (py - 16.0)
                    p.drawText(QRectF(r.left() + 4.0, ty, r.width() - 10.0, 15.0),
                               Qt.AlignRight | Qt.AlignVCenter, lbl)

        # 绘制系列
        for s in self.series:
            if not s.xs:
                continue
            w = s.width if s.width is not None else (cfg.stick_width if s.mode == "stick" else cfg.curve_width)
            col = QColor(s.color)
            if s.mode == "stick":
                p.setPen(QPen(col, w))
                y0_px = self._y_to_px(max(self._ymin, min(self._ymax, 0.0)), r)
                for xv, yv in zip(s.xs, s.ys):
                    px, py = self._x_to_px(xv, r), self._y_to_px(yv, r)
                    p.drawLine(QPointF(px, y0_px), QPointF(px, py))
            elif s.mode == "scatter":
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                for xv, yv in zip(s.xs, s.ys):
                    p.drawEllipse(QPointF(self._x_to_px(xv, r), self._y_to_px(yv, r)),
                                  s.marker_radius, s.marker_radius)
            else:
                path = QPainterPath()
                mode = "step" if (s.mode == "step" or cfg.link_type == "step") else "line"
                for k, (xv, yv) in enumerate(zip(s.xs, s.ys)):
                    pt = QPointF(self._x_to_px(xv, r), self._y_to_px(yv, r))
                    if k == 0:
                        path.moveTo(pt)
                    elif mode == "step":
                        prev_y = self._y_to_px(s.ys[k - 1], r)
                        path.lineTo(QPointF(pt.x(), prev_y))
                        path.lineTo(pt)
                    else:
                        path.lineTo(pt)
                p.setPen(QPen(col, w))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
                if s.show_markers:
                    p.setBrush(col)
                    for k, (xv, yv) in enumerate(zip(s.xs, s.ys)):
                        pt = QPointF(self._x_to_px(xv, r), self._y_to_px(yv, r))
                        rad = s.marker_radius + (2.0 if k == self.selected_index else 0.0)
                        p.setBrush(QColor("#DC2626") if k == self.selected_index else col)
                        p.drawEllipse(pt, rad, rad)
        p.restore()

        # 轴标题
        p.setPen(QColor(cfg.text_color))
        if self.xlabel:
            p.drawText(QRectF(r.left(), r.bottom() + 22, r.width(), 18),
                       Qt.AlignCenter, self.xlabel)
        if self.ylabel:
            p.save()
            p.translate(bounds.left() + 14, r.center().y())
            p.rotate(-90)
            p.drawText(QRectF(-r.height() / 2, -10, r.height(), 20),
                       Qt.AlignCenter, self.ylabel)
            p.restore()

        # 框选放大框
        if self._box_rect is not None:
            p.setPen(QPen(QColor("#2563EB"), 1.0, Qt.DashLine))
            p.setBrush(QColor(37, 99, 235, 30))
            p.drawRect(self._box_rect.normalized())

        # 悬停提示
        if self.hover_index is not None and self.series and 0 <= self.hover_index < len(self.series[0].xs):
            s0 = self.series[0]
            xv, yv = s0.xs[self.hover_index], s0.ys[self.hover_index]
            px, py = self._x_to_px(xv, r), self._y_to_px(yv, r)
            txt = f"#{self.hover_index}  ({xv:.4g}, {yv:.5g})"
            fm = QFontMetrics(f)
            tw = fm.horizontalAdvance(txt) + 12
            bx = min(r.right() - tw - 2, max(r.left() + 2, px + 8))
            by = max(r.top() + 2, py - 24)
            p.setPen(QPen(QColor("#CBD5E1"), 1.0))
            p.setBrush(QColor(255, 255, 255, 240))
            p.drawRoundedRect(QRectF(bx, by, tw, 20), 4, 4)
            p.setPen(QColor(cfg.text_color))
            p.drawText(QRectF(bx + 6, by, tw - 12, 20), Qt.AlignVCenter, txt)

        p.restore()

    def paintEvent(self, event):
        p = QPainter(self)
        self.render_to_painter(p, QRectF(self.rect()))
        p.end()

    def _nearest_index(self, pos: QPointF) -> int | None:
        if not self.series or not self.series[0].xs:
            return None
        r = self._plot_rect()
        s0 = self.series[0]
        best, best_d = None, 14.0 ** 2
        for i, (xv, yv) in enumerate(zip(s0.xs, s0.ys)):
            d = (self._x_to_px(xv, r) - pos.x()) ** 2 + (self._y_to_px(yv, r) - pos.y()) ** 2
            if d <= best_d:
                best, best_d = i, d
        return best

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_pos = e.position()
            self._drag_mode = "box"
        elif e.button() == Qt.MiddleButton:
            self._pan_last = e.position()
            self._drag_mode = "pan"
        elif e.button() == Qt.RightButton:
            if self._views:
                self._xmin, self._xmax, self._ymin, self._ymax = self._views.pop()
            else:
                self.reset_view()
            self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._drag_mode == "box" and self._press_pos is not None:
            if (pos - self._press_pos).manhattanLength() > 5:
                self._box_rect = QRectF(self._press_pos, pos)
                self.update()
            return
        if self._drag_mode == "pan" and self._pan_last is not None:
            r = self._plot_rect()
            dx = (pos.x() - self._pan_last.x()) / max(1.0, r.width()) * (self._xmax - self._xmin)
            if self.style_cfg.invert_x:
                dx = -dx
            dy = (pos.y() - self._pan_last.y()) / max(1.0, r.height()) * (self._ymax - self._ymin)
            self._xmin -= dx
            self._xmax -= dx
            self._ymin += dy
            self._ymax += dy
            self._pan_last = pos
            self.update()
            return
        idx = self._nearest_index(pos)
        if idx != self.hover_index:
            self.hover_index = idx
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            if self._box_rect is not None and self._box_rect.normalized().width() > 8:
                r = self._plot_rect()
                br = self._box_rect.normalized()
                self._views.append((self._xmin, self._xmax, self._ymin, self._ymax))
                x0, x1 = sorted((self._px_to_x(br.left(), r), self._px_to_x(br.right(), r)))
                y0, y1 = sorted((self._px_to_y(br.bottom(), r), self._px_to_y(br.top(), r)))
                if x1 > x0 and y1 > y0:
                    self._xmin, self._xmax, self._ymin, self._ymax = x0, x1, y0, y1
            else:
                idx = self._nearest_index(e.position())
                if idx is not None:
                    self.selected_index = idx
                    self.point_clicked.emit(idx)
            self._box_rect = None
            self._drag_mode = None
            self.update()
        elif e.button() == Qt.MiddleButton:
            self._drag_mode = None

    def popout_window(self) -> QMainWindow:
        """将当前图表弹出为独立可缩放交互窗口（与原图表数据及点击联动同步）。"""
        from copy import deepcopy
        win = QMainWindow(self.window())
        win.setWindowTitle(self.title or "2D 科学图表")
        win.resize(860, 540)
        win.setAttribute(Qt.WA_DeleteOnClose, True)
        clone = ScientificPlotWidget(win, style=deepcopy(self.style_cfg), wheel_needs_ctrl=False)
        clone._is_popout = True
        clone.setToolTip(tr("独立放大的数据曲线"))
        clone.set_plot(
            [deepcopy(s) for s in self.series],
            title=self.title,
            xlabel=self.xlabel,
            ylabel=self.ylabel,
            hlines=list(self.hlines),
        )
        clone.selected_index = self.selected_index
        clone.point_clicked.connect(self.point_clicked.emit)
        win.setCentralWidget(clone)
        self._popout_windows.append(win)
        win.destroyed.connect(
            lambda *_: self._popout_windows.remove(win) if win in self._popout_windows else None
        )
        win.show()
        win.raise_()
        return win

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and not getattr(self, "_is_popout", False):
            self.popout_window()
            return
        self._views.clear()
        self.reset_view()
        self.update()

    def wheelEvent(self, e):
        if self._wheel_needs_ctrl and not (e.modifiers() & Qt.ControlModifier):
            e.ignore()
            return
        delta = e.angleDelta().y()
        if delta == 0:
            return
        factor = 0.85 if delta > 0 else 1.18
        r = self._plot_rect()
        cx = self._px_to_x(e.position().x(), r)
        cy = self._px_to_y(e.position().y(), r)
        self._xmin = cx - (cx - self._xmin) * factor
        self._xmax = cx + (self._xmax - cx) * factor
        self._ymin = cy - (cy - self._ymin) * factor
        self._ymax = cy + (self._ymax - cy) * factor
        self.update()
