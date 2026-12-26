"""Portable style-only palettes and identity-checked document views."""

from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path

from .display_style import (
    GROUP_TYPES,
    PALETTES,
    SCHEMA,
    TOKEN,
    _validate_patch,
    color,
    edge,
    empty,
    signature,
)
from .elements import ELEMENTS
from .i18n import tr


def _text(value):
    if not isinstance(value, str) or len(value) > 2048 or "\x00" in value:
        raise ValueError
    return value


def _uid(value):
    if not TOKEN.fullmatch(str(value)) or not isinstance(value, str):
        raise ValueError
    return value


def _camera(value):
    if not isinstance(value, dict) or value.keys() - {
        "center",
        "quat",
        "scale_factor",
        "depth_value",
        "yaw",
        "pitch",
        "fov",
    }:
        raise ValueError
    if len(value["center"]) != 3 or len(value.get("quat", [1.0, 0.0, 0.0, 0.0])) != 4:
        raise ValueError
    if not 0 < value["scale_factor"] <= 1.0e8 or not 0 <= value.get("fov", 0) <= 170:
        raise ValueError
    values = [
        *value["center"],
        *value.get("quat", ()),
        *(v for k, v in value.items() if k not in ("center", "quat")),
    ]
    if any(
        type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 1.0e12
        for v in values
    ):
        raise ValueError
    if "quat" in value and abs(sum(v * v for v in value["quat"]) - 1) > 0.001:
        raise ValueError
    return value


def _clean(d, ids, references=None):
    """Strip inactive undo-only members. Never export calculation paths or scene handles."""
    result = deepcopy(d)
    keys = set(ids)
    result["atoms"] = {k: v for k, v in result["atoms"].items() if k in keys}
    result["bonds"] = {
        k: v for k, v in result["bonds"].items() if set(k.split(":")) <= keys
    }
    for k in ("added_edges", "ignored_edges"):
        result[k] = [pair for pair in result[k] if set(pair) <= keys]
    for k in ("hidden", "isolated", "highlighted"):
        result[k] = [v for v in result[k] if v in keys]
    for g in result["groups"]:
        if g.get("reference"):
            g["members"] = (references or {}).get(g["reference"], [])
            g["source"] = "custom"
        g["members"] = [v for v in g["members"] if v in keys]
        if "edges" in g:
            if any(not set(v) <= keys for v in g["edges"]):
                g["edges"] = []
                g.pop("lengths", None)
        if g.get("apex") not in keys:
            g.pop("apex", None)
        g.pop("reference", None)
    if result["metal"]:
        result["metal"]["members"] = [
            v for v in result["metal"]["members"] if v in keys
        ]
    result["dynamic"] = None
    return result


def pack(state, xyz, bonds, *, palette_only=False):
    obj = {"schema": SCHEMA, "palette": state.palette()}
    if not palette_only:
        current = _clean(state.data, state.ids, state.references)
        if state.property_hidden and current.get("property"):
            if current["mode"] == "property":
                current["mode"] = current["property"].get("base", "element")
            current["property"] = None
        obj.update(
            signature=signature(state.symbols, xyz, bonds),
            ids=list(state.ids),
            display=current,
            views=[
                {
                    "name": v["name"],
                    "camera": v["camera"],
                    "signature": v["signature"],
                    "data": _clean(v["data"], state.ids, state.references),
                }
                for v in state.views
                if set(v.get("ids", state.ids)) == set(state.ids)
            ],
        )
    return obj


