"""A single bounded ppm viewport for a 1D NMR plot and each enlarged copy."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import QApplication

from . import nmr_lines as lines


class NmrPlot:
    @property
    def _nmr(self):
        spec = getattr(self, "_source_spec", None) or {}
        return bool(spec.get("nmr") and not spec.get("is_2d"))

    def _prepare_nmr(self):
        spec = self._source_spec
        nu = spec["nucleus"]
        opt = spec.get("options") or lines.settings_for(nu)
        widths = lines.widths(nu, opt)
        self.invert_x = True
        self.shape = opt["shape"]
        self.fwhm = lines.effective(widths)
        self._nmr_widths = widths
        self._nmr_default = lines.limits(spec, self.peaks, self.fwhm)
        self._nmr_bounds = lines.bounds(self._nmr_default, self.peaks, self.fwhm)
        key = (tuple(self.peaks), widths, self._nmr_bounds)
        if getattr(self, "_nmr_key", None) != key:
            self._nmr_key = key
            self._nmr_full = lines.sample(self.peaks, *self._nmr_bounds[:2], widths)
            self._nmr_max = (
                float(np.max(self._nmr_full[1])) or self.stick_range / 1.12 or 1.0
            )
            self._nmr_unit_height = (
                float(lines.profile(0.0, *widths)) if self.fwhm else 1.0
            )
            self._nmr_view_key = None
        self._reference = self._nmr_max

    def _nmr_curve(self, lo, hi):
        key = (lo, hi)
        if self._nmr_view_key != key:
            if hi - lo < 0.15 * (self._nmr_default[1] - self._nmr_default[0]):
                self._nmr_visible = lines.sample(self.peaks, lo, hi, self._nmr_widths)
            else:
                x, y = self._nmr_full
                a, b = np.searchsorted(x, [lo, hi])
                sl = slice(max(0, a - 1), b + 1)
                self._nmr_visible = x[sl], y[sl]
            self._nmr_view_key = key
        return self._nmr_visible

    def _nmr_set_range(self, xmin, xmax, ymin, ymax):
        low_y, high_y = (
            float(ymin or 0.0),
            float(ymax if ymax is not None else self._nmr_max * 1.12),
        )
        if not all(math.isfinite(n) for n in (xmin, xmax, low_y, high_y)):
            return
        if xmin == xmax or low_y == high_y:
            return
        self._xmin, self._xmax = lines.clamp(xmin, xmax, self._nmr_bounds)
        scale = self._nmr_max
        span = min(1.55 * scale, abs(high_y - low_y))
        bottom = max(-0.15 * scale, min(min(low_y, high_y), 1.4 * scale - span))
        if bottom + span > bottom:
            self._ymin, self._ymax = bottom, bottom + span

    def _reset_axes(self):
        self._drag = self._press = self._rect = self._hover = None
        self._views.clear()
        self._reset_view()
        self.update()

    def _nmr_press(self, event):
        pos = event.position()
        self._press = self._rect = self._drag = self._hover = None
        if event.button() == Qt.RightButton:
            self._press = pos
            self._drag = "context"
        elif self._pr().contains(pos) and event.button() in (
            Qt.LeftButton,
            Qt.MiddleButton,
        ):
            self._drag = "pending" if event.button() == Qt.LeftButton else "move"
            self._press = pos
            self._start_limits = self._xmin, self._xmax, self._ymin, self._ymax
        event.accept()

    def _nmr_move(self, pos):
        offset = pos - self._press
        if self._drag == "context":
            return
        if self._drag == "pending":
            if offset.manhattanLength() < QApplication.startDragDistance():
                return
            self._drag = "box"
        if self._drag == "box":
            box = QRectF(self._press, pos).normalized().intersected(self._pr())
            if box.height() <= 4 and box.width() > 4:
                box.setTop(self._pr().top())
                box.setBottom(self._pr().bottom())
            self._rect = box
            self.update()
            return
        a, b, c, d = self._start_limits
        dx = offset.x() * (b - a) / self._pr().width()
        dy = offset.y() * (d - c) / self._pr().height()
        self._set_view(a + dx, b + dx, c + dy, d + dy)
        self.update()

    def _nmr_release(self, event):
        if self._press is not None:
            self._nmr_move(event.position())
        if self._drag == "context" and event.button() == Qt.RightButton:
            from display.plot_menu import reset_at

            if (
                event.position() - self._press
            ).manhattanLength() < QApplication.startDragDistance():
                reset_at(
                    self,
                    event.position(),
                    self._pr(),
                    self._reset_axes,
                    self.zoom_out if self._views else None,
                )
        elif self._drag == "pending" and event.button() == Qt.LeftButton:
            hit = self._stick_at(event.position())
            if hit is not None:
                self.select_peak(hit, emit=True, ensure_visible=False)
        elif (
            self._rect is not None
            and self._rect.width() > 4
            and self._rect.height() > 4
        ):
            self.zoom_box(self._rect)
        self._press = self._rect = self._drag = None
        self.update()
        event.accept()

    def _nmr_wheel(self, pos, factor):
        if not self._pr().contains(pos):
            return
        lo, hi, _ = self._nmr_bounds
        current = self._xmax - self._xmin
        anchor = self._px_to_x(pos.x())
        width = min(hi - lo, max(current * factor, math.ulp(anchor) * 4))
        if (
            current <= 0
            or (factor < 1 and width >= current)
            or math.isclose(width, current, rel_tol=1.0e-12)
        ):
            return
        left = anchor - (anchor - self._xmin) * (width / current)
        self._xmin, self._xmax = self._x_view(left, left + width)
        self.update()
