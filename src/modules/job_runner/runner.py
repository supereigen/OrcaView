# -*- coding: utf-8 -*-
"""job_runner.runner —— 启动 ORCA（无黑框）、orca_2mkl 与 Windows 进程树/暂存遥测（无 Qt，可单测）。

遥测要点（与 6.2-astra 协同设计，零第三方依赖）：
- Win32 CreateToolhelp32Snapshot 递归追踪 ORCA 根进程与全部 MPI 子进程树（含同会话 MPI rank 兜底）；
- 以 (pid, create_time) 复合键防 PID 复用误算；
- 严格声明 64 位 HANDLE 指针宽度并始终 CloseHandle，防止句柄泄漏；
- 读取 PROCESS_MEMORY_COUNTERS_EX.PrivateUsage（非重复计共享页的真实独占内存）+ WorkingSetSize；
- 进程树 CPU% = 100 * sum(Δkernel + Δuser) / Δmonotonic（按单核 100% 计，并换算为整机占比）；
- 目录暂存（scratch）按 3s 低频节流扫描，跳过重解析点并容忍计算中途临时文件瞬时删除。
"""
from __future__ import annotations

import glob
import os
import subprocess
import time
from pathlib import Path

from core import settings
from core.i18n import tr

CREATE_NO_WINDOW = 0x08000000

_SCRATCH_EXTS = {
    ".tmp", ".gbw", ".hess", ".densities", ".densitiesinfo",
    ".cis", ".scfp", ".scfr", ".opt", ".trj", ".xyz", ".engrad",
    ".prop", ".out", ".ges", ".qro", ".uno", ".unso", ".loc",
    ".mp2nat", ".nat", ".bas", ".int", ".grd", ".nto", ".molden",
}


def detect_orca_dir() -> str:
    """智能探测 ORCA 安装目录：设置 → 环境变量 → PATH/Shell RC → 本机多版本目录（支持 Linux/WSL/Windows）。"""
    from core import orca_discovery
    return orca_discovery.detect_best_orca_dir(prefer_local=True)


def orca_exe(orca_dir: str | None = None) -> str:
    if orca_dir is None:
        from core.orca_scheduler import find_orca_exe
        return find_orca_exe() or ""
    d = orca_dir or detect_orca_dir()
    if not d:
        return ""
    # Windows 发行名 orca.exe；Linux/macOS 为无扩展名的 orca（同一套 ORCA 二进制布局）
    for name in ("orca.exe", "orca"):
        exe = os.path.join(d, name)
        if os.path.isfile(exe):
            return exe
    return ""


def orca_2mkl_exe(orca_dir: str | None = None) -> str:
    d = orca_dir or detect_orca_dir()
    if not d:
        return ""
    for name in ("orca_2mkl.exe", "orca_2mkl"):
        exe = os.path.join(d, name)
        if os.path.isfile(exe):
            return exe
    return ""


def out_path_for(inp_path: str | Path) -> str:
    """.inp → 对应的 .out 路径（ORCA 用输入基名 + .out）。"""
    return str(Path(inp_path).with_suffix(".out"))


def launch(inp_path: str | Path, orca_dir: str | None = None, *, ticket=None):
    """无黑框启动 ORCA（返回 Popen），将 stdout/stderr 重定向到同名 .out 文件。"""
    exe = None
    if ticket and ticket.program and orca_dir is None:
        from core.orca_scheduler import discovery_key
        config,resolved=ticket.program
        if config==discovery_key() and resolved and os.path.isfile(resolved):
            exe=resolved
    if not exe:
        exe=orca_exe(orca_dir)
    if not exe:
        raise FileNotFoundError(
            tr("未检测到 ORCA 可执行程序，请在设置中指定 ORCA 安装目录或配置环境变量 ORCA_PATH")
        )
    inp = Path(inp_path).resolve()
    if not inp.is_file():
        raise FileNotFoundError(tr("输入文件不存在：{inp}", inp=inp))
    from core.esd_input import prepare
    from core.textio import read_text
    prepare(read_text(inp)[0], inp)
    out_file = inp.with_suffix(".out")
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    if inp.with_suffix(".gbw").exists():
        raise FileExistsError(tr("同名 .gbw 已存在。请使用新的输入文件名。"))
    try:
        fout = out_file.open("xb")
    except FileExistsError as exc:
        raise FileExistsError(tr("同名 .out 已存在。请监控该输出或另存为新的输入文件名。")) from exc
    try:
        with fout:
            if ticket:
                ticket.before_spawn()
                ticket.mark("spawn_begin")
            proc = subprocess.Popen(
                [exe, inp.name],
                cwd=str(inp.parent),
                stdout=fout,
                stderr=subprocess.STDOUT,
                **kwargs,
            )
    except Exception:
        out_file.unlink(missing_ok=True)
        raise
    from core.job_files import launched
    launched(inp,proc)
    if ticket:
        ticket.started=True
        ticket.mark("spawned")
    if os.name=="nt":
        try:
            proc._orca_job_handle=_win32_create_and_assign_job(proc)
        except (OSError,ValueError,RuntimeError):
            # Job-object assignment is optional once Popen succeeded.
            proc._orca_job_handle=None
    return proc


