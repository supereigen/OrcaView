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

from core import settings, textio, job_files
from core.file_guard import revision, changed, same_path
from core.i18n import tr
from core.orca_syntax import uncomment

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
    overwrite: dict | None = None
    peak_memory_mb: int | None = None
    verified_revision: tuple | None = None
    needs_review: bool = False
    resource_basis: str = ""
    launching: bool = False

    @property
    def total_mem_mb(self) -> int:
        return self.peak_memory_mb or self.nprocs * self.maxcore_mb


def _resource_peaks(inp_path: str | Path) -> tuple[int, int, int]:
    """Peak cores, per-core budget and simultaneous memory of sequential jobs."""
    text, _ = textio.read_text(inp_path)
    return resource_peaks(text)


def resource_steps(text: str, *, default_maxcore=4096):
    """Return active resource values and their sources. A serial job can inherit either setting."""
    cores,budget=1,default_maxcore
    origin="default"
    for section in re.split(r"(?im)^[ \t]*\$new_job\b", uncomment(text)):
        if not section.strip():
            continue
        counts=re.findall(r"(?im)^[ \t]*%[ \t]*pal\b(?:(?!\bend\b)[\s\S])*?\bnprocs(?:_world)?(?:\s*=\s*|\s+)(\d+)", section)
        counts+=re.findall(r"(?im)^[ \t]*![^\r\n]*?\bPAL(\d+)\b",section)
        budgets=re.findall(r"(?im)^[ \t]*%[ \t]*maxcore\s+(\d+)",section)
        if counts:
            cores=max(1,max(map(int,counts)))
        if budgets:
            budget=max(1,max(map(int,budgets)))
            origin="input"
        yield cores,budget,origin
        origin="inherited"


def resource_peaks(text: str, *, default_maxcore=4096) -> tuple[int, int, int]:
    rows=list(resource_steps(text,default_maxcore=default_maxcore)) or [(1,default_maxcore,"default")]
    return max(r[0] for r in rows),max(r[1] for r in rows),max(r[0]*r[1] for r in rows)


def resource_note(text):
    labels={"default":tr("未写 MaxCore，按 ORCA 6.1 默认值估算"),
            "input":tr("输入指定"),"inherited":tr("沿用上一步")}
    return "\n".join(tr("第 {i} 步 · {c} 核 × {m} MB = {total} MB（{source}）",
                    i=i,c=c,m=m,total=c*m,source=labels[how])
                     for i,(c,m,how) in enumerate(resource_steps(text),1))


def parse_inp_resources(inp_path: str | Path) -> tuple[int, int]:
    return _resource_peaks(inp_path)[:2]


def patch_resources(section: str, cores=None, memory=None) -> str:
    """Patch only active numeric values. Never match across another input block."""
    additions = []
    if cores is not None:
        pal = re.compile(r"(?im)^[ \t]*%[ \t]*pal\b")
        route = re.compile(r"(?i)(?<!\S)PAL\d+(?=\s|$)")
        lines = []
        for line in section.splitlines(keepends=True):
            if line.lstrip().startswith("!"):
                for match in reversed(list(route.finditer(uncomment(line)))):
                    line=line[:match.start()]+line[match.end():]
            lines.append(line)
        section = "".join(lines)
        if pal.search(uncomment(section)):
            masked = uncomment(section)
            for start in reversed(list(pal.finditer(masked))):
                end = re.search(r"(?im)\bend\b|^[ \t]*[%*!$]", masked[start.end():])
                if not end or end[0].lower() != "end":
                    raise ValueError(tr("无法安全修改 %pal，请检查输入。"))
                stop = start.end() + end.start()
                positions = list(re.finditer(r"(?i)\bnprocs(?:_world)?(?:\s*=\s*|\s+)(\d+)\b", masked[start.end():stop]))
                if not positions:
                    section = section[:stop] + f" nprocs {int(cores)} " + section[stop:]
                for m in reversed(positions):
                    a,b = m.span(1)
                    section = section[:start.end()+a] + str(int(cores)) + section[start.end()+b:]
        else:
            additions.append(f"%pal nprocs {int(cores)} end")
    if memory is not None:
        section, count = re.subn(r"(?im)^([ \t]*%[ \t]*maxcore\s+)\d+\b",
                                  lambda m: m[1] + str(int(memory)), section)
        if not count:
            additions.append(f"%maxcore {int(memory)}")
    if additions:
        pos = re.search(r"(?m)^[ \t]*![^\n]*(?:\n|$)", section)
        at = pos.end() if pos else 0
        sep = "\n" if at and section[at-1] != "\n" else ""
        section = section[:at] + sep + "\n".join(additions) + "\n" + section[at:]
    return section


