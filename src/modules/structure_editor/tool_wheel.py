"""Press, preview and release gestures for the molecule editor."""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QComboBox, QDialog, QLineEdit,
    QPlainTextEdit, QTextEdit, QWidget,
)

from core import ui_tokens as T
from . import wheel_tools as tools
from .fragment_library import FragmentLibrary


def polar(angle, radius):
    return QPointF(math.sin(angle) * radius, -math.cos(angle) * radius)


def delta(angle):
    return (angle + math.pi) % math.tau - math.pi


def tint(color, alpha):
    c = QColor(color)
    c.setAlpha(alpha)
    return c


class ToolWheel(QWidget):
    """One invocation. Only icons and the preview selection change during tracking."""

    INNER = 35
    MAIN = 124
    OUTER = 207
    MAIN_RADIUS = MAIN + 16
    DETAIL_RADIUS = OUTER + 17
    STEP = math.radians(25)

    def __init__(self, palette, group, origin):
        super().__init__(palette.window(), Qt.ToolTip | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.setMouseTracking(True)
        self.origin = QPoint(origin)
        self.shortcut = group[1] if isinstance(group, tuple) else None
        self.group = "shortcut" if self.shortcut else group
        self.library = FragmentLibrary()
        self.choices = (tools.shortcut_choices(self.shortcut, self.library) if self.shortcut else
                        tools.main_choices(palette.owner, group, self.library))
        self.step = math.tau / len(self.choices)
        self.index = self.detail = self.default = None
        self.expanded = False
        self.cache = {}
        self.details = []
        self.base = 0
        self.title = self.shortcut or tools.group_titles()[group]
        screen = (QApplication.screenAt(origin) or palette.screen()).availableGeometry()
        self._screen = screen
        self.factor = min(1., min(screen.width(), screen.height()) / 452)
        self._angles = [i * self.step for i in range(len(self.choices))]
        self._detail_angles = []
        self._main_r, self._outer_r = 81, 168

        # Preserve the full circle and every shortcut direction. Reserve space
        # for the main disc only, never for a submenu that may not be opened.
        rim = math.ceil(self.MAIN_RADIUS * self.factor)
        self.center = QPoint(
            max(screen.left() + rim, min(origin.x(), screen.right() + 1 - rim)),
            max(screen.top() + rim, min(origin.y(), screen.bottom() + 1 - rim)),
        )
        extent = self.DETAIL_RADIUS if group in ("element", "ring") else self.MAIN_RADIUS
        radius = math.ceil(extent * self.factor)
        bounds = QRect(self.center.x() - radius, self.center.y() - radius, 2 * radius, 2 * radius)
        self.setGeometry(bounds.intersected(screen))

    def _detail_arc(self):
        """Visible arc at the outer radius, independent of the main circle."""
        p, screen = self.center, self._screen
        radius = self.DETAIL_RADIUS * self.factor
        # Each nearby screen edge bounds the directions available to the
        # secondary choices. Unwrap around the inward direction at corners.
        limits = []
        for gap, inward in ((p.x() - screen.left(), math.pi / 2),
                            (screen.right() + 1 - p.x(), -math.pi / 2),
                            (p.y() - screen.top(), math.pi),
                            (screen.bottom() + 1 - p.y(), 0.)):
            if gap < radius:
                limits.append((inward, math.pi / 2 + math.asin(gap / radius)))
        if not limits:
            return None
        reference = limits[0][0]
        start = max(delta(a - reference) - half for a, half in limits)
        end = min(delta(a - reference) + half for a, half in limits)
        return reference + (start + end) / 2, end - start

    @staticmethod
    def _hit(angle, angles, width):
        i = min(range(len(angles)), key=lambda k: abs(delta(angle-angles[k])))
        return i if abs(delta(angle-angles[i])) <= width / 2 + 1e-8 else None

    def _select(self, index, *, expand=False):
        if self.index != index:
            self.index = index
            self.details = []
            self.default = None
        if not expand or self.details or self.group not in ("element", "ring") or not self.choices[index].active:
            return
        if index not in self.cache:
            item = self.choices[index]
            self.cache[index] = tools.detail_choices(self.group, item.key, self.library, item.value)
        self.default, details = self.cache[index]
        if details:
            self.base = len(details) // 2
            pos = next(i for i, c in enumerate(details) if c.key == self.default)
            arc = self._detail_arc()
            anchor = self._angles[index]
            self._detail_step = self.STEP
            first = anchor - self.base * self.STEP
            if arc:
                middle, span = arc
                self._detail_step = min(self.STEP, span / len(details))
                first = middle + delta(anchor - middle) - self.base * self._detail_step
                first = max(middle - span/2 + self._detail_step/2,
                            min(first, middle + span/2 - (len(details)-.5)*self._detail_step))
            self._detail_angles = [first + i*self._detail_step for i in range(len(details))]
            self.base = min(range(len(details)), key=lambda k: abs(delta(anchor-self._detail_angles[k])))
            offset = (pos - self.base) % len(details)
            self.details = details[offset:] + details[:offset]

    def track(self, point):
        v = point - self.center
        distance = math.hypot(v.x(), v.y()) / self.factor
        angle = math.atan2(v.x(), -v.y())
        self.detail = None
        movement = point - self.origin
        if distance < self.INNER or math.hypot(movement.x(), movement.y()) <= 7:
            self.expanded = False
            self._select(None)
        elif distance <= self.MAIN:
            self.expanded = False
            self._select(self._hit(angle, self._angles, self.step))
        else:
            index = self.index if self.index is not None else self._hit(angle, self._angles, self.step)
            if index is None:
                self.expanded = False
                self.update()
                return
            self._select(index, expand=True)
            self.expanded = True
            if self.details and distance <= self.OUTER:
                self.detail = self._hit(angle, self._detail_angles, self._detail_step)
        self.update()

    def selection(self):
        if self.index is None:
            return None
        item = self.choices[self.index]
        if not item.active or (self.expanded and self.detail is None):
            return None
        if self.shortcut:
            return self.shortcut, item.key
        value = (self.default or item.value) if self.detail is None else self.details[self.detail].key
        if value is None and self.group == "element":
            value = tools.element_default(item.key)
        if value is None and self.group == "ring":
            st = self.library.structure(item.key)
            value = tools.site_default(self.library.entry(item.key), st, tools.site_options(st))
            if value is None:
                return None
        return item.key, value

    def _sector(self, p, a, width, start, end, selected):
        first = 90 - math.degrees(a - width / 2)
        path = QPainterPath()
        path.arcMoveTo(-end, -end, 2 * end, 2 * end, first)
        path.arcTo(-end, -end, 2 * end, 2 * end, first, -math.degrees(width))
        path.arcTo(-start, -start, 2 * start, 2 * start, first - math.degrees(width), math.degrees(width))
        path.closeSubpath()
        grad = QRadialGradient(0, 0, end)
        color = T.ACCENT if selected else T.SURFACE
        alpha = 52 if selected else 246
        grad.setColorAt(0, tint(color, alpha))
        grad.setColorAt((end - 28) / end, tint(color, alpha - 8))
        grad.setColorAt(1, tint(color, 0))
        p.fillPath(path, grad)
        p.setPen(QPen(tint(T.TEXT, 36), .9))
        p.drawLine(polar(a - width / 2, start + 3), polar(a - width / 2, end - 20))

    @staticmethod
    def _caption(p, text, box, *, wrap=False):
        """Fit short names as whole words, especially in the hub and outer arc."""
        font = p.font()
        flags = Qt.AlignCenter | (Qt.TextWordWrap if wrap else Qt.TextSingleLine)
        for px in range(12, 8, -1):
            font.setPixelSize(px)
            p.setFont(font)
            metrics = p.fontMetrics()
            bounds = metrics.boundingRect(box.toRect(), flags, text)
            if bounds.width() <= box.width() and bounds.height() <= box.height():
                p.drawText(box, flags, text)
                return
        p.drawText(box, Qt.AlignCenter, metrics.elidedText(text, Qt.ElideRight, int(box.width())))

    def _item(self, p, choice, point, active, width, *, detail=False):
        p.save()
        p.translate(point)
        if not choice.active:
            p.setOpacity(.38)
        if self.shortcut and len(self.choices) > 8:
            p.scale(.82, .82)
        if detail and self._detail_step != self.STEP:
            scale = min(1., self._outer_r * self._detail_step / 58)
            p.scale(scale, scale)
        icon = choice.icon
        icon.paint(p, -28, -28, 56, 38, Qt.AlignCenter)
        font = p.font()
        if choice.recent:
            font.setPixelSize(10)
            font.setBold(True)
            p.setFont(font)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.ACCENT))
            p.drawEllipse(QPointF(21, -21), 7, 7)
            p.setPen(QColor(T.SURFACE))
            p.drawText(QRectF(14, -28, 14, 14), Qt.AlignCenter, str(choice.recent))
        font.setPixelSize(12)
        font.setBold(active)
        p.setFont(font)
        p.setPen(QColor(T.ACCENT if active else T.TEXT))
        self._caption(p, choice.title, QRectF(-width / 2, 7 if detail else 10, width, 29 if detail or self.shortcut else 18),
                      wrap=bool(detail or self.shortcut))
        p.restore()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.translate(self.mapFromGlobal(self.center))
        p.scale(self.factor, self.factor)
        outer = self.expanded and self.details
        radius = self.MAIN_RADIUS
        gradient = QRadialGradient(0, 0, radius)
        gradient.setColorAt(0, QColor(T.SURFACE))
        gradient.setColorAt(.74, tint(T.SURFACE, 247))
        gradient.setColorAt(.86, tint(T.SURFACE, 221))
        gradient.setColorAt(1, tint(T.SURFACE, 0))
        p.setBrush(gradient)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(), radius, radius)
        for i, item in enumerate(self.choices):
            a = self._angles[i]
            self._sector(p, a, self.step, self.INNER, radius, i == self.index)
        for i, item in enumerate(self.choices):
            self._item(p, item, polar(self._angles[i], self._main_r), i == self.index, 62)
        if outer:
            for i, item in enumerate(self.details):
                a = self._detail_angles[i]
                self._sector(p, a, self._detail_step, self.MAIN, self.DETAIL_RADIUS, False)
                if i == self.detail:
                    self._sector(p, a, self._detail_step, self.MAIN, self.DETAIL_RADIUS, True)
            # Draw captions last so the next wedge cannot cover a long word.
            for i, item in enumerate(self.details):
                a = self._detail_angles[i]
                self._item(p, item, polar(a, self._outer_r), i == self.detail, 64, detail=True)
        font = p.font()
        font.setPixelSize(12)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(T.TEXT))
        title = self.title if self.index is None else self.choices[self.index].title
        if self.detail is not None:
            title = self.details[self.detail].title
        width = 2 * self.INNER - 4
        self._caption(p, title, QRectF(-width / 2, -25, width, 50), wrap=True)
        p.end()


