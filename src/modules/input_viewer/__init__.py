# -*- coding: utf-8 -*-
"""modules.input_viewer —— 输入文件还原模块。

从 .out 的输入回显（`parsing` 已提取 `input_echo`）还原出提交时的完整
ORCA 输入文件（.inp）并只读展示；默认位于右侧结果标签栏最后一位。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QVBoxLayout, QWidget,
)

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "input_viewer",
    "name": "输入文件还原",
    "category": "file",
    "version": __version__,
    "right_panel_priority": 110,  # 与 right_panel.DEFAULT_PRIORITY 升序一致，默认排在最末
}


def reconstruct_input(doc: dict) -> str | None:
    """从解析结果还原提交时的输入文件文本；无回显返回 None。"""
    echo = (doc or {}).get("input_echo")
    if isinstance(echo, str) and echo.strip():
        return echo.strip()
    return None


class InputViewerWidget(QWidget):
    """只读展示还原出的 .inp 内容，并提供一键复制。"""

    def __init__(self, doc: dict | None = None, parent=None):
        super().__init__(parent)
        self._doc = doc or {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)

        head = QHBoxLayout()
        self.lbl_hint = QLabel("提交时使用的输入文件（由输出回显还原）")
        self.lbl_hint.setStyleSheet("color: #667085; font-size: 9.5pt;")
        head.addWidget(self.lbl_hint, 1)
        self.btn_copy = QPushButton("复制")
        self.btn_copy.setStyleSheet(
            "QPushButton { background:#FFFFFF; color:#0F172A; border:1px solid #D0D5DD;"
            " border-radius:4px; padding:4px 12px; font-size:9.5pt; }"
            " QPushButton:hover { background:#F3F6FC; }")
        self.btn_copy.clicked.connect(self._copy)
        head.addWidget(self.btn_copy)
        lay.addLayout(head)

        self.edit = QPlainTextEdit()
        self.edit.setReadOnly(True)
        self.edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.edit.setStyleSheet(
            "QPlainTextEdit { background:#FFFFFF; color:#0F172A;"
            " border:1px solid #E4E7EC; border-radius:4px; font-family:'Cascadia Mono','Consolas';"
            " font-size:9.5pt; }")
        lay.addWidget(self.edit, 1)

        self.set_document(self._doc)

    def set_document(self, doc: dict):
        self._doc = doc or {}
        text = reconstruct_input(self._doc)
        if text:
            self.edit.setPlainText(text)
            self.lbl_hint.setText("提交时使用的输入文件（由输出回显还原）")
        else:
            self.edit.setPlainText("该输出文件中未找到输入回显。")
            self.lbl_hint.setText("输入文件（无可还原回显）")

    def _copy(self):
        QApplication.clipboard().setText(self.edit.toPlainText())
        self.btn_copy.setText("已复制")


def build_widget(doc: dict | None = None, parent=None) -> InputViewerWidget:
    return InputViewerWidget(doc, parent=parent)
