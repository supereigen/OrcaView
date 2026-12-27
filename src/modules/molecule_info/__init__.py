# -*- coding: utf-8 -*-
"""modules.molecule_info —— 分子信息、多种键级、几何参数编辑与冗余内坐标模块。

包含（任务书 4.12.3）：
- 分子基础信息：Hill 化学式、分子量、原子数、电荷/多重度、总能量、偶极矩；
- 多种键级：Mayer、Wiberg/NBO、Löwdin 及几何杂化推断键级；
- 键长 / 键角 / 二面角查询与直接编辑（支持发射几何变更信号回写 3D）；
- 冗余内坐标（Redundant Internal Coordinates：全部键长 B、键角 A、二面角 D）生成与编辑。
"""
from __future__ import annotations

import math
from collections import Counter

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QScrollArea, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTabWidget, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from core.elements import atomic_mass, hill_formula, lookup
from core.i18n import attach_retranslator, tr
from display.viewport3d import perceive_bond_orders

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "molecule_info",
    "name": "分子信息与内坐标",
    "category": "geometry",
    "version": __version__,
    "right_panel_priority": 55,
}


def compute_bonds(symbols: list[str], coords: np.ndarray, tol: float = 0.45) -> list[tuple[int, int]]:
    n = len(symbols)
    if n < 2:
        return []
    from vendor.orcaview.molecule import guess_bonds_fast
    # The internal-coordinate panel includes exact upper-bound ties.
    candidates=guess_bonds_fast(symbols,coords,tol=tol+1.e-9,min_dist=0.349999999)
    rc=np.asarray([lookup(s)["rcov"] for s in symbols])
    ids=np.asarray(candidates,dtype=np.intp).reshape(-1,2)
    i,j=ids.T
    distances=np.linalg.norm(coords[i]-coords[j],axis=1)
    valid=(distances>.35)&(distances<=rc[i]+rc[j]+tol)
    return sorted(zip(i[valid].tolist(),j[valid].tolist()))


def bond_length(coords: np.ndarray, i: int, j: int) -> float:
    return float(np.linalg.norm(coords[i] - coords[j]))


def bond_angle(coords: np.ndarray, i: int, j: int, k: int) -> float:
    v1 = coords[i] - coords[j]
    v2 = coords[k] - coords[j]
    denom = float(np.linalg.norm(v1) * np.linalg.norm(v2))
    if denom < 1e-12:
        return 0.0
    c = max(-1.0, min(1.0, float(np.dot(v1, v2)) / denom))
    return math.degrees(math.acos(c))


def dihedral_angle(coords: np.ndarray, i: int, j: int, k: int, l: int) -> float:
    b0 = coords[i] - coords[j]
    b1 = coords[k] - coords[j]
    b2 = coords[l] - coords[k]
    n1 = np.linalg.norm(b1)
    if n1 < 1e-12:
        return 0.0
    b1 = b1 / n1
    v = b0 - np.dot(b0, b1) * b1
    w = b2 - np.dot(b2, b1) * b1
    x = float(np.dot(v, w))
    y = float(np.dot(np.cross(b1, v), w))
    return math.degrees(math.atan2(y, x))


def build_redundant_internals(symbols: list[str], coords: np.ndarray, *, bonds=None) -> dict[str, list[dict]]:
    """生成完整冗余内坐标集合：键长 B(i,j)、键角 A(i,j,k)、二面角 D(i,j,k,l)。"""
    if bonds is None:
        bonds = compute_bonds(symbols, coords)
    adj: dict[int, list[int]] = {i: [] for i in range(len(symbols))}
    for i, j in bonds:
        adj[i].append(j)
        adj[j].append(i)

    b_list = [
        {"type": "B", "atoms": (i, j), "value": bond_length(coords, i, j), "unit": "Å"}
        for i, j in bonds
    ]
    a_list: list[dict] = []
    for j, nbrs in adj.items():
        nbrs_s = sorted(nbrs)
        for p in range(len(nbrs_s)):
            for q in range(p + 1, len(nbrs_s)):
                i, k = nbrs_s[p], nbrs_s[q]
                a_list.append({
                    "type": "A", "atoms": (i, j, k),
                    "value": bond_angle(coords, i, j, k), "unit": "°",
                })
    d_list: list[dict] = []
    for j, k in bonds:
        for i in sorted(adj[j]):
            if i == k:
                continue
            for l in sorted(adj[k]):
                if l == j or l == i:
                    continue
                d_list.append({
                    "type": "D", "atoms": (i, j, k, l),
                    "value": dihedral_angle(coords, i, j, k, l), "unit": "°",
                })
    return {"bonds": b_list, "angles": a_list, "dihedrals": d_list}


