# -*- coding: utf-8 -*-
"""orbital_viewer 自带测试：扔几个 .molden 就能跑。

    python -m modules.orbital_viewer.test_orbital

样例文件都是本机 ORCA 6.1.1 自算（HF 水 / 咖啡因），不是搬运他人输出。
"""
from __future__ import annotations

import time
import unittest
from pathlib import Path

import numpy as np

from modules.orbital_viewer import parse
from modules.orbital_viewer.basis import MOEvaluator, make_grid
from modules.orbital_viewer.molden import (BOHR_TO_ANG, MoldenError,
                                           parse_molden)
from modules.orbital_viewer.surface import extract_both, extract_surface

DATA = Path(__file__).resolve().parents[3] / "tests" / "data"


def _need(name: str) -> Path:
    p = DATA / name
    if not p.exists():
        raise unittest.SkipTest(f"缺少样例 {p}")
    return p


class ParseTests(unittest.TestCase):
    def test_water_atoms_and_counts(self):
        m = parse_molden(_need("water.molden"))
        self.assertEqual(len(m.atoms), 3)
        self.assertEqual(m.nbf, 7)
        self.assertEqual(len(m.orbitals), 7)
        # [Atoms] AU -> Å（O 在 z=0.2211 Bohr）
        self.assertAlmostEqual(m.atoms[0].z, 0.2210979577 * BOHR_TO_ANG, places=6)
        self.assertAlmostEqual(m.atoms[1].y, 1.4305226834 * BOHR_TO_ANG, places=6)

    def test_water_orbitals(self):
        m = parse_molden(_need("water.molden"))
        energies = [round(o.energy, 4) for o in m.orbitals]
        self.assertEqual(energies, [-20.2418, -1.2684, -0.6179, -0.4530,
                                    -0.3912, 0.6056, 0.7422])
        self.assertEqual(m.homo_index(), 4)
        self.assertEqual(m.lumo_index(), 5)
        self.assertAlmostEqual(m.orbitals[4].occupation, 2.0)
        self.assertAlmostEqual(m.orbitals[5].occupation, 0.0)
        # HOMO（1b1）是纯 O 2p_x：第 3 个基函数系数 -1
        self.assertAlmostEqual(abs(m.orbitals[4].coeffs[2]), 1.0, places=3)

    def test_json_contract(self):
        d = parse(str(_need("water.molden")))
        self.assertEqual(d["schema_version"], 1)
        self.assertEqual(d["nbf"], 7)
        self.assertEqual(len(d["orbitals"]), 7)
        self.assertIn("energy", d["orbitals"][0])
        self.assertEqual(d["atoms"][0]["symbol"], "O")
        # 合同里不带轨道系数（体积）
        self.assertNotIn("coeffs", d["orbitals"][0])

    def test_molden_error(self):
        with self.assertRaises(MoldenError):
            parse_molden(DATA / "definitely_missing.molden")

    def test_d_and_f_shells_parse(self):
        d = parse_molden(_need("water_631g_star.molden"))
        self.assertEqual(d.nbf, 18)
        self.assertTrue(any(s.l == 2 for s in d.shells))
        f = parse_molden(_need("water_def2tzvpp.molden"))
        self.assertEqual(f.nbf, 59)
        self.assertTrue(any(s.l == 3 for s in f.shells))  # def2-TZVPP 有 f 壳

    def test_big_molecule_100_plus_orbitals(self):
        m = parse_molden(_need("caffeine.molden"))
        self.assertGreaterEqual(len(m.orbitals), 100)
        self.assertEqual(len(m.orbitals), m.nbf)
        self.assertIsNotNone(m.homo_index())


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = parse_molden(_need("water.molden"))
        cls.ev = MOEvaluator(cls.m)

    def test_homo_is_px_lone_pair(self):
        o = self.m.atoms[0]
        pts = np.array([
            [o.x + 0.5, o.y, o.z],
            [o.x - 0.5, o.y, o.z],
            [o.x, o.y + 0.5, o.z],
            [o.x, o.y, o.z + 0.5],
        ])
        v = self.ev.values_at_points(self.m.homo_index(), pts)
        # p_x：±x 两瓣符号相反、大小相等；yz 平面是节面
        self.assertLess(v[0] * v[1], 0.0)
        self.assertAlmostEqual(abs(v[0]), abs(v[1]), delta=1e-6)
        self.assertGreater(abs(v[0]), 0.2)
        self.assertAlmostEqual(v[2], 0.0, delta=1e-6)
        self.assertAlmostEqual(v[3], 0.0, delta=1e-6)

    def test_orbital_normalization(self):
        """HOMO 的 ∫|ψ|²dV ≈ 1（基组归一化与角动量阶数的联合校验）。"""
        grid = make_grid(self.m.coords, padding=4.0, min_step=0.16,
                         max_points=600_000)
        val = self.ev.grid_integral(self.m.homo_index(), grid)
        self.assertAlmostEqual(val, 1.0, delta=0.06)

    def test_basis_norm_of_h_1s(self):
        from modules.orbital_viewer.molden import Orbital
        m = parse_molden(_need("water.molden"))
        grid = make_grid(m.coords, padding=4.0, min_step=0.16,
                         max_points=600_000)
        i = 3 + 1 + 1  # 第 6 个基函数：H1 的 1s
        m.orbitals = [Orbital(0, "x", 0.0, 1.0, "Alpha", np.eye(m.nbf)[i])]
        val = MOEvaluator(m).grid_integral(0, grid)
        self.assertAlmostEqual(val, 1.0, delta=0.04)

    def test_surface_two_lobes(self):
        grid = make_grid(self.m.coords, padding=3.0, max_points=200_000)
        vals = self.ev.values_on_grid(self.m.homo_index(), grid)
        surfs = extract_both(vals, grid, 0.05)
        self.assertEqual([s.sign for s in surfs], [1, -1])
        pos, neg = surfs
        self.assertGreater(len(pos.faces), 100)
        self.assertGreater(len(neg.faces), 100)
        # p_x 形状：正瓣在 -x、负瓣在 +x；两瓣整体沿 x 更伸展
        self.assertLess(float(pos.vertices[:, 0].mean()), 0.0)
        self.assertGreater(float(neg.vertices[:, 0].mean()), 0.0)
        self.assertGreater(float(np.abs(pos.vertices[:, 0]).max()),
                           float(np.abs(pos.vertices[:, 1]).max()))

    def test_surface_level_scaling(self):
        grid = make_grid(self.m.coords, padding=3.0, max_points=120_000)
        vals = self.ev.values_on_grid(self.m.homo_index(), grid)
        small = extract_surface(vals, grid, 0.02, sign=1)
        big = extract_surface(vals, grid, 0.10, sign=1)
        self.assertGreater(len(small.faces), len(big.faces))


