# -*- coding: utf-8 -*-
"""optviewer.ui —— 精密科研级几何优化与路径收敛仪表盘（与「计算监控」视觉完全统一，纯 Qt 6 绘制）。

视觉与交互对齐「计算监控」几何优化页：
- 顶部状态摘要条：语义状态圆点 + 任务标题 + 收敛状态胶囊 + 锁定步微胶囊（点击或 Esc 解除锁定）；
- 瑞士实验室图表卡（_OptPlotCard）：纯白通透卡片 + 粗体中文指标名 & 物理单位 + 电子能量 [|ΔE| log | Eh] 微切换 /
  收敛项圆点语义胶囊（● YES / ● NO）+ 等宽主数值与副遥测读数 + 1px 发丝隔线；
- 精密出版级绘图腔：四边封闭细框、外伸 3.5px 刻度短线、等宽刻度值、跨 6 图同步虚线悬停准星与柔光晕、
  点击选步黑曜石悬浮标牌（`#step  value`），并与 3D 结构帧双向实时联动。
"""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen,
)
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr

KCAL = 627.509474  # 1 Eh = 627.509474 kcal/mol

# 与 job_runner 严格同源的出版级墨阶与语义色（整数 RGB 构造，零硬编码十六进制串）
_COL_WHITE = QColor(255, 255, 255)
_COL_GRID = QColor(240, 241, 244)
_COL_TICK_MARK = QColor(148, 163, 184)
_COL_TICK_TXT = QColor(100, 116, 139)
_COL_HOVER_DASH = QColor(212, 212, 216)
_COL_SEL_DASH = QColor(161, 161, 170)
_COL_CALLOUT_BG = QColor(24, 24, 27, 232)
_COL_CALLOUT_FG = QColor(250, 250, 250)
_COL_EMERALD = QColor(21, 128, 61)
_COL_ROSE = QColor(197, 48, 48)
_COL_TS = QColor(194, 65, 12)
_COL_ZOOM_BORDER = QColor(37, 99, 235)
_COL_ZOOM_FILL = QColor(37, 99, 235, 26)

_SUP = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")

CRITERION_SPECS: tuple[tuple[str, str], ...] = (
    ("energy_change", "能量变化 |ΔE|"),
    ("rms_gradient", "均方根梯度"),
    ("max_gradient", "最大梯度"),
    ("rms_step", "均方根步长"),
    ("max_step", "最大步长"),
)


