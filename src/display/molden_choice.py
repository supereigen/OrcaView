"""Inline confirmation shared by the orbital and electrostatic potential views."""
from __future__ import annotations

from PySide6.QtCore import QObject, QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox

from core.gaussian_basis import NAMES, choice_for, preferred, remember
from core.i18n import tr


class _Decisions(QObject):
    changed = Signal(str)


_decisions = _Decisions()


class BasisChoice(QComboBox):
    confirmed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ""
        self._info = None
        self.hide()
        self.activated.connect(self._choose)
        _decisions.changed.connect(self._refresh)

    def bind(self, path):
        self._path = path or ""
        info = self._info = choice_for(self._path)
        self.setVisible(bool(info))
        if info is None:
            return
        with QSignalBlocker(self):
            self.clear()
            self.addItem(tr("选择基函数约定…"), "")
            for name in info.options:
                self.addItem(NAMES[name], name)
            selected = preferred(info) or ("orca" if info.provenance else "")
            self.setCurrentIndex(max(0, self.findData(selected)))
        self.setAccessibleName(tr("基函数约定"))
        self.setToolTip(tr("多个约定通过校验，请根据生成程序选择。此选择仅对本文件内容生效。"))

    def _choose(self, index):
        info, name = self._info, self.itemData(index)
        if not info or name not in info.options or choice_for(self._path) != info:
            self.bind(self._path)
            return
        try:
            remember(info, name)
        except ValueError as exc:
            self.bind(self._path)
            self.setToolTip(str(exc))
            return
        _decisions.changed.emit(info.fingerprint)

    def _refresh(self, fingerprint):
        if self._info and self._info.fingerprint == fingerprint:
            self.bind(self._path)
            self.confirmed.emit()
