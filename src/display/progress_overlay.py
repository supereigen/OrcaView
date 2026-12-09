# -*- coding: utf-8 -*-
"""display.progress_overlay —— 全局分阶段加载进度条遮罩（告别鼠标空转圈）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QProgressBar, QVBoxLayout, QWidget


class LoadingProgressOverlay(QWidget):
    """覆盖于画布中央的清晰进度卡片：支持确定百分比 0–100% 与阶段文案。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._opaque = False
        self.setStyleSheet(self._backdrop_qss(False))
        outer = QVBoxLayout(self)
        outer.setAlignment(Qt.AlignCenter)

        card = QFrame(self)
        card.setFixedWidth(340)
        card.setStyleSheet(
            "QFrame { background: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 6px; }"
        )
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)

        self.lbl_title = QLabel("正在载入文件…")
        self.lbl_title.setStyleSheet("font-size: 11pt; font-weight: 600; color: #0F172A; border: none;")
        v.addWidget(self.lbl_title)

        self.lbl_stage = QLabel("准备解析")
        self.lbl_stage.setStyleSheet("font-size: 9pt; color: #64748B; border: none;")
        self.lbl_stage.setWordWrap(True)
        v.addWidget(self.lbl_stage)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setFixedHeight(18)
        self.bar.setStyleSheet(
            "QProgressBar { border: 1px solid #CBD5E1; border-radius: 3px; background: #F1F5F9; "
            "text-align: center; font-size: 8.5pt; color: #0F172A; }"
            "QProgressBar::chunk { background: #2563EB; border-radius: 2px; }"
        )
        v.addWidget(self.bar)
        outer.addWidget(card)
        self.hide()

    @staticmethod
    def _backdrop_qss(opaque: bool) -> str:
        # 仅作用于遮罩自身，避免样式级联覆盖内部卡片
        bg = "#FFFFFF" if opaque else "rgba(255, 255, 255, 200)"
        return f"LoadingProgressOverlay {{ background: {bg}; }}"

    def set_opaque(self, opaque: bool) -> None:
        """文件载入期间使用不透明背景，彻底遮住后台页面切换与三维画布初始化，进度走完直接显示分子。"""
        opaque = bool(opaque)
        if opaque != self._opaque:
            self._opaque = opaque
            self.setStyleSheet(self._backdrop_qss(opaque))

    def show_progress(self, percent: int, stage: str = "", *, title: str | None = None,
                      opaque: bool | None = None, rect=None):
        if opaque is not None:
            self.set_opaque(opaque)
        if title is not None:
            self.lbl_title.setText(title)
        if stage:
            self.lbl_stage.setText(stage)
        if percent < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(max(0, min(100, int(percent))))
        if rect is not None:
            self.setGeometry(rect)
        elif self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()

    def hide_progress(self):
        self.hide()
