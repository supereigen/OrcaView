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
        self.assertEqual(a.table.horizontalHeaderItem(2).text(), "Shielding σ\nppm")
        self.assertEqual(a.table.horizontalHeaderItem(3).text(), "Shift δ\nppm")
        self.assertNotRegex(win.plot.xlabel, r"[\u4e00-\u9fff]")
        for spec in win.specs.values():
            self.assertNotRegex(spec["xlabel"], r"[\u4e00-\u9fff]")
            self.assertNotRegex(spec["ylabel"], r"[\u4e00-\u9fff]")
        app.processEvents()

    def test_toggle_keeps_provenance_and_explicit_zero(self):
        from core.nmr_reference import reference
        app = QApplication.instance() or QApplication([])
        data = dict(nmr=[dict(index=13,element="C",isotropic=43.908), dict(index=1,element="Xe",isotropic=7.)])
        for file_value,custom,delta in ((None,None,"138.592"),(187.,None,"143.092"),(None,190.,"146.092"),(None,0.,"-43.908")):
            panel=NmrPanel(dict(data,nmr_references={} if file_value is None else {"13C":file_value}))
            self.addCleanup(panel.close)
            panel.combo.setCurrentIndex(panel.combo.findData("C"))
            if custom is not None:
                panel.spin.setValue(custom)
            for _ in range(2):
                panel.use_ref.setChecked(False)
                self.assertEqual(panel.table.item(0,3).text(),"—")
                panel.combo.setCurrentIndex(panel.combo.findData("Xe"))
                panel.use_ref.setChecked(True)
                self.assertIsNone(reference(data["nmr"][1], panel.refs))
                panel.combo.setCurrentIndex(panel.combo.findData("C"))
                panel.use_ref.setChecked(True)
                self.assertEqual(panel.table.item(0,3).text(),delta)
                self.assertEqual("C" in panel.refs,custom is not None or file_value is not None)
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



