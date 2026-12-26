"""One conversion / recovery dialog; no automatic uploads or job submission."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import posixpath

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QLineEdit, QCheckBox, QComboBox, QFileDialog,
                               QMessageBox, QPlainTextEdit, QApplication, QLabel)
from shiboken6 import isValid

from core import settings, wave, ui_tokens as T
from core.i18n import tr, attach_retranslator
from core.tasks import run_in_background
from .wave_tools import ToolForm, button, choose, line, note, scroll_body, ask_name
from .ssh_profile import RemoteFileDialog


def confirm_text(req):
    t = req.tool
    c = req.cluster
    size = f"{req.size / 1048576:.2f} MiB" if req.size else "—"
    location = t.site or c.profile.host
    method = tr("登录节点") if t.direct else f"{c.kind} {t.queue or c.queue}"
    action = tr("远程文件") if req.remote else tr("上传本地文件")
    return "\n".join([f"{action} · {Path(req.source).name} · {size}", f"{location} · {t.workdir or c.workdir}",
                      f"{t.path} · {method}", tr("使用集群资源可能产生费用，确认继续？")])


class WaveDialog(QDialog):
    def __init__(self, parent, req, error=None, *, fixed_site=None):
        super().__init__(parent)
        self.req, self.failure = replace(req), error
        self.fixed_site = fixed_site
        if self.req.source and not req.remote and not self.req.size:
            try:
                self.req.size = Path(req.source).stat().st_size
                self.req.version = wave.calc_version(req.source)
            except OSError:
                pass
        self.setWindowTitle(tr("波函数转换"))
        outer, content = scroll_body(self)
        self.source = QLineEdit(req.source)
        self.source.setPlaceholderText(tr("选择波函数文件"))
        self.pick = button("…", self.local_file)
        self.pick.setToolTip(tr("选择波函数文件"))
        self.remote = button(tr("浏览超算"), self.remote_file)
        content.addWidget(line(self.source, self.pick, self.remote))
        self.info = note()
        content.addWidget(self.info)
        self.failure_note = note()
        self.failure_note.setStyleSheet(f"color:{T.DANGER};")
        content.addWidget(self.failure_note)
        self.profiles = QComboBox()
        self.profiles.addItem(tr("跟随 ORCA 安装目录"), None)
        for t in (wave.for_site(fixed_site) if fixed_site else wave.tools()):
            self.profiles.addItem(f"{t.name} · {t.mode.upper()} {t.version}", t)
        self.form = ToolForm(self, cluster=fixed_site)
        initial = req.tool or wave.default_local()
        if req.remote:
            initial = replace(initial, mode="ssh")
        for i in range(1, self.profiles.count()):
            if self.profiles.itemData(i).name == initial.name:
                self.profiles.setCurrentIndex(i)
        self.form.load(initial)
        self.profile_site = initial.site
        self.profiles.activated.connect(self._profile)
        content.addWidget(self.profiles)
        self.remember = QCheckBox(tr("记住此工具"))
        self.remember.toggled.connect(self._sync)
        self.upload = QCheckBox(tr("上传本地文件"))
        self.remember.setToolTip(tr("保存到波函数转换工具并设为默认，不改变计算程序。"))
        self.upload.setChecked(req.confirmed and not req.remote and initial.mode == "ssh")
        self.source.textEdited.connect(self._source_edited)
        self.form.mode.currentIndexChanged.connect(self._sync)
        self.form.site.currentIndexChanged.connect(self._site_changed)
        self.form.mode.setEnabled(not bool(fixed_site))
        content.addWidget(self.form)
        content.addWidget(self.upload)
        self.format = QComboBox()
        for label, key in [("Molden (.molden.input)", "molden"), ("Molden (-emolden)", "emolden"), ("Molekel (.mkl)", "mkl")]:
            self.format.addItem(label, key)
        choose(self.format, req.fmt)
        self.open_result = QCheckBox(tr("转换后打开"))
        self.open_result.setChecked(req.open_result)
        self.save = QCheckBox(tr("另存文件"))
        self.save.setChecked(bool(req.save))
        content.addWidget(line(self.format, self.open_result))
        content.addWidget(line(self.remember, self.save))
        self.format.currentIndexChanged.connect(self._sync)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(120)
        self.details.hide()
        self.expand = QCheckBox(tr("诊断详情"))
        self.expand.toggled.connect(self.details.setVisible)
        self.copy = button(tr("复制"), lambda: QApplication.clipboard().setText(self.details.toPlainText()))
        content.addWidget(line(self.expand, self.copy))
        content.addWidget(self.details)
        self.separate = button(tr("单独打开"), self._separate)
        self.export = button(tr("保存转换结果"), self._export)
        self.cube = button(tr("生成 Cube"), lambda: self.done(3))
        self.cancel_job = button(tr("取消远程作业"), self._cancel_job)
        self.separate.setVisible(bool(error and error.category in ("mismatch", "insufficient")))
        self.export.setVisible(bool(error and error.path and error.category == "unsupported"))
        self.cube.setVisible(bool(error and error.category == "unsupported"))
        self.cancel_job.setVisible(bool(error and error.job and error.job != "DIRECT" and req.cluster
                                        and req.cluster.kind in ("Slurm", "PBS", "LSF") and error.category in ("waiting", "ssh", "timeout")))
        content.addWidget(line(self.separate, self.export, self.cube, self.cancel_job))
        self.go = button("", self.submit)
        self.go.setDefault(True)
        self.go.setProperty("primary", True)
        self.load_orbitals = button(tr("载入轨道"),self._recover_orbitals)
        self.load_orbitals.setVisible(bool(error and req.source.lower().endswith(".gbw")))
        self.load_orbitals.setToolTip(tr("选择其他 GBW 或已有的 Molden 文件"))
        self.open_molden = button(tr("打开已有 Molden"),self.existing_file)
        self.open_molden.setVisible(self.load_orbitals.isHidden())
        outer.addWidget(line(self.open_molden, self.load_orbitals,
                             button(tr("取消"), self.reject), self.go))
        self._sync()
        attach_retranslator(self)

    def on_language_changed(self):
        self.form.sync()
        self._sync()

    def _profile(self, index):
        tool = self.profiles.currentData() or wave.default_local()
        self.profile_site = tool.site
        if self.fixed_site and tool.mode != "ssh":
            tool = wave.Tool(mode="ssh")
        self.form.load(tool)
        self._sync()

    def _source_edited(self):
        self.req.size = 0
        self.req.version = ""
        self._sync()

    def _site_changed(self):
        if self.req.remote:
            self.source.clear()
            self.req.size = 0
            self.req.version = ""

    def _sync(self):
        ssh = self.form.mode.currentData() == "ssh"
        self.form.form.setRowVisible(self.form.name, self.remember.isChecked())
        self.source.setReadOnly(self.req.remote)
        self.upload.setVisible(ssh and not self.req.remote)
        self.remote.setVisible(ssh)
        self.pick.setVisible(not self.fixed_site)
        self.form.existing = self.req.remote and self.source.text().lower().endswith(wave.MOLDEN)
        self.form.sync()
        self.format.setEnabled(not self.form.existing)
        self.remember.setEnabled(not self.form.existing)
        self.open_result.setEnabled(self.format.currentData() != "mkl")
        v = self.req.version or tr("未知")
        msg = tr("计算版本 {ver} · 来自同名输出", ver=v) if self.req.version else tr("计算版本未知")
        if self.req.size:
            msg += f"   ·   {self.req.size / 1048576:.2f} MiB"
        self.info.setText(msg)
        err = self.failure
        self.failure_note.setVisible(bool(err))
        self.expand.setVisible(bool(err))
        self.copy.setVisible(bool(err))
        if err:
            self.failure_note.setText(wave.message(err.category))
            tool = self.req.tool or wave.Tool()
            origin = tr("自动识别") if tool.verified else (tr("手动标注") if tool.version else tr("未知"))
            self.details.setPlainText("\n".join([f"{wave.stage_text(err.stage)} · {err.category}",
                f"{err.mode} · orca_2mkl · {tool.version if tool.version.replace('.', '').isdigit() else '—'} ({origin})",
                f"{err.seconds:.1f} s · {tr('退出码')} {err.code if err.code is not None else '—'}",
                f"Job {err.job}" if err.job else "", err.detail[:350]]).strip())
        if self.form.existing:
            go = tr("下载并打开")
        elif err and err.retry and err.category in ("waiting", "receipt", "ssh", "timeout"):
            go = tr("重新连接")
        else:
            go = tr("开始转换")
        self.go.setText(go)

    def local_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("选择波函数文件"), "", "ORCA (*.gbw *.qro *.uno *.uco)")
        if path:
            self.req.remote = False
            self.source.setText(path)
            self.req.version = wave.calc_version(path)
            self.req.size = Path(path).stat().st_size if Path(path).is_file() else 0
            self.upload.setChecked(False)
            self._sync()

    def remote_file(self):
        try:
            cluster = self.fixed_site or wave.site_config(self.form.site.currentData())
            cluster.profile.validate()
        except Exception:
            self.form.feedback.setText(wave.message("auth"))
            return
        folder = posixpath.dirname(self.source.text()) if self.req.remote else ""
        dlg = RemoteFileDialog(cluster.profile, folder, self, waves=True)
        if dlg.exec() == QDialog.Accepted:
            self.req.remote = True
            self.req.version = ""
            self.req.size = dlg.selected_size
            self.source.setText(dlg.selected)
            self.format.setCurrentIndex(0)
            self._sync()

    def _recover_orbitals(self):
        path,_ = QFileDialog.getOpenFileName(self,tr("载入轨道"),"",
            tr("轨道与波函数 (*.molden *.molden.input *.gbw);;所有文件 (*)"))
        if not path:
            return
        if not path.lower().endswith(".gbw"):
            self.req = wave.Request(path,existing=True)
            self.accept()
            return
        self.req.remote=False
        self.req.confirmed=False
        self.req.source=path
        self.upload.setChecked(False)
        self.source.setText(path)
        self.req.version=wave.calc_version(path)
        self.req.size=Path(path).stat().st_size if Path(path).is_file() else 0
        self._sync()

    def existing_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("打开已有 Molden"), "", "Molden (*.molden *.molden.input *.emolden)")
        if path:
            self.req = wave.Request(path, existing=True)
            self.accept()

    def _separate(self):
        self.req = wave.Request(self.failure.path, existing=True)
        self.done(2)

    def _export(self):
        from display.save_guard import pick_output
        path, guard = pick_output(self, tr("保存转换结果"), "orbitals.molden.input",
                                  suffixes=(".molden.input", ".molden", ".emolden"))
        if path:
            self.req = wave.Request(self.failure.path, existing=True, save=path, open_result=False, save_target=guard)
            self.done(4)

    def _cancel_job(self):
        from core.wave_remote import cancel_job
        question = tr("核对并取消远程作业 {job}？", job=self.failure.job)
        if QMessageBox.question(self, tr("取消远程作业"), question, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.cancel_job.setEnabled(False)
        def done(_, err):
            if isValid(self):
                self.form.feedback.setText(wave.message("receipt") if err else tr("已请求取消，请核对队列。"))
        run_in_background(cancel_job, (self.req, self.failure.job, Path(settings.cache_dir("wave"))), on_done=done, ssh=True)

    def submit(self):
        source = self.source.text().strip()
        tool = self.form.value()
        if self.fixed_site:
            tool = replace(tool, site=self.profile_site)
        remote = self.req.remote
        if not source or remote and tool.mode != "ssh" or not remote and not Path(source).is_file():
            self.form.feedback.setText(wave.message("source"))
            return
        fmt = self.format.currentData()
        existing = self.form.existing
        req = wave.Request(source, tool, fmt, remote=remote, existing=existing, size=self.req.size,
                           open_result=self.open_result.isChecked() and fmt != "mkl")
        if tool.mode == "ssh":
            try:
                req.cluster = self.fixed_site or wave.site_config(tool.site)
                req.cluster.profile.validate()
            except Exception:
                self.form.feedback.setText(wave.message("auth"))
                return
            if not remote:
                if not self.upload.isChecked():
                    self.form.feedback.setText(wave.message("consent"))
                    return
                req.size = Path(source).stat().st_size
            if not existing:
                msg = QMessageBox(QMessageBox.Question, tr("波函数转换"), confirm_text(req), QMessageBox.Yes | QMessageBox.No, self)
                msg.setTextFormat(Qt.PlainText)
                msg.setDefaultButton(QMessageBox.No)
                if msg.exec() != QMessageBox.Yes:
                    return
            req.confirmed = True
        if self.save.isChecked() or not req.open_result:
            from display.save_guard import pick_output
            suffixes = (".molden.input", ".molden", ".emolden") if fmt == "molden" else (wave.FORMATS[fmt],)
            target, guard = pick_output(self, tr("另存文件"), Path(source).stem + wave.FORMATS[fmt],
                                        suffixes=suffixes)
            if not target:
                return
            req.save = target
            req.save_target = guard
        if self.remember.isChecked() and not existing:
            records = wave.tools()
            current = self.profiles.currentData()
            others = [r for r in records if r != current]
            if not ask_name(self, tool, [r.name for r in others]):
                return
            if not settings.update(dict(wave_tools=[r.payload() for r in [*others, tool]], wave_default=tool.name)):
                self.form.feedback.setText(wave.message("storage"))
                return
        self.req = req
        self.accept()
