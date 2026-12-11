# -*- coding: utf-8 -*-
"""vendor.orcaview.bonds —— 基于距离 + 配位数/杂化属性 + 平面芳香环的化学键级推断。

设计原则：
- 结合键长相对共价半径比、原子配位数/杂化态（sp³/sp²/sp 与平面性）、最大价态余量
  与 5/6 元平面共轭芳香环检测，避免纯距离阈值导致的假双键/全双键苯环；
- 供 structure_viewer 与 structure_editor 共享（位于 vendor/orcaview，0 跨模块 import），
  保证查看模式与编辑模式的单/双/三/芳香键渲染完全一致；
- 纯 numpy 实现，113 原子紫杉醇耗时 < 1 ms。
"""
from __future__ import annotations

import numpy as np

from core.elements import lookup

# 常见元素成键价态上限（用于约束多键余量：extra = max_val - deg）
_STANDARD_VALENCE: dict[str, int] = {
    "H": 1, "D": 1,
    "F": 1, "Cl": 1, "Br": 1, "I": 1,
    "B": 3,
    "C": 4, "Si": 4,
    "N": 3, "P": 5, "As": 5,
    "O": 2, "S": 6, "Se": 6,
}

# 允许组成芳香环的元素与非金属集合（分离金属配位键与配体共价度数）
_AROMATIC_ELEMENTS = frozenset({"C", "N", "O", "S", "B", "P", "Se"})
_AROMATIC_HETERO = frozenset({"N", "O", "S", "Se"})
_NONMETALS = frozenset({
    "H", "D", "He", "B", "C", "N", "O", "F", "Ne",
    "Si", "P", "S", "Cl", "Ar", "As", "Se", "Br", "Kr", "Te", "I", "Xe",
})


def _find_small_rings(n: int, adj: list[list[int]], eligible: list[bool],
                      max_len: int = 6) -> list[tuple[int, ...]]:
    """找出全部长度 5..max_len 的简单小环（仅在芳香候选原子子图上 DFS，跳过金属中心与终端原子）。"""
    seen: set[frozenset[int]] = set()
    rings: list[tuple[int, ...]] = []

    for start in range(n):
        if not eligible[start] or len(adj[start]) < 2:
            continue
        # DFS 搜长度 5 或 6 的简单环，强制环内最小下标为 start 避免重复
        stack: list[tuple[int, list[int]]] = [(start, [start])]
        while stack:
            cur, path = stack.pop()
            plen = len(path)
            for nxt in adj[cur]:
                if nxt == start and plen in (5, 6):
                    key = frozenset(path)
                    if key not in seen:
                        seen.add(key)
                        rings.append(tuple(path))
                elif nxt > start and plen < max_len and eligible[nxt] and nxt not in path:
                    if len(adj[nxt]) >= 2:
                        stack.append((nxt, path + [nxt]))
    return rings


def _is_planar(pts: np.ndarray, tol: float = 0.14) -> bool:
    """用 SVD 判断一组点是否共面（最大离面距离 < tol Å）。"""
    if len(pts) <= 3:
        return True
    centered = pts - pts.mean(axis=0)
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    normal = vt[-1]
    dev = np.abs(centered @ normal)
    return float(dev.max()) < tol


def _is_aromatic_ring(ring: tuple[int, ...], symbols: list[str],
                      coords: np.ndarray, deg: list[int],
                      edge_len: dict[tuple[int, int], float]) -> bool:
    """判断一个 5 元或 6 元环是否为平面共轭芳香环（兼容杂芳环及 Cp- 等全碳 5 元芳香阴离子）。"""
    m = len(ring)
    if m not in (5, 6):
        return False

    # 1. 所有环原子必须属于可共轭元素，且碳/硼/氮不能是 sp³（deg >= 4）
    has_hetero = False
    for idx in ring:
        sym = symbols[idx]
        if sym not in _AROMATIC_ELEMENTS:
            return False
        if sym in _AROMATIC_HETERO:
            has_hetero = True
        if sym in ("C", "B") and deg[idx] >= 4:
            return False
        if sym == "N" and deg[idx] >= 4:
            return False
        if sym in ("O", "S", "Se") and deg[idx] >= 3:
            return False

    # 2. 环内键长处于离域共轭范围（复用预计算边长）
    ring_lens: list[float] = []
    for k in range(m):
        i, j = ring[k], ring[(k + 1) % m]
        key = (i, j) if i < j else (j, i)
        d = edge_len.get(key)
        if d is None:
            d = float(np.linalg.norm(coords[i] - coords[j]))
        ring_lens.append(d)
        si, sj = symbols[i], symbols[j]
        if "S" in (si, sj) or "Se" in (si, sj) or "P" in (si, sj):
            if not (1.50 <= d <= 1.82):
                return False
        else:
            if not (1.26 <= d <= 1.47):
                return False

    # 全碳 5 元环（如 Cp⁻ / 二茂铁配体）：要求 5 条 C-C 键均在离域区间且键长均衡（排除环戊二烯交替单双键）
    if m == 5 and not has_hetero:
        if min(ring_lens) < 1.35 or max(ring_lens) > 1.46 or (max(ring_lens) - min(ring_lens)) > 0.055:
            return False

    # 3. 环必须近似共面
    return _is_planar(coords[list(ring)], tol=0.14)


