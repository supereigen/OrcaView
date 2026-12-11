# -*- coding: utf-8 -*-
"""core.orca_scheduler —— 多任务动态装箱并联调度核心引擎（零业务模块依赖）。

供 `modules.job_submit`（第 5 页统一任务队列）与 `modules.job_scheduler` 共享同一套
实时队列与后台轮询状态，严格遵守 D-10 模块隔离与 `file_output` 唯一落盘边界。
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Callable

from core import settings
from core.i18n import tr

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class ScheduledJob:
    inp_path: Path
    nprocs: int
    maxcore_mb: int
    override_resources: bool = False
    status: str = "queued"        # queued | running | done | failed | cancelled
    returncode: int | None = None
    _proc: subprocess.Popen | None = None
    _log_fh: object | None = None

    @property
    def total_mem_mb(self) -> int:
        return self.nprocs * self.maxcore_mb


def parse_inp_resources(inp_path: str | Path) -> tuple[int, int]:
    """从 `.inp` 提取默认 `(nprocs, maxcore_mb)`；缺省按 `(1, 1500)`。"""
    text = Path(inp_path).read_text(encoding="utf-8", errors="replace")
    nprocs = 1
    m = re.search(r"%pal[\s\S]*?nprocs\s+(\d+)", text, re.I)
    if m:
        nprocs = max(1, int(m.group(1)))
    else:
        m2 = re.search(r"^\s*![^\r\n]*\bPAL(\d+)\b", text, re.I | re.M)
        if m2:
            nprocs = max(1, int(m2.group(1)))
    maxcore = 1500
    mc = re.search(r"%maxcore\s+(\d+)", text, re.I)
    if mc:
        maxcore = max(128, int(mc.group(1)))
    return nprocs, maxcore


def apply_resource_override(inp_text: str, nprocs: int, maxcore_mb: int) -> str:
    """将覆写的核数与内存按单步或 `$new_job` 分段安全写入 `.inp` 文本（仅清理 `!` 行上的 PAL<n>，不触碰文件名或注释）。"""
    def _clean_bang_pal(line: str) -> str:
        stripped = line.lstrip()
        if not stripped.startswith("!"):
            return line
        code, sep, comment = line.partition("#")
        cleaned = re.sub(r"(?i)(?<![\w.-])PAL\d+\b", "", code)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        return f"{cleaned}{sep}{comment}" if sep else cleaned

    def _patch_section(sec: str) -> str:
        if not sec.strip():
            return sec
        s_out = re.sub(
            r"(?ims)^[ \t]*%pal\b(?:[^\r\n#]*?\bend\b[ \t]*\r?\n?|[\s\S]*?^[ \t]*end\b[ \t]*\r?\n?)",
            "",
            sec,
        )
        s_out = re.sub(r"(?im)^[ \t]*%maxcore\s+\d+[^\r\n]*\r?\n?", "", s_out)
        lines = [_clean_bang_pal(ln) for ln in s_out.splitlines(keepends=True)]
        header = f"%pal nprocs {int(nprocs)} end\n%maxcore {int(maxcore_mb)}\n"
        insert_at = 0
        for idx, ln in enumerate(lines):
            if ln.lstrip().startswith("!"):
                insert_at = idx + 1
                break
        lines.insert(insert_at, header)
        return "".join(lines)

    parts = re.split(r"(?im)(^[ \t]*\$new_job\b[^\r\n]*\r?\n?)", inp_text)
    rebuilt: list[str] = []
    for idx, chunk in enumerate(parts):
        if idx % 2 == 1:
            rebuilt.append(chunk)
        else:
            rebuilt.append(_patch_section(chunk))
    return "".join(rebuilt)


def find_orca_exe() -> str | None:
    d = settings.resolve_orca_dir()
    if d and os.path.isdir(d):
        for nm in ("orca.exe", "orca"):
            c = os.path.join(d, nm)
            if os.path.isfile(c):
                return c
    cfg = settings.get("orca_exe", "")
    if cfg and os.path.isfile(cfg):
        return cfg
    found = shutil.which("orca")
    if found:
        return found
    for cand in (r"D:\Apps\ORCA_6.1.1\orca.exe", r"C:\ORCA\orca.exe", r"C:\Program Files\ORCA\orca.exe"):
        if os.path.isfile(cand):
            return cand
    return None


def _external_orca_cores(managed_pids: set[int]) -> int:
    """探测本机非本调度器托管的外部运行中 ORCA 进程占用的核数估算（避免 CPU 超载）。"""
    if os.name != "nt":
        return 0
    try:
        enc = "mbcs" if os.name == "nt" else "utf-8"
        cp = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq orca*.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding=enc, errors="replace",
            timeout=3, creationflags=_NO_WIN,
        )
        ext = 0
        for ln in (cp.stdout or "").splitlines():
            parts = [p.strip('"') for p in ln.split(",")]
            if len(parts) >= 2 and parts[0].lower().startswith("orca") and "view" not in parts[0].lower():
                try:
                    pid = int(parts[1])
                except ValueError:
                    continue
                if pid not in managed_pids:
                    ext += 1
        return ext
    except Exception:  # noqa: BLE001
        return 0


class DynamicJobScheduler:
    """纯逻辑动态装箱调度引擎（易于独立单测与真机运行）。"""

    def __init__(
        self,
        max_cores: int | None = None,
        max_memory_mb: int = 32768,
        *,
        launcher: Callable[[ScheduledJob], subprocess.Popen] | None = None,
        inp_writer: Callable[[Path, str], object] | None = None,
    ):
        self.max_cores = max(1, int(max_cores or (os.cpu_count() or 8)))
        self.max_memory_mb = max(512, int(max_memory_mb))
        self.jobs: list[ScheduledJob] = []
        self._inp_writer = inp_writer
        self._launcher = launcher or self._default_launch
        self.is_running: bool = False
        self.count_external: bool = True
        self.poll_interval_sec: int = 2
        self._listeners: list[Callable[[], None]] = []

    def set_inp_writer(self, writer: Callable[[Path, str], object]) -> None:
        if self._inp_writer is None and writer is not None:
            self._inp_writer = writer

    def add_listener(self, cb: Callable[[], None]) -> None:
        if cb not in self._listeners:
            self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[], None]) -> None:
        if cb in self._listeners:
            self._listeners.remove(cb)

    def notify_listeners(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass

    def add_job(
        self,
        inp_path: str | Path,
        *,
        override: bool = False,
        nprocs: int | None = None,
        maxcore_mb: int | None = None,
    ) -> ScheduledJob:
        p = Path(inp_path)
        def_np, def_mc = parse_inp_resources(p)
        job = ScheduledJob(
            inp_path=p,
            nprocs=int(nprocs) if (override and nprocs) else def_np,
            maxcore_mb=int(maxcore_mb) if (override and maxcore_mb) else def_mc,
            override_resources=override,
        )
        self.jobs.append(job)
        self.notify_listeners()
        return job

    def used_resources(self) -> tuple[int, int]:
        cores = sum(j.nprocs for j in self.jobs if j.status == "running")
        mem = sum(j.total_mem_mb for j in self.jobs if j.status == "running")
        return cores, mem

    def _default_launch(self, job: ScheduledJob) -> subprocess.Popen:
        orca = find_orca_exe()
        if not orca:
            raise FileNotFoundError(tr("未找到 ORCA 可执行文件，请先配置 ORCA 路径。"))
        run_inp = job.inp_path
        if job.override_resources:
            orig = job.inp_path.read_text(encoding="utf-8", errors="replace")
            patched = apply_resource_override(orig, job.nprocs, job.maxcore_mb)
            busy_paths = {
                os.path.normcase(str(getattr(j, "_active_run_inp", j.inp_path)))
                for j in self.jobs
                if j is not job and j.status == "running"
            }
            cand = job.inp_path.with_name(f"{job.inp_path.stem}_sched{job.inp_path.suffix}")
            seq = 2
            while os.path.normcase(str(cand)) in busy_paths:
                cand = job.inp_path.with_name(f"{job.inp_path.stem}_sched_{seq}{job.inp_path.suffix}")
                seq += 1
            run_inp = cand
            if self._inp_writer is None:
                raise RuntimeError(tr("未绑定输入文件写出器"))
            self._inp_writer(run_inp, patched)
        job._active_run_inp = run_inp  # type: ignore[attr-defined]
        out_path = run_inp.with_suffix(".out")
        with open(out_path, "wb") as fh:
            return subprocess.Popen(
                [orca, str(run_inp.name)],
                cwd=str(run_inp.parent),
                stdout=fh,
                stderr=subprocess.STDOUT,
                creationflags=_NO_WIN,
            )

    def cancel_job(self, index: int) -> bool:
        if not (0 <= index < len(self.jobs)):
            return False
        job = self.jobs[index]
        if job.status not in ("queued", "running"):
            return False
        if job.status == "running" and job._proc is not None:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(job._proc.pid)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=5, creationflags=_NO_WIN,
                    )
                else:
                    job._proc.terminate()
            except Exception:  # noqa: BLE001
                pass
            job._proc = None
            if job._log_fh is not None:
                try:
                    job._log_fh.close()
                except Exception:  # noqa: BLE001
                    pass
                job._log_fh = None
        job.status = "cancelled"
        self.notify_listeners()
        return True

    def move_job(self, index: int, delta: int) -> int:
        target = index + delta
        if 0 <= index < len(self.jobs) and 0 <= target < len(self.jobs):
            self.jobs[index], self.jobs[target] = self.jobs[target], self.jobs[index]
            self.notify_listeners()
            return target
        return index

    def remove_job(self, index: int) -> bool:
        if 0 <= index < len(self.jobs) and self.jobs[index].status != "running":
            self.jobs.pop(index)
            self.notify_listeners()
            return True
        return False

    def clear_finished(self) -> int:
        before = len(self.jobs)
        self.jobs = [j for j in self.jobs if j.status in ("queued", "running")]
        removed = before - len(self.jobs)
        if removed:
            self.notify_listeners()
        return removed

    def tick(self, *, count_external: bool = False) -> list[ScheduledJob]:
        """执行一次调度心跳：回收已完成任务并按装箱策略启动可装入的下一批任务。"""
        for job in self.jobs:
            if job.status == "running" and job._proc is not None:
                rc = job._proc.poll()
                if rc is not None:
                    job.returncode = rc
                    job.status = "done" if rc == 0 else "failed"
                    job._proc = None
                    if job._log_fh is not None:
                        try:
                            job._log_fh.close()
                        except Exception:  # noqa: BLE001
                            pass
                        job._log_fh = None

        started: list[ScheduledJob] = []
        used_c, used_m = self.used_resources()
        if count_external:
            managed = {
                int(pid) for j in self.jobs
                if j.status == "running" and j._proc is not None
                and (pid := getattr(j._proc, "pid", None)) is not None
            }
            used_c += _external_orca_cores(managed)
        queued = [j for j in self.jobs if j.status == "queued"]
        queued.sort(key=lambda j: j.nprocs, reverse=True)
        for job in queued:
            idle_all = (used_c == 0 and used_m == 0)
            fits_cores = (used_c + job.nprocs <= self.max_cores) or idle_all
            fits_mem = (used_m + job.total_mem_mb <= self.max_memory_mb) or idle_all
            if fits_cores and fits_mem:
                try:
                    job._proc = self._launcher(job)
                    job.status = "running"
                    used_c += job.nprocs
                    used_m += job.total_mem_mb
                    started.append(job)
                except Exception:  # noqa: BLE001
                    job.status = "failed"
        self.notify_listeners()
        return started


_SHARED_SCHEDULER: DynamicJobScheduler | None = None
_SHARED_TIMER = None


def get_shared_scheduler(
    inp_writer: Callable[[Path, str], object] | None = None,
) -> DynamicJobScheduler:
    """获取进程级共享的动态调度器实例（使输入文件构建器第 5 页与菜单入口共享实时队列）。"""
    global _SHARED_SCHEDULER
    if _SHARED_SCHEDULER is None:
        _SHARED_SCHEDULER = DynamicJobScheduler(inp_writer=inp_writer)
    elif inp_writer is not None:
        _SHARED_SCHEDULER.set_inp_writer(inp_writer)
    return _SHARED_SCHEDULER


def set_shared_scheduler_running(running: bool) -> None:
    """启停绑定在 QApplication 生命周期上的后台调度心跳，关闭配置窗后队列仍继续自动补位。"""
    global _SHARED_TIMER
    sched = get_shared_scheduler()
    sched.is_running = bool(running)
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            if _SHARED_TIMER is None:
                _SHARED_TIMER = QTimer(app)
                _SHARED_TIMER.timeout.connect(lambda: sched.tick(count_external=sched.count_external))
            _SHARED_TIMER.setInterval(max(1, int(sched.poll_interval_sec)) * 1000)
            if running:
                sched.tick(count_external=sched.count_external)
                _SHARED_TIMER.start()
            else:
                _SHARED_TIMER.stop()
    except Exception:  # noqa: BLE001
        pass
    sched.notify_listeners()


def set_shared_scheduler_interval(seconds: int) -> None:
    sched = get_shared_scheduler()
    sched.poll_interval_sec = max(1, min(60, int(seconds)))
    if _SHARED_TIMER is not None:
        try:
            _SHARED_TIMER.setInterval(sched.poll_interval_sec * 1000)
        except RuntimeError:
            pass
