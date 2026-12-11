# -*- coding: utf-8 -*-
"""显示设置统一预设、实时联动、Alt+Shift 无突变拖拽与全视图右键菜单回归测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from PySide6.QtWidgets import QApplication, QWidget

from core import i18n, settings
from display.settings_dialog import SettingsDialog
from vendor.orcaview.lighting import _matcap_texture
from vendor.orcaview.molecule import (
    SKELETON_PRESETS,
    build_ball_stick_meshes,
    preset_material,
    resolve_preset_appearance,
)


def _app():
    return QApplication.instance() or QApplication([])


class _FakeVertexBuffer:
    def __init__(self, initial: np.ndarray | None = None):
        self.last = (
            np.asarray(initial, dtype=np.float32).copy()
            if initial is not None else None
        )
        self.size = len(self.last) if self.last is not None else 0
        self.writes = 0
        self.sub_writes: list[tuple[int, int]] = []

    def set_data(self, data, convert=False):
        self.last = np.asarray(data, dtype=np.float32).copy()
        self.size = len(self.last)
        self.writes += 1

    def set_subdata(self, data, offset=0, copy=False):
        arr = np.asarray(data, dtype=np.float32)
        self.last[offset:offset + len(arr)] = arr.copy() if copy else arr
        self.sub_writes.append((int(offset), len(arr)))


class _FakeShadingFilter:
    def __init__(self, initial: np.ndarray | None = None):
        self.last_normals = (
            np.asarray(initial, dtype=np.float32).copy()
            if initial is not None else None
        )
        self.writes = 0
        self.sub_writes: list[tuple[int, int]] = []

    def set_normals_fast(self, normals):
        self.last_normals = np.asarray(normals, dtype=np.float32).copy()
        self.writes += 1

    def set_normals_subdata(self, normals, offset=0):
        arr = np.asarray(normals, dtype=np.float32)
        self.last_normals[offset:offset + len(arr)] = arr.copy()
        self.sub_writes.append((int(offset), len(arr)))


class DisplayStyleUnifiedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._patch_env = patch.dict(os.environ, {"LOCALAPPDATA": self._tmp.name})
        self._patch_env.start()
        self.addCleanup(self._patch_env.stop)
        self._patch_path = patch.object(settings, "_PATH", None)
        self._patch_path.start()
        self.addCleanup(self._patch_path.stop)
        i18n._language = None
        i18n._settings_path = None
        self.addCleanup(lambda: i18n.set_language("zh_CN", persist=False))

    def test_single_source_of_truth_and_clean_naming(self):
        from display.viewport3d import SKELETON_PRESETS as VP_PRESETS
        from modules.structure_viewer.viewer import STYLE_PRESETS
        from modules.surface_viewer import SurfaceControlWidget

        self.assertIs(SKELETON_PRESETS, VP_PRESETS)
        self.assertIs(SKELETON_PRESETS, STYLE_PRESETS)
        self.assertIn("graphite_satin", SKELETON_PRESETS)

        # 新预设「石墨球棍」配色、材质与正常键粗细验证
        gs = SKELETON_PRESETS["graphite_satin"]
        self.assertEqual(gs["label"], "石墨球棍")
        self.assertGreaterEqual(float(gs["bond_radius"]), 0.06)
        self.assertLessEqual(max(gs["color_overrides"]["C"]), 0.38)
        self.assertGreaterEqual(min(gs["color_overrides"]["H"]), 0.96)
        self.assertEqual(preset_material("graphite_satin"), "graphite_satin")
        tex = _matcap_texture("graphite_satin")
        self.assertIsNotNone(tex)

        # 全部预设均能生成有效球棍网格，且用户可见标签不含第三方软件名
        forbidden = ("gaussview", "cylview", "vmd", "魔童")
        coords = np.array([[0.0, 0.0, 0.0], [1.09, 0.0, 0.0], [-0.36, 1.03, 0.0]])
        syms = ["C", "H", "H"]
        for key, spec in SKELETON_PRESETS.items():
            lbl_low = spec["label"].lower()
            for bad in forbidden:
                self.assertNotIn(bad, lbl_low, f"Preset {key!r} label contains forbidden word {bad!r}: {spec['label']!r}")
            resolved = resolve_preset_appearance(key)
            am, bm = build_ball_stick_meshes(syms, coords, appearance=resolved, subdiv=1, radial=8)
            self.assertGreater(len(am["faces"]), 0)
            self.assertGreater(len(bm["faces"]), 0)

        # 设置页与曲面面板的骨架下拉列表与唯一真源 100% 一致且全部带图标
        dlg = SettingsDialog()
        self.addCleanup(dlg.close)
        dlg_keys = [dlg.combo_preset.itemData(i) for i in range(dlg.combo_preset.count())]
        self.assertEqual(dlg_keys, list(SKELETON_PRESETS.keys()))
        for i in range(dlg.combo_preset.count()):
            self.assertFalse(dlg.combo_preset.itemIcon(i).isNull())

        sw = SurfaceControlWidget()
        self.addCleanup(sw.close)
        sw_keys = [sw.combo_skeleton.itemData(i) for i in range(1, sw.combo_skeleton.count())]
        self.assertEqual(sw_keys, list(SKELETON_PRESETS.keys()))
        for i in range(1, sw.combo_skeleton.count()):
            self.assertFalse(sw.combo_skeleton.itemIcon(i).isNull())

    def test_settings_dialog_live_sync_all_tabs_editor_and_panels(self):
        from app.main import MainWindow
        from modules.surface_viewer import SurfaceControlWidget

        # 模拟两个已打开标签页 + 正在活动的编辑画布 + 轨道/曲面面板
        def _make_fake_canvas():
            cv = SimpleNamespace(
                appearance=resolve_preset_appearance("motong", bg="#FFFFFF"),
                _show_axes=True,
                _show_nonbonded=False,
                symbols=["C", "H"],
                coords=np.array([[0.0, 0.0, 0.0], [1.09, 0.0, 0.0]]),
                bond_overrides=[],
                load_structure=Mock(),
            )

            def _set_app(persist=True, **kwargs):
                cv.appearance.update(kwargs)

            cv.set_appearance = Mock(side_effect=_set_app)
            cv.set_mesh_quality = Mock()
            cv.set_show_axes = Mock(side_effect=lambda on: setattr(cv, "_show_axes", bool(on)))
            cv.set_show_nonbonded = Mock(side_effect=lambda on: setattr(cv, "_show_nonbonded", bool(on)))
            return cv

        cv0 = _make_fake_canvas()
        cv1 = _make_fake_canvas()
        editor_vc = SimpleNamespace(apply_appearance=Mock())
        orb_panel = SimpleNamespace(sync_skeleton_preset=Mock())
        surf_w = SurfaceControlWidget()
        self.addCleanup(surf_w.close)
        surf_dock = SimpleNamespace(widget=lambda: surf_w)

        host = SimpleNamespace(
            _docs=[
                {"canvas": cv0, "holder": QWidget(), "orbital_panel": orb_panel, "orbital_win": None},
                {"canvas": cv1, "holder": QWidget(), "orbital_panel": None, "orbital_win": None},
            ],
            canvas=cv0,
            _editing=True,
            _editor_vc=editor_vc,
            _edit_container=QWidget(),
            _orbital_windows=[],
            _structure_panels={"surfaces": surf_dock},
            _settings_dlg=None,
            _quality="high",
            _retranslate_ui=Mock(),
            _apply_file_watch_setting=Mock(),
        )
        host._on_quality = lambda q: MainWindow._on_quality(host, q)
        host._sync_appearance_to_all_views = lambda **kw: MainWindow._sync_appearance_to_all_views(host, **kw)

        dlg = SettingsDialog()
        self.addCleanup(dlg.close)
        host._settings_dlg = dlg
        dlg.settings_applied.connect(lambda p: MainWindow._apply_settings_payload(host, p))

        # 在设置中心切换骨架为「石墨球棍」并修改背景色与网格精度
        dlg._select_combo(dlg.combo_preset, "graphite_satin")
        dlg._set_bg_hex("#101418")
        dlg._select_combo(dlg.combo_mesh_quality, "ultra")
        dlg.chk_axes.setChecked(False)
        dlg.chk_nonbonded.setChecked(True)
        dlg._apply_changes()

        # 1) 持久化写入完整解析参数（供新打开文件继承）
        saved = settings.get("appearance", {})
        self.assertEqual(saved["preset"], "graphite_satin")
        self.assertEqual(saved["bg"], "#101418")
        self.assertAlmostEqual(saved["atom_scale"], SKELETON_PRESETS["graphite_satin"]["atom_scale"])
        self.assertAlmostEqual(saved["bond_radius"], SKELETON_PRESETS["graphite_satin"]["bond_radius"])

        # 2) 所有已打开标签页即时同步；切换精度原地重建不调用破坏状态的 load_structure
        for cv in (cv0, cv1):
            self.assertEqual(cv.appearance["preset"], "graphite_satin")
            self.assertEqual(cv.appearance["bg"], "#101418")
            self.assertFalse(cv._show_axes)
            self.assertTrue(cv._show_nonbonded)
            cv.set_mesh_quality.assert_called_with("ultra")
            cv.load_structure.assert_not_called()

        # 3) 编辑态画布即时同步
        editor_vc.apply_appearance.assert_called()
        applied_app = editor_vc.apply_appearance.call_args.args[0]
        self.assertEqual(applied_app["preset"], "graphite_satin")
        self.assertEqual(editor_vc.apply_appearance.call_args.kwargs["material"], "graphite_satin")

        # 4) 轨道与表面面板静默同步
        orb_panel.sync_skeleton_preset.assert_called_with("graphite_satin")
        self.assertEqual(surf_w.combo_skeleton.currentData(), "graphite_satin")

        # 5) 外部切换预设触发 sync_from_settings 时，必须保留设置窗内其他未应用的编辑
        dlg.edit_orca_dir.setText(r"C:\Pending\ORCA")
        dlg.edit_export_dir.setText(r"C:\Pending\Exports")
        host._sync_appearance_to_all_views(preset="gaussview", persist=True)
        self.assertEqual(dlg.combo_preset.currentData(), "gaussview")
        self.assertEqual(dlg.edit_orca_dir.text(), r"C:\Pending\ORCA")
        self.assertEqual(dlg.edit_export_dir.text(), r"C:\Pending\Exports")

        # 6) 若用户随后仅改语言，不应冲掉已微调的自定义 atom_scale
        custom = dict(settings.get("appearance", {}))
        custom["atom_scale"] = 1.42
        settings.set("appearance", custom)
        dlg.sync_from_settings()
        dlg._select_combo(dlg.combo_lang, "en_US")
        dlg._apply_changes()
        self.assertAlmostEqual(settings.get("appearance", {})["atom_scale"], 1.42)

    def test_alt_shift_drag_uses_inplace_mesh_without_style_mutation(self):
        from modules.structure_editor import geometry
        from modules.structure_editor.model import Atom, Structure
        from modules.structure_editor.viewer import ViewerCanvas

        # 构造两个孤立片段：片段 A = C-H (0,1)，片段 B = O-H (2,3)
        struct = Structure([
            Atom("C", 0.0, 0.0, 0.0),
            Atom("H", 1.09, 0.0, 0.0),
            Atom("O", 6.0, 0.0, 0.0),
            Atom("H", 6.96, 0.0, 0.0),
        ])
        coords = np.array([a.position for a in struct.atoms], dtype=np.float64)
        symbols = [a.symbol for a in struct.atoms]
        subdiv, radial = 1, 8
        atom_scale, bond_radius = 1.18, 0.064
        tpl_v, tpl_f = geometry.icosphere(subdiv)
        tpl_fv = tpl_v[tpl_f].astype(np.float32)
        radii = np.array([geometry.atom_radius(s) * atom_scale for s in symbols], dtype=np.float32)
        base_atom_fv = (
            tpl_fv[None, :, :, :] * radii[:, None, None, None]
            + coords.astype(np.float32)[:, None, None, :]
        ).reshape(len(symbols), -1, 3)

        bond_objs = struct.bonds()
        bonds = [(b.i, b.j) for b in bond_objs]
        orders = [b.order for b in bond_objs]
        bm = geometry.build_bond_mesh(
            coords, symbols, bonds, radial, radius=bond_radius, bond_orders=orders, atom_scale=atom_scale,
        )

        atom_vb = _FakeVertexBuffer(base_atom_fv.reshape(-1, 3))
        bond_vb = _FakeVertexBuffer(bm["face_verts"])
        bond_flt = _FakeShadingFilter(bm["normals"])
        atom_mesh = SimpleNamespace(
            visible=True, _vertices=atom_vb, _data_changed=False, transform=None,
        )
        bond_mesh = SimpleNamespace(
            visible=True, _vertices=bond_vb, _data_changed=False,
            shading_filter=bond_flt, transform=None,
        )

        editor = ViewerCanvas.__new__(ViewerCanvas)
        editor.np = np
        editor.struct = struct
        editor._coords = coords
        editor._symbols = symbols
        editor._atom_radii = np.array([geometry.atom_radius(s) for s in symbols])
        editor._hidden = set()
        editor._selected = []
        editor._marks = []
        editor._labels = None
        editor._mesh_atoms = atom_mesh
        editor._mesh_bonds = bond_mesh
        editor._mesh_atoms_ghost = None
        editor._mesh_bonds_ghost = None
        editor._mesh_open_bonds = None
        editor._display_bonds = bond_objs
        editor._mesh_atom_cache = {
            "vis_idx": [0, 1, 2, 3],
            "idx_to_vis": {0: 0, 1: 1, 2: 2, 3: 3},
            "base_face_verts": base_atom_fv,
            "coords_snap": coords.copy(),
        }
        editor._mesh_bond_cache = {
            "bonds": bonds,
            "orders": orders,
            "slices": list(bm["bond_slices"]),
            "radial": radial,
            "radius": bond_radius,
            "atom_scale": atom_scale,
            "base_face_verts": bm["face_verts"].copy(),
            "base_normals": bm["normals"].copy(),
        }
        editor._gimbal_preview = None
        editor._frag_state = None
        editor.canvas = SimpleNamespace(update=Mock())
        editor.scene = SimpleNamespace(
            visuals=SimpleNamespace(
                Markers=Mock(side_effect=AssertionError("Must NOT fall back to Markers during real drag")),
                Line=Mock(side_effect=AssertionError("Must NOT fall back to thin Line during real drag")),
            )
        )

        # 模拟 Alt+Shift 单原子平移原子 0
        ok = editor._begin_atom_translate(0, (100, 100))
        self.assertTrue(ok)
        self.assertIsNotNone(editor._gimbal_preview)
        self.assertEqual(editor._gimbal_preview[2][0], "inplace_mesh")
        # 关键断言：真实 3D 原子网格与化学键网格全程保持可见，绝不隐藏替换！
        self.assertTrue(atom_mesh.visible)
        self.assertTrue(bond_mesh.visible)

        # 实时位移原子 0 -> (+1.2, +0.5, 0)（仅局部 set_subdata 上传受影响顶点与法线，绝不全量上传）
        shift = np.array([1.2, 0.5, 0.0], dtype=np.float64)
        editor._gimbal_apply_preview_rt(np.eye(3), shift)
        self.assertEqual(atom_vb.writes, 0)
        self.assertEqual(atom_vb.sub_writes, [(0, base_atom_fv.shape[1])])
        self.assertEqual(bond_vb.writes, 0)
        s0, e0 = bm["bond_slices"][0]
        self.assertEqual(bond_vb.sub_writes, [(s0, e0 - s0)])
        self.assertEqual(bond_flt.writes, 0)
        self.assertEqual(bond_flt.sub_writes, [(s0, e0 - s0)])

        reshaped = atom_vb.last.reshape(len(symbols), -1, 3)
        np.testing.assert_allclose(
            reshaped[0] - base_atom_fv[0],
            np.broadcast_to(shift.astype(np.float32), reshaped[0].shape),
            atol=1e-5,
        )
        np.testing.assert_allclose(reshaped[1], base_atom_fv[1], atol=1e-6)
        np.testing.assert_allclose(reshaped[2], base_atom_fv[2], atol=1e-6)
        np.testing.assert_allclose(reshaped[3], base_atom_fv[3], atol=1e-6)

        # 未受影响的键（片段 B 的 O-H）保持逐字节一致，受影响的 C-H 键已更新
        s0, e0 = bm["bond_slices"][0]
        s1, e1 = bm["bond_slices"][1]
        self.assertFalse(np.allclose(bond_vb.last[s0:e0], bm["face_verts"][s0:e0]))
        np.testing.assert_allclose(bond_vb.last[s1:e1], bm["face_verts"][s1:e1], atol=1e-6)

        # 取消拖动后 GPU 顶点与法线必须无闪烁精确回滚
        editor._gimbal_clear_preview(commit=False)
        np.testing.assert_allclose(atom_vb.last, base_atom_fv.reshape(-1, 3), atol=1e-6)
        np.testing.assert_allclose(bond_vb.last, bm["face_verts"], atol=1e-6)
        np.testing.assert_allclose(bond_flt.last_normals, bm["normals"], atol=1e-6)
        self.assertTrue(atom_mesh.visible)
        self.assertTrue(bond_mesh.visible)

    def test_context_menus_complete_across_viewer_editor_and_orbital(self):
        from modules.orbital_viewer.viewer import OrbitalCanvas
        from modules.structure_editor.model import Atom, Structure
        from modules.structure_editor.viewer import ViewerCanvas
        from modules.structure_viewer.viewer import StructureCanvas

        def _menu_info(menu):
            top = {}
            for act in menu.actions():
                if not act.isSeparator():
                    top[act.text()] = act
            return top

        # 1) 查看视图（StructureCanvas）右键菜单
        sc = StructureCanvas.__new__(StructureCanvas)
        sc.unfreeze()
        sc_w = QWidget()
        sc._backend = SimpleNamespace(_vispy_get_native_canvas=lambda: sc_w)
        sc.symbols = ["C", "H"]
        sc.coords = np.array([[0.0, 0.0, 0.0], [1.09, 0.0, 0.0]])
        sc.selected = []
        sc._hidden = set()
        sc._tool_mode = "rotate"
        sc._label_mode = "off"
        sc._labels_on = False
        sc._quality = "high"
        sc._surface_kind = None
        sc._dipole_arrow = None
        sc._attr_colors = None
        sc._orbital_meshes = []
        sc._orbital_wire_lines = []
        sc.appearance = resolve_preset_appearance("graphite_satin", bg="#FFFFFF")
        sc.appearance_requested = Mock()
        sc.settings_requested = Mock()
        sc.preset_changed_requested = Mock()
        sc.quality_requested = Mock()
        sc.results_menu_requested = None
        sc.export_requested = Mock()
        sc.export_svg_requested = None
        sc.export_pdf_requested = None
        sc.job_submit_requested = Mock()
        sc.save_requested = Mock()
        sc.help_requested = None
        sc._open_in_editor = Mock()
        sc.hide_selected = Mock()
        sc.unhide_all = Mock()
        sc.select_all = Mock()
        sc.invert_selection = Mock()
        sc.select_connected_molecules = Mock()
        sc.select_by_element = Mock()
        sc.set_selection_tool = Mock()
        sc.set_label_mode = Mock()
        sc._fit_camera = Mock()

        m_view = sc._build_context_menu()
        t_view = _menu_info(m_view)
        # 全局显示参数统一收敛到「显示设置…」，右键菜单不再重复骨架样式 / 渲染精度 / 系统设置
        self.assertIn("显示设置…", t_view)
        for absent in ("骨架样式", "系统设置…", "渲染精度"):
            self.assertNotIn(absent, t_view)
        self.assertIn("编辑结构…", t_view)
        self.assertIn("生成输入文件 / 作业提交…", t_view)
        self.assertIn("导出图像", t_view)
        t_view["显示设置…"].trigger()
        sc.appearance_requested.assert_called_once_with()
        t_view["生成输入文件 / 作业提交…"].trigger()
        sc.job_submit_requested.assert_called_once_with()

        # 2) 编辑视图（ViewerCanvas）右键菜单（空白处 + 选中原子双分支）
        vc = ViewerCanvas.__new__(ViewerCanvas)
        vc.np = np
        vc.struct = Structure([Atom("C", 0.0, 0.0, 0.0), Atom("H", 1.09, 0.0, 0.0)])
        vc._coords = np.array([a.position for a in vc.struct.atoms], dtype=np.float64)
        vc._symbols = [a.symbol for a in vc.struct.atoms]
        vc._hidden = set()
        vc._selected = []
        vc._history = []
        vc._future = []
        vc._live_snapshot = None
        vc._label_mode = "off"
        vc._quality = "high"
        vc._place_mode = None
        vc._appearance_override = resolve_preset_appearance("graphite_satin", bg="#FFFFFF")
        vc._material_override = "graphite_satin"
        vc.canvas = SimpleNamespace(native=QWidget())
        vc.appearance_requested = Mock()
        vc.settings_requested = Mock()
        vc.preset_changed_requested = Mock()
        vc.quality_requested = Mock()
        vc.save_requested = Mock()
        vc.job_submit_requested = Mock()

        vc._clipboard = None
        vc._atom_tool = None
        vc.measure_mode = None
        vc.struct.atom_groups = {}
        vc.gimbal_active = lambda: False
        # 空白处：只有剪贴板 / 撤销重做 / 选择 / 视图类操作
        t_blank = _menu_info(vc._build_context_menu(blank=True))
        self.assertIn("显示设置…", t_blank)
        self.assertIn("生成输入文件 / 作业提交…", t_blank)
        for absent in ("骨架样式", "系统设置…", "渲染精度", "从 2D 结构式导入…", "放置元素…", "环与片段库…",
                       "力场优化全分子 (G)", "三维万向节（开/关）  W", "保存结构  Ctrl+S"):
            self.assertNotIn(absent, t_blank)
        t_blank["显示设置…"].trigger()
        vc.appearance_requested.assert_called_once_with()
        t_blank["生成输入文件 / 作业提交…"].trigger()
        vc.job_submit_requested.assert_called_once_with()
        # 选中原子：围绕对象的编辑操作，不出现全局设置与工具盘已有工具
        vc._selected = [0]
        t_atom = _menu_info(vc._build_context_menu(blank=False))
        self.assertIn("更换元素…", t_atom)
        self.assertIn("连接片段…", t_atom)
        for absent in ("骨架样式", "渲染精度", "力场优化选中片段 (G)", "三维万向节（开/关）  W"):
            self.assertNotIn(absent, t_atom)

        # 3) 独立轨道画布（OrbitalCanvas）右键菜单
        oc = OrbitalCanvas.__new__(OrbitalCanvas)
        oc.unfreeze()
        oc_w = QWidget()
        oc._backend = SimpleNamespace(_vispy_get_native_canvas=lambda: oc_w)
        oc._skeleton_preset = "graphite_satin"
        oc._atoms_on = True
        oc.edit_requested = Mock()
        oc.skeleton_preset_requested = Mock()
        oc.appearance_requested = Mock()
        oc.settings_requested = Mock()
        oc.export_requested = Mock()
        oc.atoms_toggle_requested = Mock()
        oc.fit_camera = Mock()

        m_orb = oc._build_context_menu()
        t_orb = _menu_info(m_orb)
        self.assertIn("显示设置…", t_orb)
        self.assertNotIn("骨架样式", t_orb)
        self.assertNotIn("系统设置…", t_orb)
        self.assertIn("显示分子骨架", t_orb)
        self.assertIn("导出图像…", t_orb)
        self.assertIn("重置视角", t_orb)

        # 4) 验证真实 OrbitalWindow._open_win_settings 存在且 _build_ui 接线了 settings_requested
        import inspect
        from modules.orbital_viewer.viewer import OrbitalPanel, OrbitalWindow
        self.assertTrue(callable(getattr(OrbitalWindow, "_open_win_settings", None)))
        self.assertIn("self.canvas.settings_requested = self._open_win_settings",
                      inspect.getsource(OrbitalWindow._build_ui))

        # 5) 验证 OrbitalPanel.activate_initial 在发出默认样式信号期间置位 _initializing_style
        seen_init_flags = []
        fake_p = OrbitalPanel.__new__(OrbitalPanel)
        fake_p._current = 0
        fake_p._emit_active_style = lambda: seen_init_flags.append(bool(getattr(fake_p, "_initializing_style", False)))
        fake_p._start_frontier_prefetch = lambda: None
        OrbitalPanel.activate_initial(fake_p)
        self.assertEqual(seen_init_flags, [True])
        self.assertFalse(getattr(fake_p, "_initializing_style", False))

    def test_fresh_default_skeleton_is_ceramic_across_all_views(self):
        """全新配置下主查看器、编辑器、轨道面板与设置页必须全部默认「陶瓷球棍 (motong)」。"""
        _app()
        from pathlib import Path
        from display.settings_dialog import SettingsDialog
        from modules.orbital_viewer.viewer import CLASSIC_FOUR_STYLES, OrbitalPanel
        from modules.structure_editor.viewer import ViewerCanvas
        from modules.structure_viewer.viewer import DEFAULT_APPEARANCE

        with patch.object(settings, "get", side_effect=lambda k, d=None: d):
            self.assertEqual(DEFAULT_APPEARANCE["preset"], "motong")
            self.assertEqual(preset_material(DEFAULT_APPEARANCE["preset"]), "ceramic")
            self.assertEqual(CLASSIC_FOUR_STYLES[0]["skeleton"], "motong")

            vc = ViewerCanvas.__new__(ViewerCanvas)
            vc._appearance_override = None
            vc._material_override = None
            app_ed, mat_ed = vc._resolved_appearance()
            self.assertEqual(app_ed["preset"], "motong")
            self.assertEqual(mat_ed, "ceramic")

            dlg = SettingsDialog()
            self.addCleanup(dlg.close)
            self.assertEqual(dlg.combo_preset.currentData(), "motong")

            water_m = Path(__file__).resolve().parents[2] / "tests" / "data" / "water.molden"
            if water_m.exists():
                pnl = OrbitalPanel(str(water_m))
                self.addCleanup(pnl.stop_background)
                self.assertEqual(pnl.combo_skeleton.currentData(), "motong")
                self.assertEqual(pnl.combo_preset.currentData(), "semi_red_blue")


if __name__ == "__main__":
    unittest.main()
