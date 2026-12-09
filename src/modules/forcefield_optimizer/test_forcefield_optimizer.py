# -*- coding: utf-8 -*-
"""forcefield_optimizer 单元测试：MMFF/UFF、固定原子与自定义后端钩子。"""
from __future__ import annotations

import builtins
import unittest
from unittest.mock import patch

import numpy as np

from . import available_forcefields, optimize_coords, register_backend, OptimizationResult


def _block_rdkit_import():
    """模拟零 RDKit 环境（与 GitHub CI 一致）：任何 rdkit 导入均抛出 ImportError。"""
    real_import = builtins.__import__

    def _fake_import(name, *args, **kwargs):
        if name == "rdkit" or name.startswith("rdkit."):
            raise ImportError("rdkit is not installed (simulated)")
        return real_import(name, *args, **kwargs)

    return patch.object(builtins, "__import__", side_effect=_fake_import)


class ForcefieldOptimizerTests(unittest.TestCase):
    def test_optimize_water_and_fixed(self):
        syms = ["O", "H", "H"]
        coords = np.array([[0.0, 0.0, 0.0], [1.40, 0.0, 0.0], [-0.3, 1.3, 0.0]])
        res = optimize_coords(syms, coords, ff="MMFF94")
        self.assertEqual(res.coords.shape, (3, 3))
        d_oh = float(np.linalg.norm(res.coords[1] - res.coords[0]))
        self.assertLess(d_oh, 1.25)

        # 仅优化原子 1，原子 0 与 2 保持不动
        res_part = optimize_coords(syms, coords, indices=[1], ff="HARMONIC")
        np.testing.assert_allclose(res_part.coords[0], coords[0])
        np.testing.assert_allclose(res_part.coords[2], coords[2])

    def test_zero_rdkit_path_relaxes_stretched_oh(self):
        """零 RDKit 环境：MMFF94 请求回退至 ov_ff.dll，且显式拓扑必须让拉长的 O–H 收缩回正常键长。"""
        from vendor.orcaview.ff_native import is_available
        if not is_available():
            self.skipTest("ov_ff.dll 不可用")
        syms = ["O", "H", "H"]
        coords = np.array([[0.0, 0.0, 0.0], [1.40, 0.0, 0.0], [-0.3, 1.3, 0.0]])
        with _block_rdkit_import():
            res = optimize_coords(syms, coords, ff="MMFF94")
            res_native = optimize_coords(syms, coords, ff="OV_UFF")
        for r in (res, res_native):
            self.assertEqual(r.engine, "OV_UFF")
            d_oh1 = float(np.linalg.norm(r.coords[1] - r.coords[0]))
            d_oh2 = float(np.linalg.norm(r.coords[2] - r.coords[0]))
            self.assertLess(d_oh1, 1.10)
            self.assertGreater(d_oh1, 0.85)
            self.assertLess(d_oh2, 1.10)
            self.assertFalse(np.allclose(r.coords, coords, atol=1e-3))

    def test_zero_rdkit_native_respects_fixed_atoms(self):
        from vendor.orcaview.ff_native import is_available
        if not is_available():
            self.skipTest("ov_ff.dll 不可用")
        syms = ["O", "H", "H"]
        coords = np.array([[0.0, 0.0, 0.0], [1.40, 0.0, 0.0], [-0.3, 1.3, 0.0]])
        with _block_rdkit_import():
            res = optimize_coords(syms, coords, indices=[1], ff="OV_UFF")
        np.testing.assert_allclose(res.coords[0], coords[0], atol=1e-6)
        np.testing.assert_allclose(res.coords[2], coords[2], atol=1e-6)
        self.assertLess(float(np.linalg.norm(res.coords[1] - res.coords[0])), 1.10)

    def test_native_topology_keeps_long_heavy_atom_bonds(self):
        """显式拓扑须为加性与乘性判据的并集：拉长的 O–H 与较长的 Fe–Cl 均保留。"""
        from . import _guess_bonds, _multiplicative_bonds, _union_bonds
        symbols = ["Fe", "Cl", "Cl", "O", "H"]
        coords = np.array([
            [0.0, 0.0, 0.0], [2.20, 0.0, 0.0], [-2.85, 0.0, 0.0],
            [0.0, 6.0, 0.0], [0.0, 7.40, 0.0],
        ])
        bonds = _union_bonds(_guess_bonds(symbols, coords), _multiplicative_bonds(symbols, coords))
        self.assertIn((0, 1), bonds)
        self.assertIn((0, 2), bonds)
        self.assertIn((3, 4), bonds)

    def test_custom_backend_registration(self):
        register_backend("MOCK_FF", lambda s, c, **kw: OptimizationResult(c.copy(), "MOCK_FF", True, 0.0))
        self.assertIn("MOCK_FF", available_forcefields())
        res = optimize_coords(["H", "H"], np.array([[0., 0., 0.], [0.74, 0., 0.]]), ff="MOCK_FF")
        self.assertEqual(res.engine, "MOCK_FF")


if __name__ == "__main__":
    unittest.main()
