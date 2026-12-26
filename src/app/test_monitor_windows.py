"""Native Qt integration of the monitor with the document and editor windows."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog
from app.main import MainWindow
from core import settings
from core.cluster import Cluster
from core.cluster_jobs import Job
from core.ssh_monitor import SSHProfile
from display.cluster_queue import session_for
from display.editor_toolbar import CHOSEN
from modules.job_runner import RemoteOutput
from modules.job_runner.runner import JobResourceMonitor


class MonitorWindowTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        if self.app.platformName() in {"offscreen", "minimal"}:
            self.skipTest("Native OpenGL required")
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(settings, "_PATH", None))
        settings.update({CHOSEN: True, "confirm_unsaved_on_close": False, "auto_molden": ""})
        self.enterContext(patch.object(JobResourceMonitor, "sample", return_value={}))
        self.window = MainWindow()
        self.window.resize(950, 675)
        self.window.show()
        self.addCleanup(self.window.close)
        self.p = self.root / "cis.out"
        self.q = self.root / "trans.out"
        for i, file in enumerate((self.p, self.q)):
            file.write_text(
                f"! HF Opt\nGEOMETRY OPTIMIZATION CYCLE 1\nFINAL SINGLE POINT ENERGY -{40 + i}.05\n"
            )
        self.app.processEvents()

    def wait_for(self, pred):
        end = time.monotonic() + 3.0
        while time.monotonic() < end:
            self.app.processEvents()
            if pred():
                return
            time.sleep(0.01)
        self.assertTrue(pred())

    def test_main_and_monitor_are_independent_windows(self):
        w = self.window
        page = w._show_job_monitor(str(self.p.with_suffix(".inp")))
        shell = w._monitor_hub.main
        self.wait_for(shell.isVisible)
        self.assertIsNone(shell.parentWidget())
        self.assertIsNone(shell.windowHandle().transientParent())
        self.assertFalse(shell.windowFlags() & Qt.WindowStaysOnTopHint)
        self.assertEqual(shell.windowModality(), Qt.NonModal)
        # A normal click or activation of the viewer must not stow the task.
        w.raise_()
        w.activateWindow()
        self.wait_for(w.isActiveWindow)
        self.assertTrue(shell.isVisible())
        self.assertIs(w._monitor_hub.items[1].session, page)
        w._monitor_hub.shutdown()
        self.assertFalse(shell.isVisible())

    def test_one_job_shows_name_once_and_multi_job_uses_tabs(self):
        w = self.window
        first = w._show_job_monitor(self.p)
        hub = w._monitor_hub
        host = hub.main
        self.wait_for(host.isVisible)
        self.assertNotIn(self.p.name, host.windowTitle())
        self.assertFalse(host.tabs.isVisible())
        self.assertTrue(first._lbl_job_name.isVisible())
        self.assertTrue(host._single_add.isVisible())
        second = w._show_job_monitor(self.q)
        self.assertTrue(host.tabs.isVisible())
        self.assertTrue(first._lbl_job_name.isHidden())
        self.assertTrue(second._lbl_job_name.isHidden())
        self.assertFalse(host._single_add.isVisible())
        self.assertIn(self.q.name, host.tabs.tabText(host.tabs.currentIndex()))
        hub.close_task(first._monitor_id)
        self.app.processEvents()
        self.assertFalse(host.tabs.isVisible())
        self.assertTrue(second._lbl_job_name.isVisible())
        self.assertTrue(host._single_tasks.isVisible())

    def test_launch_restore_editor_and_quiet_completion(self):
        w = self.window
        with (
            patch.object(w, "_choose_monitor_source", return_value=True) as source,
            patch.object(
                QFileDialog, "getOpenFileNames", return_value=([str(self.p), str(self.q)], "")
            ),
        ):
            w._open_job_monitor()
            h = w._monitor_hub
            w._open_job_monitor()
            source.assert_called_once()
        shell = h.main
        self.assertEqual(shell.tabs.count(), 2)
        page = h.items[1].session
        self.assertIs(w._show_job_monitor(str(self.p.with_suffix(".inp"))), page)
        self.assertEqual(len(h.windows), 1)
        shell.showMinimized()
        self.wait_for(shell.isHidden)
        self.wait_for(h.dock.home.isVisible)
        h.dock.home.click()
        self.assertTrue(shell.isVisible())
        self.assertEqual(shell.current, 1)
        shell.close()
        w._new_document()
        w.raise_()
        w.activateWindow()
        self.wait_for(lambda: w._editing and w._sidebar_dock.isVisible())
        vc = w._editor_vc
        vc._mutate("C", lambda: vc.struct.add_atom("C", 0.0, 0.0, 0.0))
        doc = w._doc_by_path(None)
        h.pin(1)
        self.app.processEvents()
        h.dock.show_overview()
        self.assertTrue(h.dock.overview.isVisible())
        h.dock.overview.pin.click()
        h.pin(2)
        h.dock.overview.pin.click()
        QTest.keyClick(vc.canvas.native, Qt.Key_Escape)
        self.assertFalse(h.dock.overview.isVisible())
        self.assertTrue(w._editing)
        self.assertFalse(h.dock.home.isVisible())
        mini = h.dock.mini
        self.assertTrue(mini.isVisible())
        row = mini.rows[1]
        pt = vc.canvas.native.mapFromGlobal(row.mapToGlobal(row.rect().center()))
        with patch.object(QApplication, "widgetAt", return_value=None):
            self.assertTrue(vc._over_panel((pt.x(), pt.y())))
        before_scale = vc.view.camera.scale_factor
        vc._on_wheel(SimpleNamespace(pos=(pt.x(), pt.y()), delta=(0.0, 1.0)))
        self.assertEqual(vc.view.camera.scale_factor, before_scale)
        before = mini.y()
        QTest.mousePress(row, Qt.LeftButton, Qt.NoModifier, QPoint(29, 12))
        QTest.mouseMove(row, QPoint(30, -47), 10)
        QTest.mouseRelease(row, Qt.LeftButton, Qt.NoModifier, QPoint(30, 12))
        self.assertLess(mini.y(), before)
        self.assertTrue(shell.isHidden())
        self.assertEqual(vc.struct.n_atoms, 1)
        with self.p.open("a") as out:
            out.write("****ORCA TERMINATED NORMALLY****\n")
        page._tick()
        self.wait_for(lambda: h.items[1].reading.state == "done")
        self.assertIs(w._doc_by_path(None), doc)
        self.assertIs(w._editor_vc, vc)
        self.assertEqual(len(w._docs), 1)
        mini.rows[2].click()
        self.assertTrue(shell.isVisible())
        self.assertEqual(shell.current, 2)
        self.assertTrue(w._editing)
        shell.stow()
        w._sidebar.button_widget("job_runner").click()
        self.assertTrue(shell.isVisible() and w._editing)
        shell.stow()
        next(a for a, key in w._tools_actions if key == "计算监控…").trigger()
        self.assertEqual(shell.current, 2)
        self.assertTrue(shell.isVisible())
        self.assertIs(w._editor_vc, vc)

    def test_drop_outputs_on_monitor_never_launches_an_input(self):
        from PySide6.QtCore import QMimeData, QUrl, QPointF
        from PySide6.QtGui import QDropEvent
        from core.orca_scheduler import ScheduledJob

        w = self.window
        first = w._show_job_monitor(self.p)
        h = w._monitor_hub
        shell = h.main
        inp = self.root / "unsafe.inp"
        inp.write_text("! HF")

        def drop(paths):
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
            event = QDropEvent(QPointF(105, 48), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            shell.dropEvent(event)
            return event.isAccepted()

        with patch("modules.job_runner.runner.launch", side_effect=AssertionError("unexpected launch")):
            self.assertFalse(drop([inp]))
            self.assertTrue(drop([self.p, self.q, self.p]))
            self.assertEqual(h.main.current, first._monitor_id)
            self.assertEqual(len(h.items), 2)
            pending = ScheduledJob(inp, 4, 1024)
            page = w._monitor_local_job(pending)
            self.assertIs(w._monitor_local_job(pending), page)
            self.assertEqual(h.items[page._monitor_id].reading.state, "queued")
            self.assertFalse(page.btn_run_toggle.isVisible())
            self.assertEqual(len(h.items), 3)

    def test_drag_out_and_back_keeps_the_same_monitors(self):
        w = self.window
        first = w._show_job_monitor(str(self.p))
        second = w._show_job_monitor(str(self.q))
        h = w._monitor_hub
        shell = h.main
        shell.move(60, 60)
        bar = shell.tabs
        readers = first._monitor, second._monitor
        self.app.processEvents()

        def drag(tabs, index, target):
            src = tabs.tabRect(index).center()
            QTest.mousePress(tabs, Qt.LeftButton, Qt.NoModifier, src)
            for percent in (0.2, 0.5, 0.8, 1.0):
                QTest.mouseMove(tabs, src + (target - src) * percent, 10)
                self.app.processEvents()
            QTest.mouseRelease(tabs, Qt.LeftButton, Qt.NoModifier, target)
            QTest.qWait(150)

        drag(bar, 0, bar.tabRect(1).center())
        self.assertEqual(bar.ids(), [2, 1])
        drag(bar, 1, QPoint(200, shell.height() + 48))
        self.assertEqual(len(h.windows), 2)
        separate = h.items[1].home
        separate.move(270, 180)
        self.app.processEvents()
        h.activate(1)
        self.assertIsNot(separate, shell)
        self.assertIs(separate.primary.stack.currentWidget(), first)
        # Both hosts now have one task each. Their tabs are intentionally hidden.
        from core.i18n import tr
        self.assertFalse(separate.tabs.isVisible())
        self.assertFalse(bar.isVisible())
        separate._single_tasks.click()
        menu = self.app.activePopupWidget()
        self.assertIsNotNone(menu)
        merge = next(a for a in menu.actions() if a.text() == tr("合并到另一个监控窗口"))
        menu.close()
        merge.trigger()
        self.app.processEvents()
        self.assertTrue(bar.isVisible())
        self.assertEqual(len(h.windows), 1)
        self.assertEqual(shell.tabs.ids(), [1, 2])
        self.assertEqual(readers, (first._monitor, second._monitor))
        self.assertTrue(first._timer.isActive() and second._timer.isActive())

    def test_monitor_notice_translates_in_place_without_overwriting_newer_text(self):
        from core import i18n

        w = self.window
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        w._show_job_monitor(str(self.p))
        self.assertIn("已打开作业监控", w.lbl_status.text())
        i18n.set_language("en_US", persist=False)
        self.assertEqual(w.lbl_status.text(), "Monitoring cis.out")
        w._announce_monitor("研究.out", remote=True)
        i18n.set_language("zh_CN", persist=False)
        self.assertEqual(w.lbl_status.text(), "正在监控远程输出 研究.out")
        i18n.set_language("en_US", persist=False)
        self.assertEqual(w.lbl_status.text(), "Monitoring remote output 研究.out")
        w.lbl_status.setText("Other operation")
        i18n.set_language("zh_CN", persist=False)
        self.assertEqual(w.lbl_status.text(), "Other operation")

    def test_ssh_watchers_reused_and_close_only_releases_one_task(self):
        def sync(fn, *, on_done, **kw):
            on_done(fn(), None)

        profile = SSHProfile("one.invalid", "a")
        config = Cluster.preset(profile, "Slurm")
        feed = session_for(config)
        self.enterContext(patch("modules.job_runner.remote_ui.run_in_background", side_effect=sync))
        self.enterContext(patch.object(feed, "refresh"))
        self.enterContext(patch.object(RemoteOutput, "pull", return_value=("mock", False)))
        w = self.window
        local = w._show_job_monitor(str(self.p))
        feed.submitted(Job("80", "PENDING", "ov_nmr"))
        remote = w._open_remote_output(config, "~/dir/a.out", "80")
        self.assertIs(w._open_remote_output(config, "dir/a.out", "80"), remote)
        remote2 = w._open_remote_output(config, "~/dir/b.out", "81")
        h = w._monitor_hub
        self.assertEqual((len(h.items), len(h.windows), len(feed.watchers)), (3, 1, 2))
        h.activate(local._monitor_id)
        h.main.close()
        feed.submitted(Job("80", "TIMEOUT", "ov_nmr", code="124"))
        self.assertTrue(h.items[remote._monitor_id].unread)
        self.assertTrue(h.main.isHidden())
        self.assertEqual(h.last, local._monitor_id)
        h.activate(remote._monitor_id)
        self.assertFalse(h.items[remote._monitor_id].unread)
        h.close_task(remote._monitor_id)
        self.assertEqual(len(feed.watchers), 1)
        self.assertTrue(remote2._timer.isActive() and feed.timer.isActive())
        w.close()
        self.assertFalse(feed.watchers)
        self.assertFalse(feed.timer.isActive())
        self.assertFalse(h.items or h.windows)
