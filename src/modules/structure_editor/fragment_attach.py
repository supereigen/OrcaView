"""Select an atom or ring-centre site and place a rigid fragment."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
import math
from numbers import Integral

import numpy as np

from core.elements import category as element_category, lookup as element_lookup

from .chemistry import COORDINATION_METALS
from .model import Structure, covalent_radius

_METAL_CATEGORIES = frozenset({
    "transition",
    "lanthanide",
    "actinide",
    "alkali",
    "alkaline_earth",
    "post_transition",
})
_DEFAULT_RING_RADII = {3: 0.87, 4: 1.04, 5: 1.21, 6: 1.39, 7: 1.61, 8: 1.83}
_ETA_DELTA = {5: -0.03, 6: 0.05}
_PI_VDW_HALF = 1.70  # 芳香环 π 电子云半厚度（约等于碳的 van der Waals 半径 1.70 Å）


def _is_metal_anchor(symbol: str) -> bool:
    sym = symbol.strip().capitalize()
    if not sym:
        return False
    return sym in COORDINATION_METALS or element_category(sym) in _METAL_CATEGORIES


@dataclass(frozen=True)
class FragmentSite:
    atom: int
    hydrogen: int | None


@dataclass(frozen=True)
class RingSite:
    """An index into the planar rings of a fragment template."""

    ring: int


def _small_ring_candidates(neighbours: list[list[int]]) -> Iterator[tuple[int, ...]]:
    for root, adjacent in enumerate(neighbours):
        if len(adjacent) < 2:
            continue
        paths = {root: (root,)}
        pending = [root]
        for atom in pending:
            path = paths[atom]
            if len(path) == 5:
                continue
            for neighbour in neighbours[atom]:
                if neighbour > root and neighbour not in paths:
                    paths[neighbour] = path + (neighbour,)
                    pending.append(neighbour)

        # Any cycle of length <= 8 splits into cycles made from its edges and
        # shortest tree paths of depth <= 4. If paths share a branch, their
        # cycle is spanned when considering larger minimum atom indices.
        for atom in pending[1:]:
            first = paths[atom]
            for neighbour in neighbours[atom]:
                if neighbour <= atom or neighbour not in paths:
                    continue
                second = paths[neighbour]
                if first[1] == second[1] or len(first) + len(second) > 9:
                    continue
                cycle = first + second[:0:-1]
                if cycle[1] > cycle[-1]:
                    cycle = cycle[:1] + cycle[:0:-1]
                yield cycle


def _fit_plane(positions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    centroid = positions.mean(axis=0)
    _, _, axes = np.linalg.svd(positions - centroid, full_matrices=False)
    return centroid, axes[-1]


def ring_geometry(frag: Structure, ring) -> tuple[np.ndarray, np.ndarray]:
    """Return the centroid and unit normal of the indexed ring atoms."""
    return _fit_plane(np.asarray([frag.atoms[i].position for i in ring], dtype=float))


def planar_rings(frag: Structure, *, tol: float = 0.12) -> list[tuple[int, ...]]:
    """Return planar 3–8 atom cycles from a minimum heavy-atom cycle basis.

    Cycles start at their smallest atom index and are sorted by size and atom set.
    The tolerance is the maximum deviation from the best-fit plane in ångströms.
    """
    neighbours = [[] for _ in frag.atoms]
    edge_indices = {}
    for bond in frag.bonds():
        i, j = sorted((bond.i, bond.j))
        if i != j and frag.symbol(i) != "H" and frag.symbol(j) != "H":
            edge_indices[i, j] = len(edge_indices)
            neighbours[i].append(j)
            neighbours[j].append(i)
    for adjacent in neighbours:
        adjacent.sort()

    cycles = _small_ring_candidates(neighbours)
    positions = np.asarray([atom.position for atom in frag.atoms], dtype=float)
    pivots: dict[int, int] = {}
    rings = []
    for cycle in sorted(cycles, key=lambda ring: (len(ring), sorted(ring), ring)):
        # Each bit represents a bond. Keep independent cycles in length order
        # before testing planarity so a fused perimeter cannot replace a ring.
        edges = 0
        for i, j in zip(cycle, cycle[1:] + cycle[:1]):
            edges |= 1 << edge_indices[min(i, j), max(i, j)]
        while edges and edges.bit_length() in pivots:
            edges ^= pivots[edges.bit_length()]
        if edges:
            pivots[edges.bit_length()] = edges
            points = positions[list(cycle)]
            centroid, normal = _fit_plane(points)
            if np.max(np.abs((points - centroid) @ normal)) <= tol:
                rings.append(cycle)
    return rings


def default_eta_distance(
    anchor_symbol: str,
    ring_size: int,
    *,
    ring_radius: float | None = None,
) -> float:
    """Estimate the perpendicular anchor-to-ring-centroid distance in ångströms.

    - Metal anchors use haptic M–ring coordination geometry (e.g. Fe–η⁵-Cp ≈ 1.65 Å,
      Cr–η⁶-benzene ≈ 1.70 Å, Ru–η⁵-Cp ≈ 1.83 Å).
    - Non-metal anchors (C, N, O, H, halogens, etc.) do not form short organometallic
      η-bonds; use non-covalent X···π van der Waals contact height (e.g. C···π = 3.40 Å,
      H···π = 2.90 Å) so the ring sits at a physically reasonable π-stacking distance
      without steric clash or spurious covalent bonds.
    """
    if not _is_metal_anchor(anchor_symbol):
        rvdw = float(element_lookup(anchor_symbol)["rvdw"])
        return max(2.6, min(4.0, round(rvdw + _PI_VDW_HALF, 3)))
    r_ring = float(ring_radius) if ring_radius is not None else _DEFAULT_RING_RADII.get(ring_size, 1.35)
    delta = _ETA_DELTA.get(ring_size, 0.02)
    target_mc = covalent_radius(anchor_symbol) + covalent_radius("C") + delta
    perp_sq = target_mc * target_mc - r_ring * r_ring
    distance = math.sqrt(max(1.50 * 1.50, perp_sq))
    return max(1.55, min(2.80, round(distance, 3)))


def site_candidates(frag: Structure) -> list[int]:
    """Return the sorted non-hydrogen atoms that have a hydrogen neighbour."""
    candidates = set()
    for bond in frag.bonds():
        first_is_h = frag.symbol(bond.i) == "H"
        second_is_h = frag.symbol(bond.j) == "H"
        if first_is_h != second_is_h:
            candidates.add(bond.j if first_is_h else bond.i)
    return sorted(candidates)


def _as_site(site: FragmentSite | tuple | int | None) -> FragmentSite | None:
    if isinstance(site, Integral):
        return FragmentSite(int(site), None)
    if isinstance(site, tuple) and len(site) == 2:
        site = FragmentSite(*site)
    if isinstance(site, FragmentSite) and isinstance(site.atom, Integral):
        return FragmentSite(int(site.atom), site.hydrogen)
    return None


def normalize_site(frag: Structure, site: FragmentSite | tuple | int | None) -> FragmentSite:
    """Repair a selection or use the first capped atom, falling back to atom zero."""
    requested = _as_site(site)
    if requested is not None and 0 <= requested.atom < frag.n_atoms:
        atom, hydrogen = requested.atom, requested.hydrogen
        if frag.symbol(atom) == "H":
            neighbours = frag.neighbors(atom)
            if len(neighbours) == 1:
                return FragmentSite(neighbours[0], atom)
        else:
            if (isinstance(hydrogen, Integral) and hydrogen in frag.neighbors(atom)
                    and frag.symbol(hydrogen) == "H"):
                return FragmentSite(atom, int(hydrogen))
            return FragmentSite(atom, None)

    candidates = site_candidates(frag)
    return FragmentSite(candidates[0] if candidates else 0, None)


def parse_site(frag: Structure, raw) -> FragmentSite | RingSite:
    """Read an atom or ring site, including its JSON representation."""
    if isinstance(raw, RingSite):
        index = raw.ring
    elif isinstance(raw, dict) and "ring" in raw:
        index = raw["ring"]
    elif (isinstance(raw, (list, tuple)) and len(raw) == 2
          and isinstance(raw[0], str) and raw[0] == "ring"):
        index = raw[1]
    else:
        return normalize_site(frag, tuple(raw) if isinstance(raw, list) else raw)

    if isinstance(index, Integral) and 0 <= index < len(planar_rings(frag)):
        return RingSite(int(index))
    return normalize_site(frag, None)


def site_to_json(site: FragmentSite | RingSite):
    """Return the JSON representation of a normalized site."""
    if isinstance(site, RingSite):
        return ["ring", int(site.ring)]
    return [int(site.atom), None if site.hydrogen is None else int(site.hydrogen)]


def _centroid_outward(frag: Structure, origin: np.ndarray) -> np.ndarray:
    heavy = [atom.position for atom in frag.atoms if atom.symbol != "H"]
    positions = np.asarray(heavy or [atom.position for atom in frag.atoms], dtype=float)
    return (origin - positions).mean(axis=0)


def resolve_hydrogen(frag: Structure, site: FragmentSite) -> int | None:
    """Return the selected hydrogen or the one pointing most away from the heavy-atom centroid."""
    hydrogens = sorted(i for i in frag.neighbors(site.atom) if frag.symbol(i) == "H")
    if not hydrogens:
        return None
    if isinstance(site.hydrogen, Integral) and site.hydrogen in hydrogens:
        return int(site.hydrogen)

    origin = np.asarray(frag.atoms[site.atom].position, dtype=float)
    outward = _centroid_outward(frag, origin)
    norm = math.hypot(*outward)
    if norm == 0.0:
        return hydrogens[0]

    outward /= norm
    best = hydrogens[0]
    best_score = -math.inf
    for hydrogen in hydrogens:
        vector = np.asarray(frag.atoms[hydrogen].position, dtype=float) - origin
        length = math.hypot(*vector)
        if length > 0.0:
            score = float((vector / length) @ outward)
            if score > best_score + 1e-12:
                best, best_score = hydrogen, score
    return best


def _rotation(axis: np.ndarray, cosine: float, sine: float) -> np.ndarray:
    """Return the Rodrigues rotation matrix for row vectors."""
    basis = np.eye(3)
    return cosine * basis + sine * np.cross(axis, basis) + (1 - cosine) * np.outer(axis, axis)


def _alignment(outward: np.ndarray, axis: np.ndarray) -> np.ndarray:
    length = math.hypot(*outward)
    if length == 0.0:
        return np.eye(3)
    source = outward / length
    perpendicular = np.cross(source, axis)
    sine = math.hypot(*perpendicular)
    cosine = float(np.clip(source @ axis, -1.0, 1.0))
    if sine > 1e-15:
        return _rotation(perpendicular / sine, cosine, sine)
    if cosine >= 0.0:
        return np.eye(3)

    basis = np.eye(3)[np.argmin(np.abs(source))]
    perpendicular = np.cross(source, basis)
    return _rotation(perpendicular / math.hypot(*perpendicular), -1.0, 0.0)


def _best_torsion(
    offsets: np.ndarray, obstacles: np.ndarray, axis: np.ndarray, steps: int,
) -> np.ndarray:
    best_rotation = np.eye(3)
    best_minimum = -math.inf
    best_repulsion = math.inf
    for step in range(steps):
        angle = math.tau * step / steps
        rotation = _rotation(axis, math.cos(angle), math.sin(angle))
        differences = (offsets @ rotation)[:, None, :] - obstacles[None, :, :]
        squared = np.sum(differences * differences, axis=2)
        minimum = float(squared.min())
        # Squared distances preserve the clearance ordering and give d^-6 by cubing their reciprocals.
        repulsion = float(np.sum((1.0 / squared) ** 3)) if minimum > 0 else math.inf
        same_minimum = math.isclose(minimum, best_minimum, rel_tol=1e-12)
        less_repulsion = repulsion < best_repulsion and not math.isclose(
            repulsion, best_repulsion, rel_tol=1e-12,
        )
        if (minimum > best_minimum and not same_minimum) or (same_minimum and less_repulsion):
            best_rotation, best_minimum, best_repulsion = rotation, minimum, repulsion
    return best_rotation


def _coordinates(values, message: str) -> np.ndarray:
    try:
        coords = np.asarray(values, dtype=float)
    except (TypeError, ValueError) as error:
        raise ValueError(message) from error
    if not np.isfinite(coords).all():
        raise ValueError(message)
    return coords


def _placement_frame(base_pos, direction, distance: float) -> tuple[np.ndarray, np.ndarray]:
    direction_error = "连接方向必须为非零的有限三维向量。"
    axis = _coordinates(direction, direction_error)
    if axis.shape != (3,) or not axis.any():
        raise ValueError(direction_error)
    axis = axis / np.max(np.abs(axis))
    axis /= math.hypot(*axis)
    base_error = "连接起点必须为有限三维坐标。"
    base = _coordinates(base_pos, base_error)
    if base.shape != (3,):
        raise ValueError(base_error)
    return axis, base + axis * distance


def _nearby_obstacles(
    existing_coords, ignore_existing, offsets: np.ndarray, target: np.ndarray,
) -> np.ndarray:
    existing_error = "现有结构的原子坐标必须为每行包含三个有限数值的数组。"
    existing = _coordinates(existing_coords, existing_error)
    if not existing.size:
        return existing
    if existing.ndim != 2 or existing.shape[1] != 3:
        raise ValueError(existing_error)
    ignored = set(ignore_existing)
    reach = float(np.max(np.linalg.norm(offsets, axis=1))) + 4.0
    relative = existing - target
    near = np.linalg.norm(relative, axis=1) <= reach
    included = [i for i in range(len(existing)) if i not in ignored and near[i]]
    return relative[included]


def _apply_placement(
    placed: Structure, offsets: np.ndarray, rotation: np.ndarray, target: np.ndarray,
) -> None:
    for atom, position in zip(placed.atoms, offsets @ rotation + target):
        atom.x, atom.y, atom.z = map(float, position)
    placed.bond_sites = [
        (i, tuple(map(float, np.asarray(vector) @ rotation)), order)
        for i, vector, order in placed.bond_sites
    ]


def build_attachment(
    frag: Structure,
    site: FragmentSite | tuple | int | None,
    *,
    base_pos,
    direction,
    bond_length: float,
    existing_coords=None,
    ignore_existing=(),
    torsion_steps: int = 24,
) -> tuple[Structure, int]:
    """Remove the chosen cap, align the fragment, and scan for the clearest torsion.

    Return the placed copy and its remapped site index. An explicit atom index
    outside the template raises ValueError.
    """
    if not frag.n_atoms:
        raise ValueError("片段模板必须至少包含一个原子。")
    requested = _as_site(site)
    if requested is not None and not 0 <= requested.atom < frag.n_atoms:
        raise ValueError("连接位点的原子索引超出片段模板的范围。")
    if not math.isfinite(bond_length) or bond_length <= 0.0:
        raise ValueError("连接键长必须为有限正数。")

    axis, target = _placement_frame(base_pos, direction, bond_length)

    connection = normalize_site(frag, requested)
    site_index = connection.atom
    hydrogen = resolve_hydrogen(frag, connection)
    origin = np.asarray(frag.atoms[site_index].position, dtype=float)
    if hydrogen is None:
        outward = _centroid_outward(frag, origin)
    else:
        outward = np.asarray(frag.atoms[hydrogen].position, dtype=float) - origin
    rotation = _alignment(outward, -axis)

    placed = frag.copy()
    if hydrogen is not None:
        placed.remove_atom(hydrogen)
        if hydrogen < site_index:
            site_index -= 1
    offsets = np.asarray([atom.position for atom in placed.atoms], dtype=float) - origin

    if existing_coords is not None and torsion_steps > 1 and placed.n_atoms > 1:
        obstacles = _nearby_obstacles(existing_coords, ignore_existing, offsets, target)
        if obstacles.size:
            other_atoms = np.arange(placed.n_atoms) != site_index
            rotation = rotation @ _best_torsion(
                offsets[other_atoms] @ rotation, obstacles, axis, torsion_steps,
            )

    _apply_placement(placed, offsets, rotation, target)
    return placed, site_index


def build_ring_attachment(
    frag: Structure,
    ring: int | RingSite,
    *,
    base_pos,
    direction,
    distance: float | None = None,
    anchor_symbol: str = "Fe",
    existing_coords=None,
    ignore_existing=(),
    torsion_steps: int = 24,
) -> tuple[Structure, tuple[int, ...]]:
    """Place an intact copy along the bond axis and return its ring atom indices."""
    if not frag.n_atoms:
        raise ValueError("片段模板必须至少包含一个原子。")
    index = ring.ring if isinstance(ring, RingSite) else ring
    rings = planar_rings(frag)
    if not isinstance(index, Integral) or not 0 <= index < len(rings):
        raise ValueError("配位位点的环索引超出片段模板的范围。")
    cycle = rings[index]
    centroid, normal = ring_geometry(frag, cycle)
    ring_pts = np.asarray([frag.atoms[i].position for i in cycle], dtype=float)
    ring_radius = float(np.mean(np.linalg.norm(ring_pts - centroid, axis=1)))
    if distance is None:
        distance = default_eta_distance(anchor_symbol, len(cycle), ring_radius=ring_radius)
    if not math.isfinite(distance) or distance <= 0.0:
        raise ValueError("环心配位距离必须为有限正数。")
    axis, target = _placement_frame(base_pos, direction, distance)

    offsets = np.asarray([atom.position for atom in frag.atoms], dtype=float) - centroid
    signed_distances = offsets @ normal
    off_plane = signed_distances[np.abs(signed_distances) > 0.3]
    if math.fsum(off_plane) < 0.0:
        normal = -normal
    rotation = _alignment(normal, axis)

    if existing_coords is not None and torsion_steps > 1:
        obstacles = _nearby_obstacles(existing_coords, ignore_existing, offsets, target)
        if obstacles.size:
            rotation = rotation @ _best_torsion(offsets @ rotation, obstacles, axis, torsion_steps)

    placed = frag.copy()
    _apply_placement(placed, offsets, rotation, target)
    return placed, cycle
