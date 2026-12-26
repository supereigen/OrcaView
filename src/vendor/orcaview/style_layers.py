"""Presentation adapter for native and editable canvases. No topology mutation."""

from __future__ import annotations

from contextlib import contextmanager

import numpy as np

from core.display_style import resolve

from .molecule import SKELETON_PRESETS, atom_radius, display_color


def prepare(canvas, symbols, bonds, orders, appearance, hidden=(), attr=None):
    state = getattr(canvas, "display_state", None)
    if state is None or not state.active or tuple(symbols) != state.symbols:
        return None
    scheme = state.data.get("scheme") or appearance.get("scheme", "bright")
    palette = {
        s: display_color(
            s, scheme, appearance.get("mono_color"), appearance.get("color_overrides")
        )
        for s in set(symbols)
    }
    rgb = np.array([palette[s] for s in symbols], dtype="f4")
    sizes = {s: atom_radius(s) for s in palette}
    radii = np.array([sizes[s] for s in symbols], dtype="f4") * float(
        appearance.get("atom_scale", 1.0)
    )
    inherited = SKELETON_PRESETS.get(appearance.get("preset"), {}).get("bond_color")
    fixed = appearance.get("bond_color")
    locked = appearance.get("bond_uniform_explicit", False) or (
        fixed is not None and (inherited is None or not np.allclose(fixed, inherited))
    )
    return resolve(
        state,
        rgb,
        radii,
        bonds,
        orders,
        bond_radius=appearance.get("bond_radius", 0.064),
        uniform=fixed,
        explicit=locked,
        attr=attr,
        hidden=hidden,
    )


def color_only(new, old, atoms, bonds, orders, radii, width, hidden):
    if new is None and old is None:
        return True
    if new is not None and old is not None:
        return new.same_geometry(old)
    plan = new if new is not None else old
    return (
        not plan.translucent
        and plan.hidden == frozenset(hidden)
        and len(atoms) == len(plan.radii)
        and np.allclose(plan.radii, radii)
        and np.allclose(plan.widths, width)
        and plan.bonds == bonds
        and plan.orders == orders
    )


def _update_spans(mesh, data, vbo, colors, exposure):
    """Send just the changed spheres or cylinders in a repeated, face-indexed mesh."""
    vertex = data.get_vertex_colors()
    faces = data.get_faces()
    if (
        vertex is None
        or not vertex.flags.writeable
        or len(vertex) % len(colors)
        or faces is None
        or len(faces) % len(colors)
        or not hasattr(vbo, "set_subdata")
        or getattr(vbo, "size", 0) != faces.size
    ):
        return False
    count = len(vertex) // len(colors)
    triangles = len(faces) // len(colors)
    last = getattr(data, "_ov_colors", None)
    if last is None and exposure is None:
        last = vertex[::count]
    if last is None or last.shape != colors.shape:
        return False
    changed = np.flatnonzero(np.any(last != colors, axis=1))
    if not changed.size:
        return True
    if len(changed) * 3 > len(colors) or not triangles:
        return False
    strips = np.split(changed, 1 + np.flatnonzero(np.diff(changed) > 1))
    if len(strips) > 20:
        return False
    face_colors = data.get_vertex_colors(indexed="faces")
    if not face_colors.flags.writeable:
        return False
    for group in strips:
        first, stop = int(group[0]), int(group[-1]) + 1
        rows = slice(first * count, stop * count)
        target = vertex[rows]
        target.reshape(stop - first, count, 4)[:] = colors[first:stop, None, :]
        if exposure is not None:
            target[:, :3] *= exposure[rows, None]
        ids = slice(first * triangles, stop * triangles)
        face_colors[ids] = vertex[faces[ids]]
        vbo.set_subdata(
            np.ascontiguousarray(face_colors[ids].reshape(-1, 4), dtype="f4"),
            offset=3 * first * triangles,
            copy=True,
        )
    data._ov_colors = colors.copy()
    mesh.update()
    return True


def paint(mesh, colors, exposure=None, *, instanced=False):
    if mesh is None or not len(colors):
        return
    if instanced:
        mesh.set_colors(colors)
        return
    data = mesh.mesh_data
    if colors.shape[1] == 3:
        colors = np.column_stack((colors, np.ones(len(colors), dtype="f4")))
    vbo = None
    if not getattr(mesh, "_data_changed", True):
        try:
            vbo = mesh.shared_program.vert["base_color"]
            if _update_spans(mesh, data, vbo, colors, exposure):
                return
        except (KeyError, AttributeError, ValueError, TypeError, RuntimeError):
            vbo = None
    values = np.repeat(colors, len(data.get_vertices()) // len(colors), axis=0)
    if exposure is not None:
        values[:, :3] *= exposure[:, None]
    data.set_vertex_colors(values)
    data._ov_colors = colors.copy()
    if hasattr(vbo, "set_data"):
        rgba = data.get_vertex_colors(indexed="faces")
        vbo.set_data(np.ascontiguousarray(rgba, dtype="f4"), convert=False)
        mesh.update()
        return
    mesh.mesh_data_changed()


def blending(plan, *meshes):
    if plan is not None and plan.translucent:
        for mesh in meshes:
            if mesh is not None:
                mesh.set_gl_state(
                    "translucent",
                    depth_test=True,
                    depth_mask=True,
                    blend_func=(
                        "src_alpha",
                        "one_minus_src_alpha",
                        "one",
                        "one_minus_src_alpha",
                    ),
                )


def through_midpoint(start, end, fraction, lower, upper):
    """Remap each half independently so asymmetric end trims cannot move the seam."""
    delta = end - start
    t = np.where(
        fraction <= 0.5,
        lower + (1.0 - 2.0 * lower) * fraction,
        fraction - (2.0 * fraction - 1.0) * upper,
    )
    return start + delta * t


@contextmanager
def clean_export(target):
    """Hide interaction-only visuals without emitting a change of selection."""
    visuals = list(getattr(target, "_marks", ()))
    visuals.extend(
        getattr(target, k, None) for k in ("_hover_mark", "_preview_line", "_line")
    )
    hidden = []
    try:
        for visual in visuals:
            if visual is not None and getattr(visual, "visible", False):
                visual.visible = False
                hidden.append(visual)
        yield
    finally:
        for visual in hidden:
            visual.visible = True