def _rodrigues_rotate(points: np.ndarray, origin: np.ndarray, axis: np.ndarray, angle_rad: float) -> np.ndarray:
    """绕过 origin、方向为 axis 的轴旋转 points 角度 angle_rad（弧度）。"""
    u = np.asarray(axis, dtype=np.float64)
    nrm = float(np.linalg.norm(u))
    if nrm < 1e-12:
        return points.copy()
    u = u / nrm
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    rel = points - origin
    return origin + rel * c + np.cross(u, rel) * s + np.outer(np.dot(rel, u), u) * (1.0 - c)


def _fragment_indices(bonds: list[tuple[int, int]] | None, anchor: int, start: int) -> list[int]:
    """断开 (anchor, start) 边后返回 start 侧连通分量下标（若成环退化为仅移动 start）。"""
    if not bonds:
        return [start]
    adj: dict[int, list[int]] = {}
    for a, b in bonds:
        if (a, b) == (anchor, start) or (a, b) == (start, anchor):
            continue
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    seen = {start}
    stack = [start]
    while stack:
        cur_a = stack.pop()
        for nb in adj.get(cur_a, ()):
            if nb == anchor:
                return [start]  # 处于同一环内，避免误移整个环，仅微调末端原子
            if nb not in seen:
                seen.add(nb)
                stack.append(nb)
    return sorted(seen)


def set_bond_length(coords: np.ndarray, i: int, j: int, target: float, *,
                    move_fragment: bool = False,
                    bonds: list[tuple[int, int]] | None = None) -> np.ndarray:
    """修改键长（可选仅移动原子 j 或连带移动 j 侧片段），返回新坐标数组。"""
    out = np.array(coords, dtype=np.float64, copy=True)
    vec = out[j] - out[i]
    cur = float(np.linalg.norm(vec))
    if cur < 1e-9:
        return out
    delta = (vec / cur) * (float(target) - cur)
    idxs = _fragment_indices(bonds, i, j) if move_fragment else [j]
    for idx in idxs:
        out[idx] += delta
    return out


def set_bond_angle(coords: np.ndarray, i: int, j: int, k: int, target_deg: float, *,
                   move_fragment: bool = True,
                   bonds: list[tuple[int, int]] | None = None) -> np.ndarray:
    """修改键角 i-j-k（度），旋转 k 或 k 侧片段。"""
    out = np.array(coords, dtype=np.float64, copy=True)
    v1 = out[i] - out[j]
    v2 = out[k] - out[j]
    if np.linalg.norm(v1) < 1e-9 or np.linalg.norm(v2) < 1e-9:
        return out
    cur_deg = bond_angle(out, i, j, k)
    delta_rad = math.radians(float(target_deg) - cur_deg)
    axis = np.cross(v1, v2)
    if np.linalg.norm(axis) < 1e-9:
        ref = np.array([1.0, 0.0, 0.0]) if abs(v1[0] / np.linalg.norm(v1)) < 0.8 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(v1, ref)
    idxs = _fragment_indices(bonds, j, k) if move_fragment else [k]
    out[idxs] = _rodrigues_rotate(out[idxs], out[j], axis, delta_rad)
    return out


def set_dihedral_angle(coords: np.ndarray, i: int, j: int, k: int, l: int, target_deg: float, *,
                       move_fragment: bool = True,
                       bonds: list[tuple[int, int]] | None = None) -> np.ndarray:
    """修改二面角 i-j-k-l（度），绕 j→k 轴旋转 l 或 l 侧片段。"""
    out = np.array(coords, dtype=np.float64, copy=True)
    axis = out[k] - out[j]
    if np.linalg.norm(axis) < 1e-9:
        return out
    cur_deg = dihedral_angle(out, i, j, k, l)
    delta_rad = math.radians(float(target_deg) - cur_deg)
    idxs = _fragment_indices(bonds, j, k) if move_fragment else [l]
    if k in idxs:
        idxs = [x for x in idxs if x != k]
    if l not in idxs:
        idxs.append(l)
    out[idxs] = _rodrigues_rotate(out[idxs], out[k], axis, delta_rad)
    return out


def molecule_summary(doc: dict) -> dict:
    geom = doc.get("geometry") or []
    from core.orca_coordinates import physical_indices

    symbols = [a["symbol"] for a in geom]
    indices = physical_indices(symbols, doc)
    syms = [symbols[i] for i in indices]
    masses=doc.get("atomic_masses") or doc.get("isotope_masses") or []
    counts = Counter(syms)
    mw=sum(masses[i] if len(masses)==len(symbols) and masses[i] else atomic_mass(symbols[i]) for i in indices)
    return {
        "formula": hill_formula(counts),
        "molecular_weight": mw,
        "n_atoms": len(syms),
        "charge": doc.get("charge"),
        "multiplicity": doc.get("multiplicity"),
        "final_energy": doc.get("final_energy"),
        "dipole_debye": (doc.get("dipole") or {}).get("magnitude_debye"),
    }


