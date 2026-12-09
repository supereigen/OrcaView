# -*- coding: utf-8 -*-
"""modules.structure_editor.vsepr_math —— VSEPR 高阶配位多面体与最小角位移几何弛豫引擎（纯 NumPy，零 UI 依赖）。"""
from __future__ import annotations

import itertools
import math
from collections import deque

import numpy as np

from core.atom_groups import frozen_atom_indices
from core.i18n import tr

from .model import Structure


def _norm_vecs(raw: list[tuple[float, float, float]]) -> tuple[tuple[float, float, float], ...]:
    out: list[tuple[float, float, float]] = []
    for x, y, z in raw:
        n = math.sqrt(x * x + y * y + z * z) or 1.0
        out.append((x / n, y / n, z / n))
    return tuple(out)


def _ring_xy(n: int, z: float = 0.0, phase: float = 0.0) -> list[tuple[float, float, float]]:
    pts: list[tuple[float, float, float]] = []
    for k in range(n):
        ang = phase + 2.0 * math.pi * k / n
        pts.append((math.cos(ang), math.sin(ang), z))
    return pts


# VSEPR 非常规杂化状态与高阶配位多面体目录（2–8 配位）
ADVANCED_VSEPR_GEOMS: dict[str, dict] = {
    "bent_90": {
        "label": tr("直角折线形 p²（2 配位 · 90°）"),
        "short": tr("p² 直角折线 · 2 键"),
        "angle": "90°",
        "cn": 2,
        "lone_pairs": 2,
        "vectors": _norm_vecs([(1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]),
    },
    "t_shaped": {
        "label": tr("T 形 sp³d（3 配位 · 90°/180°）"),
        "short": tr("sp³d T 形 · 3 键"),
        "angle": "90°/180°",
        "cn": 3,
        "lone_pairs": 2,
        "vectors": _norm_vecs([(1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)]),
    },
    "trigonal_planar": {
        "label": tr("平面三角形 sp²（3 配位 · 120°）"),
        "short": tr("sp² 平面三角 · 3 键"),
        "angle": "120°",
        "cn": 3,
        "lone_pairs": 0,
        "vectors": _norm_vecs(_ring_xy(3, 0.0)),
    },
    "seesaw": {
        "label": tr("跷跷板形 sp³d（4 配位 · 90°/120°/180°）"),
        "short": tr("sp³d 跷跷板 · 4 键"),
        "angle": "90°/120°/180°",
        "cn": 4,
        "lone_pairs": 1,
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0), (-0.5, 0.8660254038, 0.0),
            (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
        ]),
    },
    "square_planar": {
        "label": tr("平面正方形 dsp²（4 配位 · 90°）"),
        "short": tr("dsp² 平面正方 · 4 键"),
        "angle": "90°",
        "cn": 4,
        "lone_pairs": 2,
        "vectors": _norm_vecs([(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, -1.0, 0.0)]),
    },
    "trigonal_bipyramidal": {
        "label": tr("三角双锥 sp³d（5 配位 · 90°/120°）"),
        "short": tr("sp³d 三角双锥 · 5 键"),
        "angle": "90°/120°",
        "cn": 5,
        "lone_pairs": 0,
        "vectors": _norm_vecs(_ring_xy(3, 0.0) + [(0.0, 0.0, 1.0), (0.0, 0.0, -1.0)]),
    },
    "square_pyramidal": {
        "label": tr("四方锥 sp³d²（5 配位 · 90°）"),
        "short": tr("sp³d² 四方锥 · 5 键"),
        "angle": "90°",
        "cn": 5,
        "lone_pairs": 1,
        "vectors": _norm_vecs([
            (0.0, 0.0, 1.0),
            (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
        ]),
    },
    "pentagonal_planar": {
        "label": tr("平面五边形 sp³d²（5 配位 · 72°）"),
        "short": tr("平面五边 · 5 键"),
        "angle": "72°",
        "cn": 5,
        "lone_pairs": 2,
        "vectors": _norm_vecs(_ring_xy(5, 0.0)),
    },
    "octahedral": {
        "label": tr("八面体 sp³d²（6 配位 · 90°）"),
        "short": tr("sp³d² 八面体 · 6 键"),
        "angle": "90°",
        "cn": 6,
        "lone_pairs": 0,
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
            (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
        ]),
    },
    "trigonal_prismatic": {
        "label": tr("三棱柱（6 配位 · D₃h）"),
        "short": tr("三棱柱 · 6 键"),
        "angle": "82°/136°",
        "cn": 6,
        "lone_pairs": 0,
        "vectors": _norm_vecs(_ring_xy(3, 0.75) + _ring_xy(3, -0.75)),
    },
    "pentagonal_pyramidal": {
        "label": tr("五角锥 sp³d³（6 配位 · 72°/90°）"),
        "short": tr("五角锥 · 6 键"),
        "angle": "72°/90°",
        "cn": 6,
        "lone_pairs": 1,
        "vectors": _norm_vecs([(0.0, 0.0, 1.0)] + _ring_xy(5, 0.0)),
    },
    "pentagonal_bipyramidal": {
        "label": tr("五角双锥 sp³d³（7 配位 · 72°/90°）"),
        "short": tr("sp³d³ 五角双锥 · 7 键"),
        "angle": "72°/90°",
        "cn": 7,
        "lone_pairs": 0,
        "vectors": _norm_vecs(_ring_xy(5, 0.0) + [(0.0, 0.0, 1.0), (0.0, 0.0, -1.0)]),
    },
    "capped_octahedral": {
        "label": tr("单帽八面体（7 配位 · C₃v）"),
        "short": tr("单帽八面体 · 7 键"),
        "angle": "74°/90°",
        "cn": 7,
        "lone_pairs": 0,
        "vectors": _norm_vecs(
            [(0.0, 0.0, 1.0)]
            + _ring_xy(3, 0.42, phase=0.0)
            + _ring_xy(3, -0.76, phase=math.pi / 3.0)
        ),
    },
    "square_antiprismatic": {
        "label": tr("四方反棱柱（8 配位 · D₄d）"),
        "short": tr("四方反棱柱 · 8 键"),
        "angle": "75°/118°",
        "cn": 8,
        "lone_pairs": 0,
        "vectors": _norm_vecs(
            _ring_xy(4, 0.65, phase=0.0) + _ring_xy(4, -0.65, phase=math.pi / 4.0)
        ),
    },
    "cubic": {
        "label": tr("立方体（8 配位 · Oₕ）"),
        "short": tr("立方八配位 · 8 键"),
        "angle": "70.5°/109.5°",
        "cn": 8,
        "lone_pairs": 0,
        "vectors": _norm_vecs([
            (sx, sy, sz)
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
            for sz in (-1.0, 1.0)
        ]),
    },
}

