"""Measured local submissions. No timers delay a successful handoff."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import CancelledError
from contextlib import contextmanager

from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from core.i18n import tr
from core.tasks import run_in_background
from display.progress_overlay import LoadingProgressOverlay


class LaunchProgress(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.dialog = parent
        self.view = LoadingProgressOverlay(parent)
        self.view.setObjectName("launchProgress")
        self.view.cancel.clicked.connect(self.cancel)
        self.waiting = False
        self._lock = threading.Lock()
        self._cancel = False
        self._committed = False
        self.started = False
        self.program = None
        self.start = time.perf_counter()
        self.times = parent._launch_timings = {}
        self.stage(6, tr("正在检查 ORCA…"))

    @contextmanager
    def measure(self, phase):
        start = time.perf_counter()
        try:
            yield
        finally:
            self.times[phase] = round(
                self.times.get(phase, 0.0) + 1000 * (time.perf_counter() - start), 2
            )

    def mark(self, name):
        self.times.setdefault(name, round(1000 * (time.perf_counter() - self.start), 2))

    def cancel(self):
        with self._lock:
            if self._committed:
                return
            self._cancel = True
        self.view.cancel.setEnabled(False)
        self.view.lbl_stage.setText(tr("正在取消…"))

    def check(self):
        if self._cancel:
            raise CancelledError()

    def before_spawn(self):
        # Atomically choose between cancelling (with rollback) and creating the process.
        with self._lock:
            self.check()
            self._committed = True

    def eventFilter(self, obj, event):
        if not self.waiting:
            return False
        kind = event.type()
        if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.cancel()
            return True
        if kind in (
            QEvent.KeyPress,
            QEvent.KeyRelease,
            QEvent.Shortcut,
            QEvent.Wheel,
            QEvent.MouseButtonPress,
            QEvent.MouseButtonDblClick,
            QEvent.MouseButtonRelease,
            QEvent.TouchBegin,
            QEvent.Drop,
        ):
            return obj is not self.view.cancel
        return False

    def stage(self, value, label):
        self.view.show_progress(value, label, title=tr("启动计算"))
        self.view.cancel.setText(tr("取消启动"))
        self.view.cancel.setVisible(not self._committed)
        if self.view.isVisible():
            self.view.repaint()

    def pause(self):
        self.view.hide_progress()

    def run(self, operation, *, phase="work", cancellable=True):
        self.check()
        loop = QEventLoop(self.view)
        completed = []

        def ready(value, error):
            completed.append((value, error))
            if isValid(loop):
                loop.quit()

        app = QApplication.instance()
        self.waiting = True
        self.view.cancel.setVisible(cancellable and not self._committed)
        if cancellable:
            app.installEventFilter(self)
        try:
            with self.measure(phase):
                run_in_background(operation, on_done=ready, control=True)
                if not completed:
                    loop.exec(
                        QEventLoop.AllEvents
                        if cancellable
                        else QEventLoop.ExcludeUserInputEvents
                    )
            if not completed:
                raise CancelledError()
            value, error = completed[0]
            if error is not None:
                raise error
            if cancellable:
                self.check()
            return value
        finally:
            self.waiting = False
            if cancellable:
                app.removeEventFilter(self)
            if isValid(loop):
                loop.deleteLater()

    def finish(self):
        self.pause()

    def dispose(self):
        self.mark("dialog_return")
        logging.getLogger(__name__).info("local submission ms %s", self.times)
        if isValid(self.view):
            self.view.hide_progress()
            self.view.deleteLater()
        self.deleteLater()
