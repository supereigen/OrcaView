"""Cross-module spectrum regressions using in-memory records and isolated files."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch, Mock, MagicMock

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from app.test_science_layouts import untranslated
from core import i18n, settings
from core.esd import read_spectrum
from core.ssh_monitor import SSHError
from modules.job_runner import esd_progress
from modules.job_runner.parser import parse_snapshot, detect_input_hints, _IncrementalCoreParser
from modules.job_runner.ui import JobRunnerWindow
from modules.job_submit import build_dialog
from modules.spectrum_viewer import build_specs
from modules.spectrum_viewer.window import SpectrumWindow
from modules.spectrum_viewer.preview import category, _series, _reduce
from parsing.test_esd import TABLE, EMIT

DATA = Path(__file__).resolve().parents[2] / "tests/data"


class SpectraTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.base)))
        self.enterContext(patch.object(settings, "_PATH", None))
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        settings.update(
            {
                "confirm_unsaved_on_close": False,
                "auto_show_results_on_open": True,
                "file_watch": False,
                "auto_molden": "",
            }
        )
        self.trace = self.base / "job.spectrum.root2"
        self.trace.write_text(TABLE)

    def view(self, win):
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        win.show()
        self.app.processEvents()
        return win

    def wait_until(self, fn):
        end = time.monotonic() + 15
        while not fn() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertTrue(fn())

    def test_no_second_broadening_and_unit_selection(self):
        curve = read_spectrum(self.trace)
        doc = dict(esd={"kind": "FLUOR", "state": "ready"}, esd_curves=[curve])
        with patch(
            "modules.spectrum_viewer.window.broaden", side_effect=AssertionError("re-broadening")
        ):
            w = self.view(SpectrumWindow(build_specs(doc), start="荧光"))
            self.assertFalse(w.shape.isVisible())
            self.assertFalse(w.fwhm.isVisible())
            self.assertEqual(w.plot._trace[0].tolist(), curve["x"])
            w.component.setCurrentIndex(w.component.findData("HT"))
            w.trace_unit.setCurrentText("nm")
            x, y = w.plot._trace
            self.assertAlmostEqual(x[1], 500.0)
            np.testing.assert_allclose(y, [0, 0.2, 0.05])
            for lang in ("zh_CN", "en_US"):
                i18n.set_language(lang, persist=False)
                self.app.processEvents()
                self.assertEqual(w.component.currentData(), "HT")
                self.assertEqual(w.trace_unit.currentText(), "nm")
                if lang == "en_US":
                    self.assertFalse(untranslated(w._sample_bar))
            with patch.object(
                QFileDialog, "getSaveFileName", return_value=(str(self.base / "trace.csv"), "")
            ):
                w._export_data(original=True)
            csv = (self.base / "trace.csv").read_text("utf-8-sig")
            self.assertIn("FC", csv)
            self.assertIn("HT", csv)
            self.assertEqual(len(csv.strip().splitlines()), 4)

    def test_displayed_and_raw_positions_and_overlay_units(self):
        spec = build_specs({"fluorescence": [dict(wavelength_nm=500.0, intensity=1.0)]})
        w = self.view(SpectrumWindow(spec, start="荧光"))
        w.plot.stokes_shift_nm = 20
        w.plot.set_range(515, 525, 0, 1.2)
        x, y, _ = w.plot._display_curve()
        self.assertAlmostEqual(x[np.argmax(y)], 520.0, places=2)
        self.assertEqual(w.peak_list._rows[0][0], 520.0)
        for original, value in ((True, 500.0), (False, 520.0)):
            csv = self.base / f"{original}.csv"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(csv), "")):
                w._export_data(original=original)
            self.assertEqual(float(csv.read_text("utf-8-sig").splitlines()[-1].split(",")[0]), value)
        data = self.base / "ref.dat"
        data.write_text("Energy (cm-1) Intensity\n20000 1\n25000 0\n")
        self.assertTrue(w.load_overlay_file(str(data)))
        self.assertEqual(w.plot.overlay[0].tolist(), [400.0, 500.0])
        self.assertFalse(w.load_overlay_file(str(data), unit="ppm"))

    def test_every_non_ir_kind_can_render_a_thumbnail(self):
        specs = build_specs(
            dict(
                frequencies=[dict(mode=6, freq=1400, intensity=1)],
                nmr=[
                    dict(index=0, element="H", isotropic=26.0),
                    dict(index=1, element="C", isotropic=112.0),
                ],
                nmr_2d=[dict(atom_a=0, atom_b=1, element_a="H", element_b="C", j_hz=-3.81)],
                uvvis=[dict(transition="0 -> 1", energy_ev=3, fosc=0.08)],
                uvvis_soc=[dict(transition="0 -> 1", energy_ev=3, fosc=0.09)],
                ecd=[dict(transition="0 -> 1", wavelength_nm=458.0, rot_strength=-0.35)],
                vcd=[dict(freq=981.0, mode=8, rot_strength=0.2)],
                fluorescence=[dict(wavelength_nm=510.0, intensity=0.3)],
                phosphorescence=dict(peaks=[dict(energy_cm=18750.0, intensity=0.8)]),
                xps=[dict(binding_ev=240.0, intensity=1.0)],
                xas=[dict(energy_ev=490.0, fosc=1.0)],
                raman=[dict(mode=6, freq=1400.0, activity=4.0)],
            )
        )
        self.assertIn("2D NMR", specs)
        self.assertFalse(category("IR", specs.pop("IR")))
        for key, spec in specs.items():
            with self.subTest(key=key):
                self.assertTrue(category(key, spec))
                self.assertIsNotNone(_reduce(_series(spec, 1.0)))

    def test_nmr_preview_channel_reuse_and_recorded_lines(self):
        from app.main import MainWindow
        w = self.view(MainWindow())
        path = self.base / "one.out"
        path.write_text("""Program Version 6.1.1 ORCA
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
C 0.00 0.00 0.00
H 1.10 0.00 0.00

