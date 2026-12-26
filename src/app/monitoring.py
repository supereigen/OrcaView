"""Local and SSH job-monitor launch, registration and reuse."""

from __future__ import annotations

import os
from core import settings
from core.i18n import tr


class MonitoringMixin:
    _monitor_hub = None

    def _announce_monitor(self, name, *, remote=False):
        text = (
            tr("正在监控远程输出 {name}", name=name)
            if remote
            else tr("已打开作业监控 {name}", name=name)
        )
        self._monitor_notice = (text, name, remote)
        self.lbl_status.setText(text)

    def _monitor_overlay_at(self, point):
        return self._monitor_hub is not None and self._monitor_hub.dock.covers(point)

    def _monitors(self):
        if self._monitor_hub is None or self._monitor_hub._closed:
            from modules.job_runner.monitor_hub import MonitorHub

            self._monitor_hub = MonitorHub(
                self,
                self._body_shell,
                self._sidebar.button_widget("job_runner"),
                add_task=lambda: self._open_job_monitor(force_choose=True),
                on_release=self._untrack_child_window,
                add_outputs=self._add_monitor_outputs,
            )
        return self._monitor_hub

    def _background_monitor_sync(self, path, target_step=None):
        # Never create a document or steal the editor when a background task finishes.
        key = self._same_file_key(path)
        doc = next(
            (d for d in self._docs if d.get("path") and self._same_file_key(d["path"]) == key), None
        )
        if not doc or doc.get("dirty") or doc.get("edited") or self._editing:
            return True
        if self._doc_is_busy(doc):
            return False
        return self._sync_from_job_monitor(path, target_step)

    def _create_monitor(self, path, *, remote=None, scheduled=None):
        from modules.job_runner import JobRunnerWindow

        return JobRunnerWindow(
            path,
            parent=self,
            managed=True,
            remote=remote,
            scheduled=scheduled,
            auto_start=False,
            on_open_result=self.open_file,
            on_sync_result=self._sync_from_job_monitor,
            on_background_sync=self._background_monitor_sync,
            on_select_step=self._select_step_from_job_monitor,
        )

    def _register_monitor(self, win, *, activate=True, destination=None):
        self._track_child_window(win, delete_on_close=False)
        return self._monitors().add(win, activate=activate, destination=destination)

    def _handoff_submitted(self,dlg):
        """Ask for activation once, after the input wizard has released modality."""
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QTimer,Qt
        from shiboken6 import isValid

        pending=getattr(dlg,"_pending_monitor",None)
        if not pending:
            return
        dlg._pending_monitor=None
        uid,owner,epoch,started,times,foreground=pending
        hub=self._monitor_hub
        def reveal():
            if (not isValid(self) or self._monitor_hub is not hub or hub._closed or
                hub.interactions!=epoch or uid not in hub.items or not isValid(owner) or
                hub.items[uid].home is not owner or owner._retiring or
                QApplication.activeModalWidget() is not None):
                return
            active=QApplication.activeWindow()
            if active and active is not self and active is not owner and active is not dlg:
                return
            if not foreground or QApplication.applicationState()!=Qt.ApplicationActive:
                QApplication.alert(self)
                return
            hub.activate(uid)
            import logging,time
            times["interactive"]=round((time.perf_counter()-started)*1000,2)
            logging.getLogger(__name__).info("monitor interaction ms %.2f",times["interactive"])
        QTimer.singleShot(0,self,reveal)


    def _monitor_dialog_parent(self):
        host = getattr(self._monitor_hub, "_destination", None)
        return host if host is not None and host.isVisible() else self

    def _add_monitor_outputs(self, paths):
        """Accept existing logs only. A drop never requests a calculation."""
        from pathlib import Path

        last = None
        for path in paths:
            if Path(path).suffix.lower() in (".out", ".log") and Path(path).is_file():
                last = self._show_job_monitor(path, activate=False)
        if last is not None:
            self._monitors().finish_batch(last)

    def _choose_monitor_source(self, *, launch=False, force_choose=False):
        from core.cluster import Cluster
        from display.ssh_profile import MonitorSourceDialog

        if not launch and not force_choose:
            config = Cluster.load()
            if config.kind and config.auto:
                self._open_cluster_queue(config)
                return False
        dialog = MonitorSourceDialog(self._monitor_dialog_parent(), launch=launch)
        if not launch:
            from core.orca_scheduler import get_shared_scheduler

            scheduler = get_shared_scheduler()
            if scheduler.jobs:
                dialog.set_local_jobs(scheduler)
        try:
            if not dialog.exec():
                return False
            if getattr(dialog, "local_job", None) is not None:
                self._monitor_local_job(dialog.local_job)
                return False
            if dialog.queue_config:
                self._open_cluster_queue(dialog.queue_config)
                return False
            if not dialog.remote:
                return True
            profile, path = dialog.remote
            self._open_remote_output(dialog.monitor_config, path, dialog.job_id.text().strip(), profile)
            return False
        finally:
            dialog.deleteLater()

    def _open_cluster_queue(self, config):
        from display.cluster_queue import QueueDialog

        for win in list(self._child_windows):
            if isinstance(win, QueueDialog) and win.view.session.cluster == config:
                win.show()
                win.raise_()
                win.activateWindow()
                return
        win = QueueDialog(config, self)
        win.view.open_output.connect(self._open_remote_output)
        win.switch_source.clicked.connect(lambda: self._open_job_monitor(force_choose=True))
        self._track_child_window(win)
        win.show()

    def _open_remote_output(self, config, path, job_id="", profile=None):
        from modules.job_runner import RemoteOutput
        from core.ssh_monitor import SSHError
        from PySide6.QtWidgets import QMessageBox

        profile = config.profile if config else profile
        hub = self._monitors()
        try:
            existing = hub.find_remote(profile, path, job_id)
            if existing:
                page = existing.session
                if config and (
                    not getattr(page, "_queue_feed", None)
                    or page._queue_feed.cluster != config
                    or job_id
                    and page._queue_job_id != job_id
                ):
                    page.attach_queue(
                        config, job_id or getattr(page, "_queue_job_id", ""), self._open_cluster_queue
                    )
                hub.activate(existing.uid)
                return page
            remote = RemoteOutput(profile, path)
        except SSHError as exc:
            QMessageBox.warning(self, tr("提示"), str(exc))
            return
        except OSError:
            QMessageBox.warning(self, tr("提示"), tr("本地临时文件写入失败，请检查可用空间。"))
            return
        win = self._create_monitor(str(remote.local), remote=remote)
        from app.wave_tasks import remote_dialog
        from core.cluster import Cluster

        win.wave_button.clicked.connect(
            lambda: remote_dialog(self, cluster=config or Cluster.load(profile), output=path)
        )
        if config:
            win.attach_queue(config, job_id, self._open_cluster_queue)
        self._register_monitor(win)
        self._announce_monitor(remote.name, remote=True)
        return win

    def _monitor_local_job(self, job):
        output = str((job._active_run_inp or job.inp_path).with_suffix(".out"))
        return self._show_job_monitor(output, scheduled=job)

    def _launch_and_monitor_orca(self) -> None:
        """无黑框启动 ORCA 计算并实时监控收敛信息、内存与磁盘读写。"""
        if not self._choose_monitor_source(launch=True):
            return
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        start_dir = settings.get("last_dir", "")
        active = self._doc_by_path(None) or {}
        cur_path = "" if active.get("_ssh_mirror") else str(active.get("path") or "")
        if cur_path and os.path.isfile(cur_path):
            start_dir = os.path.dirname(cur_path)

        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("选择 ORCA 输入文件以启动计算"),
            cur_path if cur_path.lower().endswith(".inp") and os.path.isfile(cur_path) else start_dir,
            tr("ORCA 输入文件 (*.inp);;所有文件 (*)"),
        )
        if not path:
            return
        settings.set("last_dir", os.path.dirname(os.path.abspath(path)))

        self._choose_local_action(path)

    def _choose_local_action(self, path, *, activate=True):
        """Single and multi-select have exactly the same non-destructive default."""
        from pathlib import Path
        from PySide6.QtWidgets import QMessageBox
        from core import job_files, textio
        from core.orca_scheduler import get_shared_scheduler
        from display.save_guard import alternative, confirm, decide, monitor_of
        import file_output

        path = Path(path).resolve()
        out = path.with_suffix(".out")
        gbw = path.with_suffix(".gbw")
        parent = self._monitor_dialog_parent()
        try:
            if get_shared_scheduler().find_active(path):
                return self._show_job_monitor(str(path), activate=activate)
            active = monitor_of(path)
            if active is not None:
                active()
                return None
            if job_files.busy(path):
                if out.is_file():
                    return self._show_job_monitor(str(out), activate=activate)
                QMessageBox.warning(parent, tr("启动计算"),
                                    tr("同名任务正在排队或运行，请等待结束或另存文件。"))
                return None
            approved = job_files.Approval(path, run=True)
            if approved.input_stamp is None:
                raise FileNotFoundError(str(path))
            actions = []
            message = tr("此输入还没有输出。是否启动本机计算？\n{path}", path=path)
            if out in approved:
                message = tr("此任务已有输出。")
                actions.append(("view", tr("查看已有结果")))
            elif gbw in approved:
                message = tr("只有 GBW 文件，缺少输出日志。")
                actions.append(("wave", tr("打开 GBW")))
            if approved:
                message += "\n" + tr("启动前将旧结果备份至 .OrcaView-history。")
                actions.extend([("run", tr("备份后重跑")), ("copy", tr("另存为新任务"))])
            else:
                actions.append(("run", tr("启动计算")))
            action = decide(parent, tr("启动计算"), message,
                            "\n".join(map(str, [path, *approved])) if approved else "", actions)
            if action == "view":
                return self._show_job_monitor(str(out), activate=activate)
            if action == "wave":
                self.open_file(str(gbw))
                return None
            if action == "copy":
                dest = alternative(parent, path)
                if not dest:
                    return None
                if job_files.same_path(dest, path):
                    raise FileExistsError(tr("请另存为新文件。"))
                copy = confirm(parent, dest, run=True, allow_alternative=False)
                if copy is None:
                    return None
                text = textio.read_text(path)[0]
                approved.verify_input(path)
                file_output.export_inp(dest, text, target=copy.target).require_success()
                copy.written(text)
                path, approved = dest, copy
            elif action != "run":
                return None
            return self._show_job_monitor(str(path), require_start=True, overwrite=approved,
                                          activate=activate)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(parent, tr("启动 ORCA 计算失败"), str(exc))
            return None

    def _open_job_monitor(self, *, force_choose=False) -> None:
        """The main button recalls a task. The plus button always adds one."""
        if not force_choose and self._monitor_hub and self._monitor_hub.activate():
            return
        if not self._choose_monitor_source(force_choose=force_choose):
            return
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from pathlib import Path

        last = settings.get("last_dir", "")
        paths, _ = QFileDialog.getOpenFileNames(
            self._monitor_dialog_parent(),
            tr("选择作业输入 / 输出"),
            last,
            tr("ORCA 文件 (*.inp *.out *.log);;所有文件 (*)"),
        )
        if not paths:
            return
        settings.set("last_dir", str(Path(paths[0]).parent))
        last_page = None
        for path in paths:
            chosen = Path(path)
            if chosen.suffix.lower() == ".inp":
                page = self._choose_local_action(chosen, activate=len(paths) == 1)
            else:
                page = self._show_job_monitor(path, activate=len(paths) == 1)
            if page is not None:
                last_page = page
        if len(paths) > 1 and last_page is not None:
            self._monitors().finish_batch(last_page)

    def _show_job_monitor(
        self, path, *, require_start=False, overwrite=None, scheduled=None, activate=True, progress=None
    ):
        from pathlib import Path
        from core.orca_scheduler import get_shared_scheduler

        path = str(Path(path).resolve())
        output = str(Path(path).with_suffix(".out")) if path.lower().endswith(".inp") else path
        hub = self._monitors()
        if not scheduled and Path(path).suffix.lower() in (".inp", ".out"):
            job = get_shared_scheduler().find_active(Path(path).with_suffix(".inp"))
            if job and (
                path.lower().endswith(".inp")
                or not job.override_resources
                or job._active_run_inp
                and job._active_run_inp.with_suffix(".out") == Path(output)
            ):
                if require_start:
                    raise FileExistsError(tr("同名任务正在排队或运行，请等待结束或另存文件。"))
                scheduled = job
                output = str((job._active_run_inp or job.inp_path).with_suffix(".out"))
        existing = hub.find_local(output, scheduled)
        running = hub.running_launch(output)
        if require_start and running:
            raise FileExistsError(tr("此任务已打开，请先停止活动作业。"))
        if existing:
            if require_start:
                if existing.session._is_running():
                    raise FileExistsError(tr("此任务已打开，请先停止活动作业。"))
            else:
                if scheduled:
                    existing.session.watch_scheduled(scheduled)
                if activate:
                    hub.activate(existing.uid)
                return existing.session

        # A queued input may have a stale output from an older run. Never launch it here.
        if scheduled or not require_start:
            path = output
        if path.lower().endswith(".inp") and not running and not progress:
            if not self._ensure_orca_dir(
                require_2mkl=False, reason=tr("提交 ORCA 计算 {name}", name=os.path.basename(path))
            ):
                self.lbl_status.setText(tr("已取消提交计算：未指定 ORCA 安装目录"))
                return
        process=None
        deferred=False
        if require_start and progress:
            from core.job_files import reserve
            from modules.job_runner import runner

            def launch():
                progress.check()
                with reserve(path,overwrite):
                    progress.mark("archive_ready")
                    progress.check()
                    return runner.launch(path,ticket=progress)
            process=progress.run(launch,phase="reserve_and_launch")
            progress.started=True
            deferred=getattr(progress,"defer_monitor",False)
        win=None
        try:
            if process is not None:
                progress.stage(87,tr("正在打开计算监控…"))
            if running and not scheduled and not path.lower().endswith(".inp"):
                path=str(Path(path).with_suffix(".inp"))
            win=self._create_monitor(path,scheduled=scheduled)
            win._request_launch=self._choose_local_action
            def handle_wave():
                from app.wave_tasks import start
                if win.wave_result:
                    request,result=win.wave_result
                    if result.ok:
                        self.open_file(result.path)
                    else:
                        start(self,request,error=result)
            win.wave_button.clicked.connect(handle_wave)
            if running:
                win._proc,win._started_at=running
                win._ever_launched_local=True
            elif require_start:
                if process is not None:
                    win._launch_clock=(progress.start,progress.times)
                    win.start_orca(raise_error=True,process=process)
                else:
                    from core.job_files import reserve
                    with reserve(path,overwrite):
                        win.start_orca(raise_error=True)
                        if win._proc is None:
                            raise OSError(tr("同名任务正在排队或运行，请等待结束或另存文件。"))
            win._sync_buttons()
            destination=getattr(existing,"home",None)
            entry=self._register_monitor(win,activate=activate and not deferred,destination=destination)
            if existing:
                hub.close_task(existing.uid)
            if deferred:
                from PySide6.QtWidgets import QApplication
                from PySide6.QtCore import Qt
                hub._refresh_names()
                progress.dialog._pending_monitor=(entry.uid,entry.home,hub.interactions,
                    progress.start,progress.times,QApplication.applicationState()==Qt.ApplicationActive)
            if progress:
                progress.mark("registered")
        except Exception:
            import logging
            import time
            from PySide6.QtWidgets import QMessageBox
            from shiboken6 import isValid

            if process is not None:
                # A failed view must never make the live task look safe to resubmit.
                hub.remember_launch(output, process, time.monotonic())
                progress.dialog._monitor_failed = True
                progress.dialog._pending_monitor = None
                logging.getLogger(__name__).exception("ORCA started, monitor unavailable")
            if win is not None and isValid(win):
                try:
                    win.close()
                    if isValid(win):
                        win.deleteLater()
                except RuntimeError:
                    logging.getLogger(__name__).exception("Could not release monitor")
            if process is None:
                raise
            if existing and existing.uid in hub.items:
                # An old page still points at the archived output. Reopen via running_launch.
                hub.close_task(existing.uid)
            progress.pause()
            msg=tr("计算已启动，监控窗口打开失败。请通过计算监控打开对应的 OUT 文件。")
            self.lbl_status.setText(msg)
            QMessageBox.warning(progress.dialog,tr("计算监控"),msg)
            return None
        if require_start:
            self.lbl_status.setText(tr("计算已启动 · {name}",name=os.path.basename(path)))
        else:
            self._announce_monitor(os.path.basename(path))
        return win

    def _run_generated_job(self, path, *, overwrite=None, progress=None):
        return self._show_job_monitor(path, require_start=True, overwrite=overwrite, progress=progress)
