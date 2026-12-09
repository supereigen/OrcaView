# -*- coding: utf-8 -*-
"""modules.structure_editor.modeling_ops —— 纯逻辑分子建模与拓扑化学引擎。

职责（零 Qt / VisPy 依赖，严格遵循 D-10 模块隔离）：
- 元素配位/价态感知替换（区分「裸原子」原位换符号与「配位片段」骨架保键+自动增删 H / 升级末端重键）
- 作用域补氢与删氢（严格遵循主族共价价态，绝不给过渡/配位金属及空配位键误补 M–H 氢化物）
- 融合 / 并环合并（空间重叠自动焊合 + 4 原子刚体抗折叠并环 + 2 原子正交螺环融合，自动清冲突氢并重映射原子群）
"""
from __future__ import annotations

import math
from typing import Iterable

import numpy as np

from core.atom_groups import remap_atom_groups
from core.elements import category as element_category

from .chemistry import (
    COORDINATION_GEOMS,
    COORDINATION_METALS,
    ELEMENT_FRAGMENTS,
    default_attachment_geometry,
    default_geom_for_element,
    free_coordination_directions,
)
from .model import Atom, Bond, Structure, covalent_radius

_METAL_CATEGORIES = frozenset({
    "transition",
    "lanthanide",
    "actinide",
    "alkali",
    "alkaline_earth",
    "post_transition",
})

_FIXED_COVALENT_VALENCE: dict[str, float] = {
    "B": 3.0,
    "C": 4.0,
    "N": 3.0,
    "O": 2.0,
    "F": 1.0,
    "Si": 4.0,
    "Ge": 4.0,
    "Se": 2.0,
    "Te": 2.0,
    "Cl": 1.0,
    "Br": 1.0,
    "I": 1.0,
}


def _norm_sym(symbol: str) -> str:
    return (symbol or "").strip().capitalize()


def is_metal_symbol(symbol: str) -> bool:
    """判断元素是否属于金属（过渡/配位金属、主族金属、碱/碱土金属、镧/锕系）。"""
    sym = _norm_sym(symbol)
    if not sym:
        return False
    if sym in COORDINATION_METALS:
        return True
    return element_category(sym) in _METAL_CATEGORIES


def _bond_order_weight(order: int | float) -> float:
    return 1.5 if int(round(order)) == 15 else float(order)


def _target_valence_for_h(symbol: str, current_valence: float) -> float:
    """返回主族非金属/准金属补氢目标价态；金属、氢与稀有气体恒返回 0。"""
    sym = _norm_sym(symbol)
    if sym == "H" or is_metal_symbol(sym) or element_category(sym) == "noble_gas":
        return 0.0
    if sym in _FIXED_COVALENT_VALENCE:
        return _FIXED_COVALENT_VALENCE[sym]
    if sym in ("P", "As"):
        if current_valence <= 3.01:
            return 3.0
        if current_valence <= 5.01:
            return 5.0
        return 0.0
    if sym == "S":
        if current_valence <= 2.01:
            return 2.0
        if current_valence <= 4.01:
            return 4.0
        if current_valence <= 6.01:
            return 6.0
        return 0.0
    return 0.0


def _max_valence_for_cleanup(symbol: str, heavy_valence: float) -> float:
    """用于焊合/并环后清理多余冲突氢的允许最大价态。"""
    sym = _norm_sym(symbol)
    if sym in _FIXED_COVALENT_VALENCE:
        return _FIXED_COVALENT_VALENCE[sym]
    if sym in ("P", "As"):
        return 3.0 if heavy_valence <= 3.01 else 5.0
    if sym == "S":
        if heavy_valence <= 2.01:
            return 2.0
        return 4.0 if heavy_valence <= 4.01 else 6.0
    return 0.0


def _ideal_h_bond_len(symbol: str) -> float:
    return max(0.95, min(1.85, covalent_radius(symbol) + covalent_radius("H")))


def _normalize_replaced_hydrogens(out: Structure, target_indices: Iterable[int]) -> None:
    """将替换为 H 且仅连单一母原子的端基原子缩回标准共价键长并重置为单键（例如 CH₃Cl 的 Cl → H）。"""
    adj = _adjacency(out)
    for idx in target_indices:
        if not (0 <= idx < out.n_atoms) or out.atoms[idx].symbol != "H":
            continue
        nbs = adj.get(idx, ())
        if len(nbs) != 1:
            continue
        parent_idx = nbs[0][0]
        out.set_bond_order(parent_idx, idx, 1)
        p0 = np.array(out.atoms[parent_idx].position, dtype=np.float64)
        p1 = np.array(out.atoms[idx].position, dtype=np.float64)
        vec = p1 - p0
        ln = float(np.linalg.norm(vec))
        if ln > 1e-8:
            target_len = _ideal_h_bond_len(out.atoms[parent_idx].symbol)
            new_pos = p0 + (vec / ln) * target_len
            out.set_position(idx, float(new_pos[0]), float(new_pos[1]), float(new_pos[2]))


