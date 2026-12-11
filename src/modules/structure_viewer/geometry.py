# -*- coding: utf-8 -*-
"""structure_viewer.geometry —— 高细分 3D 网格生成（纯 numpy，无渲染依赖）。

球：二十面体细分（icosphere），细分 n 次后 10*4^n+2 顶点 / 20*4^n 面。
棍：圆柱侧面（无端盖，两端埋进球内）。
全部平滑着色（顶点法线由 vispy 从面平均）。
"""
from __future__ import annotations

import numpy as np

from core.elements import lookup

# 网格质量档位：{名字: (球细分, 圆柱径向段数)}
# 面数/原子 = 20*4^subdiv；113 原子在极致档 ≈ 230 万面，现代 GPU 依旧流畅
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
        [ t,  0, -1], [t,  0,  1], [-t,  0, -1], [-t,  0,  1],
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


# ---------------------------------------------------------------- 成键推断

def guess_bonds(symbols: list[str], coords: np.ndarray,
                tol: float = 0.45) -> list[tuple[int, int]]:
    """距离判据成键：d < rcov_i + rcov_j + tol（大分子自动使用 O(N) 空间网格哈希）。"""
    from vendor.orcaview.molecule import guess_bonds_fast
    return guess_bonds_fast(symbols, coords, tol=tol)


def guess_bond_orders(symbols: list[str], coords: np.ndarray,
                      bonds: list[tuple[int, int]]) -> list[float]:
    """结合距离、原子配位数/杂化属性与平面芳香环推断键级（1 / 1.5 / 2 / 3）。"""
    from vendor.orcaview.bonds import perceive_bond_orders
    return perceive_bond_orders(symbols, coords, bonds)


# 非共价接触（氢键/卤键等）判据
HBOND_DONORS = {"N", "O", "F"}                # 供体（H 所连的原子）
HBOND_ACCEPTORS = {"N", "O", "F", "S", "Cl", "Br", "I"}  # 受体（电负性原子）


def _build_spatial_buckets(coords: np.ndarray, cell_size: float = 4.2) -> tuple[dict[tuple[int, int, int], list[int]], np.ndarray]:
    """构建 O(N) 三维空间网格哈希桶，供氢键/卤键/硫属键与环境遮蔽近邻查询复用。"""
    inv_h = 1.0 / max(0.5, float(cell_size))
    ijk = np.floor(coords * inv_h).astype(np.int64)
    buckets: dict[tuple[int, int, int], list[int]] = {}
    for idx in range(len(coords)):
        key = (int(ijk[idx, 0]), int(ijk[idx, 1]), int(ijk[idx, 2]))
        lst = buckets.get(key)
        if lst is None:
            buckets[key] = [idx]
        else:
            lst.append(idx)
    return buckets, ijk


def _iter_bucket_neighbors(buckets: dict[tuple[int, int, int], list[int]], cell: tuple[int, int, int]) -> list[int]:
    cx, cy, cz = cell
    nbrs: list[int] = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                hit = buckets.get((cx + dx, cy + dy, cz + dz))
                if hit:
                    nbrs.extend(hit)
    nbrs.sort()
    return nbrs


def guess_hbonds(symbols: list[str], coords: np.ndarray,
                 h_a_tol: float = 2.5, h_d_max: float = 1.3,
                 min_angle_deg: float = 120.0) -> list[tuple[int, int]]:
    """氢键/非共价接触：D–H···A（大体系自动走 4.2 Å 三维空间网格桶 O(N) 近邻枚举）。"""
    n = len(symbols)
    if n < 3:
        return []
    c = np.asarray(coords, dtype=np.float64)
    bonded = set()
    for i, j in guess_bonds(symbols, c):
        bonded.add((i, j))
        bonded.add((j, i))
    cos_lim = float(np.cos(np.radians(min_angle_deg)))
    cell_h = max(4.2, float(h_a_tol) + 0.05, float(h_d_max) + 0.05)
    buckets, ijk = _build_spatial_buckets(c, cell_size=cell_h)
    out: list[tuple[int, int]] = []
    for h in range(n):
        if symbols[h] != "H":
            continue
        cell = (int(ijk[h, 0]), int(ijk[h, 1]), int(ijk[h, 2]))
        cand = _iter_bucket_neighbors(buckets, cell) if n > 48 else range(n)
        donor = None
        best_d = h_d_max
        for j in cand:
            if j != h and symbols[j] in HBOND_DONORS:
                dist = float(np.linalg.norm(c[h] - c[j]))
                if dist < best_d:
                    best_d = dist
                    donor = j
        if donor is None:
            continue
        v_hd = c[donor] - c[h]
        n_hd = float(np.linalg.norm(v_hd))
        if n_hd < 1e-6:
            continue
        for a in cand:
            if a == h or a == donor or (donor, a) in bonded or symbols[a] not in HBOND_ACCEPTORS:
                continue
            v_ha = c[a] - c[h]
            n_ha = float(np.linalg.norm(v_ha))
            if n_ha < 1e-6 or n_ha >= h_a_tol:
                continue
            cos_ang = float(np.dot(v_hd, v_ha) / (n_hd * n_ha))
            if cos_ang <= cos_lim:
                out.append((h, a))
    return out


