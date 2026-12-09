# -*- coding: utf-8 -*-
"""vibration_viewer —— 振动模式（列表/振幅/双模叠加/一键保存），自包含模块。

对 UI 壳暴露：
- build_modes(data)           output_parser JSON -> [Mode]
- displacement(modes, ...)    单/多模位移叠加（Å）
- save_structure(...)         源文件旁自动命名保存 .xyz
- VibrationPanel              面板部件（懒加载，需 Qt）
"""
from __future__ import annotations

from modules.vibration_viewer.model import (Mode, build_modes, displacement,
                                            displacement_stats, save_structure,
                                            xyz_text)

__version__ = "0.1.0"

__all__ = [
    "Mode", "build_modes", "displacement", "displacement_stats",
    "save_structure", "xyz_text", "VibrationPanel",
]


def __getattr__(name: str):
    if name == "VibrationPanel":
        from modules.vibration_viewer.panel import VibrationPanel
        return VibrationPanel
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