def _ui_font(pt: float = 8.2, *, bold: bool = False, mono: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(T.MONO_FAMILIES if mono else T.FONT_FAMILIES)
    f.setPointSizeF(pt)
    if bold:
        f.setBold(True)
    return f


def _rgba(col: QColor | str, alpha: int) -> QColor:
    c = QColor(col)
    c.setAlpha(alpha)
    return c


def _log_label(k: int) -> str:
    return "10" + str(k).translate(_SUP)


def _fmt_num(v: float | None) -> str:
    if v is None:
        return "—"
    if v == 0:
        return "0"
    a = abs(v)
    if a >= 1000 or a < 0.001:
        return f"{v:.2e}"
    if a >= 100:
        return f"{v:.0f}"
    return f"{v:.3g}"


def _int_ticks_range(xmin: float, xmax: float, n_max: int, max_ticks: int = 6) -> list[int]:
    lo = max(1, int(math.ceil(xmin - 1e-9)))
    hi = min(max(1, n_max), int(math.floor(xmax + 1e-9)))
    if hi < lo:
        return []
    count = hi - lo + 1
    if count <= max_ticks:
        return list(range(lo, hi + 1))
    raw = (hi - lo) / max(1, max_ticks - 1)
    mag = 10 ** int(math.floor(math.log10(max(raw, 1.0))))
    step = mag
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            step = int(m * mag)
            break
    step = max(1, int(step))
    first = lo if step == 1 else int(math.ceil(lo / step) * step)
    if first < lo:
        first += step
    ticks = list(range(first, hi + 1, step))
    if not ticks:
        ticks = [lo, hi] if lo != hi else [lo]
    elif ticks[0] > lo and (ticks[0] - lo) >= step * 0.55:
        ticks.insert(0, lo)
    if ticks[-1] != hi:
        if len(ticks) >= 2 and (hi - ticks[-1]) < step * 0.45:
            ticks[-1] = hi
        else:
            ticks.append(hi)
    return ticks


def _nice_step(span: float, target: int = 4) -> float:
    if span <= 0 or not math.isfinite(span):
        return 1.0
    raw = span / max(1, target)
    mag = 10.0 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * mag:
            return m * mag
    return 10.0 * mag


def _make_pill_switcher(
    options: list[tuple[str, str]],
    on_change,
    parent: QWidget | None = None,
) -> tuple[QFrame, dict[str, QPushButton]]:
    """与计算监控一致的微凹槽分段胶囊切换器（如 |ΔE| log / Eh）。"""
    box = QFrame(parent)
    box.setObjectName("optMiniTrack")
    box.setStyleSheet(
        f"QFrame#optMiniTrack {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE}; border-radius: 6px; }}"
    )
    lay = QHBoxLayout(box)
    lay.setContentsMargins(2, 2, 2, 2)
    lay.setSpacing(2)
    grp = QButtonGroup(box)
    grp.setExclusive(True)
    btns: dict[str, QPushButton] = {}
    btn_qss = (
        f"QPushButton {{ background: transparent; color: {T.TEXT_2}; border: none;"
        " border-radius: 4px; padding: 1px 7px; min-height: 16px; }"
        f"QPushButton:hover {{ color: {T.TEXT}; }}"
        f"QPushButton:checked {{ background: {T.SURFACE}; color: {T.TEXT}; font-weight: 700; }}"
    )
    for idx, (key, label) in enumerate(options):
        b = QPushButton(label, box)
        b.setCheckable(True)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFont(_ui_font(7.6, bold=True, mono=True))
        b.setStyleSheet(btn_qss)
        if idx == 0:
            b.setChecked(True)
        b.clicked.connect(lambda _c=False, k=key: on_change(k))
        grp.addButton(b)
        lay.addWidget(b)
        btns[key] = b
    return box, btns


class _OptPlotCard(QFrame):
    """与计算监控 `_PlotCard` 同款瑞士出版纸感科研图表卡（自适应窄侧边栏零裁剪）。"""

    def minimumSizeHint(self) -> QSize:
        return QSize(140, super().minimumSizeHint().height())

    def __init__(
        self,
        raw_title: str,
        chart: QWidget,
        *,
        unit: str = "",
        right_widget: QWidget | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.raw_title = raw_title
        self.chart = chart
        self._full_unit = unit
        self._has_right_widget = right_widget is not None
        self.setMinimumWidth(0)
        self.setObjectName("optJmCard")
        self.setStyleSheet(
            f"QFrame#optJmCard {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 10px; }}"
        )

        v = QVBoxLayout(self)
        v.setContentsMargins(9, 8, 9, 6)
        v.setSpacing(0)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 2)
        row1.setSpacing(5)

        self.lbl_title = QLabel(tr(raw_title), self)
        self.lbl_title.setFont(_ui_font(T.FONT_CAPTION, bold=True))
        self.lbl_title.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        row1.addWidget(self.lbl_title)

        self.lbl_unit = QLabel(unit, self)
        self.lbl_unit.setFont(_ui_font(7.6, mono=True))
        self.lbl_unit.setStyleSheet(f"color: {T.TEXT_MUTED}; background: transparent; border: none;")
        self.lbl_unit.setVisible(bool(unit))
        row1.addWidget(self.lbl_unit)

        row1.addStretch(1)

        self._badge_wrap = QFrame(self)
        bl = QHBoxLayout(self._badge_wrap)
        bl.setContentsMargins(5, 1, 6, 1)
        bl.setSpacing(4)
        self._badge_dot = QLabel("", self._badge_wrap)
        self._badge_dot.setFixedSize(5, 5)
        self.lbl_badge = QLabel("", self._badge_wrap)
        self.lbl_badge.setFont(_ui_font(7.6, bold=True, mono=True))
        self.lbl_badge.setStyleSheet("background: transparent; border: none;")
        bl.addWidget(self._badge_dot)
        bl.addWidget(self.lbl_badge)
        self._badge_wrap.hide()
        row1.addWidget(self._badge_wrap)

        if right_widget is not None:
            row1.addWidget(right_widget)

        v.addLayout(row1)

        self._row2 = QHBoxLayout()
        self._row2.setContentsMargins(0, 0, 0, 5)
        self._row2.setSpacing(6)

        self.lbl_val = QLabel("—", self)
        self.lbl_val.setMinimumWidth(0)
        self.lbl_val.setFont(_ui_font(9.5, bold=True, mono=True))
        self.lbl_val.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        self._row2.addWidget(self.lbl_val)

        self._row2_stretch_added = True
        self._row2.addStretch(1)

        self.lbl_sub = QLabel("", self)
        self.lbl_sub.setMinimumWidth(0)
        self.lbl_sub.setFont(_ui_font(7.6, mono=True))
        self.lbl_sub.setStyleSheet(f"color: {T.TEXT_MUTED}; background: transparent; border: none;")
        self.lbl_sub.hide()
        self._row2.addWidget(self.lbl_sub)

        v.addLayout(self._row2)

        line = QFrame(self)
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {T.LINE}; border: none;")
        v.addWidget(line)

        chart_wrap = QWidget(self)
        chart_wrap.setObjectName("ovChartWrap")
        chart_wrap.setStyleSheet("QWidget#ovChartWrap { background: transparent; border: none; }")
        cv = QVBoxLayout(chart_wrap)
        cv.setContentsMargins(0, 5, 0, 0)
        cv.setSpacing(0)
        cv.addWidget(chart, 1)
        v.addWidget(chart_wrap, 1)

    def set_raw_title(self, raw_title: str) -> None:
        self.raw_title = raw_title
        self.lbl_title.setText(tr(raw_title))
        self._sync_compact_layout()

    def set_unit(self, unit: str) -> None:
        self._full_unit = unit
        self._sync_compact_layout()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_compact_layout()

    def _sync_compact_layout(self) -> None:
        w = self.width() if self.width() > 40 else 280
        avail = max(120, w - 18)

        # 1) 标题行自适应：右侧已有 |ΔE| log / Eh 胶囊且宽度偏窄时隐藏重复单位文案，避免按钮被挤出右缘
        u = self._full_unit
        if not u:
            self.lbl_unit.hide()
        elif self._has_right_widget and w < 325:
            self.lbl_unit.hide()
        else:
            disp_u = "val/tol" if (u == "value/tol (log)" and w < 265) else u
            self.lbl_unit.setText(disp_u)
            self.lbl_unit.show()

        # 2) 数值读数行自适应：单行放不下主值 + 副读数时自动切换为紧凑上下双行，确保零字符裁切
        sub_txt = self.lbl_sub.text()
        if sub_txt and self.lbl_sub.isVisible():
            val_w = self.lbl_val.fontMetrics().horizontalAdvance(self.lbl_val.text())
            sub_w = self.lbl_sub.fontMetrics().horizontalAdvance(sub_txt)
            need_stack = (val_w + sub_w + 28) > avail
        else:
            need_stack = False
        target_dir = (
            QHBoxLayout.Direction.TopToBottom
            if need_stack
            else QHBoxLayout.Direction.LeftToRight
        )
        if self._row2.direction() != target_dir:
            self._row2.setDirection(target_dir)
            self._row2.setSpacing(2 if need_stack else 6)

    def set_readout(
        self,
        text: str,
        *,
        tone: str = "neutral",
        badge: str = "",
        sub: str = "",
    ) -> None:
        self.lbl_val.setText(text)
        tone_col = {
            "ok": T.SUCCESS_HOVER,
            "warn": T.DANGER,
            "err": T.DANGER,
            "neutral": T.TEXT,
        }.get(tone, T.TEXT)
        self.lbl_val.setStyleSheet(f"color: {tone_col}; background: transparent; border: none;")

        if sub:
            self.lbl_sub.setText(sub)
            self.lbl_sub.show()
        else:
            self.lbl_sub.hide()

        if badge:
            if tone == "ok":
                dot_c, fg, bg, bd = T.SUCCESS, T.SUCCESS_HOVER, T.SUCCESS_SOFT, T.SUCCESS_BORDER
            elif tone in ("warn", "err"):
                dot_c, fg, bg, bd = T.DANGER, T.DANGER, T.DANGER_SOFT, T.DANGER_BORDER
            else:
                dot_c, fg, bg, bd = T.TEXT_3, T.TEXT_2, T.SURFACE_SUNKEN, T.LINE
            self._badge_dot.setStyleSheet(f"background: {dot_c}; border: none; border-radius: 2px;")
            self.lbl_badge.setText(badge)
            self.lbl_badge.setStyleSheet(f"color: {fg}; background: transparent; border: none;")
            self._badge_wrap.setStyleSheet(
                f"QFrame {{ background: {bg}; border: 1px solid {bd}; border-radius: 4px; }}"
            )
            self._badge_wrap.show()
        else:
            self._badge_wrap.hide()
        self._sync_compact_layout()


class _ZoomablePlot(QWidget):
    """精密科研绘图腔基类（支持框选局部放大、右键退回、中键平移、Ctrl+滚轮缩放、双击独立放大及跨图悬停同步）。"""

    hoverStepChanged = Signal(object)

    def __init__(self, parent=None, *, wheel_needs_ctrl: bool = True):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._wheel_needs_ctrl = wheel_needs_ctrl
        self._xmin, self._xmax = 0.5, 1.5
        self._ymin, self._ymax = 0.0, 1.0
        self._default_view: tuple[float, float, float, float] = (0.5, 1.5, 0.0, 1.0)
        self._views: list[tuple[float, float, float, float]] = []
        self._drag_mode: str | None = None
        self._press_pos: QPointF | None = None
        self._pan_last: QPointF | None = None
        self._box_rect: QRectF | None = None
        self._reset_chip_rect: QRectF | None = None
        self.hover: int | None = None
        self._sync_hover_idx: int | None = None
        self._is_popout: bool = False
        self._popout_windows: list[QMainWindow] = []

    def set_sync_hover(self, idx: int | None) -> None:
        if self._sync_hover_idx != idx:
            self._sync_hover_idx = idx
            self.update()

    def _active_hover_idx(self) -> int | None:
        return self.hover if self.hover is not None else self._sync_hover_idx

    def minimumSizeHint(self) -> QSize:
        return QSize(120, max(136, super().minimumSizeHint().height()))

    def _y_label_margin(self) -> float:
        return 38.0 if self.width() < 280 else 44.0

    def _plot_rect(self) -> QRectF:
        left = self._y_label_margin()
        right = 7.0 if self.width() < 280 else 10.0
        top = 24.0 if self._is_popout else 6.0
        bottom = 20.0
        return QRectF(
            left, top,
            max(40.0, self.width() - left - right),
            max(36.0, self.height() - top - bottom),
        )

    def _compute_default_view(self) -> tuple[float, float, float, float]:
        return 0.5, 1.5, 0.0, 1.0

    def _has_data(self) -> bool:
        return False

    def _nearest(self, pos: QPointF) -> int | None:
        return None

    def _on_point_click(self, pos: QPointF) -> None:
        pass

    def reset_view(self) -> None:
        self._views.clear()
        self._default_view = self._compute_default_view()
        self._xmin, self._xmax, self._ymin, self._ymax = self._default_view
        self._box_rect = None
        self.update()

    @property
    def is_zoomed(self) -> bool:
        if self._views:
            return True
        dx0, dx1, dy0, dy1 = self._default_view
        return (
            abs(self._xmin - dx0) > 1e-6
            or abs(self._xmax - dx1) > 1e-6
            or abs(self._ymin - dy0) > 1e-6
            or abs(self._ymax - dy1) > 1e-6
        )

    def _push_view(self) -> None:
        self._views.append((self._xmin, self._xmax, self._ymin, self._ymax))

    def zoom_out(self) -> None:
        if self._views:
            self._xmin, self._xmax, self._ymin, self._ymax = self._views.pop()
            self.update()
        elif self.is_zoomed:
            self.reset_view()

    def zoom_box(self, rect: QRectF) -> None:
        r = self._plot_rect()
        clipped = rect.intersected(r)
        if clipped.width() < 5 or clipped.height() < 5:
            return
        self._push_view()
        x0, x1 = sorted((self._px_to_x(clipped.left()), self._px_to_x(clipped.right())))
        y0, y1 = sorted((self._px_to_y(clipped.bottom()), self._px_to_y(clipped.top())))
        if x1 - x0 < 1e-6:
            x1 = x0 + 0.5
        if y1 - y0 < 1e-6:
            y1 = y0 + 0.2
        self._xmin, self._xmax, self._ymin, self._ymax = x0, x1, y0, y1
        self._box_rect = None
        self.update()

    def _x_to_px(self, x: float) -> float:
        r = self._plot_rect()
        span = max(1e-9, self._xmax - self._xmin)
        return r.left() + (x - self._xmin) / span * r.width()

    def _y_to_px(self, y: float) -> float:
        r = self._plot_rect()
        span = max(1e-9, self._ymax - self._ymin)
        return r.bottom() - (y - self._ymin) / span * r.height()

    def _px_to_x(self, px: float) -> float:
        r = self._plot_rect()
        return self._xmin + (px - r.left()) / max(1.0, r.width()) * (self._xmax - self._xmin)

    def _px_to_y(self, py: float) -> float:
        r = self._plot_rect()
        return self._ymax - (py - r.top()) / max(1.0, r.height()) * (self._ymax - self._ymin)

    def _prepare_canvas(self, p: QPainter, popout_title: str = "") -> None:
        p.fillRect(self.rect(), _COL_WHITE)
        self._reset_chip_rect = None
        if self._is_popout and popout_title:
            p.setFont(_ui_font(9.2, bold=True))
            p.setPen(QColor(T.TEXT))
            p.drawText(
                QRectF(12, 3, self.width() - 72, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                popout_title,
            )

    def _draw_reset_chip_if_zoomed(self, p: QPainter, r: QRectF) -> None:
        if not self.is_zoomed:
            self._reset_chip_rect = None
            return
        txt = tr("重置")
        p.setFont(_ui_font(7.2, bold=True))
        fm = QFontMetricsF(p.font())
        cw = max(36.0, fm.horizontalAdvance(txt) + 12.0)
        chip = QRectF(r.right() - cw - 5.0, r.top() + 4.0, cw, 16.0)
        self._reset_chip_rect = chip
        p.setPen(QPen(QColor(T.ACCENT_RING), 0.9))
        p.setBrush(QColor(T.ACCENT_SOFT))
        p.drawRoundedRect(chip, 4.0, 4.0)
        p.setPen(QColor(T.ACCENT_HOVER))
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, txt)

    def _draw_empty_box(self, p: QPainter, r: QRectF, msg: str) -> None:
        p.setPen(QPen(QColor(T.LINE), 1.0))
        p.setBrush(QColor(T.SURFACE_SUNKEN))
        p.drawRoundedRect(r, 5.0, 5.0)
        p.setPen(QColor(T.TEXT_3))
        p.setFont(_ui_font(8.0))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, msg)

    def _draw_log_y_axes(self, p: QPainter, r: QRectF) -> None:
        span = max(0.2, self._ymax - self._ymin)
        k_lo = int(math.floor(self._ymin))
        k_hi = int(math.ceil(self._ymax))
        stride = 1 if (k_hi - k_lo) <= 5 else max(2, int(math.ceil(span / 4.5)))

        if span <= 4.5:
            p.setPen(QPen(QColor(T.SURFACE_SUNKEN), 1.0))
            for k in range(k_lo, k_hi + 1):
                for sub in (2, 3, 5, 7):
                    yv = k + math.log10(sub)
                    if self._ymin <= yv <= self._ymax:
                        sy = self._y_to_px(yv)
                        if r.top() <= sy <= r.bottom():
                            p.drawLine(QPointF(r.left(), sy), QPointF(r.right(), sy))

        p.setFont(_ui_font(7.2, mono=True))
        drawn_ys: list[float] = []
        for k in range(k_lo, k_hi + 1):
            if (k % stride != 0 and k != 0) or not (self._ymin - 0.02 <= k <= self._ymax + 0.02):
                continue
            sy = self._y_to_px(float(k))
            if not (r.top() - 1 <= sy <= r.bottom() + 1):
                continue
            p.setPen(QPen(_COL_GRID, 1.0))
            p.drawLine(QPointF(r.left(), sy), QPointF(r.right(), sy))
            if all(abs(sy - y0) >= 13.0 for y0 in drawn_ys):
                p.setPen(QPen(_COL_TICK_MARK, 1.0))
                p.drawLine(QPointF(r.left() - 3.5, sy), QPointF(r.left(), sy))
                p.setPen(_COL_TICK_TXT)
                p.drawText(
                    QRectF(2.0, sy - 7.0, r.left() - 7.0, 14.0),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    _log_label(k),
                )
                drawn_ys.append(sy)

        if len(drawn_ys) < 2:
            step = _nice_step(span, 3)
            y = math.ceil(self._ymin / step) * step
            while y <= self._ymax + 1e-9:
                sy = self._y_to_px(y)
                if r.top() <= sy <= r.bottom() and all(abs(sy - y0) >= 13.0 for y0 in drawn_ys):
                    p.setPen(QPen(_COL_GRID, 1.0))
                    p.drawLine(QPointF(r.left(), sy), QPointF(r.right(), sy))
                    p.setPen(QPen(_COL_TICK_MARK, 1.0))
                    p.drawLine(QPointF(r.left() - 3.5, sy), QPointF(r.left(), sy))
                    p.setPen(_COL_TICK_TXT)
                    p.drawText(
                        QRectF(2.0, sy - 7.0, r.left() - 7.0, 14.0),
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                        _fmt_num(10.0 ** y),
                    )
                    drawn_ys.append(sy)
                y += step

    def _draw_linear_y_axes(self, p: QPainter, r: QRectF, *, fmt_int: bool = False, fmt_eh: bool = False) -> None:
        p.setFont(_ui_font(7.2, mono=True))
        ystep = _nice_step(self._ymax - self._ymin, 4)
        y = math.ceil(self._ymin / ystep - 1e-9) * ystep
        drawn_ys: list[float] = []
        while y <= self._ymax + ystep * 1e-6:
            sy = self._y_to_px(y)
            if r.top() - 1 <= sy <= r.bottom() + 1:
                p.setPen(QPen(_COL_GRID, 1.0))
                p.drawLine(QPointF(r.left(), sy), QPointF(r.right(), sy))
                if all(abs(sy - y0) >= 13.0 for y0 in drawn_ys):
                    p.setPen(QPen(_COL_TICK_MARK, 1.0))
                    p.drawLine(QPointF(r.left() - 3.5, sy), QPointF(r.left(), sy))
                    if fmt_int:
                        lbl = f"{y:.0f}"
                    elif fmt_eh:
                        lbl = f"{y:.4f}" if ystep < 0.01 else f"{y:.2f}"
                    else:
                        lbl = _fmt_num(0.0 if abs(y) < 1e-12 else y)
                    p.setPen(_COL_TICK_TXT)
                    p.drawText(
                        QRectF(2.0, sy - 7.0, r.left() - 7.0, 14.0),
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                        lbl,
                    )
                    drawn_ys.append(sy)
            y += ystep

    def _draw_int_x_axes(self, p: QPainter, r: QRectF, n_total: int) -> None:
        p.setFont(_ui_font(7.2, mono=True))
        for step_num in _int_ticks_range(self._xmin, self._xmax, n_total, max_ticks=6):
            sx = self._x_to_px(float(step_num))
            if r.left() - 1 <= sx <= r.right() + 1:
                p.setPen(QPen(_COL_GRID, 1.0))
                p.drawLine(QPointF(sx, r.top()), QPointF(sx, r.bottom()))
                p.setPen(QPen(_COL_TICK_MARK, 1.0))
                p.drawLine(QPointF(sx, r.bottom()), QPointF(sx, r.bottom() + 3.5))
                p.setPen(_COL_TICK_TXT)
                p.drawText(
                    QRectF(sx - 24.0, r.bottom() + 4.0, 48.0, 14.0),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    str(step_num),
                )

    def _draw_obsidian_callout(
        self,
        p: QPainter,
        r: QRectF,
        pt: QPointF,
        text: str,
        dot_col: QColor,
    ) -> None:
        """与计算监控一致的黑曜石选步悬浮标牌（`#step  value`）。"""
        if not (r.left() - 6.0 <= pt.x() <= r.right() + 6.0):
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_rgba(dot_col, 38))
        p.drawEllipse(pt, 7.2, 7.2)
        p.setPen(QPen(_COL_WHITE, 1.6))
        p.setBrush(dot_col)
        p.drawEllipse(pt, 3.8, 3.8)

        p.setFont(_ui_font(7.1, bold=True, mono=True))
        fm = QFontMetricsF(p.font())
        tw = fm.horizontalAdvance(text) + 18.0
        th = fm.height() + 4.8
        bx = pt.x() + 9.0
        if bx + tw > r.right() - 4.0:
            bx = pt.x() - tw - 9.0
        bx = max(r.left() + 4.0, min(bx, r.right() - tw - 4.0))
        by = pt.y() - th - 6.0
        if by < r.top() + 4.0:
            by = pt.y() + 8.0
        by = max(r.top() + 4.0, min(by, r.bottom() - th - 4.0))
        br = QRectF(bx, by, tw, th)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_COL_CALLOUT_BG)
        p.drawRoundedRect(br, 4.5, 4.5)
        p.setBrush(dot_col)
        p.drawEllipse(QPointF(br.left() + 7.5, br.center().y()), 2.4, 2.4)
        p.setPen(_COL_CALLOUT_FG)
        p.drawText(
            QRectF(br.left() + 12.5, br.top(), br.width() - 15.0, br.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )

    def _draw_zoom_box(self, p: QPainter) -> None:
        if self._box_rect is not None and (self._box_rect.width() > 3 or self._box_rect.height() > 3):
            p.setPen(QPen(_COL_ZOOM_BORDER, 1.1, Qt.PenStyle.DashLine))
            p.setBrush(_COL_ZOOM_FILL)
            p.drawRect(self._box_rect)

    def mousePressEvent(self, e):
        if not self._has_data():
            return
        pos = e.position()
        if e.button() == Qt.MouseButton.LeftButton:
            if self._reset_chip_rect is not None and self._reset_chip_rect.contains(pos):
                self.reset_view()
                return
            self._drag_mode = "box"
            self._press_pos = pos
            self._box_rect = QRectF(pos, pos)
        elif e.button() == Qt.MouseButton.MiddleButton:
            self._drag_mode = "pan"
            self._pan_last = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif e.button() == Qt.MouseButton.RightButton:
            self.zoom_out()

    def mouseMoveEvent(self, e):
        if not self._has_data():
            return
        pos = e.position()
        if self._drag_mode == "box" and self._press_pos is not None:
            self._box_rect = QRectF(self._press_pos, pos).normalized()
            self.update()
            return
        if self._drag_mode == "pan" and self._pan_last is not None:
            r = self._plot_rect()
            dx = pos.x() - self._pan_last.x()
            dy = pos.y() - self._pan_last.y()
            self._pan_last = pos
            xspan = self._xmax - self._xmin
            yspan = self._ymax - self._ymin
            self._xmin -= dx / max(1.0, r.width()) * xspan
            self._xmax -= dx / max(1.0, r.width()) * xspan
            self._ymin += dy / max(1.0, r.height()) * yspan
            self._ymax += dy / max(1.0, r.height()) * yspan
            self.update()
            return
        if self._reset_chip_rect is not None and self._reset_chip_rect.contains(pos):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            return
        hit = self._nearest(pos)
        if hit != self.hover:
            self.hover = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit is not None else Qt.CursorShape.ArrowCursor)
            self.hoverStepChanged.emit(hit)
            self.update()

    def mouseReleaseEvent(self, e):
        if self._drag_mode == "box":
            rect = self._box_rect
            press = self._press_pos
            self._drag_mode = None
            self._press_pos = None
            self._box_rect = None
            if rect is not None and rect.width() > 6 and rect.height() > 6:
                self.zoom_box(rect)
            else:
                if press is not None:
                    self._on_point_click(e.position())
                self.update()
        elif self._drag_mode == "pan":
            self._drag_mode = None
            self._pan_last = None
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def clone_for_popout(self) -> tuple[str, "_ZoomablePlot"] | None:
        return None

    def popout_window(self) -> QMainWindow | None:
        built = self.clone_for_popout()
        if built is None:
            return None
        title, clone = built
        clone._is_popout = True
        clone._wheel_needs_ctrl = False
        clone.setMinimumHeight(240)
        clone.setMaximumHeight(16777215)
        win = QMainWindow(self.window())
        win.setWindowTitle(title)
        win.resize(880, 520)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        win.setCentralWidget(clone)
        self._popout_windows.append(win)
        win.destroyed.connect(
            lambda *_: self._popout_windows.remove(win) if win in self._popout_windows else None
        )
        win.show()
        win.raise_()
        return win

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._has_data():
            if not self._is_popout and self.popout_window() is not None:
                return
            self.reset_view()

    def leaveEvent(self, e):
        if self.hover is not None:
            self.hover = None
            self.hoverStepChanged.emit(None)
            self.update()
        super().leaveEvent(e)

    def wheelEvent(self, e):
        if not self._has_data():
            e.ignore()
            return
        if self._wheel_needs_ctrl and not (e.modifiers() & Qt.KeyboardModifier.ControlModifier):
            e.ignore()
            return
        dy = e.angleDelta().y()
        if dy == 0:
            e.ignore()
            return
        factor = 0.82 if dy > 0 else 1.0 / 0.82
        cx = self._px_to_x(e.position().x())
        cy = self._px_to_y(e.position().y())
        new_xspan = max(0.25, (self._xmax - self._xmin) * factor)
        new_yspan = max(1e-5, (self._ymax - self._ymin) * factor)
        self._xmin = cx - (cx - self._xmin) * factor
        self._xmax = self._xmin + new_xspan
        self._ymin = cy - (cy - self._ymin) * factor
        self._ymax = self._ymin + new_yspan
        e.accept()
        self.update()


