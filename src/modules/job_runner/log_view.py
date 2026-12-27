"""Bounded log rendering and history search."""

from __future__ import annotations

import codecs
import io
import os
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtGui import QTextCursor

from core.i18n import tr
from core.tasks import run_in_background

from .log_format import classify, matches


def _matches(line, mode, query, context=0):
    return (not query or query in line.lower()) and (
        mode == "all" or matches(classify(line, context)[0], mode)
    )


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
    context: int = 0

    def text(self):
        mode, query = self.key[-2:]
        if self.tail and _matches(self.tail, mode, query, self.context):
            return "\n".join((*self.rows[-3999:], self.tail))
        return "\n".join(self.rows)


def scan_log(
    path,
    encoding,
    end,
    mode,
    query,
    previous=None,
    cancelled=lambda: False,
    chunk=262144,
):
    """Resume only complete lines. Keep decoder state even across a partial UTF-16 code unit."""
    query = query.lower()
    with open(path, "rb") as f:
        stat = os.fstat(f.fileno())
        key = (os.fspath(path), stat.st_dev, stat.st_ino, encoding, mode, query)
        if stat.st_size < end:
            raise OSError("Truncated log")
        dec = io.IncrementalNewlineDecoder(
            codecs.getincrementaldecoder(encoding)(errors="replace"), True
        )
        start = 0
        context = 0
        tail = ""
        rows = deque(maxlen=4000)
        if previous and previous.key == key and previous.end <= end:
            f.seek(previous.end - len(previous.sample))
            same = f.read(len(previous.sample)) == previous.sample
            f.seek(0)
            if (
                same
                and f.read(len(previous.head)) == previous.head
                and (previous.end < end or previous.stamp == stat.st_mtime_ns)
            ):
                start = previous.end
                rows.extend(previous.rows)
                dec.setstate(previous.state)
                tail = previous.tail
                context = previous.context
        f.seek(start)
        remaining = end - start
        while remaining:
            if cancelled():
                return None
            block = f.read(min(chunk, remaining))
            if not block:
                raise OSError("Truncated log")
            remaining -= len(block)
            lines = dec.decode(block, final=False).split("\n")
            lines[0] = tail + lines[0]
            tail = lines.pop()
            for index, line in enumerate(lines):
                if not index % 512 and cancelled():
                    return None
                if mode != "all":
                    kind, context = classify(line, context)
                    if not matches(kind, mode):
                        continue
                if not query or query in line.lower():
                    rows.append(line)
        f.seek(max(end - 512, 0))
        sample = f.read(min(end, 512))
        f.seek(0)
        head = f.read(min(end, 512))
        current = Path(path).stat()
        if (
            (current.st_dev, current.st_ino) != (stat.st_dev, stat.st_ino)
            or current.st_size < end
            or (
                current.st_size == stat.st_size
                and stat.st_mtime_ns != current.st_mtime_ns
            )
        ):
            raise OSError("Changed log")
        return LogIndex(
            key,
            end,
            stat.st_mtime_ns,
            sample,
            head,
            dec.getstate(),
            tail,
            tuple(rows),
            end - start,
            context,
        )


MAX_CHARS = 512_000
MAX_BLOCKS = 4000


def trimmed(raw, partial=False):
    """Keep end-of-line information, including the absence of a final newline."""
    if len(raw) > MAX_CHARS:
        cut = len(raw) - MAX_CHARS
        partial = raw[cut - 1] not in "\r\n"
        raw = raw[cut:]
    if partial and "\n" in raw:
        raw = raw.partition("\n")[2]
    return "\n".join(
        raw.replace("\r\n", "\n")
        .replace("\r", "\n")
        .rsplit("\n", MAX_BLOCKS)[-MAX_BLOCKS:]
    )


def filtered(lines, mode, query):
    context = 0
    for line in lines:
        if mode != "all":
            kind, context = classify(line, context)
            if not matches(kind, mode):
                continue
        if not query or query in line.lower():
            yield line


