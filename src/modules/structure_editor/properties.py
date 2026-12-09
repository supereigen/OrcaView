# -*- coding: utf-8 -*-
"""structure_editor.properties —— 分子 / 原子 / 键性质面板（Qt 6）。

数据来源：`struct`（Structure，给化学式/分子量）+ `parse_data`（output_parser
合同，给偶极矩/电荷/自旋布居/Mayer 键级）。两者都可有可无，缺失的段显示"无数据"。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QTabWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from core.elements import atomic_mass, hill_formula

TXT = "#101828"
DIM = "#667085"


def _table(headers: list[str], rows: list[list[str]]) -> QTableWidget:
    t = QTableWidget(len(rows), len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QTableWidget.NoEditTriggers)
    t.setSelectionBehavior(QTableWidget.SelectRows)
    t.setShowGrid(False)
    t.setAlternatingRowColors(False)
    t.horizontalHeader().setStretchLastSection(True)
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            item = QTableWidgetItem(val)
            item.setTextAlignment(Qt.AlignCenter)
            t.setItem(r, c, item)
    return t


def build_properties_dialog(parent, struct=None, parse_data=None) -> QDialog:
    """性质对话框。struct=Structure；parse_data=output_parser 合同 dict。"""
    dlg = QDialog(parent)
    dlg.setWindowTitle("分子 / 原子 / 键性质")
    dlg.resize(520, 560)
    lay = QVBoxLayout(dlg)
    tabs = QTabWidget()

    # ---- 分子 ----
    mol = QWidget()
    mv = QVBoxLayout(mol)
    mv.setContentsMargins(14, 14, 14, 14)
    mv.setSpacing(8)
    formula = ""
    mass = None
    if struct is not None and getattr(struct, "n_atoms", 0) > 0:
        counts: dict[str, int] = {}
        for i in range(struct.n_atoms):
            s = struct.symbol(i)
            counts[s] = counts.get(s, 0) + 1
        formula = hill_formula(counts)
        mass = sum(atomic_mass(s) * n for s, n in counts.items())
    pd = parse_data if isinstance(parse_data, dict) else {}
    dip = pd.get("dipole")
    rows = [["化学式", formula or "—"]]
    if struct is not None and getattr(struct, "n_atoms", 0) > 0:
        rows.append(["原子数", str(struct.n_atoms)])
    rows.append(["分子量", f"{mass:.4f} g/mol" if mass is not None else "—"])
    if pd.get("charge") is not None or pd.get("multiplicity") is not None:
        rows.append(["电荷 / 多重度",
                     f"{pd.get('charge', '—')} / {pd.get('multiplicity', '—')}"])
    if pd.get("final_energy") is not None:
        e_eh = float(pd["final_energy"])
        e_kcal = e_eh * 627.5094740631
        rows.append(["分子总能量", f"{e_eh:.8f} Eh  ({e_kcal:.2f} kcal/mol)"])
    if pd.get("memory_mb") is not None:
        rows.append(["ORCA 峰值内存", f"{float(pd['memory_mb']):.0f} MB"])
    if dip:
        rows.append(["偶极矩 x/y/z (a.u.)",
                     f"{dip['x']:.5f} / {dip['y']:.5f} / {dip['z']:.5f}"])
        rows.append(["偶极矩模长", f"{dip['magnitude_au']:.5f} a.u."
                     + (f" = {dip['magnitude_debye']:.4f} Debye"
                        if dip.get("magnitude_debye") is not None else "")])
    for k, v in rows:
        lab = QLabel(f"<b>{k}</b>　{v}")
        lab.setStyleSheet(f"color:{TXT}; font-size:12px;")
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        mv.addWidget(lab)
    mv.addStretch(1)
    tabs.addTab(mol, "分子")

    # ---- 原子电荷（仅展示实际产出的方案，含 NBO/Hirshfeld/Mulliken/Löwdin/MBIS）----
    charges = (parse_data or {}).get("charges", {}) if isinstance(parse_data, dict) else {}
    nbo_rows = charges.get("nbo") or ((parse_data or {}).get("nbo") or {}).get("charges") or []
    ch_tabs = QTabWidget()
    for key, label, data_list, is_one_based in (
        ("nbo", "NBO", nbo_rows, True),
        ("hirshfeld", "Hirshfeld", charges.get("hirshfeld") or [], False),
        ("mulliken", "Mulliken", charges.get("mulliken") or [], False),
        ("loewdin", "Löwdin", charges.get("loewdin") or [], False),
        ("mbis", "MBIS", charges.get("mbis") or [], False),
    ):
        t_rows = [
            [str(int(c["index"]) if (is_one_based and int(c["index"]) > 0) else int(c["index"]) + 1),
             c["element"], f"{float(c['charge']):+.5f}"]
            for c in data_list
        ]
        if t_rows:
            ch_tabs.addTab(_table(["原子", "元素", "电荷 /e"], t_rows), label)
    if ch_tabs.count():
        tabs.addTab(ch_tabs, "原子电荷")

    # ---- 自旋布居（仅开壳层有非零数据时显示）----
    spin = (parse_data or {}).get("spin_population", []) if isinstance(parse_data, dict) else []
    if any(abs(float(s.get("spin", 0.0))) > 1e-6 for s in spin):
        tabs.addTab(_table(["原子", "元素", "自旋布居"],
                           [[str(int(s["index"]) + 1), s["element"], f"{float(s['spin']):+.5f}"]
                            for s in spin]), "自旋布居")

    # ---- 键级（仅实际计算了键级时显示）----
    bo = (parse_data or {}).get("bond_orders", []) if isinstance(parse_data, dict) else []
    if bo:
        tabs.addTab(_table(["原子 i", "原子 j", "Mayer 键级"],
                           [[str(int(b["i"]) + 1), str(int(b["j"]) + 1), f"{float(b['order']):.4f}"]
                            for b in bo]), "键级")

    lay.addWidget(tabs)
    box = QDialogButtonBox(QDialogButtonBox.Close)
    box.rejected.connect(dlg.reject)
    box.accepted.connect(dlg.accept)
    lay.addWidget(box)
    return dlg
