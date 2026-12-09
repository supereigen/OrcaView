# -*- coding: utf-8 -*-
"""modules.structure_editor.smiles_3d —— SMILES 一键生成 3D 结构（预烘焙 → RDKit ETKDGv3 → 原生纯 Python+OV_UFF 兜底）。

设计目标：
1. 命中离线预烘焙目录时毫秒级返回；
2. 本机存在 RDKit 时优先复用现有 ETKDGv3 + MMFF/UFF 构象逻辑；
3. 精简打包版（不含 RDKit）无缝降级为纯 Python SMILES 解析器 + 3D 拓扑构象生成 + OV_UFF 力场弛豫，
   确保离网与单文件 EXE 均可稳定导入任意常见有机/配位 SMILES。
"""
from __future__ import annotations

import math
from collections import deque

import numpy as np

from . import forcefield, ring_library
from .chemistry import free_coordination_directions
from .model import Atom, Structure, covalent_radius

_ORGANIC_TWO_CHAR = frozenset({"Cl", "Br"})
_ORGANIC_ONE_CHAR = frozenset({"B", "C", "N", "O", "P", "S", "F", "I"})
_AROMATIC_CHARS = frozenset({"b", "c", "n", "o", "p", "s"})

_ORGANIC_VALENCES: dict[str, tuple[int, ...]] = {
    "B": (3,),
    "C": (4,),
    "N": (3, 5),
    "O": (2,),
    "P": (3, 5),
    "S": (2, 4, 6),
    "F": (1,),
    "Cl": (1,),
    "Br": (1,),
    "I": (1,),
}


def smiles_to_3d_structure(smiles: str) -> Structure:
    """将 SMILES 字符串转为 3D Structure（带显式氢与合理三维构象）。"""
    smi = (smiles or "").strip()
    if not smi:
        raise ValueError("请输入有效的 SMILES 字符串。")

    # 1) 优先命中 89 种离线预烘焙片段目录（零冷启动）
    try:
        ready = ring_library.get_ready_structure(smi)
        if ready is not None and ready.n_atoms > 0:
            return ready
    except ValueError:
        pass

    # 2) 有 RDKit 时优先复用现有 ETKDGv3 + MMFF/UFF 嵌入流程
    try:
        return ring_library._embed_smiles(smi)
    except ImportError:
        pass

    # 3) 精简 EXE（无 RDKit）纯 Python SMILES 解析 + 3D 拓扑构象 + OV_UFF 弛豫
    return _smiles_to_3d_native(smi)


# ── 纯 Python SMILES 解析器 ──────────────────────────────────────────

def _parse_bracket_atom(token: str) -> tuple[str, bool, int, int]:
    """解析方括号原子 [isotope? symbol chiral? H-count? charge? :class?] -> (symbol, aromatic, explicit_h, charge)."""
    s = token.strip()
    if not s:
        raise ValueError("方括号原子为空。")
    # 剥离原子映射号 :123
    if ":" in s:
        s = s.split(":", 1)[0]
    i = 0
    n = len(s)
    # 跳过同位素数字
    while i < n and s[i].isdigit():
        i += 1
    if i >= n:
        raise ValueError(f"无法解析方括号原子：[{token}]")

    # 元素符号
    aromatic = False
    if s[i].islower():
        if i + 1 < n and s[i:i + 2] in ("se", "as"):
            sym = s[i:i + 2].capitalize()
            aromatic = True
            i += 2
        elif s[i] in _AROMATIC_CHARS:
            sym = s[i].upper()
            aromatic = True
            i += 1
        else:
            raise ValueError(f"不支持的芳香原子：[{token}]")
    elif s[i].isupper():
        if i + 1 < n and s[i + 1].islower():
            sym = s[i:i + 2]
            i += 2
        else:
            sym = s[i]
            i += 1
    else:
        raise ValueError(f"无法解析原子符号：[{token}]")

    # 精简无 RDKit 环境暂不保真四面体手性标记，显式报错而非静默丢失立体构型
    if i < n and s[i] == "@":
        raise ValueError("当前精简运行环境未包含 RDKit，暂不支持含立体化学标记（@ / @@）的 SMILES，请移除立体符号后导入。")

    # 显式氢计数 H / H2 / H3
    explicit_h = 0
    if i < n and s[i] == "H":
        i += 1
        h_start = i
        while i < n and s[i].isdigit():
            i += 1
        explicit_h = int(s[h_start:i]) if i > h_start else 1

    # 形式电荷 + / - / +2 / -- 等
    charge = 0
    if i < n and s[i] in "+-":
        sign = 1 if s[i] == "+" else -1
        c_ch = s[i]
        i += 1
        if i < n and s[i].isdigit():
            d_start = i
            while i < n and s[i].isdigit():
                i += 1
            charge = sign * int(s[d_start:i])
        else:
            cnt = 1
            while i < n and s[i] == c_ch:
                cnt += 1
                i += 1
            charge = sign * cnt

    if i != n:
        raise ValueError(f"方括号原子包含无法识别的后缀：[{token}]")
    return sym, aromatic, explicit_h, charge


