# -*- coding: utf-8 -*-
"""core —— ORCA View 公共基础设施（零业务/渲染层依赖）。"""
from __future__ import annotations

import sys
from pathlib import Path

_FALLBACK_VERSION = "1.0.0"


def get_version() -> str:
    """从仓库根级 VERSION 文件读取唯一权威版本号（兼容源码与 PyInstaller 打包态）。"""
    cands: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(Path(meipass) / "VERSION")
    here = Path(__file__).resolve()
    cands.append(here.parents[2] / "VERSION")  # 仓库根（src 布局：<repo>/src/core/__init__.py）
    cands.append(here.parents[1] / "VERSION")
    cands.append(Path(sys.executable).resolve().parent / "_internal" / "VERSION")
    for p in cands:
        if p.is_file():
            try:
                txt = p.read_text(encoding="utf-8").strip()
                if txt:
                    return txt
            except OSError:
                continue
    return _FALLBACK_VERSION
