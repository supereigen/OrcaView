# -*- coding: utf-8 -*-
"""structure_editor.chemistry —— 化学知识层（周期表/杂化/价态/片段库/手性）。

元素属性（颜色/半径/中文名）仍走 core/elements（单一来源）；本文件提供"化学规则"与"RDKit 桥"：
- 周期表布局（改元素对话框用，IUPAC 主表 + 镧锕系独立行）
- 杂化/键级预设（sp / sp² / sp³ / 芳香 → 键级与理想键角）
- 常用价态表（加氢 / 价态校验）
- 片段库（SMILES → 3D 坐标：环 5/6/7/8 元 + 自定义 N 元环 + 常用基团 + 杂环 + 少量氨基酸）
- RDKit 转换：Structure ↔ Mol；加氢；手性反转

RDKit 不可用时，片段/加氢/手性等高级功能抛可读错误；model.py 本身仍纯 Python 可用。
"""
from __future__ import annotations

from typing import NamedTuple

from core.i18n import tr

from .model import Atom, Structure

# ── 周期表布局：symbol -> (group 1..18, period 1..9) ─────────────────
# period 8/9 = 镧系/锕系独立两行（展示时单独渲染）
PT_POS = {
    "H": (1, 1), "He": (18, 1),
    "Li": (1, 2), "Be": (2, 2), "B": (13, 2), "C": (14, 2), "N": (15, 2),
    "O": (16, 2), "F": (17, 2), "Ne": (18, 2),
    "Na": (1, 3), "Mg": (2, 3), "Al": (13, 3), "Si": (14, 3), "P": (15, 3),
    "S": (16, 3), "Cl": (17, 3), "Ar": (18, 3),
    "K": (1, 4), "Ca": (2, 4), "Sc": (3, 4), "Ti": (4, 4), "V": (5, 4),
    "Cr": (6, 4), "Mn": (7, 4), "Fe": (8, 4), "Co": (9, 4), "Ni": (10, 4),
    "Cu": (11, 4), "Zn": (12, 4), "Ga": (13, 4), "Ge": (14, 4), "As": (15, 4),
    "Se": (16, 4), "Br": (17, 4), "Kr": (18, 4),
    "Rb": (1, 5), "Sr": (2, 5), "Y": (3, 5), "Zr": (4, 5), "Nb": (5, 5),
    "Mo": (6, 5), "Tc": (7, 5), "Ru": (8, 5), "Rh": (9, 5), "Pd": (10, 5),
    "Ag": (11, 5), "Cd": (12, 5), "In": (13, 5), "Sn": (14, 5), "Sb": (15, 5),
    "Te": (16, 5), "I": (17, 5), "Xe": (18, 5),
    "Cs": (1, 6), "Ba": (2, 6), "La": (3, 6), "Hf": (4, 6), "Ta": (5, 6),
    "W": (6, 6), "Re": (7, 6), "Os": (8, 6), "Ir": (9, 6), "Pt": (10, 6),
    "Au": (11, 6), "Hg": (12, 6), "Tl": (13, 6), "Pb": (14, 6), "Bi": (15, 6),
    "Po": (16, 6), "At": (17, 6), "Rn": (18, 6),
    "Fr": (1, 7), "Ra": (2, 7), "Ac": (3, 7), "Rf": (4, 7), "Db": (5, 7),
    "Sg": (6, 7), "Bh": (7, 7), "Hs": (8, 7), "Mt": (9, 7), "Ds": (10, 7),
    "Rg": (11, 7), "Cn": (12, 7), "Nh": (13, 7), "Fl": (14, 7), "Mc": (15, 7),
    "Lv": (16, 7), "Ts": (17, 7), "Og": (18, 7),
    # 镧系（第 8 行）
    "Ce": (4, 8), "Pr": (5, 8), "Nd": (6, 8), "Pm": (7, 8), "Sm": (8, 8),
    "Eu": (9, 8), "Gd": (10, 8), "Tb": (11, 8), "Dy": (12, 8), "Ho": (13, 8),
    "Er": (14, 8), "Tm": (15, 8), "Yb": (16, 8), "Lu": (17, 8),
    # 锕系（第 9 行）
    "Th": (4, 9), "Pa": (5, 9), "U": (6, 9), "Np": (7, 9), "Pu": (8, 9),
    "Am": (9, 9), "Cm": (10, 9), "Bk": (11, 9), "Cf": (12, 9), "Es": (13, 9),
    "Fm": (14, 9), "Md": (15, 9), "No": (16, 9), "Lr": (17, 9),
}


def periodic_rows(available: set[str] | None = None) -> list[list[str | None]]:
    """返回周期表主表 7 行 × 18 列（元素符号或 None），镧锕系单独返回。

    元素不在 available（缺省=core.elements 全部）里时置 None。
    """
    from core.elements import ELEMENTS
    avail = available if available is not None else set(ELEMENTS)
    rows: list[list[str | None]] = []
    for period in range(1, 8):
        row: list[str | None] = []
        for group in range(1, 19):
            sym = next((s for s, (g, p) in PT_POS.items() if g == group and p == period), None)
            row.append(sym if sym and sym in avail else None)
        rows.append(row)
    return rows