class PerformanceTests(unittest.TestCase):
    def test_hundred_orbitals_under_1s(self):
        """大分子单轨道：求值 + 等值面 < 1 s（任务书 T3 验收）。"""
        m = parse_molden(_need("caffeine.molden"))
        ev = MOEvaluator(m)
        grid = make_grid(m.coords, padding=3.0, max_points=400_000)
        t0 = time.perf_counter()
        vals = ev.values_on_grid(m.homo_index(), grid)
        surfs = extract_both(vals, grid, 0.05)
        dt = time.perf_counter() - t0
        self.assertGreater(sum(len(s.faces) for s in surfs), 100)
        self.assertLess(dt, 1.0, f"单轨道耗时 {dt:.2f}s")

    def test_fixed_physical_step_independent_of_molecule_size(self):
        """固定物理步长：大分子与小分子在同档位下必须保持完全相同的 Å 步长。"""
        small_xyz = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
        large_xyz = np.array([[0.0, 0.0, 0.0], [20.0, 14.0, 10.0]])
        g_small = make_grid(small_xyz, quality="medium")
        g_large = make_grid(large_xyz, quality="medium")
        self.assertAlmostEqual(g_small.step, 0.12, places=4)
        self.assertAlmostEqual(g_large.step, 0.12, places=4)

    def test_disk_cache_and_frontier_10_orbitals(self):
        """验证前线 10 轨道顺序（HOMO+LUMO+8 邻近）与磁盘 .npz 持久化缓存秒开。"""
        import shutil
        import tempfile
        from modules.orbital_viewer.cache import OrbitalDiskCache, frontier_indices

        src = _need("caffeine.molden")
        m = parse_molden(src)
        front = frontier_indices(m, n_neighbors=8)
        self.assertEqual(len(front), 10)
        self.assertEqual(front[0], m.homo_index())
        self.assertEqual(front[1], m.lumo_index())

        with tempfile.TemporaryDirectory() as td:
            copy_p = Path(td) / "caffeine.molden"
            shutil.copy2(src, copy_p)
            cache = OrbitalDiskCache(copy_p)
            grid = make_grid(m.coords, quality="low")
            vals = MOEvaluator(m).values_on_grid(front[0], grid)
            self.assertTrue(cache.put(front[0], grid, vals))
            self.assertTrue(cache.has(front[0], grid))
            loaded = cache.get(front[0], grid)
            self.assertIsNotNone(loaded)
            np.testing.assert_allclose(loaded, vals, atol=1e-5)

    def test_lazy_loading_homo_minus_3_to_lumo_plus_3(self):
        """打开大分子 .molden 时仅即时载入 HOMO-3..LUMO+3（8 条前线轨道），其余轨道按需加载且与全量一致。"""
        from modules.orbital_viewer.cache import frontier_prefetch_targets, frontier_window

        src = _need("caffeine.molden")
        lazy_m = parse_molden(src)
        eager_m = parse_molden(src, lazy=False)

        homo = lazy_m.homo_index()
        lumo = lazy_m.lumo_index()
        self.assertIsNotNone(homo)
        self.assertIsNotNone(lumo)

        win = frontier_window(lazy_m, below=3, above=3)
        expected = set(range(max(0, homo - 3), min(len(lazy_m.orbitals), lumo + 4)))
        self.assertEqual(set(win), expected)
        self.assertEqual(len(win), 8)
        prefetch = frontier_prefetch_targets(lazy_m, below=3, above=3, max_count=8)
        self.assertEqual(len(prefetch), 8)
        self.assertEqual(set(prefetch), expected)

        loaded_initially = {o.index for o in lazy_m.orbitals if o.is_loaded}
        self.assertEqual(loaded_initially, expected)
        self.assertFalse(lazy_m.orbitals[0].is_loaded)
        self.assertFalse(lazy_m.orbitals[-1].is_loaded)

        # 按需查看窗口外轨道时自动读取并与全量解析逐元素一致
        c0 = lazy_m.orbitals[0].coeffs
        self.assertTrue(lazy_m.orbitals[0].is_loaded)
        np.testing.assert_allclose(c0, eager_m.orbitals[0].coeffs, atol=0.0)

        clast = lazy_m.orbitals[-1].coeffs
        self.assertTrue(lazy_m.orbitals[-1].is_loaded)
        np.testing.assert_allclose(clast, eager_m.orbitals[-1].coeffs, atol=0.0)

        for idx in expected:
            np.testing.assert_allclose(lazy_m.orbitals[idx].coeffs, eager_m.orbitals[idx].coeffs, atol=0.0)

    def test_classic_four_styles_and_uhf_prefetch_cap_8(self):
        from modules.orbital_viewer.cache import frontier_prefetch_targets
        from modules.orbital_viewer.molden import Molden, Orbital
        from modules.orbital_viewer.viewer import CLASSIC_FOUR_STYLES, ISOSURFACE_STYLES

        self.assertEqual(len(CLASSIC_FOUR_STYLES), 6)
        self.assertEqual(
            [s["key"] for s in CLASSIC_FOUR_STYLES],
            [
                "semi_red_blue",
                "classic_glossy",
                "cobalt_coral_glass",
                "soft_artistic",
                "bright_cy",
                "modern_cool",
            ],
        )
        # 首套默认预设为「半透红蓝」+ 全局默认「陶瓷球棍」骨架（90% 通透亮釉）
        self.assertEqual(CLASSIC_FOUR_STYLES[0]["skeleton"], "motong")
        self.assertEqual(CLASSIC_FOUR_STYLES[0]["style"], "vmd_semi_rb")
        self.assertAlmostEqual(CLASSIC_FOUR_STYLES[0]["opacity"], 0.90, places=2)
        self.assertAlmostEqual(ISOSURFACE_STYLES[0]["opacity"], 0.90, places=2)
        # 开壳层体系（40 α + 40 β）初始预计算严格封顶 8 条，绝不过载
        orbs = [
            Orbital(i, f"{i + 1}a", -1.0 + i * 0.05, 1.0 if i < 20 else 0.0, "Alpha", np.zeros(2, dtype=np.float32))
            for i in range(40)
        ] + [
            Orbital(40 + i, f"{i + 1}b", -1.0 + i * 0.05, 1.0 if i < 19 else 0.0, "Beta", np.zeros(2, dtype=np.float32))
            for i in range(40)
        ]
        uhf = Molden(orbitals=orbs)
        targets = frontier_prefetch_targets(uhf, below=3, above=3, max_count=8)
        self.assertLessEqual(len(targets), 8)
        self.assertEqual(targets[0], uhf.homo_index("alpha"))

    def test_smooth_gradient_normals_and_unified_ball_stick(self):
        from vendor.orcaview.molecule import build_ball_stick_meshes

        m = parse_molden(_need("water.molden"))
        am, bm = build_ball_stick_meshes(m.symbols, m.coords, subdiv=2, radial=16)
        self.assertGreater(len(am["faces"]), 0)
        self.assertGreater(len(bm["faces"]), 0)
        self.assertEqual(len(am["normals"]), len(am["vertices"]))
        self.assertEqual(len(bm["normals"]), len(bm["vertices"]))

        grid = make_grid(m.coords, quality="low")
        vals = MOEvaluator(m).values_on_grid(m.homo_index(), grid)
        surfs = extract_both(vals, grid, 0.05)
        self.assertGreaterEqual(len(surfs), 1)
        for s in surfs:
            self.assertIsNotNone(s.normals)
            self.assertEqual(s.normals.shape, (len(s.faces) * 3, 3))
            norms = np.linalg.norm(s.normals, axis=1)
            self.assertTrue(np.all((norms > 0.99) & (norms < 1.01)))

    def test_uhf_homo_lumo_not_cross_spin_and_concurrent_disk_cache(self):
        import concurrent.futures
        import shutil
        import tempfile
        from modules.orbital_viewer.cache import OrbitalDiskCache
        from modules.orbital_viewer.molden import Molden, Orbital

        # UHF: Alpha (idx 0,1 occ; 2,3 virt), Beta (idx 4 occ; 5,6,7 virt)
        orbs = [
            Orbital(0, "1a", -0.8, 1.0, "Alpha", np.zeros(2, dtype=np.float32)),
            Orbital(1, "2a", -0.3, 1.0, "Alpha", np.zeros(2, dtype=np.float32)),
            Orbital(2, "3a",  0.1, 0.0, "Alpha", np.zeros(2, dtype=np.float32)),
            Orbital(3, "4a",  0.4, 0.0, "Alpha", np.zeros(2, dtype=np.float32)),
            Orbital(4, "1b", -0.7, 1.0, "Beta",  np.zeros(2, dtype=np.float32)),
            Orbital(5, "2b",  0.2, 0.0, "Beta",  np.zeros(2, dtype=np.float32)),
            Orbital(6, "3b",  0.5, 0.0, "Beta",  np.zeros(2, dtype=np.float32)),
        ]
        uhf = Molden(orbitals=orbs)
        self.assertTrue(uhf.is_unrestricted)
        self.assertEqual(uhf.homo_index(), 1)
        self.assertEqual(uhf.lumo_index(), 2)
        self.assertEqual(uhf.homo_index("beta"), 4)
        self.assertEqual(uhf.lumo_index("beta"), 5)

        # 多线程并发写入同一轨道磁盘缓存无 PermissionError 冲突
        src = _need("water.molden")
        m = parse_molden(src)
        grid = make_grid(m.coords, quality="low")
        vals = MOEvaluator(m).values_on_grid(m.homo_index(), grid)
        surfs = extract_both(vals, grid, 0.05)
        with tempfile.TemporaryDirectory() as td:
            copy_p = Path(td) / "water.molden"
            shutil.copy2(src, copy_p)
            cache = OrbitalDiskCache(copy_p)

            def _write(_i):
                ok1 = cache.put(4, grid, vals)
                ok2 = cache.put_surfaces(4, grid, 0.05, surfs)
                return ok1 and ok2

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(_write, range(8)))
            self.assertTrue(all(results))
            self.assertIsNotNone(cache.get(4, grid))
            self.assertIsNotNone(cache.get_surfaces(4, grid, 0.05))

    def test_values_on_grid_batch_and_isosurface_safety(self):
        from vendor.orcaview.grid import Grid
        from vendor.orcaview.isosurface import extract_surface as raw_extract, trilinear

        m = parse_molden(_need("water.molden"))
        ev = MOEvaluator(m)
        grid = make_grid(m.coords, quality="low")
        idxs = [2, 3, 4, 5]
        batch = ev.values_on_grid_batch(idxs, grid, n_threads=2)
        self.assertEqual(set(batch.keys()), set(idxs))
        for i in idxs:
            ref = ev.values_on_grid(i, grid, n_threads=1)
            np.testing.assert_allclose(batch[i], ref, atol=1e-5)

        # extract_surface input validation + unsigned safety
        g4 = Grid(origin=np.zeros(3), step=0.5, shape=(4, 4, 4))
        with self.assertRaises(ValueError):
            raw_extract(np.zeros((4, 4, 4), dtype=np.float32), g4, 0.05, sign=0)
        with self.assertRaises(ValueError):
            raw_extract(np.zeros((4, 4, 4), dtype=np.float32), g4, float("nan"), sign=1)
        empty = raw_extract(np.zeros((4, 4, 4), dtype=np.uint8), g4, 0.5, sign=-1)
        self.assertEqual(len(empty["faces"]), 0)

        # trilinear clamping on negative/out-of-range coords & singleton axis
        sg = Grid(origin=np.zeros(3), step=1.0, shape=(1, 3, 3))
        vol = np.arange(9, dtype=np.float32).reshape(1, 3, 3)
        pts = np.array([[-5.0, -2.0, -1.0], [0.0, 1.0, 1.0], [9.0, 9.0, 9.0]])
        out = trilinear(vol, sg, pts)
        np.testing.assert_allclose(out, [0.0, 4.0, 8.0], atol=1e-5)

    def test_open_shell_levels_widget_pairing_and_somo(self):
        from PySide6.QtWidgets import QApplication
        from modules.orbital_viewer.levels_widget import (
            OrbitalEntry, OrbitalLevelListWidget,
            filter_frontier_entries, pair_open_shell_levels, summarize_frontier,
        )

        QApplication.instance() or QApplication([])
        # 开壳层（α 多 1 个未成对电子 = SOMO）
        entries = [
            OrbitalEntry(0, 1, -0.60, 1.0, "Alpha", "1a"),
            OrbitalEntry(1, 2, -0.25, 1.0, "Alpha", "2a"),  # SOMO / α-HOMO
            OrbitalEntry(2, 3,  0.10, 0.0, "Alpha", "3a"),  # α-LUMO
            OrbitalEntry(3, 1, -0.59, 1.0, "Beta",  "1b"),  # β-HOMO
            OrbitalEntry(4, 2,  0.02, 0.0, "Beta",  "2b"),  # β-LUMO
            OrbitalEntry(5, 3,  0.22, 0.0, "Beta",  "3b"),
        ]
        summary = summarize_frontier(entries)
        self.assertTrue(summary["unrestricted"])
        self.assertEqual(summary["homo_alpha"].index, 1)
        self.assertEqual(summary["lumo_alpha"].index, 2)
        self.assertEqual(summary["homo_beta"].index, 3)
        self.assertEqual(summary["lumo_beta"].index, 4)
        self.assertEqual(summary["somo_indices"], {1})

        alphas = [e for e in entries if e.spin_key == "alpha"]
        betas = [e for e in entries if e.spin_key == "beta"]

        # 能量对齐模式：1a(-0.60) 与 1b(-0.59) 在 0.5 eV 容差内配成同行，SOMO(2a) 独立成行
        rows_e = pair_open_shell_levels(alphas, betas, mode="energy", tol_ev=0.5)
        self.assertTrue(any(a and b and a.index == 0 and b.index == 3 for a, b in rows_e))
        self.assertTrue(any(a and a.index == 1 and b is None for a, b in rows_e))

        # 序号对齐模式：锚定各自 HOMO（α-HOMO=2a 对齐 β-HOMO=1b）
        rows_i = pair_open_shell_levels(alphas, betas, mode="index")
        self.assertTrue(any(a and b and a.index == 1 and b.index == 3 for a, b in rows_i))

        # Widget 双列渲染 + 单位切换 + 选轨道信号
        w = OrbitalLevelListWidget(interactive=True)
        picked = []
        w.orbitalSelected.connect(picked.append)
        w.set_entries(entries)
        self.assertEqual(w.stack.currentIndex(), 1)
        self.assertIn("SOMO", w.lbl_gap.text())
        w.select_orbital(4, emit=True)
        self.assertEqual(picked, [4])
        w._toggle_unit()
        self.assertIn("Eh", w.btn_unit.text())
        # 标题行集成单位下拉支持 eV / Eh / 双单位 (both)
        w.set_unit("both")
        self.assertEqual(w.unit, "both")
        self.assertEqual(w.combo_unit.currentData(), "both")

        # 前线筛选：40 条闭壳层轨道默认折叠显示前线 8 条，按钮清晰提示「展开所有轨道」，支持按轨道号直达
        many = [OrbitalEntry(i, i + 1, -1.0 + i * 0.05, 2.0 if i < 20 else 0.0, "Alpha") for i in range(40)]
        filtered = filter_frontier_entries(many, window=5)
        self.assertEqual(len(filtered), 12)
        w2 = OrbitalLevelListWidget(interactive=True)
        jumped = []
        w2.orbitalSelected.connect(jumped.append)
        w2.set_entries(many)
        self.assertEqual(w2.btn_scope.text(), "展开所有轨道")
        self.assertTrue(w2.jump_to_number(3))
        self.assertEqual(jumped[-1], 2)
        self.assertEqual(w2.btn_scope.text(), "收起至前线")

        # 轨道面板三大独立下拉：预设样式 / 等值面 / 骨架（含 C–H 图标且零第三方商标名），独立修改任一项自动切为「自定义」
        from modules.orbital_viewer.viewer import OrbitalPanel
        from vendor.orcaview.molecule import SKELETON_PRESETS
        pnl = OrbitalPanel(str(_need("water.molden")))
        self.addCleanup(pnl.stop_background)
        pnl.apply_classic_style("classic_glossy")
        self.assertEqual(pnl.combo_preset.currentData(), "classic_glossy")
        self.assertEqual(pnl.combo_isosurface.currentData(), "iso_red_blue")
        self.assertEqual(pnl.combo_skeleton.currentData(), "motong")
        for i in range(pnl.combo_skeleton.count()):
            self.assertFalse(pnl.combo_skeleton.itemIcon(i).isNull())
            self.assertNotIn("gaussview", pnl.combo_skeleton.itemText(i).lower())
        self.assertGreaterEqual(min(SKELETON_PRESETS["gaussview"]["color_overrides"]["H"]), 0.95)
        # 仅改骨架，不改动等值面，预设切为 custom
        pnl.combo_skeleton.setCurrentIndex(pnl.combo_skeleton.findData("licorice"))
        self.assertEqual(pnl.combo_isosurface.currentData(), "iso_red_blue")
        self.assertEqual(pnl.combo_preset.currentData(), "custom")
        # 仅改等值面，不改动骨架，预设仍为 custom
        pnl.combo_isosurface.setCurrentIndex(pnl.combo_isosurface.findData("iso_cyan_green"))
        self.assertEqual(pnl.combo_skeleton.currentData(), "licorice")
        self.assertEqual(pnl.combo_preset.currentData(), "custom")

        # Multiwfn 风格轨道跳转：纯数字、h/l/s、ha/hb/la/lb、h-1/l+2/hb+1/2b 等
        # 开壳层：α 占 2(index=1=HOMO/SOMO), 虚 3(index=2=LUMO)；β 占 1(index=3=HOMO), 虚 2(index=4=LUMO), 3(index=5=LUMO+1)
        self.assertTrue(w.jump_to_expr("ha"))
        self.assertEqual(w.current_orbital_index(), 1)
        self.assertTrue(w.jump_to_expr("ha-1"))
        self.assertEqual(w.current_orbital_index(), 0)
        self.assertTrue(w.jump_to_expr("hb"))
        self.assertEqual(w.current_orbital_index(), 3)
        self.assertTrue(w.jump_to_expr("lb+1"))
        self.assertEqual(w.current_orbital_index(), 5)
        self.assertTrue(w.jump_to_expr("2b"))
        self.assertEqual(w.current_orbital_index(), 4)
        self.assertTrue(w.jump_to_expr("s"))
        self.assertEqual(w.current_orbital_index(), 1)
        self.assertTrue(w.jump_to_expr("h+1b"))
        self.assertEqual(w.current_orbital_index(), 4)
        self.assertFalse(w.jump_to_expr("h-1b"))
        self.assertFalse(w.jump_to_expr("hb-9"))
        self.assertFalse(w.jump_to_expr("not_an_orb"))

        # 闭壳层：40 条轨道，HOMO=#20(index=19), LUMO=#21(index=20)
        self.assertTrue(w2.jump_to_expr("h"))
        self.assertEqual(w2.current_orbital_index(), 19)
        self.assertTrue(w2.jump_to_expr("H - 3"))
        self.assertEqual(w2.current_orbital_index(), 16)
        self.assertTrue(w2.jump_to_expr("l+2"))
        self.assertEqual(w2.current_orbital_index(), 22)
        self.assertTrue(w2.jump_to_expr("ha-1"))
        self.assertEqual(w2.current_orbital_index(), 18)
        self.assertTrue(w2.jump_to_expr("#5"))
        self.assertEqual(w2.current_orbital_index(), 4)
        self.assertFalse(w2.jump_to_expr("hb"))
        # 边界校验：闭壳层无 SOMO、开壳层无 β-SOMO、空格分隔数字、超长数字串均应安全拒绝
        self.assertFalse(w2.jump_to_expr("s"))
        self.assertFalse(w.jump_to_expr("sb"))
        self.assertFalse(w2.jump_to_expr("1 2"))
        self.assertFalse(w2.jump_to_expr("9" * 5000))

        # 导出轨道能量 CSV/TXT 回归测试
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            csv_p = Path(td) / "mo.csv"
            self.assertTrue(w2.export_energies(str(csv_p)))
            csv_txt = csv_p.read_text(encoding="utf-8-sig")
            self.assertIn("轨道编号,自旋,占据数,能量 (Eh),能量 (eV)", csv_txt)
            self.assertIn(",HOMO", csv_txt)
            self.assertIn(",LUMO", csv_txt)
            self.assertEqual(len(csv_txt.strip().splitlines()), 41)

        # 无波函数文件的纯能级桥接面板：默认展开所有轨道 + 蓝色导入按钮 + 未检测到 molden 提示
        from modules.orbital_viewer.viewer import OrbitalOutBridgePanel
        raw_orbs = [{"index": i, "occ": 2.0 if i < 10 else 0.0, "energy_eh": -1.0 + i * 0.1, "spin": "Alpha"} for i in range(20)]
        bridge = OrbitalOutBridgePanel(raw_orbs, molden_path="", gbw_path="")
        self.assertIsNotNone(bridge.lbl_no_wf_hint)
        self.assertIn(".molden", bridge.lbl_no_wf_hint.text())
        self.assertFalse(bridge.levels_widget._frontier_only)
        self.assertEqual(bridge.levels_widget.table_single.rowCount(), 20)

        # 确认面板内切换样式不会污染默认设置：新开轨道面板仍默认「经典红蓝」+「陶瓷球棍」（隔离本机用户 settings.json）
        import os
        from unittest.mock import patch
        from core import settings
        with tempfile.TemporaryDirectory() as clean_appdata, \
                patch.dict(os.environ, {"LOCALAPPDATA": clean_appdata}), \
                patch.object(settings, "_PATH", None):
            pnl_dirty = OrbitalPanel(str(_need("water.molden")))
            self.addCleanup(pnl_dirty.stop_background)
            idx_other = pnl_dirty.combo_isosurface.findData("iso_cyan_green")
            if idx_other >= 0:
                pnl_dirty.combo_isosurface.setCurrentIndex(idx_other)
            pnl2 = OrbitalPanel(str(_need("water.molden")))
            self.addCleanup(pnl2.stop_background)
            self.assertEqual(pnl2.combo_preset.currentData(), "semi_red_blue")
            self.assertEqual(pnl2.combo_isosurface.currentData(), "iso_semi_rb")
            self.assertEqual(pnl2.combo_skeleton.currentData(), "motong")
            self.assertEqual(pnl2.slider_opacity.value(), 90)

        # 验证 GTO 精确解析波函数梯度 ∇ψ（覆盖 s/p/d/f 壳层）与中心有限差分一致，且「更多」高级面板信号齐全
        from modules.orbital_viewer.surface import apply_analytical_normals
        m_tz = parse_molden(_need("water_def2tzvpp.molden"))
        ev_tz = MOEvaluator(m_tz)
        homo_tz = m_tz.homo_index()
        rng = np.random.default_rng(42)
        sample_pts = m_tz.coords.mean(axis=0)[None, :] + rng.uniform(-1.1, 1.1, size=(24, 3))
        grad_analytic = ev_tz.gradients_at_points(homo_tz, sample_pts)
        eps = 1e-5
        grad_fd = np.zeros_like(grad_analytic)
        for ax in range(3):
            dp = np.zeros((1, 3), dtype=np.float64)
            dp[0, ax] = eps
            vp = ev_tz.values_at_points(homo_tz, sample_pts + dp)
            vm = ev_tz.values_at_points(homo_tz, sample_pts - dp)
            grad_fd[:, ax] = (vp - vm) / (2.0 * eps)
        np.testing.assert_allclose(grad_analytic, grad_fd, rtol=1e-5, atol=1e-6)

        grid_tz = make_grid(m_tz.coords, quality="low")
        vals_tz = ev_tz.values_on_grid(homo_tz, grid_tz)
        surfs_tz = extract_both(vals_tz, grid_tz, 0.05)
        grid_n0 = surfs_tz[0].normals.copy()
        apply_analytical_normals(surfs_tz, ev_tz, homo_tz, enabled=True)
        ana_n0 = surfs_tz[0].normals.copy()
        self.assertEqual(ana_n0.shape, grid_n0.shape)
        self.assertFalse(np.allclose(ana_n0, grid_n0, atol=1e-4))
        apply_analytical_normals(surfs_tz, ev_tz, homo_tz, enabled=False)
        np.testing.assert_allclose(surfs_tz[0].normals, grid_n0, atol=1e-6)

        # 「更多」按钮与高级渲染面板控件校验（combo_quality 已迁入 advanced_widget）
        self.assertTrue(pnl.advanced_widget.isAncestorOf(pnl.combo_quality))
        self.assertFalse(pnl.isAncestorOf(pnl.combo_quality))
        more_events = []
        fov_events = []
        light_events = []
        clip_events = []
        pnl.moreToggled.connect(more_events.append)
        pnl.projectionFovRequested.connect(fov_events.append)
        pnl.studioLightRequested.connect(light_events.append)
        pnl.clipPlaneRequested.connect(lambda on, pct: clip_events.append((on, pct)))
        pnl.btn_more.click()
        self.assertEqual(more_events, [True])
        pnl.btn_proj_ortho.click()
        self.assertEqual(fov_events[-1], 0.0)
        self.assertFalse(pnl.slider_fov.isEnabled())
        pnl.btn_proj_persp.click()
        self.assertEqual(fov_events[-1], 25.0)
        self.assertTrue(pnl.slider_fov.isEnabled())
        pnl.combo_light_rig.setCurrentIndex(pnl.combo_light_rig.findData("shadowless"))
        self.assertEqual(light_events[-1]["rig"], "shadowless")
        pnl.cb_clip_plane.setChecked(True)
        pnl.slider_clip_plane.setValue(-25)
        self.assertEqual(clip_events[-1], (True, -25.0))
        pnl.btn_reset_render.click()
        self.assertFalse(pnl.cb_clip_plane.isChecked())
        self.assertEqual(pnl.combo_light_rig.currentData(), "standard")

        # 统一缓存标记 ●（UHF 双列不再使用不一致的小圆点 •），并在悬停提示说明缓存状态
        from modules.orbital_viewer.levels_widget import OrbitalEntry, OrbitalLevelListWidget
        w_uhf = OrbitalLevelListWidget()
        self.addCleanup(w_uhf.close)
        w_uhf.set_entries([
            OrbitalEntry(index=0, label_no=0, energy_eh=-0.4, occupation=1.0, spin="Alpha"),
            OrbitalEntry(index=1, label_no=1, energy_eh=0.1, occupation=0.0, spin="Alpha"),
            OrbitalEntry(index=2, label_no=0, energy_eh=-0.35, occupation=1.0, spin="Beta"),
            OrbitalEntry(index=3, label_no=1, energy_eh=0.15, occupation=0.0, spin="Beta"),
        ], default_expanded=True)
        w_uhf.mark_cached(0)
        pos = w_uhf._dual_cell_by_idx[0]
        cell = w_uhf.table_dual.item(pos[0], pos[1])
        self.assertIn("●", cell.text())
        self.assertNotIn("•", cell.text())
        self.assertIn("已缓存", cell.toolTip())

    def test_ov_iso_v102_parity_python_fallback_and_indexed_orbital_visual(self):
        import os
        import tempfile
        from unittest import mock
        from vendor.orcaview import iso_native
        from modules.orbital_viewer.cache import OrbitalDiskCache
        from modules.orbital_viewer.surface import Surface, apply_analytical_normals
        from modules.orbital_viewer.viewer import OrbitalCanvas

        self.assertTrue(iso_native.available())
        self.assertGreaterEqual(iso_native.version(), 102)

        m = parse_molden(_need("water_def2tzvpp.molden"))
        ev = MOEvaluator(m)
        grid = make_grid(m.coords, quality="low")
        homo = m.homo_index()
        idxs_batch = [0, max(0, homo - 1), homo, min(len(m.orbitals) - 1, homo + 1)]

        # 1) Native v102 vs _DLL=None pure-Python fallback equivalence (single grid, batch grid, grad_points, dual MC)
        vals_nat = ev.values_on_grid(homo, grid)
        batch_nat = ev.values_on_grid_batch(idxs_batch, grid)
        surfs_nat = extract_both(vals_nat, grid, 0.05)
        pts = surfs_nat[0].vertices[:64]
        grad_nat = ev.gradients_at_points(homo, pts)

        # Invariant #1: grid values match float64 point evaluation (< 1e-5)
        gx, gy, gz = np.meshgrid(grid.axis(0), grid.axis(1), grid.axis(2), indexing="ij")
        sample_idx = np.linspace(0, grid.size - 1, 128, dtype=np.intp)
        grid_pts = np.column_stack([gx.ravel()[sample_idx], gy.ravel()[sample_idx], gz.ravel()[sample_idx]])
        ref_f64 = ev.values_at_points(homo, grid_pts)
        np.testing.assert_allclose(vals_nat.ravel()[sample_idx], ref_f64, rtol=1e-5, atol=1e-5)

        with mock.patch.object(iso_native, "_load_dll", return_value=None):
            vals_py = ev.values_on_grid(homo, grid)
            batch_py = ev.values_on_grid_batch(idxs_batch, grid)
            grad_py = ev.gradients_at_points(homo, pts)
            surfs_py = extract_both(vals_py, grid, 0.05)

        np.testing.assert_allclose(vals_nat, vals_py, rtol=1e-5, atol=1e-5)
        for k in idxs_batch:
            np.testing.assert_allclose(batch_nat[k], batch_py[k], rtol=1e-5, atol=1e-5)
        np.testing.assert_allclose(grad_nat, grad_py, rtol=1e-6, atol=1e-7)
        self.assertEqual(len(surfs_nat), len(surfs_py))

        # 2) Compact vert_normals .mesh.npz cache & lazy Surface.normals property
        apply_analytical_normals(surfs_nat, ev, homo, enabled=True)
        self.assertIsNone(surfs_nat[0]._normals)
        self.assertIsNotNone(surfs_nat[0].vert_normals)
        self.assertEqual(len(surfs_nat[0].normals), len(surfs_nat[0].faces) * 3)
        with tempfile.TemporaryDirectory() as td:
            fake_src = Path(td) / "t.molden"
            fake_src.write_text("dummy", encoding="utf-8")
            dc = OrbitalDiskCache(fake_src)
            dc._dir = Path(td) / "cache"
            self.assertTrue(dc.put_surfaces(homo, grid, 0.05, surfs_nat))
            loaded = dc.get_surfaces(homo, grid, 0.05)
            self.assertIsNotNone(loaded)
            pos_loaded = next(s for s in loaded if s.sign > 0)
            self.assertEqual(getattr(pos_loaded, "_analytic_orb_idx", None), homo)
            np.testing.assert_allclose(pos_loaded.vert_normals, surfs_nat[0].vert_normals, atol=1e-6)
            dc.cancel_pending()

        # 3) IndexedOrbitalVisual persistent slots: HOMO (2 lobes) <-> 1s (1 lobe) <-> wireframe <-> clear + transparent FBO
        vals_1s = ev.values_on_grid(0, grid)
        surfs_1s = [s for s in extract_both(vals_1s, grid, 0.08) if s.sign > 0][:1]
        if not surfs_1s:
            surfs_1s = [Surface(surfs_nat[0].vertices, surfs_nat[0].faces, +1, vert_normals=surfs_nat[0].vert_normals)]

        cv = OrbitalCanvas()
        self.addCleanup(cv.close)
        cv.load_molecule(m.symbols, m.coords)
        cv.set_surface_style("vmd_semi_rb")
        cv.set_surfaces(surfs_nat)
        self.assertEqual(len(cv._surf_slots), 2)
        slot_pos, slot_neg = cv._surf_slots
        self.assertTrue(slot_pos.is_phase_active)
        self.assertTrue(slot_neg.is_phase_active)

        # Single-phase (1s): slot_neg disabled; Invariant #4: set_opacity must NOT wake slot_neg._back_pass!
        cv.set_surfaces(surfs_1s)
        self.assertIs(cv._surf_slots[0], slot_pos)
        self.assertIs(cv._surf_slots[1], slot_neg)
        self.assertTrue(slot_pos.is_phase_active)
        self.assertFalse(slot_neg.is_phase_active)
        cv.set_opacity(0.62)
        self.assertFalse(slot_neg._back_pass.visible)
        self.assertFalse(slot_neg._front_pass.visible)

        # Wireframe -> back to dual-phase -> transparent offscreen high-res export -> clear
        cv.set_surface_style("wireframe")
        self.assertFalse(slot_pos.is_phase_active)
        self.assertGreater(len(cv._surf_wire_lines), 0)
        cv.set_surface_style("vmd_semi_rb")
        cv.set_surfaces(surfs_nat)
        self.assertIs(cv._surf_slots[0], slot_pos)
        self.assertTrue(slot_pos.is_phase_active and slot_neg.is_phase_active)

        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            rgba = cv.render_high_res(320, 240, transparent=True, supersample=1)
            self.assertEqual(rgba.shape, (240, 320, 4))
            self.assertEqual(int(rgba[0, 0, 3]), 0)
            self.assertGreater(int(rgba[..., 3].max()), 150)

        cv.clear_surfaces()
        self.assertFalse(slot_pos.is_phase_active)
        self.assertFalse(slot_neg.is_phase_active)


if __name__ == "__main__":
    unittest.main(verbosity=2)
