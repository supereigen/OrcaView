# -*- coding: utf-8 -*-
"""structure_editor 自带测试：扔个样例文件/文本就能跑。

运行：
    python -m modules.structure_editor.test_structure
或：
    python modules/structure_editor/test_structure.py
"""
from __future__ import annotations

import math
import os
import tempfile
import unittest
from types import SimpleNamespace

import numpy as np

from .model import Atom, Structure, SCHEMA_VERSION
from .io import load, read_xyz, read_orca_geometry, read_molden_atoms

WATER_XYZ = """3
water
O      0.000000    0.000000    0.117790
H      0.000000    0.755450   -0.471160
H      0.000000   -0.755450   -0.471160
"""

ORCA_OUT = """
                         Program Version 6.0.1  - RELEASE -
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.117790
  H      0.000000    0.755450   -0.471160
  H      0.000000   -0.755450   -0.471160
****ORCA TERMINATED NORMALLY****
"""

# 模拟真实 .out：ANGSTROEM 块后紧跟 A.U. 块（曾导致 339=113×3 的截断 bug）
ORCA_OUT_DOUBLE_BLOCK = ORCA_OUT + """
CARTESIAN COORDINATES (A.U.)
---------------------------------
  O      0.000000    0.000000    0.222570
  H      0.000000    1.427670   -0.890270
  H      0.000000   -1.427670   -0.890270

FINAL SINGLE POINT ENERGY     -76.0
"""

try:
    import rdkit  # noqa: F401
    _HAS_RDKIT = True
except ImportError:  # pragma: no cover
    _HAS_RDKIT = False

from . import chemistry, forcefield, geometry

MOLDEN = """[Molden Format]
[Atoms] Angs
  O    8    0    0.000000    0.000000    0.117790
  H    1    0    0.000000    0.755450   -0.471160
  H    1    0    0.000000   -0.755450   -0.471160
[GTO]
 1 0
"""


class ModelTests(unittest.TestCase):
    def test_bond_detection_water(self):
        s = read_xyz(WATER_XYZ)
        self.assertEqual(s.n_atoms, 3)
        bonds = s.bonds()
        self.assertEqual(len(bonds), 2)  # 2 个 O-H，H-H 不成键
        self.assertTrue(all(b.order == 1 for b in bonds))

    def test_connected_atoms_respect_explicit_bonds(self):
        model = Structure([Atom("C", 0, 0, 0), Atom("C", 1.5, 0, 0),
                           Atom("C", 3, 0, 0), Atom("He", 10, 0, 0)])
        model.remove_bond(1, 2)
        model.add_bond(2, 3)
        self.assertEqual(model.connected_atoms([1]), [0, 1])
        self.assertEqual(model.connected_atoms([2]), [2, 3])
        self.assertEqual(model.connected_atoms([0, 3]), [0, 1, 2, 3])

    def test_distance(self):
        s = read_xyz(WATER_XYZ)
        self.assertAlmostEqual(s.distance(0, 1), 0.9579, delta=0.01)
        self.assertAlmostEqual(s.distance(1, 2), 1.5109, delta=0.01)

    def test_angle(self):
        s = read_xyz(WATER_XYZ)
        self.assertAlmostEqual(s.angle(1, 0, 2), 104.1, delta=1.0)

    def test_dihedral_planar(self):
        s = Structure([Atom("C", 1, 0, 0), Atom("C", 0, 0, 0),
                       Atom("C", 0, 1, 0), Atom("C", 1, 1, 0)])
        self.assertAlmostEqual(s.dihedral(0, 1, 2, 3), 0.0, delta=0.001)

    def test_modification(self):
        s = read_xyz(WATER_XYZ)
        idx = s.add_atom("He", 3.0, 0.0, 0.0)     # 增
        self.assertEqual(idx, 3)
        self.assertEqual(s.n_atoms, 4)
        s.set_element(idx, "Ne")                   # 改元素
        self.assertEqual(s.symbol(idx), "Ne")
        s.move_atom(idx, 1.0, 0.0, 0.0)            # 移动
        self.assertAlmostEqual(s.atoms[idx].x, 4.0)
        s.set_position(idx, 0.0, 0.0, 0.0)
        self.assertAlmostEqual(s.distance(idx, 0), 0.11779, delta=0.001)
        removed = s.remove_atom(idx)               # 删
        self.assertEqual(removed.symbol, "Ne")
        self.assertEqual(s.n_atoms, 3)
        s.translate(1.0, 0.0, 0.0)                 # 整体平移
        self.assertAlmostEqual(s.atoms[0].x, 1.0)

    def test_center(self):
        s = Structure([Atom("C", 0, 0, 0), Atom("C", 2, 0, 0)])
        self.assertEqual(s.center(), (1.0, 0.0, 0.0))

    def test_to_dict_contract(self):
        s = read_xyz(WATER_XYZ)
        d = s.to_dict()
        self.assertEqual(d["schema_version"], SCHEMA_VERSION)
        self.assertEqual(d["n_atoms"], 3)
        self.assertEqual(len(d["atoms"]), 3)
        self.assertEqual(len(d["bonds"]), 2)
        self.assertIn("length", d["bonds"][0])