_EH_KCAL = 627.509474


def electronic_structure_sections(doc: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    """概览页的电子结构附加分区：自旋污染、隐式溶剂化、CASSCF / NEVPT2、多作业、SOC 与磷光。"""
    out: list[tuple[str, list[tuple[str, str]]]] = []
    sc = doc.get("spin_contamination") or {}
    if sc.get("s2") is not None:
        rows = [("⟨S²⟩", f"{sc['s2']:.4f}")]
        if sc.get("ideal") is not None:
            rows.append((tr("理想值 S(S+1)"), f"{sc['ideal']:.4f}"))
            rows.append((tr("偏差"), f"{sc['deviation']:+.4f}"
                         + (tr("（自旋污染显著）") if sc.get("contaminated") else "")))
        out.append((tr("自旋污染"), rows))
    solv = doc.get("solvation") or {}
    if solv:
        rows = [(tr("溶剂化模型"), solv.get("model") or "—")]
        if solv.get("solvent"):
            rows.append((tr("溶剂"), str(solv["solvent"])))
        if solv.get("epsilon") is not None:
            rows.append((tr("介电常数 ε"), f"{solv['epsilon']:.4f}"))
        if solv.get("dielectric_energy_eh") is not None:
            rows.append((tr("静电溶剂化能"), f"{solv['dielectric_energy_eh'] * _EH_KCAL:.3f} kcal/mol"))
        if solv.get("cds_energy_eh") is not None:
            rows.append((tr("CDS 非静电项"), f"{solv['cds_energy_eh'] * _EH_KCAL:.3f} kcal/mol"))
        out.append((tr("隐式溶剂化"), rows))
    cas = doc.get("casscf") or {}
    if cas:
        rows = []
        if cas.get("final_energy_eh") is not None:
            rows.append((tr("CASSCF 总能量"), f"{cas['final_energy_eh']:.8f} Eh"))
        if (cas.get("n_results") or 0) > 1:
            rows.append((tr("CASSCF 计算次数"), str(cas["n_results"])))
        if cas.get("iteration_occupations") and not cas.get("occupations_converged"):
            rows.append((tr("活性轨道占据数"),tr("占据数未收敛")))
        if cas.get("active_occupations"):
            rows.append((tr("活性轨道占据数"), "  ".join(f"{x:.3f}" for x in cas["active_occupations"])))
        states = cas.get("states") or []
        if states:
            e0 = min(s["energy_eh"] for s in states)
            for s in states[:12]:
                cfg = s["configs"][0]["config"] if s.get("configs") else ""
                rows.append((tr("多重度 {multiplicity} · 根 {root}", multiplicity=s['mult'], root=s['root']),
                             tr("{energy:.8f} Eh（+{relative:.3f} eV）",
                                energy=s["energy_eh"], relative=(s["energy_eh"] - e0) * 27.211386)
                             + (tr("  主组态 {configuration}", configuration=cfg) if cfg else "")))
        out.append((tr("CASSCF 多参考态"), rows))
    nev = doc.get("nevpt2") or {}
    if nev.get("roots"):
        out.append(("NEVPT2", [
            (tr("多重度 {multiplicity} · 根 {root}", multiplicity=r.get("mult", "?"), root=r.get("root", "?")),
             f"{r['energy_eh']:.8f} Eh") for r in nev["roots"][:12]
        ]))
    jobs = doc.get("jobs") or []
    if len(jobs) > 1 and doc.get("format") != "gjf":
        out.append((tr("多作业输出"), [(tr("作业 {job}", job=j['job']),
                                    (f"{j['final_energy']:.8f} Eh" if j.get("final_energy") is not None else tr("无能量"))
                                    + (tr("（{contents}）", contents=tr("、").join(j['contains'])) if j.get("contains") else ""))
                                   for j in jobs]))
    soc = doc.get("uvvis_soc") or []
    ph = doc.get("phosphorescence") or {}
    rows = []
    if soc:
        rows.append((tr("SOC 校正跃迁数"), str(len(soc))))
    levels = ph.get("levels", [])
    for level in levels:
        root = level["root"]
        label = tr("磷光速率") + (f" · IRoot {root}" if root is not None else "")
        rows.append((label, f"{level['rate_s']:.8g} s⁻¹"))
        if level.get("fc_percent") is not None and level.get("ht_percent") is not None:
            rows.append(("FC / HT", f"{level['fc_percent']:g}% / {level['ht_percent']:g}%"))
    if ph.get("average_rate_s") is not None:
        rows.append((tr("磷光等权平均速率"), f"{ph['average_rate_s']:.6g} s⁻¹"))
        if ph["average_rate_s"] > 0:
            rows.append((tr("磷光辐射寿命"), f"{1.0 / ph['average_rate_s']:.4g} s"))
    if ph.get("weighted_rate_s") is not None:
        rows.append((tr("玻尔兹曼加权速率") + f" · {ph['temperature_k']:g} K", f"{ph['weighted_rate_s']:.6g} s⁻¹"))
        if ph["weighted_rate_s"] > 0:
            rows.append((tr("加权辐射寿命"), f"{1.0/ph['weighted_rate_s']:.6g} s"))
    if rows:
        out.append((tr("自旋-轨道耦合与磷光") if levels else tr("自旋-轨道耦合"), rows))
    rate = doc.get("fluorescence_rate")
    if rate:
        rows = [(tr("荧光速率"), f"{rate['rate_s']:.8g} s⁻¹")]
        if rate["rate_s"] > 0:
            rows.append((tr("辐射寿命"), f"{1./rate['rate_s']:.5g} s"))
        if rate.get("fc_percent") is not None and rate.get("ht_percent") is not None:
            rows.append(("FC / HT", f"{rate['fc_percent']:g}% / {rate['ht_percent']:g}%"))
        out.append((tr("荧光"), rows))
    return out


class _WrappedValue(QTextEdit):
    """Wrap uninterrupted paths without inserting characters into copied text."""

    def __init__(self, value, parent):
        from PySide6.QtGui import QTextOption
        from core import ui_tokens as T
        from display.ui_kit import make_font
        super().__init__(parent)
        self.setReadOnly(True)
        self.setProperty("literalText", True)
        self.setFont(make_font(T.FONT_BODY))
        self.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none; padding: 0;")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.setPlainText(value)
        self._fit(self.document().size())

    def _fit(self, size):
        self.setFixedHeight(max(26, math.ceil(size.height()) + 2))

    def text(self):
        return self.toPlainText()


class StructureOverview(QScrollArea):
    """右侧检查器「概览」页：无嵌套描边分区 + PropertyGrid 可复制键值表。"""

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        from core import ui_tokens as T
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(f"QScrollArea {{ background: {T.SURFACE}; border: none; }}")
        self.set_document(doc)
        attach_retranslator(self)

    def set_document(self, doc):
        import html
        import re
        from PySide6.QtGui import QFontMetrics
        from core import ui_tokens as T
        from display.ui_kit import PropertyGrid, Section, make_font

        body = QWidget()
        body.setObjectName("overviewBody")
        body.setStyleSheet(f"QWidget#overviewBody {{ background: {T.SURFACE}; }}")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(T.PANEL_PAD_H, T.PANEL_PAD_V, T.PANEL_PAD_H, T.PANEL_PAD_V)
        layout.setSpacing(T.SECTION_GAP)

        self.values = {}
        symbols = [a["symbol"] for a in doc["geometry"]]
        info = molecule_summary(doc)
        charge = info["charge"]
        from core.orca_coordinates import physical_indices
        numbers = [lookup(symbols[i])["z"] for i in physical_indices(symbols,doc)]
        electrons = sum(numbers) - charge if charge is not None and all(numbers) else None

        formula = re.sub(r"(\d+)", r"<sub>\1</sub>", html.escape(info["formula"]))
        if charge:
            magnitude = str(abs(charge)) if abs(charge) != 1 else ""
            formula += f"<sup>{magnitude}{'+' if charge > 0 else '−'}</sup>"

        metrics = QFontMetrics(make_font(T.FONT_BODY))
        label_width = max(T.FORM_LABEL_W, metrics.horizontalAdvance("Multiplicity") + 4)

        def add_section(title, fields, *, literal_values=False, wrap=False):
            sec = Section(title, parent=body)
            grid = PropertyGrid(sec, label_width=label_width)
            for label, value in fields:
                if wrap:
                    w = grid.add_row(tr(label), _WrappedValue(str(value), grid))
                    self.values[label] = w
                    continue
                w = grid.add_row(tr(label), str(value) if value is not None else tr("未指定"))
                if literal_values and value is not None:
                    w.setProperty("literalText", True)
                    w.setTextFormat(Qt.TextFormat.RichText if label == "分子式" else Qt.TextFormat.PlainText)
                self.values[label] = w
            sec.addWidget(grid)
            layout.addWidget(sec)

        add_section(tr("分子组成"), [
            ("分子式", formula),
            ("原子总数", info["n_atoms"]),
            *([("虚中心",len(symbols)-info["n_atoms"])] if len(symbols)!=info["n_atoms"] else []),
            ("分子量", f"{info['molecular_weight']:.3f}"),
        ], literal_values=True)
        elec_fields = [
            ("总电荷", charge),
            ("自旋多重度", info["multiplicity"]),
            ("电子总数", electrons),
            ("点群", tr("正在识别…")),
        ]
        if info["final_energy"] is not None:
            elec_fields.append(("能量", f"{info['final_energy']:.6f} Eh"))
        add_section(tr("电子态与对称性"), elec_fields)
        if doc.get("geometry_pending"):
            status=QLabel(tr("坐标表尚未写完，等待完整结构。"),body)
            status.setWordWrap(True)
            layout.addWidget(status)
        if doc.get("property_history"):
            def show_history():
                from PySide6.QtWidgets import QDialog, QPlainTextEdit, QVBoxLayout
                dialog=QDialog(body)
                dialog.setWindowTitle(tr("历史计算结果"))
                view=QPlainTextEdit(dialog)
                view.setReadOnly(True)
                lines=[]
                for row in doc["property_history"]:
                    lines.append(tr("运行 {run} · 作业 {job} · 几何帧 {step}",run=row["run"],job=row["job"],step=row["step"]))
                    lines.append(row["field"]+("  "+str(row["value"])+" Eh" if "value" in row else ""))
                    values=row.get("records") or []
                    if values:
                        lines.append("   ".join(values[0].keys()))
                        lines.extend("   ".join(str(v) for v in r.values()) for r in values)
                    lines.append("")
                view.setPlainText("\n".join(lines))
                QVBoxLayout(dialog).addWidget(view)
                dialog.resize(560,400)
                dialog.exec()
                dialog.deleteLater()
            history=QPushButton(tr("查看历史计算结果"),body)
            history.clicked.connect(show_history)
            layout.addWidget(history)
        if doc.get("vibration_pending") or doc.get("previous_vibration"):
            prior = doc.get("previous_vibration")
            label = (
                tr("频率分析尚未完成")
                if doc.get("vibration_pending")
                else tr("当前构型没有匹配的频率。")
            )
            status = QLabel(label, body)
            status.setWordWrap(True)
            layout.addWidget(status)
            if prior:
                previous = QPushButton(tr("查看上一构型的频率"), body)
                previous.clicked.connect(lambda _: self._previous_vibration(prior))
                layout.addWidget(previous)
            elif doc.get("frequencies") or []:
                status.setText(tr("新频率表尚未写完，显示同一构型的上一组结果。"))
        if invalid := doc.get("incomplete_charges"):
            add_section(tr("未采用的电荷表"), [(name,tr("原子数或电荷不一致")) for name in invalid])
        for title, fields in electronic_structure_sections(doc):
            add_section(title, fields)
        # Keep the input's keyword spelling and order, without comments or coordinate blocks.
        lines = (doc.get("input_echo") or "").splitlines()
        keywords = [line.lstrip()[1:].partition("#")[0].strip() for line in lines if line.lstrip().startswith("!")]
        route = " ".join(filter(None, keywords)) or (doc.get("route") or "").lstrip("! ").strip()
        jobs = doc.get("jobs") or []
        self._refresh_summary = None
        # A single imported structure should not create an empty calculation card.
        if doc.get("program") == "Gaussian":
            route = doc.get("gauss_route") or ""
            if len(jobs) < 2:
                jobs=[]
        elif jobs:
            route = doc.get("route") or ""
        if jobs:
            layout.addWidget(QLabel(tr("当前任务摘要"), body))
            choices = QComboBox(body)
            choices.addItems([tr("任务 {n}", n=j["job"]) for j in jobs])
            detail = _WrappedValue("", body)
            routes = [entry.get("gauss_route") for entry in (doc.get("job_results") or [])]
            routes.append(doc.get("gauss_route"))

            def show_job(idx):
                if idx not in range(len(jobs)):
                    return
                j = jobs[idx]
                energy = j.get("final_energy")
                recorded = routes[idx] if len(routes) == len(jobs) else None
                title = j.get("route") or recorded or j.get("title")
                parts = [title] if title else []
                if j.get("charge") is not None and j.get("multiplicity") is not None:
                    parts.append(tr("电荷 {q} · 多重度 {m}", q=j["charge"], m=j["multiplicity"]))
                if energy is not None:
                    parts.append(f"{energy:.10f} Eh")
                if "terminated_normally" in j:
                    parts.append(tr("异常结束") if j.get("failed") else
                                 tr("正常结束") if j["terminated_normally"] else tr("输出尚未结束"))
                detail.setPlainText("\n".join(parts))
                detail.setVisible(bool(parts))

            def refresh():
                for i, job in enumerate(jobs):
                    choices.setItemText(i, tr("任务 {n}", n=job["job"]))
                show_job(choices.currentIndex())

            self._refresh_summary = refresh
            choices.currentIndexChanged.connect(show_job)
            choices.setCurrentIndex(len(jobs)-1)
            show_job(len(jobs)-1)
            layout.addWidget(choices)
            layout.addWidget(detail)
        source = [
            (k, v) for k, v in (
                ("文件", doc.get("source_name")),
                ("ORCA 版本", doc.get("orca_version")),
                ("关键词", route),
            ) if v
        ]
        if source:
            add_section(tr("计算来源"), source, wrap=True)
        layout.addStretch(1)
        self.setWidget(body)

    def on_language_changed(self):
        if self._refresh_summary is not None:
            self._refresh_summary()

    def _previous_vibration(self, group):
        """An isolated, read-only report. No actions touch the current molecule."""
        from PySide6.QtWidgets import QDialog, QPlainTextEdit

        dialog = QDialog(self)
        dialog.setWindowTitle(tr("上一次频率分析"))
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.resize(590, 510)
        lay = QVBoxLayout(dialog)
        note = QLabel(tr("以下数据属于上一构型，仅供核对。"))
        note.setWordWrap(True)
        lay.addWidget(note)
        body = QPlainTextEdit(dialog)
        body.setReadOnly(True)
        body.setLineWrapMode(QPlainTextEdit.NoWrap)
        lay.addWidget(body)
        text = [tr("所属结构") + " (Å)"]
        text.extend(
            f"{a['symbol']:3s} {a['x']:13.7f} {a['y']:13.7f} {a['z']:13.7f}" for a in group["geometry"]
        )
        if (energy := group.get("source", {}).get("energy")) is not None:
            text.append(f"E = {energy:.10f} Eh")
        for t in group.get("thermochemistry", []):
            if t.get("temperature_k") and t.get("gibbs_eh") is not None:
                text.append(f"G ({t['temperature_k']:.2f} K) = {t['gibbs_eh']:.10f} Eh")
        text.extend(["", tr("模式") + "      cm⁻¹           IR (km/mol)"])
        for mode in group["frequencies"]:
            value = mode.get("intensity")
            text.append(
                f"{mode['mode']:4d} {mode['freq']:12.4f}        "
                + (f"{value:.5f}" if value is not None else "—")
            )
        body.setPlainText("\n".join(text))
        attach_retranslator(dialog)
        dialog.show()


class MoleculeInfoWidget(QWidget):
    """分子信息 + 多键级 + 冗余内坐标查看与编辑面板。"""

    geometry_updated = Signal(object)  # np.ndarray (N, 3)
    calc_input_requested = Signal(str)  # "bond:mayer" | "bond:wiberg" | "bond:loewdin"

    def __init__(self, doc: dict | None = None, parent=None, *, section="all"):
        super().__init__(parent)
        self.section = section
        self._symbols: list[str] = []
        self._coords = np.zeros((0, 3), dtype=np.float64)
        self._bonds: list[tuple[int, int]] = []
        self._doc: dict = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.lbl_info = QLabel(tr("暂无分子结构"))
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setStyleSheet("color: #0F172A; font-size: 9.5pt; font-weight: 600;")
        lay.addWidget(self.lbl_info)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        # 页 1：键级表（支持切换 Mayer / Wiberg / Löwdin / 杂化推断）
        bo_page = QWidget()
        bl = QVBoxLayout(bo_page)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("键级类型")))
        self.combo_bo = QComboBox()
        self.combo_bo.currentIndexChanged.connect(self._refresh_bo)
        row.addWidget(self.combo_bo, 1)
        bl.addLayout(row)

        from PySide6.QtWidgets import QFrame
        from core import ui_tokens as T
        self.missing_bo_card = QFrame(bo_page)
        self.missing_bo_card.setObjectName("boMissingCard")
        self.missing_bo_card.setStyleSheet(
            f"QFrame#boMissingCard {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        mb_row = QHBoxLayout(self.missing_bo_card)
        mb_row.setContentsMargins(10, 7, 10, 7)
        mb_row.setSpacing(8)
        self.lbl_missing_bo = QLabel(tr("当前文件未计算此键级方案"), self.missing_bo_card)
        self.lbl_missing_bo.setWordWrap(True)
        self.lbl_missing_bo.setStyleSheet(f"color: {T.TEXT_2}; font-size: 8.5pt; background: transparent; border: none;")
        mb_row.addWidget(self.lbl_missing_bo, 1)
        self.btn_calc_bo = QPushButton(tr("生成输入文件计算…"), self.missing_bo_card)
        self.btn_calc_bo.setFixedHeight(25)
        self.btn_calc_bo.setCursor(Qt.PointingHandCursor)
        self.btn_calc_bo.setStyleSheet(
            f"QPushButton {{ background: {T.ACCENT}; color: {T.SURFACE}; border: 1px solid {T.ACCENT};"
            " border-radius: 5px; padding: 0 10px; font-size: 8.3pt; font-weight: 600; }"
            f"QPushButton:hover {{ background: {T.ACCENT_HOVER}; border-color: {T.ACCENT_HOVER}; }}"
        )
        self.btn_calc_bo.clicked.connect(self._request_bo_calc_input)
        mb_row.addWidget(self.btn_calc_bo)
        self.missing_bo_card.hide()
        bl.addWidget(self.missing_bo_card)
        from display.value_table import ValueTable
        self.tbl_bo = ValueTable(4)
        from display.ui_kit import ValueColorDelegate
        self.tbl_bo.setItemDelegate(ValueColorDelegate(self.tbl_bo))
        self.tbl_bo.set_header_sources(["原子 1", "原子 2", "键长 (Å)", "键级"])
        self.tbl_bo.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        bl.addWidget(self.tbl_bo, 1)
        self.tabs.addTab(bo_page, "多种键级")

        # 页 2：冗余内坐标（支持键长 B / 键角 A / 二面角 D 全量编辑并回写 3D）
        ric_page = QWidget()
        rl = QVBoxLayout(ric_page)
        self.tbl_ric = ValueTable(4)
        self.tbl_ric.set_header_sources([tr("类型"),tr("原子序号 (1-based)"),tr("当前值"),tr("单位")])
        self.tbl_ric.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_ric.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_ric.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_ric.currentCellChanged.connect(self._on_ric_row_selected)
        rl.addWidget(self.tbl_ric, 1)

        edit_row = QHBoxLayout()
        self.lbl_edit_kind = QLabel("目标值")
        edit_row.addWidget(self.lbl_edit_kind)
        self.spin_len = QDoubleSpinBox()
        self.spin_len.setRange(-180.0, 360.0)
        self.spin_len.setDecimals(4)
        self.spin_len.setSingleStep(0.05)
        self.spin_len.setValue(1.50)
        edit_row.addWidget(self.spin_len, 1)
        self.btn_apply_len = QPushButton("应用修改到 3D")
        self.btn_apply_len.clicked.connect(self._apply_ric_edit)
        edit_row.addWidget(self.btn_apply_len)
        rl.addLayout(edit_row)
        self.tabs.addTab(ric_page, "冗余内坐标")

        if section != "all":
            self.lbl_info.hide()
            self.tabs.setCurrentIndex(0 if section == "bonds" else 1)
            self.tabs.tabBar().hide()
        if doc:
            self.set_document(doc)
        attach_retranslator(self)

    def set_document(self, doc: dict):
        self._doc = doc or {}
        geom = self._doc.get("geometry") or []
        self._symbols = [a["symbol"] for a in geom]
        self._coords = np.array([[a["x"], a["y"], a["z"]] for a in geom], dtype=np.float64) if geom else np.zeros((0, 3))
        self._bonds = compute_bonds(self._symbols, self._coords)
        info = molecule_summary(self._doc)
        e_txt = f" · E = {info['final_energy']:.6f} Eh" if info["final_energy"] is not None else ""
        d_txt = f" · μ = {info['dipole_debye']:.3f} D" if info["dipole_debye"] is not None else ""
        state = "".join(f" · {tr(label)} {self._doc[key]}" for key, label in
                        (("charge", "电荷"), ("multiplicity", "多重度")) if self._doc.get(key) is not None)
        self.lbl_info.setText(
            f"{info['formula']} · {tr('分子量')} {info['molecular_weight']:.3f} · "
            +tr("{n} 原子",n=info["n_atoms"])+state+e_txt+d_txt
        )

        # 键级下拉（已计算优先，未计算量子键级保留并支持一键跳转生成输入文件）
        self.combo_bo.blockSignals(True)
        self.combo_bo.clear()
        by_type = self._doc.get("bond_orders_by_type") or {}
        mayer = by_type.get("mayer") or self._doc.get("bond_orders") or []
        bo_defs = (
            ("mayer", tr("Mayer 键级"), mayer),
            ("wiberg", tr("Wiberg / NBO 键级"), by_type.get("wiberg") or []),
            ("loewdin", tr("Löwdin 键级"), by_type.get("loewdin") or []),
        )
        for bkey, blbl, brows in bo_defs:
            if brows:
                self.combo_bo.addItem(blbl, (bkey, brows))
        self.combo_bo.addItem(tr("几何杂化推断键级"), ("perceived", None))
        for bkey, blbl, brows in bo_defs:
            if not brows:
                self.combo_bo.addItem(f"{blbl}{tr('（未计算）')}", (bkey, None))
        self.combo_bo.blockSignals(False)
        if self.section != "internals":
            self._refresh_bo()
        if self.section != "bonds":
            self._refresh_ric()

    def _request_bo_calc_input(self):
        data = self.combo_bo.currentData()
        if data and data[0] in ("mayer", "wiberg", "loewdin"):
            self.calc_input_requested.emit(f"bond:{data[0]}")

    def _refresh_bo(self):
        data = self.combo_bo.currentData()
        if not data:
            self.missing_bo_card.hide()
            self.tbl_bo.replace_rows(0, None)
            return
        kind, rows = data
        is_uncomputed = (kind != "perceived" and not rows)
        self.missing_bo_card.setVisible(is_uncomputed)
        if is_uncomputed:
            self.tbl_bo.replace_rows(0, None)
            return
        items: list[tuple[int, int, float]] = []
        if kind == "perceived":
            if self._bonds:
                orders = perceive_bond_orders(self._symbols, self._coords, self._bonds)
                items = [(i, j, float(ov)) for (i, j), ov in zip(self._bonds, orders)]
        else:
            items = [(int(r["i"]), int(r["j"]), float(r["order"])) for r in (rows or [])]

        from PySide6.QtGui import QColor
        from core.table_colors import bond_order_colors, is_enabled
        coloring = is_enabled()

        def row_items(row_i):
            i, j, ov = items[row_i]
            cells = []
            s1 = f"{i + 1} {self._symbols[i]}" if 0 <= i < len(self._symbols) else str(i + 1)
            s2 = f"{j + 1} {self._symbols[j]}" if 0 <= j < len(self._symbols) else str(j + 1)
            dist = bond_length(self._coords, i, j) if (0 <= i < len(self._coords) and 0 <= j < len(self._coords)) else 0.0
            for c, txt in enumerate((s1, s2, f"{dist:.4f}", f"{ov:.3f}")):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter)
                if c == 3:
                    bo_cols = bond_order_colors(ov, enabled=coloring)
                    if bo_cols is not None:
                        it.setBackground(QColor(*bo_cols[0]))
                        it.setForeground(QColor(*bo_cols[1]))
                cells.append(it)
            return cells

        self.tbl_bo.replace_rows(len(items), row_items)

    def refresh_table_colors(self) -> None:
        if self.section != "internals":
            self._refresh_bo()

    def _refresh_ric(self):
        ric = build_redundant_internals(self._symbols, self._coords,bonds=self._bonds)
        all_rows = ric["bonds"] + ric["angles"] + ric["dihedrals"]
        self._ric_rows = all_rows
        def factory(i):
            row=all_rows[i]
            name={"B":tr("键长 B"),"A":tr("键角 A"),"D":tr("二面角 D")}[row["type"]]
            names=" - ".join(f"{a+1}({self._symbols[a]})" for a in row["atoms"])
            cells=[QTableWidgetItem(value) for value in (name,names,f"{row['value']:.4f}",row["unit"])]
            for cell in cells:
                cell.setTextAlignment(Qt.AlignCenter)
            return cells
        self.tbl_ric.replace_rows(len(all_rows),factory)

    def _on_ric_row_selected(self, row: int, _col: int, _prev_r: int, _prev_c: int):
        rows = getattr(self, "_ric_rows", [])
        if row < 0 or row >= len(rows):
            return
        entry = rows[row]
        t = entry["type"]
        self.spin_len.blockSignals(True)
        if t == "B":
            self.lbl_edit_kind.setText(tr("目标键长 (Å)"))
            self.spin_len.setRange(0.3, 10.0)
            self.spin_len.setSingleStep(0.05)
            self.spin_len.setDecimals(4)
        elif t == "A":
            self.lbl_edit_kind.setText(tr("目标键角 (°)"))
            self.spin_len.setRange(1.0, 179.9)
            self.spin_len.setSingleStep(1.0)
            self.spin_len.setDecimals(2)
        else:
            self.lbl_edit_kind.setText(tr("目标二面角 (°)"))
            self.spin_len.setRange(-180.0, 180.0)
            self.spin_len.setSingleStep(5.0)
            self.spin_len.setDecimals(2)
        self.spin_len.setValue(float(entry["value"]))
        self.spin_len.blockSignals(False)

    def _apply_ric_edit(self):
        row_idx = self.tbl_ric.currentRow()
        rows = getattr(self, "_ric_rows", [])
        if row_idx < 0 or row_idx >= len(rows):
            return
        entry = rows[row_idx]
        t = entry["type"]
        val = float(self.spin_len.value())
        if t == "B":
            i, j = entry["atoms"]
            self._coords = set_bond_length(
                self._coords, i, j, val, move_fragment=True, bonds=self._bonds,
            )
        elif t == "A":
            i, j, k = entry["atoms"]
            self._coords = set_bond_angle(
                self._coords, i, j, k, val, move_fragment=True, bonds=self._bonds,
            )
        elif t == "D":
            i, j, k, l = entry["atoms"]
            self._coords = set_dihedral_angle(
                self._coords, i, j, k, l, val, move_fragment=True, bonds=self._bonds,
            )
        self._bonds=compute_bonds(self._symbols,self._coords)
        self._refresh_ric()
        if 0 <= row_idx < self.tbl_ric.rowCount():
            self.tbl_ric.selectRow(row_idx)
        self.geometry_updated.emit(self._coords.copy())

    _apply_bond_edit = _apply_ric_edit


def build_widget(doc: dict | None = None, parent=None) -> MoleculeInfoWidget:
    return MoleculeInfoWidget(doc, parent=parent)