def _fibonacci_free_direction(occupied: list[np.ndarray]) -> np.ndarray:
    """在单位球面上寻找距现有键方向最远的兜底方向。"""
    vecs = []
    for v in occupied:
        arr = np.asarray(v, dtype=np.float64)
        n = float(np.linalg.norm(arr))
        if n > 1e-8:
            vecs.append(arr / n)
    if not vecs:
        return np.array([1.0, 0.0, 0.0], dtype=np.float64)
    mat = np.asarray(vecs, dtype=np.float64)
    idx = np.arange(96, dtype=np.float64)
    z = 1.0 - 2.0 * (idx + 0.5) / len(idx)
    theta = idx * math.pi * (3.0 - math.sqrt(5.0))
    r = np.sqrt(np.maximum(0.0, 1.0 - z * z))
    candidates = np.column_stack((r * np.cos(theta), r * np.sin(theta), z))
    best = int(np.argmin((candidates @ mat.T).max(axis=1)))
    u = candidates[best]
    return u / max(1e-9, float(np.linalg.norm(u)))


def _pick_free_directions(
    symbol: str,
    geom_key: str | None,
    occupied: list[np.ndarray],
    count: int,
) -> list[np.ndarray]:
    """生成 count 个尽量分散且符合目标配位几何的单位方向向量。"""
    if count <= 0:
        return []
    occ = [np.asarray(v, dtype=np.float64) for v in occupied]
    out: list[np.ndarray] = []
    key = geom_key if geom_key in COORDINATION_GEOMS and geom_key != "bare" else None
    if key is None:
        key = default_attachment_geometry(symbol, len(occ) + count)
    if key in COORDINATION_GEOMS and key != "bare":
        if occ:
            free = free_coordination_directions(key, occ)
        else:
            free = [tuple(float(x) for x in v) for v in COORDINATION_GEOMS[key]["vectors"]]
        for d in free:
            if len(out) >= count:
                break
            u = np.asarray(d, dtype=np.float64)
            n = float(np.linalg.norm(u))
            if n > 1e-8:
                u = u / n
                out.append(u)
                occ.append(u)
    while len(out) < count:
        u = _fibonacci_free_direction(occ)
        out.append(u)
        occ.append(u)
    return out


def _add_hydrogen_bonded(struct: Structure, parent_idx: int, direction: np.ndarray) -> int:
    """在 parent_idx 沿 direction 添加一个单键氢原子，并抑制意外距离误成键。"""
    parent = struct.atoms[parent_idx]
    blen = _ideal_h_bond_len(parent.symbol)
    u = np.asarray(direction, dtype=np.float64)
    u = u / max(1e-9, float(np.linalg.norm(u)))
    pos = np.array(parent.position, dtype=np.float64) + u * blen
    h_idx = struct.add_atom("H", float(pos[0]), float(pos[1]), float(pos[2]))
    r_h = covalent_radius("H")
    for idx in range(h_idx):
        if idx == parent_idx:
            struct.add_bond(parent_idx, h_idx, 1)
        else:
            d = struct.distance(idx, h_idx)
            if 0.4 <= d <= 1.2 * (r_h + covalent_radius(struct.atoms[idx].symbol)):
                struct.remove_bond(idx, h_idx)
    return h_idx


def _adjacency(struct: Structure, bonds: list[Bond] | None = None) -> dict[int, list[tuple[int, int | float]]]:
    adj: dict[int, list[tuple[int, int | float]]] = {i: [] for i in range(struct.n_atoms)}
    for b in (struct.bonds() if bonds is None else bonds):
        adj[b.i].append((b.j, b.order))
        adj[b.j].append((b.i, b.order))
    return adj


def _connected_components(struct: Structure, bonds: list[Bond] | None = None) -> list[list[int]]:
    adj = _adjacency(struct, bonds)
    seen: set[int] = set()
    comps: list[list[int]] = []
    for start in range(struct.n_atoms):
        if start in seen:
            continue
        comp: list[int] = []
        stack = [start]
        seen.add(start)
        while stack:
            u = stack.pop()
            comp.append(u)
            for nb, _ in adj[u]:
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        comps.append(sorted(comp))
    return comps


# ── 1. 元素替换（裸原子 vs 配位片段）───────────────────────────────────

