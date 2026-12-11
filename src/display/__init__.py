# -*- coding: utf-8 -*-
"""display —— 显示模块统一入口（四大顶层模块之 3）。

职责（任务书 4.12.4）：
1. 统一渲染与科学绘图组件：3D 渲染原语（viewport3d）、Origin 级 2D 科学绘图（plot2d）、
   底部点线帧切换器（frame_strip）、全局分阶段进度条（progress_overlay）；
2. 统一主界面布局规范：左侧常驻 ChemDraw 式菜单栏（left_toolbar，打开编辑器自动展开细节）、
   右侧优先级动态结果栏与顶部可用标签页（right_panel）。

依赖边界：仅依赖 core/、vendor/、file_output/ 与 PySide6；绝不 import modules/、parsing/、app/。
"""
from __future__ import annotations

from .axes_overlay import AxesOverlay
from .canvas_hud import CanvasHud
from .frame_strip import FrameDotStrip
from .help_dialog import HelpGuideDialog, open_help_guide
from .left_toolbar import ChemToolSidebar, PRIMARY_TOOLS
from .plot2d import PlotSeries, PlotStyle, ScientificPlotWidget
from .progress_overlay import LoadingProgressOverlay
from .results_drawer import ResultsDrawer, ResultsPopover
from .right_panel import DEFAULT_PRIORITY, PriorityResultPanel
from .settings_dialog import SettingsDialog
from . import ui_kit
from .workspace_docks import FloatingToolCard, activate_dock, configure_workspace, install_panel_header

__all__ = [
    "AxesOverlay",
    "CanvasHud",
    "FloatingToolCard",
    "PlotStyle",
    "PlotSeries",
    "ScientificPlotWidget",
    "FrameDotStrip",
    "HelpGuideDialog",
    "open_help_guide",
    "LoadingProgressOverlay",
    "ChemToolSidebar",
    "PRIMARY_TOOLS",
    "ResultsDrawer",
    "ResultsPopover",
    "PriorityResultPanel",
    "DEFAULT_PRIORITY",
    "SettingsDialog",
    "ui_kit",
    "activate_dock",
    "configure_workspace",
    "install_panel_header",
]
