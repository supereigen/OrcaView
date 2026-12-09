# -*- coding: utf-8 -*-
"""display.frame_strip —— 底部点线图式多帧/轨迹切换控件（取代连续滑动条）。

形态与交互（任务书 4.12.4）：
- 一条水平细线连接离散圆点，每个点代表一个结构帧（优化步 / TS / IRC / MD 时间步）；
- 鼠标悬停在圆点上放大并显示步号/能量提示，点击任意圆点即刻跳转到对应结构；
- 当前帧以高亮实心圆点标出，若指定 TS 帧则以橙色菱形/圆点突出显示；
- 长轨迹缩小标记；间距不足一个像素时，以连续点带呈现全部帧。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


class _TransportButton(QPushButton):
    """矢量自绘播放/暂停与单步切换按钮（抗锯齿几何图标，告别字体字形错乱）。"""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self._kind = kind            # "play" | "prev" | "next"
        self._playing = False
        self._hovered = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0px; }")
        if kind == "play":
            self.setFixedSize(28, 28)
        else:
            self.setFixedSize(24, 24)

    def set_playing(self, playing: bool) -> None:
        flag = bool(playing)
        if flag != self._playing:
            self._playing = flag
            self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        cx, cy = w * 0.5, h * 0.5
        enabled = self.isEnabled()

        if self._kind == "play":
            r = QRectF(1.5, 1.5, w - 3.0, h - 3.0)
            if not enabled:
                bg = QColor("#F1F5F9")
                bd = QColor("#E2E8F0")
                fg = QColor("#94A3B8")
            elif self._playing:
                bg = QColor("#1D4ED8" if self.isDown() else ("#1E40AF" if self._hovered else "#2563EB"))
                bd = QColor("#1D4ED8")
                fg = QColor("#FFFFFF")
            else:
                bg = QColor("#DBEAFE" if self.isDown() else ("#E0ECFF" if self._hovered else "#EFF6FF"))
                bd = QColor("#60A5FA" if self._hovered else "#93C5FD")
                fg = QColor("#1D4ED8")

            p.setPen(QPen(bd, 1.25))
            p.setBrush(bg)
            p.drawEllipse(r)

            p.setPen(Qt.NoPen)
            p.setBrush(fg)
            if self._playing:
                # 清晰双竖条暂停图标
                bar_w, bar_h, gap = 2.8, 9.4, 3.0
                top = cy - bar_h * 0.5
                p.drawRoundedRect(QRectF(cx - gap * 0.5 - bar_w, top, bar_w, bar_h), 1.1, 1.1)
                p.drawRoundedRect(QRectF(cx + gap * 0.5, top, bar_w, bar_h), 1.1, 1.1)
            else:
                # 光学居中实心圆角播放三角
                tri = QPolygonF([
                    QPointF(cx - 3.2, cy - 5.2),
                    QPointF(cx - 3.2, cy + 5.2),
                    QPointF(cx + 5.6, cy),
                ])
                p.drawPolygon(tri)
        else:
            # 上一帧 / 下一帧轻质感圆形悬停底 + 锐利矢量箭头
            r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
            if enabled and (self._hovered or self.isDown()):
                p.setPen(QPen(QColor("#CBD5E1"), 1.0))
                p.setBrush(QColor("#E2E8F0" if self.isDown() else "#F1F5F9"))
                p.drawRoundedRect(r, 6.0, 6.0)
            fg = QColor("#CBD5E1") if not enabled else (QColor("#2563EB") if self._hovered else QColor("#475569"))
            pen = QPen(fg, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            path = QPainterPath()
            if self._kind == "prev":
                path.moveTo(cx + 2.2, cy - 4.2)
                path.lineTo(cx - 2.4, cy)
                path.lineTo(cx + 2.2, cy + 4.2)
            else:
                path.moveTo(cx - 2.2, cy - 4.2)
                path.lineTo(cx + 2.4, cy)
                path.lineTo(cx - 2.2, cy + 4.2)
            p.drawPath(path)


class _DotTrack(QWidget):
    dot_clicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(28)
        self.setMaximumHeight(32)
        self.setCursor(Qt.PointingHandCursor)
        self.n_frames = 0
        self.current = 0
        self.ts_index: int | None = None
        self.labels: list[str] = []
        self._hover: int | None = None

    def configure(self, n_frames: int, current: int = 0, *,
                  ts_index: int | None = None, labels: list[str] | None = None):
        self.n_frames = max(0, int(n_frames))
        self.current = max(0, min(self.n_frames - 1, int(current))) if self.n_frames else 0
        self.ts_index = ts_index
        self.labels = list(labels or [])
        self._hover = None
        self.setToolTip("")
        self.update()

    def set_current(self, idx: int):
        if self.n_frames <= 0:
            return
        self.current = max(0, min(self.n_frames - 1, int(idx)))
        self.update()

    def _spacing(self) -> float:
        return max(1, self.width() - 24) / max(1, self.n_frames - 1)

    def _frame_x(self, idx: int) -> float:
        return self.width() / 2 if self.n_frames == 1 else 12 + idx * self._spacing()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if not self.n_frames:
            return
        cy = self.height() / 2.0
        x0 = self._frame_x(0)
        x1 = self._frame_x(self.n_frames - 1)
        # 水平连接线
        p.setPen(QPen(QColor("#CBD5E1"), 2.0))
        p.drawLine(QPointF(x0, cy), QPointF(x1, cy))

        # 已走过部分强调线
        cur_x = self._frame_x(self.current)
        p.setPen(QPen(QColor("#93C5FD"), 2.4))
        p.drawLine(QPointF(x0, cy), QPointF(cur_x, cy))

        spacing = self._spacing()
        if spacing <= 1:
            p.setPen(QPen(QColor("#64748B"), 2.0))
            p.drawLine(QPointF(cur_x, cy), QPointF(x1, cy))
        elif spacing < 5:
            p.setPen(QPen(QColor("#64748B"), 1.5))
            p.drawPoints(QPolygonF([QPointF(self._frame_x(i), cy)
                                    for i in range(self.n_frames)]))
        else:
            r = min(3.5, spacing * 0.32)
            p.setPen(QPen(QColor("#64748B"), 1.2))
            p.setBrush(QColor("#FFFFFF"))
            for idx in range(self.n_frames):
                p.drawEllipse(QPointF(self._frame_x(idx), cy), r, r)

        for idx in (self.ts_index, self._hover, self.current):
            if idx is None or not 0 <= idx < self.n_frames:
                continue
            is_cur = idx == self.current
            is_hov = idx == self._hover
            is_ts = self.ts_index is not None and idx == self.ts_index
            if is_cur:
                r = 5.5
                p.setPen(QPen(QColor("#1D4ED8"), 2.0))
                p.setBrush(QColor("#2563EB"))
            elif is_ts:
                r = 5.0 if not is_hov else 6.0
                p.setPen(QPen(QColor("#C2410C"), 1.6))
                p.setBrush(QColor("#F97316"))
            elif is_hov:
                r = 4.8
                p.setPen(QPen(QColor("#2563EB"), 1.5))
                p.setBrush(QColor("#DBEAFE"))
            p.drawEllipse(QPointF(self._frame_x(idx), cy), r, r)

    def _hit(self, x: float) -> int | None:
        if not self.n_frames or not self._frame_x(0) - 14 <= x <= self._frame_x(self.n_frames - 1) + 14:
            return None
        idx = round((x - self._frame_x(0)) / self._spacing())
        return max(0, min(self.n_frames - 1, idx))

    def mouseMoveEvent(self, e):
        idx = self._hit(e.position().x())
        if idx != self._hover:
            self._hover = idx
            if idx is not None:
                extra = f" · {self.labels[idx]}" if idx < len(self.labels) and self.labels[idx] else ""
                self.setToolTip(f"帧 {idx + 1} / {self.n_frames}{extra}")
            else:
                self.setToolTip("")
            self.update()

    def leaveEvent(self, e):
        self._hover = None
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            idx = self._hit(e.position().x())
            if idx is not None:
                self.dot_clicked.emit(idx)


class FrameDotStrip(QWidget):
    """底部点线帧切换条与顺序播放控制。"""

    frame_selected = Signal(int)
    playback_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 2, 10, 2)
        lay.setSpacing(6)
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._advance)

        self.btn_play = _TransportButton("play", self)
        self.btn_play.clicked.connect(self._toggle_playback)
        lay.addWidget(self.btn_play)

        self.btn_prev = _TransportButton("prev", self)
        self.btn_prev.setToolTip("上一帧")
        self.btn_prev.clicked.connect(self._prev)
        lay.addWidget(self.btn_prev)

        self.track = _DotTrack(self)
        self.track.dot_clicked.connect(self._on_pick)
        lay.addWidget(self.track, 1)

        self.btn_next = _TransportButton("next", self)
        self.btn_next.setToolTip("下一帧")
        self.btn_next.clicked.connect(self._next)
        lay.addWidget(self.btn_next)

        self.lbl_info = QLabel("帧 0 / 0")
        self.lbl_info.setStyleSheet("color: #475569; font-size: 9pt;")
        lay.addWidget(self.lbl_info)
        self._refresh_label()

    def configure(self, n_frames: int, current: int = 0, *,
                  ts_index: int | None = None, labels: list[str] | None = None):
        self.pause()
        self.track.configure(n_frames, current, ts_index=ts_index)
        self.set_labels(labels or [])

    def set_current(self, idx: int):
        self.track.set_current(idx)
        self._refresh_label()

    def set_labels(self, labels: list[str]) -> None:
        self.track.labels = list(labels)
        self.track._hover = None
        self.track.setToolTip("")
        metrics = self.lbl_info.fontMetrics()
        n = self.track.n_frames
        base = f"结构帧 {n} / {n}" if n else "0 / 0"
        extra = max((metrics.horizontalAdvance(f"  {label}") for label in labels if label),
                    default=0)
        self.lbl_info.setFixedWidth(metrics.horizontalAdvance(base) + extra + 2)
        self._refresh_label()

    def is_playing(self) -> bool:
        return self._timer.isActive()

    def pause(self) -> None:
        if self.is_playing():
            self._timer.stop()
            self._refresh_label()
            self.playback_changed.emit(False)

    def hideEvent(self, event):
        self.pause()
        super().hideEvent(event)

    def _toggle_playback(self):
        if self.is_playing():
            self.pause()
        elif self.track.n_frames > 1:
            self._timer.start()
            self._refresh_label()
            self.playback_changed.emit(True)
            if self.track.current == self.track.n_frames - 1:
                self._select(0)

    def _advance(self):
        if self.track.current < self.track.n_frames - 1:
            self._select(self.track.current + 1)
        if self.track.current == self.track.n_frames - 1:
            self.pause()

    def _refresh_label(self):
        n = self.track.n_frames
        c = self.track.current
        if n <= 0:
            self.lbl_info.setText("0 / 0")
        else:
            extra = f"  {self.track.labels[c]}" if c < len(self.track.labels) and self.track.labels[c] else ""
            self.lbl_info.setText(f"结构帧 {c + 1} / {n}{extra}")
        self.btn_prev.setEnabled(n > 1 and c > 0)
        self.btn_next.setEnabled(n > 1 and c < n - 1)
        self.btn_play.setEnabled(n > 1)
        self.btn_play.set_playing(self.is_playing())
        action = "暂停轨迹" if self.is_playing() else "播放轨迹"
        self.btn_play.setToolTip(action)
        self.btn_play.setAccessibleName(action)

    def _select(self, idx: int):
        self.set_current(idx)
        self.frame_selected.emit(idx)

    def _on_pick(self, idx: int):
        self.pause()
        self._select(idx)

    def _prev(self):
        if self.track.current > 0:
            self._on_pick(self.track.current - 1)

    def _next(self):
        if self.track.current + 1 < self.track.n_frames:
            self._on_pick(self.track.current + 1)
