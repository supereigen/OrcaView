"""Regression tests for unified atom labels and display-only auto-fit."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

import numpy as np

from vendor.orcaview.camera import fit_view_to_coords

from .viewer import StructureCanvas


class _IdentityCam:
    def _get_rotation_tr(self):
        return np.eye(4)


def _view(w=800, h=600):
    return SimpleNamespace(camera=_IdentityCam(), size=(w, h))


class AtomLabelMergeTests(unittest.TestCase):
    def _canvas(self, mode, custom):
        c = object.__new__(StructureCanvas)
        c._label_mode = mode
        c._labels_on = mode != "off"
        c._custom_atom_labels = custom
        c.symbols = ["C", "O", "H"]
        c._hidden = set()
        return c

    def test_symbol_and_value_join_with_comma(self):
        c = self._canvas("symbol_index", ["-0.123", "0.456", ""])
        idx, texts = c._compose_atom_label_texts()
        self.assertEqual(idx, [0, 1, 2])
        self.assertEqual(texts, ["C1, -0.123", "O2, 0.456", "H3"])

    def test_values_only_and_hidden_atoms_skipped(self):
        c = self._canvas("off", ["-0.1", "", "0.2"])
        c._hidden = {2}
        idx, texts = c._compose_atom_label_texts()
        self.assertEqual(idx, [0])
        self.assertEqual(texts, ["-0.1"])

    def test_no_labels(self):
        c = self._canvas("off", None)
        self.assertEqual(c._compose_atom_label_texts(), ([], []))


class AutoFitTests(unittest.TestCase):
    def test_large_molecule_fills_view(self):
        rng = np.random.default_rng(1)
        coords = rng.uniform(-20.0, 20.0, size=(400, 3))
        coords[:, 1] *= 0.2  # depth axis (camera looks along y here) should not matter
        res = fit_view_to_coords(_view(), coords, np.full(len(coords), 0.5), fill=0.8)
        self.assertIsNotNone(res)
        _center, sf = res
        # projected extents: x ≈ 41, z ≈ 41 → short screen side (h) governs: 41 / 0.8 ≈ 51
        self.assertGreater(sf, 45.0)
        self.assertLess(sf, 60.0)

    def test_small_molecule_clamped_to_min_extent(self):
        coords = np.array([[0.0, 0.0, 0.0], [0.96, 0.0, 0.0]])
        _center, sf = fit_view_to_coords(_view(), coords, None)
        self.assertAlmostEqual(sf, 7.0)

    def test_wide_canvas_uses_aspect(self):
        # long molecule along screen-x: on a wide canvas the needed extent is reduced by h/w
        coords = np.array([[x, 0.0, 0.0] for x in np.linspace(-30, 30, 61)])
        _c, sf_wide = fit_view_to_coords(_view(1600, 400), coords, np.full(61, 0.5), fill=0.8)
        _c, sf_square = fit_view_to_coords(_view(600, 600), coords, np.full(61, 0.5), fill=0.8)
        self.assertLess(sf_wide, sf_square)

    def test_center_is_bbox_center(self):
        coords = np.array([[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 0.0, 2.0]])
        center, _sf = fit_view_to_coords(_view(), coords, np.zeros(3))
        np.testing.assert_allclose(center, [5.0, 0.0, 1.0], atol=1e-9)


if __name__ == "__main__":
    unittest.main()
