# -*- coding: utf-8 -*-
"""modules.batch_processor —— 批处理模块（对多份 .inp / .out / .log 批量读写汇总）。

核心能力（任务书 4.12.3）：
1. 批量解析多份 `.out` / `.log`：自动汇总文件名、任务类型、能量、收敛状态、虚频数、
   热化学 G/H/ZPE、峰值内存，同时自动识别其中的热力学组合配对，经 `file_output` 导出 CSV/TXT/JSON；
2. 批量改写多份 `.inp`：统一批量替换核数（`nprocs`）、内存（`%maxcore`）或路由关键词，
   全部经 `file_output.export_inp` 安全写出。
"""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

import file_output
import parsing

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "batch_processor",
    "name": "批处理",
    "category": "batch",
    "version": __version__,
    "right_panel_priority": 98,
}


def batch_summarize_outputs(paths: list[str | Path]) -> tuple[list[dict], list[dict]]:
    """批量解析多份输出文件，返回 (rows, composite_pairs)。"""
    res = parsing.parse_files(paths, write_json=False)
    rows: list[dict] = []
    for doc in res["documents"]:
        freqs = doc.get("frequencies") or []
        n_imag = sum(1 for f in freqs if f.get("imaginary"))
        thermos = doc.get("thermochemistry") or []
        t = thermos[-1] if thermos else {}
        rows.append({
            "file": doc.get("source_file", ""),
            "task": doc.get("task") or "",
            "route": doc.get("route") or "",
            "energy_eh": doc.get("final_energy"),
            "converged": bool(doc.get("converged")),
            "terminated": bool(doc.get("terminated_normally")),
            "n_imag": n_imag,
            "gibbs_eh": t.get("gibbs_eh"),
            "enthalpy_eh": t.get("enthalpy_eh"),
            "memory_mb": doc.get("memory_mb"),
        })
    return rows, res["composite_pairs"]


def batch_extract_xyz(paths: list[str | Path], output_dir: str | Path) -> list[file_output.OutputResult]:
    """批量从多份 .out / .log 提取最终优化几何并经 file_output 写出 .xyz。"""
    out_dir = Path(output_dir)
    results: list[file_output.OutputResult] = []
    for raw_p in paths:
        p = Path(raw_p)
        try:
            doc = parsing.parse_file(p, write_json=False, summary_only=True)
            geom = doc.get("geometry") or []
            if not geom:
                continue
            syms = [a["symbol"] for a in geom]
            coords = [[a["x"], a["y"], a["z"]] for a in geom]
            e = doc.get("final_energy")
            cmt = f"{p.name} | E = {e:.8f} Eh" if e is not None else p.name
            results.append(file_output.export_xyz(
                out_dir / f"{p.stem}.xyz", syms, coords, comment=cmt, overwrite=True,
            ))
        except Exception:  # noqa: BLE001
            continue
    return results


def batch_xyz_to_inp(xyz_paths: list[str | Path], output_dir: str | Path, *,
                     route: str = "B3LYP def2-SVP Opt Freq",
                     charge: int = 0, multiplicity: int = 1,
                     nprocs: int = 4, maxcore_mb: int = 1500) -> list[file_output.OutputResult]:
    """批量将多份 .xyz 结构文件按统一模板生成 ORCA .inp（全量走 file_output）。"""
    out_dir = Path(output_dir)
    results: list[file_output.OutputResult] = []
    clean_route = route.strip().lstrip("!").strip() or "B3LYP def2-SVP Opt"
    for raw_p in xyz_paths:
        p = Path(raw_p)
        try:
            doc = parsing.parse_file(p, write_json=False, summary_only=True)
            geom = doc.get("geometry") or []
            if not geom:
                continue
            lines = [
                f"! {clean_route}",
                f"%pal nprocs {max(1, int(nprocs))} end",
                f"%maxcore {max(128, int(maxcore_mb))}",
                f"* xyz {int(charge)} {int(multiplicity)}",
            ]
            for a in geom:
                lines.append(f"  {a['symbol']:<2s}  {a['x']:14.8f}  {a['y']:14.8f}  {a['z']:14.8f}")
            lines.append("*\n")
            results.append(file_output.export_inp(
                out_dir / f"{p.stem}.inp", "\n".join(lines), overwrite=True,
            ))
        except Exception:  # noqa: BLE001
            continue
    return results


