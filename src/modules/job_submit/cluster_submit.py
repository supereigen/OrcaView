"""Target selection and explicit, sequential remote submission of independent inputs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from core import textio, ui_tokens as T
from core.cluster import Cluster, submit_input, UnknownSubmission
from core import submission_receipts as receipts
from core.i18n import attach_retranslator, tr
from core.orca_scheduler import find_orca_exe, resource_peaks
from core.ssh_monitor import SSHError
from core.tasks import run_in_background
from display.cluster_queue import QueueView, session_for
from display.ui_kit import SegmentedControl


def _revision(path):
    try:
        from core.file_guard import revision
        return revision(path)
    except OSError:
        return None


class _Sending(QDialog):
    """Do not retry an ambiguous response or abandon the in-flight acknowledgement."""
    def __init__(self, parent, config, inputs, revisions=None, approved=None):
        super().__init__(parent)
        self.setWindowTitle(tr("提交到集群"))
        self.config, self.inputs = config, inputs
        self.approved = approved or {}
        self.revisions=revisions if revisions is not None else {p:_revision(p) for p,content in inputs if content is None}
        self.version = parent.current_orca_version() if hasattr(parent, "current_orca_version") else None
        self.jobs = []
        self.error = ""
        self.unknown = None
        self.stopping = False
        self.session = session_for(config)
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.pause = QPushButton(tr("当前提交结束后暂停"))
        self.pause.clicked.connect(self.reject)
        layout.addWidget(self.pause)
        self._next()

    def reject(self):
        self.stopping = True
        self.pause.setEnabled(False)
        self.status.setText(tr("正在等待集群确认，不会提交后续作业。"))

    def _next(self):
        index = len(self.jobs)
        if index == len(self.inputs) or self.stopping:
            self.accept()
            return
        path, text = self.inputs[index]
        self.status.setText(f"{index + 1} / {len(self.inputs)}    {path.name}")
        config = self.config

        def send():
            try:
                if text is None and path.stat().st_size > 16 * 1024 * 1024:
                    raise SSHError(tr("请选择非空且不超过 16 MiB 的文本输入文件。"))
                if path in self.revisions and _revision(path) != self.revisions[path]:
                    raise SSHError(tr("输入文件已更改，请重新确认。"))
                data = text if text is not None else textio.read_text(path)[0]
                from .basis_advice import input_issues
                from .builder import validate_centers
                validate_centers(data)
                if problem := input_issues(data, self.version):
                    step, detail = problem
                    return None, path.name + " · " + tr("第 {n} 步 · 方法与基组", n=step) + "\n" + detail
                if path in self.revisions and (not self.revisions[path] or self.revisions[path] != _revision(path)):
                    raise SSHError(tr("输入文件已更改，请重新确认。"))
                if path in self.approved:
                    return submit_input(config, data, path.stem, target=path,
                                        dependencies=self.approved[path], receipt_source=path), ""
                return submit_input(config, data, path.stem, receipt_source=path), ""
            except UnknownSubmission as exc:
                return None, str(exc), exc.receipt
            except SSHError as exc:
                return None, str(exc)
            except ValueError as exc:
                return None, str(exc)
            except OSError:
                return None, tr("输入文件读取失败，请检查路径和内容。")

        def ready(result, err):
            if not isValid(self):
                return
            job, self.error, *uncertain = result or (None, tr("提交状态未知，请检查队列。"))
            if uncertain:
                self.unknown = uncertain[0]
            if self.error:
                self.error = str(path) + "\n" + self.error
            if job:
                self.jobs.append(job)
                self.session.submitted(job)
                self._next()
            else:
                self.accept()
        run_in_background(send, on_done=ready, ssh=True)


class TargetMixin:
    def _build_target(self, layout, page):
        row = QHBoxLayout()
        self.target = SegmentedControl([("local", tr("本机")), ("ssh", tr("超算集群 · SSH"))], page)
        row.addWidget(self.target, 1)
        setup = QPushButton(tr("计算设置…"))
        setup.setAutoDefault(False)
        setup.clicked.connect(self._edit_compute_settings)
        row.addWidget(setup)
        layout.addLayout(row)
        self.target_note = QLabel()
        self.target_note.setTextFormat(Qt.TextFormat.PlainText)
        self.target_note.setWordWrap(True)
        layout.addWidget(self.target_note)
        self.target.currentChanged.connect(self._target_changed)
        self._pending = []
        self._pending_stamps = {}
        self._cluster_view = None

    @property
    def uses_ssh(self):
        return self.target.current() == "ssh"

    def _edit_compute_settings(self):
        from display.settings_dialog import SettingsDialog
        dlg = SettingsDialog(self, initial_tab="orca")
        if self.uses_ssh:
            dlg.stack.currentWidget().ensureWidgetVisible(dlg.ssh_editor)
        dlg.exec()
        dlg.deleteLater()
        self._target_changed()

    def _target_available(self, *, warn=False):
        error = ""
        cluster = Cluster.load()
        if self.uses_ssh:
            try:
                cluster.validate(submit=True)
            except SSHError as exc:
                error = tr("SSH 未配置完整。") + str(exc)
        elif not warn:
            from shiboken6 import isValid
            from core.orca_scheduler import discovery_key
            def probe():
                return discovery_key(),find_orca_exe()
            serial=self._probe_serial=getattr(self,"_probe_serial",0)+1
            self.target_note.setStyleSheet(f"color:{T.TEXT_2};")
            self.target_note.setText(tr("正在检查本机 ORCA…"))
            self.target_note.show()
            def ready(result,err):
                if not isValid(self) or serial!=self._probe_serial or self.uses_ssh:
                    return
                self._local_config, result=result if result and not err else (None,None)
                self._local_program=result or ""
                self.target_note.setStyleSheet(f"color:{T.DANGER};")
                self.target_note.setText("" if result else tr("未找到本机 ORCA，请在计算设置中指定程序位置。"))
                self.target_note.setVisible(not result)
            run_in_background(probe,on_done=ready)
            return False
        else:
            progress=getattr(self,"_launch_progress",None)
            if progress:
                from core.orca_scheduler import discovery_key
                cached=getattr(self,"_local_program","")
                config=getattr(self,"_local_config",None)
                def locate():
                    key=discovery_key()
                    if key==config and cached and Path(cached).is_file():
                        return key,cached
                    return key,find_orca_exe()
                progress.program=progress.run(locate,phase="locate")
                program=progress.program[1]
            else:
                program=find_orca_exe()
            if not program:
                error=tr("未找到本机 ORCA，请在计算设置中指定程序位置。")
        detail = f"{cluster.kind} · {cluster.profile.host} · {cluster.workdir}" if self.uses_ssh else ""
        self.target_note.setStyleSheet(f"color: {T.DANGER if error else T.TEXT_2};")
        self.target_note.setText(error or detail)
        self.target_note.setVisible(bool(error or detail))
        if warn and error:
            QMessageBox.warning(self, tr("无法启动计算"), error)
        return not error

    def _target_changed(self, *_):
        self._target_available()
        self.queue_target.set_current(self.target.current(), emit=False)
        if self.btn_run is not None:
            self.btn_run.setText(tr("保存并提交 SSH") if self.uses_ssh else tr("保存并运行 ORCA"))
            self.btn_run.setToolTip(tr("在远程独立目录提交并监控作业") if self.uses_ssh else tr("保存输入文件并立即启动实时作业监控"))
        self._seg_queue_mode.set_item_label("parallel", tr("多作业提交 · SSH") if self.uses_ssh else tr("多作业动态调度"))
        self._switch_queue_page()

    def _switch_queue_page(self, *_):
        parallel = self._seg_queue_mode.current() == "parallel"
        if parallel and self._queue_mode_stack.count()==1:
            self._build_batch_pages()
        self._queue_mode_stack.setCurrentIndex((2 if self.uses_ssh else 1) if parallel else 0)
        if self.uses_ssh and parallel:
            self._refresh_batch_config()

    def _refresh_batch_config(self):
        if self._cluster_view and self._cluster_view.session.cluster != Cluster.load():
            self._cluster_view.hide()
            self._cluster_view.deleteLater()
            self._cluster_view = None
        if hasattr(self, "receipt_button"):
            self.receipt_button.setVisible(any(receipts.unresolved(Cluster.load())))
        self._ssh_batch_note.setText(self.target_note.text())
        self._ssh_batch_note.setStyleSheet(self.target_note.styleSheet())

    def _build_ssh_batch(self, *, has_editor=True):
        page = QWidget()
        layout = self._ssh_batch_layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self._ssh_batch_note = QLabel()
        self._ssh_batch_note.setTextFormat(Qt.TextFormat.PlainText)
        self._ssh_batch_note.setWordWrap(True)
        layout.addWidget(self._ssh_batch_note)
        hint = QLabel(tr("每个输入文件单独提交，文件内的串联步骤保持原顺序。并发和资源分配由集群调度器管理。"))
        hint.setWordWrap(True)
        hint_line = QHBoxLayout()
        hint_line.addWidget(hint, 1)
        self.receipt_button = QPushButton(tr("核对回执"))
        self.receipt_button.setAutoDefault(False)
        self.receipt_button.setVisible(any(receipts.unresolved(Cluster.load())))
        self.receipt_button.clicked.connect(self._check_receipt)
        hint_line.addWidget(self.receipt_button)
        layout.addLayout(hint_line)
        self.pending_list = QListWidget()
        self.pending_list.setMinimumHeight(85)
        layout.addWidget(self.pending_list)
        for actions in [
            [(tr("保存当前输入并加入队列…"), self._add_current_ssh), (tr("批量添加文件…"), self._add_files_ssh),
             (tr("提交待办作业"), self._submit_pending)],
            [(tr("上移"), lambda: self._move_pending(-1)), (tr("下移"), lambda: self._move_pending(1)),
             (tr("移除选中"), lambda: self._move_pending(0)), (tr("查看集群队列"), self._show_cluster_view)],
        ]:
            row = QHBoxLayout()
            for label, func in actions:
                if not has_editor and func == self._add_current_ssh:
                    continue
                btn = QPushButton(label)
                btn.setAutoDefault(False)
                btn.clicked.connect(func)
                row.addWidget(btn)
            layout.addLayout(row)
        return page

    def _check_receipt(self):
        from .receipts import check
        config = Cluster.load()
        outstanding = list(receipts.unresolved(config))
        if not outstanding:
            self.receipt_button.hide()
            return
        if len(outstanding) == 1:
            check(self, config, outstanding[0])
            return
        from PySide6.QtWidgets import QInputDialog
        names = [f"{r['source']} · {r['name']}" for r in outstanding]
        name, ok = QInputDialog.getItem(self, tr("核对回执"), config.profile.host, names, 0, False)
        if ok:
            check(self, config, outstanding[names.index(name)])

    def _show_cluster_view(self):
        config = Cluster.load()
        try:
            config.validate()
        except SSHError as exc:
            QMessageBox.warning(self, tr("提示"), str(exc))
            return
        self._switch_queue_page()
        if self._cluster_view is None:
            self._cluster_view = QueueView(config, self)
            self._cluster_view.open_output.connect(self._monitor_output)
            self._ssh_batch_layout.addWidget(self._cluster_view)
        self._cluster_view.show()
        self._cluster_view.session.refresh()

    def _monitor_output(self, config, path, jid):
        if self._cluster_monitor:
            if isinstance(self, QDialog) and self.isModal() and self._pending:
                if QMessageBox.question(self, tr("监控输出"), tr("打开监控会关闭输入窗口并清空待办列表，磁盘上的文件将保留。继续吗？"),
                                        QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                    return
            self._cluster_monitor(config, path, jid)
            if isinstance(self, QDialog) and self.isModal():
                self.accept()

    def _add_current_ssh(self):
        if not self._validate_all_jobs():
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("保存 ORCA 输入"),
                                             self._suggested_input(), "ORCA (*.inp)",
                                             options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return
        target = Path(path if path.lower().endswith(".inp") else path + ".inp")
        if target in self._pending:
            QMessageBox.warning(self, tr("提示"), tr("文件已在调度队列中"))
            return
        import file_output
        from .overwrite import confirm
        approval = confirm(self, target, run=False, allow_queue=False)
        if approval is None:
            return
        target = approval.path
        text = self._final_text()
        result = file_output.export_inp(target, text, overwrite=True, target=approval.target)
        if not result.ok:
            QMessageBox.warning(self, tr("写入失败"), result.message)
            return
        try:
            approval.written(text)
        except OSError as exc:
            QMessageBox.warning(self, tr("写入失败"), str(exc))
            return
        self._input_written(target)
        self._persist_job_memory(extra_paths=[str(target)])
        self._append_pending([target])

    def _add_files_ssh(self):
        paths, _ = QFileDialog.getOpenFileNames(self, tr("批量添加文件…"), "", "ORCA (*.inp)")
        self._append_pending(map(Path, paths))

    def _append_pending(self, paths):
        if not hasattr(self,"pending_list") and hasattr(self,"_build_batch_pages"):
            self._build_batch_pages()
        for path in paths:
            path = Path(path).absolute()
            if path not in self._pending:
                self._pending_stamps[path] = _revision(path)
                self._pending.append(path)
                self.pending_list.addItem(str(path))
                self.pending_list.item(len(self._pending)-1).setToolTip(str(path))

    def _move_pending(self, delta):
        i = self.pending_list.currentRow()
        if i >= 0 and 0 <= i + delta < len(self._pending):
            item = self.pending_list.takeItem(i)
            path = self._pending.pop(i)
            if not delta:
                self._pending_stamps.pop(path, None)
            if delta:
                self._pending.insert(i + delta, path)
                self.pending_list.insertItem(i + delta, item)
                self.pending_list.setCurrentRow(i + delta)

    def _submit_pending(self):
        if not self._target_available(warn=True):
            return
        if not self._pending:
            QMessageBox.information(self, tr("提示"), tr("请先添加输入文件。"))
            return
        self._submit_remote([(path, None) for path in self._pending], batch=True)

    def _remove_pending(self, path):
        if path in self._pending:
            index = self._pending.index(path)
            self._pending.pop(index)
            self._pending_stamps.pop(path, None)
            self.pending_list.takeItem(index)

    def _submit_remote(self, inputs, *, batch=False, expected=None):
        config = Cluster.load()
        try:
            config.validate(submit=True)
            script, command = config.render("ov_orca_preview", resource_peaks(inputs[0][1] or ""))
        except SSHError as exc:
            QMessageBox.warning(self, tr("无法启动计算"), str(exc))
            return
        if getattr(self, "_checking_receipt", False):
            return
        from display.save_guard import decide
        revisions = dict(expected or {})
        reviewed = []
        from core.esd_input import dependencies
        approved = {}
        descriptions = []
        reviewed_texts=[]
        try:
            for path, content in inputs:
                if content is None and path.stat().st_size > 16 * 1024**2:
                    raise ValueError(tr("请选择非空且不超过 16 MiB 的文本输入文件。"))
                stamp = _revision(path)
                if path in revisions and stamp != revisions[path]:
                    raise ValueError(tr("输入文件已更改，请重新确认。"))
                data = content if content is not None else textio.read_text(path)[0]
                if content is None or stamp:
                    if not stamp or stamp != _revision(path):
                        raise ValueError(tr("输入文件已更改，请重新确认。"))
                    revisions[path] = stamp
                if batch and stamp != self._pending_stamps.get(path):
                    cores, memory, _ = resource_peaks(data)
                    action = decide(self, tr("输入文件已更改，请重新确认。"),
                                    tr("新输入使用 {cores} 核，每核 {memory} MB。", cores=cores, memory=memory),
                                    path, [("update", tr("采用新内容并重新校验")), ("skip", tr("跳过此任务"))])
                    if action == "skip":
                        continue
                    if action != "update":
                        return
                    self._pending_stamps[path] = stamp
                previous = receipts.pending(config, path, data)
                if previous:
                    from .receipts import check
                    if batch:
                        self._remove_pending(path)
                    if hasattr(self, "receipt_button"):
                        self.receipt_button.show()
                    check(self, config, previous)
                    return
                reviewed.append((path, content))
                reviewed_texts.append(data)
                refs, _ = dependencies(data, path, remote=True)
                if refs:
                    approved[path] = refs
                    for raw, item in refs.items():
                        descriptions.append((tr("上传 Hessian") + "  " + str(item[0])) if item else
                                            (tr("核对远程文件") + "  " + raw))
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, tr("无法启动计算"), str(exc))
            return
        inputs = reviewed
        if not inputs:
            return
        confirm = QMessageBox(self)
        confirm.setTextFormat(Qt.TextFormat.PlainText)
        confirm.setWindowTitle(tr("确认提交"))
        confirm.setText(tr("提交 {n} 份输入到 {host} 的 {system} 队列？",
                           n=len(inputs), host=config.profile.host, system=config.kind))
        details = "\n".join(descriptions)
        if descriptions:
            notice = tr("确认提交并按清单处理 Hessian？可能产生计算费用。")
            notice += "\n" + (details if len(descriptions)<=4 else
                              tr("共 {n} 项，请核对详情中的文件清单。", n=len(descriptions)))
        else:
            notice = tr("只上传输入和脚本。外部依赖文件请预先放到远程，并使用远程绝对路径。可能产生计算费用。")
        from core.orca_scheduler import resource_note
        if len(inputs)==1:
            script,command=config.render("ov_orca_preview",resource_peaks(reviewed_texts[0]))
            notice+="\n"+resource_note(reviewed_texts[0])
        confirm.setInformativeText(config.workdir + "\n" + notice)
        confirm.setDetailedText((config.submit + "\n" + config.script if batch else command + "\n" + script)
                                + "\n" + "\n".join(str(path) for path, _ in inputs) + "\n" + details)
        confirm.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        confirm.setDefaultButton(QMessageBox.Cancel)
        if confirm.exec() != QMessageBox.Yes:
            if not batch and expected:
                self.target_note.setText(tr("输入已保存，未提交。") + " " + str(inputs[0][0]))
                self.target_note.setToolTip(str(inputs[0][0]))
            return
        sending = _Sending(self, config, inputs, revisions, approved)
        sending.exec()
        if sending.unknown and hasattr(self, "receipt_button"):
            self.receipt_button.show()
        if batch:
            for path, _ in inputs[:len(sending.jobs) + int(sending.unknown is not None)]:
                self._remove_pending(path)
            self._show_cluster_view()
        elif sending.jobs:
            job = sending.jobs[0]
            if self._cluster_monitor:
                self._cluster_monitor(config, job.output, job.id)
            self.accept()
        if sending.error:
            QMessageBox.warning(self, tr("回执未确认") if sending.unknown else tr("已暂停提交"),
                                (tr("输入已保存。") + "\n" if not batch and expected else "") + sending.error)
        sending.deleteLater()

class ClusterBatchPanel(TargetMixin, QWidget):
    """Shared batch commands for the standalone queue without a document."""
    uses_ssh = True

    def __init__(self, monitor):
        super().__init__()
        self._pending = []
        self._pending_stamps = {}
        self._cluster_view = None
        self._cluster_monitor = monitor
        layout = QVBoxLayout(self)
        setup = QPushButton(tr("计算设置…"))
        setup.clicked.connect(self._edit_compute_settings)
        setup.setAutoDefault(False)
        layout.addWidget(setup, 0, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self._build_ssh_batch(has_editor=False))
        self.target_note = self._ssh_batch_note
        self._target_changed()
        attach_retranslator(self)

    def on_language_changed(self):
        self._target_available()

    def _target_changed(self):
        self._target_available()
        self._refresh_batch_config()

    def _switch_queue_page(self):
        self._target_changed()

    def showEvent(self, event):
        self._target_changed()
        super().showEvent(event)
