"""Shared SSH form for settings, setup and one-off job monitoring."""
from __future__ import annotations

import os
import posixpath

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QSpinBox, QTabBar, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from core import settings
from core.i18n import attach_retranslator, tr
from core.ssh_monitor import SFTP, SSHError, SSHProfile, remote_path
from core.tasks import run_in_background


def _note(parent, text=""):
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _row(*items):
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    for widget in items:
        row.addWidget(widget, int(isinstance(widget, QLineEdit)))
    return row


class SSHProfileEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        self.host = QLineEdit(self)
        self.host.setPlaceholderText(tr("主机名或 IP 地址"))
        self.port = QSpinBox(self)
        self.port.setRange(1, 65535)
        self.port.setMinimumWidth(94)
        form.addRow(tr("登录节点"), _row(self.host, QLabel(tr("端口"), self), self.port))
        self.user = QLineEdit(self)
        self.user.setPlaceholderText(tr("集群登录用户名"))
        form.addRow(tr("用户名"), self.user)
        self.key_path = QLineEdit(self)
        self.key_path.setPlaceholderText(tr("可留空，使用 SSH 代理或默认密钥"))
        browse = QPushButton(tr("浏览…"), self)
        browse.clicked.connect(self._pick_key)
        form.addRow(tr("私钥文件"), _row(self.key_path, browse))
        self.protect = QCheckBox(tr("使用仅当前用户可读的临时密钥副本"), self)
        self.protect.setToolTip(tr("适用于下载目录权限过宽的密钥。握手后删除副本，原文件保持不变。"))
        if os.name == "nt":
            form.addRow("", self.protect)
        else:
            self.protect.hide()
        self.test = QPushButton(tr("测试连接"), self)
        self.feedback = _note(self)
        form.addRow(_row(self.test, self.feedback))
        form.addRow(_note(self, tr("首次连接请先在系统 SSH 中核对并确认主机指纹。")))
        self._session = None
        self._token = 0
        for widget in (self.host, self.user, self.key_path):
            widget.textChanged.connect(self._invalidate)
        self.port.valueChanged.connect(self._invalidate)
        self.protect.toggled.connect(self._invalidate)
        self.test.clicked.connect(self._check)
        self.set_data(settings.get("ssh_profile", {}))
        self._invalidate()

    def _pick_key(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("选择 SSH 私钥文件"), "",
                                               tr("密钥文件 (*.pem *.key *.txt);;所有文件 (*)"))
        if path:
            self.key_path.setText(path)

    def set_data(self, data):
        profile = SSHProfile.load(data)
        self.host.setText(profile.host)
        self.user.setText(profile.user)
        self.port.setValue(profile.port)
        self.key_path.setText(profile.key_path)
        self.protect.setChecked(profile.protect_copy)

    def profile(self):
        return SSHProfile(self.host.text().strip(), self.user.text().strip(), self.port.value(),
                          self.key_path.text().strip(), self.protect.isChecked())

    def payload(self):
        return self.profile().payload()

    def _invalidate(self, *_):
        self._token += 1
        if self._session is not None:
            self._session.cancel()
            self._session = None
        self.feedback.clear()
        self.test.setEnabled(True)
        self.protect.setEnabled(bool(self.key_path.text().strip()))

    def _check(self):
        self._invalidate()
        token = self._token
        session = self._session = SFTP(self.profile())
        self.test.setEnabled(False)
        self.feedback.setText(tr("正在连接…"))

        def check():
            try:
                with session.operation():
                    session.home()
                    return tr("连接成功，SFTP 可用。")
            except SSHError as exc:
                return str(exc)
            finally:
                session.close()

        def ready(result, err):
            if isValid(self) and token == self._token:
                self._session = None
                self.feedback.setText(result or tr("连接失败，请检查配置。"))
                self.test.setEnabled(True)

        run_in_background(check, on_done=ready, ssh=True)

    def hideEvent(self, event):
        self._invalidate()
        super().hideEvent(event)


