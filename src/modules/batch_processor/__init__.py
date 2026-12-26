# -*- coding: utf-8 -*-
"""modules.batch_processor —— 批处理模块（对多份 .inp / .out / .log 批量读写汇总）。

核心能力（任务书 4.12.3）：
1. 批量解析多份 `.out` / `.log`：自动汇总文件名、任务类型、能量、收敛状态、虚频数、
   热化学 G/H/ZPE、峰值内存，同时自动识别其中的热力学组合配对，经 `file_output` 导出 CSV/TXT/JSON；
2. 批量改写多份 `.inp`：统一批量替换核数（`nprocs`）、内存（`%maxcore`）或路由关键词，
   全部经 `file_output.export_inp` 安全写出。
"""
from __future__ import annotations

from .targets import plan, execute
from core.file_guard import path_key
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from shiboken6 import isValid
from core.cancellation import CancellationToken, cancellation_scope
from core.i18n import tr
from core import ui_tokens as T
from core.tasks import run_in_background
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
    res = parsing.parse_files(paths, write_json=False, summary_only=True)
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


def _coordinates(path):
    doc = parsing.parse_file(path, write_json=False, summary_only=True)
    if not doc.get("geometry"):
        raise ValueError(tr("未找到可用的分子坐标。"))
    return doc["geometry"], doc.get("final_energy")


def batch_extract_xyz(paths, output_dir, *, items=None):
    def build(source):
        geom, energy = _coordinates(source)
        syms = [a["symbol"] for a in geom]
        coords = [[a["x"], a["y"], a["z"]] for a in geom]
        comment = f"{source.name} | E = {energy:.8f} Eh" if energy is not None else source.name
        return file_output.export_xyz, (syms, coords), {"comment": comment}

    return execute(items if items is not None else plan(paths, output_dir, ".xyz"), build)


def batch_xyz_to_inp(xyz_paths, output_dir, *, route="B3LYP def2-SVP Opt Freq",
                     charge=0, multiplicity=1, nprocs=4, maxcore_mb=1500, items=None):
    clean_route = route.strip().lstrip("!").strip() or "B3LYP def2-SVP Opt"

    def build(source):
        geom, _ = _coordinates(source)
        lines = [
            f"! {clean_route}",
            f"%pal nprocs {max(1, int(nprocs))} end",
            f"%maxcore {max(128, int(maxcore_mb))}",
            f"* xyz {int(charge)} {int(multiplicity)}",
        ]
        for a in geom:
            lines.append(f"  {a['symbol']:<2s}  {a['x']:14.8f}  {a['y']:14.8f}  {a['z']:14.8f}")
        lines.append("*\n")
        return file_output.export_inp, ("\n".join(lines),), {}

    return execute(items if items is not None else plan(xyz_paths, output_dir, ".inp"), build)


def batch_rewrite_inputs(paths, *, nprocs=None, maxcore_mb=None, replace_from="", replace_to="",
                         output_dir=None, items=None):
    from core.orca_scheduler import apply_resource_override
    from core.textio import read_text

    def build(source):
        text = read_text(source)[0]
        if replace_from:
            text = text.replace(replace_from, replace_to)
        text = apply_resource_override(text, nprocs, maxcore_mb)
        return file_output.export_inp, (text,), {}

    return execute(items if items is not None else plan(paths, output_dir, ".inp"), build)


