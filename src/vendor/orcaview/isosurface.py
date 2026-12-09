# -*- coding: utf-8 -*-
"""vendor.orcaview.isosurface —— marching cubes 等值面提取（通用，无业务依赖）。

用 vispy 自带 marching cubes（Bourke 表，纯 numpy 向量化，无 scikit-image）。
返回世界坐标（Å）+ 面索引，UI 只负责画。
"""
from __future__ import annotations

import warnings

import numpy as np

from vendor.orcaview.grid import Grid


def _marching_cubes(values: np.ndarray, level: float) -> tuple[np.ndarray, np.ndarray]:
    from vispy.geometry.isosurface import isosurface as _isosurface
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        verts, faces = _isosurface(np.ascontiguousarray(values, dtype=np.float32),
                                   float(level))
    return np.asarray(verts), np.asarray(faces)


def extract_surface(values: np.ndarray, grid: Grid, level: float,
                    sign: int = 1) -> dict:
    """提取 ``values == sign*level`` 等值面（sign=-1 取负相位）。

    返回 {"vertices": (N,3) Å, "faces": (M,3) uint32, "sign": int}；空面 N=0。
    """
    if sign not in (-1, 1):
        raise ValueError("sign 必须为 +1 或 -1")
    lvl = float(level)
    if not np.isfinite(lvl) or lvl <= 0.0:
        raise ValueError("等值必须为有限正数")

    arr = np.asarray(values, dtype=np.float32)
    empty = {"vertices": np.zeros((0, 3), dtype=np.float64),
             "faces": np.zeros((0, 3), dtype=np.uint32),
             "sign": int(sign)}
    if arr.ndim != 3 or arr.size == 0 or any(s < 2 for s in arr.shape):
        return empty
    if arr.shape != tuple(grid.shape):
        raise ValueError(f"网格体数据形状 {arr.shape} 与 Grid {grid.shape} 不一致")

    # 优先走原生 C++20 块跳 Marching Cubes 引擎（8x8x8 块极值裁剪 + 顶点解析梯度，提速 60~120×）
    try:
        from vendor.orcaview.iso_native import extract_isosurface_native
        native = extract_isosurface_native(arr, grid, lvl, int(sign))
        if native is not None:
            return native
    except Exception:  # noqa: BLE001
        pass

    data = arr if sign > 0 else -arr
    finite = np.isfinite(data)
    if not np.any(finite):
        return empty
    if not np.all(finite):
        data = np.where(finite, data, np.float32(0.0))
    dmin = float(data.min())
    dmax = float(data.max())
    if lvl < dmin or lvl > dmax:
        return empty

    verts, faces = _marching_cubes(data, lvl)
    if len(verts) == 0 or len(faces) == 0:
        return empty
    return {"vertices": grid.world(verts), "faces": faces.astype(np.uint32),
            "sign": int(sign)}


def trilinear(values: np.ndarray, grid: Grid, points: np.ndarray) -> np.ndarray:
    """在网格值上三线性插值到任意世界坐标点 (N,3)。越界连续 clamp 到边界且分块低内存。"""
    pts = np.asarray(points, dtype=np.float64)
    if pts.size == 0:
        return np.zeros(0, dtype=np.float64)
    pts = pts.reshape(-1, 3)
    nx, ny, nz = (int(s) for s in grid.shape)
    if nx <= 0 or ny <= 0 or nz <= 0:
        raise ValueError("网格维度必须为正")

    hi_lim = np.array([nx - 1, ny - 1, nz - 1], dtype=np.float64)
    hi_int = np.array([nx - 1, ny - 1, nz - 1], dtype=np.intp)
    n_pts = len(pts)
    out = np.empty(n_pts, dtype=np.float64)
    tile = 8192

    for s0 in range(0, n_pts, tile):
        s1 = min(n_pts, s0 + tile)
        idx = grid.index(pts[s0:s1])
        u = np.clip(idx, 0.0, hi_lim)
        lo = np.floor(u).astype(np.intp)
        hi = np.minimum(lo + 1, hi_int)
        f = u - lo
        i0, j0, k0 = lo[:, 0], lo[:, 1], lo[:, 2]
        i1, j1, k1 = hi[:, 0], hi[:, 1], hi[:, 2]
        fx, fy, fz = f[:, 0], f[:, 1], f[:, 2]
        omx, omy, omz = 1.0 - fx, 1.0 - fy, 1.0 - fz

        c00 = values[i0, j0, k0] * omx + values[i1, j0, k0] * fx
        c10 = values[i0, j1, k0] * omx + values[i1, j1, k0] * fx
        c01 = values[i0, j0, k1] * omx + values[i1, j0, k1] * fx
        c11 = values[i0, j1, k1] * omx + values[i1, j1, k1] * fx
        c0 = c00 * omy + c10 * fy
        c1 = c01 * omy + c11 * fy
        out[s0:s1] = c0 * omz + c1 * fz
    return out
