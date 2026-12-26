"""Document-local presentation only. Atom identities and chemical indices are distinct."""

from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
from uuid import uuid4

import numpy as np

from .display_labels import generated, title
from .elements import ELEMENTS, lookup
from .i18n import get_language, tr
from .ui_tokens import DISPLAY_PALETTES as PALETTES

FIELDS = {
    "color",
    "bond_color",
    "bond_mode",
    "radius",
    "style",
    "scale",
    "opacity",
    "visible",
    "connect",
}
STYLES = ("ball", "sticks", "space", "spheres", "wire")
GROUP_TYPES = (
    "custom",
    "molecule",
    "fragment",
    "ligand",
    "coordination",
    "spatial",
    "residue",
    "region",
    "cluster",
    "similar",
    "reference",
)
HEX = re.compile(r"#[0-9A-Fa-f]{6}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,80}")
SCHEMA = 1


def color(value):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise ValueError(tr("颜色值无效。"))
    return tuple(int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))


def hex_color(values):
    return "#" + "".join(
        f"{max(0, min(255, round(255 * float(v)))):02X}" for v in values[:3]
    )


def edge(a, b):
    return ":".join(sorted((a, b)))


def key():
    return uuid4().hex


def group(name, members, *, source="custom", **extra):
    return dict(
        uid=key(),
        name=str(name),
        source=source,
        members=list(dict.fromkeys(members)),
        visible=True,
        locked=False,
        style={},
        **extra,
    )


def _validate_patch(patch):
    if not isinstance(patch, dict) or patch.keys() - FIELDS:
        raise ValueError
    for field, value in patch.items():
        if field in ("color", "bond_color"):
            color(value)
        elif field == "style":
            if value not in STYLES:
                raise ValueError
        elif field == "bond_mode":
            if value not in ("match", "uniform"):
                raise ValueError
        elif field in ("visible", "connect"):
            if type(value) is not bool:
                raise ValueError
        elif (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or not {"radius": (0.005, 0.45), "opacity": (0, 1), "scale": (0.03, 6.0)}[
                field
            ][0]
            <= value
            <= {"radius": 0.45, "opacity": 1.0, "scale": 6.0}[field]
        ):
            raise ValueError


def _merge(record, patch):
    for name, value in patch.items():
        if value is None:
            record.pop(name, None)
        else:
            record[name] = value
    _validate_patch(record)


def signature(symbols, coords, bonds=()):
    xyz = np.round(np.asarray(coords, dtype="<f8"), 6)
    xyz[xyz == 0] = 0.0
    digest = hashlib.sha256(xyz.tobytes())
    digest.update(
        json.dumps(
            [list(symbols), sorted(sorted(map(int, b)) for b in bonds)],
            separators=(",", ":"),
        ).encode()
    )
    return digest.hexdigest()


def empty(defaults=None):
    record = {
        "mode": "element",
        "palette": {},
        "palette_base": {},
        "atoms": {},
        "bonds": {},
        "groups": [],
        "hidden": [],
        "isolated": [],
        "palette_name": "soft",
        "scope": "all",
        "dim": False,
        "property": None,
        "metal": {},
        "global_style": {},
        "highlighted": [],
        "dynamic": None,
        "ignored_edges": [],
        "added_edges": [],
        "scheme": "",
        "preset": "",
        "legend": True,
    }
    if isinstance(defaults, dict):
        for symbol, value in defaults.items():
            if symbol in ELEMENTS and isinstance(value, str) and HEX.fullmatch(value):
                record["palette"][symbol] = value
    return record


def has_groups(data):
    if data["mode"] == "property":
        return (data.get("property") or {}).get("base", "element") == "group"
    return data["mode"] == "group"


def new_state(symbols, ids=None, palette=None, scheme=""):
    state = State(symbols, ids, palette)
    if scheme in ("bright", "nature", "science", "classic", "cylview", "mono"):
        state.data["scheme"] = scheme
    return state