def terminate_process_tree(pid: int) -> None:
    """稳健终止 ORCA 根进程及全部 MPI 子进程（无黑框）。"""
    if not pid or pid <= 0:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(int(pid))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=8,
            )
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            os.kill(int(pid), 15)
        except OSError:
            pass


def list_orca_processes() -> list[tuple[int, str]]:
    """列出运行中的 ORCA 进程 (pid, 进程名)。

    Windows 走 ``tasklist``；Linux/macOS 扫 ``/proc``，以 ``comm`` 匹配 ``orca`` 与 ``orca_*``
    并行内核（``_is_orca_binary`` 已排除含 view 的本程序自身）。
    """
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq orca.exe", "/FO", "CSV", "/NH"],
                capture_output=True, text=True,
                creationflags=CREATE_NO_WINDOW, timeout=10, check=False,
            )
        except Exception:  # noqa: BLE001
            return []
        rows: list[tuple[int, str]] = []
        for line in out.stdout.splitlines():
            parts = [p.strip().strip('"') for p in line.split(",")]
            if len(parts) < 2 or not _is_orca_binary(parts[0]):
                continue
            try:
                rows.append((int(parts[1]), parts[0]))
            except ValueError:
                continue
        return rows

    from core import procfs

    if not procfs.available():
        return []
    rows = []
    for pid in procfs.list_pids():
        st = procfs.pid_stat(pid)
        if st is None or not _is_orca_binary(st["comm"]):
            continue
        rows.append((pid, st["comm"]))
    return rows


def kill_orca_processes() -> int:
    """终止全部 ORCA 进程，返回已发送终止信号的进程数（0 表示本来就没有）。"""
    targets = list_orca_processes()
    if not targets:
        return 0
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/IM", "orca.exe"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW, timeout=10, check=False,
            )
        except Exception:  # noqa: BLE001
            return 0
        return len(targets)
    killed = 0
    for pid, _name in targets:
        try:
            os.kill(int(pid), 15)      # SIGTERM：让 ORCA 有机会清理暂存文件
            killed += 1
        except OSError:
            continue
    return killed


def run_orca_2mkl(inp_path: str | Path, orca_dir: str | None = None,
                  molden_mode: str = "molden", *, detailed=False):
    """Automatic conversions never submit, upload or overwrite an existing result."""
    from core import wave
    from core.wave_conversion import convert, _copy
    if not molden_mode:
        return None
    source = Path(inp_path).with_suffix(".gbw")
    req = wave.Request(str(source), wave.Tool(path=orca_dir) if orca_dir else None)
    result = convert(req)
    if result.ok:
        target = source.with_suffix(".molden" if molden_mode == "molden" else ".molden.input")
        if not target.exists():
            try:
                _copy(Path(result.path), target, lambda *_: None)
                result.path = str(target)
            except OSError:
                pass  # Read-only source directories keep the verified cache copy.
    return (req, result) if detailed else (result.path if result.ok else None)


def scan_scratch_usage(job_dir: str | Path, job_stem: str = "") -> tuple[float, int]:
    """扫描作业目录中与当前计算相关的暂存/输出文件占用（MB, 文件数）。

    跳过符号链接/重解析点，容忍 ORCA 计算期间动态删改 .tmp 文件。
    """
    if not job_dir or not os.path.isdir(job_dir):
        return 0.0, 0
    stem_low = job_stem.lower()
    total_bytes = 0
    file_count = 0
    try:
        with os.scandir(job_dir) as it:
            for entry in it:
                try:
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    name_low = entry.name.lower()
                    ext = os.path.splitext(name_low)[1]
                    if stem_low:
                        matched = name_low.startswith(stem_low) or ext in (".tmp",)
                    else:
                        matched = ext in _SCRATCH_EXTS
                    if not matched:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    total_bytes += st.st_size
                    file_count += 1
                except OSError:
                    continue
    except OSError:
        return 0.0, 0
    return total_bytes / (1024.0 * 1024.0), file_count


