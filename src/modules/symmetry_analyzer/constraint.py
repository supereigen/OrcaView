# -*- coding: utf-8 -*-
"""modules.symmetry_analyzer.constraint —— 点群对称性约束与对称轨道联动数学引擎。

提供对标 GaussView 6 Point Group Symmetry 的纯 NumPy 群论计算能力（零 UI、零跨模块依赖）：
- `symmetry_elements_summary(pg)`：返回群阶与对称元素摘要；
- `build_symmetry_frame(symbols, coords, target_pg, tolerance)`：构建包含对称中心、主轴、
  群操作矩阵、原子置换与等价轨道划分的 `SymmetryFrame`；
- `constrain_coords_edit(frame, old_coords, new_coords, moved_indices)`：基于稳定子陪集投影
  （Stabilizer-Coset Pullback）精确保持目标点群，同时忠实保留用户编辑幅度并联动等价原子；
- `orbit_closure(frame, indices)`：返回选中原子在目标点群下的完整等价轨道闭包（用于改元素/删原子）；
- `symmetry_images_for_additions(...)`：为新放置的原子/基团生成去重后的完整对称等价副本；
- `SymmetryConstraintSession`：面向主窗口与编辑器的无跨模块依赖状态控制器。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np


_SUB_MAP = str.maketrans("0123456789vhdi∞", "₀₁₂₃₄₅₆₇₈₉ᵥₕ_ᵢ∞")


def _sub(text: str) -> str:
    return text.replace("d", "ᵈ").translate(_SUB_MAP).replace("ᵈ", "d")


def symmetry_elements_summary(pg: str) -> str:
    """返回简洁规范的点群阶数与主要对称元素摘要。"""
    if not pg or pg in ("—", "…"):
        return ""
    if pg == "C1":
        return "h = 1 · 无对称约束"
    if pg == "Ci":
        return "h = 2 · E, i"
    if pg == "Cs":
        return "h = 2 · E, σ"
    if pg == "Kh":
        return "∞ · 球对称"
    if pg in ("C∞v", "Cinfv"):
        return "∞ · C∞, ∞σv"
    if pg in ("D∞h", "Dinfh"):
        return "∞ · C∞, ∞C2, i, σh"
    if pg == "Td":
        return "h = 24 · E, 8C3, 3C2, 6S4, 6σd"
    if pg == "Oh":
        return "h = 48 · E, 8C3, 6C4, 9C2, i, 9σ"
    ms = re.fullmatch(r"S(\d+)", pg)
    if ms:
        n = int(ms.group(1))
        return f"h = {n} · E, S{n}"
    m = re.fullmatch(r"([CD])(\d+)([vhd]?)", pg)
    if not m:
        return pg
    fam, n_str, suf = m.group(1), m.group(2), m.group(3)
    n = int(n_str)
    if fam == "C":
        if suf == "":
            return f"h = {n} · E, C{n}"
        if suf == "v":
            return f"h = {2 * n} · E, C{n}, {n}σv"
        if suf == "h":
            inv = ", i" if n % 2 == 0 else ""
            return f"h = {2 * n} · E, C{n}, σh{inv}"
    else:
        if suf == "":
            return f"h = {2 * n} · E, C{n}, {n}C2"
        if suf == "h":
            inv = ", i" if n % 2 == 0 else ""
            return f"h = {4 * n} · E, C{n}, {n}C2, σh, {n}σv{inv}"
        if suf == "d":
            inv = ", i" if n % 2 == 1 else ""
            return f"h = {4 * n} · E, C{n}, {n}C2, {n}σd{inv}"
    return pg


@dataclass
class SymmetryFrame:
    """分子在特定点群下的精确对称参考架与等价原子轨道。"""

    point_group: str
    com: np.ndarray
    principal_axis: np.ndarray
    secondary_axis: np.ndarray
    ops: list[np.ndarray]
    perms: list[np.ndarray]
    orbits: list[list[int]]
    atom_orbit: list[int]
    tolerance: float


def _build_orbits(n_atoms: int, perms: list[np.ndarray]) -> tuple[list[list[int]], list[int]]:
    visited = [False] * n_atoms
    orbits: list[list[int]] = []
    atom_orbit = [-1] * n_atoms
    for i in range(n_atoms):
        if visited[i]:
            continue
        orbit_set = {int(p[i]) for p in perms}
        orbit_list = sorted(orbit_set)
        oid = len(orbits)
        orbits.append(orbit_list)
        for idx in orbit_list:
            visited[idx] = True
            atom_orbit[idx] = oid
    return orbits, atom_orbit


def build_symmetry_frame(
    symbols: list[str],
    coords: np.ndarray,
    target_pg: str,
    tolerance: float = 0.05,
) -> SymmetryFrame | None:
    """为 `(symbols, coords)` 构建指定点群（或子群）的精确对称参考架与轨道映射。"""
    from . import (
        _element_groups,
        _group_operations,
        _is_linear,
        _match_operation,
        _subgroup_frames,
        detect_point_group,
    )

    n = len(symbols)
    pts = np.asarray(coords, dtype=np.float64).reshape(-1, 3)
    if len(pts) != n:
        return None
    z = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    x = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    if n == 0 or target_pg == "C1":
        com = pts.mean(axis=0) if n else np.zeros(3, dtype=np.float64)
        ident = np.eye(3, dtype=np.float64)
        perm = np.arange(n, dtype=int)
        orbits = [[i] for i in range(n)]
        return SymmetryFrame("C1", com, z, x, [ident], [perm], orbits, list(range(n)), float(tolerance))
    if n == 1:
        ident = np.eye(3, dtype=np.float64)
        return SymmetryFrame("Kh", pts[0].copy(), z, x, [ident], [np.array([0], dtype=int)], [[0]], [0], float(tolerance))

    norm_syms = [s.strip().capitalize() for s in symbols]
    groups = _element_groups(norm_syms)

    # 先按当前容差检测母群；若目标点群不在候选子群内，再尝试放宽容差兜底寻找对称架
    tols_to_try = [max(float(tolerance), 1e-6)]
    if tols_to_try[0] < 0.35:
        tols_to_try.append(0.35)

    for tol in tols_to_try:
        det = detect_point_group(norm_syms, pts, tolerance=tol)
        rel = pts - det.com
        tol_floor = max(tol, np.finfo(float).eps * max(1.0, float(np.abs(pts).max())) * 16)
        for axis, secondary in _subgroup_frames(det, target_pg):
            if target_pg in ("C∞v", "D∞h") and not _is_linear(rel, axis, tol_floor):
                continue
            try:
                ops = _group_operations(target_pg, axis, secondary)
            except ValueError:
                return None
            perms: list[np.ndarray] = [np.arange(n, dtype=int)]
            ok = True
            for op in ops[1:]:
                p = _match_operation(groups, rel, op, tol_floor)
                if p is None:
                    ok = False
                    break
                perms.append(p)
            if ok:
                u = axis / max(1e-12, float(np.linalg.norm(axis)))
                v = secondary - (secondary @ u) * u
                v_norm = float(np.linalg.norm(v))
                if v_norm > 1e-9:
                    v = v / v_norm
                else:
                    ref = np.eye(3)[int(np.abs(u).argmin())]
                    v = np.cross(u, ref)
                    v = v / max(1e-12, float(np.linalg.norm(v)))
                orbits, atom_orbit = _build_orbits(n, perms)
                return SymmetryFrame(
                    point_group=target_pg,
                    com=det.com.copy(),
                    principal_axis=u,
                    secondary_axis=v,
                    ops=ops,
                    perms=perms,
                    orbits=orbits,
                    atom_orbit=atom_orbit,
                    tolerance=float(tol),
                )
    return None


def _detect_rigid_transform(
    old: np.ndarray,
    new: np.ndarray,
    *,
    tol: float = 1e-6,
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """若 `new` 是 `old` 的精确刚体变换（x' = R (x - c_old) + c_new，det(R)=+1），返回 (R, c_old, c_new)。"""
    n = len(old)
    if n < 2:
        return None
    c_old = old.mean(axis=0)
    c_new = new.mean(axis=0)
    P = old - c_old
    Q = new - c_new
    # 纯平移快速通道
    if float(np.linalg.norm(P - Q, axis=1).max()) < tol:
        return np.eye(3, dtype=np.float64), c_old, c_new

    # 校验成对距离尺度是否保持（必要条件，O(n) 检查到重心半径）
    r_old = np.linalg.norm(P, axis=1)
    r_new = np.linalg.norm(Q, axis=1)
    if float(np.max(np.abs(r_old - r_new))) > tol:
        return None

    # 线性/双原子构型（矩阵秩 = 1）：构造将旧主方向旋至新主方向的最小旋转
    if n == 2 or float(np.linalg.matrix_rank(P, tol=1e-7)) < 2:
        idx = int(np.argmax(r_old))
        if r_old[idx] < 1e-9 or r_new[idx] < 1e-9:
            return None
        u = P[idx] / r_old[idx]
        v = Q[idx] / r_new[idx]
        c = float(np.clip(np.dot(u, v), -1.0, 1.0))
        if c > 1.0 - 1e-12:
            R = np.eye(3, dtype=np.float64)
        elif c < -1.0 + 1e-12:
            ref = np.eye(3, dtype=np.float64)[int(np.abs(u).argmin())]
            axis = np.cross(u, ref)
            axis = axis / max(1e-12, float(np.linalg.norm(axis)))
            R = 2.0 * np.outer(axis, axis) - np.eye(3, dtype=np.float64)
        else:
            axis = np.cross(u, v)
            s = float(np.linalg.norm(axis))
            k = axis / s
            K = np.array([
                [0.0, -k[2], k[1]],
                [k[2], 0.0, -k[0]],
                [-k[1], k[0], 0.0],
            ], dtype=np.float64)
            R = np.eye(3, dtype=np.float64) + s * K + (1.0 - c) * (K @ K)
    else:
        H = P.T @ Q
        U, _S, Vt = np.linalg.svd(H)
        d = 1.0 if float(np.linalg.det(Vt.T @ U.T)) >= 0.0 else -1.0
        R = Vt.T @ np.diag([1.0, 1.0, d]) @ U.T

    err = float(np.linalg.norm((P @ R.T + c_new) - new, axis=1).max())
    if err < tol:
        return R, c_old, c_new
    return None


