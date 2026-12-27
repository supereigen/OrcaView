# -*- coding: utf-8 -*-
"""structure_editor.viewer —— vispy 交互式三维分子编辑器（读取 + 修改）。

依赖：vispy + numpy + 一个 Qt 后端（PySide6/PyQt6/PyQt5，仅本文件需要）。

视角导航（SolidWorks 式，非 GV6 定中心）：
- 左键拖动 = 旋转视图（绕分子重心，无限续转）；右键/中键拖动 = 平移
- 滚轮 = 以**光标位置**为中心缩放（分子重心可以不在画面中心，缩放锚点跟着鼠标走）
- R = 重置视角；C = 把画面中心对齐到结构重心（显式操作，不强制）

选择（左键）：
- 左键单击 = 单选；Ctrl+单击 = 多选；Esc = 清空选择
- 选中高亮为金色

编辑（快捷键）：
- Enter = 按选中原子数打开测量页：2→键长 / 3→键角 / 4→二面角
  （二面角页可设目标角度、固定哪一侧、是否连带基团一起旋转）
- Delete/Backspace = 删除选中原子
- E = 打开元素周期表改选中原子元素
- B = 打开"连接方式"（sp/sp²/sp³/芳香/断键）改两个选中原子之间的键
- H = 给分子加氢（补足价态）
- I = 手性反转（以选中原子为中心，中心反演 R↔S）
- X = 删除选中原子，或启用点选删除模式
- A = 新增原子（弹周期表选元素，落在结构重心附近）
- F = 打开片段库（环 5/6/7/8/N 元 + 常用基团 + 杂环 + 氨基酸）
- G = 对选中片段（或全分子）做力场优化（RDKit MMFF/UFF）
- 方向键 = 微调选中原子位置（X/Y）；PageUp/PageDown = Z
- Ctrl+Z / Ctrl+Y = 撤销 / 重做；Ctrl+S = 保存 .xyz
- 右键单击（非拖动）= 打开编辑菜单；也可切换左侧构建栏和原子群面板
- Ctrl+O = 打开文件；也可把 .xyz/.out/.molden 直接拖进窗口
- 双击启动不强制选文件：先展示空 UI，再用上面任一方式打开
"""
from __future__ import annotations

from pathlib import Path
from core.i18n import tr
from .editor_labels import active_fragment_name, shape_name

# 鼠标方案（与 structure_viewer 完全一致）：1=左(旋转/点选) 2=右(拖动方框选/单击菜单) 3=中(自由平移)
MOUSE = {"left": 1, "right": 2, "middle": 3}
HALO_COLOR = (0.06, 0.62, 1.0)
HALO_CORE = (0.72, 0.94, 1.0)
GROUP_HALO_COLOR = (0.94, 0.43, 0.12)
GROUP_HALO_CORE = (1.0, 0.82, 0.62)
FROZEN_CAGE_COLOR = (0.14, 0.44, 0.88, 0.88)
GHOST_ATOM_ALPHA = 0.09
GHOST_BOND_ALPHA = 0.07

# 应用级跨标签页共享剪贴板（在标签 A 复制，可在标签 B 直接粘贴）
_SHARED_CLIPBOARD = None
_INTERNAL_CLIP_ACTIVE = False

_STATE_FIELDS=("charge","multiplicity","charge_source","multiplicity_source","electronic_source")
def _edit_snapshot(self):
    snapshot=self.struct.copy()
    current=getattr(self,"_parse_data",None) or {}
    snapshot._electronic={k:current[k] for k in _STATE_FIELDS if k in current}
    return snapshot

def _restore_electronic(self,snapshot):
    if hasattr(snapshot,"_electronic"):
        current=dict(getattr(self,"_parse_data",None) or {})
        for k in _STATE_FIELDS:
            current.pop(k,None)
        current.update(snapshot._electronic)
        self._parse_data=current


_CLIP_HOOKED = False


def _on_system_clipboard_changed(*_args) -> None:
    global _INTERNAL_CLIP_ACTIVE
    _INTERNAL_CLIP_ACTIVE = False


def _ensure_clip_hook(cb) -> None:
    global _CLIP_HOOKED
    if _CLIP_HOOKED or cb is None:
        return
    try:
        cb.dataChanged.connect(_on_system_clipboard_changed)
        _CLIP_HOOKED = True
    except Exception:  # noqa: BLE001
        pass


def _open_window(path: str | Path | None = None, parent=None, struct=None):
    """创建编辑器 UI（**不启动事件循环**），返回 (win, vc)。

    - ``parent=None``：自建独立 QMainWindow 并 show（editor_main 独立入口用）。
    - ``parent`` 非空：**单窗口合并（D-06）**——不再另开窗口，builder/测量 dock
      挂到 ``parent``（可浮动/靠边/调大小/关闭），画布交给调用方摆进主窗口中央；
      返回 (parent, vc)。
    - ``struct`` 非空：直接用给定 Structure（主窗口把当前显示结构交给编辑器，不重读文件）。
    """
    try:
        import numpy as np  # noqa: F401
        import vispy
        vispy.use("pyside6")  # 与 requirements.txt / _qt() 保持一致
        from vispy import scene
        from vispy.color import Color
    except ImportError as exc:
        raise SystemExit(
            "structure_editor 的交互窗口需要 vispy + 一个 Qt 后端：\n"
            "  pip install vispy PySide6\n"
            f"（{exc}）"
        ) from exc

    from vendor.orcaview.camera import QuatTurntableCamera

    from .io import load
    from .model import Structure

    if struct is not None:
        s = struct
        source = Path(path) if path else Path("")
    elif path:
        s = load(path)
        source = Path(path)
    else:
        s = Structure()
        source = Path("")

    # 共享四元数相机（fov 60 由 ViewerCanvas 传；初始视角由 _fit_camera 统一到 35/-12）
    vc = ViewerCanvas(s, source, scene, Color, np, QuatTurntableCamera)
    QtW, QtC, _ = _qt()

    if parent is not None:
        vc._embedded = True
        vc.canvas.native.setAcceptDrops(False)
        vc.install_editor_docks(parent)
        return parent, vc

    # 独立窗口的画布居中，构建与测量工具共用左侧停靠区。
    win = QtW.QMainWindow()
    win.setWindowTitle("structure_editor — 结构编辑器")
    win.resize(1280, 820)
    win.setDockOptions(QtW.QMainWindow.AnimatedDocks
                       | QtW.QMainWindow.AllowNestedDocks)
    central = QtW.QWidget()
    win.setCentralWidget(central)
    lay = QtW.QHBoxLayout(central)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    lay.addWidget(vc.canvas.native, 1)

    vc.install_editor_docks(win)

    win.show()
    return win, vc


def run(path: str | Path | None = None) -> None:
    """打开交互式 3D 分子编辑器（独立入口，exe 双击 / 命令行用）。

    ``path`` 为空时先展示空 UI（右键菜单 / Ctrl+O / 拖入文件 打开），不强制选文件。
    """
    import vispy
    vispy.use("pyside6")
    from vispy import app
    _open_window(path)
    app.run()


def _qt():
    """返回 (QtWidgets, QtCore, QtGui)，依次尝试 PySide6/PyQt6/PyQt5。"""
    for mod in ("PySide6", "PyQt6", "PyQt5"):
        try:
            m = __import__(mod)
            return m.QtWidgets, m.QtCore, m.QtGui
        except ImportError:
            continue
    raise SystemExit("需要 PySide6 / PyQt6 / PyQt5 之一（用于对话框）")


def _chemistry():
    from . import chemistry
    return chemistry


# 对话框 / builder 面板拆到独立 mixin（模块内相对 import 合法）。
# 注意：_qt/_chemistry 必须先于下面的 import 定义，否则 dialogs 顶部的
# `from .viewer import _qt, _chemistry` 会在模块加载期报 ImportError。
from .dialogs import DialogMixin
from .builder import BuilderMixin
from .gimbal import GimbalMixin



from modules.structure_editor.optimization import OptimizationMixin
from modules.structure_editor.picking import PickingMixin


