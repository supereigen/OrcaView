# -*- coding: utf-8 -*-
"""density_viewer.viewer —— ESP 静电势表面 / 密度等值面窗口（Qt 6 + vispy）。

拖入 .cube（ORCA 密度 + ESP，单文件 1 或 2 个 dataset）→ 密度等值面提取为分子
表面，ESP 值三线性插值到表面顶点 → 红(负)/白(0)/蓝(正)着色 + 色标图例。
"""
from __future__ import annotations

import math
import time

import numpy as np

import vispy
vispy.use("pyside6")

from vispy.scene import SceneCanvas, visuals  # noqa: E402

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QDoubleSpinBox, QHBoxLayout, QLabel, QMainWindow,
    QSlider, QVBoxLayout, QWidget,
)

from vendor.orcaview.camera import QuatTurntableCamera  # noqa: E402
from vendor.orcaview.colormap import ESP_RWB, RDBU, map_diverging  # noqa: E402
from vendor.orcaview.colorbar import ColorBar  # noqa: E402
from vendor.orcaview.grid import Grid  # noqa: E402
from vendor.orcaview.isosurface import extract_surface, trilinear  # noqa: E402
from vendor.orcaview.lighting import apply_glass_surface, apply_matcap  # noqa: E402
from core import settings  # noqa: E402
from vendor.orcaview.molecule import (  # noqa: E402
    SKELETON_PRESETS, build_ball_stick_meshes, preset_material, resolve_preset_appearance,
)

from modules.density_viewer.cube import Cube, CubeError, parse_cube  # noqa: E402

VIEW_BG = "#FFFFFF"
TXT = "#0F172A"
DIM = "#64748B"
BORDER = "#E4E7EC"
SURFACE = "#FFFFFF"
SURFACE_2 = "#FBFCFD"

DEFAULT_LEVEL = 0.002   # 密度等值面（e/Å³）


