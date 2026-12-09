# -*- coding: utf-8 -*-
"""display.viewport3d —— 统一 3D 渲染原语出口（聚合 vendor/orcaview，屏蔽底层分散导入）。"""
from __future__ import annotations

from vendor.orcaview.bonds import perceive_bond_orders
from vendor.orcaview.camera import (
    QuatTurntableCamera, copy_camera_state, fit_view_to_coords, measure_px_per_angstrom,
    restore_camera, roll_around_pivot, screen_axes_world, snapshot_camera,
)
from vendor.orcaview.colorbar import ColorBar
from vendor.orcaview.colormap import (
    ESP_COLORMAPS, ESP_RWB, RDBU, TURBO, TURBO_ESP,
    get_charge_lut, get_esp_lut, lookup, map_diverging, map_esp_range,
)
from vendor.orcaview.grid import GRID_QUALITY, Grid, make_grid
from vendor.orcaview.isosurface import extract_surface, trilinear
from vendor.orcaview.lighting import (
    SURFACE_STYLE_PRESETS, GlassSurfaceFilter, HaloFilter,
    apply_glass_surface, apply_matcap, compute_orbital_ao, compute_surface_ao,
    extract_wireframe_edges,
)
from vendor.orcaview.molecule import (
    SKELETON_PRESETS, STYLE_PRESETS, build_ball_stick_meshes, display_color,
    icosphere, preset_material, resolve_preset_appearance,
)

ColorBarWidget = ColorBar  # 兼容别名

__all__ = [
    "QuatTurntableCamera",
    "copy_camera_state",
    "fit_view_to_coords",
    "snapshot_camera",
    "restore_camera",
    "measure_px_per_angstrom",
    "roll_around_pivot",
    "screen_axes_world",
    "ColorBar",
    "ColorBarWidget",
    "ESP_COLORMAPS",
    "ESP_RWB",
    "RDBU",
    "TURBO",
    "TURBO_ESP",
    "get_charge_lut",
    "get_esp_lut",
    "lookup",
    "map_diverging",
    "map_esp_range",
    "GRID_QUALITY",
    "Grid",
    "make_grid",
    "extract_surface",
    "trilinear",
    "SURFACE_STYLE_PRESETS",
    "GlassSurfaceFilter",
    "HaloFilter",
    "apply_glass_surface",
    "apply_matcap",
    "compute_orbital_ao",
    "compute_surface_ao",
    "extract_wireframe_edges",
    "SKELETON_PRESETS",
    "STYLE_PRESETS",
    "preset_material",
    "resolve_preset_appearance",
    "display_color",
    "perceive_bond_orders",
    "build_ball_stick_meshes",
    "icosphere",
]
