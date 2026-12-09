"""Coordinate frames, drag calculations, and mesh geometry for a 3D gimbal."""

from __future__ import annotations

import math

import numpy as np


__all__ = [
    "rotation_matrix",
    "compute_gizmo_radius",
    "compute_pivot",
    "compute_frame_basis",
    "snap_value",
    "solve_planar_delta",
    "compute_ring_rotation_step",
    "build_cone_mesh",
    "build_ring_points",
    "build_plane_quad",
    "build_rotation_sector",
    "align_basis_to_bond",
    "build_local_arc_points",
    "build_quadrant_wing_points",
    "linear_ruler_spec",
    "evaluate_linear_snap",
    "evaluate_angular_snap",
    "grazing_angle_deg",
    "update_proxy_hysteresis",
    "proxy_ring_direction_sign",
    "compute_proxy_ring_step",
]


def _unit(vector: np.ndarray) -> np.ndarray | None:
    """Normalize a finite nonzero vector without squaring its original scale."""
    vector = np.asarray(vector, dtype=np.float64)
    scale = np.max(np.abs(vector))
    if scale == 0.0 or not np.isfinite(scale):
        return None
    scaled = vector / scale
    return scaled / np.linalg.norm(scaled)


def _complete_basis(e0: np.ndarray) -> np.ndarray:
    """Complete a unit X axis using the least aligned world axis as the Y hint."""
    reference = np.eye(3)[np.argmin(np.abs(e0))]
    e2 = np.cross(e0, reference)
    e2 /= np.linalg.norm(e2)
    e1 = np.cross(e2, e0)
    return np.stack((e0, e1, e2))


def rotation_matrix(axis: np.ndarray, angle_deg: float) -> np.ndarray:
    """Return the right-handed Rodrigues matrix for column vectors, in degrees."""
    direction = _unit(axis)
    if direction is None:
        return np.eye(3)
    x, y, z = direction
    skew = np.array(((0.0, -z, y), (z, 0.0, -x), (-y, x, 0.0)))
    angle = math.radians(math.remainder(angle_deg, 360.0))
    # The half-angle form retains precision in 1 - cos(angle) near zero.
    return np.eye(3) + math.sin(angle) * skew + (
        2.0 * math.sin(angle / 2.0) ** 2
    ) * (skew @ skew)


def compute_gizmo_radius(
    points: np.ndarray, center: np.ndarray, px_per_ang: float = 0.0,
    target_px: float = 84.0,
) -> float:
    """Return a radius in angstroms using screen scale or the selection extent."""
    if math.isfinite(px_per_ang) and px_per_ang > 1e-6:
        return float(np.clip(target_px / px_per_ang, 0.14, 120.0))
    max_dist = 0.0
    if len(points):
        with np.errstate(over="ignore"):
            offsets = np.asarray(points, dtype=np.float64) - center
            max_dist = np.hypot.reduce(offsets, axis=1).max()
    return float(np.clip(max_dist * 0.72 + 0.45, 0.85, 6.0))


def compute_pivot(
    coords: np.ndarray, indices: list[int] | np.ndarray, mode: str = "centroid",
) -> np.ndarray:
    """Return an independent float64 pivot. An empty selection uses the origin."""
    if mode == "origin" or len(indices) == 0:
        return np.zeros(3, dtype=np.float64)
    coords = np.asarray(coords, dtype=np.float64)
    if mode == "first_atom":
        return coords[indices[0]].copy()
    selected = coords[indices]
    with np.errstate(over="ignore", invalid="ignore"):
        centroid = selected.mean(axis=0)
    if not np.isfinite(centroid).all() and np.isfinite(selected).all():
        # A finite mean can survive even when the intermediate sum overflows.
        _, exponents = np.frexp(np.max(np.abs(selected), axis=0))
        centroid = np.ldexp(np.ldexp(selected, -exponents).mean(axis=0), exponents)
    return centroid


def _offsets(points: np.ndarray, origin: np.ndarray) -> np.ndarray:
    """Return differences up to a common positive scale for frame calculations."""
    with np.errstate(over="ignore"):
        offsets = points - origin
    if np.isinf(offsets).any():
        offsets = points * 0.5 - origin * 0.5
    return offsets


def _orient(axis: np.ndarray) -> np.ndarray:
    """Choose the sign using the first largest-magnitude Cartesian component."""
    return -axis if axis[np.argmax(np.abs(axis))] < 0.0 else axis


