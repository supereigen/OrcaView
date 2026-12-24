import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QFileDialog
from display.nmr_panel import NmrPanel
from . import build_specs
from .window import SpectrumWindow


def sample():
    return {
        "nmr": [
            dict(index=0, element="H", isotropic=28.0),
            dict(index=1, element="C", isotropic=100.0),
            dict(index=2, element="Xe", isotropic=77.2),
        ],
        "nmr_2d": [
            dict(atom_a=0, atom_b=1, element_a="H", element_b="C", j_hz=-3.81),
            dict(atom_i=2, atom_j=1, j_hz=0.0),
        ],
    }


class NmrSpectraTests(unittest.TestCase):
    def test_no_false_shifts_and_zero_intensity(self):
        specs = build_specs(sample())
        self.assertEqual(specs["NMR · Xe"]["coordinate"], "σ")
        self.assertEqual(specs["NMR · Xe"]["peaks"][0], (77.2, 1.0))
        points = [p for s in specs.values() for p in s.get("cross_peaks", ())]
        self.assertEqual(len(points), 2)
        self.assertEqual(sorted(p["intensity"] for p in points), [0.0, 3.81])
        self.assertEqual(min(p["j_hz"] for p in points), -3.81)
        self.assertEqual(build_specs({"nmr_2d": [{"atom_a": 7, "atom_b": 8, "j_hz": 2.0}]}), {})

    def test_document_references_and_independent_display_coordinates(self):
        app = QApplication.instance() or QApplication([])
        data = sample()
        a, b = NmrPanel(data), NmrPanel(sample())
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        win = SpectrumWindow(build_specs(data), start="NMR")
        self.addCleanup(win.close)
        a.referenceEdited.connect(lambda: win.update_nmr(data, a.refs))
        a.combo.setCurrentIndex(a.combo.findData("H"))
        a.spin.setValue(35)
        self.assertEqual(a.table.item(0, 3).text(), "7.00")
        self.assertEqual(b.table.item(0, 3).text(), "3.80")
        self.assertEqual(win.plot.peaks[0][0], 7.0)
        a.use_ref.setChecked(False)
        self.assertIn("σ", win.plot.xlabel)
        self.assertEqual(win.plot.peaks[0][0], 28.0)
        a.combo.setCurrentIndex(a.combo.findData("Xe"))
        self.assertFalse(a.use_ref.isChecked())
        self.assertEqual(a.table.item(0, 3).text(), "—")
        a.use_ref.setChecked(True)
        a.spin.setValue(80.0)
        self.assertEqual(a.table.item(0, 3).text(), "2.80")
        from core import i18n

        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        self.assertNotRegex(win.plot.xlabel, r"[\u4e00-\u9fff]")
        for spec in win.specs.values():
            self.assertNotRegex(spec["xlabel"], r"[\u4e00-\u9fff]")
            self.assertNotRegex(spec["ylabel"], r"[\u4e00-\u9fff]")
        app.processEvents()

    def test_horizontal_f2_vertical_f1_and_signed_j_export(self):
        app = QApplication.instance() or QApplication([])
        data = {
            "nmr_2d": [
                dict(f1_ppm=132.0, f2_ppm=6.1, j_hz=-15.0),
                dict(f1_ppm=10.0, f2_ppm=11.0, j_hz=0.0),
            ]
        }
        w = SpectrumWindow(build_specs(data), start="2D NMR")
        self.addCleanup(w.close)
        self.assertEqual(len(w.plot_2d.cross_peaks), 1)
        self.assertTrue(w.plot_2d._xmin < 6.1 < w.plot_2d._xmax)
        self.assertTrue(w.plot_2d._ymin < 132.0 < w.plot_2d._ymax)
        with (
            patch.object(QFileDialog, "getSaveFileName", return_value=("result.csv", "")),
            patch("file_output.export_table") as write,
        ):
            w._export_data()
            self.assertEqual(write.call_args.args[2][0][:3], [6.1, 132.0, -15.0])
            self.assertEqual(write.call_args.args[2][1][2], 0.0)
        app.processEvents()
