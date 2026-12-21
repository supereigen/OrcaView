"""Real editor operations and placement choices shared by all toolbar layouts."""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
import math

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QToolButton, QVBoxLayout, QWidget,
)

from core import settings, ui_tokens as T
from core.elements import ELEMENTS, category
from core.i18n import attach_retranslator, tr
from display.editor_toolbar import preferences
from display.ui_kit import PrimaryButton, SecondaryButton, draw_line_icon
from . import chemistry, fragment_attach as fa, fragment_catalog
from .fragment_library import FragmentLibrary
from .editor_labels import element_name, fragment_name, shape_name
from .icons import make_icon


def group_titles():
    return {"element": tr("元素"), "ring": tr("片段"), "bond_len": tr("键长与键级"),
            "order": tr("指定键级"), "bond_angle": tr("键角"), "dihedral": tr("二面角"),
            "rotate": tr("选择"), "gimbal": tr("三维变换"), "add_h": tr("氢原子"),
            "optimize": tr("几何优化"), "delete_item": tr("删除"), "more": tr("更多")}


DEFAULTS = {
    "element": ("C", "N", "O", "H", "F", "Cl", "S", "P"),
    "ring": ("苯|c1ccccc1#0", "甲基|C#0", "羟基|O#0", "氨基|N#0", "环己烷|C1CCCCC1#0",
             "羧基|C(=O)O#0", "吡啶|n1ccccc1#3", "三氟甲基|C(F)(F)F#0"),
    "bond_len": ("bond_len", "order:1", "order:2", "order:3", "order:15", "order:0"),
    "order": ("order:1", "order:2", "order:3", "order:15", "order:0.5", "order:0"),
    "bond_angle": ("bond_angle", "angle:90", "angle:109.47", "angle:120"),
    "dihedral": ("dihedral", "torsion:0", "torsion:60", "torsion:120", "torsion:180", "torsion:-60"),
    "rotate": ("rotate", "box", "lasso", "all", "invert", "connected"),
    "gimbal": ("gimbal", "precise", "fit", "freeze_sel"),
    "add_h": ("hydrogen", "add_h", "clean_h", "remove_h"),
    "optimize": ("optimize", "clean_h", "freeze_sel", "unfreeze"),
    "delete_item": ("delete_item", "delete_bond", "remove_h", "branch"),
    "more": ("import_smiles", "chirality", "center_el", "center_frag", "fuse_sel", "freeze_sel", "undo", "redo"),
}
ORDERS = {"1": 1, "2": 2, "3": 3, "15": 15, "0.5": .5, "0": 0}
SHORTCUTS = {"box": "rotate", "lasso": "rotate", "clean_h": "add_h"}
ELEMENT_MEMORY = "editor_element_fragments"
HISTORY = "editor_recent_items"
RECENT_SLOTS = tuple(f"@recent:{n}" for n in range(1, 9))


def recent_title(n):
    return {1: tr("上次"), 2: tr("上上次")}.get(n, tr("最近第 {n} 项", n=n))


def recent_items(group):
    data = settings.get(HISTORY, {})
    items = data.get(group) if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, list) and len(item) == 2
            and isinstance(item[0], str)]


def remember(group, key, value=None, **extra):
    """Commit a distinct tool/value pair, keeping the history independent of settings drafts."""
    data = settings.get(HISTORY, {})
    history = dict(data) if isinstance(data, dict) else {}
    entry = [key, list(value) if isinstance(value, tuple) else value]
    others = [item for item in recent_items(group) if item != entry]
    history[group] = [entry, *others[:63 if group == "element" else 15]]
    settings.update({HISTORY: history, **extra})


def recent_elements():
    return [(sym, key) for sym, key in recent_items("element")
            if sym in ELEMENTS and key in element_choices(sym)]



def group_for(name):
    return name if name in DEFAULTS else SHORTCUTS.get(name, "more")


