# -*- coding: utf-8 -*-
"""structure_viewer 自带测试：扔个样例文本就能跑。

运行：
    python -m modules.structure_viewer.test_structure
"""
from __future__ import annotations

import unittest

import numpy as np

from .model import Atom, Structure, SCHEMA_VERSION
from .io import read_xyz, read_orca_geometry, read_molden_atoms
from .geometry import build_bond_mesh, guess_bond_orders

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
        idx = s.add_atom("He", 3.0, 0.0, 0.0)
        self.assertEqual(idx, 3)
        s.set_element(idx, "Ne")
        self.assertEqual(s.symbol(idx), "Ne")
        s.move_atom(idx, 1.0, 0.0, 0.0)
        self.assertAlmostEqual(s.atoms[idx].x, 4.0)
        s.set_position(idx, 0.0, 0.0, 0.0)
        self.assertAlmostEqual(s.distance(idx, 0), 0.11779, delta=0.001)
        removed = s.remove_atom(idx)
        self.assertEqual(removed.symbol, "Ne")
        s.translate(1.0, 0.0, 0.0)
        self.assertAlmostEqual(s.atoms[0].x, 1.0)

    def test_center(self):
        s = Structure([Atom("C", 0, 0, 0), Atom("C", 2, 0, 0)])
        self.assertEqual(s.center(), (1.0, 0.0, 0.0))

    def test_to_dict_contract(self):
        s = read_xyz(WATER_XYZ)
        d = s.to_dict()
        self.assertEqual(d["schema_version"], SCHEMA_VERSION)
        self.assertEqual(d["n_atoms"], 3)
        self.assertEqual(len(d["bonds"]), 2)
        self.assertIn("length", d["bonds"][0])


class IOTests(unittest.TestCase):
    def test_read_orca_geometry(self):
        s = read_orca_geometry(ORCA_OUT)
        self.assertEqual(s.n_atoms, 3)
        self.assertAlmostEqual(s.distance(0, 1), 0.9579, delta=0.01)

    def test_orca_block_truncation(self):
        """ANGSTROEM 后紧跟 A.U. 块：只取最后一块且不越块（回归测试）。"""
        s = read_orca_geometry(ORCA_OUT_DOUBLE_BLOCK)
        self.assertEqual(s.n_atoms, 3)

    def test_read_molden_atoms(self):
        s = read_molden_atoms(MOLDEN)
        self.assertEqual(s.n_atoms, 3)
        self.assertEqual(s.symbol(0), "O")

    def test_read_xyz_bad(self):
        with self.assertRaises(ValueError):
            read_xyz("hello\nworld\n")


class BondMeshTests(unittest.TestCase):
    """键级多线渲染：双键两根线、三键三根、芳香键实线+虚线。"""

    def _mesh(self, orders, radial=8):
        syms = ["C", "C"]
        coords = np.array([[0.0, 0.0, 0.0], [1.4, 0.0, 0.0]])
        return build_bond_mesh(syms, coords, [(0, 1)], radial,
                               bond_orders=orders)

    def test_cyan_sticks_preserve_bond_orders(self):
        from .viewer import precompute_structure_buffers
        from vendor.orcaview.molecule import resolve_preset_appearance

        def buffers(preset, order):
            return precompute_structure_buffers(
                ["C", "O"], np.array([[0., 0., 0.], [1.2, 0., 0.]]),
                appearance=resolve_preset_appearance(preset),
                bond_overrides=[(0, 1, order)])

        single = buffers("esp_cyan_cpk", 1.)
        for order in (1.5, 2., 3.):
            example = buffers("esp_cyan_cpk", order)
            self.assertEqual(example["orders"], [order])
            self.assertEqual(example["bm"]["faces"].shape, single["bm"]["faces"].shape)
            self.assertEqual(example["bond_n"].shape, single["bond_n"].shape)
        self.assertGreater(len(buffers("vmd_classic_cyan", 2.)["bm"]["faces"]),
                           len(single["bm"]["faces"]))

    def test_single_vs_double(self):
        single = self._mesh([1])
        double = self._mesh([2])
        # 单键 2 段半圆柱，双键 4 段 → 顶点数正好翻倍
        self.assertEqual(len(double["vertices"]), 2 * len(single["vertices"]))
        self.assertEqual(len(double["faces"]), 2 * len(single["faces"]))

    def test_triple(self):
        single = self._mesh([1])
        triple = self._mesh([3])
        self.assertEqual(len(triple["vertices"]), 3 * len(single["vertices"]))

    def test_aromatic_dashed(self):
        single = self._mesh([1])
        aromatic = self._mesh([1.5])
        # 实线 + 虚线（短圆柱段）：顶点数多于单键
        self.assertGreater(len(aromatic["vertices"]), len(single["vertices"]))

    def test_bond_orders_dict(self):
        syms = ["C", "C"]
        coords = np.array([[0.0, 0.0, 0.0], [1.4, 0.0, 0.0]])
        double = build_bond_mesh(syms, coords, [(0, 1)], 8,
                                 bond_orders={(0, 1): 2})
        single = build_bond_mesh(syms, coords, [(0, 1)], 8)
        self.assertEqual(len(double["vertices"]), 2 * len(single["vertices"]))

    def test_guess_bond_orders_short_bond(self):
        syms = ["C", "C"]
        coords = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])  # ratio≈0.66 → 极短，三键
        self.assertEqual(guess_bond_orders(syms, coords, [(0, 1)]), [3])


