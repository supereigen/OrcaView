"""Geometry-only candidates for display. No additions to the chemical bond graph."""

from __future__ import annotations

import math
from functools import lru_cache
from itertools import combinations, product

import numpy as np

from .cancellation import checkpoint
from .i18n import tr
from .spatial_groups import (
    components,
    fit_score,
    graph,
    label_ids,
    mappings,
    named,
    neighbors,
)

LIMITS = {"strict": 0.055, "normal": 0.14, "loose": 0.22}


def regular():
    phi = (1 + math.sqrt(5)) * 0.5
    signs = (-1.0, 1.0)
    octa = np.concatenate((np.eye(3), -np.eye(3)))
    cube = list(product(signs, repeat=3))
    tetra = [p for p in cube if math.prod(p) > 0]

    def around(n):
        a = np.arange(n) * (2 * np.pi / n)
        return np.column_stack((np.cos(a), np.sin(a), np.zeros(n)))

    def bipyramid(n):
        h = math.sqrt((2 * math.sin(np.pi / n)) ** 2 - 1)
        return np.vstack((around(n), [0, 0, h], [0, 0, -h]))

    prism = np.vstack([around(3) + [0, 0, h * math.sqrt(0.75)] for h in signs])

    def cyclic(x, y):
        return [
            tuple(np.roll((0.0, i * x, j * y), k))
            for i, j, k in product(signs, signs, range(3))
        ]

    return {
        "tetra": np.asarray(tetra),
        "bipyramid3": bipyramid(3),
        "pyramid4": np.vstack((around(4), [0.0, 0.0, 1.0])),
        "octa": octa,
        "prism": prism,
        "bipyramid5": bipyramid(5),
        "cube": np.asarray(cube),
        "icosa": np.asarray(cyclic(1.0, phi)),
        "cubocta": np.asarray(cyclic(1.0, 1.0)),
        "dodeca": np.asarray(cube + cyclic(1.0 / phi, phi)),
    }


def label(kind):
    return {
        "tetra": tr("四面体"),
        "bipyramid3": tr("三角双锥"),
        "pyramid4": tr("四方锥"),
        "octa": tr("八面体"),
        "prism": tr("三角棱柱"),
        "bipyramid5": tr("五角双锥"),
        "cube": tr("立方体"),
        "icosa": tr("二十面体"),
        "cubocta": tr("立方八面体"),
        "dodeca": tr("十二面体"),
    }[kind]


def hull(points, tolerance=1.0e-6):
    """Supporting planes on small templates only. Merge coplanar points before tracing faces."""
    points = np.asarray(points, float)
    if len(points) > 24:
        raise ValueError
    if (
        len(points) < 4
        or np.linalg.matrix_rank(points - points.mean(axis=0), tol=tolerance) < 3
    ):
        return (), ()
    planes = {}
    for i, j, k in combinations(range(len(points)), 3):
        n = np.cross(points[j] - points[i], points[k] - points[i])
        length = np.linalg.norm(n)
        if length < tolerance:
            continue
        n /= length
        d = (points - points[i]) @ n
        if d.min() < -tolerance and d.max() > tolerance:
            continue
        members = tuple(np.flatnonzero(abs(d) < tolerance).tolist())
        if members not in planes:
            planes[members] = n if d.mean() < 0 else -n
    edges = set()
    faces = []
    for members, normal in planes.items():
        face = points[list(members)]
        delta = face - face.mean(axis=0)
        u = delta[0] / np.linalg.norm(delta[0])
        order = np.argsort(np.arctan2(delta @ np.cross(normal, u), delta @ u))
        polygon = tuple(members[k] for k in order)
        faces.append(polygon)
        edges.update(
            tuple(sorted((a, b))) for a, b in zip(polygon, polygon[1:] + polygon[:1])
        )
    return tuple(sorted(edges)), tuple(faces)


@lru_cache(maxsize=1)
def templates():
    return {key: (points, *hull(points)) for key, points in regular().items()}


