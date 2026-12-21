# -*- coding: utf-8 -*-
"""用于选择放置或替换元素的建模周期表。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.elements import ELEMENTS, category, lookup
from core.i18n import attach_retranslator, tr
from display.ui_kit import (
    IconButton, Popover, PrimaryButton, SegmentedControl, draw_line_icon, make_font,
)

from .chemistry import (
    advanced_vsepr_fragments, default_fragment, element_fragments,
    lanthanide_actinide_rows, periodic_rows,
)
from .fragment_icons import fragment_icon
from .editor_labels import element_name, shape_name

_CATEGORY_BACKGROUNDS = {
    "nonmetal": "#F1F5F9",
    "halogen": "#ECFEFF",
    "alkali": "#FEF6EE",
    "alkaline_earth": "#FEF6EE",
    "transition": "#F3F4FA",
    "post_transition": "#F2F7F5",
    "metalloid": "#F2F7F5",
    "noble_gas": "#F7F3FD",
    "lanthanide": "#FAF2F5",
    "actinide": "#FAF2F5",
    "unknown": "#F4F5F7",
}


class ElementTile(QAbstractButton):
    """仅显示元素符号的建模按钮。"""

    doubleClicked = Signal(str)

    def __init__(self, symbol: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.symbol = symbol
        self.setProperty("literalText", True)
        info = lookup(symbol)
        self.z = int(info.get("z", 0))
        self.zh_name = str(info.get("name", ""))
        self.cat_key = category(symbol)
        self._dimmed = False

        self.setCheckable(True)
        self.setFixedSize(34, 32)
        self.setFont(make_font(10.5, 600))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{symbol} {element_name(symbol)}")
        self.setToolTip(f"{self.z} {symbol}")

    def set_dimmed(self, dimmed: bool) -> None:
        if self._dimmed != dimmed:
            self._dimmed = dimmed
            self.update()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.symbol)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.30)
        elif self._dimmed:
            p.setOpacity(0.22)

        if self.isChecked():
            background, ink = T.ACCENT, "#FFFFFF"
            p.setPen(Qt.PenStyle.NoPen)
        elif self.underMouse() and self.isEnabled():
            background, ink = "#FFFFFF", T.ACCENT
            p.setPen(QPen(QColor(T.ACCENT), 1.5))
        else:
            background, ink = _CATEGORY_BACKGROUNDS[self.cat_key], "#111827"
            p.setPen(QPen(QColor(15, 23, 42, 15), 1))

        p.setBrush(QColor(background))
        rect = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        p.drawRoundedRect(rect, T.RADIUS_CONTROL, T.RADIUS_CONTROL)
        p.setPen(QColor(ink))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.symbol)
        p.end()


class FragmentCard(QAbstractButton):
    """构型卡片（62×44）：键线式示意图 + 悬停/激活描边。"""

    def __init__(self, symbol: str, key: str, parent: QWidget | None = None, *, icon=None, title=None):
        super().__init__(parent)
        self.key = key
        self._hovered = False
        self.setCheckable(True)
        self.setFixedSize(62, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIcon(icon if icon is not None else fragment_icon(symbol, key))
        label = title or f"{symbol} · {shape_name(key)}"
        self.setToolTip(label)
        self.setAccessibleName(label)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        if self.isChecked():
            p.setPen(QPen(QColor(T.ACCENT_RING), 1.5))
            p.setBrush(QColor(T.ACCENT_SOFT))
        elif self.hasFocus():
            p.setPen(QPen(QColor(T.ACCENT), 1.5))
            p.setBrush(QColor(T.SURFACE))
        elif self._hovered:
            p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
            p.setBrush(QColor(T.HOVER))
        else:
            p.setPen(QPen(QColor(T.LINE), 1.0))
            p.setBrush(QColor(T.SURFACE))
        p.drawRoundedRect(rect, T.RADIUS_TILE, T.RADIUS_TILE)

        self.icon().paint(p, self.rect().adjusted(4, 3, -4, -3), Qt.AlignmentFlag.AlignCenter)
        p.end()


class _WheelRowScroll(QScrollArea):
    """隐藏滚动条的横向构型行容器，滚轮即可横移。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("epWheelRow")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(44)
        self.setStyleSheet("QScrollArea#epWheelRow { background: transparent; border: none; }")
        self.viewport().setObjectName("epWheelRowViewport")
        self.viewport().setStyleSheet("QWidget#epWheelRowViewport { background: transparent; border: none; }")

    def wheelEvent(self, event) -> None:
        pixels = event.pixelDelta()
        angle = event.angleDelta()
        delta = pixels.y() or pixels.x() or int((angle.y() or angle.x()) * 0.6)
        bar = self.horizontalScrollBar()
        if delta and bar.maximum() > 0:
            bar.setValue(bar.value() - delta)
            event.accept()
            return
        super().wheelEvent(event)


