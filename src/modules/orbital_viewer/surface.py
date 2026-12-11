# -*- coding: utf-8 -*-
"""orbital_viewer.surface —— 等值面提取（marching cubes）与解析 GTO 顶点法线。

核心优化（P1-1 / P1-2）：
- Surface 主存储紧凑顶点法线 ``vert_normals: (V, 3) float32``，``normals`` 改为按需兼容懒属性，
  渲染管线（IndexedOrbitalVisual）与 .mesh.npz 缓存全程零 ``(3F, 3)`` 面展开分配；
- ``extract_both`` 优先走 ``ov_iso.dll`` v102 单趟共享 8×8×8 块极值的正负双相提取接口。
"""
from __future__ import annotations

import numpy as np

from modules.orbital_viewer.basis import Grid


class Surface:
    """单相位分子轨道等值面网格（主存索引化顶点法线，兼容按需面展开 normals 属性）。"""

    def __init__(
        self,
        vertices: np.ndarray,
        faces: np.ndarray,
        sign: int,
        normals: np.ndarray | None = None,
        vert_normals: np.ndarray | None = None,
    ):
        self.vertices = vertices
        self.faces = faces
        self.sign = int(sign)
        self.vert_normals = vert_normals
        self._normals = normals

    @property
    def is_empty(self) -> bool:
        return len(self.vertices) == 0 or len(self.faces) == 0

    @property
    def normals(self) -> np.ndarray | None:
        if self._normals is not None:
            return self._normals
        if (
            self.vert_normals is not None
            and len(self.faces) > 0
            and len(self.vert_normals) == len(self.vertices)
        ):
            return np.ascontiguousarray(self.vert_normals[self.faces].reshape(-1, 3), dtype=np.float32)
        return None

    @normals.setter
    def normals(self, val: np.ndarray | None) -> None:
        self._normals = val


def extract_surface(values: np.ndarray, grid: Grid, level: float,
                    sign: int = 1, *, _gradients=None) -> Surface:
    """从网格值里提取 ``values == sign*level`` 的等值面，并计算平滑解析场梯度顶点外法线。"""
    from vendor.orcaview.isosurface import extract_surface as _vendor_extract, trilinear
    d = _vendor_extract(values, grid, level, sign)
    verts, faces = d["vertices"], d["faces"]
    vert_normals = d.get("vert_normals")
    normals = d.get("normals")
    if len(faces) and (vert_normals is None or len(vert_normals) != len(verts)):
        if normals is not None and len(normals) == len(faces) * 3:
            from vendor.orcaview.lighting import _vertex_normals_from_mesh
            vert_normals = _vertex_normals_from_mesh(verts, faces, normals)
            normals = None
        else:
            grads = _gradients if _gradients is not None else np.gradient(values)
            dir_sign = -1.0 if sign > 0 else 1.0
            vn = np.column_stack([trilinear(g, grid, verts) for g in grads]) * dir_sign
            vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-7)
            tri = verts[faces]
            areas = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            if np.einsum("ij,ij->", areas, vn[faces[:, 0]]) < 0:
                faces = faces[:, [0, 2, 1]]
            vert_normals = vn.astype(np.float32)
            normals = None
    elif vert_normals is not None and len(vert_normals) == len(verts):
        # 已有紧凑顶点法线时释放冗余 3F 面展开数组，由懒属性按需提供兼容读取
        normals = None
    return Surface(
        vertices=np.asarray(verts, dtype=np.float32),
        faces=np.asarray(faces, dtype=np.uint32),
        sign=d["sign"],
        normals=normals,
        vert_normals=vert_normals,
    )


def extract_both(values: np.ndarray, grid: Grid, level: float) -> list[Surface]:
    """正、负两个相位的等值面（优先单趟 C++20 块跳双相提取，零 9*F 面展开；缺失时回退 NumPy）。"""
    lvl = float(level)
    if np.isfinite(lvl) and lvl > 0.0:
        try:
            from vendor.orcaview.iso_native import extract_both_isosurfaces_native
            pair = extract_both_isosurfaces_native(values, grid, lvl)
            if pair is not None:
                out_native: list[Surface] = []
                for d in pair:
                    if len(d["vertices"]) > 0 and len(d["faces"]) > 0:
                        out_native.append(Surface(
                            vertices=d["vertices"],
                            faces=d["faces"],
                            sign=d["sign"],
                            normals=None,
                            vert_normals=d["vert_normals"],
                        ))
                return out_native
        except Exception:  # noqa: BLE001
            pass

    from vendor.orcaview.iso_native import available as _native_ok
    grads = None if _native_ok() else np.gradient(values)
    out: list[Surface] = []
    for sign in (1, -1):
        s = extract_surface(values, grid, level, sign=sign, _gradients=grads)
        if not s.is_empty:
            out.append(s)
    return out


def surface_stats(surf: Surface) -> dict:
    """体积/面积等轻量统计（状态栏用）。"""
    if surf.is_empty:
        return {"n_vertices": 0, "n_faces": 0}
    v, f = surf.vertices, surf.faces
    tri = v[f]
    area = 0.5 * float(np.linalg.norm(
        np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum())
    return {"n_vertices": len(v), "n_faces": len(f), "area": area}


def apply_analytical_normals(
    surfaces: list[Surface],
    evaluator,
    orbital_index: int,
    *,
    enabled: bool = True,
) -> list[Surface]:
    """为等值面计算或切换 GTO 精确解析梯度顶点外法线 ∇ψ(r)（仅存紧凑 (V, 3) vert_normals，零 3F 展开）。"""
    if not surfaces:
        return surfaces
    for s in surfaces:
        if s.is_empty:
            continue
        if getattr(s, "_grid_vert_normals", None) is None and s.vert_normals is not None:
            try:
                setattr(s, "_grid_vert_normals", s.vert_normals)
            except Exception:  # noqa: BLE001
                pass
        if not enabled:
            gvn = getattr(s, "_grid_vert_normals", None)
            if gvn is not None:
                s.vert_normals = gvn
                s._normals = None
            continue
        cached_avn = getattr(s, "_analytic_vert_normals", None)
        if (
            cached_avn is not None
            and getattr(s, "_analytic_orb_idx", None) == int(orbital_index)
            and len(cached_avn) == len(s.vertices)
        ):
            s.vert_normals = cached_avn
            s._normals = None
            continue
        if evaluator is None or not hasattr(evaluator, "gradients_at_points"):
            continue
        grads = evaluator.gradients_at_points(int(orbital_index), s.vertices)
        dir_sign = -1.0 if s.sign > 0 else 1.0
        raw_vn = grads * dir_sign
        norms = np.linalg.norm(raw_vn, axis=1, keepdims=True)
        valid = norms[:, 0] > 1e-8
        vn = np.empty_like(raw_vn, dtype=np.float32)
        if np.any(valid):
            vn[valid] = (raw_vn[valid] / norms[valid]).astype(np.float32)
        if not np.all(valid):
            fallback = getattr(s, "_grid_vert_normals", None)
            if fallback is not None and len(fallback) == len(vn):
                vn[~valid] = np.asarray(fallback[~valid], dtype=np.float32)
            else:
                vn[~valid] = np.array([0.0, 0.0, 1.0], dtype=np.float32)
        s.vert_normals = vn
        s._normals = None
        try:
            setattr(s, "_analytic_vert_normals", vn)
            setattr(s, "_analytic_orb_idx", int(orbital_index))
        except Exception:  # noqa: BLE001
            pass
    return surfaces
