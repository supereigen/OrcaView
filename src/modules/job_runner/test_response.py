"""Small synthetic ORCA fragments. No remote or user data is needed."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from .parser import OutMonitor, detect_input_hints, local_hints, parse_snapshot
from .ui import JobRunnerWindow

MAG = (
    "Magnetic field perturbation (with GIAO) ... YES\n"
    "* IMAGINARY PERTURBATIONS *\nSHARK CP-SCF DRIVER\nPerturbation type ... IMAGINARY\n"
)
NO = "Geometric perturbations ... NO ( 20 nuclei)\n"
ITER = (
    "ITERATION 0: ||err||_max = 8.0D-01 (0.4 sec 0/ 60 done)\n"
    "ITERATION 1: ||err||_max = 4.0E-06 (0.7 sec 60/\n 60 done)\n"
    "CP-SCF equations solved in 1.1 sec\n"
)
NUC = (
    "Chemical shifts ... YES (1 nuclei)\nCHEMICAL SHIELDINGS (ppm)\n"
    "Nucleus 0C :\nTotal 0 0 0 iso= 105.2\nCHEMICAL SHIELDING SUMMARY (ppm)\n"
    "0 C   105.2    55.1\nNMR shielding tensor and spin rotation calculation done\n"
)
FREQ = (
    "Geometric perturbations ... YES ( 1 nuclei)\nGEOMETRIC PERTURBATIONS (1 nuclei)\n"
    "SHARK CP-SCF DRIVER\nPerturbation type ... REAL\n"
    + ITER
    + "SCF HESSIAN\nVIBRATIONAL FREQUENCIES\n6: 450.21 cm**-1\nNORMAL MODES\n"
)
NORMAL = "****ORCA TERMINATED NORMALLY****"
HEADER = (
    "| 1> ! B3LYP SP\n| 2> %eprnmr\n| 3> nuclei = all H {shift,ssall};\n"
    "| 4> end\n| 5> ****END OF INPUT****\n"
)


class ResponseParserTests(unittest.TestCase):
    def test_nmr_does_not_infer_frequency_and_does_not_borrow_other_jobs(self):
        snap = parse_snapshot(HEADER + NO + MAG + ITER, task_hint="Opt Freq")
        self.assertEqual(snap["task"], "nmr")
        self.assertEqual(snap["responses"][0]["iterations"][-1]["done"], 60)
        self.assertFalse(snap["has_freq"])
        self.assertNotIn("freq", [a["id"] for a in snap["stages"]])
        self.assertTrue(snap["nmr"]["shield"] and snap["nmr"]["coupling"])
        self.assertIsNone(snap["nmr"]["target_pairs"])
        self.assertEqual(snap["nmr"]["shield_count"], 0)
        self.assertFalse(snap["properties_complete"])
        self.assertNotEqual(snap["current_stage"], "正常结束")
        self.assertEqual(detect_input_hints("! SP\n%eprnmr nuclei=all H {ssfc} end"), "nmr")
        for token in ("ssfc", "sssd", "ssdso", "sspso", "ssall"):
            s = parse_snapshot(f"! SP\n%eprnmr nuclei=all H {{{token}}} end\n")
            self.assertTrue(s["nmr"]["coupling"])
            self.assertFalse(s["nmr"]["shield"])

    def test_epr_electric_and_unassigned_responses(self):
        for label in (
            "! HF # NMR Freq\n%scf Shift 0.3 end\n",
            "! SP\n%eprnmr\n gtensor true # shift\nend\n",
            "! EPR\n%eprnmr nuclei = all H { aiso } end\n",
            "Chemical shifts ... NO (0 nuclei)\n",
        ):
            s = parse_snapshot(label + NO + MAG + ITER)
            self.assertFalse(s["has_nmr"] or s["has_freq"], label)
            self.assertTrue(s["has_response"])
        self.assertEqual(parse_snapshot(ITER)["task"], "response")
        e = parse_snapshot(NO + "Electric field perturbation ... YES\n" + ITER)
        self.assertFalse(e["has_nmr"] or e["has_freq"])
        self.assertEqual(e["responses"][0]["kind"], "electric")
        reassigned = parse_snapshot(MAG + ITER + NUC)
        self.assertFalse(reassigned["has_response"])
        self.assertEqual(reassigned["responses"][0]["kind"], "nmr")

    def test_solver_groups_and_log_positions(self):
        raw = (
            HEADER + NO + MAG + ITER + "* TRIPLET PERTURBATIONS *\nSHARK CP-SCF DRIVER\n"
            "Perturbation type ... TRIPLET\nITERATION 0: ||err||_max = 1.1 (3.1 sec 0/133 done)\n"
            "ITERATION 1: ||err||_max = 0.012 (2.8 sec 20/133 done)\n"
        )
        partial = parse_snapshot(raw)
        first, second = partial["responses"]
        self.assertEqual((first["solved"], second["solved"]), (True, False))
        self.assertEqual(first["seconds"], 1.1)
        self.assertEqual([g["iterations"][-1]["total"] for g in (first, second)], [60, 133])
        self.assertEqual(first["row_lines"], [11, 12])
        rest = raw + "ITERATION 0: ||err||_max = 0.9 (0.1 sec 0/2 done)\nERROR TERMINATION\n"
        groups = parse_snapshot(rest)["responses"]
        self.assertEqual([g["end_reason"] for g in groups], ["solved", "restart", "failed"])
        self.assertEqual([g["index"] for g in groups], [1, 2, 3])

    def test_combined_property_order_and_no_false_stage(self):
        for first, second, active in (
            (FREQ, MAG + ITER + NUC, "nmr"),
            (MAG + ITER + NUC, FREQ, "freq"),
        ):
            s = parse_snapshot("! NMR Freq\n" + first + second)
            visible, default = JobRunnerWindow._task_tabs_for_snap(None, s)
            self.assertTrue({"freq", "nmr"} <= set(visible))
            self.assertEqual(default, active)
            self.assertEqual(len(s["freq"]["iterations"]), 2)
            self.assertEqual(s["nmr"]["shield_count"], 1)
        s = parse_snapshot(
            "! Opt Freq\n" + NO + "GEOMETRY OPTIMIZATION CYCLE 1\nTHE OPTIMIZATION HAS CONVERGED\n"
        )
        self.assertFalse(s["freq"]["phase"])
        self.assertEqual(JobRunnerWindow._task_tabs_for_snap(None, s)[1], "opt")
        self.assertNotIn("freq", [a["id"] for a in parse_snapshot(NO)["stages"]])
        for text, key in (("! MD\nMD STEP 1\n", "md"), ("! IRC\n", "irc")):
            self.assertIn(key, [s["id"] for s in parse_snapshot(text)["stages"]])

    def test_scope_without_energy_and_real_job_header(self):
        data = (
            "| 1> ! Opt Freq\n| 2> $new_job\n| 3> ! SP\n| 4> %eprnmr nuclei=all H {shift} end\n"
            "| 5> END OF INPUT\n$$$$ JOB NUMBER 1 $$$$\n"
            + NO
            + "$$$$ JOB NUMBER 2 $$$$\n"
            + MAG
            + ITER
            + NUC
        )
        a = parse_snapshot(data, task_hint=local_hints("! Opt Freq"))
        self.assertEqual(a["job"], 2)
        self.assertEqual(len(a["history"]), 1)
        self.assertEqual(a["history"][0]["task"], "opt")
        self.assertEqual(a["task"], "nmr")
        self.assertFalse(a["has_freq"])
        self.assertEqual(a["route"], "SP")
        path = Path(__file__).resolve().parents[3] / "tests/data/orca611/water_pair.out"
        a = parse_snapshot(path.read_text(encoding="utf8"))
        self.assertEqual(a["job"], 2)
        self.assertEqual(a["history"][0]["energies"], [-74.963358634082])
        self.assertEqual(a["energies"], [-75.960838760885])
        self.assertNotIn("STO-3G", a["route"].upper())

    def test_repeated_plan_and_activity_after_frequency(self):
        plan = (
            "| 1> ! HF Opt\n| 2> $new_job\n| 3> ! HF Freq NMR\n"
            "| 4> # $$$$ JOB NUMBER 3 $$$$\n| 5> ****END OF INPUT****\n"
        )
        run = (
            plan
            + "FINAL SINGLE POINT ENERGY -76.0\n$$$$ JOB NUMBER  2 $$$$\n"
            + plan
            + FREQ
            + MAG
            + ITER
            + NUC
        )
        s = parse_snapshot(run)
        self.assertEqual((s["job"], s["job_count"], s["route"]), (2, 2, "HF Freq NMR"))
        self.assertTrue(s["has_freq"] and s["has_nmr"])
        tddft = run + "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS\n1 25000 400 0.2\n"
        later = parse_snapshot(tddft)
        visible, primary = JobRunnerWindow._task_tabs_for_snap(None, later)
        self.assertTrue({"freq", "nmr", "tddft"} <= set(visible))
        self.assertEqual(primary, "tddft")
        self.assertEqual(s["nmr"]["last_line"], later["nmr"]["last_line"])

    def test_tail_order_fragmentation_and_rewrite(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state.out"
        for codec in ("utf-8", "utf-16"):
            for first in (True, False):
                text = ("| 1> ! NMR\n" + NO + MAG + ITER + NUC + NORMAL).replace("\n", "\r\n")
                path.write_bytes(text.encode(codec))
                m = OutMonitor(path)
                while m.offset < path.stat().st_size:
                    self.assertTrue(m.read_new(max_bytes=19))
                for detailed in (first, not first):
                    s = m.snapshot(include_details=detailed)
                    self.assertEqual(s["terminated"], detailed)
                    self.assertEqual(bool(s["stages"]), detailed)
                s = m.snapshot(include_details=False, finalize=True)
                self.assertTrue(s["terminated"] and s["properties_complete"])
                self.assertEqual(s["responses"], parse_snapshot(text)["responses"])
                self.assertIs(m.snapshot(include_details=False, finalize=True), s)
                with path.open("ab") as f:
                    f.write(("\r\n" + NO).encode("utf-16-le" if codec == "utf-16" else codec))
                m.read_new()
                self.assertEqual(m.snapshot(include_details=False)["responses"], s["responses"])
                path.write_bytes(b"! HF\n")
                self.assertTrue(m.read_new())
                reset = m.snapshot(include_details=False)
                self.assertFalse(reset["has_nmr"] or reset["responses"])
                self.assertNotEqual(reset["file_revision"], s["file_revision"])


class ProgressPageTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        p = Path(self.enterContext(tempfile.TemporaryDirectory())) / "job.out"
        p.write_text("! NMR Freq\n" + MAG + ITER)
        self.win = JobRunnerWindow(str(p), auto_start=False, on_open_result=Mock())
        self.win._timer.stop()
        self.addCleanup(self.win.close)
        self.win.resize(890, 580)
        self.win.show()
        self.app.processEvents()

    def test_live_group_chooser_log_pin_and_failure(self):
        w = self.win
        self.assertEqual(w._active_tab, "nmr")
        page = w._response_pages["nmr"]
        self.assertEqual(page.progress.maximum(), 60)
        s = parse_snapshot("! NMR Freq\n" + MAG + ITER + MAG + ITER.replace("60", "133"))
        w._render_snapshot(True, s)
        self.assertEqual(page.group.count(), 2)
        self.assertEqual(page.progress.maximum(), 133)
        page.group.setCurrentIndex(0)
        self.assertEqual(page.progress.maximum(), 60)
        w._on_nav_clicked("log")
        w._render_snapshot(True, parse_snapshot("! NMR Freq\n" + MAG + ITER + NUC + FREQ))
        self.assertEqual(w._active_tab, "log")
        w._monitor_saw_running = True
        w._render_snapshot(
            True, parse_snapshot("! NMR\n" + MAG + ITER + "ERROR TERMINATION\n" + NORMAL)
        )
        self.assertFalse(w._result_ready(w._last_snap))
        w._on_open_result.assert_not_called()

    def test_unverified_schedule_never_publishes_success(self):
        w = self.win
        result = parse_snapshot("! NMR\n" + NUC + NORMAL)
        self.assertTrue(w._result_ready(result))
        w._scheduler_job = SimpleNamespace(state="TIMEOUT")
        self.assertFalse(w._result_ready(result))
        w._scheduler_job.state = "COMPLETED"
        self.assertFalse(w._result_ready(parse_snapshot("! NMR\n" + ITER + NORMAL)))
        w._scheduler_job = None

    def test_ssh_waits_for_stable_tail_and_revalidates_after_failure(self):
        from core.ssh_monitor import SSHError, SSHProfile
        from .remote import RemoteOutput

        def sync(fn, *, on_done, **_):
            on_done(fn(), None)

        remote = RemoteOutput(SSHProfile("example.invalid", "tester"), "/jobs/response.out")
        text = "! NMR\n" + MAG + ITER + NUC
        remote.local.write_bytes(text.encode("utf-8"))
        opener = Mock()
        with (
            patch("modules.job_runner.remote_ui.run_in_background", side_effect=sync),
            patch.object(remote, "pull", return_value=("mock", False)) as pull,
        ):
            w = JobRunnerWindow(
                str(remote.local), remote=remote, auto_start=False, on_open_result=opener
            )
            self.addCleanup(w.close)
            w._timer.stop()
            w._scheduler_job = SimpleNamespace(state="COMPLETED")
            w._tick()
            self.assertNotIn("resources", w._visible_nav_keys)
            self.assertFalse(w._result_ready(w._last_snap))
            with remote.local.open("ab") as f:
                f.write(NORMAL.encode("utf-8"))
            w._tick()
            self.assertFalse(w._result_ready(w._last_snap))
            w._tick()
            self.assertTrue(w._result_ready(w._last_snap))
            self.assertEqual(len(w._last_snap["responses"]), 1)
            self.assertFalse(w._response_pages["nmr"].result.isHidden())
            pull.side_effect = SSHError("unavailable")
            w._tick()
            self.assertFalse(w._result_ready(w._last_snap))
            self.assertTrue(w._response_pages["nmr"].result.isHidden())
            pull.side_effect = None
            w._tick()
            self.assertTrue(w._result_ready(w._last_snap))
            self.assertEqual(w._last_snap["nmr"]["shield_count"], 1)
            w._scheduler_job.state = "TIMEOUT"
            w._tick()
            self.assertFalse(w._result_ready(w._last_snap))
            self.assertTrue(w._response_pages["nmr"].result.isHidden())
            opener.assert_not_called()
            w._timer.stop()