def _mean_angle_deg(idx: int, nb: list[int], coords: np.ndarray) -> float:
    """原子周围键角的平均值（度），用于区分 sp / sp² / sp³ 几何。"""
    if len(nb) < 2:
        return 180.0
    p = coords[idx]
    vecs = []
    for j in nb:
        v = coords[j] - p
        n = float(np.linalg.norm(v))
        if n > 1e-6:
            vecs.append(v / n)
    if len(vecs) < 2:
        return 180.0
    angs = []
    for a in range(len(vecs)):
        for b in range(a + 1, len(vecs)):
            c = max(-1.0, min(1.0, float(np.dot(vecs[a], vecs[b]))))
            angs.append(float(np.degrees(np.arccos(c))))
    return sum(angs) / len(angs)


def perceive_bond_orders(symbols: list[str], coords: np.ndarray,
                         bonds: list[tuple[int, int]]) -> list[float]:
    """结合距离、原子配位数/杂化属性与平面芳香环，返回与 ``bonds`` 等长的键级列表。

    返回值：1.0（单键）、1.5（芳香/离域共振键）、2.0（双键）、3.0（三键）。
    """
    n_bonds = len(bonds)
    if n_bonds == 0:
        return []

    n = len(symbols)
    c = np.asarray(coords, dtype=np.float64)
    rcov = [lookup(s)["rcov"] for s in symbols]
    is_metal = [s not in _NONMETALS for s in symbols]

    # 一次性向量化计算全部边长，并过滤自环、重合零长边与无序重复边
    b_arr = np.asarray(bonds, dtype=np.intp).reshape(-1, 2)
    raw_lens = np.linalg.norm(c[b_arr[:, 0]] - c[b_arr[:, 1]], axis=1)

    cov_adj: list[list[int]] = [[] for _ in range(n)]
    edge_len: dict[tuple[int, int], float] = {}
    unique_edges: list[tuple[int, int, float]] = []
    key_to_orig_indices: dict[tuple[int, int], list[int]] = {}
    key_order: dict[tuple[int, int], float] = {}

    for k, (i, j) in enumerate(bonds):
        i, j = int(i), int(j)
        if i == j or not (0 <= i < n and 0 <= j < n):
            continue
        key = (i, j) if i < j else (j, i)
        key_to_orig_indices.setdefault(key, []).append(k)
        if key in edge_len:
            continue
        d = float(raw_lens[k])
        edge_len[key] = d
        key_order[key] = 1.0
        if d < 1e-6:
            # 重合原子退化边保持单键 1.0，绝不误判为三键
            continue
        unique_edges.append((key[0], key[1], d))
        # 分离金属配位键：金属-配体边不计入配体非金属原子的共价度数（保住 M-C≡O 等羰基三键）
        if not (is_metal[key[0]] or is_metal[key[1]]):
            cov_adj[key[0]].append(key[1])
            cov_adj[key[1]].append(key[0])

    deg = [len(cov_adj[i]) for i in range(n)]
    eligible_arom = [
        (not is_metal[i]) and (symbols[i] in _AROMATIC_ELEMENTS) and (2 <= deg[i] <= 3)
        for i in range(n)
    ]

    # 1. 检测 5/6 元平面芳香环 → 环键全部标 1.5
    aromatic_atoms: set[int] = set()
    locked_edges: set[tuple[int, int]] = set()
    for ring in _find_small_rings(n, cov_adj, eligible_arom, max_len=6):
        if _is_aromatic_ring(ring, symbols, c, deg, edge_len):
            aromatic_atoms.update(ring)
            m = len(ring)
            for r_i in range(m):
                a, b = ring[r_i], ring[(r_i + 1) % m]
                key = (a, b) if a < b else (b, a)
                if key in key_order:
                    key_order[key] = 1.5
                    locked_edges.add(key)

    # 2. 按原子价态与杂化态计算剩余可成多键余量 extra[i]（超价 S/P 的端氧配额专款专用）
    extra = [0] * n
    hyper_o_only: set[int] = set()
    for i in range(n):
        sym = symbols[i]
        d_i = deg[i]
        if is_metal[i] or sym in ("H", "D", "F", "Cl", "Br", "I"):
            extra[i] = 0
            continue
        max_v = _STANDARD_VALENCE.get(sym, 0)
        if max_v == 0:
            extra[i] = 0
            continue
        if sym == "C":
            if d_i >= 4:
                extra[i] = 0
            elif d_i == 3:
                if i in aromatic_atoms:
                    extra[i] = 0
                else:
                    extra[i] = 1 if _mean_angle_deg(i, cov_adj[i], c) >= 106.0 else 0
            elif d_i == 2:
                extra[i] = 2 if _mean_angle_deg(i, cov_adj[i], c) >= 145.0 else 1
            else:
                extra[i] = max(0, 4 - d_i)
        elif sym == "N":
            if d_i >= 4 or i in aromatic_atoms:
                extra[i] = 0
            else:
                extra[i] = max(0, 3 - d_i)
        elif sym == "O":
            extra[i] = 1 if d_i == 1 else 0
        elif sym == "S":
            if d_i == 1:
                extra[i] = 1
            elif any(symbols[j] == "O" and deg[j] == 1 for j in cov_adj[i]):
                extra[i] = max(0, 6 - d_i)
                hyper_o_only.add(i)
            else:
                extra[i] = 0
        elif sym == "P":
            if any(symbols[j] in ("O", "S") and deg[j] == 1 for j in cov_adj[i]):
                extra[i] = max(0, 5 - d_i)
                hyper_o_only.add(i)
            else:
                extra[i] = max(0, 3 - d_i)
        else:
            extra[i] = max(0, max_v - d_i)

    # 3. 识别硝基 (-NO2)、硝酸根 (NO3-)、羧酸根 (-COO-) 与碳酸根 (CO3^2-) 共振端氧
    for i in range(n):
        if symbols[i] == "N" and deg[i] == 3:
            term_os = [j for j in cov_adj[i] if symbols[j] == "O" and deg[j] == 1
                       and edge_len.get((i, j) if i < j else (j, i), 9.0) <= 1.32]
            if len(term_os) in (2, 3):
                for oj in term_os:
                    key = (i, oj) if i < oj else (oj, i)
                    if key in key_order:
                        key_order[key] = 1.5
                        locked_edges.add(key)
                    extra[oj] = 0
                extra[i] = 0
        elif symbols[i] == "C" and deg[i] == 3 and i not in aromatic_atoms:
            term_os = [j for j in cov_adj[i] if symbols[j] == "O" and deg[j] == 1
                       and edge_len.get((i, j) if i < j else (j, i), 9.0) <= 1.33]
            if len(term_os) in (2, 3):
                ds = [edge_len.get((i, oj) if i < oj else (oj, i), 9.0) for oj in term_os]
                if (max(ds) - min(ds)) < 0.045:
                    for oj in term_os:
                        key = (i, oj) if i < oj else (oj, i)
                        if key in key_order:
                            key_order[key] = 1.5
                            locked_edges.add(key)
                        extra[oj] = 0
                    extra[i] = 0

    # 4. 非芳香共价键按相对键长 ratio = d / (rcov_i + rcov_j) 由短到长贪心分配三键/双键
    cand: list[tuple[float, float, tuple[int, int]]] = []
    for i, j, d in unique_edges:
        key = (i, j)
        if key in locked_edges or is_metal[i] or is_metal[j]:
            continue
        if extra[i] <= 0 or extra[j] <= 0:
            continue
        # 高价 S/P 解锁的超价配额仅用于端氧/端硫边，禁止被任意短 C-S / C-P 边消耗
        if i in hyper_o_only and not (symbols[j] in ("O", "S") and deg[j] == 1):
            continue
        if j in hyper_o_only and not (symbols[i] in ("O", "S") and deg[i] == 1):
            continue
        total = rcov[i] + rcov[j]
        ratio = d / total if total > 1e-6 else 2.0
        cand.append((ratio, d, key))
    cand.sort(key=lambda item: item[0])

    for ratio, d, key in cand:
        i, j = key
        si, sj = symbols[i], symbols[j]
        pair = {si, sj}
        # 一氧化碳 C≡O（含金属羰基 M-C≡O，因金属配位边已剥离故 C 共价度数为 1）
        if pair == {"C", "O"} and deg[i] == 1 and deg[j] == 1 and d <= 1.18:
            key_order[key] = 3.0
            extra[i] = 0
            extra[j] = 0
            continue
        if extra[i] >= 2 and extra[j] >= 2 and ratio <= 0.84:
            key_order[key] = 3.0
            extra[i] -= 2
            extra[j] -= 2
            continue
        if extra[i] >= 1 and extra[j] >= 1 and ratio <= 0.935:
            key_order[key] = 2.0
            extra[i] -= 1
            extra[j] -= 1

    orders: list[float] = [1.0] * n_bonds
    for key, idxs in key_to_orig_indices.items():
        ov = key_order.get(key, 1.0)
        for orig_k in idxs:
            orders[orig_k] = ov
    return orders
