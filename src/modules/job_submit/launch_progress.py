"""Progress for the confirmed save-and-run flow. Only Qt work runs on the GUI thread."""

from __future__ import annotations

from PySide6.QtCore import QEventLoop, QTimer
from shiboken6 import isValid

from core.i18n import tr
from core.tasks import run_in_background
from display.progress_overlay import LoadingProgressOverlay


class LaunchProgress:
    def __init__(self, parent):
        self.parent = parent
        self.view = LoadingProgressOverlay(parent)
        self.view.setObjectName("launchProgress")
        self.waiting = False
        self.stage(6, tr("正在检查 ORCA…"))

    def stage(self, value, label):
        self.view.show_progress(value, label, title=tr("启动计算"))
        if self.view.isVisible():
            self.view.repaint()

    def pause(self):
        # The user may leave the native save/overwrite prompt open indefinitely.
        self.view.hide_progress()

    def run(self, operation):
        """Keep the synchronous confirmation contract, timers and paint events alive."""
        loop = QEventLoop(self.view)
        completed = []

        def ready(value, error):
            completed.append((value, error))
            if isValid(loop):
                loop.quit()

        self.waiting = True
        try:
            run_in_background(operation, on_done=ready, control=True)
            if not completed:
                loop.exec(QEventLoop.ExcludeUserInputEvents)
            if not completed:
                raise OSError(tr("操作已取消。"))
            value, error = completed[0]
            if error is not None:
                raise error
            return value
        finally:
            self.waiting = False
            if isValid(loop):
                loop.deleteLater()

    def finish(self):
        if not self.view.isVisible():
            return
        self.view.finish_progress()
        # Let the last paint run after the process exists and its monitor is registered.
        loop = QEventLoop(self.view)

        def painted():
            if self.view.isHidden():
                loop.quit()

        self.view._timer.timeout.connect(painted)
        QTimer.singleShot(600, loop, loop.quit)
        loop.exec(QEventLoop.ExcludeUserInputEvents)
        self.view._timer.timeout.disconnect(painted)
        loop.deleteLater()

    def dispose(self):
        if isValid(self.view):
            self.view.hide_progress()
            self.view.deleteLater()
