# -*- coding: utf-8 -*-
"""structure_editor.gimbal —— 分子建模三维万向节操控器（3D Molecular Transform Triad）。

特性：
- 恒定屏幕像素外径（R = 76 px），抗锯齿独立 Overlay 渲染（零鸟笼、避让 CPK 色）
- 6 类子部件拾取优先级：中心球 > 三轴箭头 > 70° 局部旋转弧 > 双轴象限翼 > 外围视轴环
- 化学快捷锚定：默认质心 + 世界轴；Alt+点原子吸附核坐标；Alt+点键对齐 Z 轴；Alt+拖重定位参考系
- 化学尺度动态标尺（Å）与量角器（°）+ 离轨无级 / 在轨 18px 磁吸（无需快捷键）
- 4px 拖拽死区 + 280ms 双击消抖 + 四类原位浮点输入框（基于 coords_0 实时预览，Enter 单步撤销，Esc 回滚）
"""
from __future__ import annotations

import math
from time import monotonic

import numpy as np

from core.i18n import tr
from .gimbal_math import (
    align_basis_to_bond,
    build_local_arc_points,
    build_quadrant_wing_points,
    build_ring_points,
    compute_pivot,
    compute_proxy_ring_step,
    compute_ring_rotation_step,
    evaluate_angular_snap,
    evaluate_linear_snap,
    grazing_angle_deg,
    proxy_ring_direction_sign,
    rotation_matrix as _rotation_matrix,
    solve_planar_delta,
    update_proxy_hysteresis,
)

GIMBAL_HOLD_SECONDS = 0.25
DRAG_DEADZONE_PX = 4.0
DOUBLE_CLICK_WINDOW_S = 0.28
NATIVE_DBLCLICK_WINDOW_S = max(0.55, DOUBLE_CLICK_WINDOW_S)
TRACK_SNAP_RADIUS_PX = 18.0

TRIAD_OUTER_R_PX = 114.0
TRIAD_SCALE_MIN = 0.5
TRIAD_SCALE_MAX = 1.6
TRIAD_ARROW_RATIO = 0.95
TRIAD_ARC_RATIO = 0.72
TRIAD_WING_INNER = 0.18
TRIAD_WING_OUTER = 0.52
TRIAD_RULER_OFFSET_PX = 24.0


def get_triad_outer_radius_px() -> float:
    """读取用户配置的万向节外环屏幕像素半径（默认 114 px，可按 50%–160% 缩放）。"""
    try:
        from core import settings
        scale = float(settings.get("triad_scale", 1.0) or 1.0)
    except Exception:  # noqa: BLE001
        scale = 1.0
    scale = max(TRIAD_SCALE_MIN, min(TRIAD_SCALE_MAX, scale))
    return TRIAD_OUTER_R_PX * scale