class State:
    """A style transaction never stores or mutates molecular coordinates."""

    def __init__(self, symbols, ids=None, defaults=None):
        self.ids = tuple(ids or (key() for _ in symbols))
        self.symbols = tuple(symbols)
        if len(self.ids) != len(symbols) or len(set(self.ids)) != len(symbols):
            raise ValueError(tr("原子数不一致"))
        self.revision = 0
        self.data = empty(defaults)
        self.views = []
        self.history = []
        self.future = []
        self.cache = {}
        self.identities = {}
        self.identities.update(zip(self.ids, self.symbols))
        self.references = {}
        self.review = set()
        self.calculation = None
        self.suspended = False
        self.property_hidden = False
        self.inherited_style = None
        self._shape_review = set()

    def palette(self):
        return {**self.data["palette_base"], **self.data["palette"]}

    def reorder(self, symbols, ids):
        """Only accept a complete bijection that preserves element identities."""
        symbols, ids = tuple(symbols), tuple(ids)
        if (
            len(ids) != len(self.ids)
            or set(ids) != set(self.ids)
            or len(ids) != len(symbols)
            or any(self.identities.get(k) != s for k, s in zip(ids, symbols))
        ):
            raise ValueError(tr("原子映射已变化，请重新选择。"))
        if ids != self.ids:
            self.ids, self.symbols = ids, symbols
            self.cache.clear()
            self.revision += 1
        self.suspended = False

    def recheck_shapes(self, coords):
        """Retain identity-based membership but suppress invalid geometric edge claims."""
        if not self.data["metal"]:
            return False
        index = {uid: i for i, uid in enumerate(self.ids)}
        previous = self._shape_review
        review = set()
        for g in self.data["groups"]:
            if g["source"] != "cluster" or not g.get("lengths"):
                continue
            edges = g.get("edges", ())
            if len(g["lengths"]) != len(edges) or any(
                u not in index for pair in edges for u in pair
            ):
                review.add(g["uid"])
                continue
            first, second = zip(*[(index[u], index[v]) for u, v in edges])
            lengths = np.linalg.norm(coords[list(first)] - coords[list(second)], axis=1)
            ratio = lengths / np.maximum(g["lengths"], 1.0e-8)
            if (
                not np.isfinite(ratio).all()
                or np.max(np.abs(ratio - 1)) > 0.25
                or np.ptp(ratio) > 0.34
            ):
                review.add(g["uid"])
        self.review.difference_update(previous)
        self.review.update(review)
        self._shape_review = review
        return review != previous

    def sanitize(self, changed=False):
        """Keep dormant IDs for undo, but never reuse calculated rows after an edit."""
        present = set(self.ids)
        data = self.data
        if changed:
            if data["mode"] == "property":
                data["mode"] = (data["property"] or {}).get("base", "element")
            data["property"] = None
            data["dynamic"] = None
            self.property_hidden = False
        for name in ("isolated", "highlighted"):
            data[name] = [u for u in data[name] if u in present]
        if data["metal"]:
            allowed = {g["uid"] for g in data["groups"] if g["source"] == "cluster"}
            data["metal"]["units"] = [
                u for u in data["metal"].get("units", ()) if u in allowed
            ]
            if not allowed:
                data["metal"] = {}
        if data["dynamic"] and not set(data["dynamic"]["groups"]) <= {
            g["uid"] for g in data["groups"]
        }:
            data["dynamic"] = None

    @property
    def active(self):
        d = self.data
        return not self.suspended and bool(
            d["palette_base"]
            or d["palette"]
            or d["atoms"]
            or d["bonds"]
            or d["hidden"]
            or d["isolated"]
            or d["global_style"]
            or d["groups"]
            or d["property"]
            or d["metal"]
            or d["scheme"]
        )

    def rebind(self, symbols, ids):
        # Old keys remain dormant for structural undo and cannot be claimed by inserted atoms.
        ids = tuple(ids)
        symbols = tuple(symbols)
        if len(ids) != len(symbols) or len(set(ids)) != len(ids):
            raise ValueError(tr("原子数不一致"))
        if ids != self.ids or symbols != self.symbols:
            for uid, symbol in zip(ids, symbols):
                if self.identities.setdefault(uid, symbol) != symbol:
                    raise ValueError(tr("原子映射已变化，请重新选择。"))
            self.ids, self.symbols = ids, symbols
            self.revision += 1
            self.cache.clear()
            self.sanitize(changed=True)
            self.review.update(
                g["uid"]
                for g in self.data["groups"]
                if g["source"] not in ("custom", "reference")
                and not set(g["members"]) <= set(ids)
            )

    def snapshot(self):
        return deepcopy(self.data)

    def commit(self, previous):
        if previous == self.data:
            return False
        self.history.append((self.revision, deepcopy(previous)))
        del self.history[:-48]
        self.future.clear()
        return True

    def undo(self, redo=False):
        old, new = (self.future, self.history) if redo else (self.history, self.future)
        if not old:
            return False
        new.append((self.revision, self.snapshot()))
        revision, self.data = old.pop()
        self.sanitize(changed=revision != self.revision)
        return True

    def indices(self, ids):
        if getattr(self, "_index_ids", None) is not self.ids:
            self._indices = {uid: i for i, uid in enumerate(self.ids)}
            self._index_ids = self.ids
        return [self._indices[uid] for uid in ids if uid in self._indices]

    def members(self, g):
        if g.get("reference"):
            return self.references.get(g["reference"], ())
        return g["members"]

    def by_key(self, uid):
        return next((g for g in self.data["groups"] if g["uid"] == uid), None)

    def apply(self, target, patch):
        action, ids = target
        if action == "group":
            item = self.by_key(ids[0])
            if not item:
                raise ValueError(tr("原子映射已变化，请重新选择。"))
            _merge(item["style"], patch)
            return
        if not set(ids) <= set(self.ids):
            raise ValueError(tr("原子映射已变化，请重新选择。"))
        if action == "bond":
            members = self.data["bonds"]
            indices = [edge(*ids)]
        else:
            members = self.data["atoms"]
            indices = ids
        for uid in indices:
            record = members.setdefault(uid, {})
            _merge(record, patch)
            if not record:
                members.pop(uid, None)

    def reset(self, target):
        kind, ids = target
        if kind == "group":
            chosen = self.by_key(ids[0])
            if chosen:
                chosen["style"] = {}
        elif kind == "bond":
            self.data["bonds"].pop(edge(*ids), None)
        else:
            members = set(ids)
            for uid in members:
                self.data["atoms"].pop(uid, None)
            self.data["hidden"] = [
                uid for uid in self.data["hidden"] if uid not in members
            ]
            for pair in list(self.data["bonds"]):
                if set(pair.split(":")) <= members:
                    self.data["bonds"].pop(pair)
            if kind == "structure":
                self.data.update(
                    palette={},
                    palette_base={},
                    scheme="",
                    global_style={},
                    isolated=[],
                    highlighted=[],
                    mode="element",
                    property=None,
                    dynamic=None,
                )

    def insert(self, name, members, **options):
        if not members or not set(members) <= set(self.ids):
            raise ValueError(tr("请选择原子。"))
        item = group(name, members, **options)
        item["ordinal"] = (
            max((g.get("ordinal", 0) for g in self.data["groups"]), default=-1) + 1
        )
        self.data["groups"].insert(0, item)
        self.data["mode"] = "group"
        return item

    def incorporate(self, source, proposals, *, replace=True):
        """Stable colours follow verified membership. Locked rules are immutable here."""
        old = [g for g in self.data["groups"] if g["source"] == source]
        existing = {frozenset(self.members(g)): g for g in old}
        kept = [
            g
            for g in self.data["groups"]
            if g["source"] != source or g["locked"] or not replace
        ]
        locked = {
            uid
            for g in old
            if g["locked"] and g.get("tag") != "unit"
            for uid in self.members(g)
        }
        created = []
        for i, desc in enumerate(proposals):
            members = [self.ids[a] for a in desc["indices"]]
            if not members:
                continue
            match = existing.get(frozenset(members))
            if (
                (replace and desc.get("tag") != "unit" and locked.intersection(members))
                or match
                and (match["locked"] or not replace)
            ):
                continue
            item = (
                deepcopy(match)
                if match
                else group(desc["name"], members, source=source)
            )
            item.update(
                ordinal=desc.get("ordinal", item.get("ordinal", i)),
                detail=desc.get("detail", ""),
                tag=desc.get("tag", ""),
                layer=desc.get("layer"),
            )
            for field in ("apex", "edges", "lengths", "shape"):
                item.pop(field, None)
            if desc.get("shape"):
                item["shape"] = desc["shape"]
            if desc.get("lengths"):
                item["lengths"] = list(desc["lengths"])
            if desc.get("apex") is not None:
                item["apex"] = self.ids[desc["apex"]]
            if "edges" in desc:
                item["edges"] = [[self.ids[a], self.ids[b]] for a, b in desc["edges"]]
            created.append(item)
        manual = [
            g for g in kept if g["source"] in ("custom", "reference") or g["locked"]
        ]
        self.data["groups"] = (
            manual
            + created
            + [
                g
                for g in kept
                if g["source"] not in ("custom", "reference") and not g["locked"]
            ]
        )
        self.data["mode"] = "group"
        self.data["isolated"] = []
        return created


