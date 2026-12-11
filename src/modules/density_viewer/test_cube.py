# -*- coding: utf-8 -*-
"""density_viewer 测试：cube 解析 + ESP 表面计算（合成数据，不 import 其它业务模块）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from modules.density_viewer.cube import CubeError, parse_cube  # noqa: E402


def write_cube(path: Path, datasets: list[np.ndarray], atoms=None) -> None:
    """写一个合成 cube（可多 dataset）。datasets 每个是 (nx,ny,nz) 3D 数组。"""
    nx, ny, nz = datasets[0].shape
    if atoms is None:
        atoms = [(1, 0.0, 0.0, 0.0, 0.0)]  # H 在原点
    lines = ["density_viewer test", f"{len(datasets)} datasets"]
    lines.append(f"{len(atoms)}  {-2.0} {-2.0} {-2.0}")
    lines.append(f"{nx} 0.5 0.0 0.0")
    lines.append(f"{ny} 0.0 0.5 0.0")
    lines.append(f"{nz} 0.0 0.0 0.5")
    for z, q, x, y, zc in atoms:
        lines.append(f"{z} {q} {x} {y} {zc}")
    for ds in datasets:
        flat = ds.ravel(order="C")
        for i in range(0, len(flat), 6):
            lines.append(" ".join(f"{v:.6f}" for v in flat[i:i + 6]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class CubeParseTests(unittest.TestCase):
    def test_single_dataset(self):
        density = np.ones((4, 4, 4), dtype=np.float64)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "d.cube"
            write_cube(p, [density])
            c = parse_cube(str(p))
        self.assertEqual(c.n_atoms, 1)
        self.assertEqual(c.n_datasets, 1)
        self.assertEqual(c.shape, (4, 4, 4))
        self.assertEqual(c.symbols, ["H"])
        np.testing.assert_allclose(c.datasets[0], density)

    def test_two_datasets_density_esp(self):
        density = np.ones((4, 4, 4))
        esp = np.zeros((4, 4, 4))
        esp[0, 0, 0] = -1.0
        esp[-1, -1, -1] = 1.0
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "esp.cube"
            write_cube(p, [density, esp])
            c = parse_cube(str(p))
        self.assertEqual(c.n_datasets, 2)
        np.testing.assert_allclose(c.datasets[1], esp)

    def test_bad_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.cube"
            p.write_text("not a cube", encoding="utf-8")
            with self.assertRaises(CubeError):
                parse_cube(str(p))


class EspSurfaceTests(unittest.TestCase):
    def test_surface_and_interp(self):
        from vendor.orcaview.grid import Grid
        from vendor.orcaview.isosurface import extract_surface, trilinear
        # 球对称密度（中心 1，向外衰减），等值面 = 球壳
        n = 12
        density = np.zeros((n, n, n))
        esp = np.zeros((n, n, n))
        g = Grid(origin=np.array([-3.0, -3.0, -3.0]), step=0.5, shape=(n, n, n))
        for i in range(n):
            for j in range(n):
                for k in range(n):
                    x, y, z = g.world(np.array([[i, j, k]]))[0]
                    r2 = x * x + y * y + z * z
                    density[i, j, k] = np.exp(-r2)
                    esp[i, j, k] = x  # 沿 x 线性，测插值
        surf = extract_surface(density, g, 0.5, sign=1)
        self.assertGreater(len(surf["vertices"]), 0, "球壳应有表面")
        self.assertGreater(len(surf["faces"]), 0)
        # ESP 插值应 ≈ x 坐标（线性场三线性插值精确还原）
        vals = trilinear(esp, g, surf["vertices"])
        np.testing.assert_allclose(vals, surf["vertices"][:, 0], atol=1e-9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