def lanthanide_actinide_rows(available: set[str] | None = None) -> list[list[str | None]]:
    from core.elements import ELEMENTS
    avail = available if available is not None else set(ELEMENTS)
    out = []
    for period in (8, 9):
        row = []
        for group in range(3, 18):
            sym = next((s for s, (g, p) in PT_POS.items() if g == group and p == period), None)
            row.append(sym if sym and sym in avail else None)
        out.append(row)
    return out


# ── 杂化 / 键级预设（"连接方式"，类似 GV 的杂化）────────────────────
# 键级约定：1 单 / 2 双 / 3 三 / 15 芳香
HYBRIDIZATIONS = {
    "sp3": {"label": "sp³", "bond_order": 1, "angle": 109.5, "geom": "四面体"},
    "sp2": {"label": "sp²", "bond_order": 2, "angle": 120.0, "geom": "平面三角形"},
    "sp":  {"label": "sp",  "bond_order": 3, "angle": 180.0, "geom": "直线"},
    "aromatic": {"label": "芳香", "bond_order": 15, "angle": 120.0, "geom": "平面共轭"},
}

BOND_ORDER_NAMES: dict[int | float, str] = {
    0.5: tr("0.5 半键"),
    1: "单键",
    1.5: tr("芳香键"),
    2: "双键",
    2.5: tr("2.5 级键"),
    3: "三键",
    15: "芳香键",
}


def bond_order_name(order: int | float) -> str:
    if order in BOND_ORDER_NAMES:
        return BOND_ORDER_NAMES[order]
    val = float(order)
    if abs(val - 15.0) < 1e-6 or abs(val - 1.5) < 1e-6:
        return tr("芳香键")
    if abs(val - 0.5) < 1e-6:
        return tr("0.5 半键")
    if abs(val - round(val)) < 1e-6 and int(round(val)) in BOND_ORDER_NAMES:
        return BOND_ORDER_NAMES[int(round(val))]
    return tr("{val:g} 级键", val=val)


# ── 配位 / 杂化三维几何构型（GaussView 风格，支持附带未连接空键）──────────
def _norm_vecs(raw: list[tuple[float, float, float]]) -> tuple[tuple[float, float, float], ...]:
    import math
    out = []
    for x, y, z in raw:
        n = math.sqrt(x * x + y * y + z * z) or 1.0
        out.append((x / n, y / n, z / n))
    return tuple(out)


COORDINATION_GEOMS: dict[str, dict] = {
    "bare": {
        "label": "裸原子（无空键）",
        "short": "裸原子 · 0 键",
        "angle": "—",
        "vectors": (),
    },
    "terminal": {
        "label": "端基 / 1 配位",
        "short": "1 配位 · 端基",
        "angle": "—",
        "vectors": _norm_vecs([(1.0, 0.0, 0.0)]),
    },
    "linear": {
        "label": "直线形 sp（2 配位 · 180°）",
        "short": "sp 直线 · 2 键",
        "angle": "180°",
        "vectors": _norm_vecs([(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)]),
    },
    "bent_109": {
        "label": "折线形 sp³（2 配位 · 109.5°）",
        "short": "sp³ 折线 · 2 键",
        "angle": "109.5°",
        "vectors": _norm_vecs([(1.0, 0.0, 0.0), (-0.333333, 0.942809, 0.0)]),
    },
    "bent_120": {
        "label": "折线形 sp²（2 配位 · 120°）",
        "short": "sp² 折线 · 2 键",
        "angle": "120°",
        "vectors": _norm_vecs([(1.0, 0.0, 0.0), (-0.5, 0.866025, 0.0)]),
    },
    "trigonal_planar": {
        "label": "平面三角形 sp²（3 配位 · 120°）",
        "short": "sp² 平面三角 · 3 键",
        "angle": "120°",
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0),
            (-0.5, 0.866025, 0.0),
            (-0.5, -0.866025, 0.0),
        ]),
    },
    "trigonal_pyramidal": {
        "label": "三角锥形 sp³（3 配位 · 107°）",
        "short": "sp³ 三角锥 · 3 键",
        "angle": "107°",
        "vectors": _norm_vecs([
            (0.929065, 0.0, -0.372047),
            (-0.464532, 0.804594, -0.372047),
            (-0.464532, -0.804594, -0.372047),
        ]),
    },
    "tetrahedral": {
        "label": "四面体 sp³（4 配位 · 109.5°）",
        "short": "sp³ 四面体 · 4 键",
        "angle": "109.5°",
        "vectors": _norm_vecs([
            (1.0, 1.0, 1.0),
            (1.0, -1.0, -1.0),
            (-1.0, 1.0, -1.0),
            (-1.0, -1.0, 1.0),
        ]),
    },
    "square_planar": {
        "label": "平面正方形 dsp²（4 配位 · 90°）",
        "short": "平面正方 · 4 键",
        "angle": "90°",
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
        ]),
    },
    "trigonal_bipyramidal": {
        "label": "三角双锥 sp³d（5 配位 · 90°/120°）",
        "short": "三角双锥 · 5 键",
        "angle": "90°/120°",
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0),
            (-0.5, 0.866025, 0.0),
            (-0.5, -0.866025, 0.0),
            (0.0, 0.0, 1.0),
            (0.0, 0.0, -1.0),
        ]),
    },
    "square_pyramidal": {
        "label": "四方锥（5 配位 · 90°）",
        "short": "四方锥 · 5 键",
        "angle": "90°",
        "vectors": _norm_vecs([
            (0.0, 0.0, 1.0),
            (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
        ]),
    },
    "octahedral": {
        "label": "八面体 d²sp³（6 配位 · 90°）",
        "short": "八面体 · 6 键",
        "angle": "90°",
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
            (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
        ]),
    },
    "t_shaped": {
        "label": "T 形（3 配位 · 90°/180°）",
        "short": "T 形 · 3 键",
        "angle": "90°/180°",
        "vectors": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)),
    },
    "seesaw": {
        "label": "跷跷板形（4 配位 · 90°/120°/180°）",
        "short": "跷跷板形 · 4 键",
        "angle": "90°/120°/180°",
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0), (-0.5, 0.866025, 0.0),
            (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
        ]),
    },
    "pentagonal_bipyramidal": {
        "label": "五角双锥（7 配位 · 72°/90°）",
        "short": "五角双锥 · 7 键",
        "angle": "72°/90°",
        "vectors": _norm_vecs([
            (1.0, 0.0, 0.0), (0.309017, 0.951057, 0.0), (-0.809017, 0.587785, 0.0),
            (-0.809017, -0.587785, 0.0), (0.309017, -0.951057, 0.0),
            (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
        ]),
    },
}