# 卤键/硫族键判据（供体 → 受体 + 距离阈值）
_XB_DONORS = {"Cl", "Br", "I"}          # 卤键供体（卤素，通常连 C）
_XB_ACCEPTORS = {"O", "N", "F", "S"}    # 卤键受体（电负性）
_CHB_DONORS = {"S", "Se"}               # 硫族键供体
_CHB_ACCEPTORS = {"O", "N", "F"}        # 硫族键受体


def guess_halogen_bonds(symbols: list[str], coords: np.ndarray,
                        tol: float = 3.2) -> list[tuple[int, int]]:
    """卤键 R–X···A：卤素 X（Cl/Br/I）到电负性受体 A（O/N/F/S）距离 < tol（O(N) 空间网格加速）。"""
    n = len(symbols)
    if n < 2:
        return []
    c = np.asarray(coords, dtype=np.float64)
    if not any(s in _XB_DONORS for s in symbols):
        return []
    buckets, ijk = _build_spatial_buckets(c, cell_size=max(4.2, float(tol) + 0.05))
    out: list[tuple[int, int]] = []
    for x in range(n):
        if symbols[x] not in _XB_DONORS:
            continue
        cand = _iter_bucket_neighbors(buckets, (int(ijk[x, 0]), int(ijk[x, 1]), int(ijk[x, 2]))) if n > 48 else range(n)
        for a in cand:
            if a == x or symbols[a] not in _XB_ACCEPTORS:
                continue
            if np.linalg.norm(c[x] - c[a]) < tol:
                out.append((x, a))
    return out


def guess_chalcogen_bonds(symbols: list[str], coords: np.ndarray,
                          tol: float = 3.3) -> list[tuple[int, int]]:
    """硫族键 R–S/Se···A：S/Se 到电负性受体 A（O/N/F）距离 < tol（O(N) 空间网格加速）。"""
    n = len(symbols)
    if n < 2:
        return []
    c = np.asarray(coords, dtype=np.float64)
    if not any(s in _CHB_DONORS for s in symbols):
        return []
    buckets, ijk = _build_spatial_buckets(c, cell_size=max(4.2, float(tol) + 0.05))
    out: list[tuple[int, int]] = []
    for x in range(n):
        if symbols[x] not in _CHB_DONORS:
            continue
        cand = _iter_bucket_neighbors(buckets, (int(ijk[x, 0]), int(ijk[x, 1]), int(ijk[x, 2]))) if n > 48 else range(n)
        for a in cand:
            if a == x or symbols[a] not in _CHB_ACCEPTORS:
                continue
            if np.linalg.norm(c[x] - c[a]) < tol:
                out.append((x, a))
    return out


def guess_nonbonded_contacts(symbols: list[str], coords: np.ndarray) -> list[tuple[str, int, int]]:
    """非共价接触统一检测：氢键(HB) + 卤键(XB) + 硫族键(ChB)。

    返回 [(kind, donor_idx, acceptor_idx)]，kind ∈ {"HB","XB","ChB"}。
    盐桥（正负电荷基团）需电荷信息，结构层不做。
    """
    out: list[tuple[str, int, int]] = []
    for h, a in guess_hbonds(symbols, coords):
        out.append(("HB", h, a))
    for x, a in guess_halogen_bonds(symbols, coords):
        out.append(("XB", x, a))
    for s, a in guess_chalcogen_bonds(symbols, coords):
        out.append(("ChB", s, a))
    return out


def build_hbond_lines(coords: np.ndarray, hbonds: list[tuple[int, int]],
                      dash: float = 0.06, gap: float = 0.05) -> np.ndarray:
    """把氢键画成虚线：每根 H···A 拆成短线段（dash 实段 + gap 空段）。返回 (N,3)。"""
    c = np.asarray(coords, dtype=np.float64)
    pts: list[np.ndarray] = []
    for h, a in hbonds:
        p0, p1 = c[h], c[a]
        v = p1 - p0
        length = float(np.linalg.norm(v))
        if length < 1e-6:
            continue
        u = v / length
        t = 0.0
        while t < length:
            t1 = min(t + dash, length)
            pts.append(p0 + u * t)
            pts.append(p0 + u * t1)
            t = t1 + gap
    if not pts:
        return np.zeros((0, 3), dtype=np.float64)
    return np.array(pts, dtype=np.float64)