def _parse_smiles_native(smi: str):
    """解析 SMILES 字符串为 (atoms_info, bonds)，返回规范分子图。"""
    atoms: list[dict] = []
    bonds: list[tuple[int, int, int]] = []
    bond_seen: dict[tuple[int, int], int] = {}

    def _add_bond(u: int, v: int, explicit_order: int | None) -> None:
        if u == v:
            raise ValueError("SMILES 包含指向自身的无效成键。")
        key = (u, v) if u < v else (v, u)
        if explicit_order is not None:
            order = explicit_order
        elif atoms[u]["aromatic"] and atoms[v]["aromatic"]:
            order = 15
        else:
            order = 1
        if key in bond_seen:
            raise ValueError("SMILES 包含重复定义的环闭合或重键。")
        bond_seen[key] = order
        bonds.append((u, v, order))

    stack: list[int | None] = []
    ring_open: dict[int, tuple[int, int | None]] = {}
    prev: int | None = None
    pending_bond: int | None = None

    bond_map = {"-": 1, "=": 2, "#": 3, ":": 15}

    i = 0
    n = len(smi)
    while i < n:
        ch = smi[i]
        if ch.isspace():
            i += 1
            continue
        if ch in ("/", "\\"):
            raise ValueError("当前精简运行环境未包含 RDKit，暂不支持含顺反立体标记（/ \\）的 SMILES，请移除立体符号后导入。")
        if ch == ".":
            if pending_bond is not None:
                raise ValueError("SMILES 组分分隔符前存在未连接的键符号。")
            prev = None
            pending_bond = None
            i += 1
            continue
        if ch == "(":
            if prev is None:
                raise ValueError("SMILES 分支括号位置无效。")
            if pending_bond is not None:
                raise ValueError("SMILES 分支括号前存在悬空的键符号。")
            stack.append(prev)
            i += 1
            continue
        if ch == ")":
            if not stack:
                raise ValueError("SMILES 括号不匹配。")
            if pending_bond is not None:
                raise ValueError("SMILES 括号闭合前存在未连接的键符号。")
            prev = stack.pop()
            pending_bond = None
            i += 1
            continue
        if ch in bond_map:
            if pending_bond is not None:
                raise ValueError("SMILES 存在连续重复的键符号。")
            pending_bond = bond_map[ch]
            i += 1
            continue
        if ch.isdigit() or ch == "%":
            if prev is None:
                raise ValueError("SMILES 环闭合编号前缺少原子。")
            if ch == "%":
                if i + 2 >= n or not smi[i + 1:i + 3].isdigit():
                    raise ValueError("SMILES 环编号 %NN 格式无效。")
                rnum = int(smi[i + 1:i + 3])
                i += 3
            else:
                rnum = int(ch)
                i += 1
            if rnum in ring_open:
                start_atom, start_bond = ring_open.pop(rnum)
                if start_bond is not None and pending_bond is not None and start_bond != pending_bond:
                    raise ValueError(f"SMILES 环闭合 {rnum} 两端键级冲突。")
                order = pending_bond if pending_bond is not None else start_bond
                _add_bond(start_atom, prev, order)
            else:
                ring_open[rnum] = (prev, pending_bond)
            pending_bond = None
            continue

        # 原子令牌
        if ch == "[":
            end = smi.find("]", i + 1)
            if end < 0:
                raise ValueError("SMILES 方括号未闭合。")
            sym, aromatic, exp_h, charge = _parse_bracket_atom(smi[i + 1:end])
            info = {
                "symbol": sym,
                "aromatic": aromatic,
                "bracket": True,
                "explicit_h": exp_h,
                "charge": charge,
            }
            i = end + 1
        elif smi[i:i + 2] in _ORGANIC_TWO_CHAR:
            info = {
                "symbol": smi[i:i + 2],
                "aromatic": False,
                "bracket": False,
                "explicit_h": None,
                "charge": 0,
            }
            i += 2
        elif ch in _ORGANIC_ONE_CHAR:
            info = {
                "symbol": ch,
                "aromatic": False,
                "bracket": False,
                "explicit_h": None,
                "charge": 0,
            }
            i += 1
        elif ch in _AROMATIC_CHARS:
            info = {
                "symbol": ch.upper(),
                "aromatic": True,
                "bracket": False,
                "explicit_h": None,
                "charge": 0,
            }
            i += 1
        else:
            raise ValueError(f"SMILES 包含不支持的字符：{ch!r}")

        idx = len(atoms)
        atoms.append(info)
        if prev is not None:
            _add_bond(prev, idx, pending_bond)
        prev = idx
        pending_bond = None

    if pending_bond is not None:
        raise ValueError("SMILES 末尾存在未连接的键符号。")
    if stack:
        raise ValueError("SMILES 括号未闭合。")
    if ring_open:
        nums = ", ".join(str(k) for k in sorted(ring_open))
        raise ValueError(f"SMILES 存在未闭合的环编号：{nums}")
    if not atoms:
        raise ValueError("SMILES 未解析出任何原子。")
    return atoms, bonds


