"""Molecular and orbital surface layers."""
from __future__ import annotations

import numpy as np
from vispy.scene import visuals
from vendor.orcaview.colormap import ESP_COLORMAPS
from vendor.orcaview.lighting import IndexedOrbitalVisual, SURFACE_STYLE_PRESETS, apply_glass_surface, apply_matcap, compute_orbital_ao, compute_surface_ao, create_depth_prepass_mesh, extract_wireframe_edges
from core import settings
from core.i18n import option_text, tr
from core.logs import swallowed
from core.elements import lookup
from modules.structure_viewer.geometry import atom_radius, icosphere


class SurfaceLayerMixin:
    def set_surface_context(self, source_path=None, charges=None, *, net=None, reference=None):
        from .esp_field import Request
        if getattr(self, "_esp_busy", False) and getattr(self, "surface_progress", None):
            self.surface_progress(None, None)
        self._esp_busy = False
        self._surface_source_path = source_path
        self._surface_charges = charges
        self._esp_reference = np.array(reference,float) if reference is not None else None
        self._esp_pick=None
        self._esp_request = Request(mode="molden", net=net, auto_level=True,
                                    charge_origin="output" if net is not None else "")
        self._esp_scale_mode, self._esp_limits = "inset", None
        self._surface_result = None
        self._surface_generation += 1

    def configure_esp(self, request, mode, limits, unit):
        from core.esp import scale
        changed = request != self._esp_request
        color = (mode,limits,unit) != (self._esp_scale_mode,self._esp_limits,self._esp_unit)
        old = self._surface_result
        if mode=="fixed" and (not limits or limits[0]>=limits[1]):
            raise ValueError(tr("范围必须递增并覆盖实际正负号。"))
        if mode=="fixed" and old and "esp_values" in old:
            scale(old["esp_values"],old.get("weights"),mode,limits)
        self._esp_scale_mode,self._esp_limits,self._esp_unit=mode,limits,unit
        self._esp_request=request
        if changed:
            self._surface_result=None
            if self._surface_kind=="esp":
                self._schedule_surface()
        elif color and self._surface_kind=="esp" and old:
            self._apply_surface_visual()

    def cancel_surface(self):
        self._surface_generation+=1
        self._surface_timer.stop()
        self._esp_busy=False
        if self.surface_progress:
            self.surface_progress(None, None)
        if self._esp_notify:
            self._esp_notify(self._surface_result,tr("已取消"))

    def _esp_hit(self,pos,mark=False):
        import time
        from core import esp
        r=self._surface_result
        if self._surface_kind!="esp" or not r or "esp_values" not in r or not self.surface_status_changed:
            return False
        t=time.monotonic()
        if not mark and t-r.get("_hover",0)<.06:
            return False
        r["_hover"]=t
        pts=self.view.scene.transform.map(r["vertices"])
        proj=pts[:,:3]/np.where(abs(pts[:,3:])>1.e-10,pts[:,3:],1.)
        dist=np.sum((proj[:,:2]-pos)**2,axis=1)
        candidates=np.flatnonzero(dist<=max(25.,float(dist.min())+1.))
        if not len(candidates) or dist.min()>100:
            return False
        idx=candidates[np.argmin(proj[candidates,2])]
        unit=self._esp_unit
        value=float(r["esp_values"][idx])*esp.UNITS[unit]
        x,y,z=r["vertices"][idx]
        self.surface_status_changed(f"ESP  {value:+.6g} {unit}   ·   ({x:.3f}, {y:.3f}, {z:.3f}) Å")
        if mark:
            r["_mark"]=int(idx)
            self._rebuild_esp_extrema()
            self.update()
        return True

    def surface_saved(self, request, quality):
        from .field_cache import session, surface_key
        return session.has(surface_key(request, quality, self.symbols, self.coords,
                                       self._surface_charges, self._surface_source_path))

    def set_surface(self, kind, *, refresh=False, restore_only=False):
        if kind == "none":
            kind = None
        if kind=="esp" and self._surface_kind!="esp":
            self._esp_before_atoms=self._atoms_visible
            if self._esp_pick is None:
                self._esp_pick=self._surface_opacity<.995
        elif kind!="esp" and self._esp_before_atoms is not None:
            self.show_atoms(self._esp_before_atoms)
            self._esp_before_atoms=None
        if kind is not None and self.has_orbitals:
            self.clear_orbital_surfaces()
            if self.orbitals_cleared_by_surface is not None:
                try:
                    self.orbitals_cleared_by_surface()
                except Exception:  # noqa: BLE001
                    swallowed("structure_viewer.set_surface")
        if kind == "esp" and (refresh or restore_only):
            # A display refresh never starts an unrequested computation. For
            # a repeat request keep the current, validated surface until swap.
            self._surface_generation += 1
            self._surface_timer.stop()
            if self._surface_kind != "esp" or restore_only:
                self._clear_surface_visuals()
                self._surface_result = None
            self._surface_kind = "esp"
            self._build_surface(restore_only=restore_only, refresh=refresh)
            return
        # 避免参数微调时重复销毁与重算同一 3D 表面网格
        if kind == self._surface_kind and (
            kind is None
            or self._surface_mesh is not None
            or self._surface_wire is not None
            or self._surface_timer.isActive()
            or self._esp_busy
        ):
            return
        self._surface_kind = kind
        # 若缓存结果仍匹配当前表面类型且几何未变，则直接零重算恢复显示
        if (kind is not None and self._surface_result is not None
                and self._surface_result.get("_kind") == kind
                and self._surface_result.get("_quality") == self._surface_quality
                and (kind not in ("sas","ses") or abs(float(self._surface_result.get("_probe", 1.4)) - self._surface_probe_radius)<1e-4)):
            self._apply_surface_visual()
            return
        self._schedule_surface(explicit=True)

    def set_surface_mode(self, kind):
        """兼容 surface_viewer 统一表面模式切换接口。"""
        self.set_surface(None if not kind or kind == "none" else kind)

    def set_surface_probe_radius(self, radius: float) -> None:
        """调节 SAS / SES 溶剂探针半径（Å），若当前处于 SAS/SES 自动重建。"""
        r = float(np.clip(radius, 0.5, 4.0))
        if abs(r - self._surface_probe_radius) < 1e-4:
            return
        self._surface_probe_radius = r
        self.appearance["surface_probe_radius"] = r
        if self._surface_kind in ("sas", "ses"):
            self._schedule_surface()

    @property
    def has_orbitals(self) -> bool:
        slots = getattr(self, "_orbital_slots", None)
        if slots and any(getattr(s, "is_phase_active", False) for s in slots):
            return True
        return bool(getattr(self, "_orbital_meshes", None) or getattr(self, "_orbital_wire_lines", None))

    def _ensure_orbital_slots(self) -> list:
        if len(self._orbital_slots) == 2 and all(s.parent is not None for s in self._orbital_slots):
            return self._orbital_slots
        for s in list(self._orbital_slots):
            try:
                s.parent = None
            except Exception:  # noqa: BLE001
                pass
        style_key = self._orbital_style if self._orbital_style in SURFACE_STYLE_PRESETS else "vmd_semi_rb"
        slot_pos = IndexedOrbitalVisual(
            base_color=self._orbital_pos_col,
            opacity=self._orbital_opacity,
            style=style_key,
            order=5,
        )
        slot_neg = IndexedOrbitalVisual(
            base_color=self._orbital_neg_col,
            opacity=self._orbital_opacity,
            style=style_key,
            order=7,
        )
        self.view.add(slot_pos)
        self.view.add(slot_neg)
        self._orbital_slots = [slot_pos, slot_neg]
        self._orbital_filters = [slot_pos, slot_neg]
        return self._orbital_slots

    def show_atoms(self, on: bool) -> None:
        """控制分子球棍显隐（显示分子轨道时可单独隐藏骨架）。"""
        self._atoms_visible = bool(on)
        for vis in (self._mesh_atoms, self._mesh_bonds,
                    self._mesh_atoms_ghost, self._mesh_bonds_ghost):
            if vis is not None:
                vis.visible = self._atoms_visible
        if getattr(self,"refresh_display_legend",None):
            self.refresh_display_legend()
        self.update()

    def clear_orbital_surfaces(self) -> None:
        """清除当前画布上的分子轨道等值面（持久保留双相槽位，仅切换为不可见以实现 0 重编译恢复）。"""
        for slot in getattr(self, "_orbital_slots", ()):
            try:
                slot.set_phase_visible(False)
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.clear_orbital_surfaces")
        for m in (list(self._orbital_meshes) + list(self._orbital_depth_meshes)
                  + list(self._orbital_wire_lines)):
            try:
                m.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.clear_orbital_surfaces")
        self._orbital_meshes = []
        self._orbital_depth_meshes = []
        self._orbital_wire_lines = []
        self._last_orbital_surfaces = []
        self.update()

    def set_orbital_surfaces(
        self,
        surfaces: list,
        *,
        pos_color: tuple[float, float, float, float] | None = None,
        neg_color: tuple[float, float, float, float] | None = None,
        opacity: float | None = None,
        style: str | None = None,
        fast_preview: bool = False,
    ) -> None:
        """在主画布原位渲染正负相位分子轨道等值面（IndexedOrbitalVisual 持久双槽位：0 次 GLSL 重编译，9.2× 带宽缩减）。"""
        self._hibernated_secondary = False
        if pos_color is not None:
            self._orbital_pos_col = tuple(float(x) for x in pos_color)
        if neg_color is not None:
            self._orbital_neg_col = tuple(float(x) for x in neg_color)
        if opacity is not None:
            self._orbital_opacity = max(0.15, min(1.0, float(opacity)))
        if style is not None and (style in SURFACE_STYLE_PRESETS or style == "wireframe"):
            self._orbital_style = str(style)

        non_empty = [s for s in (surfaces or ()) if not getattr(s, "is_empty", False) and len(getattr(s, "faces", ())) > 0]
        if non_empty and (self._surface_kind is not None or self._surface_mesh is not None or self._surface_wire is not None):
            self.set_surface(None)

        for m in list(self._orbital_wire_lines):
            try:
                m.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.set_orbital_surfaces")
        self._orbital_wire_lines = []
        self._last_orbital_surfaces = list(non_empty)

        if not non_empty:
            for slot in getattr(self, "_orbital_slots", ()):
                slot.set_phase_visible(False)
            self.update()
            return

        is_wire = (self._orbital_style == "wireframe")
        if is_wire:
            for slot in getattr(self, "_orbital_slots", ()):
                slot.set_phase_visible(False)
            for surf in non_empty:
                color = self._orbital_pos_col if surf.sign > 0 else self._orbital_neg_col
                seg_pos, _ = extract_wireframe_edges(surf.vertices, surf.faces, max_segments=22_000)
                if len(seg_pos):
                    line_col = (color[0], color[1], color[2], min(1.0, max(0.25, self._orbital_opacity)))
                    line = visuals.Line(
                        pos=seg_pos, color=line_col, width=1.25,
                        connect="segments", antialias=True,
                    )
                    line.set_gl_state(
                        "translucent", depth_test=True, depth_mask=False,
                        blend_func=("src_alpha", "one_minus_src_alpha", "one", "one_minus_src_alpha"),
                    )
                    line.order = 5
                    self.view.add(line)
                    self._orbital_wire_lines.append(line)
            self.update()
            return

        is_fast = bool(fast_preview or any(getattr(s, "_fast_preview", False) for s in non_empty))
        style_cfg = SURFACE_STYLE_PRESETS.get(self._orbital_style, SURFACE_STYLE_PRESETS["vmd_semi_rb"])
        base_ao = float(style_cfg.get("ao_strength", 0.34))
        eff_ao = float(self._orbital_ao_override) if self._orbital_ao_override is not None else base_ao
        ao_strength = 0.0 if is_fast else max(0.0, min(1.0, eff_ao))

        ao_map: dict[int, np.ndarray | None] = {}
        if ao_strength > 0.0:
            need_compute = any(
                getattr(s, "_occ_cache", None) is None
                or len(getattr(s, "_occ_cache", ())) != len(s.vertices)
                for s in non_empty
            )
            if need_compute:
                radii = (np.array([atom_radius(s) * float(self.appearance.get("atom_scale", 1.0))
                                   for s in self.symbols], dtype=np.float32)
                         if len(self.symbols) == len(self.coords) else None)
                raw_ao = compute_orbital_ao(
                    non_empty,
                    self.coords,
                    radii,
                    bond_pairs=self._cached_bonds,
                    bond_radius=float(self.appearance.get("bond_radius", 0.14)),
                    strength=0.75,
                )
                for s, a in zip(non_empty, raw_ao):
                    try:
                        s._occ_cache = ((1.0 - a) / np.float32(0.75)).astype(np.float32)
                        s._occ_cache_n = len(self.coords)
                    except Exception:  # noqa: BLE001
                        swallowed("structure_viewer.set_orbital_surfaces")
            for s in non_empty:
                occ = getattr(s, "_occ_cache", None)
                if occ is not None and len(occ) == len(s.vertices):
                    ao_map[id(s)] = np.clip(1.0 - np.float32(ao_strength) * occ, 0.24, 1.0).astype(np.float32)

        slot_pos, slot_neg = self._ensure_orbital_slots()
        pos_surf = next((s for s in non_empty if s.sign > 0), None)
        neg_surf = next((s for s in non_empty if s.sign < 0), None)

        for slot, surf, col in (
            (slot_pos, pos_surf, self._orbital_pos_col),
            (slot_neg, neg_surf, self._orbital_neg_col),
        ):
            if surf is not None:
                slot.set_surface_data(
                    surf.vertices,
                    getattr(surf, "vert_normals", None),
                    surf.faces,
                    ao_map.get(id(surf)),
                    base_color=col,
                    style=self._orbital_style,
                    opacity=self._orbital_opacity,
                )
            else:
                slot.set_phase_visible(False)

        self._sync_orbital_filter_states()
        self._sort_orbital_phase_orders()
        self.update()

    def set_orbital_style(self, style: str) -> None:
        """切换分子轨道等值面材质（即时应用对应 VMD 光照方程与 AO 强度，并重置单项材质覆盖）。"""
        if style not in SURFACE_STYLE_PRESETS and style != "wireframe":
            return
        self._orbital_style = str(style)
        self._orbital_ao_override = None
        self._orbital_mat_overrides = {"shininess": None, "transmode": None, "outline": None}
        try:
            settings.set("orbital_style", self._orbital_style)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_orbital_style")
        if not self._last_orbital_surfaces:
            return
        self.set_orbital_surfaces(
            self._last_orbital_surfaces,
            pos_color=self._orbital_pos_col,
            neg_color=self._orbital_neg_col,
            opacity=self._orbital_opacity,
            style=self._orbital_style,
        )

    def set_orbital_opacity(self, opacity: float) -> None:
        self._orbital_opacity = max(0.15, min(1.0, float(opacity)))
        if self._orbital_style == "wireframe" and self._last_orbital_surfaces:
            self.set_orbital_surfaces(
                self._last_orbital_surfaces,
                pos_color=self._orbital_pos_col,
                neg_color=self._orbital_neg_col,
                opacity=self._orbital_opacity,
                style="wireframe",
            )
            return
        if self._orbital_filters:
            for flt in self._orbital_filters:
                if hasattr(flt, "set_opacity"):
                    flt.set_opacity(self._orbital_opacity)
            self.update()

    def set_orbital_colors(
        self,
        pos_color: tuple[float, float, float, float],
        neg_color: tuple[float, float, float, float],
    ) -> None:
        self._orbital_pos_col = tuple(float(x) for x in pos_color)
        self._orbital_neg_col = tuple(float(x) for x in neg_color)
        if self._orbital_style != "wireframe" and len(self._orbital_slots) == 2:
            self._orbital_slots[0].set_base_color(self._orbital_pos_col)
            self._orbital_slots[1].set_base_color(self._orbital_neg_col)
            self.update()
            return
        if self._last_orbital_surfaces:
            self.set_orbital_surfaces(
                self._last_orbital_surfaces,
                pos_color=self._orbital_pos_col,
                neg_color=self._orbital_neg_col,
                opacity=self._orbital_opacity,
                style=self._orbital_style,
            )

    def set_surface_color(self, rgb: tuple[float, float, float]) -> None:
        """即时修改 VDW/SAS/SES 表面颜色（零重算网格）。"""
        col = tuple(float(c) for c in rgb[:3])
        self._surface_color = col
        self.appearance["surface_color"] = col
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_color")
        if self._surface_result is not None and self._surface_kind not in (None, "esp"):
            self._apply_surface_visual()
        elif self._surface_mesh is not None and self._surface_kind != "esp":
            self._surface_mesh.color = (*col, 1.0)
            self.update()

    def set_surface_opacity(self, opacity: float) -> None:
        """即时调节表面不透明度（0.05~1.0，零重算网格；半透明自动启用深度预通玻璃菲涅尔质感）。"""
        op = float(np.clip(opacity, 0.05, 1.0))
        if op==self._surface_opacity:
            return
        self._surface_opacity = op
        self.appearance["surface_opacity"] = op
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_opacity")
        if self._surface_style == "wireframe" and self._surface_result is not None:
            self._apply_surface_visual()
            return
        if self._surface_mesh is not None:
            f = self._surface_mesh.shading_filter
            if f is not None and hasattr(f, "set_opacity"):
                f.set_opacity(op)
            elif op >= 0.99:
                self._surface_mesh.set_gl_state("opaque", depth_test=True, depth_mask=True)
                self._surface_mesh.order = 6
            else:
                self._surface_mesh.set_gl_state("translucent", depth_test=True, depth_mask=False)
                self._surface_mesh.order = 6
            self.update()

    def set_surface_light(self, values):
        previous = self._surface_light
        self._surface_light = dict(values)
        if self._surface_mesh is None:
            return
        if previous.get("ao") != values.get("ao"):
            self._apply_surface_visual()
        self._apply_global_render_to_glass_filter(self._surface_mesh.shading_filter)
        self.update()

    def set_surface_style(self, style: str) -> None:
        """零网格重算切换分子表面光学材质与线框。"""
        if style not in SURFACE_STYLE_PRESETS and style != "wireframe":
            return
        if style==self._surface_style:
            return
        prev = self._surface_style
        self._surface_style = str(style)
        self.appearance["surface_style"] = self._surface_style
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_style")
        if self._surface_result is None or self._surface_kind is None:
            return
        # 若从玻璃材质切到另一套玻璃材质且 AO 状态不变，可直接秒改 Uniform
        ao_prev = SURFACE_STYLE_PRESETS.get(prev,{}).get("ao_strength",0)
        ao_now = SURFACE_STYLE_PRESETS.get(style,{}).get("ao_strength",0)
        if (prev != "wireframe" and self._surface_style != "wireframe"
                and ao_prev == ao_now and self._surface_mesh is not None):
            f = self._surface_mesh.shading_filter
            if f is not None and hasattr(f, "set_style"):
                f.set_style(self._surface_style)
                self._apply_global_render_to_glass_filter(f)
                self.update()
                return
        self._apply_surface_visual()

    def set_esp_colormap(self, cmap_key: str) -> None:
        """零网格重算切换 ESP 静电势色带（bwr / turbo / rdbu）。"""
        if cmap_key.removesuffix("_r") not in ESP_COLORMAPS:
            return
        if cmap_key == self._esp_colormap:
            return
        self._esp_colormap = str(cmap_key)
        self.appearance["esp_colormap"] = self._esp_colormap
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_esp_colormap")
        if self._surface_kind == "esp" and self._surface_result is not None:
            self._apply_surface_visual()

    def set_esp_vmax(self, vmax: float) -> None:
        """零网格重算调节 ESP 色标范围 ±vmax（0 表示自动 98% 分位）。"""
        v = max(0.0, float(vmax))
        if abs(v - self._esp_vmax_override) < 1e-6:
            return
        self._esp_vmax_override = v
        if self._surface_kind == "esp" and self._surface_result is not None:
            self._apply_surface_visual()

    def set_esp_extrema_visible(self, on: bool) -> None:
        """显隐 ESP 表面全局正/负极值点标记球（蓝=最大正电势，红=最小负电势）。"""
        flag = bool(on)
        if flag == self._esp_show_extrema:
            return
        self._esp_show_extrema = flag
        if self._surface_kind == "esp" and self._surface_result is not None:
            self._rebuild_esp_extrema()
            self.update()

    def esp_extrema_summary(self) -> tuple[float, float] | None:
        """返回当前 ESP 表面 (min_au, max_au)，无 ESP 数据返回 None。"""
        return self._esp_extrema_info

    def set_surface_quality(self, quality: str) -> None:
        """切换表面精细度（coarse / medium / fine / ultra）；若表面开启则后台重建。"""
        if quality == self._surface_quality:
            return
        self._surface_quality = str(quality)
        self._surface_result = None
        self.appearance["surface_quality"] = self._surface_quality
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_quality")
        if self._surface_kind:
            self._schedule_surface()

    def _clear_surface_visuals(self) -> None:
        for attr in ("_surface_depth_mesh", "_surface_mesh", "_surface_wire"):
            vis = getattr(self, attr, None)
            if vis is not None:
                try:
                    vis.parent = None
                except Exception:  # noqa: BLE001
                    swallowed("structure_viewer._clear_surface_visuals")
                setattr(self, attr, None)
        for vis in self._surface_extrema_meshes:
            try:
                vis.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._clear_surface_visuals")
        self._surface_extrema_meshes = []

    def _schedule_surface(self, delay=0, *, explicit=False):
        # Frame, settings and geometry notifications invalidate a quantum map
        # but must not launch a new calculation or operate on stale coordinates.
        if self._surface_kind == "esp" and not explicit:
            self.set_surface(None)
            return
        if (not self._esp_busy and self._surface_kind is None and self._surface_mesh is None
                and self._surface_wire is None and not self._surface_timer.isActive()):
            if self.surface_colorbar_changed:
                self.surface_colorbar_changed(None)
            return
        self._surface_generation += 1
        self._esp_busy=False
        if getattr(self, "surface_progress", None):
            self.surface_progress(None, None)
        self._surface_timer.stop()
        if self._surface_kind is None:
            self._esp_extrema_info = None
        else:
            self._surface_result = None
        if self._esp_notify:
            self._esp_notify(None,"")
        self._clear_surface_visuals()
        self.update()
        if self.surface_colorbar_changed:
            self.surface_colorbar_changed(None)
        if self._surface_kind and not self._anim_mode and len(self.coords):
            self._surface_timer.start(delay)

    def _rebuild_esp_extrema(self) -> None:
        for vis in self._surface_extrema_meshes:
            try:
                vis.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._rebuild_esp_extrema")
        self._surface_extrema_meshes = []
        res = self._surface_result
        if (res is None or self._surface_kind != "esp"
                or "esp_values" not in res or not len(res["esp_values"])):
            return
        vals = np.asarray(res["esp_values"], dtype=np.float64)
        verts = np.asarray(res["vertices"], dtype=np.float32)
        if len(vals) != len(verts):
            return
        idx_min = int(np.argmin(vals))
        idx_max = int(np.argmax(vals))
        tv, tf = icosphere(2)
        rad = np.float32(0.18)
        marks = {idx_min,idx_max} if self._esp_show_extrema else set()
        if "_mark" in res:
            marks.add(res["_mark"])
        for idx in marks:
            col=tuple(res["colors"][idx])+(1.,)
            center = verts[idx]
            sv = (tv.astype(np.float32) * rad + center[None, :])
            m = visuals.Mesh(vertices=sv, faces=tf.astype(np.uint32), color=col, shading=None)
            apply_matcap(m, self.view.camera, spec_scale=0.9, material="ceramic")
            m.set_gl_state("opaque", depth_test=True, depth_mask=True)
            m.order = 7
            self.view.add(m)
            self._surface_extrema_meshes.append(m)

    def _apply_surface_visual(self) -> None:
        """按当前 style / colormap / ±vmax / opacity / extrema 零重算渲染缓存的分子表面网格。"""
        res = self._surface_result
        kind = self._surface_kind
        if res is None or not kind or not len(res.get("faces",())):
            self._clear_surface_visuals()
            self.update()
            return
        from vendor.orcaview.esp_surface import recolor
        verts = np.asarray(res["vertices"],dtype=np.float32)
        faces = res["faces"]
        strength=self._surface_light.get("ao", SURFACE_STYLE_PRESETS.get(self._surface_style,{}).get("ao_strength",0.))
        if getattr(self._effects,"ssao",False) or self._surface_style == "raw":
            strength=0.
        ao=None
        if strength and res.get("vertex_normals") is not None and len(self.coords):
            if "_ao_factor" not in res:
                radii=np.array([lookup(s)["rvdw"] for s in self.symbols],dtype=np.float32)
                res["_ao_factor"]=compute_surface_ao(verts,res["vertex_normals"],self.coords,radii,strength=1.)
            ao=1.-strength*(1.-res["_ao_factor"])
        if kind=="esp" and "esp_values" in res:
            mode,limits=self._esp_scale_mode,self._esp_limits
            if self._esp_vmax_override>0 and mode=="smart":
                mode,limits="fixed",(-self._esp_vmax_override,self._esp_vmax_override)
            res["colors"]=recolor(res,mode,limits,self._esp_colormap)
            vcols=res["colors"]
            self._surface_esp_vmax=res["esp_vmax"]
            self._surface_cube_path=res.get("cube_path")
            self._esp_extrema_info=(res["scale"].minimum,res["scale"].maximum)
        else:
            vcols=np.tile(np.asarray(self._surface_color,dtype=np.float32),(len(verts),1))
            self._surface_esp_vmax=None
            self._esp_extrema_info=None
        if ao is not None:
            vcols=np.clip(vcols*ao[:,None],0.,1.).astype("f4")
        if self._surface_mesh is not None and self._surface_style != "wireframe" and res.get("_applied_style")==self._surface_style:
            # The back pass has its own vertex buffer. A stale copy tints
            # transparent surfaces with the previous colour limits.
            for mesh in (self._surface_mesh, self._surface_depth_mesh):
                if mesh is not None:
                    mesh.mesh_data.set_vertex_colors(vcols)
                    mesh.mesh_data_changed()
            self._update_surface_legend(res)
            return
        res["_applied_style"]=self._surface_style
        self._clear_surface_visuals()
        if self._surface_style == "wireframe":
            seg_pos, seg_col = extract_wireframe_edges(verts, faces, vcols, max_segments=28_000)
            if len(seg_pos):
                if seg_col is not None:
                    seg_col = seg_col.copy()
                    seg_col[:, 3] = min(1.0, max(0.25, self._surface_opacity))
                line = visuals.Line(
                    pos=seg_pos, color=seg_col, width=1.15,
                    connect="segments", antialias=True,
                )
                line.set_gl_state(
                    "translucent", depth_test=True, depth_mask=False,
                    blend_func=("src_alpha", "one_minus_src_alpha", "one", "one_minus_src_alpha"),
                )
                line.order = 5
                self.view.add(line)
                self._surface_wire = line
        else:
            self._surface_mesh = visuals.Mesh(
                vertices=verts, faces=faces,
                vertex_colors=vcols, shading=None,
            )
            self._surface_depth_mesh = create_depth_prepass_mesh(self._surface_mesh, order=5)
            shading = apply_glass_surface(
                self._surface_mesh, self.view.camera,
                opacity=self._surface_opacity,
                style=self._surface_style,
                depth_prepass_mesh=self._surface_depth_mesh, nearest_only=kind == "esp", order=5,
            )
            shading._skip_auto_normals = True
            shading.set_normals_fast(res["normals"])
            self._apply_global_render_to_glass_filter(shading)
            self.view.add(self._surface_depth_mesh)
            self.view.add(self._surface_mesh)

        self._update_surface_legend(res)

    def _update_surface_legend(self,res):
        self._rebuild_esp_extrema()
        self.update()
        if self.surface_colorbar_changed:
            self.surface_colorbar_changed((res["scale"],self._esp_unit,res["legend_lut"]) if "scale" in res else None)
        if self._esp_notify:
            self._esp_notify(res,"")

    def _build_surface(self, *, restore_only=False, refresh=False):
        from core.tasks import ProgressRelay, run_in_background
        from .surfaces import SURFACE_LABELS, SURFACE_QUALITIES, molecular_surface

        kind = self._surface_kind
        quality = self._surface_quality
        generation = self._surface_generation
        visible = list(range(len(self.symbols)))
        if not kind or not visible:
            return
        stage = tr("正在恢复静电势表面…") if restore_only else (
            tr("正在计算静电势…") if kind == "esp" else tr("正在生成分子表面…"))
        if self.surface_status_changed:
            quality_label = option_text(SURFACE_QUALITIES.get(quality, SURFACE_QUALITIES["medium"])["label"])
            label = "ESP" if kind == "esp" else tr(SURFACE_LABELS[kind])
            self.surface_status_changed(f"{label} · {quality_label}  {stage}")

        notify = getattr(self, "surface_progress", None)
        if notify:
            notify(generation, stage, 2)

        def send(pct, text):
            if generation == self._surface_generation and self.surface_progress is notify:
                notify(generation, text, pct)

        progress = ProgressRelay(send) if notify else None

        # 过滤出可见原子对应的电荷子集
        from core.cancellation import cancellation_scope
        previous = self._surface_result if refresh else None
        self._esp_busy=True
        if self._esp_notify:
            self._esp_notify(previous,"")
        charges_arg=self._surface_charges
        probe_r=self._surface_probe_radius
        syms=list(self.symbols)
        coords=self.coords.copy()
        source=self._surface_source_path
        request=self._esp_request
        reference=self._esp_reference
        checked = self._esp_checked
        def report():
            if checked and generation==self._surface_generation:
                checked(generation)

        def _compute():
            with cancellation_scope(lambda:generation!=self._surface_generation):
                if kind=="esp" and request and request.mode not in ("estimate","cube") and reference is not None:
                    if coords.shape!=reference.shape or not np.allclose(coords,reference,rtol=0,atol=.002):
                        raise ValueError(tr("当前帧与电荷来源不匹配，请回到对应结构。"))
                if kind == "esp" and request:
                    from .field_cache import session, surface_key
                    key = surface_key(request, quality, syms, coords, charges_arg, source)
                    if restore_only:
                        return session.restore(key)
                result = molecular_surface(syms, coords, kind, quality=quality, charges=charges_arg,
                                           source_path=source, probe_radius=probe_r, request=request,
                                           checked=report, refresh=refresh, progress=progress)
                if kind == "esp" and request:
                    try:
                        session.store(key, result)
                    except (OSError, MemoryError):
                        # Failing to write a temporary copy must not cost the visible result.
                        swallowed("structure_viewer.surface_session")
                return result
        def finish(result, error):
            if progress:
                progress.stop()
            if generation!=self._surface_generation or kind!=self._surface_kind:
                return
            self._esp_busy=False
            success = False
            try:
                if restore_only and not result and not error:
                    raise ValueError(tr("表面数据已更改，请重新计算。"))
                if error or not result or not len(result["faces"]):
                    raise ValueError(str(error) if error else tr("未生成有效表面。"))
                result.update(_kind=kind,_quality=quality,_probe=probe_r)
                # A previous fixed range may have become invalid on a new map.
                if kind == "esp" and self._esp_scale_mode == "fixed" and "esp_values" in result:
                    from core.esp import scale
                    try:
                        scale(result["esp_values"], result["weights"], "fixed", self._esp_limits)
                    except ValueError:
                        self._esp_scale_mode, self._esp_limits = "inset", None
                self._surface_result=result
                if kind=="esp" and self._esp_pick is not None:
                    self.show_atoms(self._esp_pick)
                if notify:
                    send(98, tr("正在绘制表面…"))
                self._apply_surface_visual()
                success = True
                if self.surface_status_changed:
                    self.surface_status_changed(f"{kind.upper()} · {result.get('esp_source','')} · {len(result['faces']):,}")
            except (ValueError,RuntimeError) as exc:
                if previous is not None and self._surface_result is previous:
                    if self._esp_notify:
                        self._esp_notify(previous, str(exc))
                    if self.surface_status_changed:
                        self.surface_status_changed(str(exc))
                    return
                self._clear_surface_visuals()
                self._surface_result = None
                self._surface_kind = None
                if self._esp_before_atoms is not None:
                    self.show_atoms(self._esp_before_atoms)
                self._esp_before_atoms = None
                self.update()
                if self.surface_colorbar_changed:
                    self.surface_colorbar_changed(None)
                if self.surface_status_changed:
                    self.surface_status_changed(str(exc))
                if self._esp_notify:
                    self._esp_notify(None,str(exc))
            finally:
                if generation==self._surface_generation and notify and self.surface_progress is notify:
                    notify(generation, None, 100 if success else -1)
        run_in_background(_compute, (), on_done=finish)

    # ------------------------------------------------------------ 振动模式

    def set_vibration(self, vectors) -> None:
        """准备振动动画：``vectors`` 为每原子 [dx,dy,dz]（已按质量校正/归一）。"""
        if not len(self.coords):
            return
        vec = np.asarray(vectors, dtype=np.float64)
        if vec.shape != self.coords.shape:
            return
        self._vib_vectors = vec
        self._vib_base = self.coords.copy()
        if self._vib_arrows_on:
            self._rebuild_vib_arrows()

    def set_vibration_vectors_visible(self, on: bool, *, scale: float | None = None,
                                      vectors=None) -> None:
        """显隐 GaussView 6 风格三维振动位移箭头（静态呈现当前模式的各原子振动方向与相对幅度）。"""
        self._vib_arrows_on = bool(on)
        if scale is not None:
            self._vib_arrow_scale = float(np.clip(scale, 0.2, 6.0))
        if vectors is not None:
            vec = np.asarray(vectors, dtype=np.float64)
            if len(self.coords) and vec.shape == self.coords.shape:
                self._vib_vectors = vec
                if self._vib_base is None:
                    self._vib_base = self.coords.copy()
        if self._vib_arrows_on:
            self._rebuild_vib_arrows()
        else:
            self._clear_vib_arrows()
            self.update()

    def _clear_vib_arrows(self) -> None:
        if self._vib_arrows_vis is not None:
            try:
                self._vib_arrows_vis.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._clear_vib_arrows")
            self._vib_arrows_vis = None
