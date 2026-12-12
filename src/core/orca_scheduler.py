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

from core import settings, textio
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
    _active_run_inp: Path | None = None
    diagnostic: str = ""
    cancelling: bool = False
    peak_memory_mb: int | None = None

    @property
    def total_mem_mb(self) -> int:
        return self.peak_memory_mb or self.nprocs * self.maxcore_mb


def _resource_peaks(inp_path: str | Path) -> tuple[int, int, int]:
    """Peak cores, per-core budget and simultaneous memory of sequential jobs."""
    text, _ = textio.read_text(inp_path)
    text = re.sub(r"#[^\r\n]*", "", text)
    cores, budget = 1, 1500
    peak_cores = peak_budget = peak_memory = 0
    for section in re.split(r"(?im)^[ \t]*\$new_job\b", text):
        if not section.strip():
            continue
        counts = re.findall(r"(?i)%pal\b(?:(?!\bend\b)[\s\S])*?\bnprocs\s+(\d+)", section)
        counts += re.findall(r"(?im)^\s*![^\r\n]*?\bPAL(\d+)\b", section)
        budgets = re.findall(r"(?i)%maxcore\s+(\d+)", section)
        if counts:
            cores = max(1, max(map(int, counts)))
        if budgets:
            budget = max(128, max(map(int, budgets)))
        peak_cores = max(peak_cores, cores)
        peak_budget = max(peak_budget, budget)
        peak_memory = max(peak_memory, cores * budget)
    return peak_cores or 1, peak_budget or 1500, peak_memory or 1500


def parse_inp_resources(inp_path: str | Path) -> tuple[int, int]:
    return _resource_peaks(inp_path)[:2]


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