def replace_elements_with_remap(
    struct: Structure,
    indices: Iterable[int],
    symbol: str,
    frag_key: str | None = None,
) -> tuple[Structure, dict[int, int]]:
    """按目标元素与配位片段规则替换选中原子，返回 ``(新 Structure, old_to_new 索引映射)``。

    - ``frag_key`` 为空或 ``"bare"``（裸原子）：仅原位修改元素符号，完整保留所有既有键连与氢原子；
      若原原子存在未连接空键引导，则按新元素默认构型重建引导空键；
    - ``frag_key`` 为带配位构型的片段（如 ``pyramidal_n``、``bent_oxygen``、``terminal_oxygen``、
      ``aromatic_pair`` 等）：保留重原子骨架键，按目标片段配位价态自动增删端基氢原子；
      若目标为末端重键片段（如 ``=O``、``≡N``）且仅连接 1 个重原子邻居，则同步升级该重键键级。
    """
    sym = _norm_sym(symbol)
    if not sym:
        raise ValueError("无效的目标元素符号。")
    out = struct.copy()
    n_orig = out.n_atoms
    centers = sorted({int(i) for i in indices if 0 <= int(i) < n_orig})
    if not centers:
        if sym == "H":
            _normalize_replaced_hydrogens(out, centers)
        return out, {i: i for i in range(n_orig)}
    center_set = set(centers)

    # 先锁定原有效键，防止换元素导致共价半径变化引起误断键或误生键
    orig_bonds = out.bonds()
    orig_pairs = {(b.i, b.j) for b in orig_bonds}
    had_guides = {ai for ai, _, _ in out.bond_sites if ai in center_set}
    for b in orig_bonds:
        if b.i in center_set or b.j in center_set:
            out.add_bond(b.i, b.j, b.order)

    for idx in centers:
        out.set_element(idx, sym)
        out.clear_open_valences(idx)

    for b in out.bonds():
        if (b.i in center_set or b.j in center_set) and (b.i, b.j) not in orig_pairs:
            out.remove_bond(b.i, b.j)

    key = (frag_key or "").strip()
    if not key or key == "bare" or key not in ELEMENT_FRAGMENTS:
        if had_guides:
            adj_bare = _adjacency(out)
            geom_key = default_geom_for_element(sym)
            for idx in sorted(had_guides):
                center_pos = np.array(out.atoms[idx].position, dtype=np.float64)
                occupied = [
                    np.array(out.atoms[nb].position, dtype=np.float64) - center_pos
                    for nb, _ in adj_bare.get(idx, ())
                ]
                dirs = free_coordination_directions(geom_key, occupied)
                if dirs:
                    out.add_open_valences(idx, dirs)
        if sym == "H":
            _normalize_replaced_hydrogens(out, centers)
        return out, {i: i for i in range(n_orig)}

    frag = ELEMENT_FRAGMENTS[key]
    adj = _adjacency(out)
    to_remove_h: set[int] = set()
    to_add_h: list[tuple[int, list[np.ndarray]]] = []

    for idx in centers:
        nbs = adj.get(idx, [])
        heavy_nbs = [(nb, order) for nb, order in nbs if out.atoms[nb].symbol != "H"]
        # 端基氢（仅与当前替换中心相连，且自身不在本次替换集合中）
        term_h = [
            nb for nb, _ in nbs
            if out.atoms[nb].symbol == "H"
            and nb not in center_set
            and len(adj.get(nb, ())) == 1
        ]

        # 末端重键片段（如 =O / ≡N）且仅连一个重原子邻居：同步升级键级
        if len(frag.orders) == 1 and frag.orders[0] > 1 and len(heavy_nbs) == 1:
            nb_idx, _ = heavy_nbs[0]
            new_order = int(frag.orders[0])
            out.set_bond_order(idx, nb_idx, new_order)
            heavy_nbs[0] = (nb_idx, new_order)

        if sym == "H":
            desired_h = 0
        elif is_metal_symbol(sym):
            # 金属绝不自动补成 M–H 氢化物，保持原有氢数量不变
            desired_h = len(term_h)
        else:
            heavy_count = len(heavy_nbs)
            heavy_order_sum = sum(_bond_order_weight(o) for _, o in heavy_nbs)
            frag_sites = len(frag.orders)
            frag_order_sum = sum(_bond_order_weight(o) for o in frag.orders)
            by_sites = frag_sites - heavy_count
            by_val = int(round(frag_order_sum - heavy_order_sum))
            desired_h = max(0, min(by_sites, by_val))

        cur_h = len(term_h)
        if cur_h > desired_h:
            excess = cur_h - desired_h
            # 优先删除空间最拥挤或编号靠后的端基氢
            def _crowd_score(h_i: int) -> tuple[float, int]:
                min_d = float("inf")
                for k in range(out.n_atoms):
                    if k == h_i or k == idx:
                        continue
                    d = out.distance(h_i, k)
                    if d < min_d:
                        min_d = d
                return (round(min_d, 4), -h_i)

            ranked = sorted(term_h, key=_crowd_score)
            to_remove_h.update(ranked[:excess])
        elif cur_h < desired_h and not is_metal_symbol(sym):
            need = desired_h - cur_h
            center_pos = np.array(out.atoms[idx].position, dtype=np.float64)
            occupied = [
                np.array(out.atoms[nb].position, dtype=np.float64) - center_pos
                for nb, _ in nbs
                if nb not in to_remove_h
            ]
            dirs = _pick_free_directions(sym, frag.geometry, occupied, need)
            to_add_h.append((idx, dirs))

    # 先在原下标处补氢（新 H 追加到末尾，不改变旧下标），再倒序删多余旧 H
    for parent_idx, dirs in to_add_h:
        for d in dirs:
            _add_hydrogen_bonded(out, parent_idx, d)

    old_to_new: dict[int, int] = {i: i for i in range(n_orig)}
    for h_idx in sorted(to_remove_h, reverse=True):
        if 0 <= h_idx < out.n_atoms:
            out.remove_atom(h_idx)
            old_to_new = {
                old_i: (cur_i - (cur_i > h_idx))
                for old_i, cur_i in old_to_new.items()
                if cur_i != h_idx
            }

    if sym == "H":
        _normalize_replaced_hydrogens(out, [old_to_new[i] for i in centers if i in old_to_new])
    return out, old_to_new