if os.name == "nt":
    import ctypes as _ctypes
    from ctypes import (
        Structure as _Structure,
        WinDLL as _WinDLL,
        byref as _byref,
        c_size_t as _c_size_t,
        c_uint64 as _c_uint64,
        c_ulong as _c_ulong,
        c_void_p as _c_void_p,
        c_wchar as _c_wchar,
        sizeof as _sizeof,
    )
    from ctypes.wintypes import (
        BOOL as _BOOL, DWORD as _DWORD, FILETIME as _FILETIME, HANDLE as _HANDLE, LPCWSTR as _LPCWSTR,
    )

    _TH32CS_SNAPPROCESS = 0x00000002
    _INVALID_HANDLE_VALUE = _c_void_p(-1).value
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _PROCESS_VM_READ = 0x0010

    class _MemoryStatus(_Structure):
        _fields_ = [
            ("length", _DWORD), ("load", _DWORD), ("physical", _c_uint64),
            ("free", _c_uint64), ("page_file", _c_uint64),
            ("free_page_file", _c_uint64), ("virtual", _c_uint64),
            ("free_virtual", _c_uint64), ("free_extended", _c_uint64),
        ]

    class _PROCESSENTRY32W(_Structure):
        _fields_ = [
            ("dwSize", _DWORD),
            ("cntUsage", _DWORD),
            ("th32ProcessID", _DWORD),
            ("th32DefaultHeapID", _c_void_p),
            ("th32ModuleID", _DWORD),
            ("cntThreads", _DWORD),
            ("th32ParentProcessID", _DWORD),
            ("pcPriClassBase", _c_ulong),
            ("dwFlags", _DWORD),
            ("szExeFile", _c_wchar * 260),
        ]

    class _PROCESS_MEMORY_COUNTERS_EX(_Structure):
        _fields_ = [
            ("cb", _DWORD),
            ("PageFaultCount", _DWORD),
            ("PeakWorkingSetSize", _c_size_t),
            ("WorkingSetSize", _c_size_t),
            ("QuotaPeakPagedPoolUsage", _c_size_t),
            ("QuotaPagedPoolUsage", _c_size_t),
            ("QuotaPeakNonPagedPoolUsage", _c_size_t),
            ("QuotaNonPagedPoolUsage", _c_size_t),
            ("PagefileUsage", _c_size_t),
            ("PeakPagefileUsage", _c_size_t),
            ("PrivateUsage", _c_size_t),
        ]

    class _IO_COUNTERS(_Structure):
        _fields_ = [
            ("ReadOperationCount", _c_uint64),
            ("WriteOperationCount", _c_uint64),
            ("OtherOperationCount", _c_uint64),
            ("ReadTransferCount", _c_uint64),
            ("WriteTransferCount", _c_uint64),
            ("OtherTransferCount", _c_uint64),
        ]

    class _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(_Structure):
        _fields_ = [
            ("TotalUserTime", _ctypes.c_int64),
            ("TotalKernelTime", _ctypes.c_int64),
            ("ThisPeriodTotalUserTime", _ctypes.c_int64),
            ("ThisPeriodTotalKernelTime", _ctypes.c_int64),
            ("TotalPageFaultCount", _DWORD),
            ("TotalProcesses", _DWORD),
            ("ActiveProcesses", _DWORD),
            ("TotalTerminatedProcesses", _DWORD),
        ]

    class _JOBOBJECT_BASIC_AND_IO_ACCOUNTING_INFORMATION(_Structure):
        _fields_ = [
            ("BasicInfo", _JOBOBJECT_BASIC_ACCOUNTING_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
        ]

    _JOB_INFO_BASIC_AND_IO = 8

    _K32 = _WinDLL("kernel32", use_last_error=True)
    _K32.CreateToolhelp32Snapshot.argtypes = [_DWORD, _DWORD]
    _K32.CreateToolhelp32Snapshot.restype = _HANDLE
    _K32.Process32FirstW.argtypes = [_HANDLE, _ctypes.POINTER(_PROCESSENTRY32W)]
    _K32.Process32FirstW.restype = _BOOL
    _K32.Process32NextW.argtypes = [_HANDLE, _ctypes.POINTER(_PROCESSENTRY32W)]
    _K32.Process32NextW.restype = _BOOL
    _K32.OpenProcess.argtypes = [_DWORD, _BOOL, _DWORD]
    _K32.OpenProcess.restype = _HANDLE
    _K32.GetProcessTimes.argtypes = [
        _HANDLE, _ctypes.POINTER(_FILETIME), _ctypes.POINTER(_FILETIME),
        _ctypes.POINTER(_FILETIME), _ctypes.POINTER(_FILETIME),
    ]
    _K32.GetProcessTimes.restype = _BOOL
    _K32.GetProcessIoCounters.argtypes = [_HANDLE, _ctypes.POINTER(_IO_COUNTERS)]
    _K32.GetProcessIoCounters.restype = _BOOL
    _K32.CreateJobObjectW.argtypes = [_c_void_p, _LPCWSTR]
    _K32.CreateJobObjectW.restype = _HANDLE
    _K32.AssignProcessToJobObject.argtypes = [_HANDLE, _HANDLE]
    _K32.AssignProcessToJobObject.restype = _BOOL
    _K32.IsProcessInJob.argtypes = [_HANDLE, _HANDLE, _ctypes.POINTER(_BOOL)]
    _K32.IsProcessInJob.restype = _BOOL
    _K32.QueryInformationJobObject.argtypes = [
        _HANDLE, _ctypes.c_int, _c_void_p, _DWORD, _ctypes.POINTER(_DWORD),
    ]
    _K32.QueryInformationJobObject.restype = _BOOL
    _K32.CloseHandle.argtypes = [_HANDLE]
    _K32.CloseHandle.restype = _BOOL

    _PSAPI = _WinDLL("psapi", use_last_error=True)
    _PSAPI.GetProcessMemoryInfo.argtypes = [
        _HANDLE, _ctypes.POINTER(_PROCESS_MEMORY_COUNTERS_EX), _DWORD,
    ]
    _PSAPI.GetProcessMemoryInfo.restype = _BOOL


class SystemUsage:
    """Sample CPU utilization and physical memory load for this host (Win32 / Linux)."""

    def __init__(self):
        self._times = None

    def sample_detail(self) -> dict | None:
        if os.name != "nt":
            return self._sample_detail_posix()
        idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
        memory = _MemoryStatus()
        memory.length = _sizeof(memory)
        if not _K32.GetSystemTimes(_byref(idle), _byref(kernel), _byref(user)):
            return None
        if not _K32.GlobalMemoryStatusEx(_byref(memory)):
            return None

        idle_ticks, kernel_ticks, user_ticks = (
            (item.dwHighDateTime << 32) | item.dwLowDateTime
            for item in (idle, kernel, user)
        )
        total = kernel_ticks + user_ticks
        previous, self._times = self._times, (idle_ticks, total)
        cpu = None
        if previous is not None and total > previous[1]:
            ratio = 1.0 - (idle_ticks - previous[0]) / (total - previous[1])
            cpu = 100.0 * min(1.0, max(0.0, ratio))

        total_gb = memory.physical / (1024.0 ** 3)
        used_gb = (memory.physical - memory.free) / (1024.0 ** 3)
        return {
            "cpu_pct": cpu,
            "ram_pct": float(memory.load),
            "ram_used_gb": used_gb,
            "ram_total_gb": total_gb,
        }

    def sample(self) -> tuple[float | None, float] | None:
        detail = self.sample_detail()
        if detail is None:
            return None
        return detail["cpu_pct"], detail["ram_pct"]

    def _sample_detail_posix(self) -> dict | None:
        """Linux：以 /proc/stat 与 /proc/meminfo 求整机 CPU 与内存负载（口径对齐 Win32 分支）。"""
        from core import procfs

        if not procfs.available():
            return None
        times = procfs.cpu_times()
        mem = procfs.meminfo()
        if times is None or mem is None:
            return None
        busy, total = times
        previous, self._times = self._times, (busy, total)
        cpu = None
        if previous is not None and total > previous[1]:
            ratio = (busy - previous[0]) / float(total - previous[1])
            cpu = 100.0 * min(1.0, max(0.0, ratio))
        total_gb = mem["total_kb"] / (1024.0 ** 2)
        used_gb = (mem["total_kb"] - mem["available_kb"]) / (1024.0 ** 2)
        ram_pct = (used_gb / total_gb * 100.0) if total_gb > 0 else 0.0
        return {
            "cpu_pct": cpu,
            "ram_pct": ram_pct,
            "ram_used_gb": used_gb,
            "ram_total_gb": total_gb,
        }


def _win32_snapshot_processes() -> list[tuple[int, int, str]]:
    """枚举 Windows 进程列表 → [(pid, ppid, exe_name)]。"""
    if os.name != "nt":
        return []
    snap = _K32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return []

    procs: list[tuple[int, int, str]] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = _sizeof(_PROCESSENTRY32W)
        if _K32.Process32FirstW(snap, _byref(entry)):
            while True:
                procs.append((
                    int(entry.th32ProcessID),
                    int(entry.th32ParentProcessID),
                    str(entry.szExeFile),
                ))
                if not _K32.Process32NextW(snap, _byref(entry)):
                    break
    finally:
        _K32.CloseHandle(snap)
    return procs


def _win32_query_process(pid: int) -> dict | None:
    """查询单个进程的创建时间、CPU 内核/用户秒数、PrivateBytes 与 WorkingSet。"""
    if os.name != "nt":
        return None
    handle = _K32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_VM_READ, False, int(pid))
    if not handle:
        handle = _K32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None

    try:
        ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        create_100ns = 0
        cpu_sec = 0.0
        if _K32.GetProcessTimes(handle, _byref(ct), _byref(et), _byref(kt), _byref(ut)):
            create_100ns = (ct.dwHighDateTime << 32) | ct.dwLowDateTime
            k_ticks = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
            u_ticks = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
            cpu_sec = (k_ticks + u_ticks) * 1e-7

        pmc = _PROCESS_MEMORY_COUNTERS_EX()
        pmc.cb = _sizeof(_PROCESS_MEMORY_COUNTERS_EX)
        priv_mb = 0.0
        ws_mb = 0.0
        if _PSAPI.GetProcessMemoryInfo(handle, _byref(pmc), pmc.cb):
            priv_mb = pmc.PrivateUsage / (1024.0 * 1024.0)
            ws_mb = pmc.WorkingSetSize / (1024.0 * 1024.0)

        ioc = _IO_COUNTERS()
        read_bytes = 0
        write_bytes = 0
        if _K32.GetProcessIoCounters(handle, _byref(ioc)):
            read_bytes = int(ioc.ReadTransferCount)
            write_bytes = int(ioc.WriteTransferCount)

        return {
            "create_100ns": create_100ns,
            "cpu_sec": cpu_sec,
            "private_mb": priv_mb,
            "ws_mb": ws_mb,
            "read_bytes": read_bytes,
            "write_bytes": write_bytes,
        }
    finally:
        _K32.CloseHandle(handle)


