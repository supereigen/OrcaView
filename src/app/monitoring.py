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

    def _register_monitor(self, win, *, activate=True):
        self._track_child_window(win, delete_on_close=False)
        return self._monitors().add(win, activate=activate)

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

        p = Path(path).resolve()
        out_p = p.with_suffix(".out")
        gbw_p = p.with_suffix(".gbw")
        if gbw_p.exists() and not out_p.exists():
            self._show_job_monitor(str(out_p))
            return
        if out_p.exists():
            ans = QMessageBox.question(
                self,
                tr("检测到已有计算文件"),
                tr(
                    "目录中已存在同名 .out 或 .gbw 文件：\n{name}\n\n"
                    "选择「是」直接打开已有输出实时监控；选择「否」取消，以免误覆盖已有计算结果。"
                ).format(name=p.name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._show_job_monitor(str(out_p if out_p.exists() else p), require_start=False)
            return

        try:
            self._show_job_monitor(str(p), require_start=True)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self,
                tr("启动 ORCA 计算失败"),
                str(exc),
            )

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
            if (
                len(paths) > 1
                and chosen.suffix.lower() == ".inp"
                and not chosen.with_suffix(".out").exists()
                and not chosen.with_suffix(".gbw").exists()
            ):
                from core.orca_scheduler import get_shared_scheduler

                if (
                    not get_shared_scheduler().find_active(chosen)
                    and QMessageBox.question(
                        self,
                        tr("启动计算"),
                        tr("此输入还没有输出。是否启动本机计算？\n{path}", path=path),
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    != QMessageBox.Yes
                ):
                    continue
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
                sampled = existing.session._last_res
                if (
                    not overwrite
                    or existing.session._is_running()
                    or sampled.get("orca_alive")
                    and sampled.get("attributed")
                ):
                    raise FileExistsError(tr("此任务已打开，请先停止活动作业。"))
            else:
                if scheduled:
                    existing.session.watch_scheduled(scheduled)
                if activate:
                    hub.activate(existing.uid)
                return existing.session

        # A queued input may have a stale output from an older run. Never launch it here.
        if scheduled or (
            not require_start and (Path(output).is_file() or Path(output).with_suffix(".gbw").exists())
        ):
            path = output
        if path.lower().endswith(".inp") and not running and not progress:
            if not self._ensure_orca_dir(
                require_2mkl=False, reason=tr("提交 ORCA 计算 {name}", name=os.path.basename(path))
            ):
                self.lbl_status.setText(tr("已取消提交计算：未指定 ORCA 安装目录"))
                return
        win = self._create_monitor(path, scheduled=scheduled)

        def handle_wave():
            from app.wave_tasks import start

            if win.wave_result:
                request, result = win.wave_result
                if result.ok:
                    self.open_file(result.path)
                else:
                    start(self, request, error=result)

        win.wave_button.clicked.connect(handle_wave)
        if running:
            win._proc, win._started_at = running
            win._ever_launched_local = True
        elif require_start:
            try:
                from core.job_files import reserve

                if progress:
                    from modules.job_runner import runner

                    def launch():
                        with reserve(path, overwrite):
                            return runner.launch(path)

                    proc = progress.run(launch)
                    win.start_orca(raise_error=True, process=proc)
                    progress.stage(87, tr("正在打开计算监控…"))
                else:
                    with reserve(path, overwrite):
                        win.start_orca(raise_error=True)
                        if win._proc is None:
                            raise OSError(tr("同名任务正在排队或运行，请等待结束或另存文件。"))
            except OSError:
                win.close()
                win.deleteLater()
                raise
        elif path.lower().endswith(".inp"):
            win.start_orca()
        if existing:
            hub.close_task(existing.uid)
        self._register_monitor(win, activate=activate)
        self._announce_monitor(os.path.basename(path))
        return win

    def _run_generated_job(self, path, *, overwrite=None, progress=None):
        return self._show_job_monitor(path, require_start=True, overwrite=overwrite, progress=progress)
