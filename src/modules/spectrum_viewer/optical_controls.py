"""Small spectrum settings that keep the width coordinate separate from the display axis."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
)

from core.i18n import tr
from . import optical


class LineControls:
    def _add_line_controls(self, row):
        self._widths = dict(optical.DEFAULTS)
        self._line_state = {}
        self.shape.currentIndexChanged.connect(self._shape_changed)
        self.fwhm = QDoubleSpinBox()
        self.fwhm.setKeyboardTracking(False)
        self.fwhm.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.fwhm.valueChanged.connect(self._width_changed)
        row.addWidget(self.fwhm)
        self.width_axis = QComboBox()
        self.display_axis = QComboBox()
        for combo in (self.width_axis, self.display_axis):
            combo.addItems(optical.UNITS)
            combo.setMinimumWidth(max(82, combo.sizeHint().width()))
            combo.currentIndexChanged.connect(self._optical_changed)
        with QSignalBlocker(self.display_axis):
            self.display_axis.setCurrentText("nm")
        row.addWidget(self.width_axis)
        other = QHBoxLayout()
        other.setSpacing(6)
        self.display_label = QLabel()
        self.display_label.setStyleSheet(self.fwhm_label.styleSheet())
        other.addWidget(self.display_label)
        other.addWidget(self.display_axis)
        self.intensities = QPushButton()
        options = QMenu(self.intensities)
        self.area = options.addAction("")
        self.normalize = options.addAction("")
        for action in (self.area, self.normalize):
            action.setCheckable(True)
            action.toggled.connect(self._optical_changed)
        self.intensities.setMenu(options)
        other.addWidget(self.intensities)
        self._line_labels()
        return other

    def _line_labels(self):
        self.width_axis.setToolTip(tr("展宽坐标。不同单位的半高全宽分别记忆。"))
        self.display_axis.setToolTip(tr("只更改显示坐标，展宽坐标和半高全宽不变。"))
        self.width_axis.setAccessibleName(tr("展宽单位"))
        self.display_label.setText(tr("横轴"))
        self.display_axis.setAccessibleName(tr("横轴"))
        self.intensities.setText(tr("强度设置"))
        self.area.setText(tr("按展宽坐标归一谱线面积"))
        self.normalize.setText(tr("将全谱最大强度归一为 1"))
        self.fwhm_label.setText(tr("半高全宽（FWHM）"))
        self.fwhm.setAccessibleName(self.fwhm_label.text())
        self.shape_label.setText(tr("线型"))
        self.shape.setItemText(0, tr("洛伦兹"))
        self.shape.setItemText(1, tr("高斯"))

    def _optical_changed(self, *_):
        if self.specs.get(self.current_spec_name(), {}).get("optical"):
            self._on_switch(self.combo.currentIndex())

    def _line_key(self):
        name = self.current_spec_name()
        return "optical" if self.specs.get(name, {}).get("optical") else name

    def _shape_changed(self, *_):
        if self._nmr_current():
            return self._nmr_profile_changed()
        self._line_state.setdefault(self._line_key(), {})["shape"] = self.shape.currentData()
        self.plot.set_shape(self.shape.currentData())

    def _width_changed(self, width):
        if self._nmr_current():
            return self._nmr_profile_changed()
        if self.plot.width_unit:
            self._widths[self.plot.width_unit] = width
        else:
            self._line_state.setdefault(self._line_key(), {})["width"] = width
        self.plot.set_fwhm(width)

    def _setup_profile(self, name, spec):
        uv = bool(spec.get("optical"))
        for widget in (self.width_axis, self.display_label, self.display_axis, self.intensities):
            widget.setVisible(uv)
        for widget in (self.fwhm, self.fwhm_label, self.shape, self.shape_label):
            widget.setVisible(not (spec.get("is_2d") or spec.get("sampled")))
        self.plot.area_kernel = uv and self.area.isChecked()
        self.plot.normalize_curve = uv and self.normalize.isChecked()
        one_d = spec.get("nucleus") and spec.get("nmr")
        voigt = one_d and spec["options"]["shape"] == "voigt"
        for widget in (self.nmr_gauss_label, self.nmr_gauss):
            widget.setVisible(bool(voigt))
        self.fwhm_label.setText(tr("洛伦兹宽度") if voigt else tr("半高全宽（FWHM）"))
        with QSignalBlocker(self.shape):
            index = self.shape.findData("voigt")
            if one_d and index < 0:
                self.shape.addItem("Voigt", "voigt")
            if not one_d and index >= 0:
                self.shape.removeItem(index)
        if one_d:
            options = spec["options"]
            with QSignalBlocker(self.shape), QSignalBlocker(self.fwhm), QSignalBlocker(self.nmr_gauss):
                self.shape.setCurrentIndex(self.shape.findData(options["shape"]))
                self.fwhm.setDecimals(3)
                self.fwhm.setRange(.001, 5000.)
                self.fwhm.setSingleStep(.1)
                self.fwhm.setSuffix(" Hz")
                self.fwhm.setValue(options["width_hz"])
                self.nmr_gauss.setValue(options["gaussian_hz"])
                for field in (self.fwhm, self.nmr_gauss):
                    field.setMinimumWidth(field.fontMetrics().horizontalAdvance("5000.000 Hz")+30)
                self.fwhm.setAccessibleName(self.fwhm_label.text())
            return spec["fwhm"]
        saved = self._line_state.get(self._line_key(), {})
        if uv:
            unit = self.width_axis.currentText()
            width = self._widths[unit]
        else:
            unit = spec.get("unit") or (
                "cm⁻¹"
                if spec.get("vibrational")
                else "eV"
                if name in ("XPS", "XAS")
                else "ppm"
                if "NMR" in name
                else "nm"
            )
            width = saved.get("width", spec.get("fwhm", 20.0))
        with QSignalBlocker(self.fwhm), QSignalBlocker(self.shape):
            self.shape.setCurrentIndex(
                self.shape.findData(saved.get("shape", "gaussian" if uv else "lorentzian"))
            )
            self.plot.shape = self.shape.currentData()
            self.fwhm.setDecimals(3 if unit in ("ppm", "eV") else 2)
            self.fwhm.setRange(
                0.001 if unit in ("ppm", "eV") else 0.01, 100000.0 if unit == "cm⁻¹" else 5000.0
            )
            self.fwhm.setSingleStep(
                {"eV": 0.01, "cm⁻¹": 10.0 if uv else 1.0, "ppm": 0.01}.get(unit, 1.0)
            )
            self.fwhm.setSuffix("" if uv else " " + unit)
            self.fwhm.setValue(width)
            text = self.fwhm.textFromValue(self.fwhm.maximum()) + self.fwhm.suffix()
            self.fwhm.setMinimumWidth(self.fwhm.fontMetrics().horizontalAdvance(text) + 28)
        self._wrap_toolbars()
        return self.fwhm.value()

    def _wrap_toolbars(self):
        self._fit_nmr()
        if not hasattr(self, "_wrapped_bars"):
            return
        # A field always wraps with its label. Use intrinsic widths so that
        # switching a bar between rows and columns never changes its breakpoint.
        line = self._wrapped_bars[1][1]
        fields = [group for group in self._profile_fields if not group[0].isHidden()]
        captions = [self.spectrum_label, *(group[0] for group in fields)]
        natural = {c: c.fontMetrics().horizontalAdvance(c.text()) + 2 for c in captions}
        leading = max(natural[c] for c in captions[:2])
        required = max(0, len(fields) - 1) * line.spacing()
        for index, (caption, *controls) in enumerate(fields):
            required += natural[caption] if index else leading
            for field in controls:
                if not field.isHidden():
                    required += line.spacing() + max(field.minimumWidth(), field.sizeHint().width())

        def orient(layout, stacked):
            direction = QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight
            if layout.direction() != direction:
                layout.setDirection(direction)

        room = self.width() - 24
        wrap_fields = required > room
        orient(line, wrap_fields)
        for index, caption in enumerate(captions):
            target = max(natural.values()) if wrap_fields else (
                leading if index < 2 else natural[caption]
            )
            if caption.minimumWidth() != target or caption.maximumWidth() != target:
                caption.setFixedWidth(target)
        actions, data, plot = self._action_groups
        orient(actions, data.sizeHint().width() + plot.sizeHint().width() + actions.spacing() > room)
        axis = self.display_label
        axis_width = axis.fontMetrics().horizontalAdvance(axis.text()) + 2
        for layout, left, right in self._wrapped_bars:
            minimum = left.sizeHint().width() + right.sizeHint().width() + 54
            if left is line:
                minimum=max(minimum,required+right.sizeHint().width()+60)
            if left is line and not axis.isHidden():
                minimum -= max(0, axis.minimumWidth() - axis_width)
            staggered = (left is line and wrap_fields) or (
                right is actions and actions.direction() == QBoxLayout.TopToBottom
            )
            stacked = staggered or self.width() < minimum
            orient(layout, stacked)
            if left is line and not axis.isHidden():
                target = self.spectrum_label.width() + line.spacing() - right.spacing()
                axis.setFixedWidth(max(axis_width, target) if stacked else axis_width)

    def resizeEvent(self, event):
        self._wrap_toolbars()
        super().resizeEvent(event)
        self._fit_peak_width()

    def _label(self, name):
        spec = self.specs.get(name, {})
        if spec.get("sampled"):
            from .sampled import title
            return title(name, spec)
        if spec.get("nuclei") or name == "2D NMR":
            suffix = "/".join(spec.get("nuclei", ())).strip("/")
            return tr("J 耦合关联图") + (" · " + suffix if suffix else "")
        if spec.get("nucleus"):
            from core.nmr_reference import display
            return display(spec["nucleus"]) + " NMR"
        if spec.get("show_table"):
            return f"{tr(name)} · #{spec['table']}"
        return tr(name)

    def _optical_export(self, spec, sticks):
        plot = self.plot
        if sticks:
            headers = [
                "transition",
                "output_nm",
                "output_eV",
                "output_cm^-1",
                "display_" + plot.display_unit,
                "f",
                "spectrum",
                "table",
            ]
            coords = spec["coordinates"]
            rows = [
                [
                    spec["ids"][i],
                    coords["nm"][i],
                    coords["eV"][i],
                    coords["cm⁻¹"][i],
                    x,
                    y,
                    spec["kind"],
                    spec["table"],
                ]
                for i, (x, y) in enumerate(plot.peaks)
            ]
        else:
            xs, ys, _ = plot._display_curve()
            headers = [
                "x",
                "relative_absorption_au",
                "display_unit",
                "broadening_unit",
                "FWHM",
                "shape",
                "kernel",
                "normalization",
                "spectrum",
                "table",
            ]
            details = [
                plot.display_unit,
                plot.width_unit,
                plot.fwhm,
                plot.shape,
                "unit_area" if plot.area_kernel else "unit_height",
                "global_max" if plot.normalize_curve else "none",
                spec["kind"],
                spec["table"],
            ]
            rows = [[float(x), float(y), *details] for x, y in zip(xs, ys)]
        return headers, rows