def action_titles():
    titles = {**group_titles(), "rotate": tr("点选"), "box": tr("框选"), "lasso": tr("套索"),
              "all": tr("全选"), "invert": tr("反选"), "connected": tr("选中分子"),
              "add_h": tr("补氢"), "clean_h": tr("优化氢"), "remove_h": tr("删氢"),
              "hydrogen": tr("增加新的氢"), "delete_item": tr("删原子"), "delete_bond": tr("删键"),
              "branch": tr("删分支"), "unfreeze": tr("解冻"), "freeze_sel": tr("冻结/解冻"),
              "center_el": tr("中心放原子"), "center_frag": tr("中心放片段"), "fuse_sel": tr("并环合并"),
              "import_smiles": tr("导入"), "chirality": tr("手性"), "gimbal": tr("万向节"),
              "precise": tr("精确变换"), "fit": tr("适应窗口"), "optimize": tr("优化"),
              "undo": tr("撤销"), "redo": tr("重做"), "custom": tr("自定义键级"),
              "bond_len": tr("键长"), "hide": tr("隐藏选区"), "show": tr("显示全部"),
              "order:0": tr("断键"), "order:1": tr("单键"), "order:2": tr("双键"),
              "order:3": tr("三键"), "order:15": tr("芳香"), "order:0.5": tr("半键")}
    for group, values in (("angle", ("60", "90", "109.47", "120")),
                          ("torsion", ("0", "30", "60", "90", "120", "180", "-60", "-120"))):
        titles.update({f"{group}:{value}": value + "°" for value in values})
    return {k: v for k, v in titles.items() if k not in ("element", "ring", "more", "order")}


def candidates(group, lib, *, saved=None):
    if group == "element":
        return {sym: sym + "   " + element_name(sym) for sym in ELEMENTS}
    if group == "ring":
        entries = lib.all_entries()
        if saved is not None:
            keys = saved.get(group)
            favorites = keys if isinstance(keys, list) else []
            if any(slot in RECENT_SLOTS for slot in favorites):
                favorites = [*favorites, *(k for k, _ in recent_items(group))]
            entries = (e for e in entries if not e.custom or e.key in favorites)
        return {e.key: fragment_name(e) for e in entries if not e.custom or usable_custom(e, lib)}
    titles = action_titles()
    return {k: titles[k] for k in dict.fromkeys((*DEFAULTS[group], *titles))}


def favorite_keys(group, saved, catalog):
    keys = saved.get(group) if isinstance(saved, dict) else None
    if not isinstance(keys, (list, tuple)) or len(keys) not in (4, 6, 8):
        keys = DEFAULTS[group]
    valid = [k for k in keys if isinstance(k, str) and (k in catalog or k in RECENT_SLOTS)]
    fallback = [k for k in DEFAULTS[group] if k in catalog]
    return list(dict.fromkeys([*valid, *fallback, *catalog]))[:len(keys)]


def element_choices(symbol):
    return tuple(dict.fromkeys((*chemistry.element_fragments(symbol),
                                *chemistry.advanced_vsepr_fragments(symbol))))


def element_default(symbol, memory=None):
    if memory is None:
        memory = settings.get(ELEMENT_MEMORY, {})
    saved = memory.get(symbol) if isinstance(memory, dict) else None
    options = element_choices(symbol)
    if saved in options:
        return saved
    default = chemistry.default_fragment(symbol)
    return default if default in options else options[0]


def remember_element(symbol, key):
    if symbol not in ELEMENTS or key not in element_choices(symbol):
        return
    memory = settings.get(ELEMENT_MEMORY, {})
    by_element = {**(memory if isinstance(memory, dict) else {}), symbol: key}
    remember("element", symbol, key, **{ELEMENT_MEMORY: by_element})


def site_options(st):
    """Canonical zero-based JSON. Never accept parse_site's fallback as a requested site."""
    values = []
    for i in fa.site_candidates(st):
        values.append([i, None])
        hydrogens = [j for j in st.neighbors(i) if st.symbol(j) == "H"]
        if len(hydrogens) > 1:
            values.extend([i, j] for j in hydrogens)
    values.extend(["ring", k] for k in range(len(fa.planar_rings(st))))
    return values


