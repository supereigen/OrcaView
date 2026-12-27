# -*- coding: utf-8 -*-
"""spectrum_viewer.window —— 交互式光谱图窗口（纯 Qt，无 matplotlib）。

Origin 式常用功能：
- 左键拖框 = 放大（框选区域）
- 右键单击 = 缩小（退回上一视图）
- 中键拖动 = 平移；滚轮 = 缩放
- 峰展宽：洛伦兹 / 高斯，半峰宽可调
- 导出：数据（.csv / .txt）、图片（.png）
- 悬停显示当前峰/坐标
"""
from __future__ import annotations

import math
import re

import numpy as np

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal, QSignalBlocker
from PySide6.QtGui import (QColor, QFontMetrics, QPainter, QPainterPath,
                           QPen)
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog,
                               QDoubleSpinBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMenu, QPushButton, QSpinBox, QSplitter,
                               QStackedWidget, QVBoxLayout, QWidget)

import file_output
from core import ui_tokens as T
from core.i18n import tr
from .peak_list import PeakList
from .nmr_plot import NmrPlot
from .nmr_controls import NmrControls
from . import nmr_lines
from .optical_controls import LineControls
from . import peak_labels, optical, sampled
from modules.spectrum_viewer import ALL_SPECTRUM_TYPES
from modules.spectrum_viewer.plot import autoscale, broaden, to_transmittance

TXT = T.TEXT
DIM = T.TEXT_MUTED
FAINT = T.TEXT_3
BORDER = T.LINE
BORDER_STRONG = T.LINE_STRONG
GRID = T.BORDER_SUBTLE
ACCENT = T.ACCENT
STICK = T.TEXT_3


def _nice_step(span: float, target: int = 5) -> float:
    if span <= 0:
        return 1.0
    raw = span / max(1, target)
    if raw<1.e-300:
        return span
    mag = 10.0 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _ticks(lo,hi,step):
    """Bound the tick count even where repeated float additions would stop advancing."""
    if not math.isfinite(step) or step<=0 or hi<=lo:
        return
    step=max(step,math.ulp(lo),math.ulp(hi))
    start=math.ceil(lo/step)
    prev=None
    for offset in range(1002):
        value=(start+offset)*step
        if value>math.nextafter(hi,math.inf):
            break
        if value!=prev:
            yield value
        prev=value


