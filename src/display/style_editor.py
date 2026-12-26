"""Document-specific element, selection, group and property styling."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import display_labels, settings
from core import display_style as ds
from core import ui_tokens as T
from core.elements import ELEMENTS
from core.i18n import attach_retranslator, tr
from core.spatial_groups import components, graph
from vendor.orcaview.molecule import SKELETON_PRESETS, display_color


def button(label, call, parent=None):
    widget = QPushButton(label, parent)
    widget.setAutoDefault(False)
    widget.clicked.connect(lambda _=False: call())
    return widget


def row(*widgets, space=6):
    lay = QHBoxLayout()
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(space)
    for item in widgets:
        if item is None:
            lay.addStretch()
        else:
            lay.addWidget(item, 1 if isinstance(item, QComboBox) else 0)
    return lay


def note():
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(True)
    w.setStyleSheet(f"color:{T.TEXT_3};font-size:12px;")
    return w


def swatch(widget, value):
    c = QColor(value)
    contrast = T.TEXT if c.lightnessF() > 0.56 else T.SURFACE
    widget.setStyleSheet(
        f"QPushButton {{background:{value}; color:{contrast};"
        f" border:1px solid {T.LINE_STRONG}; border-radius:7px;"
        " padding:2px 6px; font-weight:600;}"
        f"QPushButton:hover,QPushButton:focus{{border:2px solid {T.ACCENT};}}"
    )


def choose(parent, initial):
    pick = QColorDialog(QColor(initial), parent)
    pick.setOption(QColorDialog.DontUseNativeDialog)
    pick.setWindowTitle(tr("修改颜色"))
    if pick.exec() == QDialog.Accepted:
        return pick.selectedColor().name().upper()
    return None


def rgb_for(session, n):
    plan = session.canvas._display_plan
    if plan is not None:
        return ds.hex_color(plan.rgb[n])
    app = session.appearance()
    return ds.hex_color(
        display_color(
            session.symbols[n],
            app["scheme"],
            app.get("mono_color"),
            app.get("color_overrides"),
        )
    )


def _steps(opts, value):
    for i, entry in enumerate(opts):
        if entry[1] == value:
            return i
    return 0


class _Base(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent or session.host.window(), Qt.Tool)
        self.session = session
        self.layer = session.state
        self.nested = parent is not None
        self._anchor = self.layer.snapshot()
        self._loading = False
        self._ok = False
        self._recent = []
        self._batch = QTimer(self)
        self._batch.setSingleShot(True)
        self._batch.timeout.connect(self._refresh)
        self.setModal(False)
        self.setMinimumWidth(358)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 14, 14, 12)
        self.body.setSpacing(10)
        self.status = note()
        self.status.hide()
        self.finished.connect(self._finished)

    def _footer(self):
        self.body.addWidget(self.status)
        self.cancel_btn = button(tr("取消"), self.reject)
        self.apply_btn = button(tr("应用"), self.apply)
        self.done_btn = button(tr("确定"), self.accept)
        self.done_btn.setDefault(True)
        self.done_btn.setStyleSheet(
            f"background:{T.ACCENT};color:white;font-weight:600;"
        )
        self.body.addLayout(row(None, self.cancel_btn, self.apply_btn, self.done_btn))

    def message(self, text="", *, error=False):
        self.status.setStyleSheet(
            f"color:{T.DANGER_TEXT if error else T.TEXT_2};font-size:12px;"
        )
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def changed(self, *_, later=False):
        if self._loading:
            return
        if later:
            if not self._batch.isActive():
                self._batch.start(28)
        else:
            self._refresh()

    def _refresh(self):
        self._batch.stop()
        try:
            self.session.preview()
        except ValueError as exc:
            self.message(str(exc), error=True)
            return False
        return True

    def apply(self):
        if not self._refresh():
            return False
        if not self.nested:
            self.session.commit()
            if self._recent:
                settings.set(
                    "display_recent",
                    list(
                        dict.fromkeys(
                            self._recent
                            + list(settings.get("display_recent", []) or [])
                        )
                    )[:8],
                )
        self._anchor = self.layer.snapshot()
        self.message()
        return True

    def accept(self):
        if self.apply():
            self._ok = True
            super().accept()

    def _finished(self, *_):
        self._batch.stop()
        if not self._ok:
            if self.nested and self.session.valid():
                self.layer.data = self._anchor
                self.session.preview()
            elif not self.nested:
                self.session.cancel()


def fill_targets(box, session, target):
    kind, ids = target
    layer = session.state
    single = kind == "atom"
    items = []
    if single:
        idx = layer.indices(ids)[0]
        items.append(
            (tr("原子 {atom}", atom=f"{session.symbols[idx]} {idx + 1}"), target)
        )
    elif kind == "selection":
        items.append((tr("所选原子（{n}）", n=len(ids)), target))
    elif kind == "bond":
        i, j = layer.indices(ids)
        items.append((tr("当前键") + "  " + f"{i + 1}–{j + 1}", target))
    elif kind == "group":
        g = layer.by_key(ids[0])
        items.append((display_labels.title(g) + f" ({len(layer.members(g))})", target))
    if kind in ("atom", "selection"):
        elements = {layer.symbols[i] for i in layer.indices(ids)}
        members = tuple(k for k, s in zip(layer.ids, layer.symbols) if s in elements)
        if len(elements) == 1 and len(members) > len(ids):
            items.append(
                (
                    tr("同元素") + " · " + next(iter(elements)) + f" ({len(members)})",
                    ("selection", members),
                )
            )
        network = graph(len(layer.ids), session.bonds, session.orders)
        part = next(
            (
                p
                for p in components(range(len(layer.ids)), network)
                if set(layer.indices(ids)) <= set(p)
            ),
            (),
        )
        if len(ids) < len(part) < len(layer.ids):
            items.append(
                (
                    tr("所在分子") + f" ({len(part)})",
                    ("selection", tuple(layer.ids[i] for i in part)),
                )
            )
        fragments = (
            session.meta.get("fragment_final")
            or session.meta.get("fragment_input")
            or []
        )
        if len(fragments) == len(layer.ids) and ids:
            keys = {fragments[i] for i in layer.indices(ids)}
            if len(keys) == 1 and all(keys):
                number = next(iter(keys))
                group_ids = tuple(
                    uid for uid, v in zip(layer.ids, fragments) if v == number
                )
                if set(group_ids) != set(ids):
                    items.append(
                        (
                            tr("片段 {n}", n=number) + f" ({len(group_ids)})",
                            ("selection", group_ids),
                        )
                    )
        for g in layer.data["groups"]:
            members = layer.members(g)
            if set(ids) <= set(members):
                items.append(
                    (
                        display_labels.title(g) + f" ({len(members)})",
                        ("group", (g["uid"],)),
                    )
                )
    items.append((tr("当前结构") + f" ({len(layer.ids)})", ("structure", layer.ids)))
    with QSignalBlocker(box):
        box.clear()
        for name, item in items:
            box.addItem(name, item)
            box.setItemData(box.count() - 1, name, Qt.ToolTipRole)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(12)


class LocalEditor(_Base):
    def __init__(self, session, target, mode, parent=None):
        super().__init__(session, parent)
        self.mode = mode
        self._target = target
        self.resize(410, 220 if mode == "color" else 375)
        self.setWindowTitle(
            tr("修改颜色")
            if mode == "color"
            else tr("恢复所选显示")
            if mode == "reset"
            else tr("修改样式")
        )
        self.scope = QComboBox()
        self.start_target = target
        fill_targets(self.scope, session, target)
        self.scope.currentIndexChanged.connect(self._switch)
        self.body.addLayout(row(QLabel(tr("应用于")), self.scope))
        self.info = note()
        self.body.addWidget(self.info)
        if mode == "color":
            self._colors()
        elif mode == "style":
            self._style()
        else:
            self.layer.reset(target)
            self.changed()
        if mode != "style":
            self.body.addStretch()
        self._footer()
        self._load()
        attach_retranslator(self)

    def on_language_changed(self):
        if self.session.valid():
            i = self.scope.currentIndex()
            fill_targets(self.scope, self.session, self.start_target)
            with QSignalBlocker(self.scope):
                self.scope.setCurrentIndex(i)
            self.session.preview()
            self._load()

    def _switch(self, index):
        if index < 0:
            return
        # Do not carry a provisional colour over to a new scope.
        self.layer.data = deepcopy(self._anchor)
        kind, ids = self.scope.itemData(index)
        self._target = kind, tuple(ids)
        if self.mode == "reset":
            self.layer.reset(self._target)
        self._refresh()
        self._load()

    def _colors(self):
        swatches = QGridLayout()
        examples = [
            v
            for v in list(settings.get("display_recent", []) or [])
            if isinstance(v, str)
        ]
        examples.extend(T.DISPLAY_SWATCHES)
        self.tiles = []
        for i, c in enumerate(list(dict.fromkeys(examples))[:21]):
            if not ds.HEX.fullmatch(c):
                continue
            b = button("", lambda v=c: self._color(v))
            b.setFixedHeight(28)
            b.setMinimumWidth(26)
            b.setAccessibleName(c)
            b.setToolTip(c)
            swatch(b, c)
            swatches.addWidget(b, i // 7, i % 7)
            self.tiles.append(b)
        self.body.addLayout(swatches)
        self.custom = button(tr("自定义颜色…"), self._custom)
        self.body.addLayout(
            row(self.custom, button(tr("恢复继承"), lambda: self._color(None)))
        )

    def _style(self):
        self.fields = {}
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        box = QWidget()
        box.setLayout(self.form)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(box)
        self.body.addWidget(scroll, 1)
        self.resize(
            421, min(514, max(348, self.screen().availableGeometry().height() - 80))
        )

        def combo(field, title, values):
            w = QComboBox()
            for label, code in [(tr("继承"), None), *values]:
                w.addItem(label, code)
            w.activated.connect(lambda _i: self._patch({field: w.currentData()}))
            self.form.addRow(title, w)
            self.fields[field] = w

        self.atom_color = button("", self._custom)
        self.inherit_color = button(tr("恢复继承"), lambda: self._color(None))
        self.color_line = QWidget()
        self.color_line.setLayout(row(self.atom_color, self.inherit_color))
        self.form.addRow(tr("调整原子色"), self.color_line)
        combo(
            "style",
            tr("骨架样式"),
            [
                (tr("球棍"), "ball"),
                (tr("细棍"), "sticks"),
                (tr("空间填充"), "space"),
                (tr("仅球"), "spheres"),
                (tr("线框"), "wire"),
            ],
        )
        for code, title, lo, hi, step, unit in (
            ("scale", tr("原子大小"), 0.03, 6.0, 0.05, " ×"),
            ("radius", tr("键半径"), 0.005, 0.45, 0.005, " Å"),
            ("opacity", tr("不透明度"), 0.0, 100.0, 5.0, " %"),
        ):
            spin = QDoubleSpinBox()
            spin.setRange(lo - step, hi)
            spin.setDecimals(3 if code == "radius" else 2 if code == "scale" else 0)
            spin.setSingleStep(step)
            spin.setKeyboardTracking(False)
            spin.setSuffix(unit)
            spin.valueChanged.connect(lambda v, k=code, w=spin: self._numeric(k, w, v))
            self.fields[code] = spin
            self.form.addRow(title, spin)
        combo(
            "bond_mode",
            tr("键色"),
            [(tr("跟随两端原子"), "match"), (tr("统一颜色"), "uniform")],
        )
        self.bond_swatch = button(tr("选择颜色…"), self._choose_bond)
        self.form.addRow("", self.bond_swatch)
        combo("visible", tr("显示"), [(tr("显示"), True), (tr("隐藏"), False)])
        self.connect = QCheckBox(tr("仅球时保留连接"))
        self.connect.clicked.connect(lambda v: self._patch({"connect": v}))
        self.form.addRow("", self.connect)
        self.body.addWidget(
            button(
                tr("恢复所选显示"), lambda: self._patch({k: None for k in ds.FIELDS})
            )
        )

    def _numeric(self, k, w, value):
        val = None if value == w.minimum() else value / 100 if k == "opacity" else value
        self._patch({k: val})

    def _load(self):
        self._loading = True
        kind, ids = self._target
        data = self.layer.data
        self.scope.setToolTip(self.scope.currentText())
        if kind == "group":
            group = self.layer.by_key(ids[0])
            indices = self.layer.indices(self.layer.members(group))
            rules = [group["style"]]
        else:
            indices = self.layer.indices(ids)
            rules = (
                [data["atoms"].get(k, {}) for k in ids]
                if kind != "bond"
                else [data["bonds"].get(ds.edge(*ids), {})]
            )
        self._value = (
            rgb_for(self.session, indices[0])
            if indices
            else T.DISPLAY_PALETTES["soft"][0]
        )
        plan = self.session.canvas._display_plan
        if (kind == "atom" or kind == "selection" and len(indices) == 1) and indices:
            self.info.setText(
                tr("颜色来源")
                + " · "
                + (plan.origin[indices[0]] if plan else tr("元素"))
            )
        else:
            self.info.setText("")
        self.info.setVisible(bool(self.info.text()))
        if self.mode == "style":
            self.form.setRowVisible(self.color_line, kind != "bond")
            channels = {r.get("color") for r in rules}
            if kind != "bond" and len(channels) == 1 and None in channels and indices:
                channels = {rgb_for(self.session, i) for i in indices[:128]}
            if len(channels) > 1:
                self.atom_color.setStyleSheet("")
                self.atom_color.setText(tr("混合"))
            else:
                value = next(iter(channels), None) or self._value
                self.atom_color.setText(value)
                swatch(self.atom_color, value)
            for field, w in self.fields.items():
                self.form.setRowVisible(
                    w, kind != "bond" or field not in ("scale", "style")
                )
                values = {r.get(field) for r in rules} or {None}
                mixed = len(values) > 1
                value = None if mixed else next(iter(values))
                with QSignalBlocker(w):
                    if isinstance(w, QComboBox):
                        w.setItemText(0, tr("混合") if mixed else tr("继承"))
                        w.setCurrentIndex(
                            0 if value is None else max(0, w.findData(value))
                        )
                    else:
                        w.setSpecialValueText(tr("混合") if mixed else tr("继承"))
                        w.setValue(
                            w.minimum()
                            if value is None
                            else value * 100
                            if field == "opacity"
                            else value
                        )
            self.bond_swatch.setVisible(
                self.fields["bond_mode"].currentData() == "uniform"
            )
            self.connect.setChecked(all(r.get("connect") for r in rules))
            self.connect.setVisible(kind != "bond")
            if kind != "bond" and self.fields["style"].currentData() not in (
                "space",
                "spheres",
            ):
                self.connect.setVisible(False)
        self._loading = False

    def _patch(self, patch):
        if self._loading:
            return
        try:
            self.session.require()
            if "bond_mode" in patch:
                if patch["bond_mode"] == "uniform" and "bond_color" not in patch:
                    patch["bond_color"] = T.DISPLAY_DEFAULT_BOND
                elif patch["bond_mode"] != "uniform":
                    patch["bond_color"] = None
            self.layer.apply(self._target, patch)
            self.changed()
            self._load()
        except ValueError as exc:
            self.message(str(exc), error=True)

    def _choose_bond(self):
        value = choose(self, T.DISPLAY_DEFAULT_BOND)
        if value:
            self._patch({"bond_mode": "uniform", "bond_color": value})

    def _custom(self):
        value = choose(self, self._value)
        if value:
            self._color(value)

    def _color(self, value):
        if value:
            self._recent.insert(0, value)
        if self._target[0] == "bond":
            self._patch(
                {"bond_mode": "uniform" if value else None, "bond_color": value}
            )
        else:
            self._patch({"color": value})


def element_dialog(parent, callback):
    picker = QDialog(parent)
    picker.setWindowTitle(tr("元素周期表"))
    layout = QGridLayout(picker)
    length = (2, 8, 8, 18, 18, 32, 32)
    start = 1
    for n, count in enumerate(length):
        for offset in range(count):
            symbol = next(
                (k for k, v in ELEMENTS.items() if v["z"] == start + offset), None
            )
            if symbol is None:
                continue
            y, x = n, offset
            if count == 32:
                if 2 <= offset <= 15:
                    y = 8 + n - 5
                elif offset > 15:
                    x -= 14
            if count == 8 and x >= 2:
                x += 10
            if count == 2 and x:
                x = 17
            item = button(symbol, lambda k=symbol: (picker.accept(), callback(k)))
            item.setFixedSize(34, 30)
            item.setStyleSheet("padding:0px;")
            layout.addWidget(item, y, x)
        start += count
    picker.exec()


def edit_defaults(parent):
    palette = dict(settings.get("display_palette", {}) or {})

    def select(symbol):
        value = choose(parent, palette.get(symbol, ds.hex_color(display_color(symbol))))
        if value:
            palette[symbol] = value
            settings.set("display_palette", palette)

    element_dialog(parent, select)


class DisplayEditor(_Base):
    def __init__(self, session, target, page="element"):
        super().__init__(session)
        self.setWindowTitle(tr("显示设置"))
        self.resize(
            524, min(616, max(348, self.screen().availableGeometry().height() - 80))
        )
        from display.icons import make_skeleton_icon

        self.preset = QComboBox()
        for key, spec in SKELETON_PRESETS.items():
            self.preset.addItem(
                make_skeleton_icon(key, spec=spec), tr(spec["label"]), key
            )
            self.preset.setItemData(
                self.preset.count() - 1, tr(spec.get("tip", "")), Qt.ToolTipRole
            )
        self.preset.setMinimumContentsLength(8)
        self.preset.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.preset.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset.activated.connect(self._preset)
        self.undo = button("↶", lambda: self._undo(False))
        self.redo = button("↷", lambda: self._undo(True))
        for control, label in (
            (self.undo, tr("撤销显示修改")),
            (self.redo, tr("重做显示修改")),
        ):
            control.setFixedWidth(35)
            control.setToolTip(label)
            control.setAccessibleName(label)
        self.preset_label = QLabel(tr("骨架样式"))
        self.preset.currentIndexChanged.connect(self._preset_hint)
        self.body.addLayout(row(self.preset_label, self.preset, self.undo, self.redo))
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.body.addWidget(self.tabs, 1)
        self._loading = True
        self._pages = {}
        for tab, label in (
            ("element", tr("元素")),
            ("group", tr("分组")),
            ("property", tr("属性")),
            ("views", tr("视图")),
        ):
            page_host = QWidget()
            layout = QVBoxLayout(page_host)
            layout.setAlignment(Qt.AlignTop)
            layout.setContentsMargins(10, 10, 10, 8)
            layout.setSpacing(9)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.NoFrame)
            area.setWidget(page_host)
            self.tabs.addTab(area, label)
            self._pages[tab] = layout
        self._element_tab()
        from .group_panel import GroupPanel
        from .property_panel import PropertyPanel
        from .saved_views import ViewPanel

        self.groups = GroupPanel(self, self._pages["group"])
        self.properties = PropertyPanel(self, self._pages["property"])
        self.views = ViewPanel(self, self._pages["views"])
        self._footer()
        self.tabs.currentChanged.connect(self._tab)
        selected = page if page != "element" else self.layer.data["mode"]
        self.tabs.setCurrentIndex(list(self._pages).index(selected))
        if selected == "views":
            self.views.axes()
        self._loading = False
        self.sync_controls()
        attach_retranslator(self)

    def _element_tab(self):
        layout = self._pages["element"]
        self.scheme = QComboBox()
        for label, key in (
            (tr("跟随骨架"), ""),
            (tr("明亮（默认）"), "bright"),
            (tr("莫兰迪哑光"), "nature"),
            (tr("高对比"), "science"),
            (tr("柔光渐变"), "cylview"),
            (tr("经典 CPK"), "classic"),
        ):
            self.scheme.addItem(label, key)
        self.saved = QComboBox()
        self.saved.setMinimumContentsLength(7)
        self.saved.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.saved.activated.connect(self._saved_selected)
        self.palette_label = QLabel(tr("元素配色"))
        self.palette_row = row(self.palette_label, self.scheme, self.saved)
        layout.addLayout(self.palette_row)
        self.scheme.activated.connect(self._scheme)
        self.element_grid = QGridLayout()
        layout.addLayout(self.element_grid)
        self.element_buttons = {}
        counts = Counter(self.session.symbols)
        for i, (symbol, n) in enumerate(counts.most_common(12)):
            b = button(symbol, lambda s=symbol: self.element_color(s))
            b.setMinimumHeight(35)
            b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            b.setMinimumWidth(37)
            b.setToolTip(f"{symbol} × {n}")
            b.setContextMenuPolicy(Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(
                lambda pos, s=symbol: self._restore_element(s)
            )
            self.element_grid.addWidget(b, i // 6, i % 6)
            self.element_buttons[symbol] = b
        if len(counts) > 12:
            other = QPushButton(tr("更多"))
            menu = QMenu(other)
            for symbol, n in counts.most_common()[12:]:
                menu.addAction(
                    f"{symbol} × {n}", lambda _=False, s=symbol: self.element_color(s)
                )
            other.setMenu(menu)
            layout.addWidget(other)
        self.palette_actions = row(
            button(tr("元素周期表"), lambda: element_dialog(self, self.element_color)),
            button(tr("另存方案…"), self._save_palette),
            button(tr("恢复默认"), self._reset_palette),
        )
        layout.addLayout(self.palette_actions)
        self.bond_kind = QComboBox()
        self.bond_kind.addItem(tr("跟随骨架"), "")
        self.bond_kind.addItem(tr("跟随两端原子"), "match")
        self.bond_kind.addItem(tr("统一颜色"), "uniform")
        self.bond_kind.activated.connect(self._bond)
        self.bond_button = button(tr("修改颜色…"), self._set_bond)
        self.bond_row = row(QLabel(tr("键色")), self.bond_kind, self.bond_button)
        layout.addLayout(self.bond_row)
        self.default_button = button(tr("设为新文档默认配色"), self._set_defaults)
        layout.addWidget(self.default_button)
        self.defaults = button(tr("全局外观…"), self._defaults)
        layout.addWidget(self.defaults)
        layout.addStretch()

    def _preset_hint(self):
        self.preset.setToolTip(self.preset.currentText())
        width = (
            self.preset.fontMetrics().horizontalAdvance(self.preset.currentText()) + 76
        )
        self.preset_label.setVisible(
            self.width() - self.preset_label.sizeHint().width() - 120 >= width
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "views"):
            self._fit_rows()

    def _fit_rows(self):
        self._preset_hint()
        narrow = self.width() < 494
        direction = QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        for line in (
            self.palette_row,
            self.palette_actions,
            self.properties.actions,
            self.views.axis_bar,
        ):
            line.setDirection(direction)
        self.groups.button_row.setDirection(
            direction if self.session.refgroups else QBoxLayout.LeftToRight
        )
        self.groups.form.setRowWrapPolicy(
            QFormLayout.WrapAllRows if narrow else QFormLayout.WrapLongRows
        )
        self.groups.extra.setRowWrapPolicy(
            QFormLayout.WrapAllRows if narrow else QFormLayout.WrapLongRows
        )
        self.properties.form.setRowWrapPolicy(
            QFormLayout.WrapAllRows if narrow else QFormLayout.WrapLongRows
        )
        self.groups.palette_row.setDirection(direction)
        self.bond_row.setDirection(
            direction
            if narrow and not self.bond_button.isHidden()
            else QBoxLayout.LeftToRight
        )
        self.palette_label.setVisible(not narrow)
        self.scheme.setToolTip(self.scheme.currentText())
        self.saved.setToolTip(self.saved.currentText())

    def _defaults(self):
        if self.apply():
            self.close()
            self.session.host._open_appearance_dialog()

    def _set_defaults(self):
        if self.apply():
            settings.update(
                {
                    "display_palette": self.layer.palette(),
                    "display_scheme": self.layer.data["scheme"],
                }
            )
            self.message(tr("已设为新文档的默认配色。"))

    def _save_palette(self):
        name, valid = QInputDialog.getText(self, tr("另存方案…"), tr("名称"))
        if not valid or not name.strip():
            return
        saved = dict(settings.get("display_palettes", {}) or {})
        if name.strip() in saved:
            from PySide6.QtWidgets import QMessageBox

            if (
                QMessageBox.question(
                    self,
                    tr("另存方案…"),
                    tr("同名方案已存在，是否替换？"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
        saved[name.strip()] = {
            "palette": self.layer.palette(),
            "scheme": self.layer.data["scheme"],
        }
        settings.set("display_palettes", saved)
        self.sync_controls()

    def _saved_selected(self, index):
        key = self.saved.itemData(index)
        data = (settings.get("display_palettes", {}) or {}).get(key)
        if not data:
            return
        self.layer.data["palette_base"] = ds.empty(data.get("palette", {}))["palette"]
        self.layer.data["scheme"] = data.get("scheme", "")
        self.sync_controls()
        self.changed()

    def _bond(self, index):
        patch = self.layer.data["global_style"]
        mode = self.bond_kind.currentData()
        if mode:
            patch["bond_mode"] = mode
            if mode == "uniform":
                patch.setdefault("bond_color", T.DISPLAY_DEFAULT_BOND)
            else:
                patch.pop("bond_color", None)
        else:
            patch.pop("bond_mode", None)
            patch.pop("bond_color", None)
        self._palette_colors()
        self.changed()

    def _set_bond(self):
        style = self.layer.data["global_style"]
        value = choose(self, style.get("bond_color", T.DISPLAY_DEFAULT_BOND))
        if value:
            style.update(bond_color=value, bond_mode="uniform")
            self.sync_controls()
            self.changed()

    def _tab(self, index):
        if self._loading:
            return
        key = list(self._pages)[index]
        if key in ("element", "group"):
            self.layer.data["mode"] = key
        elif key == "views":
            self.views.axes()
        elif key == "property":
            if self.layer.data["property"]:
                self.layer.data["mode"] = "property"
            self.properties.refresh()
        self.sync_controls()
        self.changed()

    def _palette_colors(self):
        data = self.layer.data
        app = self.session.appearance()
        for symbol, b in self.element_buttons.items():
            base = display_color(
                symbol,
                data.get("scheme") or app["scheme"],
                app.get("mono_color"),
                app.get("color_overrides"),
            )
            swatch(b, self.layer.palette().get(symbol, ds.hex_color(base)))
        self.bond_button.setVisible(self.bond_kind.currentData() == "uniform")
        if hasattr(self, "views"):
            self._fit_rows()
        if self.bond_kind.currentData() == "uniform":
            swatch(
                self.bond_button,
                data["global_style"].get("bond_color", T.DISPLAY_DEFAULT_BOND),
            )

    def _preset(self, _=0):
        self.layer.data["preset"] = self.preset.currentData()
        self.changed()
        self._palette_colors()

    def _scheme(self, _=0):
        self.layer.data["scheme"] = self.scheme.currentData()
        self._palette_colors()
        self.changed()

    def element_color(self, symbol):
        current = self.layer.palette().get(symbol, ds.hex_color(display_color(symbol)))
        value = choose(self, current)
        if value:
            self._recent.insert(0, value)
            self.layer.data["palette"][symbol] = value
            self._palette_colors()
            self.changed()

    def _restore_element(self, symbol):
        self.layer.data["palette"].pop(symbol, None)
        self.layer.data["palette_base"].pop(symbol, None)
        self._palette_colors()
        self.changed()

    def _reset_palette(self):
        self.layer.data["palette"].clear()
        self.layer.data["palette_base"].clear()
        self.layer.data["scheme"] = ""
        self.sync_controls()
        self.changed()

    def _undo(self, redo):
        try:
            self.session.undo(redo)
            self.sync_controls()
        except ValueError as exc:
            self.message(str(exc), error=True)

    def sync_controls(self):
        self._loading = True
        try:
            app = self.session.appearance()
            data = self.layer.data
            self.preset.setCurrentIndex(max(0, self.preset.findData(app["preset"])))
            self.scheme.setCurrentIndex(max(0, self.scheme.findData(data["scheme"])))
            self.saved.clear()
            self.saved.addItem(tr("自定义配色"), "")
            for name in settings.get("display_palettes", {}) or {}:
                self.saved.addItem(name, name)
            self.bond_kind.setCurrentIndex(
                max(
                    0,
                    self.bond_kind.findData(data["global_style"].get("bond_mode", "")),
                )
            )
            self._palette_colors()
            self.groups.refresh()
            self.views.refresh()
        finally:
            self._loading = False

    def on_language_changed(self):
        for idx, label in enumerate((tr("元素"), tr("分组"), tr("属性"), tr("视图"))):
            self.tabs.setTabText(idx, label)
        self.groups.translate()
        self.properties.refresh()
        self.sync_controls()
        if self.session.valid():
            self.session.preview()

    def _finished(self, *args):
        self.views.stop_batch()
        self.groups.cancel()
        self.properties.cancel()
        super()._finished(*args)
