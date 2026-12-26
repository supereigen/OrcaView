# -*- coding: utf-8 -*-
"""modules.structure_editor.atom_groups —— GaussView 风格宽幅表格化原子群编辑器。

参考 GaussView 6 Atom Group Editor 设计，消除窄侧栏来回上下滚动：
- 顶部单行工具条：用途筛选 + 选区切换（点选/框选/套索 + 已选计数）+ 新建群；
- 中部免滚表格：每行直览并原位编辑 群名称 / 高亮 / 显示 / 行内 + - 选中 / 原子序号范围 / 原子数 / 电子数 / 电荷 / 多重度 / 用途；
- 底部极简选项行：排他分配、关闭保留高亮与状态反馈。
"""
from __future__ import annotations

import json
from core.i18n import attach_retranslator, get_language, tr
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu, QPushButton,
    QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.elements import lookup
from display.ui_kit import (
    IconButton, PrimaryButton, ToggleSwitch, draw_line_icon, make_font,
)
from file_output import export_json

GROUP_KINDS = {
    "fragment": "片段",
    "geometry": "几何约束",
    "nmr": "NMR 耦合",
    "vibration": "振动模式",
    "custom": "自定义",
}
DEFAULT_KIND = "fragment"

# 每行高亮色标（柔和建筑配色，辅助区分多组）
_GROUP_SWATCHES = (
    "#F97316", "#2563EB", "#10B981", "#8B5CF6",
    "#EC4899", "#0EA5E9", "#EAB308", "#14B8A6",
)


def parse_tags(text: str, size: int) -> list[int]:
    """解析 1-based 原子序号与范围（如 '1-4, 7'）为 0-based 升序列表。"""
    indices: set[int] = set()
    for tag in text.replace("，", ",").replace(",", " ").split():
        bounds = tag.split("-")
        if len(bounds) > 2 or not all(part.isdecimal() for part in bounds):
            raise ValueError(tr("原子序号应为整数或范围，例如 1-4, 7。"))
        first, last = int(bounds[0]), int(bounds[-1])
        if not 1 <= first <= last <= size:
            raise ValueError(tr("原子序号必须在 1 到 {size} 之间。", size=size))
        indices.update(range(first - 1, last))
    return sorted(indices)


def format_tags(indices: list[int] | tuple[int, ...]) -> str:
    """将 0-based 序号压缩为 1-based 简洁范围字符串（如 '1-4, 7'）。"""
    ordered = sorted(set(int(i) + 1 for i in indices))
    if not ordered:
        return ""
    ranges: list[str] = []
    start = prev = ordered[0]
    for cur in ordered[1:]:
        if cur == prev + 1:
            prev = cur
        else:
            ranges.append(f"{start}-{prev}" if prev > start else str(start))
            start = prev = cur
    ranges.append(f"{start}-{prev}" if prev > start else str(start))
    return ", ".join(ranges)


