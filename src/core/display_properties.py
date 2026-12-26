"""Property records for colouring, indexed by document atom identity."""

from __future__ import annotations

import numpy as np

from . import ui_tokens as T
from .display_style import color, hex_color
from .i18n import tr


def projection(wave, index):
    """Mulliken gross contribution of one MO. It can have negative components."""
    from .gaussian_basis import (
        BOHR_TO_ANG,
        evaluation_coords,
        inspect_basis,
        overlap_blocks,
    )

    orbital = wave.orbitals[index]
    coef = np.asarray(orbital.transient_coeffs(), float)
    basis = inspect_basis(wave).require()
    coords = evaluation_coords(wave) / BOHR_TO_ANG
    product = np.zeros_like(coef)
    for rows, cols, block, same in overlap_blocks(basis, coords):
        product[rows] += block @ coef[cols]
        if not same:
            product[cols] += block.T @ coef[rows]
    atom_ids = np.repeat(
        [s.atom for s, p, t in basis.shells], [len(t) for s, p, t in basis.shells]
    )
    values = np.bincount(atom_ids, weights=coef * product, minlength=len(wave.atoms))
    if not np.isfinite(values).all() or abs(values.sum() - 1) > 0.001:
        raise ValueError(tr("轨道归一化校验失败。"))
    return values


def aligned_displacement(xyz, reference):
    a = np.asarray(xyz, dtype=float)
    b = np.asarray(reference, dtype=float)
    if a.shape != b.shape or not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError(tr("原子映射已变化，请重新选择。"))
    a = a - a.mean(axis=0)
    b = b - b.mean(axis=0)
    u, _, v = np.linalg.svd(a.T @ b)
    u[:, -1] *= np.sign(np.linalg.det(u @ v))
    return np.linalg.norm(a @ u @ v - b, axis=1)


def values_for(rows, symbols, kind):
    result = np.full(len(symbols), np.nan)
    seen = set()
    for row in rows:
        i = row.get("index")
        if not isinstance(i, int) or i in seen or i not in range(len(symbols)):
            raise ValueError(tr("电荷与原子编号、元素或数量不匹配。"))
        expected = row.get("element", row.get("symbol"))
        if expected and expected != symbols[i]:
            raise ValueError(tr("电荷与原子编号、元素或数量不匹配。"))
        seen.add(i)
        if row.get(kind) is not None:
            result[i] = float(row[kind])
    return result


def paint(
    ids,
    values,
    title,
    unit="",
    *,
    diverging=False,
    reverse=False,
    fixed=None,
    scope=None,
    source="",
    stamp=None,
    method="",
    safe_colors=False,
):
    values = np.asarray(values, dtype=float)
    if values.shape != (len(ids),):
        raise ValueError(tr("原子数不一致"))
    indices = np.array(
        list(range(len(ids))) if scope is None else sorted(set(scope)), int
    )
    sample = values[indices]
    valid = np.isfinite(sample)
    if not valid.any():
        raise ValueError(tr("没有可用的原子属性。"))
    vmin, vmax = float(sample[valid].min()), float(sample[valid].max())
    low, high = vmin, vmax
    if diverging and vmin != vmax:
        high = max(abs(low), abs(high))
        low = -high
    if fixed is not None:
        low, high = map(float, fixed)
        if not np.isfinite([low, high]).all() or low >= high:
            raise ValueError(tr("请检查色标范围。"))
    stops = T.DISPLAY_DIVERGING if diverging else T.DISPLAY_SEQUENTIAL
    if safe_colors:
        stops = T.DISPLAY_DIVERGING_SAFE if diverging else T.DISPLAY_SEQUENTIAL_SAFE
    if reverse:
        stops = stops[::-1]
    rgb = np.array(list(map(color, stops)))
    if low == high:
        x = np.full(len(sample), (0.5 if not diverging or low == 0 else float(low > 0)))
        stops = (hex_color(rgb[round(x[0] * (len(rgb) - 1))]),) * 2
        rgb = np.array(list(map(color, stops)))
    elif diverging and low < 0 < high:
        x = np.where(sample < 0, 0.5 - 0.5 * sample / low, 0.5 + 0.5 * sample / high)
    else:
        x = (sample - low) / (high - low)
    colors = np.column_stack(
        [np.interp(x, np.linspace(0.0, 1.0, len(rgb)), channel) for channel in rgb.T]
    )
    clipped = valid & ((sample > high) | (sample < low))
    return {
        "title": title,
        "unit": unit,
        "source": source,
        "method": method,
        "bounds": [low, high],
        "diverging": diverging,
        "reverse": reverse,
        "stops": list(stops),
        "stamp": stamp,
        "actual": [vmin, vmax],
        "missing": int((~valid).sum()),
        "clipped": int(clipped.sum()),
        "values": {
            ids[i]: float(v) if ok else None for i, v, ok in zip(indices, sample, valid)
        },
        "colors": {
            ids[i]: hex_color(c) if ok else T.DISPLAY_MISSING
            for i, c, ok in zip(indices, colors, valid)
        },
    }