def verified_site(st, raw, options):
    if type(raw) is int:
        raw = [raw, None]
    if not isinstance(raw, (tuple, list)) or len(raw) != 2:
        return None
    i, h = raw
    if not (type(i) is int or i == "ring") or not (h is None or type(h) is int):
        return None
    value = list(raw)
    if value not in options:
        # The full picker can identify even the only H on an atom by index.
        if (type(i) is not int or h is None or [i, None] not in options
                or h not in st.neighbors(i) or st.symbol(h) != "H"):
            return None
    return value if fa.site_to_json(fa.parse_site(st, value)) == value else None


def usable_custom(entry, lib):
    try:
        st = lib.structure(entry.key)
        options = site_options(st)
        return bool(options) and site_default(entry, st, options) is not None
    except (ValueError, TypeError, IndexError, KeyError):
        return False


def site_default(entry, st, options):
    from .fragment_picker import remembered_site
    raw = entry.site
    if raw is None and options:
        raw = fa.site_to_json(fa.parse_site(st, None))
    default = verified_site(st, raw, options)
    remembered = verified_site(st, remembered_site(entry.key, default), options)
    return remembered or default


def action_icon(key):
    prefix = key.partition(":")[0]
    name = {"rotate": "select_click", "box": "select_box", "lasso": "select_lasso",
            "all": "select_box", "connected": "fragment_ring", "invert": "select_lasso",
            "order": "bond_order", "custom": "bond_order", "angle": "bond_angle",
            "torsion": "dihedral", "hydrogen": "element_h", "remove_h": "element_h",
            "hide": "hide_atoms", "show": "unhide_atoms", "import_smiles": "import_2d",
            "branch": "delete_item", "delete_bond": "delete_item", "precise": "gimbal",
            "center_el": "add_atom", "center_frag": "fragment_ring", "fuse_sel": "fragment_ring",
            "freeze_sel": "select_box", "unfreeze": "select_box"}.get(prefix, prefix)
    return draw_line_icon("reset_view", 20) if name == "fit" else make_icon(name, 22)


def pair_for(vc):
    ids = vc.measure_picks if vc.measure_mode == "bond" else vc._selected
    return list(ids) if len(ids) == 2 else []


def enabled(vc, key):
    btn = vc._builder.tools.get(key)
    if btn is not None:
        return btn.isEnabled()
    if key.partition(":")[0] in ("order", "custom"):
        return bool(pair_for(vc))
    if key.startswith(("angle:", "torsion:")):
        mode, n = ("angle", 3) if key.startswith("angle:") else ("dihedral", 4)
        return len(vc.measure_picks if vc.measure_mode == mode else vc._selected) == n
    if key in ("branch", "connected", "hide", "unfreeze"):
        return bool(vc._selected)
    if key == "hydrogen":
        return vc.struct.n_atoms > 0
    if key == "remove_h":
        return any(a.symbol == "H" for a in vc.struct.atoms)
    if key == "show":
        return bool(vc._hidden)
    if key in ("precise", "fit", "all", "invert", "delete_bond"):
        return vc.struct.n_atoms >= (2 if key == "delete_bond" else 1)
    return True


def invoke(vc, key):
    """Dispatch through live buttons or the same edit methods as the native context menu."""
    if not enabled(vc, key):
        return
    button = vc._builder.tools.get(key)
    if key == "add_h":
        vc._run_add_hydrogens()
    elif key == "hydrogen":
        vc._start_atom_tool("new_h")
    elif button is not None:
        button.click()
    elif key == "custom":
        vc._prompt_custom_bond_order(*pair_for(vc))
    elif key.startswith("order:"):
        i, j = pair_for(vc)
        order = ORDERS[key.partition(":")[2]]
        if vc.measure_mode == "bond":
            vc.measure_panel()._apply_bond_order(order)
        elif not order:
            vc._mutate(tr("断键"), lambda: vc.struct.remove_bond(i, j), keep_selection=True)
        else:
            vc._mutate(tr("改键级"), lambda: vc.struct.set_bond_order(i, j, order), keep_selection=True)
    elif key.startswith(("angle:", "torsion:")):
        mode = "angle" if key.startswith("angle:") else "dihedral"
        if vc.measure_mode != mode:
            vc._builder_measure(mode, force_open=True)
        panel = vc.measure_panel()
        if panel.target.isEnabled():
            panel.target.setValue(float(key.partition(":")[2]))
            panel._update_measurement()
    else:
        actions = {
            "all": vc._select_all, "invert": vc._invert_selection, "connected": vc._select_connected_molecules,
            "remove_h": vc._remove_hydrogens, "precise": vc._gimbal_dialog, "fit": vc._fit_camera,
            "hide": vc._hide_selected, "show": vc._unhide_all, "unfreeze": vc._unfreeze_selected,
            "branch": lambda: vc._mutate(tr("删除分支"), vc._delete_branch),
            "delete_bond": lambda: vc._start_atom_tool("delete_bond"),
        }
        actions[key]()


