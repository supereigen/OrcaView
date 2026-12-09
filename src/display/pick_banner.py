# -*- coding: utf-8 -*-
"""display.pick_banner —— 主三维视口悬浮原子点选条（供作业提交/扫描/约束等直接从 3D 画布点选）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from display.ui_kit import PrimaryButton, make_font


class PickAtomsBanner(QFrame):
    """悬浮于三维画布顶部的原子点选交互条：展示已选顺序/数量/实时几何读数，提供撤销/清空/确定/取消。"""

    confirmed = Signal()
    cancelled = Signal()
    undo_requested = Signal()
    clear_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("viewportPickBanner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "QFrame#viewportPickBanner { background: rgba(255, 255, 255, 246);"
            " border: 1.5px solid #2563EB; border-radius: 12px; }"
            "QPushButton#pickSecondaryBtn { background: #FFFFFF; border: 1px solid #CBD5E1;"
            " border-radius: 6px; padding: 4px 10px; color: #334155; font-size: 9pt; }"
            "QPushButton#pickSecondaryBtn:hover { background: #F1F5F9; border-color: #94A3B8; }"
            "QPushButton#pickSecondaryBtn:disabled { color: #94A3B8; background: #F8FAFC; }"
        )

        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 9, 12, 9)
        outer.setSpacing(12)

        dot = QLabel("●", self)
        dot.setStyleSheet("color: #2563EB; font-size: 11pt; background: transparent; border: none;")
        outer.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.title_lbl = QLabel("请在三维视图中点选原子", self)
        self.title_lbl.setFont(make_font(T.FONT_LABEL, 600))
        self.title_lbl.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        text_col.addWidget(self.title_lbl)

        self.detail_lbl = QLabel("", self)
        self.detail_lbl.setFont(make_font(T.FONT_CAPTION, mono=True))
        self.detail_lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        text_col.addWidget(self.detail_lbl)

        outer.addLayout(text_col, 1)

        self.btn_undo = QPushButton("撤销", self)
        self.btn_undo.setObjectName("pickSecondaryBtn")
        self.btn_undo.setToolTip("撤销最后一个点选的原子 (Backspace)")
        self.btn_undo.clicked.connect(self.undo_requested.emit)
        outer.addWidget(self.btn_undo)

        self.btn_clear = QPushButton("清空", self)
        self.btn_clear.setObjectName("pickSecondaryBtn")
        self.btn_clear.clicked.connect(self.clear_requested.emit)
        outer.addWidget(self.btn_clear)

        self.btn_cancel = QPushButton("取消 (Esc)", self)
        self.btn_cancel.setObjectName("pickSecondaryBtn")
        self.btn_cancel.clicked.connect(self.cancelled.emit)
        outer.addWidget(self.btn_cancel)

        self.btn_confirm = PrimaryButton("确定 (Enter)", self)
        self.btn_confirm.setFixedHeight(28)
        self.btn_confirm.clicked.connect(self.confirmed.emit)
        outer.addWidget(self.btn_confirm)

        self.hide()

    def set_state(
        self,
        *,
        title: str,
        detail: str,
        can_confirm: bool,
        can_undo: bool,
    ) -> None:
        self.title_lbl.setText(title)
        self.detail_lbl.setText(detail)
        self.btn_confirm.setEnabled(bool(can_confirm))
        self.btn_undo.setEnabled(bool(can_undo))
        self.btn_clear.setEnabled(bool(can_undo))
        self.reposition()

    def reposition(self) -> None:
        host = self.parentWidget()
        if host is None:
            return
        self.adjustSize()
        max_w = max(360, host.width() - 32)
        if self.width() > max_w:
            self.setFixedWidth(max_w)
            self.adjustSize()
        x = max(16, (host.width() - self.width()) // 2)
        y = 14
        self.move(x, y)
        if not self.isHidden():
            self.raise_()