class IOTests(unittest.TestCase):
    def test_read_orca_geometry(self):
        s = read_orca_geometry(ORCA_OUT)
        self.assertEqual(s.n_atoms, 3)
        self.assertAlmostEqual(s.distance(0, 1), 0.9579, delta=0.01)

    def test_orca_block_truncation(self):
        """ANGSTROEM 后紧跟 A.U. 块：只取一块且不越块（回归测试）。"""
        s = read_orca_geometry(ORCA_OUT_DOUBLE_BLOCK)
        self.assertEqual(s.n_atoms, 3)

    def test_read_molden_atoms(self):
        s = read_molden_atoms(MOLDEN)
        self.assertEqual(s.n_atoms, 3)
        self.assertEqual(s.symbol(0), "O")

    def test_read_xyz_bad(self):
        with self.assertRaises(ValueError):
            read_xyz("hello\nworld\n")


class EditorModelTests(unittest.TestCase):
    """编辑器扩展（纯 Python，无需 rdkit）：显式键 / 拷贝 / 片段名 / 手性。"""

    def test_explicit_bond_ops(self):
        s = Structure([Atom("C", 0, 0, 0), Atom("C", 1.5, 0, 0), Atom("H", 0, 1.0, 0)])
        self.assertEqual(len(s.bonds()), 2)
        s.set_bond_order(0, 1, 2)               # 改 C-C 为双键
        self.assertEqual(s.bond_order(0, 1), 2)
        s.remove_bond(0, 1)                     # 断 C-C
        self.assertNotIn((0, 1), [(b.i, b.j) for b in s.bonds()])
        self.assertEqual(s.neighbors(0), [2])

    def test_copy_independent(self):
        s = read_xyz(WATER_XYZ)
        c = s.copy()
        c.atoms[0].x = 99.0
        self.assertAlmostEqual(s.atoms[0].x, 0.0)

    def test_ring_smiles(self):
        self.assertEqual(chemistry.ring_smiles(3), "C1CC1")
        self.assertEqual(chemistry.ring_smiles(6), "C1CCCCC1")
        with self.assertRaises(ValueError):
            chemistry.ring_smiles(2)

    def test_chirality_inversion(self):
        s = Structure([Atom("C", 0, 0, 0), Atom("F", 1, 1, 1), Atom("Cl", -1, -1, 1),
                       Atom("Br", -1, 1, -1), Atom("I", 1, -1, -1)])
        for k in (1, 2, 3, 4):
            s.add_bond(0, k)
        v1 = chemistry.chiral_volume(s, 0, [1, 2, 3, 4])
        chemistry.invert_chirality(s, 0)
        v2 = chemistry.chiral_volume(s, 0, [1, 2, 3, 4])
        self.assertNotEqual(v1, 0.0)
        self.assertLess(v1 * v2, 0)             # 手性符号翻转

    def test_rotate_dihedral(self):
        s = Structure([Atom("C", 0, 0, 0), Atom("C", 1.5, 0, 0),
                       Atom("C", 3.0, 0, 0), Atom("C", 4.5, 0.5, 0)])
        for k in (0, 1, 2):
            s.add_bond(k, k + 1)
        s.rotate_dihedral(0, 1, 2, 3, 90.0, rotate_group=False, rotate_l_side=True)
        self.assertAlmostEqual(s.atoms[0].x, 0.0)          # i 侧不动
        self.assertAlmostEqual(s.atoms[3].y, 0.0, delta=1e-6)  # l 绕 x 轴转 90° → z
        self.assertAlmostEqual(s.atoms[3].z, 0.5, delta=1e-6)

    def test_merge(self):
        s = Structure([Atom("C", 0, 0, 0)])
        other = Structure([Atom("H", 0, 0, 0), Atom("H", 1.0, 0, 0)])
        other.add_bond(0, 1)
        idxs = s.merge(other, offset=(3.0, 0.0, 0.0))
        self.assertEqual(s.n_atoms, 3)
        self.assertEqual(idxs, [1, 2])
        # 只有显式 H-H 键（偏移后 C 与 H 相距 3 Å 不成键）
        bonds = [(b.i, b.j) for b in s.bonds()]
        self.assertIn((1, 2), bonds)
        self.assertEqual(len(bonds), 1)


