"""Qt-facing lifecycle of a read-only remote log stream."""
from __future__ import annotations

from html import escape
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget
from shiboken6 import isValid

from core import ui_tokens as T
from core.i18n import tr
from core.ssh_monitor import SSHConfigurationError, SSHError
from core.tasks import run_in_background


class RemoteMonitorMixin:
    def _remote_banner(self, root):
        self.remote_status = QLabel(root)
        self.remote_status.setWordWrap(True)
        self.remote_status.setTextFormat(Qt.TextFormat.PlainText)
        self.remote_status.setToolTip(escape(self.remote.path))
        self.remote_status.setStyleSheet(
            f"color: {T.TEXT}; background: {T.SURFACE_ALT}; padding: 5px 16px;")
        self._remote_message(tr("正在连接…"))
        wrapper = QWidget(root)
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.remote_status, 1)
        self._queue_button = QPushButton(tr("作业队列"))
        self._queue_button.hide()
        self._queue_button.clicked.connect(lambda: self._open_queue(self._queue_feed.cluster))
        layout.addWidget(self._queue_button)
        return wrapper

    def attach_queue(self, config, job_id, open_queue):
        from display.cluster_queue import session_for
        self._detach_queue()
        self._queue_feed = session_for(config)
        self._queue_job_id = job_id
        self._open_queue = open_queue
        self._queue_button.show()
        self._queue_feed.changed.connect(self._queue_changed)
        self._queue_feed.start(self)
        self._queue_changed()

    def _detach_queue(self):
        feed = getattr(self, "_queue_feed", None)
        if feed is not None:
            feed.stop(self)
            feed.changed.disconnect(self._queue_changed)
            self._queue_feed = None

    def _queue_changed(self):
        from core.ssh_monitor import remote_path
        from core.cluster_jobs import FAILURES
        feed = self._queue_feed
        if self._closed or self._remote_paused or not feed:
            return
        if not self._queue_job_id:
            matches = []
            for job in feed.jobs.values():
                if not job.match:
                    continue
                try:
                    if job.output and remote_path(job.output) == self.remote.path:
                        matches.append(job.id)
                except SSHError:
                    continue
            if len(matches) == 1:
                self._queue_job_id = matches[0]
        job = feed.jobs.get(self._queue_job_id)
        if not job and self._queue_job_id:
            job = getattr(feed, "account", {}).get(self._queue_job_id)
        if job and job.state!=getattr(self,"_last_scheduler_state",None):
            self._last_scheduler_state = job.state
            if job.state!="UNKNOWN" and not feed.warning:
                self._last_received = time.time()
            self._remote_output_stable = False
            self._force_remote_snapshot = True
        self._scheduler_job = job
        if job:
            self._scheduler_label = job.id + " · " + job.description
            if job.state == "COMPLETED" and not self._last_snap.get("terminated"):
                self._scheduler_label += " · " + tr("输出尚未确认正常结束")
        else:
            self._scheduler_label = tr("等待队列匹配") if feed.busy else tr("未匹配作业，请从队列选择或指定作业号")
        if feed.warning:
            self._scheduler_label += " · " + feed.warning
        color = T.DANGER if job and job.state in FAILURES else T.TEXT_MUTED if feed.warning else T.TEXT
        self.remote_status.setStyleSheet(f"color: {color}; background: {T.SURFACE_ALT}; padding: 5px 16px;")
        self._remote_message(self._file_status)
        self._status_changed()

    def _remote_message(self, text):
        self._file_status = text
        label = getattr(self, "_scheduler_label", "")
        self.remote_status.setText("SSH · " + self.remote.profile.host + "   |   " + text + ("\n" + label if label else ""))

    def _toggle_remote(self):
        self._remote_paused = not self._remote_paused
        feed = getattr(self, "_queue_feed", None)
        if feed:
            if self._remote_paused:
                feed.stop(self)
            else:
                feed.start(self)
        self._force_remote_snapshot = True
        if self._remote_paused:
            self._timer.stop()
            self.remote.stop()
            self._remote_message(tr("已暂停读取，远程作业不受影响。"))
        else:
            self._remote_message(tr("正在连接…"))
            self._timer.start(2500)
            self._tick()
        self._sync_buttons()
        self._status_changed()

    def _remote_tick(self):
        remote, monitor = self.remote, self._monitor
        if self._remote_paused or self._reading is not None or self._closed:
            return
        if remote.transport.cancelled.is_set():
            remote.reconnect()
        session = remote.transport
        self._reading = monitor
        force = getattr(self, "_force_remote_snapshot", False)
        from core.cluster_jobs import FAILURES
        job = getattr(self,"_scheduler_job",None)
        finished = job and job.state in FAILURES|{"COMPLETED"}

        def read():
            try:
                status, more = remote.pull()
                if self._closed or session.cancelled.is_set():
                    return None
                changed = monitor.read_new(cancelled=lambda: self._closed or session.cancelled.is_set())
                stable = not changed and not more and bool(monitor.offset)
                final = stable and (finished or monitor.terminal_tail)
                snap = monitor.snapshot(include_details=False,finalize=final)
                refresh = changed or force or snap is not self._last_snap or (
                    stable!=getattr(self,"_remote_output_stable",False))
                return status, more, refresh, (snap,stable)
            except SSHConfigurationError as exc:
                return str(exc), False, None, False
            except SSHError as exc:
                return str(exc), False, False, False
            except OSError:
                return tr("本地临时文件写入失败，请检查可用空间。"), False, False, False
            finally:
                if self._closed:
                    remote.close()
                elif session.cancelled.is_set():
                    session.close()

        def ready(result, err):
            self._reading = None
            if self._closed or not isValid(self):
                remote.close()
                return
            if session.cancelled.is_set():
                if not self._remote_paused:
                    self._remote_tick()
                return
            status, more, changed, snap = result or (tr("连接失败，请检查配置。"), False, False, False)
            if snap is False:
                self._remote_output_stable = False
                self._transport_issue = "disconnected"
                self._status_changed()
                if changed is None:
                    self._toggle_remote()
                    self._remote_message(status)
                    return
                remote.failures += 1
                wait = min(60, 5 * 2 ** min(4, remote.failures - 1))
                if not self._remote_paused:
                    self._remote_message(status + " " + tr("{n} 秒后重试", n=wait))
                    self._timer.start(wait * 1000)
                return
            self._transport_issue = ""
            self._remote_read_succeeded = True
            if snap is not None:
                snap,self._remote_output_stable = snap
                self._force_remote_snapshot = False
                self._render_snapshot(changed, snap)
            elif self._live_sync_pending and self._last_snap:
                self._render_snapshot(False, self._last_snap)
            if snap and getattr(self, "_queue_feed", None):
                self._queue_changed()
            if not self._remote_paused:
                self._remote_message(status)
                self._timer.start(2500)
                if more:
                    QTimer.singleShot(0,self,self._remote_tick)

        run_in_background(read, on_done=ready, ssh=True)
