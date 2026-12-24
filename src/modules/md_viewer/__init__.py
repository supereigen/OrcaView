"""Simulation step data and independently sampled XYZ trajectory frames."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import ui_tokens as T
from core.dynamics import frame_links
from core.i18n import tr, attach_retranslator
from display.plot2d import PlotSeries, ScientificPlotWidget

__version__ = "0.1.0"
MODULE_INFO = {
    "id": "md_viewer",
    "name": "分子动力学轨迹",
    "category": "trajectory",
    "version": __version__,
    "right_panel_priority": 25,
}

_FIELDS = (
    ("总能量 E_tot (Eh)", "e_tot_eh"),
    ("势能 E_pot (Eh)", "e_pot_eh"),
    ("动能 E_kin (Eh)", "e_kin_eh"),
    ("瞬时温度 T (K)", "temperature_k"),
)


class MDViewerWidget(QWidget):
    frame_selected = Signal(int)

    def __init__(self, doc=None, parent=None):
        super().__init__(parent)
        self._steps = []
        self._keys = []
        self._frames = {}
        self._reverse = {}
        self._n_frames = self._cur_frame = 0
        self._playing = False
        self._unmapped = None
        self._play_timer = QTimer(self, interval=120)
        self._play_timer.timeout.connect(self._advance_frame)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        bar = QHBoxLayout()
        self.curve_label = QLabel()
        bar.addWidget(self.curve_label)
        self.combo = QComboBox()
        for label, key in _FIELDS:
            self.combo.addItem(tr(label), key)
        self.combo.currentIndexChanged.connect(self._replot)
        bar.addWidget(self.combo, 1)
        self.segment = QComboBox()
        self.segment.currentIndexChanged.connect(self._replot)
        bar.addWidget(self.segment)
        lay.addLayout(bar)
        controls = QHBoxLayout()
        self.btn_play = QPushButton()
        self.btn_play.clicked.connect(self._toggle_play)
        self.speed_label = QLabel()
        self.combo_speed = QComboBox()
        for label, ms in (("0.5×", 240), ("1×", 120), ("2×", 60), ("4×", 30)):
            self.combo_speed.addItem(label, ms)
        self.combo_speed.setCurrentIndex(1)
        self.combo_speed.currentIndexChanged.connect(self._on_speed_changed)
        self.cb_loop = QCheckBox()
        self.cb_loop.setChecked(True)
        for w in (self.btn_play, self.speed_label, self.combo_speed, self.cb_loop):
            controls.addWidget(w)
        controls.addStretch(1)
        lay.addLayout(controls)
        self.lbl_frame = QLabel()
        self.lbl_frame.setStyleSheet(f"color:{T.ACCENT};")
        self.lbl_info = QLabel()
        self.lbl_info.setStyleSheet(f"color:{T.TEXT_2};")
        for label in (self.lbl_frame, self.lbl_info):
            label.setWordWrap(True)
            lay.addWidget(label)
        self.plot = ScientificPlotWidget(self, wheel_needs_ctrl=True)
        self.plot.point_clicked.connect(self._on_plot_clicked)
        lay.addWidget(self.plot, 1)
        self.set_document(doc or {})
        attach_retranslator(self)

    def _on_plot_clicked(self, index):
        if not 0 <= index < len(self._keys):
            return
        self._stop()
        row = self._keys[index]
        if row not in self._frames:
            self._unmapped = self._steps[row]["step"]
            self.plot.set_selected_index(index)
            self._update_frame_label()
            return
        index = self._frames[row]
        self.highlight(index)
        self.frame_selected.emit(index)

    def _on_speed_changed(self):
        self._play_timer.setInterval(int(self.combo_speed.currentData() or 120))

    def _stop(self):
        self._play_timer.stop()
        self._playing = False
        self.btn_play.setText(tr("播放"))

    def _toggle_play(self):
        if self._playing or self._n_frames <= 1:
            self._stop()
            return
        self._playing = True
        self.btn_play.setText(tr("暂停"))
        self._play_timer.start()

    def _advance_frame(self):
        nxt = self._cur_frame + 1
        if nxt >= self._n_frames:
            if not self.cb_loop.isChecked() or self._n_frames <= 1:
                self._stop()
                return
            nxt = 0
        self.highlight(nxt)
        self.frame_selected.emit(nxt)

    def highlight(self, index):
        if not 0 <= index < self._n_frames:
            return
        self._cur_frame = index
        self._unmapped = None
        row = self._reverse.get(index)
        if row is not None:
            seg = self._steps[row].get("segment", 0)
            sel = self.segment.findData(seg)
            if sel >= 0 and sel != self.segment.currentIndex():
                self.segment.setCurrentIndex(sel)
        self._update_frame_label()
        self.plot.set_selected_index(self._point_index.get(row))

    def _update_frame_label(self):
        if self._unmapped is not None:
            self.lbl_frame.setText(tr("第 {n} 步没有可核对的结构帧。", n=self._unmapped))
            return
        labels = [
            tr("帧 {i}/{total}", i=self._cur_frame + 1 if self._n_frames else 0, total=self._n_frames)
        ]
        row = self._reverse.get(self._cur_frame)
        if row is not None:
            item = self._steps[row]
            labels.append(tr("第 {n} 步", n=item["step"]))
            if item.get("time_fs") is not None:
                labels.append(f"{item['time_fs']:.6g} fs")
        self.lbl_frame.setText(" · ".join(labels))

    def hideEvent(self, event):
        self._stop()
        super().hideEvent(event)

    def set_document(self, doc):
        self._stop()
        self._steps = list(doc.get("md_steps") or [])
        self._complete = doc.get("md_complete")
        frames = doc.get("frames") or []
        self._n_frames = len(frames)
        self._cur_frame = 0
        self._unmapped = None
        self._frames = frame_links(self._steps, frames)
        for i, row in enumerate(self._steps):
            k = row.get("frame_index")
            if isinstance(k, int) and 0 <= k < len(frames):
                self._frames[i] = k
        self._reverse = {k: i for i, k in self._frames.items()}
        self.btn_play.setEnabled(self._n_frames > 1)
        with QSignalBlocker(self.segment):
            self.segment.clear()
            for i, key in enumerate(dict.fromkeys(s.get("segment", 0) for s in self._steps), 1):
                self.segment.addItem("", key)
            self.segment.setCurrentIndex(self.segment.count() - 1)
        self.segment.setVisible(self.segment.count() > 1)
        self.on_language_changed()

    def on_language_changed(self):
        self.curve_label.setText(tr("显示曲线"))
        self.speed_label.setText(tr("倍速"))
        self.cb_loop.setText(tr("循环"))
        self.btn_play.setText(tr("暂停") if self._playing else tr("播放"))
        self.btn_play.setToolTip(tr("播放或暂停轨迹"))
        self.btn_play.setAccessibleName(self.btn_play.toolTip())
        self.btn_play.setMinimumWidth(
            max(self.btn_play.fontMetrics().horizontalAdvance(tr(s)) for s in ("播放", "暂停")) + 36
        )
        with QSignalBlocker(self.combo), QSignalBlocker(self.segment):
            for i, (label, key) in enumerate(_FIELDS):
                self.combo.setItemText(i, tr(label))
            for i in range(self.segment.count()):
                self.segment.setItemText(i, tr("第 {i} 段", i=i + 1))
        self._update_frame_label()
        self._replot()

    def _replot(self, *_):
        key = self.combo.currentData()
        segment = self.segment.currentData()
        rows = [i for i, s in enumerate(self._steps) if s.get("segment", 0) == segment]
        timed = bool(rows) and all(self._steps[i].get("time_fs") is not None for i in rows)
        self._keys = [i for i in rows if self._steps[i].get(key) is not None]
        self._point_index = {i: n for n, i in enumerate(self._keys)}
        xs = [float(self._steps[i]["time_fs" if timed else "step"]) for i in self._keys]
        ys = [float(self._steps[i][key]) for i in self._keys]
        text = [tr("{n} 步", n=len(rows)), tr("{n} 帧", n=self._n_frames)]
        temps = [
            self._steps[i]["temperature_k"]
            for i in rows
            if self._steps[i].get("temperature_k") is not None
        ]
        if temps:
            text.append(tr("平均温度 {t:.1f} K", t=sum(temps) / len(temps)))
        if self._complete is False:
            text.append(tr("输出尚未结束"))
        if not xs:
            text.append(tr("暂无可用数据"))
        self.lbl_info.setText(" · ".join(text))
        color = T.WARNING if key == "temperature_k" else T.ACCENT
        self.plot.set_plot(
            [PlotSeries(self.combo.currentText(), xs, ys, color=color, show_markers=len(xs) <= 80)]
            if xs
            else [],
            title=self.combo.currentText(),
            xlabel=tr("模拟时间 (fs)") if timed else tr("步号"),
            ylabel=self.combo.currentText(),
        )
        self.plot.set_selected_index(self._point_index.get(self._reverse.get(self._cur_frame)))


def build_widget(doc=None, parent=None):
    return MDViewerWidget(doc, parent=parent)
