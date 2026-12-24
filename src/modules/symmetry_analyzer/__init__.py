# -*- coding: utf-8 -*-
"""modules.symmetry_analyzer —— 对称性设置与点群分析模块（对标 GV 但独立原创）。

核心特性（任务书 4.12.3）：
- 4 档容差限制：严格 (0.01 Å) / 标准 (0.05 Å) / 宽松 (0.15 Å) / 极松 (0.30 Å)；
- 真实三维点群识别：基于质心与主惯性矩轴识别线性分子（D∞h / C∞v）、多面体（T / Td / Th / O / Oh / I / Ih）、
  及常见轴对称点群（C1, Cs, Ci, Cn, Cnv, Cnh, Dn, Dnd, Dnh）；
- 备选点群列表不仅列出检测到的最高点群，还列出其所有合法子群（例如检测到 D6h 时，
  备选包含 D6h, D6, C6v, C6h, C6, D3h, D3d, D2h, C2v, Cs, C1，用户可自主放低为 C6）；
- 点击「对称化」按钮执行群平均坐标投影，将分子微调为严格满足目标点群的新坐标。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from itertools import permutations, product

import numpy as np
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from core import ui_tokens as T
from core.elements import atomic_mass
from core.i18n import attach_retranslator, get_language, tr
from core.tasks import run_in_background

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "symmetry_analyzer",
    "name": "对称性与点群分析",
    "category": "geometry",
    "version": __version__,
    "right_panel_priority": 65,
}

# 4 档容差阈值（Å）
TOLERANCE_LEVELS: tuple[tuple[str, str, float], ...] = (
    ("tight", "严格 (0.01 Å)", 0.01),
    ("normal", "标准 (0.05 Å)", 0.05),
    ("loose", "宽松 (0.15 Å)", 0.15),
    ("very_loose", "极松 (0.30 Å)", 0.30),
)


@dataclass
class SymmetryResult:
    point_group: str
    candidates: list[str]      # 最高点群 + 合法子群（可放低选择）
    principal_axis: np.ndarray
    secondary_axis: np.ndarray
    com: np.ndarray
    tolerance: float
    rmsd: float
    max_shift: float = 0.0


def _rot_matrix(axis: np.ndarray, angle: float) -> np.ndarray:
    u = axis / max(1e-12, float(np.linalg.norm(axis)))
    c, s = math.cos(angle), math.sin(angle)
    ux, uy, uz = float(u[0]), float(u[1]), float(u[2])
    return np.array([
        [c + ux * ux * (1 - c), ux * uy * (1 - c) - uz * s, ux * uz * (1 - c) + uy * s],
        [uy * ux * (1 - c) + uz * s, c + uy * uy * (1 - c), uy * uz * (1 - c) - ux * s],
        [uz * ux * (1 - c) - uy * s, uz * uy * (1 - c) + ux * s, c + uz * uz * (1 - c)],
    ], dtype=np.float64)


def _reflect_matrix(normal: np.ndarray) -> np.ndarray:
    n = normal / max(1e-12, float(np.linalg.norm(normal)))
    return np.eye(3, dtype=np.float64) - 2.0 * np.outer(n, n)


def _element_groups(symbols):
    labels = np.asarray(symbols)
    return [np.flatnonzero(labels == symbol) for symbol in dict.fromkeys(symbols)]


def _match_operation(groups, rel, mat, cutoff):
    """按元素分块配对；重复占用同一原子不能作为有效的对称操作。"""
    img = rel @ mat.T
    permutation = np.empty(len(rel), dtype=int)
    cutoff_squared = cutoff * cutoff
    for indices in groups:
        reference = rel[indices]
        if len(indices)>256:
            axis=int(np.ptp(reference,axis=0).argmax())
            order=np.argsort(reference[:,axis],kind="stable")
            coord=reference[order,axis]
            target=img[indices,axis]
            lo=np.searchsorted(coord,np.nextafter(target-cutoff,-np.inf))
            hi=np.searchsorted(coord,np.nextafter(target+cutoff,np.inf),side="right")
            if (lo>=hi).any():
                return None
            for source,a,b in zip(indices,lo,hi):
                subset=np.sort(order[a:b])
                d=reference[subset]-img[source]
                d2=np.einsum("ij,ij->i",d,d)
                best=int(d2.argmin())
                if d2[best]>cutoff_squared:
                    return None
                permutation[source]=indices[subset[best]]
            if len(np.unique(permutation[indices]))!=len(indices):
                return None
            continue
        chunk_size = max(1, min(128, 65536 // len(indices)))
        for start in range(0, len(indices), chunk_size):
            source = indices[start:start + chunk_size]
            delta = img[source, None] - reference
            squared = np.einsum("ijk,ijk->ij", delta, delta)
            nearest = squared.argmin(axis=1)
            if squared[np.arange(len(source)), nearest].max() > cutoff_squared:
                return None
            permutation[source] = indices[nearest]
        if len(np.unique(permutation[indices])) != len(indices):
            return None
    return permutation


def _projection(groups, rel, ops, tolerance, *, permutations_out=None):
    """逐个验证操作、计算群平均，再检验所得坐标与原子置换相容。"""
    if not ops:
        return None
    accum = rel.copy()
    matches = []
    for op in ops[1:]:
        match = _match_operation(groups, rel, op, tolerance)
        if match is None:
            return None
        matches.append(match)
        accum += rel[match] @ op
    projected = accum / len(ops)
    numerical_error = 1e-9 * max(1.0, float(np.abs(rel).max()))
    for op, match in zip(ops[1:], matches):
        if np.abs(projected @ op.T - projected[match]).max() > numerical_error:
            return None
    # Detection is invariant to length scale. A short original distance on
    # an already symmetric input is not a new coincidence. Never permit a
    # projection to introduce a clash, and always reject coincident points.
    if has_collisions(projected) and (
        np.max(np.abs(projected - rel)) > numerical_error or has_collisions(projected, numerical_error)
    ):
        return None
    if permutations_out is not None:
        permutations_out.extend([np.arange(len(rel)), *matches])
    return projected


def has_collisions(points, cutoff=0.4):
    """拒绝任何元素间的重叠。与编辑器推断成键的最小原子间距一致。"""
    if len(points) < 2:
        return False
    axis = int(np.argmax(np.ptp(points, axis=0)))
    ordered = points[np.argsort(points[:, axis])]
    col = ordered[:, axis]
    ends = np.searchsorted(col, col + cutoff)
    for i in np.flatnonzero(ends > np.arange(1, len(points) + 1)):
        delta = ordered[i + 1:ends[i]] - ordered[i]
        if np.any(np.einsum("ij,ij->i", delta, delta) < cutoff * cutoff):
            return True
    return False


def _alignment(projected, rel):
    # 仅允许正旋转。固定质心，最小化全体原子的平方位移。
    left, _, right = np.linalg.svd(projected.T @ rel)
    if np.linalg.det(left @ right) < 0:
        left[:, -1] *= -1
    return left @ right


def _fit_axes(groups, rel, pg, axis, secondary, tolerance):
    """粗轴只用于找置换。交替群平均与刚体拟合后，按原容差重新验证每个操作。"""
    ops = _group_operations(pg, axis, secondary)
    projected = _projection(groups, rel, ops, tolerance * 2)
    if projected is None:
        return None
    if np.max(np.abs(projected - rel)) > min(tolerance / 4, 1e-10):
        rotation = np.eye(3)
        for _ in range(6):
            fit = _alignment(projected, rel)
            if np.max(np.abs(fit - np.eye(3))) < 1e-10:
                break
            rotation = rotation @ fit
            new_ops = [rotation.T @ op @ rotation for op in ops]
            projected = _projection(groups, rel, new_ops, tolerance * 2)
            if projected is None:
                return None
        axis, secondary = axis @ rotation, secondary @ rotation
        projected = _projection(groups, rel, _group_operations(pg, axis, secondary), tolerance)
    if projected is None:
        return None
    return axis, secondary, projected


def _shell_axes(symbols, rel, tolerance):
    """从同元素等半径壳层提取二重轴及镜面法向。用一个代表原子限制枚举量。"""
    radii = np.linalg.norm(rel, axis=1)
    noncentral = np.flatnonzero(radii > tolerance)
    if not len(noncentral):
        return
    k = noncentral[radii[noncentral].argmax()]
    shell = rel[(np.abs(radii - radii[k]) <= 2 * tolerance) & (np.asarray(symbols) == symbols[k])]
    checked = []
    # 等价的 a、b 经二重旋转互换时，轴平行 a+b；经镜面反射互换时，法向平行 a-b。
    # 补充第二个非共线代表，覆盖第一代表恰与某二重轴垂直的情形。
    anchor = rel[k]
    second = shell[np.argmax(np.linalg.norm(np.cross(shell, anchor), axis=1))]
    for vec in (anchor, second):
        for candidate in (vec + shell[:120], vec - shell[:120]):
            for v in candidate:
                length = np.linalg.norm(v)
                if length <= max(tolerance, 1e-9):
                    continue
                u = v / length
                if any(abs(u @ previous) > 1 - 1e-9 for previous in checked):
                    continue
                checked.append(u)
                yield u


def _polyhedral_fit(groups, rel, candidates, has_i, tolerance):
    """从近似正交的二重轴建架。四面体、八面体、二十面体群都含有 D2。"""
    axes = []
    largest = max(map(len, groups))
    for u in candidates:
        if _match_operation(groups, rel, _rot_matrix(u, math.pi), 2 * tolerance) is None:
            continue
        for a in axes:
            if abs(u @ a) > 0.12:
                continue
            frame, _, right = np.linalg.svd(np.column_stack((a, u)), full_matrices=False)
            p, q = (frame @ right).T
            if largest >= 12:
                for principal, secondary in ((p, q), (q, p)):
                    for pg in (("Ih", "I") if has_i else ("I",)):
                        fitted = _fit_axes(groups, rel, pg, principal, secondary, tolerance)
                        if fitted is not None:
                            return pg, *fitted
            for pg in (("Oh", "O", "Th", "Td", "T") if has_i else ("O", "Td", "T")):
                fitted = _fit_axes(groups, rel, pg, p, q, tolerance)
                if fitted is not None:
                    return pg, *fitted
        axes.append(u)
    return None


def _subgroups_of(pg: str) -> list[str]:
    """给出指定点群的全部常用合法子群（从高到低排列，方便用户降低对称性）。"""
    table = {
        "Ih": ["Ih", "I", "Th", "T", "D5d", "D3d", "D2h", "D5", "D3", "D2", "C5v",
               "C3v", "C2v", "C2h", "S10", "S6", "C5", "C3", "C2", "Ci", "Cs", "C1"],
        "I": ["I", "T", "D5", "D3", "D2", "C5", "C3", "C2", "C1"],
        "Oh": ["Oh", "O", "Th", "Td", "T", "D4h", "D3d", "D2h", "D2d", "D4", "D3", "D2",
               "C4h", "C4v", "C3v", "C2h", "C2v", "S6", "S4", "C4", "C3", "C2", "Ci", "Cs", "C1"],
        "O": ["O", "T", "D4", "D3", "D2", "C4", "C3", "C2", "C1"],
        "Th": ["Th", "T", "D2h", "D2", "C2h", "C2v", "S6", "C3", "C2", "Ci", "Cs", "C1"],
        "Td": ["Td", "T", "D2d", "D2", "C3v", "C2v", "S4", "C3", "C2", "Cs", "C1"],
        "T": ["T", "D2", "C3", "C2", "C1"],
        "D∞h": ["D∞h", "C∞v", "D2h", "D2", "C2v", "C2h", "C2", "Ci", "Cs", "C1"],
        "C∞v": ["C∞v", "C2v", "C2", "Cs", "C1"],
        "Ci": ["Ci", "C1"],
        "Cs": ["Cs", "C1"],
        "C1": ["C1"],
    }
    if pg in table:
        return table[pg]
    improper = re.fullmatch(r"S(\d+)", pg)
    if improper:
        n = int(improper[1])
        rotations = [f"C{k}" for k in range(n // 2, 1, -1) if n % (2 * k) == 0]
        sub = [f"S{k}" for k in range(n, 2, -2) if n % k == 0 and n // k % 2]
        return sub + rotations + (["Ci"] if n % 4 == 2 else []) + ["C1"]
    m = re.fullmatch(r"([CD])(\d+)([vhd]?)", pg)
    if m:
        family, n, suffix = m[1], int(m[2]), m[3]
        sub = [pg]
        for k in range(n, 1, -1):
            if n % k:
                continue
            if family == "D":
                if suffix == "h":
                    sub.append(f"D{k}h")
                if (suffix == "d" and (n // k) % 2) or (suffix == "h" and not (n // k) % 2):
                    sub.extend([f"D{k}d", f"S{2*k}"])
                sub.append(f"D{k}")
            if suffix == "h":
                sub.append(f"C{k}h")
                if n % (2 * k) == 0:
                    sub.append(f"S{2*k}")
            if suffix == "v" or (family == "D" and suffix):
                sub.append(f"C{k}v")
            sub.append(f"C{k}")
        if family == "D":
            if suffix == "h":
                sub.append("C2v")
                if n % 2 == 0:
                    sub.append("C2h")
            elif suffix == "d" and n % 2:
                sub.append("C2h")
            sub.append("C2")
        if (suffix == "h" and n % 2 == 0) or (suffix == "d" and n % 2):
            sub.append("Ci")
        if suffix:
            sub.append("Cs")
        return list(dict.fromkeys([*sub, "C1"]))
    return [pg, "C1"] if pg != "C1" else ["C1"]


def _plane_directions(groups, rel, axis, tolerance):
    """用最远轴外原子与同类原子的角平分线确定镜面与横向二重轴。"""
    heights = rel @ axis
    radial = rel - heights[:, None] * axis
    radii = np.linalg.norm(radial, axis=1)
    anchor = int(radii.argmax())
    indices = next(indices for indices in groups if anchor in indices)
    nearby = indices[
        (np.abs(radii[indices] - radii[anchor]) <= tolerance)
        & (np.abs(np.abs(heights[indices]) - abs(heights[anchor])) <= tolerance)
    ]
    checked = []
    for i in nearby:
        sum_direction = radial[anchor] + radial[i]
        difference_direction = np.cross(axis, radial[anchor] - radial[i])
        # 投影接近反向时，用差向量的垂线避免相消。
        direction = max((sum_direction, difference_direction), key=np.linalg.norm)
        if (length := np.linalg.norm(direction)) < 1e-12:
            continue
        direction /= length
        if all(abs(direction @ previous) < 1 - 1e-9 for previous in checked):
            checked.append(direction)
            yield direction


def _axial_groups(groups, rel, axis, order, tolerance):
    """列出通过生成操作检验的轴向候选，群平均再检查全部操作。"""
    horizontal = _reflect_matrix(axis)
    has_horizontal = _match_operation(groups, rel, horizontal, tolerance) is not None
    perpendicular, mirrors = [], []
    for direction in _plane_directions(groups, rel, axis, tolerance):
        if _match_operation(groups, rel, _rot_matrix(direction, math.pi), tolerance) is not None:
            perpendicular.append(direction)
        normal = np.cross(axis, direction)
        if _match_operation(groups, rel, _reflect_matrix(normal), tolerance) is not None:
            mirrors.append(direction)
    for direction in perpendicular:
        if has_horizontal:
            yield f"D{order}h", direction
        if mirrors:
            yield f"D{order}d", direction
        yield f"D{order}", direction
    if has_horizontal:
        yield f"C{order}h", _perpendicular_to(axis)
    for direction in mirrors:
        yield f"C{order}v", direction
    improper = horizontal @ _rot_matrix(axis, math.pi / order)
    if _match_operation(groups, rel, improper, tolerance) is not None:
        yield f"S{2 * order}", _perpendicular_to(axis)
    yield f"C{order}", _perpendicular_to(axis)


def _perpendicular_to(axis):
    ref = np.eye(3)[np.abs(axis).argmin()]
    direction = np.cross(axis, ref)
    return direction / np.linalg.norm(direction)


def _is_linear(coords, axis, cutoff):
    radial = coords - (coords @ axis)[:, None] * axis
    return np.linalg.norm(radial, axis=1).max() <= cutoff


from functools import lru_cache
from copy import deepcopy


@lru_cache(maxsize=12)
def _cached_detection(symbols, raw, tolerance):
    return _detect_point_group(symbols,np.frombuffer(raw,dtype=np.float64).reshape(-1,3),tolerance)


def detect_point_group(symbols, coords, tolerance=.05):
    pts=np.asarray(coords,dtype=np.float64)
    if pts.shape!=(len(symbols),3) or len(symbols)>4096:
        return _detect_point_group(symbols,pts,tolerance)
    return deepcopy(_cached_detection(tuple(symbols),pts.tobytes(),float(tolerance)))


def _detect_point_group(symbols: list[str], coords: np.ndarray,
                       tolerance: float = 0.05) -> SymmetryResult:
    """分析分子点群，返回已验证的最高点群及其常用合法子群。"""
    n = len(symbols)
    z, x = np.array([0., 0., 1.]), np.array([1., 0., 0.])
    if n == 0:
        return SymmetryResult("C1", ["C1"], z, x, np.zeros(3), tolerance, 0.0)
    pts = np.asarray(coords, dtype=np.float64)
    if pts.shape != (n, 3) or not np.isfinite(pts).all():
        raise ValueError("原子坐标必须为有限的三维坐标，且与元素列表一一对应。")
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("匹配容差必须为有限的非负数值。")
    if n == 1:
        return SymmetryResult("Kh", ["Kh"], z, x, pts[0].copy(), tolerance, 0.0)
    tolerance_floor = max(tolerance, np.finfo(float).eps * max(1.0, float(np.abs(pts).max())) * 16)
    symbols = [symbol.strip().capitalize() for symbol in symbols]
    masses = np.array([atomic_mass(symbol) or 1.0 for symbol in symbols])
    com = np.average(pts, axis=0, weights=masses)
    rel = pts - com
    groups = _element_groups(symbols)
    eigvals, eigvecs = np.linalg.eigh(rel.T @ (masses[:, None] * rel))
    normal, middle, long_axis = eigvecs.T
    has_inversion = _match_operation(groups, rel, -np.eye(3), tolerance_floor) is not None

    def result(pg, axis, secondary, projected):
        shifts = np.linalg.norm(rel - projected, axis=1)
        rmsd = float(np.sqrt(np.mean(shifts ** 2)))
        return SymmetryResult(pg, _subgroups_of(pg), axis, secondary, com, tolerance, rmsd,
                              float(shifts.max()))

    if _is_linear(rel, long_axis, tolerance_floor / 2):
        for pg in ("D∞h", "C∞v") if has_inversion else ("C∞v",):
            projected = _projection(groups, rel, _group_operations(pg, long_axis, middle), tolerance_floor)
            if projected is not None and _is_linear(projected, long_axis, 1e-9):
                return result(pg, long_axis, middle, projected)

    axes = [normal, long_axis, middle]
    # 球形转子的惯性轴不唯一。高阶群不成立时保留可验证的旋转轴和镜面。
    if eigvals[2] - eigvals[0] < 0.20 * eigvals[2]:
        extra = list(_shell_axes(symbols, rel, tolerance_floor))
        fitted = _polyhedral_fit(groups, rel, extra, has_inversion, tolerance_floor)
        if fitted is not None:
            return result(*fitted)
        axes.extend(extra)

    best_count = 1
    best = result("C1", normal, long_axis, rel)
    for axis in axes:
        # Off-axis orbits of a proper n-fold rotation contain n atoms.
        # Use divisors instead of scanning every order up to an arbitrary cap.
        radial = np.linalg.norm(np.cross(rel, axis), axis=1)
        counts = [int(np.count_nonzero(radial[ix] > tolerance_floor)) for ix in groups]
        candidates = set(range(2, min(12, max(counts)) + 1))
        # Include divisors of the largest off-axis population too, so small
        # displacements of an axial atom in a different group remain harmless.
        population = max(counts)
        for divisor in range(1, math.isqrt(population) + 1):
            if population % divisor == 0:
                candidates.update((divisor, population // divisor))
        for order in sorted((v for v in candidates if v > 1), reverse=True):
            if 4 * order <= best_count:
                break
            perm = _match_operation(
                groups, rel, _rot_matrix(axis, math.tau / order), 2 * tolerance_floor
            )
            if perm is None:
                continue
            if order > 12:
                # Small angles can map all atoms back onto themselves at loose
                # tolerance. Require a full orbit before constructing the group.
                start = int(radial.argmax())
                orbit = {start}
                cur = int(perm[start])
                while cur not in orbit and len(orbit) < order:
                    orbit.add(cur)
                    cur = int(perm[cur])
                if len(orbit) != order or cur != start:
                    continue
            for pg, secondary in _axial_groups(groups, rel, axis, order, 2 * tolerance_floor):
                count = len(_group_operations(pg, axis, secondary))
                if count <= best_count:
                    continue
                fitted = _fit_axes(groups, rel, pg, axis, secondary, tolerance_floor)
                if fitted is not None:
                    best = result(pg, *fitted)
                    best_count = count
    if best_count > 1:
        return best

    if has_inversion:
        projected = _projection(groups, rel, _group_operations("Ci", normal, long_axis), tolerance_floor)
        if projected is not None:
            return result("Ci", normal, long_axis, projected)
    for axis in axes:
        secondary = _perpendicular_to(axis)
        fitted = _fit_axes(groups, rel, "Cs", axis, secondary, tolerance_floor)
        if fitted is not None:
            return result("Cs", *fitted)
    return best


def _group_operations(pg: str, axis: np.ndarray, sec: np.ndarray) -> list[np.ndarray]:
    """生成目标点群的对称矩阵集合（覆盖 C/D/S/Td/Oh/D∞h/C∞v，用于坐标群平均对称化）。"""
    identity = np.eye(3)
    if pg in ("C1", "Kh"):
        return [identity]
    if pg == "Ci":
        return [identity, -identity]
    if pg == "Cs":
        return [identity, _reflect_matrix(axis)]

    u = axis / np.linalg.norm(axis)
    v = sec - (sec @ u) * u
    if np.linalg.norm(v) < 1e-9:
        v = _perpendicular_to(u)
    else:
        v /= np.linalg.norm(v)

    if pg in ("T", "Td", "Th", "O", "Oh", "I", "Ih"):
        frame = np.column_stack((u, v, np.cross(u, v)))
        ops = []
        for perm in permutations(range(3)):
            even = perm[1] == (perm[0] + 1) % 3
            if pg in ("T", "Th", "I", "Ih") and not even:
                continue
            for signs in product((1., -1.), repeat=3):
                if pg in ("T", "Td", "I", "Ih") and math.prod(signs) < 0:
                    continue
                if pg == "O" and even != (math.prod(signs) > 0):
                    continue
                ops.append(identity[list(perm)] * np.array(signs)[:, None])
        if pg in ("I", "Ih"):
            # 正二十面体顶点 (0, 1, φ) 给出五重轴，T 的五个陪集穷尽 60 个正旋转。
            vertex = np.array([0., 1., (math.sqrt(5) + 1) / 2])
            ops = [op @ _rot_matrix(vertex, k * math.tau / 5) for k in range(5) for op in ops]
            if pg == "Ih":
                ops += [-op for op in ops]
        return [frame @ op @ frame.T for op in ops]

    # 线性结构用 D2h / C2v 完成无穷群在轴向坐标上的投影。
    pg = {"C∞v": "C2v", "D∞h": "D2h"}.get(pg, pg)
    ms = re.fullmatch(r"S(\d+)", pg)
    if ms:
        n_ord = int(ms.group(1))
        if n_ord < 2 or n_ord % 2:
            raise ValueError(tr("无法识别目标点群。"))
        horizontal = _reflect_matrix(u)
        return [
            _rot_matrix(u, math.tau * k / n_ord) @ (horizontal if k % 2 else identity)
            for k in range(n_ord)
        ]

    m = re.fullmatch(r"([CD])(\d+)([vhd]?)", pg)
    if not m:
        raise ValueError(tr("无法识别目标点群。"))
    fam, n_ord, suf = m.group(1), int(m.group(2)), m.group(3)
    if n_ord < 2 or suf == ("v" if fam == "D" else "d"):
        raise ValueError(tr("无法识别目标点群。"))
    ops = [_rot_matrix(u, math.tau * k / n_ord) for k in range(n_ord)]
    if fam == "D":
        perpendicular = _rot_matrix(v, math.pi)
        ops += [op @ perpendicular for op in ops]
    if suf == "h":
        mirror = _reflect_matrix(u)
        ops += [op @ mirror for op in ops]
    elif suf in ("v", "d"):
        meridian = _rot_matrix(u, math.pi / (2 * n_ord)) @ v if suf == "d" else v
        mirror = _reflect_matrix(np.cross(u, meridian))
        ops += [op @ mirror for op in ops]
    return ops


def _subgroup_frames(parent, target):
    """从母群的操作中提取目标子群可使用的转轴及镜面。"""
    yield parent.principal_axis, parent.secondary_axis
    if target == parent.point_group or target in ("C1", "Ci", "C∞v", "D∞h"):
        return
    rotations, mirrors, improper = [], [], []
    for op in _group_operations(parent.point_group, parent.principal_axis, parent.secondary_axis)[1:]:
        trace = np.trace(op)
        _, vectors = np.linalg.eigh((op + op.T) / 2)
        if np.linalg.det(op) > 0:
            rotations.append((trace, vectors[:, -1]))
        elif math.isclose(trace, 1.0, abs_tol=1e-8):
            mirrors.append(vectors[:, 0])
        else:
            improper.append((trace, vectors[:, 0]))
    if target == "Cs":
        for normal in mirrors:
            yield normal, _perpendicular_to(normal)
        return
    m = re.fullmatch(r"([CDS])(\d+)([vhd]?)", target)
    if not m:
        return
    family, order, suffix = m.group(1), int(m.group(2)), m.group(3)
    trace = 2 * math.cos(math.tau / order) + (-1 if family == "S" else 1)
    for value, axis in improper if family == "S" else rotations:
        if not math.isclose(trace, value, abs_tol=1e-8):
            continue
        if family == "D":
            for secondary_trace, secondary in rotations:
                if math.isclose(secondary_trace, -1.0, abs_tol=1e-8) and abs(axis @ secondary) < 1e-8:
                    yield axis, secondary
        elif suffix == "v":
            for normal in mirrors:
                if abs(axis @ normal) < 1e-8:
                    yield axis, np.cross(normal, axis)
        else:
            yield axis, _perpendicular_to(axis)


@dataclass
class _TargetFit:
    axis: np.ndarray
    secondary: np.ndarray
    ops: list[np.ndarray]
    perms: list[np.ndarray]
    positions: np.ndarray
    rmsd: float
    max_shift: float


def _fit_target(symbols, pts, parent, target):
    """识别、预览、实际投影和建立约束共用同一组通过验证的原子置换。"""
    if target not in parent.candidates:
        return None
    rel = pts - parent.com
    groups = _element_groups([s.strip().capitalize() for s in symbols])
    tol = max(parent.tolerance, np.finfo(float).eps * max(1., float(np.abs(pts).max())) * 16)
    best = None
    tried = set()
    for axis, secondary in _subgroup_frames(parent, target):
        ops = _group_operations(target, axis, secondary)
        # 同一子群可有多个嵌入，例如 Oh 下的三根四重轴。按位移选取，等价时保留首个。
        key = frozenset(tuple(op.round(9).flat) for op in ops)
        if key in tried:
            continue
        tried.add(key)
        perms = []
        projected = _projection(groups, rel, ops, tol, permutations_out=perms)
        if projected is None:
            continue
        if target in ("D∞h", "C∞v") and not _is_linear(projected, axis, 1e-9):
            continue
        shifts = np.linalg.norm(projected - rel, axis=1)
        rmsd = float(np.sqrt(np.mean(shifts ** 2)))
        if best is None or rmsd < best.rmsd - 1e-10:
            best = _TargetFit(axis, secondary, ops, perms, projected + parent.com,
                              rmsd, float(shifts.max()))
            if best.max_shift < 1e-10:
                break
    return best


def symmetrize(symbols: list[str], coords: np.ndarray, target_pg: str, *,
               tolerance: float = 0.15) -> np.ndarray:
    """将当前几何投影到指定点群，保留原子顺序、质心与空间朝向。"""
    pts = np.asarray(coords, dtype=np.float64)
    det = detect_point_group(symbols, pts, tolerance=tolerance)
    if target_pg == "C1" or (target_pg == "Kh" and len(symbols) == 1):
        return pts.copy()
    fit = _fit_target(symbols, pts, det, target_pg) if len(symbols) > 1 else None
    if fit is None:
        raise ValueError(tr("当前容差内无法为目标点群建立一致的原子映射。"))
    return fit.positions


def _format_pg_html(pg: str) -> str:
    """将点群记号格式化为带规范化学下标的大号富文本（如 C2v -> C₂ᵥ）。"""
    if not pg or pg in ("—", "…", "正在识别…"):
        return f"<span style='font-size:22pt; font-weight:700;'>{pg}</span>"
    if len(pg) == 1:
        return f"<span style='font-size:24pt; font-weight:700;'>{pg}</span>"
    return (
        f"<span style='font-size:24pt; font-weight:700;'>{pg[0]}"
        f"<sub style='font-size:13pt; font-weight:700;'>{pg[1:]}</sub></span>"
    )


def _pg_rich_label(pg: str) -> str:
    if not pg or pg in ("—", "…"):
        return pg
    if len(pg) == 1:
        return pg
    return f"{pg[:1]}<sub>{pg[1:]}</sub>"


class _PgHeroCard(QFrame):
    """点群徽标主卡片：未约束时为静谧浅灰卡，激活约束时渲染四边向纯白中心快速衰减的翡翠绿高级光晕。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._constrained = False
        self._glow_cache_key: tuple[int, int, int] | None = None
        self._glow_cache_pm: QPixmap | None = None
        self.setObjectName("pgHeroCard")

    def is_constrained(self) -> bool:
        return self._constrained

    def set_constrained(self, active: bool) -> None:
        val = bool(active)
        if self._constrained != val:
            self._constrained = val
            self.update()

    def _build_sdf_glow_pixmap(self, w: float, h: float, dpr: float, radius: float) -> QPixmap:
        pw = max(16, int(round(w * dpr)))
        ph = max(16, int(round(h * dpr)))
        key = (pw, ph, int(round(dpr * 100)))
        if self._glow_cache_key == key and self._glow_cache_pm is not None:
            return self._glow_cache_pm

        ys = (np.arange(ph, dtype=np.float32) + 0.5) / float(dpr)
        xs = (np.arange(pw, dtype=np.float32) + 0.5) / float(dpr)
        ax = np.abs(xs[None, :] - w * 0.5)
        ay = np.abs(ys[:, None] - h * 0.5)
        bx = max(1.0, w * 0.5 - 0.6 - radius)
        by = max(1.0, h * 0.5 - 0.6 - radius)
        qx = ax - bx
        qy = ay - by
        sdf = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0)) + np.minimum(np.maximum(qx, qy), 0.0) - radius
        inward = np.maximum(-sdf, 0.0)

        # 仅在贴近边框 1/5 短边跨度（约 12–18 px）内呈现极浅的清透淡翠绿，向内迅速衰减至纯白 (#FFFFFF)
        rim_px = max(9.0, min(w, h) * 0.20)
        t = np.clip(1.0 - inward / rim_px, 0.0, 1.0)
        mix = 0.078 * (t ** 2.6)

        buf = np.empty((ph, pw, 4), dtype=np.uint8)
        # Format_ARGB32 on little-endian x86_64 is [B, G, R, A]
        buf[..., 0] = np.round(255.0 - mix * (255.0 - 138.0)).astype(np.uint8)
        buf[..., 1] = np.round(255.0 - mix * (255.0 - 196.0)).astype(np.uint8)
        buf[..., 2] = np.round(255.0 - mix * (255.0 - 24.0)).astype(np.uint8)
        buf[..., 3] = 255
        qimg = QImage(buf.data, pw, ph, pw * 4, QImage.Format_ARGB32).copy()
        pm = QPixmap.fromImage(qimg)
        pm.setDevicePixelRatio(dpr)
        self._glow_cache_key = key
        self._glow_cache_pm = pm
        return pm

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        rect = QRectF(0.6, 0.6, max(10.0, w - 1.2), max(10.0, h - 1.2))
        radius = 8.5

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        if not self._constrained:
            p.fillPath(path, QColor(T.SURFACE_SUNKEN))
            p.setPen(QPen(QColor(T.LINE), 1.0))
            p.drawPath(path)
            p.end()
            return

        dpr = float(self.devicePixelRatioF() or 1.0)
        pm = self._build_sdf_glow_pixmap(w, h, dpr, radius)
        p.save()
        p.setClipPath(path)
        p.drawPixmap(0, 0, pm)
        p.restore()

        p.setPen(QPen(QColor(16, 185, 129, 138), 1.05))
        p.drawPath(path)
        p.end()


