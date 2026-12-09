# -*- coding: utf-8 -*-
"""structure_viewer —— 结构查看器（模块即领地，自包含）。

对 UI 壳暴露：
- parse(path) -> dict            中间 JSON 合同（schema_version=1）
- StructureCanvas                vispy 渲染画布（Qt 部件）
- StructurePanel                 右侧控制面板（Qt 部件）
- view(path)                     独立窗口快捷打开（调试用）
"""
from .model import Atom, Bond, Structure, SCHEMA_VERSION, covalent_radius, color
from .io import load, read_xyz, read_orca_geometry, read_molden_atoms, write_xyz

__version__ = "0.1.0"

__all__ = [
    "parse", "load", "read_xyz", "read_orca_geometry", "read_molden_atoms",
    "write_xyz", "Structure", "Atom", "Bond", "SCHEMA_VERSION",
    "covalent_radius", "color", "view", "StructureCanvas", "StructurePanel",
]


def parse(path: str) -> dict:
    """文件 -> JSON 合同（唯一入口）。字段见 model.Structure.to_dict。"""
    return load(path).to_dict()


def view(path: str) -> None:
    """打开交互式 3D 查看窗口（需要 vispy + 一个 Qt 后端）。"""
    from .viewer import run
    run(path)


def __getattr__(name: str):
    """懒加载 Qt 部件：没装 vispy/PySide6 时模块其余功能照常可用。"""
    if name == "StructureCanvas":
        from .viewer import StructureCanvas
        return StructureCanvas
    if name == "StructurePanel":
        from .panel import StructurePanel
        return StructurePanel
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
