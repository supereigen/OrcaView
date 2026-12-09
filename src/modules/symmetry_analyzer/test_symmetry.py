# -*- coding: utf-8 -*-
"""点群识别、对称化约束及后台任务回归测试。"""
from __future__ import annotations

import math
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from . import TOLERANCE_LEVELS, build_widget, detect_point_group, symmetrize
from .constraint import (
    SymmetryConstraintSession,
    build_symmetry_frame,
    constrain_coords_edit,
    orbit_closure,
    symmetry_elements_summary,
    symmetry_images_for_additions,
)


def _rotated(coords, seed=42):
    rng = np.random.default_rng(seed)
    rotation, _ = np.linalg.qr(rng.normal(size=(3, 3)))
    return np.asarray(coords) @ rotation.T + [2.1, -4.2, 6.3]


class SymmetryTests(unittest.TestCase):
    def test_water_c2v_and_symmetrize(self):
        syms = ["O", "H", "H"]
        coords = _rotated([
            [0.0, 0.0, 0.0],
            [0.76, 0.58, 0.02],    # 故意微扰
            [-0.75, 0.59, -0.01],
        ])
        self.assertEqual(len(TOLERANCE_LEVELS), 4)
        res = detect_point_group(syms, coords, tolerance=0.15)
        self.assertEqual(res.point_group, "C2v")
        self.assertIn("Cs", res.candidates)
        sym_coords = symmetrize(syms, coords, "C2v", tolerance=0.15)
        # 对称化后严格满足更小容差
        res_tight = detect_point_group(syms, sym_coords, tolerance=0.01)
        self.assertEqual(res_tight.point_group, "C2v")

    def test_distorted_water_can_be_promoted(self):
        syms = ["O", "H", "H"]
        coords = _rotated([[0, 0, 0], [.76, .58, 0], [-.88, .58, 0]])
        self.assertEqual(detect_point_group(syms, coords, tolerance=.05).point_group, "Cs")
        proj = symmetrize(syms, coords, "C2v", tolerance=.35)
        self.assertEqual(detect_point_group(syms, proj, tolerance=1e-8).point_group, "C2v")
        self.assertLess(np.linalg.norm(proj - coords, axis=1).max(), 0.1)

    def test_benzene_d6h_has_c6_subgroup(self):
        syms = ["C"] * 6 + ["H"] * 6
        pts = []
        for k in range(6):
            th = k * math.pi / 3.0
            pts.append([1.39 * math.cos(th), 1.39 * math.sin(th), 0.0])
        for k in range(6):
            th = k * math.pi / 3.0
            pts.append([2.47 * math.cos(th), 2.47 * math.sin(th), 0.0])
        coords = _rotated(pts)
        res = detect_point_group(syms, coords, tolerance=0.05)
        self.assertEqual(res.point_group, "D6h")
        self.assertIn("C6", res.candidates)
        self.assertIn("D3h", res.candidates)
        for pg in res.candidates:
            with self.subTest(pg=pg):
                np.testing.assert_allclose(symmetrize(syms, coords, pg), coords, atol=1e-9)

    def test_rotated_cubic_groups_and_subgroups(self):
        tetrahedron = [[0, 0, 0], [1, 1, 1], [-1, -1, 1], [-1, 1, -1], [1, -1, -1]]
        octahedron = np.vstack((np.zeros((1, 3)), np.eye(3), -np.eye(3)))
        cases = [
            ("Td", ["C"] + ["H"] * 4, tetrahedron),
            ("Oh", ["S"] + ["F"] * 6, octahedron),
        ]
        for expected, syms, points in cases:
            for seed in (2, 9, 57):
                coords = _rotated(points, seed)
                res = detect_point_group(syms, coords, tolerance=1e-8)
                self.assertEqual(res.point_group, expected)
                for pg in res.candidates:
                    with self.subTest(expected=expected, seed=seed, pg=pg):
                        np.testing.assert_allclose(
                            symmetrize(syms, coords, pg, tolerance=1e-8), coords, atol=1e-9
                        )

    def test_linear_matching_uses_distance_tolerance(self):
        syms = ["O", "C", "O"]
        coords = _rotated([[-1.2, .012, 0], [0, 0, 0], [1.21, .012, 0]])
        self.assertEqual(detect_point_group(syms, coords).point_group, "D∞h")
        projected = symmetrize(syms, coords, "D∞h", tolerance=.05)
        np.testing.assert_allclose(projected[0] + projected[2], 2 * projected[1], atol=1e-9)
        np.testing.assert_allclose(
            np.cross(projected[1] - projected[0], projected[2] - projected[0]), 0, atol=1e-9
        )
        bent = _rotated([[-20, 0, 0], [0, .2, 0], [20, 0, 0]])
        self.assertEqual(detect_point_group(syms, bent).point_group, "C2v")
        heteronuclear = _rotated([[1, 2, 3], [1, 2, 4]])
        self.assertEqual(detect_point_group(["H", "Cl"], heteronuclear).point_group, "C∞v")

    def test_staggered_rings_and_improper_rotation(self):
        # 双层三角形反棱柱与只有四重反轴的两个等价原子集合。
        rings = [
            [math.cos(k * math.tau / 3 + phase), math.sin(k * math.tau / 3 + phase), z]
            for phase, z in [(0, 0.7), (math.pi / 3, -0.7)] for k in range(3)
        ]
        staggered = _rotated(rings)
        self.assertEqual(detect_point_group(["C"] * 6, staggered, 1e-8).point_group, "D3d")
        s4 = []
        for a, b, z in [(1.1, .32, .17), (1.8, .73, .73)]:
            s4.extend([[a, b, z], [-b, a, -z], [-a, -b, z], [b, -a, -z]])
        self.assertEqual(detect_point_group(["C"] * 4 + ["O"] * 4, _rotated(s4), 1e-8).point_group, "S4")

    def test_asymmetric_structure_rejects_incompatible_projection(self):
        symbols = ["C"] * 100 + ["H"] * 66
        coords = np.random.default_rng(79).normal(size=(166, 3)) * 5
        original = coords.copy()
        for tolerance in (0.05, 0.35):
            self.assertEqual(detect_point_group(symbols, coords, tolerance).point_group, "C1")
            np.testing.assert_array_equal(symmetrize(symbols, coords, "C1", tolerance=tolerance), original)
            with self.assertRaises(ValueError):
                symmetrize(symbols, coords, "Oh", tolerance=tolerance)
            np.testing.assert_array_equal(coords, original)


class SymmetryWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _wait_until(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.001)
        self.assertTrue(condition())

    def test_analysis_runs_in_background_and_displays_latest_structure(self):
        release, started = threading.Event(), threading.Event()
        caller = threading.get_ident()
        workers = []
        calls = []

        def detect(symbols, coords, tolerance):
            workers.append(threading.get_ident())
            calls.append((tuple(symbols), tolerance))
            if len(calls) == 1:
                started.set()
                release.wait(2)
            return detect_point_group(symbols, coords, tolerance)

        with patch(f"{__package__}.detect_point_group", side_effect=detect):
            widget = build_widget(["He"], [[0, 0, 0]])
            try:
                self.assertTrue(started.wait(1))
                timer_ticks = []
                QTimer.singleShot(0, lambda: timer_ticks.append(True))
                self._wait_until(lambda: bool(timer_ticks))
                widget.set_structure(["H", "H"], [[0, 0, 0], [0, 0, 1]])
                widget.set_structure(["H", "Cl"], [[0, 0, 0], [0, 0, 1]])
                self.assertFalse(widget.btn_sym.isEnabled())
                release.set()
                self._wait_until(widget.btn_sym.isEnabled)
                self.assertEqual(widget._last.point_group, "C∞v")
                self.assertEqual({symbols for symbols, _ in calls}, {("He",), ("H", "Cl")})
                self.assertTrue(all(thread_id != caller for thread_id in workers))
            finally:
                release.set()
                widget.deleteLater()

    def test_new_structure_invalidates_in_progress_projection(self):
        release, started, done = threading.Event(), threading.Event(), threading.Event()
        emissions = []

        def project(symbols, coords, target, *, tolerance):
            started.set()
            release.wait(2)
            done.set()
            return coords.copy()

        widget = build_widget(["O", "H", "H"], [[0, 0, 0], [.76, .58, 0], [-.76, .58, 0]])
        widget.symmetrized.connect(lambda *args: emissions.append(args))
        try:
            self._wait_until(widget.btn_sym.isEnabled)
            with patch(f"{__package__}.symmetrize", side_effect=project):
                widget.btn_sym.click()
                self.assertTrue(started.wait(1))
                self.assertFalse(widget.combo_tol.isEnabled())
                widget.set_structure(["He"], [[0, 0, 0]])
                self.assertTrue(widget.combo_tol.isEnabled())
                release.set()
                self._wait_until(lambda: done.is_set() and widget._last and widget._last.point_group == "Kh")
                self._wait_until(lambda: not widget._analysis_running)
                self.assertFalse(widget.btn_sym.isEnabled())
                self.assertEqual(emissions, [])
        finally:
            release.set()
            widget.deleteLater()

    def test_constrain_subgroup_updates_displayed_pg_and_green_hero_state(self):
        widget = build_widget(["O", "H", "H"], [[0, 0, 0], [0.76, 0.58, 0], [-0.76, 0.58, 0]])
        try:
            self._wait_until(widget.btn_sym.isEnabled)
            self.assertIn("2v", widget.lbl_detected.text())
            self.assertFalse(widget._hero_card.is_constrained())

            # 选择子群 Cs 并点击「约束」：大号点群与对称元素摘要立即切换为 Cs，激活翡翠绿渐变卡
            idx_cs = widget.combo_constrain.findData("Cs")
            self.assertGreaterEqual(idx_cs, 0)
            widget.combo_constrain.setCurrentIndex(idx_cs)
            widget.btn_constrain.click()
            self.assertTrue(widget.session.is_constraining())
            self.assertEqual(widget.session.constrained_pg, "Cs")
            self.assertTrue(widget._hero_card.is_constrained())
            self.assertEqual(widget.lbl_detected.text(), "C<sub>s</sub>")
            self.assertEqual(widget.lbl_elements.text(), symmetry_elements_summary("Cs"))

            # 实际离屏渲染徽标卡验证边缘比内部背景更偏翠绿（避开正中心文字笔画采样空白背景）
            widget.resize(290, 320)
            img = widget._hero_card.grab().toImage()
            edge_px = img.pixelColor(4, img.height() // 2)
            inner_bg_px = img.pixelColor(64, img.height() // 2)
            self.assertGreater(edge_px.green(), edge_px.red())
            self.assertGreater(inner_bg_px.red(), edge_px.red())

            # 再次点击取消约束：恢复显示原识别点群 C2v 与未激活灰卡
            widget.btn_constrain.click()
            self.assertFalse(widget.session.is_constraining())
            self.assertFalse(widget._hero_card.is_constrained())
            self.assertEqual(widget.lbl_detected.text(), "C<sub>2v</sub>")
        finally:
            widget.deleteLater()


class SymmetryConstraintTests(unittest.TestCase):
    def test_elements_summary_and_benzene_subgroup_orbits(self):
        self.assertIn("h = 4", symmetry_elements_summary("C2v"))
        self.assertIn("h = 24", symmetry_elements_summary("D6h"))
        syms = ["C"] * 6 + ["H"] * 6
        pts = []
        for k in range(6):
            th = k * math.pi / 3.0
            pts.append([1.39 * math.cos(th), 1.39 * math.sin(th), 0.0])
        for k in range(6):
            th = k * math.pi / 3.0
            pts.append([2.47 * math.cos(th), 2.47 * math.sin(th), 0.0])
        coords = _rotated(pts, seed=11)

        f_d6h = build_symmetry_frame(syms, coords, "D6h", tolerance=0.05)
        self.assertIsNotNone(f_d6h)
        self.assertEqual(orbit_closure(f_d6h, [6]), [6, 7, 8, 9, 10, 11])

        f_d3h = build_symmetry_frame(syms, coords, "D3h", tolerance=0.05)
        self.assertIsNotNone(f_d3h)
        # D3h 子群中 6 个氢分成 1,3,5 与 2,4,6 两条 3 元等价轨道
        orb = orbit_closure(f_d3h, [6])
        self.assertEqual(len(orb), 3)
        self.assertEqual(orb, [6, 8, 10])

    def test_constrain_coords_edit_preserves_c2v_and_full_displacement(self):
        syms = ["O", "H", "H"]
        coords = np.array([
            [0.0, 0.0, 0.0],
            [0.75, 0.58, 0.0],
            [-0.75, 0.58, 0.0],
        ], dtype=np.float64)
        frame = build_symmetry_frame(syms, coords, "C2v", tolerance=0.01)
        self.assertIsNotNone(frame)

        # 仅拉长一个 H 的 x 坐标 +0.20 Å：另一个对称等价 H 同步镜像拉长且保持完整幅度
        edited = coords.copy()
        edited[1, 0] += 0.20
        out = constrain_coords_edit(frame, coords, edited, moved_indices=[1])
        self.assertAlmostEqual(out[1, 0], 0.95, places=6)
        self.assertAlmostEqual(out[2, 0], -0.95, places=6)
        self.assertEqual(detect_point_group(syms, out, tolerance=1e-8).point_group, "C2v")

        # 把位于 C2 轴上的 O 向 x 偏移：应被约束回 C2 轴（x=0），仅保留沿轴 z/y 分量
        edited_o = coords.copy()
        edited_o[0] += np.array([0.3, 0.1, 0.2])
        out_o = constrain_coords_edit(frame, coords, edited_o, moved_indices=[0])
        self.assertAlmostEqual(out_o[0, 0], 0.0, places=6)
        self.assertAlmostEqual(out_o[0, 2], 0.0, places=6)
        self.assertEqual(detect_point_group(syms, out_o, tolerance=1e-8).point_group, "C2v")

    def test_symmetry_images_for_additions_and_session(self):
        syms = ["O", "H", "H"]
        coords = np.array([
            [0.0, 0.0, 0.0],
            [0.75, 0.58, 0.0],
            [-0.75, 0.58, 0.0],
        ], dtype=np.float64)
        session = SymmetryConstraintSession()
        session.enabled = True
        session.current_pg = "C2v"
        session.constrained_pg = "C2v"
        session.scope = "all"
        self.assertIn("已约束", session.status_text())
        self.assertEqual(session.orca_symmetry_keyword(), "UseSym")

        # 分子平面内离轴加 1 个 F -> 自动生成左右对称的 2 个 F
        add_syms, add_pts = session.expand_addition(
            syms, coords, ["F"], np.array([[1.5, -0.5, 0.0]])
        )
        self.assertEqual(len(add_syms), 2)
        combined_syms = syms + add_syms
        combined_pts = np.vstack([coords, add_pts])
        self.assertEqual(detect_point_group(combined_syms, combined_pts, tolerance=1e-6).point_group, "C2v")

        # 靠近 C2 轴加 1 个 Cl -> 吸附到 C2 轴，不产生重复原子
        add_syms2, add_pts2 = session.expand_addition(
            syms, coords, ["Cl"], np.array([[0.05, -1.6, 0.02]])
        )
        self.assertEqual(len(add_syms2), 1)
        self.assertAlmostEqual(add_pts2[0, 0], 0.0, places=6)

    def test_rigid_rotation_preserves_constrained_frame_without_snapback(self):
        syms = ["O", "H", "H"]
        coords = np.array([
            [0.0, 0.0, 0.0],
            [0.75, 0.58, 0.0],
            [-0.75, 0.58, 0.0],
        ], dtype=np.float64)
        frame = build_symmetry_frame(syms, coords, "C2v", tolerance=0.01)
        self.assertIsNotNone(frame)

        # 整体绕 Z 轴旋转 45° + 平移 (1, 2, 3)：不应拉回旧轴，且旋转后单原子编辑仍保持新姿态下的 C2v
        th = math.radians(45.0)
        R = np.array([
            [math.cos(th), -math.sin(th), 0.0],
            [math.sin(th), math.cos(th), 0.0],
            [0.0, 0.0, 1.0],
        ])
        shift = np.array([1.0, 2.0, 3.0])
        rotated = coords @ R.T + shift
        out = constrain_coords_edit(frame, coords, rotated, moved_indices=[0, 1, 2])
        np.testing.assert_allclose(out, rotated, atol=1e-9)

        # 在新姿态下轻微拉伸一个 H，另一个 H 同步对称更新且维持 C2v
        edited = out.copy()
        edited[1] += R @ np.array([0.15, 0.0, 0.0])
        out2 = constrain_coords_edit(frame, out, edited, moved_indices=[1])
        self.assertEqual(detect_point_group(syms, out2, tolerance=1e-6).point_group, "C2v")
        np.testing.assert_allclose(out2[1], edited[1], atol=1e-6)


if __name__ == "__main__":
    unittest.main()
