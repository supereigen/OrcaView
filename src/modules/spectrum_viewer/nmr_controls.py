"""1D NMR settings and transitions, independent of the optical and IR line controls."""

from __future__ import annotations

from PySide6.QtCore import QLocale, QSignalBlocker, Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QWidget,
)
from shiboken6 import isValid

from core.cancellation import CancellationToken, cancellation_scope
from core.i18n import tr
from core.nmr_reference import display, frequency
from core.tasks import run_in_background

from . import nmr_lines as profiles
from . import nmr_spin as spin
from .nmr import set_lines


def _number(minimum, maximum, decimals=3):
    field = QDoubleSpinBox()
    field.setDecimals(decimals)
    field.setRange(minimum, maximum)
    field.setKeyboardTracking(False)
    field.setSingleStep(0.1)
    field.setButtonSymbols(QDoubleSpinBox.NoButtons)
    return field


class NmrControls:
    def _build_nmr_controls(self, root):
        self._nmr_pending = None
        self.nmr_strip = QWidget()
        root.addWidget(self.nmr_strip)
        self.nmr_strip.hide()
        self.nmr_layout = QBoxLayout(QBoxLayout.LeftToRight, self.nmr_strip)
        self.nmr_layout.setContentsMargins(0, 0, 0, 0)
        self.nmr_layout.setSpacing(8)
        field = self.nmr_field = QComboBox()
        field.setEditable(True)
        field.setInsertPolicy(QComboBox.NoInsert)
        field.addItems(["300", "400", "500", "600", "700", "800"])
        validator = QDoubleValidator(0.001, 5000.0, 4, field)
        validator.setNotation(QDoubleValidator.StandardNotation)
        validator.setLocale(QLocale.c())
        field.setValidator(validator)
        field.setMinimumWidth(96)
        field.lineEdit().editingFinished.connect(self._field_changed)
        field.activated.connect(self._field_changed)
        self.nmr_observation = _number(0, 5000.0, 5)
        self.nmr_observation.setMinimumWidth(127)
        self.nmr_observation.setSuffix(" MHz")
        self.nmr_observation.valueChanged.connect(self._observed_changed)
        self.nmr_label = QLabel()
        self.observed_label = QLabel()
        self.nmr_mode = QComboBox()
        self.nmr_mode.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.nmr_mode.currentIndexChanged.connect(self._mode_changed)
        self.nmr_details = QPushButton()
        self.nmr_details.clicked.connect(self._groups)
        self.nmr_stop = QPushButton()
        self.nmr_stop.clicked.connect(self._cancel_nmr)
        self.nmr_stop.hide()
        self.nmr_pop = QPushButton("↗")
        self.nmr_pop.setFixedWidth(35)
        self.nmr_pop.clicked.connect(self.plot.popout_window)
        self.nmr_gauss_label = QLabel()
        self.nmr_gauss = _number(0.001, 5000.0)
        self.nmr_gauss.setMaximumWidth(148)
        self.nmr_gauss.setSuffix(" Hz")
        self.nmr_gauss.valueChanged.connect(self._nmr_profile_changed)
        self.nmr_gauss.hide()
        self.nmr_gauss_label.hide()
        self._nmr_groups = []
        self._nmr_frequencies = QBoxLayout(QBoxLayout.LeftToRight)
        self._nmr_frequencies.setSpacing(8)
        self.nmr_layout.addLayout(self._nmr_frequencies)
        for widgets in (
            (self.nmr_label, field),
            (self.observed_label, self.nmr_observation),
            (self.nmr_mode, self.nmr_details, self.nmr_stop, self.nmr_pop),
        ):
            pair = QHBoxLayout()
            pair.setSpacing(6)
            for widget in widgets:
                pair.addWidget(widget)
            pair.setAlignment(Qt.AlignLeft)
            target = (
                self._nmr_frequencies if len(self._nmr_groups) < 2 else self.nmr_layout
            )
            target.addLayout(pair)
            self._nmr_groups.append(pair)
        self.nmr_layout.addStretch(1)
        self._nmr_menu = QMenu(self.btn_data)
        for what in ("atoms", "lines", "curve"):
            self._nmr_menu.addAction(
                "", lambda _checked=False, action=what: self._export_nmr(action)
            )
        self._nmr_titles()

    def _nmr_titles(self):
        self.nmr_label.setText(
            tr("仪器频率（¹H）").replace("¹H", "<sup>1</sup>H") + " / MHz"
        )
        self.nmr_field.setAccessibleName(tr("仪器频率（¹H）"))
        self.nmr_field.setToolTip(tr("选择或输入 ¹H 标称频率（MHz）。"))
        self.observed_label.setText(tr("观测频率"))
        self.nmr_observation.setToolTip(tr("填写实际核种频率。输入 0 恢复自动换算。"))
        self.nmr_observation.setSpecialValueText(tr("请填写"))
        self.nmr_observation.setAccessibleName(self.observed_label.text())
        self.nmr_details.setText(tr("耦合与等价核…"))
        self.nmr_stop.setText(tr("取消"))
        self.nmr_gauss_label.setText(tr("高斯宽度"))
        self.nmr_gauss.setAccessibleName(tr("高斯半高全宽"))
        self.nmr_mode.setAccessibleName(tr("模拟"))
        self.nmr_pop.setToolTip(tr("在独立窗口中放大"))
        self.nmr_pop.setAccessibleName(self.nmr_pop.toolTip())
        for action, label in zip(
            self._nmr_menu.actions(),
            (tr("原子屏蔽与位移…"), tr("跃迁表…"), tr("导出展宽曲线…")),
        ):
            action.setText(label)

    def _fit_nmr(self):
        if hasattr(self, "nmr_strip") and not self.nmr_strip.isHidden():
            space = self.width() - 56
            widths = [pair.sizeHint().width() for pair in self._nmr_groups]
            stacked = sum(widths[:2]) + 10 > space
            self._nmr_frequencies.setDirection(
                QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight
            )
            need = sum(widths) + 28
            self.nmr_layout.setDirection(
                QBoxLayout.TopToBottom if need > space else QBoxLayout.LeftToRight
            )

    def _nmr_current(self):
        spec = self.specs.get(self.current_spec_name(), {})
        return spec if spec.get("nmr") and not spec.get("is_2d") else None

    def _configure_nmr(self, spec):
        enabled = bool(spec.get("nmr") and not spec.get("is_2d"))
        self.nmr_strip.setVisible(enabled)
        if not enabled:
            return
        options, nu = spec["options"], spec["nucleus"]
        frozen = spec.get("recorded")
        mhz = profiles.observed(nu, options)
        with (
            QSignalBlocker(self.nmr_field),
            QSignalBlocker(self.nmr_observation),
            QSignalBlocker(self.nmr_mode),
        ):
            self.nmr_field.setCurrentText(f"{options['field']:.9g}")
            self.nmr_field.setEnabled(not frozen)
            self.nmr_observation.setValue(mhz or 0.0)
            self.nmr_observation.setEnabled(
                not frozen or not frequency(nu, options["field"])
            )
            self.nmr_details.setVisible(not frozen)
            self.nmr_mode.clear()
            if frozen:
                self.nmr_mode.addItem(tr("已计算跃迁"), "recorded")
                note = tr("已使用原始跃迁，不重复裂分。")
            else:
                self.nmr_mode.addItem(
                    tr("化学位移谱") if spec["coordinate"] == "δ" else tr("屏蔽谱"),
                    "plain",
                )
                state = spin.status(spec["system"], nu, options)
                if state == "ready" and mhz:
                    self.nmr_mode.addItem(tr("J 耦合 · 自动"), "coupled")
                    self.nmr_mode.addItem(tr("自旋哈密顿量"), "exact")
                if state == "partial" and mhz:
                    self.nmr_mode.addItem(tr("仅已知 J · 近似"), "partial")
                note = {
                    "none": tr("未读取到 J 耦合常数"),
                    "partial": tr("J 数据不完整"),
                    "unsupported": tr("仅支持自旋 ½ 核的耦合模拟"),
                    "conflict": tr("耦合记录冲突"),
                    "decoupled": tr("已去耦"),
                }.get(state, "")
                if options["mode"] in ("exact", "coupled", "partial"):
                    kinds = {line.source for line in spec["lines"]}
                    note = {"first": tr("一级近似"), "spin": tr("自旋哈密顿量")}.get(
                        next(iter(kinds)) if len(kinds) == 1 else "",
                        tr("一级与强耦合分组模拟"),
                    )
                    if options["mode"] == "partial":
                        note += " · " + tr("仅已知 J · 近似")
            self.nmr_mode.setCurrentIndex(
                max(0, self.nmr_mode.findData(options["mode"]))
            )
            self.nmr_mode.setEnabled(self.nmr_mode.count() > 1)
            from PySide6.QtWidgets import QStyle, QStyleOptionComboBox

            style = QStyleOptionComboBox()
            self.nmr_mode.ensurePolished()
            self.nmr_mode.initStyleOption(style)
            field = self.nmr_mode.style().subControlRect(
                QStyle.CC_ComboBox, style, QStyle.SC_ComboBoxEditField, self.nmr_mode
            )
            chrome = max(52, style.rect.width() - field.width() + 10)
            metrics = self.nmr_mode.fontMetrics()
            widest = max(
                metrics.horizontalAdvance(self.nmr_mode.itemText(i))
                for i in range(self.nmr_mode.count())
            )
            self.nmr_mode.setMinimumWidth(widest + chrome)
            self.nmr_mode.view().setMinimumWidth(widest + chrome)
        self._nmr_menu.actions()[0].setEnabled(bool(spec["atom_rows"]))
        self._nmr_menu.actions()[2].setEnabled(bool(mhz))
        self.btn_data.setMenu(self._nmr_menu)
        if not mhz:
            note = tr("请填写观测频率，当前仅显示棒谱。")
        caption = display(nu)
        if options["decouple"] and options["mode"] != "plain":
            caption += "{" + ",".join(display(n) for n in options["decouple"]) + "}"
        if spec.get("reference") is not None:
            caption += f"   σref {'≈' if spec.get('approximate') else '='} {spec['reference']:g} ppm"
        lo, hi = profiles.limits(spec, spec["peaks"], spec["fwhm"])
        outside = sum(1 for x, _ in spec["peaks"] if not lo <= x <= hi)
        if outside:
            note = " · ".join(
                filter(None, (note, tr("范围外 {n} 条，点击峰表定位", n=outside)))
            )
        self.lbl_scale.setText(caption)
        self.lbl_scale.setToolTip(str(spec.get("coupling_source") or caption))
        self._hint.setText(
            "   ·   ".join(
                filter(
                    None,
                    (note, tr("单击选峰 · 左拖框选 · 中键平移 · 滚轮缩放 · 图外右击或双击复位")),
                )
            )
        )
        self._fit_nmr()

    def _field_changed(self, *_):
        spec = self._nmr_current()
        if not spec or spec.get("recorded") or self._nmr_pending is not None:
            return
        try:
            value = float(self.nmr_field.currentText())
        except ValueError:
            value = 0.0
        if 0.001 <= value <= 5000 and value != spec["options"]["field"]:
            self._change_nmr(
                dict(spec["options"], field=value, observed=None), shared=True
            )
        elif not 0.001 <= value <= 5000:
            self.nmr_field.setCurrentText(f"{spec['options']['field']:g}")

    def _observed_changed(self, value):
        spec = self._nmr_current()
        if spec:
            params = dict(spec["options"], observed=value or None)
            if not profiles.observed(spec["nucleus"], params) and not spec.get(
                "recorded"
            ):
                params["mode"] = "plain"
            self._change_nmr(params)

    def _mode_changed(self, *_):
        spec = self._nmr_current()
        if (
            spec
            and self.nmr_mode.currentData()
            and self._nmr_pending is None
            and spec["options"]["mode"] != self.nmr_mode.currentData()
        ):
            self._change_nmr(dict(spec["options"], mode=self.nmr_mode.currentData()))

    def _groups(self):
        from .nmr_groups import GroupsDialog

        spec = self._nmr_current()
        if not spec:
            return
        dialog = GroupsDialog(
            self, spec, allow_load=getattr(self, "allow_nmr_partner", False)
        )
        code = dialog.exec()
        if code == 2:
            self.nmrPartnerRequested.emit()
        elif code:
            self._change_nmr(dialog.options)
        dialog.deleteLater()

    def _nmr_profile_changed(self, *_):
        spec = self._nmr_current()
        if spec:
            params = dict(
                spec["options"],
                shape=self.shape.currentData(),
                width_hz=self.fwhm.value(),
                gaussian_hz=self.nmr_gauss.value(),
            )
            self._change_nmr(params)

    def _cancel_nmr(self):
        if self._nmr_pending is not None:
            self._nmr_pending.cancel()
            self._nmr_pending = None
            self._waiting_for_lines(False)
            spec = self._nmr_current()
            if spec:
                self._configure_nmr(spec)

    def _waiting_for_lines(self, waiting):
        self.nmr_stop.setVisible(waiting)
        for widget in (
            self.nmr_details,
            self.nmr_mode,
            self.nmr_field,
            self.nmr_observation,
            self.shape,
            self.fwhm,
            self.nmr_gauss,
            self.btn_data,
            self.btn_img,
        ):
            widget.setEnabled(not waiting)
        if waiting:
            self._hint.setText(tr("正在求解自旋跃迁…"))
        self._fit_nmr()

    def _change_nmr(self, options, *, shared=False, replace=None, accepted=None):
        """Keep old transitions visible until a background calculation actually succeeds."""
        self._cancel_nmr()
        active = self.current_spec_name()
        tasks = {}
        solve_keys = (
            "mode",
            "field",
            "observed",
            "groups",
            "decouple",
            "carbon_satellites",
        )
        for key, old in self.specs.items():
            if not old.get("nucleus"):
                continue
            new = dict((replace or {}).get(key, old))
            opts = dict(old["options"])
            if replace and key in replace:
                if not new.get("recorded") and opts["mode"] != "plain":
                    supported = spin.status(new["system"], new["nucleus"], opts)
                    if supported != "ready" and not (
                        supported == "partial" and opts["mode"] == "partial"
                    ):
                        opts["mode"] = "plain"
            elif key == active:
                opts = options
            elif shared and not old.get("recorded"):
                opts["field"] = options["field"]
            else:
                continue
            changes = any(old["options"].get(k) != opts[k] for k in solve_keys)
            new["options"] = opts
            calculate = bool(not old.get("recorded") and (replace or changes))
            tasks[key] = (new, calculate)
        background = any(
            calc and new["options"]["mode"] != "plain" for new, calc in tasks.values()
        )
        token = CancellationToken()

        def work():
            with cancellation_scope(token.cancelled):
                for new, calculate in tasks.values():
                    if calculate:
                        lines = spin.solve(
                            new["system"], new["nucleus"], new["options"]
                        )
                    else:
                        lines = new["lines"]
                    set_lines(new, lines)
            return tasks

        def finish(result, error):
            if not isValid(self) or token.cancelled() or self._nmr_pending is not token:
                return
            self._nmr_pending = None
            if background:
                self._waiting_for_lines(False)
            if error:
                if self._nmr_current():
                    self._configure_nmr(self._nmr_current())
                self.statusBar().showMessage(str(error), 10000)
                return
            current = self.current_spec_name()
            keep = atom = None
            if current in tasks and self.plot._nmr:
                prior = self.specs[current]
                if self.plot.selected is not None and self.plot.selected < len(
                    prior["ids"]
                ):
                    atom = prior["ids"][self.plot.selected]
                if (
                    not replace
                    or prior["coordinate"] == tasks[current][0]["coordinate"]
                ):
                    keep = self.plot._xmin, self.plot._xmax
            for key, (new, _) in tasks.items():
                self.specs[key].update(new)
            if replace:
                self._replace_correlations(replace)
                if accepted is not None:
                    accepted()
                current=self.current_spec_name()
            if current in tasks or (replace and self.specs.get(current, {}).get("nmr")):
                self._on_switch(self.combo.currentIndex())
                if keep:
                    self.plot._set_view(*keep, 0.0, self.plot._nmr_max * 1.12)
                    self.plot.update()
                if atom is not None:
                    ids = self.specs[current]["ids"]
                    matches = [
                        i
                        for i, v in enumerate(ids)
                        if v == atom or isinstance(v, tuple) and atom in v
                    ]
                    if matches:
                        index = min(
                            matches, key=lambda i: abs(i - (self.plot.selected or 0))
                        )
                        self.plot.select_peak(index, ensure_visible=False)
                        self.peak_list.select_source(index)
                    else:
                        self.plot.select_peak(None)
                        self._clear_table_selection()
            self.nmrChanged.emit(current, self.specs)

        self._nmr_pending = token
        if background:
            self._waiting_for_lines(True)
            run_in_background(work, on_done=finish)
        else:
            try:
                result = work()
            except (ValueError, ArithmeticError) as exc:
                finish(None, exc)
            else:
                finish(result, None)

    def _export_nmr(self, action):
        import file_output
        from display.save_guard import pick_output

        spec = self._nmr_current()
        if not spec:
            return
        default = f"{display(spec['nucleus'])}_NMR_{action}.csv"
        path, target = pick_output(
            self,
            tr("导出光谱数据"),
            default,
            tr("CSV (*.csv);;TXT 制表符文本 (*.txt);;所有文件 (*)"),
        )
        if not path:
            return
        snapshot = dict(spec)
        fmt = "txt" if path.lower().endswith(".txt") else "csv"

        def write():
            headers, rows, metadata = export_data(snapshot, action)
            return file_output.export_table(
                path,
                headers,
                rows,
                comments=metadata,
                fmt=fmt,
                target=target,
                overwrite=True,
            ).require_success()

        def saved(result, error):
            if isValid(self):
                self.btn_data.setEnabled(True)
                self.statusBar().showMessage(
                    tr("导出失败：{error}", error=error)
                    if error
                    else tr("已导出：{path}", path=result.path),
                    6000,
                )

        if action == "curve":
            self.btn_data.setEnabled(False)
            run_in_background(write, on_done=saved)
        else:
            try:
                saved(write(), None)
            except OSError as exc:
                saved(None, exc)