def _has_qt_backend() -> bool:
    try:
        import PySide6  # noqa: F401
        import vispy  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_has_qt_backend(), "需要 vispy + PySide6")
class VectorExportTests(unittest.TestCase):
    """离屏验证出版级矢量导出。"""

    def _canvas(self):
        import os
        import sys
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv)
        from .viewer import StructureCanvas
        canvas = StructureCanvas()
        s = read_xyz(WATER_XYZ)
        canvas.load_structure([a.symbol for a in s.atoms],
                              np.array([[a.x, a.y, a.z] for a in s.atoms]))
        return canvas

    def test_export_svg_water(self):
        import tempfile
        from pathlib import Path
        canvas = self._canvas()
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "water.svg"
            canvas.export_svg(out)
            text = out.read_text(encoding="utf-8")
        self.assertTrue(text.strip())
        self.assertIn("<svg", text)
        self.assertIn("<circle", text)
        self.assertIn("<line", text)

    def test_export_pdf_water(self):
        import tempfile
        from pathlib import Path
        canvas = self._canvas()
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "water.pdf"
            canvas.export_pdf(out)
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 0)


class MolecularSurfaceTests(unittest.TestCase):
    def test_isolated_atom_and_rolling_probe(self):
        from .surfaces import molecular_surface
        from core.elements import lookup
        radius = lookup("O")["rvdw"]
        spans = {}
        for kind in ("vdw", "sas", "ses"):
            mesh = molecular_surface(["O"], [[0, 0, 0]], kind)
            verts = mesh["vertices"]
            spans[kind] = float(abs(verts).max())
            self.assertEqual(len(mesh["normals"]), 3 * len(mesh["faces"]))
        self.assertAlmostEqual(spans["vdw"], radius, delta=0.02)
        self.assertAlmostEqual(spans["sas"], radius + 1.4, delta=0.02)
        self.assertAlmostEqual(spans["ses"], radius, delta=0.10)

    def test_surface_quality_levels(self):
        from .surfaces import molecular_surface
        m_coarse = molecular_surface(["O", "H", "H"],
                                     [[0, 0, 0], [0.76, 0.59, 0], [-0.76, 0.59, 0]],
                                     "vdw", quality="coarse")
        m_fine = molecular_surface(["O", "H", "H"],
                                   [[0, 0, 0], [0.76, 0.59, 0], [-0.76, 0.59, 0]],
                                   "vdw", quality="fine")
        self.assertGreater(len(m_fine["faces"]), len(m_coarse["faces"]))

    def test_esp_surface_and_cube_export(self):
        from pathlib import Path
        import tempfile
        from .surfaces import molecular_surface
        syms = ["O", "H", "H"]
        coords = [[0.0, 0.0, 0.0], [0.757, 0.586, 0.0], [-0.757, 0.586, 0.0]]
        charges = {
            "loewdin": [
                {"index": 0, "element": "O", "charge": -0.60},
                {"index": 1, "element": "H", "charge": 0.30},
                {"index": 2, "element": "H", "charge": 0.30},
            ]
        }
        with tempfile.TemporaryDirectory() as d:
            cube_out = Path(d) / "water_esp.cube"
            mesh = molecular_surface(syms, coords, "esp", quality="coarse",
                                     charges=charges, cube_path=cube_out)
            self.assertTrue(cube_out.is_file())
            self.assertGreater(cube_out.stat().st_size, 1000)
            self.assertEqual(mesh["cube_path"], str(cube_out))
            self.assertEqual(len(mesh["colors"]), len(mesh["vertices"]))
            self.assertGreater(mesh["esp_vmax"], 0.01)
            # 校验标准 Gaussian cube 头格式（原子数 + 3 轴 + Bohr 坐标）
            lines = cube_out.read_text(encoding="ascii").splitlines()
            self.assertEqual(int(lines[2].split()[0]), 3)
            self.assertEqual(int(lines[6].split()[0]), 8)  # O
            self.assertEqual(int(lines[7].split()[0]), 1)  # H

    def test_bond_perception_metal_carbonyl_nitrate_cp_and_fast_bonds(self):
        from vendor.orcaview.bonds import perceive_bond_orders
        from vendor.orcaview.molecule import guess_bonds_fast

        # 1) M-C≡O metal carbonyl preserves triple bond
        syms_co = ["Fe", "C", "O"]
        xyz_co = np.array([[0.0, 0.0, 0.0], [1.82, 0.0, 0.0], [2.97, 0.0, 0.0]])
        ord_co = perceive_bond_orders(syms_co, xyz_co, [(0, 1), (1, 2)])
        self.assertEqual(ord_co, [1.0, 3.0])

        # 2) NO3- 3-oxygen resonance
        ang = np.deg2rad([0.0, 120.0, 240.0])
        xyz_no3 = np.vstack([[0.0, 0.0, 0.0], np.column_stack([1.25 * np.cos(ang), 1.25 * np.sin(ang), np.zeros(3)])])
        ord_no3 = perceive_bond_orders(["N", "O", "O", "O"], xyz_no3, [(0, 1), (0, 2), (0, 3)])
        self.assertEqual(ord_no3, [1.5, 1.5, 1.5])

        # 3) Cp- all-carbon 5-ring aromaticity
        a5 = np.deg2rad(np.arange(5) * 72.0)
        r5 = 1.42 / (2.0 * np.sin(np.pi / 5.0))
        xyz_cp = np.column_stack([r5 * np.cos(a5), r5 * np.sin(a5), np.zeros(5)])
        bonds_cp = [(i, (i + 1) % 5) for i in range(5)]
        ord_cp = perceive_bond_orders(["C"] * 5, xyz_cp, bonds_cp)
        self.assertEqual(ord_cp, [1.5] * 5)

        # 4) guess_bonds_fast matches all-pairs exactly on >200 atoms
        rng = np.random.default_rng(7)
        pts = rng.uniform(0.0, 16.0, size=(240, 3))
        syms = ["C"] * 240
        fast = guess_bonds_fast(syms, pts, tol=0.45)
        from core.elements import lookup
        rc = np.full(240, lookup("C")["rcov"])
        d = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=-1)
        iu, ju = np.triu_indices(240, k=1)
        ok = (d[iu, ju] < rc[iu] + rc[ju] + 0.45) & (d[iu, ju] > 0.4)
        ref = [(int(i), int(j)) for i, j in zip(iu[ok], ju[ok])]
        self.assertEqual(fast, ref)

    def test_pure_python_gasteiger_and_charge_priority(self):
        import sys
        from unittest.mock import patch
        from .surfaces import _gasteiger_charges, _resolve_charges

        syms = ["O", "H", "H"]
        coords = np.array([[0.0, 0.0, 0.0], [0.757, 0.586, 0.0], [-0.757, 0.586, 0.0]])
        with patch.dict(sys.modules, {"rdkit": None, "rdkit.Chem": None}):
            q = _gasteiger_charges(syms, coords)
            self.assertIsNotNone(q)
            self.assertLess(q[0], -0.3)
            self.assertGreater(q[1], 0.15)
            self.assertAlmostEqual(float(q.sum()), 0.0, places=6)

        hir_map = {"hirshfeld": [-0.30, 0.15, 0.15], "mulliken": [-0.50, 0.25, 0.25]}
        q_arr, label = _resolve_charges(syms, coords, hir_map)
        self.assertEqual(label, "Hirshfeld 电荷")
        np.testing.assert_allclose(q_arr, [-0.30, 0.15, 0.15])

    def test_p1_colormaps_matcaps_surface_styles_wireframe_and_ao(self):
        from vendor.orcaview.colormap import (
            ESP_COLORMAPS, TURBO, TURBO_ESP, get_esp_lut, map_esp_range,
        )
        from vendor.orcaview.lighting import (
            GlassSurfaceFilter, SURFACE_STYLE_PRESETS, compute_surface_ao,
            extract_wireframe_edges, make_matcap_texture,
        )
        from vendor.orcaview.molecule import SKELETON_PRESETS, build_ball_stick_meshes
        from .viewer import STYLE_PRESETS

        # 1) Google Turbo 256-level LUT & ESP mapping
        self.assertEqual(TURBO.shape, (256, 3))
        self.assertEqual(TURBO_ESP.shape, (256, 3))
        np.testing.assert_allclose(TURBO_ESP[0], TURBO[-1], atol=1e-6)
        for key in ESP_COLORMAPS:
            lut = get_esp_lut(key)
            self.assertEqual(lut.shape[1], 3)
            mapped = map_esp_range(np.array([-0.05, 0.0, 0.05]), -0.03, 0.03, lut)
            self.assertEqual(mapped.shape, (3, 3))
            self.assertTrue(np.all((mapped >= 0.0) & (mapped <= 1.0)))

        # 2) New MatCap textures (goodsell / edgy / hard_plastic / tan_opaque)
        from vendor.orcaview.lighting import _matcap_texture
        for mat in ("goodsell", "edgy", "hard_plastic", "tan_opaque"):
            tex = _matcap_texture(mat)
            self.assertEqual(tex.shape[2], 4)
            self.assertGreaterEqual(tex.shape[0], 64)

        # 3) All 7 GlassSurfaceFilter presets + instant set_style
        flt = GlassSurfaceFilter(opacity=0.72, style="edgy_glass")
        for st in SURFACE_STYLE_PRESETS:
            flt.set_style(st)
            self.assertEqual(flt._style, st)

        # 4) Wireframe edge extraction & pure-NumPy surface AO
        verts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=np.float32)
        faces = np.array([[0, 1, 2], [0, 1, 3], [1, 2, 3], [0, 2, 3]], dtype=np.int64)
        cols = np.ones((4, 3), dtype=np.float32)
        seg_p, seg_c = extract_wireframe_edges(verts, faces, cols)
        # 四面体 6 条去重边 → 12 个线段端点
        self.assertEqual(seg_p.shape, (12, 3))
        self.assertEqual(seg_c.shape, (12, 4))
        norms = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=np.float32)
        ao = compute_surface_ao(verts, norms, np.array([[0.5, 0.5, 0.5]]), np.array([1.2]))
        self.assertEqual(ao.shape, (4,))
        self.assertTrue(np.all((ao > 0.5) & (ao <= 1.0)))

        # 5) All SKELETON_PRESETS build valid ball-and-stick meshes & exist in STYLE_PRESETS
        syms = ["C", "O", "H", "H"]
        xyz = np.array([[0, 0, 0], [1.2, 0, 0], [-0.6, 0.9, 0], [-0.6, -0.9, 0]], dtype=np.float64)
        for sk_key, sk_spec in SKELETON_PRESETS.items():
            self.assertIn(sk_key, STYLE_PRESETS)
            self.assertIn("tip", STYLE_PRESETS[sk_key])
            am, bm = build_ball_stick_meshes(syms, xyz, appearance=sk_spec, subdiv=1, radial=8)
            self.assertGreater(len(am["faces"]), 0)
            self.assertGreater(len(bm["faces"]), 0)

        # 6) Attribute coloring (e.g. charges) colors BOTH atoms AND connected bond half-cylinders
        from .geometry import build_bond_mesh
        attr_cols = np.array([
            [1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, 1.0, 0.0],
            [0.0, 1.0, 0.0],
        ], dtype=np.float64)
        bm_attr = build_bond_mesh(
            syms, xyz, [(0, 1)], radial=8, radius=0.08,
            bond_color=(0.7, 0.7, 0.7), atom_colors=attr_cols,
        )
        uniq = np.unique(np.round(bm_attr["colors"], 3), axis=0)
        self.assertEqual(len(uniq), 2)
        self.assertTrue(any(np.allclose(c, [1.0, 0.0, 0.0]) for c in uniq))
        self.assertTrue(any(np.allclose(c, [0.0, 0.0, 1.0]) for c in uniq))