def _decode(payload, mapping):
    out = empty()
    if not isinstance(payload, dict) or payload.keys() - out.keys():
        raise ValueError
    out.update(deepcopy(payload))
    if (
        not isinstance(out["metal"], dict)
        or not isinstance(out["groups"], list)
        or not isinstance(out["preset"], str)
    ):
        raise ValueError
    if (
        out["mode"] not in ("element", "group", "property")
        or out["palette_name"] not in PALETTES
    ):
        raise ValueError
    if any(type(out[k]) is not bool for k in ("dim", "legend")) or out["scope"] not in (
        "all",
        "carbon",
        "carbon_h",
    ):
        raise ValueError
    if out["dynamic"] is not None:
        raise ValueError
    if out["scheme"] not in (
        "",
        "bright",
        "nature",
        "science",
        "classic",
        "cylview",
        "mono",
    ):
        raise ValueError
    if out["preset"]:
        _uid(out["preset"])
    _validate_patch(out["global_style"])
    for palette in (out["palette"], out["palette_base"]):
        for sym, hex_value in palette.items():
            if sym not in ELEMENTS:
                raise ValueError
            color(hex_value)

    def mapped(key):
        return mapping[_uid(key)]

    def atoms(members):
        if not isinstance(members, list) or len(set(members)) != len(members):
            raise ValueError
        return [mapped(a) for a in members]

    def pair(uids):
        if not isinstance(uids, (tuple, list)) or len(uids) != 2 or uids[0] == uids[1]:
            raise ValueError
        return [mapped(a) for a in uids]

    for k in ("atoms", "bonds"):
        for rule in out[k].values():
            _validate_patch(rule)
    out["atoms"] = {mapped(k): v for k, v in out["atoms"].items()}
    out["bonds"] = {edge(*pair(k.split(":"))): v for k, v in out["bonds"].items()}
    for name in ("hidden", "isolated", "highlighted"):
        out[name] = atoms(out[name])
    for name in ("added_edges", "ignored_edges"):
        out[name] = [pair(e) for e in out[name]]
    groups = set()
    for g in out["groups"]:
        uid = _uid(g["uid"])
        if (
            not g.keys()
            <= {
                "uid",
                "name",
                "source",
                "members",
                "visible",
                "locked",
                "style",
                "ordinal",
                "layer",
                "detail",
                "edges",
                "apex",
                "shape",
                "tag",
                "manual",
                "custom_name",
                "lengths",
            }
            or uid in groups
            or g["source"] not in GROUP_TYPES
            or not isinstance(g["locked"], bool)
            or not isinstance(g["visible"], bool)
            or not isinstance(g.get("ordinal", 0), int)
            or not isinstance(g.get("layer", 1), (int, type(None)))
        ):
            raise ValueError
        _text(g["name"])
        _text(g.get("detail", ""))
        _text(g.get("tag", ""))
        _text(g.get("shape", ""))
        if any(type(g.get(k, False)) is not bool for k in ("custom_name", "manual")):
            raise ValueError
        groups.add(uid)
        _validate_patch(g["style"])
        g["members"] = atoms(g["members"])
        g["edges"] = [pair(e) for e in g.get("edges", ())]
        member_ids = set(g["members"])
        if any(not set(e) <= member_ids for e in g["edges"]):
            raise ValueError
        if "lengths" in g:
            if len(g["lengths"]) != len(g["edges"]) or any(
                not isinstance(n, (float, int)) or not math.isfinite(n) or n < 1.0e-8
                for n in g["lengths"]
            ):
                raise ValueError
        if "apex" in g:
            g["apex"] = mapped(g["apex"])
            if g["apex"] not in g["members"]:
                raise ValueError
    metal = out["metal"]
    if metal:
        if not isinstance(metal.get("units", []), list) or any(
            type(metal.get(k, False)) is not bool
            for k in ("full_edges", "between", "center", "ligands")
        ):
            raise ValueError
        metal["members"] = atoms(metal["members"])
        if (
            metal.get("mode") not in ("auto", "layer", "poly", "hidden")
            or not set(metal.get("units", ())) <= groups
        ):
            raise ValueError
    prop = out["property"]
    if prop is not None:
        if not isinstance(prop, dict) or prop.get("base", "element") not in (
            "element",
            "group",
        ):
            raise ValueError
        _text(prop.get("method", ""))
        if not {"diverging", "reverse", "missing", "clipped", "method"} <= prop.keys():
            raise ValueError
        if prop.get("source") is not None:
            _text(prop["source"])
        if prop.get("params") is not None and not isinstance(prop["params"], dict):
            raise ValueError
        if prop.get("params") is not None:
            params = prop["params"]
            params["centers"] = atoms(params["centers"])
            limit = params.get("cutoff", 0.0)
            if not isinstance(limit, (float, int)) or not 0 <= limit <= 100.0:
                raise ValueError
            if (
                params.get("reference") is not None
                and type(params["reference"]) is not int
            ):
                raise ValueError
        for name in ("missing", "clipped"):
            if type(prop[name]) is not int or not 0 <= prop[name] <= len(mapping):
                raise ValueError
        for name in ("reverse", "diverging", "fixed", "lock", "safe"):
            if type(prop.get(name, False)) is not bool:
                raise ValueError
        _text(prop["title"])
        _text(prop["unit"])
        low, high = prop["bounds"]
        if not math.isfinite(low) or not math.isfinite(high) or low > high:
            raise ValueError
        if not 2 <= len(prop["stops"]) <= 256:
            raise ValueError
        for value in [*prop["stops"], *prop["colors"].values()]:
            color(value)
        if any(v is not None and not math.isfinite(v) for v in prop["values"].values()):
            raise ValueError
        if set(prop["values"]) != set(prop["colors"]):
            raise ValueError
        for k in ("values", "colors"):
            prop[k] = {mapped(uid): v for uid, v in prop[k].items()}
    return out


