# -*- coding: utf-8 -*-
"""job_runner 自带测试：合成 .out 文本测解析逻辑 + 离屏构造窗口。

运行（本项目沙箱用 DSH 基础 Python + .venv 站点包）：
    $env:PYTHONPATH = "F:\\OrcaView" + ";" + "F:\\OrcaView\\.venv\\Lib\\site-packages"
    $env:QT_QPA_PLATFORM = "offscreen"
    & "<dsh python.exe>" -B -m modules.job_runner.test_job_runner
"""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from modules.job_runner import runner
from modules.job_runner.parser import (
    OutMonitor, detect_task, extract_route, parse_snapshot,
)

# ---------------------------------------------------------------- 合成 .out 片段


SCF_TEXT = """Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     DIISErr   Damp  Time(sec)
    1    -75.2187186901279574     0.00e+00  3.83e-02  1.04e-01  1.69e-01  0.700   0.0
    2    -75.2424518540252052    -2.37e-02  3.03e-02  7.89e-02  1.04e-01  0.700   0.0
                               ***Turning on AO-DIIS***
    3    -75.2547259584841584    -1.23e-02  1.31e-02  3.49e-02  5.38e-02  0.700   0.0
Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     MaxGrad    Time(sec)
    4    -75.2759589271964416    -4.94e-05  6.96e-04  1.86e-03  1.12e-03     0.0
SCF CONVERGED AFTER   4 CYCLES
"""

FREQ_TEXT = """VIBRATIONAL FREQUENCIES
Scaling factor for frequencies =  1.000000000
     0:       0.00 cm**-1
     1:       0.00 cm**-1
     6:   -2328.76 cm**-1  ***imaginary mode***
    10:     725.06 cm**-1
    11:     781.75 cm**-1
The first frequency considered to be a vibration is 6
The total number of vibrations considered is 3
"""

TDDFT_TEXT = """STATE  1:  E=   0.100000 au      2.7210 eV   21947.4 cm**-1 <S**2> =   0.000000 Mult 1
STATE  2:  E=   0.200000 au      5.4420 eV   43894.8 cm**-1 <S**2> =   0.000000 Mult 1
ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
     Transition      Energy     Energy  Wavelength fosc(D2)      D2
                      (eV)      (cm-1)    (nm)
  0-1A  ->  1-1A   11.719616   94525.1   105.8   0.002598323   0.00905
  0-1A  ->  2-1A   13.993686  112866.7    88.6   0.000000000   0.00000
"""

OPT_OUT = (
    "                         Program Version 6.1.1  - RELEASE -\n"
    "|  1> ! B3LYP def2-SVP Opt\n"
    + SCF_TEXT
    + "FINAL SINGLE POINT ENERGY       -76.400000000000\n"
    + SCF_TEXT
    + "FINAL SINGLE POINT ENERGY       -76.410000000000\n"
    "FINAL SINGLE POINT ENERGY       -76.420000000000\n"
    "Maximum memory used throughout the entire LEANSCF-calculation: 12.5 MB\n"
    "Maximum memory used throughout the entire PROP-calculation: 18.2 MB\n"
    "THE OPTIMIZATION HAS CONVERGED\n"
    "Timings for individual modules:\n"
    "Sum of individual times          ...       12.100 sec (=   0.202 min)\n"
    "SCF iterations                   ...        3.000 sec (=   0.050 min)  24.8 %\n"
    "Startup calculation              ...        0.100 sec (=   0.002 min)   0.8 %\n"
    "TOTAL RUN TIME: 0 days 0 hours 0 minutes 12 seconds 400 msec\n"
    "****ORCA TERMINATED NORMALLY****\n"
)


class TaskDetectionTests(unittest.TestCase):
    def test_opt(self):
        self.assertEqual(detect_task("B3LYP def2-SVP Opt"), "opt")

    def test_ts(self):
        self.assertEqual(detect_task("B3LYP def2-SVP OptTS"), "opt")

    def test_freq(self):
        self.assertEqual(detect_task("B3LYP def2-SVP NumFreq"), "freq")

    def test_sp(self):
        self.assertEqual(detect_task("B3LYP def2-SVP SP"), "sp")

    def test_tddft(self):
        self.assertEqual(detect_task("B3LYP def2-SVP TD-DFT"), "tddft")

    def test_irc(self):
        self.assertEqual(detect_task("B3LYP def2-SVP IRC"), "irc")

    def test_opt_freq_prefers_opt(self):
        self.assertEqual(detect_task("B3LYP def2-SVP Opt Freq"), "opt")

    def test_none(self):
        self.assertIsNone(detect_task(None))

    def test_extract_route_inp(self):
        self.assertEqual(extract_route("! B3LYP def2-SVP Opt\n* xyz 0 1\n"), "B3LYP def2-SVP Opt")

    def test_extract_route_out_echo(self):
        self.assertEqual(extract_route("|  1> ! B3LYP def2-SVP Opt\n"), "B3LYP def2-SVP Opt")