def replace_elements_with_fragment(
    struct: Structure,
    indices: Iterable[int],
    symbol: str,
    frag_key: str | None = None,
) -> Structure:
    """按目标元素与配位片段规则替换选中原子，返回新 Structure（不修改入参）。"""
    out, _ = replace_elements_with_remap(struct, indices, symbol, frag_key=frag_key)
    return out


# ── 2. 作用域补氢 / 删氢 ───────────────────────────────────────────────

def add_hydrogens_scoped(
    struct: Structure,
    selected: Iterable[int] | None = None,
) -> tuple[Structure, int]:
    """按严格主族价态补氢（有选区仅补选区，无选区补全分子；绝不给金属/金属空配位键误补 M–H）。"""
    out = struct.copy()
    n_orig = out.n_atoms
    if n_orig == 0:
        return out, 0

    sel_list = sorted({int(i) for i in (selected or ()) if 0 <= int(i) < n_orig})
    targets = set(sel_list) if sel_list else set(range(n_orig))

    added = 0
    # 1) 仅封端目标范围内非金属原子的单键自由价空键；过渡/配位金属空键原样保留
    kept_sites = []
    cap_sites = []
    for site in out.bond_sites:
        atom_idx, direction, order = site
        sym = out.atoms[atom_idx].symbol if 0 <= atom_idx < out.n_atoms else ""
        if (
            atom_idx in targets
            and order == 1
            and sym != "H"
            and not is_metal_symbol(sym)
            and element_category(sym) != "noble_gas"
        ):
            cap_sites.append((atom_idx, direction))
        else:
            kept_sites.append(site)
    out.bond_sites = kept_sites
    for atom_idx, direction in cap_sites:
        _add_hydrogen_bonded(out, atom_idx, np.asarray(direction, dtype=np.float64))
        added += 1

    # 2) 按严格主族共价价态补足剩余欠氢位点
    bonds = out.bonds()
    adj = _adjacency(out, bonds)
    nbr_sets = {i: {j for j, _ in lst} for i, lst in adj.items()}

    def _hapto_link(b) -> bool:
        """η 多齿配位（金属同时键合相邻两环原子）不计入主族原子的共价价态，σ 键（如 M–CH₃）照常计入。"""
        mi, xi = (b.i, b.j) if is_metal_symbol(out.atoms[b.i].symbol) else (b.j, b.i)
        if not is_metal_symbol(out.atoms[mi].symbol) or is_metal_symbol(out.atoms[xi].symbol):
            return False
        return any(k != mi and mi in nbr_sets.get(k, ()) for k in nbr_sets.get(xi, ()))

    valences = [0.0] * out.n_atoms
    for b in bonds:
        w = _bond_order_weight(b.order)
        if _hapto_link(b):
            mi = b.i if is_metal_symbol(out.atoms[b.i].symbol) else b.j
            valences[mi] += w
            continue
        valences[b.i] += w
        valences[b.j] += w
    for atom_idx, _, order in out.bond_sites:
        if 0 <= atom_idx < len(valences):
            valences[atom_idx] += _bond_order_weight(order)

    for idx in sorted(targets):
        sym = out.atoms[idx].symbol
        target_val = _target_valence_for_h(sym, valences[idx])
        if target_val <= 0.0:
            continue
        missing = int(math.floor(target_val - valences[idx] + 1e-6))
        if missing <= 0:
            continue
        center_pos = np.array(out.atoms[idx].position, dtype=np.float64)
        occupied = [
            np.array(out.atoms[nb].position, dtype=np.float64) - center_pos
            for nb, _ in adj.get(idx, ())
        ]
        # 同时避开该原子剩余的非单键空键方向
        for ai, uv, _ in out.bond_sites:
            if ai == idx:
                occupied.append(np.asarray(uv, dtype=np.float64))
        dirs = _pick_free_directions(sym, None, occupied, missing)
        for d in dirs:
            _add_hydrogen_bonded(out, idx, d)
            added += 1

    return out, added


