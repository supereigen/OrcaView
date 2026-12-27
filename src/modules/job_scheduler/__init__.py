# -*- coding: utf-8 -*-
"""modules.job_scheduler —— 多任务动态智能调度模块（与输入构建器「任务队列」共享同一引擎）。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QTabWidget, QWidget,
)

from core import settings, ui_tokens as T
from core.i18n import tr
from core.orca_scheduler import (
    DynamicJobScheduler,
    ScheduledJob,
    apply_resource_override,
    find_orca_exe,
    get_shared_scheduler,
    parse_inp_resources,
    set_shared_scheduler_interval,
    set_shared_scheduler_running,
)
import file_output

__version__ = "0.2.0"

MODULE_INFO = {
    "id": "job_scheduler",
    "name": "任务队列与动态调度",
    "category": "runtime",
    "version": __version__,
    "right_panel_priority": 94,
}


def _write_inp(path: Path, text: str) -> object:
    return file_output.export_inp(path, text, overwrite=False)


class JobSchedulerDialog(QDialog):
    """动态智能调度管理窗口（与输入生成器第 5 标签页「任务队列」共享同一后台队列）。"""

    def __init__(self, parent=None, *, shared: bool = True, ssh_panel=None):
        super().__init__(parent)
        self.setWindowTitle(tr("任务队列与动态调度"))
        self.resize(840, 480)
        self._shared = bool(shared)
        self.engine = (
            get_shared_scheduler(inp_writer=_write_inp)
            if self._shared
            else DynamicJobScheduler(inp_writer=_write_inp)
        )

        lay = QVBoxLayout(self)
        if ssh_panel is not None:
            tabs = QTabWidget()
            lay.addWidget(tabs)
            local = QWidget()
            tabs.addTab(local, tr("本机"))
            tabs.addTab(ssh_panel, tr("超算集群 · SSH"))
            lay = QVBoxLayout(local)

        # 全局资源上限行
        r1 = QHBoxLayout()
        r1.addWidget(QLabel(tr("全局总核数上限")))
        self.spin_max_cores = QSpinBox()
        self.spin_max_cores.setRange(1, 512)
        self.spin_max_cores.setValue(self.engine.max_cores)
        self.spin_max_cores.valueChanged.connect(lambda v: (setattr(self.engine, "max_cores", v), self._refresh_table()))
        r1.addWidget(self.spin_max_cores)

        r1.addWidget(QLabel(tr("全局总内存上限")))
        self.spin_max_mem = QSpinBox()
        self.spin_max_mem.setRange(512, 2_000_000)
        self.spin_max_mem.setSingleStep(1024)
        self.spin_max_mem.setSuffix(" MB")
        self.spin_max_mem.setValue(self.engine.max_memory_mb)
        self.spin_max_mem.valueChanged.connect(lambda v: (setattr(self.engine, "max_memory_mb", v), self._refresh_table()))
        r1.addWidget(self.spin_max_mem)

        r1.addStretch(1)
        lay.addLayout(r1)
        r1=QHBoxLayout()
        r1.addWidget(QLabel(tr("刷新周期")))
        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(1, 60)
        self.spin_interval.setSuffix(" s")
        self.spin_interval.setValue(self.engine.poll_interval_sec)
        self.spin_interval.valueChanged.connect(self._on_interval_changed)
        r1.addWidget(self.spin_interval)
        r1.addStretch(1)
        lay.addLayout(r1)

        # 单任务覆写行
        r2 = QHBoxLayout()
        self.cb_override = QCheckBox(tr("覆盖新作业的资源设置"))
        self.cb_override.setToolTip(tr("不勾选时自动解析并沿用每个输入文件自带的核数与内存设置"))
        self.cb_override.setChecked(False)
        r2.addWidget(self.cb_override)
        self.spin_job_cores = QSpinBox()
        self.spin_job_cores.setRange(1, 256)
        self.spin_job_cores.setValue(4)
        self.spin_job_cores.setEnabled(False)
        r2.addWidget(QLabel(tr("核数")))
        r2.addWidget(self.spin_job_cores)
        self.spin_job_mem = QSpinBox()
        self.spin_job_mem.setRange(256, 512_000)
        self.spin_job_mem.setSingleStep(512)
        self.spin_job_mem.setSuffix(" MB")
        self.spin_job_mem.setValue(1500)
        self.spin_job_mem.setEnabled(False)
        r2.addWidget(QLabel(tr("单核内存")))
        r2.addWidget(self.spin_job_mem)
        self.cb_override.toggled.connect(lambda on: (
            self.spin_job_cores.setEnabled(on),
            self.spin_job_mem.setEnabled(on),
        ))
        r2.addStretch(1)
        lay.addLayout(r2)

        # 操作按钮行
        r3 = QHBoxLayout()
        b_add = QPushButton(tr("批量添加输入文件…"))
        b_add.clicked.connect(self._add_files)
        r3.addWidget(b_add)
        self.btn_start = QPushButton(tr("暂停调度") if self.engine.is_running else tr("启动动态调度"))
        self.btn_start.clicked.connect(self._toggle_run)
        r3.addWidget(self.btn_start)
        b_up = QPushButton(tr("上移"))
        b_up.clicked.connect(lambda: self._move_sel(-1))
        r3.addWidget(b_up)
        b_dn = QPushButton(tr("下移"))
        b_dn.clicked.connect(lambda: self._move_sel(1))
        r3.addWidget(b_dn)
        b_stop = QPushButton(tr("终止选中"))
        b_stop.clicked.connect(self._cancel_sel)
        r3.addWidget(b_stop)
        b_rm = QPushButton(tr("移除"))
        b_rm.clicked.connect(self._remove_sel)
        r3.addWidget(b_rm)
        self.cb_ext = QCheckBox(tr("计入外部计算进程"))
        self.cb_ext.setChecked(self.engine.count_external)
        self.cb_ext.toggled.connect(lambda on: setattr(self.engine, "count_external", bool(on)))
        resource_row=QHBoxLayout()
        resource_row.addWidget(self.cb_ext)
        self.lbl_res = QLabel(tr("已用：0 核 / 0 MB"))
        self.lbl_res.setStyleSheet(f"font-weight: 600; color: {T.ACCENT_HOVER};")
        r3.addStretch(1)
        resource_row.addStretch(1)
        self.lbl_res.setWordWrap(True)
        resource_row.addWidget(self.lbl_res)
        lay.addLayout(r3)
        lay.addLayout(resource_row)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            tr("输入文件"), tr("核数"), tr("单核内存 (MB)"), tr("总内存 (MB)"), tr("状态")
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.table, 1)

        if not self._shared:
            self._pulse = QTimer(self)
            self._pulse.timeout.connect(self.engine.request_tick)
            self._pulse.start(1000 * self.engine.poll_interval_sec)
        self.engine.add_listener(self._refresh_table)
        self._refresh_table()
        from core.i18n import attach_retranslator

        attach_retranslator(self)

    def on_language_changed(self):
        self.table.setHorizontalHeaderLabels(
            [tr("输入文件"), tr("核数"), tr("单核内存 (MB)"), tr("总内存 (MB)"), tr("状态")]
        )
        self._refresh_table()

    def _on_interval_changed(self, val: int) -> None:
        if self._shared:
            set_shared_scheduler_interval(val)
        else:
            self.engine.poll_interval_sec = int(val)
            if hasattr(self, "_pulse"):
                self._pulse.setInterval(int(val)*1000)

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("选择要排队运行的输入文件"), "", tr("ORCA 输入 (*.inp);;所有文件 (*)")
        )
        from display.save_guard import confirm
        for p in paths:
            override = self.cb_override.isChecked()
            approval = confirm(self, p, save=False, run=not override)
            if approval is None:
                continue
            try:
                self.engine.add_job(
                    p, overwrite=approval, override=override,
                    nprocs=self.spin_job_cores.value(), maxcore_mb=self.spin_job_mem.value(),
                )
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("无法启动计算"), str(exc))
        self._refresh_table()

    def _toggle_run(self):
        if not self.engine.is_running:
            from display.save_guard import review_job
            from core.file_guard import revision
            try:
                for job in list(self.engine.jobs):
                    if job.status == "queued" and not review_job(self, self.engine, job, revision(job.inp_path)):
                        return
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("无法启动计算"), str(exc))
                return
            if not find_orca_exe():
                exe, _ = QFileDialog.getOpenFileName(
                    self, tr("指定 ORCA 可执行文件"), "", "ORCA (orca.exe orca);;All Files (*)"
                )
                if not exe:
                    return
                settings.set("orca_exe", exe)
            if self._shared:
                set_shared_scheduler_running(True)
            else:
                self.engine.is_running = True
                self.engine.count_external = self.cb_ext.isChecked()
                self.engine.request_tick()
        else:
            if self._shared:
                set_shared_scheduler_running(False)
            else:
                self.engine.is_running = False
        self._refresh_table()

    def _move_sel(self, delta: int):
        row = self.table.currentRow()
        if row < 0:
            return
        new_row = self.engine.move_job(row, delta)
        self._refresh_table()
        if 0 <= new_row < self.table.rowCount():
            self.table.selectRow(new_row)

    def _confirm(self, title: str, text: str) -> bool:
        ans = QMessageBox.question(
            self, title, text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return ans == QMessageBox.StandardButton.Yes

    def _cancel_sel(self):
        row = self.table.currentRow()
        if row < 0:
            return
        if not self._confirm(tr("取消作业"), tr("确定取消所选作业吗？正在运行的计算将被强制终止。")):
            return
        if self.engine.cancel_job(row):
            self._refresh_table()

    def _remove_sel(self):
        row = self.table.currentRow()
        if row < 0:
            return
        if not self._confirm(tr("移除作业"), tr("确定从队列中移除所选作业吗？")):
            return
        if self.engine.remove_job(row):
            self._refresh_table()

    def _refresh_table(self):
        self.btn_start.setText(tr("暂停调度") if self.engine.is_running else tr("启动动态调度"))
        used_c, used_m = self.engine.used_resources()
        self.lbl_res.setText(
            tr("占用：{uc}/{mc} 核 · {um}/{mm} MB").format(
                uc=used_c, mc=self.engine.max_cores,
                um=used_m, mm=self.engine.max_memory_mb,
            )
        )
        self.table.setRowCount(len(self.engine.jobs))
        for i, job in enumerate(self.engine.jobs):
            vals = [
                job.inp_path.name, str(job.nprocs), str(job.maxcore_mb),
                str(job.total_mem_mb), self.engine.status_text(job),
            ]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setToolTip(job.resource_basis if c in (1,2,3) and job.resource_basis else (str(job.inp_path) if c != 4 else txt))
                it.setTextAlignment(Qt.AlignCenter if c > 0 else Qt.AlignLeft | Qt.AlignVCenter)
                self.table.setItem(i, c, it)

    def closeEvent(self, e):
        self.engine.remove_listener(self._refresh_table)
        super().closeEvent(e)


def open_dialog(parent=None, *, ssh_panel=None) -> JobSchedulerDialog:
    dlg = JobSchedulerDialog(parent=parent, ssh_panel=ssh_panel)
    dlg.show()
    return dlg


__all__ = [
    "DynamicJobScheduler",
    "JobSchedulerDialog",
    "MODULE_INFO",
    "ScheduledJob",
    "apply_resource_override",
    "find_orca_exe",
    "open_dialog",
    "parse_inp_resources",
]
