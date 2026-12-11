# -*- coding: utf-8 -*-
"""structure_editor.geometry —— 高细分 3D 网格生成（纯 numpy，无渲染依赖）。

球：二十面体细分（icosphere），细分 n 次后 10*4^n+2 顶点 / 20*4^n 面，
    平滑着色下已无明显棱角；默认档（high）每个原子 1280 面。
棍：圆柱侧面（无端盖，两端埋进球内）。
"""
from __future__ import annotations

import numpy as np

from .model import color as _cpk_color, covalent_radius as _covalent_radius

# 网格质量档位：{名字: (球细分, 圆柱径向段数)}
# 面数/原子 = 20*4^subdiv；113 原子在 ultra 档 ≈ 58 万面，现代 GPU 依旧流畅
QUALITY = {
    "balanced": (2, 12),   # 流畅   320 面/原子
    "high":     (3, 24),   # 标准  1280 面/原子（24 段光滑圆柱，近景无棱角）
    "ultra":    (4, 32),   # 高清  5120 面/原子
    "extreme":  (5, 36),   # 极致 20480 面/原子
}


# ---------------------------------------------------------------- 球模板

def icosphere(subdiv: int) -> tuple[np.ndarray, np.ndarray]:
    """单位 icosphere。返回 (verts (V,3), faces (F,3))。"""
    t = (1.0 + 5.0 ** 0.5) / 2.0
    verts = np.array([
        [-1,  t,  0], [1,  t,  0], [-1, -t,  0], [1, -t,  0],
        [0, -1,  t], [0,  1,  t], [0, -1, -t], [0,  1, -t],
        [t,  0, -1], [t,  0,  1], [-t,  0, -1], [-t,  0,  1],
    ], dtype=np.float64) / np.sqrt(1 + t * t)
    faces = np.array([
        [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
        [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
        [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
        [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
    ], dtype=np.int64)
    for _ in range(subdiv):
        verts, faces = _subdivide(verts, faces)
    return verts, faces


def _subdivide(verts: np.ndarray, faces: np.ndarray):
    """每面 1 分 4；边中点按无序键缓存合并（保证平滑着色无缝）。"""
    cache: dict[tuple[int, int], int] = {}
    new_points: list[np.ndarray] = []

    def mid_idx(i: int, j: int) -> int:
        key = (i, j) if i < j else (j, i)
        idx = cache.get(key)
        if idx is None:
            m = verts[i] + verts[j]
            m = m / np.linalg.norm(m)
            idx = len(verts) + len(new_points)
            new_points.append(m)
            cache[key] = idx
        return idx

    new_faces = []
    for a, b, c in faces:
        ab, bc, ca = mid_idx(a, b), mid_idx(b, c), mid_idx(c, a)
        new_faces.append((a, ab, ca))
        new_faces.append((b, bc, ab))
        new_faces.append((c, ca, bc))
        new_faces.append((ab, bc, ca))
    if new_points:
        verts = np.vstack([verts, np.array(new_points)])
    return verts, np.array(new_faces, dtype=np.int64)


# ---------------------------------------------------------------- 圆柱模板

def cylinder_template(radial: int) -> tuple[np.ndarray, np.ndarray]:
    """单位圆柱侧面：半径 1，底 z=0 顶 z=1。返回 (verts (2R,3), faces (R*2,3))。"""
    ang = 2.0 * np.pi * np.arange(radial) / radial
    ring = np.column_stack([np.cos(ang), np.sin(ang), np.zeros(radial)])
    verts = np.vstack([ring, ring + np.array([0, 0, 1.0])])
    i = np.arange(radial)
    n = (i + 1) % radial
    bottom = np.column_stack([i, n, i + radial])          # 底环三角
    top = np.column_stack([n, n + radial, i + radial])    # 顶环三角
    return verts, np.vstack([bottom, top]).astype(np.int64)


# ---------------------------------------------------------------- 颜色 / 半径

def atom_radius(symbol: str) -> float:
    """球棍模型的球半径（Å）：0.13 + 0.16*rcov（与 structure_viewer 严格一致）。"""
    return 0.13 + 0.16 * _covalent_radius(symbol)


_BRIGHT_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (248, 250, 252),
    "C":  (94, 100, 110),
    "N":  (42, 96, 245),
    "O":  (232, 34, 38),
    "F":  (76, 196, 86),
    "P":  (245, 130, 18),
    "S":  (235, 198, 20),
    "Cl": (34, 197, 94),
    "Br": (185, 42, 42),
    "I":  (147, 51, 234),
}


def display_color(symbol: str,
                  color_overrides: dict[str, tuple[float, float, float]] | None = None,
                  *,
                  scheme: str = "bright",
                  mono: tuple[int, int, int] | None = None) -> tuple[float, float, float]:
    """统一 CPK 显示色（0..1，委托 vendor.orcaview.molecule.display_color，与主查看器 100% 一致）。"""
    from vendor.orcaview.molecule import display_color as _unified_color
    rgb = _unified_color(symbol, scheme=scheme, mono=mono, color_overrides=color_overrides)
    return (float(rgb[0]), float(rgb[1]), float(rgb[2]))


# ---------------------------------------------------------------- 网格拼装

def build_atom_mesh(symbols: list[str], coords: np.ndarray,
                    subdiv: int, alpha: list[float] | None = None,
                    scale: float = 1.25,
                    color_overrides: dict[str, tuple[float, float, float]] | None = None,
                    scheme: str = "bright",
                    mono: tuple[int, int, int] | None = None) -> dict:
    """所有原子拼成一整张球网格（一次 draw call），默认匹配主查看器「陶瓷球棍」比例。"""
    tpl_v, tpl_f = icosphere(subdiv)
    n_at = len(symbols)
    nv_tpl = len(tpl_v)

    coords = np.asarray(coords, dtype=np.float64)
    radii = np.array([atom_radius(s) * float(scale) for s in symbols])[:, None]
    verts = (tpl_v[None, :, :] * radii[:, None, :] + coords[:, None, :])
    verts = verts.reshape(n_at * nv_tpl, 3)

    offsets = (np.arange(n_at) * nv_tpl)[:, None]
    faces = (tpl_f[None, :, :] + offsets[:, None, :]).reshape(-1, 3)

    cols = np.array(
        [display_color(s, color_overrides=color_overrides, scheme=scheme, mono=mono) for s in symbols],
        dtype=np.float64,
    )
    a = np.asarray(alpha, dtype=np.float64) if alpha is not None else np.ones(n_at)
    rgba = np.concatenate([cols, a[:, None]], axis=1)
    colors = np.repeat(rgba, nv_tpl, axis=0)
    return {"vertices": verts, "faces": faces, "colors": colors}


def _bond_cyl_endpoints(
    coords: np.ndarray, symbols: list[str], i: int, j: int, order: float,
    radius: float, atom_scale: float,
) -> list[tuple[np.ndarray, np.ndarray, int]]:
    """返回单条键展开后的固定数量圆柱端点列表 [(p, q, color_slot), ...]。

    color_slot: 0=i 原子端, 1=j 原子端, 2=中点混合色。
    即使拖动过程中两端原子重合（length < 1e-6）也保持圆柱个数严格不变，以支持原地 GPU 缓冲更新。
    """
    sep = radius * 2.4
    a, b = coords[i], coords[j]
    axis = b - a
    length = float(np.linalg.norm(axis))
    if length < 1e-6:
        w = np.array([0.0, 0.0, 1.0])
        u = np.array([1.0, 0.0, 0.0])
        a_in = mid = b_in = a
    else:
        w = axis / length
        helper = np.array([0.0, 0.0, 1.0]) if abs(w[2]) <= 0.9 else np.array([1.0, 0.0, 0.0])
        u = np.cross(w, helper)
        u /= max(1e-12, float(np.linalg.norm(u)))
        trim_i = min(atom_radius(symbols[i]) * float(atom_scale) * 0.42, length * 0.28)
        trim_j = min(atom_radius(symbols[j]) * float(atom_scale) * 0.42, length * 0.28)
        a_in = a + w * trim_i
        b_in = b - w * trim_j
        mid = 0.5 * (a_in + b_in)

    out: list[tuple[np.ndarray, np.ndarray, int]] = []
    if 0.0 < order < 0.85:
        # 0.5 半键 / 过渡态部分成键：沿轴中心 4 段虚线圆柱
        seg_vec = b_in - a_in
        n_dash = 4
        step = 1.0 / n_dash
        for d_i in range(n_dash):
            t0 = d_i * step + 0.04
            t1 = min((d_i + 1) * step - 0.06, 0.98)
            cslot = 0 if d_i < 2 else 1
            out.append((a_in + seg_vec * t0, a_in + seg_vec * t1, cslot))
    elif 1.35 <= order < 1.80:
        out.append((a_in - u * (sep / 2), mid - u * (sep / 2), 0))
        out.append((mid - u * (sep / 2), b_in - u * (sep / 2), 1))
        seg_a = a_in + u * (sep / 2)
        seg_vec = (b_in + u * (sep / 2)) - seg_a
        n_dash = 4
        step = 1.0 / n_dash
        for d_i in range(n_dash):
            t0 = d_i * step + 0.04
            t1 = min((d_i + 1) * step - 0.06, 0.98)
            out.append((seg_a + seg_vec * t0, seg_a + seg_vec * t1, 2))
    elif 2.25 <= order < 2.75:
        # 2.5 级键：两根平行实线 + 一根平行虚线
        for line_i in (-1.0, 0.0):
            off = line_i * (sep * 0.92)
            out.append((a_in + u * off, mid + u * off, 0))
            out.append((mid + u * off, b_in + u * off, 1))
        seg_a = a_in + u * (sep * 0.92)
        seg_vec = (b_in + u * (sep * 0.92)) - seg_a
        n_dash = 4
        step = 1.0 / n_dash
        for d_i in range(n_dash):
            t0 = d_i * step + 0.04
            t1 = min((d_i + 1) * step - 0.06, 0.98)
            out.append((seg_a + seg_vec * t0, seg_a + seg_vec * t1, 2))
    else:
        n_lines = 3 if order >= 2.75 else (2 if order >= 1.80 else 1)
        for line_i in range(n_lines):
            if n_lines == 1:
                off = 0.0
            elif n_lines == 2:
                off = (line_i - 0.5) * sep
            else:
                off = (line_i - 1) * sep
            out.append((a_in + u * off, mid + u * off, 0))
            out.append((mid + u * off, b_in + u * off, 1))
    return out


def _single_cyl_geom(
    p: np.ndarray, q: np.ndarray, radius: float, tpl_v: np.ndarray, tpl_f: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """生成单个圆柱的索引顶点 (nv,3)、面展开顶点 (nf*3,3) 与面展开解析法线 (nf*3,3)。"""
    axis = q - p
    length = float(np.linalg.norm(axis))
    nv = len(tpl_v)
    if length < 1e-6:
        pts = np.broadcast_to(p[None, :], (nv, 3)).astype(np.float64).copy()
        fv = pts[tpl_f].reshape(-1, 3).astype(np.float32)
        fn = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (len(fv), 1))
        return pts, fv, fn
    w = axis / length
    helper = np.array([0.0, 0.0, 1.0]) if abs(w[2]) <= 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(w, helper)
    u /= max(1e-12, float(np.linalg.norm(u)))
    v = np.cross(w, u)
    rad_dir = tpl_v[:, 0:1] * u + tpl_v[:, 1:2] * v
    pts = p[None, :] + rad_dir * radius + w[None, :] * (tpl_v[:, 2:3] * length)
    fv = pts[tpl_f].reshape(-1, 3).astype(np.float32)
    fn = rad_dir[tpl_f].reshape(-1, 3).astype(np.float32)
    return pts, fv, fn


def build_bond_mesh(coords: np.ndarray, symbols: list[str],
                    bonds: list[tuple[int, int]], radial: int,
                    radius: float = 0.064,
                    bond_orders: list[float] | None = None,
                    bond_color: tuple[float, float, float] | None = (0.69, 0.71, 0.74),
                    atom_scale: float = 1.25,
                    color_overrides: dict[str, tuple[float, float, float]] | None = None,
                    scheme: str = "bright",
                    mono: tuple[int, int, int] | None = None) -> dict:
    """多键级化学键网格（单键/双键两棍/三键三棍/芳香键实+虚），附精确解析柱面法线与每键面片切片索引。"""
    empty = {
        "vertices": np.zeros((0, 3)),
        "faces": np.zeros((0, 3), dtype=np.int64),
        "colors": np.zeros((0, 3)),
        "normals": np.zeros((0, 3), dtype=np.float32),
        "face_verts": np.zeros((0, 3), dtype=np.float32),
        "bond_slices": [],
    }
    if not bonds:
        return empty
    tpl_v, tpl_f = cylinder_template(radial)
    nv = len(tpl_v)
    nf3 = len(tpl_f) * 3

    coords = np.asarray(coords, dtype=np.float64)
    orders: list[float] = []
    for k in range(len(bonds)):
        if bond_orders is None:
            orders.append(1.0)
        else:
            o = float(bond_orders[k])
            orders.append(1.5 if abs(o - 15.0) < 0.1 else o)

    all_v, all_c, all_n, all_fv = [], [], [], []
    bond_slices: list[tuple[int, int]] = []
    n_cyl = 0
    fv_off = 0

    for k, (i, j) in enumerate(bonds):
        ci = (bond_color if bond_color is not None
              else display_color(symbols[i], color_overrides=color_overrides, scheme=scheme, mono=mono))
        cj = (bond_color if bond_color is not None
              else display_color(symbols[j], color_overrides=color_overrides, scheme=scheme, mono=mono))
        c_mid = tuple(0.5 * (x + y) for x, y in zip(ci, cj))
        palette = (ci, cj, c_mid)

        start_fv = fv_off
        for p, q, cslot in _bond_cyl_endpoints(coords, symbols, i, j, orders[k], radius, atom_scale):
            pts, fv, fn = _single_cyl_geom(p, q, radius, tpl_v, tpl_f)
            all_v.append(pts)
            all_c.append(np.tile(palette[cslot], (nv, 1)))
            all_fv.append(fv)
            all_n.append(fn)
            n_cyl += 1
            fv_off += nf3
        bond_slices.append((start_fv, fv_off))

    if n_cyl == 0:
        return empty
    verts = np.vstack(all_v)
    colors = np.vstack(all_c)
    normals = np.vstack(all_n)
    face_verts = np.vstack(all_fv)
    faces = (tpl_f[None, :, :] + (np.arange(n_cyl) * nv)[:, None, None]).reshape(-1, 3)
    return {
        "vertices": verts,
        "faces": faces,
        "colors": colors,
        "normals": normals,
        "face_verts": face_verts,
        "bond_slices": bond_slices,
    }


def update_bonds_in_place(
    coords: np.ndarray, symbols: list[str],
    bonds: list[tuple[int, int]], bond_orders: list[float],
    bond_slices: list[tuple[int, int]],
    affected_bond_indices: list[int],
    face_verts_out: np.ndarray, normals_out: np.ndarray,
    *, radial: int, radius: float, atom_scale: float,
) -> None:
    """原地只重算受拖动影响的若干条化学键的柱面顶点与法线（60 FPS 零样式突变核心路径）。"""
    if not affected_bond_indices:
        return
    tpl_v, tpl_f = cylinder_template(radial)
    nf3 = len(tpl_f) * 3
    for k in affected_bond_indices:
        i, j = bonds[k]
        o = float(bond_orders[k])
        order = 1.5 if abs(o - 15.0) < 0.1 else o
        off, end = bond_slices[k]
        cur = off
        for p, q, _ in _bond_cyl_endpoints(coords, symbols, i, j, order, radius, atom_scale):
            _, fv, fn = _single_cyl_geom(p, q, radius, tpl_v, tpl_f)
            if cur + nf3 <= end:
                face_verts_out[cur:cur + nf3] = fv
                normals_out[cur:cur + nf3] = fn
            cur += nf3


def _bond_half_color(symbol: str) -> tuple[float, float, float]:
    """键的半段颜色：与查看器一致的明亮 CPK 色。"""
    return display_color(symbol)
