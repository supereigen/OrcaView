"""Read-only remote ORCA output. Only a per-session mirror is exposed to local parsers."""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import tempfile
import weakref

from core.i18n import tr
from core.ssh_monitor import FilePending, SFTP, SSHError, SSHProfile, remote_path


class _Mirror:
    def __init__(self):
        folder = tempfile.TemporaryDirectory(prefix="OrcaView-SSH-", ignore_cleanup_errors=True)
        self.name = folder.name
        weakref.finalize(self, folder.cleanup)


class RemoteOutput:
    CHUNK = 2 * 1024 * 1024
    SAMPLE = 256

    def __init__(self, profile: SSHProfile, path: str):
        self.profile = profile
        self.path = remote_path(path, output=True)
        self.transport = SFTP(profile)
        self._temp = _Mirror()
        # Never form a local path from an untrusted remote file name.
        self.local = Path(self._temp.name) / "remote.out"
        self.offset = 0
        self.head = self.tail = b""
        self.mtime = None
        self.total = 0
        self.failures = 0
        self._waiting = False
        self._verify_at = 0
        self._final_at = 0
        self._pending = None

    @property
    def identity(self):
        return self.profile, self.path

    @property
    def name(self):
        return PurePosixPath(self.path).name

    def lease(self):
        # Only open document tabs and outstanding reads can outlive this monitor.
        # TemporaryDirectory removes the mirror when the final holder lets go.
        return self._temp

    def reconnect(self):
        self.transport.close()
        self.transport = SFTP(self.profile)
        self._verify_at = self._final_at = 0
        self._pending = None

    def stop(self):
        self.transport.cancel()
        self._pending = None

    def close(self):
        self.transport.close()
        self._temp = None

    def _matches(self, io, handle, size, mtime):
        if not self.offset or size < self.offset or not self.local.is_file():
            return False
        if self.local.stat().st_size != self.offset:
            return False
        if size == self.offset and self.mtime != mtime:
            return False
        # SFTP v3 has no durable file id or content hash. Fully compare small
        # outputs and rotate a bounded verification window for large outputs.
        with self.local.open("rb") as local:
            count = min(self.offset - self._verify_at, 65536)
            local.seek(self._verify_at)
            if io.read(handle, self._verify_at, count) != local.read(count):
                return False
            self._verify_at = (self._verify_at + count) % self.offset
            if self.offset <= 65536:
                return True
            middle = self.offset // 2 - self.SAMPLE // 2
            local.seek(middle)
            if io.read(handle, middle, self.SAMPLE) != local.read(self.SAMPLE):
                return False
        if io.read(handle, 0, len(self.head)) != self.head:
            return False
        return (self.offset <= len(self.head)
                or io.read(handle, self.offset - len(self.tail), len(self.tail)) == self.tail)

    def transfer_label(self):
        """Translate the current transfer state without contacting the server."""
        if self._waiting:
            return tr("正在等待远程输出文件…")
        if self._pending and self._final_at and self.offset:
            return tr("正在核对远程输出 {pct}%",pct=int(self._final_at*100/self.offset))
        if self.offset<self.total:
            return tr("正在同步 {pct}%",pct=int(self.offset*100/self.total))
        return tr("已连接 · 已同步 {size} MiB", size=f"{self.total/1048576:.2f}")

    def pull(self):
        """Fetch a bounded increment, restarting for truncation or path replacement."""
        with self.transport.operation() as io:
            try:
                handle, size, mtime = io.open_output(self.path)
            except FilePending:
                self._pending=None
                if self.offset and not io.cancelled.is_set():
                    self.local.write_bytes(b"")
                    self.offset = self.total = self._verify_at = self._final_at = 0
                self.failures = 0
                self._waiting=True
                return self.transfer_label(),False
            self._waiting=False
            revision=(self.offset,size,mtime)
            pending=self._pending
            if pending is None or pending[0]!=revision:
                self._pending=None
                self._final_at=0
                pending=None
            keep=self._matches(io,handle,size,mtime)
            offset=self.offset if keep else 0
            count=min(self.CHUNK,size-offset)
            if keep and pending:
                block=pending[1]
            else:
                block=io.read(handle,offset,count)
            if len(block)!=count or io.cancelled.is_set():
                self._pending=None
                io.close_handle(handle)
                raise SSHError(tr("读取期间文件发生变化，将重新同步。"))
            if keep and offset>65536 and block:
                tail=(self.tail[-96:]+block).replace(b"\0",b"").upper()
                if any(marker in tail for marker in (b"ORCA TERMINATED NORMALLY",b"ERROR TERMINATION",b"PROGRAM VERSION",
                            b"ERROR IN TERMINATION",b"FATAL ERROR",b"ORCA TERMINATED ABNORMALLY",b"ABORTING")):
                    start=self._final_at
                    length=min(self.CHUNK,offset-start)
                    with self.local.open("rb") as local:
                        local.seek(start)
                        consistent=io.read(handle,start,length)==local.read(length)
                    if consistent and start+length<offset:
                        io.close_handle(handle)
                        if io.cancelled.is_set():
                            self._pending=None
                            raise SSHError(tr("连接已取消。"))
                        self._pending=(revision,block)
                        self._final_at=start+length
                        return self.transfer_label(),True
                    # Confirm once after the prefix scan, even on servers with
                    # one-second timestamps. Never publish an old pending tail.
                    if consistent and pending:
                        consistent=io.read(handle,offset,count)==block
                    if not consistent:
                        keep=False
                        count=min(self.CHUNK,size)
                        offset=0
                        block=io.read(handle,0,count)
            self._pending=None
            self._final_at=0
            io.close_handle(handle)
            if len(block) != count:
                raise SSHError(tr("读取期间文件发生变化，将重新同步。"))
        if self.transport.cancelled.is_set():
            raise SSHError(tr("连接已取消。"))
        if not keep:
            temp = self.local.with_suffix(".part")
            temp.write_bytes(block)
            os.replace(temp, self.local)
            self._verify_at = 0
            self.head = block[:self.SAMPLE]
            self.tail = block[-self.SAMPLE:]
        elif block:
            with self.local.open("ab") as stream:
                stream.write(block)
            self.head = (self.head + block)[:self.SAMPLE]
            self.tail = (self.tail + block)[-self.SAMPLE:]
        self.mtime, self.offset, self.total = mtime, offset + len(block), size
        self.failures = 0
        return self.transfer_label(), self.offset < self.total