def read(path, state, xyz, bonds, *, palette_only=False):
    path = Path(path)
    try:
        if path.stat().st_size > 32 * 1024**2:
            raise ValueError
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
            raise ValueError
        palette = payload["palette"]
        if not isinstance(palette, dict):
            raise ValueError
        for s, c in palette.items():
            if s not in ELEMENTS:
                raise ValueError
            color(c)
        if palette_only or "display" not in payload:
            return palette, None, None
        if payload["signature"] != signature(state.symbols, xyz, bonds):
            return palette, False, None
        keys = [_uid(k) for k in payload["ids"]]
        if len(keys) != len(state.ids) or len(set(keys)) != len(keys):
            raise ValueError
        mapping = dict(zip(keys, state.ids))
        result = _decode(payload["display"], mapping)
        if not isinstance(payload["views"], list):
            raise ValueError
        views = [
            {
                "name": _text(v["name"]),
                "signature": _text(v["signature"]),
                "ids": list(state.ids),
                "data": _decode(v["data"], mapping),
                "camera": _camera(v["camera"]),
            }
            for v in payload["views"]
        ]
        return palette, result, views
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
        RecursionError,
        OverflowError,
    ):
        raise ValueError(tr("显示方案无效，请检查文件、原子编号和颜色。")) from None


def symmetry_axes(frame, selected=()):
    """Proper rotation axes already verified by the point-group session."""
    import numpy as np

    scope = set(selected)
    axes = []
    for mat, perm in zip(frame.ops, frame.perms):
        if scope and {int(perm[i]) for i in scope} != scope:
            continue
        matrix = np.asarray(mat, dtype=float)
        if not np.isclose(np.linalg.det(matrix), 1.0) or np.allclose(
            matrix, np.eye(3), atol=1e-7
        ):
            continue
        angle = float(np.arccos(np.clip((np.trace(matrix) - 1.0) * 0.5, -1.0, 1.0)))
        if angle < 1e-5:
            continue
        # A generator can have angle 2π*k/n. Count its order, not merely 2π/angle.
        order = next(
            (
                n
                for n in range(2, 121)
                if abs(math.remainder(angle * n, math.tau)) < 1.0e-5
            ),
            None,
        )
        if order is None:
            continue
        direction = np.linalg.svd(matrix - np.eye(3))[2][-1]
        if direction[np.abs(direction).argmax()] < 0:
            direction = -direction
        for i, (n, axis) in enumerate(axes):
            if abs(np.dot(direction, axis)) > 1.0 - 1.0e-7:
                if order > n:
                    axes[i] = (order, direction)
                break
        else:
            axes.append((order, direction))
    return sorted(axes, key=lambda p: (-p[0], *np.round(p[1], 6)))