class EspCanvas(SceneCanvas):
    """分子 + ESP 着色表面画布。"""

    def __init__(self):
        super().__init__(keys=None, bgcolor=VIEW_BG, show=False, vsync=True,
                         config={"samples": 4})
        self.unfreeze()
        self.view = self.central_widget.add_view()
        self.view.camera = QuatTurntableCamera(fov=0)
        self.view.camera.depth_value = 500.0
        self.symbols: list[str] = []
        self.coords = np.zeros((0, 3))
        self._atom_mesh = None
        self._bond_mesh = None
        self._surf_mesh = None
        self._drag_kind = None
        self._drag_last = None
        self._press_pos = None
        self._press_button = None
        self._press_ctrl = False
        self._grabbed = False
        self.events.mouse_press.connect(self._on_mouse_press)
        self.events.mouse_move.connect(self._on_mouse_move)
        self.events.mouse_release.connect(self._on_mouse_release)
        self.events.mouse_wheel.connect(self._on_wheel)
        self.freeze()

    def _draw_scene(self, bgcolor=None):
        self.context.set_depth_mask(True)
        super()._draw_scene(bgcolor=bgcolor)

    # ------------------------------------------------------------ 载入
    def load_molecule(self, symbols, coords) -> None:
        if self._atom_mesh is not None:
            self._atom_mesh.parent = None
            self._atom_mesh = None
        if self._bond_mesh is not None:
            self._bond_mesh.parent = None
            self._bond_mesh = None
        self.symbols = list(symbols)
        self.coords = np.asarray(coords, dtype=np.float64)
        if not len(self.coords):
            return
        saved_app = settings.get("appearance", {})
        base = dict(saved_app) if isinstance(saved_app, dict) else {}
        preset = str(base.get("preset", "motong"))
        if preset not in SKELETON_PRESETS:
            preset = "motong"
        app = resolve_preset_appearance(preset, bg=base.get("bg"), base=base)
        for k in ("atom_scale", "bond_radius", "bond_color", "color_overrides",
                  "scheme", "mono_color", "publication", "bg"):
            if k in base:
                app[k] = base[k]
        mat = preset_material(preset)
        if app.get("bg"):
            self.bgcolor = app["bg"]
        am, bm = build_ball_stick_meshes(
            self.symbols, self.coords, appearance=app, subdiv=3, radial=24,
        )
        if len(am["faces"]):
            mesh = visuals.Mesh(vertices=am["vertices"], faces=am["faces"],
                                vertex_colors=am["colors"], shading=None)
            flt = apply_matcap(mesh, self.view.camera, spec_scale=0.88, material=mat)
            if am.get("normals") is not None and hasattr(flt, "set_normals_fast"):
                flt._skip_auto_normals = True
                flt.set_normals_fast(am["normals"][am["faces"]].reshape(-1, 3))
            mesh.set_gl_state("opaque", depth_test=True, depth_mask=True)
            self.view.add(mesh)
            self._atom_mesh = mesh
        if len(bm["faces"]):
            bmesh = visuals.Mesh(vertices=bm["vertices"], faces=bm["faces"],
                                 vertex_colors=bm["colors"], shading=None)
            bflt = apply_matcap(bmesh, self.view.camera, spec_scale=0.72, material=mat)
            if bm.get("normals") is not None and hasattr(bflt, "set_normals_fast"):
                bflt._skip_auto_normals = True
                bflt.set_normals_fast(bm["normals"][bm["faces"]].reshape(-1, 3))
            bmesh.set_gl_state("opaque", depth_test=True, depth_mask=True)
            self.view.add(bmesh)
            self._bond_mesh = bmesh
        self.update()

    def set_surface(self, verts, faces, colors, opacity: float = 0.62) -> None:
        if self._surf_mesh is not None:
            self._surf_mesh.parent = None
        if len(verts) == 0 or len(faces) == 0:
            self._surf_mesh = None
            self.update()
            return
        mesh = visuals.Mesh(vertices=verts.astype(np.float32),
                            faces=faces.astype(np.uint32),
                            vertex_colors=colors.astype(np.float32),
                            shading=None)
        apply_glass_surface(mesh, self.view.camera, opacity=opacity, spec_scale=0.60)
        self.view.add(mesh)
        self._surf_mesh = mesh
        self.update()

    def fit_camera(self) -> None:
        pts = [self.coords] if len(self.coords) else []
        if self._surf_mesh is not None:
            pts.append(np.asarray(self._surf_mesh.mesh_data.get_vertices()))
        if not pts:
            return
        allp = np.vstack(pts)
        center = allp.mean(axis=0)
        span = allp.max(axis=0) - allp.min(axis=0)
        radius = 0.5 * float(np.linalg.norm(span)) + 1.2
        cam = self.view.camera
        cam.center = tuple(center)
        cam.scale_factor = max(radius * 2.6, 6.0)
        cam.set_view(35.0, -12.0)
        self._refresh_lighting()
        self.update()

    def _refresh_lighting(self) -> None:
        from vendor.orcaview.lighting import refresh_headlight
        if self._atom_mesh is not None:
            refresh_headlight(self._atom_mesh, self.view.camera)
        self.update()

    # ------------------------------------------------------------ 相机工具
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

    # ------------------------------------------------------------ 鼠标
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
        self._release_grab()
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
        delta = getattr(event, "delta", (0.0, 1.0))
        try:
            arr = np.asarray(delta, dtype=float).ravel()
            dy = float(arr[-1]) if arr.size else 0.0
        except Exception:  # noqa: BLE001
            dy = 0.0
        if dy == 0.0:
            return
        from core import settings as _settings
        invert = bool(_settings.get("mouse_invert_zoom", False))
        speed = float(np.clip(float(_settings.get("mouse_zoom_speed", 1.0) or 1.0), 0.4, 2.5))
        base = 0.80 ** speed
        zoom_in = (dy < 0) if invert else (dy > 0)
        self._zoom_at(tuple(event.pos), base if zoom_in else (1.0 / base))


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class EspWindow(QMainWindow):
    """ESP 表面 / 密度等值面查看窗口。"""

    def __init__(self, path: str, parent=None, cube: Cube | None = None):
        super().__init__(parent)
        self.path = str(path)
        self.cube: Cube = cube if cube is not None else parse_cube(path)
        comments_txt = " ".join(self.cube.comments).lower()
        self._is_bohr = ("bohr" in comments_txt) or ("orca" in comments_txt)
        scale = (1.0 / 1.8897261254578281) if self._is_bohr else 1.0
        self._coords_ang = self.cube.coords * scale
        self._is_esp_only = (
            self.cube.n_datasets == 1
            and ("esp" in comments_txt or "electrostatic potential" in comments_txt)
        )
        self._level = 0.001 if self._is_esp_only else DEFAULT_LEVEL
        self._is_density_only = (self.cube.n_datasets == 1 and not self._is_esp_only)
        axes_ang = np.asarray(self.cube.axes, dtype=np.float64) * scale
        self._grid = Grid(origin=self.cube.origin * scale,
                          step=float(np.linalg.norm(axes_ang[0])),
                          shape=self.cube.shape,
                          axes=axes_ang)
        self._promol_density: np.ndarray | None = None
        self._build_ui()
        self._refresh_surface()

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        import os
        self.setWindowTitle(f"ESP 表面 — {os.path.basename(self.path)}")
        self.resize(1100, 760)

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        left = QWidget()
        left.setObjectName("sidePanel")
        left.setFixedWidth(260)
        left.setStyleSheet(
            f"QWidget#sidePanel {{ background: {SURFACE_2};"
            f" border-right: 1px solid {BORDER}; }}"
            f"QWidget#sidePanel QLabel {{ background: transparent; border: none; }}")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(16, 16, 16, 14)
        lv.setSpacing(10)

        title = QLabel(os.path.basename(self.path))
        title.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {TXT};")
        title.setWordWrap(True)
        lv.addWidget(title)

        n_atoms = self.cube.n_atoms
        info = (f"{n_atoms} 原子 · 网格 {self.cube.shape[0]}×"
                f"{self.cube.shape[1]}×{self.cube.shape[2]} · "
                f"{self.cube.n_datasets} 个数据集")
        self.lbl_info = QLabel(info)
        self.lbl_info.setStyleSheet(f"font-size: 11px; color: {DIM};")
        self.lbl_info.setWordWrap(True)
        lv.addWidget(self.lbl_info)

        mode = ("密度表面 + ESP 着色" if self.cube.n_datasets >= 2
                else ("前分子密度表面 + ESP 着色" if self._is_esp_only
                      else ("等值面自着色" if self.cube.n_datasets == 1 else "")))
        self.lbl_mode = QLabel(mode)
        self.lbl_mode.setStyleSheet(f"font-size: 11px; color: {DIM};")
        self.lbl_mode.setWordWrap(True)
        lv.addWidget(self.lbl_mode)

        # 等值面 level
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(4)
        self.spin.setRange(0.0001, 1.0)
        self.spin.setSingleStep(0.001)
        self.spin.setValue(self._level)
        self.spin.setSuffix(" e/Å³")
        self.spin.valueChanged.connect(self._on_level)
        lv.addWidget(self.spin)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(1, 200)
        self.slider.setValue(int(self._level * 100000))
        self.slider.valueChanged.connect(self._on_slider)
        lv.addWidget(self.slider)

        hint = QLabel("红 = 负电势（亲电）· 蓝 = 正电势（亲核）")
        hint.setStyleSheet(f"font-size: 10px; color: {DIM};")
        hint.setWordWrap(True)
        if self._is_density_only:
            hint.setText("冰蓝玻璃等值面 · 电子密度分布")
        lv.addWidget(hint)

        # color bar
        self.colorbar = ColorBar()
        lv.addWidget(self.colorbar, 1)
        if self._is_density_only:
            self.colorbar.hide()
            lv.addStretch(1)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"font-size: 11px; color: {DIM};")
        lv.addWidget(self.lbl_status)

        root.addWidget(left)

        self.canvas = EspCanvas()
        self.canvas.load_molecule(self.cube.symbols, self._coords_ang)
        root.addWidget(self.canvas.native, 1)

    # ------------------------------------------------------------ 计算
    def _ensure_promol_density(self) -> np.ndarray:
        if self._promol_density is not None:
            return self._promol_density
        from core.elements import lookup as _lookup
        axes = [self._grid.axis(a) for a in range(3)]
        field = np.zeros(self._grid.shape, dtype=np.float32)
        for sym, center in zip(self.cube.symbols, self._coords_ang):
            radius = float(_lookup(sym)["rvdw"])
            cutoff = radius + 2.2
            indices = [slice(np.searchsorted(vals, c - cutoff),
                             np.searchsorted(vals, c + cutoff, side="right"))
                       for vals, c in zip(axes, center)]
            if any(seg.start >= seg.stop for seg in indices):
                continue
            x, y, z = np.ix_(*(vals[seg] - c for vals, seg, c in zip(axes, indices, center)))
            r = np.sqrt(x * x + y * y + z * z)
            field[tuple(indices)] += (0.001 * np.exp(np.clip((radius - r) / 0.28, -30.0, 12.0))).astype(np.float32)
        self._promol_density = field
        return field

    def _compute(self):
        """密度等值面 + ESP 插值着色。"""
        density = self._ensure_promol_density() if self._is_esp_only else self.cube.datasets[0]
        surf = extract_surface(density, self._grid, self._level, sign=1)
        verts, faces = surf["vertices"], surf["faces"]
        if len(verts) == 0:
            return None
        esp = trilinear(self.cube.datasets[-1], self._grid, verts)
        return verts, faces, esp

    def _refresh_surface(self):
        t0 = time.perf_counter()
        result = self._compute()
        dt = time.perf_counter() - t0
        if result is None:
            self.canvas.set_surface(np.zeros((0, 3)), np.zeros((0, 3), np.int64),
                                    np.zeros((0, 3)))
            self.lbl_status.setText("当前等值面阈值下无有效等值面，请适当降低阈值")
            return
        verts, faces, esp = result
        if self._is_density_only:
            # 单数据集纯电子密度 cube：清透冰蓝玻璃等值面，不套 ESP 红白蓝色标误导
            colors = np.tile(np.array([0.36, 0.66, 0.94], dtype=np.float32), (len(verts), 1))
            self.canvas.set_surface(verts, faces, colors, opacity=0.56)
            self.colorbar.hide()
            self.lbl_status.setText(
                f"{len(faces)} 面 · 电子密度 ρ = {self._level:.4f} e/Å³ · {dt * 1000:.0f} ms")
        else:
            vmax = float(np.percentile(np.abs(esp), 98)) if len(esp) else 0.05
            vmax = max(vmax, 0.015)
            colors = map_diverging(esp, vmax=vmax, lut=ESP_RWB)
            self.canvas.set_surface(verts, faces, colors)
            self.colorbar.show()
            self.colorbar.set_data(ESP_RWB, -vmax, vmax, title="ESP", unit="a.u.")
            self.lbl_status.setText(
                f"{len(faces)} 面 · ESP ±{vmax:.4f} a.u. · {dt * 1000:.0f} ms")
        self.canvas.fit_camera()

    def _on_level(self, value: float):
        self._level = float(value)
        self.slider.blockSignals(True)
        self.slider.setValue(max(1, int(round(value * 100000))))
        self.slider.blockSignals(False)
        self._refresh_surface()

    def _on_slider(self, value: int):
        lvl = value / 100000.0
        if abs(lvl - self.spin.value()) < 1e-9:
            return
        self.spin.blockSignals(True)
        self.spin.setValue(lvl)
        self.spin.blockSignals(False)
        self._level = lvl
        self._refresh_surface()


def open_window(path: str, parent=None) -> EspWindow:
    win = EspWindow(path, parent=parent)
    win.show()
    return win


def run(path: str) -> None:
    import sys
    app = QApplication.instance() or QApplication(sys.argv)
    open_window(path)
    sys.exit(app.exec())
