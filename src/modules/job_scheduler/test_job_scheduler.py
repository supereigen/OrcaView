# -*- coding: utf-8 -*-
"""job_scheduler 单元测试：默认核数解析、覆写与动态装箱补位。"""
from __future__ import annotations

import tempfile
import unittest
from unittest.mock import Mock, patch
import subprocess
from pathlib import Path

from . import DynamicJobScheduler, apply_resource_override, parse_inp_resources


class _FakeProc:
    def __init__(self):
        self._rc = None

    def poll(self):
        return self._rc

    def finish(self, rc=0):
        self._rc = rc


class JobSchedulerTests(unittest.TestCase):
    def test_resource_end_on_nprocs_line(self):
        scf = "%scf\n  MaxIter 333\n  TolE 1e-9\nend\n"
        patched = apply_resource_override("! HF PAL4\n%pal\n nprocs 4 end\n" + scf, 9, 3000)
        self.assertIn(scf, patched)
        self.assertNotIn("PAL4", patched)
        self.assertIn("nprocs 9", patched)

    def test_parse_and_override(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.inp"
            p.write_text("! B3LYP def2-SVP\n%pal nprocs 4 end\n%maxcore 2000\n* xyz 0 1\nO 0 0 0\n*\n",
                         encoding="utf-8")
            self.assertEqual(parse_inp_resources(p), (4, 2000))
            patched = apply_resource_override(p.read_text(encoding="utf-8"), 8, 3000)
            self.assertIn("nprocs 8", patched)
            self.assertIn("%maxcore 3000", patched)

    def test_enforce_limits_deduplicate_and_preserve_output(self):
        launch = Mock(return_value=_FakeProc())
        sched = DynamicJobScheduler(4, 4096, launcher=launch)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "one.inp"
            path.write_text("! PAL16\n%maxcore 1500\n")
            job = sched.add_job(path)
            self.assertIs(job, sched.add_job(path.parent / "." / path.name))
            self.assertEqual(sched.tick(), [])
            sched.max_cores = 16
            self.assertEqual(sched.tick(), [])
            sched.max_memory_mb = 24000
            self.assertEqual(sched.tick(), [job])
            self.assertIs(job, sched.add_job(path))
            launch.assert_called_once_with(job)

    @patch("core.orca_scheduler.find_orca_exe", return_value="fake")
    @patch("core.orca_scheduler.subprocess.Popen")
    def test_write_failure_and_existing_outputs(self, popen, _exe):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "a.inp"
            path.write_text("! HF")
            old = Path(td) / "a_sched.inp"
            old.write_text("original")
            writer = Mock(return_value=Mock(ok=False, message="no space"))
            sched = DynamicJobScheduler(inp_writer=writer)
            job = sched.add_job(path, override=True)
            self.assertFalse(sched.tick())
            self.assertEqual(job.status, "failed")
            self.assertEqual(old.read_text(), "original")
            self.assertNotEqual(writer.call_args.args[0], old)
            self.assertFalse(writer.call_args.args[0].with_suffix(".out").exists())
            path.with_suffix(".gbw").write_bytes(b"orbitals")
            sched.add_job(path)
            self.assertFalse(sched.tick())
            self.assertFalse(path.with_suffix(".out").exists())
            path.with_suffix(".gbw").unlink()
            path.with_suffix(".out").write_text("results")
            sched.add_job(path)
            self.assertFalse(sched.tick())
            self.assertEqual(path.with_suffix(".out").read_text(), "results")
            popen.assert_not_called()

    @patch("core.orca_scheduler.find_orca_exe", return_value="orca")
    @patch("core.orca_scheduler.subprocess.Popen")
    def test_output_reserved_before_writing_input(self, popen, _exe):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "a.inp"
            path.write_text("! HF")
            def writer(dst, text):
                with self.assertRaises(FileExistsError):
                    dst.with_suffix(".out").open("xb")
                dst.write_text(text)
                return Mock(ok=True)
            sched = DynamicJobScheduler(inp_writer=writer)
            sched.add_job(path, override=True)
            self.assertTrue(sched.tick())
            popen.assert_called_once()

    def test_failed_termination_keeps_reservation(self):
        proc = Mock(pid=37)
        proc.poll.return_value = None
        proc.wait.side_effect = subprocess.TimeoutExpired("fake", 5)
        sched = DynamicJobScheduler(2, 4096, launcher=lambda job: proc)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "a.inp"
            path.write_text("! HF")
            job = sched.add_job(path)
            sched.tick()
            with patch("core.orca_scheduler.subprocess.run", side_effect=OSError):
                self.assertFalse(sched.cancel_job(0))
            self.assertEqual(job.status, "running")
            self.assertEqual(sched.used_resources(), (1, 4096))
            self.assertFalse(sched.remove_job(0))

    def test_new_job_peaks_and_changes_after_queueing(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "multi.inp"
            path.write_text("! PAL2\n%maxcore 2000\n$new_job\n! HF\n%pal nprocs 8 end\n%maxcore 512\n")
            sched = DynamicJobScheduler(8, 4096, launcher=lambda job: _FakeProc())
            job = sched.add_job(path)
            self.assertEqual((job.nprocs, job.total_mem_mb), (8, 4096))
            path.write_text("! PAL2\n%maxcore 512\n$new_job\n! PAL16\n%maxcore 2000\n")
            self.assertEqual(sched.tick(), [])
            self.assertEqual((job.nprocs, job.total_mem_mb), (16, 32000))

    def test_dynamic_bin_packing_and_backfill(self):
        procs: dict[str, _FakeProc] = {}

        def _launch(job):
            fp = _FakeProc()
            procs[job.inp_path.name] = fp
            return fp

        with tempfile.TemporaryDirectory() as td:
            paths = []
            for name, np_val in (("j1.inp", 4), ("j2.inp", 4), ("j3.inp", 4)):
                p = Path(td) / name
                p.write_text(f"! B3LYP\n%pal nprocs {np_val} end\n%maxcore 1000\n", encoding="utf-8")
                paths.append(p)

            sched = DynamicJobScheduler(max_cores=8, max_memory_mb=16000, launcher=_launch)
            for p in paths:
                sched.add_job(p, override=False)

            started1 = sched.tick()
            self.assertEqual(len(started1), 2)
            self.assertEqual(sched.used_resources(), (8, 8000))

            # 结束 j1 后，下一次 tick 立刻顶上 j3
            procs["j1.inp"].finish(0)
            started2 = sched.tick()
            self.assertEqual(len(started2), 1)
            self.assertEqual(started2[0].inp_path.name, "j3.inp")
            self.assertEqual(sched.used_resources(), (8, 8000))


if __name__ == "__main__":
    unittest.main()
