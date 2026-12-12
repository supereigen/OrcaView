"""Topology, memory and buffer layout invariants for motion."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from .geometry import build_bond_fast_buffers, build_bond_mesh
from .viewer import StructureCanvas, _mesh_lod


class PlaybackTests(unittest.TestCase):
    def test_animation_never_increases_mesh_cost(self):
        for n in (80, 81, 500, 501, 1000, 2000, 2001, 3000, 10000):
            stationary = _mesh_lod(n, "high")
            moving = _mesh_lod(n, "high", True)
            for a, b in zip(moving, stationary):
                self.assertLessEqual(a, b)
            if n > 500:
                self.assertEqual(moving, (1, 8))

    def test_bond_vertices_follow_static_face_order(self):
        orders = [1, 1.5, 2, 3, .5, 2.5]
        coords = np.random.default_rng(18).normal(size=(len(orders) + 1, 3))
        bonds = [(i, i + 1) for i in range(len(orders))]
        symbols = ["H", "N", "C", "O", "Cl", "P", "C"]
        static = build_bond_mesh(symbols, coords, bonds, 8, .13, bond_orders=orders)
        verts, normals = build_bond_fast_buffers(coords, bonds, orders, 8, .13, symbols)
        expected = static["vertices"][static["faces"].ravel()]
        np.testing.assert_allclose(verts, expected, atol=1e-6)
        self.assertEqual(verts.dtype, np.float32)
        self.assertTrue(np.isfinite(normals).all())

    def test_coordinates_reused_until_bonds_change(self):
        symbols = ["H", "C", "H"]
        canvas = SimpleNamespace(
            coords=np.zeros((3, 3)), symbols=symbols, _hidden={2}, _selected=[1],
            _current_bonds=Mock(return_value=([(0, 1), (1, 2)], [1, 1])),
            _quality="high", _show_nonbonded=False, appearance={"publication": False},
            _cached_bonds=[(0, 1)], _cached_orders=[1], _anim_ghost_bonds=[(1, 2)],
            _anim_ghost_orders=[1], set_coords=Mock(), _rebuild_meshes=Mock(),
            _schedule_surface=Mock(), _rebuild_atom_labels=Mock(), update=Mock(), load_structure=Mock())
        for i in range(100):
            StructureCanvas.set_trajectory_frame(canvas, symbols, canvas.coords + .01, "high")
        self.assertEqual(canvas.set_coords.call_count, 100)
        canvas._rebuild_meshes.assert_not_called()
        canvas._current_bonds.return_value = ([(0, 1)], [1])
        StructureCanvas.set_trajectory_frame(canvas, symbols, canvas.coords, "high")
        canvas._rebuild_meshes.assert_called_once()
        self.assertEqual(canvas._hidden, {2})
        self.assertEqual(canvas._selected, [1])
        StructureCanvas.set_trajectory_frame(canvas, ["C"], np.zeros((1, 3)), "high")
        canvas.load_structure.assert_called_once()