def compute_frame_basis(
    coords: np.ndarray, indices: list[int] | np.ndarray,
    bonds: list[tuple[int, int]] | tuple = (), frame: str = "world",
    view_axes: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """Return right-handed world-space X, Y, Z axes as rows of a float64 matrix.

    View frames preserve camera right and orthogonalize camera up. Local frames
    follow a bond, an ordered atom pair, or the principal axes of a selection.
    An undefined frame defaults to world axes.
    """
    if frame == "view" and view_axes is not None:
        axes = np.asarray(view_axes, dtype=np.float64)
        if axes.shape == (3, 3) and np.isfinite(axes).all():
            right, up = _unit(axes[0]), _unit(axes[1])
            if right is not None and up is not None:
                normal = np.cross(right, up)
                length = np.linalg.norm(normal)
                if length > 1e-12:
                    normal /= length
                    return np.stack((right, np.cross(normal, right), normal))
    if frame != "local" or len(indices) == 0:
        return np.eye(3)

    coords = np.asarray(coords, dtype=np.float64)
    first = indices[0]
    if len(indices) <= 2:
        if len(indices) == 2:
            neighbors = [indices[1]]
        else:
            neighbors = sorted(
                b if a == first else a for a, b in bonds if a == first or b == first
            )
        for j in neighbors:
            offset = _offsets(coords[j], coords[first])
            if math.hypot(*offset) > 1e-6:
                direction = _unit(offset)
                if direction is not None:
                    return _complete_basis(direction)
        return np.eye(3)

    offsets = _offsets(coords[indices], coords[first])
    scale = np.max(np.abs(offsets))
    if scale == 0.0 or not np.isfinite(scale):
        return np.eye(3)
    offsets /= scale
    centered = offsets - offsets.mean(axis=0)
    # Omitting the covariance divisor leaves eigenvectors and eigenvalue ratios intact.
    values, vectors = np.linalg.eigh(centered.T @ centered)
    e0 = _orient(vectors[:, -1])
    if values[-2] <= 1e-10 * values[-1]:
        return _complete_basis(e0)
    normal = np.cross(e0, vectors[:, -2])
    normal /= np.linalg.norm(normal)
    e1 = _orient(np.cross(normal, e0))
    e2 = np.cross(e0, e1)
    return np.stack((e0, e1, e2 / np.linalg.norm(e2)))


def snap_value(value: float, step: float, enabled: bool) -> float:
    """Snap to the nearest positive step using round-to-even ties when enabled."""
    if enabled and step > 0.0:
        quotient = float(value) / float(step)
        if math.isfinite(quotient):
            return float(round(quotient) * step)
    return float(value)


def solve_planar_delta(
    delta_px: np.ndarray, p_u: np.ndarray, p_v: np.ndarray, min_sin: float = 0.08,
) -> tuple[float, float]:
    """Resolve a pixel drag into angstroms along two projected plane axes.

    Return zero motion for short axes or an included angle too close to edge-on.
    """
    u = np.asarray(p_u, dtype=np.float64)
    v = np.asarray(p_v, dtype=np.float64)
    # Scale each determinant column independently to keep its products bounded.
    su, sv = float(np.max(np.abs(u))), float(np.max(np.abs(v)))
    if not (math.isfinite(su) and math.isfinite(sv)) or min(su, sv) == 0.0:
        return 0.0, 0.0
    ux, uy = u / su
    vx, vy = v / sv
    lu, lv = math.hypot(ux, uy), math.hypot(vx, vy)
    det = ux * vy - uy * vx
    if su < 1e-4 / lu or sv < 1e-4 / lv or det == 0.0 or abs(det) / (lu * lv) < min_sin:
        return 0.0, 0.0
    dx, dy = np.asarray(delta_px, dtype=np.float64)
    du = (dx * vy - dy * vx) / su / det
    dv = (ux * dy - uy * dx) / sv / det
    return float(du), float(dv)


def compute_ring_rotation_step(
    pos_px: np.ndarray, center_px: np.ndarray, prev_angle_rad: float | None,
    prev_total_deg: float, axis_world: np.ndarray, view_out_world: np.ndarray,
    start_px: np.ndarray | None = None, tangent_px: np.ndarray | None = None,
    grazing_cos: float = 0.22,
) -> tuple[float, float | None]:
    """Accumulate right-handed degrees from a Y-down screen drag.

    Face-on drags unwrap successive polar angles. Grazing drags measure total
    travel from the start along the projected tangent (pixels per radian).
    """
    pos = np.asarray(pos_px, dtype=np.float64)
    cos_v = float(np.dot(np.asarray(axis_world, dtype=np.float64), view_out_world))
    if abs(cos_v) >= grazing_cos:
        r = pos - center_px
        if math.hypot(*r) < 6.0:
            return prev_total_deg, prev_angle_rad
        angle = math.atan2(r[1], r[0])
        if prev_angle_rad is None:
            return prev_total_deg, angle
        delta = (angle - prev_angle_rad + math.pi) % math.tau - math.pi
        sign = -1.0 if cos_v >= 0.0 else 1.0
        return prev_total_deg + math.degrees(sign * delta), angle

    if start_px is not None and tangent_px is not None:
        tangent = np.asarray(tangent_px, dtype=np.float64)
        scale = float(np.max(np.abs(tangent)))
        if scale > 0.0 and math.isfinite(scale):
            scaled = tangent / scale
            squared = float(np.dot(scaled, scaled))
            if scale > 1e-3 / math.sqrt(squared):
                rad = float(np.dot((pos - start_px) / scale, scaled) / squared)
                return math.degrees(rad), None
    return prev_total_deg, prev_angle_rad


def build_cone_mesh(
    tip: np.ndarray, base: np.ndarray, radius: float, segments: int = 16,
) -> tuple[np.ndarray, np.ndarray]:
    """Build an outward-wound, capped cone. A zero-height cone has no mesh."""
    tip = np.asarray(tip, dtype=np.float64)
    base = np.asarray(base, dtype=np.float64)
    axis = _unit(_offsets(tip, base))
    if axis is None:
        return np.empty((0, 3), np.float32), np.empty((0, 3), np.int32)
    segments = max(3, segments)
    basis = _complete_basis(axis)
    ring = build_ring_points(base, radius, basis, 0, segments)[:-1]
    verts = np.vstack((tip, base, ring)).astype(np.float32)
    current = np.arange(2, segments + 2, dtype=np.int32)
    following = np.roll(current, -1)
    sides = np.column_stack((np.zeros_like(current), current, following))
    cap = np.column_stack((np.ones_like(current), following, current))
    return verts, np.vstack((sides, cap))


def build_ring_points(
    center: np.ndarray, radius: float, basis: np.ndarray, axis: int, n_seg: int = 72,
) -> np.ndarray:
    """Sample a ring about a basis row, repeating its first vertex to close it."""
    basis = np.asarray(basis, dtype=np.float64)
    u, v = basis[(axis + 1) % 3], basis[(axis + 2) % 3]
    angles = np.linspace(0.0, math.tau, n_seg + 1)[:, None]
    ring = center + radius * (np.cos(angles) * u + np.sin(angles) * v)
    ring[-1] = ring[0]
    return ring.astype(np.float32)


def build_plane_quad(
    center: np.ndarray, basis: np.ndarray, plane_axis: int, r_min: float, r_max: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build the closed outline, four vertices, and two triangles of a plane handle."""
    basis = np.asarray(basis, dtype=np.float64)
    u, v = basis[(plane_axis + 1) % 3], basis[(plane_axis + 2) % 3]
    corners = np.array(((r_min, r_min), (r_max, r_min), (r_max, r_max), (r_min, r_max)))
    verts = (center + corners @ np.stack((u, v))).astype(np.float32)
    faces = np.array(((0, 1, 2), (0, 2, 3)), dtype=np.int32)
    return verts[[0, 1, 2, 3, 0]], verts, faces


def build_rotation_sector(
    center: np.ndarray, radius: float, basis: np.ndarray, axis: int,
    start_dir_world: np.ndarray, angle_deg: float, max_seg: int = 48,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build a signed triangle fan and rim, capped at one full turn.

    Sweeps below 0.25 degrees are empty. An axial or zero start direction
    defaults to the first in-plane basis row.
    """
    if abs(angle_deg) < 0.25:
        return (np.empty((0, 3), np.float32), np.empty((0, 3), np.int32),
                np.empty((0, 3), np.float32))
    basis = np.asarray(basis, dtype=np.float64)
    normal = basis[axis]
    start = _unit(start_dir_world)
    if start is not None:
        projected = np.cross(np.cross(normal, start), normal)
        length = np.linalg.norm(projected)
        start = projected / length if length > 1e-12 else None
    if start is None:
        start = basis[(axis + 1) % 3]
    sweep = float(np.clip(angle_deg, -360.0, 360.0))
    segments = max(1, math.ceil(max_seg * (abs(sweep) / 360.0)))
    angles = np.linspace(0.0, sweep, segments + 1)
    arc = np.stack([rotation_matrix(normal, angle) @ start for angle in angles])
    rim = (center + radius * arc).astype(np.float32)
    verts = np.vstack((center, rim)).astype(np.float32)
    current = np.arange(1, segments + 1, dtype=np.int32)
    faces = np.column_stack((np.zeros_like(current), current, current + 1))
    if sweep < 0.0:
        faces = faces[:, [0, 2, 1]].copy()
    return verts, faces, rim


def align_basis_to_bond(p0: np.ndarray, p1: np.ndarray) -> np.ndarray:
    """Return a right-handed row basis with local Z pointing from p0 to p1."""
    with np.errstate(over="ignore", invalid="ignore"):
        bond = np.asarray(p1, dtype=np.float64) - np.asarray(p0, dtype=np.float64)
    length = math.hypot(*bond)
    if not math.isfinite(length) or length <= 1e-8:
        return np.eye(3)
    # Completing from Z puts the least-aligned world axis's projection along X.
    z, x, y = _complete_basis(bond / length)
    return np.stack((x, y, z))


def build_local_arc_points(
    center: np.ndarray, radius: float, basis: np.ndarray, axis: int,
    start_deg: float = 10.0, end_deg: float = 80.0, n_seg: int = 28,
) -> np.ndarray:
    """Sample an arc from the first in-plane basis row toward the second."""
    basis = np.asarray(basis, dtype=np.float64)
    u, v = basis[(axis + 1) % 3], basis[(axis + 2) % 3]
    angles = np.linspace(math.radians(start_deg), math.radians(end_deg), n_seg + 1)[:, None]
    return np.asarray(center, dtype=np.float64) + float(radius) * (np.cos(angles) * u + np.sin(angles) * v)


def build_quadrant_wing_points(
    center: np.ndarray, basis: np.ndarray, plane_axis: int, r_inner: float,
    r_outer: float, start_deg: float = 8.0, end_deg: float = 82.0, n_seg: int = 16,
) -> np.ndarray:
    """Trace the outer arc and return along the inner arc, with implicit closure."""
    outer = build_local_arc_points(center, r_outer, basis, plane_axis, start_deg, end_deg, n_seg)
    inner = build_local_arc_points(center, r_inner, basis, plane_axis, end_deg, start_deg, n_seg)
    return np.vstack((outer, inner))


def linear_ruler_spec(
    px_per_ang: float, current_ang: float, min_span_px: float = 180.0,
) -> dict:
    """Choose tick intervals and outward-snapped limits for a translation ruler."""
    tiers = (
        (0.1, 0.5, 1.0), (0.2, 1.0, 2.0), (0.5, 1.0, 5.0),
        (1.0, 5.0, 10.0), (2.0, 10.0, 20.0), (5.0, 25.0, 50.0),
    )
    for index, (_, _, major) in enumerate(tiers):
        if major * px_per_ang >= 44.0:
            break
    if abs(current_ang) > 8.0 * major and index + 1 < len(tiers):
        index += 1
    minor, medium, major = tiers[index]
    margin = max(0.5 * min_span_px / max(px_per_ang, 1e-4), 0.6 * major)
    return {
        "minor": minor, "medium": medium, "major": major,
        "v_min": math.floor((min(0.0, current_ang) - margin) / minor) * minor,
        "v_max": math.ceil((max(0.0, current_ang) + margin) / minor) * minor,
    }


def evaluate_linear_snap(
    raw_ang: float, dist_px: float, px_per_ang: float, track_radius_px: float = 18.0,
    force_snap: bool = False,
) -> tuple[float, bool, float]:
    """Snap a translation strictly to the tick hierarchy displayed on the ruler."""
    if dist_px > track_radius_px and not force_snap:
        return float(raw_ang), False, 0.0
    spec = linear_ruler_spec(px_per_ang, raw_ang)
    if spec["minor"] * px_per_ang >= 6.0:
        step = spec["minor"]
    elif spec["medium"] * px_per_ang >= 6.0:
        step = spec["medium"]
    else:
        step = spec["major"]
    return snap_value(raw_ang, step, True), True, step


def evaluate_angular_snap(
    raw_deg: float, dist_px: float, ring_radius_px: float = 76.0,
    track_radius_px: float = 18.0, force_snap: bool = False,
) -> tuple[float, bool, float]:
    """Snap rotation to five or fifteen degrees according to ring arc spacing."""
    if dist_px > track_radius_px and not force_snap:
        return float(raw_deg), False, 0.0
    step = 5.0 if ring_radius_px * math.radians(5.0) >= 5.5 else 15.0
    return snap_value(raw_deg, step, True), True, step


def grazing_angle_deg(axis_world: np.ndarray, view_out_world: np.ndarray) -> float:
    """Return the angle (0..90 deg) between a local rotation plane and view ray.

    0 deg means the rotation plane is edge-on (squashed into a line on screen);
    90 deg means the rotation plane is face-on to the camera.
    """
    u_axis = _unit(axis_world)
    u_view = _unit(view_out_world)
    if u_axis is None or u_view is None:
        return 90.0
    dot_abs = min(1.0, max(0.0, abs(float(np.dot(u_axis, u_view)))))
    return math.degrees(math.asin(dot_abs))


def update_proxy_hysteresis(
    alpha_deg: float,
    currently_proxy: bool | None,
    *,
    enter_deg: float = 18.0,
    exit_deg: float = 22.0,
    initial_deg: float = 20.0,
) -> bool:
    """Hysteresis state transition between 3D plane mode (False) and outer proxy ring (True).

    Initial decision uses ``alpha_deg < initial_deg`` (20 deg). Once latched,
    entering proxy requires ``alpha_deg < enter_deg`` (18 deg) and exiting
    requires ``alpha_deg > exit_deg`` (22 deg) to avoid threshold flicker.
    """
    alpha = float(alpha_deg)
    if not math.isfinite(alpha):
        return False
    if currently_proxy is None:
        return alpha < float(initial_deg)
    if currently_proxy:
        return not (alpha > float(exit_deg))
    return alpha < float(enter_deg)


def proxy_ring_direction_sign(
    axis_world: np.ndarray,
    view_right_world: np.ndarray,
    view_up_world: np.ndarray,
    view_out_world: np.ndarray,
    *,
    prev_sign: float | None = None,
    deadband: float = 0.02,
) -> float:
    """Return Y-down polar angle multiplier (+1 or -1) aligning outer proxy dial with right-hand rule.

    In Y-down screen coordinates, polar angle ``phi = atan2(y - cy, x - cx)``
    decreases counter-clockwise. Thus ``d_theta = sign * d_phi`` yields:
    - ``sign = -1.0`` (CCW positive) when ``axis_world`` points out of screen (``dot > 0``);
    - ``sign = +1.0`` (CW positive) when ``axis_world`` points into screen (``dot < 0``).
    Within the edge-on deadband ``|dot| < deadband``, preserve ``prev_sign`` if
    provided, otherwise fall back deterministically to the screen-plane projection
    of ``axis_world`` to prevent sign chatter near 0 deg.
    """
    u_axis = _unit(axis_world)
    u_out = _unit(view_out_world)
    if u_axis is None or u_out is None:
        return -1.0
    cos_v = float(np.dot(u_axis, u_out))
    if abs(cos_v) >= float(deadband):
        return -1.0 if cos_v > 0.0 else 1.0
    if prev_sign in (-1.0, 1.0):
        return float(prev_sign)
    u_right = _unit(view_right_world)
    u_up = _unit(view_up_world)
    px = float(np.dot(u_axis, u_right)) if u_right is not None else 0.0
    py = float(np.dot(u_axis, u_up)) if u_up is not None else 0.0
    if abs(px) >= abs(py):
        return 1.0 if px >= 0.0 else -1.0
    return -1.0 if py >= 0.0 else 1.0


def compute_proxy_ring_step(
    pos_px: np.ndarray,
    center_px: np.ndarray,
    prev_angle_rad: float | None,
    prev_total_deg: float,
    sign: float,
    *,
    min_radius_px: float = 6.0,
) -> tuple[float, float | None]:
    """Accumulate unwrapped degrees on the screen-plane outer proxy ring with a locked sign."""
    pos = np.asarray(pos_px, dtype=np.float64)
    center = np.asarray(center_px, dtype=np.float64)
    r = pos - center
    if math.hypot(float(r[0]), float(r[1])) < float(min_radius_px):
        return float(prev_total_deg), prev_angle_rad
    angle = math.atan2(float(r[1]), float(r[0]))
    if prev_angle_rad is None:
        return float(prev_total_deg), angle
    delta = (angle - float(prev_angle_rad) + math.pi) % math.tau - math.pi
    sgn = -1.0 if float(sign) < 0.0 else 1.0
    return float(prev_total_deg) + math.degrees(sgn * delta), angle