def batch_rewrite_inputs(paths: list[str | Path], *, nprocs: int | None = None,
                         maxcore_mb: int | None = None,
                         replace_from: str = "", replace_to: str = "",
                         output_dir: str | Path | None = None) -> list[file_output.OutputResult]:
    """批量改写多份 `.inp` 文件（核数/内存/关键词替换），全量经 file_output 写出。"""
    results: list[file_output.OutputResult] = []
    for raw_p in paths:
        p = Path(raw_p)
        text = p.read_text(encoding="utf-8", errors="replace")
        if replace_from:
            text = text.replace(replace_from, replace_to)
        if nprocs is not None and nprocs > 0:
            if re.search(r"(?is)%pal[\s\S]*?end", text):
                text = re.sub(r"(?is)%pal[\s\S]*?end", f"%pal nprocs {int(nprocs)} end", text, count=1)
            else:
                text = f"%pal nprocs {int(nprocs)} end\n" + text
        if maxcore_mb is not None and maxcore_mb > 0:
            if re.search(r"(?im)^\s*%maxcore\s+\d+", text):
                text = re.sub(r"(?im)^\s*%maxcore\s+\d+", f"%maxcore {int(maxcore_mb)}", text, count=1)
            else:
                text = f"%maxcore {int(maxcore_mb)}\n" + text
        dest = (Path(output_dir) / p.name) if output_dir else p
        results.append(file_output.export_inp(dest, text, overwrite=True))
    return results