def _close_subgroup(ops: list[np.ndarray], seed_indices: list[int], *, tol: float = 1e-4) -> list[int]:
    """将有限点群中的元素下标集合在群乘法下求闭包，确保得到严格子群 H ≤ G。"""
    if not ops or not seed_indices:
        return []
    m = len(ops)
    closed = sorted(set(seed_indices))
    closed_set = set(closed)
    # 始终包含单位元
    for k, op in enumerate(ops):
        if float(np.max(np.abs(op - np.eye(3)))) < tol:
            if k not in closed_set:
                closed.append(k)
                closed_set.add(k)
            break

    changed = True
    while changed and len(closed_set) < m:
        changed = False
        cur = list(closed)
        for a in cur:
            op_a = ops[a]
            for b in cur:
                prod = op_a @ ops[b]
                for k, cand in enumerate(ops):
                    if k not in closed_set and float(np.max(np.abs(cand - prod))) < tol:
                        closed.append(k)
                        closed_set.add(k)
                        changed = True
                        break
    return sorted(closed_set)


def constrain_coords_edit(
    frame: SymmetryFrame,
    old_coords: np.ndarray,
    new_coords: np.ndarray,
    moved_indices: list[int] | None = None,
) -> np.ndarray:
    """在编辑坐标时精确保持 `frame.point_group` 对称性，并按等价轨道联动其他原子。

    数学原理（稳定子陪集回拉）：
    - 对包含已移动原子的每个轨道 O，选取代表原子 r ∈ M_O；
    - 对所有已移动成员 i ∈ M_O 及所有满足 π_g(r) = i 的群操作 g，计算回拉平均
      p_r = mean(R_g^T (x'_i - c))，天然落在 Stab(r) 不变子空间内，且不向未移动伴侣衰减；
    - 再通过 x*_j = c + mean_{π_g(r)=j}(R_g p_r) 传播至整个轨道，严格满足群不变性。
    """
    old = np.asarray(old_coords, dtype=np.float64).reshape(-1, 3)
    new = np.asarray(new_coords, dtype=np.float64).reshape(-1, 3)
    n = len(new)
    if frame.point_group in ("C1", "Kh") or n == 0 or n != len(frame.atom_orbit) or len(old) != n:
        return new.copy()

    deltas = new - old
    norms = np.linalg.norm(deltas, axis=1)
    if moved_indices is not None and len(moved_indices) > 0:
        moved = {int(i) for i in moved_indices if 0 <= int(i) < n}
    else:
        moved = {int(i) for i in np.flatnonzero(norms > 1e-9)}
    if not moved:
        return new.copy()

    # 若所有原子做精确刚体平移/旋转，整体随动并同步旋转对称参考架（R·op·R^T），绝不强拉回旧轴
    if len(moved) == n and n > 1:
        rigid = _detect_rigid_transform(old, new)
        if rigid is not None:
            R, c_old, c_new = rigid
            frame.com = R @ (frame.com - c_old) + c_new
            u = R @ frame.principal_axis
            un = float(np.linalg.norm(u))
            if un > 1e-12:
                frame.principal_axis = u / un
            v = R @ frame.secondary_axis
            vn = float(np.linalg.norm(v))
            if vn > 1e-12:
                frame.secondary_axis = v / vn
            if not np.allclose(R, np.eye(3), atol=1e-12):
                frame.ops = [R @ op @ R.T for op in frame.ops]
            return new.copy()

    com = frame.com
    out = old.copy()

    # 线性点群（C∞v / D∞h）直接投影到主轴 u
    if frame.point_group in ("C∞v", "D∞h"):
        u = frame.principal_axis
        for orbit in frame.orbits:
            m_o = [i for i in orbit if i in moved]
            if not m_o:
                continue
            if frame.point_group == "C∞v" or len(orbit) == 1:
                for i in orbit:
                    rel_i = (new[i] if i in moved else old[i]) - com
                    if frame.point_group == "D∞h" and len(orbit) == 1:
                        out[i] = com.copy()
                    else:
                        out[i] = com + float(rel_i @ u) * u
            else:
                # D∞h 成对原子 (a, b) 满足 rel_b = -rel_a，沿主轴精确反演
                r = m_o[0]
                h_vals = []
                for i in m_o:
                    sign = 1.0 if i == r else -1.0
                    h_vals.append(sign * float((new[i] - com) @ u))
                h = float(np.mean(h_vals))
                if abs(h) < 1e-4:
                    continue
                for i in orbit:
                    sign = 1.0 if i == r else -1.0
                    out[i] = com + (sign * h) * u
        return out

    ops = frame.ops
    perms = frame.perms

    for orbit in frame.orbits:
        m_o = [i for i in orbit if i in moved]
        if not m_o:
            continue
        ref = m_o[0]
        pull_sum = np.zeros(3, dtype=np.float64)
        pull_cnt = 0
        m_set = set(m_o)
        for op, perm in zip(ops, perms):
            img = int(perm[ref])
            if img in m_set:
                pull_sum += op.T @ (new[img] - com)
                pull_cnt += 1
        if pull_cnt == 0:
            continue
        p_ref = pull_sum / pull_cnt

        proposed: dict[int, np.ndarray] = {}
        for j in orbit:
            acc = np.zeros(3, dtype=np.float64)
            cnt = 0
            for op, perm in zip(ops, perms):
                if int(perm[ref]) == j:
                    acc += op @ p_ref
                    cnt += 1
            if cnt > 0:
                proposed[j] = com + acc / cnt

        # 防止把原本不同的轨道原子挤压重合到同一点
        if len(proposed) > 1:
            pts_o = np.array(list(proposed.values()), dtype=np.float64)
            diffs = pts_o[:, None, :] - pts_o[None, :, :]
            dists = np.linalg.norm(diffs, axis=2)
            np.fill_diagonal(dists, np.inf)
            if float(dists.min()) < 1e-4:
                continue

        for j, pos in proposed.items():
            out[j] = pos

    return out


