# -*- coding: utf-8 -*-
"""orbital_viewer.viewer —— 轨道查看窗口（Qt 6 + vispy 画布）。

左侧轨道能量列表，右侧分子 + 等值面；等值默认 ±0.05 a.u.（任务书 T3）。
交互与结构查看器逐字一致：左键拖动=旋转（绕分子重心）/ 右键拖动=平移 /
中键拖动=平移 / 滚轮=以光标为中心缩放 / 右键单击=菜单。
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict

import numpy as np

import vispy
vispy.use("pyside6")

from vispy.scene import SceneCanvas, visuals  # noqa: E402

from vendor.orcaview.camera import QuatTurntableCamera  # noqa: E402

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, Signal  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMainWindow, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from core import settings, ui_tokens as T
from core.i18n import tr  # noqa: E402
from core.elements import hill_formula  # noqa: E402
from core.tasks import run_in_background  # noqa: E402
from display.progress_overlay import LoadingProgressOverlay  # noqa: E402
from display.ui_kit import draw_line_icon  # noqa: E402
from display.workspace_docks import LightDirectionPad  # noqa: E402
from modules.orbital_viewer.basis import (GRID_QUALITY, MOEvaluator,  # noqa: E402
                                          make_grid)
from modules.orbital_viewer.cache import (  # noqa: E402
    OrbitalDiskCache, frontier_indices, frontier_prefetch_targets, frontier_window,
)
from modules.orbital_viewer.levels_widget import (  # noqa: E402
    OrbitalEntry, OrbitalLevelListWidget,
)
from modules.orbital_viewer.molden import Molden, MoldenError, parse_molden  # noqa: E402
from modules.orbital_viewer.surface import (  # noqa: E402
    Surface, apply_analytical_normals, extract_both,
)


def _molden_to_entries(molden: Molden, disk_cache: OrbitalDiskCache, grid) -> list[OrbitalEntry]:
    """将 Molden 轨道列表转换为统一 OrbitalEntry（开壳层 α/β 分别 1-based 编号，保留全局 index）。"""
    a_no = 0
    b_no = 0
    unrestricted = molden.is_unrestricted
    out: list[OrbitalEntry] = []
    for orb in molden.orbitals:
        is_beta = unrestricted and orb.spin.strip().lower().startswith("b")
        if is_beta:
            b_no += 1
            lbl_no = b_no
        else:
            a_no += 1
            lbl_no = a_no
        out.append(OrbitalEntry(
            index=int(orb.index),
            label_no=lbl_no,
            energy_eh=float(orb.energy),
            occupation=float(orb.occupation),
            spin="Beta" if is_beta else "Alpha",
            sym=str(orb.sym or ""),
            cached=disk_cache.has(orb.index, grid),
        ))
    return out


class _OrbProgressBridge(QObject):
    updated = Signal(int, str)
    prefetched = Signal(int, int, int)  # (orbital_idx, done_count, total_count)
    previewReady = Signal(int, int, object)  # (eval_seq, orbital_idx, coarse_surfaces)


def _prepare_surfaces_background(
    surfs: list[Surface],
    eval_snap: MOEvaluator | None,
    orb_idx: int,
    molden_snap: Molden | None,
    *,
    analytic: bool = True,
    fast_preview: bool = False,
) -> list[Surface]:
    """在后台线程一步到位完成解析 GTO 顶点法线 ∇ψ 与 Tachyon 轨道 AO 遮挡预计算（Qt 主线程 0 计算）。"""
    non_empty = [s for s in (surfs or ()) if not s.is_empty]
    if not non_empty:
        return surfs
    for s in non_empty:
        try:
            setattr(s, "_fast_preview", bool(fast_preview))
        except Exception:  # noqa: BLE001
            pass
    if fast_preview:
        return surfs

    if eval_snap is not None and orb_idx >= 0:
        apply_analytical_normals(non_empty, eval_snap, orb_idx, enabled=analytic)

    if molden_snap is not None and len(molden_snap.coords) > 0:
        try:
            from core.elements import lookup
            from vendor.orcaview.lighting import compute_orbital_ao
            coords = molden_snap.coords
            atom_r = np.array([float(lookup(sym)["rcov"]) * 0.48 for sym in molden_snap.symbols], dtype=np.float32)
            raw_ao = compute_orbital_ao(non_empty, coords, atom_r, strength=0.75)
            for s, a in zip(non_empty, raw_ao):
                occ = np.clip((1.0 - a) / np.float32(0.75), 0.0, 1.0).astype(np.float32)
                setattr(s, "_occ_cache", occ)
                setattr(s, "_occ_cache_n", len(coords))
        except Exception:  # noqa: BLE001
            pass
    return surfs


def _prefetch_frontier_worker(
    owner,
    gen: int,
    targets: list[int],
    grid_snap,
    iso_snap: float,
    eval_snap: MOEvaluator,
) -> None:
    """后台预计算前线轨道：命中缓存立即跳过，未命中轨道按批调用 values_on_grid_batch 单遍多轨道求值。"""
    import os
    import time as _t

    total = len(targets)
    bg_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
    molden_snap = getattr(owner, "molden", None)
    analytic_snap = bool(getattr(owner, "_analytic_normals", True))
    done = 0
    to_compute: list[int] = []

    for orb_idx in targets:
        if owner._closed or gen != owner._prefetch_gen:
            return
        if owner._get_surf_cache(orb_idx, iso_snap) is not None:
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
            continue
        disk_surfs = owner._disk_cache.get_surfaces(orb_idx, grid_snap, iso_snap)
        if disk_surfs is not None:
            if owner._closed or gen != owner._prefetch_gen:
                return
            owner._put_surf_cache(orb_idx, iso_snap, disk_surfs)
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
            continue
        vals = owner._get_ram_cache(orb_idx)
        if vals is None:
            vals = owner._disk_cache.get(orb_idx, grid_snap)
        if vals is not None:
            surfs = extract_both(vals, grid_snap, iso_snap)
            del vals
            if owner._closed or gen != owner._prefetch_gen:
                return
            _prepare_surfaces_background(
                surfs, eval_snap, orb_idx, molden_snap, analytic=analytic_snap,
            )
            owner._disk_cache.put_surfaces(orb_idx, grid_snap, iso_snap, surfs)
            owner._put_surf_cache(orb_idx, iso_snap, surfs)
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
            continue
        to_compute.append(orb_idx)

    if not to_compute:
        return

    # 限制每批体数据内存 ≤128 MB，默认每批 4 条轨道共用一次 C++20 单遍径向收缩
    grid_bytes = max(1, int(grid_snap.size) * 4)
    batch_size = max(1, min(4, (128 * 1024 * 1024) // grid_bytes))

    for start in range(0, len(to_compute), batch_size):
        if owner._closed or gen != owner._prefetch_gen:
            return
        chunk = to_compute[start:start + batch_size]
        if len(chunk) == 1:
            orb_idx = chunk[0]
            batch_map = {orb_idx: eval_snap.values_on_grid(orb_idx, grid_snap, n_threads=bg_threads)}
        else:
            batch_map = eval_snap.values_on_grid_batch(chunk, grid_snap, n_threads=bg_threads)
        if owner._closed or gen != owner._prefetch_gen:
            return
        for orb_idx in chunk:
            if owner._closed or gen != owner._prefetch_gen:
                return
            vals = batch_map.pop(orb_idx, None)
            if vals is None:
                continue
            surfs = extract_both(vals, grid_snap, iso_snap)
            _prepare_surfaces_background(
                surfs, eval_snap, orb_idx, molden_snap, analytic=analytic_snap,
            )
            if owner._closed or gen != owner._prefetch_gen:
                del vals
                return
            owner._disk_cache.put_surfaces(orb_idx, grid_snap, iso_snap, surfs)
            owner._disk_cache.put(orb_idx, grid_snap, vals)
            del vals
            owner._put_surf_cache(orb_idx, iso_snap, surfs)
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
        _t.sleep(0.01)

VIEW_BG = "#FFFFFF"
TXT = "#101828"
DIM = "#667085"
BORDER = "#E4E7EC"
BORDER_STRONG = "#D0D5DD"
ACCENT = "#2563EB"
ACCENT_SOFT = "#EAF0FE"
SURFACE = "#FFFFFF"
SURFACE_2 = "#FBFCFD"
ACCENT_HOMO = "#C2410C"   # HOMO 标记（琥珀）
ACCENT2 = "#1D4ED8"       # LUMO
VIRTUAL = "#98A2B3"

# 精选四大经典科研轨道渲染风格（严格对齐 VMD / Tachyon 物理光照与配色）
ORBITAL_PALETTES: dict[str, tuple[str, tuple[float, float, float, float], tuple[float, float, float, float]]] = {
    "classic_rb": (
        "经典正红 / 宝蓝",
        (0.96, 0.06, 0.06, 1.0),
        (0.06, 0.18, 0.96, 1.0),
    ),
    "soft_art": (
        "晴空蓝 / 嫩芽绿",
        (0.04, 0.80, 1.00, 1.0),
        (0.48, 0.92, 0.24, 1.0),
    ),
    "bright_cy": (
        "电光青 / 明亮黄",
        (0.00, 0.84, 0.94, 1.0),
        (1.00, 0.86, 0.08, 1.0),
    ),
    "modern_cool": (
        "靛青紫 / 冷雾灰",
        (0.34, 0.31, 0.62, 1.0),
        (0.74, 0.77, 0.82, 1.0),
    ),
    "nature": (
        "钴蓝 / 珊瑚橙",
        (0.15, 0.45, 0.86, 1.0),
        (0.92, 0.36, 0.24, 1.0),
    ),
}
PHASE_POS = ORBITAL_PALETTES["classic_rb"][1]
PHASE_NEG = ORBITAL_PALETTES["classic_rb"][2]

# 独立等值面样式（仅控制轨道等值面材质、相位配色与默认不透明度，不改动分子骨架）
ISOSURFACE_STYLES: tuple[dict, ...] = (
    {
        "key": "iso_semi_rb",
        "title": tr("半透红蓝"),
        "tip": tr("正红/宝蓝通透亮釉等值面（默认）"),
        "style": "vmd_semi_rb",
        "palette": "classic_rb",
        "opacity": 0.90,
    },
    {
        "key": "iso_red_blue",
        "title": tr("红蓝亮釉"),
        "tip": tr("正红/宝蓝不透明瓷釉等值面"),
        "style": "vmd_classic_glossy",
        "palette": "classic_rb",
        "opacity": 1.00,
    },
    {
        "key": "iso_cobalt_coral",
        "title": tr("钴蓝珊瑚（0.0.11）"),
        "tip": tr("0.0.11 经典钴蓝/珊瑚橙通透玻璃等值面"),
        "style": "vmd_classic_0011",
        "palette": "nature",
        "opacity": 0.74,
    },
    {
        "key": "iso_cyan_green",
        "title": tr("青绿清漆"),
        "tip": tr("晴空蓝/嫩芽绿半透明清漆等值面"),
        "style": "vmd_soft_artistic",
        "palette": "soft_art",
        "opacity": 0.76,
    },
    {
        "key": "iso_cyan_yellow",
        "title": tr("青黄高光"),
        "tip": tr("电光青/明亮黄轮廓高光等值面"),
        "style": "vmd_bright_cy",
        "palette": "bright_cy",
        "opacity": 0.88,
    },
    {
        "key": "iso_indigo_gray",
        "title": tr("靛灰丝绒"),
        "tip": tr("靛青/雾灰低反光丝绒等值面"),
        "style": "vmd_modern_cool",
        "palette": "modern_cool",
        "opacity": 0.84,
    },
    {
        "key": "iso_wire_rb",
        "title": tr("红蓝线框"),
        "tip": tr("正红/宝蓝网格线框等值面"),
        "style": "wireframe",
        "palette": "classic_rb",
        "opacity": 0.90,
    },
    {
        "key": "iso_wire_cg",
        "title": tr("青绿线框"),
        "tip": tr("晴空蓝/嫩芽绿网格线框等值面"),
        "style": "wireframe",
        "palette": "soft_art",
        "opacity": 0.90,
    },
)

# 整套预设样式（默认首位为「半透红蓝」；一键联动「等值面 + 骨架」）
CLASSIC_FOUR_STYLES: tuple[dict, ...] = (
    {
        "key": "semi_red_blue",
        "title": tr("半透红蓝"),
        "tip": tr("半透红蓝亮釉等值面 + 陶瓷球棍（默认）"),
        "isosurface": "iso_semi_rb",
        "skeleton": "motong",
        "style": "vmd_semi_rb",
        "palette": "classic_rb",
        "opacity": 0.90,
    },
    {
        "key": "classic_glossy",
        "title": tr("经典红蓝"),
        "tip": tr("红蓝亮釉等值面 + 陶瓷球棍"),
        "isosurface": "iso_red_blue",
        "skeleton": "motong",
        "style": "vmd_classic_glossy",
        "palette": "classic_rb",
        "opacity": 1.00,
    },
    {
        "key": "cobalt_coral_glass",
        "title": tr("钴蓝珊瑚（0.0.11）"),
        "tip": tr("0.0.11 经典钴蓝/珊瑚橙通透玻璃等值面 + 陶瓷球棍"),
        "isosurface": "iso_cobalt_coral",
        "skeleton": "motong",
        "style": "vmd_classic_0011",
        "palette": "nature",
        "opacity": 0.74,
    },
    {
        "key": "soft_artistic",
        "title": tr("青绿清漆"),
        "tip": tr("青绿清漆等值面 + 暖沙球棍"),
        "isosurface": "iso_cyan_green",
        "skeleton": "tan_opaque",
        "style": "vmd_soft_artistic",
        "palette": "soft_art",
        "opacity": 0.76,
    },
    {
        "key": "bright_cy",
        "title": tr("青黄高光"),
        "tip": tr("青黄高光等值面 + 灰碳球棍"),
        "isosurface": "iso_cyan_yellow",
        "skeleton": "vmd_gray_cpk",
        "style": "vmd_bright_cy",
        "palette": "bright_cy",
        "opacity": 0.88,
    },
    {
        "key": "modern_cool",
        "title": tr("靛灰丝绒"),
        "tip": tr("靛灰丝绒等值面 + 深灰细棍"),
        "isosurface": "iso_indigo_gray",
        "skeleton": "modern_dark",
        "style": "vmd_modern_cool",
        "palette": "modern_cool",
        "opacity": 0.84,
    },
)

ORBITAL_COMBO_PRESETS: tuple[tuple[str, str, dict | None], ...] = tuple(
    (item["key"], item["title"], item) for item in CLASSIC_FOUR_STYLES
)

ORBITAL_STYLE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("vmd_semi_rb", tr("半透红蓝")),
    ("vmd_classic_glossy", tr("红蓝亮釉")),
    ("vmd_classic_0011", tr("钴蓝珊瑚玻璃（0.0.11）")),
    ("vmd_soft_artistic", tr("青绿清漆")),
    ("vmd_bright_cy", tr("青黄高光")),
    ("vmd_modern_cool", tr("靛灰丝绒")),
    ("wireframe", tr("网格线框")),
)


def _classic_style_spec(key: str | None) -> dict:
    for item in CLASSIC_FOUR_STYLES:
        if item["key"] == key:
            return item
    return CLASSIC_FOUR_STYLES[0]


def _isosurface_style_spec(key: str | None) -> dict:
    for item in ISOSURFACE_STYLES:
        if item["key"] == key:
            return item
    return ISOSURFACE_STYLES[0]


def _match_classic_preset_key(iso_key: str, skeleton_key: str) -> str:
    for item in CLASSIC_FOUR_STYLES:
        if item["isosurface"] == iso_key and item["skeleton"] == skeleton_key:
            return item["key"]
    return "custom"


def _make_style_swatch_icon(pos_rgba: tuple, neg_rgba: tuple) -> QIcon:
    """生成带正负相位双色圆点的下拉框图标（24×14 px）。"""
    pm = QPixmap(24, 14)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(QColor(0, 0, 0, 42), 0.7))
    p.setBrush(QColor(int(pos_rgba[0] * 255), int(pos_rgba[1] * 255), int(pos_rgba[2] * 255)))
    p.drawEllipse(QPointF(6.5, 7.0), 4.8, 4.8)
    p.setBrush(QColor(int(neg_rgba[0] * 255), int(neg_rgba[1] * 255), int(neg_rgba[2] * 255)))
    p.drawEllipse(QPointF(16.5, 7.0), 4.8, 4.8)
    p.end()
    return QIcon(pm)


class _StyleChipButton(QPushButton):
    """带双相色点预览的简洁样式选择卡（2×2 布局，零堆叠）。"""

    def __init__(self, title: str, pos_rgba: tuple, neg_rgba: tuple, tip: str = "", parent=None):
        super().__init__(parent)
        self._title = title
        self._pos = QColor(int(pos_rgba[0] * 255), int(pos_rgba[1] * 255), int(pos_rgba[2] * 255))
        self._neg = QColor(int(neg_rgba[0] * 255), int(neg_rgba[1] * 255), int(neg_rgba[2] * 255))
        self.setCheckable(True)
        self.setFixedHeight(30)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setText("")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        checked = self.isChecked()
        hovered = self.underMouse()
        if checked:
            p.setPen(QPen(QColor("#2563EB"), 1.5))
            p.setBrush(QColor("#EFF6FF"))
        elif hovered:
            p.setPen(QPen(QColor("#CBD5E1"), 1.0))
            p.setBrush(QColor("#F8FAFC"))
        else:
            p.setPen(QPen(QColor("#E2E8F0"), 1.0))
            p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(r, 7.0, 7.0)

        cy = self.height() * 0.5
        # 正负相位双圆色点
        p.setPen(QPen(QColor(0, 0, 0, 36), 0.7))
        p.setBrush(self._pos)
        p.drawEllipse(QPointF(14.0, cy), 4.6, 4.6)
        p.setBrush(self._neg)
        p.drawEllipse(QPointF(23.5, cy), 4.6, 4.6)

        f = p.font()
        f.setPointSize(9)
        f.setBold(checked)
        p.setFont(f)
        p.setPen(QColor("#1D4ED8") if checked else QColor("#334155"))
        p.drawText(QRectF(33.0, 0.0, self.width() - 37.0, float(self.height())),
                   Qt.AlignLeft | Qt.AlignVCenter, self._title)

ISO_DEFAULT = 0.05
ISO_MIN, ISO_MAX = 0.001, 0.5


# ---------------------------------------------------------------------------
# vispy 画布（与主结构查看器共用球棍预设 + 7 套参数化 GLSL 轨道材质 + Wireframe）
# ---------------------------------------------------------------------------

class OrbitalCanvas(SceneCanvas):
    """分子 + 等值面画布（浅色背景）。"""

    def __init__(self):
        super().__init__(keys=None, bgcolor=VIEW_BG, show=False, vsync=True,
                         config={"samples": 4})
        self.unfreeze()
        self.view = self.central_widget.add_view()
        self.view.camera = QuatTurntableCamera(fov=25.0)
        # 与主查看器完全一致的 24-bit 深度精度，杜绝近景键穿球与闪烁
        self.view.camera.depth_value = 500.0

        self.symbols: list[str] = []
        self.coords = np.zeros((0, 3))
        self._atom_mesh = None
        self._bond_lines = None
        self._surf_meshes: list = []
        self._surf_depth_meshes: list = []
        self._surf_wire_lines: list = []
        self._surf_filters: list = []
        self._surf_slots: list = []
        self._atoms_on = True
        _init_spec = _classic_style_spec(str(settings.get("orbital_classic_preset", "semi_red_blue")))
        _saved_app = settings.get("appearance", {})
        _global_skel = (
            str(_saved_app.get("preset", "motong"))
            if isinstance(_saved_app, dict) and _saved_app.get("preset")
            else "motong"
        )
        self._palette_key: str = str(_init_spec["palette"])
        self._opacity: float = float(_init_spec["opacity"])
        self._surface_style: str = str(_init_spec["style"])
        self._skeleton_preset: str = (
            _global_skel
            if _init_spec["key"] in ("semi_red_blue", "classic_glossy", "cobalt_coral_glass")
            else str(_init_spec["skeleton"])
        )
        self._last_surfaces: list[Surface] = []

        self._drag_kind = None
        self._drag_last = None
        self._press_pos = None
        self._press_button = None
        self._press_ctrl = False
        self._grabbed = False
        self.edit_requested = None
        self.skeleton_preset_requested = None
        self.appearance_requested = None
        self.settings_requested = None
        self.export_requested = None
        self.atoms_toggle_requested = None

        self.events.mouse_press.connect(self._on_mouse_press)
        self.events.mouse_move.connect(self._on_mouse_move)
        self.events.mouse_release.connect(self._on_mouse_release)
        self.events.mouse_wheel.connect(self._on_wheel)
        self.freeze()

    def _draw_scene(self, bgcolor=None):
        """每帧清屏前强制恢复完整 GL 写状态（防止半透明深度预通导致跨帧状态串扰）。"""
        self.context.set_color_mask(True, True, True, True)
        self.context.set_depth_mask(True)
        self.context.set_depth_func("less")
        self.context.set_state(cull_face=False)
        super()._draw_scene(bgcolor=bgcolor)

    def _resolved_skeleton_appearance(self) -> tuple[dict, str]:
        from vendor.orcaview.molecule import (
            SKELETON_PRESETS, preset_material, resolve_preset_appearance,
        )
        saved_app = settings.get("appearance", {})
        base = dict(saved_app) if isinstance(saved_app, dict) else {}
        key = self._skeleton_preset or str(base.get("preset", "motong"))
        if key in SKELETON_PRESETS:
            app = resolve_preset_appearance(key, bg=base.get("bg"), base=base)
            return app, preset_material(key)
        return base, preset_material(key)

    # ------------------------------------------------------------ 载入

    def load_molecule(self, symbols, coords, *, precomputed_meshes=None) -> None:
        """与主分子查看器一致的球棍 + 多键级（单/双/三/芳香）圆柱渲染，支持全部骨架预设。"""
        if self._atom_mesh is not None:
            self._atom_mesh.parent = None
            self._atom_mesh = None
        if self._bond_lines is not None:
            self._bond_lines.parent = None
            self._bond_lines = None
        self.symbols = list(symbols)
        self.coords = np.asarray(coords, dtype=np.float64)
        if not len(self.coords):
            return

        appearance, material = self._resolved_skeleton_appearance()
        if appearance.get("bg"):
            self.bgcolor = appearance["bg"]

        if precomputed_meshes is not None and not self._skeleton_preset:
            am, bm = precomputed_meshes
        else:
            from vendor.orcaview.molecule import build_ball_stick_meshes
            am, bm = build_ball_stick_meshes(
                self.symbols, self.coords, appearance=appearance, subdiv=3, radial=24,
            )
        if len(am["faces"]):
            mesh = visuals.Mesh(
                vertices=am["vertices"], faces=am["faces"],
                vertex_colors=am["colors"], shading=None,
            )
            flt = self._set_light(mesh, spec_scale=0.88, material=material)
            if am.get("normals") is not None and flt is not None and hasattr(flt, "set_normals_fast"):
                fn = am["normals"]
                if len(fn) == len(am["vertices"]):
                    fn = fn[am["faces"]].reshape(-1, 3)
                if len(fn) == len(am["faces"]) * 3:
                    flt._skip_auto_normals = True
                    flt.set_normals_fast(fn)
            mesh.set_gl_state("opaque", depth_test=True, depth_mask=True)
            mesh.order = 1
            mesh.visible = self._atoms_on
            self.view.add(mesh)
            self._atom_mesh = mesh

        if len(bm["faces"]):
            bmesh = visuals.Mesh(
                vertices=bm["vertices"], faces=bm["faces"],
                vertex_colors=bm["colors"], shading=None,
            )
            bflt = self._set_light(bmesh, spec_scale=0.72, material=material)
            if bm.get("normals") is not None and bflt is not None and hasattr(bflt, "set_normals_fast"):
                bn = bm["normals"]
                if len(bn) == len(bm["vertices"]):
                    bn = bn[bm["faces"]].reshape(-1, 3)
                if len(bn) == len(bm["faces"]) * 3:
                    bflt._skip_auto_normals = True
                    bflt.set_normals_fast(bn)
            bmesh.set_gl_state("opaque", depth_test=True, depth_mask=True)
            bmesh.order = 1
            bmesh.visible = self._atoms_on
            self.view.add(bmesh)
            self._bond_lines = bmesh

        self.update()

    def set_skeleton_preset(self, preset_key: str) -> None:
        """切换分子骨架样式预设（不重置相机与轨道等值面，不篡改全局默认设置）。"""
        from vendor.orcaview.molecule import SKELETON_PRESETS
        if preset_key and preset_key not in SKELETON_PRESETS:
            return
        self._skeleton_preset = str(preset_key)
        if len(self.symbols):
            self.load_molecule(self.symbols, self.coords)

    def show_atoms(self, on: bool) -> None:
        self._atoms_on = on
        for vis in (self._atom_mesh, self._bond_lines):
            if vis is not None:
                vis.visible = on
        self.update()

    def _set_light(self, mesh, spec_scale: float = 0.85, material: str | None = None):
        """MatCap 球对称光照：支持全部科研骨架材质（ceramic / goodsell / edgy / hard_plastic / tan_opaque 等）。"""
        from vendor.orcaview.lighting import apply_matcap
        if material is None:
            _, material = self._resolved_skeleton_appearance()
        return apply_matcap(mesh, self.view.camera, spec_scale=spec_scale, material=material)

    def _ensure_surf_slots(self, pos_col, neg_col) -> list:
        from vendor.orcaview.lighting import IndexedOrbitalVisual, SURFACE_STYLE_PRESETS
        if len(self._surf_slots) == 2 and all(s.parent is not None for s in self._surf_slots):
            return self._surf_slots
        for s in list(self._surf_slots):
            try:
                s.parent = None
            except Exception:  # noqa: BLE001
                pass
        style_key = self._surface_style if self._surface_style in SURFACE_STYLE_PRESETS else "vmd_semi_rb"
        slot_pos = IndexedOrbitalVisual(
            base_color=pos_col, opacity=self._opacity, style=style_key, order=5,
        )
        slot_neg = IndexedOrbitalVisual(
            base_color=neg_col, opacity=self._opacity, style=style_key, order=7,
        )
        self.view.add(slot_pos)
        self.view.add(slot_neg)
        self._surf_slots = [slot_pos, slot_neg]
        self._surf_filters = [slot_pos, slot_neg]
        return self._surf_slots

    def _sort_phase_orders(self) -> None:
        if len(self._surf_slots) != 2:
            return
        pos_surf = next((s for s in self._last_surfaces if not s.is_empty and s.sign > 0), None)
        neg_surf = next((s for s in self._last_surfaces if not s.is_empty and s.sign < 0), None)
        if pos_surf is None or neg_surf is None:
            return
        from vendor.orcaview.camera import screen_axes_world
        try:
            _, _, u_out = screen_axes_world(self.view)
        except Exception:  # noqa: BLE001
            return
        pairs = ((self._surf_slots[0], pos_surf), (self._surf_slots[1], neg_surf))
        depths = [
            (float(np.dot(np.asarray(s.vertices, dtype=np.float64).mean(axis=0), u_out)), slot)
            for slot, s in pairs
        ]
        depths.sort(key=lambda item: item[0])
        for rank, (_z, slot) in enumerate(depths):
            slot.set_base_order(5 + 2 * rank)

    def _refresh_lighting(self) -> None:
        if len(self._surf_slots) == 2:
            self._sort_phase_orders()
        self.update()

    def set_palette(self, key: str) -> None:
        if key in ORBITAL_PALETTES:
            self._palette_key = key
            settings.set("orbital_palette", key)
            if self._surface_style != "wireframe" and len(self._surf_slots) == 2:
                _lbl, pos_col, neg_col = ORBITAL_PALETTES[key]
                self._surf_slots[0].set_base_color(pos_col)
                self._surf_slots[1].set_base_color(neg_col)
                self.update()
                return
            if self._last_surfaces:
                self.set_surfaces(self._last_surfaces)

    def set_surface_style(self, style: str) -> None:
        from vendor.orcaview.lighting import SURFACE_STYLE_PRESETS
        if style not in SURFACE_STYLE_PRESETS and style != "wireframe":
            return
        self._surface_style = str(style)
        try:
            settings.set("orbital_style", self._surface_style)
        except Exception:  # noqa: BLE001
            pass
        if self._last_surfaces:
            self.set_surfaces(self._last_surfaces)

    def set_opacity(self, opacity: float) -> None:
        self._opacity = max(0.15, min(1.0, float(opacity)))
        settings.set("orbital_opacity", self._opacity)
        if self._surface_style == "wireframe" and self._last_surfaces:
            self.set_surfaces(self._last_surfaces)
            return
        if self._surf_filters:
            for flt in self._surf_filters:
                flt.set_opacity(self._opacity)
            self.update()
        elif self._last_surfaces:
            self.set_surfaces(self._last_surfaces)

    # ------------------------------------------------------------ 等值面（IndexedOrbitalVisual 持久双槽位 + Tachyon AO + Wireframe）

    def set_surfaces(self, surfaces: list[Surface], *, fast_preview: bool = False) -> None:
        from core.elements import lookup
        from vendor.orcaview.lighting import (
            SURFACE_STYLE_PRESETS, compute_orbital_ao, extract_wireframe_edges,
        )

        _lbl, pos_col, neg_col = ORBITAL_PALETTES.get(self._palette_key, ORBITAL_PALETTES["classic_rb"])
        is_wire = (self._surface_style == "wireframe")
        non_empty = [s for s in surfaces if not s.is_empty]

        for m in list(self._surf_wire_lines):
            try:
                m.parent = None
            except Exception:  # noqa: BLE001
                pass
        self._surf_wire_lines = []
        self._last_surfaces = list(surfaces)

        if not non_empty:
            for slot in self._surf_slots:
                slot.set_phase_visible(False)
            self.update()
            return

        if is_wire:
            for slot in self._surf_slots:
                slot.set_phase_visible(False)
            for surf in non_empty:
                color = pos_col if surf.sign > 0 else neg_col
                seg_pos, _ = extract_wireframe_edges(surf.vertices, surf.faces, max_segments=22_000)
                if len(seg_pos):
                    line_col = (color[0], color[1], color[2], min(1.0, max(0.25, self._opacity)))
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
                    self._surf_wire_lines.append(line)
            self.update()
            return

        is_fast = bool(fast_preview or any(getattr(s, "_fast_preview", False) for s in non_empty))
        ao_map: dict[int, np.ndarray | None] = {}
        if not is_fast:
            ao_str = float(
                SURFACE_STYLE_PRESETS.get(self._surface_style, {}).get("ao_strength", 0.34)
            )
            if ao_str > 1e-4:
                occ_cached = [getattr(s, "_occ_cache", None) for s in non_empty]
                if not all(o is not None and len(o) == len(s.vertices) for o, s in zip(occ_cached, non_empty)):
                    atom_r = np.array([float(lookup(sym)["rcov"]) * 0.42 for sym in self.symbols], dtype=np.float32)
                    ao_unit = compute_orbital_ao(non_empty, self.coords, atom_r, strength=0.75)
                    for s, a1 in zip(non_empty, ao_unit):
                        occ = np.clip((1.0 - a1) / np.float32(0.75), 0.0, 1.0).astype(np.float32)
                        try:
                            setattr(s, "_occ_cache", occ)
                        except Exception:  # noqa: BLE001
                            pass
                for s in non_empty:
                    occ = getattr(s, "_occ_cache", None)
                    if occ is not None and len(occ) == len(s.vertices):
                        ao_map[id(s)] = np.clip(1.0 - ao_str * occ, 0.30, 1.0).astype(np.float32)

        slot_pos, slot_neg = self._ensure_surf_slots(pos_col, neg_col)
        pos_surf = next((s for s in non_empty if s.sign > 0), None)
        neg_surf = next((s for s in non_empty if s.sign < 0), None)
        for slot, surf, col in ((slot_pos, pos_surf, pos_col), (slot_neg, neg_surf, neg_col)):
            if surf is not None:
                slot.set_surface_data(
                    surf.vertices,
                    surf.vert_normals,
                    surf.faces,
                    ao_map.get(id(surf)),
                    base_color=col,
                    style=self._surface_style,
                    opacity=self._opacity,
                )
            else:
                slot.set_phase_visible(False)
        self._sort_phase_orders()
        self.update()

    def render_high_res(
        self,
        width: int = 2400,
        height: int = 1800,
        *,
        transparent: bool = False,
        supersample: int = 2,
    ) -> np.ndarray:
        """高清超采样离屏渲染（支持透明背景 PNG，用于独立轨道窗口出图）。"""
        from PySide6.QtCore import Qt as _QtCore
        from PySide6.QtGui import QImage
        from vispy import gloo

        tw = max(320, min(6000, int(width)))
        th = max(240, min(6000, int(height)))
        ss = max(1, min(2, int(supersample)))
        scale_cap = min(float(ss), 4096.0 / float(max(tw, th)))
        rw = max(tw, int(round(tw * scale_cap)))
        rh = max(th, int(round(th * scale_cap)))

        orig_bg = self.bgcolor
        render_bg = (0.0, 0.0, 0.0, 0.0) if transparent else VIEW_BG
        try:
            self.set_current()
            pw = float(max(1, self.physical_size[0]))
            ph = float(max(1, self.physical_size[1]))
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
            self.bgcolor = orig_bg
            self.update()

        if arr.ndim == 3 and arr.shape[2] == 3:
            alpha_ch = np.full((arr.shape[0], arr.shape[1], 1), 255, dtype=np.uint8)
            arr = np.concatenate([arr, alpha_ch], axis=2)
        src_fmt = QImage.Format_RGBA8888_Premultiplied if transparent else QImage.Format_RGBA8888
        if arr.ndim == 3 and (transparent or arr.shape[1] != tw or arr.shape[0] != th):
            qimg = QImage(
                arr.data, arr.shape[1], arr.shape[0], arr.shape[1] * 4, src_fmt,
            ).copy()
            if arr.shape[1] != tw or arr.shape[0] != th:
                qimg = qimg.scaled(
                    tw, th, _QtCore.IgnoreAspectRatio, _QtCore.SmoothTransformation,
                )
            straight = qimg.convertToFormat(QImage.Format_RGBA8888)
            arr = np.frombuffer(straight.constBits(), dtype=np.uint8, count=tw * th * 4).reshape((th, tw, 4)).copy()
        if not transparent and arr.ndim == 3 and arr.shape[2] >= 4:
            arr[..., 3] = 255
        return arr

    def clear_surfaces(self) -> None:
        self.set_surfaces([])

    # ------------------------------------------------------------ 相机

    def fit_camera(self, extra: float = 0.0) -> None:
        pts = [self.coords] if len(self.coords) else []
        for s in self._last_surfaces:
            if not s.is_empty:
                pts.append(np.asarray(s.vertices))
        if not pts:
            return
        allp = np.vstack(pts)
        cam = self.view.camera
        cam.set_view(35.0, -12.0)
        from vendor.orcaview.camera import fit_view_to_coords
        fit = fit_view_to_coords(self.view, allp, None)
        if fit is None:
            center = allp.mean(axis=0)
            span = allp.max(axis=0) - allp.min(axis=0)
            radius = 0.5 * float(np.linalg.norm(span)) + 1.2 + extra
            cam.center = tuple(center)
            cam.scale_factor = max(radius * 2.6, 6.0)
        else:
            center, sf = fit
            cam.center = tuple(float(v) for v in center)
            cam.scale_factor = sf + 2.0 * float(extra)
        self._refresh_lighting()
        self.update()

    # ------------------------------------------------------------ 鼠标（与结构查看器一致）

    def _screen_dist_to_world(self, dp):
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

    def _zoom_at(self, pos, factor):
        cam = self.view.camera
        center_px = self._world_to_px(cam.center)
        dp = np.array(pos, dtype=np.float64) - np.array(center_px, dtype=np.float64)
        p = np.asarray(cam.center, dtype=np.float64) + self._screen_dist_to_world(dp)
        center = np.asarray(cam.center, dtype=np.float64)
        cam.scale_factor = float(cam.scale_factor) * factor
        cam.center = tuple((p + (center - p) * factor).tolist())
        self._refresh_lighting()

    def _rotate(self, dx, dy):
        from vendor.orcaview.camera import rotate_around_pivot
        pivot = self.coords.mean(axis=0) if len(self.coords) else None
        rotate_around_pivot(self.view, pivot, -dx * 0.5, -dy * 0.5)
        self._refresh_lighting()

    def _pan(self, cur, last):
        from vendor.orcaview.camera import pan_view
        pan_view(self.view, cur, last)
        self._refresh_lighting()

    @staticmethod
    def _has_mod(mods, want: str) -> bool:
        aliases = ("control", "ctrl") if want in ("control", "ctrl") else (want,)
        for m in (mods or ()):
            s = (getattr(m, "name", None) or str(m)).lower()
            if any(a in s for a in aliases):
                return True
        return False

    def _on_mouse_press(self, event):
        self._press_button = event.button
        self._press_pos = tuple(event.pos)
        self._drag_last = tuple(event.pos)
        mods = getattr(event, "modifiers", ())
        ctrl = self._has_mod(mods, "control")
        alt = self._has_mod(mods, "alt")
        self._press_ctrl = ctrl
        if event.button == 1 and (ctrl or alt):
            self._drag_kind = None
            return
        if event.button == 1 and self._has_mod(mods, "shift"):
            self._drag_kind = "pan"
        else:
            self._drag_kind = {1: "left", 2: "right", 3: "pan"}.get(event.button)
        self._grabbed = False
        if self._drag_kind is not None:
            try:
                self.native.grabMouse()
                self._grabbed = True
            except Exception:  # noqa: BLE001
                self._grabbed = False

    def _on_mouse_move(self, event):
        pos = tuple(event.pos)
        buttons = getattr(event, "buttons", None)
        if self._drag_kind is not None and buttons is not None and not buttons:
            self._end_drag()
            return
        if self._drag_kind in ("left", "right"):
            if abs(pos[0] - self._press_pos[0]) + abs(pos[1] - self._press_pos[1]) > 5:
                if self._press_button == 1:
                    mods = getattr(event, "modifiers", ())
                    if self._press_ctrl or self._has_mod(mods, "control"):
                        # 禁用 Ctrl + 鼠标缩放与滚转
                        self._end_drag()
                        return
                    self._drag_kind = "rotate"
                else:
                    self._drag_kind = "pan"
        if self._drag_kind in ("rotate", "pan") and self._drag_last:
            dx = pos[0] - self._drag_last[0]
            dy = pos[1] - self._drag_last[1]
            if not self._grabbed and (abs(dx) > 0.5 * self.size[0]
                                      or abs(dy) > 0.5 * self.size[1]):
                self._drag_last = pos
                return
            if self._drag_kind == "rotate":
                self._rotate(dx, dy)
            else:
                self._pan(pos, self._drag_last)
            self._drag_last = pos

    def _on_mouse_release(self, event):
        kind = self._drag_kind
        # 先释放 grab 再弹菜单，否则 QMenu 收不到鼠标事件
        self._release_grab()
        if kind == "right":
            self._context_menu(tuple(event.pos))
        self._drag_kind = None
        self._drag_last = None

    def _release_grab(self):
        if getattr(self, "_grabbed", False):
            try:
                self.native.releaseMouse()
            except Exception:  # noqa: BLE001
                pass
        self._grabbed = False

    def _end_drag(self):
        self._release_grab()
        self._drag_kind = None
        self._drag_last = None

    def _on_wheel(self, event):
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

    def _build_context_menu(self):
        from PySide6 import QtWidgets
        menu = QtWidgets.QMenu(self.native)
        if getattr(self, "edit_requested", None) is not None:
            menu.addAction("编辑结构…", self.edit_requested)
            menu.addSeparator()

        if getattr(self, "appearance_requested", None) is not None:
            menu.addAction("显示设置…", self.appearance_requested)

        def _toggle_atoms(checked: bool) -> None:
            if getattr(self, "atoms_toggle_requested", None) is not None:
                self.atoms_toggle_requested(bool(checked))
            else:
                self.show_atoms(bool(checked))

        act_atoms = menu.addAction("显示分子骨架", _toggle_atoms)
        act_atoms.setCheckable(True)
        act_atoms.setChecked(bool(self._atoms_on))

        if getattr(self, "export_requested", None) is not None:
            menu.addSeparator()
            menu.addAction("导出图像…", self.export_requested)
        menu.addSeparator()
        menu.addAction("重置视角", self.fit_camera)
        return menu

    def _context_menu(self, pos):
        from PySide6 import QtCore
        menu = self._build_context_menu()
        gpos = self.native.mapToGlobal(QtCore.QPoint(int(pos[0]), int(pos[1])))
        menu.exec_(gpos)


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class OrbitalWindow(QMainWindow):
    """拖入 .molden 后打开的轨道查看窗口。"""

    def __init__(self, path: str, molden: Molden | None = None, parent=None,
                 precomputed_mol_meshes=None):
        super().__init__(parent)
        self.path = str(path)
        self.molden = molden or parse_molden(path)
        self._precomputed_mol_meshes = precomputed_mol_meshes
        self.edit_requested = None  # 「编辑结构…」回调（app 壳注入）
        self.evaluator = MOEvaluator(self.molden)
        q = settings.get("orbital_quality", "medium")
        # 兼容旧配置键映射到新四档（原极致降为中）
        legacy_map = {"standard": "low", "fine": "low", "ultra": "medium", "extreme": "medium"}
        q = legacy_map.get(q, q)
        self._quality = q if q in ("low", "medium", "high", "ultra_high") else "medium"
        self.grid = make_grid(self.molden.coords, padding=3.0,
                              quality=self._quality)
        self._cache: OrderedDict[int, np.ndarray] = OrderedDict()
        self._surf_cache: OrderedDict[tuple[int, int], list[Surface]] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._disk_cache = OrbitalDiskCache(self.path)
        self._current = -1
        self._values: np.ndarray | None = None
        self._iso = ISO_DEFAULT
        self._eval_seq = 0
        self._prefetch_gen = 0
        self._closed = False
        self._prog_bridge = _OrbProgressBridge(self)
        self._prog_bridge.updated.connect(self._on_progress)
        self._prog_bridge.prefetched.connect(self._on_prefetched)
        self._prog_bridge.previewReady.connect(self._on_coarse_preview)
        from PySide6.QtCore import QTimer
        self._iso_seq = 0
        self._iso_timer = QTimer(self)
        self._iso_timer.setSingleShot(True)
        self._iso_timer.timeout.connect(self._dispatch_iso_refresh)
        self._build_ui()
        self._progress_overlay = LoadingProgressOverlay(self.centralWidget())
        self._populate()
        self._select_initial()
        # 延迟 250 ms 启动低优先级后台预缓存（只用半数核，保证窗口拖拽 60 FPS 绝不卡顿）
        QTimer.singleShot(250, self._start_frontier_prefetch)

    def _on_progress(self, pct: int, stage: str):
        if getattr(self, "_progress_overlay", None) is not None:
            self._progress_overlay.show_progress(pct, stage, title="正在计算分子轨道…")

    def _on_prefetched(self, orb_idx: int, done_n: int, total_n: int):
        if self._closed or self.molden is None:
            return
        self._mark_orbital_cached(orb_idx)

    def _mark_orbital_cached(self, orb_idx: int):
        if self._closed or self.molden is None:
            return
        self.levels_widget.mark_cached(orb_idx)

    def _on_coarse_preview(self, seq: int, idx: int, surfs: object) -> None:
        if self._closed or self.molden is None or seq != self._eval_seq or idx != self._current:
            return
        self.canvas.set_surfaces(list(surfs or ()), fast_preview=True)

    def closeEvent(self, event):
        self._closed = True
        self._prefetch_gen += 1
        self._eval_seq += 1
        self._iso_seq += 1
        if getattr(self, "_disk_cache", None) is not None:
            self._disk_cache.cancel_pending()
        if getattr(self, "_iso_timer", None) is not None:
            self._iso_timer.stop()
        with self._cache_lock:
            self._cache.clear()
            self._surf_cache.clear()
        self._values = None
        self.evaluator = None
        self.molden = None
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_progress_overlay", None) is not None and self.centralWidget() is not None:
            self._progress_overlay.setGeometry(self.centralWidget().rect())

    # ------------------------------------------------------------ UI

    def _build_ui(self):
        self.setWindowTitle(f"轨道查看器 — {self._name()}")
        self.resize(1200, 780)

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        left = QWidget()
        left.setObjectName("sidePanel")
        left.setFixedWidth(368 if self.molden.is_unrestricted else 326)
        left.setStyleSheet(
            f"QWidget#sidePanel {{ background: {SURFACE_2};"
            f" border-right: 1px solid {BORDER}; }}"
            f"QWidget#sidePanel QLabel {{ background: transparent; border: none; }}")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(12, 12, 12, 10)
        lv.setSpacing(8)

        # 精简页眉：仅保留文件名与轨道数徽标（去除冗长脚本式文本）
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.lbl_title = QLabel(self._name())
        self.lbl_title.setStyleSheet(f"font-size: 12.5px; font-weight: 700; color: {TXT};")
        head.addWidget(self.lbl_title, 1)
        pill = QLabel(f"{len(self.molden.orbitals)} MO")
        pill.setStyleSheet(
            f"font-size: 10px; font-weight: 600; color: {ACCENT};"
            f" background: {ACCENT_SOFT}; border-radius: 7px; padding: 2px 7px;")
        head.addWidget(pill)
        lv.addLayout(head)

        self.levels_widget = OrbitalLevelListWidget(left, interactive=True, compact=False)
        self.levels_widget.orbitalSelected.connect(self._on_orbital_selected)
        self.list = self.levels_widget.list_single
        lv.addWidget(self.levels_widget, 1)

        # 精简渲染控制卡：4 大经典 VMD 样式直选（2×2）+ 等值面 + 不透明/精度
        iso_card = QFrame()
        iso_card.setObjectName("isoCard")
        iso_card.setStyleSheet(
            f"QFrame#isoCard {{ background: {SURFACE}; border: 1px solid {BORDER};"
            " border-radius: 10px; }")
        iv = QVBoxLayout(iso_card)
        iv.setContentsMargins(10, 9, 10, 9)
        iv.setSpacing(6)

        _init_win_spec = _classic_style_spec(
            str(settings.get("orbital_classic_preset", "semi_red_blue"))
        )
        self._preset_key = str(_init_win_spec["key"])
        self._iso_style_key = str(_init_win_spec["isosurface"])
        from vendor.orcaview.molecule import SKELETON_PRESETS as _SKEL_PRESETS

        prow = QHBoxLayout()
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(6)
        plab = QLabel("预设样式")
        plab.setFixedWidth(48)
        plab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        prow.addWidget(plab)
        self.combo_preset = QComboBox()
        self.combo_preset.setFixedHeight(26)
        self.combo_preset.setIconSize(QSize(24, 14))
        for spec in CLASSIC_FOUR_STYLES:
            _plbl, pos_c, neg_c = ORBITAL_PALETTES[spec["palette"]]
            self.combo_preset.addItem(_make_style_swatch_icon(pos_c, neg_c), spec["title"], spec["key"])
            self.combo_preset.setItemData(self.combo_preset.count() - 1, spec["tip"], Qt.ToolTipRole)
        self.combo_preset.addItem("自定义", "custom")
        self.combo_preset.setCurrentIndex(max(0, self.combo_preset.findData(self._preset_key)))
        self.combo_preset.currentIndexChanged.connect(self._on_win_preset_changed)
        prow.addWidget(self.combo_preset, 1)
        iv.addLayout(prow)

        isostyle_row = QHBoxLayout()
        isostyle_row.setContentsMargins(0, 0, 0, 0)
        isostyle_row.setSpacing(6)
        isostyle_lab = QLabel("等值面")
        isostyle_lab.setFixedWidth(48)
        isostyle_lab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        isostyle_row.addWidget(isostyle_lab)
        self.combo_isosurface = QComboBox()
        self.combo_isosurface.setFixedHeight(26)
        self.combo_isosurface.setIconSize(QSize(24, 14))
        self.combo_isosurface.setToolTip("单独切换轨道等值面外观，不影响当前分子骨架")
        for ispec in ISOSURFACE_STYLES:
            _ilbl, pos_c, neg_c = ORBITAL_PALETTES[ispec["palette"]]
            self.combo_isosurface.addItem(_make_style_swatch_icon(pos_c, neg_c), ispec["title"], ispec["key"])
            self.combo_isosurface.setItemData(self.combo_isosurface.count() - 1, ispec["tip"], Qt.ToolTipRole)
        self.combo_isosurface.setCurrentIndex(max(0, self.combo_isosurface.findData(self._iso_style_key)))
        self.combo_isosurface.currentIndexChanged.connect(self._on_win_isosurface_changed)
        isostyle_row.addWidget(self.combo_isosurface, 1)
        iv.addLayout(isostyle_row)

        skrow = QHBoxLayout()
        skrow.setContentsMargins(0, 0, 0, 0)
        skrow.setSpacing(6)
        sklab = QLabel("骨架")
        sklab.setFixedWidth(48)
        sklab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        skrow.addWidget(sklab)
        self.combo_skeleton = QComboBox()
        self.combo_skeleton.setFixedHeight(26)
        self.combo_skeleton.setIconSize(QSize(26, 14))
        self.combo_skeleton.setToolTip("单独切换分子骨架样式，不影响当前轨道等值面")
        from display.icons import make_skeleton_icon as _make_skel_icon
        for sk_key, sk_spec in _SKEL_PRESETS.items():
            self.combo_skeleton.addItem(_make_skel_icon(sk_key, spec=sk_spec), sk_spec["label"], sk_key)
        init_sk = str(_init_win_spec["skeleton"])
        self.combo_skeleton.setCurrentIndex(max(0, self.combo_skeleton.findData(init_sk)))
        self.combo_skeleton.currentIndexChanged.connect(self._on_win_skeleton_changed)
        skrow.addWidget(self.combo_skeleton, 1)
        iv.addLayout(skrow)

        iso_row = QHBoxLayout()
        iso_row.setContentsMargins(0, 2, 0, 0)
        iso_row.setSpacing(6)
        lab = QLabel("等值阈值")
        lab.setFixedWidth(48)
        lab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        iso_row.addWidget(lab)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(1, 500)
        self.slider.setValue(int(ISO_DEFAULT * 1000))
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderReleased.connect(self._on_iso_slider_released)
        iso_row.addWidget(self.slider, 1)
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(3)
        self.spin.setSingleStep(0.005)
        self.spin.setRange(ISO_MIN, ISO_MAX)
        self.spin.setValue(ISO_DEFAULT)
        self.spin.setSuffix(" a.u.")
        self.spin.setFixedWidth(92)
        self.spin.setFixedHeight(26)
        self.spin.valueChanged.connect(self._on_iso_changed)
        iso_row.addWidget(self.spin)
        iv.addLayout(iso_row)

        orow = QHBoxLayout()
        orow.setContentsMargins(0, 0, 0, 0)
        orow.setSpacing(6)
        olab = QLabel("不透明")
        olab.setFixedWidth(40)
        olab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        orow.addWidget(olab)
        init_op = int(round(_classic_style_spec(self._preset_key)["opacity"] * 100))
        self.slider_opacity = QSlider(Qt.Horizontal)
        self.slider_opacity.setRange(20, 100)
        self.slider_opacity.setValue(init_op)
        self.lbl_opacity = QLabel(f"{init_op}%")
        self.lbl_opacity.setFixedWidth(36)
        self.lbl_opacity.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_opacity.setStyleSheet(f"font-size: 10.5px; color: {DIM};")
        def _on_op_chg(v: int):
            self.lbl_opacity.setText(f"{v}%")
            self.canvas.set_opacity(v / 100.0)
        self.slider_opacity.valueChanged.connect(_on_op_chg)
        orow.addWidget(self.slider_opacity, 1)
        orow.addWidget(self.lbl_opacity)

        self.combo_quality = QComboBox()
        self.combo_quality.setFixedHeight(26)
        self.combo_quality.setFixedWidth(76)
        self.combo_quality.setStyleSheet("QComboBox { padding: 1px 6px; }")
        self.combo_quality.setToolTip("网格物理步长精度：低 0.20 Å / 中 0.12 Å / 高 0.08 Å / 极细 0.055 Å")
        for text, key in (
            ("低", "low"),
            ("中", "medium"),
            ("高", "high"),
            ("极细", "ultra_high"),
        ):
            self.combo_quality.addItem(text, key)
        self.combo_quality.setCurrentIndex(max(0, self.combo_quality.findData(self._quality)))
        self.combo_quality.currentIndexChanged.connect(self._on_quality_changed)
        orow.addWidget(self.combo_quality)
        iv.addLayout(orow)
        lv.addWidget(iso_card)

        w_act = QHBoxLayout()
        w_act.setContentsMargins(0, 0, 0, 0)
        w_act.setSpacing(6)
        self.cb_atoms = QCheckBox("显示原子")
        self.cb_atoms.setChecked(True)
        self.cb_atoms.setStyleSheet(f"font-size: 11.5px; color: {TXT};")
        self.cb_atoms.toggled.connect(lambda on: self.canvas.show_atoms(on))
        w_act.addWidget(self.cb_atoms)
        w_act.addStretch(1)
        self.btn_win_export = QPushButton("导出图像")
        self.btn_win_export.setToolTip("导出高清出版级图像（可在选项中选择格式、分辨率与透明背景）")
        self.btn_win_export.setCursor(Qt.PointingHandCursor)
        self.btn_win_export.setStyleSheet(
            f"QPushButton {{ background: {ACCENT}; color: #FFFFFF; border: 1px solid {ACCENT};"
            " border-radius: 5px; padding: 3px 10px; font-size: 11px; font-weight: 600; }"
            " QPushButton:hover { background: #1D4ED8; }"
        )
        self.btn_win_export.clicked.connect(lambda: self._export_canvas_png())
        w_act.addWidget(self.btn_win_export)
        lv.addLayout(w_act)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"font-size: 10.5px; color: {DIM};")
        self.lbl_status.hide()
        lv.addWidget(self.lbl_status)

        self.lbl_prefetch = QLabel("")
        self.lbl_prefetch.hide()
        lv.addWidget(self.lbl_prefetch)

        root.addWidget(left)

        self.canvas = OrbitalCanvas()
        self.canvas.skeleton_preset_requested = self._on_win_canvas_skeleton_requested
        self.canvas.settings_requested = self._open_win_settings
        # 独立轨道窗口的右键「显示设置…」同样直达设置中心的三维显示页
        if getattr(self.canvas, "appearance_requested", None) is None:
            self.canvas.appearance_requested = self._open_win_settings
        self.canvas.export_requested = lambda: self._export_canvas_png()
        self.canvas.atoms_toggle_requested = self.cb_atoms.setChecked
        self.canvas.load_molecule(
            self.molden.symbols, self.molden.coords,
            precomputed_meshes=self._precomputed_mol_meshes,
        )
        self._precomputed_mol_meshes = None
        root.addWidget(self.canvas.native, 1)
        self.canvas.fit_camera()

    # ------------------------------------------------------------ 列表

    def _name(self) -> str:
        import os
        return os.path.basename(self.path)

    def _populate(self):
        entries = _molden_to_entries(self.molden, self._disk_cache, self.grid)
        self.levels_widget.set_entries(entries)

    def _select_initial(self):
        idx = self.molden.homo_index()
        if idx is None:
            idx = 0
        self.levels_widget.select_orbital(idx, emit=True)

    # ------------------------------------------------------------ 交互

    def _on_win_preset_changed(self, _idx: int) -> None:
        key = str(self.combo_preset.currentData() or "")
        if key and key != "custom":
            self._apply_win_classic_style(key)

    def _sync_win_preset_combo(self) -> None:
        sk_key = str(self.combo_skeleton.currentData() or "")
        matched = _match_classic_preset_key(self._iso_style_key, sk_key)
        self._preset_key = matched
        idx_p = self.combo_preset.findData(matched)
        if idx_p >= 0:
            self.combo_preset.blockSignals(True)
            self.combo_preset.setCurrentIndex(idx_p)
            self.combo_preset.blockSignals(False)

    def _on_win_isosurface_changed(self, _idx: int) -> None:
        iso_key = str(self.combo_isosurface.currentData() or "")
        if not iso_key:
            return
        spec = _isosurface_style_spec(iso_key)
        self._iso_style_key = str(spec["key"])
        op = float(spec["opacity"])
        self.slider_opacity.blockSignals(True)
        self.slider_opacity.setValue(int(round(op * 100)))
        self.lbl_opacity.setText(f"{self.slider_opacity.value()}%")
        self.slider_opacity.blockSignals(False)
        self._sync_win_preset_combo()
        self.canvas.set_surface_style(spec["style"])
        self.canvas.set_palette(spec["palette"])
        self.canvas.set_opacity(op)

    def _on_win_skeleton_changed(self, _idx: int) -> None:
        sk_key = str(self.combo_skeleton.currentData() or "")
        if not sk_key:
            return
        self._sync_win_preset_combo()
        self.canvas.set_skeleton_preset(sk_key)

    def _on_win_canvas_skeleton_requested(self, sk_key: str) -> None:
        self.sync_skeleton_preset(sk_key)

    def _open_win_settings(self) -> None:
        """在独立轨道窗口右键打开系统设置（三维显示页）并即时同步当前轨道画布骨架与背景。"""
        cb = getattr(self, "settings_requested", None)
        if callable(cb):
            cb()
            return
        from display.settings_dialog import SettingsDialog
        existing = getattr(self, "_settings_dlg", None)
        if existing is not None:
            try:
                existing.open_tab("display")
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return
            except RuntimeError:
                self._settings_dlg = None
        dlg = SettingsDialog(self, initial_tab="display")
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)

        def _on_applied(payload: dict) -> None:
            preset = payload.get("display_preset")
            if preset:
                self.sync_skeleton_preset(str(preset))
            bg = payload.get("bg_color")
            if bg:
                self.canvas.bgcolor = str(bg)
                self.canvas.update()

        dlg.settings_applied.connect(_on_applied)
        dlg.destroyed.connect(lambda _o=None: setattr(self, "_settings_dlg", None))
        self._settings_dlg = dlg
        dlg.show()
        dlg.raise_()

    def sync_skeleton_preset(self, preset_key: str) -> None:
        """外部（系统设置 / 右键菜单）切换骨架样式后静默同步窗口下拉框与 3D 骨架。"""
        if not preset_key:
            return
        idx_sk = self.combo_skeleton.findData(preset_key)
        if idx_sk < 0:
            return
        self.combo_skeleton.blockSignals(True)
        self.combo_skeleton.setCurrentIndex(idx_sk)
        self.combo_skeleton.blockSignals(False)
        self._sync_win_preset_combo()
        self.canvas.set_skeleton_preset(preset_key)

    def _apply_win_classic_style(self, key: str):
        spec = _classic_style_spec(key)
        self._preset_key = str(spec["key"])
        self._iso_style_key = str(spec["isosurface"])
        idx_p = self.combo_preset.findData(self._preset_key)
        if idx_p >= 0:
            self.combo_preset.blockSignals(True)
            self.combo_preset.setCurrentIndex(idx_p)
            self.combo_preset.blockSignals(False)
        idx_iso = self.combo_isosurface.findData(self._iso_style_key)
        if idx_iso >= 0:
            self.combo_isosurface.blockSignals(True)
            self.combo_isosurface.setCurrentIndex(idx_iso)
            self.combo_isosurface.blockSignals(False)
        idx_sk = self.combo_skeleton.findData(spec["skeleton"])
        if idx_sk >= 0:
            self.combo_skeleton.blockSignals(True)
            self.combo_skeleton.setCurrentIndex(idx_sk)
            self.combo_skeleton.blockSignals(False)
        op = float(spec["opacity"])
        self.slider_opacity.blockSignals(True)
        self.slider_opacity.setValue(int(round(op * 100)))
        self.lbl_opacity.setText(f"{self.slider_opacity.value()}%")
        self.slider_opacity.blockSignals(False)
        self.canvas.set_skeleton_preset(spec["skeleton"])
        self.canvas.set_surface_style(spec["style"])
        self.canvas.set_palette(spec["palette"])
        self.canvas.set_opacity(op)

    def _export_canvas_png(self, *, transparent: bool | None = None) -> None:
        from pathlib import Path as _P
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QSpinBox,
        )
        import file_output

        opt_dlg = QDialog(self)
        opt_dlg.setWindowTitle("导出高清轨道图像")
        opt_dlg.setMinimumWidth(380)
        ov = QVBoxLayout(opt_dlg)
        form = QFormLayout()

        fmt_combo = QComboBox(opt_dlg)
        for lbl, fkey in (
            ("PNG 位图（支持透明背景，推荐）", "png"),
            ("TIFF 无损位图（支持透明背景）", "tiff"),
            ("JPEG 位图", "jpg"),
            ("BMP 位图", "bmp"),
        ):
            fmt_combo.addItem(lbl, fkey)
        saved_fmt = str(settings.get("export_format", "png") or "png").lower()
        fi = fmt_combo.findData(saved_fmt)
        if fi >= 0:
            fmt_combo.setCurrentIndex(fi)
        form.addRow("图片格式：", fmt_combo)

        res_combo = QComboBox(opt_dlg)
        for lbl, wh in (
            ("出版标准 4:3 — 2400 × 1800 px", (2400, 1800)),
            ("4K 超清 16:9 — 3840 × 2160 px", (3840, 2160)),
            ("双栏大图 3:2 — 3600 × 2400 px", (3600, 2400)),
            ("单栏方图 1:1 — 2000 × 2000 px", (2000, 2000)),
            ("自定义尺寸…", None),
        ):
            res_combo.addItem(lbl, wh)
        form.addRow("输出分辨率：", res_combo)

        wh_row = QHBoxLayout()
        sp_w = QSpinBox(opt_dlg)
        sp_w.setRange(320, 6000)
        sp_w.setSingleStep(100)
        sp_w.setValue(2400)
        sp_w.setSuffix(" px")
        sp_h = QSpinBox(opt_dlg)
        sp_h.setRange(240, 6000)
        sp_h.setSingleStep(100)
        sp_h.setValue(1800)
        sp_h.setSuffix(" px")
        wh_row.addWidget(sp_w)
        wh_row.addWidget(QLabel("×"))
        wh_row.addWidget(sp_h)
        form.addRow("固定尺寸：", wh_row)

        def _sync_res(_i=0):
            wh = res_combo.currentData()
            if wh is not None:
                sp_w.setValue(wh[0])
                sp_h.setValue(wh[1])
                sp_w.setEnabled(False)
                sp_h.setEnabled(False)
            else:
                sp_w.setEnabled(True)
                sp_h.setEnabled(True)

        res_combo.currentIndexChanged.connect(_sync_res)
        _sync_res()

        cb_ssaa = QCheckBox("启用 2× 超采样抗锯齿（推荐）", opt_dlg)
        cb_ssaa.setChecked(bool(settings.get("export_ssaa", True)))
        cb_trans = QCheckBox("透明背景（仅 PNG / TIFF 生效）", opt_dlg)
        init_trans = bool(settings.get("export_transparent", False)) if transparent is None else bool(transparent)
        cb_trans.setChecked(init_trans)

        def _sync_fmt(_i=0):
            ok = str(fmt_combo.currentData() or "png") in ("png", "tiff")
            cb_trans.setEnabled(ok)
            if not ok:
                cb_trans.setChecked(False)

        fmt_combo.currentIndexChanged.connect(_sync_fmt)
        _sync_fmt()
        form.addRow("", cb_ssaa)
        form.addRow("", cb_trans)
        ov.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, opt_dlg)
        btns.button(QDialogButtonBox.Ok).setText("选择保存位置…")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        btns.accepted.connect(opt_dlg.accept)
        btns.rejected.connect(opt_dlg.reject)
        ov.addWidget(btns)
        if opt_dlg.exec() != QDialog.Accepted:
            return

        fmt = str(fmt_combo.currentData() or "png")
        use_trans = bool(cb_trans.isChecked()) and fmt in ("png", "tiff")
        ew, eh = int(sp_w.value()), int(sp_h.value())
        ss = 2 if cb_ssaa.isChecked() else 1

        tag = f"MO{self._current + 1}" if self._current >= 0 else "MO"
        src = _P(self.path)
        default = str(src.with_name(f"{src.stem}_{tag}.{fmt}"))
        filters = {
            "png": "PNG 图像 (*.png);;TIFF 图像 (*.tiff);;JPEG 图像 (*.jpg);;BMP 图像 (*.bmp)",
            "tiff": "TIFF 图像 (*.tiff);;PNG 图像 (*.png);;JPEG 图像 (*.jpg);;BMP 图像 (*.bmp)",
            "jpg": "JPEG 图像 (*.jpg);;PNG 图像 (*.png);;TIFF 图像 (*.tiff);;BMP 图像 (*.bmp)",
            "bmp": "BMP 图像 (*.bmp);;PNG 图像 (*.png);;TIFF 图像 (*.tiff);;JPEG 图像 (*.jpg)",
        }.get(fmt, "PNG 图像 (*.png);;TIFF 图像 (*.tiff);;JPEG 图像 (*.jpg);;BMP 图像 (*.bmp)")
        chosen, _ = QFileDialog.getSaveFileName(self, "导出高清轨道图片", default, filters)
        if not chosen:
            return
        out_fmt = _P(chosen).suffix.lstrip(".").lower() or fmt
        try:
            arr = self.canvas.render_high_res(
                ew, eh, transparent=(use_trans and out_fmt in ("png", "tiff")), supersample=ss,
            )
            payload = np.ascontiguousarray(arr, dtype=np.uint8)
        except Exception:  # noqa: BLE001
            payload = self.canvas.native
        res = file_output.export_image(chosen, payload, fmt=out_fmt, overwrite=True, dpi=300)
        if res.ok:
            mode = "透明背景 · " if (use_trans and out_fmt in ("png", "tiff")) else ""
            self.lbl_status.setText(f"已导出 {out_fmt.upper()}（{mode}{ew}×{eh}）：{res.path}")
            self.lbl_status.show()
        else:
            self.lbl_status.setText(f"图像导出失败：{res.message}")
            self.lbl_status.show()

    def _on_orbital_selected(self, idx: int):
        if idx == self._current:
            return
        self._current = idx
        self._show_orbital(idx)

    def _on_slider(self, value: int):
        iso = value / 1000.0
        if abs(iso - self.spin.value()) < 1e-9:
            return
        self.spin.blockSignals(True)
        self.spin.setValue(iso)
        self.spin.blockSignals(False)
        self._iso = iso
        if self.slider.isSliderDown():
            self._iso_timer.start(16)
        else:
            self._refresh_surface(interactive=False)

    def _on_iso_slider_released(self):
        self._iso_timer.stop()
        self._refresh_surface(interactive=False)

    def _dispatch_iso_refresh(self):
        self._refresh_surface(interactive=bool(self.slider.isSliderDown()))

    def _on_iso_changed(self, value: float):
        self._iso = float(value)
        self.slider.blockSignals(True)
        self.slider.setValue(max(1, int(round(value * 1000))))
        self.slider.blockSignals(False)
        self._iso_timer.stop()
        self._refresh_surface(interactive=False)

    def _on_quality_changed(self, idx: int):
        key = self.combo_quality.itemData(idx)
        if not key or key == self._quality:
            return
        self._quality = str(key)
        settings.set("orbital_quality", self._quality)
        self.lbl_status.setText(f"重建网格（{self.combo_quality.currentText()}）…")
        self.lbl_status.show()
        self.grid = make_grid(self.molden.coords, padding=3.0, quality=self._quality)
        with self._cache_lock:
            self._cache.clear()
            self._surf_cache.clear()
        self._populate()
        if self._current >= 0:
            self.levels_widget.select_orbital(self._current, emit=False)
            self._show_orbital(self._current)
        self._start_frontier_prefetch()

    # ------------------------------------------------------------ 预计算前线 8 条轨道（HOMO-3..LUMO+3）

    @staticmethod
    def _iso_key(iso: float) -> int:
        return int(round(float(iso) * 10000.0))

    def _put_surf_cache(self, idx: int, iso: float, surfs: list[Surface]) -> None:
        key = (idx, self._iso_key(iso))
        with self._cache_lock:
            self._surf_cache[key] = surfs
            self._surf_cache.move_to_end(key)
            while len(self._surf_cache) > 16:
                self._surf_cache.popitem(last=False)

    def _get_surf_cache(self, idx: int, iso: float) -> list[Surface] | None:
        key = (idx, self._iso_key(iso))
        with self._cache_lock:
            surfs = self._surf_cache.get(key)
            if surfs is not None:
                self._surf_cache.move_to_end(key)
            return surfs

    def _get_ram_cache(self, idx: int, *, touch: bool = False) -> np.ndarray | None:
        with self._cache_lock:
            vals = self._cache.get(idx)
            if touch and vals is not None:
                self._cache.move_to_end(idx)
            return vals

    def _start_frontier_prefetch(self):
        """后台仅预计算 HOMO-3 至 LUMO+3 共 8 条前线轨道，其余轨道按需点击渲染。"""
        if self._closed or self.molden is None or self.evaluator is None:
            return
        targets = frontier_prefetch_targets(self.molden, below=3, above=3, max_count=8)
        if not targets:
            return
        self._prefetch_gen += 1
        gen = self._prefetch_gen
        grid_snap = self.grid
        iso_snap = self._iso
        eval_snap = self.evaluator
        run_in_background(
            lambda: _prefetch_frontier_worker(self, gen, targets, grid_snap, iso_snap, eval_snap)
        )

    def _put_ram_cache(self, idx: int, vals: np.ndarray):
        """仅在内存中常驻极少数原始体数据网格（≤2 条且总计 ≤48 MB），其余走磁盘缓存与轻量等值面网格。"""
        with self._cache_lock:
            self._cache[idx] = vals
            self._cache.move_to_end(idx)
            max_bytes = 48 * 1024 * 1024
            while len(self._cache) > 2 or (
                len(self._cache) > 1
                and sum(a.nbytes for a in self._cache.values()) > max_bytes
            ):
                self._cache.popitem(last=False)

    # ------------------------------------------------------------ 计算与渲染

    def _values_for(self, idx: int, progress=None) -> np.ndarray:
        vals = self._get_ram_cache(idx, touch=True)
        if vals is not None:
            return vals
        disk_vals = self._disk_cache.get(idx, self.grid)
        if disk_vals is not None:
            self._put_ram_cache(idx, disk_vals)
            return disk_vals
        vals = self.evaluator.values_on_grid(idx, self.grid, progress=progress)
        self._disk_cache.put(idx, self.grid, vals)
        self._put_ram_cache(idx, vals)
        return vals

    def _show_orbital(self, idx: int):
        iso_snap = self._iso
        grid_snap = self.grid

        # 1. 内存等值面网格命中 → 跳过 Marching Cubes，直接刷新 GPU（< 15 ms）
        cached_surfs = self._get_surf_cache(idx, iso_snap)
        if cached_surfs is not None:
            t0 = time.perf_counter()
            vals = self._get_ram_cache(idx)
            self._finish_orbital_render(idx, vals, cached_surfs, time.perf_counter() - t0, source_tag="内存缓存")
            return

        # 2. 磁盘预提取网格命中 → 直接加载三角网格，跳过 Marching Cubes（< 25 ms）
        t0 = time.perf_counter()
        disk_surfs = self._disk_cache.get_surfaces(idx, grid_snap, iso_snap)
        if disk_surfs is not None:
            self._put_surf_cache(idx, iso_snap, disk_surfs)
            self._mark_orbital_cached(idx)
            vals = self._get_ram_cache(idx)
            self._finish_orbital_render(idx, vals, disk_surfs, time.perf_counter() - t0, source_tag="磁盘缓存")
            return

        # 3. 已有格点体数据（内存或磁盘），仅需按新等值面在后台线程提取网格（绝不阻塞界面）
        cached_vals = self._get_ram_cache(idx)
        if cached_vals is None:
            cached_vals = self._disk_cache.get(idx, grid_snap)
            if cached_vals is not None:
                self._put_ram_cache(idx, cached_vals)

        self._eval_seq += 1
        seq = self._eval_seq
        t0 = time.perf_counter()

        eval_snap = self.evaluator
        molden_snap = self.molden

        if cached_vals is not None:
            self.lbl_status.setText(f"正在提取轨道 {idx + 1} 等值面…")
            self.lbl_status.show()

            def _extract_only():
                surfs = extract_both(cached_vals, grid_snap, iso_snap)
                _prepare_surfaces_background(surfs, eval_snap, idx, molden_snap, analytic=True)
                self._disk_cache.put_surfaces_async(idx, grid_snap, iso_snap, surfs)
                return cached_vals, surfs

            def _extract_done(res, err):
                if self._closed or self.molden is None or seq != self._eval_seq or err is not None or res is None:
                    return
                vals, surfs = res
                self._put_surf_cache(idx, iso_snap, surfs)
                self._mark_orbital_cached(idx)
                self._finish_orbital_render(idx, vals, surfs, time.perf_counter() - t0, source_tag="磁盘缓存")

            run_in_background(_extract_only, on_done=_extract_done)
            return

        # 4. 首次计算 → 大网格先 20 ms 粗预览上屏，再后台精细求值并异步无阻塞落盘
        self.lbl_status.setText(f"正在计算轨道 {idx + 1} …")
        self.lbl_status.show()
        self._on_progress(5, f"准备计算轨道 {idx + 1}（物理步长 {grid_snap.step:.3f} Å）")

        def _work():
            if eval_snap is None:
                return None
            if grid_snap.size >= 1_200_000 and molden_snap is not None and not self._closed and seq == self._eval_seq:
                try:
                    coarse_step = max(0.26, float(grid_snap.step) * 2.2)
                    coarse_grid = make_grid(molden_snap.coords, padding=3.0, step=coarse_step, max_points=1_200_000)
                    c_vals = eval_snap.values_on_grid(idx, coarse_grid)
                    if not self._closed and seq == self._eval_seq:
                        c_surfs = extract_both(c_vals, coarse_grid, iso_snap)
                        _prepare_surfaces_background(
                            c_surfs, eval_snap, idx, molden_snap, analytic=False, fast_preview=True,
                        )
                        self._prog_bridge.previewReady.emit(seq, idx, c_surfs)
                except Exception:  # noqa: BLE001
                    pass
            if self._closed or seq != self._eval_seq:
                return None
            vals = eval_snap.values_on_grid(
                idx, grid_snap,
                progress=lambda pct, st: self._prog_bridge.updated.emit(min(88, pct), st),
            )
            if self._closed or seq != self._eval_seq:
                return None
            self._prog_bridge.updated.emit(92, "正在提取正负相位等值面…")
            surfs = extract_both(vals, grid_snap, iso_snap)
            _prepare_surfaces_background(surfs, eval_snap, idx, molden_snap, analytic=True)
            self._disk_cache.put_surfaces_async(idx, grid_snap, iso_snap, surfs)
            self._disk_cache.put_async(idx, grid_snap, vals)
            return vals, surfs

        def _done(res, err):
            if self._closed or self.molden is None or seq != self._eval_seq:
                return
            if getattr(self, "_progress_overlay", None) is not None:
                self._progress_overlay.hide_progress()
            if err is not None or res is None:
                self.lbl_status.setText(f"轨道计算失败：{err}")
                self.lbl_status.show()
                return
            vals, surfs = res
            self._put_ram_cache(idx, vals)
            self._put_surf_cache(idx, iso_snap, surfs)
            self._mark_orbital_cached(idx)
            self._finish_orbital_render(idx, vals, surfs, time.perf_counter() - t0, source_tag="已缓存")

        run_in_background(_work, on_done=_done)

    def _finish_orbital_render(self, idx: int, vals: np.ndarray | None, surfs: list,
                               dt: float, *, source_tag: str = ""):
        self._values = vals
        is_fast = any(getattr(s, "_fast_preview", False) for s in (surfs or ()))
        if not is_fast and self.evaluator is not None and idx >= 0:
            need_norm = any(
                not s.is_empty and getattr(s, "_analytic_orb_idx", None) != int(idx)
                for s in (surfs or ())
            )
            if need_norm:
                apply_analytical_normals(surfs, self.evaluator, idx, enabled=True)
        self.canvas.set_surfaces(surfs, fast_preview=is_fast)
        self.lbl_status.hide()

    def _refresh_surface(self, *, interactive: bool = False):
        if self._current < 0 or self._closed:
            return
        idx = self._current
        iso_snap = self._iso
        grid_snap = self.grid
        cached_surfs = self._get_surf_cache(idx, iso_snap)
        if cached_surfs is not None:
            for s in cached_surfs:
                try:
                    setattr(s, "_fast_preview", bool(interactive))
                except Exception:  # noqa: BLE001
                    pass
            t0 = time.perf_counter()
            self._finish_orbital_render(idx, self._values, cached_surfs, time.perf_counter() - t0, source_tag="内存缓存")
            return
        vals = self._values
        if vals is None:
            vals = self._get_ram_cache(idx)
        if vals is None:
            vals = self._disk_cache.get(idx, grid_snap)
            if vals is not None:
                self._put_ram_cache(idx, vals)
        if vals is None:
            self._show_orbital(idx)
            return
        self._values = vals
        self._iso_seq += 1
        iso_seq = self._iso_seq
        eval_seq = self._eval_seq
        eval_snap = self.evaluator
        molden_snap = self.molden

        def _extract():
            surfs = extract_both(vals, grid_snap, iso_snap)
            _prepare_surfaces_background(
                surfs, eval_snap, idx, molden_snap,
                analytic=not interactive, fast_preview=bool(interactive),
            )
            if not interactive:
                self._disk_cache.put_surfaces_async(idx, grid_snap, iso_snap, surfs)
            return surfs

        def _done(surfs, err):
            if (self._closed or err is not None or surfs is None
                    or iso_seq != self._iso_seq or eval_seq != self._eval_seq
                    or idx != self._current):
                return
            if not interactive:
                self._put_surf_cache(idx, iso_snap, surfs)
            self.canvas.set_surfaces(surfs, fast_preview=interactive)
            self.lbl_status.hide()

        run_in_background(_extract, on_done=_done)

    def _grid_label(self) -> str:
        g = self.grid
        return (f"网格 {g.shape[0]}×{g.shape[1]}×{g.shape[2]}"
                f"（{g.step:.3f} Å · {g.size / 1000:.0f}k 点）")


# ---------------------------------------------------------------------------
# 嵌入式分子轨道面板（挂载于主窗口右侧统一标签栏，直接在主 3D 画布渲染轨道）
# ---------------------------------------------------------------------------

class OrbitalPanel(QWidget):
    """可嵌入主窗口右侧标签栏的分子轨道控制面板（默认精度为「中」0.12 Å）。"""

    surfacesReady = Signal(list, object, object, float)
    opacityChanged = Signal(float)
    paletteChanged = Signal(object, object)
    surfaceStyleChanged = Signal(str)
    skeletonPresetChanged = Signal(str)
    atomsVisibilityChanged = Signal(bool)
    exportImageRequested = Signal()
    exportTransparentRequested = Signal()
    progressChanged = Signal(int, str)
    progressFinished = Signal()
    moreToggled = Signal(bool)
    meshQualityRequested = Signal(str)
    projectionFovRequested = Signal(float)
    depthCueRequested = Signal(bool, float)
    studioLightRequested = Signal(dict)
    aoStrengthRequested = Signal(object)
    materialParamsRequested = Signal(dict)
    clipPlaneRequested = Signal(bool, float)
    resetAdvancedRequested = Signal()

    def __init__(self, path: str, molden: Molden | None = None, parent=None):
        super().__init__(parent)
        self.path = str(path)
        self.molden = molden or parse_molden(path)
        self.evaluator = MOEvaluator(self.molden)
        # 默认精度为「中」(0.12 Å)，兼容设置中保存的默认轨道网格精度
        saved_q = str(settings.get("orbital_quality", "medium") or "medium")
        self._quality = saved_q if saved_q in GRID_QUALITY else "medium"
        self.grid = make_grid(self.molden.coords, padding=3.0, quality=self._quality)
        self._cache: OrderedDict[int, np.ndarray] = OrderedDict()
        self._surf_cache: OrderedDict[tuple[int, int], list[Surface]] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._disk_cache = OrbitalDiskCache(self.path)
        self._current = -1
        self._values: np.ndarray | None = None
        self._iso = ISO_DEFAULT
        _init_spec = _classic_style_spec(
            str(settings.get("orbital_classic_preset", "semi_red_blue"))
        )
        _saved_app = settings.get("appearance", {})
        _global_skel = (
            str(_saved_app.get("preset", "motong"))
            if isinstance(_saved_app, dict) and _saved_app.get("preset")
            else "motong"
        )
        self._iso_style_key: str = str(_init_spec["isosurface"])
        self._palette_key: str = str(_init_spec["palette"])
        self._opacity: float = float(_init_spec["opacity"])
        self._surface_style: str = str(_init_spec["style"])
        self._skeleton_preset: str = (
            _global_skel
            if _init_spec["key"] in ("semi_red_blue", "classic_glossy", "cobalt_coral_glass")
            else str(_init_spec["skeleton"])
        )
        self._preset_key: str = _match_classic_preset_key(self._iso_style_key, self._skeleton_preset)
        self._orbitals_shown = True
        self._analytic_normals: bool = True
        self._more_expanded: bool = False
        self._mesh_quality: str = str(settings.get("mesh_quality", "high") or "high")
        self._proj_ortho: bool = False
        self._fov_deg: int = 25
        self._eval_seq = 0
        self._iso_seq = 0
        self._prefetch_gen = 0
        self._closed = False

        from PySide6.QtCore import QTimer
        self._iso_timer = QTimer(self)
        self._iso_timer.setSingleShot(True)
        self._iso_timer.timeout.connect(self._dispatch_iso_refresh)

        self._prog_bridge = _OrbProgressBridge(self)
        self._prog_bridge.updated.connect(self._on_progress)
        self._prog_bridge.prefetched.connect(self._on_prefetched)
        self._prog_bridge.previewReady.connect(self._on_coarse_preview)

        self._build_ui()
        self._populate()

    def activate_initial(self) -> None:
        """首次挂载到画布后同步当前经典 VMD 样式，仅渲染 HOMO 并后台预计算 HOMO-3..LUMO+3（8 条）。"""
        self._initializing_style = True
        try:
            self._emit_active_style()
        finally:
            self._initializing_style = False
        if self._current < 0:
            self._select_initial()
        from PySide6.QtCore import QTimer
        QTimer.singleShot(200, self._start_frontier_prefetch)

    def current_orbital_tag(self) -> str:
        if 0 <= self._current < len(self.molden.orbitals):
            homo = self.molden.homo_index()
            lumo = self.molden.lumo_index()
            if self._current == homo:
                return f"MO{self._current + 1}_HOMO"
            if self._current == lumo:
                return f"MO{self._current + 1}_LUMO"
            return f"MO{self._current + 1}"
        return "MO"

    def set_orbitals_shown(self, shown: bool, *, emit: bool = False) -> None:
        self._orbitals_shown = bool(shown)
        self.cb_show_mo.blockSignals(True)
        self.cb_show_mo.setChecked(self._orbitals_shown)
        self.cb_show_mo.blockSignals(False)
        if emit:
            self._on_show_mo_toggled(self._orbitals_shown)

    def _on_coarse_preview(self, seq: int, idx: int, surfs: object) -> None:
        if self._closed or self.molden is None or seq != self._eval_seq or idx != self._current:
            return
        if self._orbitals_shown:
            pos_col, neg_col = self._palette_colors()
            self.surfacesReady.emit(list(surfs or ()), pos_col, neg_col, self._opacity)

    def stop_background(self) -> None:
        self._closed = True
        self._prefetch_gen += 1
        self._eval_seq += 1
        self._iso_seq += 1
        if getattr(self, "_disk_cache", None) is not None:
            self._disk_cache.cancel_pending()
        if getattr(self, "_iso_timer", None) is not None:
            self._iso_timer.stop()
        with self._cache_lock:
            self._cache.clear()
            self._surf_cache.clear()
        self._values = None
        self.evaluator = None
        self.molden = None
        adv = getattr(self, "advanced_widget", None)
        if adv is not None and adv.parentWidget() is None:
            adv.deleteLater()

    cleanup = stop_background

    def _palette_colors(self):
        _lbl, pos_col, neg_col = ORBITAL_PALETTES.get(self._palette_key, ORBITAL_PALETTES["classic_rb"])
        return pos_col, neg_col

    def _on_progress(self, pct: int, stage: str):
        if self._closed:
            return
        self.progressChanged.emit(pct, stage)

    def _on_prefetched(self, orb_idx: int, done_n: int, total_n: int):
        if self._closed or self.molden is None:
            return
        self._mark_orbital_cached(orb_idx)

    def _mark_orbital_cached(self, orb_idx: int):
        if self._closed or self.molden is None:
            return
        self.levels_widget.mark_cached(orb_idx)

    def _build_ui(self):
        lv = QVBoxLayout(self)
        lv.setContentsMargins(8, 8, 8, 8)
        lv.setSpacing(6)

        # 1. 能级表作为视觉主体（去除冗长文件名/化学式/基函数脚本式文本堆砌）
        self.levels_widget = OrbitalLevelListWidget(self, interactive=True, compact=True)
        self.levels_widget.orbitalSelected.connect(self._on_orbital_selected)
        self.list = self.levels_widget.list_single
        lv.addWidget(self.levels_widget, 1)

        # 2. 紧凑渲染样式卡：预设样式 + 独立等值面 + 独立骨架 + 等值阈值 + 不透明度/精度
        iso_card = QFrame()
        iso_card.setObjectName("isoCard")
        iso_card.setStyleSheet(
            f"QFrame#isoCard {{ background: {SURFACE}; border: 1px solid {BORDER};"
            " border-radius: 8px; }")
        iv = QVBoxLayout(iso_card)
        iv.setContentsMargins(9, 8, 9, 8)
        iv.setSpacing(5)

        from vendor.orcaview.molecule import SKELETON_PRESETS as _SKEL_PRESETS

        prow = QHBoxLayout()
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(6)
        plab = QLabel("预设样式")
        plab.setFixedWidth(48)
        plab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        prow.addWidget(plab)
        self.combo_preset = QComboBox()
        self.combo_preset.setFixedHeight(26)
        self.combo_preset.setIconSize(QSize(24, 14))
        self.combo_preset.setToolTip("一键套用「等值面 + 骨架」整套预设；单独更改下方等值面或骨架时自动切为自定义")
        for spec in CLASSIC_FOUR_STYLES:
            _plbl, pos_c, neg_c = ORBITAL_PALETTES[spec["palette"]]
            self.combo_preset.addItem(_make_style_swatch_icon(pos_c, neg_c), spec["title"], spec["key"])
            self.combo_preset.setItemData(self.combo_preset.count() - 1, spec["tip"], Qt.ToolTipRole)
        self.combo_preset.addItem("自定义", "custom")
        self.combo_preset.setCurrentIndex(max(0, self.combo_preset.findData(self._preset_key)))
        self.combo_preset.currentIndexChanged.connect(self._on_preset_changed)
        prow.addWidget(self.combo_preset, 1)
        iv.addLayout(prow)

        isostyle_row = QHBoxLayout()
        isostyle_row.setContentsMargins(0, 0, 0, 0)
        isostyle_row.setSpacing(6)
        isostyle_lab = QLabel("等值面")
        isostyle_lab.setFixedWidth(48)
        isostyle_lab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        isostyle_row.addWidget(isostyle_lab)
        self.combo_isosurface = QComboBox()
        self.combo_isosurface.setFixedHeight(26)
        self.combo_isosurface.setIconSize(QSize(24, 14))
        self.combo_isosurface.setToolTip("单独切换轨道等值面外观，不影响当前分子骨架")
        for ispec in ISOSURFACE_STYLES:
            _ilbl, pos_c, neg_c = ORBITAL_PALETTES[ispec["palette"]]
            self.combo_isosurface.addItem(_make_style_swatch_icon(pos_c, neg_c), ispec["title"], ispec["key"])
            self.combo_isosurface.setItemData(self.combo_isosurface.count() - 1, ispec["tip"], Qt.ToolTipRole)
        self.combo_isosurface.setCurrentIndex(max(0, self.combo_isosurface.findData(self._iso_style_key)))
        self.combo_isosurface.currentIndexChanged.connect(self._on_isosurface_changed)
        isostyle_row.addWidget(self.combo_isosurface, 1)
        iv.addLayout(isostyle_row)

        skrow = QHBoxLayout()
        skrow.setContentsMargins(0, 0, 0, 0)
        skrow.setSpacing(6)
        sklab = QLabel("骨架")
        sklab.setFixedWidth(48)
        sklab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        skrow.addWidget(sklab)
        self.combo_skeleton = QComboBox()
        self.combo_skeleton.setFixedHeight(26)
        self.combo_skeleton.setIconSize(QSize(26, 14))
        self.combo_skeleton.setToolTip("单独切换分子骨架样式，不影响当前轨道等值面")
        from display.icons import make_skeleton_icon as _make_skel_icon
        for sk_key, sk_spec in _SKEL_PRESETS.items():
            self.combo_skeleton.addItem(_make_skel_icon(sk_key, spec=sk_spec), sk_spec["label"], sk_key)
        self.combo_skeleton.setCurrentIndex(max(0, self.combo_skeleton.findData(self._skeleton_preset)))
        self.combo_skeleton.currentIndexChanged.connect(self._on_skeleton_changed)
        skrow.addWidget(self.combo_skeleton, 1)
        iv.addLayout(skrow)

        iso_row = QHBoxLayout()
        iso_row.setContentsMargins(0, 1, 0, 0)
        iso_row.setSpacing(5)
        lab = QLabel("等值阈值")
        lab.setFixedWidth(48)
        lab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        iso_row.addWidget(lab)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(1, 500)
        self.slider.setValue(int(ISO_DEFAULT * 1000))
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderReleased.connect(self._on_iso_slider_released)
        iso_row.addWidget(self.slider, 1)
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(3)
        self.spin.setSingleStep(0.005)
        self.spin.setRange(ISO_MIN, ISO_MAX)
        self.spin.setValue(ISO_DEFAULT)
        self.spin.setSuffix(" a.u.")
        self.spin.setFixedWidth(92)
        self.spin.setFixedHeight(26)
        self.spin.valueChanged.connect(self._on_iso_changed)
        iso_row.addWidget(self.spin)
        iv.addLayout(iso_row)

        orow = QHBoxLayout()
        orow.setContentsMargins(0, 0, 0, 0)
        orow.setSpacing(5)
        olab = QLabel(tr("不透明"))
        olab.setFixedWidth(48)
        olab.setStyleSheet(f"font-size: 11px; color: {DIM};")
        orow.addWidget(olab)
        self.slider_opacity = QSlider(Qt.Horizontal)
        self.slider_opacity.setRange(20, 100)
        self.slider_opacity.setValue(int(round(self._opacity * 100)))
        self.lbl_opacity = QLabel(f"{self.slider_opacity.value()}%")
        self.lbl_opacity.setFixedWidth(36)
        self.lbl_opacity.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_opacity.setStyleSheet(f"font-size: 10.5px; color: {DIM};")
        self.slider_opacity.valueChanged.connect(self._on_opacity_changed)
        orow.addWidget(self.slider_opacity, 1)
        orow.addWidget(self.lbl_opacity)
        iv.addLayout(orow)
        lv.addWidget(iso_card)

        # 3. 底部两排清晰结构：上排图层开关，最底行左侧「‹ 更多」展开次级侧边栏、右侧「导出图像」
        toggle_row = QHBoxLayout()
        toggle_row.setContentsMargins(2, 0, 2, 0)
        toggle_row.setSpacing(10)
        self.cb_show_mo = QCheckBox(tr("轨道"))
        self.cb_show_mo.setChecked(True)
        self.cb_show_mo.setStyleSheet(f"font-size: 11px; color: {TXT};")
        self.cb_show_mo.toggled.connect(self._on_show_mo_toggled)
        toggle_row.addWidget(self.cb_show_mo)

        self.cb_atoms = QCheckBox(tr("原子"))
        self.cb_atoms.setChecked(True)
        self.cb_atoms.setStyleSheet(f"font-size: 11px; color: {TXT};")
        self.cb_atoms.toggled.connect(self.atomsVisibilityChanged.emit)
        toggle_row.addWidget(self.cb_atoms)

        self.cb_pin = QCheckBox(tr("叠加保留"))
        self.cb_pin.setChecked(False)
        self.cb_pin.setToolTip(tr("切换分析页时保留轨道三维图层，便于叠加对比"))
        self.cb_pin.setStyleSheet(f"font-size: 11px; color: {DIM};")
        toggle_row.addWidget(self.cb_pin)
        toggle_row.addStretch(1)
        lv.addLayout(toggle_row)

        act_row = QHBoxLayout()
        act_row.setContentsMargins(0, 0, 0, 0)
        act_row.setSpacing(6)
        self.btn_more = QPushButton(tr("更多"))
        self.btn_more.setCheckable(True)
        self.btn_more.setFixedHeight(26)
        self.btn_more.setIconSize(QSize(13, 13))
        self.btn_more.setCursor(Qt.PointingHandCursor)
        self.btn_more.setToolTip(tr("向左展开高级渲染设置（精细度、投影、灯光、材质与三维剖面裁剪）"))
        self.btn_more.toggled.connect(self._on_more_btn_toggled)
        self._refresh_more_btn_visual()
        act_row.addWidget(self.btn_more)

        act_row.addStretch(1)
        self.btn_export = QPushButton(tr("导出图像"))
        self.btn_export.setFixedHeight(26)
        self.btn_export.setToolTip(tr("导出高清出版级图像（可在选项中选择格式、分辨率与透明背景）"))
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setStyleSheet(
            f"QPushButton {{ background: {T.ACCENT}; color: {T.SURFACE}; border: 1px solid {T.ACCENT};"
            " border-radius: 5px; padding: 2px 11px; font-size: 11px; font-weight: 600; }"
            f" QPushButton:hover {{ background: {T.ACCENT_HOVER}; }}"
        )
        self.btn_export.clicked.connect(self.exportImageRequested.emit)
        act_row.addWidget(self.btn_export)
        lv.addLayout(act_row)

        # 构建「更多」次级侧边栏内容面板（由主窗口挂载于 RightFlushSubSidebar，combo_quality 迁入此处）
        self.advanced_widget = self._build_advanced_widget()
        self._sync_material_sliders_from_style()

        # 状态提示默认隐藏，仅在后台计算或出错时显示单行提示
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"font-size: 10.5px; color: {DIM};")
        self.lbl_status.hide()
        lv.addWidget(self.lbl_status)

        self.lbl_prefetch = QLabel("")
        self.lbl_prefetch.hide()
        lv.addWidget(self.lbl_prefetch)

    def is_pinned(self) -> bool:
        return bool(self.cb_pin.isChecked())

    def _refresh_more_btn_visual(self) -> None:
        if not hasattr(self, "btn_more"):
            return
        if self._more_expanded:
            self.btn_more.setIcon(draw_line_icon("chevron_right", 13, T.ACCENT_HOVER))
            self.btn_more.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            self.btn_more.setStyleSheet(
                f"QPushButton {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER};"
                f" border: 1px solid {T.ACCENT_RING}; border-radius: 5px;"
                " padding: 2px 9px; font-size: 11px; font-weight: 600; }"
            )
        else:
            self.btn_more.setIcon(draw_line_icon("chevron_left", 13, T.TEXT_2))
            self.btn_more.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.btn_more.setStyleSheet(
                f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT_2};"
                f" border: 1px solid {T.LINE_STRONG}; border-radius: 5px;"
                " padding: 2px 9px; font-size: 11px; }"
                f" QPushButton:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
            )

    def _on_more_btn_toggled(self, checked: bool) -> None:
        self._more_expanded = bool(checked)
        self._refresh_more_btn_visual()
        self.moreToggled.emit(self._more_expanded)

    def set_more_expanded(self, expanded: bool, *, emit: bool = False) -> None:
        flag = bool(expanded)
        if flag == self._more_expanded and self.btn_more.isChecked() == flag:
            return
        self._more_expanded = flag
        self.btn_more.blockSignals(True)
        self.btn_more.setChecked(flag)
        self.btn_more.blockSignals(False)
        self._refresh_more_btn_visual()
        if emit:
            self.moreToggled.emit(flag)

    def _build_advanced_widget(self) -> QWidget:
        from vendor.orcaview.lighting import STUDIO_LIGHT_RIGS

        root = QWidget()
        root.setObjectName("orbitalAdvancedBody")
        root.setStyleSheet(
            f"QWidget#orbitalAdvancedBody {{ background: {T.SURFACE}; }}"
            f"QWidget#orbitalAdvancedBody QLabel {{ background: transparent; border: none; }}"
        )
        lay = QVBoxLayout(root)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(7)

        def _make_sec_title(txt: str) -> QLabel:
            lbl = QLabel(txt)
            lbl.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {T.TEXT}; padding-top: 2px;")
            return lbl

        def _make_divider() -> QFrame:
            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet(f"background: {T.LINE}; border: none;")
            return line

        def _make_lbl(txt: str, width: int = 58) -> QLabel:
            lbl = QLabel(txt)
            lbl.setFixedWidth(width)
            lbl.setStyleSheet(f"font-size: 10.5px; color: {T.TEXT_2};")
            return lbl

        def _make_val_lbl(txt: str, width: int = 36) -> QLabel:
            lbl = QLabel(txt)
            lbl.setFixedWidth(width)
            lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lbl.setStyleSheet(f"font-size: 10px; color: {T.TEXT_MUTED};")
            return lbl

        # ---- 1. 精细程度 ----
        lay.addWidget(_make_sec_title(tr("精细程度")))

        qrow = QHBoxLayout()
        qrow.setContentsMargins(0, 0, 0, 0)
        qrow.setSpacing(6)
        qrow.addWidget(_make_lbl(tr("等值面网格"), 64))
        self.combo_quality = QComboBox()
        self.combo_quality.setFixedHeight(25)
        self.combo_quality.setToolTip(tr("网格物理步长精度：低 0.20 Å / 中 0.12 Å / 高 0.08 Å / 极细 0.055 Å"))
        for text_zh, key in (
            (tr("低 (0.20 Å)"), "low"),
            (tr("中 (0.12 Å)"), "medium"),
            (tr("高 (0.08 Å)"), "high"),
            (tr("极细 (0.055 Å)"), "ultra_high"),
        ):
            self.combo_quality.addItem(text_zh, key)
        self.combo_quality.setCurrentIndex(max(0, self.combo_quality.findData(self._quality)))
        self.combo_quality.currentIndexChanged.connect(self._on_quality_changed)
        qrow.addWidget(self.combo_quality, 1)
        lay.addLayout(qrow)

        mq_row = QHBoxLayout()
        mq_row.setContentsMargins(0, 0, 0, 0)
        mq_row.setSpacing(6)
        mq_row.addWidget(_make_lbl(tr("骨架精度"), 64))
        self.combo_mesh_quality = QComboBox()
        self.combo_mesh_quality.setFixedHeight(25)
        self.combo_mesh_quality.setToolTip(tr("切换分子原子球体与化学键圆柱的多边形细分精度"))
        for text_zh, key in (
            (tr("流畅"), "smooth"),
            (tr("标准"), "balanced"),
            (tr("高清"), "high"),
            (tr("极致"), "ultra"),
        ):
            self.combo_mesh_quality.addItem(text_zh, key)
        self.combo_mesh_quality.setCurrentIndex(
            max(0, self.combo_mesh_quality.findData(self._mesh_quality))
        )
        self.combo_mesh_quality.currentIndexChanged.connect(self._on_mesh_quality_changed)
        mq_row.addWidget(self.combo_mesh_quality, 1)
        lay.addLayout(mq_row)

        self.cb_analytic_normals = QCheckBox(tr("解析平滑法线"))
        self.cb_analytic_normals.setChecked(self._analytic_normals)
        self.cb_analytic_normals.setToolTip(tr("对等值面顶点直接求值精确 GTO 波函数解析梯度 ∇ψ，消除粗网格高光折线感"))
        self.cb_analytic_normals.setStyleSheet(f"font-size: 10.5px; color: {T.TEXT_2};")
        self.cb_analytic_normals.toggled.connect(self._on_analytic_normals_toggled)
        lay.addWidget(self.cb_analytic_normals)

        lay.addWidget(_make_divider())

        # ---- 2. 投影与景深 ----
        lay.addWidget(_make_sec_title(tr("投影与景深")))

        proj_row = QHBoxLayout()
        proj_row.setContentsMargins(0, 0, 0, 0)
        proj_row.setSpacing(4)
        proj_row.addWidget(_make_lbl(tr("投影方式"), 58))
        self.btn_proj_ortho = QPushButton(tr("正交"))
        self.btn_proj_persp = QPushButton(tr("透视"))
        for b in (self.btn_proj_ortho, self.btn_proj_persp):
            b.setCheckable(True)
            b.setFixedHeight(24)
            b.setCursor(Qt.PointingHandCursor)
        self.btn_proj_ortho.clicked.connect(lambda: self._set_projection_mode(ortho=True, emit=True))
        self.btn_proj_persp.clicked.connect(lambda: self._set_projection_mode(ortho=False, emit=True))
        proj_row.addWidget(self.btn_proj_ortho, 1)
        proj_row.addWidget(self.btn_proj_persp, 1)
        lay.addLayout(proj_row)

        fov_row = QHBoxLayout()
        fov_row.setContentsMargins(0, 0, 0, 0)
        fov_row.setSpacing(5)
        fov_row.addWidget(_make_lbl(tr("透视角度"), 58))
        self.slider_fov = QSlider(Qt.Horizontal)
        self.slider_fov.setRange(10, 45)
        self.slider_fov.setValue(self._fov_deg)
        self.lbl_fov = _make_val_lbl(f"{self._fov_deg}°", 34)
        self.slider_fov.valueChanged.connect(self._on_fov_slider_changed)
        fov_row.addWidget(self.slider_fov, 1)
        fov_row.addWidget(self.lbl_fov)
        lay.addLayout(fov_row)
        self._refresh_proj_buttons()

        fog_row = QHBoxLayout()
        fog_row.setContentsMargins(0, 0, 0, 0)
        fog_row.setSpacing(5)
        self.cb_depth_cue = QCheckBox(tr("空间雾化"))
        self.cb_depth_cue.setChecked(False)
        self.cb_depth_cue.setToolTip(tr("自适应分子与轨道包围盒深度雾化，增强前后叶瓣空间纵深层次"))
        self.cb_depth_cue.setStyleSheet(f"font-size: 10.5px; color: {T.TEXT_2};")
        self.cb_depth_cue.setFixedWidth(72)
        self.slider_depth_cue = QSlider(Qt.Horizontal)
        self.slider_depth_cue.setRange(0, 100)
        self.slider_depth_cue.setValue(35)
        self.slider_depth_cue.setEnabled(False)
        self.lbl_depth_cue = _make_val_lbl("35%", 34)
        self.cb_depth_cue.toggled.connect(self._on_depth_cue_changed)
        self.slider_depth_cue.valueChanged.connect(self._on_depth_cue_changed)
        fog_row.addWidget(self.cb_depth_cue)
        fog_row.addWidget(self.slider_depth_cue, 1)
        fog_row.addWidget(self.lbl_depth_cue)
        lay.addLayout(fog_row)

        lay.addWidget(_make_divider())

        # ---- 3. 灯光与遮蔽 ----
        lay.addWidget(_make_sec_title(tr("灯光与遮蔽")))

        rig_row = QHBoxLayout()
        rig_row.setContentsMargins(0, 0, 0, 0)
        rig_row.setSpacing(6)
        rig_row.addWidget(_make_lbl(tr("布光预设"), 58))
        self.combo_light_rig = QComboBox()
        self.combo_light_rig.setFixedHeight(25)
        for text_zh, rkey in (
            (tr("标准柔光"), "standard"),
            (tr("顶刊无影"), "shadowless"),
            (tr("立体侧逆光"), "rim_sculpt"),
            (tr("单主光"), "single_key"),
        ):
            self.combo_light_rig.addItem(text_zh, rkey)
        self.combo_light_rig.currentIndexChanged.connect(self._on_light_rig_changed)
        rig_row.addWidget(self.combo_light_rig, 1)
        lay.addLayout(rig_row)

        pad_row = QHBoxLayout()
        pad_row.setContentsMargins(0, 2, 0, 2)
        pad_row.setSpacing(8)
        pad_col = QVBoxLayout()
        pad_col.setContentsMargins(0, 0, 0, 0)
        pad_col.setSpacing(2)
        std_xy = STUDIO_LIGHT_RIGS["standard"]["key_xy"]
        self.light_pad = LightDirectionPad(size=56, default_xy=std_xy)
        self.light_pad.directionChanged.connect(self._on_light_pad_moved)
        pad_cap = QLabel(tr("主光方向"))
        pad_cap.setAlignment(Qt.AlignCenter)
        pad_cap.setStyleSheet(f"font-size: 9.5px; color: {T.TEXT_MUTED};")
        pad_col.addWidget(self.light_pad, 0, Qt.AlignHCenter)
        pad_col.addWidget(pad_cap)
        pad_row.addLayout(pad_col)

        l_sliders = QVBoxLayout()
        l_sliders.setContentsMargins(0, 0, 0, 0)
        l_sliders.setSpacing(5)

        amb_row = QHBoxLayout()
        amb_row.setContentsMargins(0, 0, 0, 0)
        amb_row.setSpacing(4)
        amb_row.addWidget(_make_lbl(tr("环境光"), 40))
        self.slider_ambient = QSlider(Qt.Horizontal)
        self.slider_ambient.setRange(0, 150)
        self.slider_ambient.setValue(100)
        self.lbl_ambient = _make_val_lbl("100%", 34)
        self.slider_ambient.valueChanged.connect(self._on_light_sliders_changed)
        amb_row.addWidget(self.slider_ambient, 1)
        amb_row.addWidget(self.lbl_ambient)
        l_sliders.addLayout(amb_row)

        sp_row = QHBoxLayout()
        sp_row.setContentsMargins(0, 0, 0, 0)
        sp_row.setSpacing(4)
        sp_row.addWidget(_make_lbl(tr("高光"), 40))
        self.slider_spec_gain = QSlider(Qt.Horizontal)
        self.slider_spec_gain.setRange(0, 150)
        self.slider_spec_gain.setValue(100)
        self.lbl_spec_gain = _make_val_lbl("100%", 34)
        self.slider_spec_gain.valueChanged.connect(self._on_light_sliders_changed)
        sp_row.addWidget(self.slider_spec_gain, 1)
        sp_row.addWidget(self.lbl_spec_gain)
        l_sliders.addLayout(sp_row)

        pad_row.addLayout(l_sliders, 1)
        lay.addLayout(pad_row)

        ao_row = QHBoxLayout()
        ao_row.setContentsMargins(0, 0, 0, 0)
        ao_row.setSpacing(5)
        ao_row.addWidget(_make_lbl(tr("环境遮蔽"), 58))
        self.slider_ao = QSlider(Qt.Horizontal)
        self.slider_ao.setRange(0, 100)
        self.slider_ao.setValue(24)
        self.lbl_ao = _make_val_lbl("24%", 34)
        self.slider_ao.valueChanged.connect(self._on_ao_slider_changed)
        ao_row.addWidget(self.slider_ao, 1)
        ao_row.addWidget(self.lbl_ao)
        lay.addLayout(ao_row)

        lay.addWidget(_make_divider())

        # ---- 4. 材质与剖面 ----
        lay.addWidget(_make_sec_title(tr("材质与剖面")))

        sh_row = QHBoxLayout()
        sh_row.setContentsMargins(0, 0, 0, 0)
        sh_row.setSpacing(5)
        sh_row.addWidget(_make_lbl(tr("光泽锐度"), 58))
        self.slider_shininess = QSlider(Qt.Horizontal)
        self.slider_shininess.setRange(8, 140)
        self.slider_shininess.setValue(98)
        self.lbl_shininess = _make_val_lbl("98", 34)
        self.slider_shininess.valueChanged.connect(self._on_material_sliders_changed)
        sh_row.addWidget(self.slider_shininess, 1)
        sh_row.addWidget(self.lbl_shininess)
        lay.addLayout(sh_row)

        tm_row = QHBoxLayout()
        tm_row.setContentsMargins(0, 0, 0, 0)
        tm_row.setSpacing(5)
        tm_row.addWidget(_make_lbl(tr("边缘通透感"), 58))
        self.slider_transmode = QSlider(Qt.Horizontal)
        self.slider_transmode.setRange(0, 100)
        self.slider_transmode.setValue(22)
        self.lbl_transmode = _make_val_lbl("22%", 34)
        self.slider_transmode.valueChanged.connect(self._on_material_sliders_changed)
        tm_row.addWidget(self.slider_transmode, 1)
        tm_row.addWidget(self.lbl_transmode)
        lay.addLayout(tm_row)

        ol_row = QHBoxLayout()
        ol_row.setContentsMargins(0, 0, 0, 0)
        ol_row.setSpacing(5)
        ol_row.addWidget(_make_lbl(tr("轮廓描边"), 58))
        self.slider_outline = QSlider(Qt.Horizontal)
        self.slider_outline.setRange(0, 100)
        self.slider_outline.setValue(12)
        self.lbl_outline = _make_val_lbl("12%", 34)
        self.slider_outline.valueChanged.connect(self._on_material_sliders_changed)
        ol_row.addWidget(self.slider_outline, 1)
        ol_row.addWidget(self.lbl_outline)
        lay.addLayout(ol_row)

        clip_row = QHBoxLayout()
        clip_row.setContentsMargins(0, 0, 0, 0)
        clip_row.setSpacing(5)
        self.cb_clip_plane = QCheckBox(tr("剖面裁剪"))
        self.cb_clip_plane.setChecked(False)
        self.cb_clip_plane.setToolTip(tr("沿视线平面切开外层轨道壳，观察 2s/3s/3d 内层径向节面"))
        self.cb_clip_plane.setStyleSheet(f"font-size: 10.5px; color: {T.TEXT_2};")
        self.cb_clip_plane.setFixedWidth(72)
        self.slider_clip_plane = QSlider(Qt.Horizontal)
        self.slider_clip_plane.setRange(-100, 100)
        self.slider_clip_plane.setValue(0)
        self.slider_clip_plane.setEnabled(False)
        self.lbl_clip_plane = _make_val_lbl("0%", 34)
        self.cb_clip_plane.toggled.connect(self._on_clip_plane_changed)
        self.slider_clip_plane.valueChanged.connect(self._on_clip_plane_changed)
        clip_row.addWidget(self.cb_clip_plane)
        clip_row.addWidget(self.slider_clip_plane, 1)
        clip_row.addWidget(self.lbl_clip_plane)
        lay.addLayout(clip_row)

        self.btn_reset_render = QPushButton(tr("恢复默认渲染"))
        self.btn_reset_render.setFixedHeight(26)
        self.btn_reset_render.setCursor(Qt.PointingHandCursor)
        self.btn_reset_render.setStyleSheet(
            f"QPushButton {{ background: {T.SURFACE_ALT}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE_STRONG}; border-radius: 5px; font-size: 11px; }}"
            f" QPushButton:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
        )
        self.btn_reset_render.clicked.connect(self._on_reset_advanced_clicked)
        lay.addWidget(self.btn_reset_render)
        lay.addStretch(1)
        return root

    def _refresh_proj_buttons(self) -> None:
        if not hasattr(self, "btn_proj_ortho"):
            return
        act_css = (
            f"QPushButton {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER};"
            f" border: 1px solid {T.ACCENT_RING}; border-radius: 5px; font-size: 10.5px; font-weight: 600; }}"
        )
        idle_css = (
            f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE_STRONG}; border-radius: 5px; font-size: 10.5px; }}"
            f" QPushButton:hover {{ background: {T.HOVER}; }}"
        )
        self.btn_proj_ortho.blockSignals(True)
        self.btn_proj_persp.blockSignals(True)
        self.btn_proj_ortho.setChecked(self._proj_ortho)
        self.btn_proj_persp.setChecked(not self._proj_ortho)
        self.btn_proj_ortho.setStyleSheet(act_css if self._proj_ortho else idle_css)
        self.btn_proj_persp.setStyleSheet(idle_css if self._proj_ortho else act_css)
        self.btn_proj_ortho.blockSignals(False)
        self.btn_proj_persp.blockSignals(False)
        if hasattr(self, "slider_fov"):
            self.slider_fov.setEnabled(not self._proj_ortho)

    def _set_projection_mode(self, *, ortho: bool, emit: bool = True) -> None:
        self._proj_ortho = bool(ortho)
        self._refresh_proj_buttons()
        if emit:
            self.projectionFovRequested.emit(0.0 if self._proj_ortho else float(self._fov_deg))

    def _on_fov_slider_changed(self, val: int) -> None:
        self._fov_deg = int(val)
        self.lbl_fov.setText(f"{self._fov_deg}°")
        if not self._proj_ortho:
            self.projectionFovRequested.emit(float(self._fov_deg))

    def _on_mesh_quality_changed(self, idx: int) -> None:
        key = str(self.combo_mesh_quality.itemData(idx) or "")
        if key and key != self._mesh_quality:
            self._mesh_quality = key
            self.meshQualityRequested.emit(key)

    def _on_analytic_normals_toggled(self, checked: bool) -> None:
        self._analytic_normals = bool(checked)
        if self._current >= 0 and self._orbitals_shown and not self._closed:
            surfs = self._get_surf_cache(self._current, self._iso)
            if surfs is not None and self.evaluator is not None:
                apply_analytical_normals(surfs, self.evaluator, self._current, enabled=self._analytic_normals)
                pos_col, neg_col = self._palette_colors()
                self.surfacesReady.emit(surfs, pos_col, neg_col, self._opacity)

    def _on_depth_cue_changed(self, *_args) -> None:
        on = bool(self.cb_depth_cue.isChecked())
        val = int(self.slider_depth_cue.value())
        self.slider_depth_cue.setEnabled(on)
        self.lbl_depth_cue.setText(f"{val}%")
        self.depthCueRequested.emit(on, val / 100.0)

    def _on_light_rig_changed(self, idx: int) -> None:
        from vendor.orcaview.lighting import STUDIO_LIGHT_RIGS
        rkey = str(self.combo_light_rig.itemData(idx) or "standard")
        spec = STUDIO_LIGHT_RIGS.get(rkey, STUDIO_LIGHT_RIGS["standard"])
        kx, ky = spec["key_xy"]
        amb_pct = int(round(float(spec["ambient_scale"]) * 100))
        sp_pct = int(round(float(spec["spec_gain"]) * 100))
        self.light_pad.set_default_xy(kx, ky)
        self.light_pad.set_direction_xy(kx, ky, emit=False)
        self.slider_ambient.blockSignals(True)
        self.slider_ambient.setValue(amb_pct)
        self.lbl_ambient.setText(f"{amb_pct}%")
        self.slider_ambient.blockSignals(False)
        self.slider_spec_gain.blockSignals(True)
        self.slider_spec_gain.setValue(sp_pct)
        self.lbl_spec_gain.setText(f"{sp_pct}%")
        self.slider_spec_gain.blockSignals(False)
        self.studioLightRequested.emit({
            "rig": rkey,
            "key_xy": (kx, ky),
            "ambient_scale": amb_pct / 100.0,
            "spec_gain": sp_pct / 100.0,
        })

    def _on_light_pad_moved(self, kx: float, ky: float) -> None:
        rkey = str(self.combo_light_rig.currentData() or "standard")
        self.studioLightRequested.emit({
            "rig": rkey,
            "key_xy": (float(kx), float(ky)),
            "ambient_scale": self.slider_ambient.value() / 100.0,
            "spec_gain": self.slider_spec_gain.value() / 100.0,
        })

    def _on_light_sliders_changed(self, *_args) -> None:
        amb_v = int(self.slider_ambient.value())
        sp_v = int(self.slider_spec_gain.value())
        self.lbl_ambient.setText(f"{amb_v}%")
        self.lbl_spec_gain.setText(f"{sp_v}%")
        self.studioLightRequested.emit({
            "rig": None,
            "key_xy": self.light_pad.direction_xy(),
            "ambient_scale": amb_v / 100.0,
            "spec_gain": sp_v / 100.0,
        })

    def _on_ao_slider_changed(self, val: int) -> None:
        self.lbl_ao.setText(f"{int(val)}%")
        self.aoStrengthRequested.emit(float(val) / 100.0)

    def _on_material_sliders_changed(self, *_args) -> None:
        sh = int(self.slider_shininess.value())
        tm = int(self.slider_transmode.value())
        ol = int(self.slider_outline.value())
        self.lbl_shininess.setText(str(sh))
        self.lbl_transmode.setText(f"{tm}%")
        self.lbl_outline.setText(f"{ol}%")
        self.materialParamsRequested.emit({
            "shininess": float(sh),
            "transmode": float(tm) / 100.0,
            "outline": float(ol) / 100.0,
        })

    def _on_clip_plane_changed(self, *_args) -> None:
        on = bool(self.cb_clip_plane.isChecked())
        val = int(self.slider_clip_plane.value())
        self.slider_clip_plane.setEnabled(on)
        self.lbl_clip_plane.setText(f"{val:+d}%" if val != 0 else "0%")
        self.clipPlaneRequested.emit(on, float(val))

    def _sync_material_sliders_from_style(self) -> None:
        if not hasattr(self, "slider_shininess"):
            return
        from vendor.orcaview.lighting import SURFACE_STYLE_PRESETS
        is_wire = (self._surface_style == "wireframe")
        cfg = SURFACE_STYLE_PRESETS.get(self._surface_style, SURFACE_STYLE_PRESETS["vmd_semi_rb"])
        sh = int(round(float(cfg.get("shininess", 98.0))))
        tm = int(round(float(cfg.get("transmode", 0.22)) * 100))
        ol = int(round(float(cfg.get("outline", 0.12)) * 100))
        ao = int(round(float(cfg.get("ao_strength", 0.24)) * 100))
        for sld, lbl, val, fmt in (
            (self.slider_shininess, self.lbl_shininess, sh, str(sh)),
            (self.slider_transmode, self.lbl_transmode, tm, f"{tm}%"),
            (self.slider_outline, self.lbl_outline, ol, f"{ol}%"),
            (self.slider_ao, self.lbl_ao, ao, f"{ao}%"),
        ):
            sld.blockSignals(True)
            sld.setValue(max(sld.minimum(), min(sld.maximum(), val)))
            lbl.setText(fmt)
            sld.blockSignals(False)
            sld.setEnabled(not is_wire)

    def _on_reset_advanced_clicked(self) -> None:
        from vendor.orcaview.lighting import STUDIO_LIGHT_RIGS
        if not self._analytic_normals:
            self.cb_analytic_normals.setChecked(True)
        self._fov_deg = 25
        self.slider_fov.blockSignals(True)
        self.slider_fov.setValue(25)
        self.lbl_fov.setText("25°")
        self.slider_fov.blockSignals(False)
        self._set_projection_mode(ortho=False, emit=False)

        self.cb_depth_cue.blockSignals(True)
        self.slider_depth_cue.blockSignals(True)
        self.cb_depth_cue.setChecked(False)
        self.slider_depth_cue.setValue(35)
        self.slider_depth_cue.setEnabled(False)
        self.lbl_depth_cue.setText("35%")
        self.cb_depth_cue.blockSignals(False)
        self.slider_depth_cue.blockSignals(False)

        std = STUDIO_LIGHT_RIGS["standard"]
        self.combo_light_rig.blockSignals(True)
        self.combo_light_rig.setCurrentIndex(max(0, self.combo_light_rig.findData("standard")))
        self.combo_light_rig.blockSignals(False)
        self.light_pad.set_default_xy(*std["key_xy"])
        self.light_pad.set_direction_xy(*std["key_xy"], emit=False)
        self.slider_ambient.blockSignals(True)
        self.slider_ambient.setValue(100)
        self.lbl_ambient.setText("100%")
        self.slider_ambient.blockSignals(False)
        self.slider_spec_gain.blockSignals(True)
        self.slider_spec_gain.setValue(100)
        self.lbl_spec_gain.setText("100%")
        self.slider_spec_gain.blockSignals(False)

        self.cb_clip_plane.blockSignals(True)
        self.slider_clip_plane.blockSignals(True)
        self.cb_clip_plane.setChecked(False)
        self.slider_clip_plane.setValue(0)
        self.slider_clip_plane.setEnabled(False)
        self.lbl_clip_plane.setText("0%")
        self.cb_clip_plane.blockSignals(False)
        self.slider_clip_plane.blockSignals(False)

        self._sync_material_sliders_from_style()
        self.resetAdvancedRequested.emit()

    def sync_from_canvas(self, canvas, *, mesh_quality: str | None = None) -> None:
        """首次挂载到主窗口画布时静默对齐画布当前投影 FOV 与骨架精度。"""
        if mesh_quality and hasattr(self, "combo_mesh_quality"):
            idx_mq = self.combo_mesh_quality.findData(str(mesh_quality))
            if idx_mq >= 0:
                self._mesh_quality = str(mesh_quality)
                self.combo_mesh_quality.blockSignals(True)
                self.combo_mesh_quality.setCurrentIndex(idx_mq)
                self.combo_mesh_quality.blockSignals(False)
        if canvas is not None and hasattr(canvas, "get_projection_fov"):
            fov = float(canvas.get_projection_fov())
            self._proj_ortho = (fov <= 0.5)
            if not self._proj_ortho:
                self._fov_deg = int(round(max(10.0, min(45.0, fov))))
                self.slider_fov.blockSignals(True)
                self.slider_fov.setValue(self._fov_deg)
                self.lbl_fov.setText(f"{self._fov_deg}°")
                self.slider_fov.blockSignals(False)
            self._refresh_proj_buttons()

    def _populate(self):
        entries = _molden_to_entries(self.molden, self._disk_cache, self.grid)
        self.levels_widget.set_entries(entries)

    def _select_initial(self):
        idx = self.molden.homo_index()
        if idx is None:
            idx = 0
        self.levels_widget.select_orbital(idx, emit=True)

    def _on_orbital_selected(self, idx: int):
        if idx == self._current and self._orbitals_shown:
            return
        self._current = idx
        if not self._orbitals_shown:
            self.set_orbitals_shown(True, emit=False)
        self._show_orbital(idx)

    def _on_show_mo_toggled(self, checked: bool):
        self._orbitals_shown = bool(checked)
        pos_col, neg_col = self._palette_colors()
        if not self._orbitals_shown:
            self.surfacesReady.emit([], pos_col, neg_col, self._opacity)
            return
        if self._current >= 0:
            self._show_orbital(self._current)

    def _emit_active_style(self) -> None:
        if self._skeleton_preset:
            self.skeletonPresetChanged.emit(self._skeleton_preset)
        self.surfaceStyleChanged.emit(self._surface_style)
        pos_col, neg_col = self._palette_colors()
        self.paletteChanged.emit(pos_col, neg_col)
        self.opacityChanged.emit(self._opacity)

    def _sync_preset_combo_from_parts(self) -> None:
        matched = _match_classic_preset_key(self._iso_style_key, self._skeleton_preset)
        self._preset_key = matched
        idx_p = self.combo_preset.findData(matched)
        if idx_p >= 0:
            self.combo_preset.blockSignals(True)
            self.combo_preset.setCurrentIndex(idx_p)
            self.combo_preset.blockSignals(False)

    def _on_preset_changed(self, _idx: int) -> None:
        key = str(self.combo_preset.currentData() or "")
        if key and key != "custom":
            self.apply_classic_style(key)

    def _on_isosurface_changed(self, _idx: int) -> None:
        iso_key = str(self.combo_isosurface.currentData() or "")
        if not iso_key:
            return
        spec = _isosurface_style_spec(iso_key)
        self._iso_style_key = str(spec["key"])
        self._surface_style = str(spec["style"])
        self._palette_key = str(spec["palette"])
        self._opacity = max(0.15, min(1.0, float(spec["opacity"])))
        self.slider_opacity.blockSignals(True)
        self.slider_opacity.setValue(int(round(self._opacity * 100)))
        self.lbl_opacity.setText(f"{self.slider_opacity.value()}%")
        self.slider_opacity.blockSignals(False)
        self._sync_preset_combo_from_parts()
        self._sync_material_sliders_from_style()
        self.surfaceStyleChanged.emit(self._surface_style)
        pos_col, neg_col = self._palette_colors()
        self.paletteChanged.emit(pos_col, neg_col)
        self.opacityChanged.emit(self._opacity)

    def _on_skeleton_changed(self, _idx: int) -> None:
        key = str(self.combo_skeleton.currentData() or "")
        if not key:
            return
        self._skeleton_preset = key
        self._sync_preset_combo_from_parts()
        self.skeletonPresetChanged.emit(key)

    def sync_skeleton_preset(self, preset_key: str) -> None:
        """外部（系统设置 / 显示设置 / 右键菜单）切换骨架样式后静默同步面板下拉框，避免信号回环。"""
        if not preset_key or preset_key == self._skeleton_preset:
            return
        idx_sk = self.combo_skeleton.findData(preset_key)
        if idx_sk < 0:
            return
        self._skeleton_preset = str(preset_key)
        self.combo_skeleton.blockSignals(True)
        self.combo_skeleton.setCurrentIndex(idx_sk)
        self.combo_skeleton.blockSignals(False)
        self._sync_preset_combo_from_parts()

    def apply_classic_style(self, key: str) -> None:
        """应用整套预设样式（同步联动等值面、骨架与不透明度；下方等值面与骨架仍可独立更改）。"""
        spec = _classic_style_spec(key)
        self._preset_key = str(spec["key"])
        self._iso_style_key = str(spec["isosurface"])
        self._skeleton_preset = str(spec["skeleton"])
        self._surface_style = str(spec["style"])
        self._palette_key = str(spec["palette"])
        self._opacity = max(0.15, min(1.0, float(spec["opacity"])))

        idx_p = self.combo_preset.findData(self._preset_key)
        if idx_p >= 0:
            self.combo_preset.blockSignals(True)
            self.combo_preset.setCurrentIndex(idx_p)
            self.combo_preset.blockSignals(False)
        idx_iso = self.combo_isosurface.findData(self._iso_style_key)
        if idx_iso >= 0:
            self.combo_isosurface.blockSignals(True)
            self.combo_isosurface.setCurrentIndex(idx_iso)
            self.combo_isosurface.blockSignals(False)
        idx_sk = self.combo_skeleton.findData(self._skeleton_preset)
        if idx_sk >= 0:
            self.combo_skeleton.blockSignals(True)
            self.combo_skeleton.setCurrentIndex(idx_sk)
            self.combo_skeleton.blockSignals(False)
        self.slider_opacity.blockSignals(True)
        self.slider_opacity.setValue(int(round(self._opacity * 100)))
        self.lbl_opacity.setText(f"{self.slider_opacity.value()}%")
        self.slider_opacity.blockSignals(False)
        self._sync_material_sliders_from_style()
        self._emit_active_style()

    def _on_opacity_changed(self, val: int):
        self.lbl_opacity.setText(f"{val}%")
        self._opacity = max(0.15, min(1.0, val / 100.0))
        self.opacityChanged.emit(self._opacity)

    def _on_slider(self, value: int):
        iso = value / 1000.0
        if abs(iso - self.spin.value()) < 1e-9:
            return
        self.spin.blockSignals(True)
        self.spin.setValue(iso)
        self.spin.blockSignals(False)
        self._iso = iso
        if self.slider.isSliderDown():
            self._iso_timer.start(16)
        else:
            self._refresh_surface(interactive=False)

    def _on_iso_slider_released(self):
        self._iso_timer.stop()
        self._refresh_surface(interactive=False)

    def _dispatch_iso_refresh(self):
        self._refresh_surface(interactive=bool(self.slider.isSliderDown()))

    def _on_iso_changed(self, value: float):
        self._iso = float(value)
        self.slider.blockSignals(True)
        self.slider.setValue(max(1, int(round(value * 1000))))
        self.slider.blockSignals(False)
        self._iso_timer.stop()
        self._refresh_surface(interactive=False)

    def _on_quality_changed(self, idx: int):
        key = self.combo_quality.itemData(idx)
        if not key or key == self._quality:
            return
        self._quality = str(key)
        self.lbl_status.setText(f"正在重建网格（{self.combo_quality.currentText()}）…")
        self.lbl_status.show()
        self.grid = make_grid(self.molden.coords, padding=3.0, quality=self._quality)
        with self._cache_lock:
            self._cache.clear()
            self._surf_cache.clear()
        self._populate()
        if self._current >= 0:
            self.levels_widget.select_orbital(self._current, emit=False)
            if self._orbitals_shown:
                self._show_orbital(self._current)
        self._start_frontier_prefetch()

    @staticmethod
    def _iso_key(iso: float) -> int:
        return int(round(float(iso) * 10000.0))

    def _put_ram_cache(self, idx: int, vals: np.ndarray):
        """仅常驻 ≤2 条（且总计 ≤48 MB）原始体数据网格，避免大分子撑爆内存。"""
        with self._cache_lock:
            self._cache[idx] = vals
            self._cache.move_to_end(idx)
            max_bytes = 48 * 1024 * 1024
            while len(self._cache) > 2 or (
                len(self._cache) > 1
                and sum(a.nbytes for a in self._cache.values()) > max_bytes
            ):
                self._cache.popitem(last=False)

    def _put_surf_cache(self, idx: int, iso: float, surfs: list[Surface]) -> None:
        key = (idx, self._iso_key(iso))
        with self._cache_lock:
            self._surf_cache[key] = surfs
            self._surf_cache.move_to_end(key)
            while len(self._surf_cache) > 16:
                self._surf_cache.popitem(last=False)

    def _get_surf_cache(self, idx: int, iso: float) -> list[Surface] | None:
        key = (idx, self._iso_key(iso))
        with self._cache_lock:
            surfs = self._surf_cache.get(key)
            if surfs is not None:
                self._surf_cache.move_to_end(key)
            return surfs

    def _get_ram_cache(self, idx: int, *, touch: bool = False) -> np.ndarray | None:
        with self._cache_lock:
            vals = self._cache.get(idx)
            if touch and vals is not None:
                self._cache.move_to_end(idx)
            return vals

    def _start_frontier_prefetch(self):
        """初次打开仅预计算 HOMO-3 至 LUMO+3 共 8 条前线轨道，其余轨道点击时按需渲染。"""
        if self._closed or self.molden is None or self.evaluator is None:
            return
        targets = frontier_prefetch_targets(self.molden, below=3, above=3, max_count=8)
        if not targets:
            return
        self._prefetch_gen += 1
        gen = self._prefetch_gen
        grid_snap = self.grid
        iso_snap = self._iso
        eval_snap = self.evaluator
        run_in_background(
            lambda: _prefetch_frontier_worker(self, gen, targets, grid_snap, iso_snap, eval_snap)
        )

    def _show_orbital(self, idx: int):
        iso_snap = self._iso
        grid_snap = self.grid

        cached_surfs = self._get_surf_cache(idx, iso_snap)
        if cached_surfs is not None:
            t0 = time.perf_counter()
            vals = self._get_ram_cache(idx)
            self._finish_orbital_render(idx, vals, cached_surfs, time.perf_counter() - t0, source_tag="内存缓存")
            return

        t0 = time.perf_counter()
        disk_surfs = self._disk_cache.get_surfaces(idx, grid_snap, iso_snap)
        if disk_surfs is not None:
            self._put_surf_cache(idx, iso_snap, disk_surfs)
            self._mark_orbital_cached(idx)
            vals = self._get_ram_cache(idx)
            self._finish_orbital_render(idx, vals, disk_surfs, time.perf_counter() - t0, source_tag="磁盘缓存")
            return

        cached_vals = self._get_ram_cache(idx)
        if cached_vals is None:
            cached_vals = self._disk_cache.get(idx, grid_snap)
            if cached_vals is not None:
                self._put_ram_cache(idx, cached_vals)

        self._eval_seq += 1
        seq = self._eval_seq
        t0 = time.perf_counter()

        eval_snap = self.evaluator
        molden_snap = self.molden
        analytic_snap = bool(self._analytic_normals)

        if cached_vals is not None:
            self.lbl_status.setText(f"正在提取轨道 {idx + 1} 等值面…")
            self.lbl_status.show()

            def _extract_only():
                surfs = extract_both(cached_vals, grid_snap, iso_snap)
                _prepare_surfaces_background(
                    surfs, eval_snap, idx, molden_snap, analytic=analytic_snap,
                )
                self._disk_cache.put_surfaces_async(idx, grid_snap, iso_snap, surfs)
                return cached_vals, surfs

            def _extract_done(res, err):
                if self._closed or self.molden is None or seq != self._eval_seq or err is not None or res is None:
                    return
                vals, surfs = res
                self._put_surf_cache(idx, iso_snap, surfs)
                self._mark_orbital_cached(idx)
                self._finish_orbital_render(idx, vals, surfs, time.perf_counter() - t0, source_tag="磁盘缓存")

            run_in_background(_extract_only, on_done=_extract_done)
            return

        self.lbl_status.setText(f"正在计算轨道 {idx + 1} …")
        self.lbl_status.show()
        self._on_progress(5, f"准备计算轨道 {idx + 1}（物理步长 {grid_snap.step:.3f} Å）")

        def _work():
            if eval_snap is None:
                return None
            if grid_snap.size >= 1_200_000 and molden_snap is not None and not self._closed and seq == self._eval_seq:
                try:
                    coarse_step = max(0.26, float(grid_snap.step) * 2.2)
                    coarse_grid = make_grid(molden_snap.coords, padding=3.0, step=coarse_step, max_points=1_200_000)
                    c_vals = eval_snap.values_on_grid(idx, coarse_grid)
                    if not self._closed and seq == self._eval_seq:
                        c_surfs = extract_both(c_vals, coarse_grid, iso_snap)
                        _prepare_surfaces_background(
                            c_surfs, eval_snap, idx, molden_snap, analytic=False, fast_preview=True,
                        )
                        self._prog_bridge.previewReady.emit(seq, idx, c_surfs)
                except Exception:  # noqa: BLE001
                    pass
            if self._closed or seq != self._eval_seq:
                return None
            vals = eval_snap.values_on_grid(
                idx, grid_snap,
                progress=lambda pct, st: self._prog_bridge.updated.emit(min(88, pct), st),
            )
            if self._closed or seq != self._eval_seq:
                return None
            self._prog_bridge.updated.emit(92, "正在提取正负相位等值面…")
            surfs = extract_both(vals, grid_snap, iso_snap)
            _prepare_surfaces_background(
                surfs, eval_snap, idx, molden_snap, analytic=analytic_snap,
            )
            self._disk_cache.put_surfaces_async(idx, grid_snap, iso_snap, surfs)
            self._disk_cache.put_async(idx, grid_snap, vals)
            return vals, surfs

        def _done(res, err):
            if self._closed or self.molden is None or seq != self._eval_seq:
                return
            self.progressFinished.emit()
            if err is not None or res is None:
                self.lbl_status.setText(f"轨道计算失败：{err}")
                self.lbl_status.show()
                return
            vals, surfs = res
            self._put_ram_cache(idx, vals)
            self._put_surf_cache(idx, iso_snap, surfs)
            self._mark_orbital_cached(idx)
            self._finish_orbital_render(idx, vals, surfs, time.perf_counter() - t0, source_tag="已缓存")

        run_in_background(_work, on_done=_done)

    def _finish_orbital_render(self, idx: int, vals: np.ndarray | None, surfs: list,
                               dt: float, *, source_tag: str = ""):
        self._values = vals
        is_fast = any(getattr(s, "_fast_preview", False) for s in (surfs or ()))
        if not is_fast and self.evaluator is not None and idx >= 0:
            need_norm = any(
                not s.is_empty
                and (
                    not self._analytic_normals
                    or getattr(s, "_analytic_orb_idx", None) != int(idx)
                )
                for s in (surfs or ())
            )
            if need_norm:
                apply_analytical_normals(surfs, self.evaluator, idx, enabled=self._analytic_normals)
        pos_col, neg_col = self._palette_colors()
        if self._orbitals_shown:
            self.surfacesReady.emit(surfs, pos_col, neg_col, self._opacity)
        self.lbl_status.hide()

    def _refresh_surface(self, *, interactive: bool = False):
        if self._current < 0 or not self._orbitals_shown or self._closed:
            return
        idx = self._current
        iso_snap = self._iso
        grid_snap = self.grid
        cached_surfs = self._get_surf_cache(idx, iso_snap)
        if cached_surfs is not None:
            for s in cached_surfs:
                try:
                    setattr(s, "_fast_preview", bool(interactive))
                except Exception:  # noqa: BLE001
                    pass
            t0 = time.perf_counter()
            self._finish_orbital_render(idx, self._values, cached_surfs, time.perf_counter() - t0, source_tag="内存缓存")
            return
        vals = self._values
        if vals is None:
            vals = self._get_ram_cache(idx)
        if vals is None:
            vals = self._disk_cache.get(idx, grid_snap)
            if vals is not None:
                self._put_ram_cache(idx, vals)
        if vals is None:
            self._show_orbital(idx)
            return
        self._values = vals
        self._iso_seq += 1
        iso_seq = self._iso_seq
        eval_seq = self._eval_seq
        eval_snap = self.evaluator
        molden_snap = self.molden
        analytic_snap = bool(self._analytic_normals)
        t0 = time.perf_counter()

        def _extract():
            surfs = extract_both(vals, grid_snap, iso_snap)
            _prepare_surfaces_background(
                surfs, eval_snap, idx, molden_snap,
                analytic=(analytic_snap and not interactive),
                fast_preview=bool(interactive),
            )
            if not interactive:
                self._disk_cache.put_surfaces_async(idx, grid_snap, iso_snap, surfs)
            return surfs

        def _done(surfs, err):
            if (self._closed or not self._orbitals_shown or err is not None or surfs is None
                    or iso_seq != self._iso_seq or eval_seq != self._eval_seq
                    or idx != self._current):
                return
            if not interactive:
                self._put_surf_cache(idx, iso_snap, surfs)
            self._finish_orbital_render(idx, vals, surfs, time.perf_counter() - t0)

        run_in_background(_extract, on_done=_done)

    def _grid_label(self) -> str:
        g = self.grid
        return (f"网格 {g.shape[0]}×{g.shape[1]}×{g.shape[2]}"
                f"（{g.step:.3f} Å · {g.size / 1000:.0f}k 点）")


class OrbitalOutBridgePanel(QWidget):
    """用于 .out 文档右侧「分子轨道」标签页：展示 ORBITAL ENERGIES 能级与 HOMO-LUMO 能隙，
    并一键从同目录 .molden / .gbw（自动调用 orca_2mkl）或外部文件加载原位三维分子轨道。
    """

    loadMoldenRequested = Signal(str)
    convertGbwRequested = Signal(str)
    pickExternalRequested = Signal()

    def __init__(
        self,
        orbital_energies: list[dict] | None = None,
        *,
        molden_path: str | None = None,
        gbw_path: str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._orbitals = list(orbital_energies or [])
        self._molden_path = molden_path or ""
        self._gbw_path = gbw_path or ""
        self._auto_triggered = False

        import os
        lv = QVBoxLayout(self)
        lv.setContentsMargins(10, 10, 10, 10)
        lv.setSpacing(8)

        has_companion = bool(
            (self._molden_path and os.path.isfile(self._molden_path))
            or (self._gbw_path and os.path.isfile(self._gbw_path))
        )
        _PRIMARY_BLUE_BTN_QSS = (
            "QPushButton {"
            " background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3B82F6, stop:1 #2563EB);"
            " color: #FFFFFF; border: 1px solid #1D4ED8; border-radius: 7px;"
            " padding: 7px 14px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover {"
            " background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2563EB, stop:1 #1D4ED8);"
            " border-color: #1E40AF; }"
            "QPushButton:pressed { background: #1E40AF; border-color: #1E3A8A; }"
        )

        # 操作按钮区（按行为活化能极小化排序：优先同名 .molden / .gbw，缺失时以醒目蓝按钮引导外部导入）
        if self._molden_path and os.path.isfile(self._molden_path):
            btn_main = QPushButton(f"显示三维分子轨道（{os.path.basename(self._molden_path)}）")
            btn_main.setCursor(Qt.PointingHandCursor)
            btn_main.setStyleSheet(_PRIMARY_BLUE_BTN_QSS)
            btn_main.clicked.connect(lambda: self.loadMoldenRequested.emit(self._molden_path))
            lv.addWidget(btn_main)
        elif self._gbw_path and os.path.isfile(self._gbw_path):
            btn_main = QPushButton(f"从 {os.path.basename(self._gbw_path)} 生成并显示三维轨道")
            btn_main.setCursor(Qt.PointingHandCursor)
            btn_main.setStyleSheet(_PRIMARY_BLUE_BTN_QSS)
            btn_main.clicked.connect(lambda: self.convertGbwRequested.emit(self._gbw_path))
            lv.addWidget(btn_main)

        self.btn_pick = QPushButton("加载外部 .molden / .gbw 文件…")
        self.btn_pick.setCursor(Qt.PointingHandCursor)
        if not has_companion:
            self.btn_pick.setFixedHeight(34)
            self.btn_pick.setStyleSheet(_PRIMARY_BLUE_BTN_QSS)
        self.btn_pick.clicked.connect(self.pickExternalRequested.emit)
        lv.addWidget(self.btn_pick)

        if not has_companion:
            self.lbl_no_wf_hint = QLabel(
                "未检测到同目录下 .molden / .molden.input 文件，导入后可渲染三维分子轨道",
                self,
            )
            self.lbl_no_wf_hint.setWordWrap(True)
            self.lbl_no_wf_hint.setAlignment(Qt.AlignCenter)
            self.lbl_no_wf_hint.setStyleSheet(
                f"font-size: 10.5px; color: {DIM}; background: transparent; padding: 0px 4px 2px 4px;"
            )
            lv.addWidget(self.lbl_no_wf_hint)
        else:
            self.lbl_no_wf_hint = None

        # 轨道能级视图（自动支持闭壳对齐表 / 开壳 α|β 双列 + Gap 卡片 + 单位切换与能级导出）
        self.levels_widget = OrbitalLevelListWidget(self, interactive=False, compact=True)
        self.lbl_gap = self.levels_widget.lbl_gap
        self.list = self.levels_widget.list_single
        lv.addWidget(self.levels_widget, 1)

        self._populate_energies()

    @property
    def companion_molden_path(self) -> str:
        return self._molden_path

    def _populate_energies(self):
        if not self._orbitals:
            self.levels_widget.set_entries([], default_expanded=True)
            self.lbl_gap.setText("当前 .out 未打印 ORBITAL ENERGIES；请点击上方按钮从 .gbw / .molden 载入三维轨道。")
            return
        entries: list[OrbitalEntry] = []
        for pos, o in enumerate(self._orbitals):
            idx_no = int(o.get("index", pos)) + 1
            entries.append(OrbitalEntry(
                index=pos,
                label_no=idx_no,
                energy_eh=float(o.get("energy_eh", 0.0)),
                occupation=float(o.get("occ", 0.0)),
                spin=str(o.get("spin", "Alpha")),
            ))
        # 无波函数文件时不涉及三维网格渲染，默认展开所有轨道方便直接查阅与导出
        self.levels_widget.set_entries(entries, default_expanded=True)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, lambda: self.levels_widget.jump_to("homo", "alpha"))


def open_window(path: str, parent=None, molden: Molden | None = None,
                precomputed_mol_meshes=None) -> OrbitalWindow:
    """给 app 壳用：建窗口并 show（不启动事件循环；支持传入后台已解析好的 molden 对象与球棍网格）。"""
    win = OrbitalWindow(path, molden=molden, parent=parent,
                        precomputed_mol_meshes=precomputed_mol_meshes)
    win.show()
    return win


def run(path: str) -> None:
    """独立运行（模块自测）：python -m modules.orbital_viewer.viewer file.molden"""
    import sys
    app = QApplication.instance() or QApplication(sys.argv)
    open_window(path)
    sys.exit(app.exec())
