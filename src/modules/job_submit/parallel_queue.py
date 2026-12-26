"""Parallel scheduler controls and queue table."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QTableWidgetItem
from core.i18n import tr
from core.orca_scheduler import set_shared_scheduler_running
from .data import DEFAULT_BASIS, OPT_PRESET_THRESHOLDS, method_is_composite
from modules.job_submit.form_rules import TASK_KEYWORDS, _OPT_TASKS, _mono_font


class ParallelQueueMixin:
    def _enqueue_current_input_to_scheduler(self) -> None:
        if not self._validate_all_jobs():
            return
        text = self._final_text()
        suggested = self._suggested_input()
        sug_p = Path(suggested)
        seq = 2
        while self._scheduler.find_active(sug_p):
            sug_p = Path(suggested).with_name(f"{Path(suggested).stem}_{seq}{Path(suggested).suffix or '.inp'}")
            seq += 1
        path, _ = QFileDialog.getSaveFileName(
            self, tr("保存输入文件并加入动态调度队列"), str(sug_p), tr("ORCA 输入 (*.inp);;所有文件 (*)"), options=QFileDialog.DontConfirmOverwrite
        )
        if not path:
            return
        if not path.lower().endswith(".inp"):
            path += ".inp"
        from .overwrite import confirm
        approved = confirm(self, path, run=not self.chk_sched_override.isChecked(), allow_queue=False)
        if approved is None:
            return
        import file_output
        path = str(approved.path)
        res = file_output.export_inp(Path(path), text, overwrite=True, target=approved.target)
        if not res.ok:
            QMessageBox.warning(self, tr("写入失败"), res.message)
            return
        try:
            approved.written(text)
            self._input_written(path)
            self._persist_job_memory(extra_paths=[path])
            self._scheduler.add_job(
                path, overwrite=approved,
                override=self.chk_sched_override.isChecked(),
                nprocs=self.spin_sched_job_cores.value(),
                maxcore_mb=self.spin_sched_job_mem.value(),
            )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr("输入已保存，未加入队列"), f"{path}\n{exc}")
            return
        self._refresh_parallel_queue_table()

    def _add_files_to_scheduler(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("选择要加入动态调度队列的输入文件"), "", tr("ORCA 输入 (*.inp);;所有文件 (*)")
        )
        if paths:
            self._check_batch(tuple(map(Path,paths)), enqueue=True)

    def _check_batch(self,paths,*,enqueue):
        from core import textio
        from core.tasks import run_in_background
        from .basis_advice import input_issues
        from .cluster_submit import _revision
        from core.orca_scheduler import resource_peaks
        from shiboken6 import isValid
        if getattr(self,"_batch_running",False):
            return
        self._batch_running=True
        version=self.current_orca_version()
        def check():
            checked=[]
            for path in paths:
                revision=_revision(path)
                data=textio.read_text(path)[0]
                error=input_issues(data,version)
                checked.append((path,revision,error,resource_peaks(data)))
            return checked
        def done(checked,error):
            if not isValid(self):
                return
            self._batch_running=False
            if error or version!=self.current_orca_version():
                QMessageBox.warning(self,tr("无法启动计算"),str(error or tr("输入文件已更改，请重新确认。")))
                return
            if not self.isVisible():
                return
            from .overwrite import confirm
            if not enqueue and paths!=tuple(j.inp_path for j in self._scheduler.jobs if j.status=="queued"):
                return
            for p,stamp,problem,peaks in checked:
                if problem or not stamp or stamp!=_revision(p):
                    reason=problem[1] if problem else tr("输入文件已更改，请重新确认。")
                    QMessageBox.warning(self,tr("无法启动计算"),p.name+"\n"+reason)
                    if not enqueue:
                        return
                    continue
                if enqueue:
                    override=self.chk_sched_override.isChecked()
                    approved=confirm(self,p,run=not override,save=False)
                    if approved is None:
                        continue
                    if stamp!=_revision(p):
                        QMessageBox.warning(self,tr("无法启动计算"),tr("输入文件已更改，请重新确认。"))
                        continue
                    try:
                        self._scheduler.add_job(p,overwrite=approved,override=override,
                            nprocs=self.spin_sched_job_cores.value(),maxcore_mb=self.spin_sched_job_mem.value(),
                            verified=(stamp,peaks))
                    except (OSError, ValueError) as exc:
                        QMessageBox.warning(self, tr("无法启动计算"), f"{p}\n{exc}")
                else:
                    job=self._scheduler.find_active(p)
                    if job is None or job.status!="queued":
                        return
                    from display.save_guard import review_job
                    try:
                        if not review_job(self, self._scheduler, job, stamp):
                            return
                    except (OSError, ValueError) as exc:
                        QMessageBox.warning(self, tr("无法启动计算"), str(exc))
                        return
            if not enqueue:
                set_shared_scheduler_running(True)
            self._refresh_parallel_queue_table()
        run_in_background(check,on_done=done)

    def _file_basis_ok(self, path):
        from core import textio
        from .basis_advice import input_issues
        path = Path(path)
        try:
            if path.stat().st_size > 16 * 1024 * 1024:
                return True
            text = textio.read_text(path)[0]
        except (ValueError, OSError):
            return True
        problem = input_issues(text, self.current_orca_version() if hasattr(self, "current_orca_version") else None)
        if not problem:
            return True
        step, detail = problem
        QMessageBox.warning(self, tr("第 {n} 步 · 方法与基组", n=step), path.name + "\n" + detail)
        return False

    def _toggle_parallel_scheduler(self) -> None:
        if not self._scheduler.is_running:
            if not self._target_available(warn=True):
                return
            self._check_batch(tuple(job.inp_path for job in self._scheduler.jobs if job.status=="queued"),
                              enqueue=False)
            return
        else:
            set_shared_scheduler_running(False)
        self._refresh_parallel_queue_table()

    def _move_sched_row(self, delta: int) -> None:
        row = self.sched_table.currentRow()
        if row < 0:
            return
        new_row = self._scheduler.move_job(row, delta)
        self._refresh_parallel_queue_table()
        if 0 <= new_row < self.sched_table.rowCount():
            self.sched_table.selectRow(new_row)

    def _cancel_sched_row(self) -> None:
        row = self.sched_table.currentRow()
        if row < 0:
            return
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            ans = QMessageBox.question(
                self, tr("终止作业"), tr("确定终止所选作业吗？正在运行的进程将被停止。"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self._scheduler.cancel_job(row)
        self._refresh_parallel_queue_table()

    def _remove_sched_row(self) -> None:
        row = self.sched_table.currentRow()
        if row < 0:
            return
        self._scheduler.remove_job(row)
        self._refresh_parallel_queue_table()

    def _refresh_parallel_queue_table(self) -> None:
        if not hasattr(self, "sched_table"):
            return
        self.btn_sched_toggle.setText(
            tr("暂停动态调度") if self._scheduler.is_running else tr("启动动态调度")
        )
        used_c, used_m = self._scheduler.used_resources()
        self.lbl_sched_usage.setText(
            tr("占用：{uc}/{mc} 核 · {um}/{mm} MB").format(
                uc=used_c, mc=self._scheduler.max_cores,
                um=used_m, mm=self._scheduler.max_memory_mb,
            )
        )
        self.sched_table.setRowCount(len(self._scheduler.jobs))
        for i, job in enumerate(self._scheduler.jobs):
            vals = (
                job.inp_path.name,
                f"{job.nprocs}",
                f"{job.maxcore_mb} MB",
                f"{job.total_mem_mb} MB",
                self._scheduler.status_text(job),
            )
            for c, txt in enumerate(vals):
                existing = self.sched_table.item(i,c)
                if existing is not None:
                    existing.setToolTip(str(job.inp_path) if c != 4 else txt)
                    if existing.text()!=txt:
                        existing.setText(txt)
                    continue
                it = QTableWidgetItem(txt)
                it.setToolTip(str(job.inp_path) if c != 4 else txt)
                it.setTextAlignment(
                    Qt.AlignmentFlag.AlignCenter if c > 0
                    else (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                )
                self.sched_table.setItem(i, c, it)

    # ------------------------------------------------------------ 使用帮助（第 6 标签页）