def atom_radius(symbol: str) -> float:
    """球棍模型的球半径（Å）：0.13 + 0.16*rcov（H≈0.18，O≈0.24，N≈0.24，C≈0.25）。
    球体精巧不臃肿，化学键可见长度充裕、单/双/三键清晰利落。
    """
    return 0.13 + 0.16 * lookup(symbol)["rcov"]


# 明亮高饱和 CPK 核心色（论文级：O 正红而非粉红、N 亮蓝、C 现代岩灰、H 珍珠白）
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

# Nature 学术莫兰迪哑光色板（低刺激、高印刷辨识度，参考 Nature / Nature Chemistry）
_NATURE_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (242, 244, 247),
    "C":  (112, 121, 134),
    "N":  (72, 120, 196),
    "O":  (218, 76, 70),
    "F":  (112, 188, 132),
    "P":  (228, 138, 62),
    "S":  (224, 186, 68),
    "Cl": (76, 178, 114),
    "Br": (176, 78, 72),
    "I":  (142, 92, 186),
    "B":  (232, 168, 138),
    "Si": (182, 154, 126),
    "Al": (166, 178, 194),
    "Fe": (208, 114, 62),
    "Cu": (206, 124, 72),
    "Pt": (162, 168, 184),
    "Pd": (64, 136, 146),
    "Au": (222, 178, 64),
    "Ru": (58, 148, 152),
    "Ir": (66, 112, 164),
}

# Science 极简高对比色板（清晰深轮廓、饱和主色，参考 Science / Science Advances）
_SCIENCE_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (248, 250, 252),
    "C":  (74, 84, 98),
    "N":  (37, 99, 235),
    "O":  (225, 29, 72),
    "F":  (16, 185, 129),
    "P":  (234, 88, 12),
    "S":  (234, 179, 8),
    "Cl": (5, 150, 105),
    "Br": (159, 18, 57),
    "I":  (126, 34, 206),
    "Al": (148, 163, 184),
    "Fe": (217, 119, 6),
    "Cu": (217, 119, 6),
    "Pt": (99, 102, 241),
    "Pd": (13, 148, 136),
    "Au": (234, 179, 8),
}

# CYLview / JACS / Angewandte 通透渐变色板
_CYLVIEW_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (250, 251, 253),
    "C":  (124, 132, 145),
    "N":  (74, 138, 232),
    "O":  (232, 74, 74),
    "F":  (102, 204, 138),
    "P":  (242, 148, 54),
    "S":  (238, 202, 68),
    "Cl": (68, 194, 124),
    "Br": (184, 68, 68),
    "I":  (154, 88, 214),
    "Cu": (218, 136, 78),
    "Pt": (176, 182, 198),
}


def display_color(symbol: str, scheme: str = "bright",
                  mono: tuple[int, int, int] | None = None,
                  color_overrides: dict[str, tuple[float, float, float]] | None = None) -> tuple[int, int, int]:
    """显示色。

    - ``bright``（默认）：高饱和论文级 CPK 原色；
    - ``nature``：Nature 柔和学术莫兰迪色板；
    - ``science``：Science 高对比色板；
    - ``cylview``：CYLview / JACS 通透色板；
    - ``classic``：传统 CPK；
    - ``mono``：单色（用户指定）。
    """
    if color_overrides and symbol in color_overrides:
        ov = color_overrides[symbol]
        if max(ov) <= 1.0:
            return (int(round(ov[0] * 255)), int(round(ov[1] * 255)), int(round(ov[2] * 255)))
        return (int(ov[0]), int(ov[1]), int(ov[2]))

    if scheme == "mono":
        r, g, b = mono or (100, 116, 139)
        return (int(r), int(g), int(b))

    palette_map = {
        "nature": _NATURE_OVERRIDES,
        "science": _SCIENCE_OVERRIDES,
        "cylview": _CYLVIEW_OVERRIDES,
    }
    if scheme in palette_map and symbol in palette_map[scheme]:
        return palette_map[scheme][symbol]

    r, g, b = lookup(symbol)["color"]
    if scheme == "classic":
        if r > 225 and g > 225 and b > 225:
            return (168, 168, 173)
        if r + g + b > 690:
            k = 690 / (r + g + b)
            return (int(r * k), int(g * k), int(b * k))
        return (r, g, b)

    if scheme == "bright" and symbol in _BRIGHT_OVERRIDES:
        return _BRIGHT_OVERRIDES[symbol]
    if r >= 235 and g >= 235 and b >= 235:
        return (248, 250, 252)
    if scheme == "nature":
        # 对未列举的金属/重元素做轻微柔化，保持 Nature 视觉统一
        r, g, b = (int(c * 0.86 + 24) for c in (r, g, b))
        return (min(255, r), min(255, g), min(255, b))
    # 只提亮真正偏暗（最大通道 < 115）的元素，避免把鲜艳红/蓝洗白
    if max(r, g, b) < 115:
        t = 0.25
        r, g, b = (int(c + (255 - c) * t) for c in (r, g, b))
    return (r, g, b)


