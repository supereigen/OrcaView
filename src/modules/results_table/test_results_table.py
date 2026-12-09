# -*- coding: utf-8 -*-
"""results_table 模块单元测试（汇总、排序、双击信号、导出与双语切换）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core import i18n
from modules.results_table.window import ResultsTable, summarize


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class ResultsTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def tearDown(self):
        i18n.set_language("zh_CN", persist=False)

    def test_summarize_variants(self):
        err_row = summarize("bad.out", None, "parse error")
        self.assertEqual(err_row[0], "bad.out")
        self.assertEqual(err_row[-1], "parse error")
        self.assertIsNone(err_row[2])

        opt_freq = summarize(
            "optf.out",
            {
                "task": "freq",
                "is_opt": True,
                "converged": True,
                "terminated_normally": True,
                "final_energy": -76.4215,
                "frequencies": [
                    {"mode": 6, "freq": -50.0, "imaginary": True},
                    {"mode": 7, "freq": 1595.0, "imaginary": False},
                ],
                "thermochemistry": [
                    {
                        "zpe_eh": 0.021,
                        "enthalpy_eh": -76.396,
                        "entropy_j_mol_k": 188.8,
                        "gibbs_eh": -76.418,
                        "temperature_k": 298.15,
                    }
                ],
            },
            None,
        )
        self.assertEqual(opt_freq[1], "Opt Freq")
        self.assertAlmostEqual(opt_freq[2], -76.4215)
        self.assertEqual(opt_freq[8], 1)
        self.assertEqual(opt_freq[9], "已收敛")

        tddft = summarize(
            "uv.out",
            {
                "uvvis": [{"energy_ev": 4.2, "fosc": 0.12}],
                "terminated_normally": True,
                "converged": False,
                "final_energy": -100.0,
            },
            None,
        )
        self.assertEqual(tddft[1], "TD-DFT")
        self.assertEqual(tddft[9], "正常结束")

        abn = summarize("abn.out", {"terminated_normally": False}, None)
        self.assertEqual(abn[9], "未正常结束")

    def test_table_populate_sort_open_and_export(self):
        dlg = ResultsTable()
        self.addCleanup(dlg.close)

        dlg.set_loading(2)
        self.assertFalse(dlg.add_button.isEnabled())
        self.assertIn("2", dlg.status.text())

        dlg.add_results([
            (
                "/tmp/b.out",
                {
                    "task": "sp",
                    "terminated_normally": True,
                    "converged": True,
                    "final_energy": -10.5,
                    "thermochemistry": [{"temperature_k": 298.15}],
                },
                None,
            ),
            (
                "/tmp/a.out",
                {
                    "task": "sp",
                    "terminated_normally": True,
                    "converged": True,
                    "final_energy": -200.25,
                    "thermochemistry": [{"temperature_k": 310.0}],
                },
                None,
            ),
        ])
        self.assertEqual(dlg.table.rowCount(), 2)
        self.assertTrue(dlg.add_button.isEnabled())
        self.assertTrue(dlg.export_button.isEnabled())

        # Numeric sort ascending by electronic energy: -200.25 before -10.5
        dlg.table.sortItems(2, Qt.AscendingOrder)
        self.assertEqual(dlg.table.item(0, 0).text(), "a.out")
        self.assertEqual(dlg.table.item(1, 0).text(), "b.out")

        opened = []
        dlg.fileOpened.connect(opened.append)
        dlg._open_row(0, 0)
        self.assertEqual(opened, ["/tmp/a.out"])

        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "summary.csv"
            with patch(
                "modules.results_table.window.QFileDialog.getSaveFileName",
                return_value=(str(csv_path), "CSV (*.csv)"),
            ):
                dlg._export()
            self.assertTrue(csv_path.exists())
            text = csv_path.read_text(encoding="utf-8")
            self.assertIn("-200.25", text)
            self.assertIn("-10.5", text)

            txt_path = Path(td) / "summary.txt"
            with patch(
                "modules.results_table.window.QFileDialog.getSaveFileName",
                return_value=(str(txt_path), "TXT (*.txt)"),
            ):
                dlg._export()
            self.assertTrue(txt_path.exists())
            self.assertIn("\t", txt_path.read_text(encoding="utf-8"))

    def test_live_english_switch(self):
        dlg = ResultsTable()
        self.addCleanup(dlg.close)
        dlg.add_results([
            (
                "/tmp/job.out",
                {"task": "sp", "terminated_normally": True, "converged": True, "final_energy": -76.4},
                None,
            )
        ])
        i18n.set_language("en_US", persist=False)
        self.assertEqual(dlg.windowTitle(), "Results Summary")
        self.assertEqual(dlg.add_button.text(), "Add Output Files…")
        self.assertEqual(dlg.table.horizontalHeaderItem(0).text(), "File")
        self.assertEqual(dlg.table.item(0, 9).text(), "Converged")
        self.assertNotRegex(dlg.status.text(), r"[\u4e00-\u9fff]")


if __name__ == "__main__":
    unittest.main()