def orbit_closure(frame: SymmetryFrame | None, indices: list[int]) -> list[int]:
    """返回指定原子索引在 `frame` 下的完整对称等价轨道并集（升序去重）。"""
    clean = sorted({int(i) for i in indices})
    if frame is None or frame.point_group in ("C1", "Kh"):
        return clean
    n = len(frame.atom_orbit)
    expanded: set[int] = set()
    for idx in clean:
        if 0 <= idx < n:
            oid = frame.atom_orbit[idx]
            expanded.update(frame.orbits[oid])
        else:
            expanded.add(idx)
    return sorted(expanded)


def symmetry_images_for_additions(
    frame: SymmetryFrame | None,
    new_symbols: list[str],
    new_coords: np.ndarray,
    existing_coords: np.ndarray,
    *,
    min_dist: float = 0.45,
) -> tuple[list[str], np.ndarray]:
    """为新放置的原子/片段生成去重后的完整对称等价副本。"""
    syms = list(new_symbols)
    pts = np.asarray(new_coords, dtype=np.float64).reshape(-1, 3)
    if not syms or frame is None or frame.point_group in ("C1", "Kh"):
        return syms, pts.copy()

    existing = np.asarray(existing_coords, dtype=np.float64).reshape(-1, 3)
    com = frame.com
    out_syms: list[str] = []
    out_pts: list[np.ndarray] = []

    def _too_close(p: np.ndarray) -> bool:
        if len(existing):
            if float(np.linalg.norm(existing - p, axis=1).min()) < min_dist:
                return True
        for q in out_pts:
            if float(np.linalg.norm(q - p)) < min_dist:
                return True
        return False

    if frame.point_group in ("C∞v", "D∞h"):
        u = frame.principal_axis
        for sym, pos in zip(syms, pts):
            rel = pos - com
            axial = float(rel @ u) * u
            radial = rel - axial
            snapped = com + axial if float(np.linalg.norm(radial)) < min_dist else pos.copy()
            cands = [snapped]
            if frame.point_group == "D∞h":
                cands.append(com - (snapped - com))
            for cand in cands:
                if not _too_close(cand):
                    out_syms.append(sym)
                    out_pts.append(cand)
        return out_syms, (np.array(out_pts, dtype=np.float64) if out_pts else np.empty((0, 3), dtype=np.float64))

    ops = frame.ops
    for sym, pos in zip(syms, pts):
        rel = pos - com
        # 若新原子靠近某对称元素（自身像落在 min_dist 内），对稳定子做群乘法闭包后投影到严格子群不变子空间
        near_idx = [k for k, op in enumerate(ops) if float(np.linalg.norm((op @ rel) - rel)) < min_dist]
        if near_idx:
            sub_idx = _close_subgroup(ops, near_idx)
            snapped_rel = np.mean([ops[k] @ rel for k in sub_idx], axis=0)
            # 若多元素闭包把非原点位置拉得过远（>1.5*min_dist），退化为最近单个非平凡对称元生成的子群
            if float(np.linalg.norm(snapped_rel - rel)) > 1.5 * min_dist:
                nontrivial = [
                    (float(np.linalg.norm((ops[k] @ rel) - rel)), k)
                    for k in near_idx
                    if float(np.max(np.abs(ops[k] - np.eye(3)))) > 1e-4
                ]
                if nontrivial:
                    nontrivial.sort(key=lambda t: t[0])
                    sub_idx = _close_subgroup(ops, [nontrivial[0][1]])
                    snapped_rel = np.mean([ops[k] @ rel for k in sub_idx], axis=0)
                else:
                    snapped_rel = rel
        else:
            snapped_rel = rel
        for op in ops:
            cand = com + (op @ snapped_rel)
            if not _too_close(cand):
                out_syms.append(sym)
                out_pts.append(cand)

    return out_syms, (np.array(out_pts, dtype=np.float64) if out_pts else np.empty((0, 3), dtype=np.float64))


