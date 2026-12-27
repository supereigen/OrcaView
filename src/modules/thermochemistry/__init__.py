# -*- coding: utf-8 -*-
"""modules.thermochemistry —— 热力学性质与组合计算面板。

功能（任务书 4.12.3）：
- 展示单文件热力学量（T, P, E_el, ZPE, U, H, S, G, G-E_el）；
- 展示解析模块自动识别的「热力学组合算法」（低级别 Opt+Freq + 高级别 SP）综合结果：
  G_comp = E_high + (G_low - E_low), H_comp = E_high + (H_low - E_low)；
- 支持手动选择配对文件计算组合热力学，并经由 file_output 导出 CSV/TXT。
"""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr
import file_output
import parsing

__version__ = "0.3.0"

MODULE_INFO = {
    "id": "thermochemistry",
    "name": "热力学与组合计算",
    "category": "thermochemistry",
    "version": __version__,
    "right_panel_priority": 35,
}

KCAL_PER_EH = 627.509474
J_PER_MOL_PER_EH = 2_625_499.6395

# Grimme (2012) Quasi-RRHO 物理常数 (SI)
_PLANCK_H = 6.62607015e-34
_BOLTZMANN_K = 1.380649e-23
_LIGHT_C_CM = 2.99792458e10
_GAS_R = 8.314462618
_B_AV_SI = 1.0e-44  # 平均分子转动惯量 10^-44 kg·m^2


def compute_qrrho_delta_s(
    frequencies: list[dict] | list[float],
    temperature_k: float,
    cutoff_cm: float = 100.0,
) -> tuple[float, int]:
    """计算 Grimme (2012) Quasi-RRHO 低频熵校正 ΔS = S_qRRHO − S_RRHO (J/(mol·K))。

    返回 (delta_s_j_mol_k, n_real_modes)。仅对真实正频（ν > 1.0 cm⁻¹）积分。
    """
    t = max(1.0, float(temperature_k))
    nu0 = max(1.0, float(cutoff_cm))
    delta_s = 0.0
    n_real = 0
    for item in frequencies or ():
        if isinstance(item, dict):
            if item.get("imaginary"):
                continue
            nu = float(item.get("freq", item.get("frequency", 0.0)) or 0.0)
        else:
            nu = float(item)
        if nu <= 1.0:
            continue
        n_real += 1
        x = (_PLANCK_H * _LIGHT_C_CM * nu) / (_BOLTZMANN_K * t)
        if x > 700.0:
            s_vib = 0.0
        else:
            ex = math.exp(x)
            s_vib = _GAS_R * (x / (ex - 1.0) - math.log(1.0 - math.exp(-x)))
        mu = _PLANCK_H / (8.0 * (math.pi ** 2) * _LIGHT_C_CM * nu)
        mu_eff = (mu * _B_AV_SI) / (mu + _B_AV_SI)
        rot_arg = (8.0 * (math.pi ** 3) * mu_eff * _BOLTZMANN_K * t) / (_PLANCK_H ** 2)
        s_rot = _GAS_R * (0.5 + 0.5 * math.log(max(1e-30, rot_arg)))
        w = 1.0 / (1.0 + (nu0 / nu) ** 4)
        s_interp = w * s_vib + (1.0 - w) * s_rot
        delta_s += (s_interp - s_vib)
    return delta_s, n_real


