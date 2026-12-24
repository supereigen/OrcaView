"""Bounded log rendering and history search."""
from __future__ import annotations

from PySide6.QtGui import QTextCursor
from core.tasks import run_in_background

import re

_KEY_LOG_RE = re.compile(
    r"GEOMETRY OPTIMIZATION CYCLE|FINAL SINGLE POINT ENERGY|SCF CONVERGED|"
    r"SCF NOT CONVERGED|Geometry convergence|Energy change|RMS gradient|"
    r"MAX gradient|RMS step|MAX step|HURRAY|OPTIMIZATION HAS CONVERGED|"
    r"VIBRATIONAL FREQUENCIES|STATE\s+\d+:|ORCA TERMINATED|"
    r"TOTAL RUN TIME|Maximum memory|FATAL ERROR|error termination|"
    r"RELAXED SURFACE SCAN|NEB",
    re.I,
)

_ALERT_LOG_RE = re.compile(
    r"WARNING|FATAL ERROR|error termination|SCF NOT CONVERGED|ABORTING|"
    r"did not converge|Error calling|Memory allocation",
    re.I,
)


from collections import deque
from dataclasses import dataclass
from pathlib import Path
import codecs
import io
import os


def _matches(line, mode, query):
    pattern={"key":_KEY_LOG_RE,"alert":_ALERT_LOG_RE}.get(mode)
    return (not query or query in line.lower()) and (not pattern or pattern.search(line))


@dataclass(frozen=True)
class LogIndex:
    key: tuple
    end: int
    stamp: int
    sample: bytes
    head: bytes
    state: tuple
    tail: str
    rows: tuple
    scanned: int

    def text(self):
        mode,query=self.key[-2:]
        if self.tail and _matches(self.tail,mode,query):
            return "\n".join((*self.rows[-3999:], self.tail))
        return "\n".join(self.rows)


def scan_log(path, encoding, end, mode, query, previous=None, cancelled=lambda:False, chunk=262144):
    """Resume only complete lines. Keep decoder state even across a partial UTF-16 code unit."""
    query=query.lower()
    with open(path, "rb") as f:
        stat=os.fstat(f.fileno())
        key=(os.fspath(path),stat.st_dev,stat.st_ino,encoding,mode,query)
        if stat.st_size<end:
            raise OSError("Truncated log")
        dec=io.IncrementalNewlineDecoder(codecs.getincrementaldecoder(encoding)(errors="replace"), True)
        start=0
        tail=""
        rows=deque(maxlen=4000)
        if previous and previous.key==key and previous.end<=end:
            f.seek(previous.end-len(previous.sample))
            same=f.read(len(previous.sample))==previous.sample
            f.seek(0)
            if (same and f.read(len(previous.head))==previous.head and
                    (previous.end<end or previous.stamp==stat.st_mtime_ns)):
                start=previous.end
                rows.extend(previous.rows)
                dec.setstate(previous.state)
                tail=previous.tail
        f.seek(start)
        remaining=end-start
        while remaining:
            if cancelled():
                return None
            block=f.read(min(chunk,remaining))
            if not block:
                raise OSError("Truncated log")
            remaining-=len(block)
            lines=dec.decode(block,final=False).split("\n")
            lines[0]=tail+lines[0]
            tail=lines.pop()
            for line in lines:
                if _matches(line,mode,query):
                    rows.append(line)
        f.seek(max(end-512,0))
        sample=f.read(min(end,512))
        f.seek(0)
        head=f.read(min(end,512))
        current=Path(path).stat()
        if ((current.st_dev,current.st_ino)!=(stat.st_dev,stat.st_ino) or current.st_size<end
                or (current.st_size==stat.st_size and stat.st_mtime_ns!=current.st_mtime_ns)):
            raise OSError("Changed log")
        return LogIndex(key,end,stat.st_mtime_ns,sample,head,dec.getstate(),tail,tuple(rows),end-start)


