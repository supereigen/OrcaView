# -*- coding: utf-8 -*-
"""modules.structure_editor.test_modeling_upgrades —— 分子建模 10 项系统升级全链路回归测试。"""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication, QWidget

from core.atom_groups import (
    DEFAULT_FREEZE_GROUP,
    add_atoms_to_group,
    freeze_atoms,
    frozen_atom_indices,
    remap_atom_groups,
    unfreeze_atoms,
)
from modules.structure_editor import forcefield, ring_library
from modules.structure_editor.icons import make_icon
from modules.structure_editor.model import Atom, Structure
from modules.structure_editor.modeling_ops import (
    add_hydrogens_scoped,
    fuse_or_merge_selection,
    is_metal_symbol,
    remove_hydrogens_scoped,
    replace_elements_with_fragment,
)
from modules.structure_editor.smiles_3d import _smiles_to_3d_native, smiles_to_3d_structure
from modules.structure_editor.viewer import ViewerCanvas


def _app():
    return QApplication.instance() or QApplication([])


def _ethane() -> Structure:
    """构造标准乙烷 CH3-CH3（0,1 为 C，2..4 连 C0，5..7 连 C1）。"""
    s = Structure([
        Atom("C", 0.0, 0.0, 0.0),
        Atom("C", 1.54, 0.0, 0.0),
        Atom("H", -0.36, 1.03, 0.0),
        Atom("H", -0.36, -0.51, 0.89),
        Atom("H", -0.36, -0.51, -0.89),
        Atom("H", 1.90, -1.03, 0.0),
        Atom("H", 1.90, 0.51, 0.89),
        Atom("H", 1.90, 0.51, -0.89),
    ])
    s.add_bond(0, 1, 1)
    for h in (2, 3, 4):
        s.add_bond(0, h, 1)
    for h in (5, 6, 7):
        s.add_bond(1, h, 1)
    return s


def _make_stub_vc(struct: Structure) -> ViewerCanvas:
    """构造无 GL 依赖的 ViewerCanvas 轻量测试实例，用于直接检验交互与工具盘逻辑。"""
    vc = ViewerCanvas.__new__(ViewerCanvas)
    vc.np = np
    vc.struct = struct.copy()
    vc.source = SimpleNamespace(name="test.xyz", suffix=".xyz")
    vc._dirty = False
    vc._edited = False
    vc._saved_path = None
    vc._optimizing = False
    vc._closed = False
    vc._selected = []
    vc._hidden = set()
    vc.job_submit_requested = None
    vc.open_files_requested = None
    vc.status_changed = None
    vc.atom_groups_changed = None
    vc._label_mode = "off"
    vc._labels = None
    vc._label_font_size = 9.0
    vc._sel_mode = None
    vc._sel_rect = None
    vc._sel_lasso = []
    vc._sel_overlay = None
    vc._atom_tool = None
    vc._place_mode = None
    vc._active_element = "C"
    vc._active_fragment = "tetrahedral"
    vc._placement_fill = "hydrogens"
    vc._active_ring = "苯"
    vc._active_ring_smi = "c1ccccc1"
    vc._fragment_library_tab = 0
    vc._fragment_loading = None
    vc.measure_mode = None
    vc.measure_picks = []
    vc._measure_panel = None
    vc._live_snapshot = None
    vc._history = []
    vc._future = []
    vc._drag_kind = None
    vc._drag_last = None
    vc._press_pos = None
    vc._press_button = None
    vc._press_ctrl = False
    vc._press_alt = False
    vc._frag_state = None
    vc._grabbed = False
    vc._last_click_pre_sel = None
    vc._marks = []
    vc._hovered_atom = None
    vc._preview_line = None
    vc._hover_mark = None
    vc._appearance_override = None
    vc._material_override = None
    vc._tool_mode = "rotate"
    vc._gimbal_active = False
    vc._gimbal_drag = None
    vc._gimbal_popover = None
    vc._gimbal_custom_pivot = None
    vc._gimbal_custom_basis = None
    vc.canvas = SimpleNamespace(native=QWidget(), size=(900, 650), title="", update=Mock())
    vc.view = SimpleNamespace(
        camera=SimpleNamespace(center=(0.0, 0.0, 0.0), scale_factor=10.0),
        add=Mock(),
        scene=object(),
    )
    vc._sync()
    vc._display_bonds = vc.struct.bonds()
    vc._rebuild = Mock()
    vc._recenter = Mock()
    vc._fit_camera = Mock()
    vc._draw_selection = Mock()
    vc._refresh_lighting = Mock()
    vc._clear_hover = Mock()
    vc._update_hover = Mock()
    vc._gimbal_hover = Mock(return_value=False)
    vc._notify_symmetry_geometry_changed = Mock()
    vc.status_log = []
    vc._status = lambda msg: vc.status_log.append(msg)
    return vc