class EditorIOTests(unittest.TestCase):
    """load() 路径识别 + 大文件 mmap 快路径。"""

    def test_load_small_orca(self):
        with tempfile.NamedTemporaryFile("w", suffix=".out", delete=False, encoding="utf-8") as f:
            f.write(ORCA_OUT)
            p = f.name
        try:
            s = load(p)
            self.assertEqual(s.n_atoms, 3)
        finally:
            os.unlink(p)

    def test_load_large_orca_mmap(self):
        # >5MB 逼 load() 走 mmap 快路径；只解码尾部几何块
        head = "Program Version 6.0.1\n"
        geom = ("CARTESIAN COORDINATES (ANGSTROEM)\n"
                "  O      0.000000    0.000000    0.117790\n"
                "  H      0.000000    0.755450   -0.471160\n"
                "  H      0.000000   -0.755450   -0.471160\n")
        pad = "x" * (5 * 1024 * 1024)
        with tempfile.NamedTemporaryFile("w", suffix=".out", delete=False, encoding="utf-8") as f:
            f.write(head + pad + geom)
            p = f.name
        try:
            s = load(p)
            self.assertEqual(s.n_atoms, 3)
        finally:
            os.unlink(p)


class EditorGeometryTests(unittest.TestCase):
    """高细分网格生成：icosphere / 圆柱 / 批量拼装（不依赖渲染）。"""

    def test_icosphere_counts(self):
        for sub in (0, 1, 2, 3):
            v, f = geometry.icosphere(sub)
            self.assertEqual(len(v), 10 * 4 ** sub + 2)
            self.assertEqual(len(f), 20 * 4 ** sub)
            self.assertTrue(np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-9))

    def test_cylinder_template(self):
        v, f = geometry.cylinder_template(8)
        self.assertEqual(v.shape, (16, 3))
        self.assertEqual(f.shape, (16, 3))

    def test_build_atom_mesh_water(self):
        s = read_xyz(WATER_XYZ)
        coords = np.array([a.position for a in s.atoms])
        symbols = [a.symbol for a in s.atoms]
        am = geometry.build_atom_mesh(symbols, coords, 2)
        n_tpl = 10 * 4 ** 2 + 2
        self.assertEqual(am["vertices"].shape, (3 * n_tpl, 3))
        self.assertEqual(am["faces"].shape, (3 * 20 * 4 ** 2, 3))
        self.assertEqual(am["colors"].shape, (3 * n_tpl, 4))   # RGBA（含暂隐透明度）
        self.assertTrue(np.all(am["colors"] <= 1.0 + 1e-9))

    def test_build_bond_mesh_water(self):
        s = read_xyz(WATER_XYZ)
        coords = np.array([a.position for a in s.atoms])
        symbols = [a.symbol for a in s.atoms]
        bonds = [(b.i, b.j) for b in s.bonds()]
        bm = geometry.build_bond_mesh(coords, symbols, bonds, 8)
        self.assertGreater(len(bm["faces"]), 0)
        self.assertEqual(bm["vertices"].shape[1], 3)
        self.assertEqual(bm["colors"].shape, bm["vertices"].shape)