def _posix_snapshot_processes() -> list[tuple[int, int, str]]:
    """枚举 Linux 进程列表 → [(pid, ppid, comm)]（与 Win32 快照同构）。"""
    from core import procfs

    if not procfs.available():
        return []
    rows: list[tuple[int, int, str]] = []
    for pid in procfs.list_pids():
        st = procfs.pid_stat(pid)
        if st is None:
            continue
        rows.append((pid, st["ppid"], st["comm"]))
    return rows


def _posix_query_process(pid: int) -> dict | None:
    """Linux 侧单进程遥测：CPU 秒数、RSS、累计磁盘读写（键名与 Win32 分支保持一致）。

    说明：Linux 无「PrivateUsage / WorkingSet」之分，二者均取 RSS；
    磁盘读写取 /proc/<pid>/io（非本用户进程可能不可读，此时为 0）。
    """
    from core import procfs

    st = procfs.pid_stat(pid)
    if st is None:
        return None
    read_b, write_b = procfs.pid_io(pid)
    rss_mb = st["rss_bytes"] / (1024.0 * 1024.0)
    return {
        "create_100ns": int(st["starttime"]),
        "cpu_sec": (st["utime"] + st["stime"]) / procfs.CLK_TCK,
        "private_mb": rss_mb,
        "ws_mb": rss_mb,
        "read_bytes": read_b,
        "write_bytes": write_b,
    }


