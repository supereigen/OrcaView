"""Identity, physical evidence, presentation and export of IR bands."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from core import i18n
from . import build_specs
from .assignment import analyze
from .window import SpectrumWindow


def water():
    return {
        "geometry": [{"symbol": symbol, "x": x, "y": y, "z": 0.}
                     for symbol,x,y in (("O",0.,0.), ("H",.96,0.), ("H",0.,.96))],
        "frequencies": [
            {"mode": 6, "freq": 1610., "intensity": 42.},
            {"mode": 7, "freq": 3650., "intensity": 7.},
            {"mode": 8, "freq": 3850., "intensity": 106.},
            {"mode": 12, "freq": 50., "intensity": .3},
        ],
        # Deliberately out of order. Missing displacement for the last row.
        "normal_modes": [
            {"mode": 8, "vectors": [[0,0,0],[1,0,0],[0,-1,0]]},
            {"mode": 6, "vectors": [[0,0,0],[0,1,0],[1,0,0]]},
            {"mode": 7, "vectors": [[0,0,0],[1,0,0],[0,1,0]]},
        ],
        "raman": [{"mode": 7, "freq": 3650., "activity": 14.}],
    }


def match(data):
    return analyze(data["geometry"], data["normal_modes"], data["frequencies"])


class AssignmentTests(unittest.TestCase):
    def test_projection_is_invariant_to_orientation_sign_and_normalization(self):
        data = water()
        first = match(data)
        self.assertEqual([a.notation if a else "?" for a in first],
                         ["δ(H–O–H)", "νₛ(O–H)", "νₐₛ(O–H)", "?"])
        for atom in data["geometry"]:
            atom["x"],atom["y"],atom["z"] = atom["y"]+12.,3.,atom["x"]-8.
        for row in data["normal_modes"]:
            row["vectors"] = -2.3*np.asarray(row["vectors"])[:,[1,2,0]]
        for a,b in zip(first[:3],match(data)[:3]):
            self.assertEqual(a.notation,b.notation)
            self.assertAlmostEqual(a.quality,b.quality)
        self.assertEqual(first[2].confidence(900),0)
        self.assertGreaterEqual(first[2].confidence(3750),80)

    def test_translation_rotation_missing_or_non_unique_evidence(self):
        for vector in ([[1,1,1]]*3, [[0,0,0],[0,1,0],[-1,0,0]],
                       [[0,0,0]]*3, [[float("nan")]*3]*3, [[1,2,3]]):
            data = water()
            data["normal_modes"][0]["vectors"] = vector
            self.assertIsNone(match(data)[2])
        for patch_ in ({"freq": 1400.}, {"imaginary": True}):
            data = water()
            data["normal_modes"][0].update(patch_)
            self.assertIsNone(match(data)[2])
        data = water()
        data["normal_modes"].append(data["normal_modes"][0])
        self.assertIsNone(match(data)[2])
        data = water()
        data["frequencies"][0]["intensity"] = 0.
        self.assertIsNone(match(data)[0])
        data["geometry"] = []
        self.assertFalse(any(match(data)))

    def test_linear_bend_and_antisymmetric_stretch(self):
        modes = [{"mode": 5, "vectors": [[0,1,0],[0,-1,0],[0,1,0]]},
                 {"mode": 8, "vectors": [[1,0,0],[-1,0,0],[1,0,0]]}]
        rows = [{"mode": 5, "freq": 660., "intensity": 40.},
                {"mode": 8, "freq": 2340., "intensity": 400.}]
        for axis in ("x","z"):
            geom = [dict(symbol=s, x=x, y=0., z=0.) for s,x in (("O",-1.16),("C",0.),("O",1.16))]
            if axis=="z":
                for a in geom:
                    a["x"],a["z"] = a["z"],a["x"]
                for row in modes:
                    row["vectors"] = np.asarray(row["vectors"])[:,[2,1,0]]
            results = analyze(geom,modes,rows)
            self.assertEqual([e.notation for e in results], ["δ(O=C=O)", "νₐₛ(O=C=O)"])
            self.assertTrue(all(e.confidence(r["freq"]) >= 80 for e,r in zip(results,rows)))

    def test_planar_ch_out_of_plane_uses_the_moving_heavy_atom_plane(self):
        # Local environment of an aromatic CH. Rotation must cancel even
        # though the hydrogen has a displacement perpendicular to the plane.
        xyz = np.array([[0.,0.,0.], [1.08,0.,0.], [-.7,1.21,0.], [-.7,-1.21,0.]])
        atoms = [dict(symbol=s,x=r[0],y=r[1],z=r[2]) for s,r in zip("CHCC",xyz)]
        rows = [dict(mode=8, freq=670., intensity=34.)]
        rotation = np.cross([0.,1.,0.],xyz)
        modes = [dict(mode=8,vectors=rotation.copy())]
        self.assertIsNone(analyze(atoms,modes,rows)[0])
        modes[0]["vectors"] = np.zeros_like(xyz)
        modes[0]["vectors"][1,2] = 1.
        mark = analyze(atoms,modes,rows)[0]
        self.assertEqual(mark.notation, "γ(C–H)")
        self.assertGreaterEqual(mark.confidence(670.),80)
        self.assertEqual(mark.confidence(3200.),0)

    def test_unsupported_motion_and_a_frequency_match_alone_are_not_assignments(self):
        for symbol in ("Xe","Fe","?"):
            row = [dict(mode=9, freq=1700., intensity=22.)]
            atoms = [dict(symbol=s,x=x,y=0.,z=0.) for s,x in (("O",0.),(symbol,1.2))]
            modes = [dict(mode=9,vectors=[[1.,0.,0.],[-.8,0.,0.]])]
            self.assertIsNone(analyze(atoms,modes,row)[0])

    def test_strong_nitrile_requires_both_motion_and_frequency(self):
        geom = [dict(symbol=s, x=x, y=0., z=0.) for s,x in (("N",-1.16),("C",0.),("C",1.46))]
        freq = [{"mode": 9,"freq": 2230.,"intensity": 4.}]
        normal = [{"mode": 9,"vectors": [[-.58,0,0],[.8,0,0],[-.1,0,0]]}]
        r = analyze(geom,normal,freq)[0]
        self.assertEqual(r.notation, "ν(C≡N)")
        self.assertGreaterEqual(r.confidence(2230.),80)
        self.assertLess(r.confidence(2230.),99)
        self.assertEqual(r.confidence(300.),0)
        normal[0]["vectors"] = [[0,.2,0],[0,-.3,0],[0,.2,0]]
        self.assertIsNone(analyze(geom,normal,freq)[0])


class SpectrumInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        self.win = SpectrumWindow(build_specs(water()))
        self.addCleanup(self.win.close)
        self.win.show()
        self.app.processEvents()
        self.table = self.win.peak_table
        self.plot = self.win.plot

    def click_header(self, column):
        h = self.table.horizontalHeader()
        pt = QPoint(h.sectionViewportPosition(column) + h.sectionSize(column)//2, h.height()//2)
        QTest.mouseClick(h.viewport(), Qt.LeftButton, pos=pt)
        self.app.processEvents()

    def test_table_and_plot_sort_by_value_preserve_mode_id_and_scale(self):
        w, table = self.win, self.table
        self.assertEqual(self.plot.y_mode,"transmittance")
        self.assertTrue(self.plot.invert_x)
        self.assertEqual(table.columnCount(),4)
        self.assertEqual(table.horizontalHeaderItem(0).text(), "模式")
        self.assertEqual(table.item(0,0).text(), "6")
        self.assertEqual(table.item(3,3).text(), "?")
        self.assertIn("δ(",table.item(0,3).text())
        self.assertEqual(table.values.rows,[0,1,2,3])
        calls = []
        w.peakActivated.connect(lambda name,num:calls.append((name,num)))
        self.click_header(2)
        self.assertEqual(table.values.rows,[2,0,1,3])
        table.selectRow(0)
        self.assertEqual(self.plot.selected,2)
        self.assertEqual(calls,[("IR",8)])
        self.click_header(2)
        self.assertEqual(table.values.rows,[3,1,0,2])
        self.assertEqual(table.currentRow(),3)
        self.assertEqual(calls,[("IR",8)])
        self.click_header(0)
        self.assertEqual([table.item(i,0).text() for i in range(4)],["12","8","7","6"])
        self.plot.select_peak(0,emit=True)
        self.assertEqual(table.currentRow(),3)
        self.assertEqual(calls[-1],("IR",6))
        self.click_header(1)
        self.assertEqual(table.values.rows,[2,1,0,3])
        w.set_frequency_scale(.97)
        self.assertEqual(table.item(0,1).text(),"3734.5")
        self.assertEqual(table.item(table.currentRow(),0).text(),"6")
        self.assertEqual(self.plot.selected,0)
        w.highlight_peak_id(7)
        self.assertEqual(table.currentRow(),1)
        self.assertEqual(len(calls),2)
        self.click_header(3)
        self.assertEqual(table.item(3,3).text(),"?")
        self.click_header(3)
        self.assertEqual(table.item(3,3).text(),"?")

    def test_only_user_activation_of_an_absent_spectrum_offers_input(self):
        from PySide6.QtWidgets import QMessageBox

        window, combo = self.win, self.win.combo
        selected = []
        window.calcInputRequested.connect(selected.append)
        original = combo.currentIndex()
        missing = combo.findData("UV-Vis", Qt.UserRole + 1)
        self.assertGreaterEqual(missing, 0)
        with patch.object(QMessageBox, "exec", return_value=0) as prompt:
            combo.setCurrentIndex(missing)
            self.app.processEvents()
            self.assertEqual(combo.currentIndex(), original)
            combo.activated.emit(original)
            prompt.assert_not_called()
            combo.showPopup()
            self.app.processEvents()
            view = combo.view()
            index = combo.model().index(missing, 0)
            view.scrollTo(index)
            with patch.object(QMessageBox, "clickedButton", lambda dlg: next(
                b for b in dlg.buttons() if dlg.buttonRole(b) == QMessageBox.ActionRole
            )):
                QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualRect(index).center())
            self.app.processEvents()
            prompt.assert_called_once()
        self.assertEqual(selected, ["spec:uvvis"])
        self.assertEqual(combo.currentIndex(), original)

    def test_labels_threshold_popup_and_peak_export(self):
        w, p = self.win, self.plot
        p.grab()
        self.assertEqual({m.text for m in p._drawn_labels},{"1610.0","3650.0","3850.0"})
        for i,mark in enumerate(p._drawn_labels):
            self.assertTrue(p._pr().contains(mark.rect))
            self.assertFalse(any(mark.rect.intersects(m.rect) for m in p._drawn_labels[:i]))
        window = p.popout_window()
        self.addCleanup(window.close)
        clone = window.centralWidget()
        self.assertTrue(clone.invert_x)
        self.assertEqual(clone.assignment_mask,p.assignment_mask)
        self.click_header(2)
        w.highlight_peak_id(8)
        w.peak_list.threshold.setValue(100)
        self.assertFalse(any(clone.assignment_mask))
        self.assertEqual(self.table.item(0,3).text(),"?")
        self.assertEqual(p.selected,2)
        p.grab()
        self.assertEqual({m.index for m in p._drawn_labels},{0,2})
        w.peak_list.threshold.setValue(75)
        w.peak_list.mark.click()
        p.grab()
        self.assertEqual(p._drawn_labels,[])
        self.assertFalse(clone.label_assigned)
        w.peak_list.mark.click()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = folder/"bands.csv"
        with patch.object(QFileDialog,"getSaveFileName",return_value=(str(target),"")):
            w._export_assignments()
        with target.open(encoding="utf-8-sig",newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1][0],"8")
        self.assertIn("ν",rows[1][3])
        self.assertEqual(rows[-1][3],"?")

    def test_switch_spectra_does_not_leak_ir_format(self):
        w = self.win
        w.peak_list.threshold.setValue(85)
        self.click_header(2)
        w.combo.setCurrentIndex(w.combo.findData("Raman", role=Qt.UserRole+1))
        self.assertIsNone(w.plot.assignment_mask)
        self.assertEqual(w.plot.y_mode,"absorbance")
        self.assertEqual(self.table.columnCount(),3)
        self.assertFalse(w.peak_list.options.isVisible())
        self.assertEqual(self.table.item(0,2).text(),"模式 7")
        w.combo.setCurrentIndex(0)
        self.assertEqual(self.table.columnCount(),4)
        self.assertEqual(self.table.values.rows,[2,0,1,3])
        self.assertEqual(w.peak_list.threshold.value(),85)
        self.assertEqual(w.plot.y_mode,"transmittance")
        w.ir_mode.setCurrentIndex(w.ir_mode.findData("absorbance"))
        w.highlight_peak_id(8)
        i18n.set_language("en_US",persist=False)
        self.app.processEvents()
        self.assertEqual(w.plot.y_mode,"absorbance")
        self.assertEqual(self.table.horizontalHeaderItem(0).text(),"Mode")
        self.assertEqual(self.table.item(self.table.currentRow(),0).text(),"8")
        self.assertIn("Assigned",w.peak_list.summary.text())
        self.assertNotRegex(self.table.item(1,3).toolTip(),r"[\u4e00-\u9fff]")

    def test_pending_analysis_cancels_cleanly_without_changing_a_new_window(self):
        data=water()
        data["geometry"] += [dict(symbol="He", x=i*5.,y=10.,z=0.) for i in range(50)]
        with patch("modules.spectrum_viewer.peak_list.run_in_background") as run:
            w=SpectrumWindow(build_specs(data))
            self.assertEqual(run.call_count,1)
            self.assertTrue(w.peak_list._pending)
            token = run.call_args.kwargs["token"]
            ready = run.call_args.kwargs["on_done"]
            w.close()
            self.assertTrue(token.cancelled())
            ready(match(water()),None)
            self.assertFalse(any(w.plot.assignment_mask))
