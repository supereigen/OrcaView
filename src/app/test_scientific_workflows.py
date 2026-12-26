"""Cross-module integration tests using only the repository fixtures and local stubs."""

from pathlib import Path
from types import SimpleNamespace
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from core import i18n, settings
from core.orca_coordinates import MissingCoordinates
from modules.job_submit import build_dialog
from modules.job_submit.builder import (
    active_electrons,
    build_input,
    parity_ok,
    validate_centers,
    with_current_coordinates,
)
from modules.job_submit.memory import parse_inp_to_jobs
from modules.job_submit.preview_validation import diagnose
from modules.structure_editor import io as editor
from modules.structure_viewer import io as viewer
from modules.job_runner import runner
from modules.job_runner.parser import parse_snapshot
from parsing.orca_out import _read_text, parse_orca_out

DATA = Path(__file__).resolve().parents[2] / "tests/data"
WATER = dict(
    symbols=["O", "H", "H"],
    coords=[[0, 0, 0], [0, 0.96, 0], [0, -0.3, 0.923]],
    charge=0,
    mult=1,
    orca_version="6.1",
)


class ChemistryInputTests(unittest.TestCase):
    def test_missing_xyz_and_manual_selection(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        inp = folder / "so2_phosp.inp"
        raw = (DATA / "orca611/so2_phosp.inp").read_text()
        inp.write_text(raw)
        (folder / "output.out").write_bytes((DATA / "orca611/h2_nevpt2.out").read_bytes())
        with self.assertRaises(MissingCoordinates):
            viewer.load(inp)
        with self.assertRaises(MissingCoordinates):
            editor.read_orca_inp(raw, folder)
        path = folder / "alternative.xyz"
        path.write_text("3\nSO2\nS 0 0 0\nO 1.2 0 0\nO 0 1.2 0\n")
        actual = viewer.read_orca_inp(raw, folder, replacement=path)
        self.assertEqual([a.symbol for a in actual.atoms], ["S", "O", "O"])
        path.rename(folder / "so2_gs.xyz")
        self.assertEqual(viewer.load(inp).atoms, actual.atoms)

    def test_lossless_centres_bohr_and_fragment_roundtrip(self):
        original = "! HF STO-3G Bohrs\n* xyz 0 2\nH(1) 0 0 0 M=2.014\nH:(2) 0 0 2 # ghost\n*\n"
        s = editor.read_orca_inp(original)
        self.assertAlmostEqual(s.atoms[-1].z, 1.058354421806)
        self.assertEqual(s.atoms[0].center.mass, 2.014)
        self.assertTrue(s.atoms[-1].center.ghost)
        self.assertEqual(s.atoms[-1].center.nuclear_charge, 0)
        self.assertEqual(s.atoms[-1].center.fragment, 2)
        self.assertEqual(editor._replace_geometry(original, s, ".inp", None), original)
        previous = editor.geometry_snapshot(s)
        s.atoms[1].z = 1.2
        text = editor._replace_geometry(original, s, ".inp", None, previous=previous)
        for _ in range(5):
            a = viewer.read_orca_inp(text)
            self.assertAlmostEqual(a.atoms[1].z, 1.2, places=9)
            self.assertIn("H:(2) 0 0", text)
            self.assertIn("M=2.014", text)
            text = with_current_coordinates(
                text, dict(symbols=["H", "H"], coords=[c.position for c in a.atoms])
            )
        self.assertEqual(text.count("# ghost"), 1)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "in.inp").write_text(original)
        editor.save_structure(s, folder / "out.inp", folder / "in.inp")
        self.assertAlmostEqual(viewer.load(folder / "out.inp").atoms[1].z, 1.2, places=9)
        self.assertEqual(
            len(editor.read_orca_inp("* xyz 0 1\nH(1) 0 0 0\nH(2) 0 0 2\nHe 0 0 4\n*").atoms), 3
        )

    def test_bad_coordinate_spin_and_ghost(self):
        bad = "! HF\n* xyz 0 1\nHe 0 0 0\nO broken 0 3\n*"
        for reader in (editor.read_orca_inp, viewer.read_orca_inp):
            with self.assertRaises(ValueError):
                reader(bad)
        self.assertTrue(any(i.line == 4 and not i.warning for i in diagnose(bad, "6.1")))
        self.assertFalse(parity_ok(["H"], 0, 4))
        self.assertFalse(parity_ok(["He"], 0, 5))
        self.assertFalse(parity_ok(["He"], 3, 1))
        self.assertTrue(parity_ok(["H", "H:"], 0, 2))
        self.assertFalse(parity_ok(["H", "H:"], 0, 1))
        self.assertEqual(active_electrons(["Ag", "Ag:"], 0, "def2-SVP"), 19)
        with self.assertRaises(ValueError):
            validate_centers("! HF\n* xyz 0 4\nH 0 0 0\n*")

    def test_merged_job_flags_and_soc(self):
        for route in ("OptTS NumFreq", "Freq NMR", "Opt Freq NMR"):
            cfg = parse_inp_to_jobs("! PBE0 def2-SVP " + route)[0]
            for token in route.split():
                self.assertIn(token, build_input(cfg, WATER).split())
        cfg = parse_inp_to_jobs((DATA / "orca611/so2_soc.inp").read_text())[0]
        self.assertIn("dosoc true", build_input(cfg, WATER).lower())

    def test_absorption_and_late_job_are_distinct(self):
        d = parse_orca_out(DATA / "orca611/so2_phosp.out")
        rows = {a["transition"]: a for a in d["ecd"]}
        for i, f in [(1, 0.004503308), (3, 0.058607232), (4, 0.000937012)]:
            self.assertAlmostEqual(rows[f"0-1A -> {i}-1A"]["fosc"], f, places=9)
            self.assertEqual(rows[f"0-1A -> {i}-3A"]["fosc"], 0)
        assignments = [a["dominant"] for a in d["uvvis"] if a.get("state") == 1]
        self.assertEqual(set(assignments), {"15a→16a (99.4%)", "15a→16a (99.9%)"})
        p = DATA / "orca611/h2_nevpt2.out"
        d = parse_orca_out(p)
        self.assertEqual(d["casscf"]["active_occupations"], [1.49684, 0.50316])
        self.assertEqual([t["de_ev"] for t in d["nevpt2"]["transitions"]], [13.191])
        self.assertEqual([t["de_ev"] for t in d["nevpt2"]["transition_corrections"]], [0.293])
        self.assertEqual(parse_snapshot(_read_text(p)[0])["task"], "nevpt2")

    def test_imaginary_markers_consistent(self):
        p = DATA / "two_imag_freq.out"
        freq = parse_orca_out(p)["frequencies"]
        mon = parse_snapshot(_read_text(p)[0])["freq"]
        self.assertEqual(sum(r["imaginary"] for r in freq), mon["imaginary"])
        self.assertEqual(mon["imaginary"], 3)
        self.assertIn(-0.92, mon["negative_frequencies"])
        self.assertFalse(next(r for r in freq if r["freq"] == -0.92)["imaginary"])


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(settings, "_PATH", None))
        settings.update({"confirm_unsaved_on_close": False, "auto_molden": ""})
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)

    def test_save_and_run_async_progress_and_duplicate_click(self):
        from app.main import MainWindow

        window = MainWindow()
        self.addCleanup(window.close)
        path = self.root / "simulated.inp"

        def request(p, **opts):
            window._run_generated_job(p, progress=dialog._launch_progress, **opts)

        dialog = build_dialog(None, dict(WATER), run_requested=request)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        samples = []
        started = []

        def simulate(p, **opts):
            started.append(threading.get_ident())
            time.sleep(0.56)
            return SimpleNamespace(pid=12345678, poll=lambda: 0)

        def watch():
            p = dialog._launch_progress
            if p and p.view.isVisible():
                samples.append((p.view.lbl_stage.text(), p.view.bar.value()))
                if len(samples) == 1:
                    dialog._on_generate(run=True)

        t = QTimer(dialog)
        t.timeout.connect(watch)
        t.start(30)
        with (
            patch("modules.job_submit.cluster_submit.find_orca_exe", return_value="mock"),
            patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")),
            patch.object(runner, "launch", side_effect=simulate) as process,
            patch.object(QMessageBox, "warning") as warn,
        ):
            dialog._on_generate(run=True)
            t.stop()
            warn.assert_not_called()
            process.assert_called_once()
        self.assertTrue(path.is_file())
        self.assertGreater(len(samples), 3)
        self.assertNotEqual(started[0], threading.get_ident())
        self.assertListEqual([x[1] for x in samples], sorted(x[1] for x in samples))
        self.assertTrue(any("ORCA" in x[0] for x in samples))
        self.assertIsNone(dialog._launch_progress)
        self.assertEqual(len(window._monitor_hub.items), 1)
        self.assertTrue(dialog.result())

    def test_cancellation_before_spawn_restores_all_output_files(self):
        from concurrent.futures import CancelledError
        from core.job_files import reserve, snapshot
        from modules.job_submit.launch_progress import LaunchProgress
        from PySide6.QtWidgets import QDialog

        path = self.root / "cancel.inp"
        path.write_text("! HF")
        outputs = [path.with_suffix(ext) for ext in (".out", ".gbw")]
        for old in outputs:
            old.write_text(old.name)
        dlg = QDialog()
        self.addCleanup(dlg.close)
        progress = LaunchProgress(dlg)
        self.addCleanup(progress.dispose)
        with patch.object(runner, "orca_exe", return_value="orca"), patch(
            "subprocess.Popen"
        ) as spawn, self.assertRaises(CancelledError), reserve(path, snapshot(path)):
            progress.cancel()
            runner.launch(path, ticket=progress)
        spawn.assert_not_called()
        for old in outputs:
            self.assertEqual(old.read_text(), old.name)

    def test_monitor_construction_failure_keeps_launched_process(self):
        from app.main import MainWindow
        from modules.job_submit.launch_progress import LaunchProgress
        from PySide6.QtWidgets import QDialog

        window = MainWindow()
        self.addCleanup(window.close)
        path = self.root / "live.inp"
        path.write_text("! HF")
        dlg = QDialog()
        self.addCleanup(dlg.close)
        progress = LaunchProgress(dlg)
        self.addCleanup(progress.dispose)
        proc = Mock(pid=12345)
        proc.poll.return_value = None
        with (
            patch.object(runner, "launch", return_value=proc) as launch,
            patch.object(window, "_create_monitor", side_effect=RuntimeError("page")),
            patch.object(QMessageBox, "warning") as warn,
            self.assertLogs("app.monitoring", "ERROR")
        ):
            self.assertIsNone(window._run_generated_job(path, progress=progress))
            warn.assert_called_once()
            self.assertTrue(dlg._monitor_failed)
            self.assertIs(window._monitor_hub.running_launch(path.with_suffix(".out"))[0], proc)
            with self.assertRaises(FileExistsError):
                window._run_generated_job(path, progress=progress)
            launch.assert_called_once()
        proc.poll.return_value = 0

    def test_save_cancel_and_failed_launch_leave_form_usable(self):
        path = self.root / "simulated.inp"
        callback = Mock(side_effect=FileNotFoundError("missing"))
        d = build_dialog(None, dict(WATER), run_requested=callback)
        self.addCleanup(d.close)
        d.show()
        with (
            patch.object(d, "_target_available", return_value=True),
            patch.object(QMessageBox, "warning") as warn,
            patch.object(QFileDialog, "getSaveFileName", side_effect=[("", ""), (str(path), "")]),
        ):
            d._on_generate(run=True)
            callback.assert_not_called()
            self.assertIsNone(d._launch_progress)
            d._on_generate(run=True)
            callback.assert_called_once()
            warn.assert_called_once()
        self.assertTrue(path.exists())
        self.assertTrue(d.isVisible())
        self.assertTrue(d.btn_run.isEnabled())
        self.assertIsNone(d._launch_progress)

    def test_completed_job_does_not_sample_even_on_resource_tab(self):
        from modules.job_runner import JobRunnerWindow

        path = self.root / "end.out"
        path.write_text(
            "Program Version 6.1.1\nFINAL SINGLE POINT ENERGY -12.3\n****ORCA TERMINATED NORMALLY****\n"
        )
        with patch.object(runner.JobResourceMonitor, "sample", return_value={}) as sample:
            w = JobRunnerWindow(str(path), auto_start=False)
            self.addCleanup(w.close)
            for tab in ["resources", "scf", "resources"]:
                w._switch_view(tab)
                w._tick()
                self.app.processEvents()
            sample.assert_not_called()
            self.assertTrue(w._timer.isActive())

    def test_nmr_proton_window_and_zoom(self):
        from modules.spectrum_viewer import build_specs
        from modules.spectrum_viewer.window import SpectrumWindow

        specs = build_specs(dict(nmr=[dict(element="H", isotropic=x) for x in (19.0, 30.1, 32.8)]))
        w = SpectrumWindow(specs, start="NMR")
        self.addCleanup(w.close)
        plot = w.plot
        self.assertEqual((plot._xmin, plot._xmax), (0.0, 11.0))
        plot.set_range(2.50, 2.55, 0.0, 1.0)
        self.assertAlmostEqual(plot._xmax - plot._xmin, 0.05)
        plot.set_range(-1.0e8, 1.0e8, 0.0, 1.0)
        self.assertLess(plot._xmax - plot._xmin, 30.0)
        plot.auto_range()
        self.assertEqual((plot._xmin, plot._xmax), (0.0, 11.0))
        plot.select_peak(0)
        self.assertTrue(plot._xmin <= plot.peaks[0][0] <= plot._xmax)

    def test_version_suggestion_and_no_settings_mutation(self):
        d = build_dialog(None, dict(WATER), run_requested=Mock())
        self.addCleanup(d.close)
        d.orca_version_combo.setCurrentIndex(d.orca_version_combo.findData("6.1"))
        d.summary_edit.setPlainText("! HF def2-SVP SmartSCF")
        self.assertTrue(d._sync_preview_to_form())
        for lang in ("zh_CN", "en_US"):
            i18n.set_language(lang, persist=False)
            label = d._method_ver_hint.text()
            self.assertIn("SmartSCF", label)
            self.assertIn("6.1", label)
            self.assertIn("7.0", label)
            self.assertNotIn("Basis compatibility", label)
            self.assertEqual(d.current_orca_version(), "6.1")
            self.assertIn("SmartSCF", d._final_text())

    def test_fragment_deletion_overview_and_separate_previous_result(self):
        from core.orca_coordinates import editor_metadata, restore_centers
        from modules.molecule_info import molecule_summary, StructureOverview
        from PySide6.QtWidgets import QDialog, QPlainTextEdit
        from core.orca_coordinates import read_centers, attributes

        raw = "! HF STO-3G\n* xyz 0 2\nH(1) 0 0 0 M=2.014\nH:(2) 0 0 1\n*"
        info = attributes(read_centers(raw))
        restored = editor.read_orca_inp(raw)
        restore_centers(restored, info)
        geometry = [dict(symbol=a.symbol, x=a.x, y=a.y, z=a.z) for a in restored.atoms]
        info.update(geometry=geometry, charge=0, multiplicity=2)
        summary = molecule_summary(info)
        self.assertEqual(summary["n_atoms"], 1)
        self.assertAlmostEqual(summary["molecular_weight"], 2.014)
        with self.assertRaises(ValueError):
            editor.save_structure(restored, self.root / "unrepresentable.xyz", None, info)
        self.assertFalse((self.root / "unrepresentable.xyz").exists())
        restored.atoms.pop(0)
        self.assertEqual(editor_metadata(restored, info)["xyz_labels"], ["H:(2)"])
        info.update(
            vibration_pending=True,
            previous_vibration=dict(
                geometry=geometry,
                frequencies=[dict(mode=6, freq=1567.89, intensity=None)],
                source=dict(energy=-1.5),
            ),
        )
        panel = StructureOverview(info)
        self.addCleanup(panel.close)
        panel._previous_vibration(info["previous_vibration"])
        report = panel.findChild(QDialog)
        self.assertTrue(report.isVisible())
        content = report.findChild(QPlainTextEdit)
        self.assertTrue(content.isReadOnly())
        self.assertIn("1567.8900", content.toPlainText())
        report.close()

    def test_job_readout_for_combined_calculation_and_after_forced_refresh(self):
        text = (DATA / "orca611/so2_soc.inp").read_text()
        d = build_dialog(
            None,
            dict(
                symbols=["S", "O", "O"],
                coords=[[0.0, 0.0, 0.0], [0.0, 1.0, 1.0], [0.0, -1.0, 1.0]],
                restored_input=text,
                charge=0,
                mult=1,
            ),
        )
        self.addCleanup(d.close)
        d.nprocs_spin.setValue(6)
        self.assertIn("dosoc true", d._final_text().lower())
        d._btn_resync.click()
        self.assertIn("dosoc true", d._final_text().lower())
        for terms in ("OptTS NumFreq", "Opt Freq NMR", "Freq NMR"):
            d.summary_edit.setPlainText("! HF def2-SVP " + terms + "\n%pal nprocs 8 end")
            self.assertTrue(d._sync_preview_to_form())
            d.nprocs_spin.setValue(7)
            d._btn_resync.click()
            for token in terms.split():
                self.assertIn(token, d._final_text().split())

    def test_new_output_after_completed_job_resumes_host_tracking(self):
        from modules.job_runner import JobRunnerWindow

        def finish(fn, *args, on_done, **kw):
            on_done(fn(), None)

        path = self.root / "live.out"
        path.write_text("Program Version 6.1.1\n! HF\n")
        with (
            patch("modules.job_runner.ui.run_in_background", side_effect=finish),
            patch.object(runner.JobResourceMonitor, "sample", return_value={}) as sample,
        ):
            w = JobRunnerWindow(str(path), auto_start=False)
            self.addCleanup(w.close)
            w._switch_view("resources")
            w._tick()
            self.assertTrue(sample.called)
            with path.open("a") as stream:
                stream.write("****ORCA TERMINATED NORMALLY****\n")
            w._tick()
            sample.reset_mock()
            w._switch_view("scf")
            w._switch_view("resources")
            w._tick()
            sample.assert_not_called()
            with path.open("a") as stream:
                stream.write("\nProgram Version 6.1.1\n! HF\n")
            w._tick()
            self.assertTrue(sample.called)