class SpectrumPlot(NmrPlot, QWidget):
    """单张谱：棒 + 展宽包络。内建视图栈，支持框选放大/右键缩小/平移/滚轮；单击谱线选中并发出信号。"""

    shiftChanged = Signal()
    peakClicked = Signal(int)
    selectionCleared = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.selected: int | None = None          # 当前选中的谱线（peaks 下标）
        self.peak_labels: list[str] = []          # 每条谱线的归属说明（如「模式 7」）
        self.overlay: tuple | None = None         # 叠加的实验谱 (xs, ys, 名称)
        self.setMinimumHeight(300)
        self.peaks: list[tuple[float, float]] = []
        self.xlabel = "x"
        self.ylabel = ""
        self.width_unit = ""
        self.display_unit = ""
        self.area_kernel = False
        self.normalize_curve = False
        self.stick_range = 1.
        self.fwhm = 20.0
        self.shape = "lorentzian"
        self.y_mode = "absorbance"          # "absorbance" | "transmittance"
        self._xmin, self._xmax, self._ymin, self._ymax = 0.0, 1.0, 0.0, 1.0
        self._views: list[tuple] = []       # (xmin,xmax,ymin,ymax) 栈
        self._drag = None
        self._press = None
        self._rect: QRectF | None = None
        self._hover: int | None = None
        # ---- Origin 式绘图外观（可实时调）----
        self.axis_width = 1.0          # 轴线宽度(px)
        self.curve_width = 1.6         # 展宽包络线宽(px)
        self.stick_width = 1.2         # 棒谱线宽(px)
        self.tick_count_x = 6          # X 刻度数量（0=自动）
        self.tick_count_y = 5          # Y 刻度数量（0=自动）
        self.tick_interval_x = 0.0     # X 刻度间隔（0=自动）
        self.tick_interval_y = 0.0     # Y 刻度间隔（0=自动）
        self.tick_direction = "out"    # 刻度方向 in/out/both
        self.tick_length = 4.0         # 刻度长度(px)
        self.tick_width = 1.0          # 刻度粗细(px)
        self.link_type = "line"        # line / step（数据点连接方式）
        self.show_grid_x = True        # X 网格线开关
        self.show_grid_y = True        # Y 网格线开关
        self.x_label_fmt = "%.4g"      # X 轴刻度标签格式（Origin 式）
        self.y_label_fmt = "%.3g"      # Y 轴刻度标签格式（Origin 式）
        self._trace = None
        self._shift_nm = 0.0
        self.invert_x = False          # X 轴反转（IR 高波数在左 / NMR 高 ppm 在左）
        self.curve_color = ACCENT      # 曲线颜色
        self.stick_color = STICK       # 棒谱颜色
        self.font_size = 8             # 坐标轴刻度字号
        self.show_minor_ticks = False  # 次刻度线开关
        self.show_peak_labels = False
        self.assignment_mask = None
        self.label_assigned = True
        self._drawn_labels = []
        self._exporting = False
        self.plot_title = ""           # 自定义图表标题
        self._is_popout = False
        self._popout_windows: list[QMainWindow] = []
        self.setToolTip(tr("计算光谱（展宽曲线与谱线）"))

    def reset_style(self, *, invert_x: bool | None = None) -> None:
        """恢复绘图外观设置到默认值，并自动适配当前谱图坐标范围。"""
        self.axis_width = 1.0
        self.curve_width = 1.6
        self.stick_width = 1.2
        self.tick_count_x = 6
        self.tick_count_y = 5
        self.tick_interval_x = 0.0
        self.tick_interval_y = 0.0
        self.tick_direction = "out"
        self.tick_length = 4.0
        self.tick_width = 1.0
        self.link_type = "line"
        self.show_grid_x = True
        self.show_grid_y = True
        self.x_label_fmt = "%.4g"
        self.y_label_fmt = "%.3g"
        self.stokes_shift_nm = 0.0
        if invert_x is not None:
            self.invert_x = bool(invert_x)
        self.curve_color = ACCENT
        self.stick_color = STICK
        self.font_size = 8
        self.show_minor_ticks = False
        self.show_peak_labels = False
        self.plot_title = ""
        self.auto_range()

    # ------------------------------------------------------------ 数据

    @property
    def stokes_shift_nm(self):
        return self._shift_nm

    @stokes_shift_nm.setter
    def stokes_shift_nm(self, shift):
        shift = float(shift)
        if self._shift_nm == shift or not math.isfinite(shift):
            return
        self._shift_nm = shift
        self._paint_key = None
        self.auto_range()
        self.shiftChanged.emit()

    def set_data(self, peaks, xlabel="x", fwhm: float | None = None,
                 y_mode: str = "absorbance", *, invert_x: bool | None = None,
                 width_unit="", display_unit="", ylabel="", trace=None):
        self._trace = trace
        self._paint_key = None
        self.width_unit, self.display_unit = width_unit,display_unit
        self.ylabel = ylabel
        self.peaks = [(float(x), float(y)) for x, y in peaks]
        self.stick_range = max((float(y) for _,y in self.peaks),default=0.)*1.12 or 1.
        self.xlabel = xlabel
        if fwhm is not None:
            self.fwhm = float(fwhm)
        if invert_x is not None:
            self.invert_x = bool(invert_x)
        self.y_mode = y_mode
        if self._nmr:
            self._prepare_nmr()
        self._hover = None
        self.assignment_mask = None
        self._drawn_labels = []
        self.selected = None
        self._views.clear()
        self._reset_view()
        self.update()

    def select_peak(self, index: int | None, *, emit: bool = False, ensure_visible: bool = True) -> None:
        """选中一条谱线（高亮 + 标注）；必要时平移视图使其可见。"""
        if index is not None and not (0 <= index < len(self.peaks)):
            index = None
        self.selected = index
        if index is not None and ensure_visible:
            x = self.peaks[index][0] + self.stokes_shift_nm
            if not (self._xmin <= x <= self._xmax):
                span = self._xmax - self._xmin
                self._xmin, self._xmax = self._x_view(x - span / 2.0, x + span / 2.0)
        self.update()
        if emit and index is not None:
            self.peakClicked.emit(index)

    def _stick_at(self, pos) -> int | None:
        """按横向距离拾取谱线（点击谱线任意高度均可），失败时退回到峰顶最近点。"""
        if not self.peaks:
            return None
        r = self._pr()
        if not (r.left() - 4 <= pos.x() <= r.right() + 4 and r.top() - 4 <= pos.y() <= r.bottom() + 4):
            return None
        best, bestd = None, 7.0
        for i, (x, _y) in enumerate(self.peaks):
            sx = x + self.stokes_shift_nm
            if not (self._xmin <= sx <= self._xmax):
                continue
            d = abs(self._x_to_px(sx) - pos.x())
            if d <= bestd:
                best, bestd = i, d
        return best if best is not None else self._nearest(pos)

    def _ordered_indices(self) -> list[int]:
        """按屏幕从左到右的顺序排列谱线下标（考虑 X 轴反转）。"""
        order = sorted(range(len(self.peaks)), key=lambda i: self.peaks[i][0])
        return list(reversed(order)) if self.invert_x else order

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Left, Qt.Key_Right) and self.peaks:
            order = self._ordered_indices()
            if self.selected is None or self.selected not in order:
                nxt = order[0] if e.key() == Qt.Key_Right else order[-1]
            else:
                k = order.index(self.selected) + (1 if e.key() == Qt.Key_Right else -1)
                nxt = order[max(0, min(len(order) - 1, k))]
            self.select_peak(nxt, emit=True)
            return
        if e.key() == Qt.Key_Escape and self.selected is not None:
            self.select_peak(None)
            self.selectionCleared.emit()
            return
        super().keyPressEvent(e)

    def set_y_mode(self, mode: str):
        if mode not in ("absorbance", "transmittance"):
            return
        self.y_mode = mode
        self._views.clear()
        self._reset_view()
        self.update()

    def _limits(self):
        if self._nmr:
            return self._nmr_default
        if self.width_unit:
            return optical.limits(self.peaks,self.fwhm,self.width_unit,self.display_unit)
        if self._trace is not None:
            x, y = self._trace
            # Near zero, reciprocal conversion can make a negligible tail
            # occupy the entire wavelength plot. Only constrain the initial view.
            if self.display_unit == "nm" and x[-1] > 8*x[0]:
                use = np.flatnonzero(np.abs(y) >= np.max(np.abs(y))*0.0001)
                if len(use):
                    lo, hi = x[use[0]], x[use[-1]]
                    pad = max((hi-lo)*0.06, hi*0.02)
                    return max(x[0],lo-pad), min(x[-1],hi+pad)
            return x[0], x[-1]
        x1, x2 = autoscale(self.peaks, fwhm=self.fwhm)
        return x1 + self.stokes_shift_nm, x2 + self.stokes_shift_nm

    def _profile_key(self):
        return (tuple(self.peaks),self.shape,self.fwhm,self.width_unit,
                self.display_unit,self.area_kernel,self.normalize_curve)

    def _curve(self, xmin, xmax):
        if self._nmr:
            return self._nmr_curve(xmin, xmax)
        if self._trace is not None:
            xs, ys = self._trace
            a = max(0, np.searchsorted(xs, xmin) - 1)
            b = np.searchsorted(xs, xmax, side="right") + 1
            return xs[a:b], ys[a:b]
        key = self._profile_key(),xmin,xmax,self.stokes_shift_nm
        if key!=getattr(self,"_curve_key",None):
            if self.width_unit:
                xs = np.linspace(xmin,xmax,1600)
                ys = optical.response(self.peaks,xs,width=self.width_unit,display=self.display_unit,
                                      shape=self.shape,fwhm=self.fwhm,area=self.area_kernel)
                if self.normalize_curve:
                    ys /= self._full_ref_max(xmin,xmax)
                self._curve_cache = xs,ys
            else:
                shift = self.stokes_shift_nm
                x, y = broaden(self.peaks, xmin-shift, xmax-shift, n=1600, fwhm=self.fwhm, shape=self.shape)
                self._curve_cache = x + shift, y
            self._curve_key=key
        return self._curve_cache

    def _full_ref_max(self, xmin: float, xmax: float) -> float:
        """计算当前全谱最大吸光度（用于 Y 轴预判与透过率归一化）。"""
        if self._nmr:
            return self._nmr_max
        if not self.peaks:
            return 1.0
        if self._trace is not None:
            self._reference = max(1.e-20, float(np.max(np.abs(self._trace[1]))))
            return self._reference
        if self.width_unit:
            key = self._profile_key()
            if getattr(self,"_reference_key",None)!=key:
                self._reference = optical.reference(self.peaks,self.width_unit,self.display_unit,
                                                    self.fwhm,self.shape,self.area_kernel)
                self._reference_key = key
            return self._reference
        stick_max = max((y for _, y in self.peaks), default=0.0)
        key=(tuple(self.peaks),self.fwhm,self.shape,xmin,xmax)
        if getattr(self,"_reference_key",None)!=key:
            _,ys=self._curve(xmin,xmax)
            self._reference=max(1e-6,stick_max,float(np.max(ys)) if ys.size else 0.)
            self._reference_key=key
        return self._reference

    def _reset_view(self):
        xmin, xmax = self._limits()
        if self._nmr:
            self._set_view(xmin, xmax, 0., self._nmr_max*1.12)
        elif self.width_unit:
            ref = self._full_ref_max(xmin,xmax)
            self._set_view(xmin,xmax,0.,1.12 if self.normalize_curve else ref*1.12)
        elif self.y_mode == "transmittance":
            self._set_view(xmin, xmax, 0.0, 105.0)
        else:
            _, ys = self._curve(xmin, xmax)
            stick_min = min((y for _, y in self.peaks), default=0.0)
            stick_max = max((y for _, y in self.peaks), default=0.0)
            env_min = float(np.min(ys)) if ys.size else 0.0
            env_max = float(np.max(ys)) if ys.size else 0.0
            ymin_raw = min(0.0, stick_min, env_min)
            ymax_raw = max(0.0, stick_max, env_max)
            if ymin_raw < 0.0:
                span = max(1e-6, ymax_raw - ymin_raw)
                self._set_view(xmin, xmax, ymin_raw - span * 0.10, ymax_raw + span * 0.12)
            else:
                ref = max(1e-6, ymax_raw)
                self._set_view(xmin, xmax, 0.0, ref * 1.12)

    def _x_view(self, xmin, xmax):
        """Limit navigation to the spectrum, including peaks outside the default window."""
        if self._nmr:
            if not (math.isfinite(xmin) and math.isfinite(xmax)) or xmin == xmax:
                return self._xmin, self._xmax
            return nmr_lines.clamp(xmin, xmax, self._nmr_bounds)
        lo, hi = self._limits()
        default_span = max(hi - lo, 1.0e-5)
        pad = default_span * .5
        lower, upper = lo - pad, hi + pad
        if self.peaks:
            shift = self.stokes_shift_nm
            lower = min(lower, min(x for x, _ in self.peaks) + shift - pad)
            upper = max(upper, max(x for x, _ in self.peaks) + shift + pad)
        if self._trace is not None:
            lower = min(lower, self._trace[0][0])
            upper = max(upper, self._trace[0][-1])
        if self.width_unit or self.display_unit == "nm":
            lower = max(0.0, lower)
        if not (math.isfinite(xmin) and math.isfinite(xmax)) or xmax <= xmin:
            return lo, hi
        width = max(default_span * 1e-7, min(upper - lower, xmax - xmin))
        left = min(max(lower, xmin), upper - width)
        return left, left + width

    def _set_view(self, xmin, xmax, ymin, ymax):
        if self._nmr:
            self._nmr_set_range(float(xmin), float(xmax), ymin, ymax)
            return
        self._xmin, self._xmax = self._x_view(float(xmin), float(xmax))
        y0 = float(ymin) if ymin is not None else 0.0
        if ymax is None:
            y1 = 105.0 if self.y_mode == "transmittance" else self._full_ref_max(self._xmin, self._xmax) * 1.12
            if self.width_unit and self.normalize_curve:
                y1 = 1.12
        else:
            y1 = float(ymax)
        if y1 <= y0:
            y1 = y0 + 1.0
        self._ymin, self._ymax = y0, y1

    def _push_view(self):
        self._views.append((self._xmin, self._xmax, self._ymin, self._ymax))
        del self._views[:-100]

    def zoom_out(self):
        if self._views:
            self._xmin, self._xmax, self._ymin, self._ymax = self._views.pop()
        else:
            self._reset_view()
        self.update()

    def zoom_box(self, r: QRectF):
        if self._nmr:
            r = r.normalized().intersected(self._pr())
            if r.width() <= 4 or r.height() <= 4:
                return
        self._push_view()
        xmin, xmax = sorted((self._px_to_x(r.left()), self._px_to_x(r.right())))
        ymin, ymax = sorted((self._px_to_y(r.bottom()), self._px_to_y(r.top())))
        self._set_view(xmin, xmax, ymin, ymax)
        self._rect = None
        self.update()

    # ------------------------------------------------------------ 坐标

    def _pr(self) -> QRectF:
        top_m = 28 if self.plot_title else 18
        left = 86 if self._trace is not None else 66
        return QRectF(left, top_m, max(50.0, self.width() - left - (72 if self.width_unit else 22)),
                      max(50.0, self.height() - top_m - 46))

    def _px_to_x(self, px: float) -> float:
        r = self._pr()
        frac = (px - r.left()) / r.width()
        if self.invert_x:
            return self._xmax - frac * (self._xmax - self._xmin)
        return self._xmin + frac * (self._xmax - self._xmin)

    def _px_to_y(self, py: float) -> float:
        r = self._pr()
        return self._ymax - (py - r.top()) / r.height() * (self._ymax - self._ymin)

    def _x_to_px(self, x: float) -> float:
        r = self._pr()
        if self.invert_x:
            return r.right() - (x - self._xmin) / (self._xmax - self._xmin) * r.width()
        return r.left() + (x - self._xmin) / (self._xmax - self._xmin) * r.width()

    def _y_to_px(self, y: float) -> float:
        r = self._pr()
        return r.bottom() - (y - self._ymin) / (self._ymax - self._ymin) * r.height()

    def _envelope(self):
        return self._curve(self._xmin,self._xmax)

    def _display_curve(self):
        """返回当前显示模式的 (xs, ys_display, ref_max)。"""
        xs, ys_abs = self._envelope()
        xmin_full, xmax_full = self._limits()
        ref = self._full_ref_max(xmin_full, xmax_full)
        if self.y_mode == "transmittance":
            return xs, to_transmittance(ys_abs, ref_max=ref), ref
        return xs, ys_abs, ref

    def _peak_display_y(self, raw_y: float, ref_max: float) -> float:
        if self._nmr:
            return raw_y * self._nmr_unit_height
        if self.width_unit:
            return self._ymin + raw_y/self.stick_range*(self._ymax-self._ymin)
        if self.y_mode == "transmittance":
            return 100.*10.**(-max(0.,raw_y)/ref_max) if ref_max > 1.e-12 else 100.
        return raw_y

    def _nearest(self, pos) -> int | None:
        if not self.peaks:
            return None
        xmin_full, xmax_full = self._limits()
        ref = self._full_ref_max(xmin_full, xmax_full)
        r=self._pr()
        key=(tuple(self.peaks),ref,self.y_mode,self.width_unit,self.invert_x,self.stokes_shift_nm,
             self._xmin,self._xmax,self._ymin,self._ymax,r)
        if key!=getattr(self,"_screen_key",None):
            x,y=np.asarray(self.peaks,dtype=float).T
            t=(x+self.stokes_shift_nm-self._xmin)/(self._xmax-self._xmin)
            self._sx=r.left()+r.width()*(1-t if self.invert_x else t)
            if self.y_mode=="transmittance":
                y=to_transmittance(y,ref_max=ref)
            elif self.width_unit or self._nmr:
                y=self._peak_display_y(y,ref)
            self._sy=r.bottom()-r.height()*(y-self._ymin)/(self._ymax-self._ymin)
            self._screen_key=key
        d=(self._sx-pos.x())**2+(self._sy-pos.y())**2
        idx=len(d)-1-int(d[::-1].argmin())
        return idx if d[idx]<=256. else None

    # ------------------------------------------------------------ 绘制

    def _fmt_val(self, v: float, fmt: str) -> str:
        try:
            return fmt % v
        except Exception:  # noqa: BLE001
            return f"{v:.4g}"

    def render_to_painter(self, p: QPainter, bounds: QRectF):
        """将当前光谱图绘制到任意 QPainter（屏幕与真矢量 PDF 共用）。"""
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.fillRect(bounds, QColor("#FFFFFF"))
        if not self.peaks:
            p.setPen(QColor(FAINT))
            p.drawText(bounds, Qt.AlignCenter, tr("没有谱数据"))
            p.restore()
            return

        r = self._pr()
        f = self.font()
        f.setPixelSize(max(8, round(self.font_size * 4 / 3)))
        p.setFont(f)

        if self.plot_title:
            ft = self.font()
            ft.setPixelSize(max(12, round((self.font_size+2)*4/3)))
            ft.setBold(True)
            p.setFont(ft)
            p.setPen(QColor(TXT))
            p.drawText(QRectF(r.left(), 4, r.width(), 20), Qt.AlignCenter, self.plot_title)
            p.setFont(f)

        xs, ys, ref_max = self._display_curve()
        if self._nmr and not self._exporting:
            xs, ys = nmr_lines.reduce_columns(xs, ys, max(32, int(2*r.width())))

        # y 轴网格与刻度
        ystep = self._step_for(self._ymax - self._ymin, self.tick_count_y, self.tick_interval_y)
        for y in _ticks(self._ymin,self._ymax,ystep):
            py = self._y_to_px(y)
            if r.top() - 1 <= py <= r.bottom() + 1:
                if self.show_grid_y:
                    p.setPen(QPen(QColor(GRID), 1))
                    p.drawLine(QPointF(r.left(), py), QPointF(r.right(), py))
                p.setPen(QPen(QColor(BORDER_STRONG), self.tick_width))
                if self.tick_direction in ("out", "both"):
                    p.drawLine(QPointF(r.left() - self.tick_length, py), QPointF(r.left(), py))
                if self.tick_direction in ("in", "both"):
                    p.drawLine(QPointF(r.left(), py), QPointF(r.left() + self.tick_length, py))
                p.setPen(QColor(DIM))
                lbl = self._fmt_val(y, self.y_label_fmt)
                p.drawText(QRectF(0, py - 8, r.left() - 10, 16),
                           Qt.AlignRight | Qt.AlignVCenter, lbl)
            if self.show_minor_ticks:
                my = y + 0.5 * ystep
                if my < self._ymax:
                    mpy = self._y_to_px(my)
                    if r.top() <= mpy <= r.bottom():
                        p.setPen(QPen(QColor(BORDER_STRONG), max(0.5, self.tick_width * 0.8)))
                        mlen = self.tick_length * 0.55
                        if self.tick_direction in ("out", "both"):
                            p.drawLine(QPointF(r.left() - mlen, mpy), QPointF(r.left(), mpy))
                        if self.tick_direction in ("in", "both"):
                            p.drawLine(QPointF(r.left(), mpy), QPointF(r.left() + mlen, mpy))

        xstep = self._step_for(self._xmax - self._xmin, self.tick_count_x, self.tick_interval_x)
        xfmt = self.x_label_fmt
        if self._nmr and xfmt == "%.4g":
            precision = max(0, min(16, math.ceil(-math.log10(xstep))))
            if round(xstep, precision) != xstep and precision < 16:
                precision += 1
            xfmt = f"%.{precision}f"
            max_chars = max(len(xfmt%self._xmin), len(xfmt%self._xmax))
            step_min=(self._xmax-self._xmin)*max(60,9*max_chars)/max(1,r.width())
            if xstep<step_min:
                xstep=_nice_step(self._xmax-self._xmin,max(1,int(r.width()/(9*max_chars))))
        for x in _ticks(self._xmin,self._xmax,xstep):
            px = self._x_to_px(x)
            if r.left() - 1 <= px <= r.right() + 1:
                if self.show_grid_x:
                    p.setPen(QPen(QColor(GRID), 1))
                    p.drawLine(QPointF(px, r.top()), QPointF(px, r.bottom()))
                p.setPen(QPen(QColor(BORDER_STRONG), self.tick_width))
                if self.tick_direction in ("out", "both"):
                    p.drawLine(QPointF(px, r.bottom()), QPointF(px, r.bottom() + self.tick_length))
                if self.tick_direction in ("in", "both"):
                    p.drawLine(QPointF(px, r.bottom() - self.tick_length), QPointF(px, r.bottom()))
                p.setPen(QColor(DIM))
                lw=max(60.,p.fontMetrics().horizontalAdvance(self._fmt_val(x,xfmt))+5.)
                p.drawText(QRectF(min(max(px-lw*.5,0.),self.width()-lw), r.bottom() + 6, lw, 16),
                           Qt.AlignHCenter | Qt.AlignTop, self._fmt_val(x, xfmt))
            if self.show_minor_ticks:
                mx = x + 0.5 * xstep
                if mx < self._xmax:
                    mpx = self._x_to_px(mx)
                    if r.left() <= mpx <= r.right():
                        p.setPen(QPen(QColor(BORDER_STRONG), max(0.5, self.tick_width * 0.8)))
                        mlen = self.tick_length * 0.55
                        if self.tick_direction in ("out", "both"):
                            p.drawLine(QPointF(mpx, r.bottom()), QPointF(mpx, r.bottom() + mlen))
                        if self.tick_direction in ("in", "both"):
                            p.drawLine(QPointF(mpx, r.bottom() - mlen), QPointF(mpx, r.bottom()))

        # 轴框 + 裁剪绘图区域
        p.setPen(QPen(QColor(BORDER_STRONG), self.axis_width))
        p.drawRect(r)

        p.save()
        p.setClipRect(r)
        baseline = 100.0 if self.y_mode == "transmittance" else self._ymin if self.width_unit else 0.
        # 带负峰光谱（ECD / VCD）绘制清晰的 y=0 零基线
        if self.y_mode != "transmittance" and self._ymin < 0.0 < self._ymax:
            py0 = self._y_to_px(0.0)
            p.setPen(QPen(QColor(BORDER_STRONG), 1.0, Qt.DashLine))
            p.drawLine(QPointF(r.left(), py0), QPointF(r.right(), py0))
        vis_peaks: list[tuple[float, float, float]] = []
        strokes = []
        baseline_y = self._y_to_px(baseline)
        for x, raw_y in self.peaks if self._trace is None else ():
            sx = x + self.stokes_shift_nm
            if self._xmin <= sx <= self._xmax:
                dy = self._peak_display_y(raw_y, ref_max)
                pixel = self._x_to_px(sx)
                strokes.append(QLineF(pixel, baseline_y, pixel, self._y_to_px(dy)))
                if self.show_peak_labels and self.assignment_mask is None:
                    vis_peaks.append((sx, raw_y, dy))
        if strokes:
            p.setPen(QPen(QColor(self.stick_color), self.stick_width))
            p.drawLines(strokes)

        # 叠加实验谱：按计算谱包络最大值归一化，灰色虚线
        if self.overlay is not None and len(self.overlay[0]) > 1:
            ox, oy = np.asarray(self.overlay[0], dtype=float), np.asarray(self.overlay[1], dtype=float)
            omax = float(np.max(np.abs(oy))) or 1.0
            cmax = ref_max if self._nmr else (float(np.max(np.abs(ys))) if len(ys) else 1.)
            # 识别实验数据是否为透过率（基线高、谷为吸收），透过率数据保持原样，不做反转
            is_t = bool(len(oy) > 2 and float(oy.min()) >= -1.0 and float(oy.max()) <= 101.0
                        and float(np.median(oy)) > 0.5 * float(oy.max()))
            t_pct = (oy * 100.0 if float(oy.max()) <= 1.5 else oy) if is_t else None
            if self.y_mode == "transmittance":
                oyd = t_pct if is_t else 100.0 - (np.abs(oy) / omax) * 90.0
            elif is_t and not self.display_unit and not self._nmr:
                depth = np.clip(100.0 - t_pct, 0.0, None)
                oyd = depth / (float(depth.max()) or 1.0) * (cmax if cmax > 0 else 1.0)
            else:
                oyd = oy / omax * (cmax if cmax > 0 else 1.0)
            opath = QPainterPath()
            first = True
            for xv, yv in zip(ox, oyd):
                px, py = self._x_to_px(xv), self._y_to_px(yv)
                if first:
                    opath.moveTo(px, py)
                    first = False
                else:
                    opath.lineTo(px, py)
            p.setPen(QPen(QColor("#64748B"), 1.3, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawPath(opath)

        path = QPainterPath()
        if self.link_type == "step":
            prev_py = None
            for i, (x, y) in enumerate(zip(xs, ys)):
                px, py = self._x_to_px(x), self._y_to_px(y)
                if i == 0:
                    path.moveTo(px, py)
                else:
                    path.lineTo(px, prev_py)
                    path.lineTo(px, py)
                prev_py = py
        else:
            for i, (x, y) in enumerate(zip(xs, ys)):
                px, py = self._x_to_px(x), self._y_to_px(y)
                if i == 0:
                    path.moveTo(px, py)
                else:
                    path.lineTo(px, py)
        p.setPen(QPen(QColor(self.curve_color), self.curve_width))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        # 主要峰位数值标注（最多标出前 8 个最显著峰且防水平重叠）
        self._drawn_labels = []
        if self.assignment_mask is not None:
            if self.label_assigned:
                self._drawn_labels = peak_labels.draw(self, p, r, xs, ys, ref_max)
        elif self.show_peak_labels and vis_peaks:
            ranked = sorted(vis_peaks, key=lambda it: abs(it[1]), reverse=True)[:12]
            placed_px: list[float] = []
            p.setPen(QColor(TXT))
            for sx, _ry, dy in ranked:
                ppx = self._x_to_px(sx)
                if any(abs(ppx - ox) < 38 for ox in placed_px):
                    continue
                placed_px.append(ppx)
                ppy = self._y_to_px(dy)
                off = 12 if self.y_mode == "transmittance" else -14
                p.drawText(QRectF(ppx - 26, ppy + off, 52, 14),
                           Qt.AlignCenter, f"{sx:.1f}")
                if len(placed_px) >= 8:
                    break
        p.restore()

        f2 = self.font()
        f2.setPixelSize(12)
        p.setFont(f2)
        p.setPen(QColor(DIM))
        p.drawText(QRectF(r.left(), r.bottom() + 26, r.width(), 18),
                   Qt.AlignHCenter | Qt.AlignTop, self.xlabel)
        if self.width_unit:
            self._draw_oscillator_axis(p,r)
        y_title = tr("透过率 / %T") if self.y_mode == "transmittance" else (self.ylabel or tr("相对强度 (a.u.)"))
        p.save()
        p.translate(16, r.center().y())
        p.rotate(-90)
        p.drawText(QRectF(-r.height() / 2, -8, r.height(), 16),
                   Qt.AlignCenter, y_title)
        p.restore()

        if not getattr(self,"_base_only",False):
            self._markers(p,r,ref_max)
        p.restore()

    def _draw_oscillator_axis(self,p,r):
        p.save()
        p.setPen(QPen(QColor(self.stick_color),self.axis_width))
        p.drawLine(r.topRight(),r.bottomRight())
        f = self.font()
        f.setPixelSize(11)
        p.setFont(f)
        step = _nice_step(self.stick_range,4)
        for i in range(min(10,int(self.stick_range/step)+1)):
            y = r.bottom()-r.height()*i*step/self.stick_range
            p.setPen(QColor(self.stick_color))
            p.drawLine(QPointF(r.right(),y),QPointF(r.right()+4,y))
            p.setPen(QColor(DIM))
            p.drawText(QRectF(r.right()+7,y-8,54,16),Qt.AlignLeft|Qt.AlignVCenter,f"{i*step:.3g}")
        p.translate(r.right()+61,r.center().y())
        p.rotate(-90)
        p.drawText(QRectF(-r.height()/2,-8,r.height(),16),Qt.AlignCenter,tr("振子强度（f）"))
        p.restore()

    def _markers(self,p,r,ref_max):
        if self._exporting:
            return
        if self.selected is not None and 0 <= self.selected < len(self.peaks):
            x, y = self.peaks[self.selected]
            px = self._x_to_px(x + self.stokes_shift_nm)
            baseline = 100. if self.y_mode == "transmittance" else self._ymin if self.width_unit else 0.
            tip = self._y_to_px(self._peak_display_y(y, ref_max))
            p.save()
            p.setClipRect(r)
            p.setPen(QPen(QColor(T.WARNING), self.stick_width + 1.2))
            p.drawLine(QPointF(px, self._y_to_px(baseline)), QPointF(px,tip))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.WARNING))
            p.drawEllipse(QPointF(px,tip),3.,3.)
            p.restore()
        if (self.assignment_mask is None and self.selected is not None
                and 0 <= self.selected < len(self.peaks) and self._hover != self.selected):
            x, raw_y = self.peaks[self.selected]
            dy = self._peak_display_y(raw_y, ref_max)
            self._draw_hover(p, x + self.stokes_shift_nm, raw_y, dy, r, index=self.selected, accent=True)
        if self._hover is not None and 0 <= self._hover < len(self.peaks):
            x, raw_y = self.peaks[self._hover]
            dy = self._peak_display_y(raw_y, ref_max)
            self._draw_hover(p, x + self.stokes_shift_nm, raw_y, dy, r, index=self._hover)

        if self._rect is not None:
            p.setPen(QPen(QColor(ACCENT), 1, Qt.DashLine))
            p.setBrush(QColor(37, 99, 235, 28))
            p.drawRect(self._rect)
    def paintEvent(self,event):
        from PySide6.QtGui import QPixmap
        from core.i18n import get_language
        dpr=self.devicePixelRatioF()
        key=(tuple(self.peaks),tuple(self.peak_labels),self.assignment_mask,self._exporting,self.size(),dpr,get_language(),self.font().toString(),
             self._xmin,self._xmax,self._ymin,self._ymax,id(self.overlay),self.stokes_shift_nm,
             tuple((k,v) for k,v in vars(self).items() if k != "selected" and not k.startswith("_")
                   and isinstance(v,(int,str,float,bool))))
        p=QPainter(self)
        if self.width()*self.height()*dpr**2>12000000:
            self.render_to_painter(p,QRectF(self.rect()))
        else:
            if key!=getattr(self,"_paint_key",None):
                pm=QPixmap(round(self.width()*dpr),round(self.height()*dpr))
                pm.setDevicePixelRatio(dpr)
                base=QPainter(pm)
                self._base_only=True
                try:
                    self.render_to_painter(base,QRectF(self.rect()))
                finally:
                    self._base_only=False
                    base.end()
                self._paint_key=key
                self._paint_cache=pm
            p.drawPixmap(0,0,self._paint_cache)
            if self.peaks:
                p.setRenderHint(QPainter.Antialiasing)
                self._markers(p,self._pr(),self._reference)
        p.end()

    def _draw_hover(self, p, x, raw_y, disp_y, r, index: int | None = None, accent: bool = False):
        f = self.font()
        f.setPointSize(8)
        p.setFont(f)
        fm = QFontMetrics(f)
        if self.y_mode == "transmittance":
            text = tr("{axis}: {x:.2f}\n透过率: {transmittance:.1f} %T\n原始强度: {intensity:.4g}",
                      axis=self.xlabel, x=x, transmittance=disp_y, intensity=raw_y)
        elif self._nmr:
            text = f"{self._source_spec['coordinate']}  {x:.6f} ppm\n{tr('相对权重')}  {raw_y:.6g}"
        elif self.width_unit:
            text = f"{self.xlabel}  {x:.6g}\nf  {raw_y:.6g}"
        else:
            text = tr("{axis}: {x:.2f}\n强度: {intensity:.4g}", axis=self.xlabel, x=x, intensity=raw_y)
        if index is not None and 0 <= index < len(self.peak_labels) and self.peak_labels[index]:
            text = f"{self.peak_labels[index]}\n{text}"
        lines = text.split("\n")
        if self._nmr:
            lines = [fm.elidedText(line, Qt.ElideRight, max(40, int(r.width())-18)) for line in lines]
        w = max(fm.horizontalAdvance(s) for s in lines) + 16
        h = fm.height() * len(lines) + 10
        bx = self._x_to_px(x) + 12
        by = self._y_to_px(disp_y) - h - 8
        if bx + w > r.right():
            bx = self._x_to_px(x) - w - 12
        if by < r.top():
            by = self._y_to_px(disp_y) + 12
        if self._nmr:
            bx = max(r.left()+1, min(bx, r.right()-w-1))
            by = max(r.top()+1, min(by, r.bottom()-h-1))
        box = QRectF(bx, by, w, h)
        p.setPen(QPen(QColor("#F97316") if accent else QColor(BORDER), 1.2 if accent else 1))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(box, 3, 3)
        p.setPen(QColor(TXT))
        for k, s in enumerate(lines):
            p.drawText(QRectF(box.left() + 8, box.top() + 5 + k * fm.height(),
                              box.width() - 16, fm.height()),
                       Qt.AlignLeft | Qt.AlignVCenter, s)

    # ------------------------------------------------------------ 交互

    def mousePressEvent(self, e):
        if self._nmr:
            return self._nmr_press(e)
        pos = e.position()
        if e.button() == Qt.LeftButton:
            self._drag = "box"
            self._press = pos
            self._rect = QRectF(pos, pos)
        elif e.button() == Qt.MiddleButton:
            self._drag = "pan"
            self._press = pos
        elif e.button() == Qt.RightButton:
            from display.plot_menu import reset_at
            reset_at(self,pos,self._pr(),self._reset_axes,self.zoom_out if self._views else None)

    def mouseMoveEvent(self, e):
        if self._nmr and self._press is not None:
            return self._nmr_move(e.position())
        pos = e.position()
        if self._drag == "box" and self._press is not None:
            self._rect = QRectF(self._press, pos).normalized()
            self.update()
        elif self._drag == "pan" and self._press is not None:
            dx = pos.x() - self._press.x()
            r = self._pr()
            span = self._xmax - self._xmin
            delta = dx / r.width() * span * (1 if self.invert_x else -1)
            self._xmin,self._xmax = self._x_view(self._xmin+delta,self._xmax+delta)
            self._press = pos
            self.update()
        else:
            hit = self._nearest(pos)
            if hit != self._hover:
                self._hover = hit
                self.update()

    def mouseReleaseEvent(self, e):
        if self._nmr:
            return self._nmr_release(e)
        if self._drag == "box" and self._rect is not None:
            if self._rect.width() > 4 and self._rect.height() > 4:
                self.zoom_box(self._rect)
            else:
                self._rect = None
                hit = self._stick_at(e.position())
                if hit is not None:
                    self.select_peak(hit, emit=True, ensure_visible=False)
                self.update()
        self._drag = None
        self._press = None

    def sync_annotations(self):
        """Share new evidence with an open copy of this same spectrum only."""
        for window in self._popout_windows:
            clone = window.centralWidget()
            if (clone is not None
                    and getattr(clone, "_source_spec", None) is getattr(self, "_source_spec", None)):
                if (clone.peaks != self.peaks or clone._trace is not self._trace
                        or clone.stokes_shift_nm != self.stokes_shift_nm
                        or self._nmr and clone._nmr_widths != self._nmr_widths):
                    clone._shift_nm = self.stokes_shift_nm
                    clone.set_data(self.peaks, self.xlabel, self.fwhm, self.y_mode, invert_x=self.invert_x,
                                   trace=self._trace, width_unit=self.width_unit,
                                   display_unit=self.display_unit, ylabel=self.ylabel)
                clone.xlabel, clone.ylabel = self.xlabel, self.ylabel
                if self._nmr:
                    window.setWindowTitle(tr("光谱图表 — {axis}", axis=self.xlabel))
                clone.assignment_mask = self.assignment_mask
                clone.label_assigned = self.label_assigned
                clone.peak_labels = self.peak_labels.copy()
                clone.update()

    def popout_window(self) -> QMainWindow:
        win = QMainWindow(self.window())
        win.setWindowTitle(tr("光谱图表 — {axis}", axis=self.xlabel))
        win.resize(900, 560)
        win.setAttribute(Qt.WA_DeleteOnClose, True)
        clone = SpectrumPlot(win)
        clone._is_popout = True
        clone._source_spec = getattr(self, "_source_spec", None)
        if self._nmr:
            def picked(index):
                host = self.window()
                if self._source_spec is not clone._source_spec and hasattr(host, "specs"):
                    key = next((k for k,v in host.specs.items() if v is clone._source_spec), None)
                    if key is not None:
                        host.combo.setCurrentIndex(host.combo.findData(key, Qt.UserRole+1))
                if self._source_spec is clone._source_spec:
                    self.select_peak(index, emit=True)
            clone.peakClicked.connect(picked)
        clone.setToolTip(tr("独立放大的计算光谱"))
        for attr in ("axis_width", "curve_width", "stick_width", "tick_count_x", "tick_count_y",
                     "tick_interval_x", "tick_interval_y", "tick_direction", "tick_length",
                     "tick_width", "link_type", "show_grid_x", "show_grid_y",
                     "x_label_fmt", "y_label_fmt", "stokes_shift_nm", "shape", "invert_x",
                     "show_peak_labels", "font_size", "curve_color", "stick_color", "plot_title",
                     "show_minor_ticks", "overlay", "area_kernel", "normalize_curve"):
            setattr(clone, attr, getattr(self, attr))
        clone.set_data(self.peaks, xlabel=self.xlabel, fwhm=self.fwhm, y_mode=self.y_mode,
                       width_unit=self.width_unit,display_unit=self.display_unit,ylabel=self.ylabel,trace=self._trace)
        clone._set_view(self._xmin,self._xmax,self._ymin,self._ymax)
        win.setCentralWidget(clone)
        self._popout_windows.append(win)
        self.sync_annotations()
        win.destroyed.connect(
            lambda *_: self._popout_windows.remove(win) if win in self._popout_windows else None
        )
        win.show()
        win.raise_()
        return win

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            if not self._nmr and not getattr(self, "_is_popout", False) and self.peaks:
                self.popout_window()
                return
            self._drag = self._press = self._rect = None
            self._views.clear()
            self._reset_view()
            self.update()

    def leaveEvent(self, e):
        if self._hover is not None:
            self._hover = None
            self.update()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if not dy:
            e.ignore()
            return
        factor = 0.85 if dy > 0 else 1.0 / 0.85
        if self._nmr:
            self._nmr_wheel(e.position(), factor)
            e.accept()
            return
        cx = self._px_to_x(e.position().x())
        span = self._xmax - self._xmin
        new_span = span * factor
        left = cx - (cx - self._xmin) * factor
        self._xmin,self._xmax = self._x_view(left,left+new_span)
        e.accept()
        self.update()

    def set_fwhm(self, v: float):
        self.fwhm = float(v)
        if not self._views:
            self._reset_view()
        self.update()

    def set_shape(self, s: str):
        self.shape = s
        if not self._views:
            self._reset_view()
        self.update()

    # ------------------------------------------------------------ Origin 式外观

    def set_axis_width(self, v: float):
        self.axis_width = float(v)
        self.update()

    def set_curve_width(self, v: float):
        self.curve_width = float(v)
        self.update()

    def set_stick_width(self, v: float):
        self.stick_width = float(v)
        self.update()

    def set_tick_count(self, x: int, y: int):
        self.tick_count_x = int(x)
        self.tick_count_y = int(y)
        self.update()

    def set_tick_interval(self, x: float, y: float):
        self.tick_interval_x = float(x)
        self.tick_interval_y = float(y)
        self.update()

    def set_tick_style(self, direction: str, length: float, width: float):
        self.tick_direction = direction
        self.tick_length = float(length)
        self.tick_width = float(width)
        self.update()

    def set_link_type(self, t: str):
        self.link_type = t
        self.update()

    def set_range(self, xmin, xmax, ymin, ymax):
        """手动锁定显示范围（Origin 式「修改显示范围」）。"""
        self._views.clear()
        self._set_view(xmin, xmax, ymin, ymax)
        self.update()

    def auto_range(self):
        self._views.clear()
        self._reset_view()
        self.update()

    def _step_for(self, span: float, count: int, interval: float) -> float:
        if interval and interval > 0 and span / interval <= 1000:
            return interval
        if count and count > 1:
            return _nice_step(span, count)
        return _nice_step(span, 5)