_STD_GEOM_VECS: dict[str, tuple[tuple[float, float, float], ...]] = {
    "linear": _norm_vecs([(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)]),
    "bent_109": _norm_vecs([(1.0, 0.0, 0.0), (-1.0 / 3.0, math.sqrt(8.0) / 3.0, 0.0)]),
    "trigonal_pyramidal": _norm_vecs([
        (0.929065, 0.0, -0.372047),
        (-0.464532, 0.804594, -0.372047),
        (-0.464532, -0.804594, -0.372047),
    ]),
    "tetrahedral": _norm_vecs([
        (1.0, 1.0, 1.0),
        (1.0, -1.0, -1.0),
        (-1.0, 1.0, -1.0),
        (-1.0, -1.0, 1.0),
    ]),
}


def vsepr_target_key(center_symbol: str, coordination: int) -> str | None:
    """根据中心元素与总成键配位数（2..8）返回最符合 VSEPR 原理的构型键名。"""
    sym = (center_symbol or "").strip().capitalize()
    cn = int(coordination)
    if cn == 2:
        if sym in ("O", "S", "Se", "Te", "Po"):
            return "bent_109"
        return "linear"
    if cn == 3:
        if sym in ("Cl", "Br", "I", "At", "Xe", "Kr"):
            return "t_shaped"
        if sym in ("N", "P", "As", "Sb", "Bi", "O", "S", "Se", "Te"):
            return "trigonal_pyramidal"
        return "trigonal_planar"
    if cn == 4:
        if sym in ("Pt", "Pd", "Au", "Xe", "Kr"):
            return "square_planar"
        if sym in ("S", "Se", "Te"):
            return "seesaw"
        return "tetrahedral"
    if cn == 5:
        if sym in ("Cl", "Br", "I", "At", "Xe"):
            return "square_pyramidal"
        return "trigonal_bipyramidal"
    if cn == 6:
        return "octahedral"
    if cn == 7:
        return "pentagonal_bipyramidal"
    if cn == 8:
        return "square_antiprismatic"
    return None