def match(points, members, level="normal", *, center=None):
    """Topology plus a scaled, non-reflecting least-squares fit in 3D."""
    checkpoint()
    members = list(members)
    if len(members) not in (4, 5, 6, 7, 8, 12, 20):
        return []
    xyz = points[members]
    distances = np.linalg.norm(xyz[:, None] - xyz[None, :], axis=2)
    pairs = sorted(
        (distances[i, j], i, j) for i, j in combinations(range(len(members)), 2)
    )
    if pairs[0][0] < 1.0e-6:
        return []
    results = []
    count = len(members)
    for name, (ideal, edges, faces) in templates().items():
        if len(ideal) != count:
            continue
        selected = pairs[: len(edges)]
        limit = LIMITS[level]
        span = np.array([p[0] for p in selected])
        if np.ptp(span) / span.mean() > 3.8 * limit:
            continue
        graph_edges = [(i + count, j + count) for d, i, j in selected]
        connectivity = graph(2 * count, [*edges, *graph_edges])
        symbols = ["M"] * (count * 2)
        best = math.inf
        match_ids = None
        for mapping in mappings(
            range(count), range(count, 2 * count), symbols, connectivity
        ):
            permutation = [mapping[i] - count for i in range(count)]
            err = fit_score(ideal, xyz[permutation], scale=True)
            if err < best:
                match_ids = permutation
                best = err
                if err < 1.0e-7:
                    break
        if best > limit or match_ids is None:
            continue
        ids = [members[i] for i in match_ids]
        real_edges = [tuple(sorted((ids[i], ids[j]))) for i, j in edges]
        real_faces = [tuple(ids[i] for i in face) for face in faces]
        inner = xyz.mean(axis=0)
        legal = True
        for face in real_faces:
            coords = points[list(face)]
            normal = np.cross(coords[1] - coords[0], coords[2] - coords[0])
            length = np.linalg.norm(normal)
            if length < 1.0e-8:
                legal = False
                break
            normal /= length
            if (coords[0] - inner) @ normal < 0:
                normal = -normal
            if center is not None and (coords[0] - center) @ normal <= 1.0e-5:
                legal = False
                break
            if (
                np.max((xyz - coords.mean(axis=0)) @ normal)
                > max(0.02, limit) * span.mean()
            ):
                legal = False
                break
        if legal:
            results.append(
                {
                    "template": name,
                    "indices": members,
                    "edges": real_edges,
                    "faces": real_faces,
                    "rms": best,
                    "spread": float(np.ptp(span) / span.mean()),
                }
            )
    return sorted(results, key=lambda result: result["rms"])


def caps(points, shell, outside, level):
    """Require a real triangular face and an exterior, non-planar apex over its interior."""
    faces = {frozenset(f) for f in shell["faces"] if len(f) == 3}
    if not faces:
        return []
    ids = np.array(shell["indices"])
    lower = points[ids]
    center = lower.mean(axis=0)
    result = []
    for idx in outside:
        checkpoint()
        face = ids[np.argsort(np.linalg.norm(lower - points[idx], axis=1))[:3]]
        if frozenset(face) not in faces:
            continue
        a, b, c = points[face]
        normal = np.cross(b - a, c - a)
        norm = np.linalg.norm(normal)
        if norm < 1.0e-9:
            continue
        normal /= norm
        if (a - center) @ normal < 0:
            normal = -normal
        height = (points[idx] - a) @ normal
        weights = np.linalg.lstsq(
            np.column_stack((b - a, c - a)), points[idx] - a, rcond=None
        )[0]
        mean = np.mean([np.linalg.norm(p - q) for p, q in ((a, b), (a, c), (b, c))])
        if (
            height < 0.37 * mean
            or height > 1.34 * mean
            or min(weights) < 0.005
            or sum(weights) > 0.995
            or norm * height / (6 * mean**3) < 0.045
        ):
            continue
        hit = match(points, [*map(int, face), int(idx)], level)
        if hit:
            result.append(dict(hit[0], apex=int(idx), base=tuple(map(int, face))))
    return sorted(result, key=lambda x: (x["spread"], x["rms"]))


def tetrahedra(points, ids, nearby, level):
    """Intersect bounded local neighbour lists to find fused tetrahedra without global n^4 search."""
    adjacent = {i: set(nearby[i]) for i in ids}
    # Dense graphs from an oversized user cutoff have no reliable local scale.
    for i in ids:
        checkpoint()
        if len(adjacent[i]) > 24:
            continue
        for j in sorted(k for k in adjacent[i] if k > i):
            common = adjacent[i] & adjacent[j]
            for k in sorted(v for v in common if v > j):
                for other in sorted(v for v in common & adjacent[k] if v > k):
                    indices = [i, j, k, other]
                    a, b, c, d = points[indices]
                    volume = abs(np.dot(d - a, np.cross(b - a, c - a))) / 6.0
                    sides = np.array(
                        [
                            np.linalg.norm(u - v)
                            for u, v in combinations((a, b, c, d), 2)
                        ]
                    )
                    length = sides.mean()
                    if (
                        length < 1.0e-7
                        or volume / length**3 < 0.065
                        or np.ptp(sides) / length > 3.0 * LIMITS[level]
                    ):
                        continue
                    matched = match(points, indices, level)
                    if matched:
                        yield matched[0]