class SnapshotTests(unittest.TestCase):
    def test_frequency_progress_chunks_restarts_and_non_geometry_response(self):
        from .parser import _IncrementalCoreParser
        parser = _IncrementalCoreParser()
        parser.feed("| 1> ! B3LYP Opt Freq\nGEOMETRIC PERTURBATIONS (21 nuclei)\nSHARK CP-SCF DRIVER\n")
        parser.feed("  ITERATION   7:   ||err||_max =   6.6717e-04 (  16.2 sec   1/\n63 done)\n")
        parser.feed("  ITERATION   8:   ||err||_max =   3.3323D-04 (  15.0 sec  30/")
        self.assertEqual(len(parser.snapshot()["freq"]["iterations"]), 1)
        parser.feed(" 63 done)\n")
        before = parser.snapshot()["freq"]
        self.assertEqual(before["phase"], "response")
        self.assertEqual(before["iterations"][-1], dict(iteration=8, error=3.3323e-4, seconds=15., done=30, total=63))
        parser.feed("ITERATION 10: ||err||_max = 4.2055e-05 (0.9 sec 63/63 done)\n")
        parser.feed("CP-SCF equations solved in 160.3 sec\nSCF HESSIAN\n")
        self.assertEqual(parser.snapshot()["freq"]["phase"], "hessian")
        parser.feed("VIBRATIONAL FREQUENCIES\n 6: 123.00 cm**-1\nNORMAL MODES\n")
        fq = parser.snapshot()["freq"]
        self.assertEqual(fq["phase"], "written")
        self.assertEqual(fq["response_seconds"], 160.3)
        self.assertEqual(fq["iterations"][-1]["done"], 63)
        self.assertEqual(len(before["iterations"]), 2)
        parser.feed("GEOMETRIC PERTURBATIONS (2 nuclei)\n")
        self.assertEqual(parser.snapshot()["freq"]["iterations"], [])
        self.assertEqual(parser.snapshot()["freq"]["found"], 0)
        nmr = parse_snapshot("| 1> ! NMR\nITERATION 0: ||err||_max = 1e-5 (1.0 sec 2/2 done)\n")
        self.assertFalse(nmr["has_freq"])
        self.assertEqual(nmr["freq"]["iterations"], [])

    def test_new_hessian_resets_previous_ir_and_expected_count(self):
        from .parser import _IncrementalCoreParser

        earlier = FREQ_TEXT + "IR SPECTRUM\n 6: 200.0 0.1 40.0\n"
        latest = "VIBRATIONAL FREQUENCIES\n 6: 1400.00 cm**-1\nNORMAL MODES\n"
        parser = _IncrementalCoreParser()
        parser.feed(earlier)
        parser.feed(latest)
        f = parser.snapshot(flush_tail=True)["freq"]
        self.assertEqual(f["frequencies"], [1400.0])
        self.assertIsNone(f["expected"])
        self.assertEqual(f["ir_peaks"], [])
        complete = latest + "IR SPECTRUM\n 6: 1400.0 0.1 21.5\nThe total number of vibrations considered is 1\n"
        f = parse_snapshot(earlier + complete)["freq"]
        self.assertEqual((f["expected"], f["imaginary"], f["ir_peaks"][0]["int_km"]), (1, 0, 21.5))

    def test_task_and_route(self):
        s = parse_snapshot(OPT_OUT)
        self.assertEqual(s["task"], "opt")
        self.assertEqual(s["route"], "B3LYP def2-SVP Opt")
        self.assertEqual(s["version"], "6.1.1")

    def test_energy_steps(self):
        s = parse_snapshot(OPT_OUT)
        self.assertEqual(s["energies"], [-76.4, -76.41, -76.42])
        self.assertEqual(s["n_energy"], 3)
        self.assertAlmostEqual(s["energy"], -76.42)

    def test_scf_snapshot_stays_stable_during_next_read(self):
        from .parser import _IncrementalCoreParser
        parser = _IncrementalCoreParser()
        header, first, second = SCF_TEXT.splitlines(keepends=True)[:3]
        parser.feed(header + first)
        snap = parser.snapshot()
        parser.feed(second)
        self.assertEqual(len(parser.snapshot()["scf"]), 2)
        self.assertEqual(len(snap["scf"]), 1)
        self.assertEqual(len(snap["scf_blocks"][-1]["rows"]), 1)

    def test_render_budget_preserves_peaks_and_zoom(self):
        from .charts import _visible_indices
        xs = list(range(100000))
        ys = [1.] * len(xs)
        ys[3000], ys[3001] = 400, -800
        indices = list(_visible_indices(xs, ys, 0, 99999, 512))
        self.assertLessEqual(len(indices), 1026)
        self.assertEqual(indices, sorted(set(indices)))
        for i in (0, 3000, 3001, 99999):
            self.assertIn(i, indices)
        self.assertEqual(list(_visible_indices(xs, ys, 3000, 3010, 512)), list(range(2999, 3012)))

    def test_scf_iterations(self):
        s = parse_snapshot(OPT_OUT)
        self.assertEqual(s["scf_iterations"], 4)
        self.assertEqual(len(s["scf"]), 4)
        self.assertAlmostEqual(s["scf"][0]["diis_err"], 0.169, places=3)
        self.assertIsNone(s["scf"][3]["diis_err"])  # SOSCF 段无 DIISErr
        self.assertAlmostEqual(s["scf"][3]["energy"], -75.2759589271964416)

    def test_memory(self):
        s = parse_snapshot(OPT_OUT)
        self.assertEqual([m["module"] for m in s["memory"]], ["LEANSCF", "PROP"])
        self.assertAlmostEqual(s["memory_mb"], 18.2)

    def test_module_times_and_runtime(self):
        s = parse_snapshot(OPT_OUT)
        names = [m["module"] for m in s["module_times"]]
        self.assertIn("SCF iterations", names)
        self.assertNotIn("Sum of individual times", names)
        self.assertEqual(s["total_run_time"], "0 days 0 hours 0 minutes 12 seconds 400 msec")

    def test_converged_terminated(self):
        s = parse_snapshot(OPT_OUT)
        self.assertTrue(s["converged"])
        self.assertTrue(s["terminated"])

    def test_language_changes_only_presentation(self):
        from unittest.mock import patch
        from core.i18n import tr
        samples = (OPT_OUT, FREQ_TEXT, TDDFT_TEXT)
        with patch("core.i18n.get_language", return_value="zh_CN"):
            original = [parse_snapshot(text) for text in samples]
        with patch("core.i18n.get_language", return_value="en_US"):
            english = [parse_snapshot(text) for text in samples]
            self.assertEqual(tr("✓ 已完成"), "✓ Completed")
            self.assertEqual(tr("实时日志"), "Live log")
        for cn, en in zip(original, english):
            for key in ("task", "energies", "freq", "tddft", "error_terminated", "terminated"):
                self.assertEqual(cn[key], en[key])
            self.assertEqual([s["id"] for s in cn["stages"]], [s["id"] for s in en["stages"]])
            for message in [en["current_stage"], *en["warnings"],
                            *(e["text"] for e in en["milestones"]), *(s["label"] for s in en["stages"])]:
                self.assertNotRegex(message, "[一-龟]")

    def test_freq(self):
        s = parse_snapshot(FREQ_TEXT)
        f = s["freq"]
        self.assertEqual(f["found"], 3)
        self.assertEqual(f["imaginary"], 1)
        self.assertEqual(f["expected"], 3)
        self.assertAlmostEqual(f["frequencies"][0], -2328.76)

    def test_tddft(self):
        s = parse_snapshot(TDDFT_TEXT)
        t = s["tddft"]
        self.assertEqual(len(t), 2)
        self.assertEqual(t[0]["state"], 1)
        self.assertAlmostEqual(t[0]["energy_ev"], 11.719616, places=6)
        self.assertAlmostEqual(t[0]["wavelength_nm"], 105.8, places=1)
        self.assertAlmostEqual(t[0]["fosc"], 0.002598, places=5)

    def test_empty_text(self):
        s = parse_snapshot("")
        self.assertEqual(s["task"], "sp")
        self.assertEqual(s["energies"], [])
        self.assertIsNone(s["energy"])


class MonitorTests(unittest.TestCase):
    def _temp(self, content: str, encoding: str = "utf-8") -> str:
        fd, path = tempfile.mkstemp(suffix=".out")
        os.close(fd)
        with open(path, "wb") as fh:
            fh.write(content.encode(encoding))
        return path

    def test_incremental_read(self):
        path = self._temp(OPT_OUT[:500])
        mon = OutMonitor(path)
        self.assertTrue(mon.read_new())
        self.assertIn("Program Version", mon.text)
        self.assertFalse(mon.read_new())  # 无新数据
        with open(path, "ab") as fh:
            fh.write(OPT_OUT[500:].encode("utf-8"))
        self.assertTrue(mon.read_new())
        s = mon.snapshot()
        self.assertEqual(s["n_energy"], 3)
        os.unlink(path)

    def test_utf16_bom(self):
        path = self._temp(FREQ_TEXT, "utf-16")  # Python 的 utf-16 会带 BOM
        mon = OutMonitor(path)
        mon.read_new()
        s = mon.snapshot()
        self.assertEqual(s["freq"]["found"], 3)
        os.unlink(path)

    def test_missing_file(self):
        mon = OutMonitor("Z:/__no_such_file__.out")
        self.assertFalse(mon.read_new())


class RunnerHelpersTests(unittest.TestCase):
    def test_out_path_for(self):
        self.assertEqual(runner.out_path_for("C:/x/job.inp"),
                         os.path.normpath("C:/x/job.out"))
        self.assertEqual(runner.out_path_for("C:/x/job.test.inp"),
                         os.path.normpath("C:/x/job.test.out"))

    def test_orca_exe(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "orca.exe")
            with open(exe, "w") as fh:
                fh.write("fake")
            self.assertEqual(runner.orca_exe(d), exe)
            self.assertEqual(runner.orca_exe(os.path.join(d, "missing")), "")

    def test_run_orca_2mkl_disabled(self):
        # molden_mode="" 直接短路，不需要真实 orca_2mkl
        self.assertIsNone(runner.run_orca_2mkl("C:/x/job.inp", molden_mode=""))

    def test_run_orca_2mkl_no_exe(self):
        self.assertIsNone(runner.run_orca_2mkl(
            "C:/x/job.inp", orca_dir="Z:/__missing__", molden_mode="molden.input"))