def vsepr_target_vectors(center_symbol: str, coordination: int) -> np.ndarray | None:
    """返回 (coordination, 3) 的理想 VSEPR 单位方向向量矩阵。"""
    key = vsepr_target_key(center_symbol, coordination)
    if key is None:
        return None
    if key in _STD_GEOM_VECS:
        return np.asarray(_STD_GEOM_VECS[key], dtype=np.float64)
    info = ADVANCED_VSEPR_GEOMS.get(key)
    if info is None:
        return None
    return np.asarray(info["vectors"], dtype=np.float64)


def _rodrigues_between(u_from: np.ndarray, u_to: np.ndarray) -> np.ndarray:
    """构造将单位向量 u_from 最小角正旋转到 u_to 的 3×3 正交矩阵 R ∈ SO(3)。"""
    n_a = float(np.linalg.norm(u_from))
    n_b = float(np.linalg.norm(u_to))
    if n_a <= 1e-12 or n_b <= 1e-12:
        return np.eye(3, dtype=np.float64)
    a = u_from / n_a
    b = u_to / n_b
    c = float(np.clip(np.dot(a, b), -1.0, 1.0))
    v = np.cross(a, b)
    s = float(np.linalg.norm(v))
    if s <= 1e-12:
        if c >= 0.0:
            return np.eye(3, dtype=np.float64)
        helper = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(a, helper)
        axis /= max(1e-12, float(np.linalg.norm(axis)))
        return 2.0 * np.outer(axis, axis) - np.eye(3, dtype=np.float64)
    axis = v / s
    ax_skew = np.array([
        [0.0, -axis[2], axis[1]],
        [axis[2], 0.0, -axis[0]],
        [-axis[1], axis[0], 0.0],
    ], dtype=np.float64)
    return c * np.eye(3, dtype=np.float64) + (1.0 - c) * np.outer(axis, axis) + s * ax_skew


def _kabsch_proper_single(src: np.ndarray, dst_weighted: np.ndarray) -> tuple[np.ndarray, float]:
    """求 R ∈ SO(3) 最大化 trace(R @ src.T @ dst_weighted)，即 sum_i dot(dst_weighted[i], R @ src[i])。"""
    h_mat = src.T @ dst_weighted  # (3, 3)
    u_m, s_v, vt_m = np.linalg.svd(h_mat)
    det = float(np.linalg.det(vt_m.T @ u_m.T))
    sign = 1.0 if det >= 0.0 else -1.0
    u_adj = u_m.copy()
    u_adj[:, -1] *= sign
    rot = vt_m.T @ u_adj.T
    score = float(s_v[0] + s_v[1] + sign * s_v[2])
    return rot, score