class ModelingCoreOpsTests(unittest.TestCase):
    """覆盖条目 4、6、8、9、10 的核心纯逻辑算法。"""

    def test_replace_bare_vs_coordinated_fragments(self):
        # 1) 裸原子 N 替换乙烷的 C1：仅换元素符号，原有 3 个 H 全部保留
        s = _ethane()
        out_bare = replace_elements_with_fragment(s, [1], "N", frag_key="bare")
        self.assertEqual(out_bare.symbol(1), "N")
        self.assertEqual(out_bare.n_atoms, 8)
        self.assertEqual(len([nb for nb in out_bare.neighbors(1) if out_bare.symbol(nb) == "H"]), 3)

        # 2) 配位片段 pyramidal_n (—N—) 替换 C1：自动删 1 个多余 H -> 乙胺 CH3-NH2 (7 原子)
        out_nh2 = replace_elements_with_fragment(s, [1], "N", frag_key="pyramidal_n")
        self.assertEqual(out_nh2.symbol(1), "N")
        self.assertEqual(out_nh2.n_atoms, 7)
        self.assertEqual(len([nb for nb in out_nh2.neighbors(1) if out_nh2.symbol(nb) == "H"]), 2)

        # 3) 苯环 C-H 替换为芳香 N (aromatic_pair)：自动删 H -> 吡啶 (11 原子)
        benz = ring_library.get_ready_structure("c1ccccc1")
        self.assertEqual(benz.n_atoms, 12)
        pyr = replace_elements_with_fragment(benz, [0], "N", frag_key="aromatic_pair")
        self.assertEqual(pyr.symbol(0), "N")
        self.assertEqual(pyr.n_atoms, 11)
        self.assertEqual(len([nb for nb in pyr.neighbors(0) if pyr.symbol(nb) == "H"]), 0)

        # 4) 乙烷 C1 替换为末端羰基氧 =O (terminal_oxygen)：升级 C=O 双键并删全部 3 个 H
        out_o = replace_elements_with_fragment(s, [1], "O", frag_key="terminal_oxygen")
        self.assertEqual(out_o.symbol(1), "O")
        self.assertEqual(out_o.bond_order(0, 1), 2)
        self.assertEqual(out_o.n_atoms, 5)  # C0 + O1 + 3H(on C0)

        # 5) 乙胺 —NH2 替换回 tetrahedral C：自动补 1 个 H -> 乙烷 (8 原子)
        back_c = replace_elements_with_fragment(out_nh2, [1], "C", frag_key="tetrahedral")
        self.assertEqual(back_c.symbol(1), "C")
        self.assertEqual(back_c.n_atoms, 8)

    def test_add_and_remove_hydrogens_scoped_and_metal_safe(self):
        # Fe 八面体带 6 条未连接空配位键 + 一个裸 C 原子
        s = Structure([
            Atom("Fe", 0.0, 0.0, 0.0),
            Atom("C", 4.5, 0.0, 0.0),
            Atom("O", 8.0, 0.0, 0.0),
        ])
        s.add_open_valences(0, [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)], order=1)
        self.assertTrue(is_metal_symbol("Fe"))

        # 仅选中 C(1) 补氢：仅 C 补 4 H，O 不动，Fe 绝不补 H 且 6 条金属空键原样保留
        s1, added1 = add_hydrogens_scoped(s, selected=[1])
        self.assertEqual(added1, 4)
        self.assertEqual(len([nb for nb in s1.neighbors(0) if s1.symbol(nb) == "H"]), 0)
        self.assertEqual(len(s1.open_valences), 6)
        self.assertEqual(len([nb for nb in s1.neighbors(2) if s1.symbol(nb) == "H"]), 0)

        # 全分子补氢：O 补 2 H，Fe 依然绝不补成 Fe-H 氢化物，金属空配位键保持完好
        s2, added2 = add_hydrogens_scoped(s1, selected=None)
        self.assertEqual(added2, 2)
        self.assertEqual(len([nb for nb in s2.neighbors(0) if s2.symbol(nb) == "H"]), 0)
        self.assertEqual(len(s2.open_valences), 6)

        # 删氢：选中 C(1) 时仅删除连在 C 上的 4 个 H，保留水分子的 2 个 H
        s3, rm1 = remove_hydrogens_scoped(s2, selected=[1])
        self.assertEqual(rm1, 4)
        self.assertEqual(sum(1 for a in s3.atoms if a.symbol == "H"), 2)

        # 全分子删氢
        s4, rm2 = remove_hydrogens_scoped(s3, selected=None)
        self.assertEqual(rm2, 2)
        self.assertEqual(sum(1 for a in s4.atoms if a.symbol == "H"), 0)

    def test_fuse_spatial_overlap_weld_cleans_conflict_h(self):
        # 两个甲烷碎片在 C0(0,0,0) 与 C5(0.3,0,0) 重叠（距离 0.3 <= 0.85 Å）
        m1 = _ethane()  # 8 原子，先取两个孤立甲基/乙烷：给 C1 与另一乙烷的 C0 重叠
        m2 = _ethane()
        m1.atom_groups = {"freeze_c0": {"atoms": [0], "kind": "geometry"}}
        s = m1.copy()
        s.merge(m2, offset=(1.84, 0.0, 0.0), infer_cross_bonds=False)
        # m1.C1 在 (1.54, 0, 0)，m2.C0 在 (1.84, 0, 0)，间距 0.30 Å
        merged, welded, msg = fuse_or_merge_selection(s, [1, 8], overlap_tol=0.85)
        self.assertIn("焊合", msg)
        self.assertEqual(len(welded), 1)
        w = welded[0]
        # 焊合后的中心 C 连接 2 个 C（m1.C0 与 m2.C1）并自动清理多余冲突 H，最多保留 2 个 H
        h_nbs = [nb for nb in merged.neighbors(w) if merged.symbol(nb) == "H"]
        c_nbs = [nb for nb in merged.neighbors(w) if merged.symbol(nb) == "C"]
        self.assertEqual(len(c_nbs), 2)
        self.assertLessEqual(len(h_nbs), 2)
        # 冻结群下标正确保留
        self.assertEqual(merged.atom_groups["freeze_c0"]["atoms"], [0])

    def test_fuse_4_atom_ring_fusion_makes_unfolded_naphthalene(self):
        b1 = ring_library.get_ready_structure("c1ccccc1")
        b2 = ring_library.get_ready_structure("c1ccccc1")
        s = b1.copy()
        off_idx = s.merge(b2, offset=(6.0, 0.0, 0.0), infer_cross_bonds=False)
        # 选 b1 的成键边 (0, 1) 与 b2 的成键边 (off_idx[0], off_idx[1])
        merged, welded, msg = fuse_or_merge_selection(s, [0, 1, off_idx[0], off_idx[1]])
        self.assertIn("并环合并", msg)
        # 萘 C10H8 = 18 原子（10 C + 8 H，4 个桥头多余 H 自动清理）
        self.assertEqual(merged.n_atoms, 18)
        self.assertEqual(sum(1 for a in merged.atoms if a.symbol == "C"), 10)
        self.assertEqual(sum(1 for a in merged.atoms if a.symbol == "H"), 8)
        # 检查两环朝外侧展开不折叠：全部碳原子两两最小距离 > 1.2 Å
        c_pts = np.array([a.position for a in merged.atoms if a.symbol == "C"])
        min_cc = min(
            float(np.linalg.norm(c_pts[i] - c_pts[j]))
            for i in range(len(c_pts)) for j in range(i + 1, len(c_pts))
        )
        self.assertGreater(min_cc, 1.25)

    def test_fuse_2_atom_spiro_fusion_cleans_h_and_avoids_clash(self):
        c1 = ring_library.get_ready_structure("C1CCCCC1")  # 18 atoms (C6H12)
        c2 = ring_library.get_ready_structure("C1CCCCC1")
        s = c1.copy()
        off = s.merge(c2, offset=(7.0, 0.0, 0.0), infer_cross_bonds=False)
        merged, welded, msg = fuse_or_merge_selection(s, [0, off[0]])
        self.assertIn("螺环", msg)
        # 螺[5.5]十一烷 C11H20 = 31 原子（原 36 - 1 焊合 C - 4 冲突 H）
        self.assertEqual(merged.n_atoms, 31)
        self.assertEqual(sum(1 for a in merged.atoms if a.symbol == "C"), 11)
        self.assertEqual(sum(1 for a in merged.atoms if a.symbol == "H"), 20)
        # 螺环中心原子成 4 条 C-C 键、0 条 C-H 键
        w = welded[0]
        self.assertEqual(len([nb for nb in merged.neighbors(w) if merged.symbol(nb) == "C"]), 4)
        self.assertEqual(len([nb for nb in merged.neighbors(w) if merged.symbol(nb) == "H"]), 0)

    def test_smiles_3d_baked_and_native_fallback(self):
        # 预烘焙命中
        s_benz = smiles_to_3d_structure("c1ccccc1")
        self.assertEqual(s_benz.n_atoms, 12)
        # 原生纯 Python SMILES -> 3D 兜底（精简无 RDKit EXE 路径）
        for smi, exp_c, exp_o in (
            ("CCO", 2, 1),
            ("c1ccccc1C(=O)O", 7, 2),
            ("c1ccc2ccccc2c1", 10, 0),
        ):
            st = _smiles_to_3d_native(smi)
            self.assertEqual(sum(1 for a in st.atoms if a.symbol == "C"), exp_c)
            self.assertEqual(sum(1 for a in st.atoms if a.symbol == "O"), exp_o)
            self.assertGreater(sum(1 for a in st.atoms if a.symbol == "H"), 0)
            pts = np.array([a.position for a in st.atoms])
            self.assertTrue(np.all(np.isfinite(pts)))
            self.assertGreater(float(np.ptp(pts)), 1.5)
        with self.assertRaises(ValueError):
            _smiles_to_3d_native("C1CC")  # 未闭合环必须报错
        with self.assertRaises(ValueError):
            _smiles_to_3d_native("C=")    # 末尾悬空键必须报错
        with self.assertRaises(ValueError):
            _smiles_to_3d_native("C[C@H](O)N")  # 原生精简路径显式拒绝 @ 立体标记
        with self.assertRaises(ValueError):
            _smiles_to_3d_native("F/C=C/F")     # 原生精简路径显式拒绝 / \ 顺反标记

    def test_bare_replace_rebuilds_guides_and_hidden_remaps_on_h_delete(self):
        _app()
        # 1) 带空键的原子用裸元素替换时，应按新元素构型重建引导空键
        s = Structure([Atom("C", 0.0, 0.0, 0.0)])
        s.add_open_valences(0, [(1, 0, 0), (-1, 0, 0)], order=1)
        out = replace_elements_with_fragment(s, [0], "N", frag_key="bare")
        self.assertEqual(out.symbol(0), "N")
        self.assertGreater(len(out.open_valences), 0)

        # 2) 配位片段替换删掉前列 H 时，隐藏原子下标必须同步重映射而不偏移到错误原子
        vc = _make_stub_vc(_ethane())
        # 乙烷：0=C, 1=C, 2..4=H(on C0), 5..7=H(on C1)；先隐藏 7(H8)，再把 C0(0) 替换为 =O 删除 H(2,3,4)
        vc._hidden = {7}
        vc._replace_elements([0], "O", frag_key="terminal_oxygen")
        # C0(0) 的 3 个 H(2,3,4) 被删，原下标 7 左移 3 位变成 4
        self.assertEqual(vc.struct.n_atoms, 5)
        self.assertEqual(vc._hidden, {4})

    def test_freeze_ssot_helpers_and_forcefield_respect_frozen(self):
        g0, gname, added = freeze_atoms({}, [0, 1], n_atoms=8)
        self.assertEqual(gname, DEFAULT_FREEZE_GROUP)
        self.assertEqual(added, 2)
        self.assertEqual(frozen_atom_indices(g0, 8), {0, 1})

        g1 = add_atoms_to_group(g0, "甲基", [0, 2, 3, 4], kind="selection", n_atoms=8)
        self.assertEqual(frozen_atom_indices(g1, 8), {0, 1})

        g2, removed = unfreeze_atoms(g1, [0], n_atoms=8)
        self.assertEqual(removed, 1)
        self.assertEqual(frozen_atom_indices(g2, 8), {1})

        # 全部解除冻结后，默认冻结群自动清理
        g3, removed2 = unfreeze_atoms(g2, [1], n_atoms=8)
        self.assertEqual(removed2, 1)
        self.assertNotIn(DEFAULT_FREEZE_GROUP, g3)
        self.assertIn("甲基", g3)

        # 力场优化必须严格钉住冻结原子
        s = _ethane()
        s.set_position(1, 2.30, 0.0, 0.0)  # 故意拉长 C0-C1 键
        s.atom_groups = {DEFAULT_FREEZE_GROUP: {"atoms": [0, 1], "kind": "geometry"}}
        p0_before = s.atoms[0].position
        p1_before = s.atoms[1].position
        opt = forcefield.optimize(s, indices=None, ff="OV_UFF", max_iters=300)
        np.testing.assert_allclose(opt.atoms[0].position, p0_before, atol=1e-6)
        np.testing.assert_allclose(opt.atoms[1].position, p1_before, atol=1e-6)

        # 全部原子均冻结时直接返回无位移拷贝
        s.atom_groups = {DEFAULT_FREEZE_GROUP: {"atoms": list(range(s.n_atoms)), "kind": "geometry"}}
        opt_all_frozen = forcefield.optimize(s, indices=None, ff="OV_UFF", max_iters=200)
        for i in range(s.n_atoms):
            np.testing.assert_allclose(opt_all_frozen.atoms[i].position, s.atoms[i].position, atol=1e-9)


