# -*- coding: utf-8 -*-
"""job_scheduler 单元测试：默认核数解析、覆写与动态装箱补位。"""
from __future__ import annotations

import tempfile
import unittest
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
    def test_parse_and_override(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.inp"
            p.write_text("! B3LYP def2-SVP\n%pal nprocs 4 end\n%maxcore 2000\n* xyz 0 1\nO 0 0 0\n*\n",
                         encoding="utf-8")
            self.assertEqual(parse_inp_resources(p), (4, 2000))
            patched = apply_resource_override(p.read_text(encoding="utf-8"), 8, 3000)
            self.assertIn("nprocs 8", patched)
            self.assertIn("%maxcore 3000", patched)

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
