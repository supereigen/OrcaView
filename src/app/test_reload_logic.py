"""Unit tests for document reload helpers (job-monitor sync / external change detection)."""
from __future__ import annotations

import os
import tempfile
import unittest

from core import sniff
from app.main import MainWindow


class ReloadHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _write(self, name, text):
        p = os.path.join(self.tmp.name, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def test_precheck_rejects_truncated_outputs(self):
        out = self._write("a.out", "Program Version 6.0.1\n... still running ...\n")
        self.assertFalse(MainWindow._reload_precheck(MainWindow, out, sniff.KIND_ORCA_OUT))
        with open(out, "a", encoding="utf-8") as fh:
            fh.write("CARTESIAN COORDINATES (ANGSTROEM)\n  O 0 0 0\n")
        self.assertTrue(MainWindow._reload_precheck(MainWindow, out, sniff.KIND_ORCA_OUT))

    def test_precheck_xyz_requires_all_atom_lines(self):
        bad = self._write("b.xyz", "3\nwater\nO 0 0 0\nH 0 0 1\n")
        good = self._write("c.xyz", "3\nwater\nO 0 0 0\nH 0 0 1\nH 0 1 0\n")
        self.assertFalse(MainWindow._reload_precheck(MainWindow, bad, sniff.KIND_STRUCTURE_XYZ))
        self.assertTrue(MainWindow._reload_precheck(MainWindow, good, sniff.KIND_STRUCTURE_XYZ))

    def test_file_contains_across_chunk_boundary(self):
        p = self._write("d.molden", "x" * 10 + "[Atoms] Angs\n")
        self.assertTrue(MainWindow._file_contains(p, (b"[atoms]",), chunk=12))
        self.assertFalse(MainWindow._file_contains(p, (b"[GTO]",), chunk=12))

    def test_same_file_key_ignores_case(self):
        p = self._write("Job.out", "x")
        self.assertEqual(MainWindow._same_file_key(p), MainWindow._same_file_key(p.upper()))

    def test_direct_ctrl_v_paste_main_window_new_tab_and_focus_guard(self):
        from unittest import mock
        from PySide6.QtCore import QMimeData
        from PySide6.QtWidgets import QApplication, QLineEdit

        _app = QApplication.instance() or QApplication([])
        md = QMimeData()
        md.setText("c1ccccc1")
        fake_cb = mock.Mock()
        fake_cb.mimeData.return_value = md

        le = QLineEdit()
        le.paste = mock.Mock()

        # Minimal MainWindow-like harness testing _paste_from_clipboard directly without Win32 OpenClipboard races
        dummy = MainWindow.__new__(MainWindow)
        dummy._editing = False
        dummy._editor_vc = None
        dummy.lbl_status = mock.Mock()
        dummy._open_pasted_structure = mock.Mock()

        with mock.patch.object(QApplication, "clipboard", return_value=fake_cb):
            with mock.patch.object(QApplication, "activeModalWidget", return_value=None):
                with mock.patch.object(QApplication, "focusWidget", return_value=le):
                    MainWindow._paste_from_clipboard(dummy)
                dummy._open_pasted_structure.assert_not_called()
                le.paste.assert_called_once()

                with mock.patch.object(QApplication, "focusWidget", return_value=None):
                    MainWindow._paste_from_clipboard(dummy)
                dummy._open_pasted_structure.assert_called_once_with("smiles", "c1ccccc1")
        le.close()


if __name__ == "__main__":
    unittest.main()