class ModelingUITests(unittest.TestCase):
    """覆盖条目 1、2、5、6、7、9、10 的交互与工具盘单元测试。"""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_icons_builder_layout_and_ring_persistence(self):
        # 条目 1 & 6 新图标可无异常渲染
        for name in ("delete_item", "clean_h", "import_smiles"):
            ic = make_icon(name, 20)
            self.assertFalse(ic.isNull(), f"图标 {name} 渲染为空")

        vc = _make_stub_vc(_ethane())
        palette = vc.builder_dock()
        keys = list(vc._builder_btns.keys())
        self.assertNotIn("internals", keys)
        self.assertNotIn("element_pick", keys)
        self.assertEqual(
            keys,
            [
                "add_h", "delete_item", "chirality",
                "bond_len", "bond_angle", "dihedral",
                "optimize", "clean_h", "import_smiles",
                "gimbal", "undo", "redo",
            ],
        )

        # 顶部环卡片保留上次选择的片段，不再重置回“苯”
        vc._active_ring = "吡啶"
        vc._active_ring_smi = "c1ccncc1"
        vc._refresh_builder()
        vc._builder_ring_clicked()
        self.assertEqual(vc._active_ring, "吡啶")
        self.assertEqual(vc._active_ring_smi, "c1ccncc1")
        self.assertEqual(vc._place_mode, "ring")
        self.assertFalse(vc._ring_btn.icon().isNull())

        # 旧模态测量/键级框已彻底清理
        self.assertFalse(hasattr(ViewerCanvas, "_measure_dialog"))
        self.assertFalse(hasattr(ViewerCanvas, "_bond_type_dialog"))
        self.assertFalse(hasattr(ViewerCanvas, "_dihedral_dialog"))
        palette.close()

    def test_enter_opens_measure_panel_and_3atom_1based_status(self):
        from vispy import keys as vkeys

        vc = _make_stub_vc(_ethane())
        vc.builder_dock()
        vc._selected = [0, 1, 5]
        vc._describe_selection()
        # 条目 7：3 原子状态栏必须为 1-based（C1–C2–H6），绝非 0-based（∠0–1–5）
        self.assertIn("C1–C2–H6", vc.status_log[-1])
        self.assertNotIn("∠0–1–5", vc.status_log[-1])

        # 条目 2：按 Enter 直接呼出悬浮 MeasurePanel 并自动带入当前 3 个原子
        vc._on_key(SimpleNamespace(key=vkeys.ENTER, text="", modifiers=()))
        self.assertEqual(vc.measure_mode, "angle")
        self.assertEqual(vc.measure_picks, [0, 1, 5])

    def test_delete_mode_removes_open_valence_guide(self):
        s = Structure([Atom("C", 0.0, 0.0, 0.0)])
        s.add_open_valences(0, [(1.0, 0.0, 0.0)], order=1)
        vc = _make_stub_vc(s)
        vc._atom_tool = "delete_atom"
        vc._pick = lambda pos, exact=False: None
        vc._pick_open_valence = lambda pos: 0
        vc._click_select((100, 100), ())
        self.assertEqual(len(vc.struct.open_valences), 0)

    def test_cross_tab_clipboard_and_paste_offset_fix(self):
        # 故意把分子放在远离原点的 (20, 10, 5)，验证粘贴不会叠加两遍重心飞到 x≈42
        s1 = _ethane()
        s1.translate(20.0, 10.0, 5.0)
        vc1 = _make_stub_vc(s1)
        vc1._selected = list(range(s1.n_atoms))
        vc1._copy_selection()

        # 同标签粘贴：新复制体应紧邻原分子右侧约 +2 Å，而不是飞到 x > 35
        vc1._paste()
        self.assertEqual(vc1.struct.n_atoms, 16)
        orig_max_x = max(a.x for a in vc1.struct.atoms[:8])
        new_min_x = min(a.x for a in vc1.struct.atoms[8:])
        self.assertAlmostEqual(new_min_x - orig_max_x, 2.0, places=3)

        # 跨标签粘贴到空白标签页 vc2：共享剪贴板生效且居中于原点
        vc2 = _make_stub_vc(Structure())
        vc2._paste()
        self.assertEqual(vc2.struct.n_atoms, 8)
        cx, cy, cz = vc2.struct.center()
        self.assertAlmostEqual(cx, 0.0, places=4)
        self.assertAlmostEqual(cy, 0.0, places=4)
        self.assertAlmostEqual(cz, 0.0, places=4)

    def test_double_click_selects_isolated_molecule_and_blank_clears(self):
        s = _ethane()
        off = s.merge(_ethane(), offset=(8.0, 0.0, 0.0), infer_cross_bonds=False)
        vc = _make_stub_vc(s)
        # 模拟点中第一分子中的原子 2
        vc._pick = lambda pos, exact=False: 2
        vc._on_mouse_double_click(SimpleNamespace(button=1, pos=(50, 50), modifiers=()))
        self.assertEqual(vc._selected, list(range(8)))

        # Ctrl+双击第二分子中的原子 off[0] -> 追加选中完整第二分子
        vc._pick = lambda pos, exact=False: off[0]
        vc._on_mouse_double_click(SimpleNamespace(button=1, pos=(250, 50), modifiers=("Control",)))
        self.assertEqual(sorted(vc._selected), list(range(16)))

        # 真实 Qt 事件顺序模拟：Ctrl+双击已全选的第二分子时，先发生一次 click_select 取消 off[0]，
        # 随后 double_click 必须依据 click 前选区将整个第二分子取消选中，而不是把 off[0] 加回来
        vc._pick = lambda pos, exact=False: off[0]
        vc._click_select((250, 50), ("Control",))  # 第 1 击 release 暂时取消 off[0]
        self.assertNotIn(off[0], vc._selected)
        vc._on_mouse_double_click(SimpleNamespace(button=1, pos=(250, 50), modifiers=("Control",)))
        self.assertEqual(vc._selected, list(range(8)))

        # 双击空白处 -> 清空选择
        vc._pick = lambda pos, exact=False: None
        vc._on_mouse_double_click(SimpleNamespace(button=1, pos=(500, 500), modifiers=()))
        self.assertEqual(vc._selected, [])

    def test_all_frozen_optimize_and_clean_h_warn_without_noop_run(self):
        s = _ethane()
        s.atom_groups = {DEFAULT_FREEZE_GROUP: {"atoms": list(range(s.n_atoms)), "kind": "geometry"}}
        vc = _make_stub_vc(s)
        vc._optimize()
        self.assertFalse(vc._optimizing)
        self.assertIn("均已冻结", vc.status_log[-1])

        vc._clean_hydrogens()
        self.assertFalse(vc._optimizing)
        self.assertIn("均已冻结", vc.status_log[-1])


    def test_preview_card_double_click_opens_picker(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from modules.structure_editor.builder import _SplitPreviewCard

        card = _SplitPreviewCard()
        picks, primaries = [], []
        card.pickerRequested.connect(lambda: picks.append(1))
        card.primaryClicked.connect(lambda: primaries.append(1))
        # 真实事件序列：第一击 press/release（click）→ 第二击 DblClick
        QTest.mouseClick(card, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(12, 12))
        QTest.mouseDClick(card, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(12, 12))
        QTest.qWait(QApplication.doubleClickInterval() + 150)
        self.assertEqual(len(picks), 1)
        self.assertEqual(primaries, [])  # 双击不得先触发放置
        QTest.mouseClick(card, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(12, 12))
        QTest.qWait(QApplication.doubleClickInterval() + 150)
        self.assertEqual(primaries, [1])
        card.deleteLater()

    def test_imported_net_charge_reaches_inp_metadata(self):
        vc = _make_stub_vc(Structure([]))
        vc._fit_camera = Mock()
        frag = _ethane()
        frag.net_charge = -1
        vc._apply_imported_smiles(frag, "x", replace=True)
        self.assertEqual(vc._parse_data["charge"], -1)
        self.assertEqual(vc._parse_data["multiplicity"], 2)  # 18 + 1 = 19 个电子
        frag2 = _ethane()
        frag2.net_charge = -1
        vc._apply_imported_smiles(frag2, "y", replace=False)
        self.assertEqual(vc._parse_data["charge"], -2)
        self.assertEqual(vc._parse_data["multiplicity"], 1)

    def test_gimbal_preview_hides_and_restores_labels(self):
        vc = _make_stub_vc(_ethane())
        lab = SimpleNamespace(visible=True)
        vc._labels = lab
        vc._ext_pick_labels = None
        vc._gimbal_hide_labels()
        self.assertFalse(lab.visible)
        vc._gimbal_hide_labels()  # 幂等
        vc._gimbal_restore_labels()
        self.assertTrue(lab.visible)
        self.assertEqual(vc._gimbal_hidden_labels, [])


    def test_structure2d_dialog_imports_molfile_text_and_mdlct_clipboard(self):
        from PySide6.QtCore import QByteArray, QMimeData
        from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton

        molfile = "\n".join([
            "ethanol", "  test", "",
            "  3  2  0  0  0  0  0  0  0  0999 V2000",
            "    0.0000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0",
            "    1.2990    0.7500    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0",
            "    2.5981    0.0000    0.0000 O   0  0  0  0  0  0  0  0  0  0  0  0",
            "  1  2  1  0", "  2  3  1  0", "M  END",
        ])
        from PySide6.QtTest import QTest

        for via_clipboard in (False, True):
            native = QWidget()
            stub = SimpleNamespace(canvas=SimpleNamespace(native=native), struct=Structure([]),
                                   _apply_imported_smiles=Mock())
            # 非模态打开，避免离屏平台上的嵌套事件循环
            dlg = ViewerCanvas._open_structure2d_dialog(stub, modal=False)
            btns = {b.text(): b for b in dlg.findChildren(QPushButton)}
            if via_clipboard:
                data = b"".join(bytes([len(l)]) + l.encode() for l in molfile.splitlines())
                md = QMimeData()
                md.setData('application/x-qt-windows-mime;value="MDLCT"', QByteArray(data))
                QApplication.clipboard().setMimeData(md)
                btns["粘贴结构"].click()
            else:
                dlg.findChild(QPlainTextEdit).setPlainText(molfile)
                QTest.qWait(400)  # 文本识别防抖
            info = [l.text() for l in dlg.findChildren(QLabel) if l.text().startswith("已识别")]
            self.assertTrue(any("3 个重原子" in t for t in info), info)
            btns["导入 3D"].click()
            for _ in range(300):
                if stub._apply_imported_smiles.called:
                    break
                QTest.qWait(50)
            self.assertTrue(stub._apply_imported_smiles.called)
            frag = stub._apply_imported_smiles.call_args.args[0]
            self.assertEqual(frag.n_atoms, 9)  # C2H6O with implicit hydrogens
            self.assertIsNone(stub._structure2d_dialog)
            QApplication.clipboard().clear()
            native.deleteLater()
            QApplication.processEvents()

    def test_h_click_replaces_atom_vsepr_relax_half_bond_and_palette_actions(self):
        import tempfile
        from unittest.mock import patch
        from core import settings
        from vendor.orcaview.molecule import build_ball_stick_meshes
        from .element_picker import ElementPickerPopover
        from .geometry import build_bond_mesh as editor_bond_mesh

        # 1) III-1：选中 H 点击 CH3Cl 的 Cl 时直接将 Cl 替换为 H（不再生出 CH3Cl-H），并回缩至标准 C-H 键长
        ch3cl = Structure([
            Atom("C", 0.0, 0.0, 0.0),
            Atom("Cl", 1.78, 0.0, 0.0),
            Atom("H", -0.36, 1.03, 0.0),
            Atom("H", -0.36, -0.515, 0.892),
            Atom("H", -0.36, -0.515, -0.892),
        ])
        for nb in (1, 2, 3, 4):
            ch3cl.add_bond(0, nb, 1)
        vc = _make_stub_vc(ch3cl)
        vc._active_element = "H"
        vc._active_fragment = "terminal"
        vc._place_element_at(hit_idx=1)
        self.assertEqual(vc.struct.n_atoms, 5)
        self.assertEqual([a.symbol for a in vc.struct.atoms], ["C", "H", "H", "H", "H"])
        self.assertAlmostEqual(vc.struct.distance(0, 1), 1.08, delta=0.10)

        # 2) III-2：在 CH4 的 C 上新增 Cl 时按 VSEPR 自动调整为五配位三角双锥（轴向夹角 ~180°）；关闭设置则保持原 H 位置不变
        ch4 = vc.struct.copy()
        with tempfile.TemporaryDirectory() as td, patch.dict("os.environ", {"LOCALAPPDATA": td}):
            settings._PATH = None
            try:
                settings.set("vsepr_auto_relax", True)
                vc_on = _make_stub_vc(ch4.copy())
                vc_on._active_element = "Cl"
                vc_on._active_fragment = "terminal"
                vc_on._placement_fill = "bare"
                vc_on._place_element_at(hit_idx=0)
                self.assertEqual(vc_on.struct.n_atoms, 6)
                angles_on = [
                    vc_on.struct.angle(i, 0, j)
                    for i in range(1, 6)
                    for j in range(i + 1, 6)
                ]
                self.assertAlmostEqual(max(angles_on), 180.0, delta=3.0)
                self.assertTrue(any(abs(a - 90.0) < 3.0 for a in angles_on))
                self.assertTrue(any(abs(a - 120.0) < 3.0 for a in angles_on))

                # 关闭 vsepr_auto_relax 后原有 4 个 H 坐标丝毫不变
                settings.set("vsepr_auto_relax", False)
                vc_off = _make_stub_vc(ch4.copy())
                vc_off._active_element = "Cl"
                vc_off._active_fragment = "terminal"
                vc_off._placement_fill = "bare"
                before_h = [vc_off.struct.atoms[k].position for k in range(1, 5)]
                vc_off._place_element_at(hit_idx=0)
                after_h = [vc_off.struct.atoms[k].position for k in range(1, 5)]
                np.testing.assert_allclose(after_h, before_h, atol=1e-9)
            finally:
                settings._PATH = None

        # 3) III-3：周期表内置默认折叠的高级 VSEPR 配位栏（含非常规杂化与 7/8 高阶配位数）
        pop = ElementPickerPopover(initial_symbol="Fe")
        self.addCleanup(pop.close)
        self.assertFalse(pop._adv_expanded)
        self.assertTrue(pop._adv_frag_box.isHidden())
        self.assertGreaterEqual(len(pop._adv_frag_cards), 5)
        pop.btn_adv_vsepr.click()
        self.assertTrue(pop._adv_expanded)

        # 4) III-4：0.5 半键与自定义浮点键级在模型、编辑器网格及内核球棍网格中一致
        s_half = _ethane()
        s_half.set_bond_order(0, 1, 0.5)
        self.assertAlmostEqual(float(s_half.bond_order(0, 1)), 0.5, places=3)
        syms = [a.symbol for a in s_half.atoms]
        pts = np.array([a.position for a in s_half.atoms], dtype=np.float64)
        bonds = [(b.i, b.j) for b in s_half.bonds()]
        orders = [b.order for b in s_half.bonds()]
        ebm = editor_bond_mesh(pts, syms, bonds, radial=12, bond_orders=orders)
        self.assertGreater(len(ebm["faces"]), 0)
        _am, kbm = build_ball_stick_meshes(syms, pts, radial=12, subdiv=1)
        self.assertGreater(len(kbm["faces"]), 0)

        # 5) III-5：建模工具盘底部常驻显示常用选区操作，未选足原子时为灰色禁用态，选足后自动激活
        pal_vc = _make_stub_vc(_ethane())
        pal = pal_vc.builder_dock()
        self.addCleanup(pal.close)
        self.assertFalse(pal_vc._sel_action_btns["center_el"].isEnabled())
        self.assertFalse(pal_vc._sel_action_btns["fuse_sel"].isEnabled())
        pal_vc._selected = [0, 1]
        pal_vc._refresh_builder()
        self.assertTrue(pal_vc._sel_action_btns["center_el"].isEnabled())
        self.assertTrue(pal_vc._sel_action_btns["center_frag"].isEnabled())
        self.assertTrue(pal_vc._sel_action_btns["fuse_sel"].isEnabled())
        self.assertTrue(pal_vc._sel_action_btns["freeze_sel"].isEnabled())

if __name__ == "__main__":
    unittest.main()