class HitIndex:
    """Non-overlapping literal matches in Qt UTF-16 units. Keep offsets in one array."""
    def __init__(self,text,query):
        import numpy as np
        self.query=query
        self.width=len(query.encode("utf-16-le"))//2
        self.positions=np.empty(0,dtype=np.int32)
        self.length=0
        self.suffix=""
        self.extend(text)

    def __len__(self):
        return len(self.positions)

    def __getitem__(self,i):
        pos=int(self.positions[i])
        return pos,pos+self.width

    def extend(self,delta,removed=0):
        import numpy as np
        old=self.positions
        if removed:
            old=old[np.searchsorted(old,removed):]-removed
        base=self.length-removed
        # Retain at most the unmatched suffix so a split hit is counted once.
        tail=self.suffix if base>0 else ""
        text=tail+delta
        origin=base-len(tail.encode("utf-16-le"))//2
        raw=text.encode("utf-16-le")
        self.length=origin+len(raw)//2
        if self.width==1 and not self.query.isalpha():
            added=np.flatnonzero(np.frombuffer(raw,dtype="<u2")==ord(self.query)).astype(np.int32)
        else:
            pattern=re.compile(re.escape(self.query),re.I)
            added=np.fromiter((m.start() for m in pattern.finditer(text)),dtype=np.int32)
            if len(raw)!=2*len(text) and added.size:
                wide=np.fromiter((m.start() for m in re.finditer("[\U00010000-\U0010ffff]",text)),dtype=np.int32)
                added+=np.searchsorted(wide,added).astype(np.int32)
        if added.size:
            added+=origin
            old=np.concatenate((old,added)) if old.size else added
        self.positions=old
        left=max(0,self.length-(int(old[-1])+self.width if old.size else 0))
        count=min(left,self.width-1)
        self.suffix=raw[-2*count:].decode("utf-16-le",errors="ignore") if count else ""


