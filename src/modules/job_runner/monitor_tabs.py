"""Tab host for existing ORCA monitor pages; the readers always belong to the pages."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from core import ui_tokens as T
from core.i18n import tr
from .monitor_icons import icon, tool

_MIN_PAGE = QSize(880, 570)


class TaskBar(QTabBar):
    """Dragging within a strip reorders. Releasing outside hands the same page to a new host."""

    dropped = Signal(int, QPoint)

    def __init__(self, parent):
        super().__init__(parent)
        self.setExpanding(False)
        self.setDrawBase(False)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideRight)
        self.setMovable(True)
        self.setIconSize(QSize(15, 15))
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.setMinimumWidth(65)
        self.setStyleSheet(f"""
            QTabBar {{background:transparent; border:none;}}
            QTabBar::tab {{background:transparent;color:{T.TEXT_2};
                height:33px;padding:0 7px 0 10px;margin-right:2px;
                border:1px solid transparent;border-top:2px solid transparent;
                border-bottom:none;border-top-left-radius:8px;border-top-right-radius:8px;
                font-size:12px;}}
            QTabBar::tab:hover {{background:{T.HOVER}; color:{T.TEXT};}}
            QTabBar::tab:selected {{background:{T.SURFACE}; color:{T.TEXT};font-weight:600;
                border-color:{T.LINE};border-top-color:{T.ACCENT};}}
            QTabBar QToolButton {{background:{T.CHROME};border:none;}}
        """)
        self._pressed = None
        self._dragging = False
        self._ghost = None
        self._wheel = 0
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def tabSizeHint(self, index):
        size = super().tabSizeHint(index)
        size.setWidth(min(225, max(120, size.width() + 5)))
        return size

    def minimumTabSizeHint(self, index):
        return self.tabSizeHint(index)

    def index(self, uid):
        return next((i for i in range(self.count()) if self.tabData(i) == uid), -1)

    def ids(self):
        return [self.tabData(i) for i in range(self.count())]

    def step(self, direction):
        if self.count():
            self.setCurrentIndex((self.currentIndex() + direction) % self.count())

    def wheelEvent(self, event):
        delta = event.angleDelta()
        pixels = event.pixelDelta()
        if not pixels.isNull():
            self._wheel += 4 * (pixels.x() or pixels.y())
        else:
            self._wheel += delta.x() or delta.y()
        if abs(self._wheel) >= 120:
            self.step(-1 if self._wheel > 0 else 1)
            self._wheel = 0
        event.accept()

    def mousePressEvent(self, event):
        self._clear_drag()
        index = self.tabAt(event.position().toPoint())
        if index >= 0 and event.button() == Qt.LeftButton:
            self._pressed = (self.tabData(index), event.globalPosition().toPoint())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pressed and event.buttons() & Qt.LeftButton:
            uid, origin = self._pressed
            mouse = event.globalPosition().toPoint()
            if (mouse - origin).manhattanLength() >= QApplication.startDragDistance():
                self._dragging = True
            if self._dragging and not self.rect().adjusted(-8, -14, 8, 14).contains(
                event.position().toPoint()
            ):
                if self._ghost is None:
                    label = QLabel(self, Qt.ToolTip | Qt.FramelessWindowHint)
                    label.setAttribute(Qt.WA_TransparentForMouseEvents)
                    label.setAttribute(Qt.WA_ShowWithoutActivating)
                    label.setTextFormat(Qt.PlainText)
                    label.setText(
                        label.fontMetrics().elidedText(
                            self.tabText(self.index(uid)), Qt.ElideRight, 260
                        )
                    )
                    label.setStyleSheet(
                        f"background:{T.SURFACE};color:{T.TEXT};border:1px solid {T.ACCENT_BORDER};"
                        "padding:6px 10px;border-radius:6px;"
                    )
                    label.adjustSize()
                    self._ghost = label
                self._ghost.move(mouse + QPoint(12, 14))
                self._ghost.show()
                return
            if self._ghost:
                self._ghost.hide()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        point = event.globalPosition().toPoint()
        uid = self._pressed[0] if self._pressed else None
        drop = self._dragging and event.button() == Qt.LeftButton
        super().mouseReleaseEvent(event)
        self._clear_drag()
        if drop and uid is not None and self.index(uid) >= 0:
            self.dropped.emit(uid, point)

    def _clear_drag(self):
        if self._ghost:
            self._ghost.hide()
            self._ghost.deleteLater()
            self._ghost = None
        self._pressed = None
        self._dragging = False

    def hideEvent(self, event):
        self._clear_drag()
        super().hideEvent(event)


class _Pane(QScrollArea):
    """Small screens may scroll instead of squeezing the six charts."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setMinimumSize(125, 160)
        self.stack = QStackedWidget()
        self.stack.setMinimumSize(_MIN_PAGE)
        self.setWidget(self.stack)

    def sizeHint(self):
        return _MIN_PAGE

    def minimumSizeHint(self):
        return QSize(125, 160)


