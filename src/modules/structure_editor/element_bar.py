"""Pinned element shortcuts and a live slot for the most recent unpinned element."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QElapsedTimer, QPoint, QRectF, Qt, QSize, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QAbstractButton, QFrame, QLineEdit, QScrollArea, QVBoxLayout, QWidget,
)

from core import settings, ui_tokens as T
from core.elements import ELEMENTS
from core.i18n import attach_retranslator, tr
from display.ui_kit import IconButton, Popover, PrimaryButton, SecondaryButton, draw_line_icon, make_font
from .chemistry import ELEMENT_FRAGMENTS, default_fragment, element_fragments
from .element_picker import FragmentCard
from .editor_labels import element_name, fragment_name, shape_name
from .fragment_icons import element_ink, fragment_icon
from .fragment_library import FragmentLibrary
from .wheel_tools import (ELEMENT_MEMORY, choose_element, element_choices, element_default,
                          entry_icon, recent_elements, select_shortcut_fragment, shortcut_fragments, usable_custom)


MAX_ELEMENTS = 20
DEFAULT_SYMBOLS = ("C", "H", "O", "N", "S", "Cl")


def normalized_elements(raw):
    items = {}
    for item in raw if isinstance(raw, list) else ():
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        sym, shape = item
        if not isinstance(sym, str) or sym not in ELEMENTS or sym in items:
            continue
        items[sym] = shape if shape in element_choices(sym) else None
        if len(items) >= MAX_ELEMENTS:
            break
    return [[sym, key] for sym, key in items.items()] or [[sym, None] for sym in DEFAULT_SYMBOLS]


def _shortcut_states(raw):
    pinned = normalized_elements(raw)
    fixed = {sym for sym, _ in pinned}
    extra = next((pair for pair in recent_elements() if pair[0] not in fixed), (None, None))
    memory = settings.get(ELEMENT_MEMORY, {})
    for sym, preset in pinned:
        key = preset or element_default(sym, memory)
        chosen = preset is not None or (isinstance(memory, dict) and memory.get(sym) == key)
        yield sym, key, chosen
    yield (*extra, bool(extra[0]))


def shortcut_values(raw):
    return [(sym, key) for sym, key, _ in _shortcut_states(raw)]


class _FragmentChooser(QDialog):
    """Search all library keys. Adding a shortcut never places the fragment."""

    def __init__(self, library, taken, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("添加快捷片段"))
        self.resize(430, 478)
        box = QVBoxLayout(self)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(tr("搜索片段名称或 SMILES"))
        self.list = QListWidget(self)
        self.list.setIconSize(QSize(52, 33))
        box.addWidget(self.search)
        box.addWidget(self.list, 1)
        self.entries = []
        for entry in sorted(library.all_entries(), key=lambda e: not e.custom):
            if entry.key in taken or (entry.custom and not usable_custom(entry, library)):
                continue
            title = fragment_name(entry)
            hint = tr("自定义片段") if entry.custom else entry.smiles
            item = QListWidgetItem(f"{title}    {hint}")
            item.setData(Qt.UserRole, entry.key)
            item.setToolTip(title)
            self.list.addItem(item)
            self.entries.append((entry, (entry.name + " " + entry.en + " " + entry.smiles).casefold()))
        self.library = library
        row = QHBoxLayout()
        row.addStretch()
        cancel = SecondaryButton(tr("取消"), self)
        self.add = PrimaryButton(tr("添加"), self)
        row.addWidget(cancel)
        row.addWidget(self.add)
        box.addLayout(row)
        cancel.clicked.connect(self.reject)
        self.add.clicked.connect(self.accept)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        self.search.returnPressed.connect(self.accept)
        self.search.textChanged.connect(self._filter)
        self.list.verticalScrollBar().valueChanged.connect(self._icons)
        self._filter("")
        self.search.setFocus()

    def _filter(self, text):
        first = -1
        query = text.strip().casefold()
        for i, (_, searchable) in enumerate(self.entries):
            hidden = query not in searchable
            self.list.item(i).setHidden(hidden)
            if not hidden and first < 0:
                first = i
        self.list.setCurrentRow(first)
        self.add.setEnabled(first >= 0)
        self._icons()

    def _icons(self, *_):
        # Avoid generating expensive 3D previews for every library on open.
        start = max(0, self.list.indexAt(QPoint(2, 2)).row())
        visible = 0
        for i in range(start, len(self.entries)):
            item = self.list.item(i)
            if item.isHidden():
                continue
            if item.icon().isNull():
                item.setIcon(entry_icon(self.entries[i][0], self.library))
            visible += 1
            if visible >= 20:
                break

    def accept(self):
        if self.list.currentItem() is not None and not self.list.currentItem().isHidden():
            self.key = self.list.currentItem().data(Qt.UserRole)
            super().accept()


class ElementPreferences(QDialog):
    """Edit a local draft. A null shape follows the last confirmed configuration."""
    def __init__(self, raw, parent=None, *, fragments=None):
        super().__init__(parent)
        self.setWindowTitle(tr("编辑常用元素"))
        self.resize(680, 558)
        self.library = FragmentLibrary()
        self.quick_fragments = deepcopy(fragments) if isinstance(fragments, dict) else {}
        self.items = normalized_elements(raw)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        hint = QLabel(tr("选择左侧位置，设置元素和构型。末尾带时钟图标的按钮显示最近用过的其他元素。"), self)
        hint.setWordWrap(True)
        root.addWidget(hint)
        body = QHBoxLayout()
        self.slots = QListWidget(self)
        self.slots.setIconSize(QSize(34, 24))
        self.slots.setSpacing(2)
        self.slots.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body.addWidget(self.slots, 5)
        form = QVBoxLayout()
        form.setSpacing(8)
        self.symbol = QComboBox(self)
        self.shape = QComboBox(self)
        self.shape.setIconSize(QSize(38, 26))
        self.shape.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.shape.setMinimumContentsLength(14)
        for label, box in ((tr("元素"), self.symbol), (tr("构型"), self.shape)):
            heading = QLabel(label, self)
            heading.setBuddy(box)
            box.setAccessibleName(label)
            form.addWidget(heading)
            form.addWidget(box)
        self.preview = QLabel(self)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(67)
        form.addWidget(self.preview, 1)
        row = QHBoxLayout()
        self.add = SecondaryButton(tr("添加"), self)
        self.remove = SecondaryButton(tr("移除"), self)
        self.up = SecondaryButton(tr("上移"), self)
        self.down = SecondaryButton(tr("下移"), self)
        for btn in (self.add, self.remove, self.up, self.down):
            row.addWidget(btn)
        form.addLayout(row)
        title = QHBoxLayout()
        title.addWidget(QLabel(tr("快捷片段"), self))
        title.addStretch()
        for key, icon, tip, action in (
            ("add", "plus", tr("添加快捷片段"), "add"), ("remove", "close", tr("移除"), "remove"),
            ("up", "chevron_up", tr("上移"), -1), ("down", "chevron_down", tr("下移"), 1),
        ):
            button = IconButton(draw_line_icon(icon, 15), tip, self, size=28)
            button.clicked.connect(lambda checked=False, op=action: self._edit_fragments(op))
            setattr(self, "frag_" + key, button)
            title.addWidget(button)
        form.addLayout(title)
        self.fragments = QListWidget(self)
        self.fragments.setIconSize(QSize(46, 29))
        self.fragments.setMinimumHeight(112)
        self.fragments.currentRowChanged.connect(self._fragment_buttons)
        form.addWidget(self.fragments, 2)
        body.addLayout(form, 6)
        root.addLayout(body, 1)
        bar = QHBoxLayout()
        reset = SecondaryButton(tr("恢复默认"), self)
        cancel = SecondaryButton(tr("取消"), self)
        apply = PrimaryButton(tr("应用"), self)
        bar.addWidget(reset)
        bar.addStretch()
        bar.addWidget(cancel)
        bar.addWidget(apply)
        root.addLayout(bar)
        self.slots.currentRowChanged.connect(self._select)
        self.symbol.activated.connect(self._symbol_changed)
        self.shape.activated.connect(self._shape_changed)
        self.add.clicked.connect(self._add)
        self.remove.clicked.connect(self._remove)
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        reset.clicked.connect(self._reset)
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        self._reload(0)
        attach_retranslator(self)

    def on_language_changed(self):
        self._reload(max(0, self.slots.currentRow()))

    def value(self):
        return deepcopy(self.items)

    def _reload(self, index):
        self.slots.blockSignals(True)
        self.slots.clear()
        for sym, pinned in self.items:
            shape = pinned or element_default(sym)
            title = shape_name(shape) if pinned else tr("默认最近一次使用勾选")
            item = QListWidgetItem(fragment_icon(sym, shape), f"{sym}   {title}")
            item.setToolTip(item.text())
            self.slots.addItem(item)
        self.slots.blockSignals(False)
        self.slots.setCurrentRow(index)

    def _select(self, index):
        if index < 0:
            return
        sym, pinned = self.items[index]
        used = {s for s, _ in self.items}
        self.symbol.clear()
        for key in ELEMENTS:
            if key == sym or key not in used:
                self.symbol.addItem(f"{key}   {element_name(key)}", key)
        self.symbol.setCurrentIndex(self.symbol.findData(sym))
        self.shape.clear()
        current = element_default(sym)
        self.shape.addItem(fragment_icon(sym, current), tr("默认最近一次使用勾选"), None)
        for key in element_choices(sym):
            self.shape.addItem(fragment_icon(sym, key), shape_name(key), key)
        key = pinned or current
        self.shape.setCurrentIndex(self.shape.findData(key) if pinned else 0)
        self.preview.setPixmap(fragment_icon(sym, key).pixmap(QSize(116, 88)))
        self.preview.setToolTip(shape_name(key))
        self.add.setEnabled(len(self.items) < MAX_ELEMENTS)
        self.remove.setEnabled(len(self.items) > 1)
        self.up.setEnabled(index > 0)
        self.down.setEnabled(index + 1 < len(self.items))
        self._load_fragments(sym)

    def _fragment_keys(self):
        return [self.fragments.item(i).data(Qt.UserRole) for i in range(self.fragments.count())]

    def _load_fragments(self, symbol):
        self.fragments.clear()
        for entry in shortcut_fragments(symbol, self.library, self.quick_fragments):
            item = QListWidgetItem(entry_icon(entry, self.library), fragment_name(entry))
            item.setData(Qt.UserRole, entry.key)
            self.fragments.addItem(item)
        self.fragments.setCurrentRow(0)
        self._fragment_buttons()

    def _fragment_buttons(self, *_):
        i = self.fragments.currentRow()
        self.frag_remove.setEnabled(i >= 0)
        self.frag_up.setEnabled(i > 0)
        self.frag_down.setEnabled(0 <= i < self.fragments.count()-1)

    def _edit_fragments(self, action):
        sym = self.symbol.currentData()
        keys = self._fragment_keys()
        i = self.fragments.currentRow()
        if action == "add":
            dlg = _FragmentChooser(self.library, keys, self)
            try:
                if not dlg.exec():
                    return
                keys.append(dlg.key)
                i = len(keys) - 1
            finally:
                dlg.deleteLater()
        elif i < 0:
            return
        elif action == "remove":
            keys.pop(i)
            i = min(i, len(keys)-1)
        else:
            other = i + action
            keys[i], keys[other] = keys[other], keys[i]
            i = other
        self.quick_fragments[sym] = keys
        self._load_fragments(sym)
        self.fragments.setCurrentRow(i)

    def _symbol_changed(self, index):
        row = self.slots.currentRow()
        sym = self.symbol.itemData(index)
        if sym != self.items[row][0]:
            self.items[row] = [sym, None]
            self._reload(row)

    def _shape_changed(self, index):
        row = self.slots.currentRow()
        self.items[row][1] = self.shape.itemData(index)
        self._reload(row)

    def _add(self):
        if len(self.items) >= MAX_ELEMENTS:
            return
        used = {sym for sym, _ in self.items}
        sym = next(s for s in (*DEFAULT_SYMBOLS, "F", "P", "Br", "Si", "I", *ELEMENTS) if s not in used)
        self.items.append([sym, None])
        self._reload(len(self.items) - 1)
        self.symbol.setFocus()

    def _remove(self):
        row = self.slots.currentRow()
        del self.items[row]
        self._reload(min(row, len(self.items)-1))

    def _move(self, offset):
        row = self.slots.currentRow()
        other = row + offset
        self.items[row], self.items[other] = self.items[other], self.items[row]
        self._reload(other)

    def _reset(self):
        self.items = normalized_elements(None)
        self.quick_fragments.clear()
        self._reload(0)


def shortcut_shapes(symbol):
    """Keep the short list independent of advanced presets and recent choices."""
    default = default_fragment(symbol)
    return tuple(key for key in element_fragments(symbol)
                 if len(ELEMENT_FRAGMENTS[key].orders) <= 4 or key == default)


def open_shape_picker(owner, symbol, selected, anchor):
    palette = owner.builder_dock()
    palette.cancel_gesture()
    picker = _ShapePicker(owner, symbol, selected, anchor)
    picker.open()


class _ShapePicker(Popover):
    """Compact geometry and library cards for the chosen element."""

    def __init__(self, owner, symbol, selected, button):
        super().__init__(button)
        self.owner = owner
        self.symbol = symbol
        self.setAttribute(Qt.WA_NoMouseReplay)
        self.closed.connect(self.deleteLater)
        self.body.setContentsMargins(6, 6, 6, 6)
        self.cards = []
        self.fragments = []
        for key in shortcut_shapes(symbol):
            card = FragmentCard(symbol, key, self)
            card.setChecked(key == selected)
            card.clicked.connect(lambda checked=False, k=key: self._pick(k))
            self.cards.append(card)
        lib = FragmentLibrary()
        for entry in shortcut_fragments(symbol, lib):
            card = FragmentCard(symbol, entry.key, self, icon=entry_icon(entry, lib), title=fragment_name(entry))
            card.clicked.connect(lambda checked=False, k=entry.key: self._fragment(k))
            self.fragments.append(card)
        all_cards = self.cards + self.fragments
        grid = QGridLayout()
        grid.setSpacing(4)
        grid.setContentsMargins(0, 0, 0, 0)
        screen = button.screen().availableGeometry()
        cols = min(8, max(1, (min(button.window().width(), screen.width()) - 42) // 74))
        if len(all_cards) > cols and len(self.cards) <= cols and len(self.fragments) <= cols:
            cols = max(len(self.cards), len(self.fragments))
        for i, card in enumerate(all_cards):
            card.setFixedSize(70, 52)
            card.setFocusPolicy(Qt.StrongFocus)
            grid.addWidget(card, i // cols, i % cols)
        rows = (len(all_cards) + cols - 1) // cols
        if rows <= 3:
            self.body.addLayout(grid)
        else:
            content = QWidget(self)
            content.setLayout(grid)
            area = QScrollArea(self)
            area.setFrameShape(QFrame.NoFrame)
            area.setWidget(content)
            area.setFixedSize(cols * 74 + 16, min(224, screen.height() // 2))
            self.body.addWidget(area)

    def _fragment(self, key):
        anchor = self.owner._fragment_anchor()
        self.close()
        select_shortcut_fragment(self.owner, key, anchor)

    def open(self):
        button = self.parentWidget()
        above = button.mapTo(button.window(), QPoint()).y() > button.window().height() / 2
        self.open_at(button, side="top" if above else "bottom")
        current = next((c for c in self.cards if c.isChecked()), self.cards[0])
        current.setFocus(Qt.PopupFocusReason)

    def _pick(self, key):
        self.close()
        choose_element(self.owner, self.symbol, key)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_Right):
            self.focusNextPrevChild(key == Qt.Key_Right)
        elif key in (Qt.Key_Return, Qt.Key_Enter) and self.focusWidget() in self.cards + self.fragments:
            self.focusWidget().click()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        # Qt clears this flag on a new press. Never replay a dismissal on the canvas.
        self.setAttribute(Qt.WA_NoMouseReplay)
        super().mousePressEvent(event)


class _Shortcut(QAbstractButton):
    def __init__(self, owner, parent, recent=False):
        super().__init__(parent)
        self.owner = owner
        self.recent = recent
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setFixedSize(64 if recent else 44, 36)
        self.symbol = self.shape = None
        self.chosen = False
        self._last_click = QElapsedTimer()
        self.setProperty("literalText", True)
        self.setFont(make_font(10.5, 600))
        self.setFocusPolicy(Qt.NoFocus)
        self.clock = draw_line_icon("history", 15, T.TEXT_2) if recent else None
        self.clicked.connect(self._activate)

    def refresh(self, symbol, shape, chosen):
        if (symbol, shape, chosen) != (self.symbol, self.shape, self.chosen):
            self.setIcon(fragment_icon(symbol, shape, compact=True) if chosen else QIcon())
        self.symbol, self.shape, self.chosen = symbol, shape, chosen
        self.setChecked(symbol == self.owner._active_element and shape == self.owner._active_fragment)
        self.setText(symbol or "—")
        if symbol:
            detail = f"{symbol} · {shape_name(shape)}"
            if self.recent:
                detail = tr("最近使用的其他元素") + "\n" + detail
            self.setToolTip(detail + "\n" + tr("双击或右键选择构型"))
        else:
            self.setToolTip(tr("最近使用的其他元素") + "\n" + tr("打开元素周期表"))
        self.setAccessibleName(self.toolTip())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active = self.isChecked()
        tile = QRectF(self.rect()).adjusted(.75, .75, -.75, -.75)
        if active or self.underMouse() or self.isDown() or self.recent:
            edge = T.ACCENT if active else T.LINE
            p.setPen(QPen(QColor(edge), 1.5 if active else 1))
            bg = T.ACCENT_SOFT if active else T.HOVER if self.underMouse() else T.SURFACE_ALT
            p.setBrush(QColor(bg))
            p.drawRoundedRect(tile, T.RADIUS_CONTROL, T.RADIUS_CONTROL)
        if self.recent:
            self.clock.paint(p, 5, 10, 15, 15)
        area = self.rect().adjusted(20 if self.recent else 0, 0, 0, 0)
        if self.icon().isNull():
            p.setPen(element_ink(self.symbol) if self.symbol else QColor(T.TEXT_MUTED))
            p.drawText(area, Qt.AlignCenter, self.text())
        else:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            self.icon().paint(p, area.adjusted(2, 2, -2, -2), Qt.AlignCenter)
        p.end()

    def _activate(self):
        if self.symbol:
            choose_element(self.owner, self.symbol, self.shape, explicit=self.chosen)
        else:
            self.setChecked(False)
            self.owner._builder_choose_element_and_place()

    def _show_shapes(self):
        if not self.symbol:
            return
        self._last_click.invalidate()
        open_shape_picker(self.owner, self.symbol, self.shape, self)

    def mousePressEvent(self, event):
        # A first click may refocus the canvas. Some Qt backends then deliver
        # the second click as a new press instead of MouseButtonDblClick.
        if (event.button() == Qt.LeftButton and self.symbol and self._last_click.isValid()
                and self._last_click.elapsed() < QApplication.doubleClickInterval()
                and (event.globalPosition().toPoint() - self._last_point).manhattanLength()
                <= QApplication.startDragDistance()):
            self.setDown(False)
            self._show_shapes()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isDown() and self.rect().contains(event.position().toPoint()):
            self._last_point = event.globalPosition().toPoint()
            self._last_click.start()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.symbol:
            self.setDown(False)
            self._show_shapes()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        self._show_shapes()
        event.accept()


class ElementBar(QWidget):
    editRequested = Signal()

    def __init__(self, owner, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(4)
        self.buttons = [_Shortcut(owner, self) for _ in range(MAX_ELEMENTS)]
        self.recent = _Shortcut(owner, self, recent=True)
        for btn in [*self.buttons, self.recent]:
            btn.setProperty("elementKey", True)
        self.add = IconButton(draw_line_icon("plus", 17, T.ACCENT), tr("添加常用元素"), self, size=32)
        self.add.setStyleSheet(self.add.styleSheet() +
            f"QToolButton#uiIconButton {{border:1px solid {T.LINE_STRONG};border-radius:6px;}}")
        self.add.clicked.connect(lambda: owner._builder.add_element(self.add))
        self.edit = IconButton(draw_line_icon("sliders", 16), tr("编辑常用元素"), self, size=26)
        self.edit.clicked.connect(self.editRequested.emit)
        self._layout_key = None

    def refresh(self, raw, width):
        items = list(_shortcut_states(raw))
        count = len(items)-1
        for i, btn in enumerate(self.buttons):
            if i < count:
                btn.refresh(*items[i])
            btn.setVisible(i < count)
        self.recent.refresh(*items[-1])
        self.add.setVisible(count < MAX_ELEMENTS)
        entries = self.buttons[:count] + ([self.add] if count < MAX_ELEMENTS else [])
        capacity = max(1, min(10, (width - 98)//48))
        cols = len(entries) if len(entries) <= capacity else (len(entries)+1)//2
        size = max(23, min(44, (width - 98)//cols - 4))
        key = cols, size, count
        if self._layout_key != key:
            self._layout_key = key
            while self.grid.count():
                self.grid.takeAt(0)
            for i, btn in enumerate(entries):
                btn.setFixedSize(min(32, size) if btn is self.add else size, 32 if btn is self.add else 36)
                self.grid.addWidget(btn, i // cols, i % cols, Qt.AlignCenter)
            rows = 2 if len(entries) > cols else 1
            self.grid.addWidget(self.recent, 0, cols, rows, 1, Qt.AlignCenter)
            self.grid.addWidget(self.edit, 0, cols+1, rows, 1, Qt.AlignCenter)
        self.grid.activate()