# ── 纯 Python 3D 坐标构建 + OV_UFF 优化 ──────────────────────────────

def _implicit_h_count(atom_info: dict, bond_orders: list[int]) -> int:
    if atom_info["bracket"]:
        return int(atom_info["explicit_h"] or 0)
    sym = atom_info["symbol"]
    val_sum = sum(1.5 if o == 15 else float(o) for o in bond_orders)
    if atom_info["aromatic"]:
        # 芳香碳默认总价 4（2 芳香键=3.0 -> 1 H）；芳香杂原子 N/O/S 无显式 [nH] 时不自动加 H
        if sym == "C":
            return max(0, int(math.floor(4.0 - val_sum + 1e-6)))
        if sym == "B":
            return max(0, int(math.floor(3.0 - val_sum + 1e-6)))
        return 0
    targets = _ORGANIC_VALENCES.get(sym)
    if not targets:
        return 0
    for tv in targets:
        if val_sum <= tv + 1e-6:
            return max(0, int(round(tv - val_sum)))
    return 0


def _detect_smallest_rings(n_atoms: int, adj: dict[int, list[tuple[int, int]]]) -> list[list[int]]:
    """通过 BFS 找每条环边对应的最短环（覆盖常见单环/稠环/桥环）。"""
    rings: list[list[int]] = []
    seen_sets: set[frozenset[int]] = set()
    edges = []
    for u, nbs in adj.items():
        for v, _ in nbs:
            if u < v:
                edges.append((u, v))
    for u, v in edges:
        # 去掉 (u, v) 后做 BFS 寻最短路径
        q = deque([(u, [u])])
        visited = {u}
        found: list[int] | None = None
        while q:
            cur, path = q.popleft()
            if len(path) > 10:
                continue
            for nb, _ in adj[cur]:
                if (cur == u and nb == v) or (cur == v and nb == u):
                    continue
                if nb == v:
                    found = path + [v]
                    break
                if nb not in visited:
                    visited.add(nb)
                    q.append((nb, path + [nb]))
            if found is not None:
                break
        if found is not None and len(found) >= 3:
            key = frozenset(found)
            if key not in seen_sets:
                seen_sets.add(key)
                rings.append(found)
    rings.sort(key=len)
    return rings


def _bond_length(s1: str, s2: str, order: int) -> float:
    base = covalent_radius(s1) + covalent_radius(s2)
    if order == 3:
        return max(1.05, base * 0.80)
    if order == 2:
        return max(1.15, base * 0.88)
    if order == 15:
        return max(1.25, base * 0.92)
    return max(0.96, base)


