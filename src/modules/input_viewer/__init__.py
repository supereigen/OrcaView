# -*- coding: utf-8 -*-
"""modules.input_viewer —— 输入文件还原模块。

从 .out 的输入回显（`parsing` 已提取 `input_echo`）还原出提交时的完整
ORCA 输入文件（.inp）并只读展示；默认位于右侧结果标签栏最后一位。
"""
from __future__ import annotations

from pathlib import Path

from core.i18n import tr, attach_retranslator
from core import ui_tokens as T
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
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
    """Read-only copy of the submitted input, also available to the job editor."""

    edit_requested = Signal(str)

    def __init__(self, doc: dict | None = None, parent=None):
        super().__init__(parent)
        self._doc = doc or {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        self.lbl_hint = QLabel()
        self.lbl_hint.setStyleSheet(f"color: {T.TEXT_2}; font-size: 9.5pt;")
        head.addWidget(self.lbl_hint, 1)
        self.btn_copy = QPushButton(tr("复制"))
        self.btn_save = QPushButton(tr("另存为"))
        self.btn_edit = QPushButton(tr("转到输入文件"))
        self._actions = (self.btn_copy, self.btn_save, self.btn_edit)
        for button in self._actions:
            button.setStyleSheet(
                f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT}; border: 1px solid {T.LINE};"
                " border-radius: 5px; padding: 4px 8px; font-size: 9.5pt; }"
                f"QPushButton:hover {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT}; }}"
            )
            head.addWidget(button)
        self.btn_copy.clicked.connect(self._copy)
        self.btn_save.clicked.connect(self._save_as)
        self.btn_edit.clicked.connect(lambda: self.edit_requested.emit(self.edit.toPlainText()))
        lay.addLayout(head)

        self.edit = QPlainTextEdit()
        self.edit.setReadOnly(True)
        self.edit.setProperty("literalText", True)
        self.edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.edit.setStyleSheet(
            f"QPlainTextEdit {{ background: {T.SURFACE}; color: {T.TEXT}; border: 1px solid {T.LINE};"
            " border-radius: 4px; font-family:'Cascadia Mono','Consolas'; font-size: 9.5pt; }")
        lay.addWidget(self.edit, 1)

        self.set_document(self._doc)
        attach_retranslator(self)

    def set_document(self, doc: dict):
        self._doc = doc or {}
        text = reconstruct_input(self._doc)
        self._has_input = bool(text)
        for button in self._actions:
            button.setEnabled(self._has_input)
        self.edit.setPlainText(text or "")
        self.on_language_changed()

    def on_language_changed(self):
        self.lbl_hint.setText(tr("提交原文") if self._has_input else "")
        self.lbl_hint.setToolTip(tr("由输出回显还原的 ORCA 输入文件"))
        self.btn_copy.setText(tr("复制"))
        self.btn_save.setText(tr("另存为"))
        self.btn_edit.setText(tr("转到输入文件"))
        self.edit.setPlaceholderText(tr("该输出文件中未找到输入回显。"))

    def _copy(self):
        QApplication.clipboard().setText(self.edit.toPlainText())
        self.btn_copy.setText(tr("已复制"))

    def _save_as(self):
        import file_output
        source = Path(self._doc.get("source_path") or "job.out")
        from core.save_locations import suggest, remember
        suggested = suggest(source.stem + "_recovered.inp",source)
        name, _ = QFileDialog.getSaveFileName(
            self, tr("保存 ORCA 输入"), str(suggested), tr("ORCA 输入 (*.inp);;所有文件 (*)"),
            options=QFileDialog.DontConfirmOverwrite)
        if not name:
            return
        dest = Path(name)
        if dest.suffix.lower() != ".inp":
            dest = Path(name + ".inp")
        from display.save_guard import confirm
        approved = confirm(self, dest, run=False)
        if approved is None:
            return
        dest = approved.path
        text = self.edit.toPlainText().rstrip("\n") + "\n"
        result = file_output.export_inp(dest, text, overwrite=True, target=approved.target)
        if result.ok:
            try:
                approved.written(text)
            except OSError as exc:
                QMessageBox.warning(self, tr("写入失败"), str(exc))
                return
            remember(dest)
        else:
            QMessageBox.warning(self, tr("写入失败"), result.message)


def build_widget(doc: dict | None = None, parent=None) -> InputViewerWidget:
    return InputViewerWidget(doc, parent=parent)
