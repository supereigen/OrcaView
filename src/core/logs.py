# -*- coding: utf-8 -*-
"""core.logs —— 运行日志与未捕获异常兜底。

打包后的窗口程序没有控制台，未捕获异常与后台线程异常此前会彻底消失。这里统一：
- 日志写入 ``%LOCALAPPDATA%/OrcaView/logs/orcaview.log``（单文件 1 MB，保留 3 份轮转）；
- 安装 ``sys.excepthook`` 与 ``threading.excepthook``，记录完整调用栈后再交给原处理器；
- 提供 ``get_logger(name)`` 与 ``log_exception(msg)``，供「静默失败」的分支至少留下记录。
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import threading
from logging.handlers import RotatingFileHandler

_ROOT_NAME = "orcaview"
_installed = False


def log_dir() -> str:
    base = os.environ.get("LOCALAPPDATA", tempfile.gettempdir())
    d = os.path.join(base, "OrcaView", "logs")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = tempfile.gettempdir()
    return d


def log_path() -> str:
    return os.path.join(log_dir(), "orcaview.log")


def get_logger(name: str | None = None) -> logging.Logger:
    return logging.getLogger(_ROOT_NAME if not name else f"{_ROOT_NAME}.{name}")


def log_exception(message: str, *, name: str | None = None) -> None:
    """在 except 分支中调用：记录当前异常与调用栈（不抛出）。"""
    try:
        get_logger(name).exception(message)
    except Exception:  # noqa: BLE001 —— 日志自身失败绝不影响业务
        pass


def swallowed(where: str) -> None:
    """记录被有意吞掉的异常（DEBUG 级，默认不落盘；设置环境变量 ORCAVIEW_DEBUG=1 后写入日志）。"""
    try:
        get_logger("swallowed").debug("已忽略的异常：%s", where, exc_info=True)
    except Exception:  # noqa: BLE001
        pass


def setup_logging(level: int | None = None) -> str:
    """初始化文件日志并安装全局异常钩子（重复调用无副作用），返回日志文件路径。"""
    global _installed
    path = log_path()
    if _installed:
        return path
    if level is None:
        level = logging.DEBUG if os.environ.get("ORCAVIEW_DEBUG") else logging.INFO
    logger = logging.getLogger(_ROOT_NAME)
    logger.setLevel(level)
    logger.propagate = False
    try:
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8",
                                      delay=True)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s|%(threadName)s] %(message)s"))
        logger.addHandler(handler)
    except OSError:
        pass
    if sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setLevel(logging.WARNING)
        stream.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
        logger.addHandler(stream)

    prev_hook = sys.excepthook

    def _hook(exc_type, exc, tb):
        if not issubclass(exc_type, KeyboardInterrupt):
            logger.critical("未捕获的异常", exc_info=(exc_type, exc, tb))
        if prev_hook is not None and prev_hook is not sys.__excepthook__:
            prev_hook(exc_type, exc, tb)
        elif sys.stderr is not None:
            sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _hook

    prev_thread_hook = threading.excepthook

    def _thread_hook(args):
        logger.error("后台线程 %s 未捕获的异常", getattr(args.thread, "name", "?"),
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        if prev_thread_hook is not None and sys.stderr is not None:
            prev_thread_hook(args)

    threading.excepthook = _thread_hook
    _installed = True
    logger.info("ORCA View 启动，日志：%s", path)
    return path