class _SelectionStrip(QFrame):
    """嵌在原子群工具栏内的紧凑选区切换条（点选 / 框选 / 套索 + 已选数）。"""

    def __init__(self, on_mode, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("groupSelStrip")
        self.setStyleSheet(
            f"QFrame#groupSelStrip {{ background: {T.SURFACE_SUNKEN};"
            f" border: 1px solid {T.LINE}; border-radius: 7px; }}"
            f"QFrame#groupSelStrip QToolButton {{ background: transparent; border: none;"
            f" border-radius: 5px; padding: 0; }}"
            f"QFrame#groupSelStrip QToolButton:hover {{ background: #E9EEF5; }}"
            f"QFrame#groupSelStrip QToolButton:checked {{ background: {T.SURFACE};"
            f" border: 1px solid {T.ACCENT_RING}; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 2, 6, 2)
        row.setSpacing(2)
        self._tips = {}
        self.tools: dict[str, QToolButton] = {}
        for mode, icon_name, tip in (
            ("rotate", "cursor", "点选 / 旋转"),
            ("box", "box_select", "方框选择（Ctrl 追加）"),
            ("lasso", "lasso", "套索选择（Ctrl 追加）"),
        ):
            btn = QToolButton(self)
            btn.setCheckable(True)
            btn.setIcon(draw_line_icon(icon_name, 14, T.TEXT_2))
            btn.setIconSize(QSize(14, 14))
            btn.setFixedSize(24, 22)
            self._tips[mode] = tip
            btn.setToolTip(tr(tip))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, m=mode: on_mode(m))
            row.addWidget(btn)
            self.tools[mode] = btn

        self._count = 0
        self.count = QLabel(tr("已选 {n}", n=0), self)
        self.count.setFont(make_font(T.FONT_CAPTION, 500))
        self.count.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none; padding-left: 4px;")
        row.addWidget(self.count)

    def sync(self, mode: str, count: int) -> None:
        for key, btn in self.tools.items():
            btn.setChecked(key == mode)
        self._count = count
        self.count.setText(tr("已选 {n}", n=count))

    def retranslate(self):
        for key, btn in self.tools.items():
            btn.setToolTip(tr(self._tips[key]))
        self.count.setText(tr("已选 {n}", n=self._count))


def _mini_btn(text: str, tip: str, parent: QWidget, *, width: int = 22, danger: bool = False) -> QToolButton:
    btn = QToolButton(parent)
    btn.setText(text)
    btn.setProperty("groupTip", tip)
    btn.setToolTip(tr(tip))
    btn.setFixedSize(width, 22)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    hover_bg = "#FEF2F2" if danger else "#EBF2FF"
    hover_fg = T.DANGER if danger else T.ACCENT
    btn.setStyleSheet(
        f"QToolButton {{ background: {T.SURFACE}; color: {T.TEXT_2};"
        f" border: 1px solid {T.LINE}; border-radius: 5px; font-weight: 600; font-size: 9pt; padding: 0; }}"
        f"QToolButton:hover {{ background: {hover_bg}; color: {hover_fg}; border-color: {T.ACCENT_RING if not danger else '#FCA5A5'}; }}"
    )
    return btn


class AtomGroupPanel(QWidget):
    """GaussView 风格表格化原子群编辑器（免上下滚动，兼容既有 API 与测试契约）。"""

    _COL_NAME = 0
    _COL_HL = 1
    _COL_VIS = 2
    _COL_OPS = 3
    _COL_TAGS = 4
    _COL_COUNT = 5
    _COL_ELEC = 6
    _COL_CHARGE = 7
    _COL_MULT = 8
    _COL_KIND = 9

    def __init__(self, editor, group_source=None, *, selection_mode_setter=None):
        super().__init__()
        self.editor = editor
        self.group_source = group_source
        self._selection_mode_setter = selection_mode_setter
        self.highlighted_groups: set[str] = set()
        self._dock_visible = False
        self._syncing_table = False
        self._visible_keys: list[str] = []

        self.setObjectName("atomGroupEditor")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#atomGroupEditor { background: transparent; }")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 10)
        outer.setSpacing(8)

        # ---- 隐藏兼容控件（保留旧 API 属性：names / kind / tags / charge / mult / highlight） ----
        self.names = QComboBox(self)
        self.names.setAccessibleName("原子群")
        self.names.hide()
        self.names.currentIndexChanged.connect(self._on_combo_changed)

        self.kind = QComboBox(self)
        for key, label in GROUP_KINDS.items():
            self.kind.addItem(label, key)
        self.kind.hide()
        self.tags = QLineEdit(self)
        self.tags.hide()
        self.charge = QLineEdit(self)
        self.charge.hide()
        self.mult = QLineEdit(self)
        self.mult.hide()
        self.highlight = QCheckBox(self)
        self.highlight.hide()
        self.highlight.toggled.connect(self.toggle_highlight)

        # ---- 顶行：类别筛选 + 选区工具 + 新建按钮 ----
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)

        lbl_cls = self._class_label = QLabel(tr("类别"), self)
        lbl_cls.setFont(make_font(T.FONT_CAPTION, 500))
        lbl_cls.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        top.addWidget(lbl_cls)

        self.filter_kind = QComboBox(self)
        self.filter_kind.setFixedHeight(28)
        self.filter_kind.setMinimumWidth(96)
        self.filter_kind.addItem("全部类别", "")
        for key, label in GROUP_KINDS.items():
            self.filter_kind.addItem(label, key)
        self.filter_kind.currentIndexChanged.connect(lambda _i: self.reload())
        top.addWidget(self.filter_kind)

        self.selection_tools = _SelectionStrip(self._request_selection_mode, self)
        top.addWidget(self.selection_tools)

        top.addStretch(1)

        self.actions: dict[str, QPushButton] = {}
        btn_create = PrimaryButton("＋ 新建群", self)
        btn_create.setFixedHeight(28)
        btn_create.clicked.connect(self.create)
        top.addWidget(btn_create)
        self.actions["新建群"] = btn_create
        outer.addLayout(top)

        # ---- 中部：宽幅无滚表格 ----
        self._table = QTableWidget(0, 10, self)
        self._table.setObjectName("atomGroupTable")
        self._table.setHorizontalHeaderLabels([
            "群名称", "高亮", "显示", "成员操作", "原子序号",
            "原子", "电子", "电荷", "多重度", "用途",
        ])
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setAlternatingRowColors(False)
        self._table.setShowGrid(False)
        self._table.setMinimumHeight(132)
        self._table.setStyleSheet(
            f"QTableWidget#atomGroupTable {{ background: {T.SURFACE}; border: 1px solid {T.LINE};"
            f" border-radius: 8px; gridline-color: {T.LINE}; outline: none; }}"
            f"QTableWidget#atomGroupTable::item {{ padding: 2px 6px; border-bottom: 1px solid #F1F5F9; }}"
            f"QTableWidget#atomGroupTable::item:selected {{ background: #F0F6FF; color: {T.TEXT}; }}"
            f"QHeaderView::section {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT_2};"
            f" border: none; border-bottom: 1px solid {T.LINE}; padding: 5px 6px;"
            f" font-size: {T.FONT_CAPTION}pt; font-weight: 600; }}"
        )
        hdr = self._table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        col_widths = (
            (self._COL_NAME, 106, QHeaderView.ResizeMode.Interactive),
            (self._COL_HL, 58, QHeaderView.ResizeMode.Fixed),
            (self._COL_VIS, 44, QHeaderView.ResizeMode.Fixed),
            (self._COL_OPS, 86, QHeaderView.ResizeMode.Fixed),
            (self._COL_TAGS, 146, QHeaderView.ResizeMode.Stretch),
            (self._COL_COUNT, 44, QHeaderView.ResizeMode.Fixed),
            (self._COL_ELEC, 46, QHeaderView.ResizeMode.Fixed),
            (self._COL_CHARGE, 48, QHeaderView.ResizeMode.Fixed),
            (self._COL_MULT, 52, QHeaderView.ResizeMode.Fixed),
            (self._COL_KIND, 82, QHeaderView.ResizeMode.Fixed),
        )
        for col, width, mode in col_widths:
            hdr.setSectionResizeMode(col, mode)
            if mode != QHeaderView.ResizeMode.Stretch:
                self._table.setColumnWidth(col, width)

        self._table.itemSelectionChanged.connect(self._on_table_selection)
        self._table.itemChanged.connect(self._on_table_item_changed)
        outer.addWidget(self._table, 1)

        self._empty_lbl = QLabel("在三维画布中框选或点选原子，点击右上角「＋ 新建群」创建命名原子群", self)
        self._empty_lbl.setFont(make_font(T.FONT_CAPTION))
        self._empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_lbl.setWordWrap(True)
        self._empty_lbl.setFixedHeight(74)
        self._empty_lbl.setStyleSheet(
            f"background: {T.SURFACE_SUNKEN}; color: {T.TEXT_3};"
            f" border: 1px dashed {T.LINE_STRONG}; border-radius: 8px; padding: 8px 12px;"
        )
        outer.addWidget(self._empty_lbl)

        # ---- 底行：排他 / 保留高亮 + 简洁反馈 ----
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(14)

        self.exclusive = ToggleSwitch("排他分配", self)
        self.exclusive.setToolTip("分配成员时自动从同用途其他原子群移除该原子")
        bottom.addWidget(self.exclusive)

        self.retain_highlight = ToggleSwitch("关闭后保留高亮", self)
        self.retain_highlight.toggled.connect(lambda: self.editor._draw_selection())
        bottom.addWidget(self.retain_highlight)

        self.details = QLabel("", self)
        self.details.setFont(make_font(T.FONT_CAPTION))
        self.details.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        self.details.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bottom.addWidget(self.details, 1)
        outer.addLayout(bottom)

        # ---- 隐藏兼容动作按钮（供页眉 ⋯ 菜单与单测直接触发） ----
        for label, handler in (
            ("应用修改", self.apply),
            ("选择成员", lambda: self.select(True)),
            ("取消选择成员", lambda: self.select(False)),
            ("加入选区", lambda: self.change(True)),
            ("移除选区", lambda: self.change(False)),
            ("隐藏成员", lambda: self.visibility(False)),
            ("显示成员", lambda: self.visibility(True)),
            ("重命名", self.rename),
            ("导出分组", self.export_groups),
            ("导入分组", self.import_groups),
            ("删除群", self.remove),
        ):
            b = QPushButton(label, self)
            b.clicked.connect(handler)
            b.hide()
            self.actions[label] = b

        self._header_menu: QMenu | None = None
        self._menu_actions: dict[str, object] = {}
        self._empty_text = self._empty_lbl.text()
        self.reload()
        attach_retranslator(self, static=False)
        self.on_language_changed()

    def on_language_changed(self):
        from PySide6.QtCore import QSignalBlocker
        # Translate only fixed UI. Combo entries in names are user data.
        self._class_label.setText(tr("类别"))
        self.names.setAccessibleName(tr("原子群"))
        self.selection_tools.retranslate()
        self._empty_lbl.setText(tr(self._empty_text))
        self.exclusive.setText(tr("排他分配"))
        self.exclusive.setToolTip(tr("分配成员时自动从同用途其他原子群移除该原子"))
        self.retain_highlight.setText(tr("关闭后保留高亮"))
        for key, btn in self.actions.items():
            btn.setText(tr("＋ 新建群" if key == "新建群" else key))
        for combo in (self.filter_kind, self.kind):
            with QSignalBlocker(combo):
                for i in range(combo.count()):
                    combo.setItemText(i, tr(GROUP_KINDS.get(combo.itemData(i), "全部类别")))
        en = get_language() == "en_US"
        self._table.setHorizontalHeaderLabels(
            ["Group", "Mark", "Show", "Members", "IDs", "Atoms", "e⁻", "Charge", "Mult.", "Type"] if en else
            ["群名称", "高亮", "显示", "成员操作", "原子序号", "原子", "电子", "电荷", "多重度", "用途"])
        for col, width in ((2, 56 if en else 44), (5, 60 if en else 44),
                           (7, 69 if en else 48), (9, 122 if en else 94)):
            self._table.setColumnWidth(col, width)
        if self._header_menu is not None:
            self._more_button.setToolTip(tr("更多原子群操作"))
            for key, label in self._menu_labels.items():
                self._menu_actions[key].setText(tr(label))
        # Do not recreate editors, close an in-place edit or translate user names.
        with QSignalBlocker(self._table):
            for row, name in enumerate(self._visible_keys):
                combo = self._table.cellWidget(row, self._COL_KIND)
                if combo is None:
                    continue
                with QSignalBlocker(combo):
                    for i in range(combo.count()):
                        combo.setItemText(i, tr(GROUP_KINDS[combo.itemData(i)]))
                hl = self._table.cellWidget(row, self._COL_HL).findChild(QCheckBox)
                hl.setToolTip(tr("在三维画布高亮显示该群成员"))
                eye = self._table.cellWidget(row, self._COL_VIS).findChild(QToolButton)
                hidden = self._group_hidden(self.groups.get(name, {}).get("atoms", ()))
                eye.setToolTip(tr("显示该群成员" if hidden else "隐藏该群成员"))
                for btn in self._table.cellWidget(row, self._COL_OPS).findChildren(QToolButton):
                    btn.setToolTip(tr(btn.property("groupTip")))
                self._table.item(row, self._COL_TAGS).setToolTip(tr("原子序号范围（从 1 开始，如 1-4, 7）"))
        self.refresh()

    def _request_selection_mode(self, mode: str) -> None:
        if callable(self._selection_mode_setter):
            self._selection_mode_setter(mode)
        elif hasattr(self.editor, "_set_tool_mode"):
            self.editor._set_tool_mode(mode)

    def sync_selection_mode(self, mode: str, count: int) -> None:
        self.selection_tools.sync(mode, count)

    def attach_header(self, header) -> None:
        """向悬浮卡片页眉挂载 ⋯ 更多菜单（重命名 / 取消选择 / 导入 / 导出 / 删除）。"""
        btn_more = self._more_button = IconButton(
            draw_line_icon("more", 14, T.TEXT_2), tr("更多原子群操作"), header, size=22
        )
        menu = QMenu(btn_more)
        act_rename = menu.addAction(tr("重命名当前群…"), self.rename)
        act_desel = menu.addAction(tr("取消选择当前群成员"), lambda: self.select(False))
        menu.addSeparator()
        act_import = menu.addAction(tr("导入分组…"), self.import_groups)
        act_export = menu.addAction(tr("导出分组…"), self.export_groups)
        menu.addSeparator()
        act_delete = menu.addAction(tr("删除当前群"), self.remove)
        btn_more.setMenu(menu)
        btn_more.setPopupMode(IconButton.ToolButtonPopupMode.InstantPopup)
        header.add_action(btn_more)
        self._header_menu = menu
        self._menu_labels = {"重命名": "重命名当前群…", "取消选择成员": "取消选择当前群成员",
                             "导入分组": "导入分组…", "导出分组": "导出分组…", "删除群": "删除当前群"}
        self._menu_actions = {
            "重命名": act_rename,
            "取消选择成员": act_desel,
            "导入分组": act_import,
            "导出分组": act_export,
            "删除群": act_delete,
        }
        self._sync_menu_enabled()

    def _sync_menu_enabled(self) -> None:
        for key, act in self._menu_actions.items():
            btn = self.actions.get(key)
            if btn is not None:
                act.setEnabled(btn.isEnabled())

    @property
    def groups(self):
        return self.group_source() if self.group_source else self.editor.struct.atom_groups

    def _on_combo_changed(self, _idx: int) -> None:
        name = self.names.currentText()
        if not self._syncing_table and name in self._visible_keys:
            row = self._visible_keys.index(name)
            if self._table.currentRow() != row:
                self._table.selectRow(row)
        self.refresh()

    def _on_table_selection(self) -> None:
        if self._syncing_table:
            return
        row = self._table.currentRow()
        if 0 <= row < len(self._visible_keys):
            name = self._visible_keys[row]
            idx = self.names.findText(name)
            if idx >= 0 and self.names.currentIndex() != idx:
                self.names.setCurrentIndex(idx)

    def _group_hidden(self, atoms: list[int]) -> bool:
        hidden = getattr(self.editor, "_hidden", set())
        return bool(atoms) and all(i in hidden for i in atoms)

    def reload(self, name: str | None = None) -> None:
        target = name or self.names.currentText()
        all_keys = list(self.groups)
        kind_filter = self.filter_kind.currentData() or ""
        vis_keys = [
            k for k in all_keys
            if not kind_filter or self.groups[k].get("kind", DEFAULT_KIND) == kind_filter
        ]

        self._syncing_table = True
        self.names.blockSignals(True)
        self._table.blockSignals(True)
        try:
            self.names.clear()
            self.names.addItems(all_keys)
            self._visible_keys = vis_keys
            self._table.setRowCount(len(vis_keys))

            for row, key in enumerate(vis_keys):
                self._populate_row(row, key, self.groups[key])
                self._table.setRowHeight(row, 34)

            if target in all_keys:
                self.names.setCurrentIndex(all_keys.index(target))
            elif all_keys:
                self.names.setCurrentIndex(0)

            cur_name = self.names.currentText()
            if cur_name in vis_keys:
                self._table.selectRow(vis_keys.index(cur_name))
            elif vis_keys:
                self._table.selectRow(0)
        finally:
            self._table.blockSignals(False)
            self.names.blockSignals(False)
            self._syncing_table = False

        self.refresh()

    def _populate_row(self, row: int, key: str, g: dict) -> None:
        atoms = list(g.get("atoms", ()))
        charge = g.get("charge")
        mult = g.get("mult")
        kind_val = g.get("kind", DEFAULT_KIND)

        # 0: 群名称（双击重命名）
        it_name = QTableWidgetItem(key)
        it_name.setData(Qt.ItemDataRole.UserRole, key)
        it_name.setFont(make_font(T.FONT_BODY, 500))
        self._table.setItem(row, self._COL_NAME, it_name)

        # 1: 高亮色块 + 勾选
        hl_cell = QWidget(self._table)
        hl_cell.setObjectName("agCell")
        hl_cell.setStyleSheet("QWidget#agCell { background: transparent; }")
        hl_lay = QHBoxLayout(hl_cell)
        hl_lay.setContentsMargins(4, 0, 4, 0)
        hl_lay.setSpacing(6)
        hl_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        swatch = QFrame(hl_cell)
        swatch.setFixedSize(9, 9)
        color_hex = _GROUP_SWATCHES[row % len(_GROUP_SWATCHES)]
        swatch.setStyleSheet(f"background: {color_hex}; border-radius: 4px; border: none;")
        chk = QCheckBox(hl_cell)
        chk.setFixedSize(20, 20)
        chk.setChecked(key in self.highlighted_groups)
        chk.setToolTip(tr("在三维画布高亮显示该群成员"))
        chk.toggled.connect(lambda checked, k=key: self._set_group_highlight(k, checked))
        hl_lay.addWidget(swatch)
        hl_lay.addWidget(chk)
        self._table.setCellWidget(row, self._COL_HL, hl_cell)

        # 2: 显示/隐藏眼睛按钮
        vis_cell = QWidget(self._table)
        vis_cell.setObjectName("agCell")
        vis_cell.setStyleSheet("QWidget#agCell { background: transparent; }")
        vis_lay = QHBoxLayout(vis_cell)
        vis_lay.setContentsMargins(0, 0, 0, 0)
        vis_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        is_hidden = self._group_hidden(atoms)
        btn_eye = QToolButton(vis_cell)
        btn_eye.setFixedSize(24, 22)
        btn_eye.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_eye.setIcon(draw_line_icon("eye_off" if is_hidden else "eye", 14, T.TEXT_3 if is_hidden else T.TEXT_2))
        btn_eye.setIconSize(QSize(14, 14))
        btn_eye.setToolTip(tr("显示该群成员" if is_hidden else "隐藏该群成员"))
        btn_eye.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 5px; }"
            "QToolButton:hover { background: #F1F5F9; }"
        )
        btn_eye.clicked.connect(lambda _=False, k=key, h=is_hidden: self._toggle_group_visibility(k, h))
        vis_lay.addWidget(btn_eye)
        self._table.setCellWidget(row, self._COL_VIS, vis_cell)

        # 3: 行内成员快捷操作（+ 加入选区 / − 移除选区 / ◎ 选中成员）
        ops_cell = QWidget(self._table)
        ops_cell.setObjectName("agCell")
        ops_cell.setStyleSheet("QWidget#agCell { background: transparent; }")
        ops_lay = QHBoxLayout(ops_cell)
        ops_lay.setContentsMargins(2, 0, 2, 0)
        ops_lay.setSpacing(3)
        ops_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        btn_add = _mini_btn("+", "将当前选中的原子加入此群", ops_cell)
        btn_add.clicked.connect(lambda _=False, k=key: self._row_change(k, True))
        btn_sub = _mini_btn("−", "从此群移除当前选中的原子", ops_cell)
        btn_sub.clicked.connect(lambda _=False, k=key: self._row_change(k, False))
        btn_sel = _mini_btn("◎", "在三维画布中选中此群全部成员", ops_cell)
        btn_sel.clicked.connect(lambda _=False, k=key: self._row_select(k, True))
        ops_lay.addWidget(btn_add)
        ops_lay.addWidget(btn_sub)
        ops_lay.addWidget(btn_sel)
        self._table.setCellWidget(row, self._COL_OPS, ops_cell)

        # 4: 原子序号（1-based 压缩范围，可双击编辑）
        it_tags = QTableWidgetItem(format_tags(atoms))
        it_tags.setToolTip(tr("原子序号范围（从 1 开始，如 1-4, 7）"))
        self._table.setItem(row, self._COL_TAGS, it_tags)

        # 5 & 6: 原子数与电子数（只读）
        z_list = [lookup(self.editor._symbols[i])["z"] for i in atoms if 0 <= i < len(self.editor._symbols)]
        n_elec = (sum(z_list) - (charge or 0)) if (z_list and all(z_list)) else None
        it_cnt = QTableWidgetItem(str(len(atoms)))
        it_cnt.setFlags(it_cnt.flags() & ~Qt.ItemFlag.ItemIsEditable)
        it_cnt.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        it_cnt.setForeground(QColor(T.TEXT_2))
        self._table.setItem(row, self._COL_COUNT, it_cnt)

        it_elec = QTableWidgetItem("—" if n_elec is None else str(n_elec))
        it_elec.setFlags(it_elec.flags() & ~Qt.ItemFlag.ItemIsEditable)
        it_elec.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        it_elec.setForeground(QColor(T.TEXT_2))
        self._table.setItem(row, self._COL_ELEC, it_elec)

        # 7 & 8: 电荷与多重度（可双击直接输入）
        it_chg = QTableWidgetItem("" if charge is None else str(charge))
        it_chg.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, self._COL_CHARGE, it_chg)

        it_mult = QTableWidgetItem("" if mult is None else str(mult))
        it_mult.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, self._COL_MULT, it_mult)

        # 9: 用途下拉
        cb_kind = QComboBox(self._table)
        cb_kind.setFixedHeight(24)
        cb_kind.setStyleSheet(
            "QComboBox { background: transparent; border: 1px solid transparent; padding: 0 18px 0 4px; }"
            f"QComboBox:hover {{ border-color: {T.LINE}; background: {T.SURFACE}; }}"
        )
        for k_id, k_lbl in GROUP_KINDS.items():
            cb_kind.addItem(tr(k_lbl), k_id)
        cb_kind.setCurrentIndex(max(0, cb_kind.findData(kind_val)))
        cb_kind.currentIndexChanged.connect(
            lambda _i, k=key, cb=cb_kind: self._row_kind_changed(k, cb.currentData())
        )
        self._table.setCellWidget(row, self._COL_KIND, cb_kind)

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing_table:
            return
        row = item.row()
        col = item.column()
        if not (0 <= row < len(self._visible_keys)):
            return
        key = self._visible_keys[row]
        g = self.groups.get(key)
        if g is None:
            return
        text = item.text().strip()
        if col == self._COL_NAME:
            if not text or text == key:
                self.reload(key)
                return
            if text in self.groups:
                self.details.setText(tr("名称「{name}」已被使用。", name=text))
                self.reload(key)
                return
            new_groups = {text if k == key else k: v for k, v in self.groups.items()}
            if key in self.highlighted_groups:
                self.highlighted_groups.discard(key)
                self.highlighted_groups.add(text)
            self.editor._set_atom_groups(new_groups, tr("已重命名原子群"), text)
            return
        if col == self._COL_TAGS:
            try:
                atoms = parse_tags(text, len(self.editor._symbols)) if text else []
            except ValueError as exc:
                self.details.setText(str(exc))
                self.reload(key)
                return
            self.assign(key, dict(g, atoms=atoms, kind=g.get("kind", DEFAULT_KIND)), tr("已更新原子序号"))
            return
        if col == self._COL_CHARGE:
            try:
                val = int(text) if text else None
            except ValueError:
                self.details.setText(tr("片段电荷应为整数。"))
                self.reload(key)
                return
            self.assign(key, dict(g, charge=val, kind=g.get("kind", DEFAULT_KIND)), tr("已更新片段电荷"))
            return
        if col == self._COL_MULT:
            try:
                val = int(text) if text else None
                if val is not None and val < 1:
                    raise ValueError
            except ValueError:
                self.details.setText(tr("多重度应为正整数。"))
                self.reload(key)
                return
            self.assign(key, dict(g, mult=val, kind=g.get("kind", DEFAULT_KIND)), tr("已更新多重度"))

    def _row_kind_changed(self, key: str, kind_val: str) -> None:
        if self._syncing_table or key not in self.groups:
            return
        g = self.groups[key]
        if g.get("kind", DEFAULT_KIND) == kind_val:
            return
        self.assign(key, dict(g, kind=kind_val), tr("已修改原子群用途"))

    def _set_group_highlight(self, key: str, enabled: bool) -> None:
        if enabled:
            self.highlighted_groups.add(key)
        else:
            self.highlighted_groups.discard(key)
        if key == self.names.currentText():
            self.highlight.blockSignals(True)
            self.highlight.setChecked(enabled)
            self.highlight.blockSignals(False)
        self.editor._draw_selection()

    def _toggle_group_visibility(self, key: str, currently_hidden: bool) -> None:
        idx = self.names.findText(key)
        if idx >= 0:
            self.names.setCurrentIndex(idx)
        self.visibility(currently_hidden)
        self.reload(key)

    def _row_change(self, key: str, add: bool) -> None:
        idx = self.names.findText(key)
        if idx >= 0:
            self.names.setCurrentIndex(idx)
        self.change(add)

    def _row_select(self, key: str, on: bool) -> None:
        idx = self.names.findText(key)
        if idx >= 0:
            self.names.setCurrentIndex(idx)
        self.select(on)

    def refresh(self, *_) -> None:
        name = self.names.currentText()
        g = self.groups.get(name)
        has_group = g is not None
        has_rows = bool(self._visible_keys)
        self._table.setVisible(has_rows)
        self._empty_lbl.setVisible(not has_rows)

        for label, button in self.actions.items():
            button.setEnabled(has_group or label in ("新建群", "导入分组"))
        self._sync_menu_enabled()

        # 同步隐藏兼容控件
        self.kind.setCurrentIndex(self.kind.findData(g.get("kind", DEFAULT_KIND) if g else DEFAULT_KIND))
        self.highlight.blockSignals(True)
        self.highlight.setChecked(name in self.highlighted_groups)
        self.highlight.blockSignals(False)
        for field, key in ((self.charge, "charge"), (self.mult, "mult")):
            value = g.get(key) if g else None
            field.setText("" if value is None else str(value))
        self.tags.setText(format_tags(g["atoms"]) if g else "")
        if not self.groups:
            self.details.setText(tr("暂无原子群"))
        elif g:
            self.details.setText(tr("共 {n} 组 · 当前「{name}」含 {count} 原子", n=len(self.groups), name=name, count=len(g["atoms"])))
        else:
            self.details.setText(tr("共 {n} 组", n=len(self.groups)))

    def set_dock_visible(self, visible: bool) -> None:
        self._dock_visible = visible
        if self.highlighted_groups and not self.editor._closed:
            self.editor._draw_selection()

    def highlighted_indices(self) -> set[int]:
        if not (self._dock_visible or self.retain_highlight.isChecked()):
            return set()
        return {
            i for name in self.highlighted_groups
            for i in self.groups.get(name, {}).get("atoms", ())
        }

    def toggle_highlight(self, enabled: bool) -> None:
        name = self.names.currentText()
        if not name:
            return
        if enabled:
            self.highlighted_groups.add(name)
        else:
            self.highlighted_groups.discard(name)
        self.editor._draw_selection()
        if not self._syncing_table and name in self._visible_keys:
            row = self._visible_keys.index(name)
            cell = self._table.cellWidget(row, self._COL_HL)
            if cell is not None:
                chk = cell.findChild(QCheckBox)
                if chk is not None and chk.isChecked() != enabled:
                    chk.blockSignals(True)
                    chk.setChecked(enabled)
                    chk.blockSignals(False)

    def _name(self, current: str = "") -> str | None:
        default_name = current or tr("原子群 {n}", n=len(self.groups)+1)
        value, ok = QInputDialog.getText(self, tr("原子群名称"), tr("名称"), text=default_name)
        value = value.strip()
        if not ok or not value or value == current:
            return None
        if value in self.groups:
            self.details.setText(tr("名称已被使用。"))
            return None
        return value

    def create(self) -> None:
        name = self._name()
        if name:
            kind = self.filter_kind.currentData() or self.groups.get(
                self.names.currentText(), {}
            ).get("kind", DEFAULT_KIND)
            group = dict(atoms=sorted(set(self.editor._selected)), charge=None, mult=None, kind=kind)
            self.assign(name, group, tr("已新建原子群"))

    def rename(self) -> None:
        old = self.names.currentText()
        if not old:
            return
        name = self._name(old)
        if name:
            groups = {name if key == old else key: group for key, group in self.groups.items()}
            if old in self.highlighted_groups:
                self.highlighted_groups.remove(old)
                self.highlighted_groups.add(name)
            self.editor._set_atom_groups(groups, tr("已重命名原子群"), name)

    def remove(self) -> None:
        name = self.names.currentText()
        if not name:
            return
        groups = {key: group for key, group in self.groups.items() if key != name}
        self.highlighted_groups.discard(name)
        self.editor._set_atom_groups(groups, tr("已删除原子群"))

    def assign(self, name: str, group: dict, message: str) -> None:
        groups = self.groups.copy()
        if self.exclusive.isChecked():
            members = set(group["atoms"])
            for other, existing in self.groups.items():
                if other != name and existing.get("kind", DEFAULT_KIND) == group["kind"]:
                    groups[other] = dict(existing, atoms=sorted(set(existing["atoms"]) - members))
        groups[name] = group
        self.editor._set_atom_groups(groups, message, name)

    def apply(self) -> None:
        name = self.names.currentText()
        if not name:
            return
        try:
            atoms = parse_tags(self.tags.text(), len(self.editor._symbols)) if self.tags.text().strip() else []
            try:
                charge, mult = (int(f.text()) if f.text().strip() else None for f in (self.charge, self.mult))
            except ValueError as exc:
                raise ValueError(tr("片段电荷与多重度应为整数。")) from exc
            if mult is not None and mult < 1:
                raise ValueError(tr("多重度必须为正整数。"))
        except ValueError as exc:
            self.details.setText(str(exc))
            return
        self.assign(
            name,
            dict(atoms=atoms, charge=charge, mult=mult, kind=self.kind.currentData()),
            tr("已修改原子群"),
        )

    def change(self, add: bool) -> None:
        name = self.names.currentText()
        if not name:
            return
        group = self.groups[name]
        atoms = set(group["atoms"])
        selected = set(self.editor._selected)
        members = atoms | selected if add else atoms - selected
        self.assign(
            name,
            dict(group, atoms=sorted(members), kind=group.get("kind", DEFAULT_KIND)),
            tr("已更新原子群成员"),
        )

    def select(self, on: bool) -> None:
        name = self.names.currentText()
        if not name:
            return
        vc = self.editor
        members = set(self.groups[name]["atoms"])
        selected = set(vc._selected)
        vc._selected = sorted(selected | (members - vc._hidden) if on else selected - members)
        vc._draw_selection()
        vc._describe_selection()
        vc.canvas.native.setFocus()

    def visibility(self, show: bool) -> None:
        name = self.names.currentText()
        if not name:
            return
        vc = self.editor
        members = set(self.groups[name]["atoms"])
        vc._hidden = vc._hidden - members if show else vc._hidden | members
        vc._selected = [i for i in vc._selected if i not in vc._hidden]
        vc._rebuild()

    def export_groups(self) -> None:
        from display.save_guard import pick_output
        path, guard = pick_output(self, tr("导出原子群"), "", tr("原子群 (*.json)"))
        if path:
            dest = Path(path)
            data = {
                "symbols": list(self.editor._symbols),
                "groups": {
                    name: dict(g, atoms=[i + 1 for i in g["atoms"]])
                    for name, g in self.groups.items()
                },
            }
            result = export_json(dest, data, target=guard)
            self.details.setText(result.message)

    def import_groups(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("导入原子群"), "", tr("原子群 (*.json)"))
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if data["symbols"] != list(self.editor._symbols):
                raise ValueError(tr("元素或原子顺序与当前结构不同。"))
            loaded = {}
            for name, group in data["groups"].items():
                if not name.strip() or name != name.strip() or name in self.groups:
                    raise ValueError(tr("群名无效或已存在：{name}", name=name))
                tags = group["atoms"]
                if not isinstance(tags, list) or not all(type(i) is int for i in tags):
                    raise ValueError(tr("原子序号格式有误。"))
                charge, mult = group.get("charge"), group.get("mult")
                if (charge is not None and type(charge) is not int) or (
                    mult is not None and (type(mult) is not int or mult < 1)
                ):
                    raise ValueError(tr("片段电荷或多重度格式有误。"))
                kind = group.get("kind", DEFAULT_KIND)
                if not isinstance(kind, str) or kind not in GROUP_KINDS:
                    raise ValueError(tr("原子群用途无效。"))
                atoms = parse_tags(" ".join(map(str, tags)), len(self.editor._symbols))
                loaded[name] = dict(atoms=atoms, charge=charge, mult=mult, kind=kind)
            self.editor._set_atom_groups(
                {**self.groups, **loaded}, tr("已导入原子群"), next(iter(loaded), None)
            )
        except (ValueError, KeyError, AttributeError, TypeError, OSError) as exc:
            self.details.setText(tr("导入失败：{error}", error=str(exc)))