CHEMICAL SHIELDING SUMMARY (ppm)
 0 C 55.0 0.0
 1 H 23.0 2.0
Maximum memory used
ORCA TERMINATED NORMALLY
""")
        w.open_file(str(path))
        self.wait_until(lambda: "nmr" in getattr(w, "_spectrum_pages", {}))
        page = w._spectrum_pages["nmr"]
        w._v2_priority_panel.tabs.setCurrentWidget(page)
        page.pick.setCurrentIndex(page.pick.findData("NMR · C"))
        self.wait_until(lambda: page.plot.series and page.plot.series[1] == 240.)
        QTest.mouseDClick(page.plot, Qt.LeftButton)
        win = w._live_spectrum_window()
        self.assertEqual(win.current_spec_name(), "NMR · C")
        win.fwhm.setValue(3.5)
        self.assertEqual(page.specs["NMR · C"]["options"]["width_hz"], 3.5)
        page.button.click()
        self.assertIs(w._live_spectrum_window(), win)
        win.plot.select_peak(0, emit=True)
        self.assertEqual(w.canvas.selected, [0])
        peaks = self.base/"lines.out"
        peaks.write_text("NMR Spectrum simulated based on computed shieldings and coupling constants\n"
                         "NMR Peaks for atom type 1, ref value 31.8 ppm :\n"
                         "Atom shift[ppm] rel.intensity\n  1 3.21 1.0\n  1 3.23 1.0\n")
        w.open_file(str(peaks))
        self.wait_until(lambda: any(isinstance(c, SpectrumWindow) and c is not win and c.isVisible()
                                    for c in w._child_windows))
        self.assertEqual(len(w._docs), 1)
        self.assertIn(peaks.name, w.lbl_status.text())

    def test_missing_file_manual_link_and_direct_open(self):
        from app.main import MainWindow

        w = self.view(MainWindow())
        path = self.base / "test.out"
        path.write_bytes((DATA / "orca611/so2_phosp.out").read_bytes())
        w.open_file(str(path))
        self.wait_until(lambda: w._docs[-1].get("loaded") and not w._docs[-1].get("loading_results"))
        page = w._spectrum_pages["esd"]
        w._v2_priority_panel.tabs.setCurrentWidget(page)
        self.assertEqual(page.pick.currentData(), "磷光")
        page.button.click()
        full = w._live_spectrum_window()
        self.assertEqual(full.current_spec_name(), "磷光")
        self.assertTrue(full.load_trace.isVisible())
        self.assertIn("18.26715", full.sample_status.text())
        self.assertIn("IRoot 1", page.plot.message)
        self.assertFalse(full.btn_data.isEnabled())
        full.replace_sample(read_spectrum(self.trace))
        self.wait_until(lambda: page.plot.series is not None)
        self.assertTrue(full.btn_data.isEnabled())
        QTest.mouseDClick(page.plot, Qt.LeftButton)
        self.assertIs(full, w._live_spectrum_window())
        self.assertEqual(len(w._docs), 1)
        w.open_file(str(self.trace))
        self.wait_until(
            lambda: any(
                isinstance(c, SpectrumWindow) and c is not full and c.isVisible()
                for c in w._child_windows
            )
        )
        self.assertEqual(len(w._docs), 1)

    def test_esd_presets_and_approximation(self):
        w = self.view(
            build_dialog(
                None,
                dict(
                    symbols=["O", "H", "H"],
                    charge=0,
                    mult=1,
                    coords=[[0.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, 1.0, 0.0]],
                ),
            )
        )
        for key in ("fluorescence", "phosphorescence", "esd_abs"):
            w.apply_calc_preset("spec:" + key)
            self.app.processEvents()
            v = w._final_text().lower()
            self.assertEqual(v.count("%tddft"), 1)
            self.assertIn("iroot 1", v)
            self.assertEqual(v.count("esd("), 1)
            self.assertNotIn(" freq", v)
            editor = w.esd_options
            if key == "phosphorescence":
                self.assertIn("dosoc true", v)
                self.assertIn("tshessian", v)
                editor.gap.setText("18000")
                editor.gap.editingFinished.emit()
                self.assertIn("DELE 18000", w._final_text())
            elif key == "fluorescence":
                editor.mode.setCurrentText("AH")
                self.assertTrue(editor.paths["ESHessian"][1].isVisible())
                editor.mode.setCurrentText("VG")
                self.assertFalse(editor.paths["ESHessian"][1].isVisible())

    def test_monitor_progress_and_error_boundaries(self):
        text = "! ESD(FLUOR) Freq\n%tddft\n IRoot 1\nend"
        self.assertEqual(detect_input_hints(text), "fluorescence")
        self.assertEqual(detect_input_hints("! ESD(PHOSP)\n%tddft dosoc true end"), "phosphorescence")
        inc = _IncrementalCoreParser()
        inc.feed(EMIT.split("The calculated")[0])
        for i, line in enumerate(
            (
                "Reading ground state hessian",
                "Calculating correlation function",
                "Computing the Fourier Transform",
                "The fluorescence spectrum was saved in job.spectrum",
            )
        ):
            inc.feed(line + "\n")
            snap = inc.snapshot()
            self.assertEqual(snap["task"], "fluorescence")
            self.assertEqual(snap["esd"]["stage"], i)
        self.assertEqual(snap["esd"]["file"], "job.spectrum")
        snap = parse_snapshot((DATA / "orca611/so2_phosp.out").read_text(encoding="utf8"))
        self.assertEqual(snap["esd"]["done"], 3)
        self.assertEqual(snap["task"], "phosphorescence")
        self.assertFalse(parse_snapshot("! PBE0\n%tddft\nDoSOC true\nend\n")["esd"])
        p = self.base / "job.out"
        p.write_text(EMIT)
        win = self.view(JobRunnerWindow(str(p), auto_start=False))
        self.assertEqual(win._task_tabs_for_snap(snap)[1], "esd")
        win._ensure_analysis("esd")
        win.esd_page.refresh(snap)
        self.assertIn("so2_phosp.spectrum", win.esd_page.status.text())

    def test_read_only_remote_curve(self):
        remote = SimpleNamespace(profile=Mock(), local=self.base / "remote.out", mtime=1000)
        connection = MagicMock()
        io = connection.operation.return_value.__enter__.return_value
        data = TABLE.encode()
        io.open_output.return_value = (b"read", len(data), 1000)
        io.read.return_value = data
        with patch.object(esd_progress, "SFTP", return_value=connection):
            dest = esd_progress.fetch(remote, "/work/job.spectrum.root2")
            self.assertEqual(dest.name, "remote.spectrum.root2")
            self.assertEqual(dest.read_bytes(), data)
            io.open_output.return_value = (b"read", len(data), 1)
            with self.assertRaises(SSHError):
                esd_progress.fetch(remote, "/work/old.spectrum")
            with self.assertRaises(SSHError):
                esd_progress.fetch(remote, "/work/run.out")
            self.assertFalse(io.write.called)