def _shared(candidates):
    """Shared faces, edges and vertices must be real features of both candidates."""
    from collections import defaultdict

    vertex = defaultdict(set)
    edge = defaultdict(set)
    face = defaultdict(set)
    for i, c in enumerate(candidates):
        for k in c["indices"]:
            vertex[k].add(i)
        for e in c["edges"]:
            edge[frozenset(e)].add(i)
        for f in c["faces"]:
            face[frozenset(f)].add(i)
    for i, c in enumerate(candidates):
        shares = []
        seen = {i}
        for key, items, name in (
            (face, map(frozenset, c["faces"]), tr("共面")),
            (edge, map(frozenset, c["edges"]), tr("共棱")),
            (vertex, c["indices"], tr("共顶点")),
        ):
            neighbors = set().union(*(key[item] for item in items)) - seen
            if neighbors:
                shares.append(name + " " + label_ids(neighbors))
                seen.update(neighbors)
        c["shared"] = " · ".join(shares)


def _cutoff(xyz, user):
    if user:
        return float(user)
    n = len(xyz)
    samples = xyz[np.linspace(0, n - 1, min(n, 128), dtype=int)]
    nearest = []
    for point in samples:
        d = np.linalg.norm(xyz - point, axis=1)
        valid = d[d > 0.3]
        if len(valid):
            nearest.append(min(valid))
    return float(np.median(nearest) * 1.4) if nearest else 3.6


def _detail(record, level):
    return f"V/E/F = {len(record['indices'])}/{len(record['edges'])}/{len(record['faces'])}  ·  RMSD / R = {record['rms']:.4f} ≤ {LIMITS[level]:g}"


def _ring(points, neighbor):
    if len(points) < 5:
        return False
    _, sv, axes = np.linalg.svd(points - points.mean(axis=0), full_matrices=False)
    if sv[1] < 1.0e-6 or sv[2] / sv[1] > 0.26:
        return False
    radii = np.linalg.norm((points - points.mean(axis=0)) @ axes[:2].T, axis=1)
    return min(radii) > 0.6 * neighbor and min(radii) > max(radii) * 0.54


