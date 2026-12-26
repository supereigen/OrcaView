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
from vendor.orcaview.colorbar import ColorBar  # noqa: E402
from vendor.orcaview.isosurface import extract_surface  # noqa: E402
from vendor.orcaview.lighting import apply_glass_surface, apply_matcap  # noqa: E402
from core import settings,esp  # noqa: E402
from core.i18n import tr,attach_retranslator
from vendor.orcaview.esp_surface import cube_grid,density_surface,potential,samples
from PySide6.QtWidgets import QFileDialog,QPushButton,QComboBox
from shiboken6 import isValid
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

DEFAULT_LEVEL = esp.ISO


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

    def set_surface(self, verts, faces, colors, opacity: float = 1., normals=None) -> None:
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
        shade=apply_glass_surface(mesh,self.view.camera,opacity=opacity,style=esp.STYLE)
        if normals is not None:
            shade._skip_auto_normals=True
            shade.set_normals_fast(normals)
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
        self._coords_ang=self.cube.coords_ang
        self._level=esp.ISO
        self._grid=cube_grid(self.cube)
        self._field=self.cube if self.cube.role=="esp" else None
        self._density=self.cube if self.cube.role=="density" else None
        self._seq=0
        self._token=None
        self._last=None
        self._use_approx=False
        self._build_ui()
        self._refresh_surface()
        attach_retranslator(self)

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        import os
        self.setWindowTitle(tr("格点数据 · {name}",name=os.path.basename(self.path)))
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
        info=tr("{n} 个原子 · {m} 个数据集",n=n_atoms,m=self.cube.n_datasets)+"\n"+" × ".join(map(str,self.cube.shape))
        self.lbl_info = QLabel(info)
        self.lbl_info.setStyleSheet(f"font-size: 11px; color: {DIM};")
        self.lbl_info.setWordWrap(True)
        lv.addWidget(self.lbl_info)

        self.lbl_mode=QLabel()
        self.lbl_mode.setWordWrap(True)
        lv.addWidget(self.lbl_mode)
        self.dataset=QComboBox()
        self.dataset.addItems([f"#{i+1}" for i in range(self.cube.n_datasets)])
        self.dataset.setVisible(self.cube.n_datasets>1)
        self.dataset.currentIndexChanged.connect(self._refresh_surface)
        lv.addWidget(self.dataset)
        for role,label in (("density",tr("选择密度 Cube")),("esp",tr("选择 ESP Cube"))):
            btn=QPushButton(label)
            btn.clicked.connect(lambda _,r=role:self._pair(r))
            lv.addWidget(btn)
        self._export=QPushButton(tr("导出当前 ESP"))
        self._export.clicked.connect(self._export_field)
        self._export.setEnabled(False)
        lv.addWidget(self._export)
        self._approx=QPushButton(tr("使用近似表面"))
        self._approx.clicked.connect(lambda:self._refresh_surface(approx=True))
        lv.addWidget(self._approx)

        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(4)
        self.spin.setRange(0.0001, 1.0)
        self.spin.setSingleStep(0.001)
        self.spin.setValue(self._level)
        self.spin.setSuffix(" e/bohr³" if self._density is not None else "")
        self.spin.valueChanged.connect(self._on_level)
        lv.addWidget(self.spin)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(1, 2000)
        self.slider.setValue(int(self._level * 100000))
        self.slider.valueChanged.connect(self._on_slider)
        lv.addWidget(self.slider)

        self.colorbar = ColorBar()
        lv.addWidget(self.colorbar,1)
        self.colorbar.hide()
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"font-size: 11px; color: {DIM};")
        lv.addWidget(self.lbl_status)

        root.addWidget(left)

        self.canvas = EspCanvas()
        self.canvas.load_molecule(self.cube.symbols, self._coords_ang)
        root.addWidget(self.canvas.native, 1)

    # ------------------------------------------------------------ 计算
    def closeEvent(self,event):
        if self._token:
            self._token.cancel()
        super().closeEvent(event)

    def _export_field(self):
        import file_output
        from core.tasks import run_in_background
        result=self._last
        field=self._field
        if not result or not field or "scale" not in result:
            return
        from display.save_guard import pick_output
        name,guard=pick_output(self,tr("导出当前 ESP"),"esp.cube","Cube (*.cube)")
        if not name:
            return
        self._export.setEnabled(False)
        def work():
            from core.volume import iter_text
            return file_output.export_cube(name,iter_text(field),overwrite=True,target=guard).require_success()
        def done(saved,error):
            if isValid(self):
                self._export.setEnabled(True)
                self.lbl_status.setText(str(error) if error else tr("已生成：{path}",path=name))
        run_in_background(work,on_done=done)

    def _pair(self,role):
        from core.tasks import run_in_background
        p,_=QFileDialog.getOpenFileName(self,tr("选择密度 Cube") if role=="density" else tr("选择 ESP Cube"),"","Cube (*.cube *.cub)")
        if not p:
            return
        def load():
            cube=parse_cube(p)
            cube.check(self.cube.symbols,self._coords_ang,role)
            return cube
        def done(result,error):
            if isValid(self) and self.isVisible():
                if error:
                    self.lbl_status.setText(str(error))
                    return
                if role=="density":
                    self._density=result
                else:
                    self._field=result
                self._refresh_surface()
        run_in_background(load,on_done=done)

    def _refresh_surface(self,*_,approx=False):
        from core.tasks import run_in_background
        from core.cancellation import CancellationToken
        if self._token:
            self._token.cancel()
        self._token=token=CancellationToken()
        self._export.setEnabled(False)
        density,field=self._density,self._field
        self._approx.setVisible(bool(field and not density))
        self.spin.setSuffix(" e/bohr³" if density else "")
        if approx:
            self._use_approx=True
        if field and not density and not self._use_approx:
            self.lbl_mode.setText(tr("只有电势数据。请选择对应密度，或使用近似表面。"))
            return
        self.lbl_mode.setText((tr("总电子密度 · ESP") if field else tr("总电子密度"))
                              if density else (tr("近似表面") if field else tr("标量场 · 未指定物理量")))
        level=self._level
        cube=self.cube
        dataset=self.dataset.currentIndex()
        self.lbl_status.setText(tr("正在提取等值面…"))
        def work():
            if density:
                density.check(cube.symbols,cube.coords_ang,"density")
                result=density_surface(density.datasets[0],cube_grid(density),level)
            elif field:
                from vendor.orcaview.esp_surface import approximate_shell
                result=approximate_shell(cube.symbols,cube.coords_ang)
            else:
                return extract_surface(cube.datasets[dataset],cube_grid(cube),level,sign=1)
            if field:
                field.check(cube.symbols,cube.coords_ang,"esp")
                potential(result,samples(field.datasets[0],cube_grid(field),result["vertices"]))
            return result
        def ready(result,error):
            if not isValid(self) or self._token is not token:
                return
            self.colorbar.hide()
            if error or not result or not len(result["faces"]):
                self.lbl_status.setText(str(error or tr("未生成有效表面。")))
                self.canvas.set_surface([],[],[])
                return
            self._last=result
            self._export.setEnabled("scale" in result)
            verts=result["vertices"]
            colors=result.get("colors")
            if colors is None:
                colors=np.tile([.36,.66,.94],(len(verts),1))
            self.canvas.set_surface(verts,result["faces"],colors,normals=result.get("normals"))
            self.canvas.fit_camera()
            if "scale" in result:
                s=result["scale"]
                self.colorbar.set_data(result["legend_lut"],s.low,s.high,title="ESP",unit="a.u.",fmt="{:.4g}",ticks=esp.ticks(s))
                self.colorbar.show()
                self.lbl_status.setText(f"{esp.tick(s.minimum)} … {esp.tick(s.maximum)} a.u.")
            else:
                self.lbl_status.setText(tr("{n} 个三角面",n=len(result["faces"])))
        run_in_background(work,on_done=ready,token=token)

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
