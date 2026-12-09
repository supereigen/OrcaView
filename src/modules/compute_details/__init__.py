# -*- coding: utf-8 -*-
"""modules.compute_details —— 计算资源、内存与分步耗时统计模块（从优化曲线拆出独立成栏）。

展示结构：
1. 计算资源配置概览（ORCA 版本、分配核数 nprocs、MaxCore 上限、峰值内存）；
2. 各阶段内存使用变化曲线（复用 display.ScientificPlotWidget，无数据时隐藏）；
3. 耗时统计（严格三段式）：
   ① 总耗时醒目卡片（含人类可读时长、总秒数与核时估算）；
   ② 各主要步骤分耗时汇总表（自动归并总结，严格 ≤ 5 项，含耗时与占比 %）；
   ③ 详细耗时与模块内存统计表（ORCA 各模块耗时、单步累计统计与内部子阶段耗时）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QHeaderView, QLabel, QScrollArea, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr
from display.plot2d import PlotSeries, ScientificPlotWidget

__version__ = "0.2.0"

MODULE_INFO = {
    "id": "compute_details",
    "name": "计算资源与执行详情",
    "category": "compute",
    "version": __version__,
    "right_panel_priority": 45,
}


def format_duration(seconds: float | None) -> str:
    """将秒数格式化为清晰易读的时长（随界面语言切换）。"""
    if seconds is None:
        return "—"
    s = max(0.0, float(seconds))
    if s < 60.0:
        return tr("{s:.2f} 秒", s=s)
    if s < 3600.0:
        mn = int(s // 60)
        rem = s - mn * 60
        return tr("{mn} 分 {rem:.1f} 秒", mn=mn, rem=rem)
    if s < 86400.0:
        hr = int(s // 3600)
        mn = int((s % 3600) // 60)
        rem = s - hr * 3600 - mn * 60
        return tr("{hr} 小时 {mn:02d} 分 {rem:.1f} 秒", hr=hr, mn=mn, rem=rem)
    days = int(s // 86400)
    hr = int((s % 86400) // 3600)
    mn = int((s % 3600) // 60)
    return tr("{days} 天 {hr:02d} 小时 {mn:02d} 分", days=days, hr=hr, mn=mn)


def _short_duration(seconds: float | None) -> str:
    """表格单元格紧凑时长，避免挤占模块名列宽。"""
    if seconds is None:
        return "—"
    s = max(0.0, float(seconds))
    if s < 60.0:
        return f"{s:.2f} s"
    if s < 3600.0:
        mn = int(s // 60)
        rem = s - mn * 60
        return f"{mn}m {rem:.1f}s"
    if s < 86400.0:
        hr = int(s // 3600)
        mn = int((s % 3600) // 60)
        rem = int(round(s - hr * 3600 - mn * 60))
        return f"{hr}h {mn:02d}m {rem:02d}s"
    days = int(s // 86400)
    hr = int((s % 86400) // 3600)
    mn = int((s % 3600) // 60)
    return f"{days}d {hr:02d}h {mn:02d}m"


_MOD_ZH: tuple[tuple[str, str], ...] = (
    ("analytical frequency", "解析频率计算"),
    ("numerical frequency", "数值频率计算"),
    ("gto integral calculation", "GTO 双电子积分"),
    ("scf gradient evaluation", "SCF 梯度计算"),
    ("scf iterations", "SCF 迭代求解"),
    ("geometry relaxation", "几何结构弛豫"),
    ("scf-level epr/nmr", "EPR / NMR 性质"),
    ("fock matrix formation", "Fock 矩阵构建"),
    ("xc-grid", "XC 网格构建"),
    ("grid setup", "积分网格初始化"),
    ("diagonalization", "矩阵对角化"),
    ("splitting of", "双电子积分拆分"),
)


def _display_mod_name(raw: str) -> str:
    low = (raw or "").strip().lower()
    for k, zh in _MOD_ZH:
        if k in low:
            return tr(zh)
    return raw.strip()


def _classify_stage(module_name: str) -> str:
    """将 ORCA 模块名称自动归纳到核心物理步骤（最多 5 类）。"""
    low = (module_name or "").lower()
    if any(k in low for k in ("freq", "hess", "cpscf", "cp-scf", "response", "anharm")):
        return "频率与 Hessian 计算"
    if any(k in low for k in ("grad", "relax", "opt", "neb", "irc", "scan", "md ", "dynamics")):
        return "几何优化与梯度计算"
    if any(k in low for k in ("nmr", "epr", "raman", "polar", "tddft", "td-dft", "cis", "rocis",
                              "esd", "vcd", "ecd", "nbo", "prop", "population", "mayer", "loewdin")):
        return "光谱与分子性质计算"
    if any(k in low for k in ("scf", "gto", "integral", "mp2", "mdci", "ccsd", "casscf",
                              "nevpt", "dlpno", "ri", "cosx", "fock", "xc", "diag")):
        return "SCF 与电子结构求解"
    return "初始化与系统开销"


def summarize_stage_timings(timings: list[dict], total_seconds: float | None,
                            *, max_stages: int = 5) -> list[dict]:
    """将细粒度模块耗时自动归并总结为不超过 5 项的步骤分耗时汇总（按耗时降序）。"""
    buckets: dict[str, float] = {}
    mod_sum = 0.0
    for t in timings or []:
        mod = str(t.get("module") or "").strip()
        if not mod or mod.lower().startswith("sum of individual"):
            continue
        sec = float(t.get("seconds") or 0.0)
        if sec <= 0.0:
            continue
        stage = _classify_stage(mod)
        buckets[stage] = buckets.get(stage, 0.0) + sec
        mod_sum += sec

    # 若存在总墙钟时间且明显大于各模块之和，归入「初始化与系统开销」
    if total_seconds is not None and total_seconds > mod_sum + 0.2:
        overhead = float(total_seconds) - mod_sum
        buckets["初始化与系统开销"] = buckets.get("初始化与系统开销", 0.0) + overhead

    denom = float(total_seconds) if (total_seconds is not None and total_seconds > 0) else mod_sum
    if denom <= 0.0 or not buckets:
        return []

    items = sorted(buckets.items(), key=lambda kv: kv[1], reverse=True)
    if len(items) > max_stages:
        head = items[: max_stages - 1]
        tail_sum = sum(v for _, v in items[max_stages - 1:])
        head.append(("其他步骤开销", tail_sum))
        items = head

    return [
        {
            "stage": name,
            "seconds": sec,
            "percent": min(100.0, sec / denom * 100.0),
        }
        for name, sec in items
    ]


def summarize_resources(doc: dict) -> dict:
    mem_mods = doc.get("memory_modules") or []
    peak_mb = doc.get("memory_mb")
    if peak_mb is None and mem_mods:
        peak_mb = max(float(m.get("mb", 0.0)) for m in mem_mods)
    timings = [
        t for t in (doc.get("timings") or [])
        if not str(t.get("module") or "").lower().startswith("sum of individual")
    ]
    detailed_timings = list(doc.get("detailed_timings") or [])
    total_sec = doc.get("total_seconds")
    if total_sec is None and timings:
        total_sec = sum(float(t.get("seconds") or 0.0) for t in timings)
    stage_source = timings if timings else [
        t for t in detailed_timings if str(t.get("category") or "") in ("scf", "opt")
    ]
    stages = summarize_stage_timings(stage_source, total_sec, max_stages=5)
    return {
        "orca_version": doc.get("orca_version") or "—",
        "nprocs": doc.get("nprocs"),
        "maxcore_mb": doc.get("maxcore_mb"),
        "peak_memory_mb": peak_mb,
        "memory_modules": mem_mods,
        "timings": timings,
        "detailed_timings": detailed_timings,
        "stage_summary": stages,
        "total_seconds": total_sec,
        "terminated_normally": bool(doc.get("terminated_normally")),
        "converged": bool(doc.get("converged")),
    }


def _fit_table_height(tbl: QTableWidget, max_rows: int = 8) -> None:
    rows = tbl.rowCount()
    if rows == 0:
        tbl.setFixedHeight(0)
        return
    hdr_h = tbl.horizontalHeader().height() or 26
    row_h = tbl.rowHeight(0) or 24
    vis = min(rows, max_rows)
    tbl.setMinimumHeight(hdr_h + row_h * vis + 6)
    if rows <= max_rows:
        tbl.setMaximumHeight(hdr_h + row_h * vis + 8)
    else:
        tbl.setMaximumHeight(16777215)


class ComputeDetailsWidget(QWidget):
    """独立计算资源、内存曲线与三段式耗时统计栏。"""

    def __init__(self, doc: dict | None = None, parent=None):
        super().__init__(parent)
        self._doc: dict | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 8, 8, 10)
        lay.setSpacing(8)
        scroll.setWidget(body)

        # 计算设置概览
        self.lbl_meta = QLabel(tr("暂无计算资源信息"))
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setStyleSheet(
            f"font-size: 9.2pt; color: {T.TEXT}; font-weight: 600; "
            f"background: {T.SURFACE_ALT}; border: 1px solid {T.LINE}; border-radius: 5px; padding: 7px 9px;"
        )
        lay.addWidget(self.lbl_meta)

        # 内存变化曲线
        self.mem_plot = ScientificPlotWidget(self, wheel_needs_ctrl=True)
        self.mem_plot.setMinimumHeight(168)
        lay.addWidget(self.mem_plot)

        # ① 总耗时醒目卡（位于耗时统计最前面）
        self.lbl_total_time = QLabel(tr("总耗时：—"))
        self.lbl_total_time.setWordWrap(True)
        self.lbl_total_time.setStyleSheet(
            f"font-size: 9.5pt; font-weight: 700; color: {T.ACCENT_TEXT_DARK}; "
            f"background: {T.ACCENT_SOFT}; border: 1px solid {T.ACCENT_BORDER}; border-radius: 5px; padding: 7px 9px;"
        )
        lay.addWidget(self.lbl_total_time)

        # ② 各步骤分耗时汇总（自动归纳，≤ 5 项）
        self.lbl_stage_hdr = QLabel(tr("主要步骤分耗时汇总"))
        self.lbl_stage_hdr.setStyleSheet(f"font-size: 9pt; font-weight: 700; color: {T.TEXT_2};")
        lay.addWidget(self.lbl_stage_hdr)

        self.tbl_stages = QTableWidget(0, 3)
        self.tbl_stages.setHorizontalHeaderLabels([tr("计算步骤"), tr("耗时"), tr("占比")])
        self.tbl_stages.verticalHeader().setVisible(False)
        sh = self.tbl_stages.horizontalHeader()
        sh.setSectionResizeMode(0, QHeaderView.Stretch)
        sh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        sh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl_stages.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.tbl_stages)

        # ③ 详细耗时统计与模块内存表
        self.lbl_detail_hdr = QLabel(tr("详细耗时与模块内存统计"))
        self.lbl_detail_hdr.setStyleSheet(f"font-size: 9pt; font-weight: 700; color: {T.TEXT_2};")
        lay.addWidget(self.lbl_detail_hdr)

        self.tbl = QTableWidget(0, 3)
        self.tbl.setHorizontalHeaderLabels([tr("类别 / 模块"), tr("数值"), tr("占比")])
        self.tbl.verticalHeader().setVisible(False)
        dh = self.tbl.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.Stretch)
        dh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        dh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.tbl, 1)

        attach_retranslator(self)
        if doc:
            self.set_document(doc)

    def on_language_changed(self) -> None:
        self.lbl_stage_hdr.setText(tr("主要步骤分耗时汇总"))
        self.tbl_stages.setHorizontalHeaderLabels([tr("计算步骤"), tr("耗时"), tr("占比")])
        self.lbl_detail_hdr.setText(tr("详细耗时与模块内存统计"))
        self.tbl.setHorizontalHeaderLabels([tr("类别 / 模块"), tr("数值"), tr("占比")])
        if self._doc is not None:
            self.set_document(self._doc)
        else:
            self.lbl_meta.setText(tr("暂无计算资源信息"))
            self.lbl_total_time.setText(tr("总耗时：—"))

    def set_document(self, doc: dict):
        self._doc = dict(doc or {})
        info = summarize_resources(self._doc)
        np_txt = tr("{n} 核", n=info["nprocs"]) if info["nprocs"] else tr("单核 / 未显式打印")
        mc_txt = tr("{mb:.0f} MB/核", mb=info["maxcore_mb"]) if info["maxcore_mb"] else tr("默认 / 未显式打印")
        pk_txt = f"{info['peak_memory_mb']:.1f} MB" if info["peak_memory_mb"] is not None else "—"
        st_txt = tr("正常结束") if info["terminated_normally"] else tr("运行中 / 尚未结束")
        self.lbl_meta.setText(
            tr(
                "ORCA {ver} · {status}\n核数：{nprocs} · MaxCore：{maxcore} · 峰值内存：{peak}",
                ver=info["orca_version"], status=st_txt, nprocs=np_txt, maxcore=mc_txt, peak=pk_txt,
            )
        )

        # 内存变化图
        mods = info["memory_modules"]
        if mods:
            xs = list(range(1, len(mods) + 1))
            ys = [float(m.get("mb", 0.0)) for m in mods]
            hlines = []
            if info["maxcore_mb"]:
                hlines.append((float(info["maxcore_mb"]), T.DANGER, f"MaxCore {info['maxcore_mb']:.0f} MB"))
            self.mem_plot.style_cfg.x_label_fmt = "%.0f"
            self.mem_plot.style_cfg.tick_interval_x = 1.0 if len(xs) <= 8 else 0.0
            self.mem_plot.set_plot(
                [PlotSeries(tr("内存 (MB)"), xs, ys, color=T.ACCENT,
                            show_markers=(len(xs) <= 40))],
                title=tr("各阶段内存使用变化"), xlabel=tr("调用阶段序号"), ylabel=tr("内存 (MB)"),
                hlines=hlines,
            )
            self.mem_plot.show()
        else:
            self.mem_plot.set_plot([], title="", xlabel="", ylabel="")
            self.mem_plot.hide()

        # ① 总耗时卡片
        tot_s = info["total_seconds"]
        if tot_s is not None:
            core_hr = ""
            if info["nprocs"]:
                ch = float(tot_s) * int(info["nprocs"]) / 3600.0
                core_hr = tr(" · 约 {ch:.2f} 核时", ch=ch)
            self.lbl_total_time.setText(
                tr(
                    "总耗时：{dur}（{sec:.2f} s{core_hr}）",
                    dur=format_duration(tot_s), sec=float(tot_s), core_hr=core_hr,
                )
            )
            self.lbl_total_time.show()
        else:
            if not info["terminated_normally"]:
                self.lbl_total_time.setText(tr("总耗时：计算尚未结束（已展示当前已输出的计算详情）"))
            else:
                self.lbl_total_time.setText(tr("总耗时：输出中未记录总运行时间"))
            self.lbl_total_time.show()

        # ② 各步骤分耗时汇总（≤ 5 项）
        stages = info["stage_summary"]
        self.tbl_stages.setRowCount(len(stages))
        for i, st in enumerate(stages):
            vals = [tr(st["stage"]), format_duration(st["seconds"]), f"{st['percent']:.1f}%"]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignCenter if c > 0 else Qt.AlignLeft | Qt.AlignVCenter)
                self.tbl_stages.setItem(i, c, it)
        has_st = bool(stages)
        self.lbl_stage_hdr.setVisible(has_st)
        self.tbl_stages.setVisible(has_st)
        if has_st:
            _fit_table_height(self.tbl_stages, max_rows=5)

        # ③ 详细耗时统计 + 模块内存明细（紧凑时长防截断，完整英文名与精确秒数放悬停提示）
        denom = float(tot_s) if (tot_s is not None and tot_s > 0) else sum(
            float(t.get("seconds") or 0.0) for t in info["timings"]
        )
        rows: list[tuple[str, str, str, str]] = []
        for t in info["timings"]:
            raw_m = str(t.get("module") or "")
            sec = float(t.get("seconds") or 0.0)
            pct = t.get("percent")
            if pct is None and denom > 0:
                pct = sec / denom * 100.0
            rows.append((
                tr("模块 · {name}", name=_display_mod_name(raw_m)),
                _short_duration(sec),
                f"{float(pct):.1f}%" if pct is not None else "—",
                f"{raw_m}: {format_duration(sec)} ({sec:.3f} s)",
            ))
        for dt in info["detailed_timings"]:
            raw_m = str(dt.get("module") or "")
            sec = float(dt.get("seconds") or 0.0)
            pct = (sec / denom * 100.0) if denom > 0 else None
            rows.append((
                tr("细分 · {name}", name=_display_mod_name(raw_m)),
                _short_duration(sec),
                f"{pct:.1f}%" if pct is not None else "—",
                f"{raw_m}: {format_duration(sec)} ({sec:.3f} s)",
            ))
        for m in mods:
            raw_m = str(m.get("module") or "")
            mb = float(m.get("mb", 0.0))
            rows.append((
                tr("内存 · {name}", name=raw_m),
                f"{mb:.1f} MB",
                "—",
                tr("{name} 峰值内存：{mb:.2f} MB", name=raw_m, mb=mb),
            ))

        self.tbl.setRowCount(len(rows))
        for i, (k, v, p, tip) in enumerate(rows):
            for c, txt in enumerate((k, v, p)):
                it = QTableWidgetItem(txt)
                it.setToolTip(tip)
                it.setTextAlignment(Qt.AlignCenter if c > 0 else Qt.AlignLeft | Qt.AlignVCenter)
                self.tbl.setItem(i, c, it)
        if rows:
            _fit_table_height(self.tbl, max_rows=12)


def build_widget(doc: dict | None = None, parent=None) -> ComputeDetailsWidget:
    return ComputeDetailsWidget(doc, parent=parent)
