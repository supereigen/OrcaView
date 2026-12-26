# -*- coding: utf-8 -*-
"""structure_editor.geometry —— 高细分 3D 网格生成（纯 numpy，无渲染依赖）。

球：二十面体细分（icosphere），细分 n 次后 10*4^n+2 顶点 / 20*4^n 面，
    平滑着色下已无明显棱角；默认档（high）每个原子 1280 面。
棍：圆柱侧面（无端盖，两端埋进球内）。
"""
from __future__ import annotations

import numpy as np
from functools import lru_cache

from vendor.orcaview.molecule import icosphere

from .model import covalent_radius as _covalent_radius

# 网格质量档位：{名字: (球细分, 圆柱径向段数)}
# 面数/原子 = 20*4^subdiv；113 原子在 ultra 档 ≈ 58 万面，现代 GPU 依旧流畅
QUALITY = {
    "balanced": (2, 12),   # 流畅   320 面/原子
    "high":     (3, 24),   # 标准  1280 面/原子（24 段光滑圆柱，近景无棱角）
    "ultra":    (4, 32),   # 高清  5120 面/原子
    "extreme":  (5, 36),   # 极致 20480 面/原子
}


# ---------------------------------------------------------------- 圆柱模板

@lru_cache(maxsize=16)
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
                    mono: tuple[int, int, int] | None = None, radii=None, atom_colors=None) -> dict:
    """所有原子拼成一整张球网格（一次 draw call），默认匹配主查看器「陶瓷球棍」比例。"""
    tpl_v, tpl_f = icosphere(subdiv)
    n_at = len(symbols)
    nv_tpl = len(tpl_v)

    coords = np.asarray(coords, dtype=np.float64)
    if radii is None:
        radii = [atom_radius(s)*float(scale) for s in symbols]
    radii = np.asarray(radii,dtype=float)[:,None]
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
    if atom_colors is not None:
        rgba[:,:3]=atom_colors[:,:3]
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


