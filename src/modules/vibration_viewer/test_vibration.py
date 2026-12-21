# -*- coding: utf-8 -*-
"""vibration_viewer 自带测试：

    python -m modules.vibration_viewer.test_vibration

除构造数据外，若本机存在 ORCA-Database，会拿真实双虚频输出做校验
（F:\\ORCA-Database\\data\\ORCA_5.0.4\\FREQ\\C3H8BrO...，本机开发用，不进仓库）。
"""
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from modules.vibration_viewer.model import (Mode, build_modes, displacement,
                                            displacement_stats, save_structure,
                                            xyz_text)

DATA_DIR = Path(__file__).resolve().parents[3] / "tests" / "data"
HW = DATA_DIR / "two_imag_freq.json"


def _synthetic_data():
    """3 原子、2 个模式：质量加权位移（ORCA 约定）。"""
    geometry = [{"symbol": "O", "x": 0, "y": 0, "z": 0},
                {"symbol": "H", "x": 1, "y": 0, "z": 0},
                {"symbol": "H", "x": 0, "y": 1, "z": 0}]
    # 质量加权位移（未归一化）；x 方向对称伸缩 / y 方向弯曲
    modes = [
        {"mode": 6, "vectors": [[0.0, 0.0, 0.0],
                                [1.0, 0.0, 0.0],
                                [-1.0, 0.0, 0.0]]},
        {"mode": 7, "vectors": [[0.0, 0.0, 0.0],
                                [0.0, 1.0, 0.0],
                                [0.0, 1.0, 0.0]]},
    ]
    freqs = [{"mode": 6, "freq": -300.0, "intensity": None, "imaginary": True},
             {"mode": 7, "freq": 1600.0, "intensity": 12.0, "imaginary": False}]
    return {"geometry": geometry, "normal_modes": modes, "frequencies": freqs}


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_drag_preview_commit_and_single_oscillator(self):
        from .panel import VibrationPanel
        panel = VibrationPanel()
        self.addCleanup(panel.close)
        panel.set_modes(build_modes(_synthetic_data()))
        first, second = panel.modes
        panel.select_mode(first.index)
        self.assertTrue(panel.state()["playing"])
        panel.slider.setSliderDown(True)
        self.assertFalse(panel.state()["playing"])
        panel.slider.setValue(51)
        panel.slider.setSliderDown(False)
        self.assertFalse(panel.offsets)
        self.assertFalse(panel.state()["playing"])
        self.assertEqual(panel.state()["offsets"], {first.index: .51})
        panel.btn_commit.click()
        panel.select_mode(second.index)
        self.assertFalse(panel.state()["playing"])
        panel.spin.setValue(-.27)
        panel.btn_commit.click()
        saved = {first.index: .51, second.index: -.27}
        self.assertEqual(panel.offsets, saved)
        panel.btn_play.click()
        self.assertEqual(panel.state()["offsets"], {})
        self.assertEqual(panel.state()["mode"], second.index)
        self.assertEqual(panel.state()["amplitude"], .35)
        panel.play_mode.setCurrentIndex(1)
        self.assertEqual(panel.state()["offsets"], saved)
        panel.spin.setValue(.15)
        events = []
        panel.inputRequested.connect(lambda: events.append(panel.state()))
        panel.btn_input.click()
        self.assertEqual(events[0]["offsets"], saved)
        self.assertFalse(events[0]["playing"])
        panel.spin.setValue(0)
        panel.btn_commit.click()
        self.assertEqual(panel.offsets, {first.index: .51})
        panel.reset_offsets()
        self.assertEqual(panel.state()["offsets"], {})

    def test_numeric_header_sort_preserves_mode_offset_animation_and_missing_values(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt,QPoint
        from PySide6.QtTest import QTest
        from modules.vibration_viewer.panel import VibrationPanel
        app = QApplication.instance() or QApplication([])
        panel = VibrationPanel()
        self.addCleanup(panel.close)
        panel.resize(460,680)
        panel.show()
        data = _synthetic_data()
        data["frequencies"] += [
            dict(mode=10, freq=360., intensity=105.), dict(mode=12,freq=70., intensity=0.)]
        data["normal_modes"] += [
            dict(mode=10,vectors=data["normal_modes"][0]["vectors"]),
            dict(mode=12,vectors=data["normal_modes"][1]["vectors"])]
        modes=build_modes(data)
        panel.set_modes(modes)
        app.processEvents()
        table=panel.list
        hdr=table.horizontalHeader()
        def click(col):
            self.assertFalse(table.isColumnHidden(col))
            p=QPoint(hdr.sectionViewportPosition(col)+hdr.sectionSize(col)//2,7)
            QTest.mouseClick(hdr.viewport(),Qt.LeftButton,pos=p)
            app.processEvents()
            return [table.item(i,0).data(Qt.UserRole) for i in range(4)]
        self.assertEqual(hdr.sortIndicatorSection(),-1)
        self.assertEqual(click(2),[10,7,12,6])
        self.assertEqual(click(2),[12,7,10,6])
        self.assertEqual(panel.current_mode().index,6)
        self.assertEqual(click(1),[7,10,12,6])
        self.assertEqual(click(1),[6,12,10,7])
        self.assertEqual(click(0),[12,10,7,6])
        table.setCurrentCell(1,0)
        panel.spin.setValue(.25)
        panel.commit_offset()
        panel.select_mode(7)
        panel.spin.setValue(-.45)
        panel.commit_offset()
        self.assertEqual(panel.offsets,{10:.25,7:-.45})
        self.assertEqual(click(3),[10,7,6,12])
        self.assertEqual(click(3),[7,10,6,12])
        self.assertEqual(panel.current_mode().index,7)
        self.assertEqual(panel.spin.value(),-.45)
        panel.spin.setValue(.60)
        panel.commit_offset()
        self.assertEqual(panel.current_mode().index,7)
        self.assertEqual(table.currentRow(),1)
        panel.btn_play.click()
        self.assertEqual(panel._preview_mode,7)
        self.assertEqual(panel.spin.value(),.60)
        panel.reset_offsets()
        self.assertTrue(table.isColumnHidden(3))
        self.assertEqual(panel.current_mode().index,7)
        panel.set_modes(modes)
        self.assertEqual(table.values.rows,list(range(4)))

    def test_large_table_only_formats_visible_modes(self):
        from dataclasses import replace
        from core import settings
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from modules.vibration_viewer.panel import VibrationPanel
        QApplication.instance() or QApplication([])
        panel = VibrationPanel()
        self.addCleanup(panel.close)
        pattern = build_modes(_synthetic_data())[1]
        with patch.object(settings,"get",wraps=settings.get) as reads, \
                patch.object(panel,"_mode_items",wraps=panel._mode_items) as format_row:
            panel.set_modes([replace(pattern,index=i) for i in range(1218)])
            panel.reset_offsets(emit=False)
            self.assertLess(format_row.call_count,100)
            calls = reads.call_count
            panel.list.item(1217,2)
            self.assertEqual(calls,reads.call_count)
            self.assertEqual(panel.list.rowCount(),1218)

    def test_build_modes_normalizes_to_one_angstrom(self):
        modes = build_modes(_synthetic_data())
        self.assertEqual([m.index for m in modes], [6, 7])
        self.assertTrue(modes[0].imaginary)
        self.assertAlmostEqual(modes[0].freq, -300.0)
        for m in modes:
            self.assertAlmostEqual(float(np.abs(m.vectors).max()), 1.0, places=9)

    def test_frequency_without_vectors_is_viewable_only(self):
        data = _synthetic_data()
        data["normal_modes"] = []
        modes = build_modes(data)
        self.assertEqual(len(modes), len(data["frequencies"]))
        self.assertEqual(modes[0].freq, data["frequencies"][0]["freq"])
        self.assertFalse(any(mode.can_animate for mode in modes))

    def test_transrot_modes_listed_not_skipped(self):
        """平动/转动零频：ORCA NORMAL MODES 位移向量为 0，也应列出（不可播放）。"""
        geometry = [{"symbol": "O", "x": 0, "y": 0, "z": 0},
                    {"symbol": "H", "x": 1, "y": 0, "z": 0},
                    {"symbol": "H", "x": 0, "y": 1, "z": 0}]
        zero = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
        modes = [
            {"mode": 0, "vectors": zero},
            {"mode": 1, "vectors": zero},
            {"mode": 2, "vectors": zero},
            {"mode": 3, "vectors": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [-1.0, 0.0, 0.0]]},
        ]
        freqs = [
            {"mode": 0, "freq": 0.0, "intensity": None, "imaginary": False, "kind": "translation"},
            {"mode": 1, "freq": 0.0, "intensity": None, "imaginary": False, "kind": "translation"},
            {"mode": 2, "freq": 0.0, "intensity": None, "imaginary": False, "kind": "rotation"},
            {"mode": 3, "freq": 500.0, "intensity": 1.0, "imaginary": False, "kind": "vibration"},
        ]
        ms = build_modes({"geometry": geometry, "normal_modes": modes, "frequencies": freqs})
        self.assertEqual([m.kind for m in ms],
                         ["translation", "translation", "rotation", "vibration"])
        self.assertTrue(ms[0].is_transrot and ms[2].is_transrot)
        self.assertFalse(ms[3].is_transrot)
        # 振动模式仍归一化到 1 Å
        self.assertAlmostEqual(float(np.abs(ms[3].vectors).max()), 1.0, places=9)

    def test_dual_static_is_sum(self):
        modes = build_modes(_synthetic_data())
        disp = displacement(modes, [0.3, -0.2], animate=False)
        expect = 0.3 * modes[0].vectors + (-0.2) * modes[1].vectors
        np.testing.assert_allclose(disp, expect, atol=1e-12)

    def test_animation_phase(self):
        modes = build_modes(_synthetic_data())
        d0 = displacement([modes[0]], [0.4], animate=True, t=0.0)
        self.assertLess(float(np.abs(d0).max()), 1e-12)
        d1 = displacement([modes[0]], [0.4], animate=True, t=0.25)
        # t=0.25 个周期 → sin(π/2)=1 → 最大位移 0.4 Å
        self.assertAlmostEqual(float(np.linalg.norm(d1, axis=1).max()), 0.4, places=6)

    def test_stats(self):
        modes = build_modes(_synthetic_data())
        st = displacement_stats(displacement(modes, [0.5], animate=False))
        self.assertAlmostEqual(st["max"], 0.5, places=6)
        self.assertGreater(st["rms"], 0.0)

    def test_xyz_and_save_autonumber(self):
        modes = build_modes(_synthetic_data())
        coords = np.array([[0, 0, 0], [1.0, 0, 0], [0, 1.0, 0]])
        text = xyz_text(["O", "H", "H"], coords, "test")
        self.assertEqual(text.splitlines()[0], "3")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "job.out"
            src.write_text("x", encoding="utf-8")
            p1 = save_structure(["O", "H", "H"], coords, src, "vib_m6")
            p2 = save_structure(["O", "H", "H"], coords, src, "vib_m6")
            self.assertTrue(p1.exists() and p2.exists())
            self.assertNotEqual(p1, p2)
            self.assertIn("vib_m6", p1.name)
            self.assertEqual(len(p1.read_text(encoding="utf-8").splitlines()), 5)

    @unittest.skipUnless(HW.exists(), "缺少 tests/data/two_imag_freq.json")
    def test_real_two_imaginary_modes(self):
        # 只吃中间 JSON 合同（不 import output_parser——模块互不 import 是铁律）
        import json
        from core.elements import atomic_mass
        data = json.loads(HW.read_text(encoding="utf-8"))
        modes = build_modes(data)
        imag = [m for m in modes if m.imaginary]
        self.assertGreaterEqual(len(imag), 2)   # 自算样例有 3 个虚频
        self.assertAlmostEqual(imag[0].freq, -2328.76, delta=0.5)
        # 物理检验：ORCA NORMAL MODES 已是真实笛卡尔位移，必须满足质心守恒 Σ m_i d_i ≈ 0
        masses = np.array([atomic_mass(a["symbol"]) for a in data["geometry"]])[:, None]
        for m in modes:
            self.assertAlmostEqual(float(np.linalg.norm(m.vectors, axis=1).max()), 1.0, places=6)
            com_drift = float(np.linalg.norm((masses * m.vectors).sum(axis=0)))
            self.assertLess(com_drift, 1e-3, f"mode {m.index} 破坏质心守恒: {com_drift}")
        # 双模叠加：两虚频各推 0.2 Å，总位移应为线性和
        a, b = imag[0], imag[1]
        disp = displacement([a, b], [0.2, -0.2], animate=False)
        np.testing.assert_allclose(disp, 0.2 * a.vectors - 0.2 * b.vectors, atol=1e-12)
        self.assertGreater(float(np.linalg.norm(disp, axis=1).max()), 0.01)

    def test_panel_preserves_mode_index_and_imaginary_role(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from modules.vibration_viewer.panel import VibrationPanel, _ROLE_IMAGINARY

        QApplication.instance() or QApplication([])
        modes = build_modes(_synthetic_data())
        panel = VibrationPanel()
        panel.set_modes(modes)
        c0 = panel.list.item(0, 0)
        c1 = panel.list.item(1, 0)
        # Qt.UserRole 保留模式编号，_ROLE_IMAGINARY 标记虚频（修复旧版同槽覆盖缺陷）
        self.assertEqual(c0.data(Qt.UserRole), 6)
        self.assertTrue(bool(c0.data(_ROLE_IMAGINARY)))
        self.assertEqual(c1.data(Qt.UserRole), 7)
        self.assertFalse(bool(c1.data(_ROLE_IMAGINARY)))
        # 位移箭头开关（默认开启）+ 箭头长度 + 频率校正因子
        vec_events, arrow_events, scale_events = [], [], []
        panel.vectorsVisibilityChanged.connect(vec_events.append)
        panel.arrowScaleChanged.connect(arrow_events.append)
        panel.scaleChanged.connect(scale_events.append)
        self.assertTrue(panel.chk_vectors.isChecked())
        panel.chk_vectors.setChecked(False)
        self.assertFalse(panel.spin_arrow.isEnabled())
        panel.chk_vectors.setChecked(True)
        self.assertEqual(vec_events, [False, True])
        panel.spin_arrow.setValue(2.5)
        self.assertEqual(arrow_events, [2.5])
        panel.spin_scale.setValue(0.950)
        self.assertEqual(panel.list.item(1, 1).text(), "1520.0")
        self.assertEqual(scale_events, [0.95])
        self.assertAlmostEqual(panel.freq_scale(), 0.95)

    def test_thermo_dialog_follows_panel_scale_and_reports(self):
        from PySide6.QtWidgets import QApplication
        from modules.vibration_viewer.panel import VibrationPanel
        from parsing import parse_file

        QApplication.instance() or QApplication([])
        data = parse_file(Path(__file__).resolve().parents[3] / "tests" / "data" / "water_raman.out",
                          write_json=False)
        geometry = data["geometry"]
        thermo = data["thermochemistry"][0]
        panel = VibrationPanel()
        panel.set_modes(build_modes(data))
        self.assertFalse(panel.btn_thermo.isEnabled())
        panel.set_thermo_context({
            "symbols": [a["symbol"] for a in geometry],
            "coords": [[a["x"], a["y"], a["z"]] for a in geometry],
            "frequencies": data["frequencies"],
            "electronic_energy_eh": thermo["electronic_energy_eh"],
            "multiplicity": 1,
            "symmetry_number": thermo["symmetry_number"],
            "point_group": thermo["point_group"],
            "reference": thermo,
        })
        self.assertTrue(panel.btn_thermo.isEnabled())
        dlg = panel.open_thermo_dialog()
        try:
            res = dlg.result()
            self.assertIsNotNone(res)
            # 默认参数（σ=2、准 RRHO 熵）应复现输出文件中的 G 校正
            self.assertAlmostEqual(res.g_corr_eh, thermo["gibbs_corr_eh"], delta=2e-6)
            self.assertGreater(dlg.tbl_summary.rowCount(), 5)
            self.assertEqual(dlg.tbl_modes.rowCount(), 3)
            # 面板改校正因子 → 对话框同步重算；对话框选预设 → 面板同步
            panel.spin_scale.setValue(0.9)
            self.assertAlmostEqual(dlg.spin_freq.value(), 0.9)
            self.assertLess(dlg.result().zpe_eh, res.zpe_eh)
            dlg.spin_freq.setValue(0.97)
            self.assertAlmostEqual(panel.spin_scale.value(), 0.97)
            dlg.scan_from.setValue(250.0)
            dlg.scan_to.setValue(350.0)
            dlg.scan_step.setValue(50.0)
            dlg.run_scan()
            self.assertEqual(dlg.tbl_scan.rowCount(), 3)
            dlg.spin_t.setValue(310.0)            # 参数变化后旧扫描作废
            self.assertEqual(dlg.tbl_scan.rowCount(), 0)
            dlg.scan_from.setValue(1.0)
            dlg.scan_to.setValue(5000.0)
            dlg.scan_step.setValue(1.0)
            dlg.run_scan()                        # 超过点数上限：拒绝而非截断
            self.assertEqual(dlg.tbl_scan.rowCount(), 0)
        finally:
            dlg.close()
            panel.deleteLater()

    def test_ir_intensity_table_coloring_and_toggle(self):
        from unittest.mock import patch
        from core import settings
        from modules.vibration_viewer.model import Mode
        from modules.vibration_viewer.panel import VibrationPanel

        modes = [
            Mode(6, 500.0, 2.0, False, None, "vibration"),
            Mode(7, 1700.0, 400.0, False, None, "vibration"),
        ]
        state = {"table_value_coloring": True}
        with patch.object(settings, "get", side_effect=lambda k, d=None: state.get(k, d)):
            panel = VibrationPanel()
            self.addCleanup(panel.deleteLater)
            panel.set_modes(modes)
            c_weak = panel.list.item(0, 2).background().color()
            c_strong = panel.list.item(1, 2).background().color()
            self.assertGreater(c_weak.blue(), c_weak.red())
            self.assertGreater(c_strong.red(), c_strong.blue())

            state["table_value_coloring"] = False
            panel.refresh_table_colors()
            self.assertEqual(panel.list.item(1, 2).background().style().value, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