def choose_element(vc, symbol, key, *, explicit=True):
    if symbol not in ELEMENTS or key not in element_choices(symbol):
        return
    if explicit:
        remember_element(symbol, key)
    else:
        remember("element", symbol, key)
    if vc._active_element != symbol and category(symbol) == "transition":
        vc._placement_fill = "guides"
    vc._active_element = symbol
    vc._active_fragment = key
    vc._enter_place_mode("element")


def show_more_menu(palette):
    vc = palette.owner
    menu = QMenu(palette)
    menu.setAttribute(Qt.WA_DeleteOnClose)
    titles = action_titles()
    for key, btn in palette.tools.items():
        if btn.isHidden() and key in titles:
            item = menu.addAction(btn.icon() if not btn.icon().isNull() else action_icon(key), titles[key])
            item.setEnabled(btn.isEnabled())
            item.triggered.connect(lambda checked=False, k=key: invoke(vc, k))
    if menu.actions():
        menu.addSeparator()
    sub = menu.addMenu(tr("指定键级"))
    for key in [*DEFAULTS["order"], "custom"]:
        item = sub.addAction(titles[key])
        item.setEnabled(enabled(vc, key))
        item.triggered.connect(lambda checked=False, k=key: invoke(vc, k))
    for key in ("remove_h", "delete_bond", "connected", "hide", "show"):
        item = menu.addAction(titles[key])
        item.setEnabled(enabled(vc, key))
        item.triggered.connect(lambda checked=False, k=key: invoke(vc, k))
    menu.addSeparator()
    menu.addAction(tr("当前布局归位"), palette.reset_position)
    menu.popup(palette.more.mapToGlobal(palette.more.rect().bottomLeft()))


@dataclass
class Choice:
    key: object
    title: str
    icon: QIcon
    active: bool = True
    value: object = None
    recent: int = 0


def shortcut_fragments(symbol, lib, overrides=None):
    """An empty override hides defaults. Keys retain the exact library entry."""
    if overrides is None:
        overrides = preferences()["quick_fragments"]
    keys = overrides.get(symbol)
    if not isinstance(keys, list):
        keys = [e.key for e in fragment_catalog.ELEMENT_GROUPS.get(symbol, ())]
    for key in dict.fromkeys(k for k in keys if isinstance(k, str)):
        entry = lib.entry(key)
        if entry is not None and (not entry.custom or usable_custom(entry, lib)):
            yield entry


def select_shortcut_fragment(vc, key, anchor):
    lib = FragmentLibrary()
    entry = lib.entry(key)
    if entry is None or (entry.custom and not usable_custom(entry, lib)):
        vc._status(tr("片段已不可用，请重新选择。"))
        return
    st = lib.structure(key)
    site = site_default(entry, st, site_options(st))
    if site is None:
        vc._status(tr("连接位点已失效，请在片段库中重新选择。"))
        return
    commit(vc, "ring", key, site, anchor)


def entry_icon(entry, lib):
    from .fragment_icons import group_icon
    from .fragment_picker import library_icon
    if not entry.custom and any(entry.key == e.key for group in fragment_catalog.ELEMENT_GROUPS.values()
                                for e in group):
        return group_icon(entry.en)
    return library_icon(entry, lib, QSize(68, 46))


def _recent_choices(group, catalog, lib):
    if group == "element":
        return recent_elements()
    result = []
    for key, value in recent_items(group):
        if key not in catalog:
            continue
        if group == "ring":
            st = lib.structure(key)
            value = verified_site(st, value, site_options(st))
            if value is None:
                continue
        result.append((key, value))
        if len(result) == len(RECENT_SLOTS):
            break
    return result


