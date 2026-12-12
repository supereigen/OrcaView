# -*- coding: utf-8 -*-
"""structure_viewer.viewer —— 3D 渲染部件（vispy）。

- 平滑着色球棍模型，浅色场景（白底，行为活化能原则）
- 鼠标（与编辑器完全一致）：左键拖动旋转（绕分子重心，无限续转）/ 左键单击选中原子
  / 右键拖动平移 / 中键拖动平移 / 滚轮以光标为中心缩放 / 右键单击弹出菜单
- 光影：每原子独立明暗（环境光主导 + 高光，无全局阳面/阴面）
"""
from __future__ import annotations

import math

import numpy as np

import vispy
vispy.use("pyside6")

from vispy.scene import SceneCanvas, visuals  # noqa: E402

from vendor.orcaview.camera import (  # noqa: E402
    QuatTurntableCamera, fit_view_to_coords, pan_view, roll_around_pivot, rotate_around_pivot,
    screen_axes_world, screen_to_world_delta, set_camera_fov_seamless,
)
from vendor.orcaview.colormap import (  # noqa: E402
    ESP_COLORMAPS, get_esp_lut, map_esp_range,
)
from vendor.orcaview.lighting import (  # noqa: E402
    STUDIO_LIGHT_RIGS, SURFACE_STYLE_PRESETS, IndexedOrbitalVisual,
    apply_glass_surface, apply_halo, apply_matcap, compute_orbital_ao,
    compute_surface_ao, create_depth_prepass_mesh, extract_wireframe_edges,
    refresh_headlight, update_orbital_mesh_fast,
)
from vendor.orcaview.molecule import (  # noqa: E402
    SKELETON_PRESETS, STYLE_PRESETS, preset_material, resolve_preset_appearance,
)

from core import settings, ui_tokens as T  # noqa: E402
from core.i18n import tr  # noqa: E402
from core.logs import swallowed  # noqa: E402
from core.elements import lookup  # noqa: E402
from modules.structure_viewer.geometry import (  # noqa: E402
    QUALITY, ambient_exposure, atom_radius, build_atom_mesh, build_bond_fast_buffers,
    build_bond_mesh, build_hbond_lines, display_color, guess_bond_orders,
    guess_bonds, guess_nonbonded_contacts, icosphere,
)

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt as _Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

# 选中发光大气层主色（电光天蓝，在白底及所有元素色上均通透醒目）
HILITE = (0.06, 0.62, 1.0, 0.90)
HALO_COLOR = (0.06, 0.62, 1.0)
HALO_CORE = (0.72, 0.94, 1.0)
FROZEN_CAGE_COLOR = (0.14, 0.44, 0.88, 0.88)
GHOST_ATOM_ALPHA = 0.09
GHOST_BOND_ALPHA = 0.07
LABEL_COLOR = "#1F2430"

# 外观默认值（右键「显示设置…」可改；持久化在 core.settings；统一从 vendor.orcaview.molecule.SKELETON_PRESETS 读取）
APPEARANCE_REV = 3
STANDARD_APPEARANCE = {
    "preset": "standard",
    "scheme": "classic",
    "atom_scale": 1.0,
    "bond_radius": 0.050,
    "bond_color": None,
    "publication": False,
}
MOTONG_APPEARANCE = {
    k: v for k, v in resolve_preset_appearance("motong", bg=T.VIEW_BG).items()
    if k in ("preset", "scheme", "atom_scale", "bond_radius", "bond_color", "color_overrides", "publication")
}

DEFAULT_APPEARANCE = {
    **resolve_preset_appearance("motong", bg=T.VIEW_BG),
    "surface_color": (0.56, 0.75, 0.92),
    "surface_opacity": 0.58,     # 0.05 ~ 1.0（默认 58% 不透明 = 42% 透明玻璃质感）
    "surface_quality": "medium", # coarse | medium | fine | ultra
    "surface_style": "edgy_glass",
    "esp_colormap": "bwr",
}


