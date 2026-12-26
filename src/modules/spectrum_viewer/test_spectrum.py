# -*- coding: utf-8 -*-
"""spectrum_viewer 自带测试：展宽与导出的纯计算层。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from modules.spectrum_viewer.plot import (autoscale, broaden, export_peaks,
                                          export_xy, to_transmittance)


class BroadeningTests(unittest.TestCase):
    def test_lorentzian_peak_height_preserved(self):
        xs, ys = broaden([(100.0, 2.0)], 0.0, 200.0, n=4000, fwhm=10.0)
        # 洛伦兹峰高 ≈ A·2/(π·FWHM)；归一化写法使峰值≈A（在 x0 处）
        self.assertAlmostEqual(float(ys.max()), 2.0, delta=0.01)

    def test_gaussian_shape(self):
        xs, ys = broaden([(100.0, 1.0)], 0.0, 200.0, n=4000,
                         fwhm=20.0, shape="gaussian")
        self.assertAlmostEqual(float(ys.max()), 1.0, delta=0.01)

    def test_multiple_peaks_sum(self):
        xs, ys = broaden([(50.0, 1.0), (150.0, 2.0)], 0.0, 200.0,
                         n=4000, fwhm=100.0)
        self.assertGreater(float(ys.max()), 2.0)  # 重叠区域会叠加

    def test_empty(self):
        xs, ys = broaden([], 0, 100, n=100)
        self.assertEqual(int(ys.sum()), 0)

    def test_autoscale(self):
        lo, hi = autoscale([(10.0, 1.0), (90.0, 1.0)])
        self.assertLess(lo, 10.0)
        self.assertGreater(hi, 90.0)

    def test_transmittance_conversion(self):
        ys = np.array([0.0, 50.0, 100.0])
        t = to_transmittance(ys)
        self.assertAlmostEqual(float(t[0]), 100.0, places=6)   # 基线 100% T
        self.assertAlmostEqual(float(t[2]), 10.0, places=6)    # 最强峰 10% T
        self.assertGreater(float(t[1]), float(t[2]))
        self.assertLess(float(t[1]), float(t[0]))

    def test_export(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "p.csv"
            export_peaks([(1.0, 2.0)], str(p1))
            self.assertIn("x", p1.read_text(encoding="utf-8"))
            p2 = Path(td) / "xy.txt"
            export_xy(np.array([1.0, 2.0]), np.array([3.0, 4.0]), str(p2))
            self.assertEqual(len(p2.read_text(encoding="utf-8").splitlines()), 3)


class SpectrumWindowTests(unittest.TestCase):
    """全谱种下拉（未计算置灰）、谱线选中联动、频率校正与实验谱叠加。"""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _data(self):
        return {"frequencies": [
            {"mode": 6, "freq": 1600.0, "intensity": 50.0, "imaginary": False},
            {"mode": 7, "freq": 3700.0, "intensity": 10.0, "imaginary": False},
            {"mode": 8, "freq": 3800.0, "intensity": 30.0, "imaginary": False},
            {"mode": 9, "freq": -120.0, "intensity": 5.0, "imaginary": True},
        ]}

    def test_build_specs_ids_and_vibrational(self):
        from modules.spectrum_viewer import build_specs
        specs = build_specs(self._data())
        self.assertEqual(specs["IR"]["ids"], [6, 7, 8])   # 虚频不进入 IR 谱
        self.assertEqual(specs["IR"]["id_kind"], "mode")
        self.assertTrue(specs["IR"]["vibrational"])

    def test_window_combo_peak_link_scale_overlay(self):
        from PySide6.QtCore import Qt
        from modules.spectrum_viewer import ALL_SPECTRUM_TYPES, build_specs
        from modules.spectrum_viewer.window import SpectrumWindow

        win = SpectrumWindow(build_specs(self._data()))
        try:
            self.assertEqual(win.combo.count(), len(ALL_SPECTRUM_TYPES))
            model = win.combo.model()
            for i in range(win.combo.count()):
                name = win.combo.itemData(i, Qt.UserRole + 1)
                enabled = bool(model.item(i).flags() & Qt.ItemIsEnabled)
                self.assertTrue(enabled, name)
                self.assertEqual(win.combo.itemData(i, Qt.UserRole + 2),name=="IR")
            self.assertEqual(win.current_spec_name(), "IR")

            events = []
            win.peakActivated.connect(lambda name, pid: events.append((name, pid)))
            win.plot.select_peak(2, emit=True)
            self.assertEqual(events[-1], ("IR", 8))
            # 外部（振动面板）高亮：不反向发信号
            n = len(events)
            self.assertTrue(win.highlight_peak_id(7))
            self.assertEqual(win.plot.selected, 1)
            self.assertEqual(len(events), n)
            self.assertFalse(win.highlight_peak_id(99))

            win.set_frequency_scale(0.95)
            xs = sorted(x for x, _y in win.plot.peaks)
            self.assertAlmostEqual(xs[0], 1600.0 * 0.95)

            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "exp.csv"
                path.write_text("x,y\n1500,0.1\n1600,0.9\n1700,0.2\n", encoding="utf-8")
                self.assertTrue(win.load_overlay_file(str(path)))
            self.assertIsNotNone(win.plot.overlay)
            self.assertEqual(win.btn_overlay.text(), "清除实验谱")
            win._clear_overlay()
            self.assertIsNone(win.plot.overlay)
        finally:
            win.close()
            win.deleteLater()


if __name__ == "__main__":
    unittest.main(verbosity=2)
