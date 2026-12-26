# -*- coding: utf-8 -*-
"""modules.em_properties —— 电磁与磁共振性质模块（极化率 / 磁化率 / 超精细耦合）。

统一收纳三类非常用电磁响应性质（任务书 4.12.3）：
1. 静态极化率张量 α（Polarizability）与各向同性值
2. 磁化率张量 χ（Magnetizability）与各向同性值
3. EPR 电子 g 张量与核超精细耦合张量（Hyperfine Coupling A-tensor / A_iso）
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import file_output
from core import ui_tokens as T
from core.i18n import attach_retranslator, tr

__version__ = "0.2.0"

MODULE_INFO = {
    "id": "em_properties",
    "name": "电磁与磁共振性质",
    "category": "em_properties",
    "version": __version__,
    "right_panel_priority": 90,
}

_EM_CALC_LABELS: tuple[tuple[str, str], ...] = (
    ("pol", "极化率 α"),
    ("mag", "磁化率 χ"),
    ("epr", "超精细耦合"),
)


def has_em_data(doc: dict) -> bool:
    return bool(doc.get("polarizability") or doc.get("magnetizability") or doc.get("epr"))


def _fill_tensor(tbl: QTableWidget, tensor: list[list[float]] | None):
    tbl.setRowCount(3)
    tbl.setColumnCount(3)
    tbl.setHorizontalHeaderLabels(["X", "Y", "Z"])
    tbl.setVerticalHeaderLabels(["X", "Y", "Z"])
    tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    tbl.setEditTriggers(QTableWidget.NoEditTriggers)
    for r in range(3):
        for c in range(3):
            val = f"{tensor[r][c]:.6f}" if tensor else "—"
            it = QTableWidgetItem(val)
            it.setTextAlignment(Qt.AlignCenter)
            tbl.setItem(r, c, it)


class EMPropertiesWidget(QWidget):
    """极化率 / 磁化率 / EPR 超精细耦合统一展示面板（仅显已计算子页 + 公共顶栏导出 + 3D 联动）。"""

    color_requested = Signal(list)   # list[dict]: [{"index": i, "a_iso": val}, ...]
    clear_color_requested = Signal()
    labels_requested = Signal(object)  # list[str] | None -> 3D 原子 A_iso 标注
    atom_selected = Signal(int)      # 0-based atom index -> 3D highlight
    calc_input_requested = Signal(str)  # "em:pol" | "em:mag" | "em:epr"

    def __init__(self, doc: dict | None = None, parent=None):
        super().__init__(parent)
        self._hfc_rows: list[dict] = []
        self._doc: dict = {}
        self._missing_keys: list[str] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        # 公共顶栏：导出按钮对全部电磁子页始终可见可用
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        self.lbl_title = QLabel(tr("电磁与磁共振性质"))
        self.lbl_title.setStyleSheet(f"font-size: 9.5pt; font-weight: 700; color: {T.TEXT};")
        self.lbl_title.setWordWrap(True)
        top_bar.addWidget(self.lbl_title, 1)
        self.btn_export = QPushButton(tr("导出 CSV/TXT…"))
        self.btn_export.clicked.connect(self._export_table)
        top_bar.addWidget(self.btn_export)
        lay.addLayout(top_bar)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideRight)
        lay.addWidget(self.tabs, 1)

        # 1. 极化率页
        self._p_page = QWidget()
        pl = QVBoxLayout(self._p_page)
        self.lbl_pol = QLabel("")
        self.lbl_pol.setStyleSheet(f"font-size: 9pt; font-weight: 600; color: {T.TEXT};")
        pl.addWidget(self.lbl_pol)
        self.tbl_pol = QTableWidget(3, 3)
        pl.addWidget(self.tbl_pol)
        pl.addStretch(1)

        # 2. 磁化率页
        self._m_page = QWidget()
        ml = QVBoxLayout(self._m_page)
        self.lbl_mag = QLabel("")
        self.lbl_mag.setStyleSheet(f"font-size: 9pt; font-weight: 600; color: {T.TEXT};")
        ml.addWidget(self.lbl_mag)
        self.tbl_mag = QTableWidget(3, 3)
        ml.addWidget(self.tbl_mag)
        ml.addStretch(1)

        # 3. EPR & 超精细耦合页
        self._e_page = QWidget()
        el = QVBoxLayout(self._e_page)
        self.lbl_g = QLabel("")
        self.lbl_g.setStyleSheet(f"font-size: 9pt; font-weight: 600; color: {T.TEXT};")
        el.addWidget(self.lbl_g)
        self.tbl_hfc = QTableWidget(0, 4)
        self.tbl_hfc.setHorizontalHeaderLabels([tr("核序号"), tr("元素"), "A_iso (MHz)", tr("对角主值 (MHz)")])
        self.tbl_hfc.verticalHeader().setVisible(False)
        self.tbl_hfc.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_hfc.setEditTriggers(QTableWidget.NoEditTriggers)
        for label in (self.lbl_pol, self.lbl_mag, self.lbl_g):
            label.setWordWrap(True)
        self.tbl_hfc.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.tbl_hfc.setHorizontalScrollMode(self.tbl_hfc.ScrollMode.ScrollPerPixel)
        self.tbl_hfc.cellClicked.connect(self._on_hfc_clicked)
        el.addWidget(self.tbl_hfc, 1)

        hfc_bar = QHBoxLayout()
        self.chk_label_hfc = QCheckBox(tr("3D 标注 A_iso"))
        self.chk_label_hfc.setToolTip(tr("在三维视图中直接于对应核上标注超精细耦合常数 A_iso (MHz)"))
        self.chk_label_hfc.toggled.connect(self._on_label_hfc_toggled)
        hfc_bar.addWidget(self.chk_label_hfc)
        self.chk_pin = QCheckBox(tr("叠加显示"))
        self.chk_pin.setChecked(False)
        self.chk_pin.setToolTip(tr("切换分析页时保留超精细耦合着色与三维标注"))
        self.chk_pin.setStyleSheet(f"font-size: 10.5px; color: {T.TEXT_MUTED};")
        hfc_bar.addWidget(self.chk_pin)
        hfc_bar.addStretch(1)
        el.addLayout(hfc_bar)
        hfc_bar=QHBoxLayout()
        self.btn_color_hfc = QPushButton(tr("按 A_iso 着色"))
        self.btn_color_hfc.clicked.connect(lambda: self.color_requested.emit(list(self._hfc_rows)))
        hfc_bar.addWidget(self.btn_color_hfc)
        self.btn_clear_color = QPushButton(tr("取消着色"))
        self.btn_clear_color.clicked.connect(self.clear_color_requested.emit)
        hfc_bar.addWidget(self.btn_clear_color)
        hfc_bar.addStretch(1)
        el.addLayout(hfc_bar)

        self.lbl_empty = QLabel(tr("本次 ORCA 输出未包含极化率、磁化率或 EPR 性质计算结果。"))
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.setStyleSheet(
            f"color: {T.TEXT_2}; font-size: 9pt; background: {T.SURFACE_ALT}; "
            f"border: 1px solid {T.LINE}; border-radius: 6px; padding: 10px;"
        )
        self.lbl_empty.hide()
        lay.addWidget(self.lbl_empty)

        # 未计算电磁性质：直接提供一键生成对应输入文件按钮（不再显示命令行关键词提示）
        self.missing_card = QFrame(self)
        self.missing_card.setObjectName("emMissingCard")
        self.missing_card.setStyleSheet(
            f"QFrame#emMissingCard {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        mv = QVBoxLayout(self.missing_card)
        mv.setContentsMargins(10, 8, 10, 8)
        mv.setSpacing(6)
        self.lbl_missing = QLabel(tr("生成未计算项输入文件"))
        self.lbl_missing.setStyleSheet(f"color: {T.TEXT_2}; font-size: 8.5pt; font-weight: 600; background: transparent; border: none;")
        mv.addWidget(self.lbl_missing)
        from PySide6.QtWidgets import QGridLayout
        mbtn_row = QGridLayout()
        mbtn_row.setContentsMargins(0, 0, 0, 0)
        mbtn_row.setSpacing(6)
        self._missing_btns: dict[str, QPushButton] = {}
        for k, raw_lbl in _EM_CALC_LABELS:
            btn = QPushButton(tr(raw_lbl), self.missing_card)
            btn.setFixedHeight(25)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background: {T.SURFACE}; color: {T.ACCENT}; border: 1px solid {T.ACCENT_RING};"
                " border-radius: 5px; padding: 0 9px; font-size: 8.3pt; font-weight: 600; }"
                f"QPushButton:hover {{ background: {T.ACCENT_SOFT}; border-color: {T.ACCENT}; }}"
            )
            btn.clicked.connect(lambda _c=False, ek=k: self.calc_input_requested.emit(f"em:{ek}"))
            self._missing_btns[k] = btn
            i=len(self._missing_btns)-1
            mbtn_row.addWidget(btn,i//2,i%2)
        mv.addLayout(mbtn_row)
        self.missing_card.hide()
        self.btn_missing = self.missing_card
        lay.addWidget(self.missing_card)

        attach_retranslator(self)
        if doc:
            self.set_document(doc)

    def on_language_changed(self) -> None:
        self.lbl_title.setText(tr("电磁与磁共振性质"))
        self.btn_export.setText(tr("导出 CSV/TXT…"))
        self.tbl_hfc.setHorizontalHeaderLabels([tr("核序号"), tr("元素"), "A_iso (MHz)", tr("对角主值 (MHz)")])
        self.chk_label_hfc.setText(tr("3D 标注 A_iso"))
        self.chk_label_hfc.setToolTip(tr("在三维视图中直接于对应核上标注超精细耦合常数 A_iso (MHz)"))
        self.chk_pin.setText(tr("叠加显示"))
        self.chk_pin.setToolTip(tr("切换分析页时保留超精细耦合着色与三维标注"))
        self.btn_color_hfc.setText(tr("按 A_iso 着色"))
        self.btn_clear_color.setText(tr("取消着色"))
        self.lbl_empty.setText(tr("本次 ORCA 输出未包含极化率、磁化率或 EPR 性质计算结果。"))
        self.lbl_missing.setText(tr("生成未计算项输入文件"))
        for k, raw_lbl in _EM_CALC_LABELS:
            self._missing_btns[k].setText(tr(raw_lbl))
        if self._doc:
            self.set_document(self._doc)

    def _on_hfc_clicked(self, row: int, _col: int) -> None:
        it = self.tbl_hfc.item(row, 0)
        if it is None:
            return
        idx = it.data(Qt.UserRole)
        if isinstance(idx, int) and idx >= 0:
            self.atom_selected.emit(idx)

    def is_pinned(self) -> bool:
        return bool(self.chk_pin.isChecked())

    def clear_3d_overlays(self) -> None:
        if self.chk_label_hfc.isChecked():
            self.chk_label_hfc.blockSignals(True)
            self.chk_label_hfc.setChecked(False)
            self.chk_label_hfc.blockSignals(False)
            self.labels_requested.emit(None)
        self.clear_color_requested.emit()

    def _on_label_hfc_toggled(self, checked: bool) -> None:
        if not checked or not self._hfc_rows:
            self.labels_requested.emit(None)
            return
        n = len(self._doc.get("geometry") or [])
        max_idx = max((int(r.get("index", 0)) for r in self._hfc_rows), default=-1)
        n = max(n, max_idx + 1)
        labels = [""] * n
        for r in self._hfc_rows:
            idx = int(r.get("index", -1))
            if 0 <= idx < n and r.get("a_iso") is not None:
                labels[idx] = f"{float(r['a_iso']):+.2f}"
        self.labels_requested.emit(labels)

    def _export_table(self):
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出电磁与磁共振性质"), "em_properties.csv", "CSV (*.csv);;TXT (*.txt)"
        )
        if not path:
            return
        fmt = "txt" if path.lower().endswith(".txt") else "csv"
        headers = ["Category", "AtomIndex(1-based)", "Element", "Value", "Unit", "Detail"]
        rows: list[list] = []
        pol = self._doc.get("polarizability") or {}
        if pol.get("isotropic") is not None:
            rows.append(["Polarizability_iso", "", "", pol["isotropic"], "a.u.", str(pol.get("tensor") or "")])
        mag = self._doc.get("magnetizability") or {}
        if mag.get("isotropic") is not None:
            rows.append(["Magnetizability_iso", "", "", mag["isotropic"], "a.u.", str(mag.get("tensor") or "")])
        epr = self._doc.get("epr") or {}
        if epr.get("g_iso") is not None:
            rows.append(["EPR_g_iso", "", "", epr["g_iso"], "", ""])
        for i, r in enumerate(self._hfc_rows):
            z_idx = int(r.get("index", i))
            rows.append(["HFC_A_iso", z_idx + 1, r.get("element", ""), r.get("a_iso", ""), "MHz", str(r.get("a_tensor") or "")])
        result = file_output.export_table(path, headers, rows, fmt=fmt, overwrite=True, target=guard)
        if not result.ok:
            from PySide6.QtWidgets import QMessageBox
            from core.i18n import tr as translate
            QMessageBox.warning(self, translate("导出失败"), result.message)

    def set_document(self, doc: dict):
        d = doc or {}
        self._doc = d
        while self.tabs.count():
            self.tabs.removeTab(0)

        missing: list[str] = []
        pol = d.get("polarizability")
        if pol:
            iso = pol.get("isotropic")
            self.lbl_pol.setText(
                tr("各向同性极化率 α_iso = {iso:.6f} a.u.", iso=iso) if iso is not None else tr("静态极化率张量 (a.u.)")
            )
            _fill_tensor(self.tbl_pol, pol.get("tensor"))
            self.tabs.addTab(self._p_page, tr("极化率 α"))
        else:
            missing.append("pol")

        mag = d.get("magnetizability")
        if mag:
            iso = mag.get("isotropic")
            self.lbl_mag.setText(
                tr("各向同性磁化率 χ_iso = {iso:.6f} a.u.", iso=iso) if iso is not None else tr("磁化率张量 (a.u.)")
            )
            _fill_tensor(self.tbl_mag, mag.get("tensor"))
            self.tabs.addTab(self._m_page, tr("磁化率 χ"))
        else:
            missing.append("mag")

        epr = d.get("epr") or {}
        hfc = epr.get("hfc") or []
        self._hfc_rows = list(hfc)
        self.btn_color_hfc.setEnabled(bool(hfc))
        self.chk_label_hfc.setEnabled(bool(hfc))
        self.tbl_hfc.setRowCount(len(hfc))
        for i, row in enumerate(hfc):
            z_idx = int(row.get("index", i))
            t = row.get("a_tensor")
            diag = f"{t[0][0]:.2f}, {t[1][1]:.2f}, {t[2][2]:.2f}" if t else "—"
            vals = [str(z_idx + 1), str(row.get("element", "")),
                    f"{row['a_iso']:.4f}" if row.get("a_iso") is not None else "—", diag]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter)
                if c == 0:
                    it.setData(Qt.UserRole, z_idx)
                self.tbl_hfc.setItem(i, c, it)
        if epr:
            g_iso = epr.get("g_iso")
            self.lbl_g.setText(
                tr("电子 g_iso = {g:.6f}", g=g_iso) if g_iso is not None else tr("EPR 超精细耦合列表")
            )
            self.tabs.addTab(self._e_page, tr("超精细耦合"))
        else:
            missing.append("epr")

        has_any = self.tabs.count() > 0
        self.tabs.setVisible(has_any)
        self.lbl_empty.setVisible(not has_any)
        self.btn_export.setEnabled(has_any)

        self._missing_keys = missing
        for k, btn in self._missing_btns.items():
            btn.setVisible(k in missing)
        self.missing_card.setVisible(bool(missing))


def build_widget(doc: dict | None = None, parent=None) -> EMPropertiesWidget:
    return EMPropertiesWidget(doc, parent=parent)