@dataclass
class Plan:
    rgb: np.ndarray
    radii: np.ndarray
    opacity: np.ndarray
    hidden: frozenset
    bonds: list
    orders: list
    widths: np.ndarray
    fixed: dict
    origin: list
    geometric: set
    uniform: tuple | None = None
    touched: np.ndarray | None = None

    @cached_property
    def translucent(self):
        return np.any(self.opacity < 0.999) or any(
            v[1] < 0.999 for v in self.fixed.values()
        )

    def same_geometry(self, other):
        return (
            self.hidden == other.hidden
            and self.bonds == other.bonds
            and self.orders == other.orders
            and np.array_equal(self.radii, other.radii)
            and np.array_equal(self.widths, other.widths)
            and self.translucent == other.translucent
        )

    def atom_colors(self):
        if self.translucent:
            return np.column_stack((self.rgb, self.opacity)).astype("f4")
        return self.rgb

    def bond_rule(self, i, j):
        fixed = self.fixed.get((i, j))
        if fixed is not None:
            return fixed
        if self.touched is not None and (self.touched[i] or self.touched[j]):
            return None, 1.0
        return self.uniform, 1.0

    def sticks(self, pairs, second):
        indices = np.where(second, pairs[:, 1], pairs[:, 0])
        values = self.rgb[indices]
        alpha = None
        if self.uniform is not None:
            if self.touched is None:
                values[:] = self.uniform
            else:
                values[~(self.touched[pairs[:, 0]] | self.touched[pairs[:, 1]])] = (
                    self.uniform
                )
        if self.translucent:
            alpha = np.minimum(self.opacity[pairs[:, 0]], self.opacity[pairs[:, 1]])
        if self.fixed:
            size = len(self.rgb)
            numbers = np.fromiter((a * size + b for a, b in self.fixed), dtype=np.int64)
            hits = np.flatnonzero(np.isin(pairs[:, 0] * size + pairs[:, 1], numbers))
            for k in hits:
                rule = self.fixed[tuple(pairs[k])]
                values[k] = rule[0] if rule[0] is not None else self.rgb[indices[k]]
                if alpha is not None:
                    alpha[k] = min(alpha[k], rule[1])
        if alpha is not None:
            return np.column_stack((values, alpha)).astype("f4")
        return values