def atom_color(symbol: str, scheme: str = "bright",
               mono: tuple[int, int, int] | None = None,
               color_overrides: dict[str, tuple[float, float, float]] | None = None) -> np.ndarray:
    return np.array(display_color(symbol, scheme, mono, color_overrides=color_overrides), dtype=np.float64) / 255.0


# ---------------------------------------------------------------- 网格拼装

def build_atom_mesh(symbols: list[str], coords: np.ndarray,
                    subdiv: int, scheme: str = "bright",
                    mono: tuple[int, int, int] | None = None,
                    scale: float = 1.0,
                    atom_colors: np.ndarray | None = None,
                    color_overrides: dict[str, tuple[float, float, float]] | None = None) -> dict:
    """所有原子拼成一整张球网格（一次 draw call）。

    返回 {"vertices", "faces", "colors"}，颜色为每顶点 RGB (0..1)。
    ``atom_colors`` 非空时按每原子 RGB (N,3) 着色（属性着色：电荷/自旋等），
    否则走 scheme/mono 元素配色。
    """
    tpl_v, tpl_f = icosphere(subdiv)
    n_at = len(symbols)
    nv_tpl = len(tpl_v)

    radii = np.array([atom_radius(s) * scale for s in symbols], dtype=np.float32)[:, None]
    verts = (tpl_v.astype(np.float32)[None, :, :] * radii[:, None, :]
             + np.asarray(coords, dtype=np.float32)[:, None, :])
    verts = verts.reshape(n_at * nv_tpl, 3)

    offsets = (np.arange(n_at, dtype=np.uint32) * np.uint32(nv_tpl))[:, None]
    faces = (tpl_f.astype(np.uint32)[None, :, :] + offsets[:, None, :]).reshape(-1, 3)

    if atom_colors is not None:
        cols = np.asarray(atom_colors, dtype=np.float32)
    else:
        cols = np.array([atom_color(s, scheme, mono, color_overrides=color_overrides) for s in symbols],
                        dtype=np.float32)
    colors = np.repeat(cols, nv_tpl, axis=0)
    return {"vertices": verts, "faces": faces, "colors": colors}


