# -*- coding: utf-8 -*-
"""modules.process_manager —— ORCA 进程查看与终止模块（类 Linux top 动态定时刷新）。

功能（任务书 4.12.3）：
- 定时刷新（默认每 2 秒）列出本机所有正在运行的 ORCA 进程；
- 显示 PID、进程名、关联作业/命令行、线程数（Threads）、物理内存（MB）、CPU 时间；
- 支持一键终止选中进程或终止全部 ORCA 进程（全程 CREATE_NO_WINDOW 无黑框）。
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import tr

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "process_manager",
    "name": "ORCA 进程管理",
    "category": "runtime",
    "version": __version__,
    "right_panel_priority": 92,
}

_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class OrcaProcess:
    pid: int
    name: str
    threads: int
    memory_mb: float
    cpu_seconds: float
    command_line: str = ""
    declared_nprocs: int | None = None
    declared_maxcore_mb: int | None = None
    cpu_percent: float = 0.0
    disk_read_bytes: int = 0
    disk_write_bytes: int = 0
    disk_read_mb_s: float = 0.0
    disk_write_mb_s: float = 0.0


def _query_process_io_bytes(pid: int) -> tuple[int, int]:
    """零依赖读取单进程累计磁盘读写字节数（Windows GetProcessIoCounters）。"""
    if os.name != "nt" or pid <= 0:
        return 0, 0
    try:
        import ctypes
        from ctypes import Structure, WinDLL, byref, c_uint64
        from ctypes.wintypes import BOOL, DWORD, HANDLE

        class _IO_COUNTERS(Structure):
            _fields_ = [
                ("ReadOperationCount", c_uint64),
                ("WriteOperationCount", c_uint64),
                ("OtherOperationCount", c_uint64),
                ("ReadTransferCount", c_uint64),
                ("WriteTransferCount", c_uint64),
                ("OtherTransferCount", c_uint64),
            ]

        k32 = WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
        k32.OpenProcess.restype = HANDLE
        k32.GetProcessIoCounters.argtypes = [HANDLE, ctypes.POINTER(_IO_COUNTERS)]
        k32.GetProcessIoCounters.restype = BOOL
        k32.CloseHandle.argtypes = [HANDLE]
        k32.CloseHandle.restype = BOOL

        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return 0, 0
        try:
            ioc = _IO_COUNTERS()
            if k32.GetProcessIoCounters(h, byref(ioc)):
                return int(ioc.ReadTransferCount), int(ioc.WriteTransferCount)
            return 0, 0
        finally:
            k32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return 0, 0


def _parse_job_decl_from_cmdline(cmdline: str) -> tuple[int | None, int | None]:
    """尝试从命令行引用的 .inp 解析 ORCA 声明的 nprocs 与 %maxcore。"""
    import re
    m = re.search(r'([^\s"\']+\.inp)', cmdline or "", re.I)
    if not m:
        return None, None
    p = m.group(1)
    if not os.path.isfile(p):
        return None, None
    try:
        txt = open(p, encoding="utf-8", errors="replace").read(8192)
    except OSError:
        return None, None
    np_val = None
    m1 = re.search(r"%pal[\s\S]*?nprocs\s+(\d+)", txt, re.I)
    if m1:
        np_val = int(m1.group(1))
    else:
        m2 = re.search(r"^\s*![^\r\n]*\bPAL(\d+)\b", txt, re.I | re.M)
        if m2:
            np_val = int(m2.group(1))
    mc_val = None
    m3 = re.search(r"%maxcore\s+(\d+)", txt, re.I)
    if m3:
        mc_val = int(m3.group(1))
    return np_val, mc_val


def list_orca_processes() -> list[OrcaProcess]:
    """查询当前本机所有正在运行的 ORCA 进程（过滤掉 ORCA-View 自身）。"""
    if os.name == "nt":
        ps_cmd = (
            "Get-CimInstance Win32_Process | "
            "Where-Object { $_.Name -match '^orca' -and $_.Name -notmatch 'ORCA-View' } | "
            "Select-Object ProcessId, Name, ThreadCount, WorkingSetSize, KernelModeTime, UserModeTime, "
            "ReadTransferCount, WriteTransferCount, CommandLine | "
            "ConvertTo-Json -Compress"
        )
        try:
            cp = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True, text=True, timeout=5, creationflags=_NO_WIN,
            )
            raw = (cp.stdout or "").strip()
            if not raw:
                return []
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            out: list[OrcaProcess] = []
            for row in data:
                ws = float(row.get("WorkingSetSize") or 0)
                cpu_ticks = float(row.get("KernelModeTime") or 0) + float(row.get("UserModeTime") or 0)
                cmd = str(row.get("CommandLine") or "")
                decl_np, decl_mc = _parse_job_decl_from_cmdline(cmd)
                pid_val = int(row.get("ProcessId") or 0)
                r_bytes = int(row.get("ReadTransferCount") or 0)
                w_bytes = int(row.get("WriteTransferCount") or 0)
                if r_bytes == 0 and w_bytes == 0 and pid_val > 0:
                    r_bytes, w_bytes = _query_process_io_bytes(pid_val)
                out.append(OrcaProcess(
                    pid=pid_val,
                    name=str(row.get("Name") or ""),
                    threads=int(row.get("ThreadCount") or 1),
                    memory_mb=ws / (1024.0 * 1024.0),
                    cpu_seconds=cpu_ticks / 1e7,
                    command_line=cmd,
                    declared_nprocs=decl_np,
                    declared_maxcore_mb=decl_mc,
                    disk_read_bytes=r_bytes,
                    disk_write_bytes=w_bytes,
                ))
            return out
        except Exception:  # noqa: BLE001
            return []
    # POSIX 回退
    try:
        cp = subprocess.run(
            ["ps", "-eo", "pid,nlwp,rss,cputime,comm,args"],
            capture_output=True, text=True, timeout=5,
        )
        out = []
        for line in cp.stdout.splitlines()[1:]:
            parts = line.split(None, 5)
            if len(parts) >= 5 and parts[4].lower().startswith("orca") and "view" not in parts[4].lower():
                out.append(OrcaProcess(
                    pid=int(parts[0]),
                    name=parts[4],
                    threads=int(parts[1]),
                    memory_mb=float(parts[2]) / 1024.0,
                    cpu_seconds=0.0,
                    command_line=parts[5] if len(parts) > 5 else "",
                ))
        return out
    except Exception:  # noqa: BLE001
        return []


def kill_process(pid: int) -> tuple[bool, str]:
    """结束指定 PID 进程树（无黑框）。"""
    if pid <= 0:
        return False, "无效 PID"
    try:
        if os.name == "nt":
            cp = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True, text=True, timeout=5, creationflags=_NO_WIN,
            )
            return cp.returncode == 0, (cp.stdout or cp.stderr).strip()
        os.kill(pid, 9)
        return True, f"已终止 PID {pid}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _fmt_mb(mb: float) -> str:
    return f"{mb / 1024.0:.2f} GB" if mb >= 1024.0 else f"{mb:.1f} MB"


class _OrcaDiskIoChart(QWidget):
    """ORCA 专属磁盘使用量四线双轴实时曲线（左轴：读写速度 MB/s；右轴：累计读写量 MB）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(148)
        self.setMaximumHeight(168)
        self._t: list[float] = []
        self._r_rate: list[float] = []
        self._w_rate: list[float] = []
        self._r_tot: list[float] = []
        self._w_tot: list[float] = []

    def append_point(
        self,
        t_sec: float,
        read_mb_s: float,
        write_mb_s: float,
        read_total_mb: float,
        write_total_mb: float,
    ) -> None:
        self._t.append(float(t_sec))
        self._r_rate.append(float(read_mb_s))
        self._w_rate.append(float(write_mb_s))
        self._r_tot.append(float(read_total_mb))
        self._w_tot.append(float(write_total_mb))
        if len(self._t) > 180:
            del self._t[:-180]
            del self._r_rate[:-180]
            del self._w_rate[:-180]
            del self._r_tot[:-180]
            del self._w_tot[:-180]
        self.update()

    @staticmethod
    def _fmt_tot(v: float) -> str:
        return f"{v / 1024.0:.1f}G" if v >= 1024.0 else f"{v:.0f}"

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(T.SURFACE))

        left, right, top, bottom = 54.0, 56.0, 24.0, 22.0
        r = QRectF(
            left, top,
            max(40.0, self.width() - left - right),
            max(40.0, self.height() - top - bottom),
        )

        # 标题与轴单位说明
        title_f = QFont()
        title_f.setFamilies(T.FONT_FAMILIES)
        title_f.setPointSizeF(T.FONT_CAPTION)
        title_f.setBold(True)
        p.setFont(title_f)
        p.setPen(QColor(T.TEXT_2))
        p.drawText(
            QRectF(left, 3.0, r.width(), 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            tr("ORCA 磁盘使用量（左轴：读写速度 MB/s · 右轴：累计读写 MB）"),
        )

        if not self._t:
            p.setPen(QPen(QColor(T.LINE), 1.0))
            p.setBrush(QColor(T.SURFACE_SUNKEN))
            p.drawRoundedRect(r, 5, 5)
            p.setPen(QColor(T.TEXT_3))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, tr("等待 ORCA 进程磁盘 I/O 数据…"))
            p.end()
            return

        x0 = self._t[0]
        x1 = max(x0 + 1.0, self._t[-1])
        y1_max = max(1.0, max(max(self._r_rate), max(self._w_rate)) * 1.25 + 0.5)
        y2_max = max(1.0, max(max(self._r_tot), max(self._w_tot)) * 1.20 + 0.5)

        # 背景网格与四边细轴框
        p.setPen(QPen(QColor(T.BORDER_SUBTLE), 1.0))
        for k in range(4):
            fy = r.bottom() - (k / 3.0) * r.height()
            p.drawLine(QPointF(r.left(), fy), QPointF(r.right(), fy))
        p.setPen(QPen(QColor(T.LINE), 1.0))
        p.drawRect(r)

        def _map(xs: list[float], ys: list[float], ymax: float) -> list[QPointF]:
            dx = (x1 - x0) or 1.0
            return [
                QPointF(
                    r.left() + (xv - x0) / dx * r.width(),
                    r.bottom() - min(ymax, max(0.0, yv)) / ymax * r.height(),
                )
                for xv, yv in zip(xs, ys)
            ]

        series_specs = (
            (tr("读速 MB/s"), self._r_rate, y1_max, T.ACCENT, False),
            (tr("写速 MB/s"), self._w_rate, y1_max, T.DANGER, False),
            (tr("累计读 MB"), self._r_tot, y2_max, T.SUCCESS, True),
            (tr("累计写 MB"), self._w_tot, y2_max, T.WARNING, True),
        )
        p.save()
        p.setClipRect(r)
        for _lbl, ys, ymax, col, dashed in series_specs:
            pts = _map(self._t, ys, ymax)
            if len(pts) == 1:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(col))
                p.drawEllipse(pts[0], 2.5, 2.5)
                continue
            path = QPainterPath(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            pen = QPen(
                QColor(col), 1.8,
                Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin,
            )
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        p.restore()

        # 左右双 Y 轴刻度
        tick_f = QFont()
        tick_f.setFamilies(T.MONO_FAMILIES)
        tick_f.setPointSizeF(7.4)
        p.setFont(tick_f)
        p.setPen(QColor(T.TEXT_2))
        for k in range(4):
            frac = k / 3.0
            sy = r.bottom() - frac * r.height()
            v1 = frac * y1_max
            v2 = frac * y2_max
            p.drawText(
                QRectF(2.0, sy - 7.0, left - 8.0, 14.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{v1:.1f}" if y1_max < 10.0 else f"{v1:.0f}",
            )
            p.drawText(
                QRectF(r.right() + 6.0, sy - 7.0, right - 8.0, 14.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._fmt_tot(v2),
            )

        # 右上角紧凑四线图例
        leg_f = QFont()
        leg_f.setFamilies(T.FONT_FAMILIES)
        leg_f.setPointSizeF(7.6)
        p.setFont(leg_f)
        fm = QFontMetricsF(leg_f)
        cur_x = r.right()
        for lbl, _ys, _ym, col, dashed in reversed(series_specs):
            tw = fm.horizontalAdvance(lbl) + 22.0
            cur_x -= tw + 6.0
            cy = 12.0
            p.setPen(QPen(QColor(col), 2.0, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine))
            p.drawLine(QPointF(cur_x, cy), QPointF(cur_x + 12.0, cy))
            p.setPen(QColor(T.TEXT_2))
            p.drawText(
                QRectF(cur_x + 15.0, 3.0, tw - 14.0, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                lbl,
            )
        p.end()


class ProcessManagerDialog(QDialog):
    """类 top 动态刷新 ORCA 进程管理窗口。"""

    def __init__(self, parent=None, *, refresh_ms: int = 2000):
        super().__init__(parent)
        self.setWindowTitle("ORCA 进程监控与任务终止（动态刷新）")
        self.resize(1160, 560)
        self._procs: list[OrcaProcess] = []
        self._prev_cpu: dict[int, tuple[float, float]] = {}  # pid -> (ts, cpu_s)
        self._prev_io: dict[int, tuple[float, int, int]] = {}  # pid -> (ts, read_b, write_b)
        self._retired_read_bytes: int = 0
        self._retired_write_bytes: int = 0
        self._t0: float | None = None

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.lbl_stat = QLabel("正在扫描 ORCA 进程…")
        self.lbl_stat.setStyleSheet(f"font-weight: 600; color: {T.TEXT};")
        top.addWidget(self.lbl_stat, 1)

        btn_ref = QPushButton("立即刷新")
        btn_ref.clicked.connect(self.refresh)
        top.addWidget(btn_ref)

        btn_kill = QPushButton("终止选中进程")
        btn_kill.clicked.connect(self._kill_selected)
        top.addWidget(btn_kill)

        btn_kill_all = QPushButton("终止全部 ORCA")
        btn_kill_all.setStyleSheet(f"color: {T.DANGER};")
        btn_kill_all.clicked.connect(self._kill_all)
        top.addWidget(btn_kill_all)
        lay.addLayout(top)

        # ORCA 专属四线双轴磁盘 I/O 实时图（读速、写速、累计读、累计写）
        chart_frame = QFrame(self)
        chart_frame.setStyleSheet(
            f"QFrame {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        cf_lay = QVBoxLayout(chart_frame)
        cf_lay.setContentsMargins(8, 6, 8, 6)
        self.disk_chart = _OrcaDiskIoChart(chart_frame)
        cf_lay.addWidget(self.disk_chart)
        lay.addWidget(chart_frame)

        self.table = QTableWidget(0, 12)
        self.table.setHorizontalHeaderLabels([
            "PID", "进程名", "线程 / 分配核", "CPU %", "实际内存 (MB)",
            tr("读速 (MB/s)"), tr("写速 (MB/s)"),
            tr("累计读 (MB)"), tr("累计写 (MB)"),
            "分配 MaxCore", "CPU 累计 (s)", "命令行 / 作业",
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for col_idx, width in enumerate((64, 132, 86, 58, 86, 82, 82, 82, 82, 86, 78)):
            self.table.setColumnWidth(col_idx, width)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.table, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(max(500, int(refresh_ms)))
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def refresh(self):
        import time as _t
        now = _t.monotonic()
        if self._t0 is None:
            self._t0 = now
        self._procs = list_orca_processes()
        next_cpu: dict[int, tuple[float, float]] = {}
        next_io: dict[int, tuple[float, int, int]] = {}
        alive_pids: set[int] = set()
        _mb = 1024.0 * 1024.0
        for p in self._procs:
            alive_pids.add(p.pid)
            prev = self._prev_cpu.get(p.pid)
            if prev is not None and now > prev[0]:
                dt = now - prev[0]
                p.cpu_percent = max(0.0, (p.cpu_seconds - prev[1]) / dt * 100.0)
            next_cpu[p.pid] = (now, p.cpu_seconds)

            prev_io = self._prev_io.get(p.pid)
            if prev_io is not None:
                # 若 PID 复用导致新进程计数器小于旧值，先把旧累计量归档到历史累计
                if p.disk_read_bytes < prev_io[1] or p.disk_write_bytes < prev_io[2]:
                    self._retired_read_bytes += max(0, int(prev_io[1]))
                    self._retired_write_bytes += max(0, int(prev_io[2]))
                elif now > prev_io[0]:
                    dt_io = now - prev_io[0]
                    p.disk_read_mb_s = max(0, p.disk_read_bytes - prev_io[1]) / _mb / dt_io
                    p.disk_write_mb_s = max(0, p.disk_write_bytes - prev_io[2]) / _mb / dt_io
            next_io[p.pid] = (now, p.disk_read_bytes, p.disk_write_bytes)

        # 将已结束 ORCA 进程的最后累计读写量计入历史累计，保证累计曲线单调不回落
        for old_pid, (_old_ts, old_r, old_w) in self._prev_io.items():
            if old_pid not in alive_pids:
                self._retired_read_bytes += max(0, int(old_r))
                self._retired_write_bytes += max(0, int(old_w))

        self._prev_cpu = next_cpu
        self._prev_io = next_io

        total_mem = sum(p.memory_mb for p in self._procs)
        total_thr = sum(p.threads for p in self._procs)
        total_r = sum(p.disk_read_mb_s for p in self._procs)
        total_w = sum(p.disk_write_mb_s for p in self._procs)
        total_r_mb = (self._retired_read_bytes + sum(p.disk_read_bytes for p in self._procs)) / _mb
        total_w_mb = (self._retired_write_bytes + sum(p.disk_write_bytes for p in self._procs)) / _mb

        self.disk_chart.append_point(now - self._t0, total_r, total_w, total_r_mb, total_w_mb)

        self.lbl_stat.setText(
            tr(
                "ORCA 进程：{n} 个 · 总线程：{thr} · 总内存：{mem:.1f} MB · "
                "读速：{r:.2f} / 写速：{w:.2f} MB/s · 累计读：{rt} / 累计写：{wt}"
            ).format(
                n=len(self._procs), thr=total_thr, mem=total_mem,
                r=total_r, w=total_w, rt=_fmt_mb(total_r_mb), wt=_fmt_mb(total_w_mb),
            )
        )
        self.table.setRowCount(len(self._procs))
        for r, proc in enumerate(self._procs):
            thr_txt = (
                f"{proc.threads} / {proc.declared_nprocs}核"
                if proc.declared_nprocs else str(proc.threads)
            )
            mc_txt = f"{proc.declared_maxcore_mb} MB" if proc.declared_maxcore_mb else "—"
            read_tot = proc.disk_read_bytes / _mb
            write_tot = proc.disk_write_bytes / _mb
            vals = [
                str(proc.pid), proc.name, thr_txt, f"{proc.cpu_percent:.0f}%",
                f"{proc.memory_mb:.1f}",
                f"{proc.disk_read_mb_s:.2f}",
                f"{proc.disk_write_mb_s:.2f}",
                f"{read_tot:.1f}",
                f"{write_tot:.1f}",
                mc_txt, f"{proc.cpu_seconds:.1f}", proc.command_line,
            ]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if c < 11:
                    it.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r, c, it)

    def _kill_selected(self):
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        if not rows:
            return
        for r in rows:
            if 0 <= r < len(self._procs):
                kill_process(self._procs[r].pid)
        self.refresh()

    def _kill_all(self):
        if not self._procs:
            return
        ans = QMessageBox.question(
            self, "确认终止", f"确定强制终止全部 {len(self._procs)} 个 ORCA 进程？",
        )
        if ans != QMessageBox.Yes:
            return
        for proc in self._procs:
            kill_process(proc.pid)
        self.refresh()

    def closeEvent(self, e):
        self._timer.stop()
        super().closeEvent(e)


def open_dialog(parent=None) -> ProcessManagerDialog:
    dlg = ProcessManagerDialog(parent=parent)
    dlg.show()
    return dlg