def _exact_max_assignment_bitmask(score_mat: np.ndarray) -> tuple[int, ...]:
    """对 m × m (m <= 8) 矩阵用 2^m 状态压缩动态规划精确求解最大权完美匹配。"""
    m = score_mat.shape[0]
    size = 1 << m
    dp = np.full(size, -1e30, dtype=np.float64)
    parent_col = np.full(size, -1, dtype=np.int32)
    dp[0] = 0.0
    for mask in range(size - 1):
        row = mask.bit_count()
        if row >= m:
            continue
        base_val = dp[mask]
        if base_val <= -1e29:
            continue
        row_scores = score_mat[row]
        for col in range(m):
            bit = 1 << col
            if not (mask & bit):
                nxt = mask | bit
                cand = base_val + float(row_scores[col])
                if cand > dp[nxt]:
                    dp[nxt] = cand
                    parent_col[nxt] = col
    perm = [0] * m
    cur = size - 1
    for row in range(m - 1, -1, -1):
        col = int(parent_col[cur])
        perm[row] = col
        cur ^= (1 << col)
    return tuple(perm)


def _optimal_vsepr_alignment(
    cur_dirs: np.ndarray,
    tpl_dirs: np.ndarray,
    weights: np.ndarray,
) -> tuple[np.ndarray, tuple[int, ...]]:
    """求解最优配位位点置换 perm 与整体旋转 R ∈ SO(3)，使现有配体角位移最小。"""
    m = len(cur_dirs)
    w_dirs = cur_dirs * weights[:, None]
    if m <= 6:
        perms = np.asarray(list(itertools.permutations(range(m))), dtype=np.intp)
        samples = tpl_dirs[perms]  # (P, m, 3)
        h_all = np.einsum("pmi,mj->pij", samples, w_dirs)  # (P, 3, 3)
        u_all, s_all, vt_all = np.linalg.svd(h_all)
        vt_t = vt_all.transpose(0, 2, 1)
        u_t = u_all.transpose(0, 2, 1)
        dets = np.linalg.det(vt_t @ u_t)
        signs = np.where(dets >= 0.0, 1.0, -1.0)
        scores = s_all[:, 0] + s_all[:, 1] + signs * s_all[:, 2]
        best = int(np.argmax(scores))
        u_best = u_all[best].copy()
        u_best[:, -1] *= signs[best]
        rot = vt_all[best].T @ u_best.T
        return rot, tuple(int(x) for x in perms[best])

    # m in (7, 8)：多起点正交采样 + 精确 2^m 位掩码最大权匹配 + Kabsch 交替收敛
    rng = np.random.default_rng(20261209)
    starts = [np.eye(3, dtype=np.float64)]
    for _ in range(18):
        q, _ = np.linalg.qr(rng.normal(size=(3, 3)))
        if np.linalg.det(q) < 0.0:
            q[:, 0] *= -1.0
        starts.append(q)

    best_score = -1e30
    best_rot = np.eye(3, dtype=np.float64)
    best_perm = tuple(range(m))
    for r_cur in starts:
        prev_perm: tuple[int, ...] | None = None
        for _ in range(8):
            rot_tpl = tpl_dirs @ r_cur.T  # (m, 3) where row j is R @ T[j]
            s_mat = w_dirs @ rot_tpl.T    # s_mat[i, j] = w_i * dot(V[i], R @ T[j])
            perm = _exact_max_assignment_bitmask(s_mat)
            r_cur, sc = _kabsch_proper_single(tpl_dirs[list(perm)], w_dirs)
            if sc > best_score:
                best_score = sc
                best_rot = r_cur
                best_perm = perm
            if perm == prev_perm:
                break
            prev_perm = perm
    return best_rot, best_perm