def export_data(spec, action):
    nu, options = spec["nucleus"], spec["options"]
    unit = display(nu)
    mhz = profiles.observed(nu, options)
    lorentz, gaussian = profiles.widths(nu, options)
    axis = spec["coordinate"]
    columns = [
        f"{tr('核素')} = {unit}",
        f"{tr('横轴')} = {axis} / ppm",
        f"σref (ppm) = {spec.get('reference')} ({tr('近似值') if spec.get('approximate') else tr('指定值')})",
        f"{tr('仪器频率（¹H）')} = {options['field']} MHz",
        f"{tr('观测频率')} = {mhz} MHz",
        f"{tr('线型')} = {options['shape']}",
        f"Lorentz FWHM (Hz) = {lorentz * mhz if mhz else ''}",
        f"Gaussian FWHM (Hz) = {gaussian * mhz if mhz else ''}",
        f"{tr('模拟')} = {options['mode']}",
        f"{tr('去耦')} = {','.join(map(display, options['decouple']))}",
        f"13C-labelled = {options['carbon_satellites']}",
        f"NMRCoal (Hz) = {spec.get('coalescence')}",
        f"{tr('等价核')} = "
        + " | ".join(
            f"{kind} " + ",".join(str(a + 1) for a in ids)
            for kind, ids in options.get("groups", ())
        ),
    ]
    if spec["reference"] is None:
        columns[2] = "σref (ppm) = —"
    if not spec.get("recorded"):
        columns = [line for line in columns if not line.startswith("NMRCoal")]
    else:
        columns = [
            line
            for line in columns
            if not line.startswith(("13C-labelled", tr("去耦")))
        ]
    if spec.get("coupling_source"):
        columns.append(f"J = {spec['coupling_source']}")
    if action == "atoms":
        headers = [tr("原子编号"), tr("核素"), "σ (ppm)", "δ (ppm)", "σref (ppm)"]
        rows = [
            [atom + 1, unit, sigma, x if axis == "δ" else "", ref]
            for x, atom, _, ref, sigma in spec["atom_rows"]
        ]
    elif action == "lines":
        headers = [
            tr("原子编号"),
            tr("核素"),
            f"{axis} (ppm)",
            tr("相对权重"),
            tr("模拟"),
            tr("归属"),
        ]
        rows = [
            [
                ", ".join(str(i + 1) for i in line.atoms),
                unit,
                line.ppm,
                line.area,
                line.source,
                tr("子系统")
                if line.source == "spin" and len(line.atoms) > 1
                else tr("核组")
                if len(line.atoms) > 1
                else tr("原子"),
            ]
            for line in spec["lines"]
        ]
    else:
        if not mhz:
            raise ValueError(tr("请填写观测频率，当前仅显示棒谱。"))
        default = profiles.limits(spec, spec["peaks"], spec["fwhm"])
        lo, hi, _ = profiles.bounds(default, spec["peaks"], spec["fwhm"])
        headers = [f"{axis} (ppm)", tr("相对强度 (a.u.)")]
        xs, ys = profiles.sample(
            spec["peaks"], lo, hi, (lorentz, gaussian), export=True
        )
        rows = zip(xs, ys)
    return headers, rows, columns
