# -*- coding: utf-8 -*-
"""file_output 单元测试：验证图像/矢量PDF/CSV/TXT/INP/XYZ/JSON 与中文路径。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QLabel

import file_output


def _ensure_app():
    return QApplication.instance() or QApplication([])


class FileOutputTests(unittest.TestCase):
    def test_inp_xyz_table_json_chinese_path(self):
        with tempfile.TemporaryDirectory() as td:
            sub = Path(td) / "中文目录"
            r_inp = file_output.export_inp(sub / "测试水分子.inp", "! B3LYP def2-SVP\n* xyz 0 1\nO 0 0 0\n*\n")
            self.assertTrue(r_inp.ok)
            self.assertGreater(r_inp.bytes_written, 10)
            self.assertIn("B3LYP", Path(r_inp.path).read_text(encoding="utf-8"))

            r_xyz = file_output.export_xyz(sub / "水.xyz", ["O", "H"], [[0, 0, 0], [0, 0, 0.96]], comment="test")
            self.assertTrue(r_xyz.ok)
            self.assertIn("O", Path(r_xyz.path).read_text(encoding="utf-8"))

            r_csv = file_output.export_table(sub / "光谱.csv", ["x", "y"], [[1000, 12.5], [1500, 3.2]])
            self.assertTrue(r_csv.ok)
            r_txt = file_output.export_table(sub / "光谱.txt", ["x", "y"], [[1000, 12.5]], fmt="txt")
            self.assertTrue(r_txt.ok)
            self.assertIn("\t", Path(r_txt.path).read_text(encoding="utf-8"))

            r_json = file_output.export_json(sub / "合同.json", {"schema_version": 2, "分子": "H2O"})
            self.assertTrue(r_json.ok)
            self.assertIn("H2O", Path(r_json.path).read_text(encoding="utf-8"))

    def test_auto_increment(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fig.txt"
            r1 = file_output.export_text(p, "a", auto_increment=True, overwrite=False)
            r2 = file_output.export_text(p, "b", auto_increment=True, overwrite=False)
            self.assertNotEqual(r1.path, r2.path)
            self.assertTrue(r2.path.endswith("fig_2.txt"))

    def test_image_formats_and_pdf_vector(self):
        _ensure_app()
        img = QImage(64, 48, QImage.Format_ARGB32)
        img.fill(QColor("#2563EB"))
        with tempfile.TemporaryDirectory() as td:
            for ext in ("png", "jpg", "bmp", "tiff"):
                res = file_output.export_image(Path(td) / f"out.{ext}", img, fmt=ext, overwrite=True)
                self.assertTrue(res.ok, f"{ext} failed: {res.message}")
                self.assertGreater(res.bytes_written, 0)
            # 别名 tmp -> bmp
            res_tmp = file_output.export_image(Path(td) / "alias.bmp", img, fmt="tmp", overwrite=True)
            self.assertTrue(res_tmp.ok)
            self.assertEqual(res_tmp.fmt, "bmp")

            # Qt widget -> 真矢量 PDF
            lbl = QLabel("ORCA View Spectrum")
            lbl.resize(300, 180)
            res_pdf = file_output.export_vector(Path(td) / "spec.pdf", lbl, fmt="pdf", overwrite=True)
            self.assertTrue(res_pdf.ok, res_pdf.message)
            self.assertTrue(Path(res_pdf.path).read_bytes().startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