def build_bond_mesh(symbols: list[str], coords: np.ndarray,
                    bonds: list[tuple[int, int]], radial: int,
                    radius: float = 0.13, scheme: str = "bright",
                    mono: tuple[int, int, int] | None = None,
                    bond_color: tuple[float, float, float] | None = None,
                    bond_orders=None,
                    color_overrides: dict[str, tuple[float, float, float]] | None = None,
                    atom_colors: np.ndarray | None = None) -> dict:
    """每根键 = 两段半圆柱（默认各染一侧原子色，也可统一颜色；属性着色时严格跟随两端原子属性色）。

    键级支持（``bond_orders``，默认全 1）：
    - 1   ：单圆柱
    - 2   ：两根平行圆柱（双键）
    - 3   ：三根平行圆柱（三键）
    - 1.5 ：芳香键 = 一根实线 + 一根虚线（虚线由短圆柱段拼成）

    ``bond_orders`` 可为与 ``bonds`` 等长的列表/数组，或 ``{(i,j): order}`` 字典。
    """
    if not bonds:
        return {"vertices": np.zeros((0, 3)), "faces": np.zeros((0, 3), dtype=np.int64),
                "colors": np.zeros((0, 3))}
    tpl_v, tpl_f = cylinder_template(radial)
    nv, nf = len(tpl_v), len(tpl_f)

    coords = np.asarray(coords, dtype=np.float64)
    if atom_colors is not None and len(atom_colors) >= len(symbols):
        cols = np.asarray(atom_colors, dtype=np.float64)[:, :3]
    elif bond_color is not None:
        cols = np.tile(np.asarray(bond_color, dtype=np.float64),
                       (len(symbols), 1))
    else:
        cols = np.array([atom_color(s, scheme, mono, color_overrides=color_overrides) for s in symbols],
                        dtype=np.float64)

    bonds = [tuple(int(x) for x in b) for b in bonds]
    orders = _bond_orders_for(bonds, bond_orders)
    sep = radius * 2.4  # 多线间距（中心到中心）

    all_v, all_c = [], []
    n_cyl = 0

    def _emit(p, q, col):
        """p→q 一段圆柱（单色）。追加顶点/颜色，返回段数（0 或 1）。"""
        nonlocal n_cyl
        axis = q - p
        length = np.linalg.norm(axis)
        if length < 1e-6:
            return 0
        w = axis / length
        helper = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(w, helper)) > 0.9:
            helper = np.array([1.0, 0.0, 0.0])
        u = np.cross(w, helper)
        u /= np.linalg.norm(u)
        v = np.cross(w, u)
        # 模板: (cos,sin,z) -> p + (u*cos + v*sin)*r + w*z*len
        m = tpl_v[:, 0:1] * u + tpl_v[:, 1:2] * v  # 径向
        pts = p[None, :] + m * radius + w[None, :] * (tpl_v[:, 2:3] * length)
        all_v.append(pts)
        all_c.append(np.tile(np.asarray(col, dtype=np.float64), (nv, 1)))
        n_cyl += 1
        return 1

    def _emit_dashed(p, q, col, n_dash: int = 4):
        """p→q 虚线：固定段数短圆柱（振动动画期间顶点数恒定，可直接更新 GPU 缓冲）。"""
        axis = q - p
        if np.linalg.norm(axis) < 1e-6:
            return
        step = 1.0 / n_dash
        for d_i in range(n_dash):
            t0 = d_i * step + 0.04
            t1 = min((d_i + 1) * step - 0.06, 0.98)
            if t1 > t0:
                _emit(p + axis * t0, p + axis * t1, col)

    for k, (i, j) in enumerate(bonds):
        a, b = coords[i], coords[j]
        axis = b - a
        length = np.linalg.norm(axis)
        if length < 1e-6:
            continue
        w = axis / length
        helper = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(w, helper)) > 0.9:
            helper = np.array([1.0, 0.0, 0.0])
        u = np.cross(w, helper)
        u /= np.linalg.norm(u)

        order = orders[k]
        # 端点向球内缩进（约 0.42 倍球半径，仍稳稳埋入球内无缝隙，但避免多键/近景穿模）
        trim_i = min(atom_radius(symbols[i]) * 0.42, length * 0.28)
        trim_j = min(atom_radius(symbols[j]) * 0.42, length * 0.28)
        a_in = a + w * trim_i
        b_in = b - w * trim_j
        mid = 0.5 * (a_in + b_in)

        if 0.0 < order < 0.85:
            # 0.5 半键 / 过渡态部分成键：沿轴中心 4 段短圆柱（与 build_bond_fast_buffers 严格等长）
            seg_vec = b_in - a_in
            step = 0.25
            for d_i in range(4):
                t0 = d_i * step + 0.04
                t1 = min((d_i + 1) * step - 0.06, 0.98)
                _emit(a_in + seg_vec * t0, a_in + seg_vec * t1, cols[i] if d_i < 2 else cols[j])
        elif 1.35 <= order < 1.80:
            # 芳香键：实线 + 虚线（虚线用两端原子色平均，短圆柱段）
            _emit(a_in - u * (sep / 2), mid - u * (sep / 2), cols[i])
            _emit(mid - u * (sep / 2), b_in - u * (sep / 2), cols[j])
            _emit_dashed(a_in + u * (sep / 2), b_in + u * (sep / 2),
                         0.5 * (cols[i] + cols[j]))
        elif 2.25 <= order < 2.75:
            for sgn in (-1.0, 0.0):
                off = sgn * (sep * 0.92)
                _emit(a_in + u * off, mid + u * off, cols[i])
                _emit(mid + u * off, b_in + u * off, cols[j])
            _emit_dashed(a_in + u * (sep * 0.92), b_in + u * (sep * 0.92),
                         0.5 * (cols[i] + cols[j]))
        else:
            n_lines = 3 if order >= 2.75 else (2 if order >= 1.80 else 1)
            for line_i in range(n_lines):
                if n_lines == 1:
                    off = 0.0
                elif n_lines == 2:
                    off = (line_i - 0.5) * sep
                else:
                    off = (line_i - 1) * sep
                _emit(a_in + u * off, mid + u * off, cols[i])
                _emit(mid + u * off, b_in + u * off, cols[j])

    if n_cyl == 0:
        return {"vertices": np.zeros((0, 3), dtype=np.float32),
                "faces": np.zeros((0, 3), dtype=np.uint32),
                "colors": np.zeros((0, 3), dtype=np.float32)}
    verts = np.vstack(all_v).astype(np.float32, copy=False)
    colors = np.vstack(all_c).astype(np.float32, copy=False)
    faces = (tpl_f.astype(np.uint32)[None, :, :]
             + (np.arange(n_cyl, dtype=np.uint32) * np.uint32(nv))[:, None, None]).reshape(-1, 3)
    return {"vertices": verts, "faces": faces, "colors": colors}


