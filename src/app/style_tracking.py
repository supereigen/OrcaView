"""Match display identities without changing file indices, calculation groups or coordinates."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from core import display_properties, display_style
from core.group_requests import dynamic_members
from core.i18n import tr


def atom_keys(atoms):
    keys = tuple(a.get("atom_id") for a in atoms)
    if not any(v is not None for v in keys):
        return ()
    if any(v in (None, "") for v in keys) or len(set(keys)) != len(keys):
        return None
    return keys


def coordinates(atoms):
    return np.array([[a[k] for k in "xyz"] for a in atoms], float).reshape(-1, 3)


def at_result_geometry(meta, symbols, xyz):
    atoms = meta.get("geometry") or []
    return not atoms or (
        list(symbols) == [a["symbol"] for a in atoms]
        and np.allclose(xyz, coordinates(atoms), rtol=0, atol=2.0e-6)
    )


def _position_keys(symbols, xyz):
    return [(s, *v) for s, v in zip(symbols, np.round(xyz, 6))]


@dataclass
class Binding:
    state: display_style.State
    symbols: tuple
    ids: tuple
    anchor: np.ndarray
    keys: tuple | None
    index: int

    @classmethod
    def make(cls, state, xyz, frames, index, meta):
        keys = tuple(meta.get("source_ids") or ())
        if index in range(len(frames)):
            keys = atom_keys(frames[index]["atoms"])
        return cls(state, state.symbols, state.ids, xyz.copy(), keys, index)

    def match(self, atoms, index, xyz=None):
        symbols = tuple(a["symbol"] for a in atoms)
        if len(symbols) != len(self.ids):
            return None
        if index == self.index and self.symbols == symbols:
            return self.ids
        keys = atom_keys(atoms)
        if self.keys is None or keys is None:
            return None
        if keys or self.keys:
            if set(keys) != set(self.keys):
                return None
            mapping = dict(zip(self.keys, self.ids))
            target = tuple(mapping[k] for k in keys)
            return (
                target
                if all(self.state.identities[k] == s for k, s in zip(target, symbols))
                else None
            )
        if symbols != self.symbols:
            return None
        # A known row permutation in an unlabelled trajectory is not identity evidence.
        # For normal trajectory motion retain the documented row convention.
        xyz = coordinates(atoms) if xyz is None else xyz
        if not np.allclose(xyz, self.anchor, rtol=0, atol=1.0e-6):
            old = _position_keys(self.symbols, self.anchor)
            new = _position_keys(symbols, xyz)
            if set(old) == set(new) and old != new:
                return None
        return self.ids

    def reference(self, frames, index):
        if not isinstance(index, int) or index not in range(len(frames)):
            return None
        atoms = frames[index]["atoms"]
        order = self.match(atoms, index)
        if not order:
            return None
        lookup = {uid: i for i, uid in enumerate(order)}
        if set(order) != set(self.state.ids):
            return None
        return coordinates(atoms)[[lookup[k] for k in self.state.ids]]


def attach_binding(host, doc, canvas, state):
    binding = doc.get("_display_binding")
    if not binding or binding.state is not state:
        binding = doc["_display_binding"] = Binding.make(
            state, canvas.coords, host._frames, host._frame_idx, host._meta or {}
        )
    return binding


def prepare_frame(host, old, index, xyz):
    """Return True if the renderer must refresh identity-indexed colours on this frame."""
    canvas = host.canvas
    doc = host._doc_by_path(None) or {}
    binding = doc.get("_display_binding")
    state = canvas.display_state
    if not binding and state and state.active:
        binding = doc["_display_binding"] = Binding.make(
            state, canvas.coords, host._frames, old, host._meta or {}
        )
    if not binding:
        return False
    canvas._display_tracking = True
    state = binding.state
    target = binding.match(host._frames[index]["atoms"], index, xyz)
    if not target:
        if not state.suspended:
            host.lbl_status.setText(tr("原子顺序无法核对，已暂停局部显示。"))
        state.suspended = True
        canvas.display_state = None
        canvas._attr_colors = None
        return True
    previous = state.ids
    changed = state.suspended or previous != target or canvas.display_state is not state
    if changed:
        if state.suspended:
            host.lbl_status.setText(tr("已恢复匹配的显示设置。"))
        state.reorder([a["symbol"] for a in host._frames[index]["atoms"]], target)
        if previous != target:
            remap = dict(zip(target, range(len(target))))
            canvas.selected = [
                remap[previous[i]] for i in canvas.selected if i in range(len(previous))
            ]
            canvas._hidden = {
                remap[previous[i]] for i in canvas._hidden if i in range(len(previous))
            }
        canvas.display_state = state
    return changed


def geometry_changed(host, doc, canvas, bonds):
    state = canvas.display_state
    if not state or not state.active:
        return False
    binding = doc.get("_display_binding")
    prop = state.data.get("property")
    reference = None
    if prop and prop.get("method") == "step" and binding:
        reference = binding.reference(
            host._frames, prop.get("params", {}).get("reference")
        )
    changed = display_properties.refresh(
        state, canvas.coords, bonds, frame=host._frame_idx, reference=reference
    )
    changed |= state.recheck_shapes(canvas.coords)
    try:
        changed |= dynamic_members(state, canvas.coords)
    except (ValueError, np.linalg.LinAlgError):
        spec = state.data.get("dynamic") or {}
        state.review.update(spec.get("groups", ()))
        state.data["dynamic"] = None
    if state.review and host.canvas is canvas:
        host.lbl_status.setText(tr("部分分组需复核。"))
    return changed


def capture_reload(canvas, doc):
    state = getattr(canvas, "display_state", None)
    if not state or not (state.active or state.views or state.history):
        return None
    bonds = (
        canvas._display_raw[0]
        if canvas._display_raw is not None
        else canvas._current_bonds()[0]
    )
    return (
        state,
        display_style.signature(canvas.symbols, canvas.coords, bonds),
        tuple((doc.get("meta") or {}).get("source_ids") or ()),
    )


def apply_reload(host, doc):
    pending = doc.pop("_reload_display", None)
    if not pending:
        return
    state, expected, keys = pending
    cv = host.canvas
    bonds = (
        cv._display_raw[0] if cv._display_raw is not None else cv._current_bonds()[0]
    )
    signature = display_style.signature(cv.symbols, cv.coords, bonds)
    new_keys = tuple((host._meta or {}).get("source_ids") or ())
    if expected != signature or keys != new_keys:
        # Keep the portable palette. Offer former groups as unassigned rows for explicit re-selection.
        fresh = display_style.new_state(
            cv.symbols, palette=state.palette(), scheme=state.data["scheme"]
        )
        for g in state.data["groups"]:
            copy = display_style.group(g["name"], [], source="custom")
            copy.update(style=g["style"].copy(), ordinal=g.get("ordinal", 0))
            fresh.data["groups"].append(copy)
            fresh.review.add(copy["uid"])
        state = fresh
        host.lbl_status.setText(tr("结构已变化。请重新选择分组成员。"))
    else:
        state.references = {}
        for g in state.data["groups"]:
            if g.get("reference"):
                state.review.add(g["uid"])
        # A newly finished job may have the same geometry but different calculated data.
        prop = state.data.get("property")
        if prop and prop.get("method") not in display_properties.LIVE:
            state.data.update(property=None, mode=prop.get("base", "element"))
        state.cache.clear()
    doc["display_state"] = state
    doc["_style_origin"] = state.ids
    attach_binding(host, doc, cv, state)
    if state.data.get("preset"):
        cv.set_display_preset(state.data["preset"], persist=False)
    cv.apply_display_state(state)