class SymmetryAnalyzerWidget(QWidget):
    """GaussView 风格点群识别、子群约束与几何对称化悬浮卡片。"""

    symmetrized = Signal(object, str)          # (new_coords_np, target_pg)
    constraint_changed = Signal(object)        # SymmetryConstraintSession

    def __init__(
        self,
        symbols: list[str] | None = None,
        coords: np.ndarray | None = None,
        parent=None,
        *,
        session=None,
    ):
        super().__init__(parent)
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QFrame
        from core import ui_tokens as T
        from display.ui_kit import (
            PrimaryButton, SecondaryButton, SegmentedControl, ToggleSwitch, make_font,
        )
        from .constraint import SymmetryConstraintSession, symmetry_elements_summary

        self._summary_fn = symmetry_elements_summary
        self.session: SymmetryConstraintSession = (
            session if session is not None else SymmetryConstraintSession()
        )
        # 打开点群工具默认启用点群对称性（与 GaussView 一致）
        if session is None:
            self.session.enabled = True

        self._symbols = list(symbols or [])
        self._coords = (
            np.array(coords, dtype=np.float64, copy=True)
            if coords is not None
            else np.empty((0, 3))
        )
        self._last: SymmetryResult | None = None
        self._request = None
        self._pending_analysis = None
        self._analysis_running = False
        self._target_tolerances: dict[str, float] = {}
        self._fits: dict[str, _TargetFit] = {}
        self.commit_projection = None
        self._syncing_controls = False

        self.setMinimumWidth(276)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("SymmetryAnalyzerWidget { background: transparent; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        # ---- 顶行：启用点群对称性开关 ----
        self.chk_enable = ToggleSwitch(tr("启用点群对称性"), self)
        self.chk_enable.setChecked(self.session.enabled)
        self.chk_enable.toggled.connect(self._on_enable_toggled)
        lay.addWidget(self.chk_enable)

        # ---- 当前点群徽标卡（未约束静谧灰底；激活约束时四边向内翡翠绿渐变 + 即时展示所约束点群） ----
        self._hero_card = _PgHeroCard(self)
        hv = QVBoxLayout(self._hero_card)
        hv.setContentsMargins(12, 8, 12, 9)
        hv.setSpacing(2)

        self._lbl_hero_cap = QLabel(tr("当前点群"), self._hero_card)
        self._lbl_hero_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_hero_cap.setFont(make_font(T.FONT_CAPTION, 500))
        self._lbl_hero_cap.setStyleSheet(
            f"color: {T.TEXT_3}; background: transparent; border: none;"
        )
        hv.addWidget(self._lbl_hero_cap)

        self.lbl_detected = QLabel("—", self._hero_card)
        self.lbl_detected.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_detected.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_detected.setStyleSheet(
            f"font-size: 22pt; font-weight: 700; color: {T.ACCENT};"
            " background: transparent; border: none;"
        )
        hv.addWidget(self.lbl_detected)

        self.lbl_elements = QLabel("", self._hero_card)
        self.lbl_elements.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_elements.setFont(make_font(T.FONT_CAPTION, 500))
        self.lbl_elements.setStyleSheet(
            f"color: {T.TEXT_2}; background: transparent; border: none;"
        )
        hv.addWidget(self.lbl_elements)

        self.lbl_status = QLabel(self._hero_card)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_status.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(
            f"font-size: 7.8pt; color: {T.TEXT_MUTED}; background: transparent; border: none;"
        )
        hv.addWidget(self.lbl_status)
        lay.addWidget(self._hero_card)

        # ---- 分区 1：单行直接点群约束（约束为 [点群/子群] [约束 / 取消约束]） ----
        self._constraint_box = QWidget(self)
        self._constraint_box.setObjectName("pgConstraintBox")
        self._constraint_box.setStyleSheet("QWidget#pgConstraintBox { background: transparent; }")
        con_row = QHBoxLayout(self._constraint_box)
        con_row.setContentsMargins(0, 0, 0, 0)
        con_row.setSpacing(6)

        lbl_con = QLabel(tr("约束为"), self._constraint_box)
        lbl_con.setFont(make_font(T.FONT_BODY, 500))
        lbl_con.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        con_row.addWidget(lbl_con)

        self.combo_constrain = QComboBox(self._constraint_box)
        self.combo_constrain.setFixedHeight(28)
        self.combo_constrain.setToolTip(tr("选择分子编辑期间要保持的点群或子群"))
        self.combo_constrain.currentIndexChanged.connect(self._on_constraint_ui_changed)
        con_row.addWidget(self.combo_constrain, 1)

        self.btn_constrain = SecondaryButton(tr("约束"), self._constraint_box)
        self.btn_constrain.setFixedHeight(28)
        self.btn_constrain.setMinimumWidth(68)
        self.btn_constrain.setToolTip(tr("开启或取消按所选点群约束分子编辑"))
        self.btn_constrain.clicked.connect(self._on_toggle_constrain)
        con_row.addWidget(self.btn_constrain)
        self.btn_reduce = self.btn_constrain  # 兼容旧属性引用
        lay.addWidget(self._constraint_box)

        div = QFrame(self)
        div.setFixedHeight(1)
        div.setStyleSheet(f"background: {T.LINE}; border: none;")
        lay.addWidget(div)

        # ---- 分区 2：近似高阶点群与对称化 ----
        self._sym_box = QWidget(self)
        self._sym_box.setObjectName("pgSymBox")
        self._sym_box.setStyleSheet("QWidget#pgSymBox { background: transparent; }")
        sb_lay = QVBoxLayout(self._sym_box)
        sb_lay.setContentsMargins(0, 0, 0, 0)
        sb_lay.setSpacing(6)

        lbl_sym_title = QLabel(tr("近似高阶点群与对称化"), self._sym_box)
        lbl_sym_title.setFont(make_font(T.FONT_CAPTION, 600))
        lbl_sym_title.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        sb_lay.addWidget(lbl_sym_title)

        # 识别容差（4 档分段控件 + 隐藏兼容 combo_tol）
        self.combo_tol = QComboBox(self)
        for _, label, val in TOLERANCE_LEVELS:
            self.combo_tol.addItem(tr(label), val)
        tol_idx = 1
        for idx, (_, _, val) in enumerate(TOLERANCE_LEVELS):
            if math.isclose(val, self.session.tolerance, abs_tol=1e-6):
                tol_idx = idx
                break
        self.combo_tol.setCurrentIndex(tol_idx)
        self.combo_tol.hide()
        self.combo_tol.currentIndexChanged.connect(self._on_combo_tol)

        self._seg_tol = SegmentedControl(
            [(key, tr(label.split()[0])) for key, label, _ in TOLERANCE_LEVELS],
            self._sym_box,
            compact=True,
        )
        self._seg_tol.setAccessibleName(tr("识别容差"))
        for key, label, _ in TOLERANCE_LEVELS:
            self._seg_tol.set_item_tooltip(key, tr(label))
        self._seg_tol.set_current(TOLERANCE_LEVELS[tol_idx][0], emit=False)
        self._seg_tol.currentChanged.connect(self._on_seg_tol)
        sb_lay.addWidget(self._seg_tol)

        target_row = QHBoxLayout()
        target_row.setContentsMargins(0, 0, 0, 0)
        target_row.setSpacing(6)
        self.combo_target = QComboBox(self._sym_box)
        self.combo_target.setFixedHeight(28)
        self.combo_target.setAccessibleName(tr("目标点群"))
        self.combo_target.setToolTip(tr("选择要立即投影对称化的目标点群（含近似高阶点群）"))
        target_row.addWidget(self.combo_target, 1)

        self.btn_sym = PrimaryButton(tr("对称化"), self._sym_box)
        self.btn_sym.setFixedHeight(28)
        self.btn_sym.clicked.connect(self._apply_symmetrize)
        target_row.addWidget(self.btn_sym)
        sb_lay.addLayout(target_row)
        self.lbl_preview = QLabel(self._sym_box)
        self.lbl_preview.setFont(make_font(T.FONT_CAPTION))
        self.lbl_preview.setWordWrap(True)
        self.lbl_preview.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.combo_target.currentIndexChanged.connect(self._preview_target)
        sb_lay.addWidget(self.lbl_preview)
        lay.addWidget(self._sym_box)

        # ---- 分区 3：实时追踪与成键选项 ----
        self.chk_track = ToggleSwitch(tr("始终实时追踪点群变化"), self)
        self.chk_track.setChecked(self.session.always_track)
        self.chk_track.toggled.connect(self._on_track_toggled)
        lay.addWidget(self.chk_track)

        self.chk_rebond = ToggleSwitch(tr("对称化后重新识别成键"), self)
        self.chk_rebond.setChecked(self.session.rebond_after_symmetrize)
        self.chk_rebond.toggled.connect(self._on_rebond_toggled)
        lay.addWidget(self.chk_rebond)

        self._sync_enabled_widgets()
        self.analyze()
        attach_retranslator(self)
        self._fit_language()

    def _fit_language(self):
        english = get_language() == "en_US"
        self.setMinimumWidth(372 if english else 276)
        self.btn_constrain.setMinimumWidth(108 if english else 82)
        self.combo_constrain.setMinimumWidth(126 if english else 100)

    def on_language_changed(self):
        self._fit_language()
        # Keep the selected target, the active constraint and any preview intact.
        if self._last is None:
            return
        for combo in (self.combo_constrain, self.combo_target):
            for i in range(combo.count()):
                pg = combo.itemData(i)
                if pg not in self._last.candidates:
                    text = tr("{pg}（近似 · {tol:.2f} Å）", pg=pg, tol=self._target_tolerances[pg])
                else:
                    tag = tr("当前") if combo is self.combo_constrain else tr("当前最高")
                    text = tr("{pg}（{tag}）", pg=pg, tag=tag if pg == self._last.point_group else tr("子群"))
                combo.setItemText(i, text)
        self._preview_target()
        self._refresh_hero_display()
        self._update_constrain_btn()
        self._update_reduce_btn()

    def _sync_enabled_widgets(self) -> None:
        on = self.chk_enable.isChecked()
        self._constraint_box.setEnabled(on)
        self._sym_box.setEnabled(on)
        self.chk_track.setEnabled(on)
        self.chk_rebond.setEnabled(on)

    def _on_enable_toggled(self, enabled: bool) -> None:
        self.session.enabled = bool(enabled)
        self._sync_enabled_widgets()
        if not enabled:
            self.session.release()
        self._refresh_hero_display()
        self._update_constrain_btn()
        self.constraint_changed.emit(self.session)

    def _on_constraint_ui_changed(self, _idx: int) -> None:
        if self._syncing_controls:
            return
        self._update_constrain_btn()

    def _refresh_hero_display(self, status: str | None = None) -> None:
        """同步主卡片点群符号、对称元素摘要及激活约束时的翡翠绿向内渐变视觉状态。"""
        constraining = self.session.is_constraining()
        self._hero_card.set_constrained(constraining)
        if constraining:
            active_pg = self.session.constrained_pg
            self._lbl_hero_cap.setText(tr("已约束点群"))
            self._lbl_hero_cap.setStyleSheet(
                f"color: {T.SUCCESS_HOVER}; font-weight: 600; background: transparent; border: none;"
            )
            self.lbl_detected.setStyleSheet(
                f"font-size: 22pt; font-weight: 700; color: {T.SUCCESS_HOVER};"
                " background: transparent; border: none;"
            )
            self.lbl_detected.setText(_pg_rich_label(active_pg))
            self.lbl_elements.setStyleSheet(
                f"color: {T.SUCCESS_PRESSED}; background: transparent; border: none;"
            )
            self.lbl_elements.setText(self._summary_fn(active_pg))
            self.lbl_status.setStyleSheet(
                f"font-size: 7.8pt; color: {T.SUCCESS_HOVER}; background: transparent; border: none;"
            )
            if status is not None:
                self.lbl_status.setText(status)
            elif self._last is not None and self._last.point_group != active_pg:
                self.lbl_status.setText(tr("已约束为 {active}（几何识别 {pg}）", active=active_pg, pg=self._last.point_group))
            else:
                self.lbl_status.setText(tr("已约束为 {active}", active=active_pg))
        else:
            self._lbl_hero_cap.setText(tr("当前点群"))
            self._lbl_hero_cap.setStyleSheet(
                f"color: {T.TEXT_3}; background: transparent; border: none;"
            )
            self.lbl_detected.setStyleSheet(
                f"font-size: 22pt; font-weight: 700; color: {T.ACCENT};"
                " background: transparent; border: none;"
            )
            self.lbl_elements.setStyleSheet(
                f"color: {T.TEXT_2}; background: transparent; border: none;"
            )
            self.lbl_status.setStyleSheet(
                f"font-size: 7.8pt; color: {T.TEXT_MUTED}; background: transparent; border: none;"
            )
            if self._last is not None:
                pg = self._last.point_group
                self.lbl_detected.setText(_pg_rich_label(pg))
                self.lbl_elements.setText(self._summary_fn(pg))
                if status is not None:
                    self.lbl_status.setText(status)
                else:
                    self.lbl_status.setText(tr("{n} 原子 · 容差 {tol:.2f} Å", n=len(self._symbols), tol=self._last.tolerance))
            elif status is not None:
                self.lbl_status.setText(status)

    def _on_toggle_constrain(self) -> None:
        """按所选点群开启、切换或取消对称性约束，并即时更新主卡片显示与渐变激活态。"""
        if self._last is None or not self.btn_constrain.isEnabled():
            return
        sel_pg = str(self.combo_constrain.currentData() or "C1")
        already_same = (
            self.session.is_constraining()
            and self.session.constrained_pg == sel_pg
        )
        if already_same or sel_pg == "C1":
            self.session.release()
            status_msg = tr("已取消点群约束") if already_same else tr("当前选择为 C1（无对称性约束）")
        else:
            from .constraint import frame_from_fit

            fit = self._fits.get(sel_pg)
            if fit is None or fit.max_shift > 1e-7:
                self.combo_target.setCurrentIndex(self.combo_target.findData(sel_pg))
                self.lbl_status.setText(tr("请先对称化至 {pg}，再开启约束。", pg=sel_pg))
                return
            self.session.frame = frame_from_fit(self._last, sel_pg, fit)
            self.session.constrained_pg = sel_pg
            self.session.scope = "all"
            status_msg = None
        self._refresh_hero_display(status=status_msg)
        self._update_constrain_btn()
        self.constraint_changed.emit(self.session)

    def _update_constrain_btn(self) -> None:
        sel_pg = str(self.combo_constrain.currentData() or "C1")
        active_same = (
            self.session.is_constraining()
            and self.session.constrained_pg == sel_pg
        )
        if active_same:
            self.btn_constrain.setText(tr("取消约束"))
            self.btn_constrain.setStyleSheet(
                f"QPushButton {{ background: {T.SUCCESS_SOFT}; color: {T.SUCCESS_HOVER};"
                f" border: 1px solid {T.SUCCESS}; border-radius: 6px; padding: 3px 10px; font-weight: 600; }}"
                f"QPushButton:hover {{ background: {T.SURFACE}; border-color: {T.SUCCESS_HOVER}; }}"
            )
        else:
            if self.session.is_constraining():
                self.btn_constrain.setText(tr("解除约束") if sel_pg == "C1" else tr("切换约束"))
            else:
                self.btn_constrain.setText(tr("约束"))
            self.btn_constrain.setStyleSheet("")
        can_act = bool(self._last) and (sel_pg not in ("C1", "Kh") or self.session.is_constraining())
        self.btn_constrain.setEnabled(can_act)

    _update_reduce_btn = _update_constrain_btn

    def _on_track_toggled(self, on: bool) -> None:
        self.session.always_track = bool(on)
        self.constraint_changed.emit(self.session)

    def _on_rebond_toggled(self, on: bool) -> None:
        self.session.rebond_after_symmetrize = bool(on)
        self.constraint_changed.emit(self.session)

    def rebond_after_symmetrize(self) -> bool:
        return bool(self.chk_rebond.isChecked())

    def _on_seg_tol(self, key: str) -> None:
        for i, (k, _, _) in enumerate(TOLERANCE_LEVELS):
            if k == key:
                self.combo_tol.setCurrentIndex(i)
                break

    def _on_combo_tol(self, idx: int) -> None:
        if 0 <= idx < len(TOLERANCE_LEVELS):
            self._seg_tol.set_current(TOLERANCE_LEVELS[idx][0], emit=False)
            self.session.tolerance = float(TOLERANCE_LEVELS[idx][2])
        self.analyze()

    def _set_tol_enabled(self, enabled: bool) -> None:
        self.combo_tol.setEnabled(enabled)
        self._seg_tol.setEnabled(enabled)

    def set_structure(self, symbols: list[str], coords: np.ndarray):
        self._symbols = list(symbols)
        self._coords = np.array(coords, dtype=np.float64, copy=True)
        self.analyze()

    def analyze(self):
        self._request = object()
        self._pending_analysis = None
        self._last = None
        self._fits = {}
        self.combo_constrain.clear()
        self.btn_constrain.setEnabled(False)
        self._hero_card.set_constrained(False)
        self.lbl_preview.clear()
        self._target_tolerances.clear()
        self.combo_target.clear()
        self.combo_target.setEnabled(False)
        self.btn_sym.setEnabled(False)
        self._set_tol_enabled(True)
        self.lbl_status.clear()
        self.lbl_status.setToolTip("")
        if not self._symbols:
            self.session.release()
            self.session.current_pg = ""
            self.constraint_changed.emit(self.session)
            self.lbl_detected.setText("—")
            self.lbl_elements.setText("")
            return
        self.lbl_detected.setText("…")
        self.lbl_elements.setText("")
        self.lbl_status.setText(tr("正在识别点群…"))
        self._pending_analysis = (
            self._request, self._symbols, self._coords, float(self.combo_tol.currentData()),
        )
        self._run_pending_analysis()

    @staticmethod
    def _analyze_geometry(symbols, coords, tolerance):
        res = detect_point_group(symbols, coords, tolerance)
        # 先列当前容差下能建立一致置换的目标，再按较松档位查找可提升的点群。
        # 预览用同一坐标快照在工作线程中计算，避免主线程重复搜索子群。
        fits, tolerances = {}, {}
        for threshold in [tolerance] + [t for _, _, t in TOLERANCE_LEVELS if t > tolerance]:
            if threshold == tolerance:
                parent = res
            else:
                if res.point_group in ("Kh", "Oh", "Ih", "D∞h"):
                    break
                parent = detect_point_group(symbols, coords, threshold)
                if parent.point_group == res.point_group or res.point_group not in parent.candidates:
                    continue
            for pg in parent.candidates:
                if pg in fits or (threshold != tolerance and res.point_group not in _subgroups_of(pg)):
                    continue
                fit = _fit_target(symbols, coords, parent, pg)
                if fit is not None:
                    fits[pg] = fit
                    tolerances[pg] = threshold
        return res, fits, tolerances

    def _preview_target(self):
        pg = self.combo_target.currentData()
        fit = self._fits.get(pg)
        if fit is None:
            self.lbl_preview.clear()
            return
        self.btn_sym.setEnabled(pg not in ("C1", "Kh"))
        self.lbl_preview.setText(
            tr("RMSD {rmsd:.4f} Å  ·  最大 {shift:.4f} Å", rmsd=fit.rmsd, shift=fit.max_shift)
        )
        self.lbl_preview.setToolTip(tr("匹配容差 {tol:.2f} Å，保留原子顺序与质心。", tol=self._target_tolerances[pg]))

    def _run_pending_analysis(self):
        if self._analysis_running or self._pending_analysis is None:
            return
        request, symbols, coords, tolerance = self._pending_analysis
        self._pending_analysis = None
        self._analysis_running = True

        def done(result, error):
            if not isValid(self):
                return
            self._analysis_running = False
            if self._request is request:
                if error:
                    self.lbl_detected.setText("—")
                    self.lbl_elements.setText("")
                    self.lbl_status.setText(tr("点群识别失败"))
                    self.lbl_status.setToolTip(str(error))
                else:
                    self._display_result(*result)
            self._run_pending_analysis()
        run_in_background(self._analyze_geometry, (symbols, coords, tolerance), on_done=done)

    def _display_result(self, res, fits, tolerances, status=None):
        from .constraint import frame_from_fit

        self._last = res
        self._fits = fits
        self._target_tolerances = tolerances
        self.session.current_pg = res.point_group
        self.session.tolerance = float(res.tolerance)
        current = [pg for pg in res.candidates if pg in fits]
        active = self.session.constrained_pg
        if self.session.is_constraining():
            if active not in current or fits[active].max_shift > 1e-7:
                self.session.release()
                status = tr("当前结构不满足 {pg}，已解除约束。", pg=active)
            elif not self.session.matches_frame(self._symbols, self._coords):
                self.session.frame = frame_from_fit(res, active, fits[active])

        self._syncing_controls = True
        try:
            self.combo_constrain.clear()
            for pg in current:
                tag = tr("当前") if pg == res.point_group else tr("子群")
                self.combo_constrain.addItem(tr("{pg}（{tag}）", pg=pg, tag=tag), pg)
            if self.session.is_constraining():
                self.combo_constrain.setCurrentIndex(self.combo_constrain.findData(active))
        finally:
            self._syncing_controls = False

        self.combo_target.clear()
        for pg in fits:
            if pg not in current:
                self.combo_target.addItem(tr("{pg}（近似 · {tol:.2f} Å）", pg=pg, tol=tolerances[pg]), pg)
        for pg in current:
            tag = tr("当前最高") if pg == res.point_group else tr("子群")
            self.combo_target.addItem(tr("{pg}（{tag}）", pg=pg, tag=tag), pg)
        self.combo_target.setEnabled(bool(fits))
        self._preview_target()
        self._refresh_hero_display(status=status)
        self._update_reduce_btn()
        self.constraint_changed.emit(self.session)

    def _apply_symmetrize(self):
        target = self.combo_target.currentData()
        if not self.btn_sym.isEnabled() or target not in self._target_tolerances:
            return
        request = self._request = object()
        coords, symbols = self._coords, self._symbols
        target_tolerance = self._target_tolerances[target]
        tolerance = float(self.combo_tol.currentData())
        self.btn_sym.setEnabled(False)
        self.combo_target.setEnabled(False)
        self._set_tol_enabled(False)
        self.btn_constrain.setEnabled(False)
        self.lbl_status.setText(tr("正在计算对称化坐标…"))
        self.lbl_status.setToolTip("")

        def work():
            projected = symmetrize(symbols, coords, target, tolerance=target_tolerance)
            shift = float(np.linalg.norm(projected - coords, axis=1).max())
            return projected, shift, self._analyze_geometry(symbols, projected, tolerance)

        def done(result, error):
            if not isValid(self) or self._request is not request:
                return
            self.combo_target.setEnabled(True)
            self._set_tol_enabled(True)
            self.btn_sym.setEnabled(True)
            self._update_constrain_btn()
            if error:
                self.lbl_status.setText(tr("对称化失败"))
                self.lbl_status.setToolTip(str(error))
                return
            projected, shift, analysis = result
            if self.commit_projection is not None and not self.commit_projection(symbols, coords, projected, target):
                self.lbl_status.setText(tr("结构已更改，请重新识别。"))
                return
            if self._request is request:
                self._coords = projected
                self._display_result(*analysis, status=tr("已对称化至 {pg} · 最大位移 {shift:.4f} Å", pg=target, shift=shift))
            self.symmetrized.emit(projected.copy(), target)
        run_in_background(work, on_done=done)


def build_widget(
    symbols: list[str] | None = None,
    coords: np.ndarray | None = None,
    parent=None,
    *,
    session=None,
) -> SymmetryAnalyzerWidget:
    return SymmetryAnalyzerWidget(symbols, coords, parent=parent, session=session)