def remove_hydrogens_scoped(
    struct: Structure,
    selected: Iterable[int] | None = None,
) -> tuple[Structure, int]:
    """删除氢原子：无选区删除全分子氢；有选区时若选区含氢则删所选氢，否则删所选重原子直连氢。"""
    out = struct.copy()
    n = out.n_atoms
    if n == 0:
        return out, 0

    sel = sorted({int(i) for i in (selected or ()) if 0 <= int(i) < n})
    if not sel:
        to_remove = {i for i, a in enumerate(out.atoms) if a.symbol == "H"}
    else:
        sel_h = {i for i in sel if out.atoms[i].symbol == "H"}
        if sel_h:
            to_remove = sel_h
        else:
            adj = _adjacency(out)
            to_remove = {
                nb for idx in sel for nb, _ in adj.get(idx, ())
                if out.atoms[nb].symbol == "H"
            }

    for h_idx in sorted(to_remove, reverse=True):
        out.remove_atom(h_idx)
    return out, len(to_remove)


# ── 3. 融合 / 并环合并（空间重叠焊合 + 4 原子并环 + 2 原子螺环）─────────

def _unit_vec(v: np.ndarray) -> np.ndarray | None:
    arr = np.asarray(v, dtype=np.float64)
    n = float(np.linalg.norm(arr))
    if n <= 1e-8:
        return None
    return arr / n


def _any_perp(u: np.ndarray) -> np.ndarray:
    ref = np.array([0.0, 1.0, 0.0], dtype=np.float64) if abs(u[1]) < 0.85 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    p = np.cross(u, ref)
    return p / max(1e-9, float(np.linalg.norm(p)))


