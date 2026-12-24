"""Match a read-only output monitor to an ORCA writer when the OS can confirm it.

This is a telemetry hint only. A discovered PID never confers permission to stop a job.
"""

from __future__ import annotations

from pathlib import Path
import os
import time


def _windows_holders(path):
    """Use only Restart Manager's resource listing, for exactly one local output."""
    import ctypes as c
    from ctypes import wintypes as w

    class Process(c.Structure):
        _fields_ = [("pid", w.DWORD), ("started", w.FILETIME)]

    class Info(c.Structure):
        _fields_ = [
            ("who", Process),
            ("name", w.WCHAR * 256),
            ("service", w.WCHAR * 64),
            ("kind", w.DWORD),
            ("status", w.ULONG),
            ("session", w.DWORD),
            ("restart", w.BOOL),
        ]

    if str(path).startswith("\\\\"):
        return set()
    api = c.WinDLL("rstrtmgr.dll")
    api.RmStartSession.argtypes = (c.POINTER(w.DWORD), w.DWORD, w.LPWSTR)
    api.RmRegisterResources.argtypes = (
        w.DWORD,
        w.UINT,
        c.POINTER(w.LPCWSTR),
        w.UINT,
        c.POINTER(Process),
        w.UINT,
        c.POINTER(w.LPCWSTR),
    )
    api.RmGetList.argtypes = (
        w.DWORD,
        c.POINTER(w.UINT),
        c.POINTER(w.UINT),
        c.POINTER(Info),
        c.POINTER(w.DWORD),
    )
    api.RmEndSession.argtypes = (w.DWORD,)
    handle = w.DWORD()
    key = c.create_unicode_buffer(33)
    if api.RmStartSession(c.byref(handle), 0, key):
        return set()
    try:
        if api.RmRegisterResources(handle, 1, (w.LPCWSTR * 1)(str(path)), 0, None, 0, None):
            return set()
        needed, count, flags = w.UINT(), w.UINT(16), w.DWORD()
        for _ in range(2):
            rows = (Info * count.value)()
            result = api.RmGetList(handle, c.byref(needed), c.byref(count), rows, c.byref(flags))
            if result == 0:
                return {r.who.pid for r in rows[: count.value]}
            if result != 234 or not 0 < needed.value <= 2048:  # ERROR_MORE_DATA
                return set()
            count.value = needed.value
        return set()
    finally:
        api.RmEndSession(handle)


def _matching_process(path, candidates):
    if os.name == "nt":
        return _windows_holders(path) & candidates
    matches = set()
    for pid in candidates:
        try:
            if os.path.samefile(f"/proc/{pid}/fd/1", path):
                matches.add(pid)
        except OSError:
            continue
    return matches


class OutputOwner:
    def __init__(self, path):
        self.path = Path(path)
        self._last = None
        self._expires = 0.0
        self._pid = None

    def find(self, processes):
        candidates = {pid for pid, _, name in processes if name.casefold() in ("orca.exe", "orca")}
        if not candidates:
            self._last = self._pid = None
            return None
        try:
            info = self.path.stat()
            key = (frozenset(candidates), info.st_dev, info.st_ino)
            now = time.monotonic()
            if key == self._last and now < self._expires:
                return self._pid
            # Registration is relatively expensive. Do it off the GUI thread and
            # reuse the answer while the output file and candidate set are stable.
            self._last = key
            self._expires = now + 15.0
            matches = _matching_process(self.path, candidates)
            self._pid = next(iter(matches)) if len(matches) == 1 else None
        except (OSError, AttributeError):
            self._pid = None
        return self._pid
