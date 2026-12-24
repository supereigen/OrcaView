"""Compact ESD inputs backed by the same editable %esd block."""

from __future__ import annotations
import re

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)
from core.esd import kind
from core.i18n import tr

BLOCK = re.compile(r"(?ims)^[ \t]*%esd\b(.*?)^[ \t]*end\b[ \t]*$")


class EsdOptions(QWidget):
    def __init__(self, keywords, editor, parent):
        super().__init__(parent)
        self.source = editor
        self.route = keywords
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 1, 0, 2)
        self.mode = QComboBox()
        self.mode.addItems(["VG", "AHAS", "AH"])
        self.gap = QLineEdit()
        self.gap.setPlaceholderText(tr("必填 · cm⁻¹"))
        self.gap.setToolTip(tr("绝热能量差，不含零点能校正。"))
        self.label = QLabel()
        self.grid.addWidget(self.label, 0, 0)
        self.grid.addWidget(self.mode, 0, 1)
        self.grid.addWidget(self.gap, 0, 1)
        self.paths = {}
        for i, field in enumerate(("GSHessian", "ESHessian", "TSHessian"), 1):
            name = QLabel(field)
            entry = QLineEdit()
            entry.setMinimumWidth(65)
            button = QPushButton("…")
            button.setFixedWidth(32)
            button.setAccessibleName(tr("选择 Hessian 文件"))
            self.grid.addWidget(name, i, 0)
            self.grid.addWidget(entry, i, 1)
            self.grid.addWidget(button, i, 2)
            self.paths[field] = (name, entry, button)
            button.clicked.connect(lambda _, key=field: self._choose(key))
            entry.editingFinished.connect(lambda key=field: self._save_path(key))
        self.mode.currentTextChanged.connect(self._mode_changed)
        self.gap.editingFinished.connect(lambda: self._put("DELE", self.gap.text().strip()))
        self.route.textChanged.connect(self.sync)
        self.source.textChanged.connect(self.sync)
        self.sync()

    def _save_path(self, key):
        text = self.paths[key][1].text().strip().strip('"')
        self._put(key, f'"{text}"' if text else "")

    def _choose(self, key):
        f, _ = QFileDialog.getOpenFileName(self, tr("选择 Hessian 文件"), "", "Hessian (*.hess)")
        if f:
            self._put(key, f'"{f}"')

    def _mode_changed(self, mode):
        self._put("HessFlag", mode)
        if mode != "AH":
            self._put("ESHessian", "")

    def _put(self, key, value):
        text = self.source.toPlainText()
        block = BLOCK.search(text)
        if not block:
            return
        body = block[1]
        pattern = rf"(?im)^[ \t]*{key}\b[^\n]*\n?"
        line = f"  {key} {value}\n" if value else ""
        new = re.sub(pattern, lambda _: line, body) if re.search(pattern, body) else body + line
        if key == "DELE" and value:
            new = re.sub(r"(?im)^[ \t]*# DELE \(cm\^-1\)[ \t]*\n", "", new)
        if new != body:
            self.source.setPlainText(text[: block.start(1)] + new + text[block.end(1) :])

    def sync(self, *_):
        task = kind(self.route.text())
        block = BLOCK.search(self.source.toPlainText())
        self.setVisible(bool(task and block))
        if not task or not block:
            return

        def value(key, default=""):
            m = re.search(rf'(?im)^\s*{key}[ \t=]+(?:"([^"]+)"|([^\s#]+))', block[1])
            return (m[1] or m[2]) if m else default

        phosphor = task == "PHOSP"
        self.label.setText("DELE (cm⁻¹)" if phosphor else "HessFlag")
        self.gap.setVisible(phosphor)
        self.mode.setVisible(not phosphor)
        mode = value("HessFlag", "AH" if value("ESHessian") else "VG").upper()
        with QSignalBlocker(self.mode):
            self.mode.setCurrentIndex(self.mode.findText(mode))
        if not self.gap.hasFocus():
            self.gap.setText(value("DELE"))
        for key, controls in self.paths.items():
            visible = key == "GSHessian" or (
                key == "TSHessian" if phosphor else key == "ESHessian" and mode == "AH"
            )
            for w in controls:
                w.setVisible(visible)
            if not controls[1].hasFocus():
                controls[1].setText(value(key))