class LogViewMixin:
    def _search_controls(self, head, bar):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPushButton

        self._filter_kind = QComboBox(head)
        self._filter_kind.addItem(tr("过滤行"), "filter")
        self._filter_kind.addItem(tr("查找文本"), "find")
        self._filter_kind.setToolTip(
            tr("过滤行检索完整输出，查找文本仅在当前显示中定位。")
        )
        bar.addWidget(self._filter_kind)
        self._log_search = QLineEdit(head)
        self._log_search.setMinimumWidth(54)
        self._log_search.setObjectName("jmSearch")
        self._log_search.setClearButtonEnabled(True)
        bar.addWidget(self._log_search, 1)
        self._hits = ()
        self._hit = -1
        self._hit_query = ""
        self._counter = QLabel(head)
        self._counter.setToolTip(tr("当前显示范围内的匹配数"))
        bar.addWidget(self._counter)
        self._find_buttons = []
        for title, direction, label in (
            ("↑", -1, tr("上一处")),
            ("↓", 1, tr("下一处")),
        ):
            btn = QPushButton(title, head)
            btn.setObjectName("jmGhostBtn")
            btn.setFixedWidth(28)
            btn.setToolTip(label)
            btn.setAccessibleName(label)
            btn.clicked.connect(lambda _, d=direction: self._jump_match(d))
            bar.addWidget(btn)
            self._find_buttons.append(btn)
        self._log_debounce = QTimer(self)
        self._log_debounce.setSingleShot(True)
        self._log_debounce.setInterval(140)
        self._log_debounce.timeout.connect(self._apply_log_query)
        self._log_search.textChanged.connect(self._queue_query)
        self._filter_kind.currentIndexChanged.connect(self._apply_log_query)
        self._log_search.returnPressed.connect(lambda: self._jump_match(1))
        for key, direction in (("F3", 1), ("Shift+F3", -1), ("Ctrl+F", 0)):
            shortcut = QShortcut(QKeySequence(key), head.parentWidget())
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda d=direction: self._jump_match(d))

    def _queue_query(self, *_):
        self._log_request += 1
        if self._log_search.text():
            self._log_debounce.start()
        else:
            self._apply_log_query()

    def _apply_log_query(self, *_):
        self._log_debounce.stop()
        self._hit_query = ""
        self._refresh_log(force=True)

    def _mark_match(self):
        from PySide6.QtGui import QColor, QTextCursor
        from PySide6.QtWidgets import QTextEdit

        from core import ui_tokens as T

        valid = 0 <= self._hit < len(self._hits)
        self._counter.setVisible(bool(self._hit_query))
        self._counter.setText(f"{self._hit + 1}/{len(self._hits)}" if valid else "0")
        for b in self._find_buttons:
            b.setVisible(bool(self._hit_query))
            b.setEnabled(valid)
        extra = []
        if valid:
            first, last = self._hits[self._hit]
            mark = QTextEdit.ExtraSelection()
            mark.cursor = QTextCursor(self._log_view.document())
            mark.cursor.setPosition(first)
            mark.cursor.setPosition(last, QTextCursor.KeepAnchor)
            mark.format.setFontUnderline(True)
            mark.format.setUnderlineColor(QColor(T.ACCENT))
            mark.format.setBackground(QColor(255, 205, 70, 94))
            extra.append(mark)
        self._log_view.setExtraSelections(extra)

    def _find_displayed(self, *, seek=False, delta=None):
        query = self._log_search.text().strip()
        previous = self._hits[self._hit] if 0 <= self._hit < len(self._hits) else None
        reset = query != self._hit_query
        self._hit_query = query
        if not query:
            self._hits=()
        elif not reset and delta is not None and isinstance(self._hits,HitIndex):
            current=self._log_view.document().characterCount()-1
            removed=max(0,self._hits.length+len(delta.encode("utf-16-le"))//2-current)
            if previous:
                previous=(max(0,previous[0]-removed),max(0,previous[1]-removed))
            self._hits.extend(delta,removed)
        else:
            self._hits=HitIndex(self._log_view.toPlainText(),query)
        from bisect import bisect_left
        self._hit = -1
        if self._hits:
            self._hit = (
                0
                if reset
                else min(
                    bisect_left(self._hits, previous or (0, 0)), len(self._hits) - 1
                )
            )
        self._mark_match()
        if seek and reset and self._hits and self._filter_kind.currentData() == "find":
            self._reveal_match()

    def _reveal_match(self):
        view = self._log_view
        if self._hits:
            self._chk_autoscroll.setChecked(False)
            cur = QTextCursor(view.document())
            cur.setPosition(self._hits[self._hit][0])
            view.setTextCursor(cur)
            view.ensureCursorVisible()
            view.centerCursor()

    def _jump_match(self, direction):
        if not direction:
            self._filter_kind.setCurrentIndex(1)
            self._log_search.setFocus()
            self._log_search.selectAll()
            return
        if self._log_debounce.isActive():
            self._apply_log_query()
            self._reveal_match()
            return
        if self._hits:
            self._hit = (self._hit + direction) % len(self._hits)
            self._mark_match()
            self._reveal_match()

    def _copy_log(self):
        from PySide6.QtWidgets import QApplication

        cur = self._log_view.textCursor()
        text = (
            cur.selectedText().replace("\u2029", "\n")
            if cur.hasSelection()
            else self._log_view.toPlainText()
        )
        QApplication.clipboard().setText(text)

    def _log_scrolled(self, value):
        if not getattr(self, "_updating_log", False) and self._log_view.isVisible():
            self._chk_autoscroll.setChecked(
                value >= self._log_view.verticalScrollBar().maximum() - 1
            )

    def _scroll_log_bottom(self):
        self._chk_autoscroll.setChecked(True)
        sb = self._log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _show_log(self, text=None, *, delta=None, seek=False):
        view = self._log_view
        sb = view.verticalScrollBar()
        old = sb.value()
        follow = self._chk_autoscroll.isChecked() and old >= sb.maximum() - 2
        first = view.firstVisibleBlock().blockNumber()
        old_count = view.document().blockCount()
        horiz = view.horizontalScrollBar().value()
        self._updating_log = True
        try:
            if delta is None:
                if text != view.toPlainText():
                    view.setPlainText(text)
            elif delta:
                cur = QTextCursor(view.document())
                cur.movePosition(QTextCursor.End)
                cur.insertText(delta)
                dropped = max(
                    0, old_count + delta.count("\n") - view.document().blockCount()
                )
                old = max(0, first - dropped) if dropped else old
            if follow:
                sb.setValue(sb.maximum())
            else:
                sb.setValue(min(old, sb.maximum()))
            view.horizontalScrollBar().setValue(horiz)
            self._find_displayed(seek=seek,delta=delta)
        finally:
            self._updating_log = False

    def _refresh_log(self, *, force=False):
        if force:
            self._log_request += 1
        if self._reading is self._monitor:
            self._log_last_len = -1
            return
        delta, total, reset = self._monitor.consume_log_delta()
        if reset:
            self._log_index = None
            self._log_request += 1
        if not force and not reset and not delta and total == self._log_last_len:
            return
        self._log_last_len = total
        mode = self._log_mode
        query = (
            self._log_search.text().strip().lower()
            if self._filter_kind.currentIndex() == 0
            else ""
        )
        raw = mode == "all" and not query
        append = (
            not force
            and not reset
            and raw
            and self._log_rendered_mode == "all"
            and not self._log_rendered_query
            and self._log_appended_chars > 0
            and delta
            and len(delta) <= 200000
            and self._log_view.document().characterCount() + len(delta) <= MAX_CHARS
        )
        if append:
            if getattr(self, "_ends_cr", False) and delta.startswith("\n"):
                delta = delta[1:]
            if delta:
                self._ends_cr = delta.endswith("\r")
            self._show_log(delta=delta.replace("\r\n", "\n").replace("\r", "\n"))
            self._log_appended_chars = total
            return
        if not raw and (total > MAX_CHARS or self._monitor.offset > MAX_CHARS):
            self._search_history(query)
            return
        full = self._monitor.tail_text
        self._ends_cr = full.endswith("\r")
        shown = (
            trimmed(full, getattr(self._monitor, "tail_partial", False))
            if raw
            else trimmed(
                "\n".join(
                    deque(filtered(full.splitlines(), mode, query), maxlen=MAX_BLOCKS)
                )
            )
        )
        self._log_rendered_mode, self._log_rendered_query = mode, query
        self._log_appended_chars = total if raw else 0
        self._show_log(shown, seek=force)

    def _search_history(self, query):
        """Stream the original file on demand, never queue a scan per keystroke."""
        from PySide6.QtCore import QTimer
        from shiboken6 import isValid

        if self._search_active:
            self._search_again = True
            return
        token, monitor, mode = self._log_request, self._monitor, self._log_mode

        def start():
            if (
                not isValid(self)
                or self._closed
                or token != self._log_request
                or self._monitor is not monitor
            ):
                return
            if self._search_active:
                self._search_again = True
                return
            self._search_again = False
            self._search_active = True
            end = monitor.offset
            generation=monitor.revision
            encoding = monitor._encoding or "utf-8"
            previous = getattr(self, "_log_index", None)

            def stale():
                return (
                    self._closed
                    or token != self._log_request
                    or self._monitor is not monitor or monitor.revision!=generation
                )

            def scan():
                return scan_log(
                    monitor.path, encoding, end, mode, query, previous, stale
                )

            def ready(result, err):
                self._search_active = False
                if not isValid(self) or self._closed:
                    return
                if self._managed and (not self._presented or self._active_tab != "log"):
                    self._display_dirty = True
                    self._log_last_len = -1
                    return
                if not stale() and result and not err:
                    self._log_index = result
                    self._log_rendered_mode, self._log_rendered_query = mode, query
                    self._log_appended_chars = 0
                    self._show_log(trimmed(result.text()), seek=True)
                if err:
                    self._log_index = None
                    self._log_last_len = -1
                if not self._log_debounce.isActive() and (
                    self._search_again or stale() or monitor.offset > end
                ):
                    self._refresh_log(force=True)

            run_in_background(scan, on_done=ready)

        QTimer.singleShot(100, self, start)