@unittest.skipUnless(_HAS_RDKIT, "需要 rdkit")
class EditorChemistryTests(unittest.TestCase):
    """依赖 RDKit：片段嵌入 / 加氢 / 力场优化。"""

    def test_fragment_cyclohexane(self):
        s = chemistry.fragment_structure(chemistry.ring_smiles(6))
        self.assertEqual(s.n_atoms, 18)         # 6 C + 12 H
        self.assertTrue(any(b.order == 1 for b in s.bonds()))

    def test_add_hydrogens_bare_carbon(self):
        out = chemistry.add_hydrogens(Structure([Atom("C", 0, 0, 0)]))
        self.assertEqual(out.n_atoms, 5)        # CH4
        self.assertEqual(len(out.bonds()), 4)

    def test_forcefield_optimize_relaxes_strain(self):
        eth = chemistry.fragment_structure("CC")  # 乙烷，atoms[0]=C, atoms[1]=C
        d0 = eth.distance(0, 1)
        # 沿 C-C 连线方向把 atom 1 外推 0.4 Å（真正拉长，而非可能压缩）
        u = ((eth.atoms[1].x - eth.atoms[0].x) / d0,
             (eth.atoms[1].y - eth.atoms[0].y) / d0,
             (eth.atoms[1].z - eth.atoms[0].z) / d0)
        eth.atoms[1].x += 0.4 * u[0]
        eth.atoms[1].y += 0.4 * u[1]
        eth.atoms[1].z += 0.4 * u[2]
        stretched = eth.distance(0, 1)
        self.assertGreater(stretched, d0)
        opt = forcefield.optimize(eth, indices=[1], ff="MMFF", max_iters=200)
        self.assertLess(opt.distance(0, 1), stretched)  # 应变回缩

    def test_forcefield_empty_selection_noop(self):
        out = forcefield.optimize(read_xyz(WATER_XYZ), indices=[])
        self.assertEqual(out.n_atoms, 3)