from .vsepr_math import ADVANCED_VSEPR_GEOMS as _ADV_VSEPR_GEOMS

for _adv_k, _adv_info in _ADV_VSEPR_GEOMS.items():
    if _adv_k not in COORDINATION_GEOMS:
        COORDINATION_GEOMS[_adv_k] = {
            "label": _adv_info["label"],
            "short": _adv_info["short"],
            "angle": _adv_info["angle"],
            "lone_pairs": int(_adv_info.get("lone_pairs", 0)),
            "vectors": _adv_info["vectors"],
        }
    elif "lone_pairs" not in COORDINATION_GEOMS[_adv_k]:
        COORDINATION_GEOMS[_adv_k]["lone_pairs"] = int(_adv_info.get("lone_pairs", 0))

_ELEMENT_DEFAULT_GEOM: dict[str, str] = {
    "H": "terminal", "F": "terminal", "Cl": "terminal", "Br": "terminal", "I": "terminal",
    "Li": "terminal", "Na": "terminal", "K": "terminal",
    "Be": "linear", "Mg": "octahedral", "Ca": "octahedral",
    "B": "trigonal_planar", "Al": "octahedral",
    "C": "tetrahedral", "Si": "tetrahedral", "Ge": "tetrahedral", "Sn": "tetrahedral",
    "N": "trigonal_pyramidal", "P": "trigonal_pyramidal", "As": "trigonal_pyramidal",
    "O": "bent_109", "S": "bent_109", "Se": "bent_109",
    "Pt": "square_planar", "Pd": "square_planar", "Ni": "square_planar",
    "Au": "linear", "Ag": "linear", "Cu": "square_planar", "Zn": "tetrahedral",
    "Fe": "octahedral", "Co": "octahedral", "Cr": "octahedral", "Mn": "octahedral",
    "Ru": "octahedral", "Rh": "octahedral", "Ir": "octahedral", "Os": "octahedral",
    "Ti": "octahedral", "V": "octahedral", "Mo": "octahedral", "W": "octahedral",
}


# 元素片段描述的是有方向的成键位点；同一几何可有不同键级组合。
class ElementFragment(NamedTuple):
    label: str
    geometry: str
    orders: tuple[int, ...]
    lone_pairs: int = 0


def _single_sites(geometry):
    info = COORDINATION_GEOMS[geometry]
    lp = int(info.get("lone_pairs", 0))
    return ElementFragment(info["short"], geometry, (1,) * len(info["vectors"]), lp)


