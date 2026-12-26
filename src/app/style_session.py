"""Bind a display edit to a single document, atom identity set and coordinate revision."""

from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy

import numpy as np
from PySide6.QtCore import Qt
from shiboken6 import isValid

from core import display_style as style
from core.i18n import tr
from vendor.orcaview import camera

from . import style_tracking


def _bond_hit(view, xyz, bonds, hidden, pos):
    if not bonds or pos is None:
        return None
    projection = view.scene.transform.map(xyz)
    w = projection[:, 3]
    xy = projection[:, :2] / np.maximum(w[:, None], 1.0e-9)
    ends = np.asarray(bonds, int)
    a, b = xy[ends[:, 0]], xy[ends[:, 1]]
    axis = b - a
    p = np.asarray(pos[:2]) - a
    length2 = (axis * axis).sum(axis=1)
    fraction = (axis * p).sum(axis=1) / np.maximum(length2, 0.00001)
    dist = np.linalg.norm(axis * fraction[:, None] - p, axis=1)
    valid = (
        (fraction > 0.04)
        & (fraction < 0.96)
        & (dist < 6.0)
        & (length2 > 25.0)
        & (w[ends[:, 0]] > 1.0e-6)
        & (w[ends[:, 1]] > 1.0e-6)
    )
    for i in np.argsort(dist):
        a, b = map(int, ends[i])
        if valid[i] and a not in hidden and b not in hidden:
            return a, b
    return None


def attach(host, doc, canvas):
    def requested(menu, pos=None):
        if host._doc_by_path(None) is doc:
            add_menu(host, doc, canvas, menu, pos)

    canvas.display_requested = requested
    if not hasattr(canvas, "struct"):
        canvas.display_frame_changed = lambda cv, edges: (
            style_tracking.geometry_changed(host, doc, cv, edges)
        )

    def legend():
        from display.style_legend import refresh

        native = canvas.canvas.native if hasattr(canvas, "struct") else canvas.native
        refresh(
            native,
            canvas.display_state,
            temporary=getattr(canvas, "_attr_colors", None) is not None
            or not getattr(canvas, "_atoms_visible", True),
            plan=canvas._display_plan,
        )

    canvas.refresh_display_legend = legend


def open_current(host, page="element"):
    doc = host._doc_by_path(None)
    editor = host._editor_vc if getattr(host, "_editing", False) else None
    canvas = editor or host.canvas
    if doc is None or canvas is None:
        from display.style_editor import edit_defaults

        edit_defaults(host)
        return
    session = Session(host, doc, canvas)
    session.open("full", session.target(None), page=page)


def _bonds(canvas, editor):
    if editor:
        source = canvas._display_bonds
        return [(b.i, b.j) for b in source], [b.order for b in source]
    if canvas._display_raw is not None:
        return canvas._display_raw
    if not canvas._hidden:
        return canvas._cached_bonds, canvas._cached_orders
    return canvas._current_bonds()


def _target(canvas, editor, xyz, bonds, pos):
    selected = canvas._selected if editor else canvas.selected
    scope = tuple(i for i in selected if i in range(len(xyz)))
    if scope:
        return "selection", scope
    if pos is not None and len(xyz):
        hit = (
            canvas._pick(pos, exact=True)
            if editor
            else canvas._pick_atom(pos, exact=True)
        )
        if hit is not None:
            return "atom", (hit,)
        if canvas._display_plan is not None:
            visible = set(canvas._display_plan.bonds)
            bonds = [p for p in bonds if tuple(sorted(p)) in visible]
        pair = _bond_hit(canvas.view, xyz, bonds, canvas.display_hidden(), pos)
        if pair:
            return "bond", pair
    return "structure", range(len(xyz))


def add_menu(host, doc, canvas, menu, pos):
    """Capture the target now. Do not copy views or instantiate an editor on every right-click."""
    from PySide6.QtWidgets import QMenu

    editor = hasattr(canvas, "struct")
    xyz = (canvas._coords if editor else canvas.coords).copy()
    bonds = _bonds(canvas, editor)[0] if pos is not None else ()
    kind, index = _target(canvas, editor, xyz, bonds, pos)
    uid = canvas.display_ids() if editor else None
    state = canvas.display_state
    revision = state.revision if state else None

    def activate(mode):
        if not isValid(host):
            return
        if (
            host._doc_by_path(None) is not doc
            or (host._editor_vc if host._editing else host.canvas) is not canvas
            or not np.array_equal(xyz, canvas._coords if editor else canvas.coords)
            or state is not canvas.display_state
            or state
            and state.revision != revision
            or editor
            and canvas.display_ids() != uid
        ):
            host.lbl_status.setText(tr("结构或文档已变化，请重新选择。"))
            return
        session = Session(host, doc, canvas)
        target = kind, tuple(session.state.ids[k] for k in index)
        session.open(mode, target)

    section = QMenu(tr("显示设置"), menu)
    menu._display_submenu = section
    menu.addMenu(section)
    section.addAction(tr("修改颜色…"), lambda: activate("color")).setEnabled(
        bool(index)
    )
    section.addAction(tr("修改样式…"), lambda: activate("style")).setEnabled(
        bool(index)
    )
    action = section.addAction(
        {
            "bond": tr("恢复此键显示"),
            "atom": tr("恢复此原子显示"),
            "structure": tr("恢复当前结构显示"),
        }.get(kind, tr("恢复所选显示"))
    )
    action.setEnabled(bool(index))
    action.triggered.connect(lambda: activate("reset"))
    section.addSeparator()
    section.addAction(tr("更多显示设置…"), lambda: activate("full"))


