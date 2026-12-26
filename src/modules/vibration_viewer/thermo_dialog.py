# -*- coding: utf-8 -*-
"""vibration_viewer.thermo_dialog —— 频率校正与热力学分析窗口（Qt 6，模块自包含）。

在已解析的谐振频率基础上重新计算 ZPE / U / H / S / G 校正：
- 频率与零点能校正因子（内置文献预设或自定义）；
- 温度、压力、溶液标准态浓度；
- 低频模式处理（谐振子 / 提升至截止频率 / 准 RRHO）；
- 小虚频按实频处理阈值、转动对称数、自旋多重度；
- 逐模式贡献、温度扫描、与输出文件原值对照，可复制与导出。
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QScrollArea, QSizePolicy,
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSpinBox, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import file_output
from core import ui_tokens as T
from core.i18n import tr
from modules.vibration_viewer.thermo import (
    COMMON_SCALE_FACTORS, ThermoSettings, compute_thermo, scan_temperatures,
)

_EH_KCAL = 627.509474
_EH_KJ = 2625.4996395
TXT = T.TEXT
DIM = T.TEXT_MUTED
ACCENT = T.ACCENT
WARN = T.DANGER

LOWFREQ_CHOICES: list[tuple[str, str]] = [
    ("harmonic", "谐振子（不处理）"),
    ("raise", "提升至截止频率"),
    ("grimme", "准 RRHO（熵插值）"),
    ("grimme_hg", "准 RRHO（熵与内能插值）"),
    ("molecular", "qRRHO · ORCA"),
]


def _item(text: str, align=Qt.AlignRight | Qt.AlignVCenter) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setTextAlignment(align)
    return it


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(True)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    t.verticalHeader().setDefaultSectionSize(24)
    t.setStyleSheet(
        f"QTableWidget {{ border:1px solid {T.LINE}; font-size:12px; gridline-color:{T.BORDER_SUBTLE};"
        f" background:{T.SURFACE}; color:{T.TEXT};"
        f" alternate-background-color:{T.SURFACE_ALT}; }}"
        f" QHeaderView::section {{ background:{T.CHROME}; color:{T.TEXT_2}; border:none;"
        f" border-bottom:1px solid {T.LINE}; padding:4px; font-weight:600; }}")
    return t


class ThermoDialog(QDialog):
    """频率校正与热力学分析（非模态）。"""

    freqScaleChanged = Signal(float)
    modeActivated = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("频率校正与热力学分析"))
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setModal(False)
        area = self.screen().availableGeometry()
        self.resize(min(980, max(460,area.width()-36)),min(644,max(340, area.height()-70)))
        self._symbols: list[str] = []
        self._coords = []
        self._frequencies: list[dict] = []
        self._e_el: float | None = None
        self._reference: dict | None = None
        self._result = None
        self._suspend = False
        self._build()
        from core.i18n import attach_retranslator
        attach_retranslator(self)
        for combo in (self.cmb_preset,self.cmb_state,self.cmb_low):
            combo.currentTextChanged.connect(combo.setToolTip)
        self._fit_forms()

    # ------------------------------------------------------------ UI
    def _spin(self, lo, hi, val, dec, step, suffix="") -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(dec)
        s.setSingleStep(step)
        s.setValue(val)
        s.setKeyboardTracking(False)
        if suffix:
            s.setSuffix(suffix)
        s.valueChanged.connect(self.recompute)
        return s

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 10)
        root.setSpacing(8)
        split = QSplitter(Qt.Horizontal)
        root.addWidget(split, 1)

        # ---- 参数
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        lv.setSpacing(8)

        g_scale = QGroupBox(tr("频率校正"))
        fs = QFormLayout(g_scale)
        fs.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.cmb_preset = QComboBox()
        for _label, factor, _cite in COMMON_SCALE_FACTORS:
            self.cmb_preset.addItem("", factor)
        self.cmb_preset.addItem("", None)
        self._label_presets()
        self.cmb_preset.currentIndexChanged.connect(self._on_preset)
        fs.addRow(tr("预设"), self.cmb_preset)
        self.spin_freq = self._spin(0.5, 1.5, 1.0, 4, 0.001)
        self.spin_freq.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin_freq.setKeyboardTracking(False)
        self.spin_freq.setToolTip(tr("谐振频率乘以该因子后用于振动热力学与光谱"))
        self.spin_freq.valueChanged.connect(self._on_freq_value)
        fs.addRow(tr("频率校正因子"), self.spin_freq)
        zrow = QVBoxLayout()
        self.spin_zpe = self._spin(0.5, 1.5, 1.0, 4, 0.001)
        self.spin_zpe.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin_zpe.setKeyboardTracking(False)
        self.spin_zpe.setEnabled(False)
        self.chk_zpe_same = QCheckBox(tr("沿用频率因子"))
        self.chk_zpe_same.setChecked(True)
        self.chk_zpe_same.toggled.connect(self._on_zpe_same)
        zrow.addWidget(self.spin_zpe, 1)
        zrow.addWidget(self.chk_zpe_same)
        fs.addRow(tr("零点能校正因子"), zrow)
        lv.addWidget(g_scale)

        g_cond = QGroupBox(tr("热力学条件"))
        fc = QFormLayout(g_cond)
        fc.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.spin_t = self._spin(1.0, 5000.0, 298.15, 2, 1.0, " K")
        fc.addRow(tr("温度"), self.spin_t)
        self.spin_p = self._spin(1e-4, 1e4, 1.0, 4, 0.1, " atm")
        fc.addRow(tr("压力"), self.spin_p)
        self.cmb_state = QComboBox()
        self.cmb_state.addItem(tr("气相（按压力）"), "gas")
        self.cmb_state.addItem(tr("溶液（按浓度）"), "solution")
        self.cmb_state.currentIndexChanged.connect(self._on_state)
        fc.addRow(tr("标准态"), self.cmb_state)
        self.spin_c = self._spin(1e-4, 100.0, 1.0, 4, 0.1, " mol/L")
        self.spin_c.setEnabled(False)
        fc.addRow(tr("浓度"), self.spin_c)
        lv.addWidget(g_cond)

        g_low = QGroupBox(tr("低频与虚频"))
        fl = QFormLayout(g_low)
        fl.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.cmb_low = QComboBox()
        for key, label in LOWFREQ_CHOICES:
            short = {"grimme":tr("准 RRHO · 熵"),"grimme_hg":tr("准 RRHO · 熵和内能")}
            self.cmb_low.addItem(short.get(key,tr(label)),key)
            self.cmb_low.setItemData(self.cmb_low.count()-1,tr(label),Qt.ToolTipRole)
        self.cmb_low.setCurrentIndex(2)
        self.cmb_low.setToolTip(tr("低频振动模式的熵与内能处理方式"))
        self.cmb_low.currentIndexChanged.connect(self.recompute)
        fl.addRow(tr("低频处理"), self.cmb_low)
        self.spin_cut = self._spin(0.0, 1000.0, 100.0, 1, 10.0, " cm⁻¹")
        fl.addRow(tr("截止频率"), self.spin_cut)
        self.spin_imag = self._spin(0.0, 1000.0, 0.0, 1, 10.0, " cm⁻¹")
        self.spin_imag.setToolTip(tr("绝对值低于该阈值的虚频按实频计入；为 0 时全部虚频不计入"))
        fl.addRow(tr("虚频按实频阈值"), self.spin_imag)
        lv.addWidget(g_low)

        g_mol = QGroupBox(tr("分子参数"))
        fm = QFormLayout(g_mol)
        fm.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.spin_sigma = QSpinBox()
        self.spin_sigma.setRange(1, 60)
        self.spin_sigma.setKeyboardTracking(False)
        self.spin_sigma.valueChanged.connect(self.recompute)
        fm.addRow(tr("转动对称数"), self.spin_sigma)
        self.spin_mult = QSpinBox()
        self.spin_mult.setRange(1, 20)
        self.spin_mult.setKeyboardTracking(False)
        self.spin_mult.valueChanged.connect(self.recompute)
        fm.addRow(tr("自旋多重度"), self.spin_mult)
        lv.addWidget(g_mol)

        self.btn_defaults = QPushButton(tr("恢复默认参数"))
        self.btn_defaults.setToolTip(tr("恢复与输出文件热化学部分一致的默认设置"))
        self.btn_defaults.clicked.connect(self.reset_defaults)
        lv.addWidget(self.btn_defaults)
        lv.addStretch(1)
        self._forms = (fs, fc, fl, fm)
        self._form_scroll = QScrollArea()
        self._form_scroll.setWidgetResizable(True)
        self._form_scroll.setFrameShape(QFrame.NoFrame)
        self._form_scroll.setWidget(left)
        self._form_scroll.setMinimumSize(216, 145)
        split.addWidget(self._form_scroll)

        # ---- 结果
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(6, 0, 0, 0)
        rv.setSpacing(6)
        self.lbl_info = QLabel("")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setStyleSheet(f"color:{DIM}; font-size:11.5px;")
        rv.addWidget(self.lbl_info)
        self.tabs = QTabWidget()
        self.tbl_summary = _table([tr("项目"), "kcal/mol", "kJ/mol", "Eh"])
        self.tbl_modes = _table([tr("模式"), tr("原始频率\ncm⁻¹"), tr("计算频率\ncm⁻¹"), tr("处理方式"),
                                 "ZPE\nkcal/mol", tr("热振动能\nkcal/mol"), tr("熵\nJ/(mol·K)"),
                                 "Cv\nJ/(mol·K)"])
        self.tbl_modes.horizontalHeader().setFixedHeight(38)
        self.tbl_modes.cellDoubleClicked.connect(self._on_mode_double)
        self.tabs.addTab(self.tbl_summary, tr("结果汇总"))
        self.tabs.addTab(self.tbl_modes, tr("模式贡献"))
        self.tabs.addTab(self._build_scan(), tr("温度扫描"))
        rv.addWidget(self.tabs, 1)
        self.lbl_error = QLabel("")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setStyleSheet(f"color:{WARN}; font-size:11.5px;")
        self.lbl_error.hide()
        rv.addWidget(self.lbl_error)
        self._results_scroll = QScrollArea()
        self._results_scroll.setWidgetResizable(True)
        self._results_scroll.setFrameShape(QFrame.NoFrame)
        self._results_scroll.setWidget(right)
        self._results_scroll.setMinimumSize(180, 145)
        split.addWidget(self._results_scroll)
        self._split = split
        split.setChildrenCollapsible(False)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([386, 590])

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet(f"color:{T.LINE};")
        root.addWidget(line)
        bar = QHBoxLayout()
        bar.addStretch(1)
        self.btn_copy = QPushButton(tr("复制"))
        self.btn_copy.clicked.connect(self.copy_current)
        self.btn_export = QPushButton(tr("导出…"))
        self.btn_export.clicked.connect(self.export_current)
        self.btn_close = QPushButton(tr("关闭"))
        self.btn_close.clicked.connect(self.close)
        for b in (self.btn_copy, self.btn_export, self.btn_close):
            b.setMinimumWidth(86)
            bar.addWidget(b)
        root.addLayout(bar)

    def _build_scan(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(6, 6, 6, 6)
        row = QHBoxLayout()
        self.scan_from = QDoubleSpinBox()
        self.scan_to = QDoubleSpinBox()
        self.scan_step = QDoubleSpinBox()
        for s, val in ((self.scan_from, 198.15), (self.scan_to, 398.15), (self.scan_step, 25.0)):
            s.setRange(1.0, 5000.0)
            s.setDecimals(2)
            s.setValue(val)
            s.setSuffix(" K")
        row.addWidget(QLabel(tr("起始")))
        row.addWidget(self.scan_from)
        row.addWidget(QLabel(tr("终止")))
        row.addWidget(self.scan_to)
        row.addStretch(1)
        v.addLayout(row)
        row=QHBoxLayout()
        row.addWidget(QLabel(tr("步长")))
        row.addWidget(self.scan_step)
        self.btn_scan = QPushButton(tr("计算"))
        self.btn_scan.clicked.connect(self.run_scan)
        row.addWidget(self.btn_scan)
        row.addStretch(1)
        v.addLayout(row)
        self.tbl_scan = _table([tr("温度\nK"), "ZPE\nkcal/mol", tr("H 校正\nkcal/mol"), "T·S\nkcal/mol",
                                tr("G 校正\nkcal/mol"), "S\nJ/(mol·K)", "Cv\nJ/(mol·K)"])
        self.tbl_scan.horizontalHeader().setFixedHeight(38)
        v.addWidget(self.tbl_scan, 1)
        return w

    # ------------------------------------------------------------ 数据
    def set_context(self, symbols, coords, frequencies, *, electronic_energy_eh=None,
                    multiplicity=1, symmetry_number=None, point_group=None,
                    reference: dict | None = None, freq_scale: float | None = None,
                    masses=None):
        self._symbols = list(symbols or [])
        self._masses = list(masses) if masses and len(masses) == len(self._symbols) else None
        self._coords = [list(c) for c in (coords or [])]
        self._frequencies = list(frequencies or [])
        self._e_el = electronic_energy_eh
        self._reference = reference
        self._point_group = point_group
        self._suspend = True
        self.spin_mult.setValue(max(1, int(multiplicity or 1)))
        self.spin_sigma.setValue(max(1, int(symmetry_number or 1)))
        if reference and reference.get("temperature_k"):
            self.spin_t.setValue(float(reference["temperature_k"]))
        if reference and reference.get("pressure_atm"):
            self.spin_p.setValue(float(reference["pressure_atm"]))
        if reference and reference.get("qrrho") is not None:
            self.cmb_low.setCurrentIndex(4 if reference["qrrho"] else 0)
            self.spin_cut.setValue(reference.get("qrrho_reference_cm") or 100.0)
        else:
            self.cmb_low.setCurrentIndex(2)
            self.spin_cut.setValue(100.)
        if freq_scale is not None:
            self._apply_scale(freq_scale)
        self._defaults = (int(symmetry_number or 1), max(1, int(multiplicity or 1)),
                          float((reference or {}).get("temperature_k") or 298.15),
                          float((reference or {}).get("pressure_atm") or 1.0))
        self._suspend = False
        self.recompute()

    def _label_presets(self) -> None:
        """按当前语言设置校正因子预设的显示文本与文献提示（数据不变）。"""
        for i, (label, factor, cite) in enumerate(COMMON_SCALE_FACTORS):
            text = tr(label)
            if factor != 1.0:
                text = tr("{label}（{factor:.4f}）", label=text, factor=factor)
            self.cmb_preset.setItemText(i, text)
            self.cmb_preset.setItemData(i, tr(cite) if cite else None, Qt.ToolTipRole)
        self.cmb_preset.setItemText(len(COMMON_SCALE_FACTORS), tr("自定义"))

    def _fit_forms(self):
        from display.ui_kit import align_field_labels

        labels = []
        for form in self._forms:
            form.setHorizontalSpacing(8)
            form.setVerticalSpacing(8)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for i in range(form.rowCount()):
                item = form.itemAt(i, QFormLayout.LabelRole)
                if item and isinstance(item.widget(), QLabel):
                    labels.append(item.widget())
        align_field_labels(labels, floor=96, limit=122)
        for combo in (self.cmb_preset, self.cmb_state, self.cmb_low):
            combo.setMinimumContentsLength(8)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumWidth(115)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            combo.view().setMinimumWidth(
                max(
                    combo.fontMetrics().horizontalAdvance(combo.itemText(i))
                    for i in range(combo.count())
                )
                + 44
            )
            combo.setToolTip(combo.currentText())
        form_width = min(383, max(315, self._form_scroll.widget().minimumSizeHint().width() + 16))
        self._split.setSizes([form_width, max(200, self.width() - form_width - 32)])

    def on_language_changed(self) -> None:
        """语言切换：按新语言重填预设、结果表与说明（静态控件由 attach_retranslator 统一重译）。"""
        self._label_presets()
        self._fit_forms()
        self.recompute()

    def has_context(self) -> bool:
        return bool(self._symbols and self._frequencies)

    def _apply_scale(self, value: float):
        value = round(float(value), 4)
        self.spin_freq.blockSignals(True)
        self.spin_freq.setValue(value)
        self.spin_freq.blockSignals(False)
        self._sync_preset(value)
        if self.chk_zpe_same.isChecked():
            self.spin_zpe.blockSignals(True)
            self.spin_zpe.setValue(value)
            self.spin_zpe.blockSignals(False)

    def set_freq_scale(self, value: float):
        """外部（振动面板）修改频率校正因子时同步，不回发信号。"""
        if abs(self.spin_freq.value() - float(value)) < 1e-9:
            return
        self._apply_scale(value)
        self.recompute()

    def _sync_preset(self, value: float):
        idx = next((i for i in range(self.cmb_preset.count())
                    if self.cmb_preset.itemData(i) is not None
                    and abs(float(self.cmb_preset.itemData(i)) - value) < 5e-5),
                   self.cmb_preset.count() - 1)
        self.cmb_preset.blockSignals(True)
        self.cmb_preset.setCurrentIndex(idx)
        self.cmb_preset.blockSignals(False)

    def reset_defaults(self):
        sigma, mult, t, p = getattr(self, "_defaults", (1, 1, 298.15, 1.0))
        self._suspend = True
        self._apply_scale(1.0)
        self.chk_zpe_same.setChecked(True)
        self.spin_t.setValue(t)
        self.spin_p.setValue(p)
        self.cmb_state.setCurrentIndex(0)
        self.spin_c.setValue(1.0)
        ref = self._reference or {}
        self.cmb_low.setCurrentIndex(4 if ref.get("qrrho") else 0 if ref.get("qrrho") is False else 2)
        self.spin_cut.setValue(ref.get("qrrho_reference_cm") or 100.)
        self.spin_imag.setValue(0.0)
        self.spin_sigma.setValue(sigma)
        self.spin_mult.setValue(mult)
        self._suspend = False
        self.freqScaleChanged.emit(1.0)
        self.recompute()

    def settings(self) -> ThermoSettings:
        return ThermoSettings(
            temperature=self.spin_t.value(),
            pressure_atm=self.spin_p.value(),
            concentration_molar=(self.spin_c.value()
                                 if self.cmb_state.currentData() == "solution" else None),
            freq_scale=self.spin_freq.value(),
            zpe_scale=None if self.chk_zpe_same.isChecked() else self.spin_zpe.value(),
            lowfreq=self.cmb_low.currentData(),
            lowfreq_cutoff=self.spin_cut.value(),
            minimum_frequency=((self._reference or {}).get("cutoff_cm") or 0.0)
                if self.cmb_low.currentData()=="molecular" else 0.0,
            imag_as_real_below=self.spin_imag.value(),
            symmetry_number=self.spin_sigma.value(),
            spin_multiplicity=self.spin_mult.value(),
        )

    # ------------------------------------------------------------ 事件
    def _on_preset(self, idx: int):
        factor = self.cmb_preset.itemData(idx)
        if factor is None:
            return
        self._apply_scale(float(factor))
        self.freqScaleChanged.emit(float(factor))
        self.recompute()

    def _on_freq_value(self, value: float):
        self._sync_preset(value)
        if self.chk_zpe_same.isChecked():
            self.spin_zpe.blockSignals(True)
            self.spin_zpe.setValue(value)
            self.spin_zpe.blockSignals(False)
        if not self._suspend:
            self.freqScaleChanged.emit(float(value))

    def _on_zpe_same(self, on: bool):
        self.spin_zpe.setEnabled(not on)
        if on:
            self.spin_zpe.blockSignals(True)
            self.spin_zpe.setValue(self.spin_freq.value())
            self.spin_zpe.blockSignals(False)
        self.recompute()

    def _on_state(self, _idx: int):
        sol = self.cmb_state.currentData() == "solution"
        self.spin_c.setEnabled(sol)
        self.spin_p.setEnabled(not sol)
        self.recompute()

    def _on_mode_double(self, row: int, _col: int):
        it = self.tbl_modes.item(row, 0)
        if it is not None and it.data(Qt.UserRole) is not None:
            self.modeActivated.emit(int(it.data(Qt.UserRole)))

    # ------------------------------------------------------------ 计算
    def recompute(self, *_):
        if self._suspend or not self.has_context():
            return
        try:
            res = compute_thermo(self._symbols, self._coords, self._frequencies,
                                 self.settings(), self._e_el, getattr(self, "_masses", None))
        except ValueError as exc:
            self._result = None
            self.lbl_error.setText(tr(str(exc)))
            self.lbl_error.show()
            return
        self.lbl_error.hide()
        self._result = res
        self.tbl_scan.setRowCount(0)   # 参数变化后旧的温度扫描结果作废，需重新计算
        self._fill_summary(res)
        self._fill_modes(res)
        self._fill_info(res)

    def result(self):
        return self._result

    def _fill_summary(self, res):
        rows: list[tuple[str, float | None, str]] = [
            (tr("零点能 ZPE"), res.zpe_eh, "e"),
            (tr("热力学能校正 U"), res.u_corr_eh, "e"),
            (tr("焓校正 H"), res.h_corr_eh, "e"),
            (tr("熵项 T·S"), res.ts_eh, "e"),
            (tr("吉布斯自由能校正 G"), res.g_corr_eh, "e"),
        ]
        if res.electronic_energy_eh is not None:
            rows += [(tr("电子能 E"), res.electronic_energy_eh, "abs"),
                     ("E + ZPE", res.electronic_energy_eh + res.zpe_eh, "abs"),
                     (tr("热力学能 U"), res.totals.get("U"), "abs"),
                     (tr("焓 H"), res.totals.get("H"), "abs"),
                     (tr("吉布斯自由能 G"), res.totals.get("G"), "abs")]
        s_total = res.s_trans + res.s_rot + res.s_vib + res.s_elec
        cv_total = res.cv_trans + res.cv_rot + res.cv_vib + res.cv_elec
        ent = [(tr("总熵 S"), s_total), (tr("　平动熵"), res.s_trans), (tr("　转动熵"), res.s_rot),
               (tr("　振动熵"), res.s_vib), (tr("　电子熵"), res.s_elec),
               (tr("定容热容 Cv"), cv_total)]
        t = self.tbl_summary
        t.setHorizontalHeaderLabels([tr("项目"),"kcal/mol", "kJ/mol", "Eh"])
        t.setRowCount(len(rows) + len(ent) + 1)
        r = 0
        for label, val, kind in rows:
            t.setItem(r, 0, _item(label, Qt.AlignLeft | Qt.AlignVCenter))
            if val is None:
                for c in (1, 2, 3):
                    t.setItem(r, c, _item("—"))
            elif kind == "abs":
                t.setItem(r, 1, _item("—"))
                t.setItem(r, 2, _item("—"))
                t.setItem(r, 3, _item(f"{val:.8f}"))
            else:
                t.setItem(r, 1, _item(f"{val * _EH_KCAL:.3f}"))
                t.setItem(r, 2, _item(f"{val * _EH_KJ:.3f}"))
                t.setItem(r, 3, _item(f"{val:.8f}"))
            r += 1
        for c, text in enumerate((tr("熵与热容"), "cal/(mol·K)", "J/(mol·K)", "")):
            it = _item(text, Qt.AlignLeft | Qt.AlignVCenter if not c else Qt.AlignCenter)
            font = it.font()
            font.setBold(True)
            it.setFont(font)
            t.setItem(r, c, it)
        r += 1
        for label, val in ent:
            t.setItem(r, 0, _item(label, Qt.AlignLeft | Qt.AlignVCenter))
            t.setItem(r, 1, _item(f"{val / 4.184:.3f}"))
            t.setItem(r, 2, _item(f"{val:.3f}"))
            t.item(r, 1).setToolTip("cal/(mol·K)")
            t.item(r,2).setToolTip("J/(mol·K)")
            t.setItem(r, 3, _item(""))
            r += 1

    def _fill_modes(self, res):
        t = self.tbl_modes
        t.setRowCount(len(res.modes))
        for r, m in enumerate(res.modes):
            c0 = _item(str(m.index), Qt.AlignCenter)
            c0.setData(Qt.UserRole, m.index)
            t.setItem(r, 0, c0)
            t.setItem(r, 1, _item(f"{m.freq_input:.2f}"))
            t.setItem(r, 2, _item(f"{m.freq_used:.2f}" if m.freq_used else "—"))
            t.setItem(r, 3, _item(tr(m.treatment), Qt.AlignCenter))
            t.setItem(r, 4, _item(f"{m.zpe_eh * _EH_KCAL:.4f}"))
            t.setItem(r, 5, _item(f"{m.u_eh * _EH_KCAL:.4f}"))
            t.setItem(r, 6, _item(f"{m.s_j_mol_k:.3f}"))
            t.setItem(r, 7, _item(f"{m.cv_j_mol_k:.3f}"))

    def _fill_info(self, res):
        parts = [tr("分子质量 {mass:.4f} amu", mass=res.mass_amu),
                 tr("线性分子") if res.linear else tr("非线性分子")]
        if getattr(self, "_point_group", None):
            parts.append(tr("点群 {group}", group=self._point_group))
        if res.rot_temperatures_k:
            temperatures = " / ".join(f"{x:.3f}" for x in res.rot_temperatures_k)
            parts.append(tr("转动温度 {temperatures} K", temperatures=temperatures))
        if res.n_ignored_imag:
            parts.append(tr("<span style='color:{color}'>{count} 个虚频未计入</span>",
                            color=WARN, count=res.n_ignored_imag))
        ref = self._reference or {}
        g_ref = ref.get("gibbs_corr_eh")
        if ref.get("temperature_k") and abs(res.settings.temperature-ref["temperature_k"])>0.005:
            parts.append(tr("原始温度 {t:.2f} K", t=ref["temperature_k"]))
        elif g_ref is not None:
            diff = (res.g_corr_eh - g_ref) * _EH_KCAL
            delta = f"{diff:+.2g}" if 0 < abs(diff) < .0005 else f"{diff:+.3f}"
            parts.append(tr("输出 G 校正 {reference:.3f} kcal/mol · Δ {delta}",reference=g_ref*_EH_KCAL,delta=delta))
        parts.insert(0,f"{res.settings.temperature:.2f} K")
        self.lbl_info.setText(" · ".join(parts))

    def run_scan(self):
        if not self.has_context():
            return
        t0, t1, dt = self.scan_from.value(), self.scan_to.value(), max(0.01, self.scan_step.value())
        if t1 < t0:
            t0, t1 = t1, t0
        n_points = int((t1 - t0) / dt + 1e-9) + 1
        if n_points > 2000:
            self.lbl_error.setText(tr("温度扫描点数为 {count}，超过上限 2000，请增大步长或缩小范围。", count=n_points))
            self.lbl_error.show()
            return
        temps = [round(t0 + k * dt, 4) for k in range(n_points)]
        try:
            results = scan_temperatures(self._symbols, self._coords, self._frequencies,
                                        replace(self.settings()), temps, self._e_el,
                                        getattr(self, "_masses", None))
        except ValueError as exc:
            self.lbl_error.setText(tr(str(exc)))
            self.lbl_error.show()
            return
        tb = self.tbl_scan
        tb.setRowCount(len(results))
        for r, res in enumerate(results):
            s_total = res.s_trans + res.s_rot + res.s_vib + res.s_elec
            cv_total = res.cv_trans + res.cv_rot + res.cv_vib + res.cv_elec
            vals = [f"{res.settings.temperature:.2f}", f"{res.zpe_eh * _EH_KCAL:.3f}",
                    f"{res.h_corr_eh * _EH_KCAL:.3f}", f"{res.ts_eh * _EH_KCAL:.3f}",
                    f"{res.g_corr_eh * _EH_KCAL:.3f}", f"{s_total:.3f}", f"{cv_total:.3f}"]
            for c, v in enumerate(vals):
                tb.setItem(r, c, _item(v))

    # ------------------------------------------------------------ 输出
    def _current_table(self) -> QTableWidget:
        return (self.tbl_summary, self.tbl_modes, self.tbl_scan)[self.tabs.currentIndex()]

    @staticmethod
    def _table_data(t: QTableWidget) -> tuple[list[str], list[list[str]]]:
        headers = [(t.horizontalHeaderItem(c).text() if t.horizontalHeaderItem(c) else "")
                   .replace("\n", " ") for c in range(t.columnCount())]
        rows = [[(t.item(r, c).text().strip() if t.item(r, c) else "")
                 for c in range(t.columnCount())] for r in range(t.rowCount())]
        return headers, rows

    def copy_current(self):
        headers, rows = self._table_data(self._current_table())
        text = "\n".join("\t".join(r) for r in [headers] + rows)
        QGuiApplication.clipboard().setText(text)

    def export_current(self):
        headers, rows = self._table_data(self._current_table())
        if not rows:
            return
        name = ("热力学汇总", "模式贡献", "温度扫描")[self.tabs.currentIndex()]
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出表格"), f"{name}.csv", tr("CSV 表格 (*.csv);;制表符分隔文本 (*.txt)"))
        if not path:
            return
        fmt = file_output.normalize_format("", path)
        result = file_output.export_table(path, headers, rows, fmt=fmt, overwrite=True, target=guard)
        if not result.ok:
            from PySide6.QtWidgets import QMessageBox
            from core.i18n import tr as translate
            QMessageBox.warning(self, translate("导出失败"), result.message)