class WheelController(QObject):
    """Only the matching release can commit. Keep the press context until then."""

    def __init__(self, palette, vc):
        super().__init__(palette)
        self.palette = palette
        self.vc = vc
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._hold)
        self.wheel = self.source = None
        self.installed = False
        self.eat_release = None

    def set_enabled(self, enabled):
        enabled = enabled and self.palette.isVisible()
        if self.installed == enabled:
            return
        self.cancel()
        self.installed = enabled
        app = QApplication.instance()
        if enabled:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
            self.eat_release = None

    def _allowed(self):
        vc = self.vc
        popover = getattr(vc, "_active_popover", None)
        if isinstance(popover, QWidget):
            from shiboken6 import isValid
            if isValid(popover) and popover.isVisible():
                return False
        if (QApplication.activePopupWidget() or QApplication.activeModalWidget()
                or self.palette._drag_origin is not None or getattr(vc, "_closed", False)
                or any(getattr(vc, k, None) is not None for k in (
                    "_drag_kind", "_frag_state", "_gimbal_drag", "_ext_pick", "_gimbal_key", "_gimbal_popover"))):
            return False
        window = self.palette.window()
        focused = QApplication.focusWidget()
        if focused and focused.window() is not window:
            return False
        while focused is not None and focused is not window:
            if isinstance(focused, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox, QDialog)):
                return False
            focused = focused.parentWidget()
        return True

    def _context(self, widget, canvas=False):
        vc = self.vc
        if widget is self.palette.more:
            return "more"
        params = self.palette.parameters
        if params is not None and isinstance(widget, QAbstractButton) and widget.property("elementKey"):
            if params.quick.isAncestorOf(widget):
                # Snapshot the button under the pointer, not the active atom.
                return ("element", widget.symbol) if widget.symbol else None
        for name, btn in self.palette.tools.items():
            if widget is btn:
                return tools.group_for(name)
        order = getattr(getattr(vc, "_measure_panel", None), "_order_seg", None)
        if order and isinstance(widget, QAbstractButton) and order.isAncestorOf(widget):
            return "order"
        if not canvas or widget is None or widget is not getattr(vc.canvas, "native", None):
            return None
        if vc._place_mode:
            return vc._place_mode
        if vc.measure_mode:
            return {"bond": "bond_len", "angle": "bond_angle", "dihedral": "dihedral"}.get(vc.measure_mode)
        if vc._atom_tool:
            return {"delete_atom": "delete_item", "delete_bond": "delete_item",
                    "element": "element", "new_h": "add_h"}.get(vc._atom_tool, "more")
        return "gimbal" if vc.gimbal_active() else tools.group_for(vc._tool_mode)

    def _state(self):
        vc = self.vc
        return (id(vc.struct), getattr(vc, "_topo_version", 0), vc.struct.n_atoms,
                tuple(vc._selected), vc._fragment_anchor(), vc.measure_mode, tuple(vc.measure_picks),
                vc._place_mode, vc._tool_mode, vc._atom_tool)

    def _press(self, source, group, origin):
        self.source = source
        self.group = group
        self.origin = origin
        self.state = self._state()
        self.anchor = self.vc._fragment_anchor()
        if source is not None:
            self.timer.start(350)
        else:
            self._open()

    def _hold(self):
        if (not self.source or not self.source.isDown() or not self._allowed()
                or QApplication.keyboardModifiers() or self._state() != self.state):
            self.cancel()
            return
        self.source.setDown(False)
        if hasattr(self.source, "_primary_timer"):
            self.source._primary_timer.stop()
        self._open()

    def _open(self):
        wheel = ToolWheel(self.palette, self.group, self.origin)
        self.wheel = wheel
        wheel.show()
        wheel.raise_()
        wheel.grabMouse()

    def cancel(self):
        self.timer.stop()
        wheel, self.wheel = self.wheel, None
        if wheel:
            self.eat_release = "mouse" if self.source is not None else "tab"
            wheel.releaseMouse()
            wheel.hide()
            wheel.deleteLater()
        self.source = None

    def _finish(self):
        choice = self.wheel.selection()
        self.cancel()
        self.eat_release = None
        if choice is not None and self._state() == self.state and self._allowed():
            group = self.group[0] if isinstance(self.group, tuple) else self.group
            tools.commit(self.vc, group, *choice, self.anchor)

    _INPUT = frozenset((QEvent.MouseMove, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
                        QEvent.MouseButtonRelease, QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride,
                        QEvent.Wheel, QEvent.WindowDeactivate, QEvent.FocusOut, QEvent.ApplicationDeactivate))

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in self._INPUT:
            return False
        if kind in (QEvent.WindowDeactivate, QEvent.FocusOut, QEvent.ApplicationDeactivate):
            if ((self.wheel or self.source) and (kind == QEvent.ApplicationDeactivate
                    or isinstance(obj, QWidget) and obj.window() is self.palette.window())):
                self.cancel()
            return False
        if self.wheel:
            if kind == QEvent.MouseMove:
                self.wheel.track(event.globalPosition().toPoint())
            elif kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self.source is not None:
                self.wheel.track(event.globalPosition().toPoint())
                self._finish()
            elif kind == QEvent.KeyRelease and event.key() == Qt.Key_Tab and self.source is None and not event.isAutoRepeat():
                self._finish()
            elif kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.cancel()
            event.accept()
            return True
        if self.source and kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.source.setDown(False)
            self.cancel()
            self.eat_release = "mouse"
            return True
        if self.source and kind == QEvent.MouseMove:
            v = event.globalPosition().toPoint() - self.origin
            if math.hypot(v.x(), v.y()) > 7:
                self.cancel()
        if kind in (QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick):
            if self.source:
                self.cancel()
            if self.eat_release == "mouse" and event.button() == Qt.LeftButton:
                self.eat_release = None
                return True
        if kind == QEvent.KeyRelease and event.key() == Qt.Key_Tab and self.eat_release == "tab":
            if not event.isAutoRepeat():
                self.eat_release = None
            return True
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self.eat_release = None
            if isinstance(obj, QAbstractButton) and obj.isEnabled() and not event.modifiers():
                group = self._context(obj)
                if group and self._allowed() and not (hasattr(obj, "_in_chevron") and obj._in_chevron(event.position())):
                    self._press(obj, group, event.globalPosition().toPoint())
        if (kind in (QEvent.ShortcutOverride, QEvent.KeyPress) and event.key() == Qt.Key_Tab
                and not event.modifiers() and not QApplication.mouseButtons() and not self.source):
            if not self._allowed():
                return False
            pos = QCursor.pos()
            group = self._context(QApplication.widgetAt(pos), canvas=True)
            if group:
                event.accept()
                if kind == QEvent.KeyPress and not event.isAutoRepeat():
                    self.eat_release = None
                    self._press(None, group, pos)
                return True
        return False