def axes_for_menu(axes):
    return [
        f"rotation:{order}:" + ",".join(f"{v:.6f}" for v in axis)
        for order, axis in axes
    ]


class Session:
    def __init__(self, host, doc, canvas):
        self.host = host
        self.doc = doc
        self.canvas = canvas
        self.editor = hasattr(canvas, "struct")
        self.symbols = list(canvas._symbols if self.editor else canvas.symbols)
        self.start_coords = self.coords().copy()
        self.state = state = getattr(canvas, "display_state", None)
        if state is None or tuple(self.symbols) != state.symbols:
            ids = canvas.display_ids() if self.editor else None
            defaults = getattr(host.canvas, "_display_defaults", ({}, ""))
            self.state = state = style.new_state(self.symbols, ids, *defaults)
        canvas.display_state = state
        self.revision = state.revision
        self.meta = (doc.get("meta") or host._meta or {}).copy()
        context = (
            self.meta.get("program"),
            self.meta.get("charge"),
            self.meta.get("multiplicity"),
            self.meta.get("final_energy"),
            (self.meta.get("origin") or {}).get("job"),
            self.meta.get("gauss_route"),
            self.meta.get("route"),
            doc.get("_file_sig"),
        )
        state.calculation = hashlib.sha256(
            json.dumps(context, default=str).encode()
        ).hexdigest()
        self.binding = None
        if not self.editor:
            self.binding = style_tracking.attach_binding(host, doc, canvas, state)
        else:
            self.binding = doc.get("_display_binding")
        if self.meta.get("frames") is None and host._frames:
            self.meta["frames"] = host._frames
        if not style_tracking.at_result_geometry(
            self.meta, self.symbols, self.start_coords
        ):
            for k in (
                "charges",
                "spin_population",
                "gradient_vectors",
                "force_vectors",
                "normal_modes",
            ):
                self.meta.pop(k, None)
        self.refgroups = (
            canvas.struct.atom_groups if self.editor else doc.get("atom_groups", {})
        )
        self.sync_refs()
        self.bonds, self.orders = _bonds(canvas, self.editor)
        self.bonds = [tuple(map(int, p)) for p in self.bonds]
        self.orders = list(map(float, self.orders))
        self.initial = self.appearance()
        if not self.state.data.get("preset"):
            self.state.inherited_style = deepcopy(self.initial)
        self.source = style.signature(self.symbols, self.start_coords, self.bonds)
        self.refs = doc.get("_style_origin")
        if self.refs is None:
            self.refs = doc["_style_origin"] = tuple(state.ids)
        if tuple(self.refs) != state.ids or (
            self.editor and getattr(canvas, "_edited", False)
        ):
            # Never apply stale index-based analysis rows to an edited structure.
            self.meta = {
                k: v for k, v in self.meta.items() if k in ("cell", "periodic")
            }
        self.review_before = state.review.copy()
        self.views_before = deepcopy(state.views)
        self._last = state.snapshot()
        self.before_camera = self.snapshot()
        self._changed_camera = False
        self._cancelled = False

    def reference_coords(self, index):
        if self.binding is not None and self.binding.state is self.state:
            return self.binding.reference(self.meta.get("frames") or [], index)
        frames = self.meta.get("frames") or []
        if not frames:
            return None
        binding = style_tracking.Binding.make(
            self.state, self.start_coords, frames, self.host._frame_idx, self.meta
        )
        return binding.reference(frames, index)

    def sync_refs(self):
        self.state.references = {
            name: [
                self.state.ids[i]
                for i in entry["atoms"]
                if i in range(len(self.state.ids))
            ]
            for name, entry in self.refgroups.items()
        }

    def coords(self):
        return np.asarray(
            self.canvas._coords if self.editor else self.canvas.coords, dtype=float
        ).reshape(-1, 3)

    def appearance(self):
        return dict(
            self.canvas._resolved_appearance()[0]
            if self.editor
            else self.canvas.appearance
        )

    def selection(self):
        return [
            i
            for i in (self.canvas._selected if self.editor else self.canvas.selected)
            if i in range(len(self.state.ids))
        ]

    def select(self, members):
        ids = self.state.indices(members)
        if self.editor:
            self.canvas._selected = ids
        else:
            self.canvas.selected = ids
        self.canvas._draw_selection()

    def target(self, pos):
        kind, indices = _target(
            self.canvas, self.editor, self.start_coords, self.bonds, pos
        )
        return kind, tuple(self.state.ids[i] for i in indices)

    def valid(self):
        if (
            not isValid(self.host)
            or self.doc is not self.host._doc_by_path(None)
            or (self.host._editor_vc if self.host._editing else self.host.canvas)
            is not self.canvas
        ):
            return False
        if self.canvas.display_state is not self.state or self.state.suspended:
            return False
        if self.editor and self.canvas.display_ids() != list(self.state.ids):
            return False
        return self.revision == self.state.revision and np.array_equal(
            self.coords(), self.start_coords
        )

    def require(self):
        if not self.valid():
            raise ValueError(tr("结构或文档已变化，请重新选择。"))

    def open(self, kind, target, page="element"):
        from display.style_editor import DisplayEditor, LocalEditor

        host = self.host
        if not self.valid():
            host.lbl_status.setText(tr("结构或文档已变化，请重新选择。"))
            return
        previous = getattr(host, "_appearance_dlg", None)
        if previous is not None and isValid(previous):
            previous.close()
        host.frame_dot_strip.pause()
        # The old preview may have been rolled back as its panel closed.
        self._last = self.state.snapshot()
        self.review_before = self.state.review.copy()
        self.views_before = deepcopy(self.state.views)
        self.before_camera = self.snapshot()
        dialog = (
            DisplayEditor(self, target, page=page)
            if kind == "full"
            else LocalEditor(self, target, kind)
        )
        host._appearance_dlg = dialog
        dialog.setAttribute(Qt.WA_DeleteOnClose)

        def closed(*_):
            if host._appearance_dlg is dialog:
                host._appearance_dlg = None

        dialog.finished.connect(closed)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def snapshot(self):
        camera_state = camera.snapshot_camera(self.canvas.view.camera) or {}
        return dict(camera_state, fov=float(self.canvas.view.camera.fov))

    def restore(self, snapshot):
        cam = self.canvas.view.camera
        cam.fov = float(snapshot.get("fov", cam.fov))
        camera.restore_camera(cam, snapshot)
        self._changed_camera = True

    def fit(self):
        self.require()
        plan = self.canvas._display_plan
        visible = [
            i
            for i in range(len(self.state.ids))
            if i not in self.canvas.display_hidden()
        ]
        if visible:
            camera.fit_view_to_coords(
                self.canvas.view,
                self.coords()[visible],
                plan.radii[visible] if plan else None,
            )
            self._changed_camera = True

    def rotation_axes(self):
        from core.display_views import symmetry_axes

        session = self.doc.get("symmetry_session")
        if not session or not session.matches_frame(self.symbols, self.coords()):
            return []
        return symmetry_axes(session.frame, self.selection())

    def axis_options(self):
        axes = self.rotation_axes()
        return [
            (
                f"C{order}  ·  ({direction[0]:.2f}, {direction[1]:.2f}, {direction[2]:.2f})",
                key,
            )
            for (order, direction), key in zip(axes, axes_for_menu(axes))
        ]

    def align(self, mode):
        self.require()
        ids = self.selection()
        coords = self.coords()
        if mode == "axis" and len(ids) == 2:
            direction = coords[ids[1]] - coords[ids[0]]
        elif mode == "normal" and len(ids) == 3:
            a, b, c = coords[ids]
            direction = np.cross(b - a, c - a)
        elif mode.startswith("rotation:"):
            axes = self.rotation_axes()
            if mode not in axes_for_menu(axes):
                raise ValueError(tr("请重新选择对称轴。"))
            direction = axes[axes_for_menu(axes).index(mode)][1]
        elif mode.startswith("principal") and len(ids or coords) >= 3:
            sample = coords[ids] if ids else coords
            _, values, vt = np.linalg.svd(
                sample - sample.mean(axis=0), full_matrices=False
            )
            k = int(mode[-1])
            if any(
                abs(values[k] - v) < max(0.0000001, values[0] * 1.0e-7)
                for n, v in enumerate(values)
                if n != k
            ):
                raise ValueError(tr("主轴方向不唯一，请选择原子定向。"))
            direction = vt[k]
        else:
            raise ValueError(tr("请选择两个原子定轴，或三个不共线的原子定面。"))
        if np.linalg.norm(direction) < 1.0e-8:
            raise ValueError(tr("请指定轴或平面。"))
        direction = direction / np.linalg.norm(direction)
        # Standard viewer camera looks along the positive/negative y axis at zero yaw.
        yaw = math.degrees(math.atan2(direction[0], -direction[1]))
        pitch = -math.degrees(math.asin(float(np.clip(direction[2], -1.0, 1.0))))
        self.canvas.view.camera.set_view(yaw, pitch)
        self._changed_camera = True

    def preview(self, *, check=True):
        if check:
            self.require()
        state, canvas = self.state, self.canvas
        self.sync_refs()
        profile = state.data.get("preset")
        base = state.inherited_style or self.initial
        preset = profile or base.get("preset")
        if preset and preset != canvas.display_preset:
            if self.editor:
                if profile:
                    canvas.apply_display_preset(preset)
                else:
                    from vendor.orcaview.molecule import preset_material

                    canvas.apply_appearance(
                        dict(base), material=preset_material(preset)
                    )
            elif profile:
                canvas.set_display_preset(preset, persist=False)
            else:
                canvas.set_appearance(
                    persist=False,
                    **{
                        k: base[k]
                        for k in (
                            "preset",
                            "bg",
                            "scheme",
                            "atom_scale",
                            "bond_radius",
                            "bond_color",
                            "bond_uniform_explicit",
                            "color_overrides",
                            "publication",
                            "mono_color",
                        )
                        if k in base
                    },
                )
        canvas.apply_display_state(state)
        if self.editor:
            canvas.refresh_display_legend()
        self._cancelled = False

    def commit(self):
        self.require()
        self.state.commit(self._last)
        self.doc["display_state"] = self.state
        self._last = self.state.snapshot()
        self.review_before = self.state.review.copy()
        self.views_before = deepcopy(self.state.views)
        self.before_camera = self.snapshot()
        self._changed_camera = False

    def cancel(self):
        if self._cancelled:
            return
        self._cancelled = True
        if not isValid(self.host):
            return
        if self.canvas.display_state is self.state:
            self.state.data = deepcopy(self._last)
            if self.revision == self.state.revision:
                self.state.review = self.review_before.copy()
            self.state.sanitize(changed=self.state.revision != self.revision)
            if self.state.data.get("property"):
                from core import display_properties

                display_properties.refresh(
                    self.state, self.coords(), self.bonds, frame=self.host._frame_idx
                )
            self.state.views = deepcopy(self.views_before)
            if self._changed_camera:
                self.restore(self.before_camera)
            if not (self.editor and getattr(self.canvas, "_closed", False)):
                self.preview(check=False)
        self._cancelled = True

    def undo(self, redo=False):
        self.require()
        if self._last != self.state.data:
            self.state.data = deepcopy(self._last)
        else:
            self.state.undo(redo)
        self._last = self.state.snapshot()
        if self.state.data.get("property"):
            from core import display_properties

            display_properties.refresh(
                self.state, self.coords(), self.bonds, frame=self.host._frame_idx
            )
        self.preview()

    def create_view(self, title):
        self.require()
        self.state.views.append(
            {
                "name": title,
                "camera": self.snapshot(),
                "ids": list(self.state.ids),
                "data": self.state.snapshot(),
                "signature": self.source,
            }
        )

    def restore_view(self, index):
        self.require()
        item = self.state.views[index]
        if tuple(item["ids"]) != self.state.ids or item["signature"] != self.source:
            raise ValueError(tr("视图与当前结构不匹配，请重新选择。"))
        self.state.data = deepcopy(item["data"])
        self.refresh_property()
        self.restore(item["camera"])
        self.preview()

    def refresh_property(self):
        from core import display_properties

        prop = self.state.data.get("property") or {}
        params = prop.get("params", {})
        reference = (
            self.reference_coords(params.get("reference"))
            if prop.get("method") == "step"
            else None
        )
        display_properties.refresh(
            self.state,
            self.coords(),
            self.bonds,
            frame=self.host._frame_idx,
            reference=reference,
        )
        self.state.recheck_shapes(self.coords())

    def render(self):
        self.require()
        canvas = self.canvas.canvas if self.editor else self.canvas
        target = self.canvas
        from vendor.orcaview.style_layers import clean_export

        with clean_export(target):
            if not self.editor:
                return target.render_high_res(2000, 1450, supersample=2, white=True)
            return canvas.render(size=(2000, 1450), bgcolor="white")