def apply_resource_override(inp_text: str, nprocs: int, maxcore_mb: int) -> str:
    parts = re.split(r"(?im)(^[ \t]*\$new_job\b[^\r\n]*\r?\n?)", inp_text)
    return "".join(patch_resources(part, nprocs, maxcore_mb) if i % 2 == 0 and part.strip()
                   else part for i, part in enumerate(parts))


def discovery_key():
    """All user-controlled discovery inputs, used only within one submission."""
    return tuple(settings.get(k,"") for k in ("orca_dir","orca_exe","orca_path","orca_version")) + tuple(
        os.environ.get(k,"") for k in ("ORCA_PATH","ORCA_DIR","ORCA_HOME","PATH")
    )


def find_orca_exe() -> str | None:
    from core import orca_discovery

    d = settings.resolve_orca_dir()
    if d and os.path.isdir(d):
        for nm in ("orca.exe", "orca") if os.name == "nt" else ("orca", "orca.exe"):
            c = os.path.join(d, nm)
            if os.path.isfile(c):
                return c
    cfg = settings.get("orca_exe", "")
    if cfg and os.path.isfile(cfg):
        return cfg
    for key in ("ORCA_PATH", "ORCA_DIR", "ORCA_HOME"):
        if os.environ.get(key):
            for name in ("orca.exe", "orca") if os.name == "nt" else ("orca", "orca.exe"):
                cand = os.path.join(os.environ[key], name)
                if os.path.isfile(cand):
                    return cand
    best = orca_discovery.find_best_orca_exe()
    if best:
        return best
    found = shutil.which("orca")
    if found:
        return found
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
        job_files.register_queue(self)
        self._inp_writer = inp_writer
        self._launcher = launcher or self._default_launch
        self._running = self._paused = False
        self.count_external: bool = True
        self.poll_interval_sec: int = 2
        self._probe_pending = False
        self._listeners: list[Callable[[], None]] = []

    @property
    def is_running(self):
        return self._running

    @is_running.setter
    def is_running(self, value):
        self._running = bool(value)
        self._paused = not self._running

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
        overwrite=None, verified=None,
    ) -> ScheduledJob:
        p = Path(inp_path).resolve()
        existing = self.find_active(p)
        if existing is not None:
            return existing
        stamp = revision(p)
        if not stamp or (verified and verified[0] != stamp):
            raise changed(p)
        if isinstance(overwrite, job_files.Approval):
            overwrite.verify_input(p)
        if job_files.busy(p, external=False):
            raise FileExistsError(tr("同名任务正在排队或运行，请等待结束或另存文件。"))
        source=job_files.validate_file(p) if not verified else None
        def_np,def_mc,peak_memory=verified[1] if verified else resource_peaks(source)
        if stamp != revision(p):
            raise changed(p)
        job = ScheduledJob(
            inp_path=p, overwrite=overwrite,verified_revision=stamp,
            nprocs=int(nprocs) if (override and nprocs) else def_np,
            maxcore_mb=int(maxcore_mb) if (override and maxcore_mb) else def_mc,
            override_resources=override,
            peak_memory_mb=None if override else peak_memory,
            resource_basis=tr("队列覆盖") if override else (resource_note(source) if source else tr("已核对输入文件")),
        )
        self.jobs.append(job)
        self.notify_listeners()
        return job

    def accept_current(self, job, stamp, approval, *, validated=False):
        """Adopt only the revision explicitly reviewed in the queue or Save dialog."""
        if job.launching or job.status != "queued" or not stamp or stamp != revision(job.inp_path):
            raise changed(job.inp_path)
        peaks = (_resource_peaks(job.inp_path) if validated
                 else resource_peaks(job_files.validate_file(job.inp_path)))
        if isinstance(approval, job_files.Approval):
            approval.verify_input(job.inp_path)
        if stamp != revision(job.inp_path):
            raise changed(job.inp_path)
        if not job.override_resources:
            job.nprocs, job.maxcore_mb, job.peak_memory_mb = peaks
        job.overwrite = approval
        job.verified_revision = stamp
        job.needs_review = False
        job.diagnostic = ""
        self.notify_listeners()

    def find_active(self, path: str | Path) -> ScheduledJob | None:
        self.reap_finished()
        return next((j for j in self.jobs if j.status in ("queued", "running")
                     and (same_path(path, j.inp_path) or same_path(path, j._active_run_inp))), None)

    def status_text(self, job: ScheduledJob) -> str:
        if job.launching:
            return tr("正在启动 ORCA…")
        if job.cancelling:
            return tr("正在取消")
        if job.needs_review:
            return tr("输入已更改，请重新确认")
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
        from .esd_input import prepare
        prepare(patched if job.override_resources else textio.read_text(job.inp_path)[0], run_inp)
        if revision(job.inp_path) != job.verified_revision:
            raise changed(job.inp_path)
        job._active_run_inp = run_inp
        out_path = run_inp.with_suffix(".out")
        # Reserve the output before writing any resource copy. Other instances
        # sharing this folder must never replace a running job's input.
        from .job_files import reserve
        with reserve(run_inp, None if job.override_resources else job.overwrite, job=job), out_path.open("xb") as fh:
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
                if revision(job.inp_path) != job.verified_revision:
                    raise changed(job.inp_path)
                process = subprocess.Popen(
                    [orca, run_inp.name], cwd=str(run_inp.parent), stdout=fh,
                    stderr=subprocess.STDOUT, creationflags=_NO_WIN,
                )
                job_files.launched(run_inp, process)
                if job.override_resources:
                    job_files.launched(job.inp_path, process)
                return process
            except Exception:
                fh.close()
                out_path.unlink(missing_ok=True)
                raise

    def cancel_job(self, index: int) -> bool:
        if not (0 <= index < len(self.jobs)):
            return False
        job = self.jobs[index]
        if job.launching:
            return False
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
        if 0 <= index < len(self.jobs) and self.jobs[index].status != "running" and not self.jobs[index].launching:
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
        if not self.is_running:
            if self.reap_finished():
                self.notify_listeners()
            if self is _SHARED_SCHEDULER and _SHARED_TIMER and not any(j.status == "running" for j in self.jobs):
                _SHARED_TIMER.stop()
            return
        if self._probe_pending:
            return
        if self.reap_finished():
            self.notify_listeners()
        used,mem=self.used_resources()
        if used>=self.max_cores or mem>=self.max_memory_mb:
            return
        waiting=sorted((j for j in self.jobs if j.status=="queued" and not j.needs_review
                        and not j.launching and used+j.nprocs<=self.max_cores
                        and mem+j.total_mem_mb<=self.max_memory_mb),
                       key=lambda j:-j.nprocs)
        if not waiting:
            return
        from core.tasks import run_in_background
        managed={int(j._proc.pid) for j in self.jobs if j._proc is not None and j.status=="running"}
        paths=[p for j in self.jobs if j.status=="running" for p in (j.inp_path,j._active_run_inp) if p]
        snapshots=[(j,j.verified_revision,j.nprocs,j.total_mem_mb) for j in waiting]
        external=self.count_external
        self._probe_pending=True

        def inspect():
            extra=_external_orca_cores(managed) if external else 0
            occupied={_job_key(p) for p in paths}
            for j,stamp,cores,memory in snapshots:
                if used+extra+cores>self.max_cores or _job_key(j.inp_path) in occupied:
                    continue
                try:
                    if revision(j.inp_path)==stamp:
                        return j,stamp,extra,None
                    return j,stamp,extra,_resource_peaks(j.inp_path)
                except (OSError,ValueError) as exc:
                    return j,stamp,extra,str(exc)
            return None

        def ready(record,err):
            self._probe_pending=False
            if not self.is_running or err or record is None:
                return
            job,stamp,extra,changes=record
            if (job.status!="queued" or job.verified_revision!=stamp or job.needs_review
                    or job.launching or not any(item is job for item in self.jobs)):
                return
            if changes is not None:
                job.needs_review=True
                if isinstance(changes,str):
                    job.diagnostic=changes
                elif not job.override_resources:
                    job.nprocs,job.maxcore_mb,job.peak_memory_mb=changes
                self.notify_listeners()
                self.request_tick()
                return
            c,m=self.used_resources()
            if c+extra+job.nprocs>self.max_cores or m+job.total_mem_mb>self.max_memory_mb:
                return
            # Reserve the slot while rechecking the file, archiving and spawning.
            self._probe_pending=job.launching=True
            self.notify_listeners()

            def start():
                if revision(job.inp_path)!=stamp:
                    raise changed(job.inp_path)
                return self._launcher(job)

            def done(process,error):
                self._probe_pending=job.launching=False
                if error:
                    job.status="failed"
                    job.diagnostic=f"{tr('失败')} · {error}"
                else:
                    job._proc=process
                    job.status="running"
                self.notify_listeners()
                if self.is_running:
                    self.request_tick()
                elif self is _SHARED_SCHEDULER and _SHARED_TIMER and job.status=="running":
                    _SHARED_TIMER.start()

            run_in_background(start,on_done=done,control=True)

        run_in_background(inspect,on_done=ready,control=True)

    def reap_finished(self):
        """Poll only existing handles. This operation never dispatches work."""
        finished = False
        for job in self.jobs:
            if job.status == "running" and job._proc is not None and not job.cancelling:
                rc = job._proc.poll()
                if rc is not None:
                    finished = True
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

        return finished

    def tick(self, *, count_external: bool = False, external_cores: int = 0) -> list[ScheduledJob]:
        """执行一次调度心跳：回收已完成任务并按装箱策略启动可装入的下一批任务。"""
        finished = self.reap_finished()
        if self._paused or self._probe_pending:
            if finished:
                self.notify_listeners()
            return []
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
        if used_c>=self.max_cores or used_m>=self.max_memory_mb or not queued:
            if finished:
                self.notify_listeners()
            return []
        occupied={_job_key(path) for j in self.jobs if j.status=="running"
                  for path in (j.inp_path,j._active_run_inp) if path is not None}
        queued.sort(key=lambda j: j.nprocs, reverse=True)
        for job in queued:
            if used_c>=self.max_cores or used_m>=self.max_memory_mb:
                break
            if used_c+job.nprocs>self.max_cores or used_m+job.total_mem_mb>self.max_memory_mb:
                continue
            if job.launching or job.needs_review or _job_key(job.inp_path) in occupied:
                continue
            try:
                if revision(job.inp_path) != job.verified_revision:
                    # Show new resource demand without accepting the changed input.
                    job.needs_review = True
                    if not job.override_resources:
                        job.nprocs, job.maxcore_mb, job.peak_memory_mb = _resource_peaks(job.inp_path)
                    continue
            except (OSError, ValueError) as exc:
                job.needs_review = True
                job.diagnostic = str(exc)
                continue
            if used_c + job.nprocs <= self.max_cores and used_m + job.total_mem_mb <= self.max_memory_mb:
                try:
                    job._proc = self._launcher(job)
                    job.status = "running"
                    used_c += job.nprocs
                    used_m += job.total_mem_mb
                    occupied.add(_job_key(job.inp_path))
                    if job._active_run_inp:
                        occupied.add(_job_key(job._active_run_inp))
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
            if running or any(j.status == "running" for j in sched.jobs):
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