ELEMENT_FRAGMENTS = {key: _single_sites(key) for key in COORDINATION_GEOMS}
ELEMENT_FRAGMENTS.update({
    "single_triple": ElementFragment("直线 · 单键与三键", "linear", (1, 3)),
    "two_double": ElementFragment("直线 · 两个双键", "linear", (2, 2)),
    "two_single_double": ElementFragment("平面 · 两个单键与双键", "trigonal_planar", (1, 1, 2)),
    "single_aromatic": ElementFragment("平面 · 单键与两个芳香连接", "trigonal_planar", (1, 15, 15)),
    "terminal_triple": ElementFragment("末端三键", "terminal", (3,), 1),
    "single_double_pair": ElementFragment("单键、双键与一对孤对电子", "bent_120", (1, 2), 1),
    "aromatic_pair": ElementFragment("两个芳香连接与一对孤对电子", "bent_120", (15, 15), 1),
    "pyramidal_n": ElementFragment("三角锥 · 三单键与一对孤对电子", "trigonal_pyramidal", (1, 1, 1), 1),
    "terminal_oxygen": ElementFragment("末端双键与两对孤对电子", "terminal", (2,), 2),
    "bent_oxygen": ElementFragment("弯曲 · 两单键与两对孤对电子", "bent_109", (1, 1), 2),
})

_COMMON_FRAGMENTS = {
    "H": ("terminal", "bare"),
    "C": ("tetrahedral", "two_single_double", "single_aromatic", "single_triple", "two_double", "bare"),
    "N": ("pyramidal_n", "single_double_pair", "aromatic_pair", "terminal_triple", "bare"),
    "O": ("bent_oxygen", "terminal_oxygen", "bare"),
}
_NOBLE = {"He", "Ne", "Ar", "Kr", "Xe", "Rn", "Og"}
_HALOGENS = {"F", "Cl", "Br", "I", "At", "Ts"}
COORDINATION_METALS = set("Sc Ti V Cr Mn Fe Co Ni Cu Zn Y Zr Nb Mo Tc Ru Rh Pd Ag Cd Hf Ta W Re Os Ir Pt Au Hg".split())


def default_geom_for_element(symbol: str) -> str:
    sym = symbol.strip().capitalize()
    return _ELEMENT_DEFAULT_GEOM.get(sym, "bare")


def default_fragment(symbol):
    if symbol == "N":
        return "pyramidal_n"
    if symbol == "O":
        return "bent_oxygen"
    if symbol in _HALOGENS:
        return "terminal"
    return default_geom_for_element(symbol)


def element_fragments(symbol):
    if symbol in _COMMON_FRAGMENTS:
        return _COMMON_FRAGMENTS[symbol]
    default = default_fragment(symbol)
    if symbol in _NOBLE:
        return ("bare",)
    if symbol in COORDINATION_METALS:
        choices = ("octahedral", "square_planar", "tetrahedral", "linear")
    elif symbol in ("P", "As", "Sb", "Bi"):
        choices = ("trigonal_pyramidal", "tetrahedral", "trigonal_bipyramidal", "octahedral", "bent_109")
    elif symbol in ("S", "Se", "Te"):
        choices = ("bent_109", "tetrahedral", "trigonal_pyramidal", "trigonal_bipyramidal", "octahedral")
    elif symbol in _HALOGENS:
        choices = ("terminal",)
    else:
        choices = ("terminal",)
    return tuple(dict.fromkeys((default, *choices, "bare")))


def default_attachment_geometry(symbol: str, coordination: int) -> str | None:
    """优先采用元素的常用构型，超出常用配位数时按 VSEPR 选择起始构型。"""
    key = default_geom_for_element(symbol)
    if len(COORDINATION_GEOMS[key]["vectors"]) >= coordination:
        return key
    return {
        2: "linear", 3: "trigonal_pyramidal", 4: "tetrahedral",
        5: "trigonal_bipyramidal", 6: "octahedral", 7: "pentagonal_bipyramidal",
        8: "square_antiprismatic",
    }.get(coordination)


def advanced_vsepr_fragments(symbol: str) -> tuple[str, ...]:
    """返回周期表「高级配位」折叠栏展示的 VSEPR 非常规杂化与高阶配位数片段（2–8 配位，过滤已在常用栏的项）。"""
    if symbol in _NOBLE and symbol not in ("Kr", "Xe", "Rn"):
        return ()
    base = set(element_fragments(symbol))
    ordered = (
        "bent_90",
        "t_shaped",
        "trigonal_planar",
        "seesaw",
        "square_planar",
        "trigonal_bipyramidal",
        "square_pyramidal",
        "pentagonal_planar",
        "octahedral",
        "trigonal_prismatic",
        "pentagonal_pyramidal",
        "pentagonal_bipyramidal",
        "capped_octahedral",
        "square_antiprismatic",
        "cubic",
    )
    return tuple(k for k in ordered if k in ELEMENT_FRAGMENTS and k not in base)