class EnergyPlot(_ZoomablePlot):
    """电子能量演化图：支持 |E - E(last)| (kcal/mol, log) 与总能量 Eh 切换，以及 IRC/Scan/NEB 路径曲线。"""

    stepClicked = Signal(int)

    def __init__(self, parent=None, *, wheel_needs_ctrl: bool = True):
        super().__init__(parent, wheel_needs_ctrl=wheel_needs_ctrl)
        self.setFixedHeight(148)
        self.x: list[float] = []
        self.rel: list[float] = []
        self.energies: list[float | None] = []
        self.kind = "opt"
        self.coordinate_label: str | None = None
        self.ts_index: int | None = None
        self.e_ref: float | None = None
        self.log = False
        self._unit = "kcal"  # "kcal" (|ΔE| log / ΔE) | "eh" (total Eh)
        self.log_floor = 1e-6
        self.converged = False
        self.selected: int | None = None

    def _y_label_margin(self) -> float:
        if self._unit == "eh" and self.energies:
            vals = [e for e in self.energies if e is not None and math.isfinite(e)]
            if vals:
                fm = QFontMetricsF(_ui_font(7.2, mono=True))
                sample = f"{min(vals):.4f}"
                return max(46.0, min(88.0, fm.horizontalAdvance(sample) + 14.0))
        return 44.0

    def set_unit(self, unit: str) -> None:
        if unit in ("kcal", "eh") and unit != self._unit:
            self._unit = unit
            self.reset_view()

    def set_data(
        self,
        x,
        rel,
        energies,
        kind: str = "opt",
        ts_index=None,
        e_ref=None,
        log: bool = False,
        converged: bool = False,
        coordinate_label=None,
    ) -> None:
        self.x = list(x)
        self.rel = list(rel)
        self.energies = list(energies)
        self.kind = kind
        self.coordinate_label = coordinate_label
        self.ts_index = ts_index
        self.e_ref = e_ref
        self.log = bool(log)
        self.converged = bool(converged)
        pos = [abs(v) for v in self.rel if v is not None and abs(v) > 0]
        self.log_floor = (min(pos) / 4.0) if pos else 1e-6
        self.hover = None
        self._sync_hover_idx = None
        self.selected = None
        self.reset_view()

    def highlight(self, idx: int) -> None:
        self.selected = idx if 0 <= idx < len(self.x) else None
        self.update()

    def clone_for_popout(self):
        c = EnergyPlot(wheel_needs_ctrl=False)
        c._unit = self._unit
        c.set_data(
            self.x, self.rel, self.energies, kind=self.kind,
            ts_index=self.ts_index, e_ref=self.e_ref,
            log=self.log, converged=self.converged,
            coordinate_label=self.coordinate_label,
        )
        c.selected = self.selected
        c.stepClicked.connect(self.stepClicked.emit)
        title = {
            "irc": tr("IRC 路径"),
            "scan": tr("扫描曲线"),
            "neb": tr("NEB 路径"),
        }.get(self.kind, tr("电子能量"))
        return title, c

    def _has_data(self) -> bool:
        return bool(self.x)

    def _use_log(self) -> bool:
        return bool(self.log and self._unit == "kcal")

    def _y_at(self, i: int) -> float:
        if self._unit == "eh":
            ev = self.energies[i] if i < len(self.energies) else None
            if ev is not None and math.isfinite(ev):
                return float(ev)
            return float(self.e_ref or 0.0)
        v = self.rel[i]
        if not self._use_log():
            return float(v or 0.0)
        a = abs(v) if v is not None else 0.0
        return math.log10(a if a > 0 else self.log_floor)

    def _compute_default_view(self):
        if not self.x:
            return 0.5, 1.5, 0.0, 1.0
        xmin, xmax = float(min(self.x)), float(max(self.x))
        pad_x = (xmax - xmin) * 0.06 or 0.5
        xmin, xmax = xmin - pad_x, xmax + pad_x
        ys = [self._y_at(i) for i in range(len(self.x))]
        ymin, ymax = min(ys), max(ys)
        if self._use_log():
            ymin -= 0.35
            ymax += 0.35
            if ymax - ymin < 0.8:
                ymin, ymax = ymin - 0.5, ymax + 0.5
        else:
            span = ymax - ymin
            if span < 1e-9:
                d = max(1e-4, abs(ymin) * 0.02) if ymin != 0 else 0.5
                ymin, ymax = ymin - d, ymax + d
            else:
                pad_lo = span * 0.14
                pad_hi = span * (0.24 if self.kind == "irc" else 0.18)
                ymin, ymax = ymin - pad_lo, ymax + pad_hi
        return xmin, xmax, ymin, ymax

    def _pt(self, i: int) -> QPointF:
        return QPointF(self._x_to_px(float(self.x[i])), self._y_to_px(self._y_at(i)))

    def _nearest(self, pos: QPointF) -> int | None:
        r = self._plot_rect()
        if not r.adjusted(-6, -6, 6, 6).contains(pos) or not self.x:
            return None
        best, best_dx = None, 26.0
        for i in range(len(self.x)):
            pt = self._pt(i)
            dx = abs(pt.x() - pos.x())
            if dx <= best_dx:
                best, best_dx = i, dx
        return best

    def _on_point_click(self, pos: QPointF) -> None:
        hit = self._nearest(pos)
        if hit is None:
            return
        self.selected = hit
        self.update()
        self.stepClicked.emit(hit + 1)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        title = {
            "irc": tr("IRC 路径"),
            "scan": tr("扫描曲线"),
            "neb": tr("NEB 路径"),
        }.get(self.kind, tr("电子能量"))
        self._prepare_canvas(p, title)
        r = self._plot_rect()

        if not self.x:
            self._draw_empty_box(p, r, tr("等待能量数据…"))
            p.end()
            return

        n = len(self.x)
        if self._use_log():
            self._draw_log_y_axes(p, r)
        else:
            self._draw_linear_y_axes(p, r, fmt_eh=(self._unit == "eh"))

        if self.kind in ("opt", "ts"):
            self._draw_int_x_axes(p, r, int(max(1.0, max(self.x))))
        else:
            p.setFont(_ui_font(7.2, mono=True))
            step = _nice_step(self._xmax - self._xmin, 5)
            if self.kind == "irc":
                step = max(1.0, float(math.ceil(step)))
            xv = math.ceil(self._xmin / step - 1e-9) * step
            while xv <= self._xmax + step * 1e-6:
                sx = self._x_to_px(xv)
                if r.left() - 1 <= sx <= r.right() + 1:
                    p.setPen(QPen(_COL_GRID, 1.0))
                    p.drawLine(QPointF(sx, r.top()), QPointF(sx, r.bottom()))
                    p.setPen(QPen(_COL_TICK_MARK, 1.0))
                    p.drawLine(QPointF(sx, r.bottom()), QPointF(sx, r.bottom() + 3.5))
                    p.setPen(_COL_TICK_TXT)
                    p.drawText(
                        QRectF(sx - 24.0, r.bottom() + 4.0, 48.0, 14.0),
                        Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                        f"{0.0 if abs(xv) < 1e-12 else xv:g}",
                    )
                xv += step

        p.save()
        p.setClipRect(r)

        if not self._use_log() and self._unit == "kcal" and self._ymin <= 0.0 <= self._ymax:
            py0 = self._y_to_px(0.0)
            p.setPen(QPen(QColor(T.LINE_STRONG), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(r.left(), py0), QPointF(r.right(), py0))

        pts = [self._pt(i) for i in range(n)]

        if self.selected is not None and 0 <= self.selected < n:
            sx_sel = pts[self.selected].x()
            if r.left() <= sx_sel <= r.right():
                p.setPen(QPen(_COL_SEL_DASH, 1.05, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(sx_sel, r.top()), QPointF(sx_sel, r.bottom()))

        accent_col = QColor(T.ACCENT)
        path = QPainterPath(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        p.setPen(QPen(accent_col, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        if self.kind in ("irc", "neb") and isinstance(self.ts_index, int) and 0 <= self.ts_index < n:
            tp = pts[self.ts_index]
            p.setPen(QPen(_COL_TS, 1.15, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(tp.x(), r.top()), QPointF(tp.x(), r.bottom()))
            p.setFont(_ui_font(7.2, bold=True, mono=True))
            p.setPen(_COL_TS)
            p.drawText(
                QRectF(tp.x() - 18.0, r.top() + 2.0, 36.0, 13.0),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                "TS" if self.kind == "irc" else "CI",
            )

        if n <= 80:
            rad = 2.7 if n <= 28 else 2.0
            for pt in pts:
                if r.left() - 6 <= pt.x() <= r.right() + 6 and r.top() - 6 <= pt.y() <= r.bottom() + 6:
                    p.setPen(QPen(_COL_WHITE, 1.15))
                    p.setBrush(accent_col)
                    p.drawEllipse(pt, rad, rad)

        if self._use_log() and n >= 1 and abs(self.rel[-1] or 0.0) == 0.0:
            zpt = pts[-1]
            if r.left() <= zpt.x() <= r.right() and r.top() <= zpt.y() <= r.bottom():
                p.setFont(_ui_font(7.5))
                p.setPen(QColor(T.TEXT))
                p.drawText(
                    QRectF(zpt.x() - 11.0, min(r.bottom() - 15.0, zpt.y() - 8.0), 22.0, 14.0),
                    Qt.AlignmentFlag.AlignCenter,
                    "0",
                )

        h_idx = self._active_hover_idx()
        if h_idx is not None and 0 <= h_idx < n and h_idx != self.selected:
            hp = pts[h_idx]
            if r.left() <= hp.x() <= r.right():
                p.setPen(QPen(_COL_HOVER_DASH, 1.0, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(hp.x(), r.top()), QPointF(hp.x(), r.bottom()))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_rgba(accent_col, 36))
                p.drawEllipse(hp, 5.4, 5.4)

        callout_idx = self.selected if (self.selected is not None and 0 <= self.selected < n) else (
            self.hover if (self.hover is not None and 0 <= self.hover < n) else None
        )
        if callout_idx is not None:
            step_lbl = f"{self.x[callout_idx]:g}"
            if self._unit == "eh":
                ev = self.energies[callout_idx]
                val_txt = f"{ev:.6f} Eh" if (ev is not None and math.isfinite(ev)) else "—"
            else:
                rv = self.rel[callout_idx] or 0.0
                val_txt = f"{abs(rv):.2g} kcal/mol" if self._use_log() else f"{rv:+.2f} kcal/mol"
            self._draw_obsidian_callout(p, r, pts[callout_idx], f"#{step_lbl}  {val_txt}", accent_col)

        p.restore()

        p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r)
        self._draw_reset_chip_if_zoomed(p, r)
        self._draw_zoom_box(p)
        p.end()


class CriterionPlot(_ZoomablePlot):
    """收敛指标对数曲线：|value| / threshold (log) + 10⁰ 琥珀阈值虚线 + 翠绿/正红达标点 + 左下角比值微标。"""

    stepClicked = Signal(int)

    def __init__(self, title: str, parent=None, *, wheel_needs_ctrl: bool = True):
        super().__init__(parent, wheel_needs_ctrl=wheel_needs_ctrl)
        self.title = title
        self.setFixedHeight(142)
        self.x: list[int] = []
        self.values: list[float | None] = []
        self.targets: list[float | None] = []
        self.conv_flags: list[bool | None] = []
        self.ratios: list[float | None] = []
        self.log_floor = 1e-4
        self.converged = False
        self.selected: int | None = None

    def set_data(self, x, values, targets, conv_flags, converged: bool = False) -> None:
        self.x = list(x)
        self.values = list(values)
        self.targets = list(targets)
        self.conv_flags = list(conv_flags)
        self.converged = bool(converged)
        self.ratios = []
        fallback_tol = next((t for t in reversed(self.targets) if t is not None and t > 0), None)
        for v, t in zip(self.values, self.targets):
            tol = t if (t is not None and t > 0) else fallback_tol
            if v is not None and tol is not None and tol > 0:
                self.ratios.append(abs(v) / tol)
            else:
                self.ratios.append(None)
        pos = [rv for rv in self.ratios if rv is not None and rv > 0]
        self.log_floor = max(1e-6, (min(pos) / 4.0) if pos else 1e-3)
        self.hover = None
        self._sync_hover_idx = None
        self.selected = None
        self.reset_view()

    def highlight(self, idx: int) -> None:
        self.selected = idx if 0 <= idx < len(self.x) else None
        self.update()

    def _has_data(self) -> bool:
        return any(rv is not None for rv in self.ratios)

    def _y_val(self, ratio: float) -> float:
        return math.log10(ratio if ratio > 0 else self.log_floor)

    def _compute_default_view(self):
        valid_ys = [self._y_val(rv) for rv in self.ratios if rv is not None]
        if not valid_ys or not self.x:
            return 0.5, 1.5, -1.0, 1.0
        lo, hi = float(min(self.x)), float(max(self.x))
        pad_x = (hi - lo) * 0.06 or 0.5
        xmin, xmax = lo - pad_x, hi + pad_x
        ymin = min(min(valid_ys), 0.0) - 0.35
        ymax = max(max(valid_ys), 0.0) + 0.35
        if ymax - ymin < 0.8:
            ymin, ymax = ymin - 0.4, ymax + 0.4
        return xmin, xmax, ymin, ymax

    def _pt(self, i: int) -> QPointF | None:
        rv = self.ratios[i] if i < len(self.ratios) else None
        if rv is None:
            return None
        return QPointF(self._x_to_px(float(self.x[i])), self._y_to_px(self._y_val(rv)))

    def _nearest(self, pos: QPointF) -> int | None:
        r = self._plot_rect()
        if not r.adjusted(-6, -6, 6, 6).contains(pos) or not self.x:
            return None
        best, best_dx = None, 26.0
        for i in range(len(self.x)):
            pt = self._pt(i)
            if pt is None:
                continue
            dx = abs(pt.x() - pos.x())
            if dx <= best_dx:
                best, best_dx = i, dx
        return best

    def _on_point_click(self, pos: QPointF) -> None:
        hit = self._nearest(pos)
        if hit is None:
            return
        self.selected = hit
        self.update()
        self.stepClicked.emit(hit + 1)

    def _is_step_conv(self, i: int) -> bool:
        c = self.conv_flags[i] if i < len(self.conv_flags) else None
        if c is not None:
            return bool(c)
        rv = self.ratios[i] if i < len(self.ratios) else None
        return rv is not None and rv <= 1.0

    def latest_index(self) -> int | None:
        return next((i for i in range(len(self.x) - 1, -1, -1) if self.ratios[i] is not None), None)

    def clone_for_popout(self):
        c = CriterionPlot(self.title, wheel_needs_ctrl=False)
        c.set_data(self.x, self.values, self.targets, self.conv_flags, converged=self.converged)
        c.selected = self.selected
        c.stepClicked.connect(self.stepClicked.emit)
        return tr(self.title), c

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._prepare_canvas(p, tr(self.title))
        r = self._plot_rect()

        if not self._has_data():
            self._draw_empty_box(p, r, tr("等待收敛数据…"))
            p.end()
            return

        n = len(self.x)
        self._draw_log_y_axes(p, r)
        self._draw_int_x_axes(p, r, int(max(1, max(self.x))))

        p.save()
        p.setClipRect(r)

        if self._ymin <= 0.0 <= self._ymax:
            py_th = self._y_to_px(0.0)
            p.setPen(QPen(_rgba(T.WARNING, 205), 1.15, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(r.left(), py_th), QPointF(r.right(), py_th))

        pts = [self._pt(i) for i in range(n)]

        if self.selected is not None and 0 <= self.selected < n and pts[self.selected] is not None:
            sx_sel = pts[self.selected].x()
            if r.left() <= sx_sel <= r.right():
                p.setPen(QPen(_COL_SEL_DASH, 1.05, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(sx_sel, r.top()), QPointF(sx_sel, r.bottom()))

        path = QPainterPath()
        started = False
        for pt in pts:
            if pt is None:
                started = False
                continue
            if not started:
                path.moveTo(pt)
                started = True
            else:
                path.lineTo(pt)
        line_col = QColor(T.TEXT_2)
        p.setPen(QPen(line_col, 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        if n <= 80:
            rad = 2.7 if n <= 28 else 2.0
            for i, pt in enumerate(pts):
                if pt is None:
                    continue
                if r.left() - 6 <= pt.x() <= r.right() + 6 and r.top() - 6 <= pt.y() <= r.bottom() + 6:
                    dc = _COL_EMERALD if self._is_step_conv(i) else _COL_ROSE
                    p.setPen(QPen(_COL_WHITE, 1.15))
                    p.setBrush(dc)
                    p.drawEllipse(pt, rad, rad)

        last_i = self.latest_index()
        if last_i is not None:
            lv, lt, lr = self.values[last_i], self.targets[last_i], self.ratios[last_i]
            ln1 = f"last: {lv:.2e} / {lt:.2e}" if (lv is not None and lt is not None) else ""
            ln2 = f"ratio {lr:.3g}" if lr is not None else ""
            if ln1 or ln2:
                p.setFont(_ui_font(7.2, mono=True))
                fm_c = QFontMetricsF(p.font())
                tw_c = max(fm_c.horizontalAdvance(ln1), fm_c.horizontalAdvance(ln2)) + 10.0
                th_c = fm_c.height() * 2.0 + 5.0
                ax_c = r.left() + 6.0
                ay_c = r.bottom() - th_c - 4.0
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_rgba(T.SURFACE, 214))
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

        h_idx = self._active_hover_idx()
        if h_idx is not None and 0 <= h_idx < n and h_idx != self.selected and pts[h_idx] is not None:
            hp = pts[h_idx]
            if r.left() <= hp.x() <= r.right():
                p.setPen(QPen(_COL_HOVER_DASH, 1.0, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(hp.x(), r.top()), QPointF(hp.x(), r.bottom()))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_rgba(line_col, 34))
                p.drawEllipse(hp, 5.4, 5.4)

        callout_idx = self.selected if (
            self.selected is not None and 0 <= self.selected < n and pts[self.selected] is not None
        ) else (
            self.hover if (self.hover is not None and 0 <= self.hover < n and pts[self.hover] is not None) else None
        )
        if callout_idx is not None and pts[callout_idx] is not None:
            ok = self._is_step_conv(callout_idx)
            v_cur = self.values[callout_idx]
            tag = "✓" if ok else "×"
            v_str = f"{v_cur:.2e}" if v_cur is not None else "—"
            self._draw_obsidian_callout(
                p, r, pts[callout_idx],
                f"#{self.x[callout_idx]}  {v_str} {tag}",
                _COL_EMERALD if ok else _COL_ROSE,
            )

        p.restore()

        p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r)
        self._draw_reset_chip_if_zoomed(p, r)
        self._draw_zoom_box(p)
        p.end()


class MemoryUsagePlot(_ZoomablePlot):
    """ORCA 模块峰值内存占用图（MB，兼容嵌入式开关）。"""

    def __init__(self, parent=None, *, wheel_needs_ctrl: bool = True):
        super().__init__(parent, wheel_needs_ctrl=wheel_needs_ctrl)
        self.setFixedHeight(142)
        self.modules: list[str] = []
        self.values: list[float] = []
        self.maxcore_mb: float | None = None

    def set_data(self, records: list[dict], maxcore_mb: float | None = None) -> None:
        self.modules = [str(r.get("module") or "ORCA") for r in (records or [])]
        self.values = [float(r.get("mb", 0.0)) for r in (records or [])]
        self.maxcore_mb = float(maxcore_mb) if maxcore_mb is not None else None
        self.hover = None
        self.reset_view()

    def clone_for_popout(self):
        c = MemoryUsagePlot(wheel_needs_ctrl=False)
        recs = [{"module": m, "mb": v} for m, v in zip(self.modules, self.values)]
        c.set_data(recs, maxcore_mb=self.maxcore_mb)
        return tr("模块峰值内存"), c

    def _has_data(self) -> bool:
        return bool(self.values)

    def _compute_default_view(self):
        n = len(self.values)
        if not n:
            return 0.5, 1.5, 0.0, 100.0
        pad_x = max(0.45, n * 0.04)
        top = max(self.values)
        if self.maxcore_mb is not None and self.maxcore_mb > 0:
            top = max(top, self.maxcore_mb)
        return 1.0 - pad_x, max(1.5, n + pad_x), 0.0, max(10.0, top * 1.15)

    def _pt(self, i: int) -> QPointF:
        return QPointF(self._x_to_px(float(i + 1)), self._y_to_px(self.values[i]))

    def _nearest(self, pos: QPointF) -> int | None:
        r = self._plot_rect()
        if not r.contains(pos) or not self.values:
            return None
        best, best_dx = None, 22.0
        for i in range(len(self.values)):
            pt = self._pt(i)
            dx = abs(pt.x() - pos.x())
            if dx <= best_dx:
                best, best_dx = i, dx
        return best

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._prepare_canvas(p, tr("模块峰值内存"))
        r = self._plot_rect()
        if not self.values:
            self._draw_empty_box(p, r, tr("暂无模块内存报告"))
            p.end()
            return
        n = len(self.values)
        self._draw_linear_y_axes(p, r, fmt_int=True)
        self._draw_int_x_axes(p, r, n)

        p.save()
        p.setClipRect(r)
        if self.maxcore_mb is not None and self._ymin <= self.maxcore_mb <= self._ymax:
            py_mc = self._y_to_px(self.maxcore_mb)
            over = max(self.values) > self.maxcore_mb
            lim_col = _COL_ROSE if over else QColor(T.WARNING)
            p.setPen(QPen(lim_col, 1.15, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(r.left(), py_mc), QPointF(r.right(), py_mc))

        pts = [self._pt(i) for i in range(n)]
        path = QPainterPath(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        accent_col = QColor(T.ACCENT)
        if len(pts) >= 2:
            fill = QPainterPath(path)
            fill.lineTo(QPointF(pts[-1].x(), r.bottom()))
            fill.lineTo(QPointF(pts[0].x(), r.bottom()))
            fill.closeSubpath()
            grad = QLinearGradient(0, r.top(), 0, r.bottom())
            grad.setColorAt(0.0, _rgba(accent_col, 24))
            grad.setColorAt(1.0, _rgba(accent_col, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawPath(fill)
        p.setPen(QPen(accent_col, 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        for pt in pts:
            p.setPen(QPen(_COL_WHITE, 1.0))
            p.setBrush(accent_col)
            p.drawEllipse(pt, 2.5, 2.5)
        if self.hover is not None and 0 <= self.hover < n:
            i = self.hover
            self._draw_obsidian_callout(
                p, r, pts[i],
                f"#{i + 1} {self.modules[i]}  {self.values[i]:.1f} MB",
                accent_col,
            )
        p.restore()
        p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r)
        self._draw_reset_chip_if_zoomed(p, r)
        self._draw_zoom_box(p)
        p.end()


class OptViewerWidget(QWidget):
    """与「计算监控」视觉风格完全统一的几何优化与反应路径收敛面板。"""

    frame_selected = Signal(int)

    def minimumSizeHint(self):
        return QSize(16, 80)

    def __init__(self, data: dict, parent=None):
        super().__init__(parent)
        self.data = data or {}
        self.steps = list(self.data.get("steps") or [])
        self.kind = self.data.get("kind", "opt")
        self._is_irc = self.kind == "irc"
        self.is_path = self.kind in ("irc", "scan", "neb")
        self.tab_title = {
            "irc": "IRC 路径",
            "scan": "扫描曲线",
            "neb": "NEB 路径",
            "ts": "过渡态",
        }.get(self.kind, "优化曲线")
        self.criterion_plots: dict[str, CriterionPlot] = {}
        self.criterion_cards: dict[str, _OptPlotCard] = {}
        self._selected_idx: int | None = None
        self._xs: list[float] = []
        self._rel_kcal: list[float] = []
        self._energies: list[float | None] = []
        self._build_ui()
        self._load()
        attach_retranslator(self)

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        # 顶栏：圆点 + 粗体文件名 + 微圆角状态标签 + 锁定步微圆角标签
        hdr_card = QFrame(self)
        hdr_card.setMinimumWidth(0)
        hdr_card.setObjectName("optSummaryBar")
        hdr_card.setStyleSheet(
            f"QFrame#optSummaryBar {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE}; border-radius: 6px; }}"
        )
        hdr = QHBoxLayout(hdr_card)
        hdr.setContentsMargins(9, 6, 9, 6)
        hdr.setSpacing(6)

        self._status_dot = QLabel("", hdr_card)
        self._status_dot.setFixedSize(7, 7)
        self._status_dot.setStyleSheet(f"background: {T.TEXT}; border: none; border-radius: 3px;")
        hdr.addWidget(self._status_dot)

        self.lbl_title = QLabel("", hdr_card)
        self.lbl_title.setMinimumWidth(32)
        self.lbl_title.setFont(_ui_font(T.FONT_CAPTION, bold=True))
        self.lbl_title.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        self.lbl_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_title.setWordWrap(True)
        hdr.addWidget(self.lbl_title, 1)

        self._status_pill = QLabel("", hdr_card)
        self._status_pill.setFixedHeight(20)
        self._status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_pill.setFont(_ui_font(7.6, bold=True, mono=True))
        hdr.addWidget(self._status_pill)

        self._btn_step_chip = QPushButton("", hdr_card)
        self._btn_step_chip.setFixedHeight(20)
        self._btn_step_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_step_chip.setFont(_ui_font(7.5, bold=True, mono=True))
        self._btn_step_chip.setStyleSheet(
            f"QPushButton {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER};"
            f" border: 1px solid {T.ACCENT_RING}; border-radius: 4px; padding: 0 6px; min-height: 18px; }}"
            f"QPushButton:hover {{ background: {T.SURFACE}; }}"
        )
        self._btn_step_chip.clicked.connect(lambda: self.highlight(-1))
        self._btn_step_chip.hide()
        hdr.addWidget(self._btn_step_chip)

        lay.addWidget(hdr_card)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            f" QScrollBar:vertical {{ background: {T.SURFACE_SUNKEN}; width: 7px; border-radius: 3px; }}"
            f" QScrollBar::handle:vertical {{ background: {T.LINE_STRONG}; border-radius: 3px; min-height: 28px; }}"
            " QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )

        container = QWidget()
        container.setObjectName("ovChartsContainer")
        container.setMinimumWidth(0)
        container.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        container.setStyleSheet("QWidget#ovChartsContainer { background: transparent; }")
        self._charts_container = container
        self._charts_lay = QVBoxLayout(container)
        self._charts_lay.setContentsMargins(0, 1, 2, 4)
        self._charts_lay.setSpacing(8)

        # 图 1：电子能量卡（附 |ΔE| log / Eh 微切换）
        self.plot = EnergyPlot()
        self.plot.stepClicked.connect(self._on_step_clicked)

        def _on_energy_unit(u: str) -> None:
            self.plot.set_unit(u)
            if self.is_path:
                self._card_energy.set_unit("kcal/mol" if u == "kcal" else "Eh")
            else:
                self._card_energy.set_unit("|E-E(last)| log" if u == "kcal" else "Eh")
            self._refresh_card_readouts()

        e_opts = [("kcal", "ΔE kcal" if self.is_path else "|ΔE| log"), ("eh", "Eh")]
        self._energy_switcher, _ = _make_pill_switcher(e_opts, _on_energy_unit, container)
        e_raw_title = {
            "irc": "IRC 路径",
            "scan": "扫描曲线",
            "neb": "NEB 路径",
        }.get(self.kind, "电子能量")
        self._card_energy = _OptPlotCard(
            e_raw_title,
            self.plot,
            unit="kcal/mol" if self.is_path else "|E-E(last)| log",
            right_widget=self._energy_switcher,
            parent=container,
        )
        self._charts_lay.addWidget(self._card_energy)

        # 图 2~6：5 项收敛判据卡（与计算监控 5 张收敛指标卡片一一对应）
        for key, raw_title in CRITERION_SPECS:
            cp = CriterionPlot(raw_title)
            cp.stepClicked.connect(self._on_step_clicked)
            card = _OptPlotCard(raw_title, cp, unit="value/tol (log)", parent=container)
            self.criterion_plots[key] = cp
            self.criterion_cards[key] = card
            self._charts_lay.addWidget(card)

        # 图 7：可选嵌入式模块内存卡片
        self.mem_plot = MemoryUsagePlot()
        self._card_mem = _OptPlotCard("模块峰值内存", self.mem_plot, unit="MB", parent=container)
        self._charts_lay.addWidget(self._card_mem)

        # 跨 6 张优化图同步悬停虚线准星与实时读数
        sync_plots: list[_ZoomablePlot] = [self.plot, *self.criterion_plots.values()]
        for plt in sync_plots:
            plt.hoverStepChanged.connect(lambda idx, src=plt: self._on_hover_step(src, idx))

        self._charts_lay.addStretch(1)
        self.scroll.setWidget(container)
        lay.addWidget(self.scroll, 1)

        self.hint = QLabel("", self)
        self.hint.hide()

    def _default_hint_text(self) -> str:
        if self.is_path:
            return tr("点击数据点跳转对应结构帧 · 左键拖框放大 · 右键还原 · 双击弹出大图")
        return tr("点击优化步同步三维结构帧 · 左键拖框放大 · Ctrl+滚轮缩放 · 双击弹出大图")

    def on_language_changed(self) -> None:
        e_raw = {
            "irc": "IRC 路径",
            "scan": "扫描曲线",
            "neb": "NEB 路径",
        }.get(self.kind, "电子能量")
        self._card_energy.set_raw_title(e_raw)
        for key, raw_title in CRITERION_SPECS:
            self.criterion_cards[key].set_raw_title(raw_title)
        self._card_mem.set_raw_title("模块峰值内存")
        self.hint.setText(self._default_hint_text())
        self._load()

    def _on_hover_step(self, src: _ZoomablePlot, idx: object) -> None:
        h_idx = idx if isinstance(idx, int) else None
        for plt in (self.plot, *self.criterion_plots.values()):
            if plt is not src:
                plt.set_sync_hover(h_idx)

    def _on_step_clicked(self, frame_no: int) -> None:
        self.highlight(frame_no - 1)
        self.frame_selected.emit(frame_no)

    def _source_name(self) -> str:
        for key in ("source_file", "source"):
            v = self.data.get(key)
            if v:
                return Path(str(v)).name
        return "output"

    def _style_status_header(self, pill_text: str, *, tone: str = "neutral") -> None:
        if tone == "ok":
            dot_c, fg, bg, bd = T.SUCCESS, T.SUCCESS_HOVER, T.SUCCESS_SOFT, T.SUCCESS_BORDER
        elif tone == "bad":
            dot_c, fg, bg, bd = T.DANGER, T.DANGER, T.DANGER_SOFT, T.DANGER_BORDER
        else:
            dot_c, fg, bg, bd = T.ACCENT, T.ACCENT_HOVER, T.ACCENT_SOFT, T.ACCENT_BORDER
        self._status_dot.setStyleSheet(f"background: {dot_c}; border: none; border-radius: 3px;")
        self._status_pill.setText(pill_text)
        self._status_pill.setStyleSheet(
            f"color: {fg}; background: {bg}; border: 1px solid {bd};"
            " border-radius: 4px; padding: 0px 6px;"
        )
        self._status_pill.setVisible(bool(pill_text))

    def _refresh_card_readouts(self) -> None:
        n = len(self._energies)
        if not n:
            return
        idx = self._selected_idx if (self._selected_idx is not None and 0 <= self._selected_idx < n) else (n - 1)
        ev = self._energies[idx]
        step_x = self._xs[idx] if idx < len(self._xs) else (idx + 1)
        e_txt = f"{ev:.8f} Eh" if (ev is not None and math.isfinite(ev)) else "—"
        if idx > 0 and ev is not None and self._energies[idx - 1] is not None:
            de_step = (ev - self._energies[idx - 1]) * KCAL
            sub_e = f"#{step_x:g} · ΔE {de_step:+.3f} kcal/mol"
        else:
            sub_e = f"#{step_x:g}"
        self._card_energy.set_readout(e_txt, tone="neutral", sub=sub_e)

        if self.is_path:
            return

        for key, cp in self.criterion_plots.items():
            card = self.criterion_cards[key]
            use_i = (
                self._selected_idx
                if (self._selected_idx is not None and 0 <= self._selected_idx < len(cp.x) and cp.ratios[self._selected_idx] is not None)
                else cp.latest_index()
            )
            if use_i is None:
                card.set_readout("—")
                continue
            val = cp.values[use_i]
            tol = cp.targets[use_i]
            ok = cp._is_step_conv(use_i)
            val_txt = f"{val:.3e}" if val is not None else "—"
            sub_txt = tr("阈值 {tol}", tol=f"{tol:.2e}") if tol is not None else ""
            card.set_readout(
                val_txt,
                tone="ok" if ok else "warn",
                badge="YES" if ok else "NO",
                sub=sub_txt,
            )

    def _load(self) -> None:
        n = len(self.steps)
        name = self._source_name()

        energies = [s.get("energy") for s in self.steps]
        valid = [e for e in energies if e is not None and math.isfinite(e)]
        if not valid:
            self.lbl_title.setText(f"{name} — {tr('未找到能量数据')}")
            self._style_status_header(tr("无数据"), tone="bad")
            for card in self.criterion_cards.values():
                card.hide()
            self._card_mem.hide()
            return

        ok = bool(self.data.get("converged"))
        is_ts = bool(self.data.get("is_ts") or self.data.get("kind") == "ts")
        imag_freqs = list(self.data.get("imag_frequencies") or [
            f for f in (self.data.get("frequencies") or []) if float(f) < -5.0
        ])

        if self.is_path:
            e_ref = min(valid)
            rel = [(e - e_ref) * KCAL if (e is not None and math.isfinite(e)) else 0.0 for e in energies]
            ts = self.data.get("ts_index")
            ts_txt = f" · TS #{ts + 1}" if isinstance(ts, int) else ""
            self.lbl_title.setText(f"{name} · {tr(self.tab_title)}{ts_txt}")
            self._style_status_header(tr("{n} 点", n=n), tone="ok" if ok else "neutral")
        else:
            e_last = valid[-1]
            e_ref = e_last
            rel = [abs(e - e_last) * KCAL if (e is not None and math.isfinite(e)) else 0.0 for e in energies]
            status = tr("已收敛") if ok else tr("未收敛")
            if is_ts:
                if len(imag_freqs) == 1:
                    ts_diag = f" · {imag_freqs[0]:.1f} cm⁻¹"
                elif len(imag_freqs) > 1:
                    ts_diag = f" · {len(imag_freqs)}i"
                else:
                    ts_diag = ""
                self.lbl_title.setText(f"{name} · {tr('过渡态')}{ts_diag}")
            else:
                self.lbl_title.setText(name)
            self._style_status_header(f"{status} · {tr('{n} 步', n=n)}", tone="ok" if ok else "bad")

        if self._is_irc and isinstance(self.data.get("ts_index"), int):
            ts_i = int(self.data["ts_index"])
            xs = [float(i - ts_i) for i in range(n)]
        elif len(self.data.get("coordinates") or ()) == n:
            xs = [float(v) for v in self.data["coordinates"]]
        elif not self.is_path and all(s.get("opt_cycle") is not None for s in self.steps):
            xs = [float(s["opt_cycle"]) for s in self.steps]
        else:
            xs = [float(k) for k in range(1, n + 1)]

        self._xs = xs
        self._rel_kcal = rel
        self._energies = energies

        marker = self.data.get("ts_index")
        if self.kind == "neb":
            marker = next(
                (i for i, step in enumerate(self.steps) if step.get("values", {}).get("climbing_image")),
                None,
            )
        self.plot.set_data(
            xs, rel, energies,
            kind=self.kind,
            ts_index=marker,
            e_ref=e_ref,
            log=not self.is_path,
            converged=ok,
            coordinate_label=self.data.get("coordinate_label"),
        )

        if self.is_path:
            for card in self.criterion_cards.values():
                card.hide()
        else:
            for key, cp in self.criterion_plots.items():
                vals = [s.get("values", {}).get(key) for s in self.steps]
                tols = [s.get("targets", {}).get(key) for s in self.steps]
                convs = [s.get("converged", {}).get(key) for s in self.steps]
                cp.set_data(xs, vals, tols, convs, converged=ok)
                vis = any(v is not None and t is not None and t > 0 for v, t in zip(vals, tols))
                self.criterion_cards[key].setVisible(vis)

        mem_records = list(self.data.get("memory_modules") or [])
        maxcore = self.data.get("maxcore_mb")
        self.mem_plot.set_data(mem_records, maxcore_mb=maxcore)
        show_mem = bool(self.data.get("_show_embedded_memory", False) and mem_records)
        if show_mem:
            pk = max(float(r.get("mb", 0.0)) for r in mem_records)
            sub_mc = f"MaxCore {maxcore:.0f} MB" if maxcore else ""
            self._card_mem.set_readout(f"{pk:.1f} MB", sub=sub_mc)
        self._card_mem.setVisible(show_mem)
        self._refresh_card_readouts()

    def highlight(self, i: int) -> None:
        """联动高亮全部优化图的第 i 步（0-based）；i < 0 清除锁定。"""
        n = len(self.steps)
        self._selected_idx = i if (0 <= i < n) else None
        self.plot.highlight(i)
        for cp in self.criterion_plots.values():
            cp.highlight(i)
        if self._selected_idx is not None and self._selected_idx < len(self._xs):
            step_val = self._xs[self._selected_idx]
            self._btn_step_chip.setText(f"#{step_val:g} ×")
            self._btn_step_chip.show()
        else:
            self._btn_step_chip.hide()
        self._refresh_card_readouts()


class OptViewerWindow(QMainWindow):
    """独立几何优化收敛曲线窗口（向后兼容）。"""

    frame_selected = Signal(int)

    def __init__(self, data: dict, parent=None):
        super().__init__(parent)
        self.data = data or {}
        self._is_irc = self.data.get("kind") == "irc"
        self.setWindowTitle(tr("IRC 路径") if self._is_irc else tr("优化曲线"))
        self.resize(920, 720)
        self._widget = OptViewerWidget(data, parent=self)
        self._widget.frame_selected.connect(self.frame_selected.emit)
        self.setCentralWidget(self._widget)

    def highlight(self, i: int) -> None:
        self._widget.highlight(i)