class SymmetryConstraintSession:
    """文档级点群对称性与建模约束会话（由主窗口桥接注入编辑器，零跨模块 import）。"""

    def __init__(self):
        self.enabled: bool = False
        self.current_pg: str = "C1"
        self.constrained_pg: str = ""
        self.scope: str = "none"              # "none" | "all"
        self.always_track: bool = False
        self.rebond_after_symmetrize: bool = False
        self.tolerance: float = 0.05
        self.frame: SymmetryFrame | None = None

    def is_constraining(self) -> bool:
        return (
            self.enabled
            and self.scope == "all"
            and bool(self.constrained_pg)
            and self.constrained_pg != "C1"
        )

    def refresh_frame(self, symbols: list[str], coords: np.ndarray) -> SymmetryFrame | None:
        if not self.is_constraining():
            self.frame = None
            return None
        self.frame = build_symmetry_frame(symbols, coords, self.constrained_pg, tolerance=self.tolerance)
        return self.frame

    def ensure_frame(self, symbols: list[str], coords: np.ndarray) -> SymmetryFrame | None:
        if not self.is_constraining():
            return None
        if (
            self.frame is None
            or self.frame.point_group != self.constrained_pg
            or len(self.frame.atom_orbit) != len(symbols)
        ):
            self.frame = build_symmetry_frame(symbols, coords, self.constrained_pg, tolerance=self.tolerance)
        return self.frame

    def constrain_coords(
        self,
        symbols: list[str],
        old_coords: np.ndarray,
        new_coords: np.ndarray,
        moved_indices: list[int] | None = None,
    ) -> np.ndarray:
        frame = self.ensure_frame(symbols, old_coords)
        if frame is None:
            return np.asarray(new_coords, dtype=np.float64).copy()
        return constrain_coords_edit(frame, old_coords, new_coords, moved_indices=moved_indices)

    def expand_indices(self, symbols: list[str], coords: np.ndarray, indices: list[int]) -> list[int]:
        frame = self.ensure_frame(symbols, coords)
        return orbit_closure(frame, indices)

    def expand_addition(
        self,
        symbols: list[str],
        coords: np.ndarray,
        new_symbols: list[str],
        new_coords: np.ndarray,
    ) -> tuple[list[str], np.ndarray]:
        frame = self.ensure_frame(symbols, coords)
        return symmetry_images_for_additions(frame, new_symbols, new_coords, coords)

    def status_text(self) -> str:
        """GaussView 风格状态栏简明点群与约束状态指示。"""
        if not self.enabled:
            return ""
        cur = self.current_pg or "C1"
        if not self.is_constraining():
            return f"点群 {cur}（无约束）"
        if self.constrained_pg == cur:
            return f"点群 {cur}（已约束）"
        return f"点群 {cur} / 约束 {self.constrained_pg}"

    def orca_symmetry_keyword(self) -> str:
        """向 ORCA 输入生成器提供联动对称性建议。"""
        if not self.enabled:
            return ""
        if self.is_constraining():
            return "UseSym"
        return ""