def _rodrigues(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    u = axis / max(1e-9, float(np.linalg.norm(axis)))
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    kx, ky, kz = float(u[0]), float(u[1]), float(u[2])
    K = np.array([[0.0, -kz, ky], [kz, 0.0, -kx], [-ky, kx, 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + s * K + (1.0 - c) * (K @ K)


def _align_vector_proper(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """构造 det(R) = +1 的纯旋转矩阵，使 R @ src = dst。"""
    u = _unit_vec(src)
    v = _unit_vec(dst)
    if u is None or v is None:
        return np.eye(3, dtype=np.float64)
    dot = float(np.clip(np.dot(u, v), -1.0, 1.0))
    if dot > 1.0 - 1e-9:
        return np.eye(3, dtype=np.float64)
    if dot < -1.0 + 1e-9:
        return _rodrigues(_any_perp(u), math.pi)
    ax = np.cross(u, v)
    return _rodrigues(ax, math.acos(dot))


def _transform_fragment(
    struct: Structure,
    indices: Iterable[int],
    rot: np.ndarray,
    pivot: np.ndarray,
    shift: np.ndarray,
) -> None:
    """对给定片段原子及附着空键方向执行刚体旋转 + 平移（det(rot) = +1）。"""
    idx_set = set(indices)
    for i in idx_set:
        p = np.array(struct.atoms[i].position, dtype=np.float64)
        q = rot @ (p - pivot) + pivot + shift
        struct.set_position(i, float(q[0]), float(q[1]), float(q[2]))
    if struct.bond_sites:
        new_sites = []
        for ai, uv, order in struct.bond_sites:
            if ai in idx_set:
                rv = rot @ np.asarray(uv, dtype=np.float64)
                rn = float(np.linalg.norm(rv))
                if rn > 1e-9:
                    rv = rv / rn
                new_sites.append((ai, (float(rv[0]), float(rv[1]), float(rv[2])), order))
            else:
                new_sites.append((ai, uv, order))
        struct.bond_sites = new_sites


def _merge_order(o1: int, o2: int) -> int:
    if o1 == 15 or o2 == 15:
        return 15
    return max(int(o1), int(o2))


def _weld_pairs_and_clean(
    struct: Structure,
    weld_pairs: list[tuple[int, int]],
    *,
    orig_bonds: list[Bond] | None = None,
    snap_positions: dict[int, np.ndarray] | None = None,
) -> tuple[Structure, list[int], int]:
    """焊合若干 (keep_u, drop_v) 原子对，合并去重化学键，重映射原子群，并清理焊合位点冲突氢。"""
    n_old = struct.n_atoms
    if orig_bonds is None:
        orig_bonds = struct.bonds()

    # 构建并查映射 drop -> keep
    drop_to_keep: dict[int, int] = {}
    for u, v in weld_pairs:
        drop_to_keep[v] = u

    # 计算合并后每个保留原子的符号与位置
    keep_symbols: dict[int, str] = {}
    keep_positions: dict[int, np.ndarray] = {}
    for i, a in enumerate(struct.atoms):
        if i in drop_to_keep:
            continue
        keep_symbols[i] = a.symbol
        keep_positions[i] = np.array(a.position, dtype=np.float64)

    for u, v in weld_pairs:
        sym_u = struct.atoms[u].symbol
        sym_v = struct.atoms[v].symbol
        if sym_u == "H" and sym_v != "H":
            keep_symbols[u] = sym_v
        else:
            keep_symbols[u] = sym_u
        if snap_positions and u in snap_positions:
            keep_positions[u] = np.asarray(snap_positions[u], dtype=np.float64)
        else:
            pu = np.array(struct.atoms[u].position, dtype=np.float64)
            pv = np.array(struct.atoms[v].position, dtype=np.float64)
            keep_positions[u] = 0.5 * (pu + pv)

    # 压缩旧下标 -> 新下标
    old_to_new: dict[int, int] = {}
    new_atoms: list[Atom] = []
    for old_i in range(n_old):
        if old_i in drop_to_keep:
            continue
        new_i = len(new_atoms)
        old_to_new[old_i] = new_i
        pos = keep_positions[old_i]
        new_atoms.append(Atom(keep_symbols[old_i], float(pos[0]), float(pos[1]), float(pos[2])))
    for v, u in drop_to_keep.items():
        old_to_new[v] = old_to_new[u]

    merged = Structure(new_atoms)
    # 合并去重化学键
    edge_orders: dict[tuple[int, int], int] = {}
    for b in orig_bonds:
        ni = old_to_new[b.i]
        nj = old_to_new[b.j]
        if ni == nj:
            continue
        key = (ni, nj) if ni < nj else (nj, ni)
        if key in edge_orders:
            edge_orders[key] = _merge_order(edge_orders[key], b.order)
        else:
            edge_orders[key] = int(b.order)

    # 先抑制合并后跨片段的意外近距误成键，再写入全部显式化学键
    for key, order in edge_orders.items():
        merged.add_bond(key[0], key[1], order)
    for b in merged.bonds():
        key = (b.i, b.j) if b.i < b.j else (b.j, b.i)
        if key not in edge_orders:
            merged.remove_bond(b.i, b.j)

    # 迁移空键引导（焊合位点清除旧空键）
    welded_new = sorted({old_to_new[u] for u, _ in weld_pairs})
    welded_set = set(welded_new)
    for ai, uv, order in struct.bond_sites:
        nai = old_to_new.get(ai)
        if nai is not None and nai not in welded_set:
            merged.add_open_valences(nai, [uv], order)

    # 重映射原子群（drop 原子并入 keep 原子）
    merged.atom_groups = remap_atom_groups(struct.atom_groups, old_to_new, n_new=merged.n_atoms)

    # 清理焊合位点多余或空间冲突的端基氢
    adj = _adjacency(merged)
    excess_h: set[int] = set()
    for w_idx in welded_new:
        sym = merged.atoms[w_idx].symbol
        nbs = adj.get(w_idx, [])
        heavy_val = sum(_bond_order_weight(o) for nb, o in nbs if merged.atoms[nb].symbol != "H")
        term_h = [
            nb for nb, _ in nbs
            if merged.atoms[nb].symbol == "H"
            and nb not in welded_set
            and len(adj.get(nb, ())) == 1
        ]
        if not term_h:
            continue

        # 1) 先移除与任意其它重原子发生严重空间冲突 (< 0.65 Å) 的端基氢
        remaining_h = []
        for h_i in term_h:
            clashed = False
            for k in range(merged.n_atoms):
                if k == h_i or k == w_idx or merged.atoms[k].symbol == "H":
                    continue
                if merged.distance(h_i, k) < 0.65:
                    clashed = True
                    break
            if clashed:
                excess_h.add(h_i)
            else:
                remaining_h.append(h_i)

        # 2) 再按最大共价价态裁剪超价氢（例如苯并环桥头 C 3×1.5=4.5 -> 0 H；螺环 C 4×1=4 -> 0 H）
        max_val = _max_valence_for_cleanup(sym, heavy_val)
        if max_val > 0.0:
            allowed_h = max(0, int(math.floor(max_val - heavy_val + 1e-6)))
            if len(remaining_h) > allowed_h:
                def _min_other_dist(h_i: int) -> tuple[float, int]:
                    md = float("inf")
                    for k in range(merged.n_atoms):
                        if k == h_i or k == w_idx or k in excess_h:
                            continue
                        d = merged.distance(h_i, k)
                        if d < md:
                            md = d
                    return (round(md, 4), -h_i)

                ranked = sorted(remaining_h, key=_min_other_dist)
                excess_h.update(ranked[:len(remaining_h) - allowed_h])

    # 按降序删除冲突氢，同时更新 welded_new 下标与 atom_groups
    removed_h_count = len(excess_h)
    for h_i in sorted(excess_h, reverse=True):
        merged.remove_atom(h_i)
        welded_new = [w - (w > h_i) for w in welded_new if w != h_i]

    return merged, sorted(set(welded_new)), removed_h_count


def fuse_or_merge_selection(
    struct: Structure,
    selected: Iterable[int],
    overlap_tol: float = 0.85,
) -> tuple[Structure, list[int], str]:
    """融合 / 并环合并（单步可撤销纯逻辑实现）。

    支持三类场景：
    1. 空间重叠自动焊合：选区内跨孤立片段距离 ≤ ``overlap_tol``（默认 0.85 Å）的原子对一一焊合；
    2. 4 原子拓扑对齐并环：跨两孤立片段各选 1 对成键原子（共 4 原子），自动刚体对齐且两环朝外侧展开不折叠；
    3. 2 原子单点融合（螺环）：跨两孤立片段各选 1 个原子，外向对齐并搜寻无冲突滚转角后单点融合。
    """
    work = struct.copy()
    n = work.n_atoms
    # 保留用户选择顺序并去重
    sel: list[int] = []
    seen_sel: set[int] = set()
    for raw in selected:
        idx = int(raw)
        if 0 <= idx < n and idx not in seen_sel:
            seen_sel.add(idx)
            sel.append(idx)

    if len(sel) < 2:
        raise ValueError("请至少跨两个孤立片段选中 2 个原子后再执行融合 / 并环合并。")

    bonds = work.bonds()
    comps = _connected_components(work, bonds)
    atom_comp: dict[int, int] = {}
    for cid, comp in enumerate(comps):
        for i in comp:
            atom_comp[i] = cid

    sel_comps = {atom_comp[i] for i in sel}
    if len(sel_comps) < 2:
        raise ValueError("所选原子位于同一连通片段内，无法跨片段融合或并环合并。")

    # ── 场景 A：空间重叠自动焊合（≤ overlap_tol）──
    cand_pairs: list[tuple[float, int, int]] = []
    for idx_a in range(len(sel)):
        u = sel[idx_a]
        cu = atom_comp[u]
        for idx_b in range(idx_a + 1, len(sel)):
            v = sel[idx_b]
            if atom_comp[v] == cu:
                continue
            d = work.distance(u, v)
            if d <= float(overlap_tol):
                cand_pairs.append((d, u, v))
    cand_pairs.sort(key=lambda t: t[0])

    matched_pairs: list[tuple[int, int]] = []
    used: set[int] = set()
    for _, u, v in cand_pairs:
        if u in used or v in used:
            continue
        matched_pairs.append((u, v))
        used.add(u)
        used.add(v)

    if matched_pairs:
        merged, welded_ids, rm_h = _weld_pairs_and_clean(work, matched_pairs, orig_bonds=bonds)
        h_tip = f"，已自动清理 {rm_h} 个冲突氢" if rm_h else ""
        return merged, welded_ids, f"空间重叠焊合 {len(matched_pairs)} 对原子{h_tip}"

    # ── 场景 B：4 原子拓扑对齐并环（两片段各 1 对成键原子）──
    if len(sel) == 4:
        by_comp: dict[int, list[int]] = {}
        for i in sel:
            by_comp.setdefault(atom_comp[i], []).append(i)
        if len(by_comp) == 2 and all(len(v) == 2 for v in by_comp.values()):
            comp_ids = list(by_comp.keys())
            ca, cb = comp_ids[0], comp_ids[1]
            a1, a2 = by_comp[ca]
            b1, b2 = by_comp[cb]
            if work.bond_order(a1, a2) <= 0 or work.bond_order(b1, b2) <= 0:
                raise ValueError("并环合并要求两个片段内选中的原子对均已成键。")

            frag_a = comps[ca]
            frag_b = comps[cb]

            pa1 = np.array(work.atoms[a1].position, dtype=np.float64)
            pa2 = np.array(work.atoms[a2].position, dtype=np.float64)
            pb1 = np.array(work.atoms[b1].position, dtype=np.float64)
            pb2 = np.array(work.atoms[b2].position, dtype=np.float64)

            e_a = _unit_vec(pa2 - pa1)
            e_b = _unit_vec(pb2 - pb1)
            if e_a is None or e_b is None:
                raise ValueError("选中成键原子坐标重合，无法计算并环对齐方向。")

            mid_a = 0.5 * (pa1 + pa2)
            mid_b = 0.5 * (pb1 + pb2)

            def _outward_perp(frag_ids: list[int], skip: set[int], mid: np.ndarray, axis: np.ndarray) -> np.ndarray:
                heavy_rest = [
                    i for i in frag_ids
                    if i not in skip and work.atoms[i].symbol != "H"
                ]
                pool = heavy_rest or [i for i in frag_ids if i not in skip] or frag_ids
                cent = np.mean([work.atoms[i].position for i in pool], axis=0)
                d_vec = cent - mid
                d_perp = d_vec - float(np.dot(d_vec, axis)) * axis
                u = _unit_vec(d_perp)
                return u if u is not None else _any_perp(axis)

            y_a = _outward_perp(frag_a, {a1, a2}, mid_a, e_a)
            z_a = np.cross(e_a, y_a)
            y_b = _outward_perp(frag_b, {b1, b2}, mid_b, e_b)
            z_b = np.cross(e_b, y_b)

            # 目标右手正交架将片段 B 的质心方向 y_b 对齐至 -y_a（严格外翻不折叠，det(R)=+1 无手性反演）
            frame_b = np.column_stack((e_b, y_b, z_b))
            frame_target = np.column_stack((e_a, -y_a, -z_a))
            rot = frame_target @ frame_b.T
            shift = mid_a - mid_b
            _transform_fragment(work, frag_b, rot, mid_b, shift)

            # 精确贴合桥头对坐标（按 a1/a2 键长保持片段 A 骨架几何稳定；严格沿用变换前原始拓扑 orig_bonds）
            merged, welded_ids, rm_h = _weld_pairs_and_clean(
                work,
                [(a1, b1), (a2, b2)],
                orig_bonds=bonds,
                snap_positions={a1: pa1, a2: pa2},
            )
            h_tip = f"，已自动清理 {rm_h} 个多余氢" if rm_h else ""
            return merged, welded_ids, f"并环合并完成{h_tip}"

    # ── 场景 C：2 原子单点融合（螺环）──
    if len(sel) == 2:
        a1, b1 = sel[0], sel[1]
        ca, cb = atom_comp[a1], atom_comp[b1]
        frag_a = comps[ca]
        frag_b = comps[cb]
        adj = _adjacency(work, bonds)

        pa = np.array(work.atoms[a1].position, dtype=np.float64)
        pb = np.array(work.atoms[b1].position, dtype=np.float64)

        def _heavy_neighbor_dir(center: int, frag_ids: list[int]) -> np.ndarray:
            p0 = np.array(work.atoms[center].position, dtype=np.float64)
            heavy_nbs = [nb for nb, _ in adj.get(center, ()) if work.atoms[nb].symbol != "H"]
            if heavy_nbs:
                vecs = [
                    u for u in (_unit_vec(np.array(work.atoms[nb].position) - p0) for nb in heavy_nbs)
                    if u is not None
                ]
                if vecs:
                    avg = _unit_vec(np.sum(vecs, axis=0))
                    if avg is not None:
                        return avg
            rest = [i for i in frag_ids if i != center and work.atoms[i].symbol != "H"]
            pool = rest or [i for i in frag_ids if i != center]
            if pool:
                cent = np.mean([work.atoms[i].position for i in pool], axis=0)
                u = _unit_vec(cent - p0)
                if u is not None:
                    return u
            return np.array([1.0, 0.0, 0.0], dtype=np.float64)

        dir_a_in = _heavy_neighbor_dir(a1, frag_a)
        dir_a_out = -dir_a_in
        dir_b_in = _heavy_neighbor_dir(b1, frag_b)

        rot_base = _align_vector_proper(dir_b_in, dir_a_out)

        # 绕外向轴枚举 24 个滚转角，最大化两片段非焊合重原子最小间距（自动形成正交无冲突螺环）
        heavy_a = [
            np.array(work.atoms[i].position, dtype=np.float64)
            for i in frag_a if i != a1 and work.atoms[i].symbol != "H"
        ]
        heavy_b_rel = [
            np.array(work.atoms[i].position, dtype=np.float64) - pb
            for i in frag_b if i != b1 and work.atoms[i].symbol != "H"
        ]
        best_rot = rot_base
        if heavy_a and heavy_b_rel:
            pts_a = np.asarray(heavy_a, dtype=np.float64)
            rel_b = np.asarray(heavy_b_rel, dtype=np.float64)
            best_min_d = -1.0
            for step in range(24):
                ang = 2.0 * math.pi * step / 24.0
                cand_rot = _rodrigues(dir_a_out, ang) @ rot_base
                pts_b = (rel_b @ cand_rot.T) + pa
                diff = pts_a[:, None, :] - pts_b[None, :, :]
                min_d = float(np.sqrt(np.min(np.sum(diff * diff, axis=2))))
                if min_d > best_min_d:
                    best_min_d = min_d
                    best_rot = cand_rot

        _transform_fragment(work, frag_b, best_rot, pb, pa - pb)
        merged, welded_ids, rm_h = _weld_pairs_and_clean(
            work,
            [(a1, b1)],
            orig_bonds=bonds,
            snap_positions={a1: pa},
        )
        h_tip = f"，已自动清理 {rm_h} 个冲突氢" if rm_h else ""
        return merged, welded_ids, f"单点融合（螺环）完成{h_tip}"

    raise ValueError(
        "未检测到空间重叠原子对（≤ 0.85 Å），请跨两个孤立片段选中 2 个原子（螺环融合）"
        "或各选 1 对成键原子共 4 个原子（并环合并）。"
    )
