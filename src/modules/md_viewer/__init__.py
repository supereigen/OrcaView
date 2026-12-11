# -*- coding: utf-8 -*-
"""modules.md_viewer —— 分子动力学（AIMD / 轨迹）查看模块。

展示 ORCA MD（或任意多帧 MD 轨迹）的温度、势能 E_pot、动能 E_kin、总能 E_tot 曲线；
点击曲线任意时间步发射 `frame_selected(int)` 联动 3D 结构与底部点线帧切换器。
"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from display.plot2d import PlotSeries, ScientificPlotWidget

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "md_viewer",
    "name": "分子动力学轨迹",
    "category": "trajectory",
    "version": __version__,
    "right_panel_priority": 25,
}


class MDViewerWidget(QWidget):
    """分子动力学时间演化曲线面板。"""

    frame_selected = Signal(int)

    def __init__(self, doc: dict | None = None, parent=None):
        super().__init__(parent)
        self._steps: list[dict] = []
        self._n_frames: int = 0
        self._cur_frame: int = 0
        self._playing: bool = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("显示曲线"))
        self.combo = QComboBox()
        for label, key in (
            ("总能量 E_tot (Eh)", "e_tot_eh"),
            ("势能 E_pot (Eh)", "e_pot_eh"),
            ("动能 E_kin (Eh)", "e_kin_eh"),
            ("瞬时温度 T (K)", "temperature_k"),
        ):
            self.combo.addItem(label, key)
        self.combo.currentIndexChanged.connect(self._replot)
        bar.addWidget(self.combo, 1)
        lay.addLayout(bar)

        # 轨迹连续回放控制栏（播放/暂停 · 倍速 · 循环）
        play_bar = QHBoxLayout()
        play_bar.setSpacing(6)
        self.btn_play = QPushButton("播放轨迹")
        self.btn_play.setFixedWidth(82)
        self.btn_play.clicked.connect(self._toggle_play)
        play_bar.addWidget(self.btn_play)

        play_bar.addWidget(QLabel("倍速"))
        self.combo_speed = QComboBox()
        for lbl, ms in (("0.5×", 240), ("1×", 120), ("2×", 60), ("4×", 30)):
            self.combo_speed.addItem(lbl, ms)
        self.combo_speed.setCurrentIndex(1)
        self.combo_speed.currentIndexChanged.connect(self._on_speed_changed)
        play_bar.addWidget(self.combo_speed)

        self.cb_loop = QCheckBox("循环")
        self.cb_loop.setChecked(True)
        play_bar.addWidget(self.cb_loop)

        self.lbl_frame = QLabel("帧 0 / 0")
        self.lbl_frame.setStyleSheet("color: #1D4ED8; font-size: 8.5pt; font-weight: 600;")
        play_bar.addStretch(1)
        play_bar.addWidget(self.lbl_frame)
        lay.addLayout(play_bar)

        self.lbl_info = QLabel("暂无分子动力学步数据")
        self.lbl_info.setStyleSheet("color: #475569; font-size: 9pt;")
        lay.addWidget(self.lbl_info)

        self.plot = ScientificPlotWidget(self, wheel_needs_ctrl=True)
        self.plot.point_clicked.connect(self._on_plot_clicked)
        lay.addWidget(self.plot, 1)

        self._play_timer = QTimer(self)
        self._play_timer.setInterval(120)
        self._play_timer.timeout.connect(self._advance_frame)

        if doc:
            self.set_document(doc)

    def _on_plot_clicked(self, idx: int):
        self._cur_frame = max(0, int(idx))
        self._update_frame_label()
        self.frame_selected.emit(self._cur_frame)

    def _on_speed_changed(self):
        ms = int(self.combo_speed.currentData() or 120)
        self._play_timer.setInterval(ms)

    def _toggle_play(self):
        total = max(self._n_frames, len(self._steps))
        if total <= 1:
            return
        self._playing = not self._playing
        if self._playing:
            self.btn_play.setText("暂停")
            self._play_timer.start()
        else:
            self.btn_play.setText("播放轨迹")
            self._play_timer.stop()

    def _advance_frame(self):
        total = max(self._n_frames, len(self._steps))
        if total <= 1:
            self._toggle_play()
            return
        nxt = self._cur_frame + 1
        if nxt >= total:
            if self.cb_loop.isChecked():
                nxt = 0
            else:
                self._playing = False
                self._play_timer.stop()
                self.btn_play.setText("播放轨迹")
                return
        self._cur_frame = nxt
        self._update_frame_label()
        self.frame_selected.emit(self._cur_frame)

    def _update_frame_label(self):
        total = max(self._n_frames, len(self._steps))
        if 0 <= self._cur_frame < len(self._steps) and self._steps[self._cur_frame].get("time_fs") is not None:
            t_fs = float(self._steps[self._cur_frame]["time_fs"])
            self.lbl_frame.setText(f"帧 {self._cur_frame + 1}/{total} · {t_fs:.1f} fs")
        else:
            self.lbl_frame.setText(f"帧 {self._cur_frame + 1 if total else 0}/{total}")

    def closeEvent(self, event):
        self._play_timer.stop()
        super().closeEvent(event)

    def set_document(self, doc: dict):
        self._play_timer.stop()
        self._playing = False
        self.btn_play.setText("播放轨迹")
        self._steps = list((doc or {}).get("md_steps") or [])
        n_frames = len((doc or {}).get("frames") or [])
        self._n_frames = n_frames
        self._cur_frame = 0
        self.btn_play.setEnabled(max(n_frames, len(self._steps)) > 1)
        self._update_frame_label()
        if self._steps:
            t_end = self._steps[-1].get("time_fs", len(self._steps))
            temps = [s["temperature_k"] for s in self._steps if s.get("temperature_k") is not None]
            t_avg = f" · 平均温度 {sum(temps)/len(temps):.1f} K" if temps else ""
            self.lbl_info.setText(f"共 {len(self._steps)} 步（总时长 {t_end:.1f} fs，轨迹 {n_frames} 帧）{t_avg}")
        else:
            self.lbl_info.setText(f"多帧轨迹 {n_frames} 帧（未检测到 ORCA MD 步能量块）")
        self._replot()

    def _replot(self):
        key = str(self.combo.currentData() or "e_tot_eh")
        xs, ys = [], []
        for idx, s in enumerate(self._steps):
            val = s.get(key)
            if val is not None:
                xs.append(float(s.get("time_fs", idx)))
                ys.append(float(val))
        color = "#EA580C" if key == "temperature_k" else "#2563EB"
        self.plot.set_plot(
            [PlotSeries(self.combo.currentText(), xs, ys, color=color, show_markers=len(xs) <= 80)] if xs else [],
            title=self.combo.currentText(), xlabel="模拟时间 (fs)", ylabel=self.combo.currentText(),
        )


def build_widget(doc: dict | None = None, parent=None) -> MDViewerWidget:
    return MDViewerWidget(doc, parent=parent)
