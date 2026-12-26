"""Shortcuts shared by scientific axes, including undocked plot copies."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu

from core.i18n import tr


def reset_at(widget, pos, rect, reset, previous=None):
    if not rect.contains(pos):
        reset()
        return
    menu = QMenu(widget)
    menu.setAttribute(Qt.WA_DeleteOnClose)
    menu.setObjectName("plotMenu")
    menu.addAction(tr("恢复默认视图"), reset)
    if previous:
        menu.addAction(tr("返回上一视图"), previous)
    menu.popup(widget.mapToGlobal(pos.toPoint()))
