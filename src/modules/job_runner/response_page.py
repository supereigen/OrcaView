"""Read-only property progress. Solver equations, nuclei and pairs are separate counters."""

from __future__ import annotations

import time
from PySide6.QtCore import Qt, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import ui_tokens as T
from core.i18n import get_language, tr
from .charts import ProfileLinePlot, ThresholdMetricPlot


def _group_label(g):
    category = {
        "REAL": tr("实扰动"),
        "IMAGINARY": tr("虚扰动"),
        "TRIPLET": tr("三重态扰动"),
        "SOC": "SOC",
    }.get(g["perturbation"], "CP-SCF")
    suffix = "  ✓" if g["solved"] else ""
    return tr("第 {n} 组", n=g["index"]) + " · " + category + suffix


def _counter(label, count, target):
    if target and count <= target:
        return f"{label}   {count} / {target}"
    return f"{label}   {count}" if count else label + "   " + tr("待输出")


class ResponsePage(QWidget):
    openResult = Signal()

    def __init__(self, kind, card, wire, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._identity = self._labels = self._plotted = None
        self._snap = {}
        self._groups = []
        self._follow = True
        self._time_zero = time.monotonic()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(9)
        self.group = QComboBox()
        self.group.setAccessibleName(tr("响应方程组"))
        self.group.setMinimumWidth(172)
        self.group.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.group.currentIndexChanged.connect(self._select)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setStyleSheet(
            f"QProgressBar {{background:{T.SURFACE_SUNKEN};border:none;border-radius:4px;}}"
            f"QProgressBar::chunk {{background:{T.ACCENT};border-radius:4px;}}"
        )
        title = tr("核磁共振进度") if kind == "nmr" else tr("响应方程")
        self.status = card(title, self.progress, right_widget=self.group, parent=self)
        root.addWidget(self.status)
        self.stats = QWidget(self)
        bar = QHBoxLayout(self.stats)
        bar.setContentsMargins(8, 0, 8, 0)
        bar.setSpacing(20)
        self.shield = QLabel()
        self.pairs = QLabel()
        self.line = QLabel()
        self.line.setStyleSheet(f"color:{T.TEXT_MUTED};")
        self.line.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for w in (self.shield, self.pairs):
            w.setStyleSheet(f"color:{T.TEXT};font-weight:600;")
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(self.line)
        self.result = QPushButton(tr("查看结果"))
        self.result.setObjectName("jmGhostBtn")
        self.result.clicked.connect(self.openResult)
        bar.addWidget(self.result)
        root.addWidget(self.stats)
        self.chart = QWidget(self)
        grid = QGridLayout(self.chart)
        grid.setSpacing(9)
        grid.setContentsMargins(0, 0, 0, 0)
        self.residual = ThresholdMetricPlot(parent=self.chart)
        self.count = ProfileLinePlot(parent=self.chart)
        self.seconds = ProfileLinePlot(parent=self.chart)
        for plot in (self.seconds, self.count):
            plot.setMinimumHeight(67)
        self.error_card = card(tr("最大残差"), self.residual, unit="‖err‖ₘₐₓ · lg", parent=self.chart)
        self.count_card = card(tr("本组已解方程"), self.count, unit="CP-SCF", parent=self.chart)
        self.time_card = card(tr("单次迭代耗时"), self.seconds, unit="s", parent=self.chart)
        grid.addWidget(self.error_card, 0, 0, 2, 1)
        grid.addWidget(self.count_card, 0, 1)
        grid.addWidget(self.time_card, 1, 1)
        grid.setColumnStretch(0, 5)
        grid.setColumnStretch(1, 4)
        wire([self.residual, self.count, self.seconds])
        self.idle = QLabel()
        self.idle.setWordWrap(True)
        self.idle.setAlignment(Qt.AlignCenter)
        self.idle.setStyleSheet(f"color:{T.TEXT_MUTED};")
        root.addWidget(self.chart, 1)
        root.addWidget(self.idle, 1)

    def _select(self, index):
        if index >= 0:
            self._follow = index == len(self._groups) - 1
            self._display()

    def refresh(self, snap, can_open=False, failed=False, elapsed=None, verified=None):
        self._verified = verified
        self._snap = snap
        self._failed = failed or snap.get("error_terminated")
        self._elapsed = elapsed
        identity = snap.get("file_revision"), snap.get("job"), snap.get("start_line")
        if identity != self._identity:
            self._identity = identity
            self._follow = True
            self._time_zero = time.monotonic()
            self._plotted = None
        self._groups = [
            g
            for g in snap.get("responses", ())
            if (g["kind"] == self.kind or self.kind == "response" and g["kind"] == "electric")
        ]
        labels = tuple(_group_label(g) for g in self._groups)
        if labels != self._labels:
            self._labels = labels
            index = len(labels) - 1 if self._follow else self.group.currentIndex()
            with QSignalBlocker(self.group):
                self.group.clear()
                self.group.addItems(labels)
                self.group.setCurrentIndex(min(index, len(labels) - 1))
        self.group.setVisible(bool(labels))
        nmr = snap.get("nmr") or {}
        self.shield.setVisible(bool(nmr.get("shield") and self.kind == "nmr"))
        self.pairs.setVisible(bool(nmr.get("coupling") and self.kind == "nmr"))
        self.shield.setText(
            _counter(tr("核屏蔽"), nmr.get("shield_count", 0), nmr.get("target_shield"))
        )
        self.pairs.setText(_counter(tr("J 耦合"), nmr.get("pair_count", 0), nmr.get("target_pairs")))
        self.result.setVisible(can_open and not self._failed)
        self._display()

    def _display(self):
        snap = self._snap
        nmr = snap.get("nmr") or {}
        index = self.group.currentIndex()
        g = self._groups[index] if 0 <= index < len(self._groups) else {}
        rows = g.get("iterations", ())
        latest = index == len(self._groups) - 1
        row = rows[-1] if rows else {}
        count, total = row.get("done"), row.get("total")
        ready = bool(snap.get("terminated") and snap.get("properties_complete", True))
        more = ""
        if self.kind == "nmr":
            title = tr("磁响应求解中") if g else tr("等待核磁共振计算")
        elif g.get("kind") == "electric":
            title = tr("电响应求解中")
        else:
            title = tr("求解响应方程")
        if g.get("solved"):
            title = tr("本组响应方程已解")
        elif g.get("end_reason"):
            title = tr("本组求解已停止")
        if latest:
            if self.kind == "nmr" and nmr.get("phase") in ("shield", "coupling"):
                title = tr("核屏蔽") if nmr["phase"] == "shield" else tr("J 耦合")
            if self._failed:
                title = tr("计算异常结束")
            elif ready and self._verified is False:
                title = tr("待核对输出")
                ready = False
            elif ready:
                title = tr("ORCA 正常终止")
            elif snap.get("terminated"):
                title = tr("输出不完整")
        line = g.get("end_line") or (g.get("row_lines") or [None])[-1] or g.get("line")
        if latest and self.kind == "nmr":
            line = max(line or 0, nmr.get("last_line", 0))
        self.line.setText(tr("日志第 {n} 行", n=line) if line else "")
        self.progress.setVisible(bool(total and count is not None))
        if total and count is not None:
            self.progress.setRange(0, total)
            self.progress.setValue(count)
            more = _counter(tr("本组已解方程"), count, total)
        elif not snap.get("terminated") and not self._failed:
            seconds = self._elapsed if self._elapsed is not None else time.monotonic() - self._time_zero
            more = tr("已监控 {n} s", n=int(seconds))
        self.status.set_readout(title, "err" if self._failed else "ok" if ready else "blue", sub=more)
        self.chart.setVisible(bool(rows))
        self.idle.setVisible(not rows)
        if not rows:
            self.idle.setText(tr("输出中尚无可绘制的响应迭代记录。"))
            self._plotted = None
            return
        key = (get_language(), g["index"], len(rows), tuple(row.items()), g["seconds"], g["solved"])
        if key == self._plotted:
            return
        self._plotted = key
        xs = [r["iteration"] for r in rows]
        self.count._y_fixed = (0.0, total * 1.05)
        self.seconds._y_fixed = (0.0, max(0.1, max(r["seconds"] for r in rows) * 1.1))
        self.residual.set_metrics(
            [dict(name="‖err‖ max", xs=xs, raw_vals=[r["error"] for r in rows], color=T.TEXT)]
        )
        self.error_card.set_readout(f"{row['error']:.4e}", sub=tr("迭代编号 {n}", n=xs[-1]))
        self.count_card.set_readout(
            f"{count} / {total}",
            "ok" if g["solved"] else "blue",
            sub=tr("共 1 轮") if len(rows) == 1 else tr("共 {n} 轮", n=len(rows)),
        )
        elapsed = g["seconds"]
        if elapsed is None:
            elapsed = sum(r["seconds"] for r in rows)
        self.time_card.set_readout(f"{row['seconds']:.1f} s", sub=tr("累计 {t:.1f} s", t=elapsed))
        for widget, key, title in (
            (self.count, "done", tr("已解方程")),
            (self.seconds, "seconds", "s"),
        ):
            widget.set_profile(
                [
                    dict(
                        x=r["iteration"],
                        step=r["iteration"],
                        y=r[key],
                        hover=(
                            f"#{r['iteration']} · {r['done']}/{r['total']} · "
                            f"‖err‖ max {r['error']:.4e} · {r['seconds']:.1f} s"
                        ),
                    )
                    for r in rows
                ],
                val_label=title,
            )


def history_dialog(parent, snap):
    """Read-only snapshot of prior steps. Never redirect live synchronization to an old step."""
    box = QDialog(parent)
    box.setAttribute(Qt.WA_DeleteOnClose)
    box.setWindowTitle(tr("作业历史"))
    box.resize(720, 440)
    layout = QVBoxLayout(box)
    selector = QComboBox()
    steps = [*snap.get("history", ()), snap]
    for step in steps:
        selector.addItem(
            tr("作业 {n}", n=step.get("job", 1)) + " · " + (step.get("route") or step["task"].upper())
        )
    layout.addWidget(selector)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    layout.addWidget(details, 1)

    def select(index):
        step = steps[index]
        lines = [tr("日志第 {n} 行", n=step["start_line"]), step.get("route") or ""]
        energies = step.get("energies") or []
        if energies:
            lines += [
                "",
                tr("能量") + " (Eh)",
                *(f"#{i}    {e:.12f}" for i, e in enumerate(energies, 1)),
            ]
        nmr = step.get("nmr") or {}
        if nmr.get("shield"):
            lines.append(_counter(tr("核屏蔽"), nmr["shield_count"], nmr["target_shield"]))
        if nmr.get("coupling"):
            lines.append(_counter(tr("J 耦合"), nmr["pair_count"], nmr["target_pairs"]))
        for group in step.get("responses", ()):
            lines += ["", _group_label(group) + " · " + tr("日志第 {n} 行", n=group["line"])]
            lines.extend(
                f"#{r['iteration']}   {r['done']}/{r['total']}    ‖err‖ max "
                f"{r['error']:.4e}    {r['seconds']:.1f} s"
                for r in group["iterations"]
            )
        details.setPlainText("\n".join(lines))

    selector.currentIndexChanged.connect(select)
    select(0)
    box.show()
    return box
