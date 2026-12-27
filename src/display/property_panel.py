"""Values with provenance, explicit limits and a separate transient layer."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
)
from shiboken6 import isValid

from core import display_labels
from core import display_properties as properties
from core import spatial_groups as geometry
from core.cancellation import CancellationToken
from core.i18n import tr
from core.tasks import run_in_background

from .style_editor import button, note, row


class PropertyPanel:
    def __init__(self, editor, layout):
        self.parent = editor
        self.session = editor.session
        self.layer = editor.layer
        self.token = None
        self.record = None
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        layout.addLayout(self.form)
        self.source = QComboBox()
        self.source.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(14)
        self.form.addRow(tr("原子属性"), self.source)
        self.component = QComboBox()
        for label, key in ((tr("模长"), "norm"), ("X", "x"), ("Y", "y"), ("Z", "z")):
            self.component.addItem(label, key)
        self.form.addRow(tr("分量"), self.component)
        self.origin = QLineEdit()
        self.origin.setText(", ".join(str(i + 1) for i in self.session.selection()))
        self.origin.setPlaceholderText(tr("留空使用几何中心"))
        self.form.addRow(tr("参考原子"), self.origin)
        self.mode = QComboBox()
        self.form.addRow(tr("振动模式"), self.mode)
        self.frame = QComboBox()
        self.form.addRow(tr("参考帧"), self.frame)
        self.scope = QComboBox()
        self.scope.addItem(tr("当前结构"), "all")
        self.scope.addItem(tr("所选原子"), "selection")
        self.form.addRow(tr("应用于"), self.scope)
        self.cutoff = QDoubleSpinBox()
        self.cutoff.setRange(0.0, 100.0)
        self.cutoff.setSuffix(" Å")
        self.cutoff.setSpecialValueText(tr("已有连接"))
        self.form.addRow(tr("近邻距离"), self.cutoff)
        self.reverse = QCheckBox(tr("反转色带"))
        self.safe = QCheckBox(tr("色觉友好"))
        self.fixed = QCheckBox(tr("固定范围"))
        self.lock = QCheckBox(tr("跨帧锁定色标"))
        self.lock.setChecked(True)
        self.lo, self.hi = QDoubleSpinBox(), QDoubleSpinBox()
        for spin in (self.lo, self.hi):
            spin.setDecimals(6)
            spin.setRange(-1.0e8, 1.0e8)
            spin.setKeyboardTracking(False)
            spin.setButtonSymbols(QDoubleSpinBox.NoButtons)
            spin.setEnabled(False)
            self.fixed.toggled.connect(spin.setEnabled)
            spin.valueChanged.connect(self.remap)
        self.hi.setValue(1.0)
        self.lo.setAccessibleName(tr("最小值"))
        self.hi.setAccessibleName(tr("最大值"))
        self.form.addRow(self.fixed, row(self.lo, QLabel("–"), self.hi))
        layout.addLayout(row(self.reverse, self.safe, None))
        layout.addWidget(self.lock)
        self.explanation = note()
        layout.addWidget(self.explanation)
        self.summary = note()
        layout.addWidget(self.summary)
        self.apply = button(tr("按属性着色"), self.calculate)
        self.actions = row(
            self.apply,
            button(tr("恢复范围"), self.reset),
            button(tr("退出属性着色"), self.clear),
        )
        layout.addLayout(self.actions)
        layout.addStretch()
        self.refresh()
        self.source.currentIndexChanged.connect(self._visibility)
        self.reverse.clicked.connect(self.remap)
        self.fixed.clicked.connect(self.remap)
        self.safe.clicked.connect(self.remap)
        self.lock.clicked.connect(self.remap)
        self.cutoff.valueChanged.connect(self._inputs_changed)
        self.scope.currentIndexChanged.connect(self._inputs_changed)
        self.mode.currentIndexChanged.connect(self._inputs_changed)
        self.frame.currentIndexChanged.connect(self._inputs_changed)
        self.component.currentIndexChanged.connect(self._inputs_changed)
        self.origin.textEdited.connect(self._inputs_changed)

    def _inputs_changed(self, *args):
        self.record = None

    def refresh(self):
        self.cutoff.setSpecialValueText(tr("已有连接"))
        self.summary.setText(display_labels.generated(self.summary.text()))
        meta = self.session.meta
        old = self.source.currentData()
        with QSignalBlocker(self.source):
            self.source.clear()
            for key, records in (meta.get("charges") or {}).items():
                if records:
                    self.source.addItem(
                        tr("电荷布居") + " · " + key.title(), "charge:" + key
                    )
            for key, records in (meta.get("spin_population") or {}).items():
                if records:
                    self.source.addItem(
                        tr("自旋布居") + " · " + key.title(), "spin:" + key
                    )
            for label, key in (
                (tr("配位数"), "coord"),
                (tr("到中心距离"), "radial"),
                (tr("到轴距离"), "axis"),
                (tr("到平面距离"), "plane"),
                (tr("有符号平面距离"), "signed"),
            ):
                self.source.addItem(label, key)
            if len(meta.get("frames") or []) > 1:
                self.source.addItem(tr("优化位移"), "step")
            if meta.get("normal_modes"):
                self.source.addItem(tr("振动幅度"), "vibration")
            for key, label in (("gradient", tr("梯度")), ("force", tr("力"))):
                if meta.get(key + "_vectors") and meta.get(key + "_unit"):
                    self.source.addItem(label, key)
            old_frame, old_mode = self.frame.currentData(), self.mode.currentData()
            self.frame.clear()
            for i in range(len(meta.get("frames") or [])):
                self.frame.addItem(str(i + 1), i)
            self.mode.clear()
            for k, v in enumerate(meta.get("normal_modes") or []):
                self.mode.addItem(f"#{v['mode']} · {v.get('freq', 0):.2f} cm⁻¹", k)
            self.frame.setCurrentIndex(max(0, self.frame.findData(old_frame)))
            self.mode.setCurrentIndex(max(0, self.mode.findData(old_mode)))
            wave, index = self._orbital()
            if wave is not None and index is not None:
                spin = wave.orbitals[index].spin
                n = sum(orb.spin == spin for orb in wave.orbitals[: index + 1])
                self.source.addItem(f"Mulliken · {spin} #{n}", "orbital")
            self.source.setCurrentIndex(max(0, self.source.findData(old)))
        self._visibility()
        self.restore_options()

    def restore_options(self):
        prop = self.layer.data.get("property")
        if (
            not prop
            or self.layer.data["mode"] != "property"
            or self.layer.property_hidden
        ):
            return
        key = prop.get("method")
        idx = self.source.findData(key)
        if idx < 0:
            return
        with QSignalBlocker(self.source):
            self.source.setCurrentIndex(idx)
        self._visibility()
        params = prop.get("params") or {}
        if key == "step":
            self.frame.setCurrentIndex(
                max(0, self.frame.findData(params.get("reference")))
            )
        if key == "coord":
            self.cutoff.setValue(params.get("cutoff", 0.0))
        if key in ("radial", "plane", "axis", "signed"):
            self.origin.setText(
                ", ".join(
                    str(i + 1) for i in self.layer.indices(params.get("centers", ()))
                )
            )
        if key == "vibration":
            self.mode.setCurrentIndex(max(0, self.mode.findData(prop.get("vibration"))))
        if key in ("gradient", "force"):
            self.component.setCurrentIndex(
                max(0, self.component.findData(prop.get("component")))
            )
        self.fixed.setChecked(prop.get("fixed", False))
        self.lock.setChecked(prop.get("lock", True))
        self.reverse.setChecked(prop.get("reverse", False))
        self.safe.setChecked(prop.get("safe", False))
        with QSignalBlocker(self.lo), QSignalBlocker(self.hi):
            self.lo.setValue(prop["bounds"][0])
            self.hi.setValue(prop["bounds"][1])
        self.summary.setText(
            tr("无数据 {n}", n=prop["missing"])
            + " · "
            + tr("截断 {n}", n=prop["clipped"])
        )
        values = [prop["values"].get(uid, np.nan) for uid in self.layer.ids]
        scope = (
            self.layer.indices(prop["values"])
            if len(prop["values"]) != len(self.layer.ids)
            else None
        )
        with QSignalBlocker(self.scope):
            self.scope.setCurrentIndex(int(scope is not None))
        self.record = (
            values,
            prop["unit"],
            prop["diverging"],
            prop["title"],
            scope,
            key,
        )

    def _orbital(self):
        panel = self.session.doc.get("orbital_panel")
        wave = getattr(panel, "molden", None)
        levels = getattr(panel, "levels_widget", None)
        if not wave or levels is None or getattr(levels, "_uco", False):
            return None, None
        idx = levels.current_orbital_index()
        if (
            idx is not None
            and 0 <= idx < len(wave.orbitals)
            and wave.symbols == self.session.symbols
            and np.allclose(wave.coords, self.session.start_coords, atol=0.003, rtol=0)
        ):
            return wave, idx
        return None, None

    def _visibility(self, *_):
        key = self.source.currentData()
        self.form.setRowVisible(self.component, key in ("force", "gradient"))
        self.form.setRowVisible(
            self.origin, key in ("radial", "axis", "plane", "signed")
        )
        self.form.setRowVisible(self.mode, key == "vibration")
        self.form.setRowVisible(self.frame, key == "step")
        self.form.setRowVisible(self.cutoff, key == "coord")
        self.explanation.setText(
            {
                "coord": tr("按有效连接计数。指定距离时统计该距离内的其他原子。"),
                "step": tr("与指定帧按相同原子顺序刚体对齐后求位移。"),
                "orbital": tr("单条分子轨道的 Mulliken 原子贡献，可为负。"),
                "vibration": tr("使用所选模式的相对位移矢量模长。"),
                "axis": tr("指定两个原子确定轴，或用多个原子拟合。"),
                "plane": tr("指定三个不共线原子或用选区拟合平面。"),
                "signed": tr("按参考原子顺序确定法向。"),
            }.get(key, "")
        )
        self.source.setToolTip(self.source.currentText())
        self.record = None

    def _values(self, key):
        session = self.session
        meta = session.meta
        xyz = session.start_coords
        if ":" in key:
            kind, method = key.split(":", 1)
            rows = meta["charges" if kind == "charge" else "spin_population"][method]
            return (
                properties.values_for(rows, session.symbols, kind),
                "e" if kind == "charge" else "α−β",
                True,
            )
        if key in properties.LIVE:
            reference = None
            if key == "step":
                reference = session.reference_coords(self.frame.currentData())
                if reference is None:
                    raise ValueError(tr("原子映射已变化，请重新选择。"))
            selected = (
                geometry.atom_list(self.origin.text(), len(xyz))
                if key not in ("step", "coord")
                else []
            )
            return properties.spatial_values(
                key,
                xyz,
                session.bonds,
                selected,
                cutoff=self.cutoff.value(),
                reference=reference,
            )
        if key == "vibration":
            displacements = meta["normal_modes"][self.mode.currentData()]["vectors"]
            from core.mode_vectors import column_array
            return np.linalg.norm(column_array(displacements), axis=1), tr("相对值"), False
        if key in ("force", "gradient"):
            vector = np.asarray(meta[key + "_vectors"])
            component = self.component.currentData()
            return (
                np.linalg.norm(vector, axis=1)
                if component == "norm"
                else vector[:, "xyz".index(component)],
                meta[key + "_unit"],
                component != "norm",
            )
        raise ValueError(tr("没有可用的原子属性。"))

    def cancel(self):
        if self.token is not None:
            self.token.cancel()
            self.token = None
        self.apply.setText(tr("按属性着色"))

    def calculate(self):
        if self.token:
            self.cancel()
            return
        key = self.source.currentData()
        try:
            self.session.require()
            title = self.source.currentText()
            if key == "step":
                title += " · " + self.frame.currentText()
            if key == "vibration":
                title += " · " + self.mode.currentText()
            if key in ("force", "gradient"):
                title += " · " + self.component.currentText()
            if key == "coord" and self.cutoff.value():
                title += f" ≤ {self.cutoff.value():g} Å"
            scope = (
                self.session.selection()
                if self.scope.currentData() == "selection"
                else None
            )
            if scope == []:
                raise ValueError(tr("请选择原子。"))
            if key == "orbital":
                wave, index = self._orbital()
                if wave is None:
                    raise ValueError(tr("原子映射已变化，请重新选择。"))
                self.token = token = CancellationToken()
                self.apply.setText(tr("取消"))

                def ready(result, error):
                    if not isValid(self.parent) or self.token is not token:
                        return
                    self.cancel()
                    if error:
                        self.parent.message(str(error), error=True)
                    elif (
                        self.session.valid()
                        and self._orbital() == (wave, index)
                        and key == self.source.currentData()
                    ):
                        self.record = (result, "", True, title, scope, key)
                        self.remap()

                run_in_background(
                    properties.projection, (wave, index), on_done=ready, token=token
                )
                return
            values, unit, div = self._values(key)
            self.record = (values, unit, div, title, scope, key)
            self.remap()
        except (ValueError, IndexError, KeyError) as exc:
            self.parent.message(str(exc), error=True)

    def remap(self, *_):
        if self.record is None:
            return
        try:
            self.session.require()
            values, unit, div, title, scope, key = self.record
            bounds = (
                (self.lo.value(), self.hi.value()) if self.fixed.isChecked() else None
            )
            prop = properties.paint(
                self.layer.ids,
                values,
                title,
                unit,
                diverging=div,
                fixed=bounds,
                scope=scope,
                method=key,
                reverse=self.reverse.isChecked(),
                safe_colors=self.safe.isChecked(),
                source=str((self.session.meta.get("origin") or {}).get("job", "")),
                stamp=self.session.source,
            )
            prop["lock"] = self.lock.isChecked()
            prop["safe"] = self.safe.isChecked()
            prop["fixed"] = self.fixed.isChecked()
            prop["frame"] = self.session.host._frame_idx
            prop["calculation"] = self.layer.calculation
            if key == "vibration":
                prop["vibration"] = self.mode.currentData()
            if key in ("gradient", "force"):
                prop["component"] = self.component.currentData()
            old = self.layer.data.get("property") or {}
            prop["base"] = (
                old.get("base", "element")
                if self.layer.data["mode"] == "property"
                else self.layer.data["mode"]
            )
            if key in properties.LIVE:
                centers = (
                    geometry.atom_list(self.origin.text(), len(values))
                    if key not in ("step", "coord")
                    else []
                )
                prop["params"] = {
                    "centers": [self.layer.ids[i] for i in centers],
                    "reference": self.frame.currentData(),
                    "cutoff": self.cutoff.value(),
                }
            self.layer.property_hidden = False
            if not self.fixed.isChecked():
                with QSignalBlocker(self.lo), QSignalBlocker(self.hi):
                    self.lo.setValue(prop["bounds"][0])
                    self.hi.setValue(prop["bounds"][1])
            self.layer.data.update(mode="property", property=prop)
            self.summary.setText(
                tr("无数据 {n}", n=prop["missing"])
                + " · "
                + tr("截断 {n}", n=prop["clipped"])
            )
            self.parent.message()
            self.parent.changed()
        except ValueError as exc:
            self.parent.message(str(exc), error=True)

    def reset(self):
        self.fixed.setChecked(False)
        self.reverse.setChecked(False)
        self.remap()

    def clear(self):
        self.cancel()
        old = self.layer.data.get("property") or {}
        self.layer.data.update(mode=old.get("base", "element"), property=None)
        self.layer.property_hidden = False
        self.record = None
        self.summary.clear()
        self.parent.changed()
