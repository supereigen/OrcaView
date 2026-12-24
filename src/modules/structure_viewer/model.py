# -*- coding: utf-8 -*-
"""structure_viewer.model —— 结构模型（纯 Python）。

职责：
- 原子集合 + 键检测（共价半径距离判据）
- 键长 / 键角 / 二面角测量
- 分子修改：增删原子、改元素、移动原子、整体平移
- 序列化：JSON 合同（schema_version=1）与 .xyz 文本

元素数据唯一来源：core/elements.py（任务书 3.3 允许 modules→core）。
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from core.elements import ELEMENTS as _EL, UNKNOWN as _EL_UNKNOWN

SCHEMA_VERSION = 1

_COVALENT_RADII = {sym: info["rcov"] for sym, info in _EL.items()}
_CPK_COLORS = {sym: info["color"] for sym, info in _EL.items()}
_UNKNOWN_RADIUS = _EL_UNKNOWN["rcov"]
_DEFAULT_COLOR = _EL_UNKNOWN["color"]

# 元素符号集合（供解析器判别 token 是否为元素）
ELEMENT_SYMBOLS = frozenset(_COVALENT_RADII)


def covalent_radius(symbol: str) -> float:
    """元素共价半径（Å）；未知元素给兜底值。"""
    return _COVALENT_RADII.get(_norm_sym(symbol), _UNKNOWN_RADIUS)


def color(symbol: str) -> tuple[int, int, int]:
    """元素 CPK 颜色 (r, g, b) 0-255；未知给兜底色。"""
    return _CPK_COLORS.get(_norm_sym(symbol), _DEFAULT_COLOR)


def _norm_sym(symbol: str) -> str:
    return symbol.strip().capitalize()


# ── 向量小工具 ────────────────────────────────────────────────────────
def _sub(a, b):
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

    @property
    def position(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)


@dataclass
class Bond:
    """一根化学键：两端原子下标、键级估算、实测键长。"""
    i: int
    j: int
    order: int
    length: float


class Structure:
    """原子集合 + 其上的几何操作与修改操作。"""

    def __init__(self, atoms: list[Atom] | None = None):
        self.atoms: list[Atom] = list(atoms) if atoms else []

    # ── 基本信息 ──────────────────────────────────────────────────────
    @property
    def n_atoms(self) -> int:
        return len(self.atoms)

    def symbol(self, i: int) -> str:
        return self.atoms[i].symbol

    # ── 键检测 ────────────────────────────────────────────────────────
    def bonds(self, scale: float = 1.2, min_length: float = 0.4) -> list[Bond]:
        """按共价半径判据找键：d <= scale*(r_i + r_j) 且 d >= min_length。"""
        out: list[Bond] = []
        n = self.n_atoms
        for i in range(n):
            ri = covalent_radius(self.atoms[i].symbol)
            for j in range(i + 1, n):
                d = self.distance(i, j)
                if d < min_length or d > scale * (ri + covalent_radius(self.atoms[j].symbol)):
                    continue
                out.append(Bond(i, j, self._bond_order(i, j, d), d))
        return out

    def _bond_order(self, i: int, j: int, d: float) -> int:
        """按键长与共价半径和之比粗估键级（渲染画单/双/三键用）。"""
        total = covalent_radius(self.atoms[i].symbol) + covalent_radius(self.atoms[j].symbol)
        ratio = d / total if total else 2.0
        if ratio <= 0.55:
            return 3
        if ratio <= 0.72:
            return 2
        return 1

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

    # ── 分子修改 ──────────────────────────────────────────────────────
    def add_atom(self, symbol: str, x: float, y: float, z: float) -> int:
        self.atoms.append(Atom(_norm_sym(symbol), float(x), float(y), float(z)))
        return self.n_atoms - 1

    def remove_atom(self, index: int) -> Atom:
        self._check(index)
        return self.atoms.pop(index)

    def set_element(self, index: int, symbol: str) -> None:
        self._check(index)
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
        for a in self.atoms:
            a.x += float(dx)
            a.y += float(dy)
            a.z += float(dz)

    def center(self) -> tuple[float, float, float]:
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
        lines = [str(self.n_atoms), comment or ""]
        for a in self.atoms:
            lines.append(f"{a.symbol:<2s} {a.x:>12.6f} {a.y:>12.6f} {a.z:>12.6f}")
        return "\n".join(lines) + "\n"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Structure {self.n_atoms} atoms>"
