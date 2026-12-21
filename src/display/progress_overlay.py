# -*- coding: utf-8 -*-
"""display.progress_overlay —— 全局分阶段加载进度条遮罩（告别鼠标空转圈）。"""
from __future__ import annotations

import time
from PySide6.QtCore import Qt, QTimer, QRect
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from core import ui_tokens as T
from core.i18n import tr


def stage_text(message: str) -> str:
    """Translate parser status on the UI thread and keep the source filename literal."""
    # Parser messages can include counters and arbitrary paths after the prefix.
    labels = {
        "解析完成": tr("正在准备显示…"),
        "解析分子轨道中": tr("正在解析分子轨道…"),
        "正在构建分子三维结构网格": tr("正在构建分子三维结构网格…"),
        "识别文件类型：": tr("正在识别文件…"),
        "读取结构文件：": tr("正在读取分子结构…"),
        "正在载入 ": tr("正在载入文件…"),
        "解析 ORCA 输入文件：": tr("解析 ORCA 输入文件"),
        "正在解析轨道文件 ": tr("正在解析分子轨道…"),
        "正在解析分子轨道文件 ": tr("正在解析分子轨道…"),
        "正在解析格点文件 ": tr("正在解析格点…"),
        "读取三维格点数据：": tr("正在解析格点…"),
        "正在调用 orca_2mkl 转换 ": tr("正在转换波函数…"),
        "转换二维结构为三维构象：": tr("正在生成三维分子构象…"),
    }
    for prefix, label in labels.items():
        if message.startswith(prefix):
            return label
    return tr(message)


def estimated_fill(floor: float, seconds: float) -> float:
    """Visual estimate only. Keep space for the actual completion callback."""
    t = max(0., seconds)
    return floor + (98. - floor) * t / (t + 40.)


