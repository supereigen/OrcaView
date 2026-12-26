"""Compact spectrum pages. The full viewer owns editing, overlays and export."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, QRectF, QPointF, Signal, QSignalBlocker
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr
from core.tasks import run_in_background
from display.value_table import SpectrumTable
from . import optical, sampled
from .plot import autoscale, broaden


def category(key, spec):
    if key == "IR":
        return ""
    if spec.get("esd") or key in (sampled.TITLES["FLUOR"], sampled.TITLES["PHOSP"]):
        return "esd"
    if spec.get("nmr"):
        return "nmr"
    if key == "Raman":
        return "raman"
    if spec.get("optical") or key == "ECD":
        return "uvvis"
    return "other_spectra"


def _series(spec, scale):
    if spec.get("is_2d"):
        rows = spec.get("cross_peaks", [])
        return ([r["f2"] for r in rows], [r["f1"] for r in rows], "ppm", True, True)
    if spec.get("trace"):
        curve = spec["trace"]
        x, y = sampled.samples(curve, "total", curve["unit"])
        return x, y, curve["unit"], False, False
    peaks = spec.get("peaks", [])
    if not peaks:
        return None
    if spec.get("optical"):
        lines = optical.displayed_peaks(spec, "eV", "nm")
        width = optical.DEFAULTS["eV"]
        lo, hi = optical.limits(lines, width, "eV", "nm")
        x = np.linspace(lo, hi, 512)
        y = optical.response(
            lines, x, width="eV", display="nm", shape="gaussian", fwhm=width, area=False
        )
        return x, y, "nm", False, False
    if spec.get("nmr") and spec.get("nucleus"):
        from . import nmr_lines as nmr
        widths = nmr.widths(spec["nucleus"], spec["options"])
        lo, hi = nmr.limits(spec, peaks, nmr.effective(widths))
        if not any(widths):
            pts = [(lo, 0.)]
            for v, weight in sorted(peaks):
                if lo <= v <= hi:
                    pts.extend([(v, 0.), (v, weight), (v, 0.)])
            pts.append((hi, 0.))
            x, y = np.asarray(pts).T
        else:
            x, y = nmr.sample(peaks, lo, hi, widths)
        x, y = nmr.reduce_columns(x, y, 510)
        return x, y, "ppm", True, False
    if spec.get("vibrational"):
        peaks = [(v * scale, y) for v, y in peaks]
    width = spec.get("fwhm", 1.0)
    lo, hi = autoscale(peaks, fwhm=width)
    x, y = broaden(peaks, lo, hi, n=512, fwhm=width, shape="lorentzian")
    unit = spec.get("unit") or ("cm⁻¹" if spec.get("vibrational") else "nm")
    return x, y, unit, spec.get("invert_x", False), False


def _reduce(data):
    if data is None:
        return None
    x, y, unit, invert, scatter = data
    x, y = np.asarray(x), np.asarray(y)
    if not len(x):
        return None
    if len(x) > 1024 and not scatter:
        # Retain sharp extrema in every interval even for a dense ESD file.
        size = int(np.ceil(len(x) / 512))
        bins = np.arange(0, len(x) - size + 1, size)
        fields = y[: len(bins) * size].reshape(-1, size)
        indices = np.unique(
            np.r_[
                0,
                bins + fields.argmin(1),
                bins + fields.argmax(1),
                np.arange(len(bins) * size, len(x)),
                len(x) - 1,
            ]
        )
        x, y = x[indices], y[indices]
    xmin, xmax = float(min(x)), float(max(x))
    ymin, ymax = float(min(y)), float(max(y))
    if not scatter:
        ymin, ymax = min(ymin, 0.0), max(ymax, 0.0)
    xs = (x - xmin) / (xmax - xmin) if xmax > xmin else np.full(len(x), 0.5)
    ys = (y - ymin) / (ymax - ymin) if ymax > ymin else np.zeros(len(y))
    if invert:
        xs = 1.0 - xs
        xmin, xmax = xmax, xmin
    if scatter:
        ys = 1.0 - ys
    return list(zip(xs.tolist(), ys.tolist())), xmin, xmax, unit, scatter, -ymin / (ymax - ymin or 1.0)


class MiniPlot(QWidget):
    expand = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(108)
        self.setMaximumHeight(166)
        self.setCursor(Qt.PointingHandCursor)
        self.series = None
        self.message = ""

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.expand.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(T.TEXT_MUTED))
        if self.series is None:
            p.drawText(
                self.rect().adjusted(10, 0, -10, 0), Qt.AlignCenter | Qt.TextWordWrap, self.message
            )
            p.end()
            return
        points, lo, hi, unit, scatter, baseline = self.series
        w, h = self.width(), self.height()
        r = QRectF(12, 8, w - 24, h - 35)
        label = p.font()
        label.setPixelSize(11)
        p.setFont(label)
        for i in range(5):
            x = r.left() + i / 4 * r.width()
            p.setPen(QPen(QColor(T.SURFACE_SUNKEN), 1))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            if i % 2 == 0:
                p.setPen(QColor(T.TEXT_MUTED))
                text = f"{lo + (hi - lo) * i / 4:.4g}"
                if i == 4:
                    text += " " + unit
                align = (Qt.AlignLeft, Qt.AlignCenter, Qt.AlignRight)[i // 2]
                p.drawText(
                    QRectF(r.left(), r.bottom() + 3, r.width(), 19), align | Qt.AlignVCenter, text
                )
        y0 = r.bottom() - r.height() * baseline
        p.setPen(QPen(QColor(T.LINE_STRONG), 1))
        p.drawLine(QPointF(r.left(), y0), QPointF(r.right(), y0))
        path = QPainterPath()
        for i, (x, y) in enumerate(points):
            point = QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())
            if scatter:
                path.addEllipse(point, 2.5, 2.5)
            elif i:
                path.lineTo(point)
            else:
                path.moveTo(point)
        if scatter:
            p.fillPath(path, QColor(T.ACCENT))
        else:
            fill = QPainterPath(path)
            fill.lineTo(path.currentPosition().x(), y0)
            fill.lineTo(path.elementAt(0).x, y0)
            fill.closeSubpath()
            color = QColor(T.ACCENT)
            gradient = QLinearGradient(0, r.top(), 0, r.bottom())
            color.setAlpha(49)
            gradient.setColorAt(0, color)
            color.setAlpha(4)
            gradient.setColorAt(1, color)
            p.fillPath(fill, gradient)
            p.strokePath(path, QPen(QColor(T.ACCENT), 1.65))
        p.end()


class SpectrumPage(QWidget):
    requested = Signal(str)

    def __init__(self, group, specs, content=None):
        super().__init__()
        self.group = group
        self.content = content
        self.scale = 1.0
        self._serial = 0
        self._dirty = True
        self.specs = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(7)
        card = QFrame()
        card.setObjectName("miniSpectrum")
        card.setStyleSheet(
            f"QFrame#miniSpectrum {{border:1px solid {T.LINE}; border-radius:8px; background:{T.SURFACE};}}"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(8, 6, 8, 3)
        layout.setSpacing(2)
        bar = QHBoxLayout()
        self.pick = QComboBox()
        self.pick.setMinimumWidth(80)
        self.pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.caption = QLabel()
        self.caption.setStyleSheet(f"font-weight:600; color:{T.TEXT};")
        self.button = QPushButton()
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setStyleSheet(
            f"QPushButton {{border:0; border-radius:5px; color:{T.ACCENT}; padding:5px 7px;}}"
            f"QPushButton:hover {{background:{T.ACCENT_SOFT};}}"
        )
        bar.addWidget(self.caption)
        bar.addWidget(self.pick, 1)
        bar.addStretch()
        bar.addWidget(self.button)
        layout.addLayout(bar)
        self.plot = MiniPlot()
        layout.addWidget(self.plot)
        root.addWidget(card)
        self.body = QStackedWidget()
        root.addWidget(self.body, 1)
        if content is not None:
            self.body.addWidget(content)
        self.table = SpectrumTable(2)
        self.body.addWidget(self.table)
        self.button.clicked.connect(self._open)
        self.plot.expand.connect(self._open)
        self.pick.currentIndexChanged.connect(self._changed)
        self.refresh(specs)
        attach_retranslator(self, static=False)

    def _open(self):
        key = self.pick.currentData()
        if key:
            self.requested.emit(key)

    def refresh(self, specs, prefer=None):
        self.specs = {k: s for k, s in specs.items() if category(k, s) == self.group}
        self._populate(prefer or self.pick.currentData())

    def _populate(self, selected):
        self.button.setText(tr("查看光谱") + "  ↗")
        self.plot.setToolTip(tr("双击打开光谱窗口"))
        with QSignalBlocker(self.pick):
            self.pick.clear()
            for key, spec in self.specs.items():
                if spec.get("nucleus"):
                    from core.nmr_reference import display
                    title = display(spec["nucleus"]) + " NMR"
                elif spec.get("sampled"):
                    title = sampled.title(key, spec)
                else:
                    title = tr(key)
                self.pick.addItem(title, key)
            self.pick.setCurrentIndex(max(0, self.pick.findData(selected)))
        self.pick.setVisible(len(self.specs) > 1)
        self.caption.setVisible(len(self.specs) <= 1)
        self._changed()

    def on_language_changed(self):
        self._populate(self.pick.currentData())

    def _changed(self, *_):
        self._serial += 1
        self._dirty = True
        self.caption.setText(self.pick.currentText())
        self.pick.setToolTip(self.pick.currentText())
        if self.group == "nmr" and self.content is not None:
            nu = self.specs.get(self.pick.currentData(), {}).get("nucleus")
            if nu and hasattr(self.content, "combo") and self.content.combo.currentData() not in ("ALL", nu):
                idx = self.content.combo.findData(nu)
                if idx >= 0:
                    self.content.combo.setCurrentIndex(idx)
        if self.isVisible():
            self._render()

    def showEvent(self, event):
        super().showEvent(event)
        if self._dirty:
            self._render()

    def _render(self):
        self._dirty = False
        serial = self._serial
        key = self.pick.currentData()
        spec = dict(self.specs.get(key, {}))
        use_existing = self.content is not None and (self.group == "nmr" or key in ("Raman", "UV-Vis"))
        self.body.setCurrentWidget(self.content if use_existing else self.table)
        self.plot.series = None
        self.plot.message = sampled.status(spec.get("esd", {})) or tr("正在绘制光谱…")
        self.plot.update()
        curve = spec.get("trace")
        if not use_existing:
            rows = curve["x"] if curve else spec.get("peaks", [])
            axis = (
                curve["unit"]
                if curve
                else spec.get("unit") or ("cm⁻¹" if spec.get("vibrational") else "nm")
            )

            def cells(i):
                items = []
                for v in (rows[i], curve["components"]["total"][i]) if curve else rows[i]:
                    item = QTableWidgetItem(f"{v:.7g}")
                    item.setToolTip(str(v))
                    item.setTextAlignment(Qt.AlignCenter)
                    items.append(item)
                return items

            self.table.replace_rows(
                len(rows), cells, headers=[axis, tr("总谱") if curve else tr("强度")]
            )
            self.table.setVisible(bool(rows))
        scale = self.scale

        def ready(series, error):
            if not isValid(self) or serial != self._serial:
                return
            self.plot.series = series
            if error:
                self.plot.message = tr("无法绘制光谱。")
            self.plot.update()

        if spec.get("peaks") or curve or spec.get("cross_peaks"):
            run_in_background(lambda: _reduce(_series(spec, scale)), on_done=ready)