def build_bond_fast_buffers(coords: np.ndarray, bonds: list[tuple[int, int]],
                            orders: list[float], radial: int,
                            radius: float) -> tuple[np.ndarray, np.ndarray]:
    """动画热路径：向量化生成所有化学键的 face-indexed 顶点与解析柱面法线 (float32)。

    保证与 build_bond_mesh 顶点数和面序完全一致，可直接写入 GPU VertexBuffer，
    跳过 MeshData.set_data 与 CPU get_vertex_normals（113 原子 < 1 ms）。
    """
    if not bonds:
        empty = np.zeros((0, 3), dtype=np.float32)
        return empty, empty

    coords = np.asarray(coords, dtype=np.float64)
    sep = radius * 2.4
    p_list: list[np.ndarray] = []
    q_list: list[np.ndarray] = []

    for k, (i, j) in enumerate(bonds):
        a, b = coords[i], coords[j]
        axis = b - a
        length = float(np.linalg.norm(axis))
        if length < 1e-6:
            w = np.array([1.0, 0.0, 0.0])
        else:
            w = axis / length
        helper = np.array([0.0, 0.0, 1.0]) if abs(w[2]) <= 0.9 else np.array([1.0, 0.0, 0.0])
        u = np.cross(w, helper)
        un = float(np.linalg.norm(u))
        u = u / un if un > 1e-8 else np.array([1.0, 0.0, 0.0])

        order = 1.5 if abs(float(orders[k]) - 15.0) < 0.1 else float(orders[k])
        mid = 0.5 * (a + b)
        if 0.0 < order < 0.85:
            step = 0.25
            for d_i in range(4):
                t0 = d_i * step + 0.04
                t1 = min((d_i + 1) * step - 0.06, 0.98)
                p_list.append(a + axis * t0)
                q_list.append(a + axis * t1)
        elif 1.35 <= order < 1.80:
            off_neg = u * (sep / 2.0)
            off_pos = u * (sep / 2.0)
            p_list.append(a - off_neg); q_list.append(mid - off_neg)
            p_list.append(mid - off_neg); q_list.append(b - off_neg)
            p0 = a + off_pos
            step = 0.25
            for d_i in range(4):
                t0 = d_i * step + 0.04
                t1 = min((d_i + 1) * step - 0.06, 0.98)
                p_list.append(p0 + axis * t0)
                q_list.append(p0 + axis * t1)
        elif 2.25 <= order < 2.75:
            for sgn in (-1.0, 0.0):
                sh = u * (sgn * sep * 0.92)
                p_list.append(a + sh); q_list.append(mid + sh)
                p_list.append(mid + sh); q_list.append(b + sh)
            p0 = a + u * (sep * 0.92)
            step = 0.25
            for d_i in range(4):
                t0 = d_i * step + 0.04
                t1 = min((d_i + 1) * step - 0.06, 0.98)
                p_list.append(p0 + axis * t0)
                q_list.append(p0 + axis * t1)
        else:
            n_lines = 3 if order >= 2.75 else (2 if order >= 1.80 else 1)
            for line_i in range(n_lines):
                if n_lines == 1:
                    off = 0.0
                elif n_lines == 2:
                    off = (line_i - 0.5) * sep
                else:
                    off = (line_i - 1) * sep
                shift = u * off
                p_list.append(a + shift); q_list.append(mid + shift)
                p_list.append(mid + shift); q_list.append(b + shift)

    P = np.asarray(p_list, dtype=np.float32)          # (M, 3)
    Q = np.asarray(q_list, dtype=np.float32)          # (M, 3)
    axis = Q - P                                      # (M, 3)
    length = np.linalg.norm(axis, axis=1, keepdims=True)
    safe_len = np.where(length > 1e-6, length, 1.0)
    W = axis / safe_len                               # (M, 3)

    # 向量化构造每根圆柱的正交基 (U, V, W)
    use_x = np.abs(W[:, 2:3]) > 0.9
    helper = np.where(use_x, np.array([1.0, 0.0, 0.0], dtype=np.float32),
                      np.array([0.0, 0.0, 1.0], dtype=np.float32))
    U = np.cross(W, helper)
    Un = np.linalg.norm(U, axis=1, keepdims=True)
    U = U / np.where(Un > 1e-6, Un, 1.0)
    V = np.cross(W, U)

    tpl_v, tpl_f = cylinder_template(radial)
    tv = tpl_v[tpl_f].astype(np.float32)              # (Fc, 3, 3)
    c0 = tv[..., 0:1]                                 # cos
    s0 = tv[..., 1:2]                                 # sin
    z0 = tv[..., 2:3]                                 # 0 or 1

    # 广播到 (M, Fc, 3, 3)
    # 法线 = U*cos + V*sin（精确解析单位法线！）
    normals = (U[:, None, None, :] * c0[None, ...]
               + V[:, None, None, :] * s0[None, ...])
    verts = (P[:, None, None, :]
             + normals * np.float32(radius)
             + (W * length)[:, None, None, :] * z0[None, ...])
    return np.ascontiguousarray(verts.reshape(-1, 3)), np.ascontiguousarray(normals.reshape(-1, 3))