def main_choices(vc, group, lib):
    from .fragment_icons import fragment_icon

    saved = vc._builder.config["favorites"]
    catalog = candidates(group, lib, saved=saved)
    keys = favorite_keys(group, saved, catalog)
    recent = _recent_choices(group, catalog, lib) if set(keys).intersection(RECENT_SLOTS) else []
    out = []
    for slot in keys:
        key, value, rank = slot, None, 0
        if slot in RECENT_SLOTS:
            rank = RECENT_SLOTS.index(slot) + 1
            if rank > len(recent):
                out.append(Choice(None, recent_title(rank), draw_line_icon("history", 20), False))
                continue
            key, value = recent[rank - 1]
        if group == "element":
            value = value or element_default(key)
            item = Choice(key, key, fragment_icon(key, value), value=value)
        elif group == "ring":
            entry = lib.entry(key)
            item = Choice(key, fragment_name(entry), entry_icon(entry, lib), value=value)
        else:
            item = Choice(key, catalog[key], action_icon(key), enabled(vc, key))
        item.recent = rank
        out.append(item)
    return out


def shortcut_choices(symbol, lib):
    """Use the shortcut picker's order, including explicit empty fragment lists."""
    from .element_bar import shortcut_shapes
    from .fragment_icons import fragment_icon

    choices = [Choice(key, shape_name(key), fragment_icon(symbol, key))
               for key in shortcut_shapes(symbol)]
    for entry in shortcut_fragments(symbol, lib):
        if len(choices) >= 10:
            # Avoid colliding targets on long user-configured lists.
            choices[9:] = [Choice(("more", symbol), tr("更多片段"), draw_line_icon("more", 20))]
            break
        choices.append(Choice(("fragment", entry.key), fragment_name(entry), entry_icon(entry, lib)))
    return choices


def detail_choices(group, key, lib, preferred=None):
    from .fragment_icons import fragment_icon
    from .fragment_picker import render_fragment_icon, site_caption
    from .site_symmetry import chair_hydrogen_labels, representative_sites

    if group == "element":
        default = preferred if preferred in element_choices(key) else element_default(key)
        opts = list(chemistry.element_fragments(key))
        if default not in opts:
            opts.append(default)
        result = [Choice(f, shape_name(f), fragment_icon(key, f)) for f in opts]
        extras = list(shortcut_fragments(key, lib))
        # Keep the 25-degree sectors distinct. A long custom list opens the
        # same scrollable picker as a double-click on the element shortcut.
        count = max(0, 11 - len(result))
        for entry in extras[:count]:
            result.append(Choice(("fragment", entry.key), fragment_name(entry), entry_icon(entry, lib)))
        if len(extras) > count:
            result.append(Choice(("more", key), tr("更多片段"), draw_line_icon("more", 20)))
        return default, result
    if group != "ring":
        return None, []
    entry = lib.entry(key)
    if entry is None:
        return None, []
    st = lib.structure(key)
    all_options = site_options(st)
    default = (verified_site(st, preferred, all_options) if preferred is not None
               else site_default(entry, st, all_options))
    if default is None:
        return None, []
    if default not in all_options:
        all_options[all_options.index([default[0], None])] = default
    opts = representative_sites(st, all_options, default)
    labels = chair_hydrogen_labels(st)
    if len(opts) > 9 or len(opts) < len(all_options):
        all_sites = opts
        atoms = [v for v in all_sites if v[1] is None or v[0] == "ring"]
        opts = []
        for v in [default, *atoms, *all_sites]:
            if v not in opts and len(opts) < 8:
                opts.append(v)
        opts.append("picker")
    result = []
    for site in opts:
        if site == "picker":
            result.append(Choice(site, tr("全部位点"), draw_line_icon("more", 22)))
            continue
        label = site_caption(st, site)
        marked = site
        if labels and site[0] != "ring":
            h = fa.resolve_hydrogen(st, fa.FragmentSite(*site))
            marked = [site[0], h]
            direction = tr("轴向") if labels[h] == "axial" else tr("平伏向")
            label = f"{direction} H{h + 1}"
        elif site[0] != "ring" and site[1] is not None:
            label += f"–H{site[1] + 1}"
        result.append(Choice(site, label, render_fragment_icon(st, marked, QSize(58, 44), mark_site=True)))
    return default, result