def _job_key(path: Path) -> str:
    """One output prefix per working directory, including aliases of the same path."""
    return os.path.normcase(str(path.resolve().with_suffix(".out")))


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
        self._probe_pending = False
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
        p = Path(inp_path).resolve()
        existing = self.find_active(p)
        if existing is not None:
            return existing
        def_np, def_mc, peak_memory = _resource_peaks(p)
        job = ScheduledJob(
            inp_path=p,
            nprocs=int(nprocs) if (override and nprocs) else def_np,
            maxcore_mb=int(maxcore_mb) if (override and maxcore_mb) else def_mc,
            override_resources=override,
            peak_memory_mb=None if override else peak_memory,
        )
        self.jobs.append(job)
        self.notify_listeners()
        return job

    def find_active(self, path: str | Path) -> ScheduledJob | None:
        key = _job_key(Path(path))
        return next((j for j in self.jobs if j.status in ("queued", "running")
                     and (key == _job_key(j.inp_path) or
                          (j._active_run_inp and key == _job_key(j._active_run_inp)))), None)

    def status_text(self, job: ScheduledJob) -> str:
        if job.cancelling:
            return tr("正在取消")
        if job.status == "queued" and (job.nprocs > self.max_cores or job.total_mem_mb > self.max_memory_mb):
            return tr("超出资源上限")
        if job.diagnostic:
            return job.diagnostic
        return {"queued": tr("排队中"), "running": tr("运行中"), "done": tr("已完成"),
                "failed": tr("失败"), "cancelled": tr("已取消")}.get(job.status, job.status)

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
            orig, _ = textio.read_text(job.inp_path)
            patched = apply_resource_override(orig, job.nprocs, job.maxcore_mb)
            if self._inp_writer is None:
                raise RuntimeError(tr("未绑定输入文件写出器"))
            for seq in range(1, 10001):
                suffix = "_sched" if seq == 1 else f"_sched_{seq}"
                cand = job.inp_path.with_stem(job.inp_path.stem + suffix)
                if (self.find_active(cand) or cand.exists() or cand.with_suffix(".out").exists()
                        or cand.with_suffix(".gbw").exists()):
                    continue
                run_inp = cand
                break
            else:
                raise FileExistsError(job.inp_path)
        job._active_run_inp = run_inp
        out_path = run_inp.with_suffix(".out")
        # Reserve the output before writing any resource copy. Other instances
        # sharing this folder must never replace a running job's input.
        with out_path.open("xb") as fh:
            try:
                gbw = run_inp.with_suffix(".gbw")
                if gbw.exists():
                    raise FileExistsError(gbw)
                if job.override_resources:
                    if run_inp.exists():
                        raise FileExistsError(run_inp)
                    written = self._inp_writer(run_inp, patched)
                    if not getattr(written, "ok", False) or not run_inp.is_file():
                        raise OSError(getattr(written, "message", "") or tr("写入失败"))
                return subprocess.Popen(
                    [orca, run_inp.name], cwd=str(run_inp.parent), stdout=fh,
                    stderr=subprocess.STDOUT, creationflags=_NO_WIN,
                )
            except Exception:
                fh.close()
                out_path.unlink(missing_ok=True)
                raise

    def cancel_job(self, index: int) -> bool:
        if not (0 <= index < len(self.jobs)):
            return False
        job = self.jobs[index]
        if job.status == "queued":
            job.status = "cancelled"
            self.notify_listeners()
            return True
        proc = job._proc
        if job.status != "running" or proc is None or job.cancelling:
            return False
        job.cancelling = True
        job.diagnostic = ""
        self.notify_listeners()

        def terminate():
            if proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=5, creationflags=_NO_WIN, check=True)
                else:
                    proc.terminate()
                proc.wait(timeout=5)
            return proc.poll()

        def complete(rc, err):
            if job._proc is not proc:
                return
            job.cancelling = False
            if err or rc is None:
                job.diagnostic = tr("终止失败，仍在监控")
            else:
                job.status = "cancelled"
                job.returncode = rc
                job._proc = None
            self.notify_listeners()

        if self is _SHARED_SCHEDULER:
            from core.tasks import run_in_background
            run_in_background(terminate, on_done=complete, control=True)
            return True
        try:
            rc = terminate()
        except (OSError, subprocess.SubprocessError):
            rc = None
        complete(rc, None)
        return job.status == "cancelled"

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

    def request_tick(self) -> None:
        """Run the slow process census off the Qt thread. Commit decisions only on it."""
        if self._probe_pending or not self.is_running:
            return
        if not self.count_external or not any(j.status == "queued" for j in self.jobs):
            self.tick()
            return
        from core.tasks import run_in_background
        self._probe_pending = True
        managed = {int(j._proc.pid) for j in self.jobs if j._proc is not None}

        def ready(count, err):
            self._probe_pending = False
            if self.is_running and err is None:
                self.tick(external_cores=count)

        run_in_background(_external_orca_cores, (managed,), on_done=ready, control=True)

    def tick(self, *, count_external: bool = False, external_cores: int = 0) -> list[ScheduledJob]:
        """执行一次调度心跳：回收已完成任务并按装箱策略启动可装入的下一批任务。"""
        for job in self.jobs:
            if job.status == "running" and job._proc is not None and not job.cancelling:
                rc = job._proc.poll()
                if rc is not None:
                    job.diagnostic = ""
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
        used_c += external_cores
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
            if any(j.status == "running" and _job_key(job.inp_path) in
                   (_job_key(j.inp_path), _job_key(j._active_run_inp or j.inp_path)) for j in self.jobs):
                continue
            if not job.override_resources and job.peak_memory_mb is not None:
                try:
                    job.nprocs, job.maxcore_mb, job.peak_memory_mb = _resource_peaks(job.inp_path)
                except OSError as exc:
                    job.status, job.diagnostic = "failed", str(exc)
                    continue
            if used_c + job.nprocs <= self.max_cores and used_m + job.total_mem_mb <= self.max_memory_mb:
                try:
                    job._proc = self._launcher(job)
                    job.status = "running"
                    used_c += job.nprocs
                    used_m += job.total_mem_mb
                    started.append(job)
                except Exception as exc:  # noqa: BLE001
                    job.status = "failed"
                    job.diagnostic = f"{tr('失败')} · {exc}"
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
                _SHARED_TIMER.timeout.connect(sched.request_tick)
            _SHARED_TIMER.setInterval(max(1, int(sched.poll_interval_sec)) * 1000)
            if running:
                sched.request_tick()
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
