# -*- coding: utf-8 -*-
from __future__ import annotations
import unittest
from PySide6.QtWidgets import QApplication
from . import build_widget, summarize_resources


class ComputeDetailsTests(unittest.TestCase):
    def test_summarize_and_widget(self):
        QApplication.instance() or QApplication([])
        doc = {
            "orca_version": "6.1.1", "nprocs": 16, "maxcore_mb": 2000.0,
            "memory_modules": [{"module": "SCF", "mb": 420.5}, {"module": "FREQ", "mb": 980.0}],
            "timings": [{"module": "SCF", "seconds": 12.4}], "total_seconds": 30.5,
        }
        s = summarize_resources(doc)
        self.assertEqual(s["nprocs"], 16)
        self.assertAlmostEqual(s["peak_memory_mb"], 980.0)
        w = build_widget(doc)
        self.assertEqual(w.tbl.rowCount(), 3)

    def test_english_live_switch(self):
        QApplication.instance() or QApplication([])
        from PySide6.QtWidgets import QLabel, QTableWidget
        from core import i18n
        doc = {
            "orca_version": "6.1.1", "nprocs": 8, "maxcore_mb": 2000.0, "terminated_normally": True,
            "memory_modules": [{"module": "SCF", "mb": 420.5}],
            "timings": [{"module": "SCF iterations", "seconds": 12.4}],
            "detailed_timings": [{"module": "Fock matrix formation", "seconds": 4.2}],
            "total_seconds": 75.3,
        }
        w = build_widget(doc)
        self.addCleanup(w.close)
        try:
            i18n.set_language("en_US", persist=False)
            texts = [lbl.text() for lbl in w.findChildren(QLabel) if lbl.text()]
            for tbl in w.findChildren(QTableWidget):
                for c in range(tbl.columnCount()):
                    if tbl.horizontalHeaderItem(c):
                        texts.append(tbl.horizontalHeaderItem(c).text())
                for r in range(tbl.rowCount()):
                    for c in range(tbl.columnCount()):
                        if tbl.item(r, c):
                            texts.append(tbl.item(r, c).text())
            for t in texts:
                self.assertNotRegex(t, r"[\u4e00-\u9fff]")
        finally:
            i18n.set_language("zh_CN", persist=False)


if __name__ == "__main__":
    unittest.main()