def commit(vc, group, key, value, anchor):
    if group == "element":
        if isinstance(value, tuple) and value[0] == "fragment":
            select_shortcut_fragment(vc, value[1], anchor)
        elif isinstance(value, tuple) and value[0] == "more":
            from .element_bar import open_shape_picker
            open_shape_picker(vc, key, element_default(key), vc._preview_btn)
        else:
            choose_element(vc, key, value)
    elif group == "ring":
        from .fragment_picker import _remember_site, _push_recent
        lib = FragmentLibrary()
        entry = lib.entry(key)
        if entry is None or (entry.custom and not usable_custom(entry, lib)):
            vc._status(tr("片段已不可用，请重新选择。"))
            return
        if value == "picker":
            vc._fragment_dialog(anchor, entry_key=key)
            return
        st = lib.structure(key)
        options = site_options(st)
        site = verified_site(st, value, options)
        if site is None:
            vc._status(tr("连接位点已失效，请在片段库中重新选择。"))
            return
        _remember_site(key, site, verified_site(st, entry.site, options))
        _push_recent(key, site)
        vc._active_ring_key = key
        vc._select_fragment_template(entry.name, key if entry.custom else entry.smiles, anchor, site)
    elif enabled(vc, key):
        invoke(vc, key)
        remember(group, key)


