# -*- coding: utf-8 -*-
"""vendor.orcaview.grid —— 固定物理步长正交网格（density_viewer / orbital_viewer 共用）。

设计原则（2026-11-25 老板勘误）：
- 网格精细度必须按「物理步长（Å）」定义，而不是把整个分子硬塞进固定总点数！
- 这样小分子（水）和大分子（紫杉醇等）在相同档位下拥有完全一致的物理分辨率（Å/格点），
  不再出现大分子等值面严重粗糙的现象；仅保留极高的防内存溢出安全上限（4500 万格点）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass
class Grid:
    origin: np.ndarray
    step: float
    shape: tuple[int, int, int]
    axes: np.ndarray | None = None  # 可选 3×3 各向异性步长矩阵（行=各轴向量 Å，用于 .cube）

    @property
    def size(self) -> int:
        return self.shape[0] * self.shape[1] * self.shape[2]

    def axis(self, i: int) -> np.ndarray:
        st = float(self.axes[i, i]) if self.axes is not None else self.step
        return self.origin[i] + np.arange(self.shape[i]) * st

    def world(self, idx: np.ndarray) -> np.ndarray:
        """网格下标坐标 (N,3) → 世界坐标 Å（同时支持等距与 .cube 各向异性晶胞）。"""
        idx = np.asarray(idx, dtype=np.float64)
        if self.axes is not None:
            return self.origin + idx @ self.axes
        return self.origin + idx * self.step

    def index(self, world: np.ndarray) -> np.ndarray:
        """世界坐标 Å (N,3) → 网格连续下标（可做三线性插值）。"""
        delta = np.asarray(world, dtype=np.float64) - self.origin
        if self.axes is not None:
            return delta @ np.linalg.inv(self.axes)
        return delta / self.step


# 按固定物理距离（Å）定义精细度：大分子与小分子在同档位下保持严格一致的物理分辨率；
# 配合原生 C++20 块跳等值面引擎（ov_iso.dll），即便是 500 万+ 格点也能 ~12 ms 实时响应。
GRID_QUALITY = {
    "low": {"step": 0.20, "min_step": 0.20, "max_points": 3_000_000, "target_axis": 0},
    "medium": {"step": 0.12, "min_step": 0.12, "max_points": 8_000_000, "target_axis": 0},
    "high": {"step": 0.08, "min_step": 0.08, "max_points": 20_000_000, "target_axis": 0},
    "ultra_high": {"step": 0.055, "min_step": 0.055, "max_points": 45_000_000, "target_axis": 0},
    # 向后兼容旧键名
    "standard": {"step": 0.20, "min_step": 0.20, "max_points": 3_000_000, "target_axis": 0},
    "fine": {"step": 0.12, "min_step": 0.12, "max_points": 8_000_000, "target_axis": 0},
    "ultra": {"step": 0.08, "min_step": 0.08, "max_points": 20_000_000, "target_axis": 0},
    "extreme": {"step": 0.055, "min_step": 0.055, "max_points": 45_000_000, "target_axis": 0},
}


def make_grid(atoms_xyz: np.ndarray, padding: float = 3.0,
              max_points: int | None = None, min_step: float = 0.18,
              target_axis: int = 0, quality: str | None = None,
              step: float | None = None) -> Grid:
    """按固定物理步长（Å）为分子包围盒 + 边距建网格；超体素软上限时按立方根平滑放大步长。"""
    if quality in GRID_QUALITY:
        q = GRID_QUALITY[quality]
        if step is None:
            step = float(q["step"])
        if max_points is None:
            max_points = int(q["max_points"])
        target_axis = int(q.get("target_axis", 0))
    else:
        if max_points is None:
            max_points = 400_000

    atoms_xyz = np.asarray(atoms_xyz, dtype=np.float64)
    if len(atoms_xyz) == 0:
        raise ValueError("没有原子，无法建立网格")
    lo = atoms_xyz.min(axis=0) - padding
    hi = atoms_xyz.max(axis=0) + padding
    extent = float((hi - lo).max())

    if step is None:
        if target_axis > 0:
            step = max(float(min_step), extent / float(target_axis))
        else:
            step = float(min_step)

    shape = tuple(max(2, int(math.ceil((hi[i] - lo[i]) / step)) + 1)
                  for i in range(3))
    raw_size = shape[0] * shape[1] * shape[2]
    if raw_size > max_points:
        step *= (raw_size / float(max_points)) ** (1.0 / 3.0)
        while True:
            shape = tuple(max(2, int(math.ceil((hi[i] - lo[i]) / step)) + 1)
                          for i in range(3))
            if shape[0] * shape[1] * shape[2] <= max_points:
                break
            step *= 1.03
    return Grid(origin=lo, step=float(step), shape=shape)