class RemoteFileDialog(QDialog):
    """Browse remote folders without sending user input to a shell."""
    def __init__(self, profile, start, parent, *, waves=False):
        super().__init__(parent)
        self.setWindowTitle(tr("选择远程轨道文件") if waves else tr("选择远程 ORCA 输出"))
        self.resize(590, 440)
        layout = QVBoxLayout(self)
        self.directory = QLineEdit(self)
        self.directory.setPlaceholderText(tr("远程目录，留空进入主目录"))
        self.up = QPushButton(tr("上一级"), self)
        self.refresh = QPushButton(tr("刷新"), self)
        layout.addLayout(_row(self.up, self.directory, self.refresh))
        self.entries = QListWidget(self)
        self.entries.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.entries.itemActivated.connect(self._activate)
        layout.addWidget(self.entries, 1)
        self.feedback = _note(self)
        layout.addWidget(self.feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(lambda: self._activate(self.entries.currentItem()))
        layout.addWidget(buttons)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self.refresh.clicked.connect(self._load)
        self.directory.returnPressed.connect(self._load)
        self.up.clicked.connect(self._parent_dir)
        self.directory.setText(start)
        self.session = SFTP(profile)
        self._loading = False
        self.waves = waves
        self._loaded_path = ""
        self.selected = ""
        self.selected_size = 0
        self._load()

    def _parent_dir(self):
        self.directory.setText(posixpath.dirname(self._loaded_path.rstrip("/")) or "/")
        self._load()

    def _activate(self, item):
        if not item or self._loading:
            return
        name, is_dir = item.data(Qt.ItemDataRole.UserRole)
        target = posixpath.join(self._loaded_path, name)
        if is_dir:
            self.directory.setText(target)
            self._load()
        else:
            self.selected_size = item.data(Qt.ItemDataRole.UserRole + 1) or 0
            self.selected = target
            self.accept()

    def _load(self):
        if self._loading:
            return
        waves = self.waves
        path = self.directory.text().strip()
        self._loading = True
        self.entries.clear()
        self.feedback.setText(tr("正在读取远程目录…"))
        for w in (self.directory, self.up, self.refresh):
            w.setEnabled(False)
        session = self.session

        def load():
            try:
                with session.operation() as io:
                    folder = remote_path(path or ".")
                    if not folder.startswith("/"):
                        folder = posixpath.join(io.home(), folder)
                    return posixpath.normpath(folder), (io.listdir(folder, waves=True) if waves else io.listdir(folder)), ""
            except SSHError as exc:
                return "", [], str(exc)
            finally:
                if session.cancelled.is_set():
                    session.close()

        def ready(result, err):
            if not isValid(self) or session.cancelled.is_set():
                run_in_background(session.close, ssh=True)
                return
            self._loading = False
            for w in (self.directory, self.up, self.refresh):
                w.setEnabled(True)
            folder, files, reason = result or ("", [], tr("无法读取远程目录。"))
            if folder:
                self._loaded_path = folder
                self.directory.setText(folder)
            for name, is_dir, size, *date in files:
                text = name + "/" if is_dir else f"{name}    {(size or 0)/1048576:.2f} MiB"
                if date and date[0] and not is_dir:
                    from datetime import datetime
                    text += datetime.fromtimestamp(date[0]).strftime("    %Y-%m-%d %H:%M")
                entry = QListWidgetItem(text)
                entry.setData(Qt.ItemDataRole.UserRole, (name, is_dir))
                entry.setData(Qt.ItemDataRole.UserRole + 1, size)
                self.entries.addItem(entry)
            self.feedback.setText(reason or (tr("双击目录或选择 GBW / Molden。") if waves else tr("双击进入目录，或选择 .out 和 .log 文件。")))

        run_in_background(load, on_done=ready, ssh=True)

    def done(self, code):
        self.session.cancel()
        if not self._loading:
            run_in_background(self.session.close, ssh=True)
        super().done(code)


class MonitorSourceDialog(QDialog):
    """Local operation by default. Remote credentials are session-only unless requested."""
    def __init__(self, parent=None, *, launch=False):
        super().__init__(parent)
        self.setWindowTitle(tr("计算监控"))
        self.setMinimumWidth(525)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        self.tabs = QTabBar(self)
        self.tabs.setExpanding(True)
        layout.addWidget(self.tabs)
        local = self.local = QWidget(self)
        local_box = QVBoxLayout(local)
        local_box.addWidget(_note(local, tr("选择本机输入文件并启动 ORCA，或监控已有的输出文件。")))
        local_box.addStretch(1)
        self.tabs.addTab(tr("本地任务"))
        layout.addWidget(local)
        cluster = self.cluster = QWidget(self)
        remote_box = QVBoxLayout(cluster)
        remote_box.setSpacing(10)
        remote_box.addWidget(_note(cluster, tr("只读跟踪集群输出。关闭监控不会终止远程作业。")))
        self.editor = SSHProfileEditor(cluster)
        remote_box.addWidget(self.editor)
        self.output = QLineEdit(cluster)
        self.output.setPlaceholderText(tr("例如 ~/jobs/water.out"))
        browse = QPushButton(tr("浏览远程目录…"), cluster)
        browse.clicked.connect(self._browse)
        form = QFormLayout()
        self.output_row = QWidget(cluster)
        self.output_row.setLayout(_row(self.output, browse))
        self.output_label = QLabel(tr("输出文件"))
        form.addRow(self.output_label, self.output_row)
        self.job_id = QLineEdit()
        self.job_id.setPlaceholderText(tr("可选，用作业号关联调度状态"))
        self.id_label = QLabel(tr("作业号"))
        form.addRow(self.id_label, self.job_id)
        self.scheduler = QComboBox()
        for k in ("Slurm", "PBS", "LSF"):
            self.scheduler.addItem(k, k)
        self.scheduler_label = QLabel(tr("调度系统"))
        form.addRow(self.scheduler_label, self.scheduler)
        self.job_id.textChanged.connect(self._scheduler_visibility)
        remote_box.addLayout(form)
        self.remember = QCheckBox(tr("保存 SSH 配置到设置，仅记录连接信息和密钥路径"), cluster)
        remote_box.addWidget(self.remember)
        self.feedback = _note(cluster)
        remote_box.addWidget(self.feedback)
        remote_box.addStretch(1)
        self.tabs.addTab(tr("SSH 输出文件"))
        self.tabs.addTab(tr("SSH 作业队列"))
        from core.cluster import Cluster
        config = Cluster.load(self.editor.profile())
        if config.kind:
            self.scheduler.insertItem(0, tr("已保存的配置") + " · " + config.kind, "saved")
            self.scheduler.setCurrentIndex(0)
        self.queue_config = None
        self.monitor_config = None
        layout.addWidget(cluster)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton(tr("取消"), self)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.action = QPushButton(self)
        self.action.setDefault(True)
        self.action.clicked.connect(self._submit)
        row.addWidget(self.action)
        layout.addLayout(row)
        self._launch = launch
        attach_retranslator(self)
        if launch:
            local_box.itemAt(0).widget().setText(tr("选择本地 .inp 文件，启动 ORCA 并监控计算。"))
        self.remote = None
        self.tabs.currentChanged.connect(self._set_tab)
        if config.kind and config.auto and not launch:
            self.tabs.setCurrentIndex(2)
        else:
            self._set_tab(0)

    def set_local_jobs(self,scheduler):
        """Optional read-only entry to the existing local job queue."""
        jobs=list(scheduler.jobs)
        self.local_job=None
        row=QHBoxLayout()
        choice=QComboBox(self.local)
        choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        choice.setAccessibleName(tr("本机队列"))
        for index,job in enumerate(jobs):
            choice.addItem(job.inp_path.name+" · "+scheduler.status_text(job))
            choice.setItemData(index,str(job.inp_path),Qt.ToolTipRole)
        open_job=QPushButton(tr("监控队列作业"),self.local)
        open_job.setAutoDefault(False)
        def accept():
            if 0<=choice.currentIndex()<len(jobs):
                self.local_job=jobs[choice.currentIndex()]
                self.accept()
        open_job.clicked.connect(accept)
        row.addWidget(choice,1)
        row.addWidget(open_job)
        self.local.layout().insertLayout(1,row)

    def _scheduler_visibility(self, *_):
        visible = self.tabs.currentIndex() == 2 or bool(self.job_id.text().strip())
        self.scheduler.setVisible(visible)
        self.scheduler_label.setVisible(visible)

    def _set_tab(self, index):
        local = tr("选择输入文件…") if self._launch else tr("选择本地文件…")
        self.action.setText(tr("开始监控") if index else local)
        if index == 2:
            self.action.setText(tr("打开作业队列"))
        for widget in (self.output_label, self.output_row, self.id_label, self.job_id):
            widget.setVisible(index == 1)
        self.feedback.clear()
        self._scheduler_visibility()
        self.local.setVisible(not index)
        self.cluster.setVisible(bool(index))
        self.layout().activate()
        self.adjustSize()

    def _browse(self):
        try:
            profile = self.editor.profile()
            profile.validate(check_file=False)
        except (SSHError, OSError) as exc:
            self.feedback.setText(str(exc))
            return
        value = self.output.text().strip()
        folder = value if value.endswith("/") else posixpath.dirname(value)
        browser = RemoteFileDialog(profile, folder, self)
        if browser.exec():
            self.output.setText(browser.selected)
        browser.deleteLater()

    def _submit(self):
        if self.tabs.currentIndex():
            try:
                profile = self.editor.profile()
                profile.validate(check_file=False)
                from core.cluster import Cluster, JOB_ID
                queue = self.tabs.currentIndex() == 2
                jid = "" if queue else self.job_id.text().strip()
                if jid and not JOB_ID.fullmatch(jid):
                    raise SSHError(tr("作业号格式无效。"))
                config = Cluster.load(profile)
                if queue or jid:
                    if self.scheduler.currentData() != "saved":
                        config = Cluster.preset(profile, self.scheduler.currentData())
                    config.validate(check_file=False)
                if not queue:
                    path = remote_path(self.output.text(), output=True)
            except (SSHError, OSError) as exc:
                self.feedback.setText(str(exc))
                return
            if self.remember.isChecked():
                settings.set("ssh_profile", profile.payload())
            if queue:
                self.queue_config = config
            else:
                self.remote = profile, path
                self.monitor_config = config if config.kind else None
        self.accept()