def _smiles_to_3d_native(smi: str) -> Structure:
    atoms_info, bonds = _parse_smiles_native(smi)
    n_heavy = len(atoms_info)
    adj: dict[int, list[tuple[int, int]]] = {i: [] for i in range(n_heavy)}
    bond_lookup: dict[tuple[int, int], int] = {}
    for u, v, o in bonds:
        adj[u].append((v, o))
        adj[v].append((u, o))
        bond_lookup[(min(u, v), max(u, v))] = o

    # 拆分为连通分量分别铺排，避免多组分重叠
    visited: set[int] = set()
    comps: list[list[int]] = []
    for i in range(n_heavy):
        if i in visited:
            continue
        comp = []
        stack = [i]
        visited.add(i)
        while stack:
            u = stack.pop()
            comp.append(u)
            for nb, _ in adj[u]:
                if nb not in visited:
                    visited.add(nb)
                    stack.append(nb)
        comps.append(sorted(comp))

    rings = _detect_smallest_rings(n_heavy, adj)
    coords = np.zeros((n_heavy, 3), dtype=np.float64)
    placed: set[int] = set()
    rng = np.random.default_rng(0x5A17)
    x_cursor = 0.0

    for comp in comps:
        comp_set = set(comp)
        comp_rings = [r for r in rings if r[0] in comp_set]

        # 1) 先放置分量中第一个主环为规则多边形
        if comp_rings:
            r0 = comp_rings[0]
            k_len = len(r0)
            avg_bl = sum(
                _bond_length(
                    atoms_info[r0[t]]["symbol"],
                    atoms_info[r0[(t + 1) % k_len]]["symbol"],
                    bond_lookup[(min(r0[t], r0[(t + 1) % k_len]), max(r0[t], r0[(t + 1) % k_len]))],
                )
                for t in range(k_len)
            ) / k_len
            rad = avg_bl / max(1e-6, 2.0 * math.sin(math.pi / k_len))
            is_arom = all(atoms_info[a]["aromatic"] for a in r0)
            for t, idx in enumerate(r0):
                ang = 2.0 * math.pi * t / k_len
                # 非芳香环引入轻微椅/信封 Z 起伏，防止优化陷入平面鞍点
                z_off = 0.0 if is_arom else (0.22 if t % 2 == 0 else -0.22)
                coords[idx] = [rad * math.cos(ang), rad * math.sin(ang), z_off]
                placed.add(idx)

            # 尝试沿共享边展开相邻稠环
            changed = True
            while changed:
                changed = False
                for ring in comp_rings[1:]:
                    in_p = [idx for idx in ring if idx in placed]
                    out_p = [idx for idx in ring if idx not in placed]
                    if len(in_p) == 2 and out_p:
                        # 找到环内相邻的两个已放原子
                        k_r = len(ring)
                        edge_pos = None
                        for t in range(k_r):
                            a, b = ring[t], ring[(t + 1) % k_r]
                            if a in placed and b in placed:
                                edge_pos = (t, a, b)
                                break
                        if edge_pos is not None:
                            t0, a, b = edge_pos
                            pa, pb = coords[a], coords[b]
                            mid = 0.5 * (pa + pb)
                            e = pb - pa
                            elen = max(1e-6, float(np.linalg.norm(e)))
                            e_u = e / elen
                            # 指向已放置所有原子的反方向作为新环外侧
                            cent_placed = np.mean([coords[p] for p in comp if p in placed], axis=0)
                            inward = cent_placed - mid
                            inward = inward - float(np.dot(inward, e_u)) * e_u
                            in_n = float(np.linalg.norm(inward))
                            if in_n > 1e-6:
                                outward = -inward / in_n
                            else:
                                outward = np.array([-e_u[1], e_u[0], 0.0], dtype=np.float64)
                                outward /= max(1e-9, float(np.linalg.norm(outward)))
                            rad_r = elen / max(1e-6, 2.0 * math.sin(math.pi / k_r))
                            apothem = rad_r * math.cos(math.pi / k_r)
                            ring_center = mid + outward * apothem
                            # 按圆周角度补齐剩余环原子
                            va = pa - ring_center
                            vb = pb - ring_center
                            ang_a = math.atan2(float(np.dot(va, outward)), float(np.dot(va, e_u)))
                            ang_b = math.atan2(float(np.dot(vb, outward)), float(np.dot(vb, e_u)))
                            step_ang = (ang_b - ang_a + math.pi) % (2.0 * math.pi) - math.pi
                            step_sign = 1.0 if step_ang >= 0 else -1.0
                            dtheta = step_sign * (2.0 * math.pi / k_r)
                            is_ar = all(atoms_info[x]["aromatic"] for x in ring)
                            for off in range(2, k_r):
                                idx_new = ring[(t0 + off) % k_r]
                                if idx_new in placed:
                                    continue
                                th = ang_a + off * dtheta
                                z_p = 0.0 if is_ar else (0.18 if off % 2 == 0 else -0.18)
                                coords[idx_new] = (
                                    ring_center
                                    + rad_r * (math.cos(th) * e_u + math.sin(th) * outward)
                                    + np.array([0.0, 0.0, z_p], dtype=np.float64)
                                )
                                placed.add(idx_new)
                            changed = True
        else:
            coords[comp[0]] = np.zeros(3, dtype=np.float64)
            placed.add(comp[0])

        # 2) BFS 铺排剩余树状与支链重原子
        q = deque(i for i in comp if i in placed)
        while q:
            u = q.popleft()
            p_u = coords[u]
            occ = [coords[nb] - p_u for nb, _ in adj[u] if nb in placed]
            unplaced = [(nb, o) for nb, o in adj[u] if nb not in placed]
            if not unplaced:
                continue
            orders_u = [o for _, o in adj[u]]
            max_o = max(orders_u) if orders_u else 1
            if max_o >= 3 or (orders_u.count(2) >= 2):
                geom = "linear"
            elif max_o == 2 or atoms_info[u]["aromatic"] or len(adj[u]) == 3:
                geom = "trigonal_planar"
            else:
                geom = "tetrahedral"
            free = free_coordination_directions(geom, occ) if occ else [
                tuple(v) for v in ((1.0, 0.0, 0.0), (-0.5, 0.866, 0.0), (-0.5, -0.866, 0.0), (0.0, 0.0, 1.0))
            ]
            for k_u, (nb, order) in enumerate(unplaced):
                if k_u < len(free):
                    dvec = np.asarray(free[k_u], dtype=np.float64)
                else:
                    dvec = rng.normal(size=3)
                dvec = dvec + rng.normal(scale=0.06, size=3)
                dvec /= max(1e-9, float(np.linalg.norm(dvec)))
                bl = _bond_length(atoms_info[u]["symbol"], atoms_info[nb]["symbol"], order)
                coords[nb] = p_u + dvec * bl
                placed.add(nb)
                q.append(nb)

        # 多组分横向错开
        comp_pts = coords[comp]
        if x_cursor > 0.0:
            shift_x = x_cursor - float(comp_pts[:, 0].min())
            coords[comp, 0] += shift_x
            comp_pts = coords[comp]
        x_cursor = float(comp_pts[:, 0].max()) + 2.8

    # 3) 组装 Structure、写入显式键，再按隐式/显式氢计数补齐氢原子
    struct = Structure([
        Atom(atoms_info[i]["symbol"], float(coords[i, 0]), float(coords[i, 1]), float(coords[i, 2]))
        for i in range(n_heavy)
    ])
    for u, v, o in bonds:
        struct.add_bond(u, v, o)
    # 抑制初始粗几何导致的非键距离误判
    bond_set = {(min(u, v), max(u, v)) for u, v, _ in bonds}
    for b in struct.bonds():
        if (min(b.i, b.j), max(b.i, b.j)) not in bond_set:
            struct.remove_bond(b.i, b.j)

    for idx in range(n_heavy):
        orders_i = [o for _, o in adj[idx]]
        nh = _implicit_h_count(atoms_info[idx], orders_i)
        if nh <= 0:
            continue
        p0 = coords[idx]
        occ = [coords[nb] - p0 for nb, _ in adj[idx]]
        total_deg = len(occ) + nh
        geom = {1: "terminal", 2: "linear", 3: "trigonal_planar", 4: "tetrahedral"}.get(total_deg, "tetrahedral")
        free = free_coordination_directions(geom, occ) if occ else [
            (0.0, 0.0, 1.0), (0.9428, 0.0, -0.3333),
            (-0.4714, 0.8165, -0.3333), (-0.4714, -0.8165, -0.3333),
        ]
        bl_h = max(0.95, covalent_radius(atoms_info[idx]["symbol"]) + covalent_radius("H"))
        for k_h in range(nh):
            if k_h < len(free):
                dvec = np.asarray(free[k_h], dtype=np.float64)
            else:
                dvec = rng.normal(size=3)
            dvec /= max(1e-9, float(np.linalg.norm(dvec)))
            hp = p0 + dvec * bl_h
            h_idx = struct.add_atom("H", float(hp[0]), float(hp[1]), float(hp[2]))
            struct.add_bond(idx, h_idx, 1)
            r_h = covalent_radius("H")
            for other in range(h_idx):
                if other != idx and 0.4 <= struct.distance(other, h_idx) <= 1.2 * (r_h + covalent_radius(struct.atoms[other].symbol)):
                    struct.remove_bond(other, h_idx)

    # 4) OV_UFF 力场弛豫成规范三维构象
    if struct.n_atoms >= 2:
        try:
            struct = forcefield.optimize(struct, indices=None, ff="OV_UFF", max_iters=600)
        except Exception:  # noqa: BLE001
            pass

    # 居中到原点附近
    cx, cy, cz = struct.center()
    struct.translate(-cx, -cy, -cz)
    return struct