class WheelPreferences(QDialog):
    """An isolated draft. The enclosing settings dialog owns persistence."""

    def __init__(self, saved, parent=None):
        super().__init__(parent)
        self.lib = FragmentLibrary()
        self.saved = deepcopy(saved) if isinstance(saved, dict) else {}
        self.setWindowTitle(tr("轮盘常用项"))
        self.resize(644, 472)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 18, 18, 16)
        box.setSpacing(12)
        top = QHBoxLayout()
        self.groups = QComboBox(self)
        for group, title in group_titles().items():
            self.groups.addItem(title, group)
        self.count = QComboBox(self)
        for n in (4, 6, 8):
            self.count.addItem(tr("{n} 个方向", n=n), n)
        self.reset = SecondaryButton(tr("重置当前组"), self)
        top.addWidget(self.groups, 1)
        top.addWidget(self.count)
        top.addWidget(self.reset)
        box.addLayout(top)
        hint = QLabel(tr("先选择方向，再点选右侧候选。已在轮盘中的项目会与所选方向交换。"), self)
        hint.setWordWrap(True)
        box.addWidget(hint)
        body = QHBoxLayout()
        self.face = QWidget(self)
        self.face.setFixedSize(316, 316)
        self.face.setStyleSheet(
            f"QToolButton {{background:{T.SURFACE};color:{T.TEXT};border:1px solid {T.LINE};border-radius:10px;padding:2px;}}"
            f"QToolButton:checked {{background:{T.ACCENT_SOFT};color:{T.ACCENT};border:2px solid {T.ACCENT};}}")
        self.center = QLabel(self.face)
        self.center.setGeometry(105, 132, 106, 52)
        self.center.setAlignment(Qt.AlignCenter)
        self.center.setWordWrap(True)
        self.slots = []
        for i in range(8):
            slot = QToolButton(self.face)
            slot.setFixedSize(76, 64)
            slot.setIconSize(QSize(46, 30))
            slot.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            slot.setCheckable(True)
            slot.clicked.connect(lambda checked, k=i: self.select(k))
            self.slots.append(slot)
        body.addWidget(self.face)
        choices = QVBoxLayout()
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(tr("搜索候选项"))
        self.search.setClearButtonEnabled(True)
        choices.addWidget(self.search)
        self.automatic = QComboBox(self)
        self.automatic.addItem(tr("自动更新为最近使用项…"), None)
        for rank, key in enumerate(RECENT_SLOTS, 1):
            self.automatic.addItem(recent_title(rank), key)
        self.automatic.setAccessibleName(tr("最近使用"))
        self.automatic.activated.connect(self._automatic_slot)
        choices.addWidget(self.automatic)
        self.list = QListWidget(self)
        self.list.setIconSize(QSize(42, 28))
        self.list.setSpacing(2)
        choices.addWidget(self.list)
        body.addLayout(choices, 1)
        box.addLayout(body, 1)
        bottom = QHBoxLayout()
        bottom.addStretch()
        cancel = SecondaryButton(tr("取消"), self)
        apply = PrimaryButton(tr("应用"), self)
        bottom.addWidget(cancel)
        bottom.addWidget(apply)
        box.addLayout(bottom)
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        self.groups.currentIndexChanged.connect(self.load_group)
        self.count.currentIndexChanged.connect(self.resize_group)
        self.reset.clicked.connect(self.reset_group)
        self.search.textChanged.connect(self._filter)
        self.list.itemClicked.connect(self._pick)
        self.list.itemActivated.connect(self._pick)
        self.load_group()
        attach_retranslator(self)

    def on_language_changed(self):
        for i in range(self.count.count()):
            self.count.setItemText(i, tr("{n} 个方向", n=self.count.itemData(i)))
        for i in range(1, self.automatic.count()):
            self.automatic.setItemText(i, recent_title(i))
        self.catalog = candidates(self.group, self.lib)
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setText(self.catalog[item.data(Qt.UserRole)])
        self.center.setText(self.groups.currentText())
        self.select(self.index)
        self._filter(self.search.text())

    def value(self):
        return deepcopy(self.saved)

    def load_group(self):
        from .fragment_icons import fragment_icon

        self.group = self.groups.currentData()
        self.catalog = candidates(self.group, self.lib)
        self.keys = favorite_keys(self.group, self.saved, self.catalog)
        self.count.blockSignals(True)
        self.count.setCurrentIndex(self.count.findData(len(self.keys)))
        self.count.blockSignals(False)
        self.center.setText(self.groups.currentText())
        self.search.clear()
        self.list.clear()
        self.icons = {key: draw_line_icon("history", 22) for key in RECENT_SLOTS}
        memory = settings.get(ELEMENT_MEMORY, {}) if self.group == "element" else {}
        for key, title in self.catalog.items():
            if self.group == "ring":
                icon = entry_icon(self.lib.entry(key), self.lib)
            elif self.group == "element":
                icon = fragment_icon(key, element_default(key, memory))
            else:
                icon = action_icon(key)
            self.icons[key] = icon
            item = QListWidgetItem(icon, title)
            item.setData(Qt.UserRole, key)
            self.list.addItem(item)
        self.select(0)

    def _filter(self, text):
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(text.strip().lower() not in item.text().lower())

    def select(self, index):
        self.index = index
        for i, btn in enumerate(self.slots):
            btn.setVisible(i < len(self.keys))
            if i >= len(self.keys):
                continue
            key = self.keys[i]
            angle = i * math.tau / len(self.keys)
            btn.move(round(120 + 118 * math.sin(angle)), round(126 - 118 * math.cos(angle)))
            btn.setChecked(i == index)
            btn.setIcon(self.icons[key])
            title = (recent_title(RECENT_SLOTS.index(key) + 1)
                     if key in RECENT_SLOTS else self.catalog[key])
            btn.setToolTip(title)
            btn.setAccessibleName(title)
            caption = key if self.group == "element" and key in ELEMENTS else title
            btn.setText(btn.fontMetrics().elidedText(caption, Qt.ElideRight, 66))

    def _pick(self, item):
        self._assign(item.data(Qt.UserRole))

    def _automatic_slot(self, index):
        key = self.automatic.itemData(index)
        if key:
            self._assign(key)
        self.automatic.setCurrentIndex(0)

    def _assign(self, key):
        if key in self.keys:
            self.keys[self.keys.index(key)] = self.keys[self.index]
        self.keys[self.index] = key
        self.saved[self.group] = list(self.keys)
        self.select(self.index)

    def resize_group(self):
        n = self.count.currentData()
        self.keys = list(dict.fromkeys([*self.keys, *DEFAULTS[self.group], *self.catalog]))[:n]
        self.saved[self.group] = list(self.keys)
        self.select(min(self.index, n - 1))

    def reset_group(self):
        self.saved.pop(self.group, None)
        self.load_group()
