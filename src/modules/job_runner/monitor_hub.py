"""One registry per main window for local jobs, scheduler jobs and SSH output mirrors."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QObject, QPoint
from PySide6.QtWidgets import QMenu
from shiboken6 import isValid

from core import i18n
from core.i18n import tr
from .monitor_dock import MonitorDock
from .monitor_icons import icon
from .monitor_tabs import MonitorWindow
from .task_status import Reading, distinguish, local_key, location, reading, ssh_key, task_name


@dataclass
class Task:
    uid: int
    session: object
    home: MonitorWindow
    reading: Reading
    caption: str
    source: str = ""
    path: str = ""
    pinned: bool = False
    unread: bool = False
    failure: tuple | None = None
    scroll: tuple = (0, 0)

    @property
    def tooltip(self):
        state = self.reading
        job = getattr(self.session, "_queue_job_id", "")
        origin = self.source + ("  #" + job if job else "")
        parts = [self.caption, origin, self.path]
        parts.append(" · ".join(filter(None, (state.label, state.phase, state.value, state.secondary))))
        if state.state == "unknown" and state.secondary and not state.secondary.startswith("#"):
            parts.append(tr("上次有效更新 {time}", time=state.secondary))
        if state.reason:
            parts.append(state.reason)
        return "\n".join(escape(v) for v in parts)


class MonitorHub(QObject):
    def __init__(self, owner, host, button, *, add_task, on_release, add_outputs=None):
        super().__init__(owner)
        self.owner = owner
        self.items = {}
        self.order = []
        self.windows = []
        self.last = None
        self.interactions = 0
        self.moving = 0
        self._seq = 0
        self._closed = False
        self._new = add_task
        self._add_outputs = add_outputs
        self._on_release = on_release
        self._destination = None
        # A closed monitoring tab owns neither a timer nor a file reader. Keep
        # only the handle of a still-running launch to block accidental restarts.
        self._launches = {}
        self.dock = MonitorDock(self, host, button)
        i18n.register_listener(self.retranslate)
        self.destroyed.connect(lambda: i18n.unregister_listener(self.retranslate))

    def _new_window(self):
        win = MonitorWindow(self)
        self.windows.append(win)
        return win

    @property
    def main(self):
        return next((win for win in self.windows if win.tabs.count()), None)

    def find_local(self, path, scheduled=None):
        requested = local_key(path)
        for entry in self.items.values():
            page = entry.session
            if page.remote is not None or page._closed:
                continue
            if scheduled is not None and page._scheduled is scheduled:
                return entry
            if local_key(page.output_path) == requested:
                return entry
        return None

    def running_launch(self, path):
        for k, (proc, _) in list(self._launches.items()):
            if proc.poll() is not None:
                self._launches.pop(k)
        return self._launches.get(local_key(path))

    def find_remote(self, profile, path, job_id=""):
        requested = ssh_key(profile, path)
        for entry in self.items.values():
            page = entry.session
            remote = page.remote
            if remote is None or page._closed:
                continue
            existing = getattr(page, "_queue_job_id", "")
            if job_id and existing and existing != job_id:
                continue
            if ssh_key(remote.profile, remote.path) == requested:
                return entry
        return None

    def open_new(self, window=None, paths=()):
        self.dock.close_overview()
        self._destination = window
        try:
            if paths and self._add_outputs is not None:
                self._add_outputs(paths)
            else:
                self._new()
        finally:
            self._destination = None

    def remember_launch(self,output,process,started):
        self._launches[local_key(output)]=(process,started)

    def add(self, page, *, activate=True, destination=None):
        target=destination if destination in self.windows else self._destination
        win=target if target in self.windows else self.main
        if not win:
            win = self._new_window()
        if win.pair:
            win.exit_compare()
        self._seq += 1
        uid = page._monitor_id = self._seq
        entry = Task(uid, page, win, reading(page), task_name(page))
        entry.source, entry.path = location(page)
        self.items[uid] = entry
        self.order.append(uid)
        page.monitor_updated.connect(self._updated)
        page.monitor_closed.connect(self._remove)
        win.insert(entry, select=activate)
        if activate:
            self._refresh_names()
            self.activate(uid)
        page.begin_monitoring()
        self._update(entry)
        return entry

    def finish_batch(self, page):
        self._refresh_names()
        if page is not None:
            self.activate(page._monitor_id)

    def _refresh_names(self):
        names = distinguish(e.session for e in self.items.values())
        for e in self.items.values():
            e.caption = names[e.session]
            e.source, e.path = location(e.session)
            if e.session._full_job_name != e.caption:
                e.session._full_job_name = e.caption
                e.session._relayout_header()
            e.session._lbl_job_name.setToolTip(escape(e.path))
            e.home.tab_changed(e)
        for w in self.windows:
            w._update_controls()
        self.dock.refresh()

    def reorder(self, window):
        ids = window.tabs.ids()
        ordered = iter(ids)
        members = set(ids)
        self.order = [next(ordered) if k in members else k for k in self.order]
        self.dock.refresh()

    def _updated(self):
        uid = getattr(self.sender(), "_monitor_id", None)
        if not self._closed and uid in self.items:
            self._update(self.items[uid])

    def _update(self, entry):
        page = entry.session
        now = reading(page)
        source, path = location(page)
        renamed = entry.path != path
        snap = page._last_snap
        job_id = getattr(page, "_queue_job_id", None)
        failure = (
            (job_id,) if job_id else (snap.get("file_revision"), snap.get("job"), page._started_at)
        )
        if (
            now == entry.reading
            and not renamed
            and entry.source == source
            and (now.state != "failed" or entry.failure == failure)
        ):
            return
        was_unread = entry.unread
        entry.reading = now
        entry.source, entry.path = source, path
        if now.state == "failed":
            if entry.failure != failure:
                entry.failure = failure
                entry.unread = not (
                    entry.home.isActiveWindow() and entry.home.current == entry.uid and page._presented
                )
        elif now.state in ("running", "queued", "done") or entry.failure and entry.failure != failure:
            entry.failure = None
            entry.unread = False
        if renamed:
            self._refresh_names()
        else:
            entry.home.tab_changed(entry)
            self.dock.changed(entry.uid)
            if was_unread != entry.unread:
                self.dock.update_badge()

    def retranslate(self):
        if not self._closed:
            for entry in self.items.values():
                entry.reading = reading(entry.session)
            for window in self.windows:
                window.retranslate()
            self._refresh_names()

    def viewed(self, uid):
        if uid not in self.items or self.moving or self._closed:
            return
        old = self.last
        if uid!=old:
            self.interactions+=1
        self.last = uid
        entry = self.items[uid]
        if entry.unread:
            entry.unread = False
            self.dock.update_badge()
        self.dock.changed(uid)
        if old != uid:
            self.dock.changed(old)

    def activate(self, uid=None):
        if not self.order:
            return False
        if uid is None:
            uid = self.last if self.last in self.items else self.order[0]
        if uid not in self.items:
            return False
        self.dock.close_overview()
        self.items[uid].home.reveal(uid)
        return True

    def pin(self, uid):
        if uid in self.items:
            e = self.items[uid]
            e.pinned = not e.pinned
            self.dock.refresh()

    def close_task(self, uid):
        e = self.items.get(uid)
        if e is not None:
            e.session.close()

    def _remove(self):
        page = self.sender()
        uid = getattr(page, "_monitor_id", None)
        if uid not in self.items:
            return
        entry = self.items[uid]
        host = entry.home
        if not self._closed and page.is_inp and page._is_running():
            self._launches[local_key(page.output_path)] = (page._proc, page._started_at)
        if not self._closed:
            host.take(entry)
        self.items.pop(uid)
        self.order.remove(uid)
        if self.last == uid:
            self.last = host.current if host.current in self.items else next(iter(self.order), None)
        self._on_release(page)
        page.deleteLater()
        if not self._closed:
            self.retire_empty(host)
            self._refresh_names()

    def retire_empty(self, host):
        if host in self.windows and not host.tabs.count() and not host.lent:
            self.windows.remove(host)
            host.retire()

    def move(self, uid, host, index=-1, *, activate=True):
        if uid not in self.items or host not in self.windows:
            return
        entry = self.items[uid]
        old = entry.home
        if old is host:
            if index >= 0:
                host.tabs.moveTab(host.tabs.index(uid), index)
            if activate:
                self.activate(uid)
            return
        self.moving += 1
        try:
            if host.pair:
                host.exit_compare()
            old.take(entry)
            host.insert(entry, index, select=activate)
            self.retire_empty(old)
            self.reorder(host)
            self._refresh_names()
        finally:
            self.moving -= 1
        if activate:
            self.activate(uid)

    def detach(self, uid, point=None):
        if uid not in self.items:
            return None
        old = self.items[uid].home
        if old.tabs.count() < 2:
            self.activate(uid)
            return old
        if point is None:
            point = old.frameGeometry().topLeft() + QPoint(148, 83)
        new = self._new_window()
        new.place_near(point)
        self.move(uid, new)
        return new

    def show_log(self, uid):
        if self.activate(uid):
            self.items[uid].session._switch_view("log")

    def task_menu(self, uid, point):
        if uid not in self.items:
            return
        e = self.items[uid]
        menu = QMenu(self.owner)

        def item(glyph, label, callback):
            action = menu.addAction(icon(glyph), label)
            action.triggered.connect(lambda checked=False: callback() if uid in self.items else None)

        item("restore", tr("恢复监控窗口"), lambda: self.activate(uid))
        item("list", tr("查看实时日志"), lambda: self.show_log(uid))
        item(
            "pinned" if e.pinned else "pin",
            tr("取消固定") if e.pinned else tr("固定到迷你监控"),
            lambda: self.pin(uid),
        )
        if e.home.tabs.count() > 1:
            item("detach", tr("移到独立窗口"), lambda: self.detach(uid))
        other = next((w for w in self.windows if w is not e.home and w.tabs.count()), None)
        if other:
            item("join", tr("合并到另一个监控窗口"), lambda: self.move(uid, other))
        menu.addSeparator()
        item("close", tr("关闭此监控，计算继续"), lambda: self.close_task(uid))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(point)

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        i18n.unregister_listener(self.retranslate)
        self.dock.dispose()
        for e in list(self.items.values()):
            if isValid(e.session):
                e.session.close()
        for w in list(self.windows):
            w.retire()
        self.windows.clear()
        self._launches.clear()