def _point_in_polygon(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def _has_mod(mods, name: str) -> bool:
    want = name.lower()
    aliases = ("control", "ctrl") if want in ("control", "ctrl") else (want,)
    for m in (mods or ()):
        s = (getattr(m, "name", None) or str(m)).lower()
        if any(a in s for a in aliases):
            return True
    return False

# 鼠标绑定：左键拖动=绕重心旋转，Shift+左键/中键拖动=平移，滚轮=光标中心缩放，
# Ctrl+左键=仅选择（单击多选/拖动框选，禁用缩放与滚转），右键拖动=框选，右键单击=菜单
MOUSE = {"left": 1, "right": 2, "middle": 3}

# 球/圆柱模板缓存（振动动画每帧只平移顶点，不重新细分 icosphere，提速）
_SPHERE_TPL: dict[int, np.ndarray] = {}
_BOND_TPL: dict[int, tuple[np.ndarray, np.ndarray]] = {}


from display import AxesOverlay as _AxesOverlay


def _mesh_lod(n: int, quality: str, animating: bool = False) -> tuple[int, int]:
    """Use identical geometry budgets for precomputation and display."""
    subdiv, radial = QUALITY.get(quality, QUALITY["high"])
    if n > 2000:
        subdiv, radial = 1, 8
    elif n > 500:
        subdiv, radial = 2, 12
    elif quality == "high" and n > 80:
        subdiv, radial = 2, 18
    if animating:
        return min(subdiv, 1 if n > 500 else 2), min(radial, 8 if n > 500 else 10)
    return subdiv, radial


def precompute_structure_buffers(
    symbols: list[str], coords: np.ndarray, quality: str = "high",
    appearance: dict | None = None, *, bond_overrides=(),
) -> dict | None:
    """纯 CPU 后台线程安全预构建 3D 球棍网格 + 键级 + 解析法线缓冲（零 GUI 线程卡顿）。"""
    coords = np.asarray(coords, dtype=np.float64)
    if not len(symbols) or not len(coords):
        return None
    app = dict(DEFAULT_APPEARANCE)
    if isinstance(appearance, dict):
        app.update({k: v for k, v in appearance.items() if k in DEFAULT_APPEARANCE})
    subdiv, radial = _mesh_lod(len(symbols), quality)
    am = build_atom_mesh(
        symbols, coords, subdiv,
        scheme=app["scheme"], mono=tuple(app["mono_color"]),
        scale=float(app["atom_scale"]),
        color_overrides=app.get("color_overrides"),
    )
    if bond_overrides:
        bonds = [(int(i), int(j)) for i, j, o in bond_overrides if float(o) > 1e-6]
        orders = [float(o) for _, _, o in bond_overrides if float(o) > 1e-6]
    else:
        bonds = guess_bonds(symbols, coords)
        orders = guess_bond_orders(symbols, coords, bonds)
    bm = build_bond_mesh(
        symbols, coords, bonds, radial,
        radius=float(app["bond_radius"]),
        scheme=app["scheme"], mono=tuple(app["mono_color"]),
        bond_color=app["bond_color"], bond_orders=orders,
        color_overrides=app.get("color_overrides"),
    )
    tv, tf = icosphere(subdiv)
    tpl_fv = tv[tf].astype(np.float32)
    radii = np.array([atom_radius(s) * float(app["atom_scale"]) for s in symbols], dtype=np.float32)
    if app.get("publication") and len(am["faces"]):
        exposure = ambient_exposure(tv, coords, radii)
        am["colors"][:, :3] *= exposure[:, None]
    sphere_n = np.tile(tpl_fv.reshape(-1, 3), (len(symbols), 1)) if len(am["faces"]) else None
    bond_n = None
    if len(bm["faces"]):
        _, bond_n = build_bond_fast_buffers(coords, bonds, orders, radial, float(app["bond_radius"]), symbols)
    return {
        "quality": quality,
        "preset": app.get("preset", "motong"),
        "subdiv": subdiv,
        "radial": radial,
        "am": am,
        "bm": bm,
        "bonds": bonds,
        "orders": orders,
        "tpl_fv": tpl_fv,
        "radii": radii,
        "sphere_n": sphere_n,
        "bond_n": bond_n,
    }


class StructureCanvas(SceneCanvas):
    """纯渲染画布：吃 (symbols, coords)，吐点选事件。"""

    def __init__(self, bg="#FFFFFF"):
        super().__init__(keys=None, bgcolor=bg, show=False, vsync=True,
                         config={"samples": 4})
        try:
            from PySide6.QtGui import QPalette, QColor
            pal = self.native.palette()
            pal.setColor(QPalette.Window, QColor("#FFFFFF"))
            self.native.setAutoFillBackground(True)
            self.native.setPalette(pal)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.__init__")
        self.unfreeze()
        # 自动适配视野状态：首次载入后画布尺寸变化时重新适配，用户交互后立即停止
        self._autofit_pending = False
        self._autofit_size = None
        self.view = self.central_widget.add_view()
        self.view.camera = QuatTurntableCamera(fov=0)

        # 外观（背景/配色/键粗细等）从设置恢复；默认采用「陶瓷球棍」
        self.appearance = dict(DEFAULT_APPEARANCE)
        try:
            saved = settings.get("appearance", {})
            if isinstance(saved, dict):
                self.appearance.update(
                    {k: v for k, v in saved.items() if k in DEFAULT_APPEARANCE})
            has_valid_saved = (
                isinstance(saved, dict)
                and saved.get("preset") in STYLE_PRESETS
                and "atom_scale" in saved
            )
            if settings.get("appearance_rev", 0) < APPEARANCE_REV:
                if not has_valid_saved:
                    self.appearance.update(MOTONG_APPEARANCE)
                settings.set("appearance", dict(self.appearance))
                settings.set("appearance_rev", APPEARANCE_REV)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.__init__")
        self._standard_appearance = (
            dict(self.appearance, **STANDARD_APPEARANCE)
            if self.appearance.get("preset", "motong") == "motong" else None
        )
        self.bgcolor = self.appearance["bg"]
        self.appearance_requested = None
        self.settings_requested = None
        self.preset_changed_requested = None

        self._mesh_atoms = None
        self._mesh_bonds = None
        self._mesh_atoms_ghost = None
        self._mesh_bonds_ghost = None
        self._mesh_nonbonded: list = []   # 非共价接触虚线（随系统设置默认开关）
        self._show_nonbonded: bool = bool(settings.get("show_nonbonded", False))
        self._hidden: set[int] = set()    # 隐藏的原子下标（95% 透明幽灵且不可点击穿透，便于编辑内层）
        self._tool_mode: str = "rotate"   # rotate | box | lasso
        self._sel_rect = None
        self._sel_lasso: list[tuple[float, float]] = []
        self._sel_overlay = None
        self._marks: list = []
        self._mark_follow_entries: list[tuple] = []
        self._line = None
        self._line_follow_pair: tuple[int, int] | None = None
        self._labels = None
        self._label_mode: str = "off"
        self._labels_on = False
        self.selected: list[int] = []
        # 选中变化回调（app 壳用于刷新侧栏测量信息）
        self.group_highlights = set()
        self._frozen_atoms: set[int] = set()
        self.selection_changed = None
        # 请求编辑回调（app 壳用于在进程内打开编辑器窗口；参数=临时 .xyz 路径）
        self.edit_requested = None
        # 保存当前结构回调（app 壳用于振动任意瞬间一键导出）
        self.save_requested = None
        # 结果查看回调（app 壳向右键菜单注入「结果」子菜单；参数 = QMenu 的父 QMenu）
        self.results_menu_requested = None
        # 一级快捷面板回调（右键直接调出「优化能量曲线 / 振动频率面板」）
        self.quick_panels_menu_requested = None
        # 渲染精度回调（app 壳把 4 档精度切到主窗口；参数 = 档位名）
        self.quality_requested = None
        # 导出图像回调（app 壳用当前画布快照导出 png/jpg 等）
        self.export_requested = None
        # 导出 SVG / PDF 回调（app 壳用出版级矢量导出）
        self.export_svg_requested = None
        self.export_pdf_requested = None
        # 作业提交回调（app 壳打开 GV6 式 Calculate 对话框）
        self.job_submit_requested = None
        # 使用说明 / 功能介绍回调
        self.help_requested = None

        self.symbols: list[str] = []
        self.coords: np.ndarray = np.zeros((0, 3))
        self.face_count = 0
        self._quality: str = "high"
        self._anim_mode: bool = False         # 振动播放期启用轻量化平滑 LOD + GPU 直写缓冲
        self._anim_vis_idx: list[int] = []
        self._anim_tpl_fv: np.ndarray | None = None
        self._anim_radii: np.ndarray | None = None
        self._anim_radial: int = 10
        self._anim_hid_idx: list[int] = []
        self._anim_hid_tpl_fv: np.ndarray | None = None
        self._anim_hid_radii: np.ndarray | None = None
        self._anim_ghost_bonds: list[tuple[int, int]] = []
        self._anim_ghost_orders: list[float] = []
        self._anim_ghost_radial: int = 8
        self._cached_pivot: np.ndarray | None = None
        self._last_axes_sync_t: float = 0.0
        self._cached_bonds: list[tuple[int, int]] = []
        self._cached_orders: list[float] = []
        self.bond_overrides = []
        self._vib_vectors: np.ndarray | None = None
        self._vib_base: np.ndarray | None = None
        self._attr_colors: np.ndarray | None = None  # 属性着色（每原子 RGB）

        # 鼠标状态
        self._drag_kind = None
        self._drag_last = None
        self._press_pos = None
        self._press_button = None
        self._press_ctrl = False
        self._grabbed = False
        self._last_click_pre_sel = None
        # 左下角实时联动 XYZ 坐标轴（默认开启，显示设置可开关）
        self._show_axes = bool(settings.get("show_axes", True))
        self._axes_overlay = _AxesOverlay(self.native) if self._show_axes else None
        if self._axes_overlay is not None:
            self._axes_overlay.setVisible(True)
            self._position_axes_overlay()
        self._surface_kind = None
        self._surface_mesh = None
        self._surface_depth_mesh = None
        self._surface_wire = None
        self._surface_extrema_meshes: list = []
        self._surface_result: dict | None = None
        self._surface_color = tuple(self.appearance.get("surface_color", (0.56, 0.75, 0.92)))
        self._surface_opacity = float(self.appearance.get("surface_opacity", 0.58))
        self._surface_quality = str(self.appearance.get("surface_quality", "medium"))
        self._surface_style: str = str(self.appearance.get("surface_style", "edgy_glass"))
        self._esp_colormap: str = str(self.appearance.get("esp_colormap", "bwr"))
        if self._esp_colormap not in ESP_COLORMAPS:
            self._esp_colormap = "bwr"
        self._esp_vmax_override: float = 0.0
        self._esp_show_extrema: bool = False
        self._esp_extrema_info: tuple[float, float] | None = None
        self._surface_probe_radius: float = float(self.appearance.get("surface_probe_radius", 1.40))
        self._surface_source_path: str | None = None
        self._surface_charges: dict | None = None
        self._surface_esp_vmax: float | None = None
        self._surface_cube_path: str | None = None
        self._surface_generation = 0
        self._surface_timer = QTimer(self.native)
        self._surface_timer.setSingleShot(True)
        self._surface_timer.timeout.connect(self._build_surface)
        self.surface_status_changed = None
        self.surface_colorbar_changed = None
        self.orbitals_cleared_by_surface = None
        self._orbital_meshes: list = []
        self._orbital_depth_meshes: list = []
        self._orbital_wire_lines: list = []
        self._orbital_filters: list = []
        self._orbital_slots: list = []
        self._hibernated_secondary: bool = False
        self._hibernated_skeleton: bool = False
        self._exporting_high_res: bool = False
        self._last_orbital_surfaces: list = []
        self._orbital_pos_col = (0.96, 0.06, 0.06, 1.0)
        self._orbital_neg_col = (0.06, 0.18, 0.96, 1.0)
        self._orbital_opacity: float = float(settings.get("orbital_opacity", 0.90))
        self._orbital_style: str = str(settings.get("orbital_style", "vmd_semi_rb"))
        self._studio_rig_key: str = "standard"
        self._studio_key_xy: tuple[float, float] = (-0.36, 0.42)
        self._studio_ambient_scale: float = 1.0
        self._studio_spec_gain: float = 1.0
        self._studio_fill_ratio: float = 0.30
        self._studio_rim_ratio: float = 0.16
        self._depth_cue_on: bool = False
        self._depth_cue_strength: float = 0.35
        self._orbital_ao_override: float | None = None
        self._orbital_mat_overrides: dict[str, float | None] = {
            "shininess": None,
            "transmode": None,
            "outline": None,
        }
        self._orbital_clip_on: bool = False
        self._orbital_clip_pct: float = 0.0
        self._last_perspective_fov: float = 25.0
        self._atoms_visible: bool = True
        self._dipole_arrow = None
        self._custom_atom_labels: list[str] | None = None
        self._custom_labels_vis = None
        self._label_font_size: float = 9.0
        self._custom_label_font_size: float = 9.5
        self._vib_arrows_vis = None
        self._vib_arrows_on: bool = False
        self._vib_arrow_scale: float = 1.65
        self._vib_arrow_geo = None
        self._vib_arrow_color = (0.08, 0.60, 0.93, 1.0)
        self._ext_pick = None

        self.events.mouse_press.connect(self._on_mouse_press)
        self.events.mouse_double_click.connect(self._on_mouse_double_click)
        self.events.mouse_move.connect(self._on_mouse_move)
        self.events.mouse_release.connect(self._on_mouse_release)
        self.events.mouse_wheel.connect(self._on_wheel)
        self.events.key_press.connect(self._on_key_press)
        self.events.resize.connect(lambda _e: self._sync_label_sizes())

        self.freeze()

    def _draw_scene(self, bgcolor=None):
        """每帧清屏前强制恢复完整 GL 写状态，防止深度预通/半透明表面状态跨帧串扰。"""
        self.context.set_color_mask(True, True, True, True)
        self.context.set_depth_mask(True)
        self.context.set_depth_func("less")
        self.context.set_state(cull_face=False)
        super()._draw_scene(bgcolor=bgcolor)

    # ------------------------------------------------------------ 载入

    def load_structure(self, symbols: list[str], coords: np.ndarray,
                       quality: str = "high", preserve_view: bool = False, *,
                       bond_overrides=(), precomputed: dict | None = None,
                       refit: bool = True) -> None:
        coords = np.asarray(coords, dtype=np.float64)
        if list(symbols) != list(self.symbols):
            self._attr_colors = None
            self.set_dipole(None)
            self.set_custom_atom_labels(None)
        self.symbols, self.coords = symbols, coords
        self.bond_overrides = list(bond_overrides)
        self._quality = quality
        had_selection = bool(self.selected)
        self.selected = []
        self._hidden = set()
        self._vib_vectors = None
        self._vib_base = None
        self._clear_vib_arrows()
        self._surface_result = None
        self._esp_extrema_info = None
        self._rebuild_meshes(precomputed=precomputed)
        if refit:
            self._fit_camera(preserve_rotation=preserve_view)
        self._schedule_surface()
        self._rebuild_atom_labels()
        self.update()
        if had_selection and self.selection_changed is not None:
            self.selection_changed()

    def _effective_lod(self) -> tuple[int, int]:
        """当前生效的 (subdiv, radial)：分层适配百/千/多千原子大体系，高清离屏导出时自动提档。"""
        n = len(self.symbols)
        if getattr(self, "_exporting_high_res", False):
            if n <= 600:
                return (4, 32)
            if n <= 2000:
                return (3, 20)
            return (2, 12)
        return _mesh_lod(n, self._quality, self._anim_mode)

    def hibernate_secondary_buffers(self) -> None:
        """后台非活动标签页显存休眠（>4 个三维文档时触发）：释放表面/轨道重型 VBO，切回时即时恢复。"""
        if getattr(self, "_hibernated_secondary", False):
            return
        self._hibernated_secondary = True
        if self._surface_mesh is not None or self._surface_wire is not None:
            self._clear_surface_visuals()
        for slot in getattr(self, "_orbital_slots", ()):
            try:
                slot.hibernate_buffers()
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.hibernate_secondary_buffers")
        for m in list(getattr(self, "_orbital_wire_lines", ())):
            try:
                m.parent = None
            except Exception:  # noqa: BLE001
                pass
        self._orbital_wire_lines = []
        if len(self.symbols) > 1000:
            self._hibernated_skeleton = True
            for attr in ("_mesh_atoms", "_mesh_bonds", "_mesh_atoms_ghost", "_mesh_bonds_ghost"):
                vis = getattr(self, attr, None)
                if vis is not None:
                    try:
                        vis.parent = None
                    except Exception:  # noqa: BLE001
                        pass
                    setattr(self, attr, None)

    def restore_secondary_buffers(self) -> None:
        """切回休眠标签页时按原相机姿态与显示状态无损恢复 GPU 缓冲。"""
        if not getattr(self, "_hibernated_secondary", False):
            return
        self._hibernated_secondary = False
        if getattr(self, "_hibernated_skeleton", False):
            self._hibernated_skeleton = False
            if len(self.symbols):
                self._rebuild_meshes()
        if self._last_orbital_surfaces:
            self.set_orbital_surfaces(
                self._last_orbital_surfaces,
                pos_color=self._orbital_pos_col,
                neg_color=self._orbital_neg_col,
                opacity=self._orbital_opacity,
                style=self._orbital_style,
            )
        elif self._surface_kind is not None:
            if self._surface_result is not None:
                self._apply_surface_visual()
            else:
                self._schedule_surface()
        self.update()

    def dispose(self) -> None:
        """彻底释放 OpenGL 网格、定时器、numpy 缓存及回调引用环，确保关闭文档后内存立即归还。"""
        try:
            self._surface_timer.stop()
            self._surface_timer.timeout.disconnect()
            self._surface_timer.setParent(None)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.dispose")
        self._surface_generation += 1
        self._surface_kind = None
        try:
            self.events.disconnect()
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.dispose")
        self._clear_overlays()
        for attr in (
            "_mesh_atoms", "_mesh_bonds", "_mesh_atoms_ghost",
            "_mesh_bonds_ghost", "_surface_mesh", "_surface_depth_mesh",
            "_surface_wire", "_labels", "_custom_labels_vis", "_vib_arrows_vis",
            "_sel_overlay", "_dipole_arrow",
        ):
            vis = getattr(self, attr, None)
            if vis is not None:
                try:
                    vis.parent = None
                except Exception:  # noqa: BLE001
                    swallowed("structure_viewer.dispose")
                setattr(self, attr, None)
        for vis in (list(self._mesh_nonbonded)
                    + list(getattr(self, "_orbital_slots", ()))
                    + list(self._orbital_meshes)
                    + list(self._orbital_depth_meshes)
                    + list(self._orbital_wire_lines)
                    + list(self._surface_extrema_meshes)):
            try:
                vis.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.dispose")
        self._mesh_nonbonded = []
        self._orbital_slots = []
        self._orbital_meshes = []
        self._orbital_depth_meshes = []
        self._orbital_wire_lines = []
        self._orbital_filters = []
        self._last_orbital_surfaces = []
        self._surface_extrema_meshes = []
        self._surface_result = None
        self.symbols = []
        self.coords = np.zeros((0, 3), dtype=np.float32)
        self._anim_vis_idx = []
        self._anim_tpl_fv = None
        self._anim_radii = None
        self._cached_bonds = []
        self._cached_orders = []
        self._vib_vectors = None
        self._vib_base = None
        self._attr_colors = None
        self._surface_charges = None
        for cb in (
            "selection_changed", "edit_requested", "save_requested",
            "results_menu_requested", "quick_panels_menu_requested",
            "quality_requested", "export_requested", "export_svg_requested",
            "export_pdf_requested", "job_submit_requested", "appearance_requested",
            "settings_requested", "preset_changed_requested",
            "surface_status_changed", "surface_colorbar_changed",
            "orbitals_cleared_by_surface",
        ):
            setattr(self, cb, None)
        if getattr(self, "_axes_overlay", None) is not None:
            try:
                self._axes_overlay.setParent(None)
                self._axes_overlay.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.dispose")
            self._axes_overlay = None
        try:
            if getattr(self, "view", None) is not None:
                self.view.parent = None
            if getattr(self, "central_widget", None) is not None:
                self.central_widget.parent = None
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.dispose")
        try:
            self.close()
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.dispose")
        try:
            nat = getattr(self, "native", None)
            if nat is not None:
                if hasattr(nat, "_vispy_canvas"):
                    nat._vispy_canvas = None
                nat.setParent(None)
                nat.deleteLater()
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.dispose")
        try:
            self._backend = None
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.dispose")

    def set_animation_mode(self, active: bool) -> None:
        """进入/退出振动流畅动画模式（避免 233 万面每帧重传导致 PPT 卡顿）。"""
        active = bool(active)
        if active == self._anim_mode:
            return
        old_lod = self._effective_lod()
        self._anim_mode = active
        new_lod = self._effective_lod()
        self._schedule_surface(delay=200)
        if old_lod != new_lod and len(self.symbols):
            self._rebuild_meshes()
            self.update()

    def _rebuild_meshes(self, precomputed: dict | None = None) -> None:
        """（重）建球棍网格，用当前 self.symbols / self.coords / self._hidden。不重置相机。"""
        if not len(self.symbols):
            self._clear_overlays()
            for m in (self._mesh_atoms, self._mesh_bonds,
                      self._mesh_atoms_ghost, self._mesh_bonds_ghost):
                if m is not None:
                    m.parent = None
            self._mesh_atoms = None
            self._mesh_bonds = None
            self._mesh_atoms_ghost = None
            self._mesh_bonds_ghost = None
            for m in self._mesh_nonbonded:
                m.parent = None
            self._mesh_nonbonded = []
            self._anim_vis_idx = []
            self._anim_tpl_fv = None
            self._anim_radii = None
            self._cached_bonds = []
            self._cached_orders = []
            self.face_count = 0
            self.update()
            return
        subdiv, radial = self._effective_lod()

        self._clear_overlays()
        for m in (self._mesh_atoms, self._mesh_bonds,
                  self._mesh_atoms_ghost, self._mesh_bonds_ghost):
            if m is not None:
                m.parent = None
        self._mesh_atoms_ghost = None
        self._mesh_bonds_ghost = None
        for m in self._mesh_nonbonded:
            m.parent = None
        self._mesh_nonbonded = []

        app = self.appearance
        vis_idx = [i for i in range(len(self.symbols)) if i not in self._hidden]
        vis_syms = [self.symbols[i] for i in vis_idx]
        vis_coords = self.coords[vis_idx] if vis_idx else np.zeros((0, 3))
        vis_attr = (self._attr_colors[vis_idx]
                    if self._attr_colors is not None and vis_idx else None)

        use_pre = (
            precomputed is not None
            and not self._hidden
            and vis_attr is None
            and precomputed.get("subdiv") == subdiv
            and precomputed.get("radial") == radial
            and precomputed.get("preset", app.get("preset")) == app.get("preset")
        )
        if use_pre:
            am = precomputed["am"]
            bm = precomputed["bm"]
            bonds = precomputed["bonds"]
            orders = precomputed["orders"]
            ghost_bonds, ghost_orders = [], []
            self.face_count = len(am["faces"]) + len(bm["faces"])
            self._anim_vis_idx = vis_idx
            self._anim_radial = radial
            self._cached_bonds = bonds
            self._cached_orders = list(orders)
            self._anim_tpl_fv = precomputed["tpl_fv"]
            _SPHERE_TPL[subdiv] = precomputed["tpl_fv"]
            self._anim_radii = precomputed["radii"]
            sphere_n_pre = precomputed["sphere_n"]
            bond_n_pre = precomputed["bond_n"]
        else:
            if vis_idx:
                am = build_atom_mesh(vis_syms, vis_coords, subdiv,
                                     scheme=app["scheme"],
                                     mono=tuple(app["mono_color"]),
                                     scale=float(app["atom_scale"]),
                                     atom_colors=vis_attr,
                                     color_overrides=app.get("color_overrides"))
            else:
                am = {"vertices": np.zeros((0, 3)),
                      "faces": np.zeros((0, 3), dtype=np.int64),
                      "colors": np.zeros((0, 3))}

            all_bonds, all_orders = self._current_bonds()
            bonds = []
            orders = []
            ghost_bonds = []
            ghost_orders = []
            for (bi, bj), ord_v in zip(all_bonds, all_orders):
                if bi not in self._hidden and bj not in self._hidden:
                    bonds.append((bi, bj))
                    orders.append(ord_v)
                else:
                    ghost_bonds.append((bi, bj))
                    ghost_orders.append(ord_v)

            bm = build_bond_mesh(self.symbols, self.coords, bonds, radial,
                                 radius=float(app["bond_radius"]),
                                 scheme=app["scheme"],
                                 mono=tuple(app["mono_color"]),
                                 bond_color=app["bond_color"],
                                 bond_orders=orders,
                                 color_overrides=app.get("color_overrides"),
                                 atom_colors=self._attr_colors)
            self.face_count = len(am["faces"]) + len(bm["faces"])

            # 缓存动画直写参数（球模板、半径、键拓扑与键级），振动时零重建直刷 GPU 缓冲
            self._anim_vis_idx = vis_idx
            self._anim_radial = radial
            self._cached_bonds = bonds
            self._cached_orders = list(orders)
            if subdiv not in _SPHERE_TPL:
                tv, tf = icosphere(subdiv)
                _SPHERE_TPL[subdiv] = tv[tf].astype(np.float32)  # (F_tpl, 3, 3) 既是模板顶点又是精确解析球法线
            self._anim_tpl_fv = _SPHERE_TPL[subdiv]
            self._anim_radii = np.array(
                [atom_radius(s) * float(app["atom_scale"]) for s in vis_syms],
                dtype=np.float32)
            sphere_n_pre = None
            bond_n_pre = None

        # MatCap 球对称渲染：漫反射乘算 + 白色镜面高光加算（无黑暗面、任意视角一致）
        if len(am["faces"]):
            if not use_pre and app["publication"]:
                directions, _ = icosphere(subdiv)
                exposure = ambient_exposure(directions, vis_coords, self._anim_radii)
                am["colors"][:, :3] *= exposure[:, None]
            self._mesh_atoms = visuals.Mesh(
                vertices=am["vertices"], faces=am["faces"],
                vertex_colors=am["colors"], shading=None)
            self._set_light(self._mesh_atoms, 0.45, 0.55, 1.0, 50.0)
            self._mesh_atoms.set_gl_state('opaque', depth_test=True, depth_mask=True)
            self._mesh_atoms.order = 1
            # 单位球顶点的坐标即精确解析法线，直接写入 GPU 缓冲，跳过 vispy 慢速 CPU 法线重算
            f_atom = self._mesh_atoms.shading_filter
            if f_atom is not None and hasattr(f_atom, "set_normals_fast"):
                f_atom._skip_auto_normals = True
                sphere_n = (sphere_n_pre if sphere_n_pre is not None
                            else np.tile(self._anim_tpl_fv.reshape(-1, 3), (len(vis_idx), 1)))
                f_atom.set_normals_fast(sphere_n)
            self.view.add(self._mesh_atoms)
        else:
            self._mesh_atoms = None

        if len(bm["faces"]):
            self._mesh_bonds = visuals.Mesh(
                vertices=bm["vertices"], faces=bm["faces"],
                vertex_colors=bm["colors"], shading=None)
            self._set_light(self._mesh_bonds, 0.45, 0.55, 0.45, 40.0)
            self._mesh_bonds.set_gl_state('opaque', depth_test=True, depth_mask=True)
            self._mesh_bonds.order = 1
            f_bond = self._mesh_bonds.shading_filter
            if f_bond is not None and hasattr(f_bond, "set_normals_fast"):
                f_bond._skip_auto_normals = True
                if bond_n_pre is not None:
                    bn = bond_n_pre
                else:
                    _, bn = build_bond_fast_buffers(
                        self.coords, bonds, orders, radial, float(app["bond_radius"]), self.symbols)
                f_bond.set_normals_fast(bn)
            self.view.add(self._mesh_bonds)
        else:
            self._mesh_bonds = None

        # 隐藏原子：95% 透明淡淡幽灵轮廓（depth_mask=False 不遮挡内层；并缓存 GPU 动画直写参数避免 Ctrl+H+振动卡顿）
        self._anim_hid_idx = []
        self._anim_hid_tpl_fv = None
        self._anim_hid_radii = None
        self._anim_ghost_bonds = []
        self._anim_ghost_orders = []
        self._anim_ghost_radial = min(radial, 10)
        self._cached_pivot = None
        if self._hidden:
            hid_idx = [i for i in range(len(self.symbols)) if i in self._hidden]
            if hid_idx:
                g_subdiv = min(subdiv, 2)
                if g_subdiv not in _SPHERE_TPL:
                    gtv, gtf = icosphere(g_subdiv)
                    _SPHERE_TPL[g_subdiv] = gtv[gtf].astype(np.float32)
                self._anim_hid_idx = hid_idx
                self._anim_hid_tpl_fv = _SPHERE_TPL[g_subdiv]
                self._anim_hid_radii = np.array(
                    [atom_radius(self.symbols[i]) * float(app["atom_scale"]) for i in hid_idx],
                    dtype=np.float32)
                gam = build_atom_mesh(
                    [self.symbols[i] for i in hid_idx], self.coords[hid_idx],
                    g_subdiv, scheme=app["scheme"],
                    mono=tuple(app["mono_color"]), scale=float(app["atom_scale"]))
                g_rgba = np.hstack([
                    gam["colors"],
                    np.full((len(gam["colors"]), 1), GHOST_ATOM_ALPHA, dtype=np.float64),
                ])
                self._mesh_atoms_ghost = visuals.Mesh(
                    vertices=gam["vertices"], faces=gam["faces"],
                    vertex_colors=g_rgba, shading=None)
                self._set_light(self._mesh_atoms_ghost, 0.45, 0.55, 0.4, 30.0)
                self._mesh_atoms_ghost.set_gl_state(
                    'translucent', depth_test=True, depth_mask=False)
                f_gh = self._mesh_atoms_ghost.shading_filter
                if f_gh is not None and hasattr(f_gh, "set_normals_fast"):
                    f_gh._skip_auto_normals = True
                    f_gh.set_normals_fast(
                        np.tile(self._anim_hid_tpl_fv.reshape(-1, 3), (len(hid_idx), 1))
                    )
                self._mesh_atoms_ghost.order = 4
                self.view.add(self._mesh_atoms_ghost)
            if ghost_bonds:
                g_rad = min(radial, 10)
                self._anim_ghost_bonds = list(ghost_bonds)
                self._anim_ghost_orders = list(ghost_orders)
                self._anim_ghost_radial = g_rad
                gbm = build_bond_mesh(
                    self.symbols, self.coords, ghost_bonds, g_rad,
                    radius=float(app["bond_radius"]),
                    scheme=app["scheme"], mono=tuple(app["mono_color"]),
                    bond_color=app["bond_color"], bond_orders=ghost_orders)
                if len(gbm["faces"]):
                    gb_rgba = np.hstack([
                        gbm["colors"],
                        np.full((len(gbm["colors"]), 1), GHOST_BOND_ALPHA, dtype=np.float64),
                    ])
                    self._mesh_bonds_ghost = visuals.Mesh(
                        vertices=gbm["vertices"], faces=gbm["faces"],
                        vertex_colors=gb_rgba, shading=None)
                    self._set_light(self._mesh_bonds_ghost, 0.45, 0.55, 0.3, 30.0)
                    self._mesh_bonds_ghost.set_gl_state(
                        'translucent', depth_test=True, depth_mask=False)
                    f_gb = self._mesh_bonds_ghost.shading_filter
                    if f_gb is not None and hasattr(f_gb, "set_normals_fast"):
                        f_gb._skip_auto_normals = True
                        _, gbn = build_bond_fast_buffers(
                            self.coords, ghost_bonds, ghost_orders, g_rad,
                            float(app["bond_radius"]), self.symbols)
                        f_gb.set_normals_fast(gbn)
                    self._mesh_bonds_ghost.order = 3
                    self.view.add(self._mesh_bonds_ghost)

        # 非共价接触虚线默认关闭（避免出现莫名蓝虚线；右键菜单可随时开关）
        self._mesh_nonbonded = []
        if self._show_nonbonded and vis_idx:
            contacts = [c for c in guess_nonbonded_contacts(self.symbols, self.coords)
                        if c[1] not in self._hidden and c[2] not in self._hidden]
            by_kind: dict[str, list] = {"HB": [], "XB": [], "ChB": []}
            for kind, i, j in contacts:
                by_kind[kind].append((i, j))
            colors = {"HB": (0.20, 0.55, 0.95, 0.75),
                      "XB": (0.10, 0.70, 0.40, 0.75),
                      "ChB": (0.95, 0.60, 0.10, 0.75)}
            for kind, pairs in by_kind.items():
                if not pairs:
                    continue
                pts = build_hbond_lines(self.coords, pairs)
                line = visuals.Line(pos=pts, color=colors[kind], width=1.5,
                                    connect="segments")
                line.order = 2
                self.view.add(line)
                self._mesh_nonbonded.append(line)
        atoms_vis = bool(getattr(self, "_atoms_visible", True))
        for vis in (self._mesh_atoms, self._mesh_bonds,
                    self._mesh_atoms_ghost, self._mesh_bonds_ghost):
            if vis is not None:
                vis.visible = atoms_vis
        if self.group_highlights or self.selected:
            self._draw_selection()

    def set_mesh_quality(self, quality: str) -> None:
        """原地切换球棍网格精细度，保留选区、隐藏原子、振动状态与当前相机视角/缩放。"""
        q = str(quality)
        if q not in QUALITY:
            return
        if q == self._quality and self._mesh_atoms is not None:
            return
        self._quality = q
        if len(self.symbols):
            self._rebuild_meshes()
            if self._surface_result is not None and self._surface_kind is not None:
                self._apply_surface_visual()
        self.update()

    def set_trajectory_frame(self, symbols, coords, quality, *, refit=False):
        """Reuse buffers only if the new frame still has the same colored bond segments."""
        if list(symbols) != list(self.symbols) or self.coords.shape != coords.shape:
            self.load_structure(symbols, coords, quality, preserve_view=True, refit=refit)
            return
        self.coords = np.asarray(coords, dtype=np.float64)
        self._cached_pivot = None
        self._vib_base = self._vib_vectors = None
        bonds, orders = self._current_bonds()
        visible, ghost = [], []
        for pair, order in zip(bonds, orders):
            target = ghost if pair[0] in self._hidden or pair[1] in self._hidden else visible
            target.append((pair, order))
        unchanged = (quality == self._quality and not self._show_nonbonded
                     and not self.appearance["publication"]
                     and visible == list(zip(self._cached_bonds, self._cached_orders))
                     and ghost == list(zip(self._anim_ghost_bonds, self._anim_ghost_orders)))
        if unchanged:
            self.set_coords(self.coords)
        else:
            self._quality = quality
            self._surface_result = self._esp_extrema_info = None
            self._rebuild_meshes()
            self._schedule_surface()
            self._rebuild_atom_labels()
            self.update()
        if refit:
            self._fit_camera(preserve_rotation=True)

    def set_coords(self, coords: np.ndarray) -> None:
        """极速更新坐标（振动动画/滑杆实时位移）：含隐藏原子(Ctrl+H)也全程直写 GPU VertexBuffer，60 FPS 无卡顿。"""
        self.coords = np.asarray(coords, dtype=np.float64)
        self._cached_pivot = None
        self._surface_result = None
        self._esp_extrema_info = None
        if self._surface_kind is not None:
            self._schedule_surface(delay=200)
        can_fast = (
            self._anim_tpl_fv is not None
            and (self._mesh_atoms is not None or self._mesh_atoms_ghost is not None)
        )
        if not can_fast:
            self._rebuild_meshes()
            self._rebuild_atom_labels()
            self._follow_vib_arrows()
            self._follow_selection_overlays()
            self.update()
            return

        # 首次绘制前确保各 MeshVisual 已初始化 GPU 顶点/颜色缓冲
        for _m in (self._mesh_atoms, self._mesh_bonds, self._mesh_atoms_ghost, self._mesh_bonds_ghost):
            if _m is not None and getattr(_m, "_data_changed", False):
                _m._update_data()

        if self._mesh_atoms is not None and self._anim_vis_idx:
            vis_coords = self.coords[self._anim_vis_idx].astype(np.float32)
            v_atoms = (self._anim_tpl_fv[None, :, :, :] * self._anim_radii[:, None, None, None]
                       + vis_coords[:, None, None, :]).reshape(-1, 3)
            self._mesh_atoms._vertices.set_data(np.ascontiguousarray(v_atoms, dtype=np.float32),
                                                convert=False)

        if self._mesh_bonds is not None and self._cached_bonds:
            bv, bn = build_bond_fast_buffers(
                self.coords, self._cached_bonds, self._cached_orders,
                self._anim_radial, float(self.appearance["bond_radius"]), self.symbols)
            self._mesh_bonds._vertices.set_data(bv, convert=False)
            f_bond = self._mesh_bonds.shading_filter
            if f_bond is not None and hasattr(f_bond, "set_normals_fast"):
                f_bond.set_normals_fast(bn)

        if (
            self._mesh_atoms_ghost is not None
            and getattr(self, "_anim_hid_idx", None)
            and getattr(self, "_anim_hid_tpl_fv", None) is not None
        ):
            hid_coords = self.coords[self._anim_hid_idx].astype(np.float32)
            v_hid = (
                self._anim_hid_tpl_fv[None, :, :, :] * self._anim_hid_radii[:, None, None, None]
                + hid_coords[:, None, None, :]
            ).reshape(-1, 3)
            self._mesh_atoms_ghost._vertices.set_data(
                np.ascontiguousarray(v_hid, dtype=np.float32), convert=False)

        if self._mesh_bonds_ghost is not None and getattr(self, "_anim_ghost_bonds", None):
            gbv, gbn = build_bond_fast_buffers(
                self.coords, self._anim_ghost_bonds, self._anim_ghost_orders,
                self._anim_ghost_radial, float(self.appearance["bond_radius"]), self.symbols)
            self._mesh_bonds_ghost._vertices.set_data(gbv, convert=False)
            f_gb = self._mesh_bonds_ghost.shading_filter
            if f_gb is not None and hasattr(f_gb, "set_normals_fast"):
                f_gb.set_normals_fast(gbn)

        if self._labels_on or self._custom_atom_labels is not None or self._labels is not None:
            self._rebuild_atom_labels()
        self._follow_vib_arrows()
        self._follow_selection_overlays()
        self.update()

    def set_attribute_colors(self, colors) -> None:
        """按每原子 RGB (N,3) 属性着色（电荷/自旋布居等）；传 None 恢复元素配色。"""
        self._attr_colors = (np.asarray(colors, dtype=np.float64)
                             if colors is not None else None)
        self._rebuild_meshes()
        self._rebuild_atom_labels()
        self.update()

    def set_dipole(self, vector, *, scale: float = 1.0, origin_mode: str = "geometry"):
        """绘制分子偶极矩箭头（对标 GaussView 6：支持自定义长度倍率与几何/质心/核电荷起点）。"""
        if self._dipole_arrow is not None:
            self._dipole_arrow.parent = None
            self._dipole_arrow = None
        if vector is not None and len(self.coords):
            vec = np.asarray(vector, dtype=float)
            norm = np.linalg.norm(vec)
            if np.isfinite(norm) and norm > 1e-8:
                if origin_mode == "mass" and len(self.symbols) == len(self.coords):
                    from core.elements import atomic_mass
                    w = np.array([atomic_mass(s) for s in self.symbols], dtype=float)
                    center = (self.coords * w[:, None]).sum(axis=0) / max(float(w.sum()), 1e-9)
                elif origin_mode == "nuclear" and len(self.symbols) == len(self.coords):
                    w = np.array([float(lookup(s)["z"]) for s in self.symbols], dtype=float)
                    center = (self.coords * w[:, None]).sum(axis=0) / max(float(w.sum()), 1e-9)
                else:
                    center = self.coords.mean(axis=0)
                base_len = max(2.0, 0.56 * float(np.linalg.norm(np.ptp(self.coords, axis=0))))
                length = base_len * float(np.clip(scale, 0.25, 4.0))
                direction = vec / norm
                end = center + length * direction
                base = end - 0.14 * length * direction
                side = np.cross(direction, np.eye(3)[np.argmin(np.abs(direction))])
                side *= 0.058 * length / max(float(np.linalg.norm(side)), 1e-9)
                other = np.cross(direction, side)
                points = np.array([center, end, end, base + side, end, base - side,
                                   end, base + other, end, base - other])
                self._dipole_arrow = visuals.Line(
                    pos=points, color="#1D4ED8", width=3.2, antialias=True,
                    method="gl", connect="segments", parent=self.view.scene)
                self._dipole_arrow.set_gl_state(depth_test=False, depth_mask=False)
                self._dipole_arrow.order = 9
        self.update()

    def set_surface_context(self, source_path: str | None = None,
                            charges: dict | None = None) -> None:
        """注入当前文档路径与解析电荷，供 ESP 表面计算并同步写出 `<stem>_esp.cube`。"""
        self._surface_source_path = source_path
        self._surface_charges = charges
        self._surface_result = None

    def set_surface(self, kind):
        if kind == "none":
            kind = None
        if kind is not None and self.has_orbitals:
            self.clear_orbital_surfaces()
            if self.orbitals_cleared_by_surface is not None:
                try:
                    self.orbitals_cleared_by_surface()
                except Exception:  # noqa: BLE001
                    swallowed("structure_viewer.set_surface")
        # 避免参数微调时重复销毁与重算同一 3D 表面网格
        if kind == self._surface_kind and (
            kind is None
            or self._surface_mesh is not None
            or self._surface_wire is not None
            or self._surface_timer.isActive()
        ):
            return
        self._surface_kind = kind
        # 若缓存结果仍匹配当前表面类型且几何未变，则直接零重算恢复显示
        if (kind is not None and self._surface_result is not None
                and self._surface_result.get("_kind") == kind
                and self._surface_result.get("_quality") == self._surface_quality
                and abs(float(self._surface_result.get("_probe", 1.4)) - self._surface_probe_radius) < 1e-4):
            self._apply_surface_visual()
            return
        self._schedule_surface()

    def set_surface_mode(self, kind):
        """兼容 surface_viewer 统一表面模式切换接口。"""
        self.set_surface(None if not kind or kind == "none" else kind)

    def set_surface_probe_radius(self, radius: float) -> None:
        """调节 SAS / SES 溶剂探针半径（Å），若当前处于 SAS/SES 自动重建。"""
        r = float(np.clip(radius, 0.5, 4.0))
        if abs(r - self._surface_probe_radius) < 1e-4:
            return
        self._surface_probe_radius = r
        self._surface_result = None
        self.appearance["surface_probe_radius"] = r
        if self._surface_kind in ("sas", "ses"):
            self._schedule_surface()

    @property
    def has_orbitals(self) -> bool:
        slots = getattr(self, "_orbital_slots", None)
        if slots and any(getattr(s, "is_phase_active", False) for s in slots):
            return True
        return bool(getattr(self, "_orbital_meshes", None) or getattr(self, "_orbital_wire_lines", None))

    def _ensure_orbital_slots(self) -> list:
        if len(self._orbital_slots) == 2 and all(s.parent is not None for s in self._orbital_slots):
            return self._orbital_slots
        for s in list(self._orbital_slots):
            try:
                s.parent = None
            except Exception:  # noqa: BLE001
                pass
        style_key = self._orbital_style if self._orbital_style in SURFACE_STYLE_PRESETS else "vmd_semi_rb"
        slot_pos = IndexedOrbitalVisual(
            base_color=self._orbital_pos_col,
            opacity=self._orbital_opacity,
            style=style_key,
            order=5,
        )
        slot_neg = IndexedOrbitalVisual(
            base_color=self._orbital_neg_col,
            opacity=self._orbital_opacity,
            style=style_key,
            order=7,
        )
        self.view.add(slot_pos)
        self.view.add(slot_neg)
        self._orbital_slots = [slot_pos, slot_neg]
        self._orbital_filters = [slot_pos, slot_neg]
        return self._orbital_slots

    def show_atoms(self, on: bool) -> None:
        """控制分子球棍显隐（显示分子轨道时可单独隐藏骨架）。"""
        self._atoms_visible = bool(on)
        for vis in (self._mesh_atoms, self._mesh_bonds,
                    self._mesh_atoms_ghost, self._mesh_bonds_ghost):
            if vis is not None:
                vis.visible = self._atoms_visible
        self.update()

    def clear_orbital_surfaces(self) -> None:
        """清除当前画布上的分子轨道等值面（持久保留双相槽位，仅切换为不可见以实现 0 重编译恢复）。"""
        for slot in getattr(self, "_orbital_slots", ()):
            try:
                slot.set_phase_visible(False)
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.clear_orbital_surfaces")
        for m in (list(self._orbital_meshes) + list(self._orbital_depth_meshes)
                  + list(self._orbital_wire_lines)):
            try:
                m.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.clear_orbital_surfaces")
        self._orbital_meshes = []
        self._orbital_depth_meshes = []
        self._orbital_wire_lines = []
        self._last_orbital_surfaces = []
        self.update()

    def set_orbital_surfaces(
        self,
        surfaces: list,
        *,
        pos_color: tuple[float, float, float, float] | None = None,
        neg_color: tuple[float, float, float, float] | None = None,
        opacity: float | None = None,
        style: str | None = None,
        fast_preview: bool = False,
    ) -> None:
        """在主画布原位渲染正负相位分子轨道等值面（IndexedOrbitalVisual 持久双槽位：0 次 GLSL 重编译，9.2× 带宽缩减）。"""
        self._hibernated_secondary = False
        if pos_color is not None:
            self._orbital_pos_col = tuple(float(x) for x in pos_color)
        if neg_color is not None:
            self._orbital_neg_col = tuple(float(x) for x in neg_color)
        if opacity is not None:
            self._orbital_opacity = max(0.15, min(1.0, float(opacity)))
        if style is not None and (style in SURFACE_STYLE_PRESETS or style == "wireframe"):
            self._orbital_style = str(style)

        non_empty = [s for s in (surfaces or ()) if not getattr(s, "is_empty", False) and len(getattr(s, "faces", ())) > 0]
        if non_empty and (self._surface_kind is not None or self._surface_mesh is not None or self._surface_wire is not None):
            self.set_surface(None)

        for m in list(self._orbital_wire_lines):
            try:
                m.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.set_orbital_surfaces")
        self._orbital_wire_lines = []
        self._last_orbital_surfaces = list(non_empty)

        if not non_empty:
            for slot in getattr(self, "_orbital_slots", ()):
                slot.set_phase_visible(False)
            self.update()
            return

        is_wire = (self._orbital_style == "wireframe")
        if is_wire:
            for slot in getattr(self, "_orbital_slots", ()):
                slot.set_phase_visible(False)
            for surf in non_empty:
                color = self._orbital_pos_col if surf.sign > 0 else self._orbital_neg_col
                seg_pos, _ = extract_wireframe_edges(surf.vertices, surf.faces, max_segments=22_000)
                if len(seg_pos):
                    line_col = (color[0], color[1], color[2], min(1.0, max(0.25, self._orbital_opacity)))
                    line = visuals.Line(
                        pos=seg_pos, color=line_col, width=1.25,
                        connect="segments", antialias=True,
                    )
                    line.set_gl_state(
                        "translucent", depth_test=True, depth_mask=False,
                        blend_func=("src_alpha", "one_minus_src_alpha", "one", "one_minus_src_alpha"),
                    )
                    line.order = 5
                    self.view.add(line)
                    self._orbital_wire_lines.append(line)
            self.update()
            return

        is_fast = bool(fast_preview or any(getattr(s, "_fast_preview", False) for s in non_empty))
        style_cfg = SURFACE_STYLE_PRESETS.get(self._orbital_style, SURFACE_STYLE_PRESETS["vmd_semi_rb"])
        base_ao = float(style_cfg.get("ao_strength", 0.34))
        eff_ao = float(self._orbital_ao_override) if self._orbital_ao_override is not None else base_ao
        ao_strength = 0.0 if is_fast else max(0.0, min(1.0, eff_ao))

        ao_map: dict[int, np.ndarray | None] = {}
        if ao_strength > 0.0:
            need_compute = any(
                getattr(s, "_occ_cache", None) is None
                or len(getattr(s, "_occ_cache", ())) != len(s.vertices)
                for s in non_empty
            )
            if need_compute:
                radii = (np.array([atom_radius(s) * float(self.appearance.get("atom_scale", 1.0))
                                   for s in self.symbols], dtype=np.float32)
                         if len(self.symbols) == len(self.coords) else None)
                raw_ao = compute_orbital_ao(
                    non_empty,
                    self.coords,
                    radii,
                    bond_pairs=self._cached_bonds,
                    bond_radius=float(self.appearance.get("bond_radius", 0.14)),
                    strength=0.75,
                )
                for s, a in zip(non_empty, raw_ao):
                    try:
                        s._occ_cache = ((1.0 - a) / np.float32(0.75)).astype(np.float32)
                        s._occ_cache_n = len(self.coords)
                    except Exception:  # noqa: BLE001
                        swallowed("structure_viewer.set_orbital_surfaces")
            for s in non_empty:
                occ = getattr(s, "_occ_cache", None)
                if occ is not None and len(occ) == len(s.vertices):
                    ao_map[id(s)] = np.clip(1.0 - np.float32(ao_strength) * occ, 0.24, 1.0).astype(np.float32)

        slot_pos, slot_neg = self._ensure_orbital_slots()
        pos_surf = next((s for s in non_empty if s.sign > 0), None)
        neg_surf = next((s for s in non_empty if s.sign < 0), None)

        for slot, surf, col in (
            (slot_pos, pos_surf, self._orbital_pos_col),
            (slot_neg, neg_surf, self._orbital_neg_col),
        ):
            if surf is not None:
                slot.set_surface_data(
                    surf.vertices,
                    getattr(surf, "vert_normals", None),
                    surf.faces,
                    ao_map.get(id(surf)),
                    base_color=col,
                    style=self._orbital_style,
                    opacity=self._orbital_opacity,
                )
            else:
                slot.set_phase_visible(False)

        self._sync_orbital_filter_states()
        self._sort_orbital_phase_orders()
        self.update()

    def set_orbital_style(self, style: str) -> None:
        """切换分子轨道等值面材质（即时应用对应 VMD 光照方程与 AO 强度，并重置单项材质覆盖）。"""
        if style not in SURFACE_STYLE_PRESETS and style != "wireframe":
            return
        self._orbital_style = str(style)
        self._orbital_ao_override = None
        self._orbital_mat_overrides = {"shininess": None, "transmode": None, "outline": None}
        try:
            settings.set("orbital_style", self._orbital_style)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_orbital_style")
        if not self._last_orbital_surfaces:
            return
        self.set_orbital_surfaces(
            self._last_orbital_surfaces,
            pos_color=self._orbital_pos_col,
            neg_color=self._orbital_neg_col,
            opacity=self._orbital_opacity,
            style=self._orbital_style,
        )

    def set_orbital_opacity(self, opacity: float) -> None:
        self._orbital_opacity = max(0.15, min(1.0, float(opacity)))
        if self._orbital_style == "wireframe" and self._last_orbital_surfaces:
            self.set_orbital_surfaces(
                self._last_orbital_surfaces,
                pos_color=self._orbital_pos_col,
                neg_color=self._orbital_neg_col,
                opacity=self._orbital_opacity,
                style="wireframe",
            )
            return
        if self._orbital_filters:
            for flt in self._orbital_filters:
                if hasattr(flt, "set_opacity"):
                    flt.set_opacity(self._orbital_opacity)
            self.update()

    def set_orbital_colors(
        self,
        pos_color: tuple[float, float, float, float],
        neg_color: tuple[float, float, float, float],
    ) -> None:
        self._orbital_pos_col = tuple(float(x) for x in pos_color)
        self._orbital_neg_col = tuple(float(x) for x in neg_color)
        if self._orbital_style != "wireframe" and len(self._orbital_slots) == 2:
            self._orbital_slots[0].set_base_color(self._orbital_pos_col)
            self._orbital_slots[1].set_base_color(self._orbital_neg_col)
            self.update()
            return
        if self._last_orbital_surfaces:
            self.set_orbital_surfaces(
                self._last_orbital_surfaces,
                pos_color=self._orbital_pos_col,
                neg_color=self._orbital_neg_col,
                opacity=self._orbital_opacity,
                style=self._orbital_style,
            )

    def set_surface_color(self, rgb: tuple[float, float, float]) -> None:
        """即时修改 VDW/SAS/SES 表面颜色（零重算网格）。"""
        col = tuple(float(c) for c in rgb[:3])
        self._surface_color = col
        self.appearance["surface_color"] = col
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_color")
        if self._surface_result is not None and self._surface_kind not in (None, "esp"):
            self._apply_surface_visual()
        elif self._surface_mesh is not None and self._surface_kind != "esp":
            self._surface_mesh.color = (*col, 1.0)
            self.update()

    def set_surface_opacity(self, opacity: float) -> None:
        """即时调节表面不透明度（0.05~1.0，零重算网格；半透明自动启用深度预通玻璃菲涅尔质感）。"""
        op = float(np.clip(opacity, 0.05, 1.0))
        self._surface_opacity = op
        self.appearance["surface_opacity"] = op
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_opacity")
        if self._surface_style == "wireframe" and self._surface_result is not None:
            self._apply_surface_visual()
            return
        if self._surface_mesh is not None:
            f = self._surface_mesh.shading_filter
            if f is not None and hasattr(f, "set_opacity"):
                f.set_opacity(op)
            elif op >= 0.99:
                self._surface_mesh.set_gl_state("opaque", depth_test=True, depth_mask=True)
                self._surface_mesh.order = 6
            else:
                self._surface_mesh.set_gl_state("translucent", depth_test=True, depth_mask=False)
                self._surface_mesh.order = 6
            self.update()

    def set_surface_style(self, style: str) -> None:
        """零网格重算切换分子表面光学材质（支持 7 套 GLSL 材质 + Wireframe 网格线框）。"""
        if style not in SURFACE_STYLE_PRESETS and style != "wireframe":
            return
        prev = self._surface_style
        self._surface_style = str(style)
        self.appearance["surface_style"] = self._surface_style
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_style")
        if self._surface_result is None or self._surface_kind is None:
            return
        # 若从玻璃材质切到另一套玻璃材质且 AO 状态不变，可直接秒改 Uniform
        ao_prev = prev not in ("wireframe", "glass_bubble")
        ao_now = self._surface_style not in ("wireframe", "glass_bubble")
        if (prev != "wireframe" and self._surface_style != "wireframe"
                and ao_prev == ao_now and self._surface_mesh is not None):
            f = self._surface_mesh.shading_filter
            if f is not None and hasattr(f, "set_style"):
                f.set_style(self._surface_style)
                self.update()
                return
        self._apply_surface_visual()

    def set_esp_colormap(self, cmap_key: str) -> None:
        """零网格重算切换 ESP 静电势色带（bwr / turbo / rdbu）。"""
        if cmap_key not in ESP_COLORMAPS:
            return
        if cmap_key == self._esp_colormap:
            return
        self._esp_colormap = str(cmap_key)
        self.appearance["esp_colormap"] = self._esp_colormap
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_esp_colormap")
        if self._surface_kind == "esp" and self._surface_result is not None:
            self._apply_surface_visual()

    def set_esp_vmax(self, vmax: float) -> None:
        """零网格重算调节 ESP 色标范围 ±vmax（0 表示自动 98% 分位）。"""
        v = max(0.0, float(vmax))
        if abs(v - self._esp_vmax_override) < 1e-6:
            return
        self._esp_vmax_override = v
        if self._surface_kind == "esp" and self._surface_result is not None:
            self._apply_surface_visual()

    def set_esp_extrema_visible(self, on: bool) -> None:
        """显隐 ESP 表面全局正/负极值点标记球（蓝=最大正电势，红=最小负电势）。"""
        flag = bool(on)
        if flag == self._esp_show_extrema:
            return
        self._esp_show_extrema = flag
        if self._surface_kind == "esp" and self._surface_result is not None:
            self._rebuild_esp_extrema()
            self.update()

    def esp_extrema_summary(self) -> tuple[float, float] | None:
        """返回当前 ESP 表面 (min_au, max_au)，无 ESP 数据返回 None。"""
        return self._esp_extrema_info

    def set_surface_quality(self, quality: str) -> None:
        """切换表面精细度（coarse / medium / fine / ultra）；若表面开启则后台重建。"""
        if quality == self._surface_quality:
            return
        self._surface_quality = str(quality)
        self._surface_result = None
        self.appearance["surface_quality"] = self._surface_quality
        try:
            settings.set("appearance", dict(self.appearance))
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_surface_quality")
        if self._surface_kind:
            self._schedule_surface()

    def _clear_surface_visuals(self) -> None:
        for attr in ("_surface_depth_mesh", "_surface_mesh", "_surface_wire"):
            vis = getattr(self, attr, None)
            if vis is not None:
                try:
                    vis.parent = None
                except Exception:  # noqa: BLE001
                    swallowed("structure_viewer._clear_surface_visuals")
                setattr(self, attr, None)
        for vis in self._surface_extrema_meshes:
            try:
                vis.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._clear_surface_visuals")
        self._surface_extrema_meshes = []

    def _schedule_surface(self, delay=0):
        if (self._surface_kind is None and self._surface_mesh is None
                and self._surface_wire is None and not self._surface_timer.isActive()):
            if self.surface_colorbar_changed:
                self.surface_colorbar_changed(None)
            return
        self._surface_generation += 1
        self._surface_timer.stop()
        if self._surface_kind is None:
            self._esp_extrema_info = None
        else:
            self._surface_result = None
        self._clear_surface_visuals()
        self.update()
        if self._surface_kind != "esp" and self.surface_colorbar_changed:
            self.surface_colorbar_changed(None)
        if self._surface_kind and not self._anim_mode and len(self.coords):
            self._surface_timer.start(delay)

    def _rebuild_esp_extrema(self) -> None:
        for vis in self._surface_extrema_meshes:
            try:
                vis.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._rebuild_esp_extrema")
        self._surface_extrema_meshes = []
        res = self._surface_result
        if (not self._esp_show_extrema or res is None or self._surface_kind != "esp"
                or "esp_values" not in res or not len(res["esp_values"])):
            return
        vals = np.asarray(res["esp_values"], dtype=np.float64)
        verts = np.asarray(res["vertices"], dtype=np.float32)
        if len(vals) != len(verts):
            return
        idx_min = int(np.argmin(vals))
        idx_max = int(np.argmax(vals))
        tv, tf = icosphere(2)
        rad = np.float32(0.18)
        for idx, col in ((idx_min, (0.92, 0.16, 0.16, 1.0)), (idx_max, (0.10, 0.42, 0.96, 1.0))):
            center = verts[idx]
            sv = (tv.astype(np.float32) * rad + center[None, :])
            m = visuals.Mesh(vertices=sv, faces=tf.astype(np.uint32), color=col, shading=None)
            apply_matcap(m, self.view.camera, spec_scale=0.9, material="ceramic")
            m.set_gl_state("opaque", depth_test=True, depth_mask=True)
            m.order = 7
            self.view.add(m)
            self._surface_extrema_meshes.append(m)

    def _apply_surface_visual(self) -> None:
        """按当前 style / colormap / ±vmax / opacity / extrema 零重算渲染缓存的分子表面网格。"""
        res = self._surface_result
        kind = self._surface_kind
        self._clear_surface_visuals()
        if res is None or not kind or not len(res.get("faces", ())):
            self.update()
            return

        verts = np.asarray(res["vertices"], dtype=np.float32)
        faces = res["faces"]
        use_ao = self._surface_style not in ("wireframe", "glass_bubble")
        ao = None
        if use_ao and res.get("vertex_normals") is not None and len(self.coords):
            ao = res.get("_ao_factor")
            if ao is None:
                radii = np.array([lookup(s)["rvdw"] for s in self.symbols], dtype=np.float32)
                ao = compute_surface_ao(
                    verts, res["vertex_normals"], self.coords, radii, strength=0.22,
                )
                res["_ao_factor"] = ao

        if kind == "esp" and "esp_values" in res:
            esp_vals = np.asarray(res["esp_values"], dtype=np.float64)
            auto_vmax = float(res.get("esp_vmax", 0.05))
            vmax = self._esp_vmax_override if self._esp_vmax_override > 1e-6 else auto_vmax
            lut = get_esp_lut(self._esp_colormap)
            vcols = map_esp_range(esp_vals, -vmax, vmax, lut).astype(np.float32)
            self._surface_esp_vmax = vmax
            self._surface_cube_path = res.get("cube_path")
            self._esp_extrema_info = (float(esp_vals.min()), float(esp_vals.max())) if len(esp_vals) else None
        else:
            vcols = np.tile(np.array(self._surface_color, dtype=np.float32), (len(verts), 1))
            self._surface_esp_vmax = None
            self._surface_cube_path = None
            self._esp_extrema_info = None

        if ao is not None and len(ao) == len(vcols):
            vcols = np.clip(vcols * ao[:, None], 0.0, 1.0).astype(np.float32)

        if self._surface_style == "wireframe":
            seg_pos, seg_col = extract_wireframe_edges(verts, faces, vcols, max_segments=28_000)
            if len(seg_pos):
                if seg_col is not None:
                    seg_col = seg_col.copy()
                    seg_col[:, 3] = min(1.0, max(0.25, self._surface_opacity))
                line = visuals.Line(
                    pos=seg_pos, color=seg_col, width=1.15,
                    connect="segments", antialias=True,
                )
                line.set_gl_state(
                    "translucent", depth_test=True, depth_mask=False,
                    blend_func=("src_alpha", "one_minus_src_alpha", "one", "one_minus_src_alpha"),
                )
                line.order = 5
                self.view.add(line)
                self._surface_wire = line
        else:
            self._surface_mesh = visuals.Mesh(
                vertices=verts, faces=faces,
                vertex_colors=vcols, shading=None,
            )
            self._surface_depth_mesh = create_depth_prepass_mesh(self._surface_mesh, order=5)
            shading = apply_glass_surface(
                self._surface_mesh, self.view.camera,
                opacity=self._surface_opacity,
                style=self._surface_style,
                depth_prepass_mesh=self._surface_depth_mesh, order=5,
            )
            shading._skip_auto_normals = True
            shading.set_normals_fast(res["normals"])
            self._apply_global_render_to_glass_filter(shading)
            self.view.add(self._surface_depth_mesh)
            self.view.add(self._surface_mesh)

        self._rebuild_esp_extrema()
        self.update()
        if self.surface_colorbar_changed:
            if kind == "esp" and self._surface_esp_vmax is not None:
                self.surface_colorbar_changed((self._surface_esp_vmax, "ESP", "a.u.", self._esp_colormap))
            else:
                self.surface_colorbar_changed(None)

    def _build_surface(self):
        from pathlib import Path as _Path
        from core.tasks import run_in_background
        from .surfaces import SURFACE_LABELS, SURFACE_QUALITIES, molecular_surface

        kind = self._surface_kind
        quality = self._surface_quality
        generation = self._surface_generation
        visible = [i for i in range(len(self.symbols)) if i not in self._hidden]
        if not kind or not visible:
            return
        q_label = SURFACE_QUALITIES.get(quality, SURFACE_QUALITIES["medium"])["label"]
        if self.surface_status_changed:
            if kind == "esp":
                self.surface_status_changed(tr("正在计算静电势表面（ESP · {q}）…").format(q=q_label))
            else:
                self.surface_status_changed(tr("正在生成 {lbl} 表面（{q}）…").format(lbl=SURFACE_LABELS[kind], q=q_label))

        # 过滤出可见原子对应的电荷子集
        charges_arg = None
        if kind == "esp" and isinstance(self._surface_charges, dict):
            n_all = len(self.symbols)
            if len(visible) == n_all:
                charges_arg = self._surface_charges
            else:
                charges_arg = {}
                for ck, entries in self._surface_charges.items():
                    if entries and len(entries) == n_all:
                        charges_arg[ck] = [entries[i] for i in visible]

        probe_r = float(getattr(self, "_surface_probe_radius", 1.40))

        def _compute():
            return molecular_surface(
                [self.symbols[i] for i in visible],
                self.coords[visible].copy(),
                kind,
                quality=quality,
                charges=charges_arg,
                source_path=self._surface_source_path,
                probe_radius=probe_r,
            )

        def ready(result, error):
            if generation != self._surface_generation:
                return
            if error is not None or not result or not len(result["faces"]):
                self._surface_result = None
                if self.surface_colorbar_changed:
                    self.surface_colorbar_changed(None)
                if self.surface_status_changed:
                    self.surface_status_changed(f"未生成分子表面：{error or '网格为空'}")
                return
            result["_kind"] = kind
            result["_quality"] = quality
            result["_probe"] = probe_r
            self._surface_result = result
            self._apply_surface_visual()
            if self.surface_status_changed:
                if kind == "esp":
                    src_tag = result.get("esp_source", "")
                    cpath = result.get("cube_path") or self._surface_cube_path
                    cube_suffix = f" · {_Path(cpath).name}" if cpath else ""
                    ext = ""
                    if self._esp_extrema_info is not None:
                        mn, mx = self._esp_extrema_info
                        ext = f" · 极值 [{mn * 627.509:+.1f}, {mx * 627.509:+.1f}] kcal/mol"
                    self.surface_status_changed(
                        f"静电势 (ESP · {q_label} · {src_tag}){ext}{cube_suffix}")
                else:
                    suffix = f"，探针 {probe_r:.2f} Å" if kind != "vdw" else ""
                    self.surface_status_changed(f"{SURFACE_LABELS[kind]} 表面（{q_label}{suffix}）")

        run_in_background(_compute, (), on_done=ready)

    # ------------------------------------------------------------ 振动模式

    def set_vibration(self, vectors) -> None:
        """准备振动动画：``vectors`` 为每原子 [dx,dy,dz]（已按质量校正/归一）。"""
        if not len(self.coords):
            return
        vec = np.asarray(vectors, dtype=np.float64)
        if vec.shape != self.coords.shape:
            return
        self._vib_vectors = vec
        self._vib_base = self.coords.copy()
        if self._vib_arrows_on:
            self._rebuild_vib_arrows()

    def set_vibration_vectors_visible(self, on: bool, *, scale: float | None = None,
                                      vectors=None) -> None:
        """显隐 GaussView 6 风格三维振动位移箭头（静态呈现当前模式的各原子振动方向与相对幅度）。"""
        self._vib_arrows_on = bool(on)
        if scale is not None:
            self._vib_arrow_scale = float(np.clip(scale, 0.2, 6.0))
        if vectors is not None:
            vec = np.asarray(vectors, dtype=np.float64)
            if len(self.coords) and vec.shape == self.coords.shape:
                self._vib_vectors = vec
                if self._vib_base is None:
                    self._vib_base = self.coords.copy()
        if self._vib_arrows_on:
            self._rebuild_vib_arrows()
        else:
            self._clear_vib_arrows()
            self.update()

    def _clear_vib_arrows(self) -> None:
        if self._vib_arrows_vis is not None:
            try:
                self._vib_arrows_vis.parent = None
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._clear_vib_arrows")
            self._vib_arrows_vis = None

    def _rebuild_vib_arrows(self) -> None:
        """实体三维振动位移箭头（圆柱箭杆 + 圆锥箭头，带光照）；长度正比于各原子相对位移。"""
        from modules.structure_viewer.geometry import build_arrow_mesh

        self._clear_vib_arrows()
        self._vib_arrow_geo = None
        if not self._vib_arrows_on or self._vib_vectors is None or not len(self.coords):
            return
        vecs = np.asarray(self._vib_vectors, dtype=np.float64)
        if vecs.shape != self.coords.shape:
            return
        atom_scale = float(self.appearance.get("atom_scale", 1.0) or 0.0)
        offsets = np.array([atom_radius(s) * atom_scale * 0.92 for s in self.symbols], dtype=np.float64)
        geo = build_arrow_mesh(np.zeros_like(vecs), vecs, scale=float(self._vib_arrow_scale),
                               skip=set(self._hidden), offsets=offsets)
        if not len(geo["faces"]):
            self.update()
            return
        fidx = np.asarray(geo["faces"], dtype=np.int64).reshape(-1)
        geo["fidx"] = fidx
        self._vib_arrow_geo = geo
        verts = (geo["local"] + self.coords[geo["atom"]]).astype(np.float32)
        # shading=None：与原子 / 化学键一致按面展开顶点，MatCap 法线一次写入 GPU，
        # 动画逐帧只上传平移后的顶点，不再重算法线
        self._vib_arrows_vis = visuals.Mesh(
            vertices=verts, faces=geo["faces"], color=self._vib_arrow_color, shading=None,
            parent=self.view.scene,
        )
        self._vib_arrows_vis.set_gl_state("opaque", depth_test=True, depth_mask=True)
        self._vib_arrows_vis.order = 2
        try:   # 与原子 / 化学键同一套 MatCap 材质，箭头随视角保持立体高光
            self._set_light(self._vib_arrows_vis, 0.45, 0.55, 0.55)
            flt = self._vib_arrows_vis.shading_filter
            if flt is not None and hasattr(flt, "set_normals_fast"):
                flt._skip_auto_normals = True
                flt.set_normals_fast(np.asarray(geo["normals"], dtype=np.float32)[fidx])
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer._rebuild_vib_arrows")
        self.update()

    def _follow_vib_arrows(self) -> None:
        """动画 / 位移时让箭头跟随原子平移（方向与长度保持为当前模式的位移矢量）。"""
        geo = getattr(self, "_vib_arrow_geo", None)
        mesh = self._vib_arrows_vis
        if mesh is None or geo is None or not len(geo["faces"]):
            return
        if int(geo["atom"].max()) >= len(self.coords):
            return
        verts = (geo["local"] + self.coords[geo["atom"]]).astype(np.float32)
        fast = getattr(mesh, "_vertices", None)
        if fast is not None and "fidx" in geo:
            if getattr(mesh, "_data_changed", False):
                mesh._update_data()
            try:
                fast.set_data(np.ascontiguousarray(verts[geo["fidx"]]), convert=False)
                mesh.update()
                return
            except Exception:  # noqa: BLE001 —— 回退到完整更新
                swallowed("structure_viewer._follow_vib_arrows")
        mesh.set_data(vertices=verts, faces=geo["faces"], color=self._vib_arrow_color)

    def animate_vibration(self, scale: float) -> None:
        """按位移倍率 ``scale`` 振到 base + scale·vectors。"""
        if self._vib_vectors is None or self._vib_base is None:
            return
        self.set_coords(self._vib_base + scale * self._vib_vectors)

    def stop_vibration(self) -> None:
        """停止振动：回到基准结构。"""
        if self._vib_base is not None:
            self.set_coords(self._vib_base)
        self._vib_vectors = None
        self._vib_base = None
        self._clear_vib_arrows()

    def _fit_camera(self, preserve_rotation: bool = False) -> None:
        """把整个结构框进视野；旋转中心 = 分子重心（不是画面中心）。

        按当前朝向下的屏幕投影包围盒与画布宽高比自动适配显示大小（只调相机，不动坐标），
        用户尚未交互前画布尺寸变化时自动重新适配，消除大分子载入后显得过小的问题。
        preserve_rotation=True 时只重定中心与缩放、**保留当前四元数朝向**（切换帧不跳回默认视角）。
        """
        if not len(self.coords):
            return
        cam = self.view.camera
        if not preserve_rotation:
            cam.set_view(35.0, -12.0)
        scale = float(self.appearance.get("atom_scale", 1.0))
        radii = np.array([atom_radius(s) * scale for s in self.symbols], dtype=np.float64)
        fit = fit_view_to_coords(self.view, self.coords, radii)
        if fit is None:
            center = self.coords.mean(axis=0)
            span = self.coords.max(axis=0) - self.coords.min(axis=0)
            radius = 0.5 * float(np.linalg.norm(span)) + 1.5
            cam.center = tuple(center)
            cam.scale_factor = max(radius * 2.6, 6.0)
        else:
            center, sf = fit
            cam.center = tuple(float(v) for v in center)
            cam.scale_factor = sf
        self._autofit_pending = True
        self._autofit_size = tuple(int(v) for v in self.size)
        self._refresh_lighting()

    def cancel_autofit(self) -> None:
        """用户已主动调整视角或外部还原了相机时，停止画布尺寸变化引发的自动重新适配。"""
        self._autofit_pending = False

    def _maybe_refit_on_resize(self) -> None:
        if not getattr(self, "_autofit_pending", False) or not len(self.coords):
            return
        cur = tuple(int(v) for v in self.size)
        prev = getattr(self, "_autofit_size", None)
        if prev is not None and abs(cur[0] - prev[0]) < 4 and abs(cur[1] - prev[1]) < 4:
            return
        self._fit_camera(preserve_rotation=True)

    def reset_view(self) -> None:
        """只复位视角，不重建结构（给 app 的「复位视角」按钮用）。"""
        self._fit_camera()

    # ------------------------------------------------------------ 坐标轴

    def set_show_axes(self, on: bool) -> None:
        """左下角 XYZ 坐标轴显示/隐藏——随相机旋转实时同步。"""
        self._show_axes = bool(on)
        try:
            settings.set("show_axes", self._show_axes)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer.set_show_axes")
        if on and self._axes_overlay is None:
            self._axes_overlay = _AxesOverlay(self.native)
        ov = getattr(self, "_axes_overlay", None)
        if ov is not None:
            ov.setVisible(on)
            if on:
                self._position_axes_overlay()
                self._sync_axes_overlay()

    def _sync_axes_overlay(self) -> None:
        ov = getattr(self, "_axes_overlay", None)
        if ov is not None and getattr(self, "_show_axes", False):
            ov.sync_from_view(self.view)

    def _position_axes_overlay(self):
        ov = getattr(self, "_axes_overlay", None)
        if ov is None or not getattr(self, "_show_axes", False):
            return
        ov.move(10, max(0, self.native.height() - ov.height() - 10))
        ov.raise_()

    def on_resize(self, event):
        super().on_resize(event)
        self._maybe_refit_on_resize()
        self._position_axes_overlay()
        self._sync_axes_overlay()

    # ------------------------------------------------------------ 外观

    @property
    def display_preset(self) -> str:
        p = str(self.appearance.get("preset", "motong"))
        return p if p in STYLE_PRESETS else "motong"

    def set_display_preset(self, preset: str, *, bg: str | None = None,
                           force: bool = False, persist: bool = True) -> None:
        if preset not in STYLE_PRESETS:
            return
        if not force and preset == self.display_preset and (bg is None or bg == self.appearance.get("bg")):
            return
        resolved = resolve_preset_appearance(preset, bg=bg, base=self.appearance)
        patch = {k: resolved[k] for k in (
            "preset", "bg", "scheme", "atom_scale", "bond_radius",
            "bond_color", "color_overrides", "publication", "mono_color",
        ) if k in resolved}
        self.set_appearance(persist=persist, **patch)

    def set_appearance(self, *, persist: bool = True, **kwargs) -> None:
        """改外观（背景/配色/原子大小/键粗细/键颜色），立即生效并持久化。"""
        changed = {k: v for k, v in kwargs.items() if k in DEFAULT_APPEARANCE}
        if not changed:
            return
        self.appearance.update(changed)
        if persist:
            try:
                settings.set("appearance", dict(self.appearance))
                settings.set("appearance_rev", APPEARANCE_REV)
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer.set_appearance")
        self.bgcolor = self.appearance["bg"]
        if len(self.symbols):
            self._rebuild_meshes()
            if self._surface_result is not None and self._surface_kind is not None:
                # 骨架外观切换不破坏已算好的 3D 表面网格，零等待即时保持叠加
                self._apply_surface_visual()
        self.update()

    def reset_appearance(self) -> None:
        self._standard_appearance = None
        self.appearance = dict(DEFAULT_APPEARANCE)
        self._surface_color = tuple(self.appearance["surface_color"])
        self._surface_opacity = float(self.appearance["surface_opacity"])
        self._surface_quality = str(self.appearance["surface_quality"])
        settings.set("appearance", dict(self.appearance))
        settings.set("appearance_rev", APPEARANCE_REV)
        self.bgcolor = self.appearance["bg"]
        if len(self.symbols):
            self._rebuild_meshes()
            self._schedule_surface()
        self.update()

    # ------------------------------------------------------------ 高清离屏渲染

    def render_high_res(
        self,
        width: int = 2400,
        height: int = 1800,
        *,
        transparent: bool = False,
        supersample: int = 2,
        enhance_detail: bool = True,
    ) -> np.ndarray:
        """固定出版尺寸的高清离屏渲染（不依赖显示器分辨率，支持超采样抗锯齿与原子细节锐化）。"""
        from PySide6.QtCore import Qt as _QtCore
        from PySide6.QtGui import QImage

        tw = max(320, min(6000, int(width)))
        th = max(240, min(6000, int(height)))
        ss = max(1, min(2, int(supersample)))
        # 限制离屏 FBO 最大边长至 4096（兼容绝大多数桌面与集成 GPU）
        max_fbo = 4096
        scale_cap = min(float(ss), max_fbo / float(max(tw, th)))
        rw = max(tw, int(round(tw * scale_cap)))
        rh = max(th, int(round(th * scale_cap)))

        orig_quality = self._quality
        orig_bg = self.bgcolor
        upgraded_lod = False
        try:
            # 导出时自动提升球/键细分精度，消除高分辨率下的多边形折痕
            if enhance_detail and len(self.symbols) > 0:
                self._exporting_high_res = True
                self._rebuild_meshes()
                upgraded_lod = True

            render_bg = (0.0, 0.0, 0.0, 0.0) if transparent else self.appearance.get("bg", "#FFFFFF")
            from vispy import gloo
            self.set_current()
            pw, ph = (float(max(1, self.physical_size[0])), float(max(1, self.physical_size[1])))
            ar = float(rw) / float(rh)
            if (pw / ph) > ar:
                rect_h = ph
                rect_w = ph * ar
                x0, y0 = 0.5 * (pw - rect_w), 0.0
            else:
                rect_w = pw
                rect_h = pw / ar
                x0, y0 = 0.0, 0.5 * (ph - rect_h)

            fbo = gloo.FrameBuffer(
                color=gloo.RenderBuffer((rh, rw)),
                depth=gloo.RenderBuffer((rh, rw)),
            )
            self.push_fbo(fbo, (0, 0), self.size)
            try:
                # 绕过 VisPy push_fbo 将 fbo_size 误设为 canvas.size 的缺陷：
                # 将居中同纵横比区域等比映射到整张 (rw, rh) 高分 FBO，保证球体绝对正圆且铺满画幅
                self.transforms.configure(
                    viewport=(0, 0, rw, rh),
                    fbo_size=(rw, rh),
                    fbo_rect=(x0, y0, rect_w, rect_h),
                )
                if hasattr(self.view, "_update_scene_clipper"):
                    self.view._update_scene_clipper()
                self._draw_scene(bgcolor=render_bg)
                arr = fbo.read()
            finally:
                self.pop_fbo()
                fbo.delete()
                if hasattr(self.view, "_update_scene_clipper"):
                    self.view._update_scene_clipper()
            arr = np.ascontiguousarray(arr, dtype=np.uint8)
        finally:
            self._exporting_high_res = False
            if upgraded_lod:
                self._quality = orig_quality
                self._rebuild_meshes()
            self.bgcolor = orig_bg
            self.update()

        if arr.ndim != 3 or arr.shape[2] < 3:
            return arr
        if arr.shape[2] == 3:
            alpha_ch = np.full((arr.shape[0], arr.shape[1], 1), 255, dtype=np.uint8)
            arr = np.concatenate([arr, alpha_ch], axis=2)

        # 透明 FBO 在 SRC_ALPHA / ONE_MINUS_SRC_ALPHA + ONE / ONE_MINUS_SRC_ALPHA 下输出精确预乘 RGBA；
        # 在预乘空间完成平滑下采样后再转换为直通 RGBA，彻底消除透明边缘黑晕并完整保留半透明轨道/表面！
        src_fmt = QImage.Format_RGBA8888_Premultiplied if transparent else QImage.Format_RGBA8888
        if transparent or arr.shape[1] != tw or arr.shape[0] != th:
            qimg = QImage(
                arr.data, arr.shape[1], arr.shape[0], arr.shape[1] * 4, src_fmt,
            ).copy()
            if arr.shape[1] != tw or arr.shape[0] != th:
                qimg = qimg.scaled(
                    tw, th, _QtCore.IgnoreAspectRatio, _QtCore.SmoothTransformation,
                )
            straight = qimg.convertToFormat(QImage.Format_RGBA8888)
            ptr = straight.constBits()
            arr = np.frombuffer(ptr, dtype=np.uint8, count=tw * th * 4).reshape((th, tw, 4)).copy()

        # 轻度原子细节锐化（3×3 高斯反锐化掩模；透明导出时仅锐化实心像素，避免半透明边缘出现暗边振铃）
        if enhance_detail and arr.shape[0] >= 8 and arr.shape[1] >= 8:
            rgb = arr[..., :3].astype(np.float32)
            p = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
            blur = (
                p[:-2, :-2] + 2.0 * p[:-2, 1:-1] + p[:-2, 2:]
                + 2.0 * p[1:-1, :-2] + 4.0 * p[1:-1, 1:-1] + 2.0 * p[1:-1, 2:]
                + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]
            ) * (1.0 / 16.0)
            sharp = np.clip(rgb + 0.34 * (rgb - blur), 0.0, 255.0)
            arr = arr.copy()
            if transparent:
                opaque_mask = (arr[..., 3] >= 250)[..., None]
                arr[..., :3] = np.where(opaque_mask, sharp, rgb).astype(np.uint8)
            else:
                arr[..., :3] = sharp.astype(np.uint8)

        if not transparent:
            arr[..., 3] = 255
        return arr

    # ------------------------------------------------------------ 光照与高级渲染控制

    def _scene_bounds(self) -> tuple[tuple[float, float, float], float, tuple[float, float, float]]:
        """返回覆盖当前分子骨架 + 轨道等值面的 (center, radius, bg_rgb)，供自适应景深雾化与三维剖面裁剪使用。"""
        pts: list[np.ndarray] = []
        if len(self.coords):
            pts.append(self.coords)
        for s in getattr(self, "_last_orbital_surfaces", ()):
            sv = getattr(s, "vertices", None)
            if sv is not None and len(sv):
                pts.append(np.asarray(sv, dtype=np.float64))
        if pts:
            all_p = np.vstack(pts)
            lo = all_p.min(axis=0)
            hi = all_p.max(axis=0)
            center = 0.5 * (lo + hi)
            radius = max(1.8, 0.5 * float(np.linalg.norm(hi - lo)))
        else:
            center = np.zeros(3, dtype=np.float64)
            radius = 4.0
        bg_rgb = QColor(self.appearance.get("bg", T.VIEW_BG)).getRgbF()[:3]
        return (float(center[0]), float(center[1]), float(center[2])), float(radius), bg_rgb

    def _effective_depth_cue(self) -> float:
        if getattr(self, "_depth_cue_on", False):
            return float(np.clip(self._depth_cue_strength, 0.0, 1.0))
        if self.appearance.get("publication"):
            return 0.26
        return 0.0

    def _apply_global_render_to_glass_filter(self, flt) -> None:
        if flt is None:
            return
        center, radius, bg_rgb = self._scene_bounds()
        if hasattr(flt, "set_light_rig"):
            flt.set_light_rig(
                key_xy=self._studio_key_xy,
                ambient_scale=self._studio_ambient_scale,
                spec_gain=self._studio_spec_gain,
                fill_ratio=self._studio_fill_ratio,
                rim_ratio=self._studio_rim_ratio,
            )
        if hasattr(flt, "set_depth_cue"):
            flt.set_depth_cue(
                self._effective_depth_cue(),
                center=center,
                radius=radius,
                background=bg_rgb,
            )
        if hasattr(flt, "set_material_overrides"):
            flt.set_material_overrides(
                shininess=self._orbital_mat_overrides.get("shininess"),
                transmode=self._orbital_mat_overrides.get("transmode"),
                outline=self._orbital_mat_overrides.get("outline"),
            )
        if hasattr(flt, "set_clip_plane"):
            clip_z = (float(self._orbital_clip_pct) / 100.0) * (1.15 * radius)
            flt.set_clip_plane(bool(self._orbital_clip_on), clip_z, center=center, radius=radius)

    def _sync_orbital_filter_states(self) -> None:
        for flt in getattr(self, "_orbital_filters", ()):
            self._apply_global_render_to_glass_filter(flt)
        if getattr(self, "_surface_mesh", None) is not None:
            sflt = self._surface_mesh.shading_filter
            if sflt is not None:
                self._apply_global_render_to_glass_filter(sflt)

    def _sort_orbital_phase_orders(self) -> None:
        """按视图空间相位质心深度从远到近动态分配双遍层级（远瓣 order=5；近瓣 order=7），避免旋转 180° 后前后叠混反转。"""
        slots = getattr(self, "_orbital_slots", ())
        surfs = getattr(self, "_last_orbital_surfaces", ())
        if len(slots) != 2 or len(surfs) < 2:
            return
        pos_surf = next((s for s in surfs if s.sign > 0), None)
        neg_surf = next((s for s in surfs if s.sign < 0), None)
        if pos_surf is None or neg_surf is None:
            return
        try:
            _, _, u_out = screen_axes_world(self.view)
        except Exception:  # noqa: BLE001
            return
        pairs = ((slots[0], pos_surf), (slots[1], neg_surf))
        depths: list[tuple[float, object]] = []
        for slot, s in pairs:
            c = getattr(s, "_centroid_cache", None)
            if c is None:
                sv = getattr(s, "vertices", None)
                c = np.asarray(sv, dtype=np.float64).mean(axis=0) if (sv is not None and len(sv)) else np.zeros(3)
                try:
                    setattr(s, "_centroid_cache", c)
                except Exception:  # noqa: BLE001
                    pass
            depths.append((float(np.dot(c, u_out)), slot))
        depths.sort(key=lambda item: item[0])
        for rank, (_z, slot) in enumerate(depths):
            slot.set_base_order(5 + 2 * rank)

    def _sync_skeleton_matcap_filters(self) -> None:
        center, radius, bg_rgb = self._scene_bounds()
        dc = self._effective_depth_cue()
        custom_light = (
            self._studio_rig_key != "standard"
            or abs(self._studio_key_xy[0] - (-0.36)) > 1e-4
            or abs(self._studio_key_xy[1] - 0.42) > 1e-4
            or abs(self._studio_ambient_scale - 1.0) > 1e-4
            or abs(self._studio_spec_gain - 1.0) > 1e-4
        )
        for vis in (
            self._mesh_atoms,
            self._mesh_bonds,
            getattr(self, "_mesh_atoms_ghost", None),
            getattr(self, "_mesh_bonds_ghost", None),
            getattr(self, "_vib_arrows_vis", None),
        ):
            flt = getattr(vis, "shading_filter", None) if vis is not None else None
            if flt is None:
                continue
            if hasattr(flt, "set_depth_cue"):
                flt.set_depth_cue(dc, center=center, radius=radius, background=bg_rgb)
            if custom_light and hasattr(flt, "set_light_rig"):
                flt.set_light_rig(
                    key_xy=self._studio_key_xy,
                    ambient_scale=self._studio_ambient_scale,
                    spec_gain=self._studio_spec_gain,
                    fill_ratio=self._studio_fill_ratio,
                )

    def _set_light(self, mesh, ambient: float, diffuse: float, specular: float,
                   shininess: float = 50.0) -> None:
        """MatCap 球对称渲染：按当前顶刊样式预设自动匹配漫反射/镜面/轮廓材质，并同步摄影棚灯光与雾化。"""
        spec_scale = max(0.0, min(1.0, float(specular)))
        center, radius, background = self._scene_bounds()
        depth_cue = self._effective_depth_cue()
        preset_spec = STYLE_PRESETS.get(self.display_preset, STYLE_PRESETS["motong"])
        material = preset_spec.get("material", "ceramic")
        flt = apply_matcap(
            mesh, self.view.camera, spec_scale=spec_scale,
            depth_cue=depth_cue, background=background,
            material=material, scene_center=center, scene_radius=radius,
        )
        if (
            self._studio_rig_key != "standard"
            or abs(self._studio_key_xy[0] - (-0.36)) > 1e-4
            or abs(self._studio_key_xy[1] - 0.42) > 1e-4
            or abs(self._studio_ambient_scale - 1.0) > 1e-4
            or abs(self._studio_spec_gain - 1.0) > 1e-4
        ):
            flt.set_light_rig(
                key_xy=self._studio_key_xy,
                ambient_scale=self._studio_ambient_scale,
                spec_gain=self._studio_spec_gain,
                fill_ratio=self._studio_fill_ratio,
            )

    def get_projection_fov(self) -> float:
        return float(getattr(self.view.camera, "fov", 25.0) or 0.0)

    def set_projection_fov(self, fov: float) -> float:
        """无缝切换正交 (0°) 与透视 (10°~45°) 投影，保持分子视觉像素尺度零跳变。"""
        f_val = float(fov)
        if f_val > 0.5:
            self._last_perspective_fov = float(np.clip(f_val, 10.0, 45.0))
        applied = set_camera_fov_seamless(self.view, f_val, anchor=self._pivot())
        self._sync_axes_overlay()
        self._sync_label_sizes()
        self.update()
        return applied

    def set_depth_cue_params(self, enabled: bool, strength: float = 0.35) -> None:
        self._depth_cue_on = bool(enabled)
        self._depth_cue_strength = float(np.clip(strength, 0.0, 1.0))
        self._sync_skeleton_matcap_filters()
        self._sync_orbital_filter_states()
        self.update()

    def set_studio_light(
        self,
        *,
        rig: str | None = None,
        key_xy: tuple[float, float] | None = None,
        ambient_scale: float | None = None,
        spec_gain: float | None = None,
    ) -> None:
        if rig is not None and rig in STUDIO_LIGHT_RIGS:
            spec = STUDIO_LIGHT_RIGS[rig]
            self._studio_rig_key = str(rig)
            if key_xy is None:
                self._studio_key_xy = tuple(spec["key_xy"])
            if ambient_scale is None:
                self._studio_ambient_scale = float(spec["ambient_scale"])
            if spec_gain is None:
                self._studio_spec_gain = float(spec["spec_gain"])
            self._studio_fill_ratio = float(spec["fill_ratio"])
            self._studio_rim_ratio = float(spec["rim_ratio"])
        if key_xy is not None:
            self._studio_key_xy = (float(key_xy[0]), float(key_xy[1]))
        if ambient_scale is not None:
            self._studio_ambient_scale = float(np.clip(ambient_scale, 0.0, 2.0))
        if spec_gain is not None:
            self._studio_spec_gain = float(np.clip(spec_gain, 0.0, 2.0))
        self._sync_skeleton_matcap_filters()
        self._sync_orbital_filter_states()
        self.update()

    def set_orbital_ao_strength(self, strength: float | None) -> None:
        self._orbital_ao_override = None if strength is None else float(np.clip(strength, 0.0, 1.0))
        if self._last_orbital_surfaces:
            self.set_orbital_surfaces(
                self._last_orbital_surfaces,
                pos_color=self._orbital_pos_col,
                neg_color=self._orbital_neg_col,
                opacity=self._orbital_opacity,
                style=self._orbital_style,
            )

    def set_orbital_material_params(
        self,
        *,
        shininess: float | None = ...,
        transmode: float | None = ...,
        outline: float | None = ...,
    ) -> None:
        if shininess is not ...:
            self._orbital_mat_overrides["shininess"] = shininess
        if transmode is not ...:
            self._orbital_mat_overrides["transmode"] = transmode
        if outline is not ...:
            self._orbital_mat_overrides["outline"] = outline
        self._sync_orbital_filter_states()
        self.update()

    def set_orbital_clip_plane(self, enabled: bool, offset_pct: float = 0.0) -> None:
        self._orbital_clip_on = bool(enabled)
        self._orbital_clip_pct = float(np.clip(offset_pct, -100.0, 100.0))
        self._sync_orbital_filter_states()
        self.update()

    def reset_orbital_advanced_render(self) -> None:
        """一键将投影、空间雾化、摄影棚灯光、AO、材质微调与剖面裁剪恢复为默认出版级状态。"""
        self._depth_cue_on = False
        self._depth_cue_strength = 0.35
        self._orbital_ao_override = None
        self._orbital_mat_overrides = {"shininess": None, "transmode": None, "outline": None}
        self._orbital_clip_on = False
        self._orbital_clip_pct = 0.0
        self.set_projection_fov(25.0)
        self._studio_rig_key = "standard"
        std = STUDIO_LIGHT_RIGS["standard"]
        self._studio_key_xy = tuple(std["key_xy"])
        self._studio_ambient_scale = float(std["ambient_scale"])
        self._studio_spec_gain = float(std["spec_gain"])
        self._studio_fill_ratio = float(std["fill_ratio"])
        self._studio_rim_ratio = float(std["rim_ratio"])
        for vis in (
            self._mesh_atoms,
            self._mesh_bonds,
            getattr(self, "_mesh_atoms_ghost", None),
            getattr(self, "_mesh_bonds_ghost", None),
            getattr(self, "_vib_arrows_vis", None),
        ):
            flt = getattr(vis, "shading_filter", None) if vis is not None else None
            if flt is not None and hasattr(flt, "set_light_rig"):
                flt.set_light_rig(
                    key_xy=self._studio_key_xy,
                    ambient_scale=self._studio_ambient_scale,
                    spec_gain=self._studio_spec_gain,
                    fill_ratio=self._studio_fill_ratio,
                )
        self._sync_skeleton_matcap_filters()
        if self._last_orbital_surfaces:
            self.set_orbital_surfaces(
                self._last_orbital_surfaces,
                pos_color=self._orbital_pos_col,
                neg_color=self._orbital_neg_col,
                opacity=self._orbital_opacity,
                style=self._orbital_style,
            )
        else:
            self._sync_orbital_filter_states()
            self.update()

    def _refresh_lighting(self, *, zoom_changed: bool = True, interactive: bool = False) -> None:
        """视角变化钩子：交互拖动时节流子控件坐标轴重绘并实时更新正负叶瓣前后渲染次序。"""
        if len(self._orbital_filters) >= 2:
            self._sort_orbital_phase_orders()
        if interactive:
            import time
            now = time.monotonic()
            if (now - getattr(self, "_last_axes_sync_t", 0.0)) >= 0.032:
                self._last_axes_sync_t = now
                self._sync_axes_overlay()
        else:
            self._sync_axes_overlay()
        if zoom_changed:
            self._sync_label_sizes()
        self.update()

    # ------------------------------------------------------------ 标签

    def _adaptive_label_font_size(self, *, base: float = 9.5) -> float:
        """按当前相机缩放比例（像素/Å）等比计算 3D 原子标签字号，缩小时同步缩小避免重叠。"""
        w, h = self.size
        px_span = float(min(max(1, w), max(1, h)))
        sf = max(0.5, float(getattr(self.view.camera, "scale_factor", 10.0) or 10.0))
        px_per_ang = px_span / sf
        atom_sc = float(self.appearance.get("atom_scale", 1.0))
        raw = base * (px_per_ang / 72.0) * max(0.70, min(1.20, atom_sc))
        clamped = max(2.0, min(14.0, raw))
        return round(clamped * 2.0) * 0.5

    def _sync_label_sizes(self) -> None:
        if self._labels is not None:
            fs = self._adaptive_label_font_size(base=9.0)
            if abs(fs - self._label_font_size) >= 0.45:
                self._label_font_size = fs
                try:
                    self._labels.font_size = fs
                except Exception:  # noqa: BLE001
                    swallowed("structure_viewer._sync_label_sizes")

    @property
    def label_mode(self) -> str:
        return getattr(self, "_label_mode", "symbol_index" if self._labels_on else "off")

    def set_label_mode(self, mode: str) -> None:
        """切换三维原子标签模式：off（关闭）| index（仅编号）| symbol_index（元素+编号）。"""
        norm = mode if mode in ("off", "index", "symbol_index") else "off"
        self._label_mode = norm
        self._labels_on = (norm != "off")
        self._rebuild_atom_labels()

    def show_labels(self, on: bool) -> None:
        """元素符号标签开/关（兼容旧布尔接口）。"""
        self.set_label_mode("symbol_index" if on else "off")

    def _compose_atom_label_texts(self) -> tuple[list[int], list[str]]:
        """合并同一原子上的多种标注（元素编号 + 电荷/自旋/超精细等数值），以逗号分隔，避免重叠。"""
        mode = self.label_mode
        custom = self._custom_atom_labels
        idx_out: list[int] = []
        txt_out: list[str] = []
        for i, sym in enumerate(self.symbols):
            if i in self._hidden:
                continue
            parts: list[str] = []
            if mode == "index":
                parts.append(str(i + 1))
            elif mode == "symbol_index":
                parts.append(f"{sym}{i + 1}")
            if custom is not None and i < len(custom):
                extra = str(custom[i]).strip()
                if extra:
                    parts.append(extra)
            if parts:
                idx_out.append(i)
                txt_out.append(", ".join(parts))
        return idx_out, txt_out

    def _rebuild_atom_labels(self) -> None:
        """以单一文本图层渲染全部原子标签（统一字号、统一高对比字色，多来源标注自动合并）。"""
        for attr in ("_labels", "_custom_labels_vis"):
            vis = getattr(self, attr, None)
            if vis is not None:
                try:
                    vis.parent = None
                except Exception:  # noqa: BLE001
                    swallowed("structure_viewer._rebuild_atom_labels")
                setattr(self, attr, None)
        if not len(self.coords):
            self.update()
            return
        vis_idx, texts = self._compose_atom_label_texts()
        if not vis_idx:
            self.update()
            return
        # 大体系（>250 个可见标签）按屏幕 36×22 px 逻辑网格桶只保留最近前景标签（选中原子必留）
        if len(vis_idx) > 250:
            try:
                proj = self.view.scene.transform.map(self.coords[vis_idx])
                w_col = proj[:, 3]
                valid_w = w_col > 1e-6
                safe_w = np.where(valid_w, w_col, 1.0)
                px = proj[:, :2] / safe_w[:, None]
                depth = proj[:, 2] / safe_w
                sel_set = set(self.selected)
                kept_pos: set[int] = set()
                buckets: dict[tuple[int, int], tuple[float, int]] = {}
                for pos_i, atom_i in enumerate(vis_idx):
                    if not valid_w[pos_i]:
                        continue
                    if atom_i in sel_set:
                        kept_pos.add(pos_i)
                        bx, by = int(px[pos_i, 0] // 36.0), int(px[pos_i, 1] // 22.0)
                        buckets[(bx, by)] = (-1e18, pos_i)
                        continue
                    bx, by = int(px[pos_i, 0] // 36.0), int(px[pos_i, 1] // 22.0)
                    z_val = float(depth[pos_i])
                    prev = buckets.get((bx, by))
                    if prev is None or z_val < prev[0]:
                        buckets[(bx, by)] = (z_val, pos_i)
                for _z, pos_i in buckets.values():
                    kept_pos.add(pos_i)
                if kept_pos:
                    order_kept = sorted(kept_pos)
                    vis_idx = [vis_idx[p] for p in order_kept]
                    texts = [texts[p] for p in order_kept]
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._rebuild_atom_labels.declutter")
        app = self.appearance
        label_colors = []
        for idx in vis_idx:
            s = self.symbols[idx]
            if self._attr_colors is not None and idx < len(self._attr_colors):
                r, g, b = (float(c) * 255.0 for c in self._attr_colors[idx][:3])
            else:
                r, g, b = display_color(
                    s, app["scheme"], tuple(app["mono_color"]),
                    color_overrides=app.get("color_overrides"),
                )
            lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
            # 深色原子（C/N/O/Br/I 等）用纯白字，浅色原子（H/S 等）用深炭黑字
            label_colors.append((1.0, 1.0, 1.0, 1.0) if lum < 145 else (0.06, 0.09, 0.16, 1.0))
        self._label_font_size = self._adaptive_label_font_size(base=9.0)
        self._labels = visuals.Text(pos=self.coords[vis_idx], text=texts,
                                    color=np.array(label_colors, dtype=np.float32),
                                    font_size=self._label_font_size, bold=True,
                                    anchor_x="center", anchor_y="center",
                                    depth_test=False)
        self._labels.order = 12
        self.view.add(self._labels)
        self.update()

    def _build_labels(self) -> None:
        self._rebuild_atom_labels()

    def set_custom_atom_labels(self, labels: list[str] | None) -> None:
        """在三维原子上标注自定义数值（电荷/自旋/NMR/HFC）；与元素编号标签同开时以逗号合并显示。"""
        self._custom_atom_labels = None if labels is None else [str(x) for x in labels]
        self._rebuild_atom_labels()

    def _build_custom_labels(self) -> None:
        self._rebuild_atom_labels()

    # ------------------------------------------------------------ 相机工具

    def _screen_dist_to_world(self, dp):
        """屏幕像素位移 -> 世界位移（照搬 vispy TurntableCamera 平移换算）。"""
        cam = self.view.camera
        norm = float(np.mean(self.size))
        dist = np.asarray(dp, dtype=np.float64) / norm * cam.scale_factor
        dist[1] *= -1
        dx, dy, dz = cam._dist_to_trans(dist)
        ff = cam._flip_factors
        up, forward, right = cam._get_dim_vectors()
        wx, wy, wz = right * dx + forward * dy + up * dz
        return np.array([ff[0] * wx, ff[1] * wy, ff[2] * wz], dtype=np.float64)

    def _world_to_px(self, pos):
        p = self.view.scene.transform.map(pos)
        w = p[3] if p[3] != 0 else 1.0
        return (p[0] / w, p[1] / w)

    def _cursor_world(self, pos):
        """光标指向的世界点（在过 camera.center 的深度面上，作缩放锚点）。"""
        cam = self.view.camera
        center_px = self._world_to_px(cam.center)
        dp = np.array(pos, dtype=np.float64) - np.array(center_px, dtype=np.float64)
        return np.asarray(cam.center, dtype=np.float64) + self._screen_dist_to_world(dp)

    def _pivot(self):
        if not len(self.coords):
            return None
        cached = getattr(self, "_cached_pivot", None)
        if cached is not None:
            return cached
        if self._hidden:
            vis = [i for i in range(len(self.coords)) if i not in self._hidden]
            arr = self.coords[vis] if vis else self.coords
        else:
            arr = self.coords
        cached = arr.mean(axis=0)
        self._cached_pivot = cached
        return cached

    def _rotate(self, dx, dy):
        """左键拖动旋转：在屏幕当前位置原地绕分子自身重心旋转（不绕窗口中心、不闪现回正中）。"""
        rotate_around_pivot(self.view, self._pivot(), -dx * 0.5, -dy * 0.5)
        self._refresh_lighting(zoom_changed=False, interactive=True)

    def _roll(self, dx):
        """Ctrl+左键左右拖动：原地绕屏幕视线轴做平面内 2D 滚转（严格不触发缩放）。"""
        roll_around_pivot(self.view, self._pivot(), -dx * 0.5)
        self._refresh_lighting(zoom_changed=False, interactive=True)

    def _pan(self, cur, last):
        """自由平移相机中心（分子跟随鼠标拖到窗口任意位置，绝不改写原子坐标）。"""
        pan_view(self.view, cur, last)
        self._refresh_lighting(zoom_changed=False, interactive=True)

    def _zoom_at(self, pos, factor):
        """以光标位置为锚点缩放（SolidWorks 式，非定中心）。"""
        cam = self.view.camera
        center_px = self._world_to_px(cam.center)
        dp = (float(pos[0]) - float(center_px[0]), float(pos[1]) - float(center_px[1]))
        p = np.asarray(cam.center, dtype=np.float64) + screen_to_world_delta(self.view, dp)
        center = np.asarray(cam.center, dtype=np.float64)
        cam.scale_factor = float(cam.scale_factor) * factor
        cam.center = tuple((p + (center - p) * factor).tolist())
        self._refresh_lighting()

    # ------------------------------------------------------------ 外部 3D 原子点选会话

    def begin_external_pick(self, mode: str, count: int | None, initial: list[int],
                            on_change=None) -> None:
        """进入主视口原子点选模式（供作业提交/扫描/约束对话框直接点选原子）。"""
        saved = {
            "selected": list(self.selected),
            "custom_labels": (list(self._custom_atom_labels)
                              if self._custom_atom_labels is not None else None),
            "tool_mode": self._tool_mode,
        }
        n = len(self.coords)
        valid: list[int] = []
        for idx in (initial or ()):
            i = int(idx)
            if 0 <= i < n and i not in self._hidden and i not in valid:
                valid.append(i)
        if mode == "ordered" and count is not None:
            valid = valid[:count]
        self._ext_pick = {
            "mode": mode,
            "count": count,
            "picked": valid,
            "on_change": on_change,
            "saved": saved,
        }
        self._tool_mode = "rotate"
        self.selected = list(valid)
        self._draw_selection()
        self._sync_ext_pick_labels()

    def update_external_pick(self, indices: list[int]) -> None:
        ext = getattr(self, "_ext_pick", None)
        if ext is None:
            return
        n = len(self.coords)
        valid: list[int] = []
        for idx in indices:
            i = int(idx)
            if 0 <= i < n and i not in self._hidden and i not in valid:
                valid.append(i)
        if ext.get("mode") == "ordered" and ext.get("count") is not None:
            valid = valid[:ext["count"]]
        ext["picked"] = valid
        self.selected = list(valid)
        self._draw_selection()
        self._sync_ext_pick_labels()

    def _apply_external_pick(self, indices: list[int]) -> None:
        self.update_external_pick(indices)
        ext = getattr(self, "_ext_pick", None)
        if ext is not None and callable(ext.get("on_change")):
            ext["on_change"](list(ext["picked"]))

    def _sync_ext_pick_labels(self) -> None:
        ext = getattr(self, "_ext_pick", None)
        if ext is None or not len(self.symbols):
            return
        picked = ext["picked"]
        labels = [""] * len(self.symbols)
        if ext.get("mode") == "ordered":
            for pos_i, atom_i in enumerate(picked, 1):
                if 0 <= atom_i < len(labels):
                    labels[atom_i] = str(pos_i)
        else:
            for atom_i in picked:
                if 0 <= atom_i < len(labels):
                    labels[atom_i] = f"{self.symbols[atom_i]}{atom_i + 1}"
        self.set_custom_atom_labels(labels if picked else None)

    def end_external_pick(self) -> None:
        ext = getattr(self, "_ext_pick", None)
        self._ext_pick = None
        if ext is None:
            return
        saved = ext.get("saved") or {}
        self._tool_mode = saved.get("tool_mode", "rotate")
        self.selected = list(saved.get("selected") or [])
        self.set_custom_atom_labels(saved.get("custom_labels"))
        self._draw_selection()

    # ------------------------------------------------------------ 鼠标

    def _on_mouse_press(self, event):
        self._autofit_pending = False
        self._press_button = event.button
        self._press_pos = tuple(event.pos)
        self._drag_last = tuple(event.pos)
        mods = getattr(event, "modifiers", ())
        ctrl = _has_mod(mods, "control")
        shift = _has_mod(mods, "shift")
        alt = _has_mod(mods, "alt")
        self._press_ctrl = ctrl
        ext_pick = getattr(self, "_ext_pick", None)
        if ext_pick is not None:
            if event.button == 1 and alt:
                self._drag_kind = None
                return
            if event.button == 1 and shift and not ctrl:
                self._drag_kind = "pan"
            elif event.button == 3:
                self._drag_kind = "pan"
            elif event.button == 1:
                self._drag_kind = "left"
            elif event.button == 2 and ext_pick.get("mode") == "multi":
                self._drag_kind = "right"
            else:
                self._drag_kind = None
                return
            self._grabbed = False
            if self._drag_kind is not None:
                try:
                    self.native.grabMouse()
                    self._grabbed = True
                except Exception:  # noqa: BLE001
                    self._grabbed = False
            return
        # 交互规则：
        # - Shift+左键 / 中键拖动 = 平移视图
        # - Ctrl+左键单击 = 多选原子；Ctrl+左键拖动 = 追加框选（无缩放/无滚转）
        # - Alt 组合键（单原子平移/孤立分子旋转）仅在建模模式生效，查看模式不触发误操作
        # - 框选/套索工具模式下左键拖动拉选区；右键拖动 = 框选、单击 = 菜单
        if event.button == 1 and alt:
            self._drag_kind = None
            return
        if event.button == 1 and shift and not ctrl:
            self._drag_kind = "pan"
        elif event.button == 1 and self._tool_mode == "box":
            self._drag_kind = "box"
            self._sel_rect = (event.pos[0], event.pos[1], event.pos[0], event.pos[1])
        elif event.button == 1 and self._tool_mode == "lasso":
            self._drag_kind = "lasso"
            self._sel_lasso = [tuple(event.pos)]
        else:
            self._drag_kind = {1: "left", 2: "right", 3: "pan"}.get(event.button)
        # 抓住鼠标：拖出窗口也能继续收到 move/release，回来不会因坐标差过大而跳
        self._grabbed = False
        if self._drag_kind is not None:
            try:
                self.native.grabMouse()
                self._grabbed = True
            except Exception:  # noqa: BLE001 —— 某些平台/离屏模式不支持 grab
                self._grabbed = False

    def _on_key_press(self, event):
        if getattr(self, "_ext_pick", None) is not None:
            return
        mods = getattr(event, "modifiers", ())
        text = (getattr(event, "text", "") or "").lower()
        kname = (getattr(getattr(event, "key", None), "name", None) or "").lower()
        if _has_mod(mods, "control") and (text == "a" or kname == "a"):
            self.select_all()

    def _connected_atoms(self, seeds) -> list[int]:
        if not seeds or not len(self.symbols):
            return []
        n = len(self.symbols)
        bonds, _ = self._current_bonds()
        adj: list[list[int]] = [[] for _ in range(n)]
        for i, j in bonds:
            if 0 <= i < n and 0 <= j < n:
                adj[i].append(j)
                adj[j].append(i)
        seen = {int(s) for s in seeds if 0 <= int(s) < n and int(s) not in self._hidden}
        stack = list(seen)
        while stack:
            u = stack.pop()
            for nb in adj[u]:
                if nb not in seen and nb not in self._hidden:
                    seen.add(nb)
                    stack.append(nb)
        return sorted(seen)

    def select_all(self) -> None:
        self.selected = [i for i in range(len(self.symbols)) if i not in self._hidden]
        self._draw_selection()

    def invert_selection(self) -> None:
        cur = set(self.selected)
        self.selected = [i for i in range(len(self.symbols)) if i not in self._hidden and i not in cur]
        self._draw_selection()

    def select_connected_molecules(self) -> None:
        if not self.selected:
            return
        self.selected = self._connected_atoms(self.selected)
        self._draw_selection()

    def select_by_element(self, symbol: str) -> None:
        self.selected = [
            i for i, sym in enumerate(self.symbols)
            if i not in self._hidden and sym == symbol
        ]
        self._draw_selection()

    def _on_mouse_double_click(self, event):
        """普通模式下双击原子 = 选中所属完整孤立分子（Ctrl+双击追加/取消）；双击空白清空选择。"""
        import time

        if getattr(self, "_ext_pick", None) is not None:
            return
        if event.button != 1 or self._tool_mode != "rotate":
            return
        mods = getattr(event, "modifiers", ())
        if _has_mod(mods, "shift") or _has_mod(mods, "alt"):
            return
        ctrl = _has_mod(mods, "control")
        hit = self._pick_atom(tuple(event.pos))
        pre_info = getattr(self, "_last_click_pre_sel", None)
        self._last_click_pre_sel = None
        self._drag_kind = None
        self._drag_last = None
        if hit is None:
            if not ctrl:
                self._clear_selection()
            return
        mol = self._connected_atoms([hit])
        if not mol:
            return
        if ctrl:
            base_sel = list(self.selected)
            if (
                pre_info is not None
                and (time.monotonic() - pre_info[0]) <= 0.65
                and pre_info[1] == hit
            ):
                base_sel = list(pre_info[2])
            sel_set = set(base_sel)
            if set(mol).issubset(sel_set):
                self.selected = [i for i in base_sel if i not in set(mol)]
            else:
                self.selected = list(base_sel)
                for i in mol:
                    if i not in sel_set:
                        self.selected.append(i)
                        sel_set.add(i)
        else:
            self.selected = mol
        self._draw_selection()

    def _on_mouse_move(self, event):
        pos = tuple(event.pos)
        buttons = getattr(event, "buttons", None)
        if self._drag_kind is not None and buttons is not None and not buttons:
            self._end_drag()
            return
        if self._drag_kind == "box":
            x0, y0 = self._press_pos
            self._sel_rect = (x0, y0, pos[0], pos[1])
            self._draw_sel_overlay()
            return
        if self._drag_kind == "lasso":
            self._sel_lasso.append(pos)
            self._draw_sel_overlay()
            return
        if self._drag_kind in ("left", "right"):
            if np.hypot(pos[0] - self._press_pos[0], pos[1] - self._press_pos[1]) > 7.0:
                if self._press_button == 1:
                    mods = getattr(event, "modifiers", ())
                    if self._press_ctrl or _has_mod(mods, "control"):
                        ext_pick = getattr(self, "_ext_pick", None)
                        if ext_pick is not None and ext_pick.get("mode") == "multi":
                            self._press_ctrl = True
                            self._drag_kind = "box"
                            x0, y0 = self._press_pos
                            self._sel_rect = (x0, y0, pos[0], pos[1])
                            self._draw_sel_overlay()
                            return
                        # Ctrl + 鼠标左右拖动 = 屏幕平面内 2D 滚转（严格禁用上下拖动缩放）
                        self._press_ctrl = True
                        self._drag_kind = "ctrl_roll"
                    else:
                        self._drag_kind = "rotate"
                else:
                    ext_pick = getattr(self, "_ext_pick", None)
                    if ext_pick is not None and ext_pick.get("mode") != "multi":
                        return
                    # 右键按住拖动 = 拉出蓝色选框批量选中原子（中键/Shift+左键拖动=自由平移）
                    self._drag_kind = "box"
                    x0, y0 = self._press_pos
                    self._sel_rect = (x0, y0, pos[0], pos[1])
                    self._draw_sel_overlay()
                    return
        if self._drag_kind == "rotate" and self._drag_last:
            self._apply_drag_delta(pos, self._rotate)
        elif self._drag_kind == "ctrl_roll" and self._drag_last:
            self._apply_drag_delta(pos, lambda dx, _dy: self._roll(dx) if dx else None)
        elif self._drag_kind == "pan" and self._drag_last:
            self._apply_drag_delta(pos, lambda dx, dy: self._pan(pos, self._drag_last))

    def _apply_drag_delta(self, pos, action):
        """统一处理拖动增量；grab 失效时重锚，防止从框外跳回造成瞬移。"""
        dx = pos[0] - self._drag_last[0]
        dy = pos[1] - self._drag_last[1]
        if not self._grabbed and (abs(dx) > 0.5 * self.size[0]
                                  or abs(dy) > 0.5 * self.size[1]):
            self._drag_last = pos
            return
        action(dx, dy)
        self._drag_last = pos

    def _on_mouse_release(self, event):
        pos = tuple(event.pos)
        kind = self._drag_kind
        mods = getattr(event, "modifiers", ())
        # 先释放 grab 再弹菜单，否则 QMenu 收不到鼠标事件
        self._release_grab()
        if kind == "box":
            self._finish_box_select(mods)
        elif kind == "lasso":
            self._finish_lasso_select(mods)
        elif kind == "left":
            self._click_select(pos, mods)
        elif kind == "right":
            if getattr(self, "_ext_pick", None) is None:
                self._context_menu(pos)
        elif kind in ("rotate", "ctrl_roll", "pan"):
            self._sync_axes_overlay()
        self._drag_kind = None
        self._drag_last = None
        self._press_ctrl = False

    def _draw_sel_overlay(self):
        if self._sel_overlay is not None:
            self._sel_overlay.parent = None
            self._sel_overlay = None
        pts_screen = []
        if self._drag_kind == "box" and self._sel_rect:
            x0, y0, x1, y1 = self._sel_rect
            pts_screen = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        elif self._drag_kind == "lasso" and len(self._sel_lasso) >= 2:
            pts_screen = self._sel_lasso
        if len(pts_screen) < 2:
            return
        cam = self.view.camera
        cpx = self._world_to_px(cam.center)
        c3 = np.asarray(cam.center, dtype=np.float64)
        world = [c3 + screen_to_world_delta(self.view, (sp[0] - cpx[0], sp[1] - cpx[1]))
                 for sp in pts_screen]
        self._sel_overlay = visuals.Line(
            pos=np.array(world, dtype=np.float64),
            color=(0.15, 0.39, 0.92, 1.0), width=2.0,
            connect="strip")
        self.view.add(self._sel_overlay)
        self.update()

    def _clear_sel_overlay(self):
        if self._sel_overlay is not None:
            self._sel_overlay.parent = None
            self._sel_overlay = None
        self.update()

    def _screen_positions(self):
        if not len(self.coords):
            return []
        tr = self.view.scene.transform
        proj = tr.map(self.coords)
        w = np.where(proj[:, 3:4] == 0, 1.0, proj[:, 3:4])
        px = proj[:, :2] / w
        return [(i, float(px[i, 0]), float(px[i, 1]))
                for i in range(len(self.coords)) if i not in self._hidden]

    def _finish_box_select(self, mods=()):
        self._clear_sel_overlay()
        if not self._sel_rect:
            return
        x0, y0, x1, y1 = self._sel_rect
        self._sel_rect = None
        xmin, xmax = min(x0, x1), max(x0, x1)
        ymin, ymax = min(y0, y1), max(y0, y1)
        hit = [i for i, sx, sy in self._screen_positions()
               if xmin <= sx <= xmax and ymin <= sy <= ymax]
        ext_pick = getattr(self, "_ext_pick", None)
        if ext_pick is not None:
            self._press_ctrl = False
            if ext_pick.get("mode") == "multi" and hit:
                picked = list(ext_pick["picked"])
                for idx in hit:
                    if idx not in picked:
                        picked.append(idx)
                self._apply_external_pick(picked)
            return
        if _has_mod(mods, "control") or getattr(self, "_press_ctrl", False):
            self.selected = sorted(set(self.selected) | set(hit))
        else:
            self.selected = hit
        self._press_ctrl = False
        self._draw_selection()

    def _finish_lasso_select(self, mods=()):
        self._clear_sel_overlay()
        poly = self._sel_lasso
        self._sel_lasso = []
        if len(poly) < 3:
            return
        hit = [i for i, sx, sy in self._screen_positions()
               if _point_in_polygon(sx, sy, poly)]
        if _has_mod(mods, "control") or getattr(self, "_press_ctrl", False):
            self.selected = sorted(set(self.selected) | set(hit))
        else:
            self.selected = hit
        self._press_ctrl = False
        self._draw_selection()

    def hide_selected(self):
        """隐藏当前选中原子（95% 透明幽灵且不可点击穿透，便于观察/编辑内层分子）。"""
        if not self.selected:
            return
        self._hidden.update(self.selected)
        self.selected = []
        self._rebuild_meshes()
        self._schedule_surface()
        self._rebuild_atom_labels()
        self.update()
        if self.selection_changed is not None:
            self.selection_changed()

    def unhide_atoms(self, indices) -> None:
        """恢复显示指定的已隐藏原子下标集合。"""
        targets = {int(i) for i in (indices or ()) if int(i) in self._hidden}
        if not targets:
            return
        self._hidden.difference_update(targets)
        self._rebuild_meshes()
        self._schedule_surface()
        self._rebuild_atom_labels()
        self.update()
        if self.selection_changed is not None:
            self.selection_changed()

    def _connected_hidden_atoms(self, seed: int) -> list[int]:
        if seed not in self._hidden or not len(self.symbols):
            return []
        n = len(self.symbols)
        bonds, _ = self._current_bonds()
        adj: list[list[int]] = [[] for _ in range(n)]
        for i, j in bonds:
            if 0 <= i < n and 0 <= j < n:
                adj[i].append(j)
                adj[j].append(i)
        seen = {int(seed)}
        stack = [int(seed)]
        while stack:
            u = stack.pop()
            for nb in adj[u]:
                if nb not in seen and nb in self._hidden:
                    seen.add(nb)
                    stack.append(nb)
        return sorted(seen)

    def unhide_all(self):
        """恢复显示全部被隐藏的原子。"""
        if not self._hidden:
            return
        self._hidden.clear()
        self._rebuild_meshes()
        self._schedule_surface()
        self._rebuild_atom_labels()
        self.update()

    def set_show_nonbonded(self, on: bool):
        self._show_nonbonded = bool(on)
        self._rebuild_meshes()
        self.update()

    def _release_grab(self):
        if getattr(self, "_grabbed", False):
            try:
                self.native.releaseMouse()
            except Exception:  # noqa: BLE001
                swallowed("structure_viewer._release_grab")
        self._grabbed = False

    def _end_drag(self):
        self._release_grab()
        self._drag_kind = None
        self._drag_last = None
        self._press_ctrl = False

    def _on_wheel(self, event):
        self._autofit_pending = False
        # vispy 的 event.delta 常是 numpy 数组；直接 `dy > 0` 会抛
        # "truth value of an array is ambiguous"，滚轮事件被吞（实测踩过）。
        delta = getattr(event, "delta", (0.0, 1.0))
        try:
            arr = np.asarray(delta, dtype=float).ravel()
            dy = float(arr[-1]) if arr.size else 0.0
        except Exception:  # noqa: BLE001
            dy = 0.0
        if dy == 0.0:
            return
        invert = bool(settings.get("mouse_invert_zoom", False))
        speed = float(np.clip(float(settings.get("mouse_zoom_speed", 1.0) or 1.0), 0.4, 2.5))
        base = 0.80 ** speed
        zoom_in = (dy < 0) if invert else (dy > 0)
        factor = base if zoom_in else (1.0 / base)
        self._zoom_at(tuple(event.pos), factor)

    def _click_select(self, pos, mods=()):
        if not len(self.coords):
            return
        ext_pick = getattr(self, "_ext_pick", None)
        if ext_pick is not None:
            hit = self._pick_atom(pos)
            if hit is None:
                return
            picked = list(ext_pick["picked"])
            mode = ext_pick.get("mode", "multi")
            need = ext_pick.get("count")
            if hit in picked:
                picked.remove(hit)
            elif mode == "ordered" and need is not None and len(picked) >= need:
                picked = [hit]
            else:
                picked.append(hit)
            self._apply_external_pick(picked)
            return
        import time
        hit = self._pick_atom(pos)
        self._last_click_pre_sel = (time.monotonic(), hit, list(self.selected))
        if hit is None:
            if not _has_mod(mods, "control"):
                self._clear_selection()
            return
        if hit in self.selected:
            self.selected.remove(hit)
        elif _has_mod(mods, "control"):
            self.selected.append(hit)
        else:
            self.selected.append(hit)
            if len(self.selected) > 2:
                self.selected = self.selected[-2:]
        self._draw_selection()

    def _pick_atom(self, mpos, *, include_hidden: bool = False, only_hidden: bool = False):
        """按屏幕视半径 + 深度优先（前景优先）拾取原子。

        默认（左键点选）跳过已隐藏原子实现穿透；右键菜单传 only_hidden=True 可精准拾取已隐藏原子以单独取消隐藏。
        """
        if not len(self.coords):
            return None
        if only_hidden and not self._hidden:
            return None
        tr_map = self.view.scene.transform
        proj = tr_map.map(self.coords)
        w = proj[:, 3:4]
        valid_w = w[:, 0] > 1e-6
        safe_w = np.where(valid_w[:, None], w, 1.0)
        px = proj[:, :2] / safe_w
        depth = proj[:, 2] / safe_w[:, 0]
        d = np.hypot(px[:, 0] - mpos[0], px[:, 1] - mpos[1])
        d[~valid_w] = 1e9

        # 估算当前 1 Å 对应的屏幕像素数，使放大后点在球面任意位置都能命中
        cam_scale = max(float(getattr(self.view.camera, "scale_factor", 10.0) or 10.0), 1e-4)
        vw = float(min(self.view.size)) if hasattr(self.view, "size") and min(self.view.size) > 0 else float(min(self.size))
        px_per_ang = vw / cam_scale
        atom_scale = float(self.appearance.get("atom_scale", 1.0))
        radii_px = np.array([atom_radius(s) * atom_scale * px_per_ang for s in self.symbols],
                            dtype=np.float64)
        if only_hidden:
            mask = np.ones(len(d), dtype=bool)
            for hi in self._hidden:
                if 0 <= hi < len(d):
                    mask[hi] = False
            d[mask] = 1e9
        elif not include_hidden and self._hidden:
            for hi in self._hidden:
                if 0 <= hi < len(d):
                    d[hi] = 1e9

        # 两级灵敏拾取：
        # 1) 直接命中可见球面（d <= max(r_px*1.12, 6px)）→ 前景深度优先（depth 最小）
        # 2) 未直击球面但落在宽容热区（d <= max(r_px*1.35, 18px)）→ 最近中心优先（避免远球被旁侧前景抢走）
        direct_r = np.maximum(radii_px * 1.12, 6.0)
        direct = np.where(d <= direct_r)[0]
        if len(direct) == 1:
            return int(direct[0])
        if len(direct) > 1:
            # Invariant #5: 多球重叠按视线与球面最近前景交点深度判定
            r_hit = np.maximum(radii_px[direct], 1.0)
            ratio2 = np.minimum(1.0, (d[direct] / r_hit) ** 2)
            dz_ndc = np.sqrt(np.maximum(0.0, 1.0 - ratio2)) * (r_hit / max(vw, 1.0)) * 0.02
            front_z = depth[direct] - dz_ndc
            best_z = float(front_z.min())
            near_front = direct[front_z <= best_z + 0.0010]
            return int(near_front[int(np.argmin(d[near_front]))])

        halo_r = np.maximum(radii_px * 1.35, 18.0)
        halo = np.where(d <= halo_r)[0]
        if len(halo) == 0:
            return None
        return int(halo[int(np.argmin(d[halo]))])

    # ------------------------------------------------------------ 右键菜单

    def _build_context_menu(self, *, hidden_hit: int | None = None):
        """查看模式右键菜单：支持右键命中已隐藏原子单独/按片段取消隐藏、编辑入口、选择与结果查看。"""
        from PySide6 import QtWidgets
        menu = QtWidgets.QMenu(self.native)

        if hidden_hit is not None and 0 <= hidden_hit < len(self.symbols) and hidden_hit in self._hidden:
            hsym = self.symbols[hidden_hit]
            menu.addAction(
                tr("取消隐藏原子 {sym}{idx}").format(sym=hsym, idx=hidden_hit + 1),
                lambda _=False, idx=hidden_hit: self.unhide_atoms([idx]),
            )
            hgroup = self._connected_hidden_atoms(hidden_hit)
            if len(hgroup) > 1:
                menu.addAction(
                    tr("取消隐藏该隐藏片段（{n} 原子）").format(n=len(hgroup)),
                    lambda _=False, grp=hgroup: self.unhide_atoms(grp),
                )
            menu.addSeparator()

        if self.selected:
            info = self.selection_info()
            if info:
                act = menu.addAction(info)
                act.setEnabled(False)
        menu.addAction("编辑结构…", self._open_in_editor)
        if self.job_submit_requested is not None:
            menu.addAction(tr("生成输入文件 / 作业提交…"), self.job_submit_requested)
        menu.addSeparator()

        sel_act_sub = menu.addMenu("选择")
        has_atoms = len(self.symbols) > 0
        act_all = sel_act_sub.addAction("全选\tCtrl+A", self.select_all)
        act_all.setEnabled(has_atoms)
        act_inv = sel_act_sub.addAction("反选", self.invert_selection)
        act_inv.setEnabled(has_atoms)
        act_mol = sel_act_sub.addAction("选中所属完整分子", self.select_connected_molecules)
        act_mol.setEnabled(bool(self.selected))
        if has_atoms:
            from collections import Counter
            counts = Counter(s for i, s in enumerate(self.symbols) if i not in self._hidden)
            if counts:
                sel_act_sub.addSeparator()
                for sym, cnt in sorted(counts.items(), key=lambda kv: (kv[0] != "C", kv[0] != "H", kv[0])):
                    sel_act_sub.addAction(f"全部 {sym}（{cnt}）", lambda _=False, s=sym: self.select_by_element(s))
        sel_act_sub.addSeparator()
        for label, mode in (("点选（右键拖动框选）", "rotate"), ("方框选择", "box"), ("套索选择", "lasso")):
            act = sel_act_sub.addAction(label, lambda _=False, m=mode: self.set_selection_tool(m))
            act.setCheckable(True)
            act.setChecked(self._tool_mode == mode)

        act_hide = menu.addAction(
            f"隐藏所选原子（{len(self.selected)}）\tCtrl+H" if self.selected else "隐藏所选原子\tCtrl+H",
            self.hide_selected)
        act_hide.setEnabled(bool(self.selected))
        if self._hidden:
            menu.addAction(f"显示全部原子（已隐藏 {len(self._hidden)}）\tCtrl+Shift+H", self.unhide_all)

        # 结果查看（MO / NMR / 优化 / 频率 / 光谱 / 性质…）由 app 壳注入，全量列出、无数据灰态
        if self.results_menu_requested is not None:
            menu.addSeparator()
            self.results_menu_requested(menu.addMenu("结果查看"))
        if self.has_orbitals:
            menu.addAction("隐藏分子轨道", self.clear_orbital_surfaces)

        menu.addSeparator()
        lbl_sub = menu.addMenu("原子标签")
        cur_lbl = self.label_mode
        for mode_key, text in (("off", "关闭"), ("index", "仅编号"), ("symbol_index", "元素+编号")):
            act = lbl_sub.addAction(text, lambda _=False, m=mode_key: self.set_label_mode(m))
            act.setCheckable(True)
            act.setChecked(cur_lbl == mode_key)
        menu.addAction("重置视角\tR", self._fit_camera)
        if self.appearance_requested is not None:
            menu.addAction("显示设置…", self.appearance_requested)
        if self.export_requested is not None:
            sub = menu.addMenu("导出图像")
            sub.addAction("位图（PNG / JPG / TIFF / BMP）…", self.export_requested)
            vector_available = (not self._surface_kind and not self.has_orbitals
                                and self._dipole_arrow is None
                                and not self.appearance["publication"]
                                and self._attr_colors is None)
            if self.export_svg_requested is not None:
                sub.addAction("SVG 矢量图…", self.export_svg_requested).setEnabled(vector_available)
            if self.export_pdf_requested is not None:
                sub.addAction("PDF 矢量图…", self.export_pdf_requested).setEnabled(vector_available)
        return menu

    def _context_menu(self, pos):
        from PySide6 import QtCore
        hidden_hit = self._pick_atom(pos, only_hidden=True) if self._hidden else None
        menu = self._build_context_menu(hidden_hit=hidden_hit)
        gpos = self.native.mapToGlobal(QtCore.QPoint(int(pos[0]), int(pos[1])))
        menu.exec_(gpos)

    def _open_in_editor(self):
        """把当前结构交给 app 壳进编辑模式（单窗口合并：不另开窗口）；无壳则回退临时 .xyz + 外部编辑器进程。"""
        if not len(self.coords):
            return
        if self.edit_requested is not None:
            # D-06 单窗口合并：主窗口直接拿当前显示结构进编辑模式，不需要临时文件
            self.edit_requested(None)
            return
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        tmp = Path(tempfile.gettempdir()) / "orcaview_from_viewer.xyz"
        lines = [f"{len(self.symbols)}", "from ORCA View viewer"]
        for s, c in zip(self.symbols, self.coords):
            lines.append(f"{s}  {c[0]:.6f}  {c[1]:.6f}  {c[2]:.6f}")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        # 独立运行 viewer 时的回退：以新进程启动完整 ORCA View 打开该结构（src-layout：parents[2] 即 src/）
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable, str(tmp)])
        else:
            src_root = Path(__file__).resolve().parents[2]
            subprocess.Popen([sys.executable, str(src_root / "app" / "launcher.py"), str(tmp)])

    # ------------------------------------------------------------ 点选显示

    def set_selection_tool(self, mode):
        self._tool_mode = mode
        self.native.setFocus()
        if self.selection_changed:
            self.selection_changed()

    def _draw_atom_halo(self, indices, color, core):
        tpl_v, tpl_f = icosphere(3)
        nv = len(tpl_v)
        scale = float(self.appearance.get("atom_scale", 1.0))
        radii = np.array([atom_radius(self.symbols[i]) * scale * 1.62 for i in indices],
                         dtype=np.float64)[:, None, None]
        centers = self.coords[indices][:, None, :]
        verts = (tpl_v[None, :, :] * radii + centers).reshape(-1, 3)
        faces = (tpl_f[None, :, :] + (np.arange(len(indices)) * nv)[:, None, None]).reshape(-1, 3)
        mark = visuals.Mesh(vertices=verts, faces=faces,
                            color=(*color, 1.0), shading=None)
        halo = apply_halo(mark, color=color, core=core, alpha=0.80)
        halo._skip_auto_normals = True
        halo.set_normals_fast(
            np.tile(tpl_v[tpl_f].astype(np.float32).reshape(-1, 3), (len(indices), 1)))
        tpl_fv32 = np.ascontiguousarray(tpl_v[tpl_f].reshape(-1, 3), dtype=np.float32)
        self._mark_follow_entries.append((
            "halo",
            mark,
            (
                list(indices),
                tpl_fv32,
                np.ascontiguousarray(radii, dtype=np.float32),
            ),
        ))
        self.view.add(mark)
        self._marks.append(mark)

    def set_frozen_atoms(self, indices) -> None:
        """同步已冻结原子下标集合并在画布绘制持久冰蓝锁环（不依赖原子群面板保持打开）。"""
        self._frozen_atoms = {int(i) for i in (indices or ()) if int(i) >= 0}
        self._draw_selection()

    def _draw_frozen_cage(self, indices) -> None:
        if not indices or not len(self.coords):
            return
        scale = float(self.appearance.get("atom_scale", 1.0))
        n_seg = 24
        angles = np.linspace(0.0, 2.0 * np.pi, n_seg, endpoint=False)
        ca, sa = np.cos(angles), np.sin(angles)
        next_i = (np.arange(n_seg) + 1) % n_seg
        r_xy = np.stack([ca, sa, np.zeros_like(ca)], axis=1)
        r_xz = np.stack([ca, np.zeros_like(ca), sa], axis=1)
        unit_segs = np.vstack([
            np.stack([r_xy, r_xy[next_i]], axis=1).reshape(-1, 3),
            np.stack([r_xz, r_xz[next_i]], axis=1).reshape(-1, 3),
        ])
        radii = np.array(
            [atom_radius(self.symbols[i]) * scale * 1.28 for i in indices],
            dtype=np.float64,
        )[:, None, None]
        centers = self.coords[indices][:, None, :]
        pts = (unit_segs[None, :, :] * radii + centers).reshape(-1, 3).astype(np.float32)
        try:
            line = visuals.Line(
                pos=pts,
                color=FROZEN_CAGE_COLOR,
                width=1.8,
                connect="segments",
                antialias=True,
            )
            line.set_gl_state("translucent", depth_test=True, depth_mask=False)
            line.order = 6
            self._mark_follow_entries.append((
                "cage",
                line,
                (
                    list(indices),
                    np.ascontiguousarray(unit_segs, dtype=np.float32),
                    np.ascontiguousarray(radii, dtype=np.float32),
                ),
            ))
            self.view.add(line)
            self._marks.append(line)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer._draw_frozen_cage")

    def _draw_selection(self):
        self._clear_overlays()
        sel = [i for i in self.selected if 0 <= i < len(self.symbols) and i not in self._hidden]
        group = sorted(i for i in self.group_highlights - self._hidden - set(sel)
                       if 0 <= i < len(self.symbols))
        if group:
            self._draw_atom_halo(group, (0.94, 0.43, 0.12), (1.0, 0.82, 0.62))
        frozen = sorted(
            i for i in self._frozen_atoms - self._hidden
            if 0 <= i < len(self.symbols)
        )
        if frozen:
            self._draw_frozen_cage(frozen)
        if sel:
            self._draw_atom_halo(sel, HALO_COLOR, HALO_CORE)
        # 测距线
        if len(sel) == 2:
            a, b = self.coords[sel[0]], self.coords[sel[1]]
            line = visuals.Line(pos=np.vstack([a, b]), color=HILITE,
                                width=3, connect="segments",
                                antialias=True)
            self.view.add(line)
            self._line = line
            self._line_follow_pair = (sel[0], sel[1])
        self.update()
        if self.selection_changed is not None:
            self.selection_changed()

    def _follow_selection_overlays(self) -> None:
        """在振动动画等 set_coords 高频位移时实时直写选中蓝色光圈、冻结笼与双原子测距线坐标。"""
        entries = getattr(self, "_mark_follow_entries", ())
        pair = getattr(self, "_line_follow_pair", None)
        if not entries and (self._line is None or pair is None):
            return
        n_coords = len(self.coords)
        for kind, m, spec in entries:
            if kind == "halo":
                idxs, tpl_fv32, rad32 = spec
                if not idxs or max(idxs) >= n_coords:
                    continue
                fast = getattr(m, "_vertices", None)
                if fast is None:
                    continue
                if getattr(m, "_data_changed", False):
                    m._update_data()
                centers = self.coords[idxs].astype(np.float32)[:, None, :]
                new_verts = np.ascontiguousarray(
                    (tpl_fv32[None, :, :] * rad32 + centers).reshape(-1, 3),
                    dtype=np.float32,
                )
                fast.set_data(new_verts, convert=False)
                if hasattr(m, "update"):
                    m.update()
            elif kind == "cage":
                idxs, unit_segs32, rad32 = spec
                if not idxs or max(idxs) >= n_coords:
                    continue
                centers = self.coords[idxs].astype(np.float32)[:, None, :]
                pts = np.ascontiguousarray(
                    (unit_segs32[None, :, :] * rad32 + centers).reshape(-1, 3),
                    dtype=np.float32,
                )
                m.set_data(pos=pts)
        if self._line is not None and pair is not None and max(pair) < n_coords:
            self._line.set_data(pos=np.vstack([self.coords[pair[0]], self.coords[pair[1]]]))

    def _clear_selection(self):
        if self.selected:
            self.selected = []
            self._draw_selection()

    def _clear_overlays(self):
        for m in self._marks:
            m.parent = None
        self._marks = []
        self._mark_follow_entries = []
        if self._line is not None:
            self._line.parent = None
            self._line = None
        self._line_follow_pair = None

    # ------------------------------------------------------------ 工具

    def selection_info(self) -> str:
        """给状态栏/侧栏的测量文本。"""
        sel = self.selected
        if len(sel) == 1:
            i = sel[0]
            el = lookup(self.symbols[i])
            pos = self.coords[i]
            return (f"原子 #{i + 1}  {el['name']}({self.symbols[i]})  "
                    f"({pos[0]:.3f}, {pos[1]:.3f}, {pos[2]:.3f}) Å")
        if len(sel) == 2:
            i, j = sel
            d = float(np.linalg.norm(self.coords[i] - self.coords[j]))
            return (f"键长  {self.symbols[i]}{i + 1} – {self.symbols[j]}{j + 1}"
                    f"  =  {d:.4f} Å")
        return ""


    # ------------------------------------------------------------ 矢量导出

    def _current_bonds(self):
        bonds = set(guess_bonds(self.symbols, self.coords))
        overrides = {(i, j): (1.5 if order == 15 else order)
                     for i, j, order in self.bond_overrides}
        for pair, order in overrides.items():
            if order:
                bonds.add(pair)
            else:
                bonds.discard(pair)
        sorted_bonds = sorted(bonds)
        orders = guess_bond_orders(self.symbols, self.coords, sorted_bonds)
        return sorted_bonds, [overrides.get(pair, order)
                              for pair, order in zip(sorted_bonds, orders)]

    def export_svg(self, path) -> None:
        """把当前视角下的分子导出为出版级 SVG（可插图 Word/LaTeX）。"""
        from vendor.orcaview.svg_export import export_svg
        bonds, orders = self._current_bonds()
        export_svg(self.symbols, self.coords, self.view.camera, bonds,
                   self.appearance, str(path), bond_orders=orders)

    def export_pdf(self, path) -> None:
        """把当前视角下的分子导出为 PDF（Qt QSvgRenderer + QPdfWriter）。"""
        from vendor.orcaview.svg_export import export_pdf
        bonds, orders = self._current_bonds()
        export_pdf(self.symbols, self.coords, self.view.camera, bonds,
                   self.appearance, str(path), bond_orders=orders)


def run(path: str, quality: str = "high") -> None:
    """独立窗口打开一个结构文件（调试/单模块自测用，主程序走 app 壳）。"""
    import sys

    from PySide6.QtWidgets import QApplication

    from modules.structure_viewer.io import load

    app = QApplication.instance() or QApplication(sys.argv)
    struct = load(path)
    symbols = [a.symbol for a in struct.atoms]
    coords = np.array([[a.x, a.y, a.z] for a in struct.atoms])

    win = StructureCanvas()  # 默认浅色背景（行为活化能：跟随系统默认白底）
    win.load_structure(symbols, coords, quality)
    win.title = f"OrcaView · structure_viewer {path}"
    win.show()
    sys.exit(app.exec())