def _query_process(pid: int) -> dict | None:
    """按平台分派单进程遥测查询。"""
    if os.name == "nt":
        return _win32_query_process(pid)
    return _posix_query_process(pid)


def _is_orca_binary(exe_name: str) -> bool:
    """判定是否为 ORCA 主程序或计算子模块（排除 smpd/mpiexec/conhost 等服务与管道代理）。"""
    low = (exe_name or "").strip().lower()
    if "view" in low:
        return False
    base = low[:-4] if low.endswith(".exe") else low
    return base == "orca" or base.startswith("orca_")


def _win32_create_and_assign_job(proc) -> int | None:
    """将新启动的 ORCA 根进程挂入内核 Job Object，零遗漏累计全部短生命周期子进程磁盘读写。"""
    if os.name != "nt":
        return None
    raw_h = getattr(proc, "_handle", None)
    if not raw_h:
        return None
    hj = _K32.CreateJobObjectW(None, None)
    if not hj:
        return None
    if not _K32.AssignProcessToJobObject(hj, int(raw_h)):
        _K32.CloseHandle(hj)
        return None
    return int(hj)


def _win32_close_job_handle(job_handle: int | None) -> None:
    if os.name == "nt" and job_handle:
        try:
            _K32.CloseHandle(int(job_handle))
        except Exception:  # noqa: BLE001
            pass


def _win32_query_job_io(job_handle: int | None) -> tuple[int, int] | None:
    """读取内核 Job Object 累计的（含已退出的短生命周期子进程）总读写字节数。"""
    if os.name != "nt" or not job_handle:
        return None
    info = _JOBOBJECT_BASIC_AND_IO_ACCOUNTING_INFORMATION()
    ret = _DWORD(0)
    if not _K32.QueryInformationJobObject(
        int(job_handle), _JOB_INFO_BASIC_AND_IO, _byref(info), _sizeof(info), _byref(ret)
    ):
        return None
    return int(info.IoInfo.ReadTransferCount), int(info.IoInfo.WriteTransferCount)