class ViewerCanvas(
    OptimizationMixin,
    PickingMixin,
    DialogMixin,
    BuilderMixin,
    GimbalMixin,
):
    """把 Structure 投影成球棍模型，并提供完整编辑器交互。"""

    def __init__(self, struct, source, scene, Color, np, camera_cls):
        self.scene = scene
        self.Color = Color
        self.np = np
        self.struct = struct
        self.source = Path(source)
        self._dirty: bool = False        # 是否有未保存的结构编辑
        self._edited = False              # 是否需要把编辑结果写回查看画布
        self._saved_path: Path | None = (
            self.source if self.source.suffix.lower() in (".xyz", ".inp") else None
        )
        self._opt_token = None
        self._optimizing: bool = False   # 后台力场优化进行中，防止重复触发
        self._closed = False
        self._selected: list[int] = []
        self._hidden: set[int] = set()   # 暂隐原子（95% 透明）
        self.job_submit_requested = None  # 作业提交回调（由 app 壳注入，模块不跨 import）
        self.open_files_requested = None
        self.status_changed = None
        self.atom_groups_changed = None   # 原子群/冻结态变更实时回调（供主窗口 SSOT 同步）
        self.display_state = self._display_plan = self.display_requested = None
        self.refresh_display_legend = None
        self._style_segments = None
        self.appearance_requested = None  # 右键「显示设置…」回调（由 app 壳注入）
        self.settings_requested = None    # 右键「系统设置…」回调（由 app 壳注入）
        self.preset_changed_requested = None  # 右键「骨架样式」切换回调（由 app 壳注入，实现全窗口联动）
        self.quality_requested = None     # 右键「渲染精度」切换回调（由 app 壳注入）
        self.save_requested = None        # 右键「保存结构」回调（由 app 壳注入，为空时回退 self._save）
        # 三维原子标签状态（off | index | symbol_index，与查看画布双向同步）
        self._label_mode: str = "off"
        self._labels = None
        self._label_font_size: float = 9.0
        # 框选/套索状态
        self._tool_mode = "rotate"
        self._sel_mode = None            # None | 'box' | 'lasso'
        self._sel_rect = None            # (x0,y0,x1,y1) 屏幕坐标
        self._sel_lasso: list = []       # 套索屏幕点列
        self._sel_overlay = None         # vispy 覆盖线（框/套索）
        # 测量模式与自由放置模式（SolidWorks / ChemDraw / GaussView 双向交互）
        self._atom_tool = None
        self._place_mode = None          # None | 'element' | 'ring'
        from core.elements import category
        from display.editor_toolbar import preferences
        from .element_bar import normalized_elements
        from .wheel_tools import DEFAULTS, element_default
        pinned = dict(normalized_elements(preferences()["quick_elements"]))
        self._active_element = "C" if "C" in pinned else next(iter(pinned))
        self._active_fragment = pinned[self._active_element] or element_default(self._active_element)
        self._active_ring_key = DEFAULTS["ring"][0]
        self._placement_fill = "guides" if category(self._active_element) == "transition" else "hydrogens"
        self._active_ring: str = "苯"
        self._active_ring_smi: str = "c1ccccc1"
        self._active_ring_site = None  # 片段库选定的连接位点（模板原子序号, 指定氢或 None）
        self._fragment_library_tab = 0
        self._fragment_loading: tuple[str] | None = None
        self.measure_mode = None          # None | 'bond'|'angle'|'dihedral'
        self.measure_picks: list[int] = []
        self._measure_panel = None
        self._live_snapshot = None        # 实时编辑开始时的撤销快照
        self._history: list = []      # 撤销栈
        self._future: list = []       # 重做栈
        self._drag_kind = None        # None | 'left' | 'right' | 'rotate' | 'ctrl_rotate' | 'pan' | 'frag_*'
        self._drag_last = None
        self._press_pos = None
        self._press_button = None
        self._press_ctrl = False
        self._press_alt = False
        self._frag_state = None
        self._grabbed = False
        self._last_click_pre_sel = None

        self.canvas = scene.SceneCanvas(keys=None, bgcolor="#FFFFFF",
                                        size=(1100, 760), title="structure_editor",
                                        config={"samples": 4})
        # 每帧清屏前强制恢复 depth_mask=True，避免半透明光晕/幽灵网格让深度缓冲无法清除
        _orig_draw_scene = self.canvas._draw_scene

        def _safe_draw_scene(bgcolor=None, _c=self.canvas, _orig=_orig_draw_scene):
            _c.context.set_color_mask(True, True, True, True)
            _c.context.set_depth_mask(True)
            _c.context.set_depth_func("less")
            _c.context.set_state(cull_face=False)
            return _orig(bgcolor=bgcolor)

        self.canvas.unfreeze()
        self.canvas._draw_scene = _safe_draw_scene
        self.canvas.freeze()
        self.view = self.canvas.central_widget.add_view()
        self.view.camera = camera_cls(fov=0.0)

        self._mesh_atoms = None
        self._mesh_bonds = None
        self._mesh_atoms_ghost = None
        self._mesh_bonds_ghost = None
        self._mesh_open_bonds = None
        self._mesh_atom_cache: dict | None = None
        self._mesh_bond_cache: dict | None = None
        self._marks: list = []
        self._hovered_atom = None
        self._preview_line = None
        self._hover_mark = None
        self._quality = "high"
        self._appearance_override: dict | None = None
        self._material_override: str | None = None
        self._empty_hint = None
        self._axes_overlay = self._create_axes_overlay()
        self._setup_hover_label()

        self._setup_drag_drop()
        self._setup_gimbal_shortcut()
        try:
            QtW, _, _ = _qt()
            _ensure_clip_hook(QtW.QApplication.clipboard())
        except Exception:  # noqa: BLE001
            pass

        self._sync()
        self._rebuild()
        self._fit_camera()

        self.canvas.events.mouse_press.connect(self._on_mouse_press)
        self.canvas.events.mouse_double_click.connect(self._on_mouse_double_click)
        self.canvas.events.mouse_move.connect(self._on_mouse_move)
        self.canvas.events.mouse_release.connect(self._on_mouse_release)
        self.canvas.events.mouse_wheel.connect(self._on_wheel)
        self.canvas.events.key_press.connect(self._on_key)
        self.canvas.events.resize.connect(self._on_canvas_resize)
        if self.struct.n_atoms:
            self._status(tr("加载 {name}：{n} 原子", name=self.source.name, n=self.struct.n_atoms))
        else:
            self._status(tr("空画布 — 右键或 Ctrl+O 打开文件"))

    # ── 应用级跨标签剪贴板 ─────────────────────────────────────────────
    @property
    def _clipboard(self):
        return _SHARED_CLIPBOARD

    @_clipboard.setter
    def _clipboard(self, value) -> None:
        global _SHARED_CLIPBOARD
        _SHARED_CLIPBOARD = value

    # ── 数据同步 ──────────────────────────────────────────────────────
    def _sync(self) -> None:
        from .geometry import atom_radius

        self._coords = self.np.array([a.position for a in self.struct.atoms], dtype=self.np.float64)
        self._symbols = [a.symbol for a in self.struct.atoms]
        self._atom_radii = self.np.array([atom_radius(symbol) for symbol in self._symbols])
        self._topo_version = getattr(self, "_topo_version", 0) + 1
        self._proj_cache_key = None
        self._proj_cache_data = None
        self._comp_cache_key = None
        self._comp_cache_data = None

    def _molecule_meshes(self):
        return [mesh for mesh in (self._mesh_atoms, self._mesh_bonds, self._mesh_atoms_ghost,
                                  self._mesh_bonds_ghost, self._mesh_open_bonds) if mesh is not None]

    def _resolved_appearance(self) -> tuple[dict, str]:
        """解析当前编辑画布生效的统一外观参数与 MatCap 材质。"""
        from core import settings
        from vendor.orcaview.molecule import (
            SKELETON_PRESETS, preset_material, resolve_preset_appearance,
        )
        if isinstance(self._appearance_override, dict) and self._appearance_override:
            app = dict(self._appearance_override)
        else:
            saved = settings.get("appearance", {})
            app = dict(saved) if isinstance(saved, dict) else {}
        preset = str(app.get("preset", "motong"))
        if preset not in SKELETON_PRESETS:
            preset = "motong"
        resolved = resolve_preset_appearance(preset, bg=app.get("bg"), base=app)
        for k in ("atom_scale", "bond_radius", "bond_color", "color_overrides",
                  "scheme", "mono_color", "publication", "bg"):
            if k in app:
                resolved[k] = app[k]
        mat = self._material_override or preset_material(preset)
        return resolved, mat

    @property
    def display_preset(self) -> str:
        app, _ = self._resolved_appearance()
        return str(app.get("preset", "motong"))

    def apply_appearance(
        self,
        appearance: dict | None = None,
        *,
        material: str | None = None,
        quality: str | None = None,
        show_axes: bool | None = None,
    ) -> None:
        """即时将外部（系统设置 / 显示设置 / 右键样式菜单）的外观参数同步到当前编辑画布。"""
        from vendor.orcaview.molecule import preset_material
        if isinstance(appearance, dict) and appearance:
            self._appearance_override = dict(appearance)
            preset = str(self._appearance_override.get("preset", "motong"))
            self._material_override = material or preset_material(preset)
        elif material is not None:
            self._material_override = str(material)
        if quality is not None:
            self._quality = str(quality)
        if show_axes is not None:
            ov = getattr(self, "_axes_overlay", None)
            if ov is not None:
                ov.setVisible(bool(show_axes))
                if show_axes:
                    ov.move(10, max(0, self.canvas.native.height() - ov.height() - 10))
                    ov.raise_()
                    ov.sync_from_view(self.view)
        if not appearance and material is None and quality is None:
            return
        if getattr(self, "_gimbal_preview", None) is not None:
            self._finish_gimbal_drag()
        app, _ = self._resolved_appearance()
        bg = app.get("bg")
        if bg:
            try:
                self.canvas.bgcolor = bg
            except Exception:  # noqa: BLE001
                pass
        if self.struct.n_atoms:
            self._rebuild()
        else:
            self.canvas.update()

    def apply_display_preset(self, preset_key: str) -> None:
        """按统一预设键即时切换当前编辑视图骨架样式。"""
        from vendor.orcaview.molecule import (
            SKELETON_PRESETS, preset_material, resolve_preset_appearance,
        )
        if preset_key not in SKELETON_PRESETS:
            return
        cur_app, _ = self._resolved_appearance()
        resolved = resolve_preset_appearance(preset_key, bg=cur_app.get("bg"), base=cur_app)
        self.apply_appearance(resolved, material=preset_material(preset_key))

    def display_hidden(self):
        plan = getattr(self,"_display_plan",None)
        return plan.hidden if plan is not None else self._hidden

    def display_ids(self):
        from core.display_style import key
        state=getattr(self,"display_state",None)
        used=set()
        ids=[]
        for atom in self.struct.atoms:
            uid=getattr(atom,"_display_uid",None)
            if not uid or uid in used or state and state.identities.get(uid,atom.symbol)!=atom.symbol:
                uid=atom._display_uid=key()
            used.add(uid)
            ids.append(uid)
        return ids

    def _style_for_atoms(self, appearance, bonds, orders):
        from vendor.orcaview.style_layers import prepare
        state=getattr(self,"display_state",None)
        if state is not None:
            state.rebind(self._symbols,self.display_ids())
            if state.data.get("property"):
                from core import display_properties
                display_properties.refresh(state,self._coords,bonds)
            state.recheck_shapes(self._coords)
            state.references={name:[state.ids[i] for i in v["atoms"] if 0<=i<len(state.ids)]
                              for name,v in self.struct.atom_groups.items()}
            plan=prepare(self,self._symbols,bonds,orders,appearance,self._hidden)
            if self.refresh_display_legend:
                self.refresh_display_legend()
            return plan
        return None

    def apply_display_state(self, state):
        from vendor.orcaview import style_layers
        self.display_state=state
        if not self._symbols:
            return
        app,_=self._resolved_appearance()
        bonds=[(b.i,b.j) for b in self._display_bonds]
        orders=[b.order for b in self._display_bonds]
        new=self._style_for_atoms(app,bonds,orders)
        reference=self.np.asarray([style_layers.atom_radius(s)*app["atom_scale"] for s in self._symbols])
        if (not style_layers.color_only(new,self._display_plan,self._symbols,bonds,orders,
                                      reference,app["bond_radius"],self._hidden)):
            self._rebuild()
            return
        self._display_plan=new
        if new is not None:
            rgb=new.atom_colors()
        else:
            rgb=self.np.asarray([style_layers.display_color(
                s,app.get("scheme","bright"),app.get("mono_color"),app.get("color_overrides"))
                for s in self._symbols],dtype="f4")
        if self._mesh_atoms is not None:
            ids=self._mesh_atom_cache["vis_idx"]
            style_layers.paint(self._mesh_atoms,rgb[ids])
        if self._mesh_bonds is not None and self._style_segments is not None:
            pairs,second=self._style_segments
            colors=rgb[self.np.where(second,pairs[:,1],pairs[:,0])]
            if new is not None:
                colors=new.sticks(pairs,second)
            elif app.get("bond_color") is not None:
                colors[:]=app["bond_color"][:3]
            style_layers.paint(self._mesh_bonds,colors)
        self.canvas.update()

    def _rebuild(self) -> None:
        """整张网格一次 draw call：所有原子拼一个 Mesh、所有键拼一个 Mesh。"""
        from . import geometry

        for mesh in self._molecule_meshes():
            mesh.parent = None
        self._mesh_atoms_ghost = None
        self._mesh_bonds_ghost = None
        self._mesh_open_bonds = None
        self._mesh_atom_cache = None
        self._mesh_bond_cache = None
        self._clear_selection_marks()
        self._clear_hover()

        app_ov, _mat = self._resolved_appearance()
        bg_col = app_ov.get("bg")
        if bg_col:
            try:
                self.canvas.bgcolor = bg_col
            except Exception:  # noqa: BLE001
                pass

        self._style_segments=None
        self._display_plan=None
        if not self._symbols:
            if self.display_state is not None:
                self.display_state.rebind((),())
                if self.refresh_display_legend:
                    self.refresh_display_legend()
            self._mesh_atoms = None
            self._mesh_bonds = None
            self._display_bonds = []
            self._clear_labels()
            self._clear_gimbal()
            self._draw_empty_hint()
            self._refresh_builder()
            self.canvas.update()
            return
        self._hide_empty_hint()

        subdiv, radial = geometry.QUALITY.get(self._quality, geometry.QUALITY["high"])

        atom_scale = float(app_ov.get("atom_scale", 1.25))
        bond_radius = float(app_ov.get("bond_radius", 0.064))
        bond_color = app_ov["bond_color"] if "bond_color" in app_ov else (0.69, 0.71, 0.74)
        color_overrides = app_ov.get("color_overrides")
        scheme = str(app_ov.get("scheme", "bright"))
        mono_raw = app_ov.get("mono_color")
        mono = tuple(int(c) for c in mono_raw[:3]) if mono_raw else None

        # 可见原子与键（不透明渲染 + 精确解析法线，彻底消除近景球/柱粗糙棱角与穿模）
        from vendor.orcaview.style_layers import blending
        all_bond_objs = self._display_bonds = self.struct.bonds()
        plan=self._display_plan=self._style_for_atoms(app_ov, [(b.i,b.j) for b in all_bond_objs],
                                                         [b.order for b in all_bond_objs])
        hidden=self.display_hidden()
        self._proj_cache_key=None
        self._atom_radii=(plan.radii/max(1.e-6,atom_scale) if plan is not None
                          else self.np.array([geometry.atom_radius(s) for s in self._symbols]))
        vis_idx = [i for i in range(len(self._symbols)) if i not in hidden]
        if vis_idx:
            vis_syms = [self._symbols[i] for i in vis_idx]
            vis_coords = self._coords[vis_idx]
            am = geometry.build_atom_mesh(
                vis_syms, vis_coords, subdiv, scale=atom_scale,
                radii=plan.radii[vis_idx] if plan is not None else None,
                atom_colors=plan.rgb[vis_idx] if plan is not None else None,
                alpha=plan.opacity[vis_idx] if plan is not None else None,
                color_overrides=color_overrides, scheme=scheme, mono=mono,
            )
            self._mesh_atoms = self.scene.visuals.Mesh(
                vertices=am["vertices"], faces=am["faces"],
                vertex_colors=am["colors"], shading=None)
            self._set_light(self._mesh_atoms, 0.45, 0.55, 1.0, 50.0)
            self._mesh_atoms.set_gl_state('opaque', depth_test=True, depth_mask=True)
            tpl_v, tpl_f = geometry.icosphere(subdiv)
            tpl_fv = tpl_v[tpl_f].astype(self.np.float32)
            f_atom = self._mesh_atoms.shading_filter
            if f_atom is not None and hasattr(f_atom, "set_normals_fast"):
                f_atom._skip_auto_normals = True
                f_atom.set_normals_fast(
                    self.np.tile(tpl_fv.reshape(-1, 3), (len(vis_idx), 1)))
            vis_radii = self.np.array(
                [geometry.atom_radius(s) * atom_scale for s in vis_syms],
                dtype=self.np.float32,
            )
            if plan is not None:
                vis_radii=plan.radii[vis_idx]
            base_atom_fv = (
                tpl_fv[None, :, :, :] * vis_radii[:, None, None, None]
                + vis_coords.astype(self.np.float32)[:, None, None, :]
            ).reshape(len(vis_idx), -1, 3)
            self._mesh_atom_cache = {
                "vis_idx": list(vis_idx),
                "idx_to_vis": {a: k for k, a in enumerate(vis_idx)},
                "base_face_verts": base_atom_fv,
                "coords_snap": self._coords.copy(),
            }
            self.view.add(self._mesh_atoms)
        else:
            self._mesh_atoms = None

        bonds = [(b.i, b.j) for b in all_bond_objs
                 if b.i not in self._hidden and b.j not in self._hidden]
        bond_orders = [b.order for b in all_bond_objs
                       if b.i not in self._hidden and b.j not in self._hidden]
        ghost_bonds = [(b.i, b.j) for b in all_bond_objs
                       if b.i in self._hidden or b.j in self._hidden]
        ghost_orders = [b.order for b in all_bond_objs
                        if b.i in self._hidden or b.j in self._hidden]
        if plan is not None:
            bonds,bond_orders=plan.bonds,plan.orders
        if app_ov.get("preset")=="esp_cyan_cpk":
            bond_orders=[1.]*len(bonds)
        if bonds:
            bm = geometry.build_bond_mesh(
                self._coords, self._symbols, bonds, radial,
                radius=bond_radius, bond_orders=bond_orders, plan=plan,
                bond_color=bond_color, atom_scale=atom_scale,
                color_overrides=color_overrides, scheme=scheme, mono=mono,
            )
            self._style_segments=bm.get("color_ids")
            self._mesh_bonds = self.scene.visuals.Mesh(
                vertices=bm["vertices"], faces=bm["faces"],
                vertex_colors=bm["colors"], shading=None)
            self._set_light(self._mesh_bonds, 0.45, 0.55, 0.45, 40.0)
            self._mesh_bonds.set_gl_state('opaque', depth_test=True, depth_mask=True)
            f_bond = self._mesh_bonds.shading_filter
            if f_bond is not None and hasattr(f_bond, "set_normals_fast") and len(bm.get("normals", [])):
                f_bond._skip_auto_normals = True
                f_bond.set_normals_fast(bm["normals"])
            self._mesh_bond_cache = {
                "bonds": list(bonds),
                "orders": list(bond_orders),
                "slices": list(bm.get("bond_slices", [])),
                "radial": radial,
                "radius": bond_radius,
                "atom_scale": atom_scale,
                "base_face_verts": bm["face_verts"].copy(),
                "base_normals": bm["normals"].copy(),
            }
            self.view.add(self._mesh_bonds)
        else:
            self._mesh_bonds = None

        # 隐藏原子：95% 透明淡淡幽灵轮廓（不写深度、鼠标点击完全穿透到内层原子）
        blending(plan,self._mesh_atoms,self._mesh_bonds)
        if self._hidden and plan is None:
            hid_idx = [i for i in range(len(self._symbols)) if i in self._hidden]
            if hid_idx:
                gam = geometry.build_atom_mesh(
                    [self._symbols[i] for i in hid_idx], self._coords[hid_idx],
                    min(subdiv, 2), alpha=[GHOST_ATOM_ALPHA] * len(hid_idx),
                    scale=atom_scale, color_overrides=color_overrides,
                    scheme=scheme, mono=mono)
                self._mesh_atoms_ghost = self.scene.visuals.Mesh(
                    vertices=gam["vertices"], faces=gam["faces"],
                    vertex_colors=gam["colors"], shading=None)
                self._set_light(self._mesh_atoms_ghost, 0.45, 0.55, 0.4, 30.0)
                self._mesh_atoms_ghost.set_gl_state(
                    'translucent', depth_test=True, depth_mask=False)
                self._mesh_atoms_ghost.order = 5
                self.view.add(self._mesh_atoms_ghost)
            if ghost_bonds:
                gbm = geometry.build_bond_mesh(
                    self._coords, self._symbols, ghost_bonds, min(radial, 12),
                    radius=bond_radius, bond_orders=ghost_orders,
                    bond_color=bond_color, atom_scale=atom_scale,
                    color_overrides=color_overrides, scheme=scheme, mono=mono)
                if len(gbm["faces"]):
                    gb_rgba = self.np.hstack([
                        gbm["colors"][:, :3],
                        self.np.full((len(gbm["colors"]), 1), GHOST_BOND_ALPHA, dtype=self.np.float64),
                    ])
                    self._mesh_bonds_ghost = self.scene.visuals.Mesh(
                        vertices=gbm["vertices"], faces=gbm["faces"],
                        vertex_colors=gb_rgba, shading=None)
                    self._set_light(self._mesh_bonds_ghost, 0.45, 0.55, 0.3, 30.0)
                    self._mesh_bonds_ghost.set_gl_state(
                        'translucent', depth_test=True, depth_mask=False)
                    self._mesh_bonds_ghost.order = 4
                    self.view.add(self._mesh_bonds_ghost)

        # 未连接自由价空键（GaussView 风格淡银蓝短棒，提示开放配位方向，可点击直接续接原子/基团）
        ovs = [
            (ai, uv, order) for ai, uv, order in self.struct.bond_sites
            if 0 <= ai < len(self._coords) and ai not in self.display_hidden()
        ]
        if ovs:
            np = self.np
            cyl_v, cyl_f = geometry.cylinder_template(max(12, min(radial, 18)))
            nv_c = len(cyl_v)
            all_v = []
            all_f = []
            all_c = []
            stub_len = 0.92
            stub_r = 0.056
            base_col = np.array([0.74, 0.80, 0.88, 0.82], dtype=np.float32)
            tip_col = np.array([0.56, 0.72, 0.96, 0.86], dtype=np.float32)
            for ai, uv, order in ovs:
                p0 = self._coords[ai]
                u = np.asarray(uv, dtype=np.float64)
                un = float(np.linalg.norm(u))
                if un < 1e-6:
                    continue
                u = u / un
                ref = np.array([0.0, 1.0, 0.0]) if abs(u[1]) < 0.85 else np.array([1.0, 0.0, 0.0])
                e1 = np.cross(u, ref)
                e1 /= max(1e-9, float(np.linalg.norm(e1)))
                e2 = np.cross(u, e1)
                verts = (
                    p0[None, :]
                    + (cyl_v[:, 0:1] * stub_r) * e1[None, :]
                    + (cyl_v[:, 1:2] * stub_r) * e2[None, :]
                    + (cyl_v[:, 2:3] * stub_len) * u[None, :]
                )
                col_arr = np.empty((nv_c, 4), dtype=np.float32)
                half = nv_c // 2
                col_arr[:half] = base_col
                col_arr[half:] = tip_col
                for offset in {1: (0,), 2: (-0.08, 0.08), 3: (-0.14, 0, 0.14), 15: (-0.08, 0.08)}[order]:
                    all_f.append(cyl_f + len(all_v) * nv_c)
                    all_v.append(verts + offset * e1)
                    all_c.append(col_arr)
            if all_v:
                self._mesh_open_bonds = self.scene.visuals.Mesh(
                    vertices=np.vstack(all_v).astype(np.float32),
                    faces=np.vstack(all_f).astype(np.int32),
                    vertex_colors=np.vstack(all_c),
                    shading=None,
                )
                self._set_light(self._mesh_open_bonds, 0.48, 0.52, 0.35, 30.0)
                self._mesh_open_bonds.set_gl_state("translucent", depth_test=True, depth_mask=True)
                self._mesh_open_bonds.order = 1
                self.view.add(self._mesh_open_bonds)

        if self._label_mode != "off":
            self._build_labels()
        else:
            self._clear_labels()
        self._draw_selection()
        self.canvas.update()

    # ── 三维原子标签（与查看画布对齐：缩放自适应字号 + 按原子明暗自动高对比字色）──
    @property
    def label_mode(self) -> str:
        return getattr(self, "_label_mode", "off")

    @property
    def _labels_on(self) -> bool:
        return self.label_mode != "off"

    def set_label_mode(self, mode: str) -> None:
        norm = mode if mode in ("off", "index", "symbol_index") else "off"
        self._label_mode = norm
        if norm == "off":
            self._clear_labels()
            self.canvas.update()
        else:
            self._build_labels()

    def show_labels(self, on: bool) -> None:
        self.set_label_mode("symbol_index" if on else "off")

    def _clear_labels(self) -> None:
        vis = getattr(self, "_labels", None)
        if vis is not None:
            try:
                vis.parent = None
            except Exception:  # noqa: BLE001
                pass
            self._labels = None

    def _adaptive_label_font_size(self, *, base: float = 9.0) -> float:
        w, h = self.canvas.size
        px_span = float(min(max(1, w), max(1, h)))
        sf = max(0.5, float(getattr(self.view.camera, "scale_factor", 10.0) or 10.0))
        px_per_ang = px_span / sf
        app_ov, _ = self._resolved_appearance()
        atom_sc = float(app_ov.get("atom_scale", 1.25))
        raw = base * (px_per_ang / 72.0) * max(0.70, min(1.20, atom_sc))
        clamped = max(2.0, min(14.0, raw))
        return round(clamped * 2.0) * 0.5

    def _sync_label_sizes(self) -> None:
        vis = getattr(self, "_labels", None)
        if vis is None:
            return
        fs = self._adaptive_label_font_size(base=9.0)
        if abs(fs - float(getattr(self, "_label_font_size", 9.0))) >= 0.45:
            self._label_font_size = fs
            try:
                vis.font_size = fs
            except Exception:  # noqa: BLE001
                pass

    def _build_labels(self) -> None:
        from . import geometry

        self._clear_labels()
        if self._label_mode == "off" or not len(self._coords):
            return
        vis_idx = [i for i in range(len(self._symbols)) if i not in self.display_hidden()]
        if not vis_idx:
            self.canvas.update()
            return
        if self._label_mode == "index":
            texts = [str(i + 1) for i in vis_idx]
        else:
            texts = [f"{self._symbols[i]}{i + 1}" for i in vis_idx]
        app_ov, _ = self._resolved_appearance()
        overrides = app_ov.get("color_overrides") or {}
        scheme = str(app_ov.get("scheme", "bright"))
        mono_raw = app_ov.get("mono_color")
        mono = tuple(int(c) for c in mono_raw[:3]) if mono_raw else None
        label_colors = []
        for idx in vis_idx:
            s = self._symbols[idx]
            rgb = geometry.display_color(s, color_overrides=overrides, scheme=scheme, mono=mono)
            lum = 255.0 * (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2])
            label_colors.append((1.0, 1.0, 1.0, 1.0) if lum < 145 else (0.06, 0.09, 0.16, 1.0))
        self._label_font_size = self._adaptive_label_font_size(base=9.0)
        try:
            self._labels = self.scene.visuals.Text(
                pos=self._coords[vis_idx],
                text=texts,
                color=self.np.array(label_colors, dtype=self.np.float32),
                font_size=self._label_font_size,
                bold=True,
                anchor_x="center",
                anchor_y="center",
                depth_test=False,
            )
            self._labels.order = 12
            self.view.add(self._labels)
        except Exception:  # noqa: BLE001
            self._labels = None
        self.canvas.update()

    def _create_axes_overlay(self):
        """编辑器左下角实时联动 XYZ 坐标轴（复用 display.AxesOverlay 单一实现）。"""
        try:
            from core import settings
            from display import AxesOverlay
            ov = AxesOverlay(self.canvas.native)
            ov.move(10, max(0, self.canvas.native.height() - ov.height() - 10))
            ov.setVisible(bool(settings.get("show_axes", True)))
            return ov
        except Exception:  # noqa: BLE001
            return None

    def _on_canvas_resize(self, _event=None):
        ov = getattr(self, "_axes_overlay", None)
        if ov is not None:
            ov.move(10, max(0, self.canvas.native.height() - ov.height() - 10))
            ov.raise_()
            ov.sync_from_view(self.view)
        self._sync_label_sizes()
        if hasattr(self, "_gimbal_refresh_on_view_change"):
            self._gimbal_refresh_on_view_change()

    def _set_light(self, mesh, ambient: float, diffuse: float, specular: float,
                   shininess: float = 50.0) -> None:
        """MatCap 光照：严格对齐当前统一骨架样式材质与背景深度雾。"""
        from vendor.orcaview.lighting import apply_matcap
        app, mat = self._resolved_appearance()
        bg_hex = str(app.get("bg", "#FFFFFF"))
        bg_rgb = self.Color(bg_hex).rgb if bg_hex else (1.0, 1.0, 1.0)
        depth_cue = 0.25 if app.get("publication") else 0.0
        apply_matcap(
            mesh, self.view.camera,
            spec_scale=max(0.0, min(1.0, float(specular))),
            depth_cue=depth_cue,
            background=tuple(float(x) for x in bg_rgb[:3]),
            material=mat,
        )

    def _refresh_lighting(self) -> None:
        """视角变化后同步左下角 XYZ 坐标轴、缩放自适应标签字号并重绘。"""
        from vendor.orcaview.lighting import refresh_headlight
        for m in (self._mesh_atoms, self._mesh_bonds):
            if m is not None:
                refresh_headlight(m, self.view.camera)
        ov = getattr(self, "_axes_overlay", None)
        if ov is not None:
            ov.sync_from_view(self.view)
        self._sync_label_sizes()
        self.canvas.update()

    def _fit_camera(self) -> None:
        """把整个结构框进视野（初始 / R 键）；空画布时标定默认 8 Å 视野以便自由点选放原子。"""
        cam = self.view.camera
        if not len(self._coords):
            cam.center = (0.0, 0.0, 0.0)
            cam.scale_factor = 8.0
            cam.set_view(35.0, -12.0)
            self._refresh_lighting()
            return
        cam.set_view(35.0, -12.0)
        from vendor.orcaview.camera import fit_view_to_coords
        app_ov, _ = self._resolved_appearance()
        scale = float(app_ov.get("atom_scale", 1.25))
        fit = fit_view_to_coords(self.view, self._coords, self._atom_radii * scale)
        if fit is None:
            center = self._coords.mean(axis=0)
            span = self._coords.max(axis=0) - self._coords.min(axis=0)
            radius = 0.5 * float(self.np.linalg.norm(span)) + 1.5
            cam.center = tuple(center.tolist())
            cam.scale_factor = max(radius * 2.6, 6.0)
        else:
            center, sf = fit
            cam.center = tuple(float(v) for v in center)
            cam.scale_factor = sf
        self._refresh_lighting()

    def _clear_selection_marks(self) -> None:
        for m in self._marks:
            m.parent = None
        self._marks = []

    def _draw_selection(self) -> None:
        """选中高亮 + 原子群高亮 + 冻结原子持久冰蓝锁环标识（不依赖原子群面板打开）。"""
        from core.atom_groups import frozen_atom_indices

        self._clear_selection_marks()
        self._refresh_builder()
        if self.gimbal_active():
            self._update_gimbal()
        picks = self.measure_picks if self.measure_mode else self._selected
        sel = [i for i in picks if 0 <= i < len(self._symbols) and i not in self.display_hidden()]
        group_dock = getattr(self, "_group_dock", None)
        if group_dock is not None:
            groups = group_dock.widget().highlighted_indices()
            highlighted = sorted(groups - self.display_hidden() - set(sel))
            if highlighted:
                self._marks.append(self._draw_atom_halo(highlighted, GROUP_HALO_COLOR, GROUP_HALO_CORE, 1.62))
        frozen = sorted(
            i for i in frozen_atom_indices(self.struct.atom_groups, len(self._symbols))
            if i not in self.display_hidden()
        )
        if frozen:
            cage = self._draw_frozen_cage(frozen)
            if cage is not None:
                self._marks.append(cage)
        if sel:
            self._marks.append(self._draw_atom_halo(sel, HALO_COLOR, HALO_CORE, 1.62))
        self.canvas.update()

    def _draw_frozen_cage(self, indices):
        """在已冻结原子外绘制克制清晰的冰蓝双正交锁环（与选中光晕叠加亦清晰可辨）。"""
        if not indices or not len(self._coords):
            return None
        np = self.np
        app_ov, _ = self._resolved_appearance()
        atom_scale = float(app_ov.get("atom_scale", 1.25))
        n_seg = 24
        angles = np.linspace(0.0, 2.0 * np.pi, n_seg, endpoint=False)
        ca, sa = np.cos(angles), np.sin(angles)
        next_i = (np.arange(n_seg) + 1) % n_seg
        # 两条正交球面大圆（XY 与 XZ）构成轻盈锁环，任意视角下均清晰可见
        r_xy = np.stack([ca, sa, np.zeros_like(ca)], axis=1)
        r_xz = np.stack([ca, np.zeros_like(ca), sa], axis=1)
        unit_segs = np.vstack([
            np.stack([r_xy, r_xy[next_i]], axis=1).reshape(-1, 3),
            np.stack([r_xz, r_xz[next_i]], axis=1).reshape(-1, 3),
        ])
        radii = (self._atom_radii[indices] * atom_scale * 1.28)[:, None, None]
        centers = self._coords[indices][:, None, :]
        pts = (unit_segs[None, :, :] * radii + centers).reshape(-1, 3).astype(np.float32)
        try:
            line = self.scene.visuals.Line(
                pos=pts,
                color=FROZEN_CAGE_COLOR,
                width=1.8,
                connect="segments",
                antialias=True,
            )
            line.set_gl_state("translucent", depth_test=True, depth_mask=False)
            line.order = 6
            self.view.add(line)
            return line
        except Exception:  # noqa: BLE001
            return None

    def _draw_atom_halo(self, indices, color, core, scale):
        from vendor.orcaview.lighting import apply_halo
        from . import geometry

        tpl_v, tpl_f = geometry.icosphere(3)
        nv = len(tpl_v)
        radii = (self._atom_radii[indices] * scale)[:, None, None]
        centers = self._coords[indices][:, None, :]
        verts = (tpl_v[None, :, :] * radii + centers).reshape(-1, 3)
        faces = (tpl_f[None, :, :] + (self.np.arange(len(indices)) * nv)[:, None, None]).reshape(-1, 3)
        mark = self.scene.visuals.Mesh(
            vertices=verts, faces=faces,
            color=(*color, 1.0), shading=None)
        halo = apply_halo(mark, color=color, core=core, alpha=0.80)
        halo._skip_auto_normals = True
        halo.set_normals_fast(
            self.np.tile(tpl_v[tpl_f].astype(self.np.float32).reshape(-1, 3), (len(indices), 1)))
        self.view.add(mark)
        return mark

    def _setup_hover_label(self):
        QtW, QtC, _ = _qt()
        native = self.canvas.native
        label = QtW.QLabel(native)
        label.setAttribute(QtC.Qt.WA_TransparentForMouseEvents)
        label.setStyleSheet(
            "QLabel { background: #172B40; color: white; border-radius: 4px;"
            " padding: 3px 6px; font-size: 12px; }")
        label.hide()
        self._hover_label = label

        class HoverFilter(QtC.QObject):
            def eventFilter(_filter, watched, event):
                if event.type() in (QtC.QEvent.Leave, QtC.QEvent.Hide):
                    self._clear_hover()
                return False

        self._hover_filter = HoverFilter(native)
        native.installEventFilter(self._hover_filter)
        native.setMouseTracking(True)

    def _clear_hover(self):
        self._hover_label.hide()
        for visual in (self._hover_mark, self._preview_line):
            if visual is not None:
                visual.parent = None
        self._hovered_atom = self._hover_mark = self._preview_line = None

    def _update_hover(self, pos, modifiers=()):
        idx = self._pick(pos, exact=True)
        placing = self._place_mode == "element" and not _is_alt(modifiers)
        deleting = self._atom_tool == "delete_atom"
        guide = self._pick_open_valence(pos) if (placing or deleting) and idx is None else None
        if idx is None and guide is None:
            self._clear_hover()
            return
        anchor = idx if idx is not None else self.struct.bond_sites[guide][0]
        if self._hovered_atom != anchor:
            self._clear_hover()
            self._hover_mark = self._draw_atom_halo([anchor], (1.0, 0.58, 0.08), (1.0, 0.88, 0.55), 1.34)
            self._hovered_atom = anchor
        caption = f"{self._symbols[anchor]}{anchor + 1}"
        if deleting and idx is None and guide is not None:
            caption = tr("删除 {atom} 的未连接空键", atom=f"{self._symbols[anchor]}{anchor + 1}")
        elif deleting and idx is not None:
            caption = tr("删除原子 {atom}", atom=f"{self._symbols[anchor]}{anchor + 1}")
        elif self._atom_tool == "new_h":
            caption += tr(" · 增加新的氢")
        elif self._place_mode == "element":
            if idx is not None and (self.struct.symbol(idx) != "H" or not placing):
                caption += tr(" → {el}（原位替换）", el=self._active_element)
            elif idx is not None:
                caption += tr(" → {el}（沿键延伸）", el=self._active_element)
            elif guide is not None:
                caption += tr(" → {el}（沿空键连接）", el=self._active_element)
        # Hover indicates an existing atom or site only. Never draw a new
        # bond into empty space when no placement has been confirmed.
        if self._preview_line is not None:
            self._preview_line.parent = None
            self._preview_line = None
        label = self._hover_label
        if label.text() != caption:
            label.setText(caption)
            label.adjustSize()
        label.raise_()
        label.show()
        native = self.canvas.native
        x, y = map(int, pos)
        label.move(max(0, min(x + 14, native.width() - label.width())),
                   max(0, min(y + 16, native.height() - label.height())))

    # ── 相机工具（复用 vispy TurntableCamera 自带换算，避免手写投影）──
    def _screen_dist_to_world(self, dp):
        """屏幕像素位移 -> 世界位移（照搬 vispy TurntableCamera 平移换算）。"""
        cam = self.view.camera
        norm = float(self.np.mean(self.view.size))
        dist = self.np.asarray(dp, dtype=self.np.float64) / norm * cam.scale_factor
        dist[1] *= -1
        dx, dy, dz = cam._dist_to_trans(dist)
        ff = cam._flip_factors
        up, forward, right = cam._get_dim_vectors()
        wx, wy, wz = right * dx + forward * dy + up * dz
        return self.np.array([ff[0] * wx, ff[1] * wy, ff[2] * wz], dtype=self.np.float64)

    def _get_projection_snapshot(self):
        """按 (相机变换矩阵签名, 坐标版本, 隐藏集) 缓存全量原子屏幕投影与 32×32 px 空间网格桶（P2-2.2 & Invariant #5）。"""
        ref_mesh = self._mesh_atoms if self._mesh_atoms is not None else getattr(self, "_mesh_atoms_ghost", None)
        n = len(self._coords)
        if n == 0:
            return None
        if ref_mesh is not None:
            transform = ref_mesh.get_transform(map_from="scene", map_to="canvas")
        else:
            scene_obj = getattr(getattr(self, "view", None), "scene", None)
            transform = getattr(scene_obj, "transform", None)
            if transform is None:
                return None
        b4 = self.np.array(
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
            dtype=self.np.float64,
        )
        raw_basis = transform.map(b4)
        hidden_sig = frozenset(self.display_hidden())
        topo_ver = getattr(self, "_topo_version", 0)
        cache_key = (topo_ver, n, id(ref_mesh), hidden_sig, raw_basis.tobytes())
        if getattr(self, "_proj_cache_key", None) == cache_key:
            cached = getattr(self, "_proj_cache_data", None)
            if cached is not None:
                return cached

        bw = raw_basis[:, 3:4]
        bw_safe = self.np.where(self.np.abs(bw) > 1e-9, bw, 1.0)
        basis = raw_basis[:, :3] / bw_safe
        pixel_scale, _, depth_scale = self.np.linalg.norm(basis[1:] - basis[0], axis=0)
        pixel_scale = max(float(pixel_scale), 1e-6)
        depth_scale = float(depth_scale)

        raw_proj = transform.map(self._coords)
        w = raw_proj[:, 3]
        # Invariant #5: 透视/正交齐次坐标除以 w 后严格剔除 w <= 0 相机后方点
        valid_w = w > 1e-6
        safe_w = self.np.where(valid_w, w, 1.0)
        projected = raw_proj[:, :3] / safe_w[:, None]
        radii_px = self._atom_radii * pixel_scale

        vis_mask = valid_w.copy()
        if hidden_sig:
            for hi in hidden_sig:
                if 0 <= hi < n:
                    vis_mask[hi] = False

        vis_indices = self.np.flatnonzero(vis_mask)
        screen_pts = [
            (int(i), float(projected[i, 0]), float(projected[i, 1]))
            for i in vis_indices
        ]
        px_map = {i: (sx, sy) for i, sx, sy in screen_pts}

        buckets: dict[tuple[int, int], list[int]] = {}
        if len(vis_indices) > 0:
            bx_arr = self.np.floor(projected[vis_indices, 0] / 32.0).astype(self.np.int64)
            by_arr = self.np.floor(projected[vis_indices, 1] / 32.0).astype(self.np.int64)
            for k_i, atom_i in enumerate(vis_indices):
                cell = (int(bx_arr[k_i]), int(by_arr[k_i]))
                lst = buckets.get(cell)
                if lst is None:
                    buckets[cell] = [int(atom_i)]
                else:
                    lst.append(int(atom_i))

        max_halo_r = float(max(18.0, float(self.np.max(radii_px) * 1.35))) if n > 0 else 18.0
        snap = {
            "ref_mesh": ref_mesh,
            "projected": projected,
            "valid_w": valid_w,
            "vis_mask": vis_mask,
            "pixel_scale": pixel_scale,
            "depth_scale": depth_scale,
            "radii_px": radii_px,
            "max_halo_r": max_halo_r,
            "screen_pts": screen_pts,
            "px_map": px_map,
            "buckets": buckets,
        }
        self._proj_cache_key = cache_key
        self._proj_cache_data = snap
        return snap

    def _pick(self, pos, *, exact=False, only_hidden=False) -> int | None:
        """按屏幕视半径 + 前景球面最近深度拾取原子（缓存投影 + 32×32 px 空间网格桶加速）。"""
        ref_mesh = self._mesh_atoms if self._mesh_atoms is not None else getattr(self, "_mesh_atoms_ghost", None)
        if ref_mesh is None or not len(self._coords):
            return None
        if only_hidden and not self._hidden:
            return None
        snap = self._get_projection_snapshot()
        if snap is None:
            return None

        projected = snap["projected"]
        valid_w = snap["valid_w"]
        pixel_scale = snap["pixel_scale"]
        depth_scale = snap["depth_scale"]
        radii_px = snap["radii_px"]

        # 大分子常规可见拾取走 32×32 px 空间桶 O(1) 近邻枚举
        if not only_hidden and len(self._coords) > 64:
            buckets = snap["buckets"]
            r_cells = int(self.np.ceil(snap["max_halo_r"] / 32.0)) + 1
            cx = int(self.np.floor(float(pos[0]) / 32.0))
            cy = int(self.np.floor(float(pos[1]) / 32.0))
            cand_list: list[int] = []
            for dx in range(-r_cells, r_cells + 1):
                for dy in range(-r_cells, r_cells + 1):
                    hit_c = buckets.get((cx + dx, cy + dy))
                    if hit_c:
                        cand_list.extend(hit_c)
            if not cand_list:
                return None
            cand = self.np.asarray(cand_list, dtype=self.np.intp)
            d_sub = self.np.hypot(projected[cand, 0] - pos[0], projected[cand, 1] - pos[1])
            r_sub = radii_px[cand]
            direct_loc = self.np.flatnonzero(d_sub <= r_sub)
            if len(direct_loc):
                hit_atoms = cand[direct_loc]
                d_hit = d_sub[direct_loc]
                surface = self.np.sqrt(self.np.maximum(
                    0.0, self._atom_radii[hit_atoms] ** 2 - (d_hit / pixel_scale) ** 2))
                depth = projected[hit_atoms, 2] - surface * depth_scale
                return int(hit_atoms[int(self.np.argmin(depth))])
            if exact:
                return None
            halo_r_sub = self.np.maximum(r_sub * 1.35, 18.0)
            halo_loc = self.np.flatnonzero(d_sub <= halo_r_sub)
            if len(halo_loc) == 0:
                return None
            return int(cand[halo_loc[int(self.np.argmin(d_sub[halo_loc]))]])

        d = self.np.hypot(projected[:, 0] - pos[0], projected[:, 1] - pos[1])
        d[~valid_w] = self.np.inf
        if only_hidden:
            mask = self.np.ones(len(d), dtype=bool)
            for i in self._hidden:
                if 0 <= i < len(d):
                    mask[i] = False
            d[mask] = self.np.inf
        elif self.display_hidden():
            d[[i for i in self.display_hidden() if i < len(d)]] = self.np.inf

        direct = self.np.flatnonzero(d <= radii_px)
        if len(direct):
            surface = self.np.sqrt(self.np.maximum(
                0.0, self._atom_radii[direct] ** 2 - (d[direct] / pixel_scale) ** 2))
            depth = projected[direct, 2] - surface * depth_scale
            return int(direct[self.np.argmin(depth)])
        if exact:
            return None

        halo_r = self.np.maximum(radii_px * 1.35, 18.0)
        halo = self.np.where(d <= halo_r)[0]
        if len(halo) == 0:
            return None
        return int(halo[int(self.np.argmin(d[halo]))])

    def _world_to_px(self, pos):
        p = self.view.scene.transform.map(pos)
        w = p[3] if abs(p[3]) > 1e-9 else 1.0
        return (p[0] / w, p[1] / w)

    def _cursor_world(self, pos):
        """光标指向的世界点（在过 camera.center 的深度面上，作缩放锚点）。"""
        from vendor.orcaview.camera import screen_to_world_delta
        cam = self.view.camera
        center_px = self._world_to_px(cam.center)
        dp = (float(pos[0]) - float(center_px[0]), float(pos[1]) - float(center_px[1]))
        return self.np.asarray(cam.center, dtype=self.np.float64) + screen_to_world_delta(self.view, dp)

    def _pivot(self):
        if not len(self._coords):
            return None
        vis = [i for i in range(len(self._coords)) if i not in self.display_hidden()]
        arr = self._coords[vis] if vis else self._coords
        return arr.mean(axis=0)

    def _rotate(self, dx, dy):
        """左键拖动旋转：在屏幕当前位置原地绕分子自身重心旋转（不闪现回正中）。"""
        from vendor.orcaview.camera import rotate_around_pivot
        rotate_around_pivot(self.view, self._pivot(), -dx * 0.5, -dy * 0.5)
        self._refresh_lighting()
        if hasattr(self, "_gimbal_refresh_on_view_change"):
            self._gimbal_refresh_on_view_change()

    def _roll(self, dx):
        """Ctrl+左键左右拖动：原地绕屏幕视线轴做平面内 2D 滚转（严格不触发缩放）。"""
        from vendor.orcaview.camera import roll_around_pivot
        roll_around_pivot(self.view, self._pivot(), -dx * 0.5)
        self._refresh_lighting()
        if hasattr(self, "_gimbal_refresh_on_view_change"):
            self._gimbal_refresh_on_view_change()

    def _pan(self, cur, last):
        """自由平移相机中心（分子跟随鼠标拖到屏幕任意位置）。"""
        from vendor.orcaview.camera import pan_view
        pan_view(self.view, cur, last)
        self._refresh_lighting()
        if hasattr(self, "_gimbal_refresh_on_view_change"):
            self._gimbal_refresh_on_view_change()


    def _fragment_indices_at(self, pos) -> list[int]:
        """兼容入口：返回光标所在孤立分子（连通分量）的原子序号。"""
        return self._isolated_molecule_at(pos)

    def _begin_atom_translate(self, atom_idx: int, pos) -> bool:
        """开启单原子独立平移（Alt + Shift + 左键正对原子拖动）。"""
        if not (0 <= atom_idx < len(self._coords)):
            return False
        return self._begin_frag_drag("atom_translate", pos, indices=[int(atom_idx)])

    def _begin_frag_drag(self, kind: str, pos, *, indices: list[int] | None = None) -> bool:
        if indices is None:
            indices = self._isolated_molecule_at(pos)
        if not indices:
            return False
        pivot = self._coords[indices].mean(axis=0).astype(self.np.float64)
        self._frag_state = {
            "kind": kind,
            "indices": list(indices),
            "pivot": pivot,
            "rot": self.np.eye(3, dtype=self.np.float64),
            "shift": self.np.zeros(3, dtype=self.np.float64),
        }
        self._gimbal_drag_indices = list(indices)
        self._gimbal_begin_preview()
        self._drag_kind = kind
        return True

    def _step_frag_drag(self, dx: float, dy: float) -> None:
        st = self._frag_state
        if not st:
            return
        from vendor.orcaview.camera import screen_axes_world, screen_to_world_delta
        from .gimbal import _rotation_matrix

        kind = st["kind"]
        if kind in ("atom_translate", "frag_translate"):
            st["shift"] = st["shift"] + screen_to_world_delta(self.view, (dx, dy), anchor=st["pivot"])
        elif kind == "frag_rotate":
            u_right, u_up, _ = screen_axes_world(self.view)
            dR = _rotation_matrix(u_up, dx * 0.5) @ _rotation_matrix(u_right, dy * 0.5)
            st["rot"] = dR @ st["rot"]
        elif kind == "frag_roll":
            if dx:
                _, _, u_out = screen_axes_world(self.view)
                dR = _rotation_matrix(u_out, -dx * 0.5)
                st["rot"] = dR @ st["rot"]

        rot = st["rot"]
        piv = st["pivot"]
        eff_shift = piv - rot @ piv + st["shift"]
        if getattr(self, "_gimbal_preview", None) is None:
            return
        self._gimbal_apply_preview_rt(rot, eff_shift)
        self.canvas.update()

    def _finish_frag_drag(self, *, commit: bool = True) -> None:
        st = self._frag_state
        self._frag_state = None
        if not st:
            return
        rot = st["rot"]
        piv = st["pivot"]
        eff_shift = piv - rot @ piv + st["shift"]
        indices = st["indices"]
        changed = commit and not (
            self.np.allclose(rot, self.np.eye(3), rtol=0, atol=1e-8)
            and self.np.allclose(eff_shift, 0, rtol=0, atol=1e-8)
        )
        kept_meshes = self._gimbal_clear_preview(commit=changed)
        if not changed:
            self.canvas.update()
            return
        atom_label = (
            f"{self.struct.symbol(indices[0])}{indices[0] + 1}"
            if len(indices) == 1 and 0 <= indices[0] < self.struct.n_atoms
            else tr("{n} 个原子", n=len(indices))
        )
        rot_msg = tr("已旋转分子片段（{n} 原子）", n=len(indices))
        msg_map = {
            "atom_translate": tr("已移动原子 {atom}", atom=atom_label),
            "frag_translate": tr("已平移分子片段（{n} 原子）", n=len(indices)),
            "frag_rotate": rot_msg,
            "frag_roll": rot_msg,
        }
        sess = getattr(self, "_symmetry_session", None)
        force_rebuild = bool(sess is not None and sess.is_constraining())
        self._mutate(
            msg_map.get(st["kind"], tr("已调整片段姿态")),
            lambda: self._gimbal_commit_transform(indices, rot, eff_shift),
            keep_selection=True,
            recenter=False,
            rebuild=(force_rebuild or (not kept_meshes)),
        )
        if self.gimbal_active():
            self._update_gimbal()

    def _abort_frag_drag(self) -> None:
        if getattr(self, "_frag_state", None):
            self._finish_frag_drag(commit=False)
            self._end_drag()

    def _zoom_at(self, pos, factor):
        """以光标位置为锚点缩放（SolidWorks 式，非定中心）。"""
        cam = self.view.camera
        p = self._cursor_world(pos)
        center = self.np.asarray(cam.center, dtype=self.np.float64)
        old_scale = max(1e-12, float(cam.scale_factor))
        new_scale = float(self.np.clip(old_scale * float(factor), 1e-3, 1e6))
        eff_factor = new_scale / old_scale
        cam.scale_factor = new_scale
        # 让光标下的点保持不动：center 沿 P 方向收缩/外扩
        cam.center = tuple((p + (center - p) * eff_factor).tolist())
        self._refresh_lighting()
        if hasattr(self, "_gimbal_refresh_on_view_change"):
            self._gimbal_refresh_on_view_change()

    # ── 事件：鼠标 ─────────────────────────────────────────────────────
    def _over_panel(self, pos):
        """Check global hit geometry too. Tool windows are not canvas children."""
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtWidgets import QApplication, QWidget
        from shiboken6 import isValid
        native = getattr(getattr(self, "canvas", None), "native", None)
        if not isinstance(native, QWidget):
            return False
        if not isValid(native):
            return True
        pt = QPoint(round(pos[0]), round(pos[1]))
        if (native.isVisible() and not native.rect().contains(pt)) or native.childAt(pt) is not None:
            return True
        screen = native.mapToGlobal(pt)
        hit = getattr(self,"overlay_hit_test",None)
        if hit is not None and hit(screen):
            return True
        popup = QApplication.activePopupWidget()
        if popup is not None:
            return True  # Dismissing a popup cannot insert an atom.
        if not native.isVisible():
            return False
        # A top-level tool can obscure the canvas even when native mouse
        # capture or a platform compositor makes widgetAt return no child.
        for panel in QApplication.topLevelWidgets():
            if (panel is not native.window() and panel.isVisible()
                    and panel.windowType() in (Qt.Tool, Qt.Popup, Qt.Dialog)
                    and not panel.testAttribute(Qt.WA_TransparentForMouseEvents)
                    and panel.frameGeometry().contains(screen)):
                return True
        for panel in (getattr(self, "_active_popover", None), getattr(self, "_measure_panel", None),
                      getattr(self, "_group_dock", None), getattr(self, "_builder", None),
                      getattr(getattr(self, "_builder", None), "parameters", None)):
            if (isinstance(panel, QWidget) and isValid(panel) and panel.isVisible()
                    and panel.rect().contains(panel.mapFromGlobal(screen))):
                return True
        # Covers sibling panels, their empty margins and floating tool cards.
        target = QApplication.widgetAt(screen)
        if target and target is not native and not target.isAncestorOf(native):
            if not target.testAttribute(Qt.WA_TransparentForMouseEvents):
                return True
        return False

    def _on_mouse_press(self, event, *, is_double_click: bool = False):
        if self._over_panel(event.pos):
            self._clear_hover()
            return
        if (
            getattr(self, "_drag_kind", None) is not None
            or getattr(self, "_gimbal_drag", None)
            or getattr(self, "_frag_state", None)
        ):
            return
        self._clear_hover()
        self._press_button = event.button
        self._press_pos = tuple(event.pos)
        self._drag_last = tuple(event.pos)
        # 万向节激活：左键命中箭头/圆环时进入拖拽（平移/旋转），否则走普通导航
        mods = getattr(event, "modifiers", [])
        ctrl = _is_ctrl(mods)
        shift = _is_shift(mods)
        alt = _is_alt(mods)
        self._press_ctrl = ctrl
        self._press_alt = alt
        ext_pick = getattr(self, "_ext_pick", None)
        if ext_pick is not None:
            if event.button == 1 and shift and not ctrl and not alt:
                self._drag_kind = "pan"
            elif event.button == 3:
                self._drag_kind = "pan"
            elif event.button == 1 and not alt:
                self._drag_kind = "left"
            elif event.button == 2 and ext_pick.get("mode") == "multi":
                self._drag_kind = "right"
            else:
                self._drag_kind = None
                return
            self._grabbed = False
            if self._drag_kind is not None:
                try:
                    self.canvas.native.grabMouse()
                    self._grabbed = True
                except Exception:  # noqa: BLE001
                    self._grabbed = False
            return
        if self.gimbal_active() and event.button == 1 and not ctrl and not shift:
            res = self._gimbal_press(
                tuple(event.pos), alt=alt, is_double_click=is_double_click,
            )
            if res == "popover":
                self._drag_kind = None
                return
            if res == "drag" or self._gimbal_drag:
                self._drag_kind = "gimbal"
                try:
                    self.canvas.native.grabMouse()
                    self._grabbed = True
                except Exception:  # noqa: BLE001
                    self._grabbed = False
                return
            if alt:
                if is_double_click:
                    self.reset_gimbal_anchor()
                    self._drag_kind = None
                    return
                self._drag_kind = "gimbal_alt_pick"
                try:
                    self.canvas.native.grabMouse()
                    self._grabbed = True
                except Exception:  # noqa: BLE001
                    self._grabbed = False
                return
        tool = getattr(self, "_tool_mode", "rotate")
        # 交互规则：
        # - Alt+Shift+左键：正对某个原子时单独平移该原子；未正对原子则无效果
        # - Ctrl+Alt+左键：光标在某个孤立分子（片段）区域时单独旋转该孤立分子；空白处无效果
        # - Ctrl+左键：仅选择（单击多选/取消，拖动拉框追加选择，禁缩放与滚转）
        # - Shift+左键 / 中键 = 平移视图；左键拖动 = 旋转视图；右键拖动 = 框选、单击 = 菜单
        if event.button == 1 and alt and shift and not ctrl:
            atom_idx = self._pick_atom_direct(tuple(event.pos)) if self.struct.n_atoms else None
            if atom_idx is not None:
                self._begin_atom_translate(atom_idx, tuple(event.pos))
            else:
                self._drag_kind = None
                return
        elif event.button == 1 and alt and ctrl and not shift:
            indices = self._isolated_molecule_at(tuple(event.pos)) if self.struct.n_atoms else []
            if indices:
                self._begin_frag_drag("frag_rotate", tuple(event.pos), indices=indices)
            else:
                self._drag_kind = None
                return
        elif event.button == 1 and alt:
            # 除「元素放置模式下 Alt+单击原地替换元素」外，其余未定义 Alt 组合不做任何操作
            if self._place_mode == "element" and not shift and not ctrl:
                self._drag_kind = "left"
            else:
                self._drag_kind = None
                return
        elif event.button == 1 and shift and not ctrl and not alt:
            target = self._resolve_shortcut_fragment_target(tuple(event.pos)) if self.struct.n_atoms else []
            if target:
                self._begin_frag_drag("frag_translate", tuple(event.pos), indices=target)
            else:
                self._drag_kind = "pan"
        elif event.button == 1 and tool == "box":
            self._drag_kind = "box"
            self._sel_mode = "box"
            self._sel_rect = (event.pos[0], event.pos[1], event.pos[0], event.pos[1])
        elif event.button == 1 and tool == "lasso":
            self._drag_kind = "lasso"
            self._sel_mode = "lasso"
            self._sel_lasso = [tuple(event.pos)]
        else:
            self._drag_kind = {1: "left", 2: "right", 3: "pan"}.get(event.button)
        # 抓住鼠标：拖出窗口继续收事件，回来不跳
        self._grabbed = False
        if self._drag_kind is not None:
            try:
                self.canvas.native.grabMouse()
                self._grabbed = True
            except Exception:  # noqa: BLE001
                self._grabbed = False

    def _on_mouse_double_click(self, event):
        if self._over_panel(event.pos):
            self._clear_hover()
            return
        mods = getattr(event, "modifiers", ())
        ctrl = _is_ctrl(mods)
        shift = _is_shift(mods)
        alt = _is_alt(mods)
        # 万向节激活时：Alt+双击重置枢轴，或命中手柄时弹出精确输入浮层
        if self.gimbal_active() and event.button == 1 and not ctrl and not shift:
            if alt:
                self._on_mouse_press(event, is_double_click=True)
                return
            if self._gimbal_has_pending_double_click(tuple(event.pos)) or self._gimbal_hover(tuple(event.pos)):
                self._on_mouse_press(event, is_double_click=True)
                return
        # 普通选择/旋转模式下：双击原子选中所属完整孤立分子（Ctrl+双击追加/取消），双击空白取消选择
        if (
            event.button == 1
            and getattr(self, "_tool_mode", "rotate") == "rotate"
            and not self._place_mode
            and not self._atom_tool
            and not self.measure_mode
            and getattr(self, "_ext_pick", None) is None
            and not shift
            and not alt
        ):
            self._double_click_select(tuple(event.pos), ctrl=ctrl)
            self._drag_kind = None
            self._drag_last = None
            return
        self._on_mouse_press(event, is_double_click=True)

    def _double_click_select(self, pos, *, ctrl: bool = False) -> None:
        import time

        hit = self._pick(pos)
        pre_info = getattr(self, "_last_click_pre_sel", None)
        self._last_click_pre_sel = None
        if hit is None:
            if not ctrl and self._selected:
                self._selected = []
                self._draw_selection()
                self._describe_selection()
            return
        mol = [i for i in self.struct.connected_atoms([hit]) if i not in self.display_hidden()]
        if not mol:
            return
        if ctrl:
            # Qt 双击前先触发过一次 release 单击（可能刚把 hit 取消选中），故按单击前选区判定是否整分子取消
            base_sel = list(self._selected)
            if (
                pre_info is not None
                and (time.monotonic() - pre_info[0]) <= 0.65
                and pre_info[1] == hit
            ):
                base_sel = list(pre_info[2])
            sel_set = set(base_sel)
            if set(mol).issubset(sel_set):
                self._selected = [i for i in base_sel if i not in set(mol)]
            else:
                self._selected = list(base_sel)
                for i in mol:
                    if i not in sel_set:
                        self._selected.append(i)
                        sel_set.add(i)
        else:
            self._selected = mol
        self._draw_selection()
        self._describe_selection()

    def _on_mouse_move(self, event):
        pos = tuple(event.pos)
        buttons = getattr(event, "buttons", None)
        if self._drag_kind is not None and buttons is not None and not buttons:
            if self._drag_kind == "gimbal":
                self._gimbal_release()
            elif self._drag_kind in ("atom_translate", "frag_translate", "frag_rotate", "frag_roll"):
                self._finish_frag_drag(commit=True)
            self._end_drag()
            return
        if self._drag_kind == "gimbal":
            self._gimbal_move(pos, getattr(event, "modifiers", ()))
            return
        if self._drag_kind is None:
            if getattr(self, "_ext_pick", None) is not None:
                self._update_hover(pos, ())
                return
            if self._gimbal_hover(pos):
                if self._hovered_atom is not None:
                    self._clear_hover()
            else:
                self._update_hover(pos, getattr(event, "modifiers", ()))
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
            if self.np.hypot(pos[0] - self._press_pos[0], pos[1] - self._press_pos[1]) > 7.0:
                if self._press_button == 1:
                    mods = getattr(event, "modifiers", ())
                    ctrl = self._press_ctrl or _is_ctrl(mods)
                    if ctrl:
                        ext_pick = getattr(self, "_ext_pick", None)
                        if ext_pick is not None and ext_pick.get("mode") == "multi":
                            self._press_ctrl = True
                            self._drag_kind = "box"
                            self._sel_mode = "box"
                            x0, y0 = self._press_pos
                            self._sel_rect = (x0, y0, pos[0], pos[1])
                            self._draw_sel_overlay()
                            return
                        # Ctrl + 鼠标左右拖动 = 屏幕平面内 2D 滚转（严格禁用上下拖动缩放）
                        self._press_ctrl = True
                        target = self._resolve_shortcut_fragment_target(self._press_pos) if self.struct.n_atoms else []
                        if target:
                            self._begin_frag_drag("frag_roll", self._press_pos, indices=target)
                        else:
                            self._drag_kind = "ctrl_roll"
                    else:
                        self._drag_kind = "rotate"
                else:
                    ext_pick = getattr(self, "_ext_pick", None)
                    if ext_pick is not None and ext_pick.get("mode") != "multi":
                        return
                    # 右键按住拖动 = 拉出蓝色选框批量选中原子（中键/Shift+左键拖动=自由平移）
                    self._drag_kind = "box"
                    self._sel_mode = "box"
                    x0, y0 = self._press_pos
                    self._sel_rect = (x0, y0, pos[0], pos[1])
                    self._draw_sel_overlay()
                    return
        if self._drag_kind in ("rotate", "ctrl_roll", "pan", "atom_translate", "frag_translate", "frag_rotate", "frag_roll") and self._drag_last:
            dx = pos[0] - self._drag_last[0]
            dy = pos[1] - self._drag_last[1]
            size = self.canvas.size
            if not self._grabbed and (abs(dx) > 0.5 * size[0]
                                      or abs(dy) > 0.5 * size[1]):
                self._drag_last = pos
                return
            if self._drag_kind == "rotate":
                self._rotate(dx, dy)
            elif self._drag_kind == "ctrl_roll":
                if dx:
                    self._roll(dx)
            elif self._drag_kind == "pan":
                self._pan(pos, self._drag_last)
            else:
                self._step_frag_drag(dx, dy)
            self._drag_last = pos

    def _draw_sel_overlay(self):
        """把框/套索画成 vispy 世界坐标线（覆盖层）。"""
        if self._sel_overlay is not None:
            self._sel_overlay.parent = None
            self._sel_overlay = None
        pts_screen = []
        if self._sel_mode == "box" and self._sel_rect:
            x0, y0, x1, y1 = self._sel_rect
            pts_screen = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        elif self._sel_mode == "lasso" and len(self._sel_lasso) >= 2:
            pts_screen = self._sel_lasso
        if len(pts_screen) < 2:
            return
        world = []
        for sp in pts_screen:
            try:
                world.append(self._cursor_world(sp))
            except Exception:  # noqa: BLE001
                world.append(self.np.asarray(self.view.camera.center))
        self._sel_overlay = self.scene.visuals.Line(
            pos=self.np.array(world, dtype=self.np.float64),
            color=(0.15, 0.45, 0.96, 1.0), width=2,
            connect="strip")
        self.view.add(self._sel_overlay)
        self.canvas.update()

    def _clear_sel_overlay(self):
        if self._sel_overlay is not None:
            self._sel_overlay.parent = None
            self._sel_overlay = None
        self.canvas.update()

    def _on_mouse_release(self, event):
        pos = tuple(event.pos)
        kind = self._drag_kind
        press_btn = getattr(self, "_press_button", None)
        ev_btn = getattr(event, "button", None)
        if kind is not None and press_btn is not None and ev_btn is not None and ev_btn != press_btn:
            return
        # 先释放 grab 再弹菜单，否则 QMenu 收不到鼠标事件
        self._release_grab()
        if kind == "gimbal":
            if getattr(self, "_gimbal_drag_activated", False):
                self._gimbal_move(pos, getattr(event, "modifiers", ()))
            self._gimbal_release()
            self._drag_kind = None
            self._drag_last = None
            return
        if kind == "gimbal_alt_pick":
            press_pos = getattr(self, "_press_pos", None)
            moved_far = (
                press_pos is not None
                and self.np.hypot(pos[0] - press_pos[0], pos[1] - press_pos[1]) > 7.0
            )
            if not moved_far:
                self._gimbal_alt_click(pos)
            self._drag_kind = None
            self._drag_last = None
            self._press_ctrl = False
            self._press_alt = False
            return
        if kind in ("atom_translate", "frag_translate", "frag_rotate", "frag_roll"):
            if getattr(self, "_drag_last", None) is not None:
                dx = pos[0] - self._drag_last[0]
                dy = pos[1] - self._drag_last[1]
                if dx or dy:
                    self._step_frag_drag(dx, dy)
            self._finish_frag_drag(commit=True)
            self._drag_kind = None
            self._drag_last = None
            self._update_hover(pos, getattr(event, "modifiers", ()))
            return
        press_pos = getattr(self, "_press_pos", None)
        if kind == "box":
            self._select_box(getattr(event, "modifiers", ()))
        elif kind == "lasso":
            self._select_lasso(getattr(event, "modifiers", ()))
        elif kind == "left":
            moved_far = (
                press_pos is not None
                and self.np.hypot(pos[0] - press_pos[0], pos[1] - press_pos[1]) > 7.0
            )
            if not moved_far and not self._over_panel(pos):
                self._click_select(pos, getattr(event, "modifiers", ()))
        elif kind == "right" and not self._over_panel(pos):
            moved_far = (
                press_pos is not None
                and self.np.hypot(pos[0] - press_pos[0], pos[1] - press_pos[1]) > 7.0
            )
            if not moved_far and getattr(self, "_ext_pick", None) is None:
                # 右键菜单跟随光标下的对象：点中原子→原子菜单（无选区时选中该原子，已有选区则保留）；点中空白→空白菜单
                idx = self._pick(pos, exact=True)
                if idx is not None and not self._selected:
                    self._selected = [idx]
                    self._draw_selection()
                self._context_menu(pos, blank=idx is None)
        self._drag_kind = None
        self._drag_last = None
        self._press_ctrl = False
        self._press_alt = False
        self._update_hover(pos, getattr(event, "modifiers", ()))

    def _select_box(self, modifiers=()):
        """方框选中：屏幕矩形内的原子（按住 Ctrl 追加）。"""
        self._clear_sel_overlay()
        if not self._sel_rect:
            return
        x0, y0, x1, y1 = self._sel_rect
        xmin, xmax = min(x0, x1), max(x0, x1)
        ymin, ymax = min(y0, y1), max(y0, y1)
        hit = [i for i, sx, sy in self._screen_positions()
               if xmin <= sx <= xmax and ymin <= sy <= ymax]
        ext_pick = getattr(self, "_ext_pick", None)
        if ext_pick is not None:
            self._press_ctrl = False
            self._sel_mode = None
            self._sel_rect = None
            if ext_pick.get("mode") == "multi" and hit:
                picked = list(ext_pick["picked"])
                for idx in hit:
                    if idx not in picked:
                        picked.append(idx)
                self._apply_external_pick(picked)
            return
        if _is_ctrl(modifiers) or getattr(self, "_press_ctrl", False):
            self._selected = sorted(set(self._selected) | set(hit))
        else:
            self._selected = hit
        self._press_ctrl = False
        self._sel_mode = None
        self._sel_rect = None
        self._draw_selection()
        self._describe_selection()

    def _select_lasso(self, modifiers=()):
        """套索选中：屏幕多边形内的原子（按住 Ctrl 追加）。"""
        self._clear_sel_overlay()
        poly = self._sel_lasso
        self._sel_mode = None
        self._sel_lasso = []
        if len(poly) < 3:
            return
        hit = [i for i, sx, sy in self._screen_positions()
               if _point_in_polygon(sx, sy, poly)]
        if _is_ctrl(modifiers) or getattr(self, "_press_ctrl", False):
            self._selected = sorted(set(self._selected) | set(hit))
        else:
            self._selected = hit
        self._press_ctrl = False
        self._draw_selection()
        self._describe_selection()

    def _release_grab(self):
        if getattr(self, "_grabbed", False):
            try:
                self.canvas.native.releaseMouse()
            except Exception:  # noqa: BLE001
                pass
        self._grabbed = False

    def _end_drag(self):
        if getattr(self, "_frag_state", None):
            self._finish_frag_drag(commit=True)
        self._release_grab()
        self._drag_kind = None
        self._drag_last = None
        self._press_ctrl = False
        self._press_alt = False

    def _on_wheel(self, event):
        if getattr(event,"pos",None) is not None and self._over_panel(event.pos):
            return
        if (getattr(self, "_gimbal_drag", None)
                or getattr(self, "_frag_state", None)
                or getattr(self, "_gimbal_popover", None) is not None):
            return
        # vispy 的 event.delta 常是 numpy 数组；直接 `dy > 0` 会抛
        # "truth value of an array is ambiguous"，滚轮事件被吞（实测踩过）。
        delta = getattr(event, "delta", (0.0, 1.0))
        try:
            arr = self.np.asarray(delta, dtype=float).ravel()
            dy = float(arr[-1]) if arr.size else 0.0
            # Qt 6 在 Windows 下按住 Alt 滚动纵向滚轮时可能将增量映射到水平分量 arr[0]
            step_delta = (
                float(arr[1]) if (arr.size >= 2 and abs(arr[1]) > 1e-9)
                else (float(arr[0]) if arr.size >= 1 else 0.0)
            )
        except Exception:  # noqa: BLE001
            dy = 0.0
            step_delta = 0.0
        mods = getattr(event, "modifiers", ())
        if (self.gimbal_active()
                and getattr(self, "_gimbal_selected_part", None) is not None
                and _is_alt(mods)):
            if abs(step_delta) > 1e-9:
                part = self._gimbal_selected_part
                prev_part = getattr(self, "_gimbal_wheel_part", None)
                accum = float(getattr(self, "_gimbal_wheel_accum", 0.0))
                if prev_part != part or (accum != 0.0 and (accum > 0.0) != (step_delta > 0.0)):
                    accum = 0.0
                accum += step_delta
                notches = int(accum)  # 向零截断：每累计满 1 个刻度（120 Qt units = 1.0 VisPy unit）触发一次步进
                if notches != 0:
                    accum -= float(notches)
                    clamped = max(-12, min(12, notches))
                    self._gimbal_nudge_selected(clamped, fine=_is_shift(mods))
                self._gimbal_wheel_part = part
                self._gimbal_wheel_accum = accum
            return
        if dy == 0.0:
            return
        from core import settings as _settings
        invert = bool(_settings.get("mouse_invert_zoom", False))
        speed = float(self.np.clip(float(_settings.get("mouse_zoom_speed", 1.0) or 1.0), 0.4, 2.5))
        base = 0.80 ** speed
        zoom_in = (dy < 0) if invert else (dy > 0)
        factor = base if zoom_in else (1.0 / base)
        self._zoom_at(tuple(event.pos), factor)

    # ── 自由放置原子 / 环（支持从零构建与双向编辑）────────────────────
    def _neighbor_directions(self, center_idx, bonds=None):
        center = self.np.asarray(self.struct.atoms[center_idx].position)
        bonds = self.struct.bonds() if bonds is None else bonds
        return [
            self.np.asarray(self.struct.atoms[bond.j if bond.i == center_idx else bond.i].position) - center
            for bond in bonds if center_idx in (bond.i, bond.j)
        ]

    def _free_valence_direction(self, idx: int, *, occupied=None, coordination=None):
        """保留已成键坐标，在与邻居拟合的构型中选择下一成键方向。"""
        np = self.np
        occupied = self._neighbor_directions(idx) if occupied is None else occupied
        coordination = coordination or len(occupied) + 1
        chem = _chemistry()
        geom = chem.default_attachment_geometry(self.struct.symbol(idx), coordination)
        free = chem.free_coordination_directions(geom, occupied) if geom else []
        if free:
            return np.asarray(free[0])

        # 超过模板范围仍可手动成键，选择离现有键最远的方向。
        vectors = np.asarray(occupied, dtype=float).reshape(-1, 3)
        lengths = np.linalg.norm(vectors, axis=1)
        vectors = vectors[lengths > 1e-8] / lengths[lengths > 1e-8, None]
        if not len(vectors):
            return np.array([1.0, 0.0, 0.0])
        indices = np.arange(96)
        z = 1.0 - 2.0 * (indices + 0.5) / len(indices)
        theta = indices * np.pi * (3.0 - np.sqrt(5.0))
        radius = np.sqrt(1.0 - z * z)
        candidates = np.column_stack((radius * np.cos(theta), radius * np.sin(theta), z))
        return candidates[np.argmin((candidates @ vectors.T).max(axis=1))]

    def _add_placed_atom(self, symbol, position, anchor=None, order=1):
        """只有点击原子或空键时建立显式连接。"""
        from .model import covalent_radius

        new_idx = self.struct.add_atom(symbol, *position)
        new_radius = covalent_radius(symbol)
        for idx, atom in enumerate(self.struct.atoms[:-1]):
            if idx == anchor:
                self.struct.add_bond(idx, new_idx, order)
            elif 0.4 <= self.struct.distance(idx, new_idx) <= 1.2 * (new_radius + covalent_radius(atom.symbol)):
                self.struct.remove_bond(idx, new_idx)
        return new_idx

    def _complete_placement(self, idx, incoming_direction=None, site=0):
        if self._placement_fill == "bare":
            return
        chem = _chemistry()
        fragment = chem.ELEMENT_FRAGMENTS[self._active_fragment]
        directions = chem.align_geom_to_bond(fragment.geometry, incoming_direction, site=site)
        orders = list(fragment.orders)
        if incoming_direction is not None and orders:
            orders.pop(site)
        for direction, order in zip(directions, orders):
            if self._placement_fill == "hydrogens" and order == 1 and self.struct.symbol(idx) != "H":
                self._cap_with_hydrogens(idx, [direction])
            else:
                self.struct.add_open_valences(idx, [direction], order)

    def _cap_with_hydrogens(self, idx, directions):
        center = self.np.asarray(self.struct.atoms[idx].position)
        length = self._ideal_bond_len(self.struct.symbol(idx), "H")
        for direction in directions:
            self._add_placed_atom("H", center + self.np.asarray(direction) * length, idx)

    def _set_coordination_guides(self, atom_idx, geom):
        chem = _chemistry()
        occupied = self._neighbor_directions(atom_idx)
        directions = chem.free_coordination_directions(geom, occupied)

        def apply():
            self.struct.clear_open_valences(atom_idx)
            self.struct.add_open_valences(atom_idx, directions)

        self._mutate(tr("构型 · {name}", name=shape_name(geom)), apply,
                     keep_selection=True)

    def _replace_elements(self, indices, symbol, frag_key: str | None = None):
        from .modeling_ops import replace_elements_with_remap

        sess = getattr(self, "_symmetry_session", None)
        if sess is not None and sess.is_constraining() and self.struct.n_atoms:
            syms = [a.symbol for a in self.struct.atoms]
            coords = self.np.array([a.position for a in self.struct.atoms], dtype=self.np.float64)
            indices = sess.expand_indices(syms, coords, list(indices))
        target_ids = list(indices)

        def apply():
            new_struct, old_to_new = replace_elements_with_remap(
                self.struct, target_ids, symbol, frag_key=frag_key
            )
            self.struct = new_struct
            self._hidden = {
                old_to_new[i] for i in self._hidden if i in old_to_new
            }

        if frag_key and frag_key != "bare" and frag_key in _chemistry().ELEMENT_FRAGMENTS:
            msg = tr("替换为 {symbol}（{shape}）", symbol=symbol, shape=shape_name(frag_key))
        else:
            msg = tr("改元素为 {symbol}", symbol=symbol)
        self._mutate(msg, apply)


    def _ideal_bond_len(self, sym1: str, sym2: str) -> float:
        from .model import covalent_radius
        return max(0.95, min(2.6, covalent_radius(sym1) + covalent_radius(sym2)))

    def _pick_open_valence(self, pos) -> int | None:
        """拾取光标点中的未连接自由价空键（返回 struct.open_valences 的下标，容差 14 px）。"""
        ovs = getattr(self.struct, "open_valences", ())
        if not ovs or not len(self._coords):
            return None
        np = self.np
        p = np.asarray(pos, dtype=float)
        best_i = None
        best_d = 14.0
        for idx, (ai, uv) in enumerate(ovs):
            if ai in self._hidden or not (0 <= ai < len(self._coords)):
                continue
            p0 = self._coords[ai]
            p1 = p0 + np.asarray(uv, dtype=float) * 0.92
            s0 = np.asarray(self._world_to_px(p0), dtype=float)
            s1 = np.asarray(self._world_to_px(p1), dtype=float)
            ab = s1 - s0
            ab2 = float(np.dot(ab, ab))
            if ab2 < 4.0:
                continue
            # 避开原子球心附近（t < 0.25 归原子拾取），优先命中空键杆体与末端
            t = float(np.clip(np.dot(p - s0, ab) / ab2, 0.25, 1.05))
            proj = s0 + min(t, 1.0) * ab
            dist = float(np.linalg.norm(p - proj))
            if dist < best_d:
                best_d = dist
                best_i = idx
        return best_i

    def _placement_target(self, pos, hit_idx, ov_idx, *, center=None):
        sym = self._active_element
        fragment = _chemistry().ELEMENT_FRAGMENTS[self._active_fragment]
        allowed = fragment.orders or (1,)
        if ov_idx is None and hit_idx is not None:
            candidates = [k for k, (idx, _, _) in enumerate(self.struct.bond_sites) if idx == hit_idx]
            ov_idx = next((k for k in candidates if self.struct.bond_sites[k][2] in allowed),
                          candidates[0] if candidates else None)
        order = allowed[0]
        site = 0
        anchor = hit_idx
        direction = None
        replaced_h = None
        if ov_idx is not None:
            anchor, direction, order = self.struct.bond_sites[ov_idx]
            # A free bond indicates a direction and a preferred order, not a
            # constraint. Keep compatible orders and use the new template otherwise.
            if order in allowed:
                site = allowed.index(order)
            else:
                order = allowed[0] if allowed[0] != 15 else 1
            direction = self.np.asarray(direction)
        elif anchor is not None:
            if self.struct.symbol(anchor) == "H" and sym != "H":
                neighbors = self.struct.neighbors(anchor)
                if len(neighbors) == 1:
                    center = self.np.asarray(self.struct.atoms[neighbors[0]].position)
                    delta = self.np.asarray(self.struct.atoms[anchor].position) - center
                    length = self.np.linalg.norm(delta)
                    if length > 1e-8:
                        replaced_h, anchor = anchor, neighbors[0]
                        direction = delta / length
            if direction is None:
                direction = self._free_valence_direction(anchor)

        if anchor is not None and (sym == "H" or self.struct.symbol(anchor) == "H"):
            order = 1
        if anchor is not None:
            anchor_pos = self.np.asarray(self.struct.atoms[anchor].position)
            position = anchor_pos + direction * self._ideal_bond_len(self.struct.symbol(anchor), sym)
        elif center is not None:
            position = center
        else:
            position = self._cursor_world(pos) if pos is not None else self.np.zeros(3)
        if not self.np.all(self.np.isfinite(position)):
            raise ValueError(tr("无法确定放置位置。"))
        return anchor, direction, position, replaced_h, ov_idx, site, order

    def _place_element_at(self, pos=None, *, center=None, hit_idx=None, ov_idx=None, replace=False):
        sym = self._active_element
        if replace or (
            sym == "H"
            and hit_idx is not None
            and ov_idx is None
            and self.struct.symbol(hit_idx) != "H"
        ):
            if hit_idx is not None:
                self._replace_elements([hit_idx], sym, frag_key=getattr(self, "_active_fragment", "bare"))
            return
        try:
            anchor, direction, position, replaced_h, ov_idx, site, order = self._placement_target(
                pos, hit_idx, ov_idx, center=center)
        except ValueError as error:
            self._status(str(error))
            return
        was_empty = not self.struct.n_atoms

        def apply():
            from core import settings as _settings
            from .vsepr_math import relax_vsepr_around_center

            had_ov = ov_idx is not None
            if had_ov:
                self.struct.remove_open_valence(ov_idx)
            attach_to = anchor
            if replaced_h is not None:
                removed = self._remove_atoms([replaced_h])
                attach_to -= sum(i < attach_to for i in removed)
            new_idx = self._add_placed_atom(sym, position, attach_to, order)
            self._complete_placement(new_idx, tuple(direction) if direction is not None else None, site)
            sess = getattr(self, "_symmetry_session", None)
            sym_active = bool(sess is not None and sess.is_constraining())
            if sym_active:
                from .symmetry_edit import align_completion_to_mirror
                align_completion_to_mirror(sess.frame, self.struct, attach_to, new_idx)
            if (
                attach_to is not None
                and replaced_h is None
                and not had_ov
                and not sym_active
                and bool(_settings.get("vsepr_auto_relax", True))
            ):
                relax_vsepr_around_center(self.struct, attach_to, new_neighbor_idx=new_idx)

        label = shape_name(self._active_fragment)
        if replaced_h is not None:
            msg = tr("已用 {sym} 取代氢原子", sym=sym)
        elif center is not None:
            msg = tr("已在选区几何中心放置 {sym}，{label}", sym=sym, label=label)
        else:
            msg = tr("已放置 {sym}，{label}", sym=sym, label=label) if anchor is None else tr("已连接 {sym}", sym=sym)
        self._mutate(msg, apply, recenter=False)
        if was_empty:
            self._fit_camera()


    def _place_ring_at(self, pos=None, *, center=None, anchor_idx: int | None = None, ov_idx: int | None = None):
        """锁定点击位置，缓存未就绪时在后台生成片段。"""
        from core.tasks import run_in_background

        from . import ring_library
        if self._fragment_loading is not None:
            self._status(tr("正在为 {name} 生成三维结构…", name=self._fragment_loading[0]))
            return
        name, smi = active_fragment_name(self), self._active_ring_smi
        if center is not None:
            world_pos = center
        else:
            world_pos = (self._cursor_world(pos) if pos is not None and anchor_idx is None
                         and ov_idx is None else self.np.zeros(3))
        if smi.startswith("custom:"):
            from .fragment_library import FragmentLibrary
            try:
                custom = FragmentLibrary().structure(smi)
            except ValueError as exc:
                self._status(str(exc))
                return
            self._apply_ring_placement(custom, name, world_pos, anchor_idx, ov_idx)
            return
        ready = ring_library.get_ready_structure(smi)
        if ready is not None:
            self._apply_ring_placement(ready, name, world_pos, anchor_idx, ov_idx)
            return

        coords_at_request = self._coords
        request = (name,)
        self._fragment_loading = request
        self._status(tr("正在为 {name} 生成三维结构…", name=name))

        def done(frag, error):
            if self._fragment_loading is not request:
                return
            self._fragment_loading = None
            if self._closed:
                return
            if self._place_mode != "ring" or self._active_ring_smi != smi:
                return
            if self._coords is not coords_at_request:
                self._status(tr("结构已变更，请重新选择片段放置位置"))
            elif error is not None:
                self._status(tr("无法生成 {name} 的三维结构：{error}", name=name, error=error))
            elif frag is not None:
                self._apply_ring_placement(frag, name, world_pos, anchor_idx, ov_idx)

        run_in_background(ring_library.get_structure, (smi,), on_done=done)

    def _open_carbonyl_sites(self, frag):
        """Expose the unused carbon bonds on the aligned C=O template."""
        carbon = next(i for i, a in enumerate(frag.atoms) if a.symbol == "C")
        center = self.np.asarray(frag.atoms[carbon].position)
        caps = [h for h in frag.neighbors(carbon) if frag.symbol(h) == "H"]
        for h in sorted(caps, reverse=True):
            direction = self.np.asarray(frag.atoms[h].position) - center
            frag.add_open_valences(carbon, [direction])
            frag.remove_atom(h)

    def _apply_ring_placement(self, frag, name, world_pos, anchor_idx, ov_idx):
        """应用生成的片段，连接到锚点或放置于已选位置。"""
        if frag.n_atoms == 0:
            return
        was_empty = (self.struct.n_atoms == 0)

        from .fragment_catalog import CARBONYL
        carbonyl = getattr(self, "_active_ring_key", None) == CARBONYL.key
        if ov_idx is not None:
            # A library attachment replaces a cap with a single bond.
            anchor_idx, guide, _ = self.struct.bond_sites[ov_idx]
        # 若点中已有原子：沿自由价方向接上环（若点中 H 且该 H 有重原子邻居，取代位点替换该 H；
        # 若为 η 环中心位点且点中非金属上的 H，则保留该 H 并沿键方向按 X–H···π 距离放置）
        if anchor_idx is not None and 0 <= anchor_idx < self.struct.n_atoms:
            from .fragment_attach import RingSite, build_attachment, build_ring_attachment, parse_site
            from .modeling_ops import is_metal_symbol

            np = self.np
            site = parse_site(frag, getattr(self, "_active_ring_site", None))
            attach_atom = anchor_idx
            remove_h = None
            if ov_idx is not None:
                direction = np.asarray(guide)
            elif self.struct.symbol(anchor_idx) == "H":
                nbrs = self.struct.neighbors(anchor_idx)
                if len(nbrs) == 1:
                    host = nbrs[0]
                    direction = (
                        np.array(self.struct.atoms[anchor_idx].position, dtype=np.float64)
                        - np.array(self.struct.atoms[host].position, dtype=np.float64)
                    )
                    nrm = float(np.linalg.norm(direction))
                    direction = direction / nrm if nrm > 1e-6 else self._free_valence_direction(host)
                    if not isinstance(site, RingSite) or is_metal_symbol(self.struct.symbol(host)):
                        attach_atom = host
                        remove_h = anchor_idx
                else:
                    direction = self._free_valence_direction(anchor_idx)
            else:
                direction = self._free_valence_direction(anchor_idx)

            # 按片段库中选定的连接位点接入：
            # - 原子 / 氢位点：移除位点上的氢、对齐成键方向，并绕新键扫描扭转角避开空间位阻；
            # - η 环中心位点：环面垂直于轴向、环心落在配位或非共价 π 距离处，不与环上每个原子逐一强行成单键。
            u1 = direction / max(1e-9, float(np.linalg.norm(direction)))
            existing = np.array([a.position for a in self.struct.atoms], dtype=np.float64)
            ignore = [attach_atom] + ([remove_h] if remove_h is not None else [])
            base = np.array(self.struct.atoms[attach_atom].position, dtype=np.float64)
            try:
                if isinstance(site, RingSite):
                    frag, _ring_atoms = build_ring_attachment(
                        frag, site, base_pos=base, direction=u1,
                        anchor_symbol=self.struct.symbol(attach_atom),
                        existing_coords=existing, ignore_existing=ignore,
                    )
                    link = []
                else:
                    blen = self._ideal_bond_len(self.struct.symbol(attach_atom), frag.symbol(site.atom))
                    frag, frag_heavy = build_attachment(
                        frag, site, base_pos=base, direction=u1, bond_length=blen,
                        existing_coords=existing, ignore_existing=ignore,
                    )
                    link = [frag_heavy]
                    if carbonyl:
                        self._open_carbonyl_sites(frag)
            except ValueError as exc:
                self._status(tr("无法接入 {name}：{exc}", name=name, exc=exc))
                return

            def do_attach():
                nonlocal attach_atom
                if ov_idx is not None:
                    self.struct.remove_open_valence(ov_idx)
                if remove_h is not None:
                    removed = self._remove_atoms([remove_h])
                    attach_atom -= sum(i < attach_atom for i in removed)
                new_idx = self.struct.merge(frag, offset=(0.0, 0.0, 0.0), infer_cross_bonds=False)
                for k in link:
                    self.struct.add_bond(attach_atom, new_idx[k], 1)
                self._selected = new_idx

            self._mutate(tr("拼接 {name}", name=name), do_attach, recenter=False)
            return

        # 空白处点击：把环中心放到光标 3D 焦平面位置（空画布则放原点附近）
        if not self.np.all(self.np.isfinite(world_pos)):
            return

        if carbonyl:
            frag = frag.copy()
            self._open_carbonyl_sites(frag)
        fc = self.np.array(frag.center(), dtype=self.np.float64)
        shift = world_pos - fc

        def do_place():
            self.struct.merge(frag, offset=tuple(map(float, shift)), infer_cross_bonds=False)

        self._mutate(tr("已放置 {name}", name=name), do_place, recenter=False)
        if was_empty:
            self._fit_camera()

    # ── 外部 3D 原子点选会话（供输入文件生成对话框直接点选）───────────
    def begin_external_pick(self, mode: str, count: int | None, initial: list[int],
                            on_change=None) -> None:
        self._finish_gimbal_drag()
        saved_gimbal = self.gimbal_active()
        saved_gimbal_return = getattr(self, "_gimbal_return_mode", None)
        if saved_gimbal:
            self._deactivate_gimbal(restore_mode=False)
        saved = {
            "selected": list(self._selected),
            "tool_mode": self._tool_mode,
            "place_mode": self._place_mode,
            "atom_tool": self._atom_tool,
            "gimbal": saved_gimbal,
            "gimbal_return_mode": saved_gimbal_return,
        }
        self._place_mode = None
        self._atom_tool = None
        self._tool_mode = "rotate"
        valid: list[int] = []
        n = len(self._coords)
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
        self._selected = list(valid)
        self._draw_selection()
        self._draw_ext_pick_labels()

    def update_external_pick(self, indices: list[int]) -> None:
        ext = getattr(self, "_ext_pick", None)
        if ext is None:
            return
        n = len(self._coords)
        valid: list[int] = []
        for idx in indices:
            i = int(idx)
            if 0 <= i < n and i not in self._hidden and i not in valid:
                valid.append(i)
        if ext.get("mode") == "ordered" and ext.get("count") is not None:
            valid = valid[:ext["count"]]
        ext["picked"] = valid
        self._selected = list(valid)
        self._draw_selection()
        self._draw_ext_pick_labels()

    def _apply_external_pick(self, indices: list[int]) -> None:
        self.update_external_pick(indices)
        ext = getattr(self, "_ext_pick", None)
        if ext is not None and callable(ext.get("on_change")):
            ext["on_change"](list(ext["picked"]))

    def _draw_ext_pick_labels(self) -> None:
        old = getattr(self, "_ext_pick_labels", None)
        if old is not None:
            try:
                old.parent = None
            except Exception:  # noqa: BLE001
                pass
            self._ext_pick_labels = None
        ext = getattr(self, "_ext_pick", None)
        if ext is None or not ext.get("picked") or not len(self._coords):
            self.canvas.update()
            return
        picked = ext["picked"]
        if ext.get("mode") == "ordered":
            texts = [str(k + 1) for k in range(len(picked))]
        else:
            texts = [f"{self._symbols[i]}{i + 1}" for i in picked]
        try:
            vis = self.scene.visuals.Text(
                pos=self._coords[picked],
                text=texts,
                color=(0.06, 0.25, 0.78, 1.0),
                font_size=11.0,
                bold=True,
                anchor_x="center",
                anchor_y="center",
                depth_test=False,
            )
            vis.order = 15
            self.view.add(vis)
            self._ext_pick_labels = vis
        except Exception:  # noqa: BLE001
            self._ext_pick_labels = None
        self.canvas.update()

    def end_external_pick(self) -> None:
        ext = getattr(self, "_ext_pick", None)
        self._ext_pick = None
        old = getattr(self, "_ext_pick_labels", None)
        if old is not None:
            try:
                old.parent = None
            except Exception:  # noqa: BLE001
                pass
            self._ext_pick_labels = None
        if ext is None:
            return
        saved = ext.get("saved") or {}
        self._selected = list(saved.get("selected") or [])
        self._tool_mode = saved.get("tool_mode", "rotate")
        self._place_mode = saved.get("place_mode")
        self._atom_tool = saved.get("atom_tool")
        self._draw_selection()
        if saved.get("gimbal"):
            self._activate_gimbal()
            if saved.get("gimbal_return_mode") is not None:
                self._gimbal_return_mode = saved["gimbal_return_mode"]

    # ── 选择 ──────────────────────────────────────────────────────────
    def _click_select(self, pos, modifiers):
        ext_pick = getattr(self, "_ext_pick", None)
        if ext_pick is not None:
            idx = self._pick(pos)
            if idx is None:
                return
            picked = list(ext_pick["picked"])
            mode = ext_pick.get("mode", "multi")
            need = ext_pick.get("count")
            if idx in picked:
                picked.remove(idx)
            elif mode == "ordered" and need is not None and len(picked) >= need:
                picked = [idx]
            else:
                picked.append(idx)
            self._apply_external_pick(picked)
            return
        pmode = self._place_mode
        alt = _is_alt(modifiers) or bool(getattr(self, "_press_alt", False))
        ctrl_mod = _is_ctrl(modifiers) or bool(getattr(self, "_press_ctrl", False))
        idx = self._pick(pos, exact=bool(pmode))
        if self.measure_mode:
            self._measure_panel.pick_atom(idx, keep_empty=ctrl_mod)
            return
        ov_idx = self._pick_open_valence(pos) if pmode and idx is None and not alt else None
        if pmode == "element":
            # A heavy atom is an explicit replacement target. A terminal H
            # stands for its bond to the scaffold. Guides remain extension sites.
            replace = alt or (idx is not None and self.struct.symbol(idx) != "H")
            self._place_element_at(pos, hit_idx=idx, ov_idx=ov_idx, replace=replace)
            return
        if pmode == "ring":
            # A one-centre library group (for example NH₂) and the same
            # element template have the same substitution semantics.
            if idx is not None and self.struct.symbol(idx) != "H":
                from .builder import _fragment_template
                template = _fragment_template(self._active_ring_smi)
                heavy = [a.symbol for a in template.atoms if a.symbol != "H"] if template else []
                if len(heavy) == 1 and self._active_ring_smi == heavy[0]:
                    self._replace_elements([idx], heavy[0], frag_key=_chemistry().default_fragment(heavy[0]))
                    return
            self._place_ring_at(pos, anchor_idx=idx, ov_idx=ov_idx)
            return
        if self._atom_tool:
            if idx is not None:
                if idx in self._selected:
                    self._selected.remove(idx)
                else:
                    self._selected.append(idx)
                if len(self._selected) == self._ATOM_TOOLS[self._atom_tool][1]:
                    self._apply_atom_tool(list(self._selected))
            elif self._atom_tool == "delete_atom":
                ov_del = self._pick_open_valence(pos)
                if ov_del is not None:
                    self._mutate(
                        "删除空键",
                        lambda i=ov_del: self.struct.remove_open_valence(i),
                        keep_selection=True,
                        recenter=False,
                    )
                    return
            self._draw_selection()
            return
        import time
        ctrl = ctrl_mod or self.gimbal_active()
        self._last_click_pre_sel = (time.monotonic(), idx, list(self._selected))
        if idx is None:
            if self.gimbal_active() and getattr(self, "_gimbal_selected_part", None) is not None:
                self._clear_gimbal_selected_part()
                return
            if not ctrl:
                self._selected = []
        elif idx in self._selected:
            # 单击已选中原子即取消选择（支持快速单击选中→再单击取消）
            self._selected.remove(idx)
        elif ctrl:
            self._selected.append(idx)
        else:
            self._selected = [idx]
        self._draw_selection()
        self._describe_selection()

    def _screen_positions(self):
        snap = self._get_projection_snapshot()
        if snap is not None:
            return list(snap["screen_pts"])
        pts = []
        for i, p in enumerate(self._coords):
            if i in self._hidden:
                continue
            try:
                sx, sy = self._world_to_px(p)
                pts.append((i, sx, sy))
            except Exception:
                continue
        return pts

    # ── 事件：键盘 ─────────────────────────────────────────────────────
    def _setup_gimbal_shortcut(self):
        _, QtC, _ = _qt()
        native = self.canvas.native

        class GimbalKeyFilter(QtC.QObject):
            def eventFilter(_filter, watched, event):
                kind = event.type()
                if (self._closed or getattr(self, "_ext_pick", None) is not None
                        or getattr(self, "_gimbal_popover", None) is not None):
                    return False
                if kind in (QtC.QEvent.FocusOut, QtC.QEvent.Hide):
                    self._finish_gimbal_interaction()
                    return False
                if kind not in (QtC.QEvent.ShortcutOverride, QtC.QEvent.KeyPress, QtC.QEvent.KeyRelease):
                    return False
                if event.key() != QtC.Qt.Key_W:
                    return False
                modified = event.modifiers() & (QtC.Qt.ControlModifier | QtC.Qt.AltModifier | QtC.Qt.MetaModifier)
                if modified and (kind != QtC.QEvent.KeyRelease or not getattr(self, "_gimbal_key", None)):
                    return False
                if kind == QtC.QEvent.ShortcutOverride:
                    event.accept()
                elif not event.isAutoRepeat():
                    if kind == QtC.QEvent.KeyPress:
                        self._gimbal_key_press()
                    else:
                        self._gimbal_key_release()
                return True

        self._gimbal_key_filter = GimbalKeyFilter(native)
        native.installEventFilter(self._gimbal_key_filter)

    def _finish_gimbal_interaction(self):
        self._finish_gimbal_drag()
        self._gimbal_key_release(interrupted=True)

    def _on_key(self, event):
        if getattr(self, "_ext_pick", None) is not None or getattr(self, "_gimbal_popover", None) is not None:
            return
        from vispy import keys
        key = event.key
        if key not in (keys.SHIFT, keys.CONTROL, keys.ALT, keys.META):
            self._finish_gimbal_drag()
        text = (event.text or "").lower()
        mods = event.modifiers or []
        ctrl = _is_ctrl(mods)
        shift = _is_shift(mods)
        kname = (getattr(key, "name", None) or "").lower()
        sel = self._selected

        if ctrl and (text == "z" or kname == "z"):
            self._undo()
        elif ctrl and (text == "y" or kname == "y"):
            self._redo()
        elif ctrl and not shift and (text == "x" or kname == "x"):
            self._cut_selection()
        elif ctrl and (text == "c" or kname == "c"):
            self._copy_selection()
        elif ctrl and (text == "v" or kname == "v"):
            self._paste()
        elif ctrl and (text == "a" or kname == "a"):
            self._select_all()
        elif ctrl and (text == "s" or kname == "s"):
            (self.save_requested or self._save)()
        elif ctrl and (text == "o" or kname == "o"):
            self._open_file_dialog()
        elif ctrl and shift and (text == "h" or kname == "h"):
            self._unhide_all()
        elif ctrl and (text == "h" or kname == "h"):
            self._hide_selected()
        elif key == keys.ESCAPE:
            if self.gimbal_active():
                if getattr(self, "_gimbal_selected_part", None) is not None:
                    self._clear_gimbal_selected_part()
                    return
                self._gimbal_key = None
                self._deactivate_gimbal(restore_mode=True)
                return
            if getattr(self, "_place_mode", None):
                self._cancel_place_mode()
                self._status(tr("已退出放置模式"))
                return
            if self._atom_tool:
                self._cancel_atom_tool()
                self._status(tr("已取消工具"))
                return
            if self.measure_mode:
                self._measure_panel.set_mode(None)
                self._draw_selection()
                return
            self._selected = []
            self._draw_selection()
            self._status(tr("已清空选择"))
        elif self.gimbal_active() and getattr(self, "_gimbal_selected_part", None) is not None and self._gimbal_handle_key(event):
            return
        elif key in (keys.DELETE, keys.BACKSPACE):
            self._builder_delete_clicked()
        elif key == keys.ENTER and len(sel) in (2, 3, 4):
            mode_map = {2: "bond", 3: "angle", 4: "dihedral"}
            self._builder_measure(mode_map[len(sel)], force_open=True)
        elif text == "e":
            if self._place_mode == "element":
                self._builder_choose_element_and_place()
            else:
                self._builder_pick_element()
        elif text == "b":
            self._builder_measure("bond", force_open=True)
        elif text == "x":
            self._builder_delete_clicked()
        elif text == "h":
            self._run_add_hydrogens()
        elif text == "i":
            self._start_atom_tool("chirality")
        elif text == "a":
            self._builder_choose_element_and_place()
        elif text == "f":
            if self._place_mode == "ring":
                self._open_ring_library()
            else:
                self._builder_ring_clicked()
        elif text == "g":
            self._optimize()
        elif text == "r":
            self._fit_camera()
            self._status(tr("已重置视角"))
        elif text == "c":
            cx, cy, cz = self.struct.center()
            self.view.camera.center = (cx, cy, cz)
            self._status(tr("画面中心已对齐结构重心"))
        elif key in (keys.LEFT, keys.RIGHT, keys.UP, keys.DOWN, keys.PAGEUP, keys.PAGEDOWN) and sel:
            self._nudge(sel[-1], key)

    def _nudge(self, i, key):
        from vispy import keys
        step = 0.05
        deltas = {
            keys.LEFT: (-step, 0.0, 0.0),
            keys.RIGHT: (step, 0.0, 0.0),
            keys.UP: (0.0, step, 0.0),
            keys.DOWN: (0.0, -step, 0.0),
            keys.PAGEUP: (0.0, 0.0, step),
            keys.PAGEDOWN: (0.0, 0.0, -step),
        }
        delta = deltas.get(key)
        if delta is not None:
            self._mutate("移动原子", lambda d=delta: self.struct.move_atom(i, *d), keep_selection=True)

    def _removal_indices(self, indices, *, terminal_h=False):
        idx_list = list(indices)
        sess = getattr(self, "_symmetry_session", None)
        if sess is not None and sess.is_constraining() and self.struct.n_atoms and idx_list:
            syms = [a.symbol for a in self.struct.atoms]
            coords = self.np.array([a.position for a in self.struct.atoms], dtype=self.np.float64)
            idx_list = sess.expand_indices(syms, coords, idx_list)
        removed = set(idx_list)
        if terminal_h and removed:
            # 导入的坐标文件不记录补氢来源。按有效成键判别，保留桥氢和 H₂。
            heavy = {i for i in removed if self.struct.symbol(i) != "H"}
            if heavy:
                hydrogen_neighbors = {}
                for bond in self.struct.bonds():
                    for i, j in ((bond.i, bond.j), (bond.j, bond.i)):
                        if self.struct.symbol(i) == "H":
                            hydrogen_neighbors.setdefault(i, []).append(j)
                removed.update(i for i, neighbors in hydrogen_neighbors.items()
                               if len(neighbors) == 1 and neighbors[0] in heavy)
        return removed

    def _remove_atoms(self, indices, *, terminal_h=False):
        return self._remove_resolved(self._removal_indices(indices, terminal_h=terminal_h))

    def _remove_resolved(self, removed):
        for index in sorted(removed, reverse=True):
            if index < self.struct.n_atoms:
                self.struct.remove_atom(index)
                self._hidden = {i - (i > index) for i in self._hidden if i != index}

        return removed

    def _delete_atoms(self, indices):
        self._remove_atoms(indices, terminal_h=True)

    def _delete_selected(self):
        self._delete_atoms(self._selected)

    def _delete_branch(self):
        """Keep the largest connected side once the selected attachment atom is removed."""
        to_remove = set(self._selected)
        for index in self._selected:
            branches = [self.struct.subtree(neighbor, index)
                        for neighbor in self.struct.neighbors(index)]
            if branches:
                keep = max(branches, key=len)
                to_remove.update(set.union(*branches) - keep)
        self._delete_atoms(to_remove)

    def _cut_selection(self):
        """Commit clipboard contents only after a successful, undoable removal."""
        global _INTERNAL_CLIP_ACTIVE
        if getattr(self, "_ext_pick", None) is not None:
            return
        if not self._selected:
            self._status(tr("请先选择要剪切的原子。"))
            return
        fragment = None

        def cut():
            nonlocal fragment
            removed = self._removal_indices(self._selected, terminal_h=True)
            fragment = self.struct.substructure(sorted(removed))
            self._remove_resolved(removed)

        if self._mutate(tr("剪切原子"), cut, recenter=False):
            self._clipboard = fragment
            _INTERNAL_CLIP_ACTIVE = True
            self._status(tr("已剪切 {n} 个原子", n=fragment.n_atoms))

    def _copy_selection(self):
        """把选中原子复制到内部剪贴板。"""
        global _INTERNAL_CLIP_ACTIVE
        if not self._selected:
            self._status(tr("先选中要复制的原子"))
            return
        self._clipboard = self.struct.substructure(self._selected)
        _INTERNAL_CLIP_ACTIVE = True
        self._status(tr("已复制 {n} 个原子到剪贴板", n=self._clipboard.n_atoms))

    def _paste_external_structure(self, kind: str, payload: bytes | str) -> bool:
        """将系统剪贴板中的 ChemDraw / Molfile / CDXML / SMILES / XYZ 粘贴到画布。"""
        from .structure2d import structure_from_clipboard_payload
        frag = structure_from_clipboard_payload(kind, payload)
        if frag is None or frag.n_atoms == 0:
            return False
        self._apply_imported_smiles(frag, kind, replace=False)
        return True

    def _paste(self):
        """粘贴结构：优先识别外部 ChemDraw/2D 剪贴板（若新于内部复制），否则粘贴内部跨标签原子。"""
        global _INTERNAL_CLIP_ACTIVE
        clip = self._clipboard
        if not _INTERNAL_CLIP_ACTIVE or clip is None or clip.n_atoms == 0:
            try:
                QtW, _, _ = _qt()
                from .structure2d import read_clipboard_structure
                detected = read_clipboard_structure(QtW.QApplication.clipboard())
            except Exception:  # noqa: BLE001
                detected = None
            if detected is not None:
                kind, payload = detected
                try:
                    if self._paste_external_structure(kind, payload):
                        return
                except Exception as exc:  # noqa: BLE001
                    self._status(tr("粘贴结构失败：{err}", err=tr(str(exc))))
                    return
        if clip is None or clip.n_atoms == 0:
            self._status(tr("剪贴板为空"))
            return
        was_empty = (self.struct.n_atoms == 0)
        clip_pts = self.np.array([a.position for a in clip.atoms], dtype=self.np.float64)
        clip_center = clip_pts.mean(axis=0)
        if was_empty:
            offset = tuple(float(-c) for c in clip_center)
        else:
            cur_pts = self.np.array([a.position for a in self.struct.atoms], dtype=self.np.float64)
            cur_center = cur_pts.mean(axis=0)
            # 修复旧版叠加两遍重心导致飞远的 Bug：按两结构包围盒外缘精确偏移 +2.0 Å
            dx = float(cur_pts[:, 0].max() - clip_pts[:, 0].min()) + 2.0
            dy = float(cur_center[1] - clip_center[1])
            dz = float(cur_center[2] - clip_center[2])
            offset = (dx, dy, dz)

        def do():
            new_idx = self.struct.merge(clip, offset=offset, infer_cross_bonds=False)
            self._selected = new_idx

        self._mutate("粘贴", do, keep_selection=True, recenter=was_empty)
        if was_empty:
            self._fit_camera()

    def _add_hydrogens(self):
        """按严格主族价态补氢（有选区仅补选区、无选区补全分子；绝不给金属/金属空键误补 M–H）。"""
        from .modeling_ops import add_hydrogens_scoped
        sel = getattr(self, "_selected", None)
        target_sel = list(sel) if sel else None
        out, added = add_hydrogens_scoped(self.struct, target_sel)
        self.struct = out
        return added

    def _add_one_hydrogen(self, idx):
        """Explicit single-bond addition, independent of valence completion."""
        if not 0 <= idx < self.struct.n_atoms:
            return
        from .vsepr_math import relax_vsepr_around_center
        from core import settings
        site = next((i for i, (a, _, order) in enumerate(self.struct.bond_sites)
                     if a == idx and order == 1), None)
        direction = (self.np.asarray(self.struct.bond_sites[site][1]) if site is not None
                     else self._free_valence_direction(idx))
        length = self._ideal_bond_len(self.struct.symbol(idx), "H")
        xyz = self.np.asarray(self.struct.atoms[idx].position) + length * direction

        def add():
            if site is not None:
                self.struct.remove_open_valence(site)
            new_h = self._add_placed_atom("H", xyz, idx, 1)
            symmetry = getattr(self, "_symmetry_session", None)
            if (settings.get("vsepr_auto_relax", True)
                    and not (symmetry and symmetry.is_constraining())
                    and not any(a == idx for a, _, _ in self.struct.bond_sites)):
                relax_vsepr_around_center(self.struct, idx, new_neighbor_idx=new_h)

        self._mutate(tr("增加新的氢"), add, recenter=False)

    def _run_add_hydrogens(self):
        """执行作用域补氢并给出精准状态提示。"""
        from .modeling_ops import add_hydrogens_scoped
        if not self.struct.n_atoms:
            return
        target_sel = list(self._selected) if self._selected else None
        out, added = add_hydrogens_scoped(self.struct, target_sel)
        if added <= 0:
            self._status(tr("选中原子价态已满足，无需补氢") if target_sel
                         else tr("当前分子价态已满足，无需补氢"))
            return
        scope = tr("选区") if target_sel else tr("全分子")
        self._mutate(
            tr("{scope}补氢（+{n} H）", scope=scope, n=added),
            lambda: setattr(self, "struct", out),
            keep_selection=bool(target_sel),
        )

    def _remove_hydrogens(self):
        """删除氢原子（有选区删除选区/所选重原子直连氢；无选区删除全分子氢）。"""
        from .modeling_ops import remove_hydrogens_scoped
        if not self.struct.n_atoms:
            return
        target_sel = list(self._selected) if self._selected else None
        out, removed = remove_hydrogens_scoped(self.struct, target_sel)
        if removed <= 0:
            self._status(tr("当前范围不含可删除的氢原子"))
            return
        self._hidden = set()
        scope = tr("选区") if target_sel else tr("全分子")
        self._mutate(
            tr("已删除{scope} {n} 个氢原子", scope=scope, n=removed),
            lambda: setattr(self, "struct", out),
            keep_selection=False,
        )

    def _fuse_or_merge(self):
        """融合 / 并环合并（空间重叠自动焊合 / 4 原子抗折叠并环 / 2 原子螺环融合，一步撤销）。"""
        from .modeling_ops import fuse_or_merge_selection
        if len(self._selected) < 2:
            self._status(tr("请先跨两个孤立片段选中至少 2 个原子后再执行融合 / 并环合并"))
            return
        try:
            merged, new_sel, summary = fuse_or_merge_selection(self.struct, list(self._selected))
        except ValueError as exc:
            self._status(str(exc))
            return

        def do():
            self.struct = merged
            self._hidden = set()
            self._selected = list(new_sel)

        self._mutate(summary, do, keep_selection=True)

    def _apply_imported_smiles(self, frag, smiles: str, *, replace: bool = False):
        """将 2D 结构式 / SMILES 生成的 3D 结构导入画布（默认偏移追加并选中新分子；可选替换当前结构）。"""
        if frag is None or frag.n_atoms == 0:
            return
        was_empty = (self.struct.n_atoms == 0)
        if replace or was_empty:
            def do_replace():
                self.struct = frag.copy()
                self._hidden = set()
                self._selected = list(range(self.struct.n_atoms))
                self._record_import_charge(frag, replace=True)

            self._mutate(tr("已导入 3D 结构（{n} 原子）", n=frag.n_atoms), do_replace, keep_selection=True)
            self._fit_camera()
            return

        cur_pts = self.np.array([a.position for a in self.struct.atoms], dtype=self.np.float64)
        new_pts = self.np.array([a.position for a in frag.atoms], dtype=self.np.float64)
        cur_center = cur_pts.mean(axis=0)
        new_center = new_pts.mean(axis=0)
        offset = (
            float(cur_pts[:, 0].max() - new_pts[:, 0].min()) + 2.5,
            float(cur_center[1] - new_center[1]),
            float(cur_center[2] - new_center[2]),
        )

        def do_append():
            new_idx = self.struct.merge(frag, offset=offset, infer_cross_bonds=False)
            self._selected = new_idx
            self._record_import_charge(frag, replace=False)

        self._mutate(
            tr("已偏移追加导入分子（+{n} 原子）", n=frag.n_atoms),
            do_append,
            keep_selection=True,
            recenter=False,
        )

    def _record_import_charge(self, frag, *, replace: bool) -> None:
        """把导入结构的净电荷写入导出元数据（.inp 的 charge / multiplicity）；追加时与现有电荷累加。"""
        q_new = int(getattr(frag, "net_charge", 0) or 0)
        pd = dict(getattr(self, "_parse_data", None) or {})
        if not replace:
            if q_new == 0:
                return
            q_new += int(pd.get("charge") or 0)
        from core.elements import lookup
        try:
            from core.orca_coordinates import ghost
            n_elec = sum(int(lookup(a.symbol)["z"]) for a in self.struct.atoms
                         if not (a.center and ghost(a.center.label))) - q_new
        except Exception:  # noqa: BLE001
            n_elec = 0
        pd["charge"] = q_new
        old_mult=pd.get("multiplicity") if not replace else getattr(frag,"multiplicity",None)
        compatible=old_mult and old_mult>0 and (n_elec-old_mult+1)%2==0 and n_elec>=old_mult-1
        pd["multiplicity"] = old_mult if compatible else (2 if n_elec % 2 else 1)
        pd["charge_source"]="import"
        if replace or not compatible:
            pd["multiplicity_source"]="import" if compatible else "parity"
        self._parse_data = pd


    # ── 点群对称约束联动（零跨模块依赖：由外部注入 duck-typed 会话） ──────
    def _edit_with_constraint(self, fn, before):
        from copy import copy
        from .symmetry_edit import apply_edit

        sess = self._symmetry_session
        original = tuple(self.struct.atoms)
        frame = copy(getattr(sess, "frame", None))
        hidden = set(getattr(self, "_hidden", ()))
        selected = list(self._selected)
        try:
            fn()
            apply_edit(sess, before, original, self.struct)
        except ValueError as error:
            self.struct = before
            self._hidden, self._selected = hidden, selected
            sess.frame = frame
            self._sync()
            self._rebuild()
            self._status(tr("未更改结构。{error}", error=error))
            return False
        return True

    def _notify_symmetry_geometry_changed(self, *, live: bool = False):
        cb = getattr(self, "symmetry_geometry_changed", None)
        if callable(cb):
            cb(live=live)

    # ── 变更 / 撤销 / 重做 ────────────────────────────────────────────
    def _mutate(self, msg, fn, *, keep_selection=False, recenter=True, rebuild=True):
        self._finish_gimbal_drag()
        self._live_end()
        before = _edit_snapshot(self)
        sess = getattr(self, "_symmetry_session", None)
        if (sess is not None and sess.is_constraining()
                and not getattr(self, "_suppress_symmetry_constraint", False)):
            if not self._edit_with_constraint(fn, before):
                _restore_electronic(self,before)
                return
        else:
            try:
                fn()
            except Exception:
                self.struct=before
                _restore_electronic(self,before)
                raise
        self._history.append(before)
        self._future.clear()
        self._changed(msg, keep_selection=keep_selection, recenter=recenter, rebuild=rebuild)
        self._notify_symmetry_geometry_changed(live=False)
        return True

    def _changed(self, msg, keep_selection=False, *, recenter=True, rebuild=True):
        self._dirty = True
        self._edited = True
        if not keep_selection:
            self._selected = []
        self._sync()
        if rebuild:
            self._refresh_atom_groups()
            self._rebuild()
        else:
            self._update_gimbal()
            self._refresh_builder()
            # 网格复用（整体刚体变换）时标签不随矩阵移动，按新坐标重建标签保证跟随
            if getattr(self, "label_mode", "off") != "off":
                self._build_labels()
        if recenter:
            self._recenter()
        self._status(tr("{msg}（{n} 原子）", msg=tr(msg), n=self.struct.n_atoms))

    def _notify_atom_groups_changed(self):
        cb = getattr(self, "atom_groups_changed", None)
        if callable(cb):
            cb(self.struct.atom_groups)

    def _refresh_atom_groups(self, preferred_name=None):
        self._notify_atom_groups_changed()
        dock = getattr(self, "_group_dock", None)
        if dock is not None:
            dock.widget().reload(preferred_name)

    def _set_atom_groups(self, groups, message, preferred_name=None):
        if groups != self.struct.atom_groups:
            self._live_end()
            self._history.append(_edit_snapshot(self))
            self._future.clear()
            self.struct.atom_groups = groups
        self._refresh_atom_groups(preferred_name)
        self._draw_selection()
        self._status(message)

    def _freeze_selected(self):
        from core.atom_groups import freeze_atoms
        if not self._selected:
            return
        new_groups, gname, added = freeze_atoms(
            self.struct.atom_groups, self._selected, n_atoms=self.struct.n_atoms
        )
        if added <= 0:
            self._status(tr("所选原子均已处于冻结状态"))
            return
        self._set_atom_groups(new_groups, tr("已冻结 {n} 个原子（群组：{group}）", n=added, group=gname), preferred_name=gname)

    def _unfreeze_selected(self):
        from core.atom_groups import unfreeze_atoms
        if not self._selected:
            return
        new_groups, removed = unfreeze_atoms(
            self.struct.atom_groups, self._selected, n_atoms=self.struct.n_atoms
        )
        if removed <= 0:
            self._status(tr("所选原子未处于冻结状态"))
            return
        self._set_atom_groups(new_groups, tr("已解除 {n} 个原子的冻结状态", n=removed))

    def _add_selected_to_group(self, group_name: str):
        from core.atom_groups import add_atoms_to_group
        if not self._selected or not group_name:
            return
        kind = (self.struct.atom_groups.get(group_name) or {}).get("kind", "selection")
        new_groups = add_atoms_to_group(
            self.struct.atom_groups, group_name, self._selected,
            kind=kind, n_atoms=self.struct.n_atoms,
        )
        self._set_atom_groups(new_groups, tr("已将 {n} 个原子加入原子群「{group}」", n=len(self._selected), group=group_name), preferred_name=group_name)

    def _create_group_from_selected(self):
        from core.atom_groups import add_atoms_to_group
        if not self._selected:
            return
        QtW, _, _ = _qt()
        name, ok = QtW.QInputDialog.getText(
            self.canvas.native, tr("新建原子群"), tr("请输入新原子群名称："), text="",
        )
        name = (name or "").strip()
        if not ok or not name:
            return
        new_groups = add_atoms_to_group(
            self.struct.atom_groups, name, self._selected,
            kind="selection", n_atoms=self.struct.n_atoms,
        )
        self._set_atom_groups(new_groups, tr("已创建原子群「{name}」（{n} 原子）", name=name, n=len(self._selected)), preferred_name=name)

    # ── 实时编辑（测量栏：只压一次撤销快照，拖动期间连续刷新不重复入栈）──
    def _preview_measurement(self, old):
        from .gimbal import _coalesce_spans, _upload_vb_spans, _upload_normal_spans
        from .geometry import update_bonds_in_place
        atoms = self._mesh_atom_cache
        bonds = self._mesh_bond_cache
        if (not atoms or self.display_hidden() or (self._display_plan is not None and
                (self.display_state.data["property"] or self.display_state.data["metal"]))
                or self._mesh_open_bonds is not None
                or old.shape != self._coords.shape or self._mesh_atoms is None
                or getattr(self._mesh_atoms,"_data_changed",True)):
            return False
        changed=self.np.flatnonzero(self.np.any(old!=self._coords,axis=1))
        if not len(changed):
            return True
        if bonds and (getattr(self._mesh_bonds,"_data_changed",True) or
                [(b.i,b.j,b.order) for b in self.struct.bonds()]!=
                [(i,j,o) for (i,j),o in zip(bonds["bonds"],bonds["orders"])]):
            return False
        vertices=atoms["base_face_verts"]
        if len(vertices)!=len(self._coords):
            return False
        vertices[changed]+=(self._coords[changed]-old[changed])[:,None,:].astype("f4")
        n=vertices.shape[1]
        _upload_vb_spans(self._mesh_atoms._vertices,vertices.reshape(-1,3),
                         _coalesce_spans([(i*n,(i+1)*n) for i in changed]))
        atoms["coords_snap"]=self._coords.copy()
        if bonds:
            moved=set(changed)
            active=[k for k,(a,b) in enumerate(bonds["bonds"]) if a in moved or b in moved]
            if active:
                v,norm=bonds["base_face_verts"],bonds["base_normals"]
                update_bonds_in_place(self._coords,self._symbols,bonds["bonds"],bonds["orders"],
                     bonds["slices"],active,v,norm,radial=bonds["radial"],radius=bonds["radius"],
                     atom_scale=bonds["atom_scale"],plan=self._display_plan)
                spans=_coalesce_spans([bonds["slices"][k] for k in active])
                _upload_vb_spans(self._mesh_bonds._vertices,v,spans)
                _upload_normal_spans(self._mesh_bonds.shading_filter,norm,spans)
        self._draw_selection()
        self.canvas.update()
        return True

    def _live_apply(self, fn):
        first = self._live_snapshot is None
        if first:
            self._live_snapshot = _edit_snapshot(self)
            self._live_was_dirty = self._dirty
        else:
            # Each preview starts at the same geometry. Changing the moving
            # group or dragging back and forth must not accumulate transforms.
            self.struct = self._live_snapshot.copy()
        sess = getattr(self, "_symmetry_session", None)
        if sess is not None and sess.is_constraining():
            if not self._edit_with_constraint(fn, self._live_snapshot if first else self.struct.copy()):
                if first:
                    self._live_snapshot = None
                return
        else:
            fn()
        old=self._coords
        self._sync()
        panel=getattr(self,"_measure_panel",None)
        if not (panel and panel._slider.isSliderDown() and self._preview_measurement(old)):
            self._rebuild()
        self._notify_symmetry_geometry_changed(live=True)

    def _live_end(self, *, commit=False):
        # Only MeasurePanel's Apply action can accept a preview. Other edits,
        # saving the structure and leaving the editor discard it.
        if not commit:
            self._live_cancel()
            return
        if self._live_snapshot is not None:
            self._sync()
            self._rebuild()
            self._history.append(self._live_snapshot)
            self._live_snapshot = None
            self._future.clear()
            self._dirty = True
            self._edited = True
            self._refresh_builder()
            self._status(tr("已编辑（{n} 原子）", n=self.struct.n_atoms))
            self._notify_symmetry_geometry_changed(live=False)

    def _live_cancel(self):
        panel = getattr(self, "_measure_panel", None)
        if panel is not None:
            panel._motion.stop()
            panel._pending_pos = None
        if self._live_snapshot is None:
            return
        self.struct, self._live_snapshot = self._live_snapshot, None
        self._dirty = getattr(self, "_live_was_dirty", getattr(self, "_dirty", False))
        self._sync()
        self._rebuild()
        self._notify_symmetry_geometry_changed()
        if panel is not None and panel.mode:
            panel._refresh()

    def measure_panel(self):
        """SolidWorks 式测量/编辑栏（QDockWidget：可停靠/浮动/关闭/改大小）。"""
        if self._measure_panel is not None:
            return self._measure_panel
        from .measure_panel import MeasurePanel
        self._measure_panel = MeasurePanel(self)
        return self._measure_panel

    def _recenter(self):
        """旋转中心 = 分子重心（编辑后重心变了，只更新 pivot，不动缩放/视角）。"""
        if not len(self._coords):
            return
        center = self._coords.mean(axis=0)
        self.view.camera.center = tuple(center.tolist())

    def _undo(self):
        self._finish_gimbal_drag()
        if self._live_snapshot is not None:
            self._live_cancel()
            if self._measure_panel is not None:
                self._measure_panel._refresh()
            return
        if not self._history:
            self._status(tr("无撤销"))
            return
        self._future.append(_edit_snapshot(self))
        self._restore_snapshot(self._history.pop(), "撤销")

    def _redo(self):
        self._finish_gimbal_drag()
        self._live_cancel()
        if not self._future:
            self._status(tr("无重做"))
            return
        self._history.append(_edit_snapshot(self))
        self._restore_snapshot(self._future.pop(), "重做")

    def _restore_snapshot(self, snapshot, message):
        current = self.struct
        self.struct = snapshot
        _restore_electronic(self,snapshot)
        if (current.atom_groups != snapshot.atom_groups
                and current.atoms == snapshot.atoms
                and current._bond_overrides == snapshot._bond_overrides
                and current.bond_sites == snapshot.bond_sites):
            self._refresh_atom_groups()
            self._draw_selection()
            self._refresh_builder()
            self._status(tr("{action}原子群修改", action=tr(message)))
            return
        self._selected = []
        self._changed(message, keep_selection=True, recenter=self._atom_tool != "delete_atom")
        self._notify_symmetry_geometry_changed()

    def _save(self, _checked=False, *, force_dialog: bool = False):
        """保存结构：若源为 .out/.molden/未保存文件，弹「另存为」框（默认 ORCA .inp，可选 .xyz）。"""
        from .io import save_structure
        src_ext = self.source.suffix.lower() if self.source.name else ""
        need_dialog = (
            force_dialog
            or self._saved_path is None
            or src_ext not in (".xyz", ".inp")
        )
        if need_dialog:
            QtW, _, _ = _qt()
            if src_ext == ".out" or not self.source.name:
                default_ext = ".inp"
                filters = tr("ORCA 输入文件 (*.inp);;XYZ 结构文件 (*.xyz)")
            else:
                default_ext = ".xyz"
                filters = tr("XYZ 结构文件 (*.xyz);;ORCA 输入文件 (*.inp)")
            if self._saved_path is not None:
                default_name = str(self._saved_path)
            elif self.source.name:
                default_name = str(self.source.with_suffix(default_ext))
            else:
                default_name = f"structure{default_ext}"
            path, selected_filter = QtW.QFileDialog.getSaveFileName(
                self.canvas.native, tr("保存分子结构"), default_name, filters,
                options=QtW.QFileDialog.DontConfirmOverwrite)
            if not path:
                return None
            out = Path(path)
            if out.suffix.lower() not in (".inp", ".xyz"):
                out = Path(str(out) + (".inp" if ".inp" in (selected_filter or "") else ".xyz"))
        else:
            out = self._saved_path

        self._live_end()
        from display.save_guard import confirm
        approved = confirm(self.canvas.native, out, run=False, direct=not need_dialog)
        if approved is None:
            return None
        out = approved.path
        try:
            save_structure(self.struct, out, self.source, getattr(self, "_parse_data", None),
                           getattr(self, "_source_frame", None), approval=approved)
            approved.written()
        except OSError as exc:
            self._status(tr("保存失败：{error}", error=str(exc)))
            return None
        self._saved_path = out
        self._dirty = False
        self._status(tr("已保存 {name}", name=out.name))
        return out

    # ── 打开文件 / 右键菜单 / 拖入 ────────────────────────────────────
    def _open_file_dialog(self):
        if self.open_files_requested is not None:
            self.open_files_requested()
            return
        QtW, _, _ = _qt()
        path, _ = QtW.QFileDialog.getOpenFileName(
            self.canvas.native, tr("打开结构文件"), "",
            tr("结构文件") + " (*.inp *.out *.xyz *.trj *.mol *.sdf *.sd *.mol2 *.pdb *.ent *.cif *.mmcif "
            "*.cml *.gjf *.com *.mae *.c3xml *.c3d *.c3t *.cc1 *.cc2 *.alc *.ct *.mcm *.msm "
            "*.smd *.sml *.mop *.mopin *.int *.gro *.vasp *.molden *.log *.txt);;" + tr("所有文件") + " (*)")
        if path:
            self._load_path(path)

    def _load_path(self, path):
        from .io import load
        try:
            struct = load(path)
        except Exception as exc:  # noqa: BLE001
            self._status(tr("打开失败：{error}", error=exc))
            return
        self._finish_gimbal_interaction()
        if self.gimbal_active():
            self._deactivate_gimbal()
        self.struct = struct
        self.source = Path(path)
        self._dirty = False
        self._edited = False
        self._saved_path = (
            self.source if self.source.suffix.lower() in (".xyz", ".inp") else None
        )
        self._selected = []
        self._hidden.clear()
        self._fragment_loading = None
        dock = getattr(self, "_group_dock", None)
        if dock is not None:
            dock.widget().highlighted_groups.clear()
        self._history.clear()
        self._future.clear()
        self._live_snapshot = None
        self._sync()
        self._refresh_atom_groups()
        self._rebuild()
        self._fit_camera()
        self._status(tr("加载 {name}：{n} 原子", name=Path(path).name, n=self.struct.n_atoms))

    def _setup_drag_drop(self):
        """把 .xyz/.out/.molden 拖到窗口上直接打开。"""
        native = self.canvas.native
        try:
            native.setAcceptDrops(True)
        except Exception:  # noqa: BLE001
            return

        def drag_enter(event):
            if event.mimeData().hasUrls():
                event.acceptProposedAction()
            else:
                event.ignore()

        def drop(event):
            urls = event.mimeData().urls()
            if urls:
                self._load_path(urls[0].toLocalFile())
                event.acceptProposedAction()

        native.dragEnterEvent = drag_enter
        native.dropEvent = drop

    def _export_image(self):
        """一键导出当前画布为图片（默认路径不弹框；复用画布快照，不复制渲染器）。"""
        from .export import export_canvas
        if self.source.name:
            default = str(self.source.with_suffix(".png"))
        else:
            default = "orca_view.png"
        path = export_canvas(self.canvas.native, self.canvas.native,
                             default, dialog=False)
        if path:
            self._status(tr("已导出图像：{path}", path=path))

    def _properties_dialog(self):
        """分子性质（化学式/分子量；有 .out 数据时主窗口另注入偶极矩/电荷/键级）。"""
        from .properties import build_properties_dialog
        dlg = build_properties_dialog(self.canvas.native, struct=self.struct,
                                      parse_data=getattr(self, "_parse_data", None))
        dlg.exec_()

    def _job_submit_dialog(self):
        """作业提交（回调由 app 壳注入；模块不跨 import job_submit）。"""
        if self.job_submit_requested is not None:
            self.job_submit_requested()
        else:
            self._status(tr("作业提交需从主窗口打开"))

    def _hide_selected(self):
        """真隐藏当前选中原子（完全隐藏原子与相连键，并跳过点选以便直击内层原子）。"""
        if not self._selected:
            self._status(tr("先选中要隐藏的原子"))
            return
        self._hidden.update(self._selected)
        self._selected = []
        self._rebuild()
        self._refresh_builder()
        self._status(tr("已隐藏 {n} 个原子（点击「显示全部」恢复）", n=len(self._hidden)))

    def _toggle_hide(self):
        """隐藏/恢复选中原子（兼容旧右键菜单入口）。"""
        self._hide_selected()

    def _unhide_all(self):
        """恢复全部隐藏原子。"""
        if not self._hidden:
            self._status(tr("没有隐藏原子"))
            return
        self._hidden.clear()
        self._rebuild()
        self._refresh_builder()
        self._status(tr("已恢复显示全部原子"))

    def _select_connected_molecules(self):
        self._selected = [i for i in self.struct.connected_atoms(self._selected) if i not in self._hidden]
        self._draw_selection()
        self._describe_selection()

    def _select_all(self):
        self._selected = [i for i in range(self.struct.n_atoms) if i not in self._hidden]
        self._draw_selection()
        self._describe_selection()

    def _invert_selection(self):
        cur = set(self._selected)
        self._selected = [i for i in range(self.struct.n_atoms) if i not in self._hidden and i not in cur]
        self._draw_selection()
        self._describe_selection()

    def _select_by_element(self, symbol: str):
        self._selected = [
            i for i, a in enumerate(self.struct.atoms)
            if i not in self._hidden and a.symbol == symbol
        ]
        self._draw_selection()
        self._describe_selection()

    def _populate_select_submenu(self, menu):
        from collections import Counter
        sel_menu = menu.addMenu(tr("选择"))
        has_atoms = self.struct.n_atoms > 0
        act_all = sel_menu.addAction(tr("全选  Ctrl+A"), self._select_all)
        act_all.setEnabled(has_atoms)
        act_inv = sel_menu.addAction(tr("反选"), self._invert_selection)
        act_inv.setEnabled(has_atoms)
        act_mol = sel_menu.addAction(tr("选中所属完整分子"), self._select_connected_molecules)
        act_mol.setEnabled(bool(self._selected))
        counts = Counter(
            a.symbol for i, a in enumerate(self.struct.atoms) if i not in self._hidden
        )
        if counts:
            sel_menu.addSeparator()
            ordered = sorted(counts.items(), key=lambda kv: (kv[0] != "C", kv[0] != "H", kv[0]))
            for sym, cnt in ordered:
                sel_menu.addAction(
                    tr("全部 {sym}（{cnt}）", sym=sym, cnt=cnt),
                    lambda _=False, s=sym: self._select_by_element(s),
                )

    def _populate_label_submenu(self, menu):
        lbl_menu = menu.addMenu(tr("原子标签"))
        cur = self.label_mode
        for mode_key, text in (("off", "关闭"), ("index", "仅编号"), ("symbol_index", "元素+编号")):
            act = lbl_menu.addAction(tr(text), lambda _=False, m=mode_key: self.set_label_mode(m))
            act.setCheckable(True)
            act.setChecked(cur == mode_key)

    def _place_at_selection_center(self):
        if len(self._selected) < 2:
            return
        center = self._coords[self._selected].mean(axis=0)
        if self._place_mode == "ring":
            self._place_ring_at(center=center)
        else:
            self._place_element_at(center=center)

    def _place_element_at_selection_center(self):
        if len(self._selected) < 2:
            return
        center = self._coords[self._selected].mean(axis=0)
        self._place_element_at(center=center)

    def _place_ring_at_selection_center(self):
        if len(self._selected) < 2:
            return
        if not getattr(self, "_active_ring", None) or not getattr(self, "_active_ring_smi", None):
            self._active_ring = "苯"
            self._active_ring_smi = "c1ccccc1"
            self._active_ring_site = None
        center = self._coords[self._selected].mean(axis=0)
        self._place_ring_at(center=center)

    def _toggle_freeze_selected(self):
        if not self._selected:
            return
        from core.atom_groups import frozen_atom_indices
        frozen_set = frozen_atom_indices(self.struct.atom_groups, self.struct.n_atoms)
        if all(idx in frozen_set for idx in self._selected):
            self._unfreeze_selected()
        else:
            self._freeze_selected()

    def _prompt_custom_bond_order(self, i: int, j: int) -> None:
        QtW, _, _ = _qt()
        cur = self.struct.bond_order(i, j)
        cur_val = 1.5 if cur == 15 else (float(cur) if float(cur) > 0 else 1.0)
        val, ok = QtW.QInputDialog.getDouble(
            self.canvas.native,
            tr("设置自定义键级"),
            tr("请输入化学键级（0 为断键，0.5 为半键/过渡态键）："),
            cur_val, 0.0, 6.0, 2,
        )
        if not ok:
            return
        if val <= 1e-6:
            self._mutate(tr("断键"), lambda: self.struct.remove_bond(i, j), keep_selection=True)
        else:
            self._mutate(tr("改键级"), lambda: self.struct.set_bond_order(i, j, round(float(val), 3)), keep_selection=True)

    def _unhide_atoms(self, indices) -> None:
        targets = {int(i) for i in (indices or ()) if int(i) in self._hidden}
        if not targets:
            return
        self._hidden.difference_update(targets)
        self._rebuild()
        self._status(tr("已恢复显示 {n} 个原子").format(n=len(targets)))

    def _build_context_menu(self, blank: bool | None = None, *, hidden_hit: int | None = None, pos=None):
        """上下文右键菜单：只放「当前对象」可执行的操作。

        - 选中原子：围绕所选原子的编辑、测量、冻结与选择操作；
        - 空白处：剪贴板、撤销重做、选择与视图类操作；
        全局显示参数（骨架样式、渲染精度等）统一收敛到「显示设置…」，工具盘已有的工具（放置元素、片段库、
        补氢、力场优化、万向节等）不在右键菜单重复出现。
        """
        from core.atom_groups import frozen_atom_indices

        QtW, _, _ = _qt()
        menu = QtW.QMenu(self.canvas.native)
        sel = list(self._selected)
        n = len(sel)
        if blank is None:
            blank = n == 0
        clip = self._clipboard
        has_clip = clip is not None and clip.n_atoms > 0

        def _caption(text: str) -> None:
            act = menu.addAction(text)
            act.setEnabled(False)

        if hidden_hit is not None and 0 <= hidden_hit < self.struct.n_atoms and hidden_hit in self._hidden:
            hsym = self.struct.symbol(hidden_hit)
            menu.addAction(
                tr("取消隐藏原子 {sym}{idx}").format(sym=hsym, idx=hidden_hit + 1),
                lambda _=False, idx=hidden_hit: self._unhide_atoms([idx]),
            )
            hgroup = [i for i in self.struct.connected_atoms([hidden_hit]) if i in self._hidden]
            if len(hgroup) > 1:
                menu.addAction(
                    tr("取消隐藏该隐藏片段（{n} 原子）").format(n=len(hgroup)),
                    lambda _=False, grp=hgroup: self._unhide_atoms(grp),
                )
            menu.addSeparator()

        if n >= 1 and not blank:
            if n == 1:
                i = sel[0]
                _caption(tr("原子 {atom}", atom=f"{self.struct.symbol(i)}{i + 1}"))
                menu.addAction(tr("更换元素…"), lambda: self._element_dialog(i))
                coordination = menu.addMenu(tr("配位构型"))
                occupied = len(self.struct.neighbors(i))
                chem = _chemistry()
                for key in dict.fromkeys(
                    chem.ELEMENT_FRAGMENTS[k].geometry
                    for k in chem.element_fragments(self.struct.symbol(i))
                ):
                    geom = chem.COORDINATION_GEOMS[key]
                    if key != "bare" and len(geom["vectors"]) <= occupied:
                        continue
                    coordination.addAction(
                        shape_name(key), lambda _=False, k=key: self._set_coordination_guides(i, k)
                    )
                coordination.setEnabled(not coordination.isEmpty())
                menu.addAction(tr("连接片段…"), lambda: self._fragment_dialog(anchor=i))
                act_chi = menu.addAction(tr("手性反转"), lambda: self._start_atom_tool("chirality"))
                act_chi.setEnabled(len(self.struct.neighbors(i)) >= 3)
            else:
                _caption(tr("已选 {n} 个原子", n=n))
                menu.addAction(tr("批量更换元素…"), lambda: self._element_dialog(indices=list(sel)))

            if n == 2:
                menu.addAction(tr("测量键长…"), lambda: self._builder_measure("bond", force_open=True))
                bo_menu = menu.addMenu(tr("设置键级"))
                cur_bo = self.struct.bond_order(sel[0], sel[1])
                for bo_lbl, bo_val in (
                    (tr("0.5 半键（过渡态）"), 0.5),
                    (tr("1 单键"), 1),
                    (tr("1.5 芳香键"), 15),
                    (tr("2 双键"), 2),
                    (tr("2.5 级键"), 2.5),
                    (tr("3 三键"), 3),
                ):
                    act_bo = bo_menu.addAction(
                        bo_lbl,
                        lambda _=False, a=sel[0], b=sel[1], v=bo_val: self._mutate(
                            tr("改键级"), lambda: self.struct.set_bond_order(a, b, v), keep_selection=True
                        ),
                    )
                    act_bo.setCheckable(True)
                    act_bo.setChecked(
                        (bo_val == 15 and (cur_bo == 15 or abs(float(cur_bo) - 1.5) < 1e-4))
                        or (bo_val != 15 and cur_bo != 15 and abs(float(cur_bo) - float(bo_val)) < 1e-4)
                    )
                bo_menu.addSeparator()
                bo_menu.addAction(tr("自定义键级…"), lambda a=sel[0], b=sel[1]: self._prompt_custom_bond_order(a, b))
                act_db = menu.addAction(tr("删除化学键"), lambda: self._start_atom_tool("delete_bond"))
                act_db.setEnabled(float(cur_bo) > 0)
            elif n == 3:
                menu.addAction(tr("测量键角…"), lambda: self._builder_measure("angle", force_open=True))
            elif n == 4:
                menu.addAction(tr("测量二面角…"), lambda: self._builder_measure("dihedral", force_open=True))
            if n >= 2:
                menu.addAction(tr("并环 / 合并"), self._fuse_or_merge)
                el_cur = getattr(self, "_active_element", "C")
                rn_cur = active_fragment_name(self)
                menu.addAction(tr("在选区中心放置 {el}", el=el_cur), self._place_element_at_selection_center)
                menu.addAction(tr("在选区中心放置片段（{rn}）", rn=rn_cur), self._place_ring_at_selection_center)

            menu.addSeparator()
            menu.addAction(tr("剪切\tCtrl+X"), self._cut_selection)
            menu.addAction(tr("复制\tCtrl+C"), self._copy_selection)
            if has_clip:
                menu.addAction(tr("粘贴（{n} 个原子）\tCtrl+V", n=clip.n_atoms), self._paste)
            menu.addAction(
                tr("删除\tDel"),
                lambda: self._mutate(tr("删除原子"), lambda: self._delete_selected()),
            )
            menu.addAction(tr("删除分支"), lambda: self._mutate(tr("删除分支"), lambda: self._delete_branch()))
            h_sub = menu.addMenu(tr("氢原子"))
            h_sub.addAction(tr("为所选原子补氢"), self._run_add_hydrogens)
            act_rm_h = h_sub.addAction(tr("删除所选氢或所选原子上的氢"), self._remove_hydrogens)
            act_rm_h.setEnabled(any(
                self.struct.symbol(k) == "H"
                or any(self.struct.symbol(nb) == "H" for nb in self.struct.neighbors(k))
                for k in sel
            ))

            menu.addSeparator()
            frozen_set = frozen_atom_indices(self.struct.atom_groups, self.struct.n_atoms)
            grp_menu = menu.addMenu(tr("冻结与原子群"))
            act_frz = grp_menu.addAction(tr("冻结所选原子"), self._freeze_selected)
            act_frz.setEnabled(any(idx not in frozen_set for idx in sel))
            act_unfrz = grp_menu.addAction(tr("解除冻结"), self._unfreeze_selected)
            act_unfrz.setEnabled(any(idx in frozen_set for idx in sel))
            grp_menu.addSeparator()
            existing_names = list(self.struct.atom_groups.keys())
            if existing_names:
                join_sub = grp_menu.addMenu(tr("加入已有原子群"))
                for gname in existing_names:
                    join_sub.addAction(gname, lambda _=False, gn=gname: self._add_selected_to_group(gn))
            grp_menu.addAction(tr("新建原子群…"), self._create_group_from_selected)
            self._populate_select_submenu(menu)
            menu.addAction(tr("隐藏所选原子\tCtrl+H"), self._hide_selected)
            if self._hidden:
                menu.addAction(tr("显示全部原子（已隐藏 {n}）\tCtrl+Shift+H", n=len(self._hidden)), self._unhide_all)

            # 万向节激活时才出现与所选对象相关的对齐操作
            if self.gimbal_active():
                gimbal_items = []
                if n == 2 and self.struct.bond_order(sel[0], sel[1]) > 0:
                    gimbal_items.append((tr("万向节对齐到所选化学键"),
                                         lambda: self.align_gimbal_to_bond(sel[0], sel[1])))
                if (getattr(self, "_gimbal_custom_pivot", None) is not None
                        or getattr(self, "_gimbal_custom_basis", None) is not None):
                    gimbal_items.append((tr("重置万向节枢轴与坐标系"), self.reset_gimbal_anchor))
                if gimbal_items:
                    menu.addSeparator()
                    for text, cb in gimbal_items:
                        menu.addAction(text, cb)
        else:
            has_ext_clip = False
            if not _INTERNAL_CLIP_ACTIVE or not has_clip:
                try:
                    from .structure2d import read_clipboard_structure
                    has_ext_clip = read_clipboard_structure(QtW.QApplication.clipboard()) is not None
                except Exception:  # noqa: BLE001
                    has_ext_clip = False
            if _INTERNAL_CLIP_ACTIVE and has_clip:
                menu.addAction(tr("粘贴（{n} 个原子）\tCtrl+V").format(n=clip.n_atoms), self._paste)
            elif has_ext_clip:
                menu.addAction(tr("粘贴化学结构（剪贴板）\tCtrl+V"), self._paste)
            elif has_clip:
                menu.addAction(tr("粘贴（{n} 个原子）\tCtrl+V").format(n=clip.n_atoms), self._paste)
            act_undo = menu.addAction(tr("撤销\tCtrl+Z"), self._undo)
            act_undo.setEnabled(bool(self._history or self._live_snapshot is not None))
            act_redo = menu.addAction(tr("重做\tCtrl+Y"), self._redo)
            act_redo.setEnabled(bool(self._future))
            if self.struct.n_atoms:
                menu.addSeparator()
                self._populate_select_submenu(menu)
            if self._hidden:
                menu.addAction(tr("显示全部原子（已隐藏 {n}）\tCtrl+Shift+H", n=len(self._hidden)), self._unhide_all)
            if getattr(self.struct, "open_valences", None):
                menu.addAction(
                    tr("清除未连接空键（{n}）", n=len(self.struct.open_valences)),
                    lambda: self._mutate(tr("清除空键"), lambda: self.struct.clear_open_valences()),
                )
            menu.addSeparator()
            self._populate_label_submenu(menu)
            menu.addAction(tr("重置视角") + "\tR", self._fit_camera)
            if not getattr(self,"display_requested",None) and self.appearance_requested is not None:
                menu.addAction(tr("显示设置…"), self.appearance_requested)
            if getattr(self, "export_requested", None) is not None:
                menu.addAction(tr("导出图像…"), self.export_requested)
        if getattr(self,"display_requested",None):
            self.display_requested(menu,pos)
        if self.job_submit_requested is not None:
            menu.addSeparator()
            menu.addAction(tr("生成输入文件 / 作业提交…"), self.job_submit_requested)
        return menu

    def _context_menu(self, pos, blank: bool | None = None):
        _, QtC, _ = _qt()
        hidden_hit = self._pick(pos, only_hidden=True) if self._hidden else None
        menu = self._build_context_menu(blank=blank, hidden_hit=hidden_hit,pos=pos)
        gpos = self.canvas.native.mapToGlobal(QtC.QPoint(int(pos[0]), int(pos[1])))
        try:
            menu.exec(gpos)
        finally:
            from shiboken6 import isValid
            if isValid(menu):
                menu.deleteLater()

    @staticmethod
    def _cjk_font_face():
        """返回能渲染中文的系统字体 face 名（vispy Text 默认 OpenSans 无中文字形，会变方框）。"""
        try:
            from vispy.util.fonts import list_fonts
            available = set(list_fonts())
        except Exception:
            return "OpenSans"
        for name in ("Microsoft YaHei UI", "Microsoft YaHei", "Microsoft JhengHei",
                     "Microsoft JhengHei UI", "SimHei", "SimSun", "KaiTi"):
            if name in available:
                return name
        return "OpenSans"

    def _draw_empty_hint(self):
        """空结构：画面中央显示打开文件的提示（中文用系统中文字体，避免方框）。"""
        from vispy.scene.visuals import Text
        self._hide_empty_hint()
        self._empty_hint = Text(
            tr("选择元素或环，再点击画布放置"),
            face=self._cjk_font_face(),
            color=(0.25, 0.25, 0.30, 1.0), font_size=16,
            anchor_x="center", anchor_y="center")
        self.view.add(self._empty_hint)

    def _hide_empty_hint(self):
        if self._empty_hint is not None:
            self._empty_hint.parent = None
            self._empty_hint = None

    # ── 状态 ──────────────────────────────────────────────────────────
    def _describe_selection(self):
        n = len(self._selected)
        if not n:
            self._status(tr("未选中"))
            return
        if n > 4:
            self._status(tr("已选 {n} 个原子", n=n))
            return
        atoms = "–".join(f"{self.struct.symbol(i)}{i + 1}" for i in self._selected)
        if n == 1:
            self._status(tr("已选原子 {atom}", atom=atoms))
            return
        if n == 2:
            msg = tr("{atoms} 键长 {d:.4f} Å", atoms=atoms, d=self.struct.distance(*self._selected))
        elif n == 3:
            msg = f"∠{atoms} = {self.struct.angle(*self._selected):.2f}°"
        else:
            try:
                msg = tr("二面角 {atoms} = {angle:.2f}°", atoms=atoms, angle=self.struct.dihedral(*self._selected))
            except ValueError:
                msg = tr("已选 {n} 个原子", n=n)
        self._status(msg + tr("（Enter 测量）"))

    def _status(self, text: str) -> None:
        title = f"structure_editor — {text}"
        self.canvas.title = title
        if self.status_changed is not None:
            self.status_changed(text)
        # 嵌入主窗口（单窗口合并）时不改主窗口标题，避免覆盖「ORCA View — 文件名」
        if getattr(self, "_win", None) is not None \
                and not getattr(self, "_embedded", False):
            self._win.setWindowTitle(title)
        print(f"[structure_editor] {text}")

    def show(self) -> None:
        if getattr(self, "_win", None) is not None:
            self._win.show()
        else:
            self.canvas.show()


# ── 模块级轻量桥（_is_ctrl/_is_shift/_is_alt/_point_in_polygon）──
def _is_ctrl(modifiers) -> bool:
    """判断事件修饰键里是否含 Control（兼容 vispy Key 对象与字符串两种表示）。"""
    return _has_mod(modifiers, "control") or _has_mod(modifiers, "ctrl")


def _has_mod(modifiers, want: str) -> bool:
    for m in (modifiers or []):
        name = getattr(m, "name", None) or str(m)
        if want in name.lower():
            return True
    return False


def _is_shift(modifiers) -> bool:
    return _has_mod(modifiers, "shift")


def _is_alt(modifiers) -> bool:
    return _has_mod(modifiers, "alt")


def _point_in_polygon(x, y, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
            inside = not inside
        j = i
    return inside
