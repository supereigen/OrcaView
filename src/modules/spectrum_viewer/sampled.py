"""ESD curve selection, units and exports shared by the viewer and preview."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QWidget,
)

from core.esd import UNITS, read_spectrum, KINDS as TITLES
from core.i18n import tr
from . import optical


def attach(specs, data):
    meta = data.get("esd")
    if not meta:
        return
    name = TITLES.get(meta.get("kind"), "ESD")
    curves = data.get("esd_curves") or []
    if not curves:
        rate = data.get("fluorescence_rate")
        ph = data.get("phosphorescence") or {}
        if rate and meta.get("kind") == "FLUOR":
            meta = dict(meta, rate=rate["rate_s"])
        if meta.get("kind") == "PHOSP":
            if ph.get("average_rate_s") is not None:
                meta = dict(meta, rate=ph["average_rate_s"], averaged=True)
            elif len(ph.get("levels", [])) == 1:
                level = ph["levels"][0]
                meta = dict(meta, rate=level["rate_s"], root=level["root"])
    if name in specs and curves:
        specs[name + " · " + tr("峰表")] = specs.pop(name)
    if name in specs:
        specs[name]["esd"] = meta
        return
    for i, curve in enumerate(curves or [None]):
        suffix = "" if not i else f" · #{i + 1}"
        root = curve.get("root") if curve else None
        if root is not None and i:
            suffix = f" · root{root}"
        if name + suffix in specs:
            suffix += f" · #{i + 1}"
        specs[name + suffix] = dict(
            esd=meta,
            trace=curve,
            peaks=[],
            ids=[],
            unit=curve["unit"] if curve else "",
            sampled=True,
            title=name,
        )


def title(key, spec):
    base = spec.get("title", key)
    root = (spec.get("trace") or {}).get("root")
    suffix = f" · root{root}" if root is not None else key.removeprefix(base)
    return tr(base) + suffix


def status(meta):
    message = {
        "rate": tr("已获得速率，未找到光谱文件。"),
        "running": tr("正在计算，尚未输出光谱。"),
        "failed": tr("计算异常结束，未生成完整光谱。"),
        "missing": tr("未找到光谱文件。"),
        "partial": tr("部分光谱文件不匹配。"),
        "mismatch": tr("光谱文件与当前作业不匹配。"),
    }.get(meta.get("state"), "")
    if meta.get("rate") is not None and meta.get("state") in ("missing", "rate", "mismatch"):
        label = tr("荧光速率") if meta.get("kind") == "FLUOR" else tr("磷光速率")
        if meta.get("averaged"):
            label = tr("磷光等权平均速率")
        if meta.get("root"):
            label += f" · IRoot {meta['root']}"
        if meta["state"] == "rate":
            message = tr("未找到光谱文件。")
        return f"{label}  {meta['rate']:.8g} s⁻¹\n{message}"
    return message


def samples(curve, part, unit):
    x = np.asarray(curve["x"], dtype=float)
    if unit != curve["unit"]:
        x = optical.convert(x, curve["unit"], unit)
        if not np.isfinite(x).all():
            raise ValueError(tr("波长换算要求正能量。"))
    y = np.asarray(curve["components"][part], dtype=float)
    return (x[::-1], y[::-1]) if x[-1] < x[0] else (x, y)


def maxima(x, y):
    """Only points of local maximum magnitude, never a second broadening."""
    mag = np.abs(y)
    ii = np.flatnonzero((mag[1:-1] > mag[:-2]) & (mag[1:-1] >= mag[2:])) + 1
    if not len(ii):
        ii = [int(np.argmax(mag))]
    return [(x[i], y[i]) for i in ii]


def raw_title(part):
    return tr("总谱") if part == "total" else part


def export_rows(spec, plot, part, original):
    curve = spec.get("trace")
    if curve and original:
        components = curve["components"]
        return [optical.axis_title(curve["unit"]), *map(raw_title, components)], list(
            zip(curve["x"], *components.values())
        )
    if curve:
        return [plot.xlabel, raw_title(part)], list(zip(*plot._trace))
    return [tr("发射波长 (nm)"), tr("强度")], [
        [x if original else x + plot.stokes_shift_nm, y] for x, y in plot.peaks
    ]


class SampleControls:
    def _build_sample_controls(self, layout):
        self._sample_state = {}
        self._sample_bar = QWidget()
        row = QHBoxLayout(self._sample_bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.component = QComboBox()
        self.trace_unit = QComboBox()
        self.trace_unit.addItems(UNITS)
        self.sample_status = QLabel()
        self.sample_status.setWordWrap(True)
        self.sample_status.setMinimumWidth(0)
        self.load_trace = QPushButton()
        self.load_trace.clicked.connect(self._choose_trace)
        for combo in (self.component, self.trace_unit):
            combo.currentIndexChanged.connect(self._sample_changed)
            combo.setMinimumWidth(116)
            row.addWidget(combo)
        self.entire = QPushButton()
        self.entire.clicked.connect(self._entire_trace)
        row.addWidget(self.sample_status, 1)
        row.addWidget(self.entire)
        row.addWidget(self.load_trace)
        self._sample_menu = QMenu(self)
        self._sample_menu.addAction("", self._export_data)
        self._sample_menu.addAction("", lambda: self._export_data(original=True))
        self._sample_bar.hide()
        layout.addWidget(self._sample_bar)
        self._sample_titles()

    def _entire_trace(self):
        if self.plot._trace is not None:
            x = self.plot._trace[0]
            self.plot.set_range(x[0], x[-1], self.plot._ymin, self.plot._ymax)

    def _sample_titles(self):
        self.entire.setText(tr("全部采样点"))
        self._sample_menu.actions()[0].setText(tr("导出显示数据…"))
        self._sample_menu.actions()[1].setText(tr("导出原始数据…"))
        self.load_trace.setText(tr("选择光谱…"))
        self.trace_unit.setAccessibleName(tr("横轴单位"))
        self.component.setAccessibleName(tr("光谱分量"))

    def _configure_sample(self, name, spec):
        self._sample_bar.setVisible(bool(spec.get("esd")))
        curve = spec.get("trace")
        for c in (self.component, self.trace_unit):
            c.setVisible(bool(curve))
        self.entire.setVisible(bool(curve) and self.trace_unit.currentText() == "nm")
        missing = bool(spec.get("sampled") and not curve)
        for w in (self.btn_data, self.btn_img, self.btn_style, self.btn_overlay, self.reset_view_button):
            w.setEnabled(not missing)
        if not spec.get("esd"):
            return None
        self.sample_status.setText(status(spec["esd"]))
        self.sample_status.setToolTip("\n".join(spec["esd"].get("files", [])))
        if not curve:
            return None
        part, unit = self._sample_state.get(name, ("total", curve["unit"]))
        if part not in curve["components"]:
            part = "total"
        with QSignalBlocker(self.component), QSignalBlocker(self.trace_unit):
            self.component.clear()
            for key in ("total", "FC", "HT"):
                if key in curve["components"]:
                    self.component.addItem(raw_title(key), key)
            self.component.setCurrentIndex(self.component.findData(part))
            self.trace_unit.setCurrentText(unit)
        info = tr("{n} 个采样点", n=len(curve["x"]))
        self.sample_status.setText(status(spec["esd"]) or info)
        self.sample_status.setToolTip(curve["file"] + "\n" + info)
        self.entire.setVisible(unit == "nm")
        return samples(curve, part, unit)

    def _sample_changed(self, *_):
        name = self.current_spec_name()
        spec = self.specs.get(name, {})
        if not spec.get("trace"):
            return
        old = self._sample_state.get(name)
        self._sample_state[name] = self.component.currentData(), self.trace_unit.currentText()
        try:
            self._on_switch(self.combo.currentIndex())
        except ValueError as exc:
            self._sample_state.pop(name, None)
            if old:
                self._sample_state[name] = old
            self._on_switch(self.combo.currentIndex())
            self.statusBar().showMessage(str(exc), 5000)

    def _choose_trace(self):
        spec = self.specs.get(self.current_spec_name(), {})
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择光谱文件"), "", "ORCA ESD (*.spectrum *.spectrum.root*)"
        )
        if not path:
            return
        expected = [
            Path(p.replace("\\", "/")).name.lower() for p in spec.get("esd", {}).get("files", [])
        ]
        if expected and Path(path).name.lower() not in expected:
            if (
                QMessageBox.question(
                    self, tr("选择光谱文件"), tr("文件名与作业记录不同。仍载入此光谱？")
                )
                != QMessageBox.Yes
            ):
                return
        try:
            curve = read_spectrum(path)
        except (ValueError, OSError) as exc:
            self.sample_status.setText(str(exc))
            return
        self.replace_sample(curve)

    def replace_sample(self, curve):
        name = self.current_spec_name()
        meta = dict(self.specs[name]["esd"], state="ready")
        self.specs[name] = dict(
            esd=meta,
            sampled=True,
            trace=curve,
            peaks=[],
            ids=[],
            unit=curve["unit"],
            title=TITLES.get(meta.get("kind"), "ESD"),
        )
        self._sample_state.pop(name, None)
        self._clear_overlay()
        self._on_switch(self.combo.currentIndex())
        self.curveLoaded.emit(curve)

    def _shift_changed(self):
        if getattr(self, "_switching_shift", False):
            return
        name = self.current_spec_name()
        spec = self.specs.get(name, {})
        if not spec.get("fluorescence"):
            return
        self._line_state.setdefault(name, {})["shift"] = self.plot.stokes_shift_nm
        rows = [(x + self.plot.stokes_shift_nm, y) for x, y in self.plot.peaks]
        self.peak_list.set_spectrum(name, spec, rows, self.peak_list.labels or [""] * len(rows))