class NmrInteractionTests(unittest.TestCase):
    def setUp(self):
        from .test_nmr_lines import protons
        self.app = QApplication.instance() or QApplication([])
        self.data = protons([5.963,5.952,.007,-.260])
        self.data["nmr"].extend([dict(index=4, element="13C", isotropic=60.),
                                 dict(index=5, element="C", isotropic=-102.5)])
        self.w = SpectrumWindow(build_specs(self.data), start="NMR")
        self.addCleanup(self.w.close)
        self.w.show()
        self.app.processEvents()

    def test_zoom_wheel_anchor_box_drag_double_click_reset_and_popout(self):
        from PySide6.QtCore import Qt, QRectF, QPointF
        from PySide6.QtTest import QTest
        w, p = self.w, self.w.plot
        hit = QPointF(p._x_to_px(5.963), p._pr().center().y())
        selected = []
        w.peakActivated.connect(lambda *args: selected.append(args))
        QTest.mouseClick(p, Qt.LeftButton, pos=hit.toPoint())
        self.assertTrue(selected)
        selected.clear()
        p._nmr_wheel(hit, .7)
        self.assertAlmostEqual(p._px_to_x(hit.x()), 5.963)
        old = p._xmin
        end = (hit + QPointF(38,0)).toPoint()
        QTest.mousePress(p, Qt.MiddleButton, pos=hit.toPoint())
        QTest.mouseMove(p, end)
        QTest.mouseRelease(p, Qt.MiddleButton, pos=end)
        self.assertGreater(p._xmin, old)
        self.assertFalse(selected)
        old_width = p._xmax-p._xmin
        start = p._pr().center().toPoint()
        QTest.mousePress(p, Qt.LeftButton, pos=start)
        QTest.mouseMove(p, end)
        QTest.mouseRelease(p, Qt.LeftButton, pos=(hit+QPointF(105,62)).toPoint())
        self.assertLess(p._xmax-p._xmin, old_width)
        self.assertFalse(selected)
        from PySide6.QtWidgets import QMenu
        QTest.mouseClick(p, Qt.RightButton, pos=start)
        menu = p.findChild(QMenu, "plotMenu")
        self.assertIsNotNone(menu)
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual((p._xmin, p._xmax), (0., 11.))
        p._nmr_wheel(hit, .7)
        QTest.mouseClick(p, Qt.RightButton, pos=QPointF(2, 2).toPoint())
        self.assertEqual((p._xmin, p._xmax), (0., 11.))
        QTest.mouseDClick(p, Qt.LeftButton, pos=start)
        self.app.processEvents()
        self.assertFalse(p._popout_windows)
        self.assertEqual(p._limits(), (0.,11.))
        for _ in range(100):
            p._nmr_wheel(hit, 1.3)
        self.assertAlmostEqual(p._xmax-p._xmin, 14.3)
        for _ in range(100):
            p._nmr_wheel(hit, .65)
        self.assertLess(p._xmax-p._xmin,1.e-10)
        self.assertGreater(p._xmax,p._xmin)
        self.assertFalse(p.grab().isNull())
        before = (p._xmin, p._xmax, p._ymin, p._ymax)
        p.set_range(1.,1.,0.,1.)
        p.set_range(float("nan"),1.,0.,1.)
        p.zoom_box(QRectF(1.,1.,.2,.3))
        self.assertEqual((p._xmin,p._xmax,p._ymin,p._ymax),before)
        p.set_range(5.98,5.94,0.,99999999.)
        self.assertAlmostEqual(p._xmax, 5.98)
        self.assertLess(p._ymax, p._nmr_max * 1.55)
        child = p.popout_window()
        self.addCleanup(child.close)
        enlarged = child.centralWidget()
        self.assertEqual(enlarged._nmr_widths,p._nmr_widths)
        QTest.mouseDClick(enlarged, Qt.LeftButton, pos=start)
        self.assertEqual((enlarged._xmin, enlarged._xmax), (0.,11.))
        self.assertAlmostEqual(p._xmax, 5.98)

    def test_reveal_outlier_and_retain_profile_and_language(self):
        from PySide6.QtCore import Qt
        from core import i18n
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        w, p = self.w, self.w.plot
        w.fwhm.setValue(1.25)
        w.shape.setCurrentIndex(w.shape.findData("gaussian"))
        self.assertEqual(p.shape, "gaussian")
        w.combo.setCurrentIndex(w.combo.findData("NMR · C", Qt.UserRole+1))
        self.assertEqual((p._xmin,p._xmax),(0.,240.))
        self.assertEqual(w.fwhm.value(), 2.)
        w.peak_table.setCurrentCell(1,0)
        self.assertLess(p._xmin, 285.)
        self.assertGreaterEqual(p._xmax, 285.)
        p.auto_range()
        w.peak_table.cellClicked.emit(1,0)
        self.assertGreaterEqual(p._xmax, 285.)
        w.nmr_field.setCurrentText("600")
        w._field_changed()
        self.assertAlmostEqual(w.nmr_observation.value(), 150.87, delta=.01)
        w.combo.setCurrentIndex(w.combo.findData("NMR", Qt.UserRole+1))
        self.assertAlmostEqual(p.fwhm, 1.25/600.)
        self.assertEqual(p.shape, "gaussian")
        self.assertEqual(w.fwhm.suffix()," Hz")
        p.set_range(5.94,5.98,0.,20.)
        for lang in ("zh_CN", "en_US"):
            i18n.set_language(lang, persist=False)
            self.app.processEvents()
            self.assertEqual((p._xmin,p._xmax),(5.94,5.98))
            if lang == "en_US":
                for text in (w.nmr_label.text(),w._hint.text(),w.nmr_details.text(),
                             w.nmr_mode.currentText(),w.fwhm_label.text()):
                    self.assertNotRegex(text,r"[\u4e00-\u9fff]")
        w.resize(650,660)
        self.app.processEvents()
        self.assertGreaterEqual(w.nmr_mode.width(), w.nmr_mode.fontMetrics().horizontalAdvance(
            w.nmr_mode.currentText())+28)

    def test_manual_groups_and_background_exact(self):
        from .nmr_groups import GroupsDialog
        from .test_nmr_lines import protons
        from PySide6.QtTest import QTest
        data = protons([1., 1.01])
        data["nmr_2d"] = [dict(atom_a=0, atom_b=1, j_hz=7.)]
        w = SpectrumWindow(build_specs(data), start="NMR")
        self.addCleanup(w.close)
        w.show()
        dialog = GroupsDialog(w, w._nmr_current())
        self.addCleanup(dialog.close)
        for i in (0,1):
            dialog.atoms.item(i).setSelected(True)
        dialog._group()
        self.assertEqual(dialog.changes, [("chemical",(0,1))])
        dialog._undo()
        self.assertFalse(dialog.changes)
        w.nmr_mode.setCurrentIndex(w.nmr_mode.findData("coupled"))
        for _ in range(200):
            if w._nmr_pending is None:
                break
            QTest.qWait(10)
        self.assertFalse(w._nmr_pending)
        self.assertEqual(len(w.plot.peaks),4)
        self.assertTrue(all(pid == (0,1) for pid in w._ids()))
        emitted = []
        w.peakActivated.connect(lambda name, ids: emitted.append(ids))
        w.plot.select_peak(1, emit=True)
        self.assertEqual(emitted, [(0,1)])
        with patch("modules.spectrum_viewer.nmr_spin.solve", side_effect=AssertionError("redundant")):
            w.fwhm.setValue(.4)
            w.plot.set_range(.97,1.03,0.,15.)
            w.plot._display_curve()
        self.assertEqual(w._nmr_current()["options"]["mode"], "coupled")
