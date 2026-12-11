# -*- coding: utf-8 -*-
"""core.tasks —— 后台线程小工具（保证 UI 不卡）。

一个函数：run_in_background(fn, args, on_done)。
on_done 回调自动回到主线程执行（Qt 信号桥），模块不需要懂 Qt 细节。
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, Signal


class _Bridge(QObject):
    """把工作线程的结果安全地扔回主线程。"""
    done = Signal(object)  # (result, err, on_done, on_error) 打包传输


_BRIDGE = _Bridge()


def run_in_background(fn: Callable, args: tuple = (),
                      on_done: Callable[[Any, Exception | None], None] | None = None,
                      on_error: Callable[[Exception], None] | None = None) -> None:
    """在后台线程跑 fn(*args)，完成后在主线程调用 on_done(result, err)。

    模块永远不需要自己造线程 —— 用这一个就够（奥卡姆剃刀）。
    """
    import threading

    def worker():
        try:
            result = fn(*args)
            err = None
        except Exception as exc:  # noqa: BLE001 —— 边界处就是要抓所有异常
            result, err = None, exc
            if on_done is None and on_error is None:
                from core.logs import get_logger
                get_logger("tasks").error("后台任务 %s 失败", getattr(fn, "__name__", fn),
                                          exc_info=(type(exc), exc, exc.__traceback__))
        if on_done is not None or on_error is not None:
            try:
                _BRIDGE.done.emit((result, err, on_done, on_error))
            except RuntimeError:
                pass

    # 首次使用时把信号接到主线程分发（只需接一次）
    global _CONNECTED
    if not _CONNECTED:
        _BRIDGE.done.connect(_dispatch)
        _CONNECTED = True

    threading.Thread(target=worker, daemon=True).start()


_CONNECTED = False


def _dispatch(payload):
    result, err, on_done, on_error = payload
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
