"""Build group proposals on a detached graph. Never feed inferred edges back to a molecule."""

from __future__ import annotations

import numpy as np

from . import spatial_groups as sp
from .cancellation import checkpoint
from .display_metadata import source_groups
from .i18n import tr


def classify(symbols, xyz, bonds, orders, meta, opts, progress=None):
    method = opts["method"]
    variation = opts.get("variation", "")
    selection = opts.get("selection", [])
    center = opts.get("center")
    direction = opts.get("direction")
    precision = opts.get("precision", "normal")
    tolerance = opts.get("tolerance", 0.35)
    cutoff = opts.get("cutoff") or None
    xyz = points = np.asarray(xyz, float)
    if not len(xyz) or xyz.shape != (len(symbols), 3) or not np.isfinite(xyz).all():
        raise ValueError(tr("无效坐标"))
    if progress:
        progress(5, tr("正在检查原子映射…"))
    if method in ("residue", "fragment", "region"):
        return source_groups(meta, method, len(symbols), variation)
    lattice = (meta.get("cell") or {}).get("vectors")
    flags = opts.get("periodic")
    infinite = set()
    periodic = bool(lattice and flags and any(flags))
    if periodic:
        xyz, pairs, infinite = sp.unwrap(
            symbols, xyz, lattice, flags, () if cutoff else bonds, cutoff
        )
        values = dict(zip(bonds, orders))
        bonds = pairs
        orders = [values.get(e, 1.0) for e in pairs]
        if infinite.intersection(selection or range(len(xyz))) and (
            method == "cluster"
            or method == "spatial"
            and variation not in ("plane", "miller", "height")
        ):
            raise ValueError(tr("连接跨越周期边界。请选择有限范围或使用平面分层。"))
    if cutoff and not periodic and method in ("coordination", "ligand", "molecule"):
        bonds = [(i, j) for i, j, d in sp.neighbors(xyz, cutoff) if d > 0.35]
        orders = None
    network = sp.graph(
        len(symbols),
        bonds,
        orders,
        ignored=opts.get("ignore", ()),
        added=opts.get("add", ()),
    )
    checkpoint()
    if progress:
        progress(14, tr("正在分析连接…"))
    if method == "molecule":
        rows = sp.molecules(symbols, network)
        for entry in rows:
            if infinite.intersection(entry["indices"]):
                entry["detail"] = tr("周期网络")
        return rows
    if method == "coordination":
        return sp.coordination(network, selection)
    if method == "ligand":
        formal = meta.get("formal_charges")
        tags = meta.get("stereo")
        labels = [
            (
                s,
                formal[i]
                if formal is not None and len(formal) == len(symbols)
                else None,
                tags[i] if tags is not None and len(tags) == len(symbols) else None,
            )
            for i, s in enumerate(symbols)
        ]
        return sp.ligands(symbols, network, selection, by=variation, labels=labels)
    if method == "similar":
        return sp.similar(
            selection,
            symbols,
            xyz,
            network,
            {"strict": 0.05, "normal": 0.12, "loose": 0.22}[precision],
        )
    if method == "spatial":
        if variation == "surface":
            return sp.exposure_groups(symbols, xyz, opts.get("probe", 1.4))
        values = sp.distances(
            xyz, variation, selection, center=center, direction=direction, cell=lattice
        )
        return sp.layers(values, tolerance)
    if method == "cluster":
        from .cluster_geometry import identify

        rows = identify(
            xyz,
            selection,
            level=precision,
            cutoff=cutoff,
            center=center,
            progress=progress,
        )
        if not periodic:
            for row in rows:
                if row.get("edges"):
                    row["lengths"] = [
                        float(np.linalg.norm(xyz[i] - xyz[j])) for i, j in row["edges"]
                    ]
        else:
            # Do not draw long edges between equivalent periodic images on an unwrapped molecule.
            for row in rows:
                row["edges"] = [
                    (i, j)
                    for i, j in row.get("edges", ())
                    if np.isclose(
                        np.linalg.norm(xyz[i] - xyz[j]),
                        np.linalg.norm(points[i] - points[j]),
                    )
                ]
        return rows
    return []


def dynamic_members(state, xyz):
    """Track deliberately dynamic spatial bands with hysteresis and stable identities."""
    spec = state.data.get("dynamic")
    if not spec:
        return False
    opts = spec["params"]
    centers = state.indices(spec["centers"])
    positions = sp.distances(
        xyz,
        opts["variation"],
        centers,
        center=opts.get("center"),
        direction=opts.get("direction"),
        cell=spec.get("cell"),
    )
    groups = [state.by_key(k) for k in spec["groups"]]
    if any(not g for g in groups):
        state.data["dynamic"] = None
        return False
    ranges = spec["bounds"]
    change = False
    hysteresis = opts["tolerance"] * 0.15
    assigned = {uid: k for k, g in enumerate(groups) for uid in g["members"]}
    new = [[] for _ in ranges]
    for uid, p in zip(state.ids, positions):
        old = assigned.get(uid)
        if old is not None and (
            groups[old]["locked"]
            or ranges[old][0] - hysteresis <= p <= ranges[old][1] + hysteresis
        ):
            target = old
        else:
            options = [
                (abs(p - (a + b) / 2), i)
                for i, (a, b) in enumerate(ranges)
                if not groups[i]["locked"] and a <= p <= b
            ]
            target = min(options)[1] if options else None
        if target is not None:
            new[target].append(uid)
    uncertain = {
        g["uid"]
        for g, members in zip(groups, new)
        if not g["locked"]
        and (not members or not set(members).intersection(g["members"]))
    }
    if uncertain:
        # Never move an atom into a second layer while retaining its old assignment.
        state.review.update(uncertain)
        state.data["dynamic"] = None
        return False
    for g, members in zip(groups, new):
        if not g["locked"] and set(members) != set(g["members"]):
            change = True
            g["members"] = members
    return change
