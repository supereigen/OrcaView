# -*- coding: utf-8 -*-
"""core.tasks —— 后台线程小工具（保证 UI 不卡）。

一个函数：run_in_background(fn, args, on_done)。
on_done 回调自动回到主线程执行（Qt 信号桥），模块不需要懂 Qt 细节。
"""
from __future__ import annotations

from concurrent.futures import CancelledError
from queue import SimpleQueue
from threading import Lock, Thread
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from core.cancellation import CancellationToken, cancellation_scope


class _Bridge(QObject):
    """把工作线程的结果安全地扔回主线程。"""
    done = Signal(object)  # (result, err, on_done, on_error) 打包传输


class _WorkerPool:
    """Finite daemon workers. A long external conversion must not hold up exit."""

    def __init__(self, limit: int, name: str):
        self._limit, self._name = limit, name
        self._started = 0
        self._queue = SimpleQueue()
        self._lock = Lock()

    def submit(self, work):
        with self._lock:
            if self._started < self._limit:
                Thread(target=self._run, daemon=True,
                       name=f"{self._name}-{self._started}").start()
                self._started += 1
        self._queue.put(work)

    def _run(self):
        while True:
            work = self._queue.get()
            try:
                work()
            finally:
                del work  # Release document and widget references while idle.


_BRIDGE = _Bridge()
_POOL = _WorkerPool(4, "OrcaView")
_PREFETCH = _WorkerPool(1,"OrcaPrefetch")
_CONTROL = _WorkerPool(2, "OrcaControl")
_SSH = _WorkerPool(4, "OrcaSSH")


class ProgressRelay:
    """Sample the newest worker update on the GUI thread without filling the event queue."""

    def __init__(self, send):
        self._latest = self._sent = None
        self._send = send
        self._timer = QTimer()
        self._timer.timeout.connect(self._flush)
        self._timer.start(40)

    def __call__(self, pct, stage):
        # Worker thread. Publish both values in one immutable snapshot.
        self._latest = (float(pct), stage)

    def _flush(self):
        update = self._latest
        if update is not None and update != self._sent and self._send:
            self._sent = update
            self._send(*update)

    def stop(self):
        self._timer.stop()
        self._timer.deleteLater()
        self._send = None


def run_in_background(fn: Callable, args: tuple = (),
                      on_done: Callable[[Any, Exception | None], None] | None = None,
                      on_error: Callable[[Exception], None] | None = None, *,
                      kwargs: dict | None = None, control: bool = False,
                      ssh: bool = False, speculative: bool = False, token: CancellationToken | None = None) -> None:
    """在后台线程跑 fn(*args)，完成后在主线程调用 on_done(result, err)。

    模块永远不需要自己造线程 —— 用这一个就够（奥卡姆剃刀）。
    """

    def worker():
        try:
            if token is None:
                result = fn(*args, **(kwargs or {}))
            else:
                with cancellation_scope(token.cancelled):
                    result = fn(*args, **(kwargs or {}))
            err = None
        except CancelledError:
            if token is not None and token.cancelled():
                return
            result, err = None, None
        except Exception as exc:  # noqa: BLE001 —— 边界处就是要抓所有异常
            result, err = None, exc
            if on_done is None and on_error is None:
                from core.logs import get_logger
                get_logger("tasks").error("后台任务 %s 失败", getattr(fn, "__name__", fn),
                                          exc_info=(type(exc), exc, exc.__traceback__))
        if token is not None and token.cancelled():
            return
        if on_done is not None or on_error is not None:
            try:
                _BRIDGE.done.emit((result, err, on_done, on_error, token))
            except RuntimeError:
                pass

    (_SSH if ssh else _CONTROL if control else _PREFETCH if speculative else _POOL).submit(worker)


def _dispatch(payload):
    result, err, on_done, on_error, token = payload
    if token is not None and token.cancelled():
        return
    try:
        if err is not None:
            from core.logs import get_logger
            get_logger("tasks").warning("后台任务返回错误：%s", err,
                                        exc_info=(type(err), err, err.__traceback__))
            if on_error is not None:
                on_error(err)
            elif on_done is not None:
                on_done(None, err)
        elif on_done is not None:
            on_done(result, None)
    except Exception:  # noqa: BLE001 —— 主线程回调异常：记录后吞掉，避免信号槽异常静默丢失
        from core.logs import log_exception
        log_exception("后台任务完成回调出错", name="tasks")


_BRIDGE.done.connect(_dispatch)