@lru_cache(maxsize=32)
def _layout(order):
    halves = ((0.,.5,0),(.5,1.,1))
    def rods(*offsets):
        return [(o,a,b,c) for o in offsets for a,b,c in halves]
    def dashes(o):
        return [(o,i*.25+.04,i*.25+.19,i//2) for i in range(4)]
    if 0.<order<.85:
        return dashes(0.)
    if 1.35<=order<1.8:
        return rods(-.5)+dashes(.5)
    if 2.25<=order<2.75:
        return rods(-.92,0.)+dashes(.92)
    return rods(-1.,0.,1.) if order>=2.75 else rods(-.5,.5) if order>=1.8 else rods(0.)


def _cylinders(coords,symbols,bonds,orders,radial,radius,atom_scale,plan=None):
    v,faces=cylinder_template(radial)
    ends=np.asarray(bonds,dtype=np.intp)
    layouts=[_layout(1.5 if abs(o-15.)<.1 else o) for o in orders]
    counts=np.array(list(map(len,layouts)))
    parent=np.repeat(np.arange(len(ends)),counts)
    offset,start,end,slot=np.array([r for rows in layouts for r in rows]).T
    a,b=np.asarray(coords,dtype=float)[ends].transpose(1,0,2)
    axis=b-a
    lengths=np.linalg.norm(axis,axis=1)
    good=lengths>=1.e-6
    axis[~good]=(0.,0.,1.)
    w=axis/np.where(good,lengths,1.)[:,None]
    def frame(w):
        u=np.cross(w,np.where((abs(w[:,2])<=.9)[:,None],(0.,0.,1.),(1.,0.,0.)))
        return u/np.maximum(1.e-12,np.linalg.norm(u,axis=1))[:,None]
    u=frame(w)
    u[~good]=(1.,0.,0.)
    from vendor.orcaview.style_layers import through_midpoint
    radii=np.array([atom_radius(s)*atom_scale for s in symbols])
    sizes=radius
    if plan is not None:
        radii=plan.radii
        sizes=plan.widths[parent,None]
    trim=np.minimum(radii[ends]*.42/np.maximum(lengths[:,None],1.e-6),.28)
    shift=u[parent]*(2.4*sizes*offset[:,None])
    def point(t):
        return through_midpoint(a[parent],b[parent],t[:,None],trim[parent,:1],trim[parent,1:2])+shift
    p=point(start)
    q=point(end)
    axis=q-p
    length=np.linalg.norm(axis,axis=1)
    zero=length<1.e-6
    axis[zero]=(0.,0.,1.)
    w=axis/np.where(zero,1.,length)[:,None]
    u=frame(w)
    normals=v[None,:,0:1]*u[:,None,:]+v[None,:,1:2]*np.cross(w,u)[:,None,:]
    pts=p[:,None,:]+(sizes if plan is None else sizes[:,None,:])*normals+axis[:,None,:]*v[None,:,2:3]
    pts[zero]=p[zero,None,:]
    normals[zero]=(0.,0.,1.)
    fv=pts[:,faces.ravel()].reshape(-1,3).astype("f4")
    fn=normals[:,faces.ravel()].reshape(-1,3).astype("f4")
    stops=np.r_[0,counts.cumsum()*faces.size].tolist()
    return (pts.reshape(-1,3),fv,fn,list(zip(stops,stops[1:])),ends[parent],slot)


def build_bond_mesh(coords: np.ndarray, symbols: list[str],
                    bonds: list[tuple[int, int]], radial: int,
                    radius: float = 0.064,
                    bond_orders: list[float] | None = None,
                    bond_color: tuple[float, float, float] | None = (0.69, 0.71, 0.74),
                    atom_scale: float = 1.25,
                    color_overrides: dict[str, tuple[float, float, float]] | None = None,
                    scheme: str = "bright",
                    mono: tuple[int, int, int] | None = None, plan=None) -> dict:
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

    coords = np.asarray(coords, dtype=np.float64)
    orders: list[float] = []
    for k in range(len(bonds)):
        if bond_orders is None:
            orders.append(1.0)
        else:
            o = float(bond_orders[k])
            orders.append(1.5 if abs(o - 15.0) < 0.1 else o)

    verts,face_verts,normals,bond_slices,pairs,slot = _cylinders(
        coords,symbols,bonds,orders,radial,radius,atom_scale,plan)
    n_cyl=len(pairs)
    if plan is not None:
        colors=np.repeat(plan.sticks(pairs,slot==1),nv,axis=0)
    elif bond_color is None:
        palette=np.array([display_color(s,color_overrides=color_overrides,scheme=scheme,mono=mono) for s in symbols])
        c=palette[np.where(slot==0,pairs[:,0],pairs[:,1])]
        colors=np.repeat(c,nv,axis=0)
    else:
        colors=np.tile(bond_color,(n_cyl*nv,1))
    faces = (tpl_f[None, :, :] + (np.arange(n_cyl) * nv)[:, None, None]).reshape(-1, 3)
    return {
        "vertices": verts,
        "faces": faces,
        "colors": colors,
        "normals": normals,
        "face_verts": face_verts,
        "bond_slices": bond_slices,
        "color_ids": (pairs,slot==1),
    }


def update_bonds_in_place(
    coords: np.ndarray, symbols: list[str],
    bonds: list[tuple[int, int]], bond_orders: list[float],
    bond_slices: list[tuple[int, int]],
    affected_bond_indices: list[int],
    face_verts_out: np.ndarray, normals_out: np.ndarray,
    *, radial: int, radius: float, atom_scale: float, plan=None,
) -> None:
    """原地只重算受拖动影响的若干条化学键的柱面顶点与法线（60 FPS 零样式突变核心路径）。"""
    if not affected_bond_indices:
        return
    if plan is not None:
        from dataclasses import replace
        plan=replace(plan,widths=plan.widths[list(affected_bond_indices)])
    _,fv,fn,spans,_,_=_cylinders(coords,symbols,[bonds[k] for k in affected_bond_indices],
        [bond_orders[k] for k in affected_bond_indices],radial,radius,atom_scale,plan)
    for k,(lo,hi) in zip(affected_bond_indices,spans):
        start,end=bond_slices[k]
        face_verts_out[start:end]=fv[lo:hi]
        normals_out[start:end]=fn[lo:hi]


def _bond_half_color(symbol: str) -> tuple[float, float, float]:
    """键的半段颜色：与查看器一致的明亮 CPK 色。"""
    return display_color(symbol)
