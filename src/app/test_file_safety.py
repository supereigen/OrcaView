"""Cross-entrypoint regressions. All processes, remote calls and data are synthetic."""

from __future__ import annotations

import os
import re
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

import file_output
from app.monitoring import MonitoringMixin
from app.save_preview import save_current
from core import file_guard, job_files
from core import submission_receipts as receipts
from core.cluster import Cluster, SSHProfile, submit_input
from core.cluster_jobs import Job
from core.orca_scheduler import DynamicJobScheduler
from core.ssh_monitor import SSHError
from display.save_guard import confirm, pick_output, review_job
from modules.batch_processor import (
    batch_extract_xyz,
    batch_rewrite_inputs,
    batch_xyz_to_inp,
)
from modules.job_submit.cluster_submit import ClusterBatchPanel


class FileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "job.inp"
        self.path.write_text("! HF\n* xyz 0 1\nHe 0 0 0\n*\n")
        self.out = self.path.with_suffix(".out")
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.enterContext(patch.object(job_files, "_external", None))

    def test_no_clobber_and_increment_when_raced(self):
        self.assertFalse(file_output.export_inp(self.path, "lost", overwrite=False).ok)
        self.assertTrue(self.path.read_text().startswith("! HF"))
        original = file_output._stage

        def race(*args):
            result = original(*args)
            (self.root / "job_2.inp").write_text("other")
            return result

        with patch.object(file_output, "_stage", race):
            result = file_output.export_inp(
                self.path, "next", overwrite=False, auto_increment=True
            )
        self.assertTrue(result.ok)
        self.assertEqual(Path(result.path).name, "job_3.inp")
        self.assertEqual((self.root / "job_2.inp").read_text(), "other")
        self.assertFalse(list(self.root.glob(".ov-*")))

    def test_final_suffix_and_slow_export(self):
        dest = self.root / "run.v2.png"
        dest.write_bytes(b"before")
        with (
            patch(
                "display.save_guard.QFileDialog.getSaveFileName",
                return_value=(str(dest.with_suffix("")), "PNG (*.png)"),
            ),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask,
        ):
            path, target = pick_output(self.host, "Export", "a.png", "PNG (*.png)")
            self.assertEqual(Path(path), dest)
            self.assertIn(str(dest), ask.call_args.args[2])

        def chunks():
            yield "data"
            dest.write_bytes(b"during")
            yield "more"

        self.assertFalse(file_output.export_cube(dest, chunks(), target=target).ok)
        self.assertEqual(dest.read_bytes(), b"during")
        self.assertFalse(list(dest.parent.glob(".ov-*")))

    def test_approval_includes_absent_and_same_size_inputs(self):
        a = job_files.Approval(self.path, run=True)
        self.assertEqual(a, {})
        stat = self.path.stat()
        self.path.write_bytes(self.path.read_bytes().replace(b"HF", b"SP"))
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertFalse(
            file_output.export_inp(self.path, "overwrite", target=a.target).ok
        )
        with self.assertRaises(FileExistsError), job_files.reserve(self.path, a):
            self.fail()
        other = job_files.Approval(self.path, run=True)
        self.out.write_text("arrived")
        self.assertFalse(
            file_output.export_inp(self.path, "overwrite", target=other.target).ok
        )
        self.assertTrue(self.path.read_text().startswith("! SP"))
        approved = job_files.Approval(self.path, run=True)
        file_output.export_inp(
            self.path, "! NEW", target=approved.target
        ).require_success()
        approved.written("! NEW")
        with (
            self.assertRaisesRegex(OSError, "job.out"),
            job_files.reserve(self.path, approved),
        ):
            self.assertFalse(self.out.exists())
            raise OSError("launch failed")
        self.assertEqual(self.out.read_text(), "arrived")
        self.assertEqual(self.path.read_text(), "! NEW")

    def test_embedded_detached_queued_and_cross_folder(self):
        run = Mock(return_value=True)
        page = SimpleNamespace(_is_running=run)
        hub = Mock(_closed=False)
        hub.find_local.side_effect = lambda p: (
            SimpleNamespace(session=page, uid=1) if Path(p) == self.out else None
        )
        hub.running_launch.return_value = None
        self.host._monitor_hub = hub
        with patch("display.save_guard.decide", return_value=None):
            self.assertIsNone(confirm(self.host, self.path, run=False, direct=True))
            self.assertIsNotNone(
                confirm(self.host, self.root / "other" / self.path.name, run=False)
            )
            run.return_value = False
            hub.running_launch.return_value = (Mock(), 123)
            self.assertIsNone(confirm(self.host, self.path, run=True))
            hub.running_launch.return_value = None
            job = DynamicJobScheduler().add_job
            job(self.path)
            self.assertIsNone(confirm(self.host, self.path, run=False, direct=True))
        self.assertTrue(self.path.read_text().startswith("! HF"))
        del self.host._monitor_hub

    def test_bound_document_and_external_first_xyz(self):
        w = self.host
        other = {"path": str(self.path), "dirty": True}
        w._docs = [other, {}]
        w._tabbar = Mock()
        with patch("display.save_guard.decide", return_value="switch"):
            self.assertIsNone(confirm(w, self.path, run=False, current=w._docs[1]))
        w._tabbar.setCurrentIndex.assert_called_once_with(0)
        self.assertTrue(other["dirty"])
        xyz = self.path.with_suffix(".xyz")
        xyz.write_text("1\n\nHe 0 0 0\n")
        doc = {
            "path": str(xyz),
            "_loaded_stamp": file_guard.revision(xyz),
            "dirty": True,
        }
        w._docs = [doc]
        w._doc_by_path = lambda _: doc
        w.reload_document = Mock()
        w._editing = False
        w.canvas = SimpleNamespace(symbols=["He"], coords=[[1, 0, 0]])
        w._current_path, w._meta, w._frames = str(xyz), {}, []
        w.lbl_status = Mock()
        xyz.write_text("1\n\nHe 2 0 0\n")
        with (
            patch("app.save_preview.external_change", return_value="new"),
            patch("app.save_preview.choose", return_value=None) as save_as,
            patch("core.settings.get", side_effect=lambda k, d=None: d),
        ):
            self.assertIsNone(save_current(w))
            save_as.assert_called_once()
        self.assertIn("He 2", xyz.read_text())
        self.assertTrue(doc["dirty"])

    def test_closed_process_is_reaped_while_paused_and_revision_is_explicit(self):
        second = self.root / "two.inp"
        second.write_bytes(self.path.read_bytes())
        process = Mock()
        process.poll.return_value = None
        launch = Mock(return_value=process)
        queue = DynamicJobScheduler(max_cores=1, launcher=launch)
        first = queue.add_job(self.path)
        waiting = queue.add_job(second)
        self.assertEqual(queue.tick(), [first])
        process.poll.return_value = 0
        queue.request_tick()
        self.assertIsNone(queue.find_active(self.path))
        self.assertEqual(waiting.status, "queued")
        launch.assert_called_once()
        second.write_bytes(second.read_bytes().replace(b"HF", b"SP"))
        self.assertFalse(queue.tick())
        self.assertTrue(waiting.needs_review)
        with patch("display.save_guard.decide", return_value="accept"):
            self.assertTrue(
                review_job(self.host, queue, waiting, file_guard.revision(second))
            )
        self.assertEqual(queue.tick(), [waiting])

    def test_completed_monitor_with_stale_resource_sample_restarts_once(self):
        stale = SimpleNamespace(
            _last_res={"orca_alive": True, "attributed": True},
            _is_running=lambda: False,
        )
        hub = Mock()
        hub.find_local.return_value = SimpleNamespace(uid=9, session=stale)
        hub.running_launch.return_value = None
        main = Mock()
        main._monitors.return_value = hub
        main._ensure_orca_dir.return_value = True
        page = main._create_monitor.return_value
        approved = job_files.Approval(self.path, run=True)
        MonitoringMixin._show_job_monitor(
            main, str(self.path), require_start=True, overwrite=approved
        )
        page.start_orca.assert_called_once()
        hub.close_task.assert_called_once_with(9)

    def test_batch_listing_and_siblings(self):
        data = {"geometry": [{"symbol": "He", "x": 0.0, "y": 0.0, "z": 0.0}]}
        self.out.write_text("mock")
        log = self.out.with_suffix(".log")
        log.write_text("mock")
        with patch("modules.batch_processor.parsing.parse_file", return_value=data):
            res = batch_extract_xyz(
                [self.out, log, self.root / "no-file.out"], self.root
            )
            self.assertEqual([r.ok for r in res], [True, True, False])
            self.assertEqual(len({r.path for r in res if r.ok}), 2)
            xyz = self.out.with_suffix(".xyz")
            self.assertNotEqual(
                Path(batch_xyz_to_inp([xyz], self.root)[0].path), self.path
            )
        before = self.path.read_bytes()
        result = batch_rewrite_inputs([self.path], nprocs=4, output_dir=self.root)[0]
        self.assertTrue(result.ok)
        self.assertNotEqual(Path(result.path), self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_batch_lost_reply_has_independent_durable_receipt(self):
        config = replace(
            Cluster.preset(SSHProfile("example.invalid", "test"), "Slurm"),
            orca="/bin/orca",
        )
        inputs = [self.root / f"run{n}.inp" for n in range(3)]
        for path in inputs:
            path.write_bytes(self.path.read_bytes())
        calls = []

        def submit(profile, script):
            calls.append(script)
            if len(calls) == 2:
                raise SSHError("connection lost")
            return (
                re.search(r"OV_DIR_\w+", script)[0]
                + "\n/work\nSubmitted batch job 101\n"
            )

        self.enterContext(
            patch.object(receipts, "_directory", return_value=self.root / "journal")
        )
        self.enterContext(patch.object(Cluster, "load", return_value=config))
        self.enterContext(patch("core.cluster.execute", side_effect=submit))
        panel = ClusterBatchPanel(Mock())
        self.addCleanup(panel.deleteLater)
        self.enterContext(patch.object(panel, "_show_cluster_view"))
        self.enterContext(
            patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes)
        )
        self.enterContext(patch.object(QMessageBox, "warning"))
        panel._append_pending(inputs)
        panel._submit_remote([(p, None) for p in inputs], batch=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual(panel._pending, [inputs[2]])
        (entry,) = receipts.unresolved(config)
        self.assertEqual(entry["source"], inputs[1].name)
        self.assertNotIn("! HF", str(entry))
        with self.assertRaises(SSHError):
            submit_input(
                config, inputs[1].read_text(), inputs[1].stem, receipt_source=inputs[1]
            )
        self.assertEqual(len(calls), 2)
        job = Job("102", "RUNNING", entry["name"], "/work/" + entry["name"])
        with patch("core.cluster_jobs.fetch_jobs", return_value=({"102": job}, "")):
            self.assertEqual(receipts.recover(config, entry), job)
        receipts.finish(entry, "confirmed", job.id)
        self.assertFalse(list(receipts.unresolved(config)))
        inputs[2].write_text("! MP2\n")
        with patch("display.save_guard.decide", return_value="skip"):
            panel._submit_pending()
        self.assertEqual(len(calls), 2)
        self.assertEqual(panel._pending, inputs[2:])

    def test_update_queued_requires_validated_input_before_replacement(self):
        job_queue = DynamicJobScheduler(max_cores=2, launcher=Mock())
        first = job_queue.add_job(self.path)
        old = self.path.read_bytes()
        with patch("display.save_guard.decide", return_value="update"):
            approval = confirm(self.host, self.path, run=False, direct=True)
        self.assertIsNotNone(approval)
        with patch.object(
            job_files, "_validator", side_effect=ValueError("bad geometry")
        ):
            failed = file_output.export_inp(self.path, "bad", target=approval.target)
        self.assertFalse(failed.ok)
        self.assertEqual(old, self.path.read_bytes())
        text = "! HF PAL8\n%maxcore 2560\n* xyz 0 1\nHe 0.0 0.0 0.0\n*\n"
        file_output.export_inp(
            self.path, text, target=approval.target
        ).require_success()
        approval.written(text)
        self.assertEqual(first.verified_revision, file_guard.revision(self.path))
        self.assertEqual(first.total_mem_mb, 8 * 2560)
        self.assertFalse(job_queue.tick())

    def test_paused_tick_never_dispatches_and_existing_handle_survives_monitor(self):
        handle = Mock()
        handle.poll.return_value = None
        proc = Mock(return_value=handle)
        queue = DynamicJobScheduler(2, 8192, launcher=proc)
        job = queue.add_job(self.path)
        queue.is_running = False
        self.assertFalse(queue.tick())
        proc.assert_not_called()
        self.assertEqual(job.status, "queued")
        queue.is_running = True
        self.assertEqual(queue.tick(), [job])
        queue.is_running = False
        handle.poll.return_value = 0
        self.assertFalse(queue.tick())
        self.assertEqual(job.status, "done")
        orphan = Mock()
        orphan.poll.return_value = None
        with patch.object(job_files, "_processes", {}):
            job_files.launched(self.path, orphan)
            with patch("display.save_guard.decide", return_value=None):
                self.assertIsNone(confirm(self.host, self.path, run=False, direct=True))
            orphan.poll.return_value = 0
            self.assertIsNotNone(confirm(self.host, self.path, run=False, direct=True))

    def test_open_is_not_run_single_and_multiple(self):
        def case(paths, choice):
            host = Mock()
            host._monitor_hub = None
            host._monitor_dialog_parent.return_value = self.host
            host._choose_monitor_source.return_value = True
            host._choose_local_action.side_effect = lambda p, **kw: (
                MonitoringMixin._choose_local_action(host, p, **kw)
            )
            with (
                patch("core.settings.set"),
                patch("core.settings.get", return_value=""),
                patch(
                    "PySide6.QtWidgets.QFileDialog.getOpenFileNames",
                    return_value=(paths, ""),
                ),
                patch("display.save_guard.decide", return_value=choice) as decision,
            ):
                MonitoringMixin._open_job_monitor(host, force_choose=True)
            return decision, host._show_job_monitor

        for paths in ([str(self.path)], [str(self.path), str(self.path)]):
            decision, show = case(paths, None)
            self.assertEqual(decision.call_count, len(paths))
            show.assert_not_called()
            self.out.write_text("previous")
            decision, show = case(paths, "view")
            self.assertEqual(show.call_count, len(paths))
            self.assertTrue(
                all(
                    Path(call.args[0]).samefile(self.out)
                    and not call.kwargs.get("require_start")
                    for call in show.call_args_list
                )
            )
            decision, show = case(paths, "run")
            self.assertTrue(show.call_args.kwargs["require_start"])
            self.assertIn(self.out.resolve(), show.call_args.kwargs["overwrite"])
            self.out.unlink()

    def test_input_recovery_and_wizard_cannot_replace_active_files(self):
        from PySide6.QtWidgets import QFileDialog

        from modules.input_viewer import build_widget
        from modules.job_submit import build_dialog

        old = self.path.read_bytes()
        queue = DynamicJobScheduler()
        queue.add_job(self.path)
        panel = build_widget({"input_echo": "! HF", "source_path": str(self.out)})
        wizard = build_dialog(
            None,
            {"symbols": ["He"], "coords": [[0.0, 0.0, 0.0]], "charge": 0, "mult": 1},
        )
        self.addCleanup(panel.close)
        self.addCleanup(wizard.close)
        with (
            patch.object(
                QFileDialog,
                "getSaveFileName",
                return_value=(str(self.path.with_suffix("")), ""),
            ),
            patch("display.save_guard.decide", return_value=None) as decision,
        ):
            panel._save_as()
            wizard._on_generate()
            self.assertEqual(decision.call_count, 2)
        self.assertEqual(old, self.path.read_bytes())

    def test_direct_save_does_not_touch_busy_file(self):
        w = self.host
        doc = {
            "path": str(self.path),
            "saved_path": str(self.path),
            "_bound_target": True,
            "dirty": True,
            "_saved_stamp": file_guard.revision(self.path),
        }
        w._docs = [doc]
        w._doc_by_path = lambda _: doc
        w._editing = False
        w.canvas = SimpleNamespace(symbols=["He"], coords=[[1, 0, 0]])
        w._current_path, w._meta, w._frames = str(self.path), {}, []
        w.lbl_status = Mock()
        queue = DynamicJobScheduler()
        queue.add_job(self.path)
        old = self.path.read_bytes()
        with (
            patch("display.save_guard.decide", return_value=None),
            patch("core.settings.get", side_effect=lambda k, d=None: d),
        ):
            self.assertIsNone(save_current(w))
        self.assertEqual(old, self.path.read_bytes())
        self.assertTrue(doc["dirty"])
