# -*- coding: utf-8 -*-
from __future__ import annotations
import unittest
from PySide6.QtWidgets import QApplication
from . import build_widget, compute_qrrho_delta_s


class ThermochemistryTests(unittest.TestCase):
    def test_composite_display(self):
        QApplication.instance() or QApplication([])
        doc = {
            "composite_thermochemistry": {
                "formula": "H2O", "low_level_file": "low.out", "high_level_file": "high.out",
                "geometry_rmsd_ang": 0.002, "e_low_eh": -76.36, "e_high_eh": -76.41,
                "gibbs_corr_eh": 0.0036, "enthalpy_corr_eh": 0.025,
                "composite_gibbs_eh": -76.4064, "composite_enthalpy_eh": -76.385,
            }
        }
        w = build_widget(doc)
        self.assertGreaterEqual(w.table.rowCount(), 4)
        self.assertIn("组合", w.lbl_banner.text())

    def test_grimme_qrrho_low_freq_correction(self):
        QApplication.instance() or QApplication([])
        # 低频模式（20 cm⁻¹）的谐振熵被自由转子截断压低 → ΔS < 0，修正后 G 略升高
        ds, n_real = compute_qrrho_delta_s(
            [{"freq": 20.0, "imaginary": False}, {"freq": 1600.0, "imaginary": False}],
            temperature_k=298.15, cutoff_cm=100.0,
        )
        self.assertEqual(n_real, 2)
        self.assertLess(ds, 0.0)
        doc = {
            "thermochemistry": [{
                "temperature_k": 298.15, "pressure_atm": 1.0,
                "electronic_energy_eh": -76.40, "enthalpy_eh": -76.37,
                "gibbs_eh": -76.39, "entropy_j_mol_k": 188.0,
            }],
            "frequencies": [{"freq": 25.0, "imaginary": False}, {"freq": 1600.0, "imaginary": False}],
        }
        w = build_widget(doc)
        self.assertFalse(w._qrrho_bar.isHidden())
        w.chk_qrrho.setChecked(True)
        labels = [w.table.item(r, 0).text() for r in range(w.table.rowCount())]
        self.assertTrue(any("qRRHO" in lbl for lbl in labels))

    def test_detailed_entry_button_and_i18n(self):
        from core import i18n
        QApplication.instance() or QApplication([])
        w = build_widget({
            "thermochemistry": [{
                "temperature_k": 298.15, "pressure_atm": 1.0,
                "point_group": "C2v", "symmetry_number": 2,
                "electronic_energy_eh": -76.40, "gibbs_eh": -76.39,
            }]
        })
        self.addCleanup(w.deleteLater)
        self.assertTrue(w.btn_detailed.isHidden())
        w.set_detailed_available(True)
        self.assertFalse(w.btn_detailed.isHidden())
        self.assertEqual(w.btn_detailed.text(), "更多信息")
        row_texts = [w.table.item(r, 1).text() for r in range(w.table.rowCount())]
        self.assertTrue(any("C2v" in t for t in row_texts))
        w.set_freq_scale(0.965)
        self.assertIn("0.9650", w.lbl_meta.text())
        opened = []
        w.detailed_thermo_requested.connect(lambda: opened.append(True))
        w.btn_detailed.click()
        self.assertEqual(opened, [True])
        try:
            i18n.set_language("en_US", persist=False)
            self.assertNotRegex(w.btn_detailed.text(), r"[\u4e00-\u9fff]")
            self.assertNotRegex(w.lbl_banner.text(), r"[\u4e00-\u9fff]")
        finally:
            i18n.set_language("zh_CN", persist=False)


if __name__ == "__main__":
    unittest.main()