def _bond_orders_for(bonds: list[tuple[int, int]], bond_orders) -> list[float]:
    """把用户给的键级归一成与 bonds 等长的 float 列表（缺省全 1；15 映射为 1.5）。"""
    def _norm(v) -> float:
        fv = float(v)
        return 1.5 if abs(fv - 15.0) < 0.1 else fv

    n = len(bonds)
    if bond_orders is None:
        return [1.0] * n
    if isinstance(bond_orders, dict):
        out: list[float] = []
        for i, j in bonds:
            k = (i, j) if i < j else (j, i)
            out.append(_norm(bond_orders.get(k, 1.0)))
        return out
    arr = np.asarray(bond_orders, dtype=np.float64)
    if arr.ndim == 0:
        return [_norm(arr)] * n
    if arr.shape[0] != n:
        raise ValueError(f"bond_orders 长度 {arr.shape[0]} 与 bonds 长度 {n} 不匹配")
    return [_norm(x) for x in arr]


def ambient_exposure(directions, centers, radii):
    """Approximate contact AO by the solid angles of nearby atoms above each surface normal (O(N) native / cell-list)."""
    directions = np.asarray(directions, dtype=np.float64)
    centers_arr = np.asarray(centers, dtype=np.float64)
    radii_arr = np.asarray(radii, dtype=np.float64)
    n_atoms = len(centers_arr)
    if n_atoms == 0 or len(directions) == 0:
        return np.ones(n_atoms * len(directions), dtype=np.float32)

    if n_atoms > 64:
        try:
            from vendor.orcaview.iso_native import ambient_exposure_native
            native_w = ambient_exposure_native(directions, centers_arr, radii_arr)
            if native_w is not None:
                return native_w
        except Exception:  # noqa: BLE001
            pass

    weights = np.ones((n_atoms, len(directions)), dtype=np.float32)
    if n_atoms > 64:
        r_max = float(np.max(radii_arr))
        buckets, ijk = _build_spatial_buckets(centers_arr, cell_size=max(3.6, 2.0 * r_max + 1.85))
        for index in range(n_atoms):
            center = centers_arr[index]
            radius = radii_arr[index]
            cand = np.asarray(
                _iter_bucket_neighbors(buckets, (int(ijk[index, 0]), int(ijk[index, 1]), int(ijk[index, 2]))),
                dtype=np.intp,
            )
            if not len(cand):
                continue
            c_sub = centers_arr[cand]
            r_sub = radii_arr[cand]
            distances = np.linalg.norm(c_sub - center, axis=1)
            mask = (distances > 1e-6) & (distances < radius + r_sub + 1.8)
            if not np.any(mask):
                continue
            neighbors = cand[mask]
            points = center + directions * radius
            offsets = centers_arr[neighbors][None, :, :] - points[:, None, :]
            lengths = np.maximum(np.linalg.norm(offsets, axis=2), 1e-5)
            projected = np.maximum(0.0, np.einsum("ik,ijk->ij", directions, offsets) / lengths)
            solid_angle = 1.0 - np.sqrt(1.0 - np.minimum(1.0, (radii_arr[neighbors] / lengths) ** 2))
            shade = np.sum(projected * solid_angle, axis=1)
            weights[index] = 1.0 - 0.54 * np.minimum(shade, 0.58)
        return weights.ravel()

    for index, (center, radius) in enumerate(zip(centers_arr, radii_arr)):
        distances = np.linalg.norm(centers_arr - center, axis=1)
        neighbors = np.flatnonzero((distances > 1e-6) & (distances < radius + radii_arr + 1.8))
        if not len(neighbors):
            continue
        points = center + directions * radius
        offsets = centers_arr[neighbors][None, :, :] - points[:, None, :]
        lengths = np.maximum(np.linalg.norm(offsets, axis=2), 1e-5)
        projected = np.maximum(0.0, np.einsum("ik,ijk->ij", directions, offsets) / lengths)
        solid_angle = 1.0 - np.sqrt(1.0 - np.minimum(1.0, (radii_arr[neighbors] / lengths)**2))
        shade = np.sum(projected * solid_angle, axis=1)
        weights[index] = 1.0 - 0.54 * np.minimum(shade, 0.58)
    return weights.ravel()