LIVE = frozenset(("coord", "radial", "axis", "plane", "signed", "step"))


def spatial_values(key, xyz, bonds, selected=(), *, cutoff=0.0, reference=None):
    """The same geometry definitions apply to a still and to every trajectory frame."""
    from . import spatial_groups as geom

    if key == "coord":
        if cutoff > 0:
            bonds = [(i, j) for i, j, d in geom.neighbors(xyz, cutoff) if d > 0.01]
        return [len(v) for v in geom.graph(len(xyz), bonds)], "", False
    if key == "step":
        return aligned_displacement(xyz, reference), "Å", False
    if key not in LIVE:
        raise ValueError(tr("没有可用的原子属性。"))
    values = geom.distances(xyz, "plane" if key == "signed" else key, selected)
    return values if key == "signed" else abs(values), "Å", key == "signed"


def refresh(state, xyz, bonds, *, stamp=None, frame=None, reference=None):
    """Suspend frame-specific results outside their verified geometry. Never guess an assignment."""
    from .display_style import signature

    prop = state.data.get("property")
    before = state.property_hidden
    if not prop or state.suspended:
        state.property_hidden = False
        return before
    method = prop.get("method")
    if method not in LIVE or "params" not in prop:
        state.property_hidden = (
            prop.get("calculation") != state.calculation
            or prop.get("stamp") != (stamp or signature(state.symbols, xyz, bonds))
            or frame is not None
            and frame != prop.get("frame")
        )
        return before != state.property_hidden
    params = prop["params"]
    try:
        centers = state.indices(params["centers"])
        if len(centers) != len(params["centers"]):
            raise ValueError
        if method == "step" and reference is None:
            state.property_hidden = prop.get("stamp") != (
                stamp or signature(state.symbols, xyz, bonds)
            )
            return before != state.property_hidden
        values, unit, div = spatial_values(
            method,
            xyz,
            bonds,
            centers,
            cutoff=params.get("cutoff", 0.0),
            reference=reference,
        )
        bounds = prop["bounds"] if prop.get("lock") or prop.get("fixed") else None
        if bounds and bounds[0] == bounds[1]:
            bounds = None  # A single observed value cannot define a cross-frame scale.
        record = paint(
            state.ids,
            values,
            prop["title"],
            unit,
            diverging=div,
            reverse=prop["reverse"],
            fixed=bounds,
            scope=state.indices(prop["values"]),
            source=prop.get("source", ""),
            method=method,
            safe_colors=prop.get("safe", False),
            stamp=stamp or signature(state.symbols, xyz, bonds),
        )
    except (ValueError, IndexError, np.linalg.LinAlgError):
        state.property_hidden = True
        return not before
    prop.update(record)
    state.property_hidden = False
    return state.data["mode"] == "property"