def axis_label(value,step):
    if step<=0:
        return f"{value:g}"
    decimals=max(1,math.ceil(-math.log10(step)))
    if not math.isclose(step*10**min(decimals,15),round(step*10**min(decimals,15)),abs_tol=1.e-8):
        decimals+=1
    return f"{value:.{decimals}f}" if decimals<=14 else f"{value:.17g}"


class NMR2DPlot(QWidget):
    """二维核磁共振相关谱图（COSY / HSQC / J 耦合交叉峰等高线图，支持高 ppm 在左/上反转与真矢量导出）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(340)
        self.cross_peaks: list[dict] = []
        self.xlabel = tr("F2 化学位移 δ (ppm)")
        self.ylabel = tr("F1 化学位移 δ (ppm)")
        self.invert_axes = True
        self._xmin, self._xmax, self._ymin, self._ymax = 0.0, 10.0, 0.0, 10.0
        self._views: list[tuple[float, float, float, float]] = []
        self._rect: QRectF | None = None
        self._press = None
        self._hover: int | None = None
        self.setToolTip(tr("二维 NMR 交叉峰相关谱"))

    def set_cross_peaks(self, peaks: list[dict], xlabel: str = "F2 δ (ppm)", ylabel: str = "F1 δ (ppm)"):
        self.cross_peaks = [pk for pk in peaks or [] if pk.get("intensity",0)>0]
        self._hover = None
        self.xlabel = xlabel
        self.ylabel = ylabel
        self._views.clear()
        self._reset_view()
        self.update()

    def _reset_view(self):
        if not self.cross_peaks:
            self._xmin, self._xmax, self._ymin, self._ymax = 0.0, 10.0, 0.0, 10.0
            return
        xs = [float(p["f2"]) for p in self.cross_peaks]
        ys = [float(p["f1"]) for p in self.cross_peaks]
        lo_x, hi_x = min(xs), max(xs)
        lo_y, hi_y = min(ys), max(ys)
        px = max(0.8, (hi_x - lo_x) * 0.12)
        py = max(0.8, (hi_y - lo_y) * 0.12)
        self._xmin, self._xmax = lo_x - px, hi_x + px
        self._ymin, self._ymax = lo_y - py, hi_y + py
        axes = getattr(self, "axes", [])
        # Keep every cross peak in view even when a nucleus lies outside 1–11.
        if len(axes) == 2:
            for index, (name, coordinate) in enumerate(axes):
                if coordinate == "δ" and name in ("H", "1H", "¹H"):
                    if index:
                        self._xmin, self._xmax = min(1.0, lo_x), max(11.0, hi_x)
                    else:
                        self._ymin,self._ymax=min(1.,lo_y),max(11.,hi_y)

        self._default_extent=(self._xmin,self._xmax,self._ymin,self._ymax)

    def _pr(self) -> QRectF:
        return QRectF(68, 22, max(60.0, self.width() - 94), max(60.0, self.height() - 68))

    def _x_to_px(self, x: float) -> float:
        r = self._pr()
        if self.invert_axes:
            return r.right() - (x - self._xmin) / (self._xmax - self._xmin) * r.width()
        return r.left() + (x - self._xmin) / (self._xmax - self._xmin) * r.width()

    def _y_to_px(self, y: float) -> float:
        r = self._pr()
        if self.invert_axes:
            return r.bottom() - (y - self._ymin) / (self._ymax - self._ymin) * r.height()
        return r.top() + (y - self._ymin) / (self._ymax - self._ymin) * r.height()

    def _px_to_x(self, px: float) -> float:
        r = self._pr()
        frac = (px - r.left()) / max(1e-9, r.width())
        return (self._xmax - frac * (self._xmax - self._xmin)) if self.invert_axes else (self._xmin + frac * (self._xmax - self._xmin))

    def _px_to_y(self, py: float) -> float:
        r = self._pr()
        frac = (r.bottom() - py) / max(1e-9, r.height())
        return (self._ymin + frac * (self._ymax - self._ymin)) if self.invert_axes else (self._ymax - frac * (self._ymax - self._ymin))

    def render_to_painter(self, p: QPainter, bounds: QRectF):
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(bounds, QColor("#FFFFFF"))
        r = self._pr()
        f = self.font()
        f.setPointSize(8)
        p.setFont(f)

        # 网格与刻度
        xs = _nice_step(self._xmax - self._xmin, min(8,max(2,int(r.width()//92))))
        for x in _ticks(self._xmin,self._xmax,xs):
            px = self._x_to_px(x)
            if r.left() <= px <= r.right():
                p.setPen(QPen(QColor(GRID), 1))
                p.drawLine(QPointF(px, r.top()), QPointF(px, r.bottom()))
                p.setPen(QColor(DIM))
                p.drawText(QRectF(px - 44, r.bottom() + 4, 88, 18), Qt.AlignHCenter | Qt.AlignTop, axis_label(x,xs))

        ys = _nice_step(self._ymax - self._ymin, 6)
        for y in _ticks(self._ymin,self._ymax,ys):
            py = self._y_to_px(y)
            if r.top() <= py <= r.bottom():
                p.setPen(QPen(QColor(GRID), 1))
                p.drawLine(QPointF(r.left(), py), QPointF(r.right(), py))
                p.setPen(QColor(DIM))
                p.drawText(QRectF(0, py - 8, r.left() - 8, 16), Qt.AlignRight | Qt.AlignVCenter, axis_label(y,ys))

        p.setPen(QPen(QColor(BORDER_STRONG), 1.2))
        p.drawRect(r)

        p.save()
        p.setClipRect(r)
        # 对角线参考虚线
        lo_d = max(self._xmin, self._ymin)
        hi_d = min(self._xmax, self._ymax)
        if hi_d > lo_d and self.xlabel[2:]==self.ylabel[2:]:
            p.setPen(QPen(QColor("#CBD5E1"), 1.0, Qt.DashLine))
            p.drawLine(QPointF(self._x_to_px(lo_d), self._y_to_px(lo_d)),
                       QPointF(self._x_to_px(hi_d), self._y_to_px(hi_d)))

        max_i = max((float(pk.get("intensity", 1.0)) for pk in self.cross_peaks), default=1.0) or 1.0
        for idx, pk in enumerate(self.cross_peaks):
            cx, cy = self._x_to_px(float(pk["f2"])), self._y_to_px(float(pk["f1"]))
            ratio = max(0.,float(pk["intensity"])/max_i)
            # Marker area is proportional to |J|. Sign is retained independently.
            rad = 11.*math.sqrt(ratio)
            color = QColor(T.ACCENT if pk.get("j_hz",0.)>=0 else T.ORANGE_ACCENT)
            p.setPen(QPen(color,1. if idx!=self._hover else 2.))
            color.setAlpha(95)
            p.setBrush(color)
            p.drawEllipse(QPointF(cx,cy),rad,rad)
        p.restore()

        p.setPen(QColor(DIM))
        p.drawText(QRectF(r.left(), r.bottom() + 24, r.width(), 18), Qt.AlignCenter, self.xlabel)
        p.save()
        p.translate(16, r.center().y())
        p.rotate(-90)
        p.drawText(QRectF(-r.height() / 2, -8, r.height(), 16), Qt.AlignCenter, self.ylabel)
        p.restore()

        if self._hover is not None and 0 <= self._hover < len(self.cross_peaks):
            pk = self.cross_peaks[self._hover]
            txt = f"F2 {pk['f2']:.2f} · F1 {pk['f1']:.2f} ppm · {pk.get('label', '')}"
            p.setPen(QColor(TXT))
            p.drawText(QRectF(r.left() + 8, r.top() + 6, r.width() - 16, 18), Qt.AlignLeft, txt)

        if self._rect is not None:
            p.setPen(QPen(QColor(ACCENT), 1, Qt.DashLine))
            p.setBrush(QColor(37, 99, 235, 28))
            p.drawRect(self._rect)
        p.restore()

    def paintEvent(self, _e):
        p = QPainter(self)
        self.render_to_painter(p, QRectF(self.rect()))
        p.end()

    def _reset_axes(self):
        self._press=self._rect=self._hover=None
        self._views.clear()
        self._reset_view()
        self.update()

    def _previous(self):
        if self._views:
            self._xmin,self._xmax,self._ymin,self._ymax=self._views.pop()
            self.update()

    def mouseDoubleClickEvent(self,e):
        if e.button()==Qt.LeftButton:
            self._reset_axes()

    def wheelEvent(self,e):
        if not self._pr().contains(e.position()) or not e.angleDelta().y():
            e.ignore()
            return
        factor=.85 if e.angleDelta().y()>0 else 1/.85
        if not hasattr(self,"_default_extent"):
            return
        for attr,anchor,bounds in (("x",self._px_to_x(e.position().x()),self._default_extent[:2]),
                                   ("y",self._px_to_y(e.position().y()),self._default_extent[2:])):
            lo,hi=getattr(self,"_"+attr+"min"),getattr(self,"_"+attr+"max")
            a,b=nmr_lines.clamp(anchor+(lo-anchor)*factor,anchor+(hi-anchor)*factor,nmr_lines.bounds(bounds,[],0))
            if b-a>=math.ulp(anchor)*4:
                setattr(self,"_"+attr+"min",a)
                setattr(self,"_"+attr+"max",b)
        self.update()
        e.accept()

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            from display.plot_menu import reset_at
            reset_at(self,e.position(),self._pr(),self._reset_axes,self._previous if self._views else None)
        elif e.button()==Qt.LeftButton and self._pr().contains(e.position()):
            self._press = e.position()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._press is not None:
            self._rect = QRectF(self._press, pos).normalized()
            self.update()
            return
        best, bestd = None, 18.0 ** 2
        for i, pk in enumerate(self.cross_peaks):
            dx = self._x_to_px(float(pk["f2"])) - pos.x()
            dy = self._y_to_px(float(pk["f1"])) - pos.y()
            d2 = dx * dx + dy * dy
            if d2 <= bestd:
                best, bestd = i, d2
        if best != self._hover:
            self._hover = best
            self.update()

    def mouseReleaseEvent(self, e):
        if self._press is not None:
            self._rect=QRectF(self._press,e.position()).normalized().intersected(self._pr())
        if e.button() == Qt.LeftButton and self._rect is not None and self._rect.width() > 8 and self._rect.height() > 8 :
            self._views.append((self._xmin, self._xmax, self._ymin, self._ymax))
            x1, x2 = sorted((self._px_to_x(self._rect.left()), self._px_to_x(self._rect.right())))
            y1, y2 = sorted((self._px_to_y(self._rect.bottom()), self._px_to_y(self._rect.top())))
            if x2>x1 and y2>y1:
                self._xmin, self._xmax, self._ymin, self._ymax = x1, x2, y1, y2
            else:
                self._views.pop()
        self._press = None
        self._rect = None
        self.update()


class SpectrumWindow(NmrControls, sampled.SampleControls, LineControls, QMainWindow):
    """全谱种光谱窗口：下拉框列出全部谱种（未计算的置灰并提示获取方法），右侧峰列表；
    单击谱线 / 峰列表选中谱线，振动谱的选择与振动分析双向联动。"""

    curveLoaded = Signal(object)
    nmrChanged = Signal(str, object)
    nmrPartnerRequested = Signal()
    peakActivated = Signal(str, object)
    calcInputRequested = Signal(str)   # (谱种, 谱线归属：振动模式号 / 激发态 / 原子序号)

    def __init__(self, specs: dict, parent=None, start: str | None = None):
        super().__init__(parent)
        self.specs = specs      # {name: {"peaks":[(x,y)], "ids":[...], "xlabel":str}}
        self._freq_scale = 1.0
        self._suspend_link = False
        self._overlays: dict = {}
        self._overlay_units = {}
        self._build_ui()
        from core.i18n import attach_retranslator
        attach_retranslator(self)
        if specs:
            names = [self.combo.itemData(i, Qt.UserRole + 1) for i in range(self.combo.count())]
            idx = next((i for i, n in enumerate(names) if n in specs), 0)
            if start is not None:
                for i, name in enumerate(names):
                    if name in specs and (name.upper() == start.upper() or name.upper().startswith(start.upper())):
                        idx = i
                        break
            self.combo.setCurrentIndex(idx)
            self._on_switch(idx)

    def _build_ui(self):
        self.setWindowTitle(tr("光谱图"))
        self.resize(1200, 692)
        self.setMinimumWidth(584)
        cw = QWidget()
        self.setCentralWidget(cw)
        root = QVBoxLayout(cw)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        self.plot = SpectrumPlot()
        self.plot.peakClicked.connect(self._on_plot_peak)
        self.plot.shiftChanged.connect(self._shift_changed)
        self.plot.selectionCleared.connect(self._clear_table_selection)
        self.plot_2d = NMR2DPlot()
        self.plot_stack = QStackedWidget()
        self.plot_stack.addWidget(self.plot)
        self.plot_stack.addWidget(self.plot_2d)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.spectrum_label = lab = QLabel(tr("谱种"))
        lab.setStyleSheet(f"color:{TXT}; font-size:12px;")
        bar.addWidget(lab)
        self.combo = QComboBox()
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumWidth(128)
        # A missing item is actionable only on an explicit user activation.
        model = self.combo.model()
        for name in ALL_SPECTRUM_TYPES:
            available = name in self.specs
            label = self._label(name)
            self.combo.addItem(label if available else label + tr("（未计算）"))
            row = self.combo.count() - 1
            self.combo.setItemData(row, name, Qt.UserRole + 1)
            self.combo.setItemData(row, available, Qt.UserRole + 2)
            if not available:
                item = model.item(row)
                item.setToolTip(tr("本次计算无相关数据"))
                self.combo.setItemData(row, QColor(FAINT), Qt.ForegroundRole)
            else:
                count = len(self.specs[name].get("peaks") or [])
                self.combo.setItemData(row, tr("{name}：{count} 条谱线", name=label, count=count),
                                       Qt.ToolTipRole)
        for name in self.specs:
            if name not in ALL_SPECTRUM_TYPES:
                self.combo.addItem(self._label(name))
                self.combo.setItemData(self.combo.count() - 1, name, Qt.UserRole + 1)
        self.combo.currentIndexChanged.connect(self._on_switch)
        bar.addWidget(self.combo)

        self.allow_calc_input=True
        self.combo.activated.connect(self._offer_missing)

        bar.addStretch(1)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        ordinate, shape, width = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        for pair in (ordinate, shape, width):
            pair.setSpacing(8)
            pair.setAlignment(Qt.AlignLeft)
            controls.addLayout(pair)
        # IR-only ordinate controls. Normalized harmonic intensities do not
        # predict a sample's absolute optical transmission.

        self.lab_ir_mode = QLabel(tr("纵轴"))
        self.lab_ir_mode.setStyleSheet(f"color:{TXT}; font-size:12px;")
        ordinate.addWidget(self.lab_ir_mode)
        self.ir_mode = QComboBox()
        self.ir_mode.addItem(tr("吸光度"), "absorbance")
        self.ir_mode.addItem(tr("透过率"), "transmittance")
        self.ir_mode.setCurrentIndex(self.ir_mode.findData("transmittance"))
        self.ir_mode.setToolTip(tr("模拟透过率按全谱最大吸光度归一化，未使用实验浓度和光程。"))
        self.ir_mode.currentIndexChanged.connect(
            lambda _i: self.plot.set_y_mode(self.ir_mode.currentData()) if self.current_spec_name().upper().startswith("IR") else None)
        ordinate.addWidget(self.ir_mode)

        self.shape_label = lab2 = QLabel(tr("线型"))
        lab2.setStyleSheet(f"color:{TXT}; font-size:12px;")
        shape.addWidget(lab2)
        self.shape = QComboBox()
        self.shape.addItem(tr("洛伦兹"), "lorentzian")
        self.shape.addItem(tr("高斯"), "gaussian")
        shape.addWidget(self.shape)
        self.fwhm_label = QLabel()
        self.fwhm_label.setStyleSheet(f"color:{TXT}; font-size:12px;")
        width.addWidget(self.fwhm_label)
        right = self._add_line_controls(width)
        self._profile_fields = (
            (self.lab_ir_mode, self.ir_mode),
            (self.shape_label, self.shape),
            (self.fwhm_label, self.fwhm, self.width_axis),
        )
        actions = QHBoxLayout()
        data_actions, plot_actions = QHBoxLayout(), QHBoxLayout()
        actions.addLayout(data_actions)
        actions.addLayout(plot_actions)
        self._action_groups = (actions, data_actions, plot_actions)

        self.lbl_scale = QLabel("")
        self.lbl_scale.setStyleSheet(f"color:{DIM}; font-size:11px;")
        controls.addStretch(1)

        btn_reset = QPushButton(tr("复位视图"))
        btn_reset.clicked.connect(self._reset_view)
        right.addWidget(btn_reset)
        self.reset_view_button = btn_reset
        self.btn_overlay = QPushButton(tr("叠加实验谱…"))
        self.btn_overlay.setToolTip(tr("导入两列数据（x, 强度）的实验光谱，与计算谱叠加对比"))
        self.btn_overlay.clicked.connect(self._load_overlay)
        data_actions.addWidget(self.btn_overlay)
        self.btn_data = QPushButton(tr("导出数据"))
        self.btn_data.clicked.connect(self._export_data)
        self._data_menu = QMenu(self.btn_data)
        self._data_menu.addAction(tr("当前谱图数据…"), self._export_data)
        self._data_menu.addAction(tr("峰表与归属…"), self._export_assignments)
        data_actions.addWidget(self.btn_data)
        self.btn_img = btn_img = QPushButton(tr("导出图像…"))
        btn_img.setToolTip(tr("导出图像…"))
        btn_img.clicked.connect(self._export_image)
        plot_actions.addWidget(btn_img)
        self.btn_style = btn_style = QPushButton(tr("绘图设置"))
        btn_style.clicked.connect(self._open_style_dialog)
        plot_actions.addWidget(btn_style)
        self._optical_menu = QMenu(self.btn_data)
        self._optical_menu.addAction(tr("导出展宽曲线…"),self._export_data)
        self._optical_menu.addAction(tr("导出跃迁与振子强度…"),lambda *_: self._export_data(sticks=True))
        self._wrapped_bars = []
        for left,extra in ((bar,actions),(controls,right)):
            strip = QHBoxLayout()
            strip.addLayout(left,1)
            strip.addLayout(extra)
            root.addLayout(strip)
            self._wrapped_bars.append((strip,left,extra))

        self._build_sample_controls(root)
        self._build_nmr_controls(root)
        extra_width = QHBoxLayout()
        extra_width.setAlignment(Qt.AlignLeft)
        extra_width.addWidget(self.nmr_gauss_label)
        extra_width.addWidget(self.nmr_gauss)
        controls.insertLayout(controls.count()-1, extra_width)
        self._profile_fields += ((self.nmr_gauss_label, self.nmr_gauss),)
        self._hint = hint = QLabel(tr("单击选峰 · 左拖框选 · 中键平移 · 滚轮缩放 · 图外右击复位 · 双击放大图"))
        hint.setStyleSheet(f"color:{FAINT}; font-size:10px;")
        hint.setWordWrap(True)
        hint_row = QHBoxLayout()
        hint_row.addWidget(hint, 1)
        hint_row.addWidget(self.lbl_scale)
        root.addLayout(hint_row)

        # 右侧峰列表：与谱图选中状态同步
        self.peak_list = PeakList(self.plot, self)
        self.peak_table = self.peak_list.table
        self.peak_table.currentCellChanged.connect(self._on_table_row)
        self.peak_table.cellClicked.connect(self._reveal_nmr_peak)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.plot_stack)
        self.split.addWidget(self.peak_list)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self._manual_peak_width = {}
        self.split.splitterMoved.connect(self._remember_peak_width)
        root.addWidget(self.split, 1)
        self._fit_controls()
        self.statusBar()

    def _fit_controls(self):
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox

        for combo in (self.shape, self.ir_mode, self.combo):
            combo.ensurePolished()
            option = QStyleOptionComboBox()
            combo.initStyleOption(option)
            field = combo.style().subControlRect(
                QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo
            )
            # The style sheet reserves space for both padding and the arrow.
            # Measure their real footprint so the NMR nucleus remains visible.
            chrome = max(0, option.rect.width() - field.width()) + 8
            widths = [combo.fontMetrics().horizontalAdvance(combo.itemText(i))
                      for i in range(combo.count())]
            available = [width for i, width in enumerate(widths)
                         if combo.itemData(i, Qt.UserRole+2) is not False]
            minimum = max(available, default=72) + chrome
            combo.setMinimumWidth(max(110 if combo is self.combo else 82, minimum))
            combo.view().setMinimumWidth(max(widths, default=104) + 52)

    # ── 谱线选择与联动 ──────────────────────────────────────────────────
    def closeEvent(self, event):
        self._cancel_nmr()
        self.peak_list.cancel()
        super().closeEvent(event)

    def on_language_changed(self) -> None:
        """语言切换：重设谱种下拉的显示文本（数据键不变）并刷新当前谱的轴标签与谱线表。"""
        self._line_labels()
        self._nmr_titles()
        self._sample_titles()
        self.spectrum_label.setText(tr("谱种"))
        from .nmr import retranslate_axes
        for spec in self.specs.values():
            if spec.get("nmr"):
                retranslate_axes(spec)
        self.reset_view_button.setText(tr("复位视图"))
        self.btn_data.setText(tr("导出数据"))
        self.btn_img.setText(tr("导出图像…"))
        self.btn_img.setToolTip(self.btn_img.text())
        self.btn_style.setText(tr("绘图设置"))
        self._optical_menu.actions()[0].setText(tr("导出展宽曲线…"))
        self._optical_menu.actions()[1].setText(tr("导出跃迁与振子强度…"))
        for row in range(self.combo.count()):
            name = self.combo.itemData(row, Qt.UserRole + 1)
            if not name:
                continue
            label = self._label(name)
            available = self.combo.itemData(row, Qt.UserRole + 2)
            self.combo.setItemText(row, label if available in (None, True) else label + tr("（未计算）"))
            if available is True:
                count = len(self.specs[name].get("peaks") or [])
                tip = tr("{name}：{count} 条谱线", name=label, count=count)
            elif available is False:
                tip = tr("本次计算无相关数据")
            else:
                tip = label
            self.combo.setItemData(row, tip, Qt.ToolTipRole)
        self._fit_controls()
        # A language switch must not discard a zoomed region of the plot.
        limits = self.plot._xmin,self.plot._xmax,self.plot._ymin,self.plot._ymax
        history = self.plot._views.copy()
        corr=self.plot_2d
        limits2=(corr._xmin,corr._xmax,corr._ymin,corr._ymax)
        history2=corr._views.copy()
        self._on_switch(self.combo.currentIndex())
        self.plot._set_view(*limits)
        self.plot._views = history
        corr._xmin,corr._xmax,corr._ymin,corr._ymax=limits2
        corr._views=history2
        corr.update()

    def current_spec_name(self) -> str:
        return str(self.combo.currentData(Qt.UserRole + 1) or self.combo.currentText())

    def _ids(self) -> list:
        spec = self.specs.get(self.current_spec_name()) or {}
        return list(spec.get("ids") or [])

    def _label_for(self, spec: dict, pid) -> str:
        kind = spec.get("id_kind")
        if pid is None:
            return ""
        if kind == "mode":
            return tr("模式 {mode}", mode=pid)
        if kind == "state" and spec.get("optical"):
            return str(pid)
        if kind == "state":
            return tr("激发态 {state}", state=pid)
        if kind == "atom":
            if isinstance(pid, (tuple, list)):
                return tr("原子 {atom}", atom=", ".join(str(i+1) for i in pid))
            return tr("原子 {atom}", atom=int(pid) + 1)
        return str(pid)

    def _clear_table_selection(self) -> None:
        self.peak_list.select_source(-1)

    def _on_plot_peak(self, index: int) -> None:
        self.peak_list.select_source(index)
        if self.plot._nmr:
            self._highlight_nmr_copies(index)
        self._emit_peak(index)

    def _on_table_row(self, row: int, _c: int, _pr: int, _pc: int) -> None:
        source = self.peak_table.source_row(row)
        if 0 <= source < len(self.plot.peaks):
            self.plot.select_peak(source)
            if self.plot._nmr:
                self._highlight_nmr_copies(source)
            self._emit_peak(source)

    def _highlight_nmr_copies(self, index):
        for window in self.plot._popout_windows:
            clone = window.centralWidget()
            if clone is not None and clone._source_spec is self.plot._source_spec:
                clone.select_peak(index)

    def _reveal_nmr_peak(self, row, column):
        if self.plot._nmr:
            index = self.peak_table.source_row(row)
            if 0 <= index < len(self.plot.peaks):
                x = self.plot.peaks[index][0]
                if not self.plot._xmin <= x <= self.plot._xmax:
                    self.plot.select_peak(index, emit=True)

    def _emit_peak(self, index: int) -> None:
        ids = self._ids()
        if self._suspend_link or not (0 <= index < len(ids)):
            return
        self.peakActivated.emit(self.current_spec_name(), ids[index])

    def highlight_peak_id(self, pid, *, prefer_vibrational: bool = True) -> bool:
        """外部（如振动分析）选中某模式时同步高亮对应谱线；不再反向发出信号。"""
        name = self.current_spec_name()
        spec = self.specs.get(name) or {}
        if prefer_vibrational and not spec.get("vibrational"):
            return False
        ids = list(spec.get("ids") or [])
        if spec.get("nmr") and pid not in ids:
            pid = next((entry for entry in ids if isinstance(entry, tuple) and pid in entry), pid)
        if pid not in ids:
            self.plot.select_peak(None)
            self._clear_table_selection()
            return False
        index = ids.index(pid)
        self._suspend_link = True
        try:
            self.plot.select_peak(index)
            self.peak_list.select_source(index)
        finally:
            self._suspend_link = False
        return True

    def set_frequency_scale(self, factor: float) -> None:
        """振动谱（IR / Raman / VCD）的谐振频率校正因子，与振动分析面板保持一致。"""
        factor = float(factor) if factor and factor > 0 else 1.0
        if abs(factor - self._freq_scale) < 1e-9:
            return
        self._freq_scale = factor
        keep = self.plot.selected
        self._on_switch(self.combo.currentIndex())
        if keep is not None:
            self.plot.select_peak(keep)

    def _load_overlay(self) -> None:
        if self.current_spec_name() in self._overlays:
            self._clear_overlay()
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("叠加实验谱"), "", tr("数据文件 (*.csv *.txt *.dat *.xy);;所有文件 (*)"))
        if path:
            self.load_overlay_file(path, ask_unit=True)

    def load_overlay_file(self, path: str, *, unit=None, ask_unit=False) -> bool:
        """读取两列（x, 强度）实验谱并叠加到当前谱种；按计算谱最大值归一化显示。"""
        import os as _os
        from core.esd import axis_unit, UNITS
        from PySide6.QtWidgets import QInputDialog
        xs, ys, headers = [], [], []
        try:
            with open(path, "r", encoding="utf-8-sig", errors="ignore") as fh:
                for line in fh:
                    if not xs and len(headers) < 20 and not re.match(r"^\s*[+-]?[.\d]", line):
                        headers.append(line)
                    parts = line.replace(",", " ").replace(";", " ").replace("\t", " ").split()
                    if len(parts) < 2:
                        continue
                    try:
                        x, y = float(parts[0]), float(parts[1])
                    except ValueError:
                        continue
                    if math.isfinite(x) and math.isfinite(y):
                        xs.append(x)
                        ys.append(y)
        except OSError as exc:
            self.statusBar().showMessage(tr("读取失败：{error}", error=exc))
            return False
        if len(xs) < 2:
            self.statusBar().showMessage(tr("未读取到有效的两列数据"))
            return False
        order = np.argsort(xs)
        name = _os.path.basename(path)
        display = self.plot.display_unit
        if display in UNITS:
            try:
                unit = unit or axis_unit(" ".join(headers))
                if not unit and ask_unit:
                    unit, ok = QInputDialog.getItem(self, tr("叠加实验谱"), tr("实验谱横轴单位"),
                                                    list(UNITS), UNITS.index(display), False)
                    if not ok:
                        return False
                if unit and unit not in UNITS:
                    raise ValueError(tr("实验谱单位与当前光谱不兼容。"))
                if unit and unit != display and min(xs) <= 0:
                    raise ValueError(tr("波长换算要求正能量。"))
            except ValueError as exc:
                self.statusBar().showMessage(str(exc), 5000)
                return False
        self._overlay_units[self.current_spec_name()] = (unit or display) if display in UNITS else ""
        self._overlays[self.current_spec_name()] = (np.asarray(xs)[order], np.asarray(ys)[order], name)
        self._apply_overlay()
        self.statusBar().showMessage(tr("已叠加实验谱：{name}（按计算谱最大值归一化）", name=name))
        return True

    def _clear_overlay(self) -> None:
        self._overlays.pop(self.current_spec_name(), None)
        self._apply_overlay()

    def _apply_overlay(self) -> None:
        ov = self._overlays.get(self.current_spec_name())
        unit = self._overlay_units.get(self.current_spec_name())
        if ov is not None and unit and self.plot.display_unit and unit!=self.plot.display_unit:
            xx = optical.convert(ov[0],unit,self.plot.display_unit)
            order = np.argsort(xx)
            order = order[np.isfinite(xx[order])]
            ov = xx[order],ov[1][order],ov[2]
        self.plot.overlay = ov
        self.btn_overlay.setText(tr("清除实验谱") if ov is not None else tr("叠加实验谱…"))
        self.plot.update()

    def _active_plot(self):
        return self.plot_stack.currentWidget()

    def _reset_view(self):
        cur = self._active_plot()
        cur._views.clear()
        cur._reset_view()
        cur.update()

    def _open_style_dialog(self):
        """Origin 式绘图设置：范围/轴反转/线宽颜色/字体/刻度与次刻度/网格/标签格式/峰标注/荧光位移。"""
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("绘图设置"))
        dlg.setMinimumWidth(460)
        g = QGridLayout(dlg)
        g.setVerticalSpacing(6)
        g.setHorizontalSpacing(8)

        def _spin(v, lo, hi, dec=1):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setDecimals(dec)
            s.setValue(v)
            s.setFixedWidth(76)
            return s

        def _intspin(v, lo, hi):
            s = QSpinBox()
            s.setRange(lo, hi)
            s.setValue(v)
            s.setFixedWidth(64)
            return s

        def _lab(t, faint=False):
            l = QLabel(t)
            l.setStyleSheet(f"color:{FAINT if faint else TXT}; font-size:{10 if faint else 12}px;")
            return l

        pl = self.plot
        r = 0

        # 标题与 X 轴文字
        self._ed_title = QLineEdit(pl.plot_title)
        self._ed_title.setPlaceholderText(tr("可选图表标题"))
        g.addWidget(_lab(tr("图表标题")), r, 0); g.addWidget(self._ed_title, r, 1, 1, 4); r += 1

        # 显示范围
        g.addWidget(_lab(tr("显示范围")), r, 0)
        self._rng_xmin = _spin(pl._xmin, -1e9, 1e9, 2)
        self._rng_xmax = _spin(pl._xmax, -1e9, 1e9, 2)
        self._rng_ymin = _spin(pl._ymin, -1e9, 1e9, 4)
        self._rng_ymax = _spin(pl._ymax, -1e9, 1e9, 4)
        for i, w in enumerate((self._rng_xmin, self._rng_xmax, self._rng_ymin, self._rng_ymax)):
            g.addWidget(w, r, i + 1)
        b_apply = QPushButton(tr("应用"))
        b_apply.clicked.connect(self._apply_range)
        g.addWidget(b_apply, r, 5)
        b_auto = QPushButton(tr("自动"))
        b_auto.clicked.connect(self._auto_range)
        g.addWidget(b_auto, r, 6)
        r += 1
        g.addWidget(_lab(tr("X 最小　X 最大　Y 最小　Y 最大"), faint=True), r, 1, 1, 4)
        r += 1

        self._axis_w = _spin(pl.axis_width, 0.2, 10)
        self._font_sz = _intspin(pl.font_size, 6, 20)
        g.addWidget(_lab(tr("轴线宽度")), r, 0); g.addWidget(self._axis_w, r, 1)
        g.addWidget(_lab(tr("刻度字号")), r, 2); g.addWidget(self._font_sz, r, 3); r += 1

        self._curve_w = _spin(pl.curve_width, 0.2, 10)
        g.addWidget(_lab(tr("曲线线宽")), r, 0); g.addWidget(self._curve_w, r, 1)
        self._stick_w = _spin(pl.stick_width, 0.2, 10)
        g.addWidget(_lab(tr("棒谱线宽")), r, 2); g.addWidget(self._stick_w, r, 3); r += 1

        btn_cc = QPushButton(tr("曲线颜色"))
        btn_cc.setStyleSheet(f"background:{pl.curve_color}; color:#FFFFFF; font-weight:600;")
        btn_sc = QPushButton(tr("棒谱颜色"))
        btn_sc.setStyleSheet(f"background:{pl.stick_color}; color:#FFFFFF; font-weight:600;")
        def _pick_cc():
            c = QColorDialog.getColor(QColor(pl.curve_color), dlg, tr("选择曲线颜色"))
            if c.isValid():
                pl.curve_color = c.name()
                btn_cc.setStyleSheet(f"background:{pl.curve_color}; color:#FFFFFF; font-weight:600;")
                pl.update()
        def _pick_sc():
            c = QColorDialog.getColor(QColor(pl.stick_color), dlg, tr("选择棒谱颜色"))
            if c.isValid():
                pl.stick_color = c.name()
                btn_sc.setStyleSheet(f"background:{pl.stick_color}; color:#FFFFFF; font-weight:600;")
                pl.update()
        btn_cc.clicked.connect(_pick_cc)
        btn_sc.clicked.connect(_pick_sc)
        g.addWidget(_lab(tr("颜色")), r, 0); g.addWidget(btn_cc, r, 1); g.addWidget(btn_sc, r, 2); r += 1

        self._link = QComboBox()
        self._link.addItem(tr("直线"), "line")
        self._link.addItem(tr("阶梯"), "step")
        self._link.setCurrentIndex(0 if pl.link_type == "line" else 1)
        self._cb_inv_x = QCheckBox(tr("反转 X 轴（高值在左）"))
        self._cb_inv_x.setChecked(pl.invert_x)
        g.addWidget(_lab(tr("链接类型")), r, 0); g.addWidget(self._link, r, 1)
        g.addWidget(self._cb_inv_x, r, 2, 1, 3); r += 1

        self._tc_x = _intspin(pl.tick_count_x, 0, 100)
        self._tc_y = _intspin(pl.tick_count_y, 0, 100)
        g.addWidget(_lab(tr("刻度数量 X/Y")), r, 0)
        g.addWidget(self._tc_x, r, 1); g.addWidget(self._tc_y, r, 2); r += 1

        self._ti_x = _spin(pl.tick_interval_x, 0, 1e9, 3)
        self._ti_y = _spin(pl.tick_interval_y, 0, 1e9, 3)
        g.addWidget(_lab(tr("刻度间隔 X/Y")), r, 0)
        g.addWidget(self._ti_x, r, 1); g.addWidget(self._ti_y, r, 2)
        g.addWidget(_lab(tr("(0=自动)"), faint=True), r, 3); r += 1

        self._tk_dir = QComboBox()
        self._tk_dir.addItem(tr("向外"), "out")
        self._tk_dir.addItem(tr("向内"), "in")
        self._tk_dir.addItem(tr("双向"), "both")
        self._tk_dir.setCurrentIndex(("out", "in", "both").index(pl.tick_direction))
        self._cb_minor = QCheckBox(tr("显示次刻度"))
        self._cb_minor.setChecked(pl.show_minor_ticks)
        g.addWidget(_lab(tr("刻度方向")), r, 0); g.addWidget(self._tk_dir, r, 1)
        g.addWidget(self._cb_minor, r, 2, 1, 2); r += 1

        self._tk_len = _spin(pl.tick_length, 0, 30)
        self._tk_w = _spin(pl.tick_width, 0.2, 10)
        g.addWidget(_lab(tr("刻度长/粗")), r, 0)
        g.addWidget(self._tk_len, r, 1); g.addWidget(self._tk_w, r, 2); r += 1

        self._cb_grid_x = QCheckBox(tr("X 网格线"))
        self._cb_grid_x.setChecked(pl.show_grid_x)
        self._cb_grid_y = QCheckBox(tr("Y 网格线"))
        self._cb_grid_y.setChecked(pl.show_grid_y)
        self._cb_pk_lbl = QCheckBox(tr("标注主峰位"))
        self._cb_pk_lbl.setChecked(pl.show_peak_labels)
        self._cb_pk_lbl.setVisible(not self.peak_list.ir)
        g.addWidget(_lab(tr("辅助元素")), r, 0)
        g.addWidget(self._cb_grid_x, r, 1); g.addWidget(self._cb_grid_y, r, 2); g.addWidget(self._cb_pk_lbl, r, 3, 1, 2); r += 1

        self._fmt_x = QLineEdit(pl.x_label_fmt)
        self._fmt_x.setFixedWidth(76)
        self._fmt_y = QLineEdit(pl.y_label_fmt)
        self._fmt_y.setFixedWidth(76)
        g.addWidget(_lab(tr("标签格式 X/Y")), r, 0)
        g.addWidget(self._fmt_x, r, 1); g.addWidget(self._fmt_y, r, 2); r += 1

        self._stokes = _spin(pl.stokes_shift_nm, -500.0, 500.0, 1)
        self._stokes.setEnabled(bool(self.specs.get(self.current_spec_name(),{}).get("fluorescence")))
        g.addWidget(_lab(tr("荧光位移 (nm)")), r, 0)
        g.addWidget(self._stokes, r, 1); r += 1

        # 实时连接
        self._ed_title.textChanged.connect(lambda s: (setattr(pl, "plot_title", s), pl.update()))
        self._axis_w.valueChanged.connect(pl.set_axis_width)
        self._font_sz.valueChanged.connect(lambda v: (setattr(pl, "font_size", int(v)), pl.update()))
        self._curve_w.valueChanged.connect(pl.set_curve_width)
        self._stick_w.valueChanged.connect(pl.set_stick_width)
        self._link.currentIndexChanged.connect(lambda _i: pl.set_link_type(self._link.currentData()))
        self._cb_inv_x.toggled.connect(lambda on: (setattr(pl, "invert_x", on), pl.update()))
        self._tc_x.valueChanged.connect(lambda _v: pl.set_tick_count(self._tc_x.value(), self._tc_y.value()))
        self._tc_y.valueChanged.connect(lambda _v: pl.set_tick_count(self._tc_x.value(), self._tc_y.value()))
        self._ti_x.valueChanged.connect(lambda _v: pl.set_tick_interval(self._ti_x.value(), self._ti_y.value()))
        self._ti_y.valueChanged.connect(lambda _v: pl.set_tick_interval(self._ti_x.value(), self._ti_y.value()))
        self._tk_dir.currentIndexChanged.connect(lambda _i: pl.set_tick_style(self._tk_dir.currentData(), self._tk_len.value(), self._tk_w.value()))
        self._cb_minor.toggled.connect(lambda on: (setattr(pl, "show_minor_ticks", on), pl.update()))
        self._tk_len.valueChanged.connect(lambda _v: pl.set_tick_style(self._tk_dir.currentData(), self._tk_len.value(), self._tk_w.value()))
        self._tk_w.valueChanged.connect(lambda _v: pl.set_tick_style(self._tk_dir.currentData(), self._tk_len.value(), self._tk_w.value()))
        self._cb_grid_x.toggled.connect(lambda on: (setattr(pl, "show_grid_x", on), pl.update()))
        self._cb_grid_y.toggled.connect(lambda on: (setattr(pl, "show_grid_y", on), pl.update()))
        self._cb_pk_lbl.toggled.connect(lambda on: (setattr(pl, "show_peak_labels", on), pl.update()))
        self._fmt_x.textChanged.connect(lambda s: (setattr(pl, "x_label_fmt", s or "%.4g"), pl.update()))
        self._fmt_y.textChanged.connect(lambda s: (setattr(pl, "y_label_fmt", s or "%.3g"), pl.update()))
        self._stokes.valueChanged.connect(lambda v: (setattr(pl, "stokes_shift_nm", float(v)), pl.update()))

        def _reset_style_defaults():
            cur_name = self.current_spec_name()
            default_inv = bool((self.specs.get(cur_name) or {}).get("invert_x", False))
            pl.reset_style(invert_x=default_inv)
            widgets = (
                self._ed_title, self._rng_xmin, self._rng_xmax, self._rng_ymin, self._rng_ymax,
                self._axis_w, self._font_sz, self._curve_w, self._stick_w, self._link,
                self._cb_inv_x, self._tc_x, self._tc_y, self._ti_x, self._ti_y, self._tk_dir,
                self._cb_minor, self._tk_len, self._tk_w, self._cb_grid_x, self._cb_grid_y,
                self._cb_pk_lbl, self._fmt_x, self._fmt_y, self._stokes,
            )
            for w in widgets:
                w.blockSignals(True)
            try:
                self._ed_title.setText(pl.plot_title)
                self._rng_xmin.setValue(pl._xmin)
                self._rng_xmax.setValue(pl._xmax)
                self._rng_ymin.setValue(pl._ymin)
                self._rng_ymax.setValue(pl._ymax)
                self._axis_w.setValue(pl.axis_width)
                self._font_sz.setValue(pl.font_size)
                self._curve_w.setValue(pl.curve_width)
                self._stick_w.setValue(pl.stick_width)
                self._link.setCurrentIndex(0 if pl.link_type == "line" else 1)
                self._cb_inv_x.setChecked(pl.invert_x)
                self._tc_x.setValue(pl.tick_count_x)
                self._tc_y.setValue(pl.tick_count_y)
                self._ti_x.setValue(pl.tick_interval_x)
                self._ti_y.setValue(pl.tick_interval_y)
                self._tk_dir.setCurrentIndex(("out", "in", "both").index(pl.tick_direction))
                self._cb_minor.setChecked(pl.show_minor_ticks)
                self._tk_len.setValue(pl.tick_length)
                self._tk_w.setValue(pl.tick_width)
                self._cb_grid_x.setChecked(pl.show_grid_x)
                self._cb_grid_y.setChecked(pl.show_grid_y)
                self._cb_pk_lbl.setChecked(pl.show_peak_labels)
                self._fmt_x.setText(pl.x_label_fmt)
                self._fmt_y.setText(pl.y_label_fmt)
                self._stokes.setValue(pl.stokes_shift_nm)
                btn_cc.setStyleSheet(f"background:{pl.curve_color}; color:{T.SURFACE}; font-weight:600;")
                btn_sc.setStyleSheet(f"background:{pl.stick_color}; color:{T.SURFACE}; font-weight:600;")
            finally:
                for w in widgets:
                    w.blockSignals(False)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 6, 0, 0)
        self._btn_reset_style = QPushButton(tr("恢复默认"))
        self._btn_reset_style.clicked.connect(_reset_style_defaults)
        foot.addWidget(self._btn_reset_style)
        foot.addStretch(1)
        btn_close = QPushButton(tr("关闭"))
        btn_close.clicked.connect(dlg.close)
        foot.addWidget(btn_close)
        g.addLayout(foot, r, 0, 1, 7)

        self._style_dialog = dlg
        dlg.destroyed.connect(lambda *_a: setattr(self, "_style_dialog", None))
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.show()

    def _apply_range(self):
        self.plot.set_range(self._rng_xmin.value(), self._rng_xmax.value(),
                            self._rng_ymin.value(), self._rng_ymax.value())
        self._rng_xmin.setValue(self.plot._xmin)
        self._rng_xmax.setValue(self.plot._xmax)

    def _auto_range(self):
        self.plot.auto_range()
        pl = self.plot
        self._rng_xmin.setValue(pl._xmin)
        self._rng_xmax.setValue(pl._xmax)
        self._rng_ymin.setValue(pl._ymin)
        self._rng_ymax.setValue(pl._ymax)

    def _replace_correlations(self, updated):
        previous=self.current_spec_name()
        for k in tuple(self.specs):
            if self.specs[k].get("is_2d"):
                del self.specs[k]
        self.specs.update((k,v) for k,v in updated.items() if v.get("is_2d"))
        with QSignalBlocker(self.combo):
            for i in reversed(range(self.combo.count())):
                name=self.combo.itemData(i,Qt.UserRole+1)
                if name and name.startswith("2D NMR") and name!="2D NMR":
                    self.combo.removeItem(i)
            for name in ["2D NMR"]+[k for k in updated if k.startswith("2D NMR ·")]:
                row=self.combo.findData(name,Qt.UserRole+1)
                if row<0:
                    row=self.combo.count()
                    self.combo.addItem(self._label(name))
                    self.combo.setItemData(row,name,Qt.UserRole+1)
                present=name in self.specs
                self.combo.setItemText(row,self._label(name) if present else self._label(name)+tr("（未计算）"))
                self.combo.setItemData(row,present,Qt.UserRole+2)
                self.combo.setItemData(row,None if present else QColor(FAINT),Qt.ForegroundRole)
                self.combo.setItemData(row,self._label(name) if present else tr("本次计算无相关数据"),Qt.ToolTipRole)
            selected=previous if previous in self.specs else next(iter(self.specs))
            self._available_row=self.combo.findData(selected,Qt.UserRole+1)
            self.combo.setCurrentIndex(self._available_row)
        self._fit_controls()

    def update_nmr(self, data, references, *, accepted=None):
        """Refresh only the active document, retaining the selected nucleus/atom."""
        from .nmr import nmr_specs
        self._change_nmr(None, replace=nmr_specs(data, references),accepted=accepted)

    def _restore_available(self):
        if hasattr(self, "_available_row") and self.combo.currentData(Qt.UserRole + 1) not in self.specs:
            with QSignalBlocker(self.combo):
                self.combo.setCurrentIndex(self._available_row)

    def _offer_missing(self, idx):
        from PySide6.QtWidgets import QMessageBox
        name=self.combo.itemData(idx, Qt.UserRole+1)
        if not name or name in self.specs:
            return
        self._restore_available()
        _spec_preset_ids = {
            "UV-Vis（SOC）": "uvvis_soc",
            "2D NMR": "nmr2d",
            "吸收（ESD）": "esd_abs",
            "荧光": "fluorescence",
            "磷光": "phosphorescence",
        }
        tip=QMessageBox(self)
        tip.setWindowTitle(tr("光谱图"))
        tip.setIcon(QMessageBox.Information)
        tip.setText(tr("本次计算没有 {name} 数据。",name=self._label(name)))
        create=tip.addButton(tr("生成输入"),QMessageBox.ActionRole) if self.allow_calc_input else None
        close=tip.addButton(tr("关闭"),QMessageBox.RejectRole)
        tip.setDefaultButton(close)
        tip.exec()
        if create is not None and tip.clickedButton() is create:
            pid=_spec_preset_ids.get(name,name.lower().replace("-",""))
            self.calcInputRequested.emit("spec:"+pid)
        tip.deleteLater()

    def _on_switch(self, idx: int):
        name = self.combo.itemData(idx, Qt.UserRole + 1) or self.combo.itemText(idx)
        if name not in self.specs:
            # Qt reads the index again for activated() after currentIndexChanged().
            # An immediate rollback here would lose the spectrum the user chose.
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self, self._restore_available)
            return
        self._available_row=idx
        spec = self.specs[name]
        same_spec = getattr(self.plot, "_source_spec", None) is spec
        if not same_spec:
            self._cancel_nmr()
        keep = self.plot.selected if same_spec else None
        self.plot._source_spec = spec
        is_ir = name.upper().startswith("IR")
        if getattr(self, "_style_dialog", None) is not None:
            self._cb_pk_lbl.setVisible(not is_ir)
            self._stokes.setEnabled(bool(spec.get("fluorescence")))
        uv = spec.get("optical",False)
        trace = self._configure_sample(name, spec)
        fwhm_val = self._setup_profile(name,spec)
        use_raw = spec.get("sampled") or spec.get("fluorescence")
        self.btn_data.setMenu(self._sample_menu if use_raw else
                              self._data_menu if is_ir else self._optical_menu if uv else None)
        self._hint.setText(tr("单击选峰 · 左拖框选 · 中键平移 · 滚轮缩放 · 图外右击复位 · 双击放大图"))
        self.nmr_strip.hide()
        self.plot.setMinimumHeight(220 if spec.get("nucleus") else 300)
        self.plot_2d.setMinimumHeight(220 if spec.get("nucleus") else 340)
        if spec.get("is_2d"):
            self._hint.setText(tr("点面积表示 |J|，蓝色为正、橙色为负。未显示零值。"))
            self.lbl_scale.clear()
            self.lab_ir_mode.setVisible(False)
            self.ir_mode.setVisible(False)
            self._wrap_toolbars()
            self.peak_list.setVisible(False)
            self.plot_2d.axes = list(zip(spec.get("nuclei",()),spec.get("coordinates",())))
            self.plot_2d.set_cross_peaks(
                spec.get("cross_peaks") or [],
                xlabel=spec.get("xlabel", "F2 δ (ppm)"),
                ylabel=spec.get("ylabel", "F1 δ (ppm)"),
            )
            self.plot_stack.setCurrentWidget(self.plot_2d)
            self.btn_overlay.setEnabled(False)   # 两列实验谱只能叠加到一维谱
            return
        self.plot_stack.setCurrentWidget(self.plot)
        self.btn_overlay.setEnabled(True)
        self.peak_list.setVisible(True)
        self.lab_ir_mode.setVisible(is_ir)
        self.ir_mode.setVisible(is_ir)
        y_mode = self.ir_mode.currentData() if is_ir else "absorbance"
        self.plot._shift_nm = self._line_state.get(name, {}).get("shift", 0.) if spec.get("fluorescence") else 0.
        if getattr(self, "_style_dialog", None) is not None:
            with QSignalBlocker(self._stokes):
                self._stokes.setValue(self.plot.stokes_shift_nm)
        width = self.width_axis.currentText() if uv else ""
        display = self.display_axis.currentText() if uv else ""
        peaks = optical.displayed_peaks(spec,width,display) if uv else list(spec["peaks"])
        scale = self._freq_scale if spec.get("vibrational") else 1.0
        if abs(scale - 1.0) > 1e-9:
            peaks = [(x * scale, y) for x, y in peaks]
            self.lbl_scale.setText(tr("已按校正因子 ×{scale:.4f}", scale=scale))
        else:
            self.lbl_scale.setText("")
        if uv and spec.get("inconsistent"):
            self.lbl_scale.setText(tr("源表中的能量与波长不一致，按展宽列换算。"))
        xlabel = tr("波数 (cm⁻¹)") if spec.get("vibrational") else spec.get("xlabel","x")
        ylabel = tr(spec.get("ylabel",""))
        if spec.get("activity"):
            ylabel = tr("相对拉曼活性 (a.u.)")
        elif spec.get("signed"):
            ylabel = tr("旋光强度（相对值）")
        if uv:
            xlabel = optical.axis_title(display)
            ylabel = tr("相对吸收强度 (a.u.)")
        if trace is not None:
            display = self.trace_unit.currentText()
            xlabel = optical.axis_title(display)
            ylabel = tr("原始强度")
            peaks = sampled.maxima(*trace)
            self._hint.setText(tr("连续光谱 · 保留原始强度，未二次展宽。"))
        elif spec.get("sampled"):
            self._hint.setText(sampled.status(spec["esd"]))
        elif spec.get("fluorescence") or name == sampled.TITLES["PHOSP"]:
            xlabel, display = tr("发射波长 (nm)"), "nm"
        elif name == "ECD":
            xlabel, display = optical.axis_title("nm"), "nm"
        elif name in ("XAS", "XPS"):
            display = "eV"
        self.plot.set_data(
            peaks, xlabel, width_unit=width,display_unit=display,ylabel=ylabel,trace=trace,
            fwhm=fwhm_val, y_mode=y_mode,
            invert_x=bool(spec.get("invert_x", False)),
        )
        ids = list(spec.get("ids") or [])
        labels = [self._label_for(spec, ids[i]) if i < len(ids) else "" for i in range(len(peaks))]
        if trace is not None:
            labels = [self.component.currentText()] * len(peaks)
        if self.plot.stokes_shift_nm:
            peaks = [(x+self.plot.stokes_shift_nm, y) for x,y in peaks]
        if self.plot._nmr:
            self._configure_nmr(spec)
            for i, line in enumerate(spec["lines"]):
                if line.source == "spin" and len(line.atoms) > 1:
                    labels[i] = tr("子系统") + " · " + ", ".join(str(a+1) for a in line.atoms)
        self.peak_list.set_spectrum(name, spec, peaks, labels)
        self._fit_peak_width()
        self.plot.select_peak(keep, ensure_visible=False)
        self.peak_list.select_source(keep if keep is not None else -1)
        self._apply_overlay()
        self.plot.sync_annotations()
        self._wrap_toolbars()

    def _remember_peak_width(self, *_):
        self._manual_peak_width[self.peak_list.ir] = self.split.sizes()[1]

    def _fit_peak_width(self):
        if not hasattr(self, "split") or self.peak_list.isHidden():
            return
        total = self.split.width() - self.split.handleWidth()
        if total <= 0:
            return
        desired = getattr(self.peak_list, "preferred_width", 314)
        limit = 0.405 if self.peak_list.ir else 0.43
        target = self._manual_peak_width.get(self.peak_list.ir, min(desired, int(total * limit)))
        target = min(target, total)
        if self.split.sizes()[1] != target:
            self.split.setSizes([total - target, target])

    def _export_assignments(self):
        if not self.peak_list.ir:
            return
        if self.peak_list._pending:
            self.statusBar().showMessage(tr("正在分析振动位移…"), 3000)
            return
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出红外峰表"), "IR_peaks.csv",
            tr("CSV (*.csv);;TXT 制表符文本 (*.txt);;所有文件 (*)"))
        if not path:
            return
        headers = ["Mode", "Wavenumber (cm^-1)", "IR intensity (km/mol)",
                   "Assignment", "Match score (%)"]
        result = file_output.export_table(path, headers, list(self.peak_list.export_rows()),
                                           fmt="txt" if path.lower().endswith(".txt") else "csv",
                                           overwrite=True, target=guard)
        self.statusBar().showMessage(tr("已导出：{path}", path=result.path) if result.ok else
                                     tr("导出失败：{error}", error=result.message))

    def _export_data(self, _checked=False, *, sticks=False, original=False):
        name = self.current_spec_name()
        if name not in self.specs:
            return
        spec = self.specs[name]
        if spec.get("nucleus"):
            self._export_nmr("lines" if sticks or spec.get("recorded") else "atoms")
            return
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出光谱数据"), f"{name}_spectrum.csv",
            tr("CSV (*.csv);;TXT 制表符文本 (*.txt);;所有文件 (*)"))
        if not path:
            return
        fmt = "txt" if path.lower().endswith(".txt") else "csv"
        if spec.get("sampled") or spec.get("fluorescence"):
            headers, rows = sampled.export_rows(spec, self.plot, self.component.currentData(), original)
        elif spec.get("optical"):
            headers,rows = self._optical_export(spec,sticks)
        elif spec.get("is_2d"):
            a,b = spec.get("coordinates",("δ","δ"))
            n1,n2 = spec.get("nuclei",("",""))
            headers = [f"F2_{n2}_{b}_ppm",f"F1_{n1}_{a}_ppm","J_Hz","Label"]
            rows = [[p["f2"], p["f1"], p.get("j_hz"), p.get("label", "")]
                    for p in (spec.get("cross_peaks") or [])]
        elif self.plot.y_mode == "transmittance":
            xs, ys, _ref = self.plot._display_curve()
            rows = [[float(x), float(y)] for x, y in zip(xs, ys)]
            headers = [spec.get("xlabel", "x"), "Transmittance (%T)"]
        else:
            # 与图中一致：振动谱导出的是已乘校正因子的峰位
            rows = [[float(x), float(y)] for x, y in self.plot.peaks]
            headers = [spec.get("xlabel", "x"), "Intensity"]
        res = file_output.export_table(path, headers, rows, fmt=fmt, overwrite=True, target=guard)
        self.statusBar().showMessage(
            tr("已导出：{path}", path=res.path) if res.ok else tr("导出失败：{error}", error=res.message)
        )

    def _export_image(self):
        name = self.current_spec_name()
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出出版级光谱图"), f"{name}_spectrum.pdf",
            tr("PDF 矢量图 (*.pdf);;PNG 位图 (*.png);;BMP 位图 (*.bmp);;"
               "TIFF 位图 (*.tiff *.tif);;JPG 位图 (*.jpg);;SVG 矢量图 (*.svg)"))
        if not path:
            return
        ext = file_output.normalize_format("", path)
        target_plot = self._active_plot()
        self.plot._exporting = True
        try:
            if ext in ("pdf", "svg"):
                res = file_output.export_vector(path, target_plot, fmt=ext, overwrite=True, target=guard)
            else:
                res = file_output.export_image(path, target_plot, fmt=ext, scale=2.0, overwrite=True, target=guard)
        finally:
            self.plot._exporting = False
            self.plot.update()
        self.statusBar().showMessage(
            tr("已导出：{path}", path=res.path) if res.ok else tr("导出失败：{error}", error=res.message)
        )