def free_coordination_directions(geom_key: str, occupied) -> list[tuple[float, float, float]]:
    """将理想配位模板拟合到已成键方向，返回剩余位点，保持现有原子坐标。"""
    from itertools import permutations

    import numpy as np

    template = np.asarray(COORDINATION_GEOMS[geom_key]["vectors"], dtype=float)
    occupied = np.asarray(occupied, dtype=float).reshape(-1, 3)
    lengths = np.linalg.norm(occupied, axis=1)
    occupied = occupied[lengths > 1e-8] / lengths[lengths > 1e-8, None]
    count = len(occupied)
    if count >= len(template):
        return []
    if count == 0:
        return [tuple(v) for v in template]
    if count == 1:
        return align_geom_to_bond(geom_key, tuple(-occupied[0]))

    # 对各位点分配求最优刚体旋转，按拟合误差择优，禁止镜像。
    assignments = np.asarray(list(permutations(range(len(template)), count)))
    samples = template[assignments]
    first, singular, last = np.linalg.svd(samples.transpose(0, 2, 1) @ occupied)
    handedness = np.linalg.det(first @ last)
    singular[:, -1] *= handedness
    best = int(np.argmax(singular.sum(axis=1)))
    rotation = first[best].copy()
    rotation[:, -1] *= handedness[best]
    rotated = template @ rotation @ last[best]
    free = np.delete(rotated, assignments[best], axis=0)
    # 对已偏离理想构型的中心，优先使用与已有键分离最大的空位。
    alignment = (free @ occupied.T).max(axis=1)
    return [tuple(free[i]) for i in np.argsort(alignment, kind="stable")]


def align_geom_to_bond(
    geom_key: str,
    incoming_bond_dir: tuple[float, float, float] | None = None,
    *, site: int = 0,
) -> list[tuple[float, float, float]]:
    """计算配位构型的自由空键单位向量。

    - ``incoming_bond_dir=None``（孤立放置）：返回全部配位方向；
    - ``incoming_bond_dir=(dx,dy,dz)``（从母原子沿该方向延伸接出新原子）：
      将构型第一根键旋转对齐到 ``-incoming_bond_dir``（连回母原子），返回其余 ``k-1`` 根朝外空键方向。
    """
    import numpy as np

    vecs = COORDINATION_GEOMS.get(geom_key, COORDINATION_GEOMS["bare"])["vectors"]
    if not vecs:
        return []
    ordered = (vecs[site], *vecs[:site], *vecs[site + 1:])
    arr = np.asarray(ordered, dtype=np.float64)
    if incoming_bond_dir is None:
        return [tuple(float(x) for x in v) for v in arr]
    if len(arr) <= 1:
        return []

    target = -np.asarray(incoming_bond_dir, dtype=np.float64)
    tn = float(np.linalg.norm(target))
    if tn < 1e-9:
        return [tuple(float(x) for x in v) for v in arr[1:]]
    target /= tn

    v0 = arr[0]
    v0 /= max(1e-9, float(np.linalg.norm(v0)))
    c = float(np.clip(np.dot(v0, target), -1.0, 1.0))
    if c > 0.999999:
        rot = np.eye(3, dtype=np.float64)
    elif c < -0.999999:
        # 180° 翻转：找任意与 v0 正交的轴
        ref = np.array([0.0, 1.0, 0.0]) if abs(v0[1]) < 0.85 else np.array([1.0, 0.0, 0.0])
        axis = np.cross(v0, ref)
        axis /= max(1e-9, float(np.linalg.norm(axis)))
        rot = 2.0 * np.outer(axis, axis) - np.eye(3, dtype=np.float64)
    else:
        axis = np.cross(v0, target)
        s = float(np.linalg.norm(axis))
        axis /= max(1e-9, s)
        K = np.array([
            [0.0, -axis[2], axis[1]],
            [axis[2], 0.0, -axis[0]],
            [-axis[1], axis[0], 0.0],
        ], dtype=np.float64)
        rot = np.eye(3) + s * K + (1.0 - c) * (K @ K)

    rotated = (arr[1:] @ rot.T)
    return [tuple(float(x) for x in v) for v in rotated]


# ── 常用价态（加氢用；金属/变价元素给保守默认）─────────────────────
COMMON_VALENCES = {
    "H": 1, "F": 1, "Cl": 1, "Br": 1, "I": 1,
    "O": 2, "S": 2, "Se": 2, "Te": 2,
    "N": 3, "P": 3, "As": 3, "B": 3,
    "C": 4, "Si": 4, "Ge": 4, "Sn": 4,
}


def valence_of(symbol: str) -> int:
    return COMMON_VALENCES.get(symbol.strip().capitalize(), 4)


