# -*- coding: utf-8 -*-
"""density_viewer —— ESP 静电势表面 / 密度等值面查看器（自包含模块）。

任务书 4.9 P0：把 ESP 着色到分子表面/等值面——化学最常用一张图。
对 UI 壳暴露唯一入口：open_window(path, parent=None)。
"""
from __future__ import annotations

__version__ = "0.1.0"

from modules.density_viewer.cube import CubeError, parse_cube  # noqa: F401


def open_window(path: str, parent=None, cube=None):
    from modules.density_viewer.viewer import EspWindow
    win = EspWindow(path, parent=parent, cube=cube)
    win.show()
    return win


__all__ = ["open_window", "CubeError", "parse_cube"]