def _has_shift(modifiers) -> bool:
    if not modifiers:
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QGuiApplication
            return bool(
                QGuiApplication.instance()
                and (QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
            )
        except (ImportError, RuntimeError):
            return False
    if isinstance(modifiers, str) or not hasattr(modifiers, "__iter__"):
        modifiers = (modifiers,)
    return any("shift" in str(getattr(k, "name", k)).lower() for k in modifiers)


def _point_in_poly_2d(pt: np.ndarray, poly: np.ndarray) -> bool:
    """2D 射线奇偶法判定点是否在多边形内（支持非凸环形扇形翼）。"""
    n = len(poly)
    if n < 3:
        return False
    x, y = float(pt[0]), float(pt[1])
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = float(poly[i, 0]), float(poly[i, 1])
        xj, yj = float(poly[j, 0]), float(poly[j, 1])
        if (yi > y) != (yj > y):
            x_int = (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi
            if x < x_int:
                inside = not inside
        j = i
    return inside


def _nearest_segment(point: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> tuple[float, int, float]:
    """返回点到折线段集合的最近像素距离、段索引及段内比例。"""
    edges = ends - starts
    lengths2 = np.sum(edges * edges, axis=-1)
    fractions = np.clip(
        np.sum((point - starts) * edges, axis=-1) / np.maximum(lengths2, 1e-12),
        0.0, 1.0,
    )
    offsets = point - (starts + fractions[:, None] * edges)
    distances2 = np.sum(offsets * offsets, axis=-1)
    index = int(distances2.argmin())
    return math.sqrt(float(distances2[index])), index, float(fractions[index])


def _coalesce_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """合并相邻或重叠的半开区间 [start, end)，以最少次数执行 GPU set_subdata 上传。"""
    clean = sorted((int(s), int(e)) for s, e in spans if e > s)
    if not clean:
        return []
    merged = [clean[0]]
    for s, e in clean[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _upload_vb_spans(vb, full_arr: np.ndarray, spans: list[tuple[int, int]]) -> None:
    """优先按受影响顶点区间调用 VertexBuffer.set_subdata，不支持时回退全量 set_data。"""
    total = len(full_arr)
    if (
        spans
        and hasattr(vb, "set_subdata")
        and getattr(vb, "size", 0) == total
    ):
        for s, e in spans:
            vb.set_subdata(np.ascontiguousarray(full_arr[s:e], dtype=np.float32),
                           offset=int(s), copy=True)
    else:
        vb.set_data(np.ascontiguousarray(full_arr, dtype=np.float32), convert=False)


def _upload_normal_spans(shading_filter, full_normals: np.ndarray, spans: list[tuple[int, int]]) -> None:
    """优先按受影响顶点区间局部更新 MatCap 法线缓冲，不支持时回退全量 set_normals_fast。"""
    if shading_filter is None:
        return
    if spans and hasattr(shading_filter, "set_normals_subdata"):
        for s, e in spans:
            shading_filter.set_normals_subdata(full_normals[s:e], offset=int(s))
    elif hasattr(shading_filter, "set_normals_fast"):
        shading_filter.set_normals_fast(np.ascontiguousarray(full_normals, dtype=np.float32))


class GimbalMixin:
    """分子建模三维万向节操控器：Overlay 渲染、拾取、Alt 锚定、在轨磁吸标尺与双击原位输入。"""

    # ------------------------------------------------------------ 开关与快捷键

    def gimbal_active(self) -> bool:
        return bool(getattr(self, "_gimbal_flag", False))

    def toggle_gimbal(self):
        self.canvas.native.setFocus()
        self._switch_gimbal()

    def _switch_gimbal(self):
        if self.gimbal_active():
            self._deactivate_gimbal(restore_mode=True)
        else:
            self._activate_gimbal()

    def _gimbal_key_press(self):
        if getattr(self, "_gimbal_key", None) is None:
            was_active = self.gimbal_active()
            self._gimbal_key = (monotonic(), was_active)
            if not was_active:
                self._activate_gimbal()

    def _gimbal_key_release(self, *, interrupted=False):
        pressed = getattr(self, "_gimbal_key", None)
        if pressed is None:
            return
        self._gimbal_key = None
        started, was_active = pressed
        temporary = interrupted or monotonic() - started >= GIMBAL_HOLD_SECONDS
        should_stay_active = was_active if temporary else not was_active
        if self.gimbal_active() and not should_stay_active:
            self._deactivate_gimbal(restore_mode=True)

    def _gimbal_indices(self) -> list[int]:
        selected = self._selected
        saved = getattr(self, "_gimbal_return_mode", None)
        if not selected and self.gimbal_active() and saved and saved[3]:
            selected = saved[4]
        indices = selected or range(self.struct.n_atoms)
        return [i for i in indices if 0 <= i < self.struct.n_atoms and i not in self._hidden]

    def _activate_gimbal(self):
        if not self._gimbal_indices():
            self._status(tr("没有可操作的原子"))
            return
        self._cancel_triad_popover()
        self._finish_gimbal_drag()
        self._live_end()
        self._gimbal_return_mode = (
            getattr(self, "_tool_mode", "rotate"),
            self._place_mode,
            self._atom_tool,
            self.measure_mode,
            list(self.measure_picks),
        )
        if self.measure_mode is not None:
            self._measure_panel.set_mode(None)
        self._tool_mode, self._place_mode, self._atom_tool = "rotate", None, None
        self._gimbal_flag = True
        self._gimbal_drag = None
        self._gimbal_drag_activated = False
        self._gimbal_hovered = None
        self._gimbal_selected_part = None
        self._gimbal_wheel_accum = 0.0
        self._gimbal_wheel_part = None
        self._gimbal_proxy_axis = None
        self._gimbal_proxy_mode = None
        self._gimbal_proxy_sign = -1.0
        self._gimbal_drag_proxy = False
        self._gimbal_drag_via_proxy = False
        self._gimbal_drag_proxy_sign = -1.0
        self._gimbal_last_click = None
        self._gimbal_custom_pivot = None
        self._gimbal_custom_basis = None
        self._gimbal_anchor_label = None
        self._gimbal_sel_key = tuple(self._gimbal_indices())
        self._update_gimbal()
        self._refresh_builder()
        count = len(self._gimbal_indices())
        self._status(tr("已选 {count} 个原子 · 拖动箭头平移，拖动圆弧旋转，双击输入数值", count=count))

    def _deactivate_gimbal(self, *, restore_mode=False):
        self._cancel_triad_popover()
        self._finish_gimbal_drag()
        self._gimbal_flag = False
        self._gimbal_hovered = None
        self._gimbal_selected_part = None
        self._gimbal_wheel_accum = 0.0
        self._gimbal_wheel_part = None
        self._gimbal_proxy_axis = None
        self._gimbal_proxy_mode = None
        self._gimbal_proxy_sign = -1.0
        self._gimbal_drag_proxy = False
        self._gimbal_drag_via_proxy = False
        self._gimbal_drag_proxy_sign = -1.0
        self._gimbal_last_click = None
        self._gimbal_custom_pivot = None
        self._gimbal_custom_basis = None
        self._gimbal_anchor_label = None
        self._set_gimbal_cursor(None)
        self._clear_gimbal()
        saved = getattr(self, "_gimbal_return_mode", None)
        self._gimbal_return_mode = None
        mode_label = "点选"
        if restore_mode and saved is not None:
            tool, place, atom_tool, measure, picks = saved
            if measure is not None:
                self._measure_panel.set_mode(measure)
                self.measure_picks[:] = [
                    i for i in picks if 0 <= i < self.struct.n_atoms and i not in self._hidden
                ]
                self._measure_panel._refresh()
                self._draw_selection()
                mode_label = "测量"
            self._tool_mode, self._place_mode, self._atom_tool = tool, place, atom_tool
            if place is not None:
                mode_label = "元素放置" if place == "element" else "片段放置"
            elif atom_tool is not None:
                mode_label = self._ATOM_TOOLS[atom_tool][0]
            elif tool != "rotate":
                mode_label = "框选" if tool == "box" else "套索"
        else:
            self._gimbal_key = None
        self._refresh_builder()
        self.canvas.update()
        self._status(f"已恢复{mode_label}模式" if restore_mode else "已退出万向节")

    def _finish_gimbal_drag(self):
        if getattr(self, "_gimbal_drag", None):
            self._gimbal_release()
            self._end_drag()
        abort_frag = getattr(self, "_abort_frag_drag", None)
        if callable(abort_frag):
            abort_frag()

    def _set_gimbal_cursor(self, shape: str | None) -> None:
        try:
            from .viewer import _qt
            _, QtC, _ = _qt()
            if shape == "open":
                self.canvas.native.setCursor(QtC.Qt.OpenHandCursor)
            elif shape == "closed":
                self.canvas.native.setCursor(QtC.Qt.ClosedHandCursor)
            else:
                self.canvas.native.unsetCursor()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ 枢轴与键轴锚定（第三节）

    def reset_gimbal_anchor(self) -> None:
        """恢复默认锚定：选区几何中心 + 世界笛卡尔坐标系。"""
        self._gimbal_custom_pivot = None
        self._gimbal_custom_basis = None
        self._gimbal_anchor_label = None
        if self.gimbal_active():
            self._update_gimbal()
            self._status("万向节已恢复默认锚定（几何中心 · 世界坐标系）")

    def align_gimbal_to_atom(self, atom_idx: int) -> bool:
        """Alt+单击原子：将万向节枢轴瞬移吸附至目标原子核坐标（不移动分子、不改选区）。"""
        if not (0 <= atom_idx < len(self._coords)):
            return False
        self._gimbal_custom_pivot = self._coords[atom_idx].astype(np.float64).copy()
        sym = self._symbols[atom_idx] if atom_idx < len(self._symbols) else ""
        self._gimbal_anchor_label = f"枢轴: {sym}{atom_idx + 1}"
        if self.gimbal_active():
            self._update_gimbal()
        self._status(f"万向节枢轴已吸附至原子 {sym}{atom_idx + 1}")
        return True

    def align_gimbal_to_bond(self, i: int, j: int, *, origin_mode: str = "midpoint") -> bool:
        """Alt+单击化学键（或两成键原子）：原点置键中点/首原子，局部 Z 轴严格对齐键向量。"""
        n = len(self._coords)
        if not (0 <= i < n and 0 <= j < n and i != j):
            return False
        p0 = self._coords[i].astype(np.float64)
        p1 = self._coords[j].astype(np.float64)
        if float(np.linalg.norm(p1 - p0)) <= 1e-8:
            return False
        self._gimbal_custom_pivot = (p0.copy() if origin_mode == "start" else 0.5 * (p0 + p1))
        self._gimbal_custom_basis = align_basis_to_bond(p0, p1)
        si = self._symbols[i] if i < len(self._symbols) else ""
        sj = self._symbols[j] if j < len(self._symbols) else ""
        self._gimbal_anchor_label = f"键轴 Z: {si}{i + 1}–{sj}{j + 1}"
        if self.gimbal_active():
            self._update_gimbal()
        self._status(f"万向节已对齐化学键 {si}{i + 1}–{sj}{j + 1}（Z 轴伸缩键长，XY 弧旋转二面角）")
        return True

    def _pick_bond_at(self, pos, tol_px: float = 10.0) -> tuple[int, int] | None:
        """按屏幕线段距离拾取最近前景化学键，供 Alt+单击化学键对齐。"""
        bonds = getattr(self, "_display_bonds", ())
        if not bonds or not len(self._coords):
            return None
        proj = self._gimbal_project_3d(self._coords)
        if proj is None:
            return None
        px = proj[:, :2]
        pz = proj[:, 2]
        p = np.asarray(pos, dtype=float)
        hidden = self.display_hidden() if hasattr(self,"display_hidden") else getattr(self, "_hidden", set())
        best_score = (tol_px, float("inf"))
        hit: tuple[int, int] | None = None
        for b in bonds:
            if b.i in hidden or b.j in hidden:
                continue
            if b.i >= len(px) or b.j >= len(px):
                continue
            a, c = px[b.i], px[b.j]
            d, _, t = _nearest_segment(p, a[None, :], c[None, :])
            if d <= tol_px:
                z_mid = float((1.0 - t) * pz[b.i] + t * pz[b.j])
                score = (round(d, 1), z_mid)
                if score < best_score:
                    best_score = score
                    hit = (int(b.i), int(b.j))
        return hit

    def _gimbal_alt_click(self, pos) -> bool:
        """处理万向节激活期的 Alt+单击（吸附原子核或对齐化学键轴）。"""
        atom_idx = self._pick_atom_direct(pos) if hasattr(self, "_pick_atom_direct") else None
        if atom_idx is not None:
            return self.align_gimbal_to_atom(atom_idx)
        bond = self._pick_bond_at(pos, tol_px=10.0)
        if bond is not None:
            return self.align_gimbal_to_bond(bond[0], bond[1])
        return False

    # ------------------------------------------------------------ 投影与 Overlay 管理

    def _ensure_triad_overlay(self):
        ov = getattr(self, "_triad_overlay", None)
        if ov is not None:
            return ov
        native = getattr(getattr(self, "canvas", None), "native", None)
        if native is None:
            return None
        try:
            from PySide6.QtWidgets import QWidget
            if not isinstance(native, QWidget):
                return None
            from .triad_overlay import TriadOverlay
            ov = TriadOverlay(native)
            ov.setGeometry(native.rect())
            self._triad_overlay = ov
            # 确保悬浮建模工具盘与原位浮窗始终在 Overlay 上方
            palette = getattr(self, "_builder_dock", None)
            if palette is not None:
                palette.raise_()
            return ov
        except Exception:  # noqa: BLE001
            return None

    def _gimbal_view_axes(self):
        view = getattr(self, "view", None)
        if view is None or getattr(view, "camera", None) is None:
            return None
        try:
            from vendor.orcaview.camera import screen_axes_world
            return screen_axes_world(view)
        except Exception:  # noqa: BLE001
            return None

    def _gimbal_project_3d(self, pts: np.ndarray) -> np.ndarray | None:
        """将 (N, 3) 世界坐标投影为 (N, 3) 屏幕坐标 (sx, sy, sz)。"""
        view = getattr(self, "view", None)
        scene_node = getattr(view, "scene", None) if view is not None else None
        tr = getattr(scene_node, "transform", None) if scene_node is not None else None
        if tr is None:
            return None
        arr = np.asarray(pts, dtype=np.float64)
        single = (arr.ndim == 1)
        if single:
            arr = arr[None, :]
        proj = tr.map(arr)
        w = np.where(np.abs(proj[:, 3:4]) < 1e-12, 1.0, proj[:, 3:4])
        scr = proj[:, :3] / w
        return scr[0] if single else scr

    def _gimbal_px_per_ang_at(self, center: np.ndarray) -> float:
        """测量枢轴点处精确的屏幕像素/Å 缩放比（正交与透视投影均精确，实现 76px 恒定外径）。"""
        va = self._gimbal_view_axes()
        if va is not None:
            p_pair = self._gimbal_project_3d(np.vstack((center, center + va[0])))
            if p_pair is not None:
                scale = float(np.linalg.norm(p_pair[1, :2] - p_pair[0, :2]))
                if math.isfinite(scale) and scale > 1e-4:
                    return scale
        view = getattr(self, "view", None)
        if view is not None and getattr(view, "camera", None) is not None:
            try:
                from vendor.orcaview.camera import measure_px_per_angstrom
                s = float(measure_px_per_angstrom(view))
                if math.isfinite(s) and s > 1e-4:
                    return s
            except Exception:  # noqa: BLE001
                pass
        return 0.0

    def _gimbal_basis_now(self) -> np.ndarray:
        custom = getattr(self, "_gimbal_custom_basis", None)
        if custom is not None:
            return np.asarray(custom, dtype=np.float64)
        basis = getattr(self, "_gimbal_basis", None)
        if basis is not None:
            return np.asarray(basis, dtype=np.float64)
        return np.eye(3, dtype=np.float64)

    def _gimbal_axis_labels(self) -> tuple[str, str, str]:
        return ("X", "Y", "Z")

    def _gimbal_refresh_on_view_change(self):
        ov = getattr(self, "_triad_overlay", None)
        if ov is not None:
            ov.sync_geometry()
        if not self.gimbal_active():
            return
        if getattr(self, "_gimbal_drag", None):
            return
        if getattr(self, "_gimbal_popover", None) is not None:
            ctx = getattr(self, "_gimbal_popover_ctx", None)
            if ctx is not None:
                cur_piv = ctx.get("cur_pivot", ctx["pivot"])
                cur_bas = ctx.get("cur_basis", ctx["basis"])
                self._draw_gimbal(cur_piv, basis=cur_bas)
            return
        if getattr(self, "_gimbal_geometry", None) is None:
            return
        self._update_gimbal()

    def _clear_gimbal(self):
        ov = getattr(self, "_triad_overlay", None)
        if ov is not None:
            ov.set_triad_state(None)
        self._gimbal_geometry = None
        self._triad_cache = None

    def _update_gimbal(self):
        indices = self._gimbal_indices() if self.gimbal_active() else []
        if not indices:
            self._clear_gimbal()
            self._gimbal_hovered = None
            self._set_gimbal_cursor(None)
            self.canvas.update()
            return

        # 选区变化时自动清除旧的自定义枢轴/键轴锚定与部件聚焦，回到默认几何中心 + 世界轴
        sel_key = tuple(indices)
        if getattr(self, "_gimbal_sel_key", None) != sel_key:
            self._gimbal_sel_key = sel_key
            self._gimbal_custom_pivot = None
            self._gimbal_custom_basis = None
            self._gimbal_anchor_label = None
            self._gimbal_selected_part = None
            self._gimbal_proxy_axis = None
            self._gimbal_proxy_mode = None

        points = self._coords[indices]
        custom_piv = getattr(self, "_gimbal_custom_pivot", None)
        center = (
            np.asarray(custom_piv, dtype=np.float64).copy()
            if custom_piv is not None
            else compute_pivot(self._coords, indices, "centroid")
        )
        custom_b = getattr(self, "_gimbal_custom_basis", None)
        self._gimbal_basis = (
            np.asarray(custom_b, dtype=np.float64).copy()
            if custom_b is not None
            else np.eye(3, dtype=np.float64)
        )
        px_per_ang = self._gimbal_px_per_ang_at(center)
        outer_r_px = self._gimbal_outer_r_px()
        world_r = (outer_r_px / px_per_ang) if px_per_ang > 1e-4 else 1.5
        self._gimbal_geometry = (center, world_r, len(indices))
        self._gimbal_allow_rotate = (
            len(indices) > 1 or float(np.linalg.norm(points[0] - center)) > 1e-4
        )
        self._draw_gimbal(center)

    @staticmethod
    def _gimbal_outer_r_px() -> float:
        return get_triad_outer_radius_px()

    def _compute_triad_layout(self, center: np.ndarray, basis: np.ndarray) -> dict | None:
        """投影万向节 6 类子部件至屏幕像素空间（用于渲染与高精度射线拾取共用）。"""
        c = np.asarray(center, dtype=np.float64)
        b = np.asarray(basis, dtype=np.float64)
        c_proj = self._gimbal_project_3d(c)
        if c_proj is None:
            return None
        center_px = c_proj[:2]
        center_z = float(c_proj[2])

        px_per_ang = self._gimbal_px_per_ang_at(c)
        if px_per_ang <= 1e-4:
            return None
        outer_r_px = self._gimbal_outer_r_px()
        world_r = outer_r_px / px_per_ang
        va = self._gimbal_view_axes()
        view_out = np.asarray(va[2], dtype=np.float64) if va is not None else np.array([0.0, 0.0, 1.0])
        labels = self._gimbal_axis_labels()

        # 1) 三根正交单轴箭头（0.95 * R）
        arrow_world_len = world_r * TRIAD_ARROW_RATIO
        tip_pts3 = c[None, :] + b * arrow_world_len
        tip_proj = self._gimbal_project_3d(tip_pts3)
        arrows = []
        for ax in range(3):
            tip_px = tip_proj[ax, :2]
            vec = (tip_px - center_px) / arrow_world_len  # px / Å 沿该轴方向
            arrows.append({
                "axis": ax,
                "label": labels[ax],
                "tip_px": tip_px,
                "depth": float(tip_proj[ax, 2] - center_z),
                "vec_px_per_ang": vec,
            })

        # 2) 三段紧凑局部旋转圆弧（70° 弧带，r = 0.72 * R，仅正象限）
        arc_world_r = world_r * TRIAD_ARC_RATIO
        arcs = []
        for ax in range(3):
            pts3 = build_local_arc_points(c, arc_world_r, b, ax, start_deg=10.0, end_deg=80.0, n_seg=28)
            p_arc = self._gimbal_project_3d(pts3)
            arcs.append({
                "axis": ax,
                "pts3": pts3,
                "pts_px": p_arc[:, :2],
            })

        # 3) 三个双轴象限扇形翼（0.18–0.52 * R），侧视自动隐藏防误点
        wings = []
        r_in = world_r * TRIAD_WING_INNER
        r_out = world_r * TRIAD_WING_OUTER
        for ax in range(3):
            if abs(float(np.dot(b[ax], view_out))) < 0.16:
                continue
            poly3 = build_quadrant_wing_points(c, b, ax, r_in, r_out, start_deg=8.0, end_deg=82.0, n_seg=16)
            p_wing = self._gimbal_project_3d(poly3)
            u_idx, v_idx = (ax + 1) % 3, (ax + 2) % 3
            wings.append({
                "axis": ax,
                "poly_px": p_wing[:, :2],
                "p_u": arrows[u_idx]["vec_px_per_ang"],
                "p_v": arrows[v_idx]["vec_px_per_ang"],
            })

        return {
            "center_world": c,
            "basis": b,
            "center_px": center_px,
            "px_per_ang": px_per_ang,
            "world_r": world_r,
            "outer_r_px": outer_r_px,
            "view_out": view_out,
            "arrows": arrows,
            "arcs": arcs,
            "wings": wings,
        }

    def _gimbal_view_basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        va = self._gimbal_view_axes()
        if va is not None:
            return (
                np.asarray(va[0], dtype=np.float64),
                np.asarray(va[1], dtype=np.float64),
                np.asarray(va[2], dtype=np.float64),
            )
        return (
            np.array([1.0, 0.0, 0.0], dtype=np.float64),
            np.array([0.0, 1.0, 0.0], dtype=np.float64),
            np.array([0.0, 0.0, 1.0], dtype=np.float64),
        )

    def _clear_gimbal_selected_part(self, *, redraw: bool = True) -> bool:
        """清空单击聚焦态 selected_part 并恢复所有部件常态不透明度。"""
        if getattr(self, "_gimbal_selected_part", None) is None:
            return False
        self._gimbal_selected_part = None
        self._gimbal_wheel_accum = 0.0
        self._gimbal_wheel_part = None
        self._gimbal_proxy_axis = None
        self._gimbal_proxy_mode = None
        if redraw and self.gimbal_active() and getattr(self, "_gimbal_geometry", None) is not None:
            self._draw_gimbal(self._gimbal_geometry[0])
            self._status(tr("已取消万向节部件聚焦"))
        return True

    def _eval_local_rot_proxy(
        self, axis: int, basis: np.ndarray, *,
        view_basis: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None,
        latch: bool = True,
    ) -> tuple[bool, float, float]:
        """计算局部旋转平面掠射角 alpha 并应用 18°/22° 迟滞双阈值判定分支 A/B。"""
        v_right, v_up, v_out = self._gimbal_view_basis() if view_basis is None else view_basis
        axis_w = np.asarray(basis[axis], dtype=np.float64)
        alpha = grazing_angle_deg(axis_w, v_out)
        same_ax = (getattr(self, "_gimbal_proxy_axis", None) == int(axis))
        prev_proxy = getattr(self, "_gimbal_proxy_mode", None) if same_ax else None
        prev_sign = getattr(self, "_gimbal_proxy_sign", None) if same_ax else None
        use_proxy = update_proxy_hysteresis(alpha, prev_proxy)
        sign = proxy_ring_direction_sign(axis_w, v_right, v_up, v_out, prev_sign=prev_sign)
        if latch:
            self._gimbal_proxy_axis = int(axis)
            self._gimbal_proxy_mode = bool(use_proxy)
            self._gimbal_proxy_sign = float(sign)
        return bool(use_proxy), float(alpha), float(sign)

    def _proxy_idle_zero_angle(self, layout: dict, axis: int) -> float:
        """为分支 B 聚焦态的同色外环挑选避开轴箭头与字母标签的 0° 基准角。"""
        center_px = layout["center_px"]
        for arr in layout.get("arrows", ()):
            if arr["axis"] == axis:
                dv = np.asarray(arr["tip_px"], dtype=float) - center_px
                dn = float(math.hypot(float(dv[0]), float(dv[1])))
                if dn > 4.0:
                    ux, uy = float(dv[0]) / dn, float(dv[1]) / dn
                    # 取垂直于该局部轴屏幕投影、且优先朝向上半屏幕的方向
                    nx, ny = -uy, ux
                    if ny > 0.15:
                        nx, ny = -nx, -ny
                    return math.atan2(ny, nx)
        return -math.pi * 0.5

    def _gimbal_part_label(self, part_key: tuple[str, int]) -> str:
        kind, axis = part_key
        names = self._gimbal_axis_labels()
        if kind == "translate":
            return f"{names[axis]} 轴平移"
        if kind == "rotate":
            return f"绕 {names[axis]} 轴旋转"
        if kind == "plane":
            u_i, v_i = (axis + 1) % 3, (axis + 2) % 3
            return f"{names[u_i]}{names[v_i]} 平面平移"
        if kind == "view_rotate":
            return "视轴旋转"
        return "中心枢轴自由平移"

    def _gimbal_part_anchor_px(self, part_key: tuple[str, int]) -> tuple[float, float]:
        """为聚焦期直接键入数字唤起的原位输入框提供锚定屏幕坐标。"""
        layout = getattr(self, "_triad_cache", None)
        if layout is None and getattr(self, "_gimbal_geometry", None) is not None:
            layout = self._compute_triad_layout(self._gimbal_geometry[0], self._gimbal_basis_now())
        if layout is None:
            return (160.0, 120.0)
        cx, cy = float(layout["center_px"][0]), float(layout["center_px"][1])
        kind, axis = part_key
        if kind == "translate":
            for arr in layout.get("arrows", ()):
                if arr["axis"] == axis:
                    return (float(arr["tip_px"][0]), float(arr["tip_px"][1]))
        elif kind == "rotate":
            if (getattr(self, "_gimbal_proxy_axis", None) == axis
                    and getattr(self, "_gimbal_proxy_mode", False)):
                a0 = self._proxy_idle_zero_angle(layout, axis)
                R = float(layout["outer_r_px"])
                return (cx + R * math.cos(a0), cy + R * math.sin(a0))
            for arc in layout.get("arcs", ()):
                if arc["axis"] == axis and len(arc["pts_px"]):
                    mid = arc["pts_px"][len(arc["pts_px"]) // 2]
                    return (float(mid[0]), float(mid[1]))
        elif kind == "plane":
            for wing in layout.get("wings", ()):
                if wing["axis"] == axis and len(wing["poly_px"]):
                    c_w = wing["poly_px"].mean(axis=0)
                    return (float(c_w[0]), float(c_w[1]))
        elif kind == "view_rotate":
            return (cx, cy - float(layout["outer_r_px"]))
        return (cx, cy)

    def _gimbal_nudge_selected(self, direction: int, *, fine: bool = False,
                               horizontal: bool = False) -> bool:
        """聚焦态键盘 ↑/↓ 或 Alt+滚轮定量微调（平移 ±0.1/±0.01 Å，旋转 ±5°/±1°）并写入 Undo。"""
        part = getattr(self, "_gimbal_selected_part", None)
        if not self.gimbal_active() or part is None:
            return False
        indices = self._gimbal_indices()
        if not indices or getattr(self, "_gimbal_geometry", None) is None:
            return False
        steps = int(direction)
        if steps == 0:
            return False
        kind, axis = part
        sgn = float(steps)
        basis = self._gimbal_basis_now()
        pivot = np.asarray(self._gimbal_geometry[0], dtype=np.float64)
        v_right, v_up, v_out = self._gimbal_view_basis()
        names = self._gimbal_axis_labels()
        allow_rot = bool(getattr(self, "_gimbal_allow_rotate", len(indices) > 1))

        rotation = np.eye(3, dtype=np.float64)
        shift = np.zeros(3, dtype=np.float64)
        if kind == "translate":
            step = sgn * (0.01 if fine else 0.1)
            shift = basis[axis] * step
            message = f"已沿 {names[axis]} 轴微调 {step:+.2f} Å"
        elif kind == "plane":
            step = sgn * (0.01 if fine else 0.1)
            ax_move = (axis + 1) % 3 if horizontal else (axis + 2) % 3
            shift = basis[ax_move] * step
            message = f"已在平面沿 {names[ax_move]} 轴微调 {step:+.2f} Å"
        elif kind == "free":
            step = sgn * (0.01 if fine else 0.1)
            dir_w = v_right if horizontal else v_up
            shift = dir_w * step
            message = f"已自由微调 ({shift[0]:+.2f}, {shift[1]:+.2f}, {shift[2]:+.2f}) Å"
        elif kind == "rotate":
            if not allow_rot:
                return False
            step_deg = sgn * (1.0 if fine else 5.0)
            rotation = _rotation_matrix(basis[axis], step_deg)
            shift = pivot - rotation @ pivot
            message = f"已绕 {names[axis]} 轴微调 {step_deg:+.1f}°"
        elif kind == "view_rotate":
            if not allow_rot:
                return False
            step_deg = sgn * (1.0 if fine else 5.0)
            rotation = _rotation_matrix(v_out, step_deg)
            shift = pivot - rotation @ pivot
            message = f"已绕视线轴微调 {step_deg:+.1f}°"
        else:
            return False

        if getattr(self, "_gimbal_custom_pivot", None) is not None and kind in ("translate", "plane", "free"):
            self._gimbal_custom_pivot = self._gimbal_custom_pivot + shift
        if getattr(self, "_gimbal_custom_basis", None) is not None and kind in ("rotate", "view_rotate"):
            self._gimbal_custom_basis = self._gimbal_custom_basis @ rotation.T

        idx_arr = np.asarray(indices, dtype=int)
        self._mutate(
            message,
            lambda: self._gimbal_commit_transform(idx_arr, rotation, shift),
            keep_selection=True,
            recenter=False,
        )
        if self.gimbal_active():
            self._update_gimbal()
        return True

    def _gimbal_handle_key(self, event) -> bool:
        """处理万向节聚焦期（selected_part 非空）的方向键定量微调与直接数字键唤起原位输入框。"""
        part = getattr(self, "_gimbal_selected_part", None)
        if not self.gimbal_active() or part is None:
            return False
        from vispy import keys
        key = getattr(event, "key", None)
        mods = getattr(event, "modifiers", ()) or ()
        ctrl = any("control" in str(getattr(m, "name", m)).lower() or "ctrl" in str(getattr(m, "name", m)).lower() for m in mods)
        alt = any("alt" in str(getattr(m, "name", m)).lower() for m in mods)
        if ctrl or alt:
            return False
        shift = _has_shift(mods)
        if key in (keys.UP, keys.DOWN):
            return self._gimbal_nudge_selected(1 if key == keys.UP else -1, fine=shift, horizontal=False)
        if key in (keys.LEFT, keys.RIGHT):
            if part[0] in ("plane", "free"):
                return self._gimbal_nudge_selected(1 if key == keys.RIGHT else -1, fine=shift, horizontal=True)
            # 避免聚焦轴/旋转环时误触发底层单原子世界 X 轴微移
            return True
        raw_text = (getattr(event, "text", "") or "").strip()
        if len(raw_text) == 1 and raw_text in "0123456789+-.":
            anchor = self._gimbal_part_anchor_px(part)
            self._open_triad_popover((part[0], part[1], {}), anchor, initial_text=raw_text)
            return True
        return False

    def _draw_gimbal(self, c, *, basis=None, drag_info=None):
        if getattr(self, "_gimbal_geometry", None) is None:
            return
        c_arr = np.asarray(c, dtype=np.float64)
        b = self._gimbal_basis_now() if basis is None else np.asarray(basis, dtype=np.float64)
        layout = self._compute_triad_layout(c_arr, b)
        self._triad_cache = layout
        ov = self._ensure_triad_overlay()
        if ov is None or layout is None:
            self.canvas.update()
            return

        allow_rotate = bool(getattr(self, "_gimbal_allow_rotate", True))
        active_drag = None
        if getattr(self, "_gimbal_drag", None) and getattr(self, "_gimbal_drag_activated", False):
            active_drag = (self._gimbal_drag[0], self._gimbal_drag[1])
        selected_part = getattr(self, "_gimbal_selected_part", None)
        hovered = None
        h = getattr(self, "_gimbal_hovered", None)
        if h is not None and active_drag is None:
            hovered = (h[0], h[1])
        pop = getattr(self, "_gimbal_popover", None)
        if pop is not None and active_drag is None:
            hovered = (pop._kind, pop._axis)

        # 外围视轴大圆环按需显隐 + 局部旋转平面与视线夹角 alpha 动态接管（18°/22° 迟滞）
        show_outer_ring = False
        outer_ring_proxy_axis: int | None = None
        proxy_zero_angle: float | None = None
        proxy_sign = float(getattr(self, "_gimbal_proxy_sign", -1.0))
        focused_ring_px = None
        focused_ring_axis: int | None = None

        if allow_rotate:
            if active_drag is not None:
                if active_drag[0] == "rotate":
                    use_proxy = bool(getattr(self, "_gimbal_drag_proxy", False))
                    show_outer_ring = use_proxy
                    outer_ring_proxy_axis = active_drag[1] if use_proxy else None
                    proxy_sign = float(getattr(self, "_gimbal_drag_proxy_sign", -1.0))
                elif active_drag[0] == "view_rotate":
                    show_outer_ring = True
            else:
                rot_ax: int | None = None
                if pop is not None and pop._kind == "rotate":
                    rot_ax = int(pop._axis)
                elif selected_part is not None and selected_part[0] == "rotate":
                    rot_ax = int(selected_part[1])
                if rot_ax is not None:
                    use_proxy, _alpha, sign = self._eval_local_rot_proxy(rot_ax, b, latch=True)
                    proxy_sign = sign
                    if use_proxy:
                        # 分支 B（alpha < 20° / 18°–22° 迟滞）：外环自动浮现并染为对应轴高亮色
                        show_outer_ring = True
                        outer_ring_proxy_axis = rot_ax
                        proxy_zero_angle = self._proxy_idle_zero_angle(layout, rot_ax)
                    else:
                        # 分支 A（alpha >= 20°）：隐藏外环，在 3D 对应平面内延展为完整单圆环
                        show_outer_ring = False
                        ring3 = build_ring_points(
                            c_arr, layout["world_r"] * TRIAD_ARC_RATIO, b, rot_ax, n_seg=72,
                        ).astype(np.float64)
                        ring_p = self._gimbal_project_3d(ring3)
                        if ring_p is not None:
                            focused_ring_px = ring_p[:, :2]
                            focused_ring_axis = rot_ax
                else:
                    self._gimbal_proxy_axis = None
                    self._gimbal_proxy_mode = None
                    # 常态默认隐藏外环；仅鼠标主动移入外环热区或选中/输入视轴旋转时银白浮现
                    show_outer_ring = bool(
                        (hovered is not None and hovered[0] == "view_rotate")
                        or (selected_part is not None and selected_part[0] == "view_rotate")
                        or (pop is not None and pop._kind == "view_rotate")
                    )

        alt_mode = bool(getattr(self, "_gimbal_drag_alt", False))
        badge = getattr(self, "_gimbal_anchor_label", None)
        if alt_mode and active_drag is not None:
            badge = "枢轴重定位（不移动原子）"

        state = {
            "center_px": (float(layout["center_px"][0]), float(layout["center_px"][1])),
            "outer_r_px": layout["outer_r_px"],
            "allow_rotate": allow_rotate,
            "arrows": layout["arrows"],
            "arcs": layout["arcs"],
            "wings": layout["wings"],
            "hovered": hovered,
            "selected": selected_part,
            "dragging": active_drag,
            "drag_info": drag_info,
            "alt_mode": alt_mode,
            "anchor_badge": badge,
            "show_outer_ring": show_outer_ring,
            "outer_ring_proxy_axis": outer_ring_proxy_axis,
            "proxy_zero_angle": proxy_zero_angle,
            "proxy_sign": proxy_sign,
            "focused_ring_px": focused_ring_px,
            "focused_ring_axis": focused_ring_axis,
        }
        ov.set_triad_state(state)
        self.canvas.update()

    # ------------------------------------------------------------ 拾取优先级（第二节）

    def _gimbal_pick(self, pos):
        """按严格优先级拾取万向节子部件：
        0. 分支 B 激活态的同色视轴代理外环 (9.0px，防止被淡化箭头尖抢占)
        1. 中心枢轴球 (10.5px)
        2. 三根正交平移箭头 (9.5px)
        3. 三段 70° 局部旋转圆弧（含分支 A 聚焦完整 3D 环）(9.0px)
        4. 三个双轴象限扇形翼 (面内命中)
        5. 外围屏幕对齐旋转环 (9.0px，分支 A 局部聚焦隐藏期间不响应)
        """
        geometry = getattr(self, "_gimbal_geometry", None)
        if geometry is None:
            return None
        layout = self._compute_triad_layout(geometry[0], self._gimbal_basis_now())
        if layout is None:
            return None
        self._triad_cache = layout

        p = np.asarray(pos, dtype=float)
        center_px = layout["center_px"]
        allow_rot = bool(getattr(self, "_gimbal_allow_rotate", geometry[2] >= 2))
        selected_part = getattr(self, "_gimbal_selected_part", None)
        sel_rot_ax = (
            int(selected_part[1])
            if (allow_rot and selected_part is not None and selected_part[0] == "rotate")
            else None
        )
        sel_rot_proxy = False
        sel_rot_sign = -1.0
        if sel_rot_ax is not None:
            sel_rot_proxy, _, sel_rot_sign = self._eval_local_rot_proxy(
                sel_rot_ax, layout["basis"], latch=True,
            )

        # 0) 分支 B 代理外环拾取接管：直接拨动同色视轴大圆环仍作用于该局部旋转轴
        if sel_rot_ax is not None and sel_rot_proxy:
            dist_c = float(np.linalg.norm(p - center_px))
            if abs(dist_c - layout["outer_r_px"]) <= 9.0 and dist_c > 6.0:
                rad_vec = (p - center_px) / dist_c
                tangent = np.array([-rad_vec[1], rad_vec[0]]) * (sel_rot_sign * layout["outer_r_px"])
                return ("rotate", sel_rot_ax, {
                    "via_proxy": True,
                    "proxy_sign": sel_rot_sign,
                    "tangent": tangent,
                    "center_px": center_px.copy(),
                    "radius_px": layout["outer_r_px"],
                    "start_angle": math.atan2(p[1] - center_px[1], p[0] - center_px[0]),
                    "world_r": layout["world_r"] * TRIAD_ARC_RATIO,
                })

        # 1) 中心枢轴原点球（屏幕自由平移）
        pivot_hit_r = max(10.0, 12.0 * (layout["outer_r_px"] / TRIAD_OUTER_R_PX))
        if float(np.linalg.norm(p - center_px)) <= pivot_hit_r:
            return ("free", -1, {"center_px": center_px.copy()})

        # 2) 三根正交单轴平移箭头
        best_arrow_d = 9.5
        best_arrow = None
        for arr in layout["arrows"]:
            tip = arr["tip_px"]
            seg_len = float(np.linalg.norm(tip - center_px))
            if seg_len < 6.0:
                continue
            start_pt = center_px + (tip - center_px) * min(0.20, 9.0 / seg_len)
            dist, _, _ = _nearest_segment(p, start_pt[None, :], tip[None, :])
            vec = arr["vec_px_per_ang"]
            if dist < best_arrow_d and float(np.linalg.norm(vec)) > 0.5:
                best_arrow_d = dist
                best_arrow = ("translate", arr["axis"], {
                    "vec": vec.copy(),
                    "center_px": center_px.copy(),
                    "tip_px": tip.copy(),
                })
        if best_arrow is not None:
            return best_arrow

        # 3) 三段紧凑 70° 局部旋转圆弧（+ 分支 A 聚焦完整 3D 圆环）
        if allow_rot:
            best_arc_d = 9.0
            best_arc = None
            for arc in layout["arcs"]:
                pts_px = arc["pts_px"]
                pts3 = arc["pts3"]
                dist, seg_idx, frac = _nearest_segment(p, pts_px[:-1], pts_px[1:])
                if dist < best_arc_d:
                    d_theta = math.radians(70.0) / max(1, len(pts_px) - 1)
                    tangent = (pts_px[seg_idx + 1] - pts_px[seg_idx]) / d_theta
                    if float(np.linalg.norm(tangent)) > 1.0:
                        best_arc_d = dist
                        hit_world = pts3[seg_idx] + frac * (pts3[seg_idx + 1] - pts3[seg_idx])
                        best_arc = ("rotate", arc["axis"], {
                            "tangent": tangent,
                            "center_px": center_px.copy(),
                            "start_dir": hit_world - layout["center_world"],
                            "world_r": layout["world_r"] * TRIAD_ARC_RATIO,
                        })
            if sel_rot_ax is not None and not sel_rot_proxy:
                ring3 = build_ring_points(
                    layout["center_world"], layout["world_r"] * TRIAD_ARC_RATIO,
                    layout["basis"], sel_rot_ax, n_seg=72,
                ).astype(np.float64)
                ring_p = self._gimbal_project_3d(ring3)
                if ring_p is not None and len(ring_p) >= 2:
                    r_px = ring_p[:, :2]
                    dist, seg_idx, frac = _nearest_segment(p, r_px[:-1], r_px[1:])
                    if dist < 9.0 and dist <= best_arc_d + 1.5:
                        d_theta = math.tau / max(1, len(r_px) - 1)
                        tangent = (r_px[seg_idx + 1] - r_px[seg_idx]) / d_theta
                        if float(np.linalg.norm(tangent)) > 1.0:
                            best_arc_d = dist
                            hit_world = ring3[seg_idx] + frac * (ring3[seg_idx + 1] - ring3[seg_idx])
                            best_arc = ("rotate", sel_rot_ax, {
                                "tangent": tangent,
                                "center_px": center_px.copy(),
                                "start_dir": hit_world - layout["center_world"],
                                "world_r": layout["world_r"] * TRIAD_ARC_RATIO,
                            })
            if best_arc is not None:
                return best_arc

        # 4) 三个双轴象限扇形翼（0.18–0.52 R）
        for wing in layout["wings"]:
            if _point_in_poly_2d(p, wing["poly_px"]):
                return ("plane", wing["axis"], {
                    "p_u": wing["p_u"].copy(),
                    "p_v": wing["p_v"].copy(),
                    "center_px": center_px.copy(),
                })

        # 5) 外围屏幕对齐旋转环（Billboard, R = 76 px；分支 A 隐藏期间不抢拾取）
        if allow_rot and not (sel_rot_ax is not None and not sel_rot_proxy):
            dist_c = float(np.linalg.norm(p - center_px))
            if abs(dist_c - layout["outer_r_px"]) <= 9.0 and dist_c > 6.0:
                rad_vec = (p - center_px) / dist_c
                # 屏幕 Y-down 坐标系下绕 +view_out 逆时针切向
                tangent = np.array([rad_vec[1], -rad_vec[0]]) * layout["outer_r_px"]
                return ("view_rotate", -1, {
                    "tangent": tangent,
                    "center_px": center_px.copy(),
                    "radius_px": layout["outer_r_px"],
                    "start_angle": math.atan2(p[1] - center_px[1], p[0] - center_px[0]),
                })

        return None

    def _gimbal_hover(self, pos) -> bool:
        if (not self.gimbal_active() or self._gimbal_geometry is None
                or self._gimbal_drag or getattr(self, "_gimbal_popover", None) is not None):
            return False
        h = self._gimbal_pick(pos)
        prev = getattr(self, "_gimbal_hovered", None)
        same = (
            (h is None and prev is None)
            or (h is not None and prev is not None and h[0] == prev[0] and h[1] == prev[1])
        )
        if not same:
            self._gimbal_hovered = h
            self._set_gimbal_cursor("open" if h is not None else None)
            self._draw_gimbal(self._gimbal_geometry[0])
        return h is not None

    # ------------------------------------------------------------ 拖拽 + 4px 死区 + 280ms 双击消抖

    @staticmethod
    def _platform_dblclick_tolerances() -> tuple[float, float]:
        """读取系统平台原生双击时间窗(秒)与位移容差(px)，防止系统双击与 280ms/4px 死区失配。"""
        win_s = NATIVE_DBLCLICK_WINDOW_S
        dist_px = DRAG_DEADZONE_PX
        try:
            from PySide6.QtWidgets import QApplication
            if QApplication.instance() is not None:
                win_s = max(win_s, float(QApplication.doubleClickInterval()) / 1000.0 + 0.05)
                dist_px = max(dist_px, float(QApplication.startDragDistance()) + 2.0)
        except Exception:  # noqa: BLE001
            pass
        return win_s, dist_px

    def _gimbal_has_pending_double_click(self, pos) -> bool:
        """判定坐标是否落在刚释放单击（已切换隐藏聚焦环）的原生双击窗口与容差内。"""
        last = getattr(self, "_gimbal_last_click", None)
        if last is None:
            return False
        lt, lpos, _, toggled_off = (last if len(last) == 4 else (*last, False))
        if not toggled_off:
            return False
        win_s, dist_px = self._platform_dblclick_tolerances()
        p = np.asarray(pos, dtype=float)
        return (
            (monotonic() - lt) <= win_s
            and float(np.linalg.norm(p - lpos)) <= dist_px
        )

    def _gimbal_press(self, pos, *, alt: bool = False, is_double_click: bool = False):
        """命中子部件时执行双击消抖或武装预备拖拽（<4px 死区内绝不修改坐标或写撤销栈）。"""
        self._cancel_triad_popover()
        p = np.asarray(pos, dtype=float)
        now = monotonic()
        handle = self._gimbal_pick(pos)
        part_key = (handle[0], handle[1]) if handle is not None else None

        last = getattr(self, "_gimbal_last_click", None)
        if last is not None:
            lt, lpos, lkey, toggled_off = (last if len(last) == 4 else (*last, False))
            dt = now - lt
            win_s, dbl_dist_px = self._platform_dblclick_tolerances()
            dist_last = float(np.linalg.norm(p - lpos))
            within_window = (dt <= DOUBLE_CLICK_WINDOW_S) and (dist_last < DRAG_DEADZONE_PX)
            within_native_dbl = is_double_click and (dt <= win_s) and (dist_last <= dbl_dist_px)
            # 仅当首击切换隐藏了聚焦环（导致当前像素落到下方箭头/外环/空白）时允许回用原 lkey，
            # 其余情形严格校验 part_key == lkey，避免跨部件边界误触发双击浮窗。
            reusable_toggled = (toggled_off and lkey[0] == "rotate")
            matched_same = (part_key == lkey) or reusable_toggled
            if matched_same and (within_window or within_native_dbl):
                self._gimbal_last_click = None
                self._gimbal_drag = None
                self._gimbal_drag_activated = False
                if not alt:
                    self._gimbal_selected_part = lkey
                self._open_triad_popover((lkey[0], lkey[1], {}), pos, alt_pivot_only=alt)
                return "popover"
            if dt > win_s:
                self._gimbal_last_click = None

        if handle is None:
            self._gimbal_drag = None
            return None

        if is_double_click:
            self._gimbal_drag = None
            self._gimbal_drag_activated = False
            if not alt:
                self._gimbal_selected_part = part_key
            self._open_triad_popover(handle, pos, alt_pivot_only=alt)
            return "popover"

        # 武装预备拖拽（兼容旧测试直接传入原始 ndarray 负载时无需死区）
        is_legacy_mock = not isinstance(handle[2], dict)
        self._gimbal_drag = handle
        self._gimbal_drag_alt = bool(alt)
        self._gimbal_drag_activated = is_legacy_mock
        self._gimbal_drag_indices = np.asarray(self._gimbal_indices(), dtype=int)
        self._gimbal_start = p
        self._gimbal_drag_basis = self._gimbal_basis_now().copy()
        self._gimbal_drag_pivot = np.asarray(self._gimbal_geometry[0], dtype=float).copy()
        va = self._gimbal_view_axes()
        self._gimbal_drag_view_out = (
            np.asarray(va[2], dtype=float) if va is not None else np.array([0.0, 0.0, 1.0])
        )
        self._gimbal_delta = 0.0
        self._gimbal_raw_deg = 0.0
        self._gimbal_ring_angle = None
        self._gimbal_snapped = False
        self._gimbal_drag_proxy = False
        self._gimbal_drag_via_proxy = False
        self._gimbal_drag_proxy_sign = -1.0
        self._gimbal_shift = np.zeros(3, dtype=float)
        self._gimbal_plane_delta = (0.0, 0.0)
        self._gimbal_preview = None

        # 预计算标尺侧向方向与旋转初始角
        payload = handle[2]
        if handle[0] == "translate" and isinstance(payload, dict):
            vec = np.asarray(payload["vec"], dtype=float)
            vn = float(np.linalg.norm(vec))
            u_hat = vec / vn if vn > 1e-9 else np.array([1.0, 0.0])
            # 选择屏幕上方/左侧方向作为标尺平行偏移边，视觉最顺眼
            n_hat = np.array([-u_hat[1], u_hat[0]], dtype=float)
            if n_hat[1] > 0.2:
                n_hat = -n_hat
            self._gimbal_ruler_u = u_hat
            self._gimbal_ruler_n = n_hat
            self._gimbal_axis_ppa = vn
        elif handle[0] == "rotate" and isinstance(payload, dict):
            axis_w = self._gimbal_drag_basis[handle[1]]
            via_proxy = bool(payload.get("via_proxy", False))
            if via_proxy:
                use_proxy = True
                proxy_sign = float(
                    payload.get(
                        "proxy_sign",
                        self._eval_local_rot_proxy(handle[1], self._gimbal_drag_basis, latch=True)[2],
                    )
                )
            else:
                use_proxy, _, proxy_sign = self._eval_local_rot_proxy(
                    handle[1], self._gimbal_drag_basis, latch=True,
                )
            self._gimbal_drag_proxy = bool(use_proxy)
            self._gimbal_drag_via_proxy = via_proxy
            self._gimbal_drag_proxy_sign = float(proxy_sign)
            if via_proxy:
                _, init_ang = compute_proxy_ring_step(
                    p, payload["center_px"], None, 0.0, proxy_sign,
                )
            else:
                _, init_ang = compute_ring_rotation_step(
                    p, payload["center_px"], None, 0.0, axis_w, self._gimbal_drag_view_out,
                    start_px=p, tangent_px=payload["tangent"],
                    grazing_cos=0.38 if use_proxy else 0.22,
                )
            self._gimbal_ring_angle = init_ang
        elif handle[0] == "view_rotate" and isinstance(payload, dict):
            _, init_ang = compute_ring_rotation_step(
                p, payload["center_px"], None, 0.0,
                self._gimbal_drag_view_out, self._gimbal_drag_view_out,
                start_px=p, tangent_px=payload["tangent"],
            )
            self._gimbal_ring_angle = init_ang

        self._set_gimbal_cursor("closed")
        self._draw_gimbal(self._gimbal_drag_pivot, basis=self._gimbal_drag_basis)
        return "drag"

    def _build_protractor_hud(self, kind: str, axis: int, payload: dict,
                              angle_deg: float, snapped: bool, cursor_px: np.ndarray) -> dict:
        """构建旋转量角器渲染数据（含 5°/15°/30° 刻度、0° 基准线、扫过扇形与长力臂）。"""
        pivot = self._gimbal_drag_pivot
        basis = self._gimbal_drag_basis
        center_px = np.asarray(payload["center_px"], dtype=float)
        labels = self._gimbal_axis_labels()
        axis_name = "视轴" if kind == "view_rotate" else f"绕{labels[axis]}"

        normal = self._gimbal_drag_view_out if kind == "view_rotate" else basis[axis]
        is_proxy = (kind == "rotate") and bool(getattr(self, "_gimbal_drag_proxy", False))
        use_billboard = (kind == "view_rotate") or is_proxy
        if use_billboard:
            R = float(payload.get("radius_px", self._gimbal_outer_r_px()))
            if kind == "view_rotate":
                a0 = float(payload.get("start_angle", 0.0))
                sign = -1.0
            else:
                if "start_angle" in payload:
                    a0 = float(payload["start_angle"])
                else:
                    sv = self._gimbal_start - center_px
                    a0 = math.atan2(float(sv[1]), float(sv[0])) if float(np.linalg.norm(sv)) > 3.0 else -math.pi * 0.5
                sign = float(getattr(self, "_gimbal_drag_proxy_sign", -1.0))
            n_arc = max(2, int(abs(angle_deg) / 4.0) + 1)
            degs = np.linspace(0.0, np.clip(angle_deg, -360.0, 360.0), n_arc)
            angs = a0 + sign * np.radians(degs)
            sec = np.vstack((
                center_px[None, :],
                center_px[None, :] + R * np.column_stack((np.cos(angs), np.sin(angs))),
            ))
            zero_rim = center_px + R * np.array([math.cos(a0), math.sin(a0)])
            a_cur = a0 + sign * math.radians(angle_deg)
            cur_rim = center_px + R * np.array([math.cos(a_cur), math.sin(a_cur)])
            ticks = []
            for d_tick in range(0, 360, 5):
                th = a0 + sign * math.radians(d_tick)
                radial = np.array([math.cos(th), math.sin(th)])
                tlen = 12.0 if d_tick % 30 == 0 else (8.0 if d_tick % 15 == 0 else 4.5)
                p_in = center_px + R * radial
                p_out = center_px + (R + tlen) * radial
                p_lbl = (center_px + (R + 22.0) * radial) if d_tick % 30 == 0 else None
                disp_deg = d_tick if d_tick <= 180 else d_tick - 360
                ticks.append((disp_deg, p_in, p_out, p_lbl))
            return {
                "center_px": center_px,
                "radius_px": R,
                "angle_deg": angle_deg,
                "snapped": snapped,
                "cursor_px": cursor_px,
                "ring_pts_px": None,
                "sector_pts_px": sec,
                "zero_rim_px": zero_rim,
                "cur_rim_px": cur_rim,
                "ticks_px": ticks,
                "axis_name": axis_name,
                "axis": axis if kind == "rotate" else None,
                "is_proxy": is_proxy,
                "zero_angle": a0,
                "proxy_sign": sign,
            }

        # 局部旋转弧（分支 A，alpha >= 20° / 18°–22° 迟滞）：在真实 3D 旋转平面内投影量角器
        world_r = float(payload.get("world_r", 1.0)) * (0.96 / TRIAD_ARC_RATIO)
        start_dir = np.asarray(payload.get("start_dir", basis[(axis + 1) % 3]), dtype=float)
        # 投影至旋转平面并归一化
        sd = start_dir - np.dot(start_dir, normal) * normal
        sdn = float(np.linalg.norm(sd))
        e_start = sd / sdn if sdn > 1e-8 else basis[(axis + 1) % 3]
        ring3 = build_ring_points(pivot, world_r, basis, axis, n_seg=72).astype(np.float64)
        ring_p = self._gimbal_project_3d(ring3)
        ring_px = ring_p[:, :2] if ring_p is not None else None

        n_arc = max(2, int(abs(angle_deg) / 4.0) + 1)
        sweep = float(np.clip(angle_deg, -360.0, 360.0))
        arc3 = np.vstack([
            pivot + world_r * (_rotation_matrix(normal, th) @ e_start)
            for th in np.linspace(0.0, sweep, n_arc)
        ])
        arc_p = self._gimbal_project_3d(arc3)
        sec_px = np.vstack((center_px[None, :], arc_p[:, :2])) if arc_p is not None else None
        zero_rim = arc_p[0, :2] if arc_p is not None else None
        cur_rim = arc_p[-1, :2] if arc_p is not None else None

        # 外侧 5° / 15° / 30° 刻度（沿旋转平面外推，屏幕像素等长）
        ticks = []
        tick_degs = list(range(0, 360, 5))
        rim3 = np.vstack([
            pivot + world_r * (_rotation_matrix(normal, float(d)) @ e_start)
            for d in tick_degs
        ])
        rim_p = self._gimbal_project_3d(rim3)
        if rim_p is not None:
            for idx_t, d_tick in enumerate(tick_degs):
                p_in = rim_p[idx_t, :2]
                out_v = p_in - center_px
                out_n = float(np.linalg.norm(out_v))
                if out_n < 4.0:
                    continue
                radial = out_v / out_n
                tlen = 11.5 if d_tick % 30 == 0 else (7.5 if d_tick % 15 == 0 else 4.0)
                p_out = p_in + radial * tlen
                p_lbl = (p_in + radial * 21.0) if d_tick % 30 == 0 else None
                disp_deg = d_tick if d_tick <= 180 else d_tick - 360
                ticks.append((disp_deg, p_in, p_out, p_lbl))

        # 估计该投影圆在当前光标方向上的半径（用于黄色实线/超径虚线长力臂分界点）
        rim_r_px = float(np.linalg.norm(cur_rim - center_px)) if cur_rim is not None else (self._gimbal_outer_r_px() * TRIAD_ARC_RATIO)
        return {
            "center_px": center_px,
            "radius_px": max(24.0, rim_r_px),
            "angle_deg": angle_deg,
            "snapped": snapped,
            "cursor_px": cursor_px,
            "ring_pts_px": ring_px,
            "sector_pts_px": sec_px,
            "zero_rim_px": zero_rim,
            "cur_rim_px": cur_rim,
            "ticks_px": ticks,
            "axis_name": axis_name,
            "axis": axis,
            "is_proxy": False,
            "zero_angle": None,
            "proxy_sign": -1.0,
        }

    def _gimbal_move(self, pos, modifiers=()):
        if not self._gimbal_drag:
            return
        p = np.asarray(pos, dtype=float)
        if not getattr(self, "_gimbal_drag_activated", False):
            if float(np.linalg.norm(p - self._gimbal_start)) < DRAG_DEADZONE_PX:
                return
            self._gimbal_drag_activated = True
            self._gimbal_last_click = None

        kind, axis, payload = self._gimbal_drag
        basis = getattr(self, "_gimbal_drag_basis", np.eye(3, dtype=float))
        pivot = getattr(self, "_gimbal_drag_pivot", np.asarray(self._gimbal_geometry[0], dtype=float))
        force_snap = _has_shift(modifiers)
        alt_only = bool(getattr(self, "_gimbal_drag_alt", False))

        prev_shift = getattr(self, "_gimbal_shift", np.zeros(3, dtype=float)).copy()
        prev_delta = float(getattr(self, "_gimbal_delta", 0.0))
        drag_info = None
        snapped = False
        labels = self._gimbal_axis_labels()

        if kind == "translate":
            if isinstance(payload, dict):
                vec = np.asarray(payload["vec"], dtype=float)
                u_hat = getattr(self, "_gimbal_ruler_u", vec / max(1e-9, float(np.linalg.norm(vec))))
                n_hat = getattr(self, "_gimbal_ruler_n", np.array([-u_hat[1], u_hat[0]]))
                axis_ppa = float(getattr(self, "_gimbal_axis_ppa", float(np.linalg.norm(vec))))
                if axis_ppa < 1e-6:
                    return
                raw_ang = float(np.dot(p - self._gimbal_start, u_hat) / axis_ppa)
                # 鼠标到标尺基准轨的垂直像素距离（<= 18px 在轨磁吸，> 18px 离轨自由微调）
                ruler_origin = np.asarray(payload["center_px"], dtype=float) + n_hat * TRIAD_RULER_OFFSET_PX
                dist_px = abs(float(np.dot(p - ruler_origin, n_hat)))
                amount, snapped, _ = evaluate_linear_snap(
                    raw_ang, dist_px, axis_ppa,
                    track_radius_px=TRACK_SNAP_RADIUS_PX, force_snap=force_snap,
                )
                drag_info = {
                    "origin_px": payload["center_px"],
                    "axis_dir_px": u_hat,
                    "offset_dir_px": n_hat,
                    "px_per_ang": axis_ppa,
                    "value": amount,
                    "snapped": snapped,
                    "axis_name": labels[axis],
                    "axis": axis,
                }
            else:
                # 兼容旧单元测试直接 mock ("translate", axis, vec_ndarray)
                direction = np.asarray(payload, dtype=float)
                denom = float(np.dot(direction, direction))
                if denom < 1e-12:
                    return
                amount = float(np.dot(p - self._gimbal_start, direction) / denom)
            self._gimbal_delta = amount
            self._gimbal_snapped = snapped
            self._gimbal_shift = basis[axis] * amount

        elif kind == "plane":
            p_u = payload["p_u"] if isinstance(payload, dict) else payload[0]
            p_v = payload["p_v"] if isinstance(payload, dict) else payload[1]
            du, dv = solve_planar_delta(p - self._gimbal_start, p_u, p_v)
            if force_snap:
                du = round(du / 0.1) * 0.1
                dv = round(dv / 0.1) * 0.1
                snapped = True
            new_shift = du * basis[(axis + 1) % 3] + dv * basis[(axis + 2) % 3]
            self._gimbal_plane_delta = (du, dv)
            self._gimbal_delta = float(math.hypot(du, dv))
            self._gimbal_snapped = snapped
            self._gimbal_shift = new_shift
            u_i, v_i = (axis + 1) % 3, (axis + 2) % 3
            if isinstance(payload, dict):
                cur_p = self._gimbal_project_3d(pivot + new_shift)
                drag_info = {
                    "origin_px": payload["center_px"],
                    "current_px": cur_p[:2] if cur_p is not None else p,
                    "text": f"Δ{labels[u_i]} {du:+.2f}, Δ{labels[v_i]} {dv:+.2f} Å",
                }

        elif kind == "free":
            from vendor.orcaview.camera import screen_to_world_delta
            raw_shift = screen_to_world_delta(self.view, p - self._gimbal_start, anchor=pivot)
            if force_snap:
                proj = basis @ raw_shift
                raw_shift = np.array([round(v / 0.1) * 0.1 for v in proj], dtype=float) @ basis
                snapped = True
            self._gimbal_shift = raw_shift
            self._gimbal_delta = float(np.linalg.norm(raw_shift))
            self._gimbal_snapped = snapped
            if isinstance(payload, dict):
                cur_p = self._gimbal_project_3d(pivot + raw_shift)
                drag_info = {
                    "origin_px": payload["center_px"],
                    "current_px": cur_p[:2] if cur_p is not None else p,
                    "text": f"Δ ({raw_shift[0]:+.2f}, {raw_shift[1]:+.2f}, {raw_shift[2]:+.2f}) Å",
                }

        elif kind in ("rotate", "view_rotate"):
            if isinstance(payload, dict):
                center_px = np.asarray(payload["center_px"], dtype=float)
                is_proxy = (kind == "rotate") and bool(getattr(self, "_gimbal_drag_proxy", False))
                via_proxy = (kind == "rotate") and bool(getattr(self, "_gimbal_drag_via_proxy", False))
                if via_proxy:
                    # 直接拨动分支 B 同色视轴大环：外环平面极角解算 + 锁定右手定则符号；
                    # 底层 _gimbal_drag_transform() 仍严格绕物理局部轴 basis[axis] 旋转！
                    proxy_sign = float(getattr(self, "_gimbal_drag_proxy_sign", -1.0))
                    raw_deg, new_ang = compute_proxy_ring_step(
                        p,
                        center_px,
                        getattr(self, "_gimbal_ring_angle", None),
                        float(getattr(self, "_gimbal_raw_deg", 0.0)),
                        proxy_sign,
                    )
                    self._gimbal_raw_deg = raw_deg
                    self._gimbal_ring_angle = new_ang
                    ring_r_px = float(payload.get("radius_px", self._gimbal_outer_r_px()))
                    dist_px = abs(float(np.linalg.norm(p - center_px)) - ring_r_px)
                else:
                    rot_axis = self._gimbal_drag_view_out if kind == "view_rotate" else basis[axis]
                    raw_deg, new_ang = compute_ring_rotation_step(
                        p,
                        center_px,
                        getattr(self, "_gimbal_ring_angle", None),
                        float(getattr(self, "_gimbal_raw_deg", 0.0)),
                        rot_axis,
                        self._gimbal_drag_view_out,
                        start_px=self._gimbal_start,
                        tangent_px=payload["tangent"],
                        grazing_cos=0.38 if is_proxy else 0.22,
                    )
                    self._gimbal_raw_deg = raw_deg
                    self._gimbal_ring_angle = new_ang

                    # 计算鼠标距量角器弧线的像素距离 distPx（<= 18px 自动磁吸，无需快捷键）
                    if kind == "view_rotate" or is_proxy:
                        ring_r_px = float(payload.get("radius_px", self._gimbal_outer_r_px()))
                        dist_px = abs(float(np.linalg.norm(p - center_px)) - ring_r_px)
                    else:
                        world_r = float(payload.get("world_r", 1.0)) * (0.96 / TRIAD_ARC_RATIO)
                        ring3 = build_ring_points(pivot, world_r, basis, axis, n_seg=72).astype(np.float64)
                        ring_p = self._gimbal_project_3d(ring3)
                        if ring_p is not None:
                            dist_px, _, _ = _nearest_segment(p, ring_p[:-1, :2], ring_p[1:, :2])
                            ring_r_px = float(np.mean(np.linalg.norm(ring_p[:-1, :2] - center_px, axis=1)))
                        else:
                            ring_r_px = self._gimbal_outer_r_px() * 0.96
                            dist_px = abs(float(np.linalg.norm(p - center_px)) - ring_r_px)

                amount, snapped, _ = evaluate_angular_snap(
                    raw_deg, dist_px, ring_radius_px=max(32.0, ring_r_px),
                    track_radius_px=TRACK_SNAP_RADIUS_PX, force_snap=force_snap,
                )
                self._gimbal_delta = amount
                self._gimbal_snapped = snapped
                drag_info = self._build_protractor_hud(kind, axis, payload, amount, snapped, p)
            else:
                # 兼容旧单元测试 mock ("rotate", axis, tangent_ndarray)
                direction = np.asarray(payload, dtype=float)
                denom = float(np.dot(direction, direction))
                if denom < 1e-12:
                    return
                amount = math.degrees(float(np.dot(p - self._gimbal_start, direction) / denom))
                if abs(amount - prev_delta) < 1e-8:
                    return
                self._gimbal_delta = amount
        else:
            return

        rotation, shift = self._gimbal_drag_transform()
        if alt_only:
            # Alt 拖拽：仅重定位/旋转万向节参考系本身，绝不修改原子坐标
            new_pivot = pivot + shift if kind in ("translate", "plane", "free") else pivot
            new_basis = basis @ rotation.T if kind in ("rotate", "view_rotate") else basis
            self._gimbal_alt_preview = (new_pivot, new_basis)
            self._draw_gimbal(new_pivot, basis=new_basis, drag_info=drag_info)
            self._status(self._gimbal_hud_text(kind, axis, snapped, alt_only=True))
            return

        # 若位移与旋转均未变化且已有预览，仍刷新标尺光标/长力臂（否则直接跳过）
        if (self._gimbal_preview is not None
                and kind not in ("rotate", "view_rotate", "translate")
                and np.allclose(self._gimbal_shift, prev_shift, rtol=0, atol=1e-8)
                and abs(self._gimbal_delta - prev_delta) < 1e-8):
            return

        if self._gimbal_preview is None:
            self._gimbal_begin_preview()
        self._gimbal_apply_preview_rt(rotation, shift)

        self._status(self._gimbal_hud_text(kind, axis, snapped, alt_only=False))
        if kind in ("translate", "plane", "free"):
            self._draw_gimbal(pivot + shift, basis=basis, drag_info=drag_info)
        else:
            self._draw_gimbal(pivot, basis=basis, drag_info=drag_info)

    def _preview_positions(self, drag, rotation, shift):
        coords = self._coords.copy()
        coords[drag] = coords[drag] @ rotation.T + shift
        session = getattr(self, "_symmetry_session", None)
        if session is not None and session.is_constraining():
            return session.preview_coords(self._symbols, self._coords, coords)
        return coords

    def _gimbal_apply_preview_rt(self, rotation: np.ndarray, shift: np.ndarray) -> None:
        """基于初始快照实时更新 3D 预览（整分子刚体矩阵 / 原地 GPU 网格直写 / 兼容占位回退）。"""
        if self._gimbal_preview is None:
            return
        transform, _, partial = self._gimbal_preview
        if partial is None:
            matrix = np.eye(4)
            matrix[:3, :3], matrix[3, :3] = rotation.T, shift
            transform.matrix = matrix
            return
        if isinstance(partial, tuple) and len(partial) == 2 and partial[0] == "inplace_mesh":
            from . import geometry
            st = partial[1]
            coords = self._preview_positions(st["drag_indices"], rotation, shift)

            moving_atoms = st["moving_atoms"]
            moving_vis = st["moving_vis"]
            if len(moving_vis):
                deltas = (coords[moving_atoms] - self._coords[moving_atoms]).astype(np.float32)
                atom_buf = st["atom_buf"]
                atom_buf[moving_vis] = st["base_atom_fv"][moving_vis] + deltas[:, None, :]
                _upload_vb_spans(
                    st["atom_mesh"]._vertices,
                    atom_buf.reshape(-1, 3),
                    st["atom_v_spans"],
                )

            bond_mesh = st["bond_mesh"]
            affected = st["affected_bonds"]
            if bond_mesh is not None and affected:
                bcache = st["bond_cache"]
                bond_v = st["bond_v"]
                bond_n = st["bond_n"]
                geometry.update_bonds_in_place(
                    coords, self._symbols,
                    bcache["bonds"], bcache["orders"], bcache["slices"],
                    affected, bond_v, bond_n,
                    radial=bcache["radial"],
                    radius=bcache["radius"],
                    atom_scale=bcache["atom_scale"],plan=getattr(self,"_display_plan",None),
                )
                _upload_vb_spans(bond_mesh._vertices, bond_v, st["bond_v_spans"])
                _upload_normal_spans(
                    getattr(bond_mesh, "shading_filter", None),
                    bond_n,
                    st["bond_v_spans"],
                )
            return

        atoms, bonds, guides, colors, edge_colors, pairs, indices, directions, moving_sites = partial
        coords = self._preview_positions(self._gimbal_drag_indices, rotation, shift)
        atoms.set_data(
            pos=coords, size=2.5 * self._atom_radii, edge_width_rel=0.10,
            face_color=colors, edge_color=edge_colors,
        )
        if len(pairs):
            bonds.set_data(pos=coords[pairs].reshape(-1, 3))
        if len(indices):
            offsets = directions.copy()
            offsets[moving_sites] = offsets[moving_sites] @ rotation.T
            starts = coords[indices]
            guides.set_data(pos=np.stack((starts, starts + offsets), axis=1).reshape(-1, 3))

    def _gimbal_hud_text(self, kind: str, axis: int, snapped: bool, *, alt_only: bool) -> str:
        names = self._gimbal_axis_labels()
        pre = "[枢轴重定位] " if alt_only else ""
        tag = " [磁吸]" if snapped else ""
        if kind == "translate":
            return f"{pre}沿 {names[axis]} 轴平移 {self._gimbal_delta:+.2f} Å{tag}"
        if kind == "plane":
            u_i, v_i = (axis + 1) % 3, (axis + 2) % 3
            du, dv = getattr(self, "_gimbal_plane_delta", (0.0, 0.0))
            return f"{pre}在 {names[u_i]}{names[v_i]} 平面平移 ({du:+.2f}, {dv:+.2f}) Å{tag}"
        if kind == "free":
            s = getattr(self, "_gimbal_shift", np.zeros(3))
            return f"{pre}自由平移 ({s[0]:+.2f}, {s[1]:+.2f}, {s[2]:+.2f}) Å{tag}"
        if kind == "view_rotate":
            return f"{pre}绕视图视线轴旋转 {self._gimbal_delta:+.1f}°{tag}"
        return f"{pre}绕 {names[axis]} 轴旋转 {self._gimbal_delta:+.1f}°{tag}"

    def _gimbal_drag_transform(self) -> tuple[np.ndarray, np.ndarray]:
        kind, axis, _ = self._gimbal_drag
        basis = getattr(self, "_gimbal_drag_basis", np.eye(3, dtype=float))
        pivot = getattr(self, "_gimbal_drag_pivot", np.asarray(self._gimbal_geometry[0], dtype=float))
        if kind == "translate":
            shift = getattr(self, "_gimbal_shift", None)
            if shift is None:
                shift = basis[axis] * self._gimbal_delta
            return np.eye(3), shift
        if kind in ("plane", "free"):
            return np.eye(3), getattr(self, "_gimbal_shift", np.zeros(3, dtype=float))
        rot_axis = (
            getattr(self, "_gimbal_drag_view_out", np.array([0.0, 0.0, 1.0]))
            if kind == "view_rotate"
            else basis[axis]
        )
        rotation = _rotation_matrix(rot_axis, self._gimbal_delta)
        return rotation, pivot - rotation @ pivot

    def _gimbal_hide_labels(self) -> None:
        """变换拖动期间暂时隐藏三维原子标签（文字不参与实时变换），结束后再按新坐标刷新。"""
        hidden = list(getattr(self, "_gimbal_hidden_labels", None) or [])
        for attr in ("_labels", "_ext_pick_labels"):
            vis = getattr(self, attr, None)
            if vis is not None and getattr(vis, "visible", False) and vis not in hidden:
                vis.visible = False
                hidden.append(vis)
        self._gimbal_hidden_labels = hidden

    def _gimbal_restore_labels(self) -> None:
        for vis in getattr(self, "_gimbal_hidden_labels", None) or []:
            try:
                vis.visible = True
            except Exception:  # noqa: BLE001
                pass
        self._gimbal_hidden_labels = []

    def _gimbal_begin_preview(self):
        from vispy.visuals.transforms import ChainTransform, MatrixTransform
        from .geometry import display_color

        self._gimbal_hide_labels()
        model = [*self._molecule_meshes(), *self._marks]
        if len(self._gimbal_drag_indices) == self.struct.n_atoms:
            transform = MatrixTransform()
            current = [(visual, visual.transform) for visual in model]
            for visual, old in current:
                visual.transform = (
                    ChainTransform(transform, old)
                    if isinstance(old, MatrixTransform)
                    else transform
                )
            self._gimbal_preview = transform, current, None
            return

        # 若此前整分子刚体拖动留下了非单位矩阵变换，先重建网格对齐当前坐标，确保原地直写精确
        atom_mesh = getattr(self, "_mesh_atoms", None)
        atom_cache = getattr(self, "_mesh_atom_cache", None)
        if atom_mesh is not None and atom_cache is not None:
            snap = atom_cache.get("coords_snap")
            tr = getattr(atom_mesh, "transform", None)
            has_mat_tr = (
                isinstance(tr, MatrixTransform)
                and not np.allclose(tr.matrix, np.eye(4), atol=1e-7)
            )
            if (
                has_mat_tr
                or snap is None
                or snap.shape != self._coords.shape
                or not np.allclose(snap, self._coords, atol=1e-7)
            ):
                self._rebuild()
                atom_mesh = getattr(self, "_mesh_atoms", None)
                atom_cache = getattr(self, "_mesh_atom_cache", None)

        # 首选路径：原地 GPU 缓冲直写更新真实 3D 球棍网格，拖动期间全程保持当前材质与化学键粗细，零样式突变
        if (
            atom_mesh is not None
            and atom_cache is not None
            and hasattr(atom_mesh, "_vertices")
            and hasattr(atom_mesh._vertices, "set_data")
        ):
            if getattr(atom_mesh, "_data_changed", False):
                atom_mesh._update_data()
            bond_mesh = getattr(self, "_mesh_bonds", None)
            bond_cache = getattr(self, "_mesh_bond_cache", None)
            if (
                bond_mesh is not None
                and bond_cache is not None
                and hasattr(bond_mesh, "_vertices")
                and hasattr(bond_mesh._vertices, "set_data")
            ):
                if getattr(bond_mesh, "_data_changed", False):
                    bond_mesh._update_data()
            else:
                bond_mesh = None
                bond_cache = None

            drag_indices = [int(i) for i in self._gimbal_drag_indices]
            session = getattr(self, "_symmetry_session", None)
            moving = drag_indices
            if session is not None and session.is_constraining():
                moving = session.expand_indices(self._symbols, self._coords, drag_indices)
            drag_set = set(moving)
            idx_to_vis = atom_cache["idx_to_vis"]
            moving_pairs = [(a, idx_to_vis[a]) for a in moving if a in idx_to_vis]
            moving_atoms = np.asarray([p[0] for p in moving_pairs], dtype=int)
            moving_vis = np.asarray([p[1] for p in moving_pairs], dtype=int)

            affected_bonds: list[int] = []
            bond_v = None
            bond_n = None
            if bond_mesh is not None and bond_cache is not None:
                affected_bonds = [
                    k for k, (bi, bj) in enumerate(bond_cache["bonds"])
                    if bi in drag_set or bj in drag_set
                ]
                if affected_bonds:
                    bond_v = bond_cache["base_face_verts"].copy()
                    bond_n = bond_cache["base_normals"].copy()

            # 仅临时隐藏随位置失效的辅助覆盖层；真实原子与化学键网格全程保持可见
            extras = [
                v for v in (
                    *self._marks,
                    getattr(self, "_mesh_open_bonds", None),
                    getattr(self, "_mesh_bonds_ghost", None),
                )
                if v is not None
            ]
            hidden_extras = [(v, v.visible) for v in extras]
            for v in extras:
                v.visible = False

            base_atom_fv = atom_cache["base_face_verts"]
            v_per_atom = int(base_atom_fv.shape[1]) if base_atom_fv.ndim >= 2 else 0
            atom_v_spans = _coalesce_spans(
                [(int(vp) * v_per_atom, (int(vp) + 1) * v_per_atom) for vp in moving_vis]
            )
            bond_v_spans = (
                _coalesce_spans([bond_cache["slices"][k] for k in affected_bonds])
                if (bond_mesh is not None and bond_cache is not None and affected_bonds)
                else []
            )
            state = {
                "drag_indices": drag_indices,
                "atom_mesh": atom_mesh,
                "base_atom_fv": base_atom_fv,
                "atom_buf": base_atom_fv.copy(),
                "moving_atoms": moving_atoms,
                "moving_vis": moving_vis,
                "atom_v_spans": atom_v_spans,
                "bond_mesh": bond_mesh,
                "bond_cache": bond_cache,
                "affected_bonds": affected_bonds,
                "bond_v": bond_v,
                "bond_n": bond_n,
                "bond_v_spans": bond_v_spans,
            }
            self._gimbal_preview = (None, hidden_extras, ("inplace_mesh", state))
            return

        # 兼容无真实 GPU 缓冲的无头单元测试回退路径
        current = [(visual, visual.visible) for visual in model]
        for visual in model:
            visual.visible = False
        atoms = self.scene.visuals.Markers(scaling="scene", spherical=True, parent=self.view.scene)
        atoms.set_gl_state("translucent", depth_test=True)
        bonds = self.scene.visuals.Line(
            color=(0.69, 0.71, 0.74, 0.85), width=2, connect="segments", parent=self.view.scene,
        )
        guides = self.scene.visuals.Line(
            color=(0.56, 0.72, 0.96, 0.86), width=2, connect="segments", parent=self.view.scene,
        )
        colors = np.asarray([(*display_color(symbol), 1.0) for symbol in self._symbols])
        hidden=self.display_hidden() if hasattr(self,"display_hidden") else self._hidden
        plan=getattr(self,"_display_plan",None)
        if plan is not None:
            colors[:,:3]=plan.rgb
            colors[:,3]=plan.opacity
            colors[list(hidden),3]=0.
        colors[list(self._hidden), 3] = 0.09
        edge_colors = np.zeros_like(colors)
        edge_colors[list(self._selected)] = (0.06, 0.62, 1.0, 1.0)
        pairs = np.asarray(
            [(bond.i, bond.j) for bond in self._display_bonds
             if bond.i not in hidden and bond.j not in hidden],
            dtype=int,
        )
        sites = [(i, direction) for i, direction, _ in self.struct.bond_sites if i not in hidden]
        indices = np.asarray([i for i, _ in sites], dtype=int)
        directions = np.asarray([direction for _, direction in sites]) * 0.92
        moving_sites = np.isin(indices, self._gimbal_drag_indices)
        self._gimbal_preview = (
            None, current,
            (atoms, bonds, guides, colors, edge_colors, pairs, indices, directions, moving_sites),
        )

    def _gimbal_clear_preview(self, *, commit: bool = False):
        if self._gimbal_preview is None:
            self._gimbal_restore_labels()
            return False
        transform, changed, partial = self._gimbal_preview
        self._gimbal_preview = None
        # 标签在提交后由 _changed / _rebuild 按新坐标重建；取消时原位恢复显示
        self._gimbal_restore_labels()
        if transform is not None:
            from vispy.visuals.transforms import MatrixTransform
            for visual, old in changed:
                if not commit:
                    visual.transform = old
                elif isinstance(old, MatrixTransform):
                    visual.transform = MatrixTransform(old.matrix @ transform.matrix)
            return commit
        if isinstance(partial, tuple) and len(partial) == 2 and partial[0] == "inplace_mesh":
            st = partial[1]
            if not commit:
                try:
                    _upload_vb_spans(
                        st["atom_mesh"]._vertices,
                        st["base_atom_fv"].reshape(-1, 3),
                        st["atom_v_spans"],
                    )
                    if st["bond_mesh"] is not None and st["affected_bonds"] and st["bond_cache"] is not None:
                        _upload_vb_spans(
                            st["bond_mesh"]._vertices,
                            st["bond_cache"]["base_face_verts"],
                            st["bond_v_spans"],
                        )
                        _upload_normal_spans(
                            getattr(st["bond_mesh"], "shading_filter", None),
                            st["bond_cache"]["base_normals"],
                            st["bond_v_spans"],
                        )
                except Exception:  # noqa: BLE001
                    pass
            for visual, visible in changed:
                visual.visible = visible
            return False
        for visual in partial[:3]:
            visual.parent = None
        for visual, visible in changed:
            visual.visible = visible
        return False

    def _gimbal_release(self):
        if not self._gimbal_drag:
            return
        handle = self._gimbal_drag
        kind, axis, _ = handle
        activated = bool(getattr(self, "_gimbal_drag_activated", False))
        alt_only = bool(getattr(self, "_gimbal_drag_alt", False))
        start_pos = np.asarray(self._gimbal_start, dtype=float)

        if not activated:
            # 死区内单击抬起：切换 selected_part 聚焦态 + 记录时间戳供 280ms 双击判定（零坐标修改、零撤销记录）
            part_key = (kind, axis)
            self._gimbal_drag = None
            self._gimbal_drag_activated = False
            self._gimbal_drag_alt = False
            self._gimbal_drag_proxy = False
            self._gimbal_drag_via_proxy = False
            toggled_off = False
            if not alt_only:
                if getattr(self, "_gimbal_selected_part", None) == part_key:
                    self._gimbal_selected_part = None
                    self._gimbal_wheel_accum = 0.0
                    self._gimbal_wheel_part = None
                    self._gimbal_proxy_axis = None
                    self._gimbal_proxy_mode = None
                    toggled_off = True
                    self._status(tr("已取消万向节部件聚焦"))
                else:
                    self._gimbal_selected_part = part_key
                    if kind != "rotate" or getattr(self, "_gimbal_proxy_axis", None) != axis:
                        self._gimbal_proxy_axis = None
                        self._gimbal_proxy_mode = None
                    lbl = self._gimbal_part_label(part_key)
                    self._status(
                        f"已聚焦 {lbl}：↑/↓ 或 Alt+滚轮定量微调（Shift 精细档），直接键入数字精确输入，Esc 或点空白取消。"
                    )
            self._gimbal_last_click = (monotonic(), start_pos.copy(), part_key, toggled_off)
            self._set_gimbal_cursor("open")
            self._draw_gimbal(self._gimbal_geometry[0])
            return

        rotation, shift = self._gimbal_drag_transform()
        amount = self._gimbal_delta
        plane_delta = getattr(self, "_gimbal_plane_delta", (0.0, 0.0))
        indices = self._gimbal_drag_indices
        alt_preview = getattr(self, "_gimbal_alt_preview", None)
        self._gimbal_drag = None
        self._gimbal_drag_activated = False
        self._gimbal_drag_alt = False
        self._gimbal_drag_proxy = False
        self._gimbal_drag_via_proxy = False
        self._gimbal_alt_preview = None
        self._gimbal_hovered = None
        if getattr(self, "_gimbal_selected_part", None) not in (None, (kind, axis)):
            self._gimbal_selected_part = None
            self._gimbal_proxy_axis = None
            self._gimbal_proxy_mode = None
        self._set_gimbal_cursor(None)

        if alt_only:
            if alt_preview is not None:
                self._gimbal_custom_pivot = alt_preview[0].copy()
                self._gimbal_custom_basis = alt_preview[1].copy()
                self._gimbal_anchor_label = "自定义枢轴参考系"
            self._update_gimbal()
            self._status("已重定位万向节参考系（未修改原子坐标）")
            return

        changed = not (
            np.allclose(rotation, np.eye(3), rtol=0, atol=1e-8)
            and np.allclose(shift, 0, rtol=0, atol=1e-8)
        )
        kept_meshes = self._gimbal_clear_preview(commit=changed)
        if not changed:
            self._update_gimbal()
            return

        # 若用户已自定义枢轴/键轴，随原子同步平移/旋转参考系保持贴合
        if getattr(self, "_gimbal_custom_pivot", None) is not None:
            if kind in ("translate", "plane", "free"):
                self._gimbal_custom_pivot = self._gimbal_custom_pivot + shift
        if getattr(self, "_gimbal_custom_basis", None) is not None:
            if kind in ("rotate", "view_rotate"):
                self._gimbal_custom_basis = self._gimbal_custom_basis @ rotation.T

        names = self._gimbal_axis_labels()
        if kind == "translate":
            message = f"已沿 {names[axis]} 轴平移 {amount:+.2f} Å"
        elif kind == "plane":
            u_i, v_i = (axis + 1) % 3, (axis + 2) % 3
            message = f"已在 {names[u_i]}{names[v_i]} 平面平移 ({plane_delta[0]:+.2f}, {plane_delta[1]:+.2f}) Å"
        elif kind == "free":
            message = f"已自由平移 ({shift[0]:+.2f}, {shift[1]:+.2f}, {shift[2]:+.2f}) Å"
        elif kind == "view_rotate":
            message = f"已绕视线轴旋转 {amount:+.1f}°"
        else:
            message = f"已绕 {names[axis]} 轴旋转 {amount:+.1f}°"

        sess = getattr(self, "_symmetry_session", None)
        force_rebuild = bool(sess is not None and sess.is_constraining())
        self._mutate(
            message,
            lambda: self._gimbal_commit_transform(indices, rotation, shift),
            keep_selection=True,
            recenter=False,
            rebuild=(force_rebuild or (not kept_meshes)),
        )
        if self.gimbal_active():
            self._update_gimbal()

    def _gimbal_commit_transform(self, indices, rotation, shift):
        selected = set(indices)
        for i, coord in zip(indices, self._coords[indices] @ rotation.T + shift):
            self.struct.set_position(i, *coord)
        self.struct.bond_sites = [
            (i, tuple(rotation @ direction) if i in selected else direction, order)
            for i, direction, order in self.struct.bond_sites
        ]

    # ------------------------------------------------------------ 双击原位精确输入（第五节）

    def _popover_rt_from_payload(self, payload: dict, ctx: dict) -> tuple[np.ndarray, np.ndarray, str]:
        """根据原位输入框数值与初始快照 ctx，无累积误差地计算 (R, shift, commit_msg)。"""
        kind = payload["kind"]
        axis = int(payload["axis"])
        vals = payload["values"]
        abs_mode = bool(payload.get("abs_mode", False))
        basis = ctx["basis"]
        pivot = ctx["pivot"]
        view_out = ctx["view_out"]
        names = self._gimbal_axis_labels()

        if kind == "translate":
            d = float(vals[0])
            return np.eye(3), basis[axis] * d, f"已精确沿 {names[axis]} 轴平移 {d:+.3f} Å"
        if kind == "plane":
            du, dv = float(vals[0]), float(vals[1])
            u_i, v_i = (axis + 1) % 3, (axis + 2) % 3
            shift = du * basis[u_i] + dv * basis[v_i]
            return np.eye(3), shift, f"已精确在 {names[u_i]}{names[v_i]} 平面平移 ({du:+.3f}, {dv:+.3f}) Å"
        if kind == "rotate":
            ang = float(vals[0])
            rot = _rotation_matrix(basis[axis], ang)
            return rot, pivot - rot @ pivot, f"已精确绕 {names[axis]} 轴旋转 {ang:+.2f}°"
        if kind == "view_rotate":
            ang = float(vals[0])
            rot = _rotation_matrix(view_out, ang)
            return rot, pivot - rot @ pivot, f"已精确绕视线轴旋转 {ang:+.2f}°"
        # 中心枢轴球：相对位移 ΔX/ΔY/ΔZ 或 目标绝对坐标 X/Y/Z
        vec = np.array([float(vals[0]), float(vals[1]), float(vals[2])], dtype=float)
        if abs_mode:
            shift = vec - pivot
            msg = f"已精确移动枢轴至坐标 ({vec[0]:.3f}, {vec[1]:.3f}, {vec[2]:.3f}) Å"
        else:
            shift = vec
            msg = f"已精确平移 ({vec[0]:+.3f}, {vec[1]:+.3f}, {vec[2]:+.3f}) Å"
        return np.eye(3), shift, msg

    def _open_triad_popover(self, handle, anchor_px, *, alt_pivot_only: bool = False,
                            initial_text: str | None = None):
        """在双击或聚焦直键的子部件旁弹出原位轻量数值框，支持实时预览、Enter 提交单步撤销与 Esc 回滚。"""
        self._cancel_triad_popover()
        native = getattr(getattr(self, "canvas", None), "native", None)
        if native is None or self._gimbal_geometry is None:
            return None
        from .triad_popover import TriadInlinePopover

        kind, axis, _ = handle
        pivot0 = np.asarray(self._gimbal_geometry[0], dtype=float).copy()
        basis0 = self._gimbal_basis_now().copy()
        va = self._gimbal_view_axes()
        view_out0 = np.asarray(va[2], dtype=float) if va is not None else np.array([0.0, 0.0, 1.0])
        indices = np.asarray(self._gimbal_indices(), dtype=int)

        ctx = {
            "pivot": pivot0,
            "basis": basis0,
            "cur_pivot": pivot0.copy(),
            "cur_basis": basis0.copy(),
            "view_out": view_out0,
            "indices": indices,
            "alt_pivot_only": bool(alt_pivot_only),
        }
        self._gimbal_popover_ctx = ctx
        self._gimbal_drag_indices = indices
        # 延迟到首次数值修改时再启动局部拓扑预览，确保打开浮窗瞬间分子始终完整可见
        self._gimbal_preview = None

        pop = TriadInlinePopover(
            native,
            kind=kind,
            axis=axis,
            anchor_px=anchor_px,
            axis_labels=self._gimbal_axis_labels(),
            pivot_world=tuple(pivot0.tolist()),
            alt_pivot_only=alt_pivot_only,
            initial_text=initial_text,
        )
        # 先登记 _gimbal_popover 再转移焦点，防止临时 W 模式 FocusOut 误关万向节
        self._gimbal_popover = pop

        def _on_preview(payload: dict):
            rot, shift, msg = self._popover_rt_from_payload(payload, ctx)
            new_piv = ctx["pivot"] + shift if payload["kind"] in ("translate", "plane", "free") else ctx["pivot"]
            new_bas = ctx["basis"] @ rot.T if payload["kind"] in ("rotate", "view_rotate") else ctx["basis"]
            ctx["cur_pivot"] = new_piv
            ctx["cur_basis"] = new_bas
            if ctx["alt_pivot_only"]:
                self._draw_gimbal(new_piv, basis=new_bas)
            else:
                if self._gimbal_preview is None:
                    self._gimbal_begin_preview()
                self._gimbal_apply_preview_rt(rot, shift)
                self._draw_gimbal(new_piv, basis=ctx["basis"])
            self._status(f"预览：{msg}")

        def _finish_popover_focus():
            if getattr(self, "_gimbal_key", None) is not None:
                self._gimbal_key_release(interrupted=True)
            else:
                try:
                    native.setFocus()
                except Exception:  # noqa: BLE001
                    pass

        def _on_commit(payload: dict):
            self._gimbal_popover = None
            self._gimbal_popover_ctx = None
            rot, shift, msg = self._popover_rt_from_payload(payload, ctx)
            changed = not (
                np.allclose(rot, np.eye(3), rtol=0, atol=1e-9)
                and np.allclose(shift, 0, rtol=0, atol=1e-9)
            )
            if ctx["alt_pivot_only"]:
                if changed:
                    if payload["kind"] in ("translate", "plane", "free"):
                        self._gimbal_custom_pivot = ctx["pivot"] + shift
                    if payload["kind"] in ("rotate", "view_rotate"):
                        self._gimbal_custom_basis = ctx["basis"] @ rot.T
                    self._gimbal_anchor_label = "自定义枢轴参考系"
                self._update_gimbal()
                self._status("已精确重定位万向节参考系")
                _finish_popover_focus()
                return

            kept_meshes = self._gimbal_clear_preview(commit=changed)
            if not changed:
                self._update_gimbal()
                _finish_popover_focus()
                return
            if getattr(self, "_gimbal_custom_pivot", None) is not None and payload["kind"] in ("translate", "plane", "free"):
                self._gimbal_custom_pivot = self._gimbal_custom_pivot + shift
            if getattr(self, "_gimbal_custom_basis", None) is not None and payload["kind"] in ("rotate", "view_rotate"):
                self._gimbal_custom_basis = self._gimbal_custom_basis @ rot.T
            sess = getattr(self, "_symmetry_session", None)
            force_rebuild = bool(sess is not None and sess.is_constraining())
            self._mutate(
                msg,
                lambda: self._gimbal_commit_transform(ctx["indices"], rot, shift),
                keep_selection=True,
                recenter=False,
                rebuild=(force_rebuild or (not kept_meshes)),
            )
            if self.gimbal_active():
                self._update_gimbal()
            _finish_popover_focus()

        def _on_cancel():
            self._gimbal_popover = None
            self._gimbal_popover_ctx = None
            if not ctx["alt_pivot_only"]:
                self._gimbal_clear_preview(commit=False)
            if self.gimbal_active():
                self._update_gimbal()
            self._status(tr("已取消精确输入"))
            _finish_popover_focus()

        pop.preview_changed.connect(_on_preview)
        pop.committed.connect(_on_commit)
        pop.cancelled.connect(_on_cancel)
        pop.focus_initial()
        self._draw_gimbal(pivot0, basis=basis0)
        if initial_text:
            init_payload = pop.payload()
            if init_payload is not None and any(abs(float(v)) > 1e-12 for v in init_payload["values"]):
                _on_preview(init_payload)
        return pop

    def _cancel_triad_popover(self):
        pop = getattr(self, "_gimbal_popover", None)
        if pop is not None:
            pop.cancel()

    # ------------------------------------------------------------ 参数化对话框（兼容右键菜单与 API）

    def _gimbal_dialog(self):
        if not (self._gimbal_indices() if self.gimbal_active() else self._selected):
            self._status(tr("请选择万向节作用原子"))
            return
        from .viewer import _qt
        QtW, _, _ = _qt()
        from PySide6.QtWidgets import QComboBox
        dlg = QtW.QDialog(self.canvas.native)
        dlg.setWindowTitle("万向节 · 参数化输入")
        dlg.setMinimumWidth(340)
        form = QtW.QFormLayout(dlg)
        dx, dy, dz, ang = (QtW.QDoubleSpinBox() for _ in range(4))
        for entry in (dx, dy, dz, ang):
            entry.setRange(-9999.0, 9999.0)
            entry.setDecimals(3)
        basis = self._gimbal_basis_now()
        names = self._gimbal_axis_labels()
        axis_combo = QComboBox()
        for i, nm in enumerate(names):
            axis_combo.addItem(f"{nm} 轴", basis[i].copy())
        form.addRow(f"平移 Δ{names[0]} (Å)：", dx)
        form.addRow(f"平移 Δ{names[1]} (Å)：", dy)
        form.addRow(f"平移 Δ{names[2]} (Å)：", dz)
        form.addRow("旋转角 (°)：", ang)
        form.addRow("旋转轴：", axis_combo)

        def apply():
            tx, ty, tz, a = (entry.value() for entry in (dx, dy, dz, ang))
            axis = np.asarray(axis_combo.currentData(), dtype=float)
            t_world = tx * basis[0] + ty * basis[1] + tz * basis[2]
            self._gimbal_apply(t_world, axis, a)
            dlg.accept()

        btn = QtW.QPushButton("应用")
        btn.clicked.connect(apply)
        form.addRow(btn)
        self._exec_tool_dialog(dlg)

    def _gimbal_apply(self, translate_vec: np.ndarray, axis: np.ndarray | None = None,
                      angle_deg: float = 0.0):
        """一次性应用平移 + 旋转（单次撤销快照）。"""
        indices = self._gimbal_indices() if self.gimbal_active() else self._selected
        if not indices:
            return
        t_world = np.asarray(translate_vec, dtype=float)
        custom_piv = getattr(self, "_gimbal_custom_pivot", None)
        center = (
            np.asarray(custom_piv, dtype=float)
            if custom_piv is not None
            else self._coords[indices].mean(axis=0)
        )
        allow_rot = (len(indices) > 1 or float(np.linalg.norm(self._coords[indices[0]] - center)) > 1e-4)
        rotation = (
            _rotation_matrix(np.asarray(axis, dtype=float), float(angle_deg))
            if (allow_rot and axis is not None and (angle_deg % 360.0))
            else np.eye(3, dtype=float)
        )
        shift = center - rotation @ center + t_world
        if np.allclose(rotation, np.eye(3), rtol=0, atol=1e-10) and np.allclose(shift, 0, rtol=0, atol=1e-10):
            return
        self._mutate(
            "已应用万向节变换",
            lambda: self._gimbal_commit_transform(indices, rotation, shift),
            keep_selection=True,
            recenter=False,
        )
        if self.gimbal_active():
            self._update_gimbal()
