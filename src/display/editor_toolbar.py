"""Preferences shared by the settings center and the first-use layout chooser."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QComboBox, QDialog, QHBoxLayout,
    QLabel, QVBoxLayout, QWidget,
)

from core import settings, ui_tokens as T
from core.i18n import attach_retranslator, tr
from display.ui_kit import PrimaryButton, SecondaryButton, make_font

LAYOUTS = ("classic", "double", "horizontal", "vertical")
DEFAULT_LAYOUT = "horizontal"
LAYOUT_KEY = "editor_toolbar"
POSITIONS = "editor_toolbar_positions"
# A displayed or explicitly configured picker is not shown again.
CHOSEN = "editor_toolbar_confirmed"


def sides_for(layout):
    return ("top", "bottom") if layout == "horizontal" else ("left", "right")


def preferences(raw=None):
    if raw is None:
        raw = settings.get(LAYOUT_KEY, {})
    raw = raw if isinstance(raw, dict) else {}
    sides = raw.get("sides")
    sides = sides if isinstance(sides, dict) else {}
    favorites = raw.get("favorites")
    return {
        "layout": raw.get("layout") if raw.get("layout") in LAYOUTS else DEFAULT_LAYOUT,
        "mode": "normal" if raw.get("mode") == "normal" else "modern",
        "sides": {k: sides[k] if sides.get(k) in sides_for(k) else ("bottom" if k == "horizontal" else "left")
                  for k in LAYOUTS},
        "favorites": deepcopy(favorites) if isinstance(favorites, dict) else {},
        "fragment_bar": deepcopy(raw.get("fragment_bar")) if isinstance(raw.get("fragment_bar"), list) else None,
        "quick_elements": deepcopy(raw.get("quick_elements")) if isinstance(raw.get("quick_elements"), list) else [],
        "quick_fragments": deepcopy(raw["quick_fragments"]) if isinstance(raw.get("quick_fragments"), dict) else {},
    }


def saved_positions():
    raw = settings.get(POSITIONS, {})
    return {k: v for k, v in raw.items()
            if k in LAYOUTS and isinstance(v, list) and len(v) == 2
            and all(type(x) is int and 0 <= x < 100000 for x in v)} if isinstance(raw, dict) else {}


class _LayoutCard(QAbstractButton):
    """Small vector illustrations stay legible at the user's display scale."""

    def __init__(self, key, caption, parent):
        super().__init__(parent)
        self.key = key
        self.setCheckable(True)
        self.setText(caption)
        self.setAccessibleName(caption)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(92)
        self.setMinimumWidth(78)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = self.isChecked()
        accent = QColor(T.ACCENT if active else T.TEXT_3)
        p.setPen(QPen(QColor(T.ACCENT if active or self.hasFocus() else T.LINE_STRONG), 1.5 if active else 1))
        p.setBrush(QColor(T.ACCENT_SOFT if active or self.underMouse() else T.SURFACE))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 9, 9)
        p.save()
        p.translate(self.width() / 2, 33)
        p.setPen(Qt.NoPen)
        def tile(x, y, w, h, color):
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, y, w, h), 1.6, 1.6)
        faint = QColor(T.ACCENT_RING if active else T.LINE_STRONG)
        if self.key == "horizontal":
            for j in range(7):
                tile(-31 + j * 9, -5, 7, 10, accent if j < 2 else faint)
        elif self.key == "vertical":
            for j in range(6):
                tile(-4, -23 + j * 8, 8, 6, accent if j < 2 else faint)
        else:
            classic = self.key == "classic"
            for j in range(2):
                tile(-16 + (j * 17 if classic else 0), -22 + (0 if classic else j * 9),
                     15 if classic else 32, 14 if classic else 7, accent)
            for j in range(3 if classic else 2):
                for i in range(3):
                    tile(-16 + j * (11 if classic else 17), -4 + i * 9, 10 if classic else 15, 7, faint)
        p.restore()
        p.setPen(QColor(T.ACCENT if active else T.TEXT_2))
        p.setFont(make_font(8.5, 600 if active else 500))
        p.drawText(self.rect().adjusted(2, 59, -2, -4), Qt.AlignCenter | Qt.TextWordWrap, self.text())
        p.end()


