# -*- coding: utf-8 -*-
from __future__ import annotations
import tempfile
import unittest
from pathlib import Path
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
from . import export_molecule_view


class ImageExportTests(unittest.TestCase):
    def test_export_png(self):
        QApplication.instance() or QApplication([])
        img = QImage(32, 32, QImage.Format_ARGB32)
        img.fill(QColor("#FFFFFF"))
        with tempfile.TemporaryDirectory() as td:
            res = export_molecule_view(Path(td) / "mol.png", img, fmt="png")
            self.assertTrue(res.ok)
            self.assertGreater(res.bytes_written, 0)


if __name__ == "__main__":
    unittest.main()