class WindowTests(unittest.TestCase):
    """离屏构造 JobRunnerWindow 不崩。"""

    def _write(self, name: str, content: str) -> str:
        d = tempfile.mkdtemp()
        path = os.path.join(d, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return path

    def test_common_monitor_pan_zoom_and_box(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt, QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from .charts import ProfileLinePlot
        app = QApplication.instance() or QApplication([])
        plot = ProfileLinePlot(selectable=True)
        self.addCleanup(plot.close)
        plot.resize(520, 300)
        plot.set_profile([dict(x=i, y=i * i, step=i) for i in range(10)])
        plot.show()
        app.processEvents()
        picked = []
        plot.pointSelected.connect(picked.append)
        original = plot._auto_bounds
        self.assertEqual(plot._xmin, 0.)
        center = plot._plot_rect().center().toPoint()
        def drag(btn, a, b):
            QTest.mousePress(plot, btn, pos=a)
            QTest.mouseMove(plot, b)
            QTest.mouseRelease(plot, btn, pos=b)
        left, right = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
        drag(right, center + QPoint(100, 50), center - QPoint(100, 50))
        self.assertLess(plot._xmax - plot._xmin, original[1] * .6)
        self.assertLess(plot._ymax - plot._ymin, (original[3] - original[2]) * .6)
        prior = plot._xmax - plot._xmin
        drag(left, center, center + QPoint(500, 0))
        self.assertEqual(plot._xmin, 0.)
        self.assertAlmostEqual(prior, plot._xmax - plot._xmin)
        self.assertEqual(picked, [])
        for delta in (120, -120, -120):
            event = QWheelEvent(QPointF(center), QPointF(center), QPoint(), QPoint(0, delta),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.ScrollUpdate, False)
            app.sendEvent(plot, event)
            self.assertGreaterEqual(plot._xmin, 0.)
            if delta == 120:
                self.assertLess(plot._xmax - plot._xmin, prior)
        from PySide6.QtWidgets import QMenu
        QTest.mouseClick(plot, right, pos=center)
        menu = plot.findChild(QMenu, "plotMenu")
        self.assertIsNotNone(menu)
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual((plot._xmin, plot._xmax, plot._ymin, plot._ymax), original)
        plot._set_view(2., 5., 1., 32.)
        QTest.mouseClick(plot, right, pos=QPoint(2, 2))
        self.assertEqual((plot._xmin, plot._xmax, plot._ymin, plot._ymax), original)
        QTest.mouseDClick(plot, left, pos=center)
        self.assertEqual((plot._xmin, plot._xmax, plot._ymin, plot._ymax), original)
        QTest.mouseClick(plot, left, pos=center)
        self.assertEqual(len(picked), 1)

    def test_language_change_does_not_resample_or_restart_monitoring(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication, QLabel
        from core import i18n
        from modules.job_runner import JobRunnerWindow

        app = QApplication.instance() or QApplication([])
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        win = JobRunnerWindow(self._write("job.out", OPT_OUT), auto_start=False)
        self.addCleanup(win.close)
        win._tick()
        win._timer.stop()
        initial = win._active_tab, win._selected_opt_step, win._scf_block_idx
        with patch.object(win._cpu_plot, "append_point") as sample, patch.object(win, "_tick") as tick:
            i18n.set_language("en_US", persist=False)
            self.assertIn("job.out", win.windowTitle())
            self.assertNotRegex(win.windowTitle(), "[一-鿿]")
            for widget in win.findChildren(QLabel):
                self.assertNotRegex(widget.text(), "[一-鿿]")
            self.assertEqual((win._active_tab, win._selected_opt_step, win._scf_block_idx), initial)
            self.assertFalse(win._timer.isActive())
            sample.assert_not_called()
            tick.assert_not_called()
        app.processEvents()

    def test_monitor_window_from_out(self):
        from PySide6.QtWidgets import QApplication, QMainWindow
        app = QApplication.instance() or QApplication([])
        from modules.job_runner import JobRunnerWindow
        out = self._write("job.out", OPT_OUT)
        win = JobRunnerWindow(out, auto_start=False)
        self.assertIsInstance(win, QMainWindow)
        # 立即刷新后能量曲线已就绪
        win._tick()
        self.assertEqual(len(win.energy_plot.energies), 3)
        win.close()
        del win
        app.processEvents()

    def test_dark_desktop_keeps_light_monitor_tables_legible(self):
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtWidgets import QApplication
        from core import ui_tokens as T
        from modules.job_runner import JobRunnerWindow
        app = QApplication.instance() or QApplication([])
        old = app.palette()
        dark = QPalette(old)
        dark.setColor(QPalette.Text, QColor(T.SURFACE))
        app.setPalette(dark)
        self.addCleanup(app.setPalette, old)
        win = JobRunnerWindow(self._write("states.out", TDDFT_TEXT), auto_start=False)
        self.addCleanup(win.close)
        win.show()
        win._tick()
        app.processEvents()
        for table in (win._tddft_table, win._proc_table):
            table.ensurePolished()
            self.assertEqual(table.palette().color(QPalette.Text), QColor(T.TEXT))
        self.assertEqual(win._tddft_table.item(0, 0).text(), "0-1A → 1-1A")

    def test_sync_button_reloads_latest_output_in_main_window(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from modules.job_runner import JobRunnerWindow
        out = self._write("job.out", OPT_OUT)
        win = JobRunnerWindow(out, auto_start=False)
        self.assertTrue(win.btn_sync.isHidden())  # 无主窗口回调时不显示
        win.close()

        sync_calls = []
        step_calls = []
        win = JobRunnerWindow(
            out,
            auto_start=False,
            on_open_result=lambda p: None,
            on_sync_result=lambda p, target=None: (sync_calls.append((p, target)), True)[1],
            on_select_step=lambda p, st, live: step_calls.append((p, st, live)),
        )
        win._tick()
        self.assertFalse(win.btn_sync.isHidden())
        self.assertTrue(win.btn_sync.isCheckable())
        self.assertEqual(win.btn_sync.text(), "实时同步")

        # 未点击「主窗口」或「实时同步」前，选步不会误触主窗口跳转
        win.select_opt_step(1)
        self.assertEqual(step_calls, [])
        win.select_opt_step(None)

        # 点击开启持续实时同步：立即同步一次，并建立主窗口帧联动
        win.btn_sync.click()
        self.assertTrue(win._live_sync)
        self.assertTrue(win._linked_to_main)
        self.assertEqual(
            [os.path.normcase(os.path.realpath(c[0])) for c in sync_calls],
            [os.path.normcase(os.path.realpath(out))],
        )
        win.select_opt_step(2)
        self.assertEqual(len(step_calls), 1)
        self.assertEqual(step_calls[-1][1:], (2, True))

        # 实时同步开启期间产生新步（超过节流间隔）：自动持续同步
        win._last_live_sync_ts = 0.0
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(
                "\nGEOMETRY OPTIMIZATION CYCLE   3\n"
                "FINAL SINGLE POINT ENERGY     -75.290000\n"
            )
        win._tick()
        self.assertEqual(len(sync_calls), 2)
        self.assertEqual(sync_calls[-1][1], 2)

        # 再次点击关闭实时同步后，新数据不再自动刷主窗口，但选步仍保持联动（live_sync=False）
        win.btn_sync.click()
        self.assertFalse(win._live_sync)
        win.select_opt_step(3)
        self.assertEqual(step_calls[-1][1:], (3, False))
        win.close()
        del win
        app.processEvents()

    def test_header_two_row_fallback_and_scf_convergence_hlines(self):
        import math
        from PySide6.QtWidgets import QApplication
        from modules.job_runner import JobRunnerWindow

        app = QApplication.instance() or QApplication([])
        scf_tol_out = """                         Program Version 6.1.1  - RELEASE -
|  1> ! B3LYP def2-SVP COPT TightSCF
Convergence Tolerance:
 Energy Change          TolE            ....  1.000e-08 Eh
 Max. Density Change    TolMaxP         ....  1.000e-07
 RMS Density Change     TolRMSP         ....  5.000e-09
 Orbital Gradient       TolG            ....  1.000e-05
 DIIS Error             TolErr          ....  5.000e-07
         *************************************************************
         *                GEOMETRY OPTIMIZATION CYCLE   1            *
         *************************************************************
----------------------------------------D-I-I-S--------------------------------------------
Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     DIISErr   Damp  Time(sec)
    1    -150.1000000000000000     0.00e+00  4.20e-02  1.10e-01  1.80e-01  0.700   0.3
    2    -150.1250000000000000    -2.50e-02  1.50e-06  4.20e-05  6.20e-05  0.700   0.3
---------------------------------------S-O-S-C-F--------------------------------------
Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     MaxGrad    Time(sec)
    3    -150.1250000100000000    -1.00e-08  1.10e-09  3.20e-08  8.50e-06     0.4
               *           SCF CONVERGED AFTER   3 CYCLES          *
FINAL SINGLE POINT ENERGY      -150.125000010000
TOTAL RUN TIME: 0 days 1 hours 36 minutes 49 seconds 0 msec
****ORCA TERMINATED NORMALLY****
"""
        long_name = "B_Fp0003_Catalyst_Complex_COPT.out"
        out_p = self._write(long_name, scf_tol_out)
        win = JobRunnerWindow(
            out_p,
            auto_start=False,
            on_open_result=lambda p: None,
            on_sync_result=lambda p, t=None: True,
        )
        win.resize(880, 600)
        win._tick()
        win.select_opt_step(1)
        win._relayout_header()

        # 1) 文件名过长且含完成耗时与步骤胶囊时自动切换为双行顶栏并加高到 >=68px
        #    （不同平台字体度量下，880px 可能折入状态行或整条导航栏，均属多行回退）
        self.assertTrue(win._hdr_two_row or win._wrapped_nav)
        two_row_h = win._hdr_frame.height()
        self.assertGreaterEqual(two_row_h, 68)
        if win._hdr_two_row:
            self.assertFalse(win._hdr_sub_wrap.isHidden())

        # 宽屏（1560px）下自动恢复为单行紧凑顶栏
        win.resize(1560, 600)
        win._relayout_header()
        self.assertFalse(win._hdr_two_row)
        self.assertFalse(win._wrapped_nav)
        self.assertLess(win._hdr_frame.height(), two_row_h)
        self.assertGreaterEqual(win._hdr_frame.height(), 50)

        # TolE concerns adjacent iterations, not the difference to the final one.
        self.assertEqual(win._scf_energy_plot._hlines, [])

        self.assertEqual(len(win._scf_de_plot._hlines), 1)
        self.assertAlmostEqual(win._scf_de_plot._hlines[0][0], math.log10(1e-8), places=5)
        self.assertTrue(win._scf_de_plot._hlines[0][3])

        self.assertEqual(len(win._scf_dp_plot._hlines), 2)
        dp_ys = sorted(h[0] for h in win._scf_dp_plot._hlines)
        self.assertAlmostEqual(dp_ys[0], math.log10(5e-9), places=5)
        self.assertAlmostEqual(dp_ys[1], math.log10(1e-7), places=5)

        self.assertEqual(len(win._scf_res_plot._hlines), 2)
        res_ys = sorted(h[0] for h in win._scf_res_plot._hlines)
        self.assertAlmostEqual(res_ys[0], math.log10(5e-7), places=5)
        self.assertAlmostEqual(res_ys[1], math.log10(1e-5), places=5)

        win.close()
        del win
        app.processEvents()

    def test_runner_window_from_inp_no_launch(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from modules.job_runner import JobRunnerWindow
        inp = self._write("job.inp", "! B3LYP def2-SVP Opt\n* xyz 0 1\nO 0 0 0\n*\n")
        win = JobRunnerWindow(inp, auto_start=False)
        # 未自动启动：不产生 Popen
        self.assertIsNone(win._proc)
        self.assertFalse(hasattr(win, "btn_start"))
        self.assertFalse(hasattr(win, "btn_stop"))
        self.assertTrue(win.btn_run_toggle.isEnabled())
        self.assertEqual(win.btn_run_toggle.text(), "启动")
        self.assertEqual(win.btn_run_toggle.objectName(), "jmPrimaryBtn")
        win._is_running = lambda: True
        win._sync_buttons()
        self.assertTrue(win.btn_run_toggle.isEnabled())
        self.assertEqual(win.btn_run_toggle.text(), "停止")
        self.assertEqual(win.btn_run_toggle.objectName(), "jmDangerBtn")
        win._is_running = lambda: False
        win._sync_buttons()
        win.close()
        del win
        app.processEvents()

    def test_cockpit_opt_cycles_scf_spin_and_tabs(self):
        """验证新监控台完整解析多轮几何优化收敛表、信赖半径、SCF 算法切换、自旋污染及全部 5 视图。"""
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from modules.job_runner import JobRunnerWindow

        rich_opt = """                         Program Version 6.1.1  - RELEASE -
|  1> ! B3LYP def2-SVP Opt Freq PAL4
|  2> %maxcore 2048
Number of atoms                         ....    12
Total Charge           Charge           ....     0
Multiplicity           Mult             ....     2
         *************************************************************
         *                GEOMETRY OPTIMIZATION CYCLE   1            *
         *************************************************************
----------------------------------------D-I-I-S--------------------------------------------
Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     DIISErr   Damp  Time(sec)
    1    -150.1000000000000000     0.00e+00  4.20e-02  1.10e-01  1.80e-01  0.700   0.3
    2    -150.1250000000000000    -2.50e-02  1.50e-02  4.20e-02  6.20e-02  0.700   0.3
---------------------------------------S-O-S-C-F--------------------------------------
Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     MaxGrad    Time(sec)
    3    -150.1300000000000000    -5.00e-03  1.10e-03  3.20e-03  8.50e-04     0.4
               *           SCF CONVERGED AFTER   3 CYCLES          *
Expectation value of <S**2>     :     0.785000
Ideal value S*(S+1) for S=0.5   :     0.750000
Deviation                       :     0.035000
FINAL SINGLE POINT ENERGY      -150.130000000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         Energy change      -0.0040000000            0.0000050000      NO
         RMS gradient        0.0025000000            0.0001000000      NO
         MAX gradient        0.0060000000            0.0003000000      NO
         RMS step            0.0080000000            0.0020000000      NO
         MAX step            0.0150000000            0.0040000000      NO
         ........................................................
Current trust radius                             ....   0.3000
         *************************************************************
         *                GEOMETRY OPTIMIZATION CYCLE   2            *
         *************************************************************
----------------------------------------D-I-I-S--------------------------------------------
Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     DIISErr   Damp  Time(sec)
    1    -150.1320000000000000     0.00e+00  2.00e-03  6.00e-03  9.00e-03  0.700   0.2
    2    -150.1355000000000000    -3.50e-03  3.00e-04  9.00e-04  1.20e-03  0.000   0.2
---------------------------------------S-O-S-C-F--------------------------------------
Iteration    Energy (Eh)           Delta-E    RMSDP     MaxDP     MaxGrad    Time(sec)
    3    -150.1355010000000000    -1.00e-06  1.00e-05  3.00e-05  2.00e-05     0.2
               *           SCF CONVERGED AFTER   3 CYCLES          *
FINAL SINGLE POINT ENERGY      -150.135501000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         Energy change      -0.0000010000            0.0000050000      YES
         RMS gradient        0.0000300000            0.0001000000      YES
         MAX gradient        0.0000900000            0.0003000000      YES
         RMS step            0.0005000000            0.0020000000      YES
         MAX step            0.0012000000            0.0040000000      YES
         ........................................................
New trust radius                                 ....   0.4500
                    *** THE OPTIMIZATION HAS CONVERGED ***
Warning: RI is on but no J-basis has been assigned.
Maximum memory used throughout the entire LEANSCF-calculation: 128.4 MB
Maximum memory used throughout the entire GRAD-calculation: 215.8 MB
"""
        s = parse_snapshot(rich_opt)
        self.assertEqual(len(s["opt_cycles"]), 2)
        self.assertEqual(s["opt_cycles"][0]["converged_count"], 0)
        self.assertEqual(s["opt_cycles"][1]["converged_count"], 5)
        self.assertTrue(s["opt_cycles"][1]["all_converged"])
        self.assertAlmostEqual(s["opt_cycles"][0]["trust_radius"], 0.30, places=3)
        self.assertAlmostEqual(s["opt_cycles"][1]["trust_radius"], 0.45, places=3)
        self.assertAlmostEqual(s["opt_cycles"][1]["criteria"]["rms_grad"]["ratio"], 0.30, places=3)
        self.assertEqual(len(s["scf_history"]), 2)
        self.assertEqual([r["algo"] for r in s["scf"]], ["DIIS", "DIIS", "SOSCF"])
        self.assertAlmostEqual(s["spin"]["s2"], 0.785, places=3)
        self.assertEqual(s["job_meta"]["nprocs"], 4)
        self.assertAlmostEqual(s["job_meta"]["maxcore_mb"], 2048.0)
        self.assertGreaterEqual(len(s["warnings"]), 1)

        out = self._write("rich_opt.out", rich_opt)
        win = JobRunnerWindow(out, auto_start=False)
        win._tick()
        self.assertEqual(win._active_tab, "opt")
        self.assertEqual(len(win.energy_plot.energies), 2)
        self.assertEqual(len(win._opt_plots), 5)
        for key in ("energy_change", "rms_grad", "max_grad", "rms_step", "max_step"):
            self.assertEqual(len(win._opt_plots[key]._pts), 2)

        # 选中第 1 步：全部 6 图同步选中第 1 步，且 SCF 同步切换至第 1 步对应的 SCF 块
        win.select_opt_step(1)
        self.assertEqual(win.energy_plot._selected_x, 1.0)
        for plt in win._opt_plots.values():
            self.assertEqual(plt._selected_x, 1.0)
        self.assertEqual(win._scf_block_idx, 0)
        self.assertAlmostEqual(win._scf_energy_plot._rows[-1]["energy"], -150.130, places=3)
        self.assertIn("#1", win._card_energy.lbl_val.text())
        self.assertEqual(win._opt_cards["rms_grad"].lbl_badge.text(), "NO")

        # 切换选中第 2 步：全部 6 图与 SCF 同步切至第 2 步
        win.select_opt_step(2)
        self.assertEqual(win._scf_block_idx, 1)
        self.assertAlmostEqual(win._scf_energy_plot._rows[-1]["energy"], -150.135501, places=5)
        self.assertEqual(win._opt_cards["rms_grad"].lbl_badge.text(), "YES")

        # 取消选中回到最新
        win.select_opt_step(None)
        self.assertIsNone(win.energy_plot._selected_x)
        self.assertIsNone(win._scf_block_idx)

        for tab_key in ("opt", "scf", "resources", "log"):
            win._switch_view(tab_key)
            app.processEvents()
        win.close()
        del win
        app.processEvents()

        # 纯单点任务自动隐藏「几何优化」并默认展示 SCF 迭代
        sp_out = self._write("pure_sp.out", "|  1> ! B3LYP def2-SVP\n" + SCF_TEXT + "FINAL SINGLE POINT ENERGY -75.275959\n")
        win_sp = JobRunnerWindow(sp_out, auto_start=False)
        self.assertEqual(win_sp._active_tab, "scf")
        self.assertTrue(win_sp._nav_btns["opt"].isHidden())
        self.assertNotIn("opt", win_sp._visible_nav_keys)
        # 关窗后重新 show 必须恢复计时器不冻结
        win_sp.close()
        self.assertFalse(win_sp._timer.isActive())
        win_sp.show()
        app.processEvents()
        self.assertTrue(win_sp._timer.isActive())
        win_sp.close()
        del win_sp
        app.processEvents()

    def test_utf16_one_byte_initial_read_and_incremental_parser_parity(self):
        # 1) UTF-16 文件首包只读到 1 字节时不能误锁为 UTF-8
        fd, path = tempfile.mkstemp(suffix=".out")
        os.close(fd)
        raw = OPT_OUT.encode("utf-16")
        try:
            with open(path, "wb") as fh:
                fh.write(raw[:1])
            mon = OutMonitor(path)
            self.assertTrue(mon.read_new())
            self.assertIsNone(mon._encoding)
            with open(path, "ab") as fh:
                fh.write(raw[1:])
            self.assertTrue(mon.read_new())
            self.assertEqual(mon._encoding, "utf-16")
            s_inc = mon.snapshot(include_details=False)
            s_full = parse_snapshot(OPT_OUT, include_details=True)
            self.assertEqual(s_inc["energies"], s_full["energies"])
            self.assertEqual(s_inc["scf_iterations"], s_full["scf_iterations"])
            self.assertEqual(s_inc["terminated"], s_full["terminated"])
            self.assertEqual(s_inc["converged"], s_full["converged"])
            self.assertEqual(s_inc["version"], s_full["version"])
            self.assertEqual(s_inc["memory"], s_full["memory"])
        finally:
            os.unlink(path)

        # 2) 按任意小分片流式喂入与全量解析核心字段完全一致
        fd2, path2 = tempfile.mkstemp(suffix=".out")
        os.close(fd2)
        try:
            mon2 = OutMonitor(path2)
            raw_u8 = OPT_OUT.encode("utf-8")
            with open(path2, "wb") as fh:
                pass
            for pos in range(0, len(raw_u8), 37):
                with open(path2, "ab") as fh:
                    fh.write(raw_u8[pos:pos + 37])
                mon2.read_new()
                mon2.snapshot(include_details=False)
            s_stream = mon2.snapshot(include_details=False)
            s_ref = parse_snapshot(OPT_OUT, include_details=True)
            self.assertEqual(s_stream["energies"], s_ref["energies"])
            self.assertEqual(s_stream["scf_iterations"], s_ref["scf_iterations"])
            self.assertEqual(len(s_stream["scf_blocks"]), len(s_ref["scf_blocks"]))
            self.assertEqual(s_stream["terminated"], s_ref["terminated"])
        finally:
            os.unlink(path2)

    def test_incremental_no_phantom_cycle_restart_crlf_and_truncate(self):
        from modules.job_runner.parser import _IncrementalCoreParser

        # 1) Mid-cycle snapshot() polling must NOT mutate state or spawn phantom cycles
        inc = _IncrementalCoreParser()
        part1 = (
            "Program Version 6.1.1\n"
            "| 1> ! B3LYP def2-SVP Opt\n"
            "****END OF INPUT****\n"
            "GEOMETRY OPTIMIZATION CYCLE 1\n"
            "FINAL SINGLE POINT ENERGY -100.100000\n"
            "Geometry convergence\n"
            "Energy change   -0.010000  0.000005  NO\n"
            "RMS gradient     0.002000  0.000100  NO\n"
            "........................................\n"
            "GEOMETRY OPTIMIZATION CYCLE 2\n"
            "FINAL SINGLE POINT ENERGY -100.120000\n"
        )
        inc.feed(part1)
        mid = inc.snapshot()
        self.assertEqual(len(mid["opt_cycles"]), 2)
        # Polling mid-cycle before Geometry convergence arrives
        part2 = (
            "Geometry convergence\n"
            "Energy change   -0.020000  0.000005  NO\n"
            "RMS gradient     0.000050  0.000100  YES\n"
            "........................................\n"
            "ORCA TERMINATED NORMALLY\n"
        )
        inc.feed(part2)
        after = inc.snapshot()
        self.assertEqual(len(after["opt_cycles"]), 2)
        self.assertTrue(after["terminated"])

        # 2) Appended restarted job resets terminated flag
        inc.feed("Program Version 6.1.1\n| 1> ! PBE0 def2-TZVP Opt\n****END OF INPUT****\n")
        restarted = inc.snapshot()
        self.assertFalse(restarted["terminated"])
        self.assertIn("PBE0", restarted["route"] or "")

        # 3) Split \r\n across chunk boundaries
        inc_cr = _IncrementalCoreParser()
        inc_cr.feed("FINAL SINGLE POINT ENERGY -76.100\r")
        inc_cr.feed("\nFINAL SINGLE POINT ENERGY -76.200\r\n")
        self.assertEqual(inc_cr.snapshot()["energies"], [-76.1, -76.2])

        # 4) Truncate-to-zero returns True and resets OutMonitor
        fd, path = tempfile.mkstemp(suffix=".out")
        os.close(fd)
        try:
            with open(path, "wb") as fh:
                fh.write(OPT_OUT.encode("utf-8"))
            mon = OutMonitor(path)
            self.assertTrue(mon.read_new())
            self.assertEqual(mon.snapshot(include_details=False)["n_energy"], 3)
            with open(path, "wb") as fh:
                pass  # truncate to 0 bytes
            self.assertTrue(mon.read_new())
            self.assertEqual(mon.text, "")
            self.assertEqual(mon.snapshot(include_details=False)["n_energy"], 0)
        finally:
            os.unlink(path)

    def test_resource_monitor_reports_separate_disk_read_and_write(self):
        from unittest import mock
        from PySide6.QtWidgets import QApplication
        from .charts import ResourceLinePlot
        from .runner import JobResourceMonitor

        mon = JobResourceMonitor()
        q1 = {
            "create_100ns": 1001, "cpu_sec": 2.0, "private_mb": 256.0, "ws_mb": 260.0,
            "read_bytes": 10 * 1024 * 1024, "write_bytes": 5 * 1024 * 1024,
        }
        q2 = {
            "create_100ns": 1001, "cpu_sec": 4.0, "private_mb": 300.0, "ws_mb": 305.0,
            "read_bytes": 30 * 1024 * 1024, "write_bytes": 15 * 1024 * 1024,
        }
        q3_child = {
            "create_100ns": 2002, "cpu_sec": 1.0, "private_mb": 180.0, "ws_mb": 190.0,
            "read_bytes": 8 * 1024 * 1024, "write_bytes": 4 * 1024 * 1024,
        }
        with mock.patch.object(
            mon, "_collect_tree_pids",
            side_effect=[{999: "orca.exe"}, {999: "orca.exe"}, {1000: "orca_scf_mpi.exe"}],
        ), \
             mock.patch("modules.job_runner.runner._query_process", side_effect=[q1, q2, q3_child]), \
             mock.patch("time.monotonic", side_effect=[100.0, 102.0, 104.0]):
            r1 = mon.sample(root_pid=999)
            r2 = mon.sample(root_pid=999)
            r3 = mon.sample(root_pid=999)
        self.assertAlmostEqual(r1["orca_disk_read_total_mb"], 10.0, places=2)
        self.assertAlmostEqual(r1["orca_disk_write_total_mb"], 5.0, places=2)
        self.assertAlmostEqual(r2["orca_disk_read_mb_s"], 10.0, places=1)
        self.assertAlmostEqual(r2["orca_disk_write_mb_s"], 5.0, places=1)
        self.assertAlmostEqual(r2["processes"][0]["disk_read_mb_s"], 10.0, places=1)
        self.assertAlmostEqual(r2["processes"][0]["disk_write_mb_s"], 5.0, places=1)
        # 旧子进程退出后累计读写量保持单调累加（30 + 8 = 38 MB 读, 15 + 4 = 19 MB 写）
        self.assertAlmostEqual(r3["orca_disk_read_total_mb"], 38.0, places=2)
        self.assertAlmostEqual(r3["orca_disk_write_total_mb"], 19.0, places=2)

        # 验证四线双轴 ORCA 磁盘图表（读速/写速左轴 + 累计读/累计写右轴）
        QApplication.instance() or QApplication([])
        plt = ResourceLinePlot("disk_io")
        plt.append_point(0.0, 10.0, 5.0, 10.0, 5.0)
        plt.append_point(2.0, 12.0, 6.0, 34.0, 17.0)
        self.assertEqual(len(plt._series), 4)
        self.assertEqual([s.y_axis for s in plt._series], [1, 1, 2, 2])
        self.assertTrue(plt._has_y2())
        plt.close()

    def test_disk_io_excludes_mpi_daemons_and_subtracts_external_baseline(self):
        from unittest import mock
        from .runner import JobResourceMonitor

        # 1) smpd.exe / mpiexec.exe 历史海量管道字节不得污染 ORCA 磁盘统计
        mon = JobResourceMonitor()
        q_orca = {
            "create_100ns": 5001, "cpu_sec": 1.0, "private_mb": 120.0, "ws_mb": 130.0,
            "read_bytes": 12 * 1024 * 1024, "write_bytes": 6 * 1024 * 1024,
        }
        q_smpd = {
            "create_100ns": 100, "cpu_sec": 50.0, "private_mb": 20.0, "ws_mb": 25.0,
            "read_bytes": 80 * 1024 * 1024 * 1024, "write_bytes": 60 * 1024 * 1024 * 1024,
        }
        with mock.patch.object(
            mon, "_collect_tree_pids",
            side_effect=[{10: "smpd.exe", 20: "orca_scf_mpi.exe"}, {}],
        ), \
             mock.patch("modules.job_runner.runner._query_process", side_effect=[q_smpd, q_orca]), \
             mock.patch("time.monotonic", side_effect=[10.0, 12.0]):
            r1 = mon.sample(root_pid=20)
            r2 = mon.sample(root_pid=20)
        self.assertAlmostEqual(r1["orca_disk_read_total_mb"], 12.0, places=2)
        self.assertAlmostEqual(r1["orca_disk_write_total_mb"], 6.0, places=2)
        # smpd 退出树后历史 80 GB 绝不能并入 _retired_read_bytes
        self.assertAlmostEqual(r2["orca_disk_read_total_mb"], 12.0, places=2)
        self.assertAlmostEqual(r2["orca_disk_write_total_mb"], 6.0, places=2)

        # 2) 外部半途接入已运行进程时自动扣除初始基线
        mon_ext = JobResourceMonitor()
        ext_t1 = {
            "create_100ns": 777, "cpu_sec": 10.0, "private_mb": 200.0, "ws_mb": 210.0,
            "read_bytes": 500 * 1024 * 1024, "write_bytes": 300 * 1024 * 1024,
        }
        ext_t2 = {
            "create_100ns": 777, "cpu_sec": 12.0, "private_mb": 200.0, "ws_mb": 210.0,
            "read_bytes": 516 * 1024 * 1024, "write_bytes": 308 * 1024 * 1024,
        }
        with mock.patch.object(
            mon_ext, "_collect_tree_pids",
            side_effect=[{88: "orca_scf.exe"}, {88: "orca_scf.exe"}, {}],
        ), \
             mock.patch("modules.job_runner.runner._query_process", side_effect=[ext_t1, ext_t2]), \
             mock.patch("time.monotonic", side_effect=[1.0, 3.0, 5.0]):
            e1 = mon_ext.sample(monitor_external_orca=True)
            e2 = mon_ext.sample(monitor_external_orca=True)
            e3 = mon_ext.sample(monitor_external_orca=True)
        self.assertAlmostEqual(e1["orca_disk_read_total_mb"], 0.0, places=2)
        self.assertAlmostEqual(e2["orca_disk_read_total_mb"], 16.0, places=2)
        self.assertAlmostEqual(e3["orca_disk_read_total_mb"], 16.0, places=2)

    def test_mem_dual_line_scf_log_and_auto_open_on_finish(self):
        from PySide6.QtWidgets import QApplication
        from . import JobRunnerWindow
        from .charts import ResourceLinePlot, ScfSinglePlot

        app = QApplication.instance() or QApplication([])

        # 1) 内存占用双线同屏（整机% 左轴 + ORCA MB 右轴）
        mem_plt = ResourceLinePlot("mem")
        mem_plt.append_point(0.0, 42.0, 512.0)
        mem_plt.append_point(1.0, 45.0, 768.0)
        self.assertEqual(len(mem_plt._series), 2)
        self.assertEqual([s.y_axis for s in mem_plt._series], [1, 2])
        self.assertTrue(mem_plt._has_y2())
        self.assertTrue(mem_plt._show_legend)
        mem_plt.close()

        # 2) SCF 能量纵轴采用 log_sci 对数刻度
        scf_e = ScfSinglePlot("energy")
        scf_e.update_scf([
            {"iter": 1, "energy": -76.100, "algo": "DIIS"},
            {"iter": 2, "energy": -76.350, "algo": "DIIS"},
            {"iter": 3, "energy": -76.355, "algo": "SOSCF"},
        ])
        self.assertEqual(scf_e._y_mode, "log_sci")
        self.assertEqual(len(scf_e._series), 1)
        self.assertIsNotNone(scf_e._zero_end_pt)
        self.assertGreater(scf_e._series[0].ys[0], scf_e._series[0].ys[1])
        scf_e.close()

        # 3) 正在运行的计算完成后自动打开/同步 .out，且完成胶囊呈醒目勾选状态
        partial_out = self._write("live_run.out", "|  1> ! B3LYP def2-SVP Opt\n" + SCF_TEXT)
        synced = []
        win = JobRunnerWindow(partial_out, auto_start=False, on_sync_result=lambda p: (synced.append(p), True)[1])
        self.assertEqual(synced, [])
        with open(partial_out, "a", encoding="utf-8") as fh:
            fh.write("\n****ORCA TERMINATED NORMALLY****\n")
        win._tick()
        self.assertEqual(len(synced), 1)
        self.assertIn("已完成", win._lbl_status_pill.text())
        # 后续 tick 不重复触发自动打开
        win._tick()
        self.assertEqual(len(synced), 1)
        win.close()
        del win
        app.processEvents()

    def test_read_backlog_is_coalesced_and_cancelled_on_close(self):
        from PySide6.QtWidgets import QApplication
        from . import JobRunnerWindow
        from unittest.mock import patch
        app = QApplication.instance() or QApplication([])
        path = self._write("backlog.out", "long log line\n" * 10000)
        pending = []
        with patch("modules.job_runner.ui.run_in_background",
                   side_effect=lambda fn, **kw: pending.append((fn, kw["on_done"]))):
            win = JobRunnerWindow(path, auto_start=False)
            win._tick()
            self.assertEqual(len(pending), 1)
            self.assertEqual(win._monitor.offset, 0)
            win.close()
            read, ready = pending[0]
            ready(read(), None)
            self.assertEqual(win._monitor.offset, 0)
        app.processEvents()

    def test_ring_log_above_6000_lines_caps_at_4000_blocks_with_full_search(self):
        from PySide6.QtWidgets import QApplication
        from . import JobRunnerWindow

        app = QApplication.instance() or QApplication([])
        initial = "|  1> ! B3LYP def2-SVP Opt\n" + "\n".join(
            f"LOG_LINE_{i:05d} MARKER_EARLY" if i == 42 else f"LOG_LINE_{i:05d}"
            for i in range(1, 3201)
        ) + "\n"
        log_path = self._write("huge_ring.out", initial)
        win = JobRunnerWindow(log_path, auto_start=False)
        win._switch_view("log")
        self.assertLessEqual(win._log_view.document().blockCount(), 4000)

        # Append two more batches pushing total > 6,500 lines via incremental O(ΔN) cursor insert
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(f"LOG_LINE_{i:05d}" for i in range(3201, 5001)) + "\n")
        win._tick()
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(f"LOG_LINE_{i:05d}" for i in range(5001, 6501)) + "\n")
        win._tick()

        self.assertLessEqual(win._log_view.document().blockCount(), 4000)
        from PySide6.QtTest import QTest

        def wait_for_line(token):
            # Search is debounced. A simultaneous poll holds the reader until
            # the next snapshot, so processing a single Qt event is insufficient.
            for _ in range(500):
                if win._reading is None and not win._log_debounce.isActive():
                    if not win._log_view.document().find(token).isNull():
                        break
                QTest.qWait(10)
            self.assertIsNone(win._reading)
            self.assertIn(token, win._log_view.toPlainText())
            self.assertLessEqual(win._log_view.document().blockCount(), 4000)

        wait_for_line("LOG_LINE_06500")
        self.assertNotIn("LOG_LINE_00042", win._log_view.toPlainText())
        win._log_search.setText("marker_early")
        wait_for_line("LOG_LINE_00042")
        self.assertNotIn("LOG_LINE_06500", win._log_view.toPlainText())
        # Clear while a read is outstanding, even on fast machines.
        win._tick()
        win._log_search.clear()
        wait_for_line("LOG_LINE_06500")
        self.assertNotIn("LOG_LINE_00042", win._log_view.toPlainText())

        win.close()
        del win
        app.processEvents()

    def test_multitask_irc_scan_neb_freq_tddft_md_windows(self):
        from PySide6.QtWidgets import QApplication
        from . import JobRunnerWindow

        app = QApplication.instance() or QApplication([])

        # 1) IRC
        irc_out = self._write(
            "irc.out",
            "|  1> ! B3LYP def2-SVP IRC\n"
            "                 *  ORCA IRC CALCULATION  *\n"
            "  Tolerance on maximum gradient .... 2.000e-03\n"
            "  Tolerance on RMS gradient     .... 5.000e-04\n"
            "                 * IRC PATH SUMMARY *\n"
            "  Step    E(Eh)        dE(kcal/mol)  Max(|G|)    RMS(G)\n"
            "   1    -100.010000    -6.28        0.008000    0.003000\n"
            "   0    -100.000000     0.00        0.001000    0.000300 <= TS\n"
            "   1    -100.015000    -9.41        0.004000    0.001200\n",
        )
        w_irc = JobRunnerWindow(irc_out, auto_start=False)
        self.assertEqual(w_irc._active_tab, "irc")
        self.assertIn("irc", w_irc._visible_nav_keys)
        self.assertEqual(w_irc._irc_table.rowCount(), 3)
        self.assertGreater(len(w_irc._irc_energy_plot._series), 0)
        w_irc.select_irc_step(2)
        self.assertEqual(w_irc._selected_irc_step, 2)
        w_irc.close()

        # 2) Relaxed Scan + inner-opt step selection
        rscan_out = self._write(
            "rscan.out",
            "|  1> ! B3LYP def2-SVP Opt\n"
            "|  2> %geom Scan B 0 1 = 1.0, 1.4, 2 end end\n"
            "         *     RELAXED SURFACE SCAN STEP   1     *\n"
            "  B(   1,   0) :   1.00000000\n"
            "         *                GEOMETRY OPTIMIZATION CYCLE   1            *\n"
            "          MAX gradient    0.002000      0.000300     NO\n"
            "          RMS gradient    0.000500      0.000100     NO\n"
            "FINAL SINGLE POINT ENERGY     -76.100000\n"
            "         *** THE OPTIMIZATION HAS CONVERGED ***\n"
            "         *     RELAXED SURFACE SCAN STEP   2     *\n"
            "  B(   1,   0) :   1.40000000\n"
            "         *                GEOMETRY OPTIMIZATION CYCLE   1            *\n"
            "          MAX gradient    0.000100      0.000300     YES\n"
            "          RMS gradient    0.000050      0.000100     YES\n"
            "FINAL SINGLE POINT ENERGY     -76.120000\n"
            "         *** THE OPTIMIZATION HAS CONVERGED ***\n",
        )
        w_rscan = JobRunnerWindow(rscan_out, auto_start=False)
        self.assertEqual(w_rscan._active_tab, "scan")
        self.assertEqual(w_rscan._nav_btns["scan"].text(), "柔性扫描")
        self.assertEqual(w_rscan._scan_sub_stack.currentIndex(), 0)
        self.assertEqual(w_rscan._scan_table.rowCount(), 2)
        w_rscan.select_scan_step(1)
        self.assertEqual(w_rscan._selected_scan_step, 1)
        self.assertIn("第 1 步", w_rscan._card_scan_sub.lbl_sub.text())
        w_rscan.close()

        # 3) Rigid Scan
        rigid_out = self._write(
            "rigid_scan.out",
            "|  1> ! B3LYP def2-SVP\n"
            "|  2> %paras R = 1.0, 1.5, 2 end\n"
            "                 *     RELAXED/RIGID COORDINATE SCAN     *\n"
            "The Calculated Surface using the 'Actual Energy'\n"
            "   1.00000000   -76.100000\n"
            "   1.50000000   -76.115000\n",
        )
        w_rigid = JobRunnerWindow(rigid_out, auto_start=False)
        self.assertEqual(w_rigid._active_tab, "scan")
        self.assertEqual(w_rigid._nav_btns["scan"].text(), "刚性扫描")
        self.assertEqual(w_rigid._scan_sub_stack.currentIndex(), 1)
        self.assertEqual(w_rigid._scan_table.rowCount(), 2)
        w_rigid.close()

        # 4) NEB-TS + NumFreq
        neb_out = self._write(
            "neb.out",
            "|  1> ! B3LYP def2-SVP NEB-TS NumFreq\n"
            "Convergence thresholds: Max(|Fp|) = 1.000e-03 RMS(Fp) = 5.000e-04 Max(|FCI|) = 5.000e-04 RMS(FCI) = 2.000e-04\n"
            "LBFGS    1     2     0.015000    0.002000   0.001000   0.100   0.001500   0.000600\n"
            "                 PATH SUMMARY FOR NEB-TS\n"
            "Image     E(Eh)        dE(kcal/mol)  Max(|Fp|)  RMS(Fp)\n"
            "  0    -100.000000       0.00        0.00010    0.00005\n"
            " TS    -99.980000       12.55        0.00020    0.00008  <= TS\n"
            "  2    -100.010000      -6.28        0.00010    0.00004\n"
            "VIBRATIONAL FREQUENCIES\n"
            "   6:   -450.25 cm**-1\n"
            "   7:    820.40 cm**-1\n"
            "The total number of vibrations considered is 2\n"
            "IR SPECTRUM\n"
            " Mode   freq       eps      Int      T**2         TX        TY        TZ\n"
            "   6:  -450.25   0.0010    85.00  0.010000  ( 0.00  0.00  0.10)\n"
            "   7:   820.40   0.0020   140.00  0.020000  ( 0.10  0.00  0.00)\n",
        )
        w_neb = JobRunnerWindow(neb_out, auto_start=False)
        self.assertEqual(w_neb._active_tab, "neb")
        self.assertIn("neb", w_neb._visible_nav_keys)
        self.assertIn("freq", w_neb._visible_nav_keys)
        self.assertEqual(w_neb._neb_table.rowCount(), 3)
        w_neb._switch_view("freq")
        app.processEvents()
        self.assertFalse(hasattr(w_neb, "_freq_table"))
        self.assertFalse(hasattr(w_neb, "_freq_ir_plot"))
        self.assertTrue(w_neb._freq_charts.isHidden())
        response = parse_snapshot("! Freq\nITERATION 8: ||err||_max = 3.3323e-04 (15.0 sec 30/63 done)\n")
        w_neb._update_freq(response)
        self.assertEqual(w_neb._freq_progress.maximum(), 63)
        self.assertEqual(w_neb._freq_progress.value(), 30)
        self.assertEqual(w_neb._cp_error._xs, [8.])
        self.assertEqual(w_neb._cp_time._series[0].ys, [15.])
        self.assertFalse(w_neb._freq_charts.isHidden())
        numerical = "! NumFreq\nORCA NUMERICAL FREQUENCIES\n<< Calculating gradient on displaced geometry 12 (of 12) >>\n"
        w_neb._update_freq(parse_snapshot(numerical))
        self.assertTrue(w_neb._freq_charts.isHidden())
        self.assertEqual(w_neb._freq_progress.value(), 11)
        self.assertEqual(w_neb._cp_time._series, [])
        w_neb._update_freq(parse_snapshot(numerical + "VIBRATIONAL FREQUENCIES\n"))
        self.assertEqual(w_neb._freq_progress.value(), 12)
        w_neb.close()

        # 5) Pure TD-DFT
        td_out = self._write(
            "tddft.out",
            "|  1> ! B3LYP def2-SVP\n"
            "|  2> %tddft nroots 2 end\n"
            "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS\n"
            "     0-1A  ->  1-1A   3.1000   25000.0   400.0   0.250000   0.1  0.0  0.0\n"
            "     0-1A  ->  2-1A   4.1328   33333.0   300.0   0.100000   0.0  0.1  0.0\n\n",
        )
        w_td = JobRunnerWindow(td_out, auto_start=False)
        self.assertEqual(w_td._active_tab, "tddft")
        self.assertEqual(w_td._tddft_table.rowCount(), 2)
        self.assertEqual(len(w_td._tddft_uv_plot._bars), 2)
        w_td.close()

        # 6) Pure MD
        md_out = self._write(
            "md.out",
            "|  1> ! B3LYP def2-SVP MD\n"
            "Starting MD loop for 10 steps\n"
            "Step | Sim. Time | Iter | t_Ener | t_Grad | Temp | E_Kin | E_Pot | E_Tot\n"
            "     | [fs] |      | [s] | [s] | [K] | [Hartree] | [Hartree] | [Hartree]\n"
            "   0   0.0   0.01  0.02  0.03   300.0   0.0050   -76.1000   -76.0950\n"
            "   1   1.0   0.01  0.02  0.03   305.0   0.0052   -76.1005   -76.0953\n"
            "Finished MD run\n",
        )
        w_md = JobRunnerWindow(md_out, auto_start=False)
        self.assertEqual(w_md._active_tab, "md")
        self.assertGreater(len(w_md._md_etot_plot._series), 0)
        self.assertGreater(len(w_md._md_temp_plot._series), 0)
        w_md.close()
        app.processEvents()

    def test_orca7_input_error_banner_ci_opt_and_smartscf(self):
        from .parser import parse_snapshot

        err_txt = (
            "Program Version 7.0.0  -  RELEASE   -\n"
            "            !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
            "                                 INPUT ERROR\n"
            "            UNRECOGNIZED OR DUPLICATED KEYWORD(S) IN SIMPLE INPUT LINE\n"
            "                       OPTCI\n"
            "            !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
            "[file orca_main/main_input_keywordline.cpp, line 14978]:\n"
        )
        snap = parse_snapshot(err_txt)
        self.assertEqual(snap.get("route") or "", "")
        self.assertTrue(snap["error_terminated"])

        ok_txt = (
            "Program Version 7.0.0  -  RELEASE   -\n"
            "|  1> ! B3LYP def2-SVP CI-OPT SmartSCF\n"
            "GEOMETRY OPTIMIZATION CYCLE   1\n"
            "FINAL SINGLE POINT ENERGY     -76.1234\n"
            "**** ORCA TERMINATED NORMALLY ****\n"
        )
        snap2 = parse_snapshot(ok_txt)
        self.assertEqual(snap2["task"], "opt")
        self.assertTrue(snap2["terminated"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