class BatchProcessorDialog(QDialog):
    """批处理窗口（页 1：输出批量汇总；页 2：输入文件批量改写）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("ORCA 批处理工具"))
        self.resize(860, 500)
        self._rows: list[dict] = []
        self._out_paths: list[str] = []
        self._inp_paths: list[str] = []
        self._xyz_paths: list[str] = []

        lay = QVBoxLayout(self)
        tabs = self._tabs = QTabWidget()
        lay.addWidget(tabs, 1)
        self._task = None
        self._stop = QPushButton(tr("取消批处理"), self)
        self._stop.clicked.connect(self._cancel)
        self._stop.hide()
        lay.addWidget(self._stop)

        # 页 1：输出批量汇总 + 批量提取最终结构
        p1 = QWidget()
        l1 = QVBoxLayout(p1)
        bbar = QHBoxLayout()
        b_pick = QPushButton(tr("选择多个 .out / .log 文件…"))
        b_pick.clicked.connect(self._pick_outputs)
        bbar.addWidget(b_pick)
        b_exp = QPushButton(tr("导出汇总表…"))
        b_exp.clicked.connect(self._export_summary)
        bbar.addWidget(b_exp)
        b_ext_xyz = QPushButton(tr("批量提取最终 .xyz…"))
        b_ext_xyz.clicked.connect(self._extract_xyz)
        bbar.addWidget(b_ext_xyz)
        self.lbl_comp = QLabel("")
        self.lbl_comp.setStyleSheet(f"color: {T.ACCENT_HOVER};")
        bbar.addWidget(self.lbl_comp, 1)
        l1.addLayout(bbar)

        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels([tr("文件"), tr("任务"), tr("最终能量 (Eh)"), tr("正常结束"), tr("虚频数"), "Gibbs (Eh)", tr("峰值内存 (MB)")])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        l1.addWidget(self.tbl, 1)
        tabs.addTab(p1, tr("输出批量汇总"))

        # 页 2：输入批量改写
        p2 = QWidget()
        l2 = QVBoxLayout(p2)
        r_in = QHBoxLayout()
        b_in = QPushButton(tr("选择多个 .inp 文件…"))
        b_in.clicked.connect(self._pick_inputs)
        r_in.addWidget(b_in)
        self.lbl_in_cnt = QLabel(tr("已选 0 个 .inp"))
        r_in.addWidget(self.lbl_in_cnt, 1)
        l2.addLayout(r_in)

        r_opt = QHBoxLayout()
        r_opt.addWidget(QLabel(tr("统一核数 (0=不改)")))
        self.spin_np = QSpinBox()
        self.spin_np.setRange(0, 256)
        r_opt.addWidget(self.spin_np)
        r_opt.addWidget(QLabel(tr("统一 MaxCore MB (0=不改)")))
        self.spin_mc = QSpinBox()
        self.spin_mc.setRange(0, 512_000)
        self.spin_mc.setSingleStep(512)
        r_opt.addWidget(self.spin_mc)
        l2.addLayout(r_opt)

        r_rep = QHBoxLayout()
        r_rep.addWidget(QLabel(tr("关键词替换")))
        self.ed_from = QLineEdit()
        self.ed_from.setPlaceholderText(tr("原字符串（如 def2-SVP）"))
        self.ed_to = QLineEdit()
        self.ed_to.setPlaceholderText(tr("替换为（如 def2-TZVP）"))
        r_rep.addWidget(self.ed_from)
        r_rep.addWidget(QLabel("→"))
        r_rep.addWidget(self.ed_to)
        l2.addLayout(r_rep)

        b_run = QPushButton(tr("执行批量改写（输出到选定目录）…"))
        b_run.clicked.connect(self._run_rewrite)
        l2.addWidget(b_run)
        l2.addStretch(1)
        tabs.addTab(p2, tr("输入文件批量改写"))

        # 页 3：批量 .xyz → .inp 模板生成
        p3 = QWidget()
        l3 = QVBoxLayout(p3)
        r_x = QHBoxLayout()
        b_xyz = QPushButton(tr("选择多个 .xyz 结构文件…"))
        b_xyz.clicked.connect(self._pick_xyzs)
        r_x.addWidget(b_xyz)
        self.lbl_xyz_cnt = QLabel(tr("已选 0 个 .xyz"))
        r_x.addWidget(self.lbl_xyz_cnt, 1)
        l3.addLayout(r_x)

        r_rt = QHBoxLayout()
        r_rt.addWidget(QLabel(tr("计算路由 (!)")))
        self.ed_route = QLineEdit("B3LYP D3BJ def2-SVP Opt Freq")
        r_rt.addWidget(self.ed_route, 1)
        l3.addLayout(r_rt)

        r_cm = QHBoxLayout()
        r_cm.addWidget(QLabel(tr("电荷")))
        self.spin_chg = QSpinBox(); self.spin_chg.setRange(-10, 10); self.spin_chg.setValue(0)
        r_cm.addWidget(self.spin_chg)
        r_cm.addWidget(QLabel(tr("多重度")))
        self.spin_mult = QSpinBox(); self.spin_mult.setRange(1, 12); self.spin_mult.setValue(1)
        r_cm.addWidget(self.spin_mult)
        r_cm.addWidget(QLabel(tr("核数")))
        self.spin_x_np = QSpinBox(); self.spin_x_np.setRange(1, 256); self.spin_x_np.setValue(8)
        r_cm.addWidget(self.spin_x_np)
        r_cm.addWidget(QLabel("MaxCore (MB)"))
        self.spin_x_mc = QSpinBox(); self.spin_x_mc.setRange(256, 512_000); self.spin_x_mc.setSingleStep(512); self.spin_x_mc.setValue(1500)
        r_cm.addWidget(self.spin_x_mc)
        l3.addLayout(r_cm)

        b_gen = QPushButton(tr("批量生成 .inp（输出到选定目录）…"))
        b_gen.clicked.connect(self._run_xyz_to_inp)
        l3.addWidget(b_gen)
        l3.addStretch(1)
        tabs.addTab(p3, tr("批量结构转输入 (.xyz→.inp)"))

    def _cancel(self):
        if self._task is not None:
            self._task.cancel()
            self._stop.setText(tr("正在取消，已完成的文件将保留…"))
            self._stop.setEnabled(False)

    def done(self, code):
        self._cancel()
        super().done(code)

    def _submit(self, work, show):
        if self._task is not None:
            return
        token = self._task = CancellationToken()
        self._tabs.setEnabled(False)
        self._stop.setText(tr("取消批处理"))
        self._stop.setEnabled(True)
        self._stop.show()

        def run():
            with cancellation_scope(token.cancelled):
                return work()

        def ready(result, err):
            if not isValid(self) or self._task is not token:
                return
            self._task = None
            self._tabs.setEnabled(True)
            self._stop.hide()
            if not token.cancelled():
                if err:
                    QMessageBox.warning(self, tr("批处理失败"), str(err))
                else:
                    show(result)

        run_in_background(run, on_done=ready)

    def _write_files(self, fn, *args, **kwargs):
        folder = args[1] if len(args) > 1 else kwargs["output_dir"]
        suffix = ".xyz" if fn == batch_extract_xyz else ".inp"
        items = plan(args[0], folder, suffix, parent=self)
        if any(it.destination.stem != it.source.stem for it in items):
            prompt = QMessageBox(self)
            prompt.setWindowTitle(tr("批处理"))
            prompt.setText(tr("部分文件重名或正被使用。如何处理？"))
            prompt.setDetailedText("\n".join(f"{it.source} → {it.destination}" for it in items))
            auto = prompt.addButton(tr("自动编号"), QMessageBox.AcceptRole)
            skip = prompt.addButton(tr("跳过重名"), QMessageBox.ActionRole)
            ask = prompt.addButton(tr("逐项确认"), QMessageBox.ActionRole)
            prompt.addButton(tr("取消"), QMessageBox.RejectRole)
            prompt.setDefaultButton(auto)
            prompt.exec()
            button = prompt.clickedButton()
            if button not in (auto, skip, ask):
                return
            if button != auto:
                items = plan(args[0], folder, suffix, parent=self,
                             mode="skip" if button == skip else "confirm")

        def report(results):
            count = len({path_key(item.path) for item in results if item.ok})
            box = QMessageBox(self)
            box.setWindowTitle(tr("批处理完成"))
            box.setText(tr("已写出 {ok} 个文件，共选择 {total} 个。", ok=count, total=len(args[0])))
            box.setDetailedText("\n".join(
                f"{item.source} → {result.path}" + ("" if result.ok else f"\n  {result.message}")
                for item, result in zip(items, results)))
            box.exec()

        self._submit(lambda: fn(*args, **kwargs, items=items), report)

    def _pick_outputs(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("选择输出文件"), "", tr("ORCA 输出 (*.out *.log);;所有文件 (*)"))
        if not paths:
            return
        self._submit(lambda: batch_summarize_outputs(paths), lambda result: self._show_rows(paths, result))

    def _show_rows(self, paths, result):
        self._out_paths = list(paths)
        self._rows, pairs = result
        self.lbl_comp.setText(tr("自动识别 {n} 组热力学组合配对", n=len(pairs)) if pairs else "")
        self.tbl.setRowCount(len(self._rows))
        for i, row in enumerate(self._rows):
            vals = [
                row["file"], row["task"],
                f"{row['energy_eh']:.8f}" if row["energy_eh"] is not None else "—",
                tr("是") if row["terminated"] else tr("否"),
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
        out_dir = QFileDialog.getExistingDirectory(self, tr("选择 .xyz 批量输出目录"))
        if not out_dir:
            return
        self._write_files(batch_extract_xyz, list(self._out_paths), out_dir)

    def _pick_xyzs(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("选择多个 .xyz 结构文件"), "", tr("XYZ 结构 (*.xyz);;所有文件 (*)"))
        if paths:
            self._xyz_paths = list(paths)
            self.lbl_xyz_cnt.setText(tr("已选 {n} 个 .xyz", n=len(paths)))

    def _run_xyz_to_inp(self):
        if not self._xyz_paths:
            return
        out_dir = QFileDialog.getExistingDirectory(self, tr("选择 .inp 批量输出目录"))
        if not out_dir:
            return
        self._write_files(batch_xyz_to_inp,
            list(self._xyz_paths), out_dir,
            route=self.ed_route.text(),
            charge=self.spin_chg.value(),
            multiplicity=self.spin_mult.value(),
            nprocs=self.spin_x_np.value(),
            maxcore_mb=self.spin_x_mc.value(),
        )

    def _export_summary(self):
        if not self._rows:
            return
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出批量汇总"), "batch_summary.csv", "CSV (*.csv);;TXT (*.txt)")
        if not path:
            return
        fmt = "txt" if path.lower().endswith(".txt") else "csv"
        headers = ["File", "Task", "Energy(Eh)", "Terminated", "N_Imag", "Gibbs(Eh)", "Memory(MB)"]
        data = [[r["file"], r["task"], r["energy_eh"], r["terminated"], r["n_imag"],
                 r["gibbs_eh"], r["memory_mb"]] for r in self._rows]
        res = file_output.export_table(path, headers, data, fmt=fmt, overwrite=True, target=guard)
        if res.ok:
            QMessageBox.information(self, tr("导出完成"), tr("已导出 {path}", path=res.path))

    def _pick_inputs(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("选择输入文件"), "", tr("ORCA 输入 (*.inp);;所有文件 (*)"))
        if paths:
            self._inp_paths = paths
            self.lbl_in_cnt.setText(tr("已选 {n} 个 .inp", n=len(paths)))

    def _run_rewrite(self):
        if not self._inp_paths:
            return
        out_dir = QFileDialog.getExistingDirectory(self, tr("选择批量输出目录"))
        if not out_dir:
            return
        self._write_files(batch_rewrite_inputs,
            list(self._inp_paths),
            nprocs=self.spin_np.value() or None,
            maxcore_mb=self.spin_mc.value() or None,
            replace_from=self.ed_from.text(),
            replace_to=self.ed_to.text(),
            output_dir=out_dir,
        )


def open_dialog(parent=None) -> BatchProcessorDialog:
    dlg = BatchProcessorDialog(parent=parent)
    dlg.show()
    return dlg