class ToolFirstRegressionTests(unittest.TestCase):
    def test_explicit_bonds_are_reindexed_after_atom_removal(self):
        model = Structure([Atom("C", 0, 0, 0), Atom("C", 1.5, 0, 0),
                           Atom("C", 3, 0, 0), Atom("H", 8, 0, 0)])
        self.assertEqual(model.bond_order(1, 3), 0)
        model.remove_bond(1, 2)
        model.set_bond_order(2, 3, 2)
        model.remove_atom(0)
        self.assertEqual(model.bond_order(0, 1), 0)
        self.assertEqual(model.bond_order(1, 2), 2)

    def test_open_valences_and_coordination_geometries(self):
        from . import chemistry
        self.assertEqual(chemistry.default_geom_for_element("C"), "tetrahedral")
        self.assertEqual(chemistry.default_geom_for_element("Pt"), "square_planar")
        self.assertEqual(chemistry.default_geom_for_element("Al"), "octahedral")

        s = Structure([Atom("Pt", 0.0, 0.0, 0.0)])
        vecs = chemistry.align_geom_to_bond("square_planar", None)
        self.assertEqual(len(vecs), 4)
        s.add_open_valences(0, vecs)
        self.assertEqual(len(s.open_valences), 4)
        # 导出 .xyz 绝不包含假原子
        xyz_lines = [ln for ln in s.to_xyz().splitlines() if ln.strip()]
        self.assertEqual(xyz_lines[0].strip(), "1")

        # 沿一条空键接出 C（四面体），应消耗 1 根空键并产生 3 根朝外空键
        s.remove_open_valence(0)
        c_idx = s.add_atom("C", 2.0, 0.0, 0.0)
        rem = chemistry.align_geom_to_bond("tetrahedral", (1.0, 0.0, 0.0))
        self.assertEqual(len(rem), 3)
        s.add_open_valences(c_idx, rem)
        self.assertEqual(len(s.open_valences), 6)
        # 删除原子 0 后，空键自动重编号并移除已删原子的空键
        s.remove_atom(0)
        self.assertEqual(len(s.open_valences), 3)
        self.assertTrue(all(ai == 0 for ai, _ in s.open_valences))

    def test_element_templates_place_formaldehyde(self):
        from . import chemistry
        from .viewer import ViewerCanvas

        self.assertEqual([len(chemistry.element_fragments(el)) for el in ("H", "C", "N", "O")], [2, 6, 5, 3])
        editor = object.__new__(ViewerCanvas)
        editor.np = np
        editor.struct = Structure([])
        editor._active_element, editor._active_fragment = "C", "two_single_double"
        editor._placement_fill = "hydrogens"
        editor._mutate = lambda message, apply, **kw: apply()
        editor._fit_camera = lambda: None
        messages = []
        editor._status = messages.append
        editor._place_element_at()
        self.assertEqual([a.symbol for a in editor.struct.atoms], ["C", "H", "H"])
        self.assertEqual([site[2] for site in editor.struct.bond_sites], [2])
        editor._add_hydrogens()
        self.assertEqual(editor.struct.n_atoms, 3)
        original = editor.struct.copy()
        editor._active_element, editor._active_fragment = "H", "terminal"
        editor._place_element_at(ov_idx=0)
        self.assertEqual(editor.struct.bond_order(0, 3), 1)
        self.assertEqual(editor.struct.bond_sites, [])
        editor.struct = original
        editor._active_element, editor._active_fragment = "O", "terminal_oxygen"
        editor._place_element_at(ov_idx=0)
        self.assertEqual(editor.struct.bond_order(0, 3), 2)
        self.assertEqual(editor.struct.bond_sites, [])
        self.assertEqual(editor.struct.n_atoms, 4)

    def test_free_fragment_placement_clears_selection(self):
        from . import ring_library
        from .viewer import ViewerCanvas
        editor = object.__new__(ViewerCanvas)
        editor.np = np
        editor.struct = Structure([])
        editor._selected = []
        editor._placement_fill = "hydrogens"
        editor._active_ring_smi = "c1ccccc1"
        editor._history, editor._future = [], []
        for attr in ("_finish_gimbal_drag", "_live_end", "_sync", "_refresh_atom_groups",
                     "_rebuild", "_notify_symmetry_geometry_changed", "_status", "_on_change", "_fit_camera"):
            setattr(editor, attr, lambda *a, **kw: None)
        editor._apply_ring_placement(ring_library.get_ready_structure("c1ccccc1"),
                                     "benzene", np.zeros(3), None, None)
        self.assertEqual(editor.struct.n_atoms, 12)
        self.assertFalse(editor._selected)
        self.assertEqual(len(editor._history), 1)

    def test_element_and_ring_placement_at_box_center(self):
        from . import ring_library
        from .viewer import ViewerCanvas

        editor = object.__new__(ViewerCanvas)
        editor.np = np
        editor._coords = np.array([[-1.5, 0, 0], [1.5, 0, 0]])
        editor._active_element, editor._active_fragment = "C", "tetrahedral"
        editor._active_ring, editor._active_ring_smi = "苯", "c1ccccc1"
        editor._fragment_loading = None
        editor._placement_fill = "hydrogens"
        editor._mutate = lambda message, apply, **kwargs: apply()
        editor._status = lambda message: None

        for mode in ("element", "ring"):
            with self.subTest(mode=mode):
                editor.struct = Structure([Atom("C", *xyz) for xyz in editor._coords])
                editor._selected = [0, 1]
                editor._place_mode = mode
                editor._place_at_selection_center()
                added = editor.struct.atoms[2:]
                if mode == "element":
                    np.testing.assert_allclose(added[0].position, [0, 0, 0])
                    self.assertEqual(len(added), 5)
                    self.assertEqual(editor.struct.neighbors(2), [3, 4, 5, 6])
                else:
                    ring = ring_library.get_ready_structure(editor._active_ring_smi)
                    np.testing.assert_allclose(np.mean([a.position for a in added], axis=0),
                                               [0, 0, 0], atol=1e-12)
                    self.assertEqual(len(editor.struct.bonds()), len(ring.bonds()))
                self.assertEqual(editor.struct.connected_atoms([0, 1]), [0, 1])

    def test_group_edits_and_member_deletion_in_undo_history(self):
        from .viewer import ViewerCanvas

        editor = object.__new__(ViewerCanvas)
        editor.struct = read_xyz(WATER_XYZ)
        editor._history, editor._future = [], []
        editor._hidden, editor._selected = set(), [1, 2]
        editor._atom_tool = None
        editor._live_snapshot = None
        editor._dirty = editor._edited = False
        editor._draw_selection = editor._sync = editor._rebuild = editor._recenter = lambda: None
        editor._status = lambda message: None

        groups = {"氢": {"atoms": [1, 2], "charge": None, "mult": None, "kind": "fragment"}}
        editor._set_atom_groups(groups, "已新建原子群")
        editor._undo()
        self.assertFalse(editor.struct.atom_groups)
        self.assertFalse(editor._edited)
        self.assertEqual(editor._selected, [1, 2])
        editor._redo()
        self.assertEqual(editor.struct.atom_groups["氢"]["atoms"], [1, 2])
        self.assertFalse(editor._dirty)
        editor._mutate("删除原子", lambda: editor._remove_atoms([0]))
        self.assertEqual(editor.struct.atom_groups["氢"]["atoms"], [0, 1])
        editor._undo()
        self.assertEqual(editor.struct.atom_groups["氢"]["atoms"], [1, 2])
        editor._redo()
        self.assertEqual(editor.struct.atom_groups["氢"]["atoms"], [0, 1])

    def test_right_click_preserves_box_selection(self):
        from .viewer import ViewerCanvas

        editor = object.__new__(ViewerCanvas)
        editor._drag_kind, editor._drag_last = "right", None
        editor._sel_mode, editor._sel_rect = "box", (3, 3, 7, 7)
        editor._clear_sel_overlay = editor._draw_selection = editor._describe_selection = lambda: None
        editor._screen_positions = lambda: [(0, 2, 2), (1, 5, 5)]
        editor._pick = lambda _p, **_k: 0
        editor._update_hover = lambda *_: None
        seen = []
        editor._context_menu = lambda _pos, **_kw: seen.append(list(editor._selected))

        editor._select_box()
        editor._on_mouse_release(SimpleNamespace(pos=(2, 2), modifiers=()))
        self.assertEqual(seen, [[1]])

    def test_overcoordinated_oxygen_uses_pyramidal_and_tetrahedral_sites(self):
        from .chemistry import default_attachment_geometry, free_coordination_directions

        occupied = [(1.0, 0.0, 0.0), (-0.25, 0.9682458, 0.0)]
        third = default_attachment_geometry("O", 3)
        self.assertEqual(third, "trigonal_pyramidal")
        occupied.append(free_coordination_directions(third, occupied)[0])
        self.assertGreater(abs(occupied[2][2]), 0.5)
        fourth = default_attachment_geometry("O", 4)
        self.assertEqual(fourth, "tetrahedral")
        direction, = free_coordination_directions(fourth, occupied)
        self.assertTrue(np.all(np.asarray(occupied) @ direction < -0.2))

    def test_tetrahedral_template_fits_both_handednesses(self):
        from .chemistry import COORDINATION_GEOMS, free_coordination_directions

        template = np.asarray(COORDINATION_GEOMS["tetrahedral"]["vectors"])
        for occupied in (template[:3], template[[2, 1, 0]], -template[:3]):
            free, = free_coordination_directions("tetrahedral", occupied)
            np.testing.assert_allclose(occupied @ free, [-1 / 3] * 3, atol=1e-7)

    def test_chirality_inverts_only_local_substituents(self):
        from .chemistry import chiral_volume, invert_local_chirality

        model = Structure([Atom("C", 0, 0, 0), Atom("H", 1, 1, 1),
                           Atom("F", -1, -1, 1), Atom("Cl", -1, 1, -1),
                           Atom("Br", 1, -1, -1), Atom("He", 9, 9, 9)])
        for index in range(1, 5):
            model.add_bond(0, index)
        before = chiral_volume(model, 0, [1, 2, 3])
        try:
            invert_local_chirality(model, 0)
        except ValueError as exc:
            if isinstance(exc.__cause__, ImportError):
                self.skipTest("RDKit unavailable")
            raise
        self.assertLess(before * chiral_volume(model, 0, [1, 2, 3]), 0)
        self.assertEqual(model.atoms[-1].position, (9, 9, 9))
        self.assertEqual(model.atoms[0].position, (0, 0, 0))

    def test_baked_catalog_and_native_chemistry_without_rdkit(self):
        import sys
        from unittest.mock import patch
        from . import chemistry, forcefield, ring_library

        blocked = {
            "rdkit": None,
            "rdkit.Chem": None,
            "rdkit.Chem.AllChem": None,
            "rdkit.Chem.rdDepictor": None,
            "rdkit.Chem.Draw": None,
        }
        with patch.dict(sys.modules, blocked):
            ring_library.depiction_svg.cache_clear()
            for name, smi in ring_library.RINGS:
                st = ring_library.get_structure(name)
                self.assertGreaterEqual(st.n_atoms, 1, msg=name)
                svg = ring_library.depiction_svg(smi, 72, 54)
                self.assertIn(b"<svg", svg)
                self.assertIn(b"width='72px' height='54px'", svg)

            ch4 = chemistry.add_hydrogens(Structure([Atom("C", 0, 0, 0)]))
            self.assertEqual(ch4.n_atoms, 5)

            chiral = Structure([
                Atom("C", 0, 0, 0), Atom("H", 1, 1, 1),
                Atom("F", -1, -1, 1), Atom("Cl", -1, 1, -1), Atom("Br", 1, -1, -1),
            ])
            for idx in range(1, 5):
                chiral.add_bond(0, idx)
            v0 = chemistry.chiral_volume(chiral, 0, [1, 2, 3])
            chemistry.invert_local_chirality(chiral, 0)
            self.assertLess(v0 * chemistry.chiral_volume(chiral, 0, [1, 2, 3]), 0)

            opt_ch4 = forcefield.optimize(ch4, ff="MMFF")
            self.assertEqual(opt_ch4.n_atoms, 5)

    def test_per_atom_bond_angle_dihedral_modes(self):
        # 构造丁烷骨架：H4-C0-C1-C2(H6)-C3-H5，检验逐原子固定/移动原子/移动基团与对称分担
        def _chain():
            s = Structure([
                Atom("C", -1.0, 1.0, 0.0),   # 0
                Atom("C",  0.0, 0.0, 0.0),   # 1
                Atom("C",  1.5, 0.0, 0.0),   # 2
                Atom("C",  2.5, 1.0, 0.3),   # 3
                Atom("H", -1.5, 1.5, 0.5),   # 4 on C0
                Atom("H",  3.0, 1.5, 0.8),   # 5 on C3
                Atom("H",  1.5, -0.8, 0.6),  # 6 on C2
            ])
            for a, b in ((0, 1), (1, 2), (2, 3), (0, 4), (3, 5), (2, 6)):
                s.add_bond(a, b)
            return s

        # 1) 键长：1 移动基团、2 固定（反向平移 1 侧基团，2 侧不动）
        s = _chain()
        p2_before, p3_before = s.atoms[2].position, s.atoms[3].position
        d04_before = s.distance(0, 4)
        s.set_distance(1, 2, 2.10, mode_i="group", mode_j="fixed")
        self.assertAlmostEqual(s.distance(1, 2), 2.10, places=6)
        self.assertEqual(s.atoms[2].position, p2_before)
        self.assertEqual(s.atoms[3].position, p3_before)
        self.assertAlmostEqual(s.distance(0, 4), d04_before, places=6)

        # 2) 键长：两端同时移动基团（对称伸缩，中点不变）
        s = _chain()
        mid_before = (s.atoms[1].x + s.atoms[2].x) * 0.5
        s.set_distance(1, 2, 2.30, mode_i="group", mode_j="group")
        self.assertAlmostEqual(s.distance(1, 2), 2.30, places=6)
        self.assertAlmostEqual((s.atoms[1].x + s.atoms[2].x) * 0.5, mid_before, places=6)

        # 3) 键长：两端均固定 -> 无变动
        s = _chain()
        d_orig = s.distance(1, 2)
        s.set_distance(1, 2, 3.0, mode_i="fixed", mode_j="fixed")
        self.assertAlmostEqual(s.distance(1, 2), d_orig, places=9)

        # 4) 成环键安全：苯环/环丙烷 C0-C1-C2-C0 上给 C1 挂 H3，改 C0-C1 键长（1 固定、2 移动基团）只动 C1+H3，不拖坏 C2
        ring = Structure([
            Atom("C", 0.0, 0.0, 0.0),
            Atom("C", 1.5, 0.0, 0.0),
            Atom("C", 0.75, 1.3, 0.0),
            Atom("H", 2.4, -0.5, 0.0),
        ])
        for a, b in ((0, 1), (1, 2), (2, 0), (1, 3)):
            ring.add_bond(a, b)
        p2_ring = ring.atoms[2].position
        d13_ring = ring.distance(1, 3)
        ring.set_distance(0, 1, 2.0, mode_i="fixed", mode_j="group")
        self.assertAlmostEqual(ring.distance(0, 1), 2.0, places=6)
        self.assertEqual(ring.atoms[2].position, p2_ring)
        self.assertAlmostEqual(ring.distance(1, 3), d13_ring, places=6)

        # 5) 键角：1 移动基团 + 3 移动基团对称张开；以及 1、3 固定仅 2 移动
        s = _chain()
        s.set_angle(0, 1, 2, 120.0, mode_i="group", mode_j="fixed", mode_k="group")
        self.assertAlmostEqual(s.angle(0, 1, 2), 120.0, places=5)
        s = _chain()
        p0_b, p2_b = s.atoms[0].position, s.atoms[2].position
        s.set_angle(0, 1, 2, 105.0, mode_i="fixed", mode_j="atom", mode_k="fixed")
        self.assertAlmostEqual(s.angle(0, 1, 2), 105.0, places=5)
        self.assertEqual(s.atoms[0].position, p0_b)
        self.assertEqual(s.atoms[2].position, p2_b)

        # 6) 二面角：4 移动基团时同步转动轴原子 3 上的其他取代基（H6），且 1/4 对称模式精准达标
        s = _chain()
        p6_before = s.atoms[6].position
        s.set_dihedral(0, 1, 2, 3, 60.0, mode_i="fixed", mode_l="group")
        self.assertAlmostEqual(s.dihedral(0, 1, 2, 3), 60.0, places=5)
        self.assertNotEqual(s.atoms[6].position, p6_before)  # H6 随 C2 侧基团一同刚性旋转

        s = _chain()
        s.set_dihedral(0, 1, 2, 3, -45.0, mode_i="group", mode_l="group")
        self.assertAlmostEqual(s.dihedral(0, 1, 2, 3), -45.0, places=5)


if __name__ == "__main__":
    unittest.main()