class MonitorWindow(QMainWindow):
    """A window is a view. Close/minimize stows it; the tab close action ends one reader."""

    def __init__(self, hub):
        # A native owned window stays above its owner on Windows, even
        # without WindowStaysOnTopHint. The hub already manages its lifetime.
        super().__init__(None, Qt.Window)
        hub.owner.destroyed.connect(self.deleteLater)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.hub = hub
        self._retiring = False
        self.pair = None
        self.loan = None
        self.lent = 0
        self._normal_size = None
        self.setObjectName("monitorTaskWindow")
        self.setAcceptDrops(hub._add_outputs is not None)
        self.setWindowIcon(hub.owner.windowIcon())
        # Match the existing viewer's minimum on ordinary screens. Allow
        # scrolling on smaller desktops and in the two independent panes.
        space = hub.owner.screen().availableGeometry()
        self.setMinimumSize(
            min(880, max(460, space.width() - 18)), min(610, max(390, space.height() - 42))
        )
        self.resize(min(1166, space.width() - 18), min(703, space.height() - 42))
        content = QWidget(self)
        self.setCentralWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        strip = self.strip = QFrame(content)
        strip.setObjectName("monitorTaskStrip")
        strip.setStyleSheet(
            f"QFrame#monitorTaskStrip {{background:{T.CHROME}; border-bottom:1px solid {T.LINE};}}"
        )
        bar = QHBoxLayout(strip)
        bar.setContentsMargins(9, 4, 9, 0)
        bar.setSpacing(5)
        self.tabs = TaskBar(strip)
        bar.addWidget(self.tabs, 0, Qt.AlignBottom)
        self._single_add=tool(strip,"plus",tr("新增监控"))
        self._single_tasks=tool(strip,"list",tr("管理监控任务"))
        self._single_add.clicked.connect(self._add)
        self._single_tasks.clicked.connect(self._single_options)
        self._single_add.hide()
        self._single_tasks.hide()
        self.plus = tool(strip, "plus", tr("新增监控"))
        self.plus.clicked.connect(self._add)
        bar.addWidget(self.plus)
        bar.addStretch(1)

        def control(glyph, handler):
            btn = QPushButton(strip)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setIcon(icon(glyph))
            btn.setFixedHeight(29)
            btn.setStyleSheet(f"""QPushButton {{ padding:2px 8px; background:transparent; color:{T.TEXT_2};
                border:1px solid transparent;border-radius:6px; font-size:12px;}}
                QPushButton:hover {{background:{T.SURFACE};color:{T.ACCENT};border-color:{T.LINE_STRONG};}}
                QPushButton:disabled {{color:{T.TEXT_3};}}""")
            btn.clicked.connect(handler)
            bar.addWidget(btn)
            return btn

        self.compare_button = control("split", self._compare_menu)
        self.all_button = control("list", self._all_menu)
        self.stow_button = control("collapse", self.stow)
        root.addWidget(strip)
        self.note = QFrame(content)
        self.note.setStyleSheet(f"QFrame {{background:{T.ACCENT_SOFT};color:{T.TEXT_2};border:none;}}")
        notice = QHBoxLayout(self.note)
        notice.setContentsMargins(14, 3, 12, 3)
        self.note_text = QLabel(self.note)
        self.note_text.setWordWrap(True)
        self.separate = QPushButton(self.note)
        self.separate.setCursor(Qt.PointingHandCursor)
        self.separate.setStyleSheet(
            f"QPushButton {{color:{T.ACCENT};padding:3px 8px;background:transparent;border:none;}}"
        )
        self.separate.clicked.connect(self._separate_second)
        notice.addWidget(self.note_text, 1)
        notice.addWidget(self.separate)
        self.note.hide()
        root.addWidget(self.note)
        self.split = QSplitter(Qt.Horizontal, content)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(5)
        self.split.setStyleSheet(
            f"QSplitter::handle {{background:{T.LINE};}} QSplitter::handle:hover {{background:{T.ACCENT_BORDER};}}"
        )
        self.primary = _Pane(self.split)
        self.secondary = _Pane(self.split)
        self.secondary.hide()
        self.split.addWidget(self.primary)
        self.split.addWidget(self.secondary)
        self.split.splitterMoved.connect(self._fit_pair)
        root.addWidget(self.split, 1)
        self.tabs.currentChanged.connect(self._selected)
        self.tabs.tabBarClicked.connect(self._clicked)
        self.tabs.tabMoved.connect(self._reordered)
        self.tabs.dropped.connect(self._drop)
        self.tabs.customContextMenuRequested.connect(self._context)
        for seq, fn in (
            ("Ctrl+Tab", lambda: self.tabs.step(1)),
            ("Ctrl+Shift+Tab", lambda: self.tabs.step(-1)),
            ("Ctrl+W", self._close_active),
            ("Ctrl+O", self._add),
        ):
            QShortcut(QKeySequence(seq), self, activated=fn)
        self.retranslate()

    @property
    def current(self):
        return self.tabs.tabData(self.tabs.currentIndex()) if self.tabs.count() else None

    def _add(self):
        self.hub.open_new(self)

    @staticmethod
    def _dropped_outputs(event):
        mime = event.mimeData()
        paths = [u.toLocalFile() for u in mime.urls()] if mime.hasUrls() else []
        if paths and all(p and Path(p).suffix.casefold() in (".out", ".log") for p in paths):
            return paths
        return []

    def dragEnterEvent(self, event):
        if self._dropped_outputs(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = self._dropped_outputs(event)
        if paths and all(Path(p).is_file() for p in paths):
            event.acceptProposedAction()
            self.hub.open_new(self, paths)
        else:
            event.ignore()

    def _close_active(self):
        if self.current is not None:
            self.hub.close_task(self.current)

    def retranslate(self):
        self._tab_visibility()
        self.plus.setToolTip(tr("新增监控 (Ctrl+O)，也可拖入 .out 或 .log 文件"))
        self.plus.setAccessibleName(self.plus.toolTip())
        self.note_text.setText(tr("并排宽度不足，可横向滚动或将第二个任务移到独立窗口。"))
        self.separate.setText(tr("独立窗口"))
        self._update_controls()
        for uid in self.tabs.ids():
            self.tab_changed(self.hub.items[uid])

    def _update_controls(self):
        short = self.width() < 835
        titles = (
            (self.compare_button, tr("退出并排") if self.pair else tr("并排查看")),
            (self.all_button, tr("全部任务") + "  " + str(len(self.hub.items))),
            (self.stow_button, tr("收起到左侧")),
        )
        for button, label in titles:
            if short and button is self.all_button:
                button.setText(str(len(self.hub.items)))
            else:
                button.setText(label if not short else "")
            button.setAccessibleName(label)
            button.setToolTip(label)
        self.compare_button.setEnabled(len(self.hub.items) > 1)
        self.compare_button.setIcon(icon("split", T.ACCENT if self.pair else T.TEXT_2))
        self._title()

    def _title(self):
        # Only the active sheet (single) or the task tabs (multiple) name the file.
        label=tr("计算监控")
        if self.windowTitle()!=label:
            self.setWindowTitle(label)

    def _single_options(self):
        if self.tabs.count()!=1:
            return
        menu=QMenu(self)
        btn=self._single_tasks
        if len(self.hub.items)>1:
            menu.addAction(tr("全部任务"),lambda:self._choices(btn))
            menu.addAction(tr("并排查看"),lambda:self._choices(btn,self.current))
            uid = self.current
            target = next((w for w in self.hub.windows if w is not self and w.tabs.count()), None)
            if target is not None:
                def join():
                    if target in self.hub.windows and self.current == uid and uid in self.hub.items:
                        self.hub.move(uid, target, 0)
                menu.addAction(tr("合并到另一个监控窗口"), join)
            menu.addSeparator()
        menu.addAction(tr("收起到左侧"),self.stow)
        menu.addAction(tr("关闭此监控，计算继续"),self._close_active)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _detach_tools(self):
        for btn in (self._single_add,self._single_tasks):
            if btn.parentWidget() is not self.strip:
                btn.hide()
                btn.setParent(self.strip)

    def _tab_visibility(self):
        multiple=self.tabs.count()>1
        self.tabs.setVisible(multiple)
        self.strip.setVisible(multiple)
        if multiple:
            self._detach_tools()
        for uid in self.tabs.ids():
            entry=self.hub.items.get(uid)
            if entry:
                page=entry.session
                if not multiple:
                    for btn,label in ((self._single_add,tr("新增监控")),(self._single_tasks,tr("管理监控任务"))):
                        btn.setToolTip(label)
                        btn.setAccessibleName(label)
                        if btn.parentWidget() is not page._hdr_right_wrap:
                            page._hdr_right_layout.addWidget(btn)
                        btn.show()
                page.set_name_in_tabs(multiple)

    def tab_changed(self, entry):
        index = self.tabs.index(entry.uid)
        if index < 0:
            return
        name = entry.caption.replace("&", "&&")
        if self.tabs.tabText(index) != name:
            self.tabs.setTabText(index, name)
        mark = icon(entry.reading.state)
        if self.tabs.tabIcon(index).cacheKey() != mark.cacheKey():
            self.tabs.setTabIcon(index, mark)
        self.tabs.setTabToolTip(index, entry.tooltip)
        self.tabs.setAccessibleTabName(index, entry.caption + " · " + entry.reading.label)
        closer = self.tabs.tabButton(index, QTabBar.RightSide)
        tip = tr("关闭此监控，计算继续")
        closer.setToolTip(tip)
        closer.setAccessibleName(tip + " · " + entry.caption)
        self._title()

    def insert(self, entry, index=-1, *, select=True):
        page = entry.session
        entry.home = self
        with QSignalBlocker(self.tabs):
            index = self.tabs.insertTab(
                index, icon(entry.reading.state), entry.caption.replace("&", "&&")
            )
            self.tabs.setTabData(index, entry.uid)
            btn = tool(self.tabs, "close", tr("关闭此监控，计算继续"), small=True)
            btn.clicked.connect(lambda _checked=False, uid=entry.uid: self.hub.close_task(uid))
            self.tabs.setTabButton(index, QTabBar.RightSide, btn)
            if select or self.tabs.count() == 1:
                self.tabs.setCurrentIndex(index)
        self.primary.stack.addWidget(page)
        self._tab_visibility()
        self.tab_changed(entry)
        if select or self.tabs.count() == 1:
            self._selected(index)
        else:
            self._sync_presented()

    def take(self, entry):
        self._detach_tools()
        uid = entry.uid
        if self.pair and uid in self.pair:
            self.exit_compare(moving=uid)
        page = entry.session
        page.present(False)
        self._stash_scroll(uid)
        queued = self.tabs.index(uid)
        with QSignalBlocker(self.tabs):
            self.tabs.removeTab(queued)
        self.primary.stack.removeWidget(page)
        self._tab_visibility()
        if self.tabs.count():
            self._selected(self.tabs.currentIndex())
        else:
            self.hide()

    def _stash_scroll(self, uid):
        if uid in self.hub.items:
            page = self.hub.items[uid].session
            for pane in (self.primary, self.secondary):
                if pane.stack.currentWidget() is page:
                    self.hub.items[uid].scroll = (
                        pane.horizontalScrollBar().value(),
                        pane.verticalScrollBar().value(),
                    )

    def _place_page(self, pane, entry):
        old = pane.stack.currentWidget()
        if old is not None and old is not entry.session:
            self._stash_scroll(getattr(old, "_monitor_id", None))
        pane.stack.setCurrentWidget(entry.session)
        x, y = entry.scroll
        pane.horizontalScrollBar().setValue(x)
        pane.verticalScrollBar().setValue(y)

    def _selected(self, index):
        if index < 0:
            return
        uid = self.tabs.tabData(index)
        if uid not in self.hub.items:
            return
        if self.pair and uid not in self.pair:
            self.exit_compare(select_first=False)
        if not self.pair:
            self._place_page(self.primary, self.hub.items[uid])
        self._sync_presented()
        self._title()
        if self.isVisible() and not self.isMinimized() and not self.hub.moving:
            self.hub.viewed(uid)

    def _clicked(self, index):
        if index >= 0 and self.tabs.tabData(index) == self.current:
            self.hub.viewed(self.current)

    def _reordered(self, *_):
        self.hub.reorder(self)

    def _sync_presented(self):
        if self._retiring:
            return
        current = self.current
        visible = set(self.pair or (current,)) if self.isVisible() and not self.isMinimized() else set()
        for uid in self.tabs.ids():
            entry = self.hub.items.get(uid)
            if entry:
                entry.session.enable_chart_shortcuts(uid == current)
                entry.session.present(uid in visible)

    def reveal(self, uid, *, activate=True):
        index = self.tabs.index(uid)
        if index < 0:
            return
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.tabs.setCurrentIndex(index)
        if not self.isVisible():
            self.show()
        self._sync_presented()
        if activate:
            self.raise_()
            self.activateWindow()
            self.hub.viewed(uid)

    def stow(self):
        self.hub.interactions+=1
        focused = self.isActiveWindow() or self.isMinimized()
        self.hide()
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        owner = self.hub.owner
        if (
            focused
            and owner.isVisible()
            and not owner.isMinimized()
            and not any(w.isVisible() for w in self.hub.windows if w is not self)
        ):
            owner.activateWindow()

    def showEvent(self, e):
        super().showEvent(e)
        self._sync_presented()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._sync_presented()

    def changeEvent(self, e):
        super().changeEvent(e)
        if not hasattr(self, "tabs") or self._retiring:
            return
        if e.type() == QEvent.WindowStateChange and self.isMinimized():
            QTimer.singleShot(0, self, self._after_minimize)
        elif e.type() == QEvent.ActivationChange and self.isActiveWindow() and self.current is not None:
            self.hub.viewed(self.current)

    def _after_minimize(self):
        if self.isMinimized() and not self._retiring:
            self.stow()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "all_button"):
            self._update_controls()
            self._fit_pair()

    def closeEvent(self, e):
        if not self._retiring and self.tabs.count():
            e.ignore()
            self.stow()
            return
        super().closeEvent(e)

    def retire(self):
        self._retiring = True
        QApplication.instance().removeEventFilter(self)
        self.hide()
        self.deleteLater()

    def _context(self, pos):
        i = self.tabs.tabAt(pos)
        if i >= 0:
            self.hub.task_menu(self.tabs.tabData(i), self.tabs.mapToGlobal(pos))

    def _drop(self, uid, point):
        if uid not in self.hub.items:
            return
        for host in self.hub.windows:
            if host is self or not host.isVisible() or host.isMinimized():
                continue
            strip = host.strip
            if not strip.isVisible() and host.current in self.hub.items:
                strip = self.hub.items[host.current].session._hdr_frame
            if strip.rect().adjusted(0, -5, 0, 5).contains(strip.mapFromGlobal(point)):
                index = host.tabs.tabAt(host.tabs.mapFromGlobal(point)) if host.tabs.isVisible() else 0
                self.hub.move(uid, host, index)
                return
        if not self.frameGeometry().contains(point):
            if self.tabs.count() > 1:
                self.hub.detach(uid, point)
            elif not self.isMaximized():
                self.place_near(point)

    def place_near(self, point):
        screen = QGuiApplication.screenAt(point) or self.hub.owner.screen()
        area = screen.availableGeometry().adjusted(5, 5, -5, -5)
        self.resize(self.size().boundedTo(area.size() - QSize(16, 40)))
        frame = self.frameGeometry()
        x = max(area.left(), min(point.x() - 100, area.right() - frame.width()))
        y = max(area.top(), min(point.y() - 37, area.bottom() - frame.height()))
        self.move(x, y)

    def _choices(self, button, exclude=None):
        menu = QMenu(self)
        for uid in self.hub.order:
            if uid == exclude:
                continue
            entry = self.hub.items[uid]
            label = "   ·   ".join((entry.caption, entry.source, entry.reading.label))
            label = menu.fontMetrics().elidedText(
                label, Qt.ElideMiddle, min(520, int(self.screen().availableGeometry().width() * 0.7))
            )
            action = menu.addAction(icon(entry.reading.state), label.replace("&", "&&"))
            action.setToolTip(entry.tooltip)
            if exclude is None:
                action.setCheckable(True)
                action.setChecked(uid == self.current)
                action.triggered.connect(lambda _=False, k=uid: self.hub.activate(k))
            else:
                action.triggered.connect(lambda _=False, k=uid: self.compare(k))
        menu.setToolTipsVisible(True)
        menu.setStyleSheet("QMenu { menu-scrollable: 1; }")
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _all_menu(self):
        self._choices(self.all_button)

    def _compare_menu(self):
        if self.pair:
            self.exit_compare()
        elif self.current is not None:
            self._choices(self.compare_button, self.current)

    def compare(self, uid):
        """Compare existing pages. Borrowed pages return to their previous window."""
        if uid not in self.hub.items or uid == self.current:
            return
        if self.pair:
            self.exit_compare()
        first = self.current
        if first is None or uid == first:
            return
        entry = self.hub.items[uid]
        if entry.home is not self:
            other = entry.home
            if other.pair:
                other.exit_compare()
                other = entry.home
            if other is not self:
                other.lent += 1
                self.loan = (other, other.tabs.index(uid), other.isVisible(), other.current)
                self.hub.move(uid, self, activate=False)
        self.pair = (first, uid)
        self.primary.stack.removeWidget(entry.session)
        self.secondary.stack.addWidget(entry.session)
        self.secondary.show()
        self._place_page(self.secondary, entry)
        if not self.isMaximized():
            self._normal_size = self.geometry()
            bounds = self.screen().availableGeometry().adjusted(8, 34, -8, -8)
            target = min(bounds.width(), max(self.width(), 2 * _MIN_PAGE.width() + 10))
            height = min(bounds.height(), max(self.height(), 700))
            x = max(
                bounds.left(), min(self.x() + (self.width() - target) // 2, bounds.right() - target)
            )
            y = max(bounds.top(), min(self.geometry().y(), bounds.bottom() - height))
            self.setGeometry(x, y, target, height)
        self.split.setSizes([self.width() // 2, self.width() // 2])
        QApplication.instance().installEventFilter(self)
        self._update_controls()
        self._fit_pair()
        self._sync_presented()

    def _fit_pair(self, *_):
        if self.pair:
            self.note.setVisible(
                self.width() < 2 * _MIN_PAGE.width() + self.split.handleWidth()
                or min(self.split.sizes()) < _MIN_PAGE.width()
            )

    def eventFilter(self, obj, event):
        if self.pair and event.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget):
            for uid, pane in zip(self.pair, (self.primary, self.secondary)):
                if pane.isAncestorOf(obj) and self.current != uid:
                    self.tabs.setCurrentIndex(self.tabs.index(uid))
                    break
        return False

    def _separate_second(self):
        if self.pair:
            self.hub.detach(self.pair[1])

    def exit_compare(self, *, select_first=True, moving=None):
        if not self.pair:
            return
        QApplication.instance().removeEventFilter(self)
        first, second = self.pair
        loan = self.loan
        self.pair = self.loan = None
        self._stash_scroll(second)
        other = self.hub.items[second].session
        self.secondary.stack.removeWidget(other)
        self.primary.stack.addWidget(other)
        self.secondary.hide()
        self.note.hide()
        if self._normal_size and not self.isMaximized():
            screen = self.screen().availableGeometry()
            bounds = QRect(self._normal_size)
            if not screen.intersects(bounds):
                bounds.moveCenter(screen.center())
            self.setGeometry(bounds)
        self._normal_size = None
        if select_first:
            self.tabs.setCurrentIndex(self.tabs.index(first))
        if loan:
            host, index, visible, old = loan
            if moving != second:
                self.hub.move(second, host, index, activate=False)
                if old in host.tabs.ids():
                    host.tabs.setCurrentIndex(host.tabs.index(old))
                if visible and self.isVisible():
                    host.setAttribute(Qt.WA_ShowWithoutActivating)
                    host.show()
                    host.setAttribute(Qt.WA_ShowWithoutActivating, False)
            host.lent -= 1
            self.hub.retire_empty(host)
        self._update_controls()
        self._sync_presented()
        if select_first and self.isVisible():
            self.hub.viewed(first)
