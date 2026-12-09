# -*- coding: utf-8 -*-
"""modules.symmetry_analyzer —— 对称性设置与点群分析模块（对标 GV 但独立原创）。

核心特性（任务书 4.12.3）：
- 4 档容差限制：严格 (0.01 Å) / 标准 (0.05 Å) / 宽松 (0.15 Å) / 极松 (0.30 Å)；
- 真实三维点群识别：基于质心与主惯性矩轴识别线性分子（D∞h / C∞v）、多面体（Td / Oh）、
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
from core.i18n import tr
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
_PROMOTION_TOLERANCE = 0.35


@dataclass
class SymmetryResult:
    point_group: str
    candidates: list[str]      # 最高点群 + 合法子群（可放低选择）
    principal_axis: np.ndarray
    secondary_axis: np.ndarray
    com: np.ndarray
    tolerance: float
    rmsd: float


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


def _projection(groups, rel, ops, tolerance):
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
    # 避免将原本可区分的同类原子投影到重合位置。
    for indices in groups:
        points = projected[indices]
        order = np.argsort(points[:, 0])
        points = points[order]
        for i, point in enumerate(points[:-1]):
            stop = points[:, 0].searchsorted(point[0] + numerical_error, side="right")
            if stop > i + 1 and np.any(
                np.max(np.abs(points[i + 1:stop] - point), axis=1) <= numerical_error
            ):
                return None
    return projected


def _cubic_axes(symbols, groups, rel, has_i, tolerance):
    # 球形转子的惯性轴退化。由最内侧等价壳层的原子和边中点恢复分子的自身坐标系。
    radii = np.linalg.norm(rel, axis=1)
    noncentral = np.flatnonzero(radii > tolerance)
    if not len(noncentral):
        return None
    k = noncentral[radii[noncentral].argmin()]
    shell = rel[(np.abs(radii - radii[k]) <= tolerance) & (np.asarray(symbols) == symbols[k])][:24]
    candidates = list(shell) + [a + b for i, a in enumerate(shell) for b in shell[:i]]
    axes, checked = [], []
    order = 4 if has_i else 2
    angle = 2 * math.pi / order
    for v in candidates:
        length = np.linalg.norm(v)
        if length < tolerance:
            continue
        u = v / length
        if any(abs(u @ a) > 1 - 1e-9 for a in checked):
            continue
        checked.append(u)
        if _match_operation(groups, rel, _rot_matrix(u, angle), tolerance) is None:
            continue
        for a in axes:
            if abs(u @ a) > 0.1:
                continue
            # 对近似正交轴做对称校正，避免保留其中一根轴的全部误差。
            frame, _, right = np.linalg.svd(np.column_stack((a, u)), full_matrices=False)
            principal, secondary = (frame @ right).T
            cubic = "Oh" if has_i else "Td"
            ops = _group_operations(cubic, principal, secondary)
            projected = _projection(groups, rel, ops, tolerance)
            if projected is not None:
                return principal, secondary, projected
        axes.append(u)
    return None


def _subgroups_of(pg: str) -> list[str]:
    """给出指定点群的全部常用合法子群（从高到低排列，方便用户降低对称性）。"""
    table = {
        "Oh": ["Oh", "Td", "D4h", "D3d", "D2h", "D2d", "D4", "D3", "D2",
               "C4h", "C4v", "C3v", "C2h", "C2v", "S6", "S4", "C4", "C3", "C2", "Ci", "Cs", "C1"],
        "Td": ["Td", "D2d", "C3v", "C2v", "S4", "C3", "C2", "Cs", "C1"],
        "D∞h": ["D∞h", "C∞v", "D2h", "D2", "C2v", "C2h", "C2", "Ci", "Cs", "C1"],
        "C∞v": ["C∞v", "C2v", "C2", "Cs", "C1"],
        "D6h": ["D6h", "D6", "C6v", "C6h", "C6", "D3h", "D3d", "D2h", "C3v", "C2v", "Ci", "Cs", "C1"],
        "D6d": ["D6d", "D6", "C6v", "S12", "D3", "D2d", "D2", "C3v", "C2v",
                "S4", "C6", "C3", "C2", "Cs", "C1"],
        "D6": ["D6", "C6", "D3", "D2", "C3", "C2", "C1"],
        "C6v": ["C6v", "C6", "C3v", "C2v", "C3", "C2", "Cs", "C1"],
        "C6h": ["C6h", "C6", "C3h", "C2h", "Ci", "Cs", "C1"],
        "C6": ["C6", "C3", "C2", "C1"],
        "D5h": ["D5h", "D5", "C5v", "C5h", "C5", "C2v", "Cs", "C1"],
        "D5d": ["D5d", "D5", "C5v", "S10", "C5", "C2h", "C2", "Ci", "Cs", "C1"],
        "D5": ["D5", "C5", "C2", "C1"],
        "C5v": ["C5v", "C5", "Cs", "C1"],
        "C5h": ["C5h", "C5", "Cs", "C1"],
        "C5": ["C5", "C1"],
        "D4h": ["D4h", "D4", "C4v", "C4h", "C4", "D2h", "D2d", "C2v", "Ci", "Cs", "C1"],
        "D4d": ["D4d", "D4", "C4v", "S8", "D2", "C2v", "C4", "C2", "Cs", "C1"],
        "D4": ["D4", "C4", "D2", "C2", "C1"],
        "C4v": ["C4v", "C4", "C2v", "C2", "Cs", "C1"],
        "C4h": ["C4h", "C4", "C2h", "Ci", "Cs", "C1"],
        "C4": ["C4", "C2", "C1"],
        "D3h": ["D3h", "D3", "C3v", "C3h", "C3", "C2v", "Cs", "C1"],
        "D3d": ["D3d", "D3", "C3v", "S6", "C3", "C2h", "C2", "Ci", "Cs", "C1"],
        "D3": ["D3", "C3", "C2", "C1"],
        "C3v": ["C3v", "C3", "Cs", "C1"],
        "C3h": ["C3h", "C3", "Cs", "C1"],
        "C3": ["C3", "C1"],
        "D2h": ["D2h", "D2", "C2v", "C2h", "C2", "Ci", "Cs", "C1"],
        "D2d": ["D2d", "D2", "C2v", "S4", "C2", "Cs", "C1"],
        "D2": ["D2", "C2", "C1"],
        "C2v": ["C2v", "C2", "Cs", "C1"],
        "C2h": ["C2h", "C2", "Ci", "Cs", "C1"],
        "C2": ["C2", "C1"],
        "S4": ["S4", "C2", "C1"],
        "S6": ["S6", "C3", "Ci", "C1"],
        "S8": ["S8", "C4", "C2", "C1"],
        "S10": ["S10", "C5", "Ci", "C1"],
        "S12": ["S12", "S4", "C6", "C3", "C2", "C1"],
        "Ci": ["Ci", "C1"],
        "Cs": ["Cs", "C1"],
        "C1": ["C1"],
    }
    if pg in table:
        return table[pg]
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
        elif mirrors:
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


def detect_point_group(symbols: list[str], coords: np.ndarray,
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
        rmsd = float(np.sqrt(np.mean(np.sum((rel - projected) ** 2, axis=1))))
        return SymmetryResult(pg, _subgroups_of(pg), axis, secondary, com, tolerance, rmsd)

    if _is_linear(rel, long_axis, tolerance_floor / 2):
        for pg in ("D∞h", "C∞v") if has_inversion else ("C∞v",):
            projected = _projection(groups, rel, _group_operations(pg, long_axis, middle), tolerance_floor)
            if projected is not None and _is_linear(projected, long_axis, 1e-9):
                return result(pg, long_axis, middle, projected)

    # 球形转子的惯性轴不唯一，改用几何候选轴。
    if eigvals[2] - eigvals[0] < 0.1 * eigvals[2]:
        for pg in ("Oh", "Td") if has_inversion else ("Td",):
            axes = _cubic_axes(symbols, groups, rel, pg == "Oh", tolerance_floor)
            if axes is not None:
                return result(pg, *axes)

    best_count = 1
    best = result("C1", normal, long_axis, rel)
    for axis in (normal, long_axis, middle):
        for order in (6, 5, 4, 3, 2):
            if 4 * order <= best_count:
                break
            if _match_operation(groups, rel, _rot_matrix(axis, math.tau / order), tolerance_floor) is None:
                continue
            for pg, secondary in _axial_groups(groups, rel, axis, order, tolerance_floor):
                ops = _group_operations(pg, axis, secondary)
                if len(ops) <= best_count:
                    continue
                projected = _projection(groups, rel, ops, tolerance_floor)
                if projected is not None:
                    best = result(pg, axis, secondary, projected)
                    best_count = len(ops)
    if best_count > 1:
        return best

    if has_inversion:
        projected = _projection(groups, rel, _group_operations("Ci", normal, long_axis), tolerance_floor)
        if projected is not None:
            return result("Ci", normal, long_axis, projected)
    for axis in (normal, middle, long_axis):
        secondary = _perpendicular_to(axis)
        projected = _projection(groups, rel, _group_operations("Cs", axis, secondary), tolerance_floor)
        if projected is not None:
            return result("Cs", axis, secondary, projected)
    return best


def _group_operations(pg: str, axis: np.ndarray, sec: np.ndarray) -> list[np.ndarray]:
    """生成目标点群的对称矩阵集合（覆盖 C/D/S/Td/Oh/D∞h/C∞v，用于坐标群平均对称化）。"""
    identity = np.eye(3)
    if pg == "C1":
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

    if pg in ("Td", "Oh"):
        frame = np.column_stack((u, v, np.cross(u, v)))
        # 立方坐标系中操作只重排坐标并改变分量符号。
        return [
            frame @ (identity[list(perm)] * np.array(signs)[:, None]) @ frame.T
            for perm in permutations(range(3))
            for signs in product((1., -1.), repeat=3)
            if pg == "Oh" or math.prod(signs) > 0
        ]

    # 线性结构用 D2h / C2v 完成无穷群在轴向坐标上的投影。
    pg = {"C∞v": "C2v", "D∞h": "D2h"}.get(pg, pg)
    ms = re.fullmatch(r"S(\d+)", pg)
    if ms:
        n_ord = int(ms.group(1))
        if n_ord < 2 or n_ord % 2:
            raise ValueError("无法识别目标点群。")
        horizontal = _reflect_matrix(u)
        return [
            _rot_matrix(u, math.tau * k / n_ord) @ (horizontal if k % 2 else identity)
            for k in range(n_ord)
        ]

    m = re.fullmatch(r"([CD])(\d+)([vhd]?)", pg)
    if not m:
        raise ValueError("无法识别目标点群。")
    fam, n_ord, suf = m.group(1), int(m.group(2)), m.group(3)
    if n_ord < 2 or suf == ("v" if fam == "D" else "d"):
        raise ValueError("无法识别目标点群。")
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


def symmetrize(symbols: list[str], coords: np.ndarray, target_pg: str, *,
               tolerance: float = 0.15) -> np.ndarray:
    """将分子微调为严格满足目标点群 target_pg 的三维坐标（Reynolds 群平均投影）。"""
    pts = np.asarray(coords, dtype=np.float64)
    if len(symbols) <= 1 or target_pg == "C1":
        return pts.copy()
    det = detect_point_group(symbols, pts, tolerance=tolerance)
    rel = pts - det.com
    groups = _element_groups([symbol.strip().capitalize() for symbol in symbols])
    tolerance_floor = max(tolerance, np.finfo(float).eps * max(1.0, float(np.abs(pts).max())) * 16)
    for axis, secondary in _subgroup_frames(det, target_pg):
        ops = _group_operations(target_pg, axis, secondary)
        projected = _projection(groups, rel, ops, tolerance_floor)
        if projected is None:
            continue
        if target_pg in ("D∞h", "C∞v") and not _is_linear(projected, axis, 1e-9):
            continue
        # 群平均确定了对称构型；刚体叠合使投影后的分子尽量贴近原位置。
        # 限制为正旋转，并保留质心，尤其适用于从宽松容差提升点群。
        masses = np.asarray([atomic_mass(s) or 1.0 for s in symbols])
        projected = projected - np.average(projected, axis=0, weights=masses)
        left, _, right = np.linalg.svd(projected.T @ (masses[:, None] * rel))
        left[:, -1] *= np.linalg.det(left @ right)
        return projected @ (left @ right) + det.com
    raise ValueError("当前容差内无法为目标点群建立一致的原子映射。")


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
        self._syncing_controls = False

        self.setMinimumWidth(276)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("SymmetryAnalyzerWidget { background: transparent; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        # ---- 顶行：启用点群对称性开关 ----
        self.chk_enable = ToggleSwitch("启用点群对称性", self)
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

        lbl_con = QLabel("约束为", self._constraint_box)
        lbl_con.setFont(make_font(T.FONT_BODY, 500))
        lbl_con.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        con_row.addWidget(lbl_con)

        self.combo_constrain = QComboBox(self._constraint_box)
        self.combo_constrain.setFixedHeight(28)
        self.combo_constrain.setToolTip("选择建模期间要保持的点群或子群")
        self.combo_constrain.currentIndexChanged.connect(self._on_constraint_ui_changed)
        con_row.addWidget(self.combo_constrain, 1)

        self.btn_constrain = SecondaryButton("约束", self._constraint_box)
        self.btn_constrain.setFixedHeight(28)
        self.btn_constrain.setMinimumWidth(68)
        self.btn_constrain.setToolTip("开启或取消按所选点群约束分子编辑")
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

        lbl_sym_title = QLabel("近似高阶点群与对称化", self._sym_box)
        lbl_sym_title.setFont(make_font(T.FONT_CAPTION, 600))
        lbl_sym_title.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        sb_lay.addWidget(lbl_sym_title)

        # 识别容差（4 档分段控件 + 隐藏兼容 combo_tol）
        self.combo_tol = QComboBox(self)
        for _, label, val in TOLERANCE_LEVELS:
            self.combo_tol.addItem(label, val)
        tol_idx = 1
        for idx, (_, _, val) in enumerate(TOLERANCE_LEVELS):
            if math.isclose(val, self.session.tolerance, abs_tol=1e-6):
                tol_idx = idx
                break
        self.combo_tol.setCurrentIndex(tol_idx)
        self.combo_tol.hide()
        self.combo_tol.currentIndexChanged.connect(self._on_combo_tol)

        self._seg_tol = SegmentedControl(
            [(key, label.split()[0]) for key, label, _ in TOLERANCE_LEVELS],
            self._sym_box,
            compact=True,
        )
        self._seg_tol.setAccessibleName("识别容差")
        for key, label, _ in TOLERANCE_LEVELS:
            self._seg_tol.set_item_tooltip(key, label)
        self._seg_tol.set_current(TOLERANCE_LEVELS[tol_idx][0], emit=False)
        self._seg_tol.currentChanged.connect(self._on_seg_tol)
        sb_lay.addWidget(self._seg_tol)

        target_row = QHBoxLayout()
        target_row.setContentsMargins(0, 0, 0, 0)
        target_row.setSpacing(6)
        self.combo_target = QComboBox(self._sym_box)
        self.combo_target.setFixedHeight(28)
        self.combo_target.setAccessibleName("目标点群")
        self.combo_target.setToolTip("选择要立即投影对称化的目标点群（含近似高阶点群）")
        target_row.addWidget(self.combo_target, 1)

        self.btn_sym = PrimaryButton("对称化", self._sym_box)
        self.btn_sym.setFixedHeight(28)
        self.btn_sym.clicked.connect(self._apply_symmetrize)
        target_row.addWidget(self.btn_sym)
        sb_lay.addLayout(target_row)
        lay.addWidget(self._sym_box)

        # ---- 分区 3：实时追踪与成键选项 ----
        self.chk_track = ToggleSwitch("始终实时追踪点群变化", self)
        self.chk_track.setChecked(self.session.always_track)
        self.chk_track.toggled.connect(self._on_track_toggled)
        lay.addWidget(self.chk_track)

        self.chk_rebond = ToggleSwitch("对称化后重新识别成键", self)
        self.chk_rebond.setChecked(self.session.rebond_after_symmetrize)
        self.chk_rebond.toggled.connect(self._on_rebond_toggled)
        lay.addWidget(self.chk_rebond)

        self._sync_enabled_widgets()
        self.analyze()

    def _sync_enabled_widgets(self) -> None:
        on = self.chk_enable.isChecked()
        self._constraint_box.setEnabled(on)
        self._sym_box.setEnabled(on)
        self.chk_track.setEnabled(on)
        self.chk_rebond.setEnabled(on)

    def _on_enable_toggled(self, enabled: bool) -> None:
        self.session.enabled = bool(enabled)
        self._sync_enabled_widgets()
        if enabled:
            self.session.refresh_frame(self._symbols, self._coords)
        else:
            self.session.frame = None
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
                self.lbl_status.setText(f"已约束为 {active_pg}（几何识别 {self._last.point_group}）")
            else:
                self.lbl_status.setText(f"已约束为 {active_pg}")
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
                    self.lbl_status.setText(f"{len(self._symbols)} 原子 · 容差 {self._last.tolerance:.2f} Å")
            elif status is not None:
                self.lbl_status.setText(status)

    def _on_toggle_constrain(self) -> None:
        """按所选点群开启、切换或取消对称性约束，并即时更新主卡片显示与渐变激活态。"""
        if self.combo_constrain.count() == 0:
            return
        sel_pg = str(self.combo_constrain.currentData() or "C1")
        already_same = (
            self.session.is_constraining()
            and self.session.constrained_pg == sel_pg
        )
        if already_same or sel_pg == "C1":
            self.session.constrained_pg = "C1"
            self.session.scope = "none"
            self.session.frame = None
            status_msg = tr("已取消点群约束") if already_same else "当前选择为 C1（无对称性约束）"
        else:
            self.session.constrained_pg = sel_pg
            self.session.scope = "all"
            self.session.refresh_frame(self._symbols, self._coords)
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
        can_act = bool(self._last) and (sel_pg != "C1" or self.session.is_constraining())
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
        self._target_tolerances.clear()
        self.combo_target.clear()
        self.combo_target.setEnabled(False)
        self.btn_sym.setEnabled(False)
        self._set_tol_enabled(True)
        self.lbl_status.clear()
        self.lbl_status.setToolTip("")
        if not self._symbols:
            self._hero_card.set_constrained(False)
            self.lbl_detected.setText("—")
            self.lbl_elements.setText("")
            return
        self.lbl_detected.setText("…")
        self.lbl_elements.setText("")
        self.lbl_status.setText("正在识别点群…")
        self._pending_analysis = (
            self._request, self._symbols, self._coords, float(self.combo_tol.currentData()),
        )
        self._run_pending_analysis()

    @staticmethod
    def _analyze_geometry(symbols, coords, tolerance):
        res = detect_point_group(symbols, coords, tolerance)
        if res.point_group in ("Kh", "Oh", "Td", "D∞h") or tolerance >= _PROMOTION_TOLERANCE:
            return res, res
        return res, detect_point_group(symbols, coords, _PROMOTION_TOLERANCE)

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
                    self.lbl_status.setText("点群识别失败")
                    self.lbl_status.setToolTip(str(error))
                else:
                    self._display_result(*result)
            self._run_pending_analysis()
        run_in_background(self._analyze_geometry, (symbols, coords, tolerance), on_done=done)

    def _display_result(self, res, hi, status=None):
        self._last = res
        pg = res.point_group

        # 1. 更新「约束至子群」列表（当前最高点群及其合法子群）
        prev_con = self.session.constrained_pg
        was_constraining = self.session.is_constraining()
        self._syncing_controls = True
        try:
            self.combo_constrain.clear()
            for sub in res.candidates:
                tag = "（当前）" if sub == pg else "（子群）"
                self.combo_constrain.addItem(f"{sub} {tag}", sub)
            idx_con = self.combo_constrain.findData(prev_con)
            if idx_con >= 0:
                self.combo_constrain.setCurrentIndex(idx_con)
            else:
                self.combo_constrain.setCurrentIndex(0)
                if was_constraining:
                    self.session.scope = "none"
                    self.session.frame = None
                self.session.constrained_pg = str(self.combo_constrain.currentData() or "C1")
        finally:
            self._syncing_controls = False

        # 2. 更新「近似高阶点群 / 对称化」目标列表
        self.combo_target.clear()
        self._target_tolerances.clear()
        if hi.point_group != res.point_group and res.point_group in hi.candidates:
            for cand in hi.candidates:
                if cand not in res.candidates:
                    self.combo_target.addItem(f"{cand}（近似高阶）", cand)
                    self._target_tolerances[cand] = hi.tolerance
        for cand in res.candidates:
            if cand not in self._target_tolerances:
                tag = "（当前最高）" if cand == res.point_group else "（子群）"
                self.combo_target.addItem(f"{cand} {tag}", cand)
                self._target_tolerances[cand] = res.tolerance

        self.combo_target.setEnabled(True)
        self.btn_sym.setEnabled(len(self._symbols) > 1)

        self.session.current_pg = pg
        self.session.tolerance = float(res.tolerance)
        if self.session.is_constraining():
            self.session.refresh_frame(self._symbols, self._coords)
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
        self.lbl_status.setText("正在计算对称化坐标…")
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
            if error:
                self.lbl_status.setText("对称化失败")
                self.lbl_status.setToolTip(str(error))
                return
            self._coords, shift, analysis = result
            self.session.constrained_pg = target
            self._display_result(*analysis, status=f"已对称化至 {target} · 最大位移 {shift:.4f} Å")
            self.symmetrized.emit(self._coords.copy(), target)
        run_in_background(work, on_done=done)


def build_widget(
    symbols: list[str] | None = None,
    coords: np.ndarray | None = None,
    parent=None,
    *,
    session=None,
) -> SymmetryAnalyzerWidget:
    return SymmetryAnalyzerWidget(symbols, coords, parent=parent, session=session)
