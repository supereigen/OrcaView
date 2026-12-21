"""Category shortcuts for the fragment toolbar. The wheel keeps its own slots."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPolygon
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem, QMenu, QScrollArea,
                               QVBoxLayout, QWidget)

from core import settings, ui_tokens as T
from core.i18n import get_language, tr
from display.ui_kit import IconButton, Popover, PrimaryButton, SecondaryButton, draw_line_icon
from .editor_labels import fragment_name
from .element_picker import FragmentCard
from .fragment_library import FragmentLibrary, RECENT, SETTINGS_KEY, RECENT_KEY
from .wheel_tools import commit, entry_icon, select_shortcut_fragment, usable_custom

# Order is independent of library sorting. Prefer common members of each family.
DEFAULTS = ("arene", "alicyclic", "hetero6", "hetero5", "hydrocarbyl",
            "functional", "saturated_het", "ligand")
PREFERRED = {"alicyclic": "C1CCCCC1", "saturated_het": "C1CCNCC1", "hetero5": "c1ccoc1"}
PIN = "entry:"


def _categories(lib):
    return {c.key: c for c in lib.categories() if c.kind != RECENT and c.entries}


def _name(cat):
    return cat.label if cat.kind == "custom" else tr(cat.label)


def _usable(entry, lib):
    return entry is not None and (not entry.custom or usable_custom(entry, lib))


def items(raw, lib):
    """Drop unavailable entries without losing an intentionally empty bar."""
    cats = _categories(lib)
    configured = raw if isinstance(raw, list) else list(DEFAULTS)
    seen = set()
    result = []
    for key in configured:
        if not isinstance(key, str) or key in seen:
            continue
        if key.startswith(PIN):
            if not _usable(lib.entry(key[len(PIN):]), lib):
                continue
        elif key not in cats or not any(_usable(e, lib) for e in cats[key].entries):
            continue
        result.append(key)
        seen.add(key)
    return result


def _representatives(config, lib, active=None):
    cats = _categories(lib)
    used = {k[len(PIN):] for k in config if k.startswith(PIN)}
    recent = lib.recent_keys()
    for key in config:
        if key.startswith(PIN):
            yield None, lib.entry(key[len(PIN):])
            continue
        cat = cats[key]
        entries = {e.key: e for e in cat.entries if _usable(e, lib)}
        preferred = next((e.key for e in entries.values() if e.smiles == PREFERRED.get(key)), None)
        order = [active, *recent, preferred, *entries]
        choice = next((k for k in order if k in entries and k not in used), next(iter(entries)))
        used.add(choice)
        yield cat, entries[choice]


def _add_menu(button, config, append):
    """Pin a family or an individual item. Adding never places atoms."""
    lib = FragmentLibrary()
    menu = QMenu(button)
    menu.setAttribute(Qt.WA_DeleteOnClose)
    menu.setAttribute(Qt.WA_NoMouseReplay)
    menu.addAction(tr("添加片段分类")).setEnabled(False)
    for key, cat in _categories(lib).items():
        if key in config or not any(_usable(e, lib) for e in cat.entries):
            continue
        action = menu.addAction(_name(cat))
        action.triggered.connect(lambda _=False, name=key: append(name))
    menu.addSeparator()
    fixed = menu.addAction(tr("固定单个片段…"))

    def add_entry():
        from .element_bar import _FragmentChooser
        taken = {k[len(PIN):] for k in config if k.startswith(PIN)}
        dialog = _FragmentChooser(lib, taken, button.window())
        if dialog.exec():
            append(PIN + dialog.key)
        dialog.deleteLater()

    fixed.triggered.connect(add_entry)
    menu.popup(button.mapToGlobal(QPoint(0, button.height())))
    return menu


class FragmentBarPreferences(QDialog):
    def __init__(self, raw, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("编辑常用片段"))
        self.lib = FragmentLibrary()
        self.keys = items(raw, self.lib)
        box = QVBoxLayout(self)
        self.list = QListWidget(self)
        self.list.setIconSize(QSize(52, 34))
        self.list.setDragDropMode(QListWidget.InternalMove)
        self.list.model().rowsMoved.connect(self._moved)
        self.list.currentRowChanged.connect(self._state)
        box.addWidget(self.list)
        tools = QHBoxLayout()
        self.add = SecondaryButton(tr("添加…"), self)
        self.add.clicked.connect(self._add)
        self.remove = SecondaryButton(tr("移除"), self)
        self.remove.clicked.connect(self._remove)
        self.up = SecondaryButton(tr("上移"), self)
        self.down = SecondaryButton(tr("下移"), self)
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        for button in (self.add, self.remove, self.up, self.down):
            tools.addWidget(button)
        box.addLayout(tools)
        row = QHBoxLayout()
        reset = SecondaryButton(tr("恢复默认"), self)
        reset.clicked.connect(self._reset)
        row.addWidget(reset)
        row.addStretch()
        cancel = SecondaryButton(tr("取消"), self)
        cancel.clicked.connect(self.reject)
        ok = PrimaryButton(tr("确定"), self)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        box.addLayout(row)
        self.resize(440, 480)
        self._reload(0)

    def _state(self, *_):
        i = self.list.currentRow()
        self.remove.setEnabled(i >= 0)
        self.up.setEnabled(i > 0)
        self.down.setEnabled(0 <= i < self.list.count()-1)

    def _reload(self, index):
        self.list.clear()
        for key, (cat, entry) in zip(self.keys, _representatives(self.keys, self.lib)):
            title = (_name(cat) if cat else tr("固定")) + "  ·  " + fragment_name(entry)
            item = QListWidgetItem(entry_icon(entry, self.lib), title)
            item.setToolTip(title)
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
            self.list.addItem(item)
        self.list.setCurrentRow(min(index, len(self.keys)-1))
        self._state()

    def _moved(self, *_):
        self.keys = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        self._state()

    def _move(self, delta):
        i = self.list.currentRow()
        self.keys.insert(i+delta, self.keys.pop(i))
        self._reload(i+delta)

    def _remove(self):
        i = self.list.currentRow()
        self.keys.pop(i)
        self._reload(i)

    def _reset(self):
        self.keys = list(DEFAULTS)
        self._reload(0)

    def _add(self):
        def append(key):
            self.keys.append(key)
            self._reload(len(self.keys)-1)
        _add_menu(self.add, self.keys, append)

    def value(self):
        return self.keys.copy()


class _CategoryPicker(Popover):
    def __init__(self, bar, button, category):
        super().__init__(button)
        self.setAttribute(Qt.WA_NoMouseReplay)
        self.closed.connect(self.deleteLater)
        self.body.setContentsMargins(8, 6, 8, 8)
        self.body.setSpacing(5)
        self.cards = []
        self.bar = bar
        lib = FragmentLibrary()
        header = QHBoxLayout()
        title = QLabel(_name(category))
        title.setStyleSheet(f"color:{T.ACCENT};font-weight:600;")
        header.addWidget(title)
        header.addStretch()
        sites = SecondaryButton(tr("连接位点…"), self)
        sites.clicked.connect(lambda: self._select(button.key, True))
        header.addWidget(sites)
        self.body.addLayout(header)
        available = button.screen().availableGeometry()
        columns = max(1, min(6, (min(button.window().width(), available.width())-58)//72))
        content = QWidget(self)
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for entry in category.entries:
            if not _usable(entry, lib):
                continue
            key = entry.key
            name = fragment_name(entry)
            card = FragmentCard("", key, content, icon=entry_icon(entry, lib), title=name)
            card.setFixedSize(68, 48)
            card.setFocusPolicy(Qt.StrongFocus)
            card.setChecked(key == button.key)
            card.setToolTip(name + "\n" + tr("右键选择连接位点"))
            card.clicked.connect(lambda _=False, k=key: self._select(k, False))
            card.setContextMenuPolicy(Qt.CustomContextMenu)
            card.customContextMenuRequested.connect(lambda _, k=key: self._select(k, True))
            grid.addWidget(card, *divmod(len(self.cards), columns))
            self.cards.append(card)
        height = min(268, available.height()//2)
        if grid.sizeHint().height() > height:
            scroll = QScrollArea(self)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidget(content)
            scroll.setFixedSize(grid.sizeHint().width()+22, height)
            self.body.addWidget(scroll)
        else:
            self.body.addWidget(content)

    def open(self):
        button = self.parentWidget()
        above = button.mapTo(button.window(), QPoint()).y() > button.window().height()/2
        self.open_at(button, side="top" if above else "bottom")
        current = next((c for c in self.cards if c.isChecked()), self.cards[0])
        current.setFocus(Qt.PopupFocusReason)

    def _select(self, key, sites):
        self.close()
        self.bar.choose(key, sites)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.focusNextPrevChild(event.key() == Qt.Key_Right)
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.focusWidget() in self.cards:
            self.focusWidget().click()
        else:
            super().keyPressEvent(event)


class _CategoryButton(FragmentCard):
    def __init__(self, bar, entry, icon):
        super().__init__("", entry.key, bar, icon=icon, title=fragment_name(entry))
        self.bar = bar
        self.category = None
        self.setFixedSize(52, 38)
        self.setFocusPolicy(Qt.StrongFocus)
        self._defer = QTimer(self)
        self._defer.setSingleShot(True)
        self._defer.timeout.connect(self._select)
        self.clicked.connect(self._clicked)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.category:
            p = QPainter(self)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.ACCENT if self.isChecked() else T.TEXT_MUTED))
            x, y = self.width()-9, self.height()-8
            p.drawPolygon(QPolygon([QPoint(x-3, y-1), QPoint(x+4,y-1), QPoint(x,y+3)]))
            p.end()

    def _select(self):
        if self.isVisible() and self._pending_key == self.key:
            self.bar.choose(self.key, False)

    def _clicked(self):
        self._pending_key = self.key
        # The first click can insert atoms on an empty canvas. A double click
        # that opens a category must not leave a fragment behind.
        if self.bar.owner.struct.n_atoms == 0:
            self._defer.start(QApplication.doubleClickInterval())
        else:
            self._select()

    def _more(self):
        self._defer.stop()
        self.setDown(False)
        self.setChecked(self.key == getattr(self.bar.owner, "_active_ring_key", None))
        if not self.category:
            self.bar.choose(self.key, True)
            return
        self.bar.owner.builder_dock().cancel_gesture()
        picker = _CategoryPicker(self.bar, self, self.category)
        picker.open()

    def mousePressEvent(self, event):
        if (event.button() == Qt.RightButton or
                event.button() == Qt.LeftButton and self.category and
                event.position().x() >= self.width()-15 and event.position().y() >= self.height()-15):
            self._more()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._more()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Down, Qt.Key_Menu):
            self._more()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        self._defer.stop()
        super().hideEvent(event)


class FragmentBar(QWidget):
    def __init__(self, owner, parent):
        super().__init__(parent)
        self.owner = owner
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(4)
        self.buttons = []
        self.add = IconButton(draw_line_icon("plus", 17, T.ACCENT), tr("添加快捷片段"), self, size=32)
        self.add.setStyleSheet(self.add.styleSheet() +
            f"QToolButton#uiIconButton {{border:1px solid {T.LINE_STRONG};border-radius:6px;}}")
        self.add.clicked.connect(self._add)
        self.edit = IconButton(draw_line_icon("sliders", 16), tr("编辑常用片段"), self, size=26)
        self.edit.clicked.connect(owner._builder.edit_fragments)
        self._key = self._layout_key = None
        self.config = []

    def _add(self):
        def append(key):
            self.owner._builder._save_bar(fragment_bar=[*self.config, key])
        _add_menu(self.add, self.config, append)

    def refresh(self, palette, width):
        raw = palette.config.get("fragment_bar")
        active = getattr(self.owner, "_active_ring_key", None)
        key = (raw, settings.get(RECENT_KEY, []), settings.get(SETTINGS_KEY, {}), get_language(), active)
        if key != self._key:
            self._key = key
            lib = FragmentLibrary()
            self.config = items(raw, lib)
            for i, (cat, entry) in enumerate(_representatives(self.config, lib, active)):
                icon = entry_icon(entry, lib)
                if i == len(self.buttons):
                    self.buttons.append(_CategoryButton(self, entry, icon))
                btn = self.buttons[i]
                btn.category, btn.key = cat, entry.key
                btn.setIcon(icon)
                title = fragment_name(entry)
                if cat:
                    title = _name(cat) + " · " + title
                tip = tr("双击或右键展开分类") if cat else tr("右键选择连接位点")
                btn.setToolTip(title + "\n" + tip)
                btn.setAccessibleName(title)
                btn.show()
            for btn in self.buttons[len(self.config):]:
                btn.hide()
        n = len(self.config)
        for btn in self.buttons[:n]:
            btn.setChecked(btn.key == active)
        columns = min(n+1, max(1, (width-30)//56))
        if self._layout_key != (columns, n):
            self._layout_key = (columns, n)
            while self.grid.count():
                self.grid.takeAt(0)
            for i, button in enumerate([*self.buttons[:n], self.add]):
                self.grid.addWidget(button, *divmod(i, columns), Qt.AlignCenter)
            self.grid.addWidget(self.edit, 0, columns, n//columns+1, 1, Qt.AlignCenter)
        self.grid.activate()

    def choose(self, key, sites):
        anchor = self.owner._fragment_anchor()
        if sites:
            commit(self.owner, "ring", key, "picker", anchor)
        else:
            select_shortcut_fragment(self.owner, key, anchor)
