"""Task identity, presentation, lifecycle and sample attribution with no real jobs."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QToolButton, QWidget

from core import i18n
from core.cluster_jobs import Job
from core.orca_scheduler import ScheduledJob
from core.ssh_monitor import SSHProfile, SSHError
from .monitor_hub import MonitorHub
from .output_owner import OutputOwner
from .parser import parse_snapshot
from .remote import RemoteOutput
from .runner import JobResourceMonitor
from .task_status import local_key, ssh_key, reading
from .ui import JobRunnerWindow


def trace(n, base=70):
    return "! HF Opt\n" + "".join(
        f"GEOMETRY OPTIMIZATION CYCLE {i}\n"
        f"FINAL SINGLE POINT ENERGY -{base}.{i:06d}\n"
        "Geometry convergence\nRMS step 1e-4 1e-3 YES\n.................\n"
        for i in range(1, n + 1)
    )


def sync(fn, *, on_done, **kwargs):
    on_done(fn(), None)


class TestTaskStatus(unittest.TestCase):
    def test_two_screens_use_visible_work_area_for_pinned_list(self):
        from .monitor_dock import MonitorDock

        left, right = QRect(-1280, -80, 1280, 750), QRect(0, 0, 1536, 816)
        self.assertEqual(
            MonitorDock.visible_area(QRect(-100, 25, 1050, 950), QPoint(-70, 390), [left, right]),
            QRect(0, 25, 950, 791),
        )
        self.assertEqual(
            MonitorDock.visible_area(QRect(-790, 25, 1400, 600), QPoint(-756, 390), [left, right]),
            QRect(-790, 25, 790, 600),
        )

    def test_overview_preserves_counts_on_long_cluster_names(self):
        from .monitor_dock import _Row

        source = "SSH · Slurm · " + "compute-" * 10 + "site.invalid"
        metrics = SimpleNamespace(horizontalAdvance=len)
        for width in (38, 26, 15):
            row = _Row._description(source, "Frequency analysis", "Solved 17/33", metrics, width)
            self.assertIn("17/33", row)
            self.assertLessEqual(len(row), width)
        self.assertIn("SSH", _Row._description(source, "NMR", "5 / 19", metrics, 18))
        self.assertEqual(_Row._description("Local", "SCF", "18", metrics, 70), "Local · SCF · 18")

    def test_identity_for_sibling_files_and_remote_accounts(self):
        self.assertEqual(local_key("t.inp"), local_key("t.out"))
        self.assertNotEqual(local_key("t.inp"), local_key("t.log"))
        host = SSHProfile("EXAMPLE.INVALID", "a", 22, "never-show-this")
        self.assertEqual(
            ssh_key(host, "~/molecule/test.out"),
            ssh_key(SSHProfile("example.invalid", "a"), "molecule/test.out"),
        )
        self.assertNotIn("never-show-this", str(ssh_key(host, "/test.out")))
        for other in (
            SSHProfile("example.invalid", "b"),
            SSHProfile("two.invalid", "a"),
            SSHProfile("example.invalid", "a", 2222),
        ):
            self.assertNotEqual(ssh_key(host, "/test.out"), ssh_key(other, "/test.out"))

    def test_one_step_no_invented_samples_and_frequency_not_a_job_percent(self):
        s = SimpleNamespace(
            remote=None,
            _proc=None,
            _last_snap=parse_snapshot(trace(1)),
            _started_at=1.0,
            _is_running=lambda: True,
            _result_ready=lambda _: False,
            is_inp=True,
            _last_res={},
        )
        self.assertEqual(len(reading(s).points), 1)
        s._last_snap = parse_snapshot("! Freq\nITERATION 5: ||err||_max = 0.3 (0.4 sec 17/33 done)\n")
        row = reading(s)
        self.assertIn("17/33", row.value)
        self.assertEqual(row.points, (0.3,))
        self.assertNotIn("%", row.mini)
        s._last_snap = parse_snapshot(
            "! NumFreq\nORCA NUMERICAL FREQUENCIES\n"
            "Calculating gradient on displaced geometry 5 (of 42)\n"
        )
        self.assertIn("4/42", reading(s).value)
        s._last_snap = parse_snapshot("! HF\nUNRECOGNIZED OR DUPLICATED KEYWORD\n")
        self.assertEqual(reading(s).state, "failed")
        self.assertEqual(s._last_snap["failure_detail"], "input")

    def test_external_resources_are_not_shared_across_jobs(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "a.out"
        path.touch()
        procs = [
            (10, 0, "orca.exe"),
            (11, 10, "orca_scf.exe"),
            (12, 0, "orca.exe"),
            (13, 12, "orca_scf.exe"),
        ]
        mon = JobResourceMonitor(output_path=path)
        with (
            patch("modules.job_runner.output_owner._matching_process", return_value={10}) as match,
            patch("modules.job_runner.runner._win32_snapshot_processes", return_value=procs),
            patch("modules.job_runner.runner._posix_snapshot_processes", return_value=procs),
        ):
            for _ in range(2):
                self.assertEqual(set(mon._collect_tree_pids(None, True)), {10, 11})
            match.assert_called_once()
            self.assertEqual(set(mon._collect_tree_pids(12, False)), {12, 13})
            mon._output_owner = OutputOwner(path)
            match.return_value = {10, 12}
            self.assertFalse(mon._collect_tree_pids(None, True))

    @unittest.skipUnless(os.name == "nt", "Windows Restart Manager")
    def test_windows_output_lock_query_on_temporary_file(self):
        from .output_owner import _windows_holders

        p = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test 1.out"
        with p.open("wb") as f:
            f.write(b"test")
            self.assertIn(os.getpid(), _windows_holders(p))
        self.assertNotIn(os.getpid(), _windows_holders(p))


class Workspace(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.owner = QMainWindow()
        self.host = QWidget()
        self.owner.setCentralWidget(self.host)
        self.owner.resize(850, 605)
        self.button = QToolButton(self.host)
        self.button.setGeometry(10, 414, 36, 36)
        self.owner.show()
        self.addCleanup(self.owner.close)
        self.hub = MonitorHub(self.owner, self.host, self.button, add_task=Mock(), on_release=Mock())
        self.addCleanup(self.hub.shutdown)
        self.enterContext(patch("modules.job_runner.ui.run_in_background", side_effect=sync))
        self.enterContext(patch("modules.job_runner.remote_ui.run_in_background", side_effect=sync))
        self.enterContext(patch.object(RemoteOutput, "pull", return_value=("mock", False)))
        self.enterContext(
            patch.object(JobResourceMonitor, "sample", return_value={"host_cpu_pct": 8.0})
        )

    def add(self, rel, text=None, **kw):
        path = self.temp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            path.write_text(text, encoding="utf-8")
        page = JobRunnerWindow(str(path), self.owner, managed=True, auto_start=False, **kw)
        item = self.hub.add(page)
        self.app.processEvents()
        page._timer.stop()
        return item

    def test_local_and_ssh_same_filename_isolation(self):
        h = self.hub
        a = self.add("a/test.out", trace(3))
        b = self.add("b/test.out", trace(4))
        s1 = SSHProfile("first.invalid", "test")
        s2 = SSHProfile("second.invalid", "test")
        c = self.add("remote1", remote=RemoteOutput(s1, "/a/test.out"))
        d = self.add("remote2", remote=RemoteOutput(s2, "/a/test.out"))
        self.assertEqual(len(h.windows), 1)
        self.assertEqual(len({e.caption for e in h.items.values()}), 4)
        self.assertEqual(h.main.tabs.ids(), [a.uid, b.uid, c.uid, d.uid])
        self.assertIs(h.find_local(self.temp / "b/test.inp"), b)
        self.assertIs(h.find_remote(s1, "/a/test.out"), c)
        self.assertEqual(len(h.items), 4)
        self.assertNotIn("resources", d.session._visible_nav_keys)
        self.assertTrue(a.session.btn_run_toggle.isHidden())
        self.assertFalse(c.session.btn_run_toggle.isHidden())
        self.assertIn("first.invalid", h.main.tabs.tabToolTip(2))
        self.assertNotIn("second.invalid", h.main.tabs.tabToolTip(2))
        self.assertIn(str(self.temp / "a/test.out"), h.main.tabs.tabToolTip(0))
        old = h.main
        h.close_task(c.uid)
        self.assertIs(h.main, old)
        self.assertEqual(len(h.items), 3)

    def test_deferred_sync_keeps_latest_step_and_delivers_completion_once(self):
        background = Mock(return_value=True)
        manual = Mock(return_value=True)
        p = self.add("live.out", trace(2), on_background_sync=background, on_sync_result=manual).session
        p.select_opt_step(1)
        p.btn_sync.setChecked(True)
        manual.assert_called_once()
        other = self.add("other.out", trace(3))
        changed = parse_snapshot(trace(3))
        # A new step inside the rate limit must be sent on a later quiet tick.
        p._last_live_sync_ts = 20.0
        with patch("modules.job_runner.ui.time.monotonic", return_value=20.7):
            p._follow_output(True, changed, False)
        background.assert_not_called()
        with patch("modules.job_runner.ui.time.monotonic", return_value=22.0):
            p._follow_output(False, changed, False)
        background.assert_called_once_with(p.output_path, 1)
        background.reset_mock()
        p._monitor_saw_running = True
        finished = parse_snapshot(trace(3) + "****ORCA TERMINATED NORMALLY****\\n")
        self.assertTrue(p._result_ready(finished))
        p._follow_output(True, finished, False)
        p._follow_output(False, finished, False)
        background.assert_called_once_with(p.output_path, 1)
        manual.assert_called_once()
        self.assertEqual(self.hub.last, other.uid)

    def test_hidden_tabs_receive_updates_without_repainting_or_selecting_documents(self):
        h = self.hub
        opened = Mock()
        linked = Mock()
        a = self.add("a.out", trace(2), on_open_result=opened, on_sync_result=linked)
        p = a.session
        p.select_opt_step(1)
        p._opt_ref.setCurrentIndex(1)
        p._opt_unit.setCurrentIndex(2)
        p.energy_plot._set_view(0.5, 1.55, -1.5, 2.1)
        reference = p._opt_ref.currentData()
        unit = p._opt_unit.currentData()
        b = self.add("b.out", trace(4, 120))
        self.assertFalse(p._presented)
        self.assertTrue(b.session._presented)
        before = p.energy_plot._xmin, p.energy_plot._xmax
        with patch.object(p, "_update_opt", wraps=p._update_opt) as plot:
            with (self.temp / "a.out").open("a") as f:
                f.write(
                    "GEOMETRY OPTIMIZATION CYCLE 3\nFINAL SINGLE POINT ENERGY -70.123\n"
                    "****ORCA TERMINATED NORMALLY****\nTOTAL RUN TIME: 0 days 0 hours 0 minutes 2 seconds\n"
                )
            p._tick()
            self.assertEqual(h.last, b.uid)
            self.assertEqual(h.main.current, b.uid)
            self.assertEqual(a.reading.state, "done")
            self.assertEqual(len(p._last_snap["opt_cycles"]), 3)
            plot.assert_not_called()
            linked.assert_not_called()
            opened.assert_not_called()
            h.activate(a.uid)
            self.assertGreaterEqual(plot.call_count, 1)
        self.assertEqual((p.energy_plot._xmin, p.energy_plot._xmax), before)
        self.assertEqual(p._selected_opt_step, 1)
        self.assertEqual(p._opt_unit.currentData(), unit)
        self.assertEqual(p._opt_ref.currentData(), reference)
        self.assertIsNone(b.session._selected_opt_step)
        self.assertIsNot(p._monitor, b.session._monitor)
        self.assertNotEqual(a.reading.points, b.reading.points)

    def test_compare_detach_restore_and_return_to_first(self):
        h = self.hub
        a = self.add("a.out", trace(3))
        b = self.add("b.out", trace(4))
        c = self.add("c.out", trace(5))
        controller = b.session._monitor
        h.activate(a.uid)
        w = h.main
        w.tabs.moveTab(0, 1)
        self.assertEqual(h.order, [b.uid, a.uid, c.uid])
        w.compare(b.uid)
        self.assertEqual(w.pair, (a.uid, b.uid))
        self.assertTrue(a.session._presented and b.session._presented)
        self.assertFalse(c.session._presented)
        self.assertIs(w.secondary.stack.currentWidget(), b.session)
        a.session.select_opt_step(1)
        b.session.select_opt_step(3)
        h.activate(b.uid)
        self.assertIsNotNone(w.pair)
        self.assertEqual((a.session._selected_opt_step, b.session._selected_opt_step), (1, 3))
        w.exit_compare()
        self.assertEqual(w.current, a.uid)
        detached = h.detach(b.uid)
        self.app.processEvents()
        self.assertEqual(len(h.windows), 2)
        self.assertIs(b.session._monitor, controller)
        h.activate(a.uid)
        w.compare(b.uid)
        self.assertIs(b.home, w)
        w.exit_compare()
        self.assertIs(b.home, detached)
        self.assertEqual(w.current, a.uid)
        self.assertIs(b.session._monitor, controller)
        h.move(b.uid, w, 0)
        self.assertEqual(len(h.windows), 1)
        self.assertEqual(w.tabs.ids(), [b.uid, a.uid, c.uid])
        self.assertEqual(b.session._selected_opt_step, 3)
        self.assertIs(b.session._monitor, controller)
        w.compare(c.uid)
        h.close_task(c.uid)
        self.assertIsNone(w.pair)
        self.assertIs(w.primary.stack.currentWidget(), b.session)
        h.close_task(b.uid)
        h.close_task(a.uid)
        self.assertFalse(h.windows or h.items)
        self.assertFalse(h.dock.overview.isVisible())

    def test_hide_overview_pin_bounds_and_reopen(self):
        h = self.hub
        a, b = self.add("a.out", trace(2)), self.add("b.out", trace(1))
        w = h.main
        for item in (a, b):
            item.session._timer.start(60000)
        w.showMinimized()
        self.app.processEvents()
        self.app.processEvents()
        self.assertFalse(w.isVisible())
        self.assertFalse(any(e.session._presented for e in (a, b)))
        h.dock.show_overview()
        self.assertTrue(h.dock.overview.isVisible())
        panel = h.dock.overview
        self.assertEqual(panel.total.text(), "2")
        panel.pin.click()
        h.dock._check_leave()
        h.dock.close_overview()
        self.assertTrue(panel.isVisible())
        panel.pin.click()
        for uid in (a.uid, b.uid):
            panel.rows[uid].customContextMenuRequested.emit(QPoint(32, 16))
            menu = self.app.activePopupWidget()
            self.assertIsNotNone(menu)
            action = next(a for a in menu.actions() if a.text() == i18n.tr("固定到迷你监控"))
            action.trigger()
            menu.close()
        h.dock.close_overview()
        self.assertEqual(list(h.dock.mini.rows), [a.uid, b.uid])
        self.assertTrue(h.dock.mini.isVisible())
        self.owner.resize(550, 280)
        self.app.processEvents()
        for y in (-500, 3000):
            h.dock.move_mini(y)
            self.assertTrue(self.host.rect().contains(h.dock.mini.geometry()))
        h.dock.show_overview()
        self.assertTrue(h.dock.overview.isVisible())
        self.assertFalse(h.dock.mini.isVisible())
        QTest.keyClick(self.owner, Qt.Key_Escape)
        self.assertTrue(h.dock.mini.isVisible())
        h.dock.mini.rows[a.uid].click()
        self.assertTrue(w.isVisible())
        self.assertEqual(w.current, a.uid)
        w.close()
        self.assertFalse(w.isVisible())
        self.assertTrue(a.session._timer.isActive() and b.session._timer.isActive())
        h.pin(a.uid)
        h.pin(b.uid)
        self.assertFalse(h.dock.mini.isVisible())
        self.assertEqual(h.dock.badges[self.button].count, 2)

    def test_uncertain_queue_is_consistent_in_header_and_overview(self):
        from core.i18n import tr

        entry = self.add("r", remote=RemoteOutput(SSHProfile("first.invalid", "test"), "/test.out"))
        page = entry.session
        page._queue_job_id = "301"
        for state in (None, "UNKNOWN", "RUNNING"):
            page._scheduler_job = Job("301", state, "orca_a") if state else None
            feed = SimpleNamespace(warning="offline" if state == "RUNNING" else "")
            with patch.object(page, "_queue_feed", feed, create=True):
                page._status_changed()
                self.assertEqual(entry.reading.state, "unknown")
                self.assertEqual(page._lbl_status_pill.text().strip(), tr("状态待核实"))
                self.assertFalse(entry.unread)

    def test_unread_only_for_failure_and_does_not_move_rows(self):
        h = self.hub
        a = self.add("r", remote=RemoteOutput(SSHProfile("first.invalid", "test"), "/test.out"))
        page = a.session
        page._queue_job_id = "300"
        b = self.add("active.out", trace(3))
        h.main.stow()
        h.pin(a.uid)
        h.dock.show_overview()
        row = h.dock.overview.rows[a.uid]
        page._scheduler_job = Job("300", "PENDING", "orca_a")
        page._status_changed()
        self.assertEqual(a.reading.state, "queued")
        self.assertIn("#300", a.reading.mini)
        page._scheduler_job = Job("300", "RUNNING", "orca_a")
        page.remote.local.write_text("! Freq\nITERATION 0: ||err||_max = .5 (1.2 sec 2/6 done)\n")
        page._tick()
        self.assertIn("2/6", a.reading.mini)
        with patch.object(page.remote, "pull", side_effect=SSHError("transport unavailable")):
            page._tick()
        self.assertFalse(a.unread)
        self.assertEqual(a.reading.state, "unknown")
        self.assertIn("2/6", a.reading.mini)
        self.assertEqual(len(a.reading.points), 1)
        page._scheduler_job = Job("300", "UNKNOWN", "orca_a")
        page._tick()
        self.assertEqual(a.reading.state, "unknown")
        self.assertFalse(a.unread)
        page._scheduler_job = Job("300", "TIMEOUT", "orca_a")
        page._status_changed()
        self.assertTrue(a.unread)
        self.assertEqual(h.dock.badges[self.button].unread, 1)
        self.assertIs(row, h.dock.overview.rows[a.uid])
        self.assertEqual(h.order, [a.uid, b.uid])
        self.assertEqual(h.last, b.uid)
        self.assertFalse(h.main.isVisible())
        row.click()
        self.assertEqual(h.main.current, a.uid)
        self.assertFalse(a.unread)
        self.assertEqual(h.dock.badges[self.button].unread, 0)
        page._status_changed()
        self.assertEqual(a.reading.state, "failed")
        self.assertFalse(a.unread)

    def test_queue_has_no_stale_data_and_follows_resource_override(self):
        source = self.temp / "local.inp"
        source.write_text("! HF\n")
        job = ScheduledJob(source, 4, 1000, override_resources=True)
        item = self.add("local.out", trace(5) + "ORCA TERMINATED NORMALLY\n", scheduled=job)
        self.assertEqual(item.reading.state, "queued")
        self.assertFalse(item.session.btn_open_3d.isEnabled())
        self.assertFalse(item.session._last_snap["energies"])
        job._active_run_inp = source.with_stem("local_sched")
        job._active_run_inp.write_text("! HF\n")
        actual = job._active_run_inp.with_suffix(".out")
        actual.write_text(trace(2, 125))
        job.status = "running"
        item.session._tick()
        self.assertEqual(Path(item.session.output_path), actual)
        self.assertIn("local_sched", item.caption)
        self.assertEqual(len(item.session._last_snap["energies"]), 2)
        self.assertEqual(item.reading.state, "running")
        job.status = "cancelled"
        item.session._tick()
        self.assertEqual(item.reading.state, "failed")

    def test_failed_launch_cannot_display_preexisting_results(self):
        path = self.temp / "failed.inp"
        job = ScheduledJob(path, 1, 1024, status="failed", _active_run_inp=path)
        item = self.add("failed.out", trace(6) + "ORCA TERMINATED NORMALLY\n", scheduled=job)
        self.assertEqual(item.reading.state, "failed")
        self.assertFalse(item.session._last_snap["energies"])
        self.assertFalse(item.session.btn_open_3d.isEnabled())

    def test_stop_requires_confirmation_and_a_matching_live_handle(self):
        p = self.add("input.inp", "! HF\n").session
        managed = Mock(pid=77221)
        managed.poll.return_value = None
        p._proc = managed
        q = self.add("monitor.out", trace(3)).session
        with patch("modules.job_runner.runner.terminate_process_tree") as stop:
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as prompt:
                p._confirm_stop()
                text = prompt.call_args.args[2]
                self.assertIn("input.out", text)
                self.assertIn("77221", text)
                self.assertIn(str(self.temp), text)
                self.assertEqual(prompt.call_args.args[-1], QMessageBox.Cancel)
                stop.assert_not_called()
                managed.terminate.assert_not_called()
            other = Mock(pid=77223)
            other.poll.return_value = None

            def changed(*_):
                p._proc = other
                return QMessageBox.Yes

            with patch.object(QMessageBox, "question", side_effect=changed):
                p._confirm_stop()
            stop.assert_not_called()
            other.terminate.assert_not_called()
            p._proc = managed
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                p._confirm_stop()
            stop.assert_called_once_with(77221)
            managed.terminate.assert_called_once()
            managed.reset_mock()
            stop.reset_mock()
            q._proc = managed
            q.stop_orca()
            self.hub.main.close()
            self.hub.close_task(p._monitor_id)
            self.hub.shutdown()
            stop.assert_not_called()
            managed.terminate.assert_not_called()

    def test_log_scroll_and_view_filters_remain_per_session(self):
        a = self.add("a.out", trace(3) + "\n".join(f"alpha_{n}" for n in range(900)) + "\n")
        b = self.add("b.out", trace(2) + "\n".join(f"beta_{n}" for n in range(800)) + "\n")
        h = self.hub
        for item, val in ((a, 110), (b, 58)):
            h.activate(item.uid)
            p = item.session
            p._switch_view("log")
            p._chk_autoscroll.setChecked(False)
            self.app.processEvents()
            p._log_view.verticalScrollBar().setValue(val)
            self.assertEqual(p._log_view.verticalScrollBar().value(), val)
        h.activate(a.uid)
        w = h.main
        w.compare(b.uid)
        self.app.processEvents()
        w.exit_compare()
        h.detach(b.uid)
        h.move(b.uid, w)
        self.app.processEvents()
        for item, val, label in ((a, 110, "alpha_"), (b, 58, "beta_")):
            h.activate(item.uid)
            self.app.processEvents()
            self.assertEqual(item.session._active_tab, "log")
            self.assertIn(label, item.session._log_view.toPlainText())
            self.assertEqual(item.session._log_view.verticalScrollBar().value(), val)
        self.assertFalse(a.session._live_sync or b.session._live_sync)

    def test_only_selected_analysis_is_built_and_state_survives_background_append(self):
        a = self.add("live.out", trace(4))
        p = a.session
        self.assertEqual(list(p._view_index), ["opt"])
        p._switch_view("resources")
        self.assertTrue(p._cpu_plot._t)
        p._live_sync = True
        b = self.add("other.out", trace(3))
        self.assertFalse(a.session._presented)
        with patch.object(p._cpu_plot, "_redraw", wraps=p._cpu_plot._redraw) as paint:
            for _ in range(15):
                p._sample_resources(None, True)
            self.assertEqual(len(p._resource_pending), 15)
            paint.assert_not_called()
            self.hub.activate(a.uid)
            self.assertEqual(paint.call_count, 1)
            self.assertEqual(len(p._resource_pending), 0)
            self.assertTrue(p._live_sync)
            self.assertFalse(b.session._live_sync)
        self.assertEqual(p._active_tab, "resources")
        self.assertEqual(set(p._view_index), {"opt", "resources"})
        self.hub.show_log(b.uid)
        self.assertEqual(b.session._active_tab, "log")
        self.assertEqual(p._active_tab, "resources")

    def test_real_geometry_steps_and_scf_references_are_isolated(self):
        a = self.add("first.out", trace(4))
        b = self.add("second.out", trace(3, 84))
        self.hub.main.compare(a.uid)
        self.app.processEvents()
        a.session.select_opt_step(1)
        b.session.select_opt_step(2)
        a.session.energy_plot._set_view(0.0, 2.0, -3.0, 1.0)
        a.session._opt_unit.setCurrentIndex(3)
        a.session.energy_plot._set_view(0.6, 2.4, -3.0, 1.0)
        a.session._switch_view("scf")
        self.hub.main.exit_compare()
        self.assertEqual(self.hub.main.current, b.uid)
        self.assertEqual(b.session._selected_opt_step, 2)
        self.assertEqual(a.session._selected_opt_step, 1)
        self.assertFalse(b.session.energy_plot._zoomed)
        self.assertTrue(a.session.energy_plot._zoomed)
        self.hub.activate(a.uid)
        self.assertEqual(a.session._active_tab, "scf")
        a.session._switch_view("opt")
        self.assertAlmostEqual(a.session.energy_plot._xmin, 0.6)
        self.assertEqual(a.session._opt_unit.currentData(), "ev")

    def test_keyboard_wheel_and_translation(self):
        h = self.hub
        old = i18n.get_language()
        self.addCleanup(i18n.set_language, old, persist=False)
        a = self.add("a.out", trace(2))
        b = self.add("b.out", trace(3))
        w = h.main
        h.activate(a.uid)
        w.activateWindow()
        self.app.processEvents()
        QTest.keyClick(w, Qt.Key_Tab, Qt.ControlModifier)
        self.assertEqual(w.current, b.uid)
        QTest.keyClick(w, Qt.Key_Tab, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertEqual(w.current, a.uid)
        pos = w.tabs.tabRect(0).center()
        wheel = QWheelEvent(
            QPointF(pos),
            QPointF(w.tabs.mapToGlobal(pos)),
            QPoint(),
            QPoint(0, -120),
            Qt.NoButton,
            Qt.NoModifier,
            Qt.NoScrollPhase,
            False,
        )
        self.app.sendEvent(w.tabs, wheel)
        self.assertEqual(w.current, b.uid)
        h.pin(a.uid)
        i18n.set_language("en_US", persist=False)
        h.dock.show_overview()
        for label in (
            w.windowTitle(),
            w.stow_button.text(),
            w.compare_button.text(),
            w.all_button.text(),
            h.dock.overview.title.text(),
            h.dock.overview.pin.toolTip(),
            w.tabs.tabToolTip(0),
            w.note_text.text(),
            a.reading.value,
            a.reading.label,
        ):
            self.assertNotRegex(label, r"[\u4e00-\u9fff]")