class ThermochemistryWidget(QWidget):
    """热力学概要与组合计算面板（侧栏主入口；支持一键展开至完整频率校正与热力学分析窗口）。"""

    detailed_thermo_requested = Signal()

    def __init__(self, doc: dict | None = None, parent=None, *, recompute=None):
        self._recompute=recompute
        super().__init__(parent)
        self._doc: dict = {}
        self._detailed_available: bool = False
        self._freq_scale: float = 1.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(5)
        self.lbl_banner = QLabel(tr("热力学性质"))
        self.lbl_banner.setStyleSheet(f"font-size: 10pt; font-weight: 700; color: {T.TEXT};")
        bar.addWidget(self.lbl_banner, 1)

        self.btn_pair = QPushButton(tr("配对高精度 SP…"))
        self.btn_pair.setToolTip(tr("手动选择一个高精度单点计算 .out 与当前 Opt+Freq 组成热力学组合计算"))
        self.btn_pair.clicked.connect(self._manual_pair)
        bar.addWidget(self.btn_pair)

        self.btn_copy = QPushButton(tr("复制"))
        self.btn_copy.setToolTip(tr("复制当前热力学汇总表到剪贴板"))
        self.btn_copy.clicked.connect(self._copy_summary)
        bar.addWidget(self.btn_copy)

        self.btn_export = QPushButton(tr("导出 CSV"))
        self.btn_export.clicked.connect(self._export)
        bar.addWidget(self.btn_export)
        lay.addLayout(bar)

        # 多组合配对切换 + 温度调整重算行
        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)
        self.combo_pair = QComboBox()
        self.combo_pair.hide()
        self.combo_pair.currentIndexChanged.connect(self._on_pair_selected)
        ctrl.addWidget(self.combo_pair, 1)

        lbl_t = QLabel(tr("温度 T (K)"))
        lbl_t.setToolTip(tr("按当前温度从频率和几何重新计算。"))
        ctrl.addWidget(lbl_t)
        self.spin_temp = QDoubleSpinBox()
        self.spin_temp.setRange(1.0, 5000.0)
        self.spin_temp.setDecimals(2)
        self.spin_temp.setValue(298.15)
        self.spin_temp.setSingleStep(10.0)
        self.spin_temp.setFixedWidth(92)
        self.spin_temp.valueChanged.connect(lambda _v: self._render_rows())
        ctrl.addWidget(self.spin_temp)
        lay.addLayout(ctrl)

        # Grimme (2012) Quasi-RRHO 低频熵校正控制行（存在真实振动频率时自动显示）
        self._qrrho_bar = QWidget(self)
        ql = QHBoxLayout(self._qrrho_bar)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.setSpacing(6)
        self.chk_qrrho = QCheckBox(tr("Grimme qRRHO 低频熵校正"))
        self.chk_qrrho.setToolTip(
            tr("按 Grimme (Chem. Eur. J. 2012, 18, 9955) 阻尼插值修正低频谐振熵发散")
        )
        self.chk_qrrho.setStyleSheet(f"font-size: {T.FONT_CAPTION}pt; color: {T.TEXT_2};")
        self.chk_qrrho.toggled.connect(lambda _c: self._render_rows())
        ql.addWidget(self.chk_qrrho)
        ql.addStretch(1)
        lbl_cut = QLabel("ν₀")
        lbl_cut.setStyleSheet(f"font-size: {T.FONT_CAPTION}pt; color: {T.TEXT_3};")
        ql.addWidget(lbl_cut)
        self.spin_cutoff = QDoubleSpinBox()
        self.spin_cutoff.setRange(20.0, 400.0)
        self.spin_cutoff.setSingleStep(10.0)
        self.spin_cutoff.setDecimals(0)
        self.spin_cutoff.setValue(100.0)
        self.spin_cutoff.setSuffix(" cm⁻¹")
        self.spin_cutoff.setFixedWidth(108)
        self.spin_cutoff.valueChanged.connect(lambda _v: self._render_rows())
        ql.addWidget(self.spin_cutoff)
        self._qrrho_bar.hide()
        lay.addWidget(self._qrrho_bar)

        self.lbl_comp = QLabel("")
        self.lbl_comp.setWordWrap(True)
        self.lbl_comp.setStyleSheet(
            f"background: {T.ACCENT_SOFT}; color: {T.ACCENT_PRESSED}; border: 1px solid {T.ACCENT_RING}; "
            f"border-radius: {T.RADIUS_CONTROL}px; padding: 6px; font-size: 9pt;"
        )
        self.lbl_comp.hide()
        lay.addWidget(self.lbl_comp)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("物理量"), tr("数值 (Eh/原始)"), tr("换算 (kcal/mol)")])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.setHorizontalScrollMode(self.table.ScrollMode.ScrollPerPixel)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.table, 1)

        # 底部精简栏：简洁条件标识（可选）+ 右下角蓝色「更多信息」按钮
        self.summary_card = QFrame(self)
        self.summary_card.setObjectName("thermoBottomBar")
        self.summary_card.setStyleSheet("QFrame#thermoBottomBar { background: transparent; border: none; }")
        sc = QHBoxLayout(self.summary_card)
        sc.setContentsMargins(0, 2, 0, 0)
        sc.setSpacing(8)
        self.lbl_meta = QLabel("")
        self.lbl_meta.setStyleSheet(f"color: {T.TEXT_MUTED}; font-size: {T.FONT_CAPTION}pt; background: transparent;")
        sc.addWidget(self.lbl_meta, 1)
        self.btn_detailed = QPushButton(tr("更多信息"))
        self.btn_detailed.setCursor(Qt.PointingHandCursor)
        self.btn_detailed.setFixedHeight(28)
        self.btn_detailed.setMinimumWidth(96)
        self.btn_detailed.setToolTip(
            tr("展开完整的频率校正与热力学重算窗口：校正因子预设、准 RRHO、溶液标准态、逐模式贡献与温度扫描")
        )
        self.btn_detailed.setStyleSheet(
            f"QPushButton {{ background: {T.ACCENT}; color: {T.SURFACE}; border: 1px solid {T.ACCENT};"
            f" border-radius: {T.RADIUS_CONTROL}px; padding: 3px 14px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.ACCENT_HOVER}; border-color: {T.ACCENT_HOVER}; }}"
            f"QPushButton:disabled {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT_3}; border-color: {T.LINE}; }}"
        )
        self.btn_detailed.clicked.connect(self.detailed_thermo_requested.emit)
        self.btn_detailed.hide()
        sc.addWidget(self.btn_detailed)
        self.summary_card.hide()
        lay.addWidget(self.summary_card)

        self._rows_cache: list[list[str]] = []
        attach_retranslator(self)
        if doc:
            self.set_document(doc)

    def set_detailed_available(self, available: bool) -> None:
        self._detailed_available = bool(available)
        self.btn_detailed.setVisible(self._detailed_available)
        self._refresh_summary_card()

    def set_freq_scale(self, scale: float) -> None:
        self._freq_scale = float(scale)
        self._refresh_summary_card()
        self._render_rows()

    def on_language_changed(self) -> None:
        self._refresh_summary_card()
        self._render_rows()

    def _refresh_summary_card(self) -> None:
        parts: list[str] = []
        if abs(self._freq_scale - 1.0) > 1e-6:
            parts.append(tr("频率校正因子 {scale:.4f}", scale=self._freq_scale))
        self.lbl_meta.setText("  ·  ".join(parts))
        self.lbl_meta.setVisible(bool(parts))
        self.summary_card.setVisible(bool(parts) or self._detailed_available)

    def _on_pair_selected(self, idx: int):
        pair = self.combo_pair.itemData(idx) if idx >= 0 else None
        if pair:
            self._doc["composite_thermochemistry"] = pair
            if pair.get("temperature_k"):
                self.spin_temp.setValue(pair["temperature_k"])
        else:
            self._doc.pop("composite_thermochemistry", None)
        self._render_rows()

    def set_document(self, doc: dict):
        self._doc = doc or {}
        comp = self._doc.get("composite_thermochemistry")
        candidates = list(self._doc.get("_auto_candidates") or [])
        all_pairs = candidates or list(self._doc.get("_composite_pairs") or ([] if not comp else [comp]))
        self.combo_pair.blockSignals(True)
        self.combo_pair.clear()
        if candidates or len(all_pairs) > 1:
            self.combo_pair.addItem(tr("选择组合候选"), None)
            for p in all_pairs:
                names = [Path(p.get(f"{role}_level_path") or p.get(f"{role}_level_file") or "—")
                         for role in ("low", "high")]
                label = " + ".join(name.parent.name or name.name for name in names)
                self.combo_pair.addItem(label, p)
                self.combo_pair.setItemData(self.combo_pair.count() - 1, "\n".join(map(str, names)), Qt.ToolTipRole)
            if comp:
                for idx in range(1, self.combo_pair.count()):
                    if self.combo_pair.itemData(idx) == comp:
                        self.combo_pair.setCurrentIndex(idx)
                        break
            self.combo_pair.show()
        else:
            self.combo_pair.hide()
        self.combo_pair.blockSignals(False)

        # 初始化温度为输出文件原始温度
        ref_t = None
        if comp and comp.get("temperature_k") is not None:
            ref_t = float(comp["temperature_k"])
        else:
            thermos = self._doc.get("thermochemistry") or []
            if thermos and thermos[-1].get("temperature_k") is not None:
                ref_t = float(thermos[-1]["temperature_k"])
        if ref_t is not None:
            self.spin_temp.blockSignals(True)
            self.spin_temp.setValue(ref_t)
            self.spin_temp.blockSignals(False)

        freqs = self._doc.get("frequencies") or []
        self._has_real_freqs = any(
            (not f.get("imaginary")) and float(f.get("freq", f.get("frequency", 0.0)) or 0.0) > 1.0
            for f in freqs if isinstance(f, dict)
        )
        self._qrrho_bar.setVisible(self._has_real_freqs)
        self._refresh_summary_card()
        self._render_rows()

    def _render_rows(self):
        rows: list[list[str]] = []
        comp = self._doc.get("composite_thermochemistry")
        target_t = float(self.spin_temp.value())
        source=comp or self._doc
        ref=comp.get("reference",comp) if comp else (self._doc.get("thermochemistry") or [{}])[-1]
        model=ref.get("qrrho")
        cutoff_cm = float(self.spin_cutoff.value())
        if (model is True and not self.chk_qrrho.isChecked()) or (
            model is not True and getattr(self, "_fixed_quasi", False)
        ):
            from PySide6.QtCore import QSignalBlocker

            with QSignalBlocker(self.chk_qrrho):
                self.chk_qrrho.setChecked(model is True)
        self._fixed_quasi = model is True
        use_qrrho = self.chk_qrrho.isChecked() and not self._fixed_quasi
        if self._fixed_quasi and ref.get("qrrho_reference_cm") is not None:
            from PySide6.QtCore import QSignalBlocker

            with QSignalBlocker(self.spin_cutoff):
                self.spin_cutoff.setValue(ref["qrrho_reference_cm"])
        self.chk_qrrho.setEnabled(model is not True)
        self.spin_cutoff.setEnabled(use_qrrho)
        self.chk_qrrho.setText(tr("已应用 ORCA qRRHO") if model is True else tr("重算 qRRHO"))
        self.chk_qrrho.setToolTip(
            tr("输出已含 qRRHO。可在详细窗口更换模型。")
            if model is True
            else tr("按当前温度从频率和几何重新计算。")
        )
        self._qrrho_bar.setVisible(bool(source.get("frequencies")))
        if comp and comp.get("scf_unknown"):
            names=[tr("低级别") if k=="low" else tr("高级别") for k in comp["scf_unknown"]]
            rows.append([tr("SCF 状态未注明")," / ".join(names),"—"])
        if comp:
            for mode,freq in comp.get("imaginary_modes",[]):
                rows.append([tr("虚频模式 {mode}",mode=mode),f"{freq:g} cm⁻¹" if freq is not None else "—","—"])
        if ref.get("temperature_k") is not None:
            model_label = "ORCA qRRHO" if model else "RRHO" if model is False else tr("未注明")
            rows.append([tr("原始模型"), model_label, "—"])
            for label, key, unit in (
                (tr("频率缩放"), "frequency_scale", ""),
                (tr("低频截断"), "cutoff_cm", "cm⁻¹"),
                (tr("qRRHO 参考频率"), "qrrho_reference_cm", "cm⁻¹"),
            ):
                if ref.get(key) is not None:
                    rows.append([label,f"{ref[key]:g} {unit}".strip(),"—"])

        if comp:
            self.lbl_banner.setText(tr("热力学组合"))
            low = comp.get("low_level_path") or comp.get("low_level_file") or "—"
            high = comp.get("high_level_path") or comp.get("high_level_file") or "—"
            self.lbl_comp.setText(
                tr("热校正：{low} · {route}\n单点能：{high} · {hroute}\n分子式：{formula} · 几何 RMSD：{rmsd:.4f} Å",
                   low=Path(low).parent.name or Path(low).name,
                   route=comp.get("low_level_route") or "—",
                   high=Path(high).parent.name or Path(high).name,
                   hroute=comp.get("high_level_route") or "—",
                   formula=comp.get("formula"),
                   rmsd=comp.get("geometry_rmsd_ang", 0))
            )
            self.lbl_comp.setToolTip(f"{low}\n{high}")
            self.lbl_comp.show()
            def _add_eh(name: str, val):
                if val is not None:
                    rows.append([name, f"{val:.8f} Eh", f"{val * KCAL_PER_EH:.3f}"])
            g_comp = comp.get("composite_gibbs_eh")
            h_comp = comp.get("composite_enthalpy_eh")
            s_j = comp.get("entropy_j_mol_k")
            orig_t = comp.get("temperature_k")
            _add_eh(tr("组合吉布斯自由能 G_comp"), g_comp)
            _add_eh(tr("组合焓 H_comp"), h_comp)
            _add_eh(tr("组合内能 U_comp"), comp.get("composite_u_eh"))
            _add_eh(tr("组合零点能 E_ZPE_comp"), comp.get("composite_zpe_eh"))
            _add_eh(tr("单点电子能"), comp.get("e_high_eh"))
            _add_eh(tr("频率计算电子能"), comp.get("e_low_eh"))
            _add_eh(tr("自由能校正 G_corr"), comp.get("gibbs_corr_eh"))
            _add_eh(tr("焓校正 H_corr"), comp.get("enthalpy_corr_eh"))
            _add_eh(tr("零点能 ZPE"), comp.get("zpe_eh"))
            if s_j is not None:
                rows.append([tr("总熵 S"), f"{s_j:.3f} J/(mol·K)", "—"])
            if orig_t is not None:
                rows.append([tr("原始计算温度 T0"), f"{orig_t:.2f} K", "—"])
        else:
            self.lbl_banner.setText(tr("热力学性质"))
            self.lbl_comp.hide()
            thermos = self._doc.get("thermochemistry") or []
            if thermos:
                t = thermos[-1]
                def _add(name: str, val, unit="Eh", conv=True):
                    if val is not None:
                        c_str = f"{val * KCAL_PER_EH:.3f}" if conv else "—"
                        rows.append([name, f"{val:.8f} {unit}" if unit == "Eh" else f"{val:.3f} {unit}", c_str])
                _add(tr("原始计算温度 T0"), t.get("temperature_k"), "K", False)
                _add(tr("压力 P"), t.get("pressure_atm"), "atm", False)
                pg = t.get("point_group")
                sigma = t.get("symmetry_number")
                if pg or sigma:
                    sym_val = f"{pg} (σ = {sigma})" if (pg and sigma) else (str(pg) if pg else f"σ = {sigma}")
                    rows.append([tr("点群与对称数"), sym_val, "—"])
                _add(tr("电子能 E(el)"), t.get("electronic_energy_eh") or self._doc.get("final_energy"))
                _add(tr("零点能 ZPE"), t.get("zpe_eh"))
                _add(tr("热内能 U"), t.get("inner_energy_eh"))
                _add(tr("总焓 H"), t.get("enthalpy_eh"))
                _add(tr("吉布斯自由能 G"), t.get("gibbs_eh"))
                _add(tr("自由能校正 G - E(el)"), t.get("gibbs_corr_eh"))
                _add(tr("总熵 S"), t.get("entropy_j_mol_k"), "J/(mol·K)", False)

        if comp:
            if comp.get("pressure_atm") is not None:
                rows.append([tr("压力 P"), f"{comp['pressure_atm']:g} atm", "—"])
            rows.append(
                [
                    tr("介质 · 热校正 / 单点"),
                    " → ".join(str(comp.get(k) or "—") for k in ("low_medium", "high_medium")),
                    "—",
                ]
            )
        changed = bool(ref.get("temperature_k") and abs(target_t - ref["temperature_k"]) > 0.005)
        if changed or use_qrrho or abs(self._freq_scale - 1) > 1e-6:
            values = None
            if self._recompute:
                try:
                    values = self._recompute(
                        source, ref, target_t, cutoff_cm, quasi=use_qrrho, scale=self._freq_scale
                    )
                except (ArithmeticError, ValueError, TypeError):
                    values = None
            if values:
                name = "qRRHO" if use_qrrho or model else "RRHO"
                for key in ("g", "h"):
                    v = values[key]
                    rows.append(
                        [
                            f"{name} · {key.upper()} ({target_t:.2f} K)",
                            f"{v:.8f} Eh",
                            f"{v * KCAL_PER_EH:.3f}",
                        ]
                    )
                rows.append([f"{name} · S ({target_t:.2f} K)", f"{values['s']:.3f} J/(mol·K)", "—"])
            else:
                rows.append(
                    [tr("qRRHO 重算") if use_qrrho else tr("温度重算"), tr("缺少重算所需数据"), "—"]
                )
        if ref.get("temperature_k") is not None:
            for values in rows:
                if ("Eh" in values[1] or "J/(mol" in values[1]) and " K)" not in values[0]:
                    values[0] += f" ({ref['temperature_k']:.2f} K)"
        self._rows_cache = rows
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for c, txt in enumerate(r):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter if c > 0 else Qt.AlignLeft | Qt.AlignVCenter)
                it.setToolTip(txt)
                self.table.setItem(i, c, it)
        self.btn_export.setEnabled(bool(rows))
        self.btn_copy.setEnabled(bool(rows))

    def _copy_summary(self):
        if not self._rows_cache:
            return
        lines = [f"{tr('物理量')}\t{tr('数值 (Eh/原始)')}\t{tr('换算 (kcal/mol)')}"]
        lines.extend("\t".join(r) for r in self._rows_cache)
        if QApplication.clipboard() is not None:
            QApplication.clipboard().setText("\n".join(lines))

    def _manual_pair(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择单点输出文件"), "", tr("ORCA 输出 (*.out *.log);;所有文件 (*)"))
        if not path:
            return
        from core.tasks import run_in_background
        original = self._doc
        snap = dict(original)
        self._pair_request = getattr(self, "_pair_request", 0) + 1
        request = self._pair_request

        def pair():
            other = parsing.parse_file(path, write_json=False, summary_only=True)
            return parsing.detect_composite_pairs([snap, other], single_point_only=True, explicit=True)

        def finished(pairs, err):
            from shiboken6 import isValid
            if not isValid(self) or self._doc is not original or request != self._pair_request:
                return
            if pairs:
                original["composite_thermochemistry"] = pairs[0]
                self.set_document(original)
            else:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, tr("组合计算"), str(err) if err else tr("请选择正常结束、构型和电子态一致的单点输出。"))

        run_in_background(pair, on_done=finished)

    def _export(self):
        if not self._rows_cache:
            return
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出热力学表"), "thermochemistry.csv", "CSV (*.csv);;TXT (*.txt)")
        if not path:
            return
        fmt = "txt" if path.lower().endswith(".txt") else "csv"
        result = file_output.export_table(
            path, ["Quantity", "Value", "kcal/mol"], self._rows_cache,
            fmt=fmt, overwrite=True, target=guard,
        )
        if not result.ok:
            from PySide6.QtWidgets import QMessageBox
            from core.i18n import tr as translate
            QMessageBox.warning(self, translate("导出失败"), result.message)


def build_widget(doc: dict | None = None, parent=None, *, recompute=None) -> ThermochemistryWidget:
    return ThermochemistryWidget(doc, parent=parent,recompute=recompute)
