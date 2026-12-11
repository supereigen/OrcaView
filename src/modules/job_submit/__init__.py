# -*- coding: utf-8 -*-
"""job_submit —— 作业提交对话框（GV6 Calculate 式多栏），自包含模块。

对 UI 壳暴露的唯一入口：
- build_dialog(parent, structure) -> QDialog

structure 形如：
    {"symbols": ["C","C",...], "coords": numpy.ndarray(N,3),
     "charge": int, "mult": int}

纯逻辑层（builder.py）不依赖 Qt，供单元测试直接调用。
EULA 红线：只内置基组/方法「名称与可用性」元数据，绝不内置基组参数定义。
"""
from __future__ import annotations

__version__ = "0.1.0"


def build_dialog(parent, structure: dict, *, run_requested=None, pick_atoms=None,
                 initial_tab: str | None = None, memory_path=None):
    """构建作业提交对话框（返回未 exec 的 QDialog，由调用方决定 show/exec）。"""
    from modules.job_submit.dialog import JobSubmitDialog
    return JobSubmitDialog(
        structure, parent=parent, run_requested=run_requested, pick_atoms=pick_atoms,
        initial_tab=initial_tab, memory_path=memory_path,
    )


__all__ = ["build_dialog", "JobSubmitDialog"]


def __getattr__(name: str):
    if name == "JobSubmitDialog":
        from modules.job_submit.dialog import JobSubmitDialog
        return JobSubmitDialog
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