def _enabled_edges(state):
    d = state.data
    metal = d.get("metal") or {}
    if not has_groups(d) or not metal:
        return {}, {}, set(), set()
    levels = {}
    inside = set()
    emphasis = set()
    for g in d["groups"]:
        if (
            g.get("source") != "cluster"
            or not g.get("visible", True)
            or g["uid"] in state.review
        ):
            continue
        if g.get("layer") is not None:
            for uid in g["members"]:
                levels.setdefault(uid, g["layer"])
            inside.update(tuple(sorted(e)) for e in g.get("edges", ()))
        if g.get("tag") == "periphery":
            for uid in g["members"]:
                levels.setdefault(uid, -1)
        if g["uid"] in metal.get("units", ()):
            emphasis.update(tuple(sorted(e)) for e in g.get("edges", ()))
    if metal.get("mode") == "poly" and not emphasis:
        emphasis = inside.copy()
    return metal, levels, inside, emphasis


def resolve(
    state,
    base,
    radii,
    bonds,
    orders,
    *,
    bond_radius,
    uniform=None,
    explicit=False,
    attr=None,
    hidden=(),
):
    """Resolve each visual field in isolation, returning a new draw list, never model bonds."""
    ids, syms, d = state.ids, state.symbols, state.data
    n = len(ids)
    manual = d["atoms"]
    atom_index = {v: i for i, v in enumerate(ids)}
    original = (
        bonds
        if isinstance(bonds, list)
        and all(isinstance(b, tuple) and b[0] < b[1] for b in bonds)
        else [tuple(sorted(map(int, b))) for b in bonds]
    )
    rgb = np.asarray(base, dtype="f4").reshape(n, 3).copy()
    lang = get_language()
    element_source = tr("元素配色", _lang=lang)
    manual_source = tr("局部覆盖", _lang=lang)
    source = [tr("元素", _lang=lang)] * n
    touched = np.zeros(n, dtype=bool)
    opacity = np.ones(n, dtype="f4")
    sizes = np.asarray(radii, dtype="f4").copy()
    widths = np.full(n, float(bond_radius), dtype="f4")
    blocked = np.zeros(n, dtype=bool)
    hide = set(hidden)
    hide.update(atom_index[uid] for uid in d["hidden"] if uid in atom_index)
    isolate = set(d.get("isolated", ())) & set(ids)
    if isolate:
        hide.update(i for i, uid in enumerate(ids) if uid not in isolate)
    inherited = d.get("global_style", {})
    bond_custom = bool(inherited.keys() & {"bond_mode", "bond_color"})
    resolved = [dict(inherited) for _ in ids]
    # A more local bond rule wins independently of the order of the two endpoints.
    bond_rules = [(0, inherited)] * n
    palette = state.palette()
    for i, symbol in enumerate(syms):
        if symbol in palette:
            rgb[i] = color(palette[symbol])
            source[i] = element_source
            touched[i] = True
    if has_groups(d):
        assigned = set()
        shown = set()
        specified = set()
        colors = PALETTES[d["palette_name"]]
        carbon_h = set()
        if d["scope"] == "carbon_h":
            neighbors = defaultdict_set(original)
            carbon_h = {
                i
                for i, near in neighbors.items()
                if syms[i] == "H" and len(near) == 1 and syms[next(iter(near))] == "C"
            }

        def priority(g):
            return g["source"] in ("custom", "reference") or g.get("manual", False)

        groups = sorted(reversed(d["groups"]), key=priority)
        for rank, g in enumerate(groups, 1):
            members = state.members(g)
            assigned.update(members)
            if not g["visible"]:
                continue
            shown.update(members)
            name = title(g, lang)
            patch = g["style"]
            hue = colors[g.get("ordinal", 0) % len(colors)]
            for uid in members:
                i = atom_index.get(uid)
                if i is None:
                    continue
                if "bond_mode" in patch or "bond_color" in patch:
                    bond_custom = True
                    bond_rules[i] = (rank, patch)
                if (
                    (d["scope"] == "all" or syms[i] == "C" or i in carbon_h)
                    and g.get("tag") != "unit"
                    and uid not in specified
                ):
                    resolved[i]["color"] = hue
                    source[i] = name
                resolved[i].update(patch)
                if "color" in patch:
                    specified.add(uid)
                    source[i] = name
        hide.update(atom_index[u] for u in assigned - shown if u in atom_index)
        if d["dim"]:
            for i, uid in enumerate(ids):
                if uid not in assigned:
                    rgb[i] = 0.32 * rgb[i] + 0.68
                    touched[i] = True
    attribute = (
        d["property"] if d["mode"] == "property" and not state.property_hidden else None
    )
    property_source = generated(attribute["title"], lang) if attribute else ""
    for i, (uid, patch) in enumerate(zip(ids, resolved)):
        if uid in manual:
            patch.update(manual[uid])
            if "bond_mode" in manual[uid] or "bond_color" in manual[uid]:
                bond_custom = True
                bond_rules[i] = (len(d["groups"]) + 1, manual[uid])
            if "color" in manual[uid]:
                source[i] = manual_source
        kind = patch.get("style", "ball")
        if kind == "wire":
            sizes[i] = 0.037
            widths[i] = 0.022
        elif kind == "sticks":
            sizes[i] = widths[i] = 0.062
        elif kind in ("space", "spheres"):
            blocked[i] = not patch.get("connect", False)
            if kind == "space":
                sizes[i] = lookup(syms[i])["rvdw"]
        sizes[i] *= patch.get("scale", 1.0)
        if "radius" in patch:
            widths[i] = patch["radius"]
        if "color" in patch:
            rgb[i] = color(patch["color"])
            touched[i] = True
        opacity[i] = patch.get("opacity", 1.0)
        if not patch.get("visible", True) or opacity[i] <= 0.001:
            hide.add(i)
        if attribute and uid in attribute["colors"]:
            rgb[i] = color(attribute["colors"][uid])
            source[i] = property_source
            touched[i] = True
    if attr is not None:
        rgb[:] = np.asarray(attr)[:, :3]
        touched[:] = True
        source = [tr("临时属性")] * n
    metal, levels, inside, emphasis = _enabled_edges(state)
    if not (hide or np.any(blocked) or metal or d["bonds"] or bond_custom) and len(
        original
    ) == len(orders):
        # Most edits only change one atom or palette. Vectorize the common inherited bond rule.
        if len(original) and (not np.all(widths == bond_radius)):
            endpoints = np.asarray(original, dtype=np.intp)
            widths = np.minimum(widths[endpoints[:, 0]], widths[endpoints[:, 1]])
        else:
            widths = np.full(len(original), bond_radius, dtype="f4")
        return Plan(
            rgb,
            sizes,
            opacity,
            frozenset(),
            original,
            list(orders),
            widths,
            {},
            source,
            set(),
            uniform=uniform,
            touched=None if explicit else touched,
        )
    selected = set(metal.get("members", ()))
    mode = metal.get("mode", "auto")
    extra = set()
    if mode in ("layer", "poly"):
        if mode == "layer":
            extra.update(inside)
        if mode == "poly" or metal.get("full_edges"):
            extra.update(emphasis)
    drawing = {pair: float(order) for pair, order in zip(original, orders)}
    geometric = set()
    for a, b in sorted(extra):
        if a in atom_index and b in atom_index:
            pair = tuple(sorted((atom_index[a], atom_index[b])))
            drawing.setdefault(pair, 1.0)
            geometric.add(pair)
    keep, values, stick_width, fixed = [], [], [], {}
    for (i, j), order in drawing.items():
        if i in hide or j in hide or blocked[i] or blocked[j]:
            continue
        a, b = ids[i], ids[j]
        if a in selected and b in selected:
            if mode == "hidden":
                continue
            if mode == "poly" and tuple(sorted((a, b))) not in emphasis:
                continue
            if (
                mode == "layer"
                and a in levels
                and b in levels
                and (i, j) not in geometric
            ):
                if 0 in (levels[a], levels[b]):
                    if not metal.get("center", False):
                        continue
                elif levels[a] != levels[b] and not metal.get("between", False):
                    continue
        elif (a in selected or b in selected) and not metal.get("ligands", True):
            continue
        patch = d["bonds"].get(edge(a, b), {}) if d["bonds"] else {}
        alpha = patch.get("opacity", 1.0)
        if not patch.get("visible", True) or alpha <= 0.001:
            continue
        keep.append((i, j))
        values.append(order)
        accent = metal.get("full_edges") and tuple(sorted((a, b))) in emphasis
        stick_width.append(
            patch.get("radius", min(widths[i], widths[j]) * (1.45 if accent else 1.0))
        )
        if not (bond_custom or patch):
            continue
        policy = (
            patch
            if {"bond_mode", "bond_color"} & patch.keys()
            else max((bond_rules[i], bond_rules[j]), key=lambda rule: rule[0])[1]
        )
        rgb_bond = uniform
        if policy.get("bond_mode") == "match":
            rgb_bond = None
        elif "bond_color" in policy:
            rgb_bond = color(policy["bond_color"])
        elif (
            (touched[i] or touched[j])
            and not explicit
            and policy.get("bond_mode") != "uniform"
        ):
            rgb_bond = None
        if policy or alpha < 1:
            fixed[(i, j)] = (rgb_bond, alpha)
    return Plan(
        rgb,
        sizes,
        opacity,
        frozenset(hide),
        keep,
        values,
        np.asarray(stick_width, dtype="f4"),
        fixed,
        source,
        geometric.intersection(keep) - set(original),
        uniform=uniform,
        touched=None if explicit else touched,
    )


def defaultdict_set(bonds):
    from collections import defaultdict

    neighbors = defaultdict(set)
    for i, j in bonds:
        neighbors[i].add(j)
        neighbors[j].add(i)
    return neighbors
