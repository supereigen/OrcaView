# -*- coding: utf-8 -*-
from __future__ import annotations
import unittest
from unittest import mock

from . import OrcaProcess, ProcessManagerDialog, list_orca_processes


class ProcessManagerTests(unittest.TestCase):
    def test_list_returns_list(self):
        procs = list_orca_processes()
        self.assertIsInstance(procs, list)

    def test_disk_read_write_rates_separated_in_dialog(self):
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        sample_1 = [
            OrcaProcess(
                pid=4321, name="orca.exe", threads=8, memory_mb=512.0, cpu_seconds=10.0,
                disk_read_bytes=10 * 1024 * 1024, disk_write_bytes=4 * 1024 * 1024,
            )
        ]
        sample_2 = [
            OrcaProcess(
                pid=4321, name="orca.exe", threads=8, memory_mb=520.0, cpu_seconds=14.0,
                disk_read_bytes=30 * 1024 * 1024, disk_write_bytes=12 * 1024 * 1024,
            )
        ]
        with mock.patch("modules.process_manager.list_orca_processes", side_effect=[sample_1, sample_2]):
            with mock.patch("time.monotonic", side_effect=[100.0, 102.0]):
                dlg = ProcessManagerDialog(refresh_ms=60000)
                self.addCleanup(dlg.close)
                dlg.refresh()
                self.assertEqual(dlg.table.columnCount(), 12)
                self.assertAlmostEqual(float(dlg.table.item(0, 5).text()), 10.0, places=1)
                self.assertAlmostEqual(float(dlg.table.item(0, 6).text()), 4.0, places=1)
                self.assertAlmostEqual(float(dlg.table.item(0, 7).text()), 30.0, places=1)
                self.assertAlmostEqual(float(dlg.table.item(0, 8).text()), 12.0, places=1)
                self.assertEqual(len(dlg.disk_chart._t), 2)
                self.assertAlmostEqual(dlg.disk_chart._r_tot[-1], 30.0, places=1)
                self.assertAlmostEqual(dlg.disk_chart._w_tot[-1], 12.0, places=1)
                self.assertIn("读速", dlg.lbl_stat.text())
                self.assertIn("累计读", dlg.lbl_stat.text())
                self.assertIn("累计写", dlg.lbl_stat.text())


if __name__ == "__main__":
    unittest.main()