def build_arrow_mesh(starts, vectors, *, scale: float = 1.6, min_mag: float = 0.045,
                     shaft_radius: float = 0.055, head_radius: float = 0.13,
                     segments: int = 18, skip: set | None = None, offsets=None) -> dict:
    """三维实体箭头网格（圆柱箭杆 + 圆锥箭头），用于振动位移矢量。

    返回 ``{"local": (V,3) 相对起点的顶点, "atom": (V,) 顶点所属原子, "faces": (F,3), "normals": (V,3)}``；
    顶点按「局部偏移 + 原子坐标」组合，原子移动（动画）时只需重算 ``local + coords[atom]`` 即可让箭头跟随。
    ``offsets``（可选，每原子一个距离）让箭头从原子球面而非球心出发，避免指向分子内部时被原子球遮挡。
    """
    starts = np.asarray(starts, dtype=np.float64).reshape(-1, 3)
    vecs = np.asarray(vectors, dtype=np.float64).reshape(-1, 3)
    skip = skip or set()
    offs = None if offsets is None else np.asarray(offsets, dtype=np.float64).reshape(-1)
    seg = max(6, int(segments))
    ang = np.linspace(0.0, 2.0 * np.pi, seg, endpoint=False)
    ring = np.stack([np.cos(ang), np.sin(ang)], axis=1)          # (seg, 2)
    local_parts, atom_parts, face_parts, norm_parts = [], [], [], []
    base_index = 0
    for idx in range(min(len(starts), len(vecs))):
        if idx in skip:
            continue
        v = vecs[idx]
        mag = float(np.linalg.norm(v))
        if not np.isfinite(mag) or mag < min_mag:
            continue
        d = v / mag
        length = max(0.30, mag * float(scale))
        head_len = min(0.34, 0.40 * length)
        shaft_len = max(0.0, length - head_len)
        # 与箭头方向正交的单位基
        ref = np.eye(3)[int(np.argmin(np.abs(d)))]
        e1 = np.cross(d, ref)
        e1 /= max(float(np.linalg.norm(e1)), 1e-12)
        e2 = np.cross(d, e1)
        radial = ring[:, :1] * e1[None, :] + ring[:, 1:] * e2[None, :]   # (seg,3) 单位径向
        r_shaft = min(shaft_radius, 0.30 * length)
        r_head = max(r_shaft * 1.8, min(head_radius, 0.55 * length))
        # 顶点：箭杆底环、箭杆顶环、箭头底环（外沿）、箭头尖、底面中心
        shaft_bottom = radial * r_shaft
        shaft_top = radial * r_shaft + d * shaft_len
        head_base = radial * r_head + d * shaft_len
        tip = (d * length)[None, :]
        bottom_center = np.zeros((1, 3))
        local = np.vstack([shaft_bottom, shaft_top, head_base, tip, bottom_center])
        if offs is not None and idx < len(offs) and np.isfinite(offs[idx]) and offs[idx] > 0:
            local = local + d[None, :] * float(offs[idx])
        # 法线：箭杆侧面取径向；锥面取径向与轴向的组合；端面取 ±轴向
        cone_n = radial * head_len + d[None, :] * r_head
        cone_n /= np.linalg.norm(cone_n, axis=1, keepdims=True)
        normals = np.vstack([radial, radial, cone_n, d[None, :], -d[None, :]])
        n0, n1, n2 = 0, seg, 2 * seg
        n_tip, n_bot = 3 * seg, 3 * seg + 1
        faces = []
        for k in range(seg):
            k2 = (k + 1) % seg
            faces.append((n0 + k, n0 + k2, n1 + k2))          # 箭杆侧面
            faces.append((n0 + k, n1 + k2, n1 + k))
            faces.append((n2 + k, n2 + k2, n_tip))            # 锥面
            faces.append((n1 + k, n1 + k2, n2 + k2))          # 箭头底环（连接箭杆顶与锥底外沿）
            faces.append((n1 + k, n2 + k2, n2 + k))
            faces.append((n_bot, n0 + k2, n0 + k))            # 底面
        local_parts.append(local)
        norm_parts.append(normals)
        atom_parts.append(np.full(len(local), idx, dtype=np.int64))
        face_parts.append(np.asarray(faces, dtype=np.int64) + base_index)
        base_index += len(local)
    if not local_parts:
        return {"local": np.zeros((0, 3)), "atom": np.zeros(0, dtype=np.int64),
                "faces": np.zeros((0, 3), dtype=np.uint32), "normals": np.zeros((0, 3))}
    return {
        "local": np.vstack(local_parts),
        "atom": np.concatenate(atom_parts),
        "faces": np.vstack(face_parts).astype(np.uint32),
        "normals": np.vstack(norm_parts),
    }