def identify(
    points, selection, *, level="normal", cutoff=None, center=None, progress=None
):
    """Seek actual shells, hollow and non-spherical alternatives and local polyhedra."""
    selection = sorted(set(selection))
    if not selection:
        raise ValueError(tr("请选择分析范围。"))
    x = np.asarray(points, dtype=float)
    chosen = x[selection]
    contact = _cutoff(chosen, cutoff)
    edge_list = [(i, j) for i, j, d in neighbors(chosen, contact) if d > 0.3]
    network = graph(len(selection), edge_list)
    parts = list(components(range(len(selection)), network))
    result = []
    serial = 0
    nearby = {i: [selection[j] for j in network[k]] for k, i in enumerate(selection)}
    for part_idx, part in enumerate(parts):
        checkpoint()
        if progress:
            progress(15 + 75 * part_idx / len(parts), tr("正在核对金属近邻…"))
        ids = [selection[k] for k in part]
        heading = f"#{part_idx + 1} · " if len(parts) > 1 else ""
        origin = x[ids].mean(axis=0) if center is None else np.asarray(center, float)
        radial = np.linalg.norm(x[ids] - origin, axis=1)
        ranked = [ids[i] for i in np.argsort(radial)]
        radial.sort()
        size = contact / 1.4
        scale_note = f"r ≤ {contact:.3f} Å"
        if len(ids) < 4:
            result.append(named(heading + tr("待确认"), ids, detail=scale_note))
            continue
        if _ring(x[ids], size):
            result.append(
                named(
                    heading + tr("环状骨架"),
                    ids,
                    tag="ring",
                    layer=1 + serial,
                    detail=scale_note,
                )
            )
            serial += 1
            continue
        central = radial[0] < 0.3 * size and radial[1] > 0.65 * size
        cursor = 1 if central else 0
        if central:
            result.append(
                named(
                    heading + tr("中心"),
                    ranked[:1],
                    layer=0,
                    tag="core",
                    detail=scale_note,
                )
            )
        shells = []
        handled = set()
        extra = []
        while cursor < len(ids):
            checkpoint()
            start = cursor
            cursor += 1
            while (
                cursor < len(ids) and radial[cursor] - radial[cursor - 1] < 0.25 * size
            ):
                cursor += 1
            group = ranked[start:cursor]
            candidates = match(x, group, level, center=origin)
            if (
                not candidates
                and start <= 1
                and len(ids) - start in (4, 5, 6, 7, 8, 12, 20)
            ):
                candidates = match(x, ranked[start:], level, center=origin)
                if candidates:
                    cursor = len(ids)
                    group = ranked[start:]
            if not candidates:
                extra.extend(group)
                continue
            shell = candidates[0]
            serial += 1
            shells.append(shell)
            handled.add(frozenset(group))
            detail = scale_note + " · " + _detail(shell, level)
            if len(candidates) > 1:
                detail += " · " + ", ".join(
                    f"{label(c['template'])} {c['rms']:.4f}" for c in candidates[1:]
                )
            title = tr("第 {n} 层", n=len(shells)) + " · " + label(shell["template"])
            result.append(
                named(
                    heading + title,
                    group,
                    edges=shell["edges"],
                    detail=detail,
                    layer=serial,
                    tag="shell",
                    shape=shell["template"],
                    faces=shell["faces"],
                )
            )
        if not shells and len(ids) >= 4:
            # Report radial groups, without claiming a geometric template fit.
            if len(ids) >= 12 and np.ptp(radial) > 1.45 * size:
                from .spatial_groups import layers

                dist = np.linalg.norm(x - origin, axis=1)
                bands = layers(dist, 0.48 * size, ranked[1:] if central else ranked)
                if len(bands) > 1:
                    extra = []
                    for layer in bands:
                        serial += 1
                        result.append(
                            named(
                                heading + layer["name"] + " · " + tr("待确认"),
                                layer["indices"],
                                tag="radial",
                                layer=serial,
                                detail=layer["detail"],
                            )
                        )
        if extra:
            result.append(
                named(
                    heading + (tr("外围金属") if shells else tr("待确认")),
                    extra,
                    tag="periphery",
                    detail=scale_note,
                )
            )
        candidates = []
        for shell in shells:
            candidates += caps(x, shell, set(ids) - set(shell["indices"]), level)
        # Larger, off-centre and fused structures: examine local gap-bounded
        # neighbourhoods, not arbitrary combinations of all atoms in a molecule.
        if not shells or len(ids) > 24:
            for pos, i in enumerate(ids):
                if not pos % 8:
                    checkpoint()
                    if progress:
                        progress(
                            15 + 75 * (part_idx + pos / len(ids)) / len(parts),
                            tr("正在核对局部结构…"),
                        )
                region = sorted(nearby[i], key=lambda j: np.linalg.norm(x[i] - x[j]))
                distances = np.linalg.norm(x[region] - x[i], axis=1)
                for length in (4, 5, 6, 7, 8, 12, 20):
                    if length > len(region) or (
                        length < len(region)
                        and distances[length] - distances[length - 1] < 0.08 * size
                    ):
                        continue
                    unit = region[:length]
                    if frozenset(unit) in handled:
                        continue
                    handled.add(frozenset(unit))
                    local = match(x, unit, level, center=x[i])
                    if local:
                        candidates.append(local[0])
        if not shells or any(s["template"] == "bipyramid3" for s in shells):
            candidates.extend(tetrahedra(x, ids, nearby, level))
        # A single tetrahedron is already the shell, not its own fused partner.
        unique_candidates = {}
        for unit in sorted(candidates, key=lambda u: (u["spread"], u["rms"])):
            if not any(
                set(shell["indices"]) == set(unit["indices"]) for shell in shells
            ):
                unique_candidates.setdefault(frozenset(unit["indices"]), unit)
        ordered = list(unique_candidates.values())
        _shared(ordered)
        for k, unit in enumerate(ordered, 1):
            caption = label(unit["template"])
            detail = " · ".join(filter(None, (_detail(unit, level), unit["shared"])))
            if "apex" in unit:
                caption = tr("加帽四面体")
                detail += f" · D = {unit['spread']:.5f} · " + tr(
                    "顶点 {n}", n=unit["apex"] + 1
                )
            result.append(
                named(
                    f"{heading}{caption} {k}",
                    unit["indices"],
                    tag="unit",
                    edges=unit["edges"],
                    detail=detail,
                    apex=unit.get("apex"),
                    shape=unit["template"],
                    faces=unit["faces"],
                )
            )
    return result
