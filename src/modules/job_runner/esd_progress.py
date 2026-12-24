"""Incremental ESD milestones, distinct from vertical excitations and frequencies."""

from pathlib import PurePosixPath

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QInputDialog, QLabel, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from core import ui_tokens as T
from core.esd import NAME, read_spectrum
from core.i18n import tr
from core.ssh_monitor import SSHError, SFTP, remote_path
from core.tasks import run_in_background

from .esd_steps import STEPS
from core.esd import KINDS as NAMES


def fetch(remote, source):
    """Use a separate read-only SFTP session. Never derive a local path from the server."""
    source = remote_path(source)
    if not NAME.search(source):
        raise SSHError(tr("请选择 .spectrum 或 .spectrum.rootN 文件。"))
    client = SFTP(remote.profile)
    try:
        with client.operation() as io:
            handle, size, stamp = io.open_output(source)
            try:
                if not 0 < size <= 128 * 1024**2:
                    raise SSHError(tr("光谱为空或超过 128 MiB。"))
                if remote.mtime and stamp and stamp < remote.mtime - 120:
                    raise SSHError(tr("光谱文件与当前作业不匹配。"))
                data = io.read(handle, 0, size)
            finally:
                io.close_handle(handle)
            handle, end_size, end_stamp = io.open_output(source)
            io.close_handle(handle)
            if (size, stamp) != (end_size, end_stamp) or len(data) != size:
                raise SSHError(tr("光谱数据不完整或仍在写入。"))
    finally:
        client.close()
    root = NAME.search(source)[1]
    path = remote.local.with_suffix(".spectrum" + (".root" + str(int(root)) if root else ""))
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    read_spectrum(part)
    part.replace(path)
    return path


class EsdPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.source = ""
        self.busy = False
        body = QVBoxLayout(self)
        card = QWidget()
        card.setObjectName("esdSteps")
        card.setStyleSheet(
            f"#esdSteps {{background:{T.SURFACE}; border:1px solid {T.LINE}; border-radius:9px;}}"
        )
        grid = QGridLayout(card)
        grid.setContentsMargins(19, 16, 19, 17)
        grid.setVerticalSpacing(18)
        self.title = QLabel("ESD")
        self.title.setStyleSheet(f"color:{T.TEXT}; font-weight:600; font-size:16px;")
        grid.addWidget(self.title, 0, 0, 1, 2)
        self.rows = []
        for i, label in enumerate(STEPS, 1):
            caption = QLabel(tr(label))
            flag = QLabel()
            grid.addWidget(caption, i, 0)
            grid.addWidget(flag, i, 1, Qt.AlignRight)
            self.rows.append((caption, flag))
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        grid.addWidget(self.status, 5, 0)
        self.button = QPushButton()
        self.button.clicked.connect(self.open_curve)
        grid.addWidget(self.button, 5, 1, Qt.AlignRight)
        grid.setColumnStretch(0, 1)
        body.addWidget(card)
        body.addStretch()

    def refresh(self, snap):
        info = snap.get("esd") or {}
        self.title.setText("ESD  ·  " + tr(NAMES.get(info.get("kind"), "光谱")))
        stage = info.get("stage", -1)
        for i, (label, flag) in enumerate(self.rows):
            label.setText(tr(STEPS[i]))
            if i <= info.get("done", -1):
                value, color = tr("已完成"), T.ACCENT
            elif i == stage and not (snap.get("terminated") or snap.get("error_terminated")):
                value, color = tr("进行中"), T.ACCENT
            else:
                value, color = "—", T.TEXT_MUTED
            flag.setText(value)
            flag.setStyleSheet(f"color:{color}")
        if not self.busy:
            self.source = info.get("file", "")
            self.status.setText(self.source or tr("等待光谱文件"))
            self.button.setText(tr("读取远程光谱") if self.owner.remote else tr("打开计算结果"))
            self.button.setEnabled(
                bool(self.owner._on_open_result and (self.owner.remote or self.source))
            )

    def open_curve(self):
        owner, source = self.owner, self.source
        if not owner._on_open_result or self.busy:
            return
        if not owner.remote:
            owner._on_open_result(owner.output_path)
            return
        remote = owner.remote
        folder = PurePosixPath(remote.path).parent
        suggested = (
            folder / PurePosixPath(source).name
            if source
            else PurePosixPath(remote.path).with_suffix(".spectrum")
        )
        path, ok = QInputDialog.getText(
            self, tr("读取远程光谱"), tr("远程光谱文件"), text=str(suggested)
        )
        if not ok or not path.strip():
            return
        self.button.setEnabled(False)
        self.busy = True
        self.status.setText(tr("正在读取光谱…"))
        lease = remote.lease()

        def ready(result, error):
            if not isValid(self) or owner._closed:
                return
            self.busy = False
            self.button.setEnabled(True)
            if error:
                self.status.setText(str(error))
            else:
                self.status.setText(path)
                owner._on_open_result(str(result))

        def load():
            _ = lease
            return fetch(remote, path)

        run_in_background(load, on_done=ready, ssh=True)
