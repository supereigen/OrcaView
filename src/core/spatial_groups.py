"""Read-only graphs and geometry for user-requested display groups."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict, deque
from itertools import product

import numpy as np

from .cancellation import checkpoint
from .elements import category, hill_formula, lookup
from .i18n import tr


def metals(symbols):
    return [
        i
        for i, s in enumerate(symbols)
        if category(s)
        in {
            "alkali",
            "alkaline_earth",
            "transition",
            "post_transition",
            "lanthanide",
            "actinide",
        }
    ]


def named(label, indices, **kwargs):
    return {"name": label, "indices": sorted(set(indices)), **kwargs}


def atom_list(text, size):
    """The UI is 1-based. Reject ambiguous, reversed or missing ranges."""
    if not text.strip():
        return []
    result = {}
    for part in re.split(r"[\s,，;；]+", text.strip()):
        m = re.fullmatch(r"(\d{1,9})(?:[-:–](\d{1,9}))?", part)
        if not m or not 1 <= int(m[1]) <= int(m[2] or m[1]) <= size:
            raise ValueError(tr("请检查原子编号及范围。"))
        result.update(dict.fromkeys(range(int(m[1]) - 1, int(m[2] or m[1]))))
    return list(result)


def label_ids(indices):
    numbers = sorted(set(indices))
    if not numbers:
        return ""
    result = []
    head = last = numbers[0] + 1
    for value in numbers[1:]:
        if value != last:
            result.append(str(head) if head == last else f"{head}-{last}")
            head = value + 1
        last = value + 1
    result.append(str(head) if head == last else f"{head}-{last}")
    return ", ".join(result)


def neighbors(points, reach):
    """Bounded spatial hashing. Never allocate a full structure distance matrix."""
    points = np.asarray(points, dtype=float)
    if reach <= 0 or not np.isfinite(reach):
        raise ValueError(tr("距离上限须为正数。"))
    cells = defaultdict(list)
    shifts = np.array(list(product((-1, 0, 1), repeat=3)), dtype=int)
    for i, (point, cell) in enumerate(
        zip(points, np.floor(points / reach).astype(np.int64))
    ):
        if not i % 256:
            checkpoint()
        near = [j for shifted in cell + shifts for j in cells.get(tuple(shifted), ())]
        if near:
            dist = np.linalg.norm(points[near] - point, axis=1)
            for j, d in zip(near, dist):
                if d <= reach:
                    yield j, i, float(d)
        cells[tuple(cell)].append(i)


def graph(size, bonds, orders=None, *, ignored=(), added=()):
    excluded = {tuple(sorted(edge)) for edge in ignored}
    neighbors = [{} for _ in range(size)]
    for index, (a, b) in enumerate([*bonds, *added]):
        pair = tuple(sorted((a, b)))
        if a == b or pair in excluded or not 0 <= a < size or not 0 <= b < size:
            continue
        order = (
            float(orders[index]) if orders is not None and index < len(orders) else 1.0
        )
        if order > 0:
            neighbors[a][b] = neighbors[b][a] = round(order, 4)
    return neighbors


def components(indices, network):
    todo = set(indices)
    for start in sorted(todo):
        if start not in todo:
            continue
        checkpoint()
        todo.remove(start)
        comp = {start}
        pending = [start]
        while pending:
            if not len(comp) % 512:
                checkpoint()
            children = set(network[pending.pop()]) & todo
            todo.difference_update(children)
            comp.update(children)
            pending.extend(children)
        yield sorted(comp)


def molecules(symbols, network):
    return [
        named(f"{hill_formula(Counter(symbols[i] for i in part))} · {k}", part)
        for k, part in enumerate(components(range(len(symbols)), network), 1)
    ]


def fit_score(left, right, *, scale=False):
    """Proper rotations only, so a chiral map cannot silently accept reflection."""
    a, b = np.array(left, dtype=float), np.array(right, dtype=float)
    a -= a.mean(axis=0)
    b -= b.mean(axis=0)
    size = np.linalg.norm(a)
    if size < 1.0e-10:
        return float(np.linalg.norm(b))
    if scale:
        other = np.linalg.norm(b)
        if other < 1.0e-10:
            return math.inf
        b *= size / other
    u, _, v = np.linalg.svd(a.T @ b)
    if np.linalg.det(u @ v) < 0:
        u[:, -1] *= -1
    return float(np.linalg.norm(a @ u @ v - b) / size)


def mappings(
    source, target, symbols, network, *, induced=True, positions=None, limit=300000
):
    """Backtracking with neighbour intersections and element/bond checks."""
    source = set(source)
    target = set(target)
    if not source or not target or len(source) > len(target):
        return
    if len(source) > 512:
        raise ValueError(tr("请缩小待匹配的选区。"))
    keyed = defaultdict(list)
    for i in target:
        keyed[symbols[i]].append(i)
    if any(symbols[i] not in keyed for i in source):
        return
    degree = {i: len(source & network[i].keys()) for i in source}
    mapping = {}
    used = set()
    visited = 0

    def dfs():
        nonlocal visited
        if len(mapping) == len(source):
            yield dict(mapping)
            return
        i = min(
            source - mapping.keys(),
            key=lambda k: (
                -len(mapping.keys() & network[k].keys()),
                len(keyed[symbols[k]]),
                -degree[k],
                k,
            ),
        )
        linked = network[i].keys() & mapping.keys()
        choices = (
            set(keyed[symbols[i]])
            if not linked
            else set.intersection(*(set(network[mapping[k]]) for k in linked)) & target
        )
        for j in sorted(choices - used):
            visited += 1
            if not visited % 1024:
                checkpoint()
            if visited > limit:
                raise ValueError(tr("匹配组合过多，请缩小范围或增加选中的连接。"))
            if symbols[i] != symbols[j] or len(network[j]) < degree[i]:
                continue
            if (
                induced
                and len(source) == len(target)
                and degree[i] != len(network[j].keys() & target)
            ):
                continue
            if any(
                network[i].get(k) != network[j].get(v)
                for k, v in mapping.items()
                if induced or k in network[i]
            ):
                continue
            if positions is not None and any(
                abs(
                    np.linalg.norm(positions[i] - positions[k])
                    - np.linalg.norm(positions[j] - positions[v])
                )
                > 0.5
                for k, v in mapping.items()
            ):
                continue
            mapping[i] = j
            used.add(j)
            yield from dfs()
            used.remove(j)
            mapping.pop(i)

    yield from dfs()


def similar(seed, symbols, xyz, network, tolerance=0.12):
    seed = sorted(set(seed))
    if not seed:
        raise ValueError(tr("请先选择待匹配的结构。"))
    candidates = {}
    for mapping in mappings(seed, range(len(symbols)), symbols, network, positions=xyz):
        ids = tuple(mapping[i] for i in seed)
        key = tuple(sorted(ids))
        score = fit_score(xyz[seed], xyz[list(ids)])
        if score <= tolerance and score < candidates.get(key, math.inf):
            candidates[key] = score
    return [
        named(tr("相似结构 {n}", n=k), ids, detail=f"RMSD / R = {err:.4f}")
        for k, (ids, err) in enumerate(
            sorted(candidates.items(), key=lambda x: x[1]), 1
        )
    ]


def ligands(symbols, network, centers, *, by="instance", labels=None):
    centers = set(centers)
    if not centers:
        raise ValueError(tr("请选择配位中心。"))
    results = []
    types = defaultdict(list)
    palette = {}
    labels = labels or symbols
    for i, part in enumerate(components(set(range(len(symbols))) - centers, network)):
        links = sorted((a, b) for a in part for b in network[a].keys() & centers)
        parents = sorted({b for a, b in links})
        donors = sorted({symbols[a] for a, b in links})
        formula = hill_formula(Counter(symbols[x] for x in part))
        if not links:
            name = tr("独立分子")
        elif all(symbols[k] == "H" for k in part):
            name = tr("金属配位氢")
        elif len(part) == 1 and symbols[part[0]] in ("F", "Cl", "Br", "I"):
            name = tr("配位卤素")
        else:
            name = tr("桥联配体") if len(parents) > 1 else tr("配体")
        if by == "type":
            matched = None
            for number, example in enumerate(types[formula]):
                if next(mappings(example, part, labels, network), None) is not None:
                    matched = number
                    break
            if matched is None:
                matched = len(types[formula])
                types[formula].append(part)
            kind = (formula, matched, bool(links))
            description = tr("拓扑相似")
        elif by == "donor":
            kind = tuple(donors)
            description = ", ".join(donors)
        else:
            kind = i
            description = ""
        detail = " · ".join(
            v
            for v in (
                description,
                tr("中心 {ids}", ids=label_ids(parents)) if parents else "",
                ", ".join(f"{a + 1}–{b + 1}" for a, b in links),
            )
            if v
        )
        results.append(
            named(
                f"{name} {i + 1} · {formula}",
                part,
                detail=detail,
                centers=parents,
                contacts=links,
                ordinal=palette.setdefault(kind, len(palette)),
            )
        )
    return results


def coordination(network, centers):
    if not centers:
        raise ValueError(tr("请选择配位中心。"))
    levels = defaultdict(list)
    origin = {i: {i} for i in centers}
    depth = {i: 0 for i in centers}
    pending = deque(origin)
    while pending:
        current = pending.popleft()
        level = depth[current]
        levels[level].append(current)
        for j in network[current]:
            if j not in depth:
                pending.append(j)
                depth[j] = level + 1
                origin[j] = origin[current].copy()
            elif depth[j] == level + 1:
                origin[j].update(origin[current])
    return [
        named(
            tr("配位中心") if k == 0 else tr("第 {n} 配位层", n=k),
            members,
            layer=k,
            detail=" · ".join(
                f"{i + 1} ← {label_ids(origin[i])}"
                for i in members
                if len(origin[i]) > 1
            ),
        )
        for k, members in sorted(levels.items())
    ]


def unwrap(symbols, xyz, lattice, periodic, edges, cutoff=None):
    """Use images of the actual lattice, retaining cycle translations of infinite networks."""
    points = np.asarray(xyz, dtype=float)
    cell = np.asarray(lattice, dtype=float)
    if (
        cell.shape != (3, 3)
        or not np.isfinite(cell).all()
        or abs(np.linalg.det(cell)) < 1.0e-8
    ):
        raise ValueError(tr("晶胞参数无效。"))
    inv = np.linalg.inv(cell)
    flags = np.asarray(periodic, bool)
    if flags.shape != (3,):
        raise ValueError(tr("请指定周期方向。"))
    fractional = points @ inv
    wrapped = fractional - np.floor(fractional) * flags
    centers = wrapped @ cell
    r = np.array([lookup(s)["rcov"] for s in symbols])
    limit = float(cutoff or 2 * max(r, default=0.0) + 0.45)
    maximum = np.ceil(limit * np.linalg.norm(inv, axis=0)).astype(int) * flags
    if (
        np.any(maximum < 0)
        or np.any(maximum > 499)
        or math.prod(int(2 * m + 1) for m in maximum) > 1000
    ):
        raise ValueError(tr("周期像过多，请检查晶胞和截断距离。"))
    grid = defaultdict(list)
    shifts = list(product((-1, 0, 1), repeat=3))
    for i, c in enumerate(np.floor(centers / limit).astype(int)):
        grid[tuple(c)].append(i)
    links = defaultdict(list)
    existing = {tuple(sorted(e)) for e in edges}
    used = set()
    for offset in product(*(range(-v, v + 1) for v in maximum)):
        checkpoint()
        delta = np.asarray(offset)
        other = centers + delta @ cell
        for i, cell_id in enumerate(np.floor(other / limit).astype(int)):
            if not i % 128:
                checkpoint()
            for shift in shifts:
                for j in grid.get(tuple(cell_id + shift), ()):
                    if i > j or i == j and not any(offset):
                        continue
                    d = np.linalg.norm(other[i] - centers[j])
                    if 0.4 < d <= float(cutoff or r[i] + r[j] + 0.45):
                        links[i].append((j, -delta))
                        links[j].append((i, delta))
                        if i != j:
                            existing.add((i, j))
                            used.add((i, j))
    for i, j in existing - used:
        off = -np.rint(wrapped[j] - wrapped[i]).astype(int) * flags
        links[i].append((j, off))
        links[j].append((i, -off))
    offsets = {}
    infinite = set()
    for start in range(len(symbols)):
        if start in offsets:
            continue
        offsets[start] = np.zeros(3, dtype=int)
        pending = [start]
        current = set()
        cycle = False
        while pending:
            i = pending.pop()
            current.add(i)
            for j, t in links[i]:
                reach = offsets[i] + t
                if j in offsets:
                    cycle |= bool(np.any(offsets[j] != reach))
                else:
                    offsets[j] = reach
                    pending.append(j)
        if cycle:
            infinite.update(current)
    coherent = np.array([(v + offsets[i]) @ cell for i, v in enumerate(wrapped)])
    return coherent, sorted(existing), infinite


def distances(xyz, mode, selection=(), *, center=None, direction=None, cell=None):
    pts = np.asarray(xyz, dtype=float)
    sample = pts[list(selection)] if len(selection) else pts
    origin = (
        np.asarray(center, dtype=float) if center is not None else sample.mean(axis=0)
    )
    if mode == "radial":
        return np.linalg.norm(pts - origin, axis=1)
    if mode == "miller":
        if cell is None or direction is None:
            raise ValueError(tr("请先核对晶胞并输入晶面指数。"))
        lattice = np.asarray(cell, dtype=float)
        if (
            lattice.shape != (3, 3)
            or abs(np.linalg.det(lattice)) < 1.0e-8
            or not np.allclose(direction, np.rint(direction), atol=1.0e-9)
        ):
            raise ValueError(tr("请先核对晶胞并输入晶面指数。"))
        direction = np.linalg.solve(lattice, np.asarray(direction, dtype=float))
    elif direction is None:
        if len(selection) == 2 and mode in ("axis", "height"):
            direction = sample[1] - sample[0]
        elif len(sample) >= 3:
            _, s, v = np.linalg.svd(sample - sample.mean(axis=0), full_matrices=False)
            if s[1] < 1.0e-8:
                raise ValueError(tr("请选择三个不共线的原子。"))
            if len(selection) == 3 and mode == "plane":
                direction = np.cross(sample[1] - sample[0], sample[2] - sample[0])
            else:
                direction = v[-1] if mode == "plane" or s[2] < s[1] * 0.2 else v[0]
                direction *= np.sign(direction[np.argmax(np.abs(direction))])
        else:
            raise ValueError(tr("请指定轴或平面。"))
    v = np.asarray(direction, dtype=float)
    if not np.isfinite(v).all() or np.linalg.norm(v) < 1.0e-10:
        raise ValueError(tr("请指定轴或平面。"))
    v = v / np.linalg.norm(v)
    projected = (pts - origin) @ v
    return (
        np.linalg.norm(pts - origin - projected[:, None] * v, axis=1)
        if mode == "axis"
        else projected
    )


def layers(values, tolerance, ids=None):
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError(tr("距离上限须为正数。"))
    ids = range(len(values)) if ids is None else ids
    result = []
    for i in sorted(ids, key=lambda k: values[k]):
        if not np.isfinite(values[i]):
            continue
        if not result or values[i] - values[result[-1][0]] > tolerance:
            result.append([])
        result[-1].append(i)
    return [
        named(
            tr("第 {n} 层", n=idx + 1),
            row,
            detail=f"{values[row[0]]:.3f} – {values[row[-1]]:.3f} Å",
            layer=idx + 1,
        )
        for idx, row in enumerate(result)
    ]


def exposure_groups(symbols, points, probe=1.4):
    """Probe-centre occupancy and exterior flood fill distinguish enclosed voids."""
    points = np.asarray(points, float)
    radii = np.array([lookup(s)["rvdw"] for s in symbols]) + probe
    step = max(0.28, float(np.ptp(points, axis=0).max()) / 120)
    lower = points.min(axis=0) - max(radii) - 3 * step
    shape = (np.ceil((points.max(axis=0) + max(radii) - lower) / step) + 4).astype(int)
    occupied = np.zeros(tuple(shape), bool)
    regions = []
    for i, (point, radius) in enumerate(zip(points, radii)):
        if not i % 32:
            checkpoint()
        c = (point - lower) / step
        lo = np.floor(c - radius / step - 1).astype(int)
        hi = np.ceil(c + radius / step + 1).astype(int)
        slices = tuple(slice(a, b + 1) for a, b in zip(lo, hi))
        q = np.ogrid[slices]
        d2 = sum((x - pos) ** 2 for x, pos in zip(q, c))
        occupied[slices] |= d2 <= (radius / step) ** 2
        regions.append((slices, c, radius))
    exterior = np.zeros_like(occupied)
    for axis in range(3):
        for i in (0, -1):
            np.swapaxes(exterior, axis, 0)[i] = True
    for _ in range(sum(shape)):
        checkpoint()
        grown = exterior.copy()
        for axis in range(3):
            a, b = grown.swapaxes(0, axis), exterior.swapaxes(0, axis)
            a[1:] |= b[:-1]
            a[:-1] |= b[1:]
        grown[occupied] = False
        if np.array_equal(grown, exterior):
            break
        exterior = grown
    outside, inside, cavity = [], [], []
    for i, (slices, c, radius) in enumerate(regions):
        if not i % 32:
            checkpoint()
        shell = (
            sum((x - pos) ** 2 for x, pos in zip(np.ogrid[slices], c))
            <= ((radius + step) / step) ** 2
        )
        if np.any(shell & exterior[slices]):
            outside.append(i)
        else:
            inside.append(i)
        if np.any(shell & ~exterior[slices] & ~occupied[slices]):
            cavity.append(i)
    return [
        named(name, ids, detail=f"r = {probe:.2f} Å · h = {step:.2f} Å")
        for name, ids in (
            (tr("外表面"), outside),
            (tr("内部"), inside),
            (tr("内腔表面"), cavity),
        )
        if ids
    ]