class VibrationArrowMeshTests(unittest.TestCase):
    def test_arrow_mesh_counts_tip_and_skip(self):
        from .geometry import build_arrow_mesh
        starts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
        vecs = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 0.01], [0.5, 0.0, 0.0]])
        geo = build_arrow_mesh(starts, vecs, scale=2.0, segments=12)
        per_arrow = 3 * 12 + 2
        self.assertEqual(len(geo["local"]), 2 * per_arrow)        # 过小的位移不画
        self.assertEqual(set(geo["atom"].tolist()), {0, 2})
        self.assertEqual(geo["faces"].shape[1], 3)
        self.assertLess(int(geo["faces"].max()), len(geo["local"]))
        tip0 = geo["local"][3 * 12]
        np.testing.assert_allclose(tip0, [0.0, 0.0, 2.0], atol=1e-9)   # 长度 = |v| × scale
        np.testing.assert_allclose(np.linalg.norm(geo["normals"], axis=1), 1.0, atol=1e-9)
        skipped = build_arrow_mesh(starts, vecs, scale=2.0, segments=12, skip={0})
        self.assertEqual(set(skipped["atom"].tolist()), {2})
        shifted = build_arrow_mesh(starts, vecs, scale=2.0, segments=12, offsets=[0.3, 0.3, 0.3])
        np.testing.assert_allclose(shifted["local"][3 * 12], [0.0, 0.0, 2.3], atol=1e-9)
        empty = build_arrow_mesh(starts, np.zeros((3, 3)))
        self.assertEqual(len(empty["faces"]), 0)

    def test_selection_halo_and_pair_line_follow_vibration_coords(self):
        from .viewer import StructureCanvas

        class _DummyBuf:
            def __init__(self):
                self.last = None

            def set_data(self, arr, convert=False):
                self.last = arr.copy()

        class _DummyHalo:
            def __init__(self):
                self._data_changed = False
                self._vertices = _DummyBuf()
                self.updated = False

            def update(self):
                self.updated = True

        class _DummyLine:
            def __init__(self):
                self.pos = None

            def set_data(self, pos=None):
                self.pos = pos.copy()

        dummy = type("_C", (), {})()
        dummy.coords = np.array([[0.0, 0.0, 0.0], [1.2, 0.5, -0.3]], dtype=np.float64)
        halo = _DummyHalo()
        line = _DummyLine()
        tpl_fv = np.array([[1.0, 0.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
        radii = np.array([[[0.5]]], dtype=np.float32)
        dummy._marks = [halo]
        dummy._mark_follow_entries = [("halo", halo, ([1], tpl_fv, radii))]
        dummy._line = line
        dummy._line_follow_pair = (0, 1)
        StructureCanvas._follow_selection_overlays(dummy)
        self.assertTrue(halo.updated)
        np.testing.assert_allclose(
            halo._vertices.last,
            np.array([[1.7, 0.5, -0.3], [0.7, 0.5, -0.3], [1.2, 1.0, -0.3]], dtype=np.float32),
            atol=1e-6,
        )
        np.testing.assert_allclose(line.pos[1], [1.2, 0.5, -0.3], atol=1e-6)

    def test_half_bond_and_custom_bond_order_fast_buffer_parity(self):
        from .geometry import build_bond_fast_buffers, build_bond_mesh

        syms = ["C", "C", "O"]
        pts = np.array([[0.0, 0.0, 0.0], [1.5, 0.0, 0.0], [2.8, 0.4, 0.0]], dtype=np.float64)
        bonds = [(0, 1), (1, 2)]
        for orders in ([0.5, 2.5], [0.5, 1.5], [1.0, 3.0]):
            bm = build_bond_mesh(syms, pts, bonds, radial=12, radius=0.08, bond_orders=orders)
            fv, fn = build_bond_fast_buffers(pts, bonds, orders, radial=12, radius=0.08)
            self.assertEqual(len(fv), len(bm["faces"]) * 3)
            self.assertEqual(len(fn), len(fv))


    def test_multiframe_xyz_extracts_last_step(self):
        from .io import read_xyz
        multi_xyz = (
            "2\nstep 1\nH 0.0 0.0 0.0\nH 0.0 0.0 0.70\n"
            "2\nstep 2\nH 0.0 0.0 0.0\nH 0.0 0.0 0.72\n"
            "2\nstep 3\nH 0.0 0.0 0.0\nH 0.0 0.0 0.7414\n"
        )
        s = read_xyz(multi_xyz)
        self.assertEqual(len(s.atoms), 2)
        self.assertAlmostEqual(s.atoms[1].z, 0.7414, places=4)

    def test_esp_no_implicit_cube_write_ses_edt_parity_and_spatial_contacts(self):
        import tempfile
        import time
        from pathlib import Path
        from unittest import mock
        from vendor.orcaview import iso_native
        from .geometry import ambient_exposure, guess_hbonds, guess_halogen_bonds, icosphere
        from .surfaces import _erode_envelope, _sphere_field, default_esp_cube_path, molecular_surface
        from vendor.orcaview.grid import make_grid

        syms = ["O", "H", "H"]
        coords = np.array([[0.0, 0.0, 0.0], [0.757, 0.586, 0.0], [-0.757, 0.586, 0.0]])
        charges = {"hirshfeld": [-0.42, 0.21, 0.21]}
        with tempfile.TemporaryDirectory() as td:
            src_p = Path(td) / "water_sp.xyz"
            src_p.write_text("3\n\nO 0 0 0\nH 0.757 0.586 0\nH -0.757 0.586 0\n", encoding="utf-8")
            implicit_cube = default_esp_cube_path(str(src_p))

            # 1) Interactive ESP (default): no implicit .cube disk write, fast vertex evaluation
            t0 = time.perf_counter()
            res_fast = molecular_surface(
                syms, coords, "esp", quality="coarse", charges=charges, source_path=str(src_p),
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            self.assertIsNone(res_fast["cube_path"])
            self.assertFalse(implicit_cube.exists())
            self.assertGreater(len(res_fast["faces"]), 50)
            self.assertLess(dt_ms, 800.0)

            # 2) Explicit export_cube=True writes valid Gaussian .cube
            res_exp = molecular_surface(
                syms, coords, "esp", quality="coarse", charges=charges,
                source_path=str(src_p), export_cube=True,
            )
            self.assertEqual(res_exp["cube_path"], str(implicit_cube))
            self.assertTrue(implicit_cube.is_file())

        # 3) SES native EDT vs Python EDT fallback parity & probe_radius > 1.4 Å (Invariant #2)
        grid = make_grid(coords, padding=3.5, step=0.22)
        sp = _sphere_field(grid, coords, np.array([1.52, 1.20, 1.20]) + 1.8, margin=3.6)
        edt_nat = _erode_envelope(sp, grid.step, 1.8)
        with mock.patch.object(iso_native, "_load_dll", return_value=None):
            edt_py = _erode_envelope(sp, grid.step, 1.8)
        np.testing.assert_allclose(edt_nat, edt_py, rtol=1e-5, atol=1e-5)
        ses_big_probe = molecular_surface(syms, coords, "ses", quality="medium", probe_radius=2.0)
        self.assertGreater(len(ses_big_probe["faces"]), 50)

        # 4) O(N) native vs cell-list Python ambient_exposure & spatial non-bonded contacts on >80 atoms
        rng = np.random.default_rng(19)
        c80 = rng.uniform(0.0, 9.0, size=(90, 3))
        r80 = np.full(90, 0.72, dtype=np.float64)
        u_verts, _ = icosphere(1)
        w_nat = ambient_exposure(u_verts, c80, r80)
        with mock.patch.object(iso_native, "_load_dll", return_value=None):
            w_py = ambient_exposure(u_verts, c80, r80)
        np.testing.assert_allclose(w_nat, w_py, rtol=1e-5, atol=1e-5)

        syms_hb = ["O", "H", "O"] + ["C"] * 70
        xyz_hb = np.vstack([
            [[0.0, 0.0, 0.0], [0.98, 0.0, 0.0], [2.85, 0.05, 0.0]],
            rng.uniform(10.0, 25.0, size=(70, 3)),
        ])
        self.assertEqual(guess_hbonds(syms_hb, xyz_hb), [(1, 2)])
        syms_xb = ["Cl", "O"] + ["C"] * 70
        xyz_xb = np.vstack([[[0.0, 0.0, 0.0], [2.95, 0.0, 0.0]], rng.uniform(10.0, 25.0, size=(70, 3))])
        self.assertEqual(guess_halogen_bonds(syms_xb, xyz_xb), [(0, 1)])


if __name__ == "__main__":
    unittest.main()
