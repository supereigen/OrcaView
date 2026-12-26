"""Isotropic spin-½ spectra. All Hamiltonian terms are in Hz, indices are zero based."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from core.cancellation import checkpoint
from core.i18n import tr
from core.nmr_reference import frequency, normalize, nucleus

from .nmr_lines import observed

SPIN_HALF = frozenset(("H", "C", "F", "P", "15N", "29Si"))
MAX_EXACT = 9
MAX_LINES = 16000
WEAK_RATIO = 10.0


@dataclass(frozen=True)
class Line:
    ppm: float
    area: float
    atoms: tuple[int, ...]
    source: str = "shift"


@dataclass(frozen=True)
class System:
    sites: tuple  # (atom, nucleus, ppm, coordinate)
    couplings: tuple  # (atom, atom, signed Hz)
    partial: bool = False
    conflicts: int = 0


def _identity(row, status):
    return tuple(
        row.get(key, status.get(key)) for key in ("job", "run", "structure_id")
    )


def spin_system(data, sites):
    """Reject conflicting or misidentified pairs before any intensity calculation."""
    status = data.get("nmr_status") or {}
    geometry = data.get("geometry") or []
    blocked, invalid, pairs, ids = set(), set(), {}, {}
    partial = bool(
        status.get("partial_j")
        or status.get("partial_shield")
        or status.get("normal") is False
        or data.get("terminated_normally") is False
    )
    for i, row in enumerate(data.get("nmr") or ()):
        atom = int(row.get("index", i))
        if atom in ids or (
            geometry
            and (
                not 0 <= atom < len(geometry)
                or normalize(geometry[atom].get("symbol"))
                != nucleus(row).lstrip("0123456789")
            )
        ):
            blocked.add(atom)
        ids[atom] = _identity(row, status)
    for row in data.get("nmr_2d") or ():
        if not isinstance(row, dict):
            continue
        a = row.get("atom_a", row.get("atom_i", row.get("i")))
        b = row.get("atom_b", row.get("atom_j", row.get("j")))
        if a is None or b is None:
            continue
        if a == b or a not in sites or b not in sites:
            partial = True
            continue
        key = tuple(sorted((a, b)))
        try:
            j = float(row.get("j_hz", row.get("coupling_hz")))
        except (ValueError, TypeError):
            partial = True
            continue
        if not math.isfinite(j) or row.get("computed") is False:
            partial = True
            continue
        for atom, side in ((a, "a"), (b, "b")):
            el = row.get("element_" + side)
            mass = row.get("isotope_" + side)
            if el and normalize(el) != sites[atom][1].lstrip("0123456789"):
                invalid.add(key)
            if (
                mass
                and nucleus({"element": el or sites[atom][1], "isotope": mass})
                != sites[atom][1]
            ):
                invalid.add(key)
        if (
            a in blocked
            or b in blocked
            or ids.get(a) != ids.get(b)
            or _identity(row, status) != ids.get(a)
            or key in pairs
            and not math.isclose(j, pairs[key], abs_tol=1.0e-8)
        ):
            invalid.add(key)
            continue
        pairs[key] = j
    for key in invalid:
        pairs.pop(key, None)
    if status.get("normal") is False or data.get("terminated_normally") is False:
        pairs.clear()
    return System(
        tuple(sorted((i, v[1], float(v[0]), v[2]) for i, v in sites.items())),
        tuple((a, b, v) for (a, b), v in sorted(pairs.items())),
        bool(partial or invalid or blocked),
        len(invalid) + status.get("conflicts", 0),
    )


def verified_partner(shield, coupling):
    """Require explicit selection and matching indexed geometries, even across methods."""
    a, b = (data.get("geometry") or [] for data in (shield, coupling))
    if (
        not a
        or len(a) != len(b)
        or not coupling.get("nmr_2d")
        or coupling.get("terminated_normally") is not True
        or shield.get("terminated_normally") is not True
        or [x.get("symbol") for x in a] != [x.get("symbol") for x in b]
        or any(shield.get(k) != coupling.get(k) for k in ("charge", "multiplicity"))
    ):
        raise ValueError(
            tr("两次计算的结构、原子顺序或电子态不一致，或计算未正常结束。")
        )

    def points(rows):
        xyz = np.array([[r[k] for k in "xyz"] for r in rows], float)
        return xyz - xyz.mean(axis=0)

    p, q = points(a), points(b)
    if not np.isfinite(p).all() or not np.isfinite(q).all():
        raise ValueError(tr("无效坐标"))
    u, _, vt = np.linalg.svd(p.T @ q)
    u[:, -1] *= np.sign(np.linalg.det(u @ vt))
    if np.max(np.linalg.norm(p @ u @ vt - q, axis=1)) > 0.001:
        raise ValueError(tr("两次计算的原子坐标不匹配。"))
    status = dict(shield.get("nmr_status") or {})
    other = coupling.get("nmr_status") or {}
    for key in ("conflicts", "partial_j", "requested_pairs", "skipped_pairs"):
        status[key] = other.get(key, 0)
    status["paired_file"] = coupling.get("source_file", "")
    return dict(shield, nmr_status=status, nmr_2d=coupling["nmr_2d"])


def _components(atoms, edges):
    todo = set(atoms)
    neighbors = defaultdict(set)
    for (a, b), value in edges.items():
        if value:
            neighbors[a].add(b)
            neighbors[b].add(a)
    while todo:
        node = min(todo)
        todo.remove(node)
        members, pending = {node}, [node]
        while pending:
            children = neighbors[pending.pop()] & todo
            members.update(children)
            todo.difference_update(children)
            pending.extend(children)
        yield sorted(members)


def _pattern(frequency_hz, neighbors):
    """Convolve binomials for equal splittings. Equal shifts never imply equivalence."""
    terms = {0.0: 1.0}
    for j, count in Counter(abs(j) for j in neighbors if j).items():
        checkpoint()
        if len(terms) * (count + 1) > MAX_LINES:
            raise ValueError(tr("跃迁数量过多，请减少耦合核的数量。"))
        distribution = [
            (j * (k - 0.5 * count), math.comb(count, k) / (1 << count))
            for k in range(count + 1)
        ]
        next_terms = defaultdict(float)
        for offset, area in terms.items():
            for delta, factor in distribution:
                next_terms[round(offset + delta, 9)] += factor * area
        terms = next_terms
    return [(frequency_hz + key, terms[key]) for key in sorted(terms)]


def diagonalize(frequencies, nuclei, edges, observe):
    """Block diagonalize H/h = -Σν Iz + ΣJ I·I, detect ΣI+ on the observed channel.

    Unlike spins have separate rotating frames. Retain their high-field secular
    Iz Iz term. No individual attribution is made for a mixed eigenstate.
    """
    size = len(frequencies)
    if not 1 <= size <= MAX_EXACT:
        raise ValueError(tr("强耦合子系统超过 {n} 个自旋，未模拟裂分。", n=MAX_EXACT))
    previous = None
    spectrum = defaultdict(float)
    for weight in range(size + 1):
        checkpoint()
        states = [b for b in range(1 << size) if b.bit_count() == weight]
        indices = {b: i for i, b in enumerate(states)}
        h = np.zeros((len(states), len(states)))
        for row, bits in enumerate(states):
            z = [0.5 if bits & (1 << i) else -0.5 for i in range(size)]
            h[row, row] = -sum(f * m for f, m in zip(frequencies, z))
            for i, j, coupling in edges:
                h[row, row] += coupling * z[i] * z[j]
                if z[i] != z[j] and nuclei[i] == nuclei[j]:
                    h[row, indices[bits ^ (1 << i) ^ (1 << j)]] += 0.5 * coupling
        energies, vectors = np.linalg.eigh(h)
        if previous:
            before, e, v = previous
            raise_op = np.zeros((len(states), len(before)))
            for col, bits in enumerate(before):
                for spin, nu in enumerate(nuclei):
                    if nu == observe and not bits & (1 << spin):
                        raise_op[indices[bits | (1 << spin)], col] = 1.0
            intensity = np.square(vectors.T @ raise_op @ v) / (1 << (size - 1))
            rows, cols = np.nonzero(intensity > 1.0e-13)
            for row, col in zip(rows, cols):
                spectrum[round(float(e[col] - energies[row]), 8)] += float(
                    intensity[row, col]
                )
        previous = states, energies, vectors
    return sorted(spectrum.items())


def _groups(options, atoms, shifts, pairs):
    assignment = {}
    equivalent = {}
    groups = options.get("groups", ())
    for kind, members in groups:
        if (
            not set(members) <= set(atoms)
            or len(set(members)) != len(members)
            or len(members) < 2
            or set(members) & assignment.keys()
            or kind not in ("magnetic", "chemical", "exchange")
        ):
            raise ValueError(tr("等价组须由至少两个不重复的同种核组成。"))
        center = sum(shifts[i] for i in members) / len(members)
        for i in members:
            shifts[i] = center
            assignment[i] = tuple(sorted(members))
            if kind != "chemical":
                equivalent[i] = tuple(sorted(members))
    # Exchange is an explicit assumption about dynamics, never inferred from δ.
    for kind, members in groups:
        if kind != "exchange":
            continue
        for other in shifts.keys() - set(members):
            keys = [tuple(sorted((i, other))) for i in members]
            values = [pairs[k] for k in keys if k in pairs]
            if values:
                for k in keys:
                    if k in pairs:
                        pairs[k] = sum(values) / len(values)
    for kind, members in groups:
        if kind != "magnetic" or options["mode"] == "plain":
            continue
        for other in shifts.keys() - set(members):
            values = [pairs.get(tuple(sorted((i, other)))) for i in members]
            known = [v for v in values if v is not None]
            if known and (len(known) < len(values) or max(known) - min(known) > 1.0e-6):
                raise ValueError(tr("组内原子对其他核的 J 不一致，不能作为磁等价核。"))
    return assignment, equivalent


def model(system, nu, options):
    """Select partners, check coverage and keep an explicit zero distinct from a missing J."""
    target = [i for i, symbol, _, _ in system.sites if symbol == nu]
    types = {i: symbol for i, symbol, _, _ in system.sites}
    shifts = {i: ppm for i, _, ppm, _ in system.sites}
    links = {nu}
    for a, b, _ in system.couplings:
        if nu in (types[a], types[b]):
            links.update([types[a], types[b]])
    links.difference_update(set(options.get("decouple", ())) - {nu})
    if nu != "C" and not options.get("carbon_satellites", False):
        links.discard("C")
    shifts = {k: v for k, v in shifts.items() if types[k] in links}
    pairs = {(a, b): j for a, b, j in system.couplings if a in shifts and b in shifts}
    assignment, groups = _groups(options, target, shifts, pairs)
    # An explicitly magnetically equivalent group does not split itself.
    pairs = {
        (a, b): v for (a, b), v in pairs.items() if not (a in groups and b in groups[a])
    }
    missing = system.partial or bool(system.conflicts)
    required = (
        len(target) * (len(shifts) - len(target)) + len(target) * (len(target) - 1) // 2
    )
    required -= sum(len(g) * (len(g) - 1) // 2 for g in set(groups.values()))
    observed_count = sum(1 for a, b in pairs if types[a] == nu or types[b] == nu)
    missing |= observed_count < required
    return shifts, types, target, pairs, assignment, groups, missing, observed_count


def status(system, nu, options):
    if not system.couplings:
        return "conflict" if system.conflicts else "none"
    shifts, types, _, _, _, _, missing, count = model(system, nu, options)
    if not count:
        return (
            "decoupled"
            if any(nu in (types[a], types[b]) for a, b, _ in system.couplings)
            else "none"
        )
    if any(types[i] not in SPIN_HALF for i in shifts):
        return "unsupported"
    return "partial" if missing else "ready"


def plain(system, nu, options):
    positions = {i: x for i, t, x, _ in system.sites if nu == t}
    if not options.get("groups"):
        return tuple(Line(x, 1.0, (idx,)) for idx, x in positions.items())
    members, _ = _groups(dict(options, mode="plain"), positions, positions, {})
    return tuple(
        Line(x, float(len(members.get(i, (i,)))), members.get(i, (i,)))
        for i, x in positions.items()
        if i == members.get(i, (i,))[0]
    )


def solve(system, nu, options):
    """Do not include FWHM, axis range or colours in the expensive spin cache key."""
    if options["mode"] == "plain":
        return plain(system, nu, options)
    return _solve(
        system,
        nu,
        options["mode"],
        options["field"],
        observed(nu, options),
        tuple(options["groups"]),
        tuple(options["decouple"]),
        options["carbon_satellites"],
    )


@lru_cache(maxsize=12)
def _solve(system, nu, mode, field, mhz, groups, decouple, carbon):
    checkpoint()
    opts = {
        "mode": mode,
        "groups": groups,
        "decouple": decouple,
        "carbon_satellites": carbon,
    }
    state = status(system, nu, opts)
    if state == "partial" and mode != "partial":
        raise ValueError(tr("J 数据不完整，未模拟裂分。"))
    if state == "unsupported" or not mhz:
        raise ValueError(tr("仅支持已知观测频率的自旋 ½ 核。"))
    if state not in ("ready", "partial"):
        raise ValueError(tr("未读取到可用的 J 耦合常数。"))
    shifts, types, target, pairs, assigned, equivalent, _, _ = model(system, nu, opts)
    offsets = {i: (v if axis == "δ" else -v) for i, _, v, axis in system.sites}
    signs = {i: 1 if axis == "δ" else -1 for i, _, _, axis in system.sites}
    for i, value in shifts.items():
        offsets[i] = (
            value * signs[i] * (mhz if types[i] == nu else frequency(types[i], field))
        )
    # First order requires well-separated resonances for each homonuclear edge.
    output = []
    weak = defaultdict(float)
    for comp in _components(shifts, pairs):
        checkpoint()
        detector = tuple(i for i in comp if types[i] == nu)
        if not detector:
            continue
        local = {i: n for n, i in enumerate(comp)}
        edges = [
            (a, b, v) for (a, b), v in pairs.items() if a in local and b in local and v
        ]
        strong = any(
            types[i] == types[j] and abs(offsets[i] - offsets[j]) < WEAK_RATIO * abs(v)
            for i, j, v in edges
        )
        if (mode == "exact" or strong) and edges:
            if state == "partial" and mode != "partial":
                raise ValueError(tr("J 数据不完整，未模拟裂分。"))
            lines = diagonalize(
                [offsets[i] for i in comp],
                [types[i] for i in comp],
                [(local[a], local[b], v) for a, b, v in edges],
                nu,
            )
            ids = tuple(sorted({a for i in detector for a in assigned.get(i, (i,))}))
            for hz, weight in lines:
                output.append(Line(signs[detector[0]] * hz / mhz, weight, ids, "spin"))
        else:
            for i in detector:
                couplings = [v for a, b, v in edges if i in (a, b)]
                members = equivalent.get(i, (i,))
                if not couplings and i in assigned:
                    members = assigned[i]
                for hz, weight in _pattern(offsets[i], couplings):
                    weak[signs[i] * hz / mhz, members] += weight
        if len(output) + len(weak) > MAX_LINES:
            raise ValueError(tr("跃迁数量过多，请减少耦合核的数量。"))
    output.extend(Line(x, v, group, "first") for (x, group), v in weak.items())
    if not output or not math.isclose(
        sum(t.area for t in output), len(target), rel_tol=1.0e-7
    ):
        raise ValueError(tr("跃迁强度校验失败，未模拟裂分。"))
    return tuple(sorted(output, key=lambda line: (line.ppm, line.atoms)))