class ToolbarOptions(QWidget):
    """Keep all pending changes inside the dialog until Apply."""
    edit_favorites = Signal()
    edit_elements = Signal()
    edit_fragments = Signal()

    def __init__(self, parent=None, *, first=False):
        super().__init__(parent)
        self.first = first
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(9)
        cards = QHBoxLayout()
        cards.setSpacing(6)
        self.group = QButtonGroup(self)
        self.cards = {}
        for key, label in zip(LAYOUTS, (tr("经典工具盘"), tr("双列工具盘"), tr("横向编辑栏"), tr("竖向工具带"))):
            btn = _LayoutCard(key, label, self)
            self.group.addButton(btn)
            self.cards[key] = btn
            cards.addWidget(btn, 1)
        self.group.buttonClicked.connect(self._select)
        box.addLayout(cards)
        row = QHBoxLayout()
        self.side = QComboBox(self)
        self.mode = QComboBox(self)
        self.mode.addItem(tr("常规"), "normal")
        self.mode.addItem(tr("现代"), "modern")
        for label, combo in ((tr("默认位置"), self.side), (tr("交互模式"), self.mode)):
            cap = QLabel(label, self)
            cap.setBuddy(combo)
            combo.setAccessibleName(label)
            row.addWidget(cap)
            row.addWidget(combo, 1)
        box.addLayout(row)
        self.side.currentIndexChanged.connect(self._change_side)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        box.addWidget(self.hint)
        if not first:
            bar = QHBoxLayout()
            self.reset = SecondaryButton(tr("当前布局归位"), self)
            self.reset.clicked.connect(self._home)
            self.customize = SecondaryButton(tr("配置轮盘常用项…"), self)
            self.customize.clicked.connect(self.edit_favorites.emit)
            self.elements = SecondaryButton(tr("编辑常用元素…"), self)
            self.elements.clicked.connect(self.edit_elements.emit)
            self.fragments = SecondaryButton(tr("编辑常用片段…"), self)
            self.fragments.clicked.connect(self.edit_fragments.emit)
            bar.addWidget(self.elements)
            bar.addWidget(self.fragments)
            bar.addWidget(self.customize)
            bar.addStretch()
            box.addLayout(bar)
            box.addWidget(self.reset, 0, Qt.AlignLeft)
        self.set_value(preferences())

    def set_value(self, raw):
        self.draft = preferences(raw)
        self.dirty = False
        self.homes = set()
        self.cards[self.draft["layout"]].setChecked(True)
        self.mode.setCurrentIndex(self.mode.findData(self.draft["mode"]))
        self._show_side()
        self._mode_changed()
        self.dirty = self.style_selected = False

    def value(self):
        return deepcopy(self.draft)

    def _select(self, button):
        self.draft["layout"] = button.key
        self.dirty = self.style_selected = True
        self._show_side()

    def _show_side(self):
        key = self.draft["layout"]
        self.side.blockSignals(True)
        self.side.clear()
        names = {"top": tr("顶部"), "bottom": tr("底部"), "left": tr("靠左"), "right": tr("靠右")}
        for side in sides_for(key):
            self.side.addItem(names[side], side)
        self.side.setCurrentIndex(self.side.findData(self.draft["sides"][key]))
        self.side.blockSignals(False)
        if not self.first:
            self.reset.setText(tr("应用后归位") if key in self.homes else tr("当前布局归位"))

    def _change_side(self, index):
        self.draft["sides"][self.draft["layout"]] = self.side.itemData(index)
        self.style_selected = True
        self._home()

    def _home(self):
        self.homes.add(self.draft["layout"])
        self.dirty = True
        self._show_side()

    def _mode_changed(self):
        self.draft["mode"] = self.mode.currentData()
        self.dirty = self.style_selected = True
        self.hint.setText(tr("鼠标对准分子编辑工具，点击Tab或长按左键会发生一些有趣的事")
                          if self.mode.currentData() == "modern" else
                          tr("点击即可使用，双击或右键展开更多内容"))

    def commit_extras(self):
        result = {}
        if self.style_selected:
            result[CHOSEN] = True
        if self.homes:
            result[POSITIONS] = {k: v for k, v in saved_positions().items() if k not in self.homes}
        self.homes.clear()
        self.dirty = self.style_selected = False
        self._show_side()
        return result


class ToolbarChooser(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("分子编辑"))
        self.setMinimumWidth(496)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 18)
        box.setSpacing(14)
        title = QLabel(tr("选择分子编辑工具栏"), self)
        title.setFont(make_font(14, 600))
        box.addWidget(title)
        self.options = ToolbarOptions(self, first=True)
        attach_retranslator(self)
        box.addWidget(self.options)
        self.options.group.checkedButton().setFocus()
        row = QHBoxLayout()
        caption = QLabel(tr("稍后可在设置的「交互与快捷键」中更改。"), self)
        caption.setWordWrap(True)
        row.addWidget(caption, 1)
        self.confirm = PrimaryButton(tr("开始编辑"), self)
        self.confirm.clicked.connect(self.accept)
        row.addWidget(self.confirm)
        box.addLayout(row)