def relax_vsepr_around_center(
    struct: Structure,
    center_idx: int,
    new_neighbor_idx: int | None = None,
) -> bool:
    """在中心原子 center_idx 新增配体后，按 VSEPR 规则原地弛豫非成环取代基方向，保持键长与支链内部构型不变。"""
    n_atoms = struct.n_atoms
    if not (0 <= center_idx < n_atoms):
        return False

    bonds = struct.bonds()
    adj: dict[int, list[int]] = {i: [] for i in range(n_atoms)}
    for b in bonds:
        adj[b.i].append(b.j)
        adj[b.j].append(b.i)

    nbs = list(adj.get(center_idx, ()))
    m = len(nbs)
    if m < 2 or m > 8:
        return False

    tpl = vsepr_target_vectors(struct.atoms[center_idx].symbol, m)
    if tpl is None or len(tpl) != m:
        return False

    frozen = frozen_atom_indices(struct.atom_groups, n_atoms)
    nb_set = set(nbs)
    branches: list[set[int]] = []
    movable: list[bool] = []
    weights = np.empty(m, dtype=np.float64)

    for idx_i, nb in enumerate(nbs):
        # BFS 搜索移除 center_idx 后 nb 所在的连通分量
        seen: set[int] = {nb}
        q: deque[int] = deque([nb])
        in_ring = False
        while q:
            cur = q.popleft()
            for nxt in adj.get(cur, ()):
                if nxt == center_idx or nxt in seen:
                    continue
                if nxt in nb_set:
                    in_ring = True
                seen.add(nxt)
                q.append(nxt)
        has_frozen = bool(seen & frozen)
        can_move = (not in_ring) and (not has_frozen)
        branches.append(seen)
        movable.append(can_move)
        if not can_move:
            weights[idx_i] = 25.0
        elif new_neighbor_idx is not None and nb == new_neighbor_idx:
            weights[idx_i] = 0.55
        else:
            weights[idx_i] = 1.60

    if not any(movable):
        return False

    c_atom = struct.atoms[center_idx]
    center_pos = np.array([c_atom.x, c_atom.y, c_atom.z], dtype=np.float64)
    cur_dirs = np.zeros((m, 3), dtype=np.float64)
    for idx_i, nb in enumerate(nbs):
        a = struct.atoms[nb]
        vec = np.array([a.x, a.y, a.z], dtype=np.float64) - center_pos
        ln = float(np.linalg.norm(vec))
        if ln > 1e-7:
            cur_dirs[idx_i] = vec / ln
        else:
            ang = 2.0 * math.pi * idx_i / max(1, m)
            cur_dirs[idx_i] = np.array([math.cos(ang), math.sin(ang), 0.0], dtype=np.float64)

    rot, perm = _optimal_vsepr_alignment(cur_dirs, tpl, weights)
    target_dirs = (tpl[list(perm)] @ rot.T)  # (m, 3), row i is R @ tpl[perm[i]]

    moved_any = False
    for idx_i, nb in enumerate(nbs):
        if not movable[idx_i]:
            continue
        u_old = cur_dirs[idx_i]
        u_new = target_dirs[idx_i]
        u_new = u_new / max(1e-12, float(np.linalg.norm(u_new)))
        nb_atom = struct.atoms[nb]
        nb_disp = np.array([nb_atom.x, nb_atom.y, nb_atom.z], dtype=np.float64) - center_pos
        if float(np.linalg.norm(nb_disp)) <= 1e-7:
            shift = u_new * 1.50
            for a_idx in branches[idx_i]:
                at = struct.atoms[a_idx]
                at.x += float(shift[0])
                at.y += float(shift[1])
                at.z += float(shift[2])
            moved_any = True
            continue
        m_rot = _rodrigues_between(u_old, u_new)
        for a_idx in branches[idx_i]:
            at = struct.atoms[a_idx]
            p_old = np.array([at.x, at.y, at.z], dtype=np.float64)
            p_new = center_pos + m_rot @ (p_old - center_pos)
            if float(np.linalg.norm(p_new - p_old)) > 1e-5:
                moved_any = True
            at.x, at.y, at.z = float(p_new[0]), float(p_new[1]), float(p_new[2])

    if moved_any and struct.bond_sites:
        struct.clear_open_valences(center_idx)
    return moved_any