class BatchProcessorDialog(QDialog):
    """批处理窗口（页 1：输出批量汇总；页 2：输入文件批量改写）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("ORCA 批处理工具")
        self.resize(860, 500)
        self._rows: list[dict] = []
        self._out_paths: list[str] = []
        self._inp_paths: list[str] = []
        self._xyz_paths: list[str] = []

        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs, 1)

        # 页 1：输出批量汇总 + 批量提取最终结构
        p1 = QWidget()
        l1 = QVBoxLayout(p1)
        bbar = QHBoxLayout()
        b_pick = QPushButton("选择多个 .out / .log 文件…")
        b_pick.clicked.connect(self._pick_outputs)
        bbar.addWidget(b_pick)
        b_exp = QPushButton("导出汇总表…")
        b_exp.clicked.connect(self._export_summary)
        bbar.addWidget(b_exp)
        b_ext_xyz = QPushButton("批量提取最终 .xyz…")
        b_ext_xyz.clicked.connect(self._extract_xyz)
        bbar.addWidget(b_ext_xyz)
        self.lbl_comp = QLabel("")
        self.lbl_comp.setStyleSheet("color: #1D4ED8;")
        bbar.addWidget(self.lbl_comp, 1)
        l1.addLayout(bbar)

        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels(["文件", "任务", "最终能量 (Eh)", "正常结束", "虚频数", "Gibbs (Eh)", "峰值内存 (MB)"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        l1.addWidget(self.tbl, 1)
        tabs.addTab(p1, "输出批量汇总")

        # 页 2：输入批量改写
        p2 = QWidget()
        l2 = QVBoxLayout(p2)
        r_in = QHBoxLayout()
        b_in = QPushButton("选择多个 .inp 文件…")
        b_in.clicked.connect(self._pick_inputs)
        r_in.addWidget(b_in)
        self.lbl_in_cnt = QLabel("已选 0 个 .inp")
        r_in.addWidget(self.lbl_in_cnt, 1)
        l2.addLayout(r_in)

        r_opt = QHBoxLayout()
        r_opt.addWidget(QLabel("统一核数 (0=不改)"))
        self.spin_np = QSpinBox()
        self.spin_np.setRange(0, 256)
        r_opt.addWidget(self.spin_np)
        r_opt.addWidget(QLabel("统一 MaxCore MB (0=不改)"))
        self.spin_mc = QSpinBox()
        self.spin_mc.setRange(0, 512_000)
        self.spin_mc.setSingleStep(512)
        r_opt.addWidget(self.spin_mc)
        l2.addLayout(r_opt)

        r_rep = QHBoxLayout()
        r_rep.addWidget(QLabel("关键词替换"))
        self.ed_from = QLineEdit()
        self.ed_from.setPlaceholderText("原字符串（如 def2-SVP）")
        self.ed_to = QLineEdit()
        self.ed_to.setPlaceholderText("替换为（如 def2-TZVP）")
        r_rep.addWidget(self.ed_from)
        r_rep.addWidget(QLabel("→"))
        r_rep.addWidget(self.ed_to)
        l2.addLayout(r_rep)

        b_run = QPushButton("执行批量改写（输出到选定目录）…")
        b_run.clicked.connect(self._run_rewrite)
        l2.addWidget(b_run)
        l2.addStretch(1)
        tabs.addTab(p2, "输入文件批量改写")

        # 页 3：批量 .xyz → .inp 模板生成
        p3 = QWidget()
        l3 = QVBoxLayout(p3)
        r_x = QHBoxLayout()
        b_xyz = QPushButton("选择多个 .xyz 结构文件…")
        b_xyz.clicked.connect(self._pick_xyzs)
        r_x.addWidget(b_xyz)
        self.lbl_xyz_cnt = QLabel("已选 0 个 .xyz")
        r_x.addWidget(self.lbl_xyz_cnt, 1)
        l3.addLayout(r_x)

        r_rt = QHBoxLayout()
        r_rt.addWidget(QLabel("计算路由 (!)"))
        self.ed_route = QLineEdit("B3LYP D3BJ def2-SVP Opt Freq")
        r_rt.addWidget(self.ed_route, 1)
        l3.addLayout(r_rt)

        r_cm = QHBoxLayout()
        r_cm.addWidget(QLabel("电荷"))
        self.spin_chg = QSpinBox(); self.spin_chg.setRange(-10, 10); self.spin_chg.setValue(0)
        r_cm.addWidget(self.spin_chg)
        r_cm.addWidget(QLabel("多重度"))
        self.spin_mult = QSpinBox(); self.spin_mult.setRange(1, 12); self.spin_mult.setValue(1)
        r_cm.addWidget(self.spin_mult)
        r_cm.addWidget(QLabel("核数"))
        self.spin_x_np = QSpinBox(); self.spin_x_np.setRange(1, 256); self.spin_x_np.setValue(8)
        r_cm.addWidget(self.spin_x_np)
        r_cm.addWidget(QLabel("MaxCore (MB)"))
        self.spin_x_mc = QSpinBox(); self.spin_x_mc.setRange(256, 512_000); self.spin_x_mc.setSingleStep(512); self.spin_x_mc.setValue(1500)
        r_cm.addWidget(self.spin_x_mc)
        l3.addLayout(r_cm)

        b_gen = QPushButton("批量生成 .inp（输出到选定目录）…")
        b_gen.clicked.connect(self._run_xyz_to_inp)
        l3.addWidget(b_gen)
        l3.addStretch(1)
        tabs.addTab(p3, "批量结构转输入 (.xyz→.inp)")

    def _pick_outputs(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择输出文件", "", "ORCA 输出 (*.out *.log);;所有文件 (*)")
        if not paths:
            return
        self._out_paths = list(paths)
        self._rows, pairs = batch_summarize_outputs(paths)
        self.lbl_comp.setText(f"自动识别 {len(pairs)} 组热力学组合配对" if pairs else "")
        self.tbl.setRowCount(len(self._rows))
        for i, row in enumerate(self._rows):
            vals = [
                row["file"], row["task"],
                f"{row['energy_eh']:.8f}" if row["energy_eh"] is not None else "—",
                "是" if row["terminated"] else "否",
                str(row["n_imag"]),
                f"{row['gibbs_eh']:.8f}" if row["gibbs_eh"] is not None else "—",
                f"{row['memory_mb']:.1f}" if row["memory_mb"] is not None else "—",
            ]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter if c > 0 else Qt.AlignLeft | Qt.AlignVCenter)
                self.tbl.setItem(i, c, it)

    def _extract_xyz(self):
        if not self._out_paths:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "选择 .xyz 批量输出目录")
        if not out_dir:
            return
        results = batch_extract_xyz(self._out_paths, out_dir)
        ok_n = sum(1 for r in results if r.ok)
        QMessageBox.information(self, "批量提取完成", f"已成功提取 {ok_n}/{len(self._out_paths)} 个 .xyz 结构至 {out_dir}")

    def _pick_xyzs(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择多个 .xyz 结构文件", "", "XYZ 结构 (*.xyz);;所有文件 (*)")
        if paths:
            self._xyz_paths = list(paths)
            self.lbl_xyz_cnt.setText(f"已选 {len(paths)} 个 .xyz")

    def _run_xyz_to_inp(self):
        if not self._xyz_paths:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "选择 .inp 批量输出目录")
        if not out_dir:
            return
        results = batch_xyz_to_inp(
            self._xyz_paths, out_dir,
            route=self.ed_route.text(),
            charge=self.spin_chg.value(),
            multiplicity=self.spin_mult.value(),
            nprocs=self.spin_x_np.value(),
            maxcore_mb=self.spin_x_mc.value(),
        )
        ok_n = sum(1 for r in results if r.ok)
        QMessageBox.information(self, "批量生成完成", f"已成功生成 {ok_n}/{len(self._xyz_paths)} 个 .inp 文件至 {out_dir}")

    def _export_summary(self):
        if not self._rows:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出批量汇总", "batch_summary.csv", "CSV (*.csv);;TXT (*.txt)")
        if not path:
            return
        fmt = "txt" if path.lower().endswith(".txt") else "csv"
        headers = ["File", "Task", "Energy(Eh)", "Terminated", "N_Imag", "Gibbs(Eh)", "Memory(MB)"]
        data = [[r["file"], r["task"], r["energy_eh"], r["terminated"], r["n_imag"],
                 r["gibbs_eh"], r["memory_mb"]] for r in self._rows]
        res = file_output.export_table(path, headers, data, fmt=fmt, overwrite=True)
        if res.ok:
            QMessageBox.information(self, "导出完成", f"已导出：{res.path}")

    def _pick_inputs(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择输入文件", "", "ORCA 输入 (*.inp);;所有文件 (*)")
        if paths:
            self._inp_paths = paths
            self.lbl_in_cnt.setText(f"已选 {len(paths)} 个 .inp")

    def _run_rewrite(self):
        if not self._inp_paths:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "选择批量输出目录")
        if not out_dir:
            return
        results = batch_rewrite_inputs(
            self._inp_paths,
            nprocs=self.spin_np.value() or None,
            maxcore_mb=self.spin_mc.value() or None,
            replace_from=self.ed_from.text(),
            replace_to=self.ed_to.text(),
            output_dir=out_dir,
        )
        ok_n = sum(1 for r in results if r.ok)
        QMessageBox.information(self, "批量改写完成", f"成功写出 {ok_n}/{len(results)} 个 .inp 到 {out_dir}")


def open_dialog(parent=None) -> BatchProcessorDialog:
    dlg = BatchProcessorDialog(parent=parent)
    dlg.show()
    return dlg