class LoadingProgressOverlay(QWidget):
    """One foreground operation. Short operations never enter the widget stack."""

    DELAY = 0.2
    STALL = 1.6

    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self._started = None
        self._task = None
        self._finishing = False
        self._target = self._shown = 0
        self._updated = 0.
        self._area = QRect()
        self.compact = compact
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, compact)
        self._opaque = False
        self.setStyleSheet("background: transparent;" if compact else self._backdrop_qss(False))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setAlignment(Qt.AlignCenter)
        card = self._card = QFrame(self)
        card.setObjectName("taskProgress")
        card.setStyleSheet(
            f"QFrame#taskProgress {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 9px; }}")
        v = QVBoxLayout(card)
        v.setContentsMargins(14, 9 if compact else 16, 14, 9 if compact else 16)
        v.setSpacing(5)
        heading = QHBoxLayout()
        self.lbl_title = QLabel(tr("正在载入文件…"))
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setStyleSheet(f"font-weight: 600; color: {T.TEXT};")
        self.lbl_elapsed = QLabel()
        self.lbl_elapsed.setStyleSheet(f"color: {T.TEXT_MUTED};")
        heading.addWidget(self.lbl_title, 1)
        heading.addWidget(self.lbl_elapsed)
        v.addLayout(heading)
        self.lbl_stage = QLabel()
        self.lbl_stage.setStyleSheet(f"font-size: 9pt; color: {T.TEXT_2};")
        self.lbl_stage.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_stage.setWordWrap(True)
        v.addWidget(self.lbl_stage)
        self.bar = QProgressBar()
        self.bar.setRange(0, 10000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5 if compact else 8)
        self.bar.setStyleSheet(
            f"QProgressBar {{ border: none; border-radius: 2px; background: {T.SURFACE_SUNKEN}; }}"
            f"QProgressBar::chunk {{ background: {T.ACCENT}; border-radius: 2px; }}")
        v.addWidget(self.bar)
        self.cancel = QPushButton(tr("取消加载并关闭标签页"), card)
        self.cancel.hide()
        v.addWidget(self.cancel, alignment=Qt.AlignmentFlag.AlignRight)
        outer.addWidget(card)
        self.hide()

    @staticmethod
    def _backdrop_qss(opaque: bool) -> str:
        # 仅作用于遮罩自身，避免样式级联覆盖内部卡片
        bg = T.SURFACE if opaque else "rgba(255, 255, 255, 200)"
        return f"LoadingProgressOverlay {{ background: {bg}; }}"

    def set_opaque(self, opaque: bool) -> None:
        """文件载入期间使用不透明背景，彻底遮住后台页面切换与三维画布初始化，进度走完直接显示分子。"""
        opaque = bool(opaque)
        if opaque != self._opaque:
            self._opaque = opaque
            self.setStyleSheet(self._backdrop_qss(opaque))

    def place(self, area):
        self._area = QRect(area)
        width = max(120, min(330 if self.compact else 410, area.width() - 16))
        self._card.setFixedWidth(width)
        if self.compact:
            h = min(area.height(), max(78, self._card.sizeHint().height()))
            self.setGeometry(area.center().x() - width//2, area.top()+18, width, h)
        else:
            self.setGeometry(area)

    def show_progress(self, percent: int | None, stage: str = "", *, title: str | None = None,
                      opaque: bool | None = None, rect=None, task=None, immediate=False):
        now = time.monotonic()
        new = self._started is None or task != self._task or self._finishing
        if new:
            self.hide()
            self._started = self._updated = now
            self._target = 0.
            self._shown = 2.
            self._estimate_from = self._shown
            self.bar.setValue(round(self._shown * 100))
            self.lbl_elapsed.clear()
            self.cancel.setText(tr("取消加载并关闭标签页"))
            self._task = task
            self._finishing = False
            self._timer.start(24 if self.compact else 40)
        if opaque is not None:
            self.set_opaque(opaque)
        self.lbl_title.setText(title or tr("正在载入文件…"))
        if new or (stage and stage != self._last_stage):
            self._last_stage = stage
            self.lbl_stage.setText(stage_text(stage))
        self.lbl_stage.setVisible(bool(self.lbl_stage.text()) and self.lbl_title.text() != self.lbl_stage.text())
        # Negative values mean that the source has no quantitative estimate. They
        # must never switch Qt to its repeating busy animation or reset the bar.
        if percent is not None and percent >= 0:
            target = min(98. if self.compact else 94., float(percent))
            if target > self._target:
                self._target = target
                if target > self._shown:
                    self._estimate_from = target
                    self._updated = now
        if new:
            self._shown = max(self._shown, min(6., self._target))
            self.bar.setValue(round(self._shown * 100))
        area = rect if rect is not None else self.parentWidget().rect() if self.parentWidget() else self.rect()
        if new or area != self._area:
            self.place(area)
        if immediate and self.isHidden():
            self.show()
            self.raise_()
            # Submit a real first paint without entering a nested event loop.
            self.repaint()

    def _tick(self):
        if self._started is None:
            return
        now = time.monotonic()
        elapsed = now - self._started
        if self.isHidden() and elapsed < self.DELAY:
            return
        self.lbl_elapsed.setText(tr("已用 {time}", time=f"{int(elapsed)//60:02d}:{int(elapsed)%60:02d}"))
        if self._finishing:
            if self._shown >= 100.:
                self.hide_progress()
                return
            # Only an explicit, successful result unlocks the last two percent.
            # Keep the view interactive while the small hint catches up.
            gap = 100. - self._shown
            self._shown += min(gap, self._finish_step, max(.8, gap*.4))
            self.bar.setValue(round(self._shown * 100))
            return
        wait = now - self._updated - (self.STALL if self._target else 0.)
        goal = max(self._target, estimated_fill(self._estimate_from, wait))
        if self.compact:
            # For a long opaque phase allow a little movement, but reserve
            # the following measured phases. Never let elapsed time outrun them.
            if self._target > 0:
                goal = min(goal, self._target + 4.)
            else:
                goal = 2. + 91. * elapsed / (elapsed + 5.)
        remaining = max(0., goal - self._shown)
        if self.compact:
            self._shown += min(remaining, 3.5, .12 + remaining * .19)
        else:
            self._shown += min(remaining, 1.4, .08 + remaining * .10)
        self.bar.setValue(round(self._shown * 100))
        if self.isHidden():
            self.place(self._area)
            self.show()
            self.raise_()

    def finish_progress(self):
        if self._started is None or self.isHidden():
            self.hide_progress()
            return
        if not self._finishing:
            self._finishing = True
            self._finish_step = min(6., max(.8, (100. - self._shown)/9))
            self._timer.start(16)

    def hide_progress(self):
        self._finishing = False
        self._started = self._task = None
        self._timer.stop()
        self.hide()
