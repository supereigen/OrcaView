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


if __name__ == "__main__":
    unittest.main()
