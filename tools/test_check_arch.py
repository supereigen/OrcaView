"""Regression tests for package-relative imports and layer boundaries."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_arch


class ArchitectureTests(unittest.TestCase):
    def test_relative_imports_and_aliases(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src"
            mod = src / "modules" / "structure_editor"
            mod.mkdir(parents=True)
            (mod / "example.py").write_text(
                "from . import model\nfrom ..structure_editor import viewer\n"
                "from .. import job_runner as j\nfrom modules import orbital_viewer\n"
                "from ..batch_processor import something\n"
                "from parsing import structure_formats\nfrom parsing.orca_out import parse\n"
                "from app import main\n", encoding="utf-8")
            with patch.object(check_arch, "SRC_ROOT", src):
                bad, scanned = check_arch.violations()
            self.assertEqual(scanned, 1)
            self.assertEqual(len(bad), 5)
            for forbidden in ("job_runner", "orbital_viewer", "batch_processor", "orca_out", "app"):
                self.assertIn(forbidden, "\n".join(bad))
