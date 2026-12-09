# -*- coding: utf-8 -*-
"""structure_editor —— 三维结构读取 + 分子修改（模块即领地）。

对 UI 壳暴露的唯一入口：parse(path) -> dict（中间 JSON 合同）。
其余 API 供需要编程修改结构的调用方使用。

- 三维结构读取：.xyz / ORCA .out 最终几何 / .molden [Atoms]
- 分子修改：增删原子、改元素、移动原子、整体平移（见 Structure 方法）
- 渲染：view(path) 打开 vispy 交互窗口（可选，未装 vispy 不影响读取）

与另一实现（structure_viewer）的区别：本模块把元素数据收敛到 core/elements.py
单一来源（不各表一份）；读取/修改/测距仅依赖标准库 + core，渲染层仅 vispy 可选依赖。
"""
from __future__ import annotations

from .model import Atom, Bond, Structure, SCHEMA_VERSION, covalent_radius, color
from .io import (
    load,
    read_xyz,
    read_orca_geometry,
    read_molden_atoms,
    write_xyz,
)

__version__ = "0.1.0"

__all__ = [
    "parse",
    "load",
    "read_xyz",
    "read_orca_geometry",
    "read_molden_atoms",
    "write_xyz",
    "Structure",
    "Atom",
    "Bond",
    "SCHEMA_VERSION",
    "covalent_radius",
    "color",
    "view",
]


def parse(path: str) -> dict:
    """文件 -> JSON 合同（唯一入口）。字段见 model.Structure.to_dict。"""
    return load(path).to_dict()


def view(path: str) -> None:
    """打开交互式 3D 查看/修改窗口（需要 vispy + 一个 Qt 后端）。"""
    from .viewer import run
    run(path)