# ── 片段库（SMILES → 3D 坐标）────────────────────────────────────────
# 格式：category 下若干 (名称, SMILES)。比 GV6 起步更多，但**仍需持续扩充**（见开发日志改进方向）。
FRAGMENTS: dict[str, list[tuple[str, str]]] = {
    "环": [
        ("环丙烷", "C1CC1"),
        ("环丁烷", "C1CCC1"),
        ("环戊烷", "C1CCCC1"),
        ("环己烷", "C1CCCCC1"),
        ("环庚烷", "C1CCCCCC1"),
        ("环辛烷", "C1CCCCCCC1"),
        ("苯", "c1ccccc1"),
        ("环戊二烯", "C1C=CCC1"),
        ("环己烯", "C1=CCCCC1"),
        ("萘", "c1ccc2ccccc2c1"),
    ],
    "杂环": [
        ("吡啶", "n1ccccc1"),
        ("呋喃", "o1cccc1"),
        ("吡咯", "c1cc[nH]c1"),
        ("噻吩", "s1cccc1"),
        ("咪唑", "c1c[nH]cn1"),
        ("嘧啶", "n1cnccc1"),
    ],
    "烷基/基团": [
        ("甲基", "C"),
        ("乙基", "CC"),
        ("异丙基", "CC(C)"),
        ("叔丁基", "CC(C)(C)C"),
        ("乙烯基", "C=C"),
        ("乙炔基", "C#C"),
        ("苯基", "c1ccccc1"),
        ("羟基", "O"),
        ("氨基", "N"),
        ("醛基", "C=O"),
        ("羧基", "C(=O)O"),
        ("腈基", "C#N"),
        ("硝基", "[N+](=O)[O-]"),
        ("甲氧基", "CO"),
        ("三氟甲基", "C(F)(F)F"),
        ("氟", "F"), ("氯", "Cl"), ("溴", "Br"), ("碘", "I"),
    ],
    "氨基酸": [
        ("甘氨酸", "NCC(=O)O"),
        ("丙氨酸", "CC(N)C(=O)O"),
        ("苯丙氨酸", "NC(Cc1ccccc1)C(=O)O"),
    ],
}


def ring_smiles(n: int) -> str:
    """生成 N 元碳环的 SMILES（n>=3）。"""
    if n < 3:
        raise ValueError("环至少 3 元")
    return "C1" + "C" * (n - 1) + "1"


# ── RDKit 桥 ─────────────────────────────────────────────────────────
def _rdkit():
    try:
        from rdkit import Chem
        from rdkit.Chem import AllChem
        return Chem, AllChem
    except ImportError as exc:
        raise ImportError("此功能需要 rdkit：pip install rdkit") from exc


def to_rdkit(struct: Structure):
    """Structure -> RDKit Mol（带 3D 坐标与化学键级，含容错清理）。"""
    Chem, _ = _rdkit()
    from rdkit import Chem as _C
    rw = _C.RWMol()
    for a in struct.atoms:
        rw.AddAtom(_C.Atom(a.symbol))
    for b in struct.bonds():
        rw.AddBond(b.i, b.j, _order_to_rdkit(b.order))
    mol = rw.GetMol()
    try:
        _C.SanitizeMol(mol)
    except Exception:  # noqa: BLE001 —— 金属/自由基/特殊芳香环时降级为跳过凯库勒化的温和清理
        try:
            _C.SanitizeMol(
                mol,
                sanitizeOps=_C.SanitizeFlags.SANITIZE_ALL
                ^ _C.SanitizeFlags.SANITIZE_KEKULIZE
                ^ _C.SanitizeFlags.SANITIZE_PROPERTIES,
            )
        except Exception:  # noqa: BLE001
            mol.UpdatePropertyCache(strict=False)
    conf = _C.Conformer(struct.n_atoms)
    for i, a in enumerate(struct.atoms):
        conf.SetAtomPosition(i, (a.x, a.y, a.z))
    mol.AddConformer(conf)
    return mol


def _order_to_rdkit(order):
    from rdkit import Chem
    if isinstance(order, float) and 1.4 <= order < 1.9:
        return Chem.BondType.AROMATIC
    return {1: Chem.BondType.SINGLE, 2: Chem.BondType.DOUBLE,
            3: Chem.BondType.TRIPLE, 15: Chem.BondType.AROMATIC}.get(
        int(round(order)), Chem.BondType.SINGLE)


def from_rdkit(mol) -> Structure:
    """RDKit Mol -> Structure（带显式键级）。"""
    if mol.GetNumConformers() == 0:
        raise ValueError("RDKit mol 没有 3D 坐标")
    conf = mol.GetConformer()
    atoms = []
    for i in range(mol.GetNumAtoms()):
        a = mol.GetAtomWithIdx(i)
        p = conf.GetAtomPosition(i)
        atoms.append(Atom(a.GetSymbol(), p.x, p.y, p.z))
    struct = Structure(atoms)
    for b in mol.GetBonds():
        o = b.GetBondTypeAsDouble()
        order = 15 if abs(o - 1.5) < 1e-6 else int(round(o))
        if order > 0:
            struct.add_bond(b.GetBeginAtomIdx(), b.GetEndAtomIdx(), order)
    return struct


def fragment_structure(smiles: str) -> Structure:
    """SMILES -> 3D 结构：优先使用预烘焙目录（零 RDKit 依赖），未命中时回退 RDKit 嵌入。"""
    from .ring_library import get_ready_structure

    ready = get_ready_structure(smiles)
    if ready is not None:
        return ready
    Chem, AllChem = _rdkit()
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError(f"SMILES 解析失败：{smiles}")
    mol = Chem.AddHs(mol)
    AllChem.EmbedMolecule(mol, randomSeed=0xF00D)
    AllChem.MMFFOptimizeMolecule(mol)
    return from_rdkit(mol)


