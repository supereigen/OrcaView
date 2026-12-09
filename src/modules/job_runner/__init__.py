# -*- coding: utf-8 -*-
"""job_runner —— 作业运行与实时监控模块（自包含，走文件合同，不 import 其他模块）。

对 UI 壳暴露的唯一入口：
- open(path, parent=None, auto_start=True) -> JobRunnerWindow
    path 为 .inp → 无黑框启动 ORCA 并监控同名 .out；path 为 .out → 仅监控。
- open_window(...)  同 open 的别名。

解析 / 运行逻辑（parser.py / runner.py）不依赖 Qt，可直接 import 供单元测试；
只有 Qt 窗口（JobRunnerWindow）懒加载，避免把 PySide6 拖进纯逻辑路径。
"""
from __future__ import annotations

from . import runner
from .parser import OutMonitor, detect_task, extract_route, parse_snapshot

__version__ = "0.1.0"

__all__ = [
    "open", "open_window", "JobRunnerWindow", "OutMonitor",
    "parse_snapshot", "detect_task", "extract_route", "runner",
]


def open(path: str, parent=None, auto_start: bool = True):
    """入口：从 .inp 启动 ORCA 并打开监控窗口，或监控已有 .out。"""
    from .ui import open_window
    return open_window(path, parent=parent, auto_start=auto_start)


def open_window(path: str, parent=None, auto_start: bool = True):
    from .ui import open_window as _ow
    return _ow(path, parent=parent, auto_start=auto_start)


def __getattr__(name: str):
    """懒加载 Qt 窗口：没装 PySide6 时解析 / 运行逻辑照常可用。"""
    if name == "JobRunnerWindow":
        from .ui import JobRunnerWindow
        return JobRunnerWindow
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
