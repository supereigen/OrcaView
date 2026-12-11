# -*- coding: utf-8 -*-
from __future__ import annotations
import unittest
from PySide6.QtWidgets import QApplication
from . import build_widget


class MDViewerTests(unittest.TestCase):
    def test_md_widget(self):
        QApplication.instance() or QApplication([])
        doc = {
            "md_steps": [
                {"step": 1, "time_fs": 0.5, "e_tot_eh": -76.4167, "e_pot_eh": -76.4321, "e_kin_eh": 0.0154, "temperature_k": 298.5},
                {"step": 2, "time_fs": 1.0, "e_tot_eh": -76.4163, "e_pot_eh": -76.4319, "e_kin_eh": 0.0156, "temperature_k": 301.1},
            ],
            "frames": [{}, {}],
        }
        w = build_widget(doc)
        self.assertIn("2 步", w.lbl_info.text())


if __name__ == "__main__":
    unittest.main()