def _win32_is_pid_in_job(pid: int, job_handle: int | None) -> bool:
    if os.name != "nt" or not job_handle or pid <= 0:
        return False
    h = _K32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        res = _BOOL(0)
        if _K32.IsProcessInJob(h, int(job_handle), _byref(res)):
            return bool(res.value)
        return False
    finally:
        _K32.CloseHandle(h)


class JobResourceMonitor:
    """主机 + ORCA 进程树 + 内核 JobObject + 暂存目录综合遥测采样器（零第三方依赖）。"""

    def __init__(self, job_dir: str | Path = "", job_stem: str = "", *, output_path=None):
        from .output_owner import OutputOwner
        self._output_owner = OutputOwner(output_path) if output_path else None
        self._sys = SystemUsage()
        self.job_dir = str(job_dir)
        self.job_stem = str(job_stem)
        self._job_handle: int | None = None
        self._last_valid_job_io: tuple[int, int] | None = None
        self._prev_proc_cpu: dict[tuple[int, int], tuple[float, float]] = {}
        self._prev_proc_io: dict[tuple[int, int], tuple[float, int, int, int, int, bool, bool]] = {}
        self._retired_read_bytes: int = 0
        self._retired_write_bytes: int = 0
        self._retired_non_orca_job_read: int = 0
        self._retired_non_orca_job_write: int = 0
        self._prev_cum_io: tuple[float, int, int] | None = None
        self._external_attached_once: bool = False
        self._last_scratch_t: float = 0.0
        self._scratch_mb: float = 0.0
        self._scratch_files: int = 0
        self._cpu_count = max(1, os.cpu_count() or 1)

    def attach_job_handle(self, job_handle: int | None) -> None:
        if self._job_handle and self._job_handle != job_handle:
            _win32_close_job_handle(self._job_handle)
        self._job_handle = int(job_handle) if job_handle else None

    def close(self) -> None:
        if self._job_handle:
            _win32_close_job_handle(self._job_handle)
            self._job_handle = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass

    def reset_io_totals(self, *, job_handle: int | None = None) -> None:
        """新启动一次 ORCA 计算时重置历史累计读写统计，并挂载新 Job Object。"""
        self.attach_job_handle(job_handle)
        self._last_valid_job_io = None
        self._prev_proc_io.clear()
        self._retired_read_bytes = 0
        self._retired_write_bytes = 0
        self._retired_non_orca_job_read = 0
        self._retired_non_orca_job_write = 0
        self._prev_cum_io = None
        self._external_attached_once = False

    def _collect_tree_pids(self, root_pid: int | None, scan_orca_names: bool = False) -> dict[int, str]:
        """收集根进程及其递归子进程；若由 MPI 服务代启或外部监控，亦可按 orca* 归属探测。"""
        if os.name != "nt":
            return self._collect_tree_pids_posix(root_pid, scan_orca_names)
        all_procs = _win32_snapshot_processes()
        if not all_procs:
            return {}
        if scan_orca_names and not root_pid and self._output_owner is not None:
            root_pid = self._output_owner.find(all_procs)
            if not root_pid:
                return {}
            scan_orca_names = False

        children_map: dict[int, list[int]] = {}
        names: dict[int, str] = {}
        for pid, ppid, exe in all_procs:
            names[pid] = exe
            children_map.setdefault(ppid, []).append(pid)

        selected: dict[int, str] = {}
        if root_pid and root_pid in names:
            stack = [root_pid]
            while stack:
                cur = stack.pop()
                if cur in selected:
                    continue
                selected[cur] = names.get(cur, "")
                for ch in children_map.get(cur, ()):
                    if ch not in selected:
                        stack.append(ch)
            # 仅当本作业进程树内存在 MPI 启动器且父进程为 MPI 服务（非其他 orca.exe 树）时，才纳管解耦的 orca_*_mpi.exe
            mpi_hosts = {"smpd.exe", "mpiexec.exe", "mpirun.exe", "hydra_pmi_proxy.exe"}
            has_mpi = any(exe.lower() in mpi_hosts for exe in selected.values())
            other_orca_roots = [
                pid for pid, _ppid, exe in all_procs
                if pid not in selected and exe.lower() == "orca.exe"
            ]
            if has_mpi and not other_orca_roots:
                for pid, ppid, exe in all_procs:
                    low = exe.lower()
                    parent_low = names.get(ppid, "").lower()
                    if (
                        pid not in selected
                        and low.startswith("orca_")
                        and low.endswith("_mpi.exe")
                        and parent_low in mpi_hosts
                    ):
                        selected[pid] = exe
        elif scan_orca_names:
            for pid, _ppid, exe in all_procs:
                low = exe.lower()
                if (low == "orca.exe" or (low.startswith("orca_") and low.endswith(".exe"))):
                    selected[pid] = exe
        return selected

    def _collect_tree_pids_posix(self, root_pid: int | None, scan_orca_names: bool) -> dict[int, str]:
        """Linux 进程树采集：根进程递归子进程 + （可选）按 comm 归属 orca 并行内核。

        与 Windows 分支同构：ORCA 6 在 Linux 上以 ``orca`` 与 ``orca_*_mpi`` 等独立可执行文件
        参与并行，comm 名以 ``orca`` 前缀区分；本程序自身 comm 为 ``ORCA-View``（含 view，不会误选）。
        """
        all_procs = _posix_snapshot_processes()
        if not all_procs:
            return {}
        if scan_orca_names and not root_pid and self._output_owner is not None:
            root_pid = self._output_owner.find(all_procs)
            if not root_pid:
                return {}
            scan_orca_names = False

        names = {pid: comm for pid, _ppid, comm in all_procs}
        children_map: dict[int, list[int]] = {}
        for pid, ppid, _comm in all_procs:
            children_map.setdefault(ppid, []).append(pid)

        selected: dict[int, str] = {}
        if root_pid and root_pid in names:
            stack = [root_pid]
            while stack:
                cur = stack.pop()
                if cur in selected:
                    continue
                selected[cur] = names.get(cur, "")
                for ch in children_map.get(cur, ()):
                    if ch not in selected:
                        stack.append(ch)
        elif scan_orca_names:
            for pid, _ppid, comm in all_procs:
                if _is_orca_binary(comm):
                    selected[pid] = comm
        return selected

    def sample(self, root_pid: int | None = None, *, monitor_external_orca: bool = False) -> dict:
        now = time.monotonic()
        host = self._sys.sample_detail() or {
            "cpu_pct": None,
            "ram_pct": 0.0,
            "ram_used_gb": 0.0,
            "ram_total_gb": 0.0,
        }

        # 暂存目录按 3s 节流采样，避免大目录每 tick IO 抖动
        if self.job_dir and (now - self._last_scratch_t >= 3.0 or self._last_scratch_t == 0.0):
            self._scratch_mb, self._scratch_files = scan_scratch_usage(self.job_dir, self.job_stem)
            self._last_scratch_t = now

        tree = self._collect_tree_pids(root_pid, scan_orca_names=monitor_external_orca)
        queried_job_io = _win32_query_job_io(self._job_handle)
        if queried_job_io is not None:
            self._last_valid_job_io = queried_job_io
        job_io = self._last_valid_job_io
        has_job_io = job_io is not None
        is_first_ext_attach = bool(monitor_external_orca and not self._external_attached_once and tree)
        if is_first_ext_attach:
            self._external_attached_once = True

        proc_rows: list[dict] = []
        total_priv_mb = 0.0
        total_ws_mb = 0.0
        total_cpu_pct = 0.0
        total_disk_read_mb_s = 0.0
        total_disk_write_mb_s = 0.0
        active_tree_read_bytes = 0
        active_tree_write_bytes = 0
        active_non_orca_job_read = 0
        active_non_orca_job_write = 0
        alive_keys: set[tuple[int, int]] = set()
        _mb = 1024.0 * 1024.0

        for pid, exe in sorted(tree.items()):
            is_orca = _is_orca_binary(exe)
            info = _query_process(pid)
            if info is None:
                continue
            key = (pid, info["create_100ns"])
            alive_keys.add(key)
            prev = self._prev_proc_cpu.get(key)
            p_cpu = 0.0
            if prev is not None and now > prev[0]:
                dt = now - prev[0]
                dcpu = max(0.0, info["cpu_sec"] - prev[1])
                p_cpu = 100.0 * (dcpu / dt)  # 单核满载为 100%
            self._prev_proc_cpu[key] = (now, info["cpu_sec"])

            read_b = int(info.get("read_bytes", 0) or 0)
            write_b = int(info.get("write_bytes", 0) or 0)
            prev_io = self._prev_proc_io.get(key)
            p_read_mb_s = 0.0
            p_write_mb_s = 0.0
            if prev_io is not None:
                base_r, base_w, in_job = prev_io[3], prev_io[4], prev_io[6]
                if now > prev_io[0]:
                    dt_io = now - prev_io[0]
                    p_read_mb_s = max(0, read_b - prev_io[1]) / _mb / dt_io
                    p_write_mb_s = max(0, write_b - prev_io[2]) / _mb / dt_io
            else:
                base_r = read_b if is_first_ext_attach else 0
                base_w = write_b if is_first_ext_attach else 0
                in_job = _win32_is_pid_in_job(pid, self._job_handle)
            self._prev_proc_io[key] = (now, read_b, write_b, base_r, base_w, is_orca, in_job)

            delta_r = max(0, read_b - base_r)
            delta_w = max(0, write_b - base_w)
            if not is_orca:
                if in_job:
                    active_non_orca_job_read += delta_r
                    active_non_orca_job_write += delta_w
                continue

            p_read_total_mb = delta_r / _mb
            p_write_total_mb = delta_w / _mb

            total_priv_mb += info["private_mb"]
            total_ws_mb += info["ws_mb"]
            total_cpu_pct += p_cpu
            total_disk_read_mb_s += p_read_mb_s
            total_disk_write_mb_s += p_write_mb_s
            if not (has_job_io and in_job):
                active_tree_read_bytes += delta_r
                active_tree_write_bytes += delta_w
            proc_rows.append({
                "pid": pid,
                "name": exe,
                "private_mb": info["private_mb"],
                "ws_mb": info["ws_mb"],
                "cpu_pct": p_cpu,
                "cpu_machine_pct": min(100., p_cpu / self._cpu_count),
                "disk_read_mb_s": p_read_mb_s,
                "disk_write_mb_s": p_write_mb_s,
                "disk_read_total_mb": p_read_total_mb,
                "disk_write_total_mb": p_write_total_mb,
            })

        for old_k in list(self._prev_proc_cpu.keys()):
            if old_k not in alive_keys:
                self._prev_proc_cpu.pop(old_k, None)
        for old_k in list(self._prev_proc_io.keys()):
            if old_k not in alive_keys:
                _old_t, old_r, old_w, base_r, base_w, was_orca, was_in_job = self._prev_proc_io.pop(old_k)
                d_r = max(0, int(old_r) - int(base_r))
                d_w = max(0, int(old_w) - int(base_w))
                if was_orca:
                    if not (has_job_io and was_in_job):
                        self._retired_read_bytes += d_r
                        self._retired_write_bytes += d_w
                elif was_in_job:
                    self._retired_non_orca_job_read += d_r
                    self._retired_non_orca_job_write += d_w

        net_job_r = 0
        net_job_w = 0
        if job_io is not None:
            net_job_r = max(0, job_io[0] - self._retired_non_orca_job_read - active_non_orca_job_read)
            net_job_w = max(0, job_io[1] - self._retired_non_orca_job_write - active_non_orca_job_write)

        cum_read_bytes = net_job_r + self._retired_read_bytes + active_tree_read_bytes
        cum_write_bytes = net_job_w + self._retired_write_bytes + active_tree_write_bytes
        if self._prev_cum_io is not None:
            prev_t, prev_cr, prev_cw = self._prev_cum_io
            cum_read_bytes = max(cum_read_bytes, prev_cr)
            cum_write_bytes = max(cum_write_bytes, prev_cw)
            if now > prev_t:
                dt_cum = now - prev_t
                total_disk_read_mb_s = max(total_disk_read_mb_s, (cum_read_bytes - prev_cr) / _mb / dt_cum)
                total_disk_write_mb_s = max(total_disk_write_mb_s, (cum_write_bytes - prev_cw) / _mb / dt_cum)
        self._prev_cum_io = (now, cum_read_bytes, cum_write_bytes)

        total_disk_read_mb = cum_read_bytes / _mb
        total_disk_write_mb = cum_write_bytes / _mb

        proc_rows.sort(key=lambda r: (-r["private_mb"], r["pid"]))

        return {
            "host_cpu_pct": host["cpu_pct"],
            "host_ram_pct": host["ram_pct"],
            "host_ram_used_gb": host["ram_used_gb"],
            "host_ram_total_gb": host["ram_total_gb"],
            "cpu_count": self._cpu_count,
            "orca_alive": bool(proc_rows),
            "orca_proc_count": len(proc_rows),
            "attributed": bool(root_pid or proc_rows) or self._output_owner is None,
            "orca_private_mb": total_priv_mb,
            "memory_kind": "private" if os.name == "nt" else "rss",
            "orca_ws_mb": total_ws_mb,
            "orca_cpu_pct": total_cpu_pct,
            "orca_cpu_machine_pct": min(100.0, total_cpu_pct / self._cpu_count),
            "orca_disk_read_mb_s": total_disk_read_mb_s,
            "orca_disk_write_mb_s": total_disk_write_mb_s,
            "orca_disk_read_total_mb": total_disk_read_mb,
            "orca_disk_write_total_mb": total_disk_write_mb,
            "processes": proc_rows,
            "scratch_mb": self._scratch_mb,
            "scratch_files": self._scratch_files,
        }

def _active_writer(output):
    """Fresh ownership evidence for restarting a monitor. Discard cached samples."""
    from .output_owner import _matching_process
    processes = _win32_snapshot_processes() if os.name == "nt" else _posix_snapshot_processes()
    candidates = {pid for pid, _, name in processes
                  if name.casefold() in ("orca", "orca.exe") or name.casefold().startswith("orca_")}
    return candidates and _matching_process(output, candidates)