class LogViewMixin:
    def _refresh_log(self, *, force: bool = False) -> None:
        if force:
            self._log_request += 1
        if self._reading is self._monitor:
            self._log_last_len = -1
            return
        delta_text, cur_len, was_reset = self._monitor.consume_log_delta()
        if was_reset:
            self._log_index = None
            self._log_request += 1
        if not force and not was_reset and not delta_text and cur_len == self._log_last_len:
            return
        self._log_last_len = cur_len

        query = self._log_search.text().strip().lower() if hasattr(self, "_log_search") else ""
        sb = self._log_view.verticalScrollBar()
        old_val = sb.value()
        at_bottom = old_val >= sb.maximum() - 4

        # 无筛选且未重置时：配合 setMaximumBlockCount(4000) 始终走 O(ΔN) 增量游标追加（彻底移除 4500 行上限）
        can_append = (
            not force
            and not was_reset
            and self._log_mode == "all"
            and not query
            and self._log_rendered_mode == "all"
            and not self._log_rendered_query
            and self._log_appended_chars > 0
            and len(delta_text) > 0
        )
        if can_append:
            if len(delta_text) > 200_000:
                tail_lines = delta_text[-280_000:].splitlines()[-4000:]
                self._log_view.setPlainText("\n".join(tail_lines))
            else:
                cur = QTextCursor(self._log_view.document())
                cur.movePosition(QTextCursor.MoveOperation.End)
                cur.insertText(delta_text)
            self._log_appended_chars = cur_len
            if self._chk_autoscroll.isChecked() and at_bottom:
                self._scroll_log_bottom()
            else:
                sb.setValue(min(old_val, sb.maximum()))
            return

        if (query or self._log_mode != "all") and (cur_len > 512_000 or self._monitor.offset > 512_000):
            self._search_history(query)
            return
        full_text = self._monitor.tail_text
        if self._log_mode == "all" and not query:
            tail_src = full_text[-512_000:] if len(full_text) > 512_000 else full_text
            lines = tail_src.splitlines()
            if len(full_text) > 512_000 and len(lines) > 1:
                lines = lines[1:]
            if len(lines) > 4000:
                shown = "\n".join(lines[-4000:])
            else:
                shown = tail_src if len(full_text) <= 512_000 else "\n".join(lines)
        else:
            out_lines: list[str] = []
            for ln in full_text.splitlines():
                if self._log_mode == "key" and not _KEY_LOG_RE.search(ln):
                    continue
                if self._log_mode == "alert" and not _ALERT_LOG_RE.search(ln):
                    continue
                if query and query not in ln.lower():
                    continue
                out_lines.append(ln)
            if len(out_lines) > 4000:
                out_lines = out_lines[-4000:]
            shown = "\n".join(out_lines)

        self._log_view.setPlainText(shown)
        self._log_rendered_mode = self._log_mode
        self._log_rendered_query = query
        self._log_appended_chars = len(full_text) if (self._log_mode == "all" and not query) else 0
        if self._chk_autoscroll.isChecked() and (at_bottom or force):
            self._scroll_log_bottom()
        else:
            sb.setValue(min(old_val, sb.maximum()))

    def _search_history(self, query):
        """Stream the original file on demand, never queue a scan per keystroke."""
        from PySide6.QtCore import QTimer
        from shiboken6 import isValid
        if self._search_active:
            self._search_again = True
            return
        token,monitor,mode=self._log_request,self._monitor,self._log_mode
        def start():
            if self._closed or token!=self._log_request or self._monitor is not monitor:
                return
            if self._search_active:
                self._search_again=True
                return
            self._search_again=False
            self._search_active=True
            end=monitor.offset
            encoding=monitor._encoding or "utf-8"
            previous=getattr(self,"_log_index",None)
            def stale():
                return self._closed or token!=self._log_request or self._monitor is not monitor
            def scan():
                return scan_log(monitor.path,encoding,end,mode,query,previous,stale)
            def ready(result,err):
                self._search_active=False
                if self._closed or not isValid(self):
                    return
                if self._managed and (not self._presented or self._active_tab!="log"):
                    self._display_dirty=True
                    self._log_last_len=-1
                    return
                if not stale() and result and not err:
                    prior=self._log_view.verticalScrollBar().value()
                    self._log_index=result
                    self._log_rendered_mode,self._log_rendered_query=mode,query
                    self._log_appended_chars=0
                    self._log_view.setPlainText(result.text())
                    if self._chk_autoscroll.isChecked():
                        self._scroll_log_bottom()
                    else:
                        self._log_view.verticalScrollBar().setValue(prior)
                if err:
                    self._log_index=None
                    self._log_last_len=-1
                if self._search_again or stale() or monitor.offset>end:
                    self._refresh_log(force=True)
            run_in_background(scan,on_done=ready)
        QTimer.singleShot(100,self,start)
