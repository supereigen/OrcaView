"""Main-window monitor affordances. These are overlays, never canvas layout items."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from core import ui_tokens as T
from core.i18n import get_language, tr
from .monitor_icons import COLORS, icon, paint_mark, tool


class _Badge(QWidget):
    """Paint on the existing rail icon without taking any of its input."""

    def __init__(self, button):
        super().__init__(button)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.count = self.unread = 0
        self.hide()

    def update_count(self, count, unread):
        if (count, unread) == (self.count, self.unread):
            return
        self.count, self.unread = count, unread
        self.setGeometry(self.parentWidget().rect())
        self.setVisible(count > 0)
        self.raise_()
        self.update()

    def paintEvent(self, _event):
        if not self.count:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            font = self.font()
            font.setPixelSize(10 if self.count < 100 else 9)
            font.setBold(True)
            p.setFont(font)
            label = str(self.count) if self.count <= 999 else "999+"
            w = max(15, p.fontMetrics().horizontalAdvance(label) + 6)
            box = QRectF(self.width() - w - 1, 1, w, 15)
            p.setPen(QPen(QColor(T.SURFACE), 1.3))
            p.setBrush(QColor(T.ACCENT))
            p.drawRoundedRect(box, 7.5, 7.5)
            p.drawText(box, Qt.AlignCenter, label)
            if self.unread:
                p.setBrush(QColor(T.DANGER))
                p.drawEllipse(QPointF(5, 6), 4.3, 4.3)


class _Row(QAbstractButton):
    def __init__(self, panel, entry):
        super().__init__(panel.body)
        self.panel, self.entry = panel, entry
        self.mini = panel.mini
        self._drag = None
        self._moved = False
        self._cache = None
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setMouseTracking(self.mini)
        self.setFixedHeight(36 if self.mini else 52)
        if self.mini:
            self.pin = tool(self, "pinned", tr("取消固定"), small=True)
            self.pin.clicked.connect(lambda: panel.dock.hub.pin(entry.uid))
        self.clicked.connect(lambda: panel.dock.restore(entry.uid))
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pos: panel.dock.hub.task_menu(entry.uid, self.mapToGlobal(pos))
        )
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.mini:
            self.pin.move(self.width() - 27, (self.height() - self.pin.height()) // 2)

    def refresh(self):
        e = self.entry
        active = self.panel.dock.hub.last == e.uid
        msg = tr("取消固定") if e.pinned else tr("固定到迷你监控")
        state = e.reading
        signature = (e.caption, e.source, e.tooltip, state, e.unread, e.pinned, active, msg)
        if signature == self._cache:
            return
        self._cache = signature
        if self.mini:
            self.pin.setIcon(icon("pinned", T.ACCENT, 14))
            self.pin.setToolTip(msg)
            self.pin.setAccessibleName(msg)
        self.setAccessibleName(
            " · ".join(
                x
                for x in (e.caption, state.label, e.source, state.phase, state.value, state.secondary)
                if x
            )
        )
        tip = e.tooltip
        if self.mini:
            tip += "\n" + tr("上下拖动调整位置，单击恢复监控。")
        else:
            tip += "\n" + tr("右键可固定单个任务或查看日志。")
        if state.metric and state.points:
            tip += "\n" + tr("近期走势 · {metric}", metric=state.metric)
        self.setToolTip(tip)
        self.update()

    def mousePressEvent(self, e):
        if self.mini and e.button() == Qt.LeftButton:
            self._drag = (e.globalPosition().toPoint(), self.panel.y())
            self._moved = False
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.mini:
            self.setCursor(
                Qt.SizeVerCursor if self._drag or e.position().x() < 16 else Qt.PointingHandCursor
            )
        if self._drag is not None:
            delta = e.globalPosition().toPoint() - self._drag[0]
            if self._moved or abs(delta.y()) >= QApplication.startDragDistance():
                self._moved = True
                self.setDown(False)
                self.panel.dock.move_mini(self._drag[1] + delta.y())
                e.accept()
                return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        if self._moved:
            self._moved = False
            self.setDown(False)
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def _text(self, p, rect, text, ink, *, bold=False, small=False, right=False):
        if rect.width() <= 4:
            return
        font = QFont(self.font())
        font.setPixelSize(12 if small else 13)
        font.setWeight(QFont.DemiBold if bold else QFont.Normal)
        p.setFont(font)
        p.setPen(QColor(ink))
        label = p.fontMetrics().elidedText(text, Qt.ElideRight, int(rect.width()))
        p.drawText(rect, Qt.AlignVCenter | (Qt.AlignRight if right else Qt.AlignLeft), label)

    def paintEvent(self, _event):
        e = self.entry
        r = e.reading
        active = self.panel.dock.hub.last == e.uid
        w, h = self.width(), self.height()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            bg = (
                T.ACCENT_SOFT
                if active
                else T.SURFACE_ALT
                if self.underMouse() or self.hasFocus()
                else T.SURFACE
            )
            p.fillRect(self.rect(), QColor(T.HOVER if self.isDown() else bg))
            if active:
                p.fillRect(QRect(0, 0, 3, h), QColor(T.ACCENT))
            p.fillRect(QRect(3 if active else 0, 0, w, 1), QColor(T.LINE))
            if self.mini:
                self._compact(p, w, h)
                return
            paint_mark(p, QRectF(13, 9, 18, 18), r.state)
            right = w - 13
            font = QFont(self.font())
            font.setPixelSize(12)
            font.setWeight(QFont.DemiBold)
            p.setFont(font)
            status_w = min(int(w * 0.41), max(60, p.fontMetrics().horizontalAdvance(r.label) + 6))
            self._text(p, QRectF(38, 4, right - status_w - 42, 25), e.caption, T.TEXT, bold=True)
            self._text(
                p,
                QRectF(right - status_w, 4, status_w, 25),
                r.label,
                COLORS[r.state],
                bold=True,
                small=True,
                right=True,
            )
            # The second line keeps stage/count and elapsed time or scheduler ID
            # separate. Site names and full failure details live in the tooltip.
            source = e.source
            if e.session.remote:
                site = getattr(getattr(e.session, "_queue_feed", None), "cluster", None)
                source = " · ".join(filter(None, ("SSH", getattr(site, "kind", ""))))
            aux = (
                min(int(w * 0.36), p.fontMetrics().horizontalAdvance(r.secondary) + 6)
                if r.secondary
                else 0
            )
            space = right - aux - 43
            detail = self._description(source, r.phase, r.value, p.fontMetrics(), space)
            self._text(p, QRectF(38, 25, space, 22), detail, T.TEXT_2, small=True)
            self._text(p, QRectF(right - aux, 25, aux, 22), r.secondary, T.TEXT_2, small=True, right=True)

    @staticmethod
    def _description(source, phase, value, metrics, space):
        # Keep progress legible even with a long cluster hostname or narrow window.
        # The full endpoint and path remain available in the row tooltip.
        short = source.partition(" · ")[0]
        candidates = [(source, phase, value), (short, phase, value)]
        if value:
            candidates.append((short, value))
        for fields in candidates:
            text = " · ".join(filter(None, fields))
            if metrics.horizontalAdvance(text) <= space:
                return text
        return value or " · ".join(filter(None, (short, phase))) or source

    def _compact(self, p, w, h):
        e = self.entry
        r = e.reading
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.TEXT_3))
        for y in (-4, 0, 4):
            p.drawEllipse(QPointF(8, h / 2 + y), 1.0, 1.0)
        paint_mark(p, QRectF(14, h / 2 - 7, 14, 14), r.state)
        title = e.caption
        if title.lower().endswith((".out", ".log")):
            title = title[:-4]
        right = w - 48
        font = QFont(self.font())
        font.setPixelSize(12)
        p.setFont(font)
        readout = max(55, min(w * 0.39, p.fontMetrics().horizontalAdvance(r.mini) + 4))
        trend = min(66, max(0, w - 90 - readout - 56)) if r.points else 0
        if trend < 26:
            trend = 0
        self._text(p, QRectF(32, 0, right - 39 - readout - trend, h), title, T.TEXT, bold=True)
        if trend:
            self._spark(p, QRectF(right - readout - trend - 3, 10, trend - 7, h - 20), r.points)
        self._text(
            p,
            QRectF(right - readout, 0, readout, h),
            r.mini,
            T.TEXT_2 if r.state == "running" else COLORS[r.state],
            right=True,
            small=True,
        )
        paint_mark(p, QRectF(right + 4, h / 2 - 7, 14, 14), "restore", T.ACCENT)

    @staticmethod
    def _spark(p, box, values):
        low, high = min(values), max(values)

        def position(i, v):
            x = box.left() + box.width() * i / max(1, len(values) - 1)
            y = (
                box.center().y()
                if high == low
                else box.bottom() - box.height() * (v - low) / (high - low)
            )
            return QPointF(x, y)

        ink = QColor(T.ACCENT)
        if len(values) > 1:
            curve = QPainterPath(position(0, values[0]))
            for i, v in enumerate(values[1:], 1):
                curve.lineTo(position(i, v))
            p.setPen(QPen(ink, 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(curve)
        p.setBrush(ink)
        p.setPen(Qt.NoPen)
        for i, v in enumerate(values):
            p.drawEllipse(
                position(i, v), 1.7 if len(values) > 1 else 2.6, 1.7 if len(values) > 1 else 2.6
            )


class _List(QFrame):
    def __init__(self, dock, mini):
        super().__init__(dock.host)
        self.dock, self.mini = dock, mini
        self.rows = {}
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.setObjectName("monitorMini" if mini else "monitorOverview")
        if mini:
            style = f"background:{T.SURFACE};border:1px solid {T.LINE_STRONG};border-radius:8px;"
        else:
            style = "background:transparent;border:0;"
            self.pointer_y = 0
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(13)
            shadow.setOffset(0, 3)
            color = QColor(T.TEXT)
            color.setAlpha(42)
            shadow.setColor(color)
            self.setGraphicsEffect(shadow)
        self.setStyleSheet(f"QFrame#{self.objectName()} {{{style}}} QScrollArea {{background:transparent;border:0;}}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*( (2,3,2,3) if mini else (10,2,2,5) ))
        outer.setSpacing(0)
        if not mini:
            bar = QHBoxLayout()
            bar.setSpacing(4)
            bar.setContentsMargins(12, 4, 9, 4)
            self.title = QLabel()
            self.title.setStyleSheet(
                f"background:transparent;color:{T.TEXT};font-size:15px;font-weight:700;"
            )
            self.total = QLabel()
            self.total.setStyleSheet(
                f"background:transparent;color:{T.TEXT_MUTED};font-size:14px;font-weight:600;"
            )
            bar.addWidget(self.title)
            bar.addWidget(self.total)
            bar.addStretch(1)
            self.pin = tool(self, "pin", tr("固定任务总览"))
            self.pin.setCheckable(True)
            self.pin.toggled.connect(self._pin_changed)
            self.open = tool(self, "detach", tr("恢复监控窗口"))
            self.open.setIcon(icon("detach", T.TEXT, 19))
            self.open.clicked.connect(lambda: dock.restore(dock.hub.last))
            bar.addWidget(self.pin)
            bar.addWidget(self.open)
            outer.addLayout(bar)
        self.area = QScrollArea(self)
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setFrameShape(QFrame.NoFrame)
        self.body = QWidget()
        self.body.setStyleSheet(f"QWidget#monitorListBody {{background:{T.SURFACE};}}")
        self.body.setObjectName("monitorListBody")
        self.layout_rows = QVBoxLayout(self.body)
        self.layout_rows.setContentsMargins(0, 0, 0, 0)
        self.layout_rows.setSpacing(0)
        self.layout_rows.setAlignment(Qt.AlignTop)
        self.area.setWidget(self.body)
        outer.addWidget(self.area)
        self.hide()

    def paintEvent(self, event):
        if self.mini:
            super().paintEvent(event)
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(8.5, 0.5, self.width() - 9.5, self.height() - 1.5), 7, 7)
            y = max(16, min(self.pointer_y, self.height() - 17))
            pointer = QPainterPath(QPointF(10, y - 9))
            pointer.lineTo(0.7, y)
            pointer.lineTo(10, y + 9)
            pointer.closeSubpath()
            p.setPen(QPen(QColor(T.LINE_STRONG), 1))
            p.setBrush(QColor(T.SURFACE))
            p.drawPath(shape.united(pointer))

    def _pin_changed(self, pinned):
        msg = tr("取消固定任务总览") if pinned else tr("固定任务总览")
        self.pin.setToolTip(msg)
        self.pin.setAccessibleName(msg)
        self.pin.setIcon(icon("pinned" if pinned else "pin", T.ACCENT if pinned else T.TEXT, 19))
        if pinned:
            self.dock.leave.stop()

    def rebuild(self, ids):
        for key in list(self.rows):
            if key not in ids:
                row = self.rows.pop(key)
                self.layout_rows.removeWidget(row)
                row.hide()
                row.deleteLater()
        for i, uid in enumerate(ids):
            if uid not in self.rows:
                self.rows[uid] = _Row(self, self.dock.hub.items[uid])
            row = self.rows[uid]
            if self.layout_rows.indexOf(row) != i:
                self.layout_rows.insertWidget(i, row)
            row.show()
            row.refresh()
        if not self.mini:
            self.title.setText(tr("计算监控"))
            self.total.setText(str(len(ids)))
            self._pin_changed(self.pin.isChecked())
            self.open.setToolTip(tr("恢复监控窗口"))
            self.open.setAccessibleName(self.open.toolTip())
        self.body.setMinimumHeight((36 if self.mini else 52) * len(ids))

    def wheelEvent(self, e):
        e.accept()

    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        e.accept()

    def mouseDoubleClickEvent(self, e):
        e.accept()

    def enterEvent(self, event):
        self.dock.leave.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self.mini and not self.pin.isChecked():
            self.dock.leave.start()
        super().leaveEvent(event)


class MonitorDock(QObject):
    """A single hover target and a pinned companion for all windows of this owner."""

    def __init__(self, hub, host, anchor):
        super().__init__(hub)
        self.hub, self.host, self.anchor = hub, host, anchor
        self.disposed = False
        self.position = None
        self.overview_open = False
        self._over_button = False
        self.hover = QTimer(self, singleShot=True, interval=180)
        self.hover.timeout.connect(self.show_overview)
        self.leave = QTimer(self, singleShot=True, interval=340)
        self.leave.timeout.connect(self._check_leave)
        self.arrange = QTimer(self, singleShot=True, interval=0)
        self.arrange.timeout.connect(self.place)
        # Some native GL/compositor combinations do not deliver a QWidget
        # enter/leave pair when moving between the canvas and a sibling dock.
        self._pointer = QTimer(self, interval=130)
        self._pointer.timeout.connect(self._pointer_changed)
        # No document is needed to monitor a job. On the home screen the
        # normal rail is hidden, so expose the same icon without showing its tools.
        self.home = QToolButton(host)
        self.home.setIcon(anchor.icon())
        self.home.setIconSize(anchor.iconSize())
        self.home.setCursor(Qt.PointingHandCursor)
        self.home.setFixedSize(38, 38)
        self.home.setStyleSheet(f"""QToolButton {{background:{T.SURFACE};border:1px solid {T.LINE_STRONG};
            border-radius:8px;padding:0;}} QToolButton:hover {{background:{T.ACCENT_SOFT};}}""")
        self.home.clicked.connect(lambda: self.restore(hub.last))
        self.home.hide()
        self.badges = {b: _Badge(b) for b in (anchor, self.home)}
        self.overview = _List(self, False)
        self.mini = _List(self, True)
        for w in (host, host.window(), anchor, anchor.parentWidget(), self.home):
            w.installEventFilter(self)

    @property
    def button(self):
        return self.anchor if self.anchor.isVisibleTo(self.host) else self.home

    def refresh(self):
        if self.disposed:
            return
        self.overview.rebuild(self.hub.order)
        self.mini.rebuild([uid for uid in self.hub.order if self.hub.items[uid].pinned])
        self.update_badge()
        self._watch_pointer()
        if not self.hub.order:
            self.overview.pin.setChecked(False)
            self.close_overview()
        self.place()

    def covers(self, point):
        return not self.disposed and any(
            p.isVisible() and p.rect().contains(p.mapFromGlobal(point))
            for p in (self.overview, self.mini, self.home)
        )

    def _watch_pointer(self):
        enabled = (
            not self.disposed
            and self.hub.order
            and self.host.isVisible()
            and self.hub.owner.isActiveWindow()
            and not self.hub.owner.isMinimized()
        )
        if enabled:
            if not self._pointer.isActive():
                self._pointer.start()
        else:
            self._pointer.stop()
            self._over_button = False
            self.hover.stop()

    def _pointer_changed(self):
        self._watch_pointer()
        if (
            not self._pointer.isActive()
            or QApplication.activePopupWidget()
            or QApplication.activeModalWidget()
        ):
            return
        b = self.button
        over = b.rect().contains(b.mapFromGlobal(QCursor.pos()))
        if over != self._over_button:
            self._over_button = over
            if over:
                if not self.overview_open:
                    self.hover.start()
            elif not b.underMouse():
                self.hover.stop()
        if self.overview_open and not self.overview.pin.isChecked():
            over_list = self.overview.rect().contains(self.overview.mapFromGlobal(QCursor.pos()))
            if over or over_list:
                self.leave.stop()
            elif not self.leave.isActive():
                self.leave.start()

    def update_badge(self):
        count = len(self.hub.items)
        unread = sum(x.unread for x in self.hub.items.values())
        for b, badge in self.badges.items():
            badge.update_count(count, unread)
            b.setAccessibleName(
                tr("计算监控")
                + (f" · {count}" if count else "")
                + (" · " + tr("有未读异常") if unread else "")
            )
            b.setToolTip("" if count else tr("计算监控"))

    def changed(self, uid):
        if self.disposed:
            return
        for panel in (self.overview, self.mini):
            if uid in panel.rows and panel.isVisible():
                panel.rows[uid].refresh()

    @staticmethod
    def visible_area(host_rect, anchor, screens):
        # Work in Qt logical coordinates. A main window may straddle two displays
        # with different scale factors, or extend below the desktop work area.
        areas = [host_rect.intersected(screen) for screen in screens if host_rect.intersects(screen)]
        if not areas:
            return host_rect
        return max(
            areas,
            key=lambda area: (
                area.contains(anchor) and area.width() >= 300 and area.height() >= 120,
                area.width() * area.height(),
            ),
        )

    def place(self):
        if self.disposed or not isValid(self.host):
            return
        self._watch_pointer()
        has = bool(self.hub.items)
        self.home.setVisible(has and self.button is self.home)
        if self.button is self.home:
            self.home.move(9, max(0, (self.host.height() - self.home.height()) // 2))
            self.home.raise_()
        b = self.button
        origin = self.host.mapToGlobal(QPoint())
        anchor = b.mapToGlobal(b.rect().center())
        pt = anchor - origin
        bounds = self.visible_area(
            QRect(origin, self.host.size()),
            anchor,
            [s.availableGeometry() for s in QGuiApplication.screens()],
        ).translated(-origin)
        self._bounds = bounds
        w, h = bounds.width(), bounds.height()
        for panel in (self.overview, self.mini):
            expanded = panel is self.overview
            show = has and bool(panel.rows) and self.overview_open == expanded and w > 80 and h > 50
            if not show:
                panel.hide()
                continue
            ideal = (344 if get_language().startswith("en") else 320) if expanded else 317
            x = min(
                max(bounds.left() + 4, pt.x() + b.width() // 2 + 11),
                bounds.right() - min(ideal, w - 10) - 4,
            )
            width = min(ideal, max(1, bounds.right() - x - 5))
            height = min((52 if expanded else 36) * len(panel.rows) + (44 if expanded else 8), h - 10)
            top = pt.y() - (height - 34 if expanded else height // 2)
            if panel.mini and self.position is not None:
                top = bounds.top() + round((h - height - 10) * self.position) + 5
            top = max(bounds.top() + 5, min(top, bounds.bottom() - height - 4))
            if expanded:
                panel.pointer_y = pt.y()-top
                panel.update()
            panel.setGeometry(x, top, width, height)
            panel.show()
            panel.raise_()
            for widget in panel.rows.values():
                widget.refresh()

    def move_mini(self, y):
        bounds = self._bounds
        delta = max(1, bounds.height() - self.mini.height() - 10)
        self.position = min(1.0, max(0.0, (y - bounds.top() - 5) / delta))
        self.place()

    def show_overview(self):
        if self.disposed or not self.hub.order or self.overview_open:
            return
        if QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return
        QToolTip.hideText()
        self.overview_open = True
        self.leave.stop()
        self.place()
        QApplication.instance().installEventFilter(self)

    def close_overview(self):
        if not self.disposed and self.overview.pin.isChecked() and self.hub.order:
            return
        self.hover.stop()
        self.leave.stop()
        if self.overview_open:
            b = self.button
            self._over_button = b.rect().contains(b.mapFromGlobal(QCursor.pos()))
            self.overview_open = False
            QApplication.instance().removeEventFilter(self)
            if not self.disposed:
                self.place()

    def restore(self, uid):
        self.close_overview()
        self.hub.activate(uid)

    def add_task(self):
        self.close_overview()
        self.hub.open_new()

    def _check_leave(self):
        if not self.overview_open or self.disposed or self.overview.pin.isChecked():
            return
        if QApplication.activePopupWidget():
            self.leave.start()
            return
        b = self.button
        pt = QCursor.pos()
        if b.rect().contains(b.mapFromGlobal(pt)) or self.overview.rect().contains(
            self.overview.mapFromGlobal(pt)
        ):
            return
        bar = QRect(b.mapToGlobal(QPoint()), b.size())
        edge = self.overview.mapToGlobal(QPoint()).x()
        if QRect(bar.right(), bar.top() - 8, max(0, edge - bar.right()), bar.height() + 16).contains(
            pt
        ):
            self.leave.start()
            return
        self.close_overview()

    def eventFilter(self, obj, event):
        if self.disposed:
            return False
        kind = event.type()
        if self.overview_open and not self.overview.pin.isChecked() and kind in (QEvent.KeyPress, QEvent.ShortcutOverride):
            if event.key() == Qt.Key_Escape and not QApplication.activePopupWidget():
                if kind == QEvent.KeyPress:
                    self.close_overview()
                event.accept()
                return True
        if obj is self.anchor or obj is self.home:
            if kind == QEvent.Enter and self.hub.order:
                self._over_button = True
                self.leave.stop()
                if not self.overview_open:
                    self.hover.start()
            elif kind == QEvent.Leave:
                self._over_button = False
                self.hover.stop()
                if self.overview_open:
                    self.leave.start()
            elif kind == QEvent.MouseButtonPress:
                self.close_overview()
            elif kind == QEvent.ContextMenu and self.hub.order:
                self.show_overview()
                return True
        if kind in (
            QEvent.Resize,
            QEvent.Move,
            QEvent.Show,
            QEvent.Hide,
            QEvent.ScreenChangeInternal,
            QEvent.WindowStateChange,
            QEvent.WindowActivate,
            QEvent.WindowDeactivate,
        ) and obj in (self.host, self.host.window(), self.anchor, self.anchor.parentWidget()):
            if kind in (QEvent.Hide, QEvent.WindowDeactivate) and obj is self.host.window():
                self.close_overview()
            self.arrange.start()
        return False

    def dispose(self):
        self.disposed = True
        self.close_overview()
        self.arrange.stop()
        self._pointer.stop()
        for w in (self.host, self.host.window(), self.anchor, self.anchor.parentWidget(), self.home):
            if isValid(w):
                w.removeEventFilter(self)
        for w in (*self.badges.values(), self.overview, self.mini, self.home):
            w.hide()
            w.deleteLater()