def all_fragments() -> list[tuple[str, str, Structure]]:
    """返回 [(category, name, Structure), ...]，含自定义 3~8 元环。"""
    out: list[tuple[str, str, Structure]] = []
    for cat, items in FRAGMENTS.items():
        for name, smi in items:
            try:
                out.append((cat, name, fragment_structure(smi)))
            except Exception:  # noqa: BLE001 —— 单个片段失败不影响其余
                continue
    for n in range(3, 9):
        try:
            out.append(("自定义环", f"{n} 元环", fragment_structure(ring_smiles(n))))
        except Exception:  # noqa: BLE001
            continue
    return out


def _add_hydrogens_native(struct: Structure) -> Structure:
    """纯 Python/NumPy + 原生力场补氢（无 RDKit 时使用，保持重原子固定）。"""
    import numpy as np
    from .model import covalent_radius

    out = struct.copy()
    n_heavy = out.n_atoms
    if n_heavy == 0:
        return out
    bonds = out.bonds()
    valences = [0.0] * n_heavy
    adj: list[list[int]] = [[] for _ in range(n_heavy)]
    for b in bonds:
        ov = 1.5 if b.order == 15 else float(b.order)
        valences[b.i] += ov
        valences[b.j] += ov
        adj[b.i].append(b.j)
        adj[b.j].append(b.i)

    geom_by_coord = {1: "terminal", 2: "linear", 3: "trigonal", 4: "tetrahedral"}
    new_h: list[int] = []
    for i in range(n_heavy):
        sym = out.atoms[i].symbol
        if sym == "H":
            continue
        target = COMMON_VALENCES.get(sym, 0)
        missing = int(round(max(0.0, target - valences[i])))
        if missing <= 0:
            continue
        center = np.asarray(out.atoms[i].position, dtype=np.float64)
        occupied: list[np.ndarray] = []
        for nb in adj[i]:
            vec = np.asarray(out.atoms[nb].position, dtype=np.float64) - center
            ln = float(np.linalg.norm(vec))
            if ln > 1e-6:
                occupied.append(vec / ln)
        coord_n = len(occupied) + missing
        geom_key = geom_by_coord.get(coord_n, "tetrahedral")
        if occupied:
            dirs = free_coordination_directions(geom_key, occupied)
        else:
            vecs = COORDINATION_GEOMS.get(geom_key, COORDINATION_GEOMS["tetrahedral"])["vectors"]
            dirs = [tuple(float(v) for v in u) for u in vecs]
        bond_len = max(0.95, covalent_radius(sym) + covalent_radius("H"))
        for k in range(missing):
            if k < len(dirs):
                dvec = np.asarray(dirs[k], dtype=np.float64)
            else:
                ang = 2.0 * np.pi * (k + 0.5) / max(1, missing)
                dvec = np.array([np.cos(ang), np.sin(ang), 0.35], dtype=np.float64)
            dvec /= max(1e-9, float(np.linalg.norm(dvec)))
            pos = center + dvec * bond_len
            h_idx = out.add_atom("H", float(pos[0]), float(pos[1]), float(pos[2]))
            out.add_bond(i, h_idx, 1)
            new_h.append(h_idx)

    if new_h:
        try:
            from .forcefield import optimize
            out = optimize(out, indices=new_h, ff="OV_UFF", max_iters=200)
        except Exception:  # noqa: BLE001
            pass
    return out


def add_hydrogens(struct: Structure) -> Structure:
    """给欠氢原子补 H（固定重原子微调 H 位置；无 RDKit 时自动使用纯原生算法）。"""
    try:
        Chem, AllChem = _rdkit()
    except ImportError:
        return _add_hydrogens_native(struct)
    mol = to_rdkit(struct)
    n_heavy = mol.GetNumAtoms()
    mol = Chem.AddHs(mol)
    if mol.GetNumAtoms() == n_heavy:
        return struct.copy()  # 已饱和，无新增 H
    coord_map = {i: mol.GetConformer().GetAtomPosition(i) for i in range(n_heavy)}
    try:
        AllChem.EmbedMolecule(mol, coordMap=coord_map, randomSeed=1, useRandomCoords=False)
    except Exception:
        # 回退：EmbedMolecule 失败时，让新增 H 先落在原点附近，交给 MMFF 收敛
        pass
    mp = AllChem.MMFFGetMoleculeProperties(mol)
    ff = AllChem.MMFFGetMoleculeForceField(mol, mp)
    for i in range(n_heavy):
        ff.AddFixedPoint(i)
    ff.Minimize(maxIts=200)
    return from_rdkit(mol)


