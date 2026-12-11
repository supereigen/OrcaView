# -*- coding: utf-8 -*-
"""orbital_viewer —— 轨道查看器（模块即领地，自包含）。

对 UI 壳暴露：
- parse(path) -> dict          中间 JSON 合同（schema_version=1，只含轨道元数据）
- load(path)  -> Molden       完整数据（原子/基组/轨道系数）
- open_window(path, parent)    在进程内打开轨道窗口（单 exe 用）
- run(path)                    独立窗口（模块自测用）
- MOEvaluator / make_grid / extract_both   纯计算接口（无 Qt 依赖）

依赖：numpy + vispy（vispy 只用于 marching cubes，窗口才需要 Qt）。
"""
from __future__ import annotations

from modules.orbital_viewer.molden import (Atom, Molden, MoldenError, Orbital,
                                           Shell, parse_molden)
from modules.orbital_viewer.basis import Grid, MOEvaluator, make_grid
from modules.orbital_viewer.surface import Surface, extract_both, extract_surface

__version__ = "0.1.0"
SCHEMA_VERSION = 1

__all__ = [
    "parse", "load", "open_window", "build_panel", "run", "Molden", "MoldenError",
    "Atom", "Orbital", "Shell", "MOEvaluator", "Grid", "make_grid",
    "Surface", "extract_surface", "extract_both", "SCHEMA_VERSION",
    "OrbitalWindow", "OrbitalPanel", "OrbitalCanvas",
]


def load(path: str) -> Molden:
    return parse_molden(path)


def parse(path: str) -> dict:
    """文件 -> JSON 合同（唯一入口）。轨道系数太大，合同只带元数据。"""
    m = parse_molden(path)
    return {
        "schema_version": SCHEMA_VERSION,
        "source": str(path),
        "title": m.title,
        "nbf": m.nbf,
        "atoms": [{"symbol": a.symbol, "z": a.atomic_number,
                   "x": a.x, "y": a.y, "z": a.z} for a in m.atoms],
        "orbitals": [{"index": o.index, "sym": o.sym, "energy": o.energy,
                      "occupation": o.occupation, "spin": o.spin}
                     for o in m.orbitals],
    }


def open_window(path: str, parent=None, molden: Molden | None = None,
                precomputed_mol_meshes=None):
    """在进程内打开轨道窗口，返回窗口对象（由调用方持有引用防 GC）。"""
    from modules.orbital_viewer.viewer import open_window as _open
    return _open(path, parent=parent, molden=molden,
                 precomputed_mol_meshes=precomputed_mol_meshes)


def build_panel(path: str, molden: Molden | None = None, parent=None):
    """构建可嵌入主窗口右侧标签栏的分子轨道控制面板。"""
    from modules.orbital_viewer.viewer import OrbitalPanel
    return OrbitalPanel(path, molden=molden, parent=parent)


def run(path: str) -> None:
    """独立窗口（调试/单模块自测）。"""
    from modules.orbital_viewer.viewer import run as _run
    _run(path)


def __getattr__(name: str):
    """懒加载 Qt 部件：没装 PySide6/vispy 时解析与计算接口照常可用。"""
    if name == "OrbitalWindow":
        from modules.orbital_viewer.viewer import OrbitalWindow
        return OrbitalWindow
    if name == "OrbitalPanel":
        from modules.orbital_viewer.viewer import OrbitalPanel
        return OrbitalPanel
    if name == "OrbitalCanvas":
        from modules.orbital_viewer.viewer import OrbitalCanvas
        return OrbitalCanvas
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
