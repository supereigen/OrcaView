# -*- coding: utf-8 -*-
"""structure_editor.model —— 结构模型（纯 Python，无第三方依赖）。

职责（元素数据单一来源 core/elements.py，任务书 3.3 允许 modules→core）：
- 原子集合 + 键检测（共价半径距离判据）
- 键长 / 键角 / 二面角测量
- 分子修改：增删原子、改元素、移动原子、整体平移
- 序列化：JSON 合同（schema_version=1）与 .xyz 文本

这是整个 structure_editor 里唯一必须 100% 正确、可测的部分；
渲染与交互（viewer.py）只是它的投影。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

from core.elements import ELEMENTS as _EL, UNKNOWN as _EL_UNKNOWN

SCHEMA_VERSION = 1

# ── 元素数据唯一来源：core/elements.py（任务书 3.3 允许 modules→core）──
_COVALENT_RADII = {sym: info["rcov"] for sym, info in _EL.items()}
_CPK_COLORS = {sym: info["color"] for sym, info in _EL.items()}
_UNKNOWN_RADIUS = _EL_UNKNOWN["rcov"]
_DEFAULT_COLOR = _EL_UNKNOWN["color"]

# 元素符号集合（大小写规范后的），供解析器判别 token 是否为元素
ELEMENT_SYMBOLS = frozenset(_COVALENT_RADII) | frozenset(_CPK_COLORS)


def covalent_radius(symbol: str) -> float:
    """元素共价半径（Å）；未知元素给兜底值。"""
    return _COVALENT_RADII.get(_norm_sym(symbol), _UNKNOWN_RADIUS)


def color(symbol: str) -> tuple[int, int, int]:
    """元素 CPK 颜色 (r, g, b) 0-255；未知给灰。"""
    return _CPK_COLORS.get(_norm_sym(symbol), _DEFAULT_COLOR)


def _norm_sym(symbol: str) -> str:
    return symbol.strip().capitalize()


# ── 向量小工具 ────────────────────────────────────────────────────────
def _sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _norm(a) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _norm(a)
    if n == 0:
        raise ValueError("zero-length vector")
    return (a[0] / n, a[1] / n, a[2] / n)


@dataclass
class Atom:
    """一个原子：元素符号 + 笛卡尔坐标（Å）。"""
    symbol: str
    x: float
    y: float
    z: float
    center: object | None = None

    def __post_init__(self):
        # A deep-copied undo snapshot keeps this token. A newly constructed
        # atom (including paste/merge) gets its own token. Never serialize it.
        from core.display_style import key
        self._display_uid = key()

    @property
    def position(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)


@dataclass
class Bond:
    """一根化学键：两端原子下标、键级估算（支持 0.5 半键及自定义浮点键级）、实测键长。"""
    i: int
    j: int
    order: int | float
    length: float


def _normalize_bond_order(order: int | float) -> int | float:
    val = float(order)
    if not math.isfinite(val):
        return 0
    if abs(val - 15.0) < 1e-6:
        return 15
    q = round(val, 3)
    if q <= 0.0:
        return 0
    rounded = int(round(q))
    if abs(q - rounded) < 1e-6:
        return rounded
    return q


class Structure:
    """原子集合 + 其上的几何操作与修改操作。"""

    def __init__(self, atoms: list[Atom] | None = None):
        self.atoms: list[Atom] = list(atoms) if atoms else []
        self.atom_groups: dict[str, dict] = {}
        # 显式键级覆盖：{(i,j): order}；order=0 表示"断键"，支持 0.5 半键与自定义浮点键级。
        self._bond_overrides: dict[tuple[int, int], int | float] = {}
        # GaussView 风格未连接自由价“空键”：[(atom_idx, (ux, uy, uz)), ...]
        # 仅用于三维构建引导与可视化，绝不作为假原子写入 .xyz / .inp。
        self.bond_sites: list[tuple[int, tuple[float, float, float], int]] = []

    @property
    def open_valences(self):
        """兼容仅需坐标的绘制、命中测试及已有调用方。"""
        return [(idx, direction) for idx, direction, order in self.bond_sites]

    def add_open_valences(self, atom_idx: int, directions, order: int = 1) -> None:
        """给原子 atom_idx 添加一组未连接自由价空键单位方向向量。"""
        self._check(atom_idx)
        idx = atom_idx % self.n_atoms
        for d in directions:
            u = _unit((float(d[0]), float(d[1]), float(d[2])))
            # 避免重复叠在同一方向上
            if any(ai == idx and _dot(uv, u) > 0.94 for ai, uv, _ in self.bond_sites):
                continue
            self.bond_sites.append((idx, u, order))

    def remove_open_valence(self, ov_index: int) -> tuple[int, tuple[float, float, float]]:
        return self.bond_sites.pop(ov_index)[:2]

    def clear_open_valences(self, atom_idx: int | None = None) -> None:
        if atom_idx is None:
            self.bond_sites.clear()
        else:
            idx = atom_idx % self.n_atoms if self.n_atoms else atom_idx
            self.bond_sites = [site for site in self.bond_sites if site[0] != idx]

    def open_valence_endpoint(self, ov_index: int, length: float = 0.92) -> tuple[float, float, float]:
        ai, (ux, uy, uz) = self.open_valences[ov_index]
        a = self.atoms[ai]
        return (a.x + ux * length, a.y + uy * length, a.z + uz * length)

    # ── 基本信息 ──────────────────────────────────────────────────────
    @property
    def n_atoms(self) -> int:
        return len(self.atoms)

    def symbol(self, i: int) -> str:
        return self.atoms[i].symbol

    # ── 键检测 ────────────────────────────────────────────────────────
    def bonds(self, scale: float = 1.2, min_length: float = 0.4) -> list[Bond]:
        """有效键列表 = 距离判据 + 显式覆盖。

        - 距离判据：min_length <= d <= scale*(r_i + r_j)
        - 显式覆盖：add_bond(order>0) 强制成键（即使距离远）；remove_bond(0) 强制断键
        """
        n = self.n_atoms
        pairs: set[tuple[int, int]] = set()
        # A cell spans the maximum possible cutoff. Only 26 adjacent cells
        # and the cell itself can contribute to the next atom's neighbours.
        from itertools import product
        from math import floor
        radii = [covalent_radius(a.symbol) for a in self.atoms]
        width = max(1e-6, 2 * scale * max(radii, default=0))
        bins = {}
        offsets = tuple(product((-1, 0, 1), repeat=3))
        for j, atom in enumerate(self.atoms):
            x, y, z = (floor(v / width) for v in atom.position)
            for dx, dy, dz in offsets:
                for i in bins.get((x+dx, y+dy, z+dz), ()):
                    if min_length <= self.distance(i, j) <= scale * (radii[i] + radii[j]):
                        pairs.add((i, j))
            bins.setdefault((x, y, z), []).append(j)
        for k, order in self._bond_overrides.items():
            if order > 0:
                pairs.add(k)
            else:
                pairs.discard(k)
        sorted_pairs = sorted(pairs)
        # 结合距离 + 配位数/杂化属性 + 平面芳香环统一推断默认键级，显式覆盖优先
        perceived: list[float] = []
        if sorted_pairs:
            from vendor.orcaview.bonds import perceive_bond_orders
            import numpy as np
            syms = [a.symbol for a in self.atoms]
            coords = np.array([[a.x, a.y, a.z] for a in self.atoms], dtype=np.float64)
            perceived = perceive_bond_orders(syms, coords, sorted_pairs)

        out: list[Bond] = []
        for idx_p, (i, j) in enumerate(sorted_pairs):
            k = self._key(i, j)
            if k in self._bond_overrides:
                order = self._bond_overrides[k]
            else:
                po = perceived[idx_p]
                order = 15 if 1.4 <= po < 1.9 else int(round(po))
            out.append(Bond(i, j, order, self.distance(i, j)))
        return out

    def _bond_order(self, i: int, j: int, d: float) -> int:
        """按键长与共价半径和之比粗估单根键键级（兜底用；全图请用 bonds()）。"""
        total = covalent_radius(self.atoms[i].symbol) + covalent_radius(self.atoms[j].symbol)
        ratio = d / total if total else 2.0
        if ratio <= 0.84:
            return 3
        if ratio <= 0.935:
            return 2
        return 1

    # ── 显式键（编辑器：加键/断键/改键级）────────────────────────────
    def _key(self, i: int, j: int) -> tuple[int, int]:
        return (i, j) if i < j else (j, i)

    def bond_order(self, i: int, j: int) -> int | float:
        """Return the displayed bond order, or zero if the atoms are disconnected."""
        key = self._key(i, j)
        if key in self._bond_overrides:
            return self._bond_overrides[key]
        return next((bond.order for bond in self.bonds() if (bond.i, bond.j) == key), 0)

    def bond_overrides(self):
        return [(i, j, order) for (i, j), order in self._bond_overrides.items()]

    def add_bond(self, i: int, j: int, order: int | float = 1) -> None:
        """强制成键（支持 0.5 半键、1/2/3/15 及自定义正实数键级）。"""
        self._check(i)
        self._check(j)
        norm = _normalize_bond_order(order)
        self._bond_overrides[self._key(i, j)] = norm if norm > 0 else 1

    def remove_bond(self, i: int, j: int) -> None:
        """强制断键（原子保留）。"""
        self._check(i)
        self._check(j)
        self._bond_overrides[self._key(i, j)] = 0

    def set_bond_order(self, i: int, j: int, order: int | float) -> None:
        """设键级；order<=0 等同断键，支持 0.5 等浮点自定义键级。"""
        if float(order) <= 1e-6:
            self.remove_bond(i, j)
        else:
            self.add_bond(i, j, order)

    def clear_bond_overrides(self) -> None:
        self._bond_overrides.clear()

    def _adjacency(self):
        # Coordinates are also mutable through Atom. Never rely on edit counters.
        key = (tuple((a.symbol, a.x, a.y, a.z) for a in self.atoms),
               tuple(self._bond_overrides.items()))
        if getattr(self, "_adj_key", None) != key:
            adj = {i: [] for i in range(self.n_atoms)}
            for bond in self.bonds():
                adj[bond.i].append(bond.j)
                adj[bond.j].append(bond.i)
            self._adj_key, self._adj = key, adj
        return self._adj

    def neighbors(self, i: int) -> list[int]:
        """原子 i 的成键邻居下标（按有效键）。"""
        return list(self._adjacency().get(i, ()))

    def copy(self) -> "Structure":
        """深拷贝（撤销/重做用快照）。"""
        from copy import deepcopy
        return deepcopy(self)

    def merge(self, other: "Structure", offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
              *, infer_cross_bonds: bool = True) -> list[int]:
        """把 other 的全部原子（加偏移）、键与未连接空键并入 self；返回新增原子下标列表（片段插入用）。"""
        from copy import deepcopy
        base = self.n_atoms
        if hasattr(other, "input_metadata") or any(a.center is not None for a in other.atoms):
            self.input_metadata=getattr(self,"input_metadata",{})
        for a in other.atoms:
            self.atoms.append(Atom(a.symbol, a.x + offset[0], a.y + offset[1], a.z + offset[2],deepcopy(a.center)))
        for b in other.bonds():
            self.add_bond(base + b.i, base + b.j, b.order)
        for i, j, order in other.bond_overrides():
            if order == 0:
                self.remove_bond(base + i, base + j)
        for ai, uv, order in other.bond_sites:
            self.bond_sites.append((base + ai, uv, order))
        if not infer_cross_bonds:
            radii = [covalent_radius(atom.symbol) for atom in self.atoms]
            for i in range(base):
                for j in range(base, self.n_atoms):
                    rsum = radii[i] + radii[j]
                    cutoff = max(1.2 * rsum, rsum + 0.50)
                    if 0.4 <= self.distance(i, j) <= cutoff:
                        self.remove_bond(i, j)
        return list(range(base, self.n_atoms))

    def substructure(self, indices: list[int]) -> "Structure":
        """抽取选中原子组成的子结构（键自动重编号，只保留两端都在 indices 内的键）。"""
        from copy import deepcopy
        sel = sorted(set(indices))
        remap = {old: new for new, old in enumerate(sel)}
        atoms = [Atom(self.atoms[i].symbol, self.atoms[i].x,
                      self.atoms[i].y, self.atoms[i].z, deepcopy(self.atoms[i].center)) for i in sel]
        s = Structure(atoms)
        for b in self.bonds():
            if b.i in remap and b.j in remap:
                s.add_bond(remap[b.i], remap[b.j], b.order)
        for i,j,order in self.bond_overrides():
            if i in remap and j in remap:
                s.set_bond_order(remap[i],remap[j],order)
        if hasattr(self,"input_metadata"):
            from core.orca_coordinates import editor_metadata
            s.input_metadata={}
            s.input_metadata=editor_metadata(s,{})
        s.bond_sites = [(remap[idx], direction, order) for idx, direction, order in self.bond_sites if idx in remap]
        return s

    def connected_atoms(self, seeds: list[int]) -> list[int]:
        """返回种子原子所处各连通分子的全部原子下标。"""
        if not seeds:
            return []
        neighbors = [[] for _ in self.atoms]
        for bond in self.bonds():
            neighbors[bond.i].append(bond.j)
            neighbors[bond.j].append(bond.i)
        seen = set(seeds)
        pending = list(seen)
        while pending:
            for idx in neighbors[pending.pop()]:
                if idx not in seen:
                    seen.add(idx)
                    pending.append(idx)
        return sorted(seen)

    def subtree(self, root: int, exclude: int) -> set[int]:
        """从 root 出发、不经过 exclude 的连通原子集合（按有效键，二面角旋转用）。"""
        seen: set[int] = {root}
        stack = [root]
        adj = self._adjacency()
        while stack:
            i = stack.pop()
            for j in adj.get(i, ()):
                if j == exclude or j in seen:
                    continue
                seen.add(j)
                stack.append(j)
        return seen

    def branch_excluding(self, root: int, exclude: set[int] | tuple[int, ...] | list[int]) -> set[int]:
        """返回 root 及其不经由 exclude 连通的纯支链原子集合（自动防成环拖曳整环）。"""
        excl = set(exclude)
        excl.discard(root)
        result: set[int] = {root}
        adj = self._adjacency()
        for nb in adj.get(root, ()):
            if nb in excl or nb in result:
                continue
            comp: set[int] = {nb}
            stack = [nb]
            touches_excl = False
            while stack:
                u = stack.pop()
                for w in adj.get(u, ()):
                    if w == root:
                        continue
                    if w in excl:
                        touches_excl = True
                        continue
                    if w not in comp:
                        comp.add(w)
                        stack.append(w)
            if not touches_excl:
                result.update(comp)
        return result

    def _dihedral_side_atoms(self, end_atom: int, axis_near: int, axis_far: int,
                             other_end: int, mode: str) -> set[int]:
        """计算二面角一侧的待旋转原子集（支持 fixed / atom / group，完整涵盖轴原子同侧基团且成环安全）。"""
        if mode == "fixed":
            return set()
        if mode == "atom":
            return {end_atom}
        # mode == "group"
        near_nbs = self.neighbors(axis_near)
        if end_atom in near_nbs:
            # 若轴键 (axis_near, axis_far) 不在环中，旋转 axis_near 上背离 axis_far 的全部取代基团
            axis_side = self.branch_excluding(axis_near, {axis_far})
            if end_atom in axis_side:
                axis_side.discard(axis_near)
                return axis_side
        return self.branch_excluding(end_atom, {axis_near, axis_far, other_end})

    def rotate_dihedral(self, i: int, j: int, k: int, l: int, delta_deg: float,
                        rotate_group: bool = True, rotate_l_side: bool = True,
                        *, mode_i: str | None = None, mode_l: str | None = None) -> None:
        """绕 j–k 键轴旋转二面角 i–j–k–l，支持分别设置 1 号与 4 号原子的固定/移动原子/移动基团模式。

        - 仅传旧参数 ``rotate_group`` / ``rotate_l_side`` 时自动映射为对应单侧模式（100% 向后兼容）；
        - 1 号与 4 号同时可移动时，两端对称分担旋转量（-0.5Δ / +0.5Δ），使二面角精准变化 delta_deg。
        """
        if mode_i is None and mode_l is None:
            if rotate_l_side:
                mode_i = "fixed"
                mode_l = "group" if rotate_group else "atom"
            else:
                mode_i = "group" if rotate_group else "atom"
                mode_l = "fixed"
        else:
            mode_i = mode_i if mode_i in ("fixed", "atom", "group") else "fixed"
            mode_l = mode_l if mode_l in ("fixed", "atom", "group") else "fixed"

        move_i = (mode_i != "fixed")
        move_l = (mode_l != "fixed")
        if not move_i and not move_l:
            return

        axis_p = self.atoms[j].position
        axis_d = _unit(_sub(self.atoms[k].position, self.atoms[j].position))
        if _norm(axis_d) < 1e-9:
            return

        set_i = self._dihedral_side_atoms(i, j, k, l, mode_i) if move_i else set()
        set_l = self._dihedral_side_atoms(l, k, j, i, mode_l) if move_l else set()
        overlap = set_i & set_l
        if overlap:
            set_i -= overlap
            set_l -= overlap
            if move_i:
                set_i.add(i)
            if move_l:
                set_l.add(l)

        if move_i and move_l:
            ang_i = -0.5 * delta_deg
            ang_l = +0.5 * delta_deg
        elif move_l:
            ang_i = 0.0
            ang_l = +delta_deg
        else:
            ang_i = -delta_deg
            ang_l = 0.0

        if set_l and abs(ang_l) > 1e-12:
            self._rotate_points(set_l, axis_p, axis_d, ang_l)
        if set_i and abs(ang_i) > 1e-12:
            self._rotate_points(set_i, axis_p, axis_d, ang_i)

    def set_dihedral(self, i: int, j: int, k: int, l: int, target_deg: float,
                     *, mode_i: str = "fixed", mode_l: str = "group") -> None:
        """将二面角 i–j–k–l 精准设定为 target_deg（°），支持 1/4 号原子独立模式。"""
        # 绕 axis = unit(k - j) 右手正向旋转 l 侧会令本类的 IUPAC dihedral(i,j,k,l) 减小，故取反号
        delta = ((target_deg - self.dihedral(i, j, k, l) + 180.0) % 360.0) - 180.0
        self.rotate_dihedral(i, j, k, l, -delta, mode_i=mode_i, mode_l=mode_l)

    def _rotate_points(self, indices, axis_p, axis_d, delta_deg: float) -> None:
        """把 indices 里的原子（及附着其上的未连接空键方向）绕过 axis_p 的轴 axis_d 旋转 delta_deg。"""
        ang = math.radians(delta_deg)
        c, s = math.cos(ang), math.sin(ang)
        ux, uy, uz = axis_d
        idx_set = set(indices)
        for idx in idx_set:
            a = self.atoms[idx]
            v = (a.x - axis_p[0], a.y - axis_p[1], a.z - axis_p[2])
            dot = v[0] * ux + v[1] * uy + v[2] * uz
            cr = (uy * v[2] - uz * v[1], uz * v[0] - ux * v[2], ux * v[1] - uy * v[0])
            a.x = axis_p[0] + v[0] * c + cr[0] * s + ux * dot * (1 - c)
            a.y = axis_p[1] + v[1] * c + cr[1] * s + uy * dot * (1 - c)
            a.z = axis_p[2] + v[2] * c + cr[2] * s + uz * dot * (1 - c)
        if self.bond_sites:
            new_ov = []
            for ai, v, order in self.bond_sites:
                if ai in idx_set:
                    dot = v[0] * ux + v[1] * uy + v[2] * uz
                    cr = (uy * v[2] - uz * v[1], uz * v[0] - ux * v[2], ux * v[1] - uy * v[0])
                    rv = _unit((
                        v[0] * c + cr[0] * s + ux * dot * (1 - c),
                        v[1] * c + cr[1] * s + uy * dot * (1 - c),
                        v[2] * c + cr[2] * s + uz * dot * (1 - c),
                    ))
                    new_ov.append((ai, rv, order))
                else:
                    new_ov.append((ai, v, order))
            self.bond_sites = new_ov

    def set_distance(self, i: int, j: int, target: float,
                     move_group: bool = False,
                     *, mode_i: str | None = None, mode_j: str | None = None) -> None:
        """把 i–j 键长改为 target（Å），支持分别设置 1 号与 2 号原子为固定 / 移动原子 / 移动基团。"""
        if mode_i is None and mode_j is None:
            mode_i = "fixed"
            mode_j = "group" if move_group else "atom"
        else:
            mode_i = mode_i if mode_i in ("fixed", "atom", "group") else "fixed"
            mode_j = mode_j if mode_j in ("fixed", "atom", "group") else "fixed"

        move_i = (mode_i != "fixed")
        move_j = (mode_j != "fixed")
        if not move_i and not move_j:
            return

        delta = target - self.distance(i, j)
        u = _unit(_sub(self.atoms[j].position, self.atoms[i].position))
        if _norm(u) < 1e-9:
            u = (1.0, 0.0, 0.0)

        if move_i and move_j:
            shift_i = -0.5 * delta
            shift_j = +0.5 * delta
        elif move_j:
            shift_i = 0.0
            shift_j = +delta
        else:
            shift_i = -delta
            shift_j = 0.0

        set_i = ({i} if mode_i == "atom" else self.branch_excluding(i, {j})) if move_i else set()
        set_j = ({j} if mode_j == "atom" else self.branch_excluding(j, {i})) if move_j else set()
        overlap = set_i & set_j
        if overlap:
            set_i -= overlap
            set_j -= overlap
            if move_i:
                set_i.add(i)
            if move_j:
                set_j.add(j)

        if set_i and abs(shift_i) > 1e-12:
            dx, dy, dz = u[0] * shift_i, u[1] * shift_i, u[2] * shift_i
            for idx in set_i:
                a = self.atoms[idx]
                a.x += dx
                a.y += dy
                a.z += dz
        if set_j and abs(shift_j) > 1e-12:
            dx, dy, dz = u[0] * shift_j, u[1] * shift_j, u[2] * shift_j
            for idx in set_j:
                a = self.atoms[idx]
                a.x += dx
                a.y += dy
                a.z += dz

    def set_angle(self, i: int, j: int, k: int, target: float,
                  move_group: bool = False,
                  *, mode_i: str | None = None, mode_j: str = "fixed",
                  mode_k: str | None = None) -> None:
        """把键角 ∠i–j–k 改为 target（°），支持分别设置 1/2/3 号原子为固定 / 移动原子 / 移动基团。

        - 1 号和/或 3 号可移动时绕支点 2 旋转（两端皆可移动时对称分担 ±0.5Δθ）；
        - 1 号与 3 号皆固定而 2 号可移动时，沿角平分线平移顶点 2（及其非环支链基团）精准达到 target。
        """
        if mode_i is None and mode_k is None:
            mode_i = "fixed"
            mode_k = "group" if move_group else "atom"
        else:
            mode_i = mode_i if mode_i in ("fixed", "atom", "group") else "fixed"
            mode_k = mode_k if mode_k in ("fixed", "atom", "group") else "fixed"
        mode_j = mode_j if mode_j in ("fixed", "atom", "group") else "fixed"

        move_i = (mode_i != "fixed")
        move_j = (mode_j != "fixed")
        move_k = (mode_k != "fixed")
        if not move_i and not move_j and not move_k:
            return

        target_c = max(0.5, min(179.5, float(target)))
        p_i = self.atoms[i].position
        p_j = self.atoms[j].position
        p_k = self.atoms[k].position

        # 特殊情形：1 号与 3 号固定，仅 2 号顶点（或其支链基团）移动
        if not move_i and not move_k and move_j:
            v1 = _sub(p_i, p_j)
            v2 = _sub(p_k, p_j)
            u1 = _unit(v1)
            u2 = _unit(v2)
            # 从 1–3 线段指向顶点 2 的外向角平分方向
            bis = (-u1[0] - u2[0], -u1[1] - u2[1], -u1[2] - u2[2])
            if _norm(bis) < 1e-6:
                chord = _sub(p_k, p_i)
                helper = (0.0, 1.0, 0.0) if abs(_unit(chord)[1]) < 0.9 else (1.0, 0.0, 0.0)
                bis = _cross(chord, helper)
            ub = _unit(bis)
            if _norm(ub) < 1e-9:
                return

            def _ang_at(shift_s: float) -> float:
                qx = p_j[0] + ub[0] * shift_s
                qy = p_j[1] + ub[1] * shift_s
                qz = p_j[2] + ub[2] * shift_s
                a1 = (p_i[0] - qx, p_i[1] - qy, p_i[2] - qz)
                a2 = (p_k[0] - qx, p_k[1] - qy, p_k[2] - qz)
                n1, n2 = _norm(a1), _norm(a2)
                if n1 < 1e-12 or n2 < 1e-12:
                    return 180.0
                cos_v = max(-1.0, min(1.0, _dot(a1, a2) / (n1 * n2)))
                return math.degrees(math.acos(cos_v))

            # 投影到 1–3 弦上的垂足决定 s_min（此时角度逼近 180°）
            mid = ((p_i[0] + p_k[0]) * 0.5, (p_i[1] + p_k[1]) * 0.5, (p_i[2] + p_k[2]) * 0.5)
            s_chord = _dot(_sub(mid, p_j), ub)
            chord_len = max(0.1, _norm(_sub(p_k, p_i)))
            lo = s_chord + 1e-5
            hi = max(s_chord + chord_len * 2.0, 4.0)
            while _ang_at(hi) > target_c and hi < 1e4:
                hi *= 2.0
            for _ in range(48):
                m_s = 0.5 * (lo + hi)
                if _ang_at(m_s) > target_c:
                    lo = m_s
                else:
                    hi = m_s
            best_s = 0.5 * (lo + hi)
            set_j = {j} if mode_j == "atom" else self.branch_excluding(j, {i, k})
            dx, dy, dz = ub[0] * best_s, ub[1] * best_s, ub[2] * best_s
            for idx in set_j:
                a = self.atoms[idx]
                a.x += dx
                a.y += dy
                a.z += dz
            return

        delta = target_c - self.angle(i, j, k)
        v1 = _sub(p_i, p_j)
        v2 = _sub(p_k, p_j)
        axis = _cross(v1, v2)
        n = _norm(axis)
        if n < 1e-9:  # 三原子共线：取与 v1 正交的任意轴
            helper = (0.0, 0.0, 1.0) if abs(v1[0]) < 0.9 else (1.0, 0.0, 0.0)
            axis = _cross(v1, helper)
            n = _norm(axis)
            if n < 1e-9:
                return
        axis_d = (axis[0] / n, axis[1] / n, axis[2] / n)

        set_i = ({i} if mode_i == "atom" else self.branch_excluding(i, {j, k})) if move_i else set()
        set_k = ({k} if mode_k == "atom" else self.branch_excluding(k, {j, i})) if move_k else set()
        overlap = set_i & set_k
        if overlap:
            set_i -= overlap
            set_k -= overlap
            if move_i:
                set_i.add(i)
            if move_k:
                set_k.add(k)

        if move_i and move_k:
            self._rotate_points(set_i, p_j, axis_d, -0.5 * delta)
            self._rotate_points(set_k, p_j, axis_d, +0.5 * delta)
        elif move_k:
            self._rotate_points(set_k, p_j, axis_d, +delta)
        elif move_i:
            self._rotate_points(set_i, p_j, axis_d, -delta)

    # ── 几何测量 ──────────────────────────────────────────────────────
    def distance(self, i: int, j: int) -> float:
        a, b = self.atoms[i].position, self.atoms[j].position
        return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)

    def angle(self, i: int, j: int, k: int) -> float:
        """键角 ∠i-j-k，返回角度（°）。"""
        p0, p1, p2 = (self.atoms[x].position for x in (i, j, k))
        v1, v2 = _unit(_sub(p0, p1)), _unit(_sub(p2, p1))
        cosang = max(-1.0, min(1.0, _dot(v1, v2)))
        return math.degrees(math.acos(cosang))

    def dihedral(self, i: int, j: int, k: int, l: int) -> float:
        """二面角 i-j-k-l，返回角度（°），范围 [-180, 180]。"""
        p0, p1, p2, p3 = (self.atoms[x].position for x in (i, j, k, l))
        b1 = _sub(p1, p0)
        b2 = _sub(p2, p1)
        b3 = _sub(p3, p2)
        b2n = _unit(b2)
        n1 = _unit(_cross(b1, b2))
        n2 = _unit(_cross(b2, b3))
        m1 = _cross(n1, b2n)
        x = _dot(n1, n2)
        y = _dot(m1, n2)
        return math.degrees(math.atan2(y, x))

    # ── 分子修改（本模块的“修改”能力）────────────────────────────────
    def add_atom(self, symbol: str, x: float, y: float, z: float) -> int:
        """追加原子，返回其下标。"""
        self.atoms.append(Atom(_norm_sym(symbol), float(x), float(y), float(z)))
        return self.n_atoms - 1

    def remove_atom(self, index: int) -> Atom:
        """删除原子，返回被删的 Atom。"""
        self._check(index)
        index %= self.n_atoms
        self._bond_overrides = {
            (i - (i > index), j - (j > index)): order
            for (i, j), order in self._bond_overrides.items() if index not in (i, j)
        }
        if self.bond_sites:
            self.bond_sites = [
                (ai - (ai > index), uv, order)
                for ai, uv, order in self.bond_sites if ai != index
            ]
        for group in self.atom_groups.values():
            group["atoms"] = sorted(i - (i > index) for i in group["atoms"] if i != index)
        return self.atoms.pop(index)

    def set_element(self, index: int, symbol: str) -> None:
        """改元素（会改变后续键检测与配色）。"""
        self._check(index)
        from core.display_style import key
        if self.atoms[index].symbol != _norm_sym(symbol):
            self.atoms[index]._display_uid = key()
        self.atoms[index].symbol = _norm_sym(symbol)

    def set_position(self, index: int, x: float, y: float, z: float) -> None:
        self._check(index)
        a = self.atoms[index]
        a.x, a.y, a.z = float(x), float(y), float(z)

    def move_atom(self, index: int, dx: float, dy: float, dz: float) -> None:
        self._check(index)
        a = self.atoms[index]
        a.x += float(dx)
        a.y += float(dy)
        a.z += float(dz)

    def translate(self, dx: float, dy: float, dz: float) -> None:
        """整体平移（拖拽/居中场景）。"""
        for a in self.atoms:
            a.x += float(dx)
            a.y += float(dy)
            a.z += float(dz)

    def center(self) -> tuple[float, float, float]:
        """几何中心（用于把结构挪到原点附近）。"""
        n = self.n_atoms
        if n == 0:
            return (0.0, 0.0, 0.0)
        return (sum(a.x for a in self.atoms) / n,
                sum(a.y for a in self.atoms) / n,
                sum(a.z for a in self.atoms) / n)

    def _check(self, index: int) -> None:
        if not -self.n_atoms <= index < self.n_atoms:
            raise IndexError(f"atom index {index} out of range (n={self.n_atoms})")

    # ── 序列化 ────────────────────────────────────────────────────────
    def to_dict(self, include_bonds: bool = True) -> dict:
        """JSON 合同（schema_version=1）。渲染器只认这些字段。"""
        data = {
            "schema_version": SCHEMA_VERSION,
            "n_atoms": self.n_atoms,
            "atoms": [{"symbol": a.symbol, "x": a.x, "y": a.y, "z": a.z} for a in self.atoms],
        }
        if include_bonds:
            data["bonds"] = [{"i": b.i, "j": b.j, "order": b.order, "length": round(b.length, 6)}
                             for b in self.bonds()]
        return data

    def to_xyz(self, comment: str = "") -> str:
        """导出标准 .xyz 文本。"""
        lines = [str(self.n_atoms), comment or ""]
        for a in self.atoms:
            lines.append(f"{a.symbol:<2s} {a.x:>12.6f} {a.y:>12.6f} {a.z:>12.6f}")
        return "\n".join(lines) + "\n"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Structure {self.n_atoms} atoms>"