def invert_chirality(struct: Structure, center: int) -> Structure:
    """手性反转：以 center 为中心做中心反演（镜像整个分子），该中心 R↔S。

    v1 用"整体中心反演"（几何干净、键长不变）；局部"只交换两个取代基团"见改进方向。
    """
    if not -struct.n_atoms <= center < struct.n_atoms:
        raise IndexError("中心原子下标越界")
    cx, cy, cz = struct.atoms[center].x, struct.atoms[center].y, struct.atoms[center].z
    for i, a in enumerate(struct.atoms):
        if i == center:
            continue
        a.x = 2 * cx - a.x
        a.y = 2 * cy - a.y
        a.z = 2 * cz - a.z
    return struct


def _branch_signature(struct: Structure, root: int, blocked: int, depth: int = 6) -> tuple:
    """纯图论有根子树拓扑签名（用于无 RDKit 时判定四面体中心取代基是否互异）。"""
    bonds = struct.bonds()
    adj: dict[int, list[tuple[int, int]]] = {}
    for b in bonds:
        adj.setdefault(b.i, []).append((b.j, int(b.order)))
        adj.setdefault(b.j, []).append((b.i, int(b.order)))

    def _sig(node: int, parent: int, rem: int, visited: frozenset[int]):
        sym = struct.atoms[node].symbol
        deg = len(adj.get(node, ()))
        if rem <= 0:
            return (sym, deg)
        children = []
        for nb, order in adj.get(node, ()):
            if nb == parent or nb == blocked:
                continue
            if nb in visited:
                children.append((order, "RING", struct.atoms[nb].symbol))
            else:
                children.append((order, _sig(nb, node, rem - 1, visited | {nb})))
        children.sort(key=repr)
        return (sym, deg, tuple(children))

    root_order = next((o for nb, o in adj.get(blocked, ()) if nb == root), 1)
    return (root_order, _sig(root, blocked, depth, frozenset({blocked, root})))


def _is_tetrahedral_stereocenter_native(struct: Structure, center: int, neighbors: list[int]) -> bool:
    """纯几何 + 图论判定四面体手性中心（非共面且所有取代基拓扑互异）。"""
    from itertools import combinations
    max_vol = max(
        (abs(chiral_volume(struct, center, list(tri))) for tri in combinations(neighbors, 3)),
        default=0.0,
    )
    if max_vol <= 0.05:
        return False
    sigs = [_branch_signature(struct, nb, center) for nb in neighbors]
    return len(set(sigs)) == len(neighbors)


def invert_local_chirality(struct: Structure, center: int) -> None:
    """Exchange two acyclic substituent directions by rigid rotations."""
    from itertools import combinations
    from numpy import asarray, arctan2, cross, degrees, dot
    from numpy.linalg import norm

    neighbors = struct.neighbors(center)
    if len(neighbors) not in (3, 4):
        raise ValueError("请选择四面体手性中心")
    is_stereo = False
    try:
        chem, _ = _rdkit()
        stereo = chem.FindPotentialStereo(to_rdkit(struct))
        is_stereo = any(
            item.type == chem.StereoType.Atom_Tetrahedral and item.centeredOn == center
            for item in stereo
        )
    except ImportError:
        is_stereo = _is_tetrahedral_stereocenter_native(struct, center, neighbors)
    except (ValueError, RuntimeError) as exc:
        raise ValueError("无法确定此原子的手性") from exc
    if not is_stereo:
        raise ValueError("该原子没有可反转的四面体手性")

    branches = [struct.subtree(index, center) for index in neighbors]
    independent = [i for i, branch in enumerate(branches)
                   if len(branch.intersection(neighbors)) == 1]
    pairs = sorted(combinations(independent, 2),
                   key=lambda pair: sum(len(branches[i]) for i in pair))
    origin = asarray(struct.atoms[center].position)
    for i, j in pairs:
        a, b = (asarray(struct.atoms[neighbors[k]].position) - origin for k in (i, j))
        axis = cross(a, b)
        sine = norm(axis)
        if sine <= 1e-8:
            continue
        angle = degrees(arctan2(sine, dot(a, b)))
        struct._rotate_points(branches[i], origin, axis / sine, angle)
        struct._rotate_points(branches[j], origin, axis / sine, -angle)
        return
    raise ValueError("这个中心没有两个可独立旋转的取代基")


def chiral_volume(struct: Structure, center: int, neighbors: list[int]) -> float:
    """四面体中心的有向体积（手性符号）；绝对值越大越接近正四面体。"""
    import math
    if len(neighbors) < 3:
        return 0.0
    c = (struct.atoms[center].x, struct.atoms[center].y, struct.atoms[center].z)
    v = []
    for n in neighbors[:3]:
        a = struct.atoms[n]
        v.append((a.x - c[0], a.y - c[1], a.z - c[2]))
    return (v[0][0] * (v[1][1] * v[2][2] - v[1][2] * v[2][1])
            - v[0][1] * (v[1][0] * v[2][2] - v[1][2] * v[2][0])
            + v[0][2] * (v[1][0] * v[2][1] - v[1][1] * v[2][0]))