class ElementPickerPopover(Popover):
    """非阻塞的元素选择浮层，支持构型放置与单击替换。"""

    picked = Signal(str, str, str)  # (symbol, fragment_key, fill_key)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        initial_symbol: str = "C",
        initial_fragment: str | None = None,
        initial_fill: str = "hydrogens",
        replacing: bool = False,
        pinning: bool = False,
        available: set[str] | None = None,
    ):
        super().__init__(parent)
        self._initial_symbol = initial_symbol if initial_symbol in ELEMENTS else "C"
        self._initial_fragment = initial_fragment
        self._replacing = replacing
        self._pinning = pinning
        self._available = available
        self._selected = self._initial_symbol
        self._tiles: dict[str, ElementTile] = {}
        self._tile_coords: dict[str, tuple[int, int]] = {}
        self._coord_tiles: dict[tuple[int, int], str] = {}
        self._frag_cards: list[FragmentCard] = []
        self._adv_frag_cards: list[FragmentCard] = []
        self._adv_expanded = False

        self.body.setSpacing(8)
        self._build_header()
        self._build_table()
        self._build_fragment_bar(initial_fill)
        self.select_symbol(self._selected)
        attach_retranslator(self)

    def on_language_changed(self):
        for sym, tile in self._tiles.items():
            tile.setAccessibleName(f"{sym} {element_name(sym)}")
        for card in (*self._frag_cards, *self._adv_frag_cards):
            title = f"{self._selected} · {shape_name(card.key)}"
            card.setToolTip(title)
            card.setAccessibleName(title)
        self.select_symbol(self._selected)

    @staticmethod
    def _resolve_fragment(symbol: str, preferred: str | None = None) -> str:
        frags = element_fragments(symbol)
        adv = advanced_vsepr_fragments(symbol)
        if preferred in frags or preferred in adv:
            return preferred
        default = default_fragment(symbol)
        return default if default in frags else frags[0]

    def _build_header(self) -> None:
        header = QWidget(self)
        header.setFixedHeight(32)
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)

        self.search_edit = QLineEdit(header)
        self.search_edit.setObjectName("ptSearch")
        self.search_edit.setFixedSize(165, 28)
        self.search_edit.setPlaceholderText(tr("搜索元素…"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.addAction(
            draw_line_icon("search", 15, T.TEXT_3),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.setStyleSheet(
            f"QLineEdit#ptSearch {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE}; border-radius: {T.RADIUS_CONTROL}px;"
            f" padding: 0 8px; }}"
            f"QLineEdit#ptSearch:focus {{ background: {T.SURFACE}; border: 1.5px solid {T.ACCENT}; }}"
        )
        self.search_edit.textChanged.connect(self._on_search)
        self.search_edit.returnPressed.connect(self.commit)
        row.addWidget(self.search_edit)
        row.addStretch(1)
        btn_close = IconButton(draw_line_icon("close", 16, T.TEXT_2), tr("关闭"), header)
        btn_close.clicked.connect(self.close)
        row.addWidget(btn_close)
        self.body.addWidget(header)

    def _build_table(self) -> None:
        self._table_host = QWidget(self)
        grid = QGridLayout(self._table_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(3)
        for r, symbols in enumerate(periodic_rows()):
            for c, sym in enumerate(symbols):
                if sym is not None:
                    self._add_tile(grid, sym, r, c)

        # 空行高度叠加网格自带的行距，使主表与 f 区恰好相隔 8px。
        grid.setRowMinimumHeight(7, 8 - grid.verticalSpacing())
        for r, symbols in enumerate(lanthanide_actinide_rows(), start=8):
            for c, sym in enumerate(symbols, start=2):
                if sym is not None:
                    self._add_tile(grid, sym, r, c)
        self.body.addWidget(self._table_host)

    def _add_tile(self, grid: QGridLayout, sym: str, row: int, col: int) -> None:
        tile = ElementTile(sym, self._table_host)
        tile.setEnabled(self._available is None or sym in self._available)
        tile.clicked.connect(lambda _=False, s=sym: self._on_tile_click(s))
        tile.doubleClicked.connect(self._on_tile_double_click)
        grid.addWidget(tile, row, col)
        self._tiles[sym] = tile
        self._tile_coords[sym] = (row, col)
        self._coord_tiles[(row, col)] = sym

    def _build_fragment_bar(self, initial_fill: str) -> None:
        self._frag_section = QFrame(self)
        self._frag_section.setObjectName("ptFragmentBar")
        self._frag_section.setStyleSheet(
            f"QFrame#ptFragmentBar {{ border: none; border-top: 1px solid {T.LINE}; }}"
        )
        sec_lay = QVBoxLayout(self._frag_section)
        sec_lay.setContentsMargins(0, 6, 0, 0)
        sec_lay.setSpacing(6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self._frag_scroll = _WheelRowScroll(self._frag_section)
        self._frag_inner = QWidget()
        self._frag_row = QHBoxLayout(self._frag_inner)
        self._frag_row.setContentsMargins(0, 0, 0, 0)
        self._frag_row.setSpacing(6)
        self._frag_scroll.setWidget(self._frag_inner)
        row.addWidget(self._frag_scroll, 1)

        self.btn_adv_vsepr = QPushButton(tr("高级配位 ▸"), self._frag_section)
        self.btn_adv_vsepr.setCheckable(True)
        self.btn_adv_vsepr.setChecked(False)
        self.btn_adv_vsepr.setFixedHeight(28)
        self.btn_adv_vsepr.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_adv_vsepr.setToolTip(tr("展开基于 VSEPR 理论的非常规杂化状态与高阶配位数构型（2–8 配位）"))
        self.btn_adv_vsepr.setStyleSheet(
            f"QPushButton {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE_STRONG}; border-radius: {T.RADIUS_CONTROL}px;"
            " padding: 0 9px; font-size: 8.8pt; font-weight: 500; }"
            f"QPushButton:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
            f"QPushButton:checked {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER};"
            f" border-color: {T.ACCENT}; font-weight: 600; }}"
        )
        self.btn_adv_vsepr.toggled.connect(self._toggle_advanced_vsepr)
        row.addWidget(self.btn_adv_vsepr)

        self.fill_seg = SegmentedControl(
            [("hydrogens", tr("补氢")), ("guides", tr("空键")), ("bare", tr("留空"))],
            self._frag_section,
            compact=True,
        )
        self.fill_seg.setFixedWidth(150)
        self.fill_seg.set_current(initial_fill, emit=False)
        self.fill_seg.setVisible(not self._replacing and not self._pinning)
        row.addWidget(self.fill_seg)

        verb = tr("添加") if self._pinning else tr("替换为") if self._replacing else tr("放置")
        self.btn_commit = PrimaryButton(f"{verb} {self._selected}", self._frag_section)
        self.btn_commit.setFixedHeight(28)
        self.btn_commit.setEnabled(self._tiles[self._selected].isEnabled())
        self.btn_commit.clicked.connect(lambda: self.commit())
        row.addWidget(self.btn_commit)
        sec_lay.addLayout(row)

        # 高级功能（默认折叠）：VSEPR 非常用杂化状态与高阶配位数构型（2–8 配位）
        self._adv_frag_box = QFrame(self._frag_section)
        self._adv_frag_box.setObjectName("ptAdvVseprBox")
        self._adv_frag_box.setStyleSheet(
            f"QFrame#ptAdvVseprBox {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE};"
            f" border-radius: {T.RADIUS_TILE}px; }}"
        )
        adv_lay = QVBoxLayout(self._adv_frag_box)
        adv_lay.setContentsMargins(8, 5, 8, 6)
        adv_lay.setSpacing(4)
        lbl_adv = QLabel(tr("VSEPR 非常规杂化与高阶配位构型（滚轮横向浏览 · 单击直接应用）"), self._adv_frag_box)
        lbl_adv.setFont(make_font(T.FONT_CAPTION, 500))
        lbl_adv.setStyleSheet(f"color: {T.TEXT_MUTED}; background: transparent; border: none;")
        adv_lay.addWidget(lbl_adv)

        self._adv_frag_scroll = _WheelRowScroll(self._adv_frag_box)
        self._adv_frag_inner = QWidget()
        self._adv_frag_row = QHBoxLayout(self._adv_frag_inner)
        self._adv_frag_row.setContentsMargins(0, 0, 0, 0)
        self._adv_frag_row.setSpacing(6)
        self._adv_frag_scroll.setWidget(self._adv_frag_inner)
        adv_lay.addWidget(self._adv_frag_scroll)
        self._adv_frag_box.hide()
        sec_lay.addWidget(self._adv_frag_box)

        self.body.addWidget(self._frag_section)
        self._frag_section.setVisible(True)

    def _toggle_advanced_vsepr(self, expanded: bool) -> None:
        self._adv_expanded = bool(expanded)
        self.btn_adv_vsepr.setText(tr("高级配位 ▾") if self._adv_expanded else tr("高级配位 ▸"))
        has_adv = bool(self._adv_frag_cards)
        self._adv_frag_box.setVisible(self._adv_expanded and has_adv)
        self.adjustSize()

    def selected_symbol(self) -> str:
        return self._selected

    def select_symbol(self, symbol: str) -> None:
        """选中可用元素并更新底部构型/放置选项。"""
        tile = self._tiles.get(symbol)
        if tile is None or not tile.isEnabled():
            return
        changed = symbol != self._selected
        if changed:
            self._tiles[self._selected].setChecked(False)
        self._selected = symbol
        tile.setChecked(True)
        if not self._replacing and changed and tile.cat_key == "transition":
            self.fill_seg.set_current("guides", emit=False)
        verb = tr("添加") if self._pinning else tr("替换为") if self._replacing else tr("放置")
        self.btn_commit.setText(f"{verb} {symbol}")
        self.btn_commit.setEnabled(True)
        if changed or not self._frag_cards:
            from .wheel_tools import element_default
            preferred = self._initial_fragment if symbol == self._initial_symbol else element_default(symbol)
            self._selected_frag = self._resolve_fragment(symbol, preferred)
            self._rebuild_fragments(symbol)

    def _rebuild_fragments(self, symbol: str) -> None:
        while self._frag_row.count():
            item = self._frag_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._frag_cards.clear()

        for key in element_fragments(symbol):
            card = FragmentCard(symbol, key, self._frag_inner)
            card.setChecked(key == self._selected_frag)
            card.clicked.connect(lambda _=False, k=key: self.commit(k))
            self._frag_row.addWidget(card)
            self._frag_cards.append(card)
        self._frag_row.addStretch(1)
        self._frag_scroll.horizontalScrollBar().setValue(0)

        while self._adv_frag_row.count():
            item = self._adv_frag_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._adv_frag_cards.clear()

        adv_keys = advanced_vsepr_fragments(symbol)
        for key in adv_keys:
            acard = FragmentCard(symbol, key, self._adv_frag_inner)
            acard.setChecked(key == self._selected_frag)
            acard.clicked.connect(lambda _=False, k=key: self.commit(k))
            self._adv_frag_row.addWidget(acard)
            self._adv_frag_cards.append(acard)
        self._adv_frag_row.addStretch(1)
        self._adv_frag_scroll.horizontalScrollBar().setValue(0)
        self.btn_adv_vsepr.setVisible(bool(adv_keys))
        self._adv_frag_box.setVisible(self._adv_expanded and bool(adv_keys))

    def commit(self, fragment_key: str | None = None) -> None:
        """发射 picked 信号并关闭浮层。"""
        sym = self._selected
        tile = self._tiles.get(sym)
        if tile is None or not tile.isEnabled():
            return
        key = fragment_key or self._selected_frag or default_fragment(sym)
        if self._replacing:
            self.picked.emit(sym, key, "")
        else:
            fill = self.fill_seg.current() or "hydrogens"
            self.picked.emit(sym, key, fill)
        self.close()

    # ------------------------------------------------------------ 交互回调

    def _on_tile_click(self, sym: str) -> None:
        self.select_symbol(sym)

    def _on_tile_double_click(self, sym: str) -> None:
        self.select_symbol(sym)
        self.commit()

    def _on_search(self, text: str) -> None:
        q = (text or "").strip().lower()
        if not q:
            for tile in self._tiles.values():
                tile.set_dimmed(False)
            return

        matches: list[str] = []
        exact: str | None = None
        for sym, tile in self._tiles.items():
            if not tile.isEnabled():
                tile.set_dimmed(True)
                continue
            sym_l = sym.lower()
            zh = tile.zh_name.lower()
            name = element_name(sym).lower()
            matched = sym_l.startswith(q) or q in zh or q in name or str(tile.z) == q
            tile.set_dimmed(not matched)
            if matched:
                matches.append(sym)
                if q in (sym_l, zh, name):
                    exact = sym

        if exact is not None:
            self.select_symbol(exact)
        elif len(matches) == 1:
            self.select_symbol(matches[0])

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit()
            event.accept()
            return
        deltas = {
            Qt.Key.Key_Left: (0, -1),
            Qt.Key.Key_Right: (0, 1),
            Qt.Key.Key_Up: (-1, 0),
            Qt.Key.Key_Down: (1, 0),
        }
        if key in deltas and not self.search_edit.hasFocus():
            dr, dc = deltas[key]
            self._move_selection(dr, dc)
            event.accept()
            return
        super().keyPressEvent(event)

    def _move_selection(self, dr: int, dc: int) -> None:
        pos = self._tile_coords.get(self._selected)
        if pos is None:
            return
        r, c = pos
        for step in range(1, 18):
            nr, nc = r + dr * step, c + dc * step
            sym = self._coord_tiles.get((nr, nc))
            if sym and self._tiles[sym].isEnabled():
                self.select_symbol(sym)
                self._tiles[sym].setFocus()
                return


def pick_element(anchor: QWidget, *, side: str = "right", **kwargs) -> ElementPickerPopover:
    """创建并在 anchor 旁非阻塞打开元素周期表浮层，返回浮层对象供连接 picked 信号。"""
    pop = ElementPickerPopover(anchor, **kwargs)
    pop.open_at(anchor, side=side, offset=8)
    return pop
