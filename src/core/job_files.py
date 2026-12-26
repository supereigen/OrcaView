"""One approval covers an exact input and, for a launch, its result files."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import weakref

from .file_guard import Target, changed, path_key, revision, same_path
from .i18n import tr

_queues = weakref.WeakSet()
_processes = {}
_guard = threading.RLock()
_external = None
_validator = None


def register_queue(queue):
    _queues.add(queue)


def register_probe(probe, validate=None):
    global _external, _validator
    _external = probe
    if validate is not None:
        _validator = validate


def validate_file(path):
    """Host supplies the same chemistry checks to both queue interfaces."""
    from .textio import read_text
    text = read_text(path)[0]
    if not text.strip() or "\x00" in text:
        raise ValueError(tr("输入文件内容不能为空。"))
    if _validator is not None:
        _validator(text)
    return text


def launched(path, process):
    # Retain the handle even if the last associated monitor is closed.
    with _guard:
        _processes[path_key(Path(path).with_suffix(".inp"))] = process


def live_process(path):
    key = path_key(Path(path).with_suffix(".inp"))
    with _guard:
        for name, proc in tuple(_processes.items()):
            if proc.poll() is not None:
                _processes.pop(name, None)
            elif name == key or same_path(name, path):
                return proc
    return None


def reservations(path, skip=None):
    for queue in list(_queues):
        for job in list(queue.jobs):
            if job is skip or job.status not in ("queued", "running"):
                continue
            if job._proc is not None and not job.cancelling and job._proc.poll() is not None:
                continue
            if same_path(path, job.inp_path) or same_path(path, job._active_run_inp):
                yield queue, job


def busy(path, *, skip=None, external=True):
    if Path(path).suffix.lower() != ".inp":
        return False
    if live_process(path) is not None or next(reservations(path, skip), None):
        return True
    out = Path(path).with_suffix(".out")
    return bool(external and _external and out.exists() and _external(out))


def snapshot(path):
    target = Path(path).absolute()
    result = {}
    for ext in (".out", ".gbw"):
        location = target.with_suffix(ext)
        stamp = revision(location)
        if stamp is not None:
            result[location] = stamp
    return result


class Approval(dict):
    """An empty archive list is a valid decision. None means no approval."""

    def __init__(self, path, run=False, *, queued=None):
        self.path = Path(path).absolute()
        self.run = run
        self.queued = queued
        self.target = Target.capture(self.path, self._validate_write, validate_file if queued else None)
        self.input_stamp = self.target.stamp
        self.archive = None
        super().__init__(snapshot(self.path) if run else {})

    def _validate_write(self):
        job = self.queued[1] if self.queued else None
        if (job and job.status != "queued") or busy(self.path, skip=job):
            raise FileExistsError(tr("同名任务正在排队或运行，请等待结束或另存文件。"))
        if self.run and self != snapshot(self.path):
            raise changed(self.path)

    def written(self, text=None):
        """Bind a subsequent launch to these exact bytes, never a later edit."""
        stamp = revision(self.path)
        if stamp is None or (text is not None and self.path.suffix.lower() == ".inp"
                             and stamp[-1] != hashlib.sha256(text.encode("utf-8")).digest()):
            raise changed(self.path)
        self.input_stamp = stamp
        if self.queued:
            queue, job = self.queued
            queue.accept_current(job, stamp, self, validated=True)
            self.queued = None

    def verify_input(self, path):
        if path_key(path) != self.target.key or revision(self.path) != self.input_stamp:
            raise changed(self.path)


@contextmanager
def reserve(path, approval=None, *, job=None):
    """Check before moving anything. Never restore over another writer's file."""
    path = Path(path).absolute()
    moved = []
    if busy(path, skip=job):
        raise FileExistsError(tr("同名任务正在排队或运行，请等待结束或另存文件。"))
    if isinstance(approval, Approval) and approval:
        approval.verify_input(path)
    if snapshot(path) != (approval if approval is not None else {}):
        raise FileExistsError(tr("确认后同名文件已变化，请重新核对。"))
    try:
        if approval:
            history = path.parent / ".OrcaView-history"
            if history.is_symlink() or getattr(history, "is_junction", lambda: False)():
                raise FileExistsError(str(history))
            history.mkdir(exist_ok=True)
            archive = Path(tempfile.mkdtemp(prefix="run-", dir=history))
            if isinstance(approval, Approval):
                approval.archive = archive
            for src, stamp in approval.items():
                if revision(src) != stamp:
                    raise changed(src)
                backup = archive / src.name
                src.rename(backup)
                moved.append((src, backup))
        if isinstance(approval, Approval):
            approval.verify_input(path)
        yield
    except Exception as exc:
        for original, saved in reversed(moved):
            try:
                if os.name == "nt":
                    saved.rename(original)
                else:
                    os.link(saved, original)
                    saved.unlink()
            except OSError:
                pass
        from concurrent.futures import CancelledError
        if moved and isinstance(exc, CancelledError) and all(not b.exists() for _,b in moved):
            raise
        if moved:
            detail = "\n".join(str(b if b.exists() else a) for a, b in moved)
            raise OSError(tr("{error}\n旧结果位置\n{paths}", error=exc, paths=detail)) from exc
        raise
