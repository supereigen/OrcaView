# -*- coding: utf-8 -*-
"""display.right_panel —— 右侧检查器（浏览器式连通标签页 + 拖拽排序 + 拖出独立窗口与拖回停靠）。

设计特性：
- 选中标签页与下方白底内容区无缝连通（顶部 2px 品牌色指示条 + 无底边融合），未选中标签轻栖于顶带；
- 支持横向滚轮平滑滚动、页签左右拖拽排序；
- 任意标签页向下/向外拖出超过阈值即变为独立窗口（DetachedTabWindow），且可拖动其页眉或标题栏回到标签栏任意位置停靠，
  就像浏览器标签页一样自由调整顺序；
- 默认顺序严格对齐左侧「计算结果」横向菜单（优化 → 振动 → 光谱/NMR/UV → 电荷 → 键级 → 分子轨道 → 热力学 → MD → 电磁 → 输入还原 → 计算详情放最后）。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import tr
from .progress_overlay import LoadingProgressOverlay
from .ui_kit import IconButton, draw_line_icon, make_font

# 默认顺序：对齐左侧「计算结果」横向菜单，「计算详情」置于末尾（概览始终首位）
DEFAULT_PRIORITY: dict[str, int] = {
    "overview": -10,
    "opt": 10,
    "ts": 12,
    "irc": 14,
    "vib": 20,
    "nmr": 30,
    "raman": 32,
    "uvvis": 34,
    "esd": 35,
    "other_spectra": 36,
    "charges": 40,
    "bond_orders": 50,
    "orbitals": 60,
    "thermo": 70,
    "md": 80,
    "em": 90,
    "surface": 95,
    "input": 100,
    "compute": 110,
}


class _TabHScrollArea(QScrollArea):
    """无滚动条、支持滚轮横向滚动的标签条容器。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setObjectName("rpTabScroll")
        self.setStyleSheet("QScrollArea#rpTabScroll { background: transparent; border: none; }")
        self.viewport().setObjectName("rpTabViewport")
        self.viewport().setStyleSheet("QWidget#rpTabViewport { background: transparent; }")

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y() or event.angleDelta().x()
        bar = self.horizontalScrollBar()
        if delta and bar.maximum() > 0:
            bar.setValue(bar.value() - int(delta * 0.65))
            event.accept()
            return
        super().wheelEvent(event)


class _TabDragGhost(QFrame):
    """拖出标签页过程中的半透明悬浮预览卡片（跟随鼠标，松手后转为独立窗口）。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(
            parent,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setObjectName("tabDragGhost")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowOpacity(0.92)
        self.setStyleSheet(
            f"QFrame#tabDragGhost {{ background: {T.SURFACE};"
            f" border: 1px solid {T.ACCENT_RING}; border-top: 2.5px solid {T.ACCENT};"
            " border-radius: 7px; }"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(6)

        self._icon = QLabel(self)
        self._icon.setPixmap(draw_line_icon("pop_out", 14, T.ACCENT).pixmap(14, 14))
        self._icon.setStyleSheet("background: transparent; border: none;")
        row.addWidget(self._icon)

        self._title = QLabel("", self)
        self._title.setFont(make_font(T.FONT_CAPTION, 600))
        self._title.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        row.addWidget(self._title)

        self._hint = QLabel("", self)
        self._hint.setFont(make_font(8.0))
        self._hint.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
        row.addWidget(self._hint)

    def show_at(self, title: str, global_pos: QPoint) -> None:
        self._title.setText(title)
        self._hint.setText(tr("松手转为独立窗口"))
        self.adjustSize()
        self.move(global_pos.x() + 14, global_pos.y() - self.height() // 2)
        if not self.isVisible():
            self.show()
        self.raise_()


class _ConnectedTabButton(QPushButton):
    """浏览器式连通标签按钮：选中态白底无缝衔接下方内容区，支持点击切换、水平拖排与松手拖出独立窗口。"""

    tab_clicked = Signal(str)
    drag_moved = Signal(str, QPoint)
    drag_outside = Signal(str, QPoint)
    drag_finished = Signal(str, QPoint)
    detach_triggered = Signal(str, QPoint)
    context_menu_requested = Signal(str, QPoint)

    _DRAG_START_PX = 7
    _TEAR_OUT_PY = 28

    def __init__(self, key: str, raw_title: str, parent: QWidget | None = None):
        super().__init__(tr(raw_title), parent)
        self.key = key
        self.raw_title = raw_title
        self._active = False
        self._hovered = False
        self._show_right_sep = True
        self._press_global: QPoint | None = None
        self._dragging = False
        self._outside_strip = False
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setToolTip(tr(raw_title))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pt: self.context_menu_requested.emit(self.key, self.mapToGlobal(pt))
        )
        self._update_width()

    def set_raw_title(self, raw_title: str) -> None:
        self.raw_title = raw_title
        disp = tr(raw_title)
        self.setText(disp)
        self.setToolTip(disp)
        self._update_width()
        self.update()

    def _update_width(self) -> None:
        fm = QFontMetrics(make_font(T.FONT_BODY, 600))
        tw = fm.horizontalAdvance(self.text())
        self.setFixedWidth(max(44, tw + 16))

    def _visible_caption(self, metrics: QFontMetrics) -> tuple[QRect, str]:
        # The scroll viewport may expose only part of a tab. Keep the entire
        # button clickable, with its original tooltip and accessible name.
        area = self.rect()
        strip = self._find_strip()
        if strip is not None:
            viewport = strip._scroll.viewport()
            area = area.intersected(QRect(self.mapFrom(viewport, QPoint()), viewport.size()))
        if area.width() >= metrics.horizontalAdvance(self.text()) + 2:
            return area, self.text()
        if area.width() < metrics.horizontalAdvance("›") + 2:
            return area, ""
        if area.left() > 0 and area.right() < self.width() - 1:
            return area, metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, area.width() - 2)
        # Navigation arrows now belong to the strip. Do not paint a second
        # chevron inside the partially visible tab.
        if strip is not None and strip.left_edge.isVisible():
            if area.width()<metrics.horizontalAdvance("M…")+2:
                return area,""
            return area,metrics.elidedText(self.text(), Qt.ElideRight, area.width()-2)
        return area, "‹" if area.left() > 0 else "›"

    def set_active(self, active: bool) -> None:
        active = bool(active)
        self._active = active
        self.blockSignals(True)
        self.setChecked(active)
        self.blockSignals(False)
        self.update()

    def set_show_right_sep(self, show: bool) -> None:
        if self._show_right_sep != bool(show):
            self._show_right_sep = bool(show)
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def _is_outside_strip(self, gpos: QPoint) -> bool:
        strip = self._find_strip()
        if strip is None:
            return False
        srect = QRect(strip.mapToGlobal(QPoint(0, 0)), strip.size())
        return (
            gpos.y() < srect.top() - self._TEAR_OUT_PY
            or gpos.y() > srect.bottom() + self._TEAR_OUT_PY
            or gpos.x() < srect.left() - 42
            or gpos.x() > srect.right() + 42
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._dragging = False
            self._outside_strip = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press_global is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            gpos = event.globalPosition().toPoint()
            delta = gpos - self._press_global
            if not self._dragging and (abs(delta.x()) >= self._DRAG_START_PX or abs(delta.y()) >= self._DRAG_START_PX):
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._dragging:
                if self._is_outside_strip(gpos):
                    self._outside_strip = True
                    self.drag_outside.emit(self.key, gpos)
                else:
                    self._outside_strip = False
                    self.drag_moved.emit(self.key, gpos)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            gpos = event.globalPosition().toPoint()
            was_dragging = self._dragging
            was_outside = self._outside_strip or (was_dragging and self._is_outside_strip(gpos))
            self._press_global = None
            self._dragging = False
            self._outside_strip = False
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if was_dragging:
                if was_outside:
                    self.detach_triggered.emit(self.key, gpos)
                else:
                    self.drag_finished.emit(self.key, gpos)
                event.accept()
                return
            self.tab_clicked.emit(self.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _find_strip(self) -> "BrowserTabStrip | None":
        p = self.parentWidget()
        while p is not None:
            if isinstance(p, BrowserTabStrip):
                return p
            p = p.parentWidget()
        return None

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        r = 7.0

        if self._active:
            # 选中标签：白底圆顶、底部与内容区完全无缝连通（无底边），顶部 2px 品牌蓝高光条
            path = QPainterPath()
            path.moveTo(0.5, h)
            path.lineTo(0.5, r)
            path.quadTo(0.5, 0.5, r, 0.5)
            path.lineTo(w - r, 0.5)
            path.quadTo(w - 0.5, 0.5, w - 0.5, r)
            path.lineTo(w - 0.5, h)
            path.closeSubpath()

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(T.SURFACE))
            p.drawPath(path)

            # 左、顶、右三边细描边（底边不画，与下方白底页眉融为一体）
            border_path = QPainterPath()
            border_path.moveTo(0.5, h)
            border_path.lineTo(0.5, r)
            border_path.quadTo(0.5, 0.5, r, 0.5)
            border_path.lineTo(w - r, 0.5)
            border_path.quadTo(w - 0.5, 0.5, w - 0.5, r)
            border_path.lineTo(w - 0.5, h)
            p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(border_path)

            # 顶部精致蓝色激活指示条
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(T.ACCENT))
            p.drawRoundedRect(QRectF(5.5, 0.5, max(8.0, w - 11.0), 2.2), 1.1, 1.1)

            txt_color = QColor(T.TEXT)
            font = make_font(T.FONT_BODY, 600)
        else:
            if self._hovered:
                hpath = QPainterPath()
                hpath.moveTo(2.0, h - 1.0)
                hpath.lineTo(2.0, r + 2.0)
                hpath.quadTo(2.0, 3.0, r + 1.0, 3.0)
                hpath.lineTo(w - r - 1.0, 3.0)
                hpath.quadTo(w - 2.0, 3.0, w - 2.0, r + 2.0)
                hpath.lineTo(w - 2.0, h - 1.0)
                hpath.closeSubpath()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#E9EEF5"))
                p.drawPath(hpath)
            elif self._show_right_sep:
                p.setPen(QPen(QColor("#DCE1E8"), 1.0))
                p.drawLine(QPoint(int(w - 1), 9), QPoint(int(w - 1), int(h - 9)))

            # 未选中态底端保留 1px 连续分隔线
            p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
            p.drawLine(QPoint(0, int(h - 1)), QPoint(int(w), int(h - 1)))

            txt_color = QColor(T.TEXT if self._hovered else T.TEXT_2)
            font = make_font(T.FONT_BODY, 500 if self._hovered else 400)

        p.setFont(font)
        p.setPen(txt_color)
        area, caption = self._visible_caption(QFontMetrics(font))
        if caption:
            p.drawText(QRectF(area.x(), 2.0, area.width(), h - 3.0),
                       Qt.AlignmentFlag.AlignCenter, caption)
        p.end()


class _ScrollEdge(QWidget):
    """A bare chevron at an overflowing tab edge. No extra toolbar row or frame."""
    def __init__(self, strip, direction):
        super().__init__(strip)
        self.strip, self.direction = strip, direction
        self.setFixedWidth(14)
        self.setCursor(Qt.PointingHandCursor)
        self.hide()
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setToolTip(tr("向左滚动标签") if self.direction < 0 else tr("向右滚动标签"))
        self.setAccessibleName(self.toolTip())

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def paintEvent(self, event):
        bar = self.strip._scroll.horizontalScrollBar()
        pos = bar.value()
        active = pos > bar.minimum() if self.direction < 0 else pos < bar.maximum()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = T.ACCENT if self.underMouse() else T.TEXT_2
        p.setPen(QPen(QColor(color if active else T.LINE_STRONG), 1.5, Qt.SolidLine, Qt.RoundCap))
        cx, cy = self.width()//2, self.height()//2
        for sign in (-1, 1):
            p.drawLine(cx-2*self.direction, cy+sign*4, cx+2*self.direction, cy)
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            bar = self.strip._scroll.horizontalScrollBar()
            bar.setValue(bar.value() + self.direction * max(48, int(bar.pageStep()*.72)))
            event.accept()


class BrowserTabStrip(QWidget):
    """浏览器式连通标签条：支持滚轮横移、插入指示线、拖拽排序与拖出/拖回停靠。"""

    currentChanged = Signal(str)
    tabMoved = Signal(str, int)
    tabDetachRequested = Signal(str, QPoint)
    tabContextMenuRequested = Signal(str, QPoint)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("browserTabStrip")
        self.setFixedHeight(40)
        self._keys: list[str] = []
        self._btns: dict[str, _ConnectedTabButton] = {}
        self._current = ""
        self._drop_indicator_x: int | None = None
        self._drop_highlight = False

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 7, 0, 0)
        outer.setSpacing(0)

        self._scroll = _TabHScrollArea(self)
        self._inner = QWidget(self._scroll)
        self._inner.setObjectName("rpTabInner")
        self._inner.setStyleSheet("QWidget#rpTabInner { background: transparent; border: none; }")
        self._row = QHBoxLayout(self._inner)
        self._row.setContentsMargins(6, 0, 6, 0)
        self._row.setSpacing(0)
        self._row.addStretch(1)
        self._scroll.setWidget(self._inner)
        self.left_edge = _ScrollEdge(self, -1)
        self.right_edge = _ScrollEdge(self, 1)
        outer.addWidget(self.left_edge)
        outer.addWidget(self._scroll, 1)
        outer.addWidget(self.right_edge)
        bar = self._scroll.horizontalScrollBar()
        bar.rangeChanged.connect(self._sync_edges)
        bar.valueChanged.connect(self._repaint_captions)
        bar.rangeChanged.connect(self._repaint_captions)

        # 顶层插入竖线指示器（覆盖在滚动视口上）与拖出悬浮预览卡片
        self._indicator = QFrame(self)
        self._indicator.setFixedWidth(2)
        self._indicator.setStyleSheet(f"background: {T.ACCENT}; border: none; border-radius: 1px;")
        self._indicator.hide()
        self._drag_ghost: _TabDragGhost | None = None

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        bg = QColor("#EBF2FF") if self._drop_highlight else QColor(T.CHROME)
        p.fillRect(self.rect(), bg)
        # 底端 1px 基线（选中标签的透明底端将自然覆盖这段基线，形成无缝连通）
        p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_edges()

    def _sync_edges(self, *_):
        # Compare against full width to avoid hysteresis as the arrows appear.
        overflow = bool(self._keys) and self._inner.minimumSizeHint().width() > self.width()
        self.left_edge.setVisible(overflow)
        self.right_edge.setVisible(overflow)

    def _repaint_captions(self):
        self.left_edge.update()
        self.right_edge.update()
        for button in self._btns.values():
            button.update()

    def set_drop_highlight(self, on: bool) -> None:
        if self._drop_highlight != bool(on):
            self._drop_highlight = bool(on)
            self.update()

    def keys(self) -> list[str]:
        return list(self._keys)

    def current(self) -> str:
        return self._current

    def add_tab(self, key: str, label: str) -> None:
        self.insert_tab(len(self._keys), key, label)

    def insert_tab(self, index: int, key: str, label: str) -> None:
        if key in self._btns:
            self.set_tab_text(key, label)
            return
        idx = max(0, min(int(index), len(self._keys)))
        btn = _ConnectedTabButton(key, label, self._inner)
        btn.tab_clicked.connect(lambda k: self.set_current(k, emit=True))
        btn.drag_moved.connect(self._on_tab_drag_moved)
        btn.drag_outside.connect(self._on_tab_drag_outside)
        btn.drag_finished.connect(self._on_tab_drag_finished)
        btn.detach_triggered.connect(self._on_tab_detach_triggered)
        btn.context_menu_requested.connect(self.tabContextMenuRequested.emit)
        self._keys.insert(idx, key)
        self._btns[key] = btn
        self._row.insertWidget(idx, btn, 0, Qt.AlignmentFlag.AlignBottom)
        if not self._current:
            self.set_current(key, emit=False)
        self._refresh_separators()

    def remove_tab(self, key: str) -> None:
        btn = self._btns.pop(key, None)
        if btn is None:
            return
        idx = self._keys.index(key)
        self._keys.remove(key)
        self._row.removeWidget(btn)
        btn.hide()
        btn.deleteLater()
        if self._current == key:
            self._current = ""
            if self._keys:
                nxt = self._keys[min(idx, len(self._keys) - 1)]
                self.set_current(nxt, emit=True)
        self._refresh_separators()

    def move_tab_key(self, key: str, target_index: int) -> None:
        if key not in self._keys:
            return
        old_idx = self._keys.index(key)
        new_idx = max(0, min(int(target_index), len(self._keys) - 1))
        if old_idx == new_idx:
            return
        btn = self._btns[key]
        self._keys.pop(old_idx)
        self._keys.insert(new_idx, key)
        self._row.removeWidget(btn)
        self._row.insertWidget(new_idx, btn, 0, Qt.AlignmentFlag.AlignBottom)
        self._refresh_separators()

    def clear(self) -> None:
        for key in list(self._keys):
            btn = self._btns.pop(key)
            self._row.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self._keys.clear()
        self._current = ""
        self.clear_drop_indicator()

    def set_tab_text(self, key: str, label: str) -> None:
        btn = self._btns.get(key)
        if btn is not None:
            btn.set_raw_title(label)

    def retranslate_ui(self) -> None:
        self.left_edge.retranslate_ui()
        self.right_edge.retranslate_ui()
        for btn in self._btns.values():
            btn.set_raw_title(btn.raw_title)

    def set_current(self, key: str, emit: bool = False) -> None:
        if key not in self._btns:
            return
        changed = (self._current != key)
        self._current = key
        for k, btn in self._btns.items():
            btn.set_active(k == key)
        self._refresh_separators()
        if self._keys and self._keys[0] == key:
            self._scroll.horizontalScrollBar().setValue(0)
        else:
            self._scroll.ensureWidgetVisible(self._btns[key], 10, 0)
        if emit and changed:
            self.currentChanged.emit(key)

    def _refresh_separators(self) -> None:
        n = len(self._keys)
        for i, key in enumerate(self._keys):
            btn = self._btns[key]
            nxt_active = (i + 1 < n and self._keys[i + 1] == self._current)
            show_sep = (key != self._current) and (not nxt_active) and (i < n - 1)
            btn.set_show_right_sep(show_sep)

    # ------------------------------------------------------------ 拖拽落点计算

    def drop_index_for_global_pos(self, global_pos: QPoint) -> tuple[int, int]:
        """根据全局坐标计算插入索引 (0..len) 与对应指示线本地 x 像素。"""
        local = self.mapFromGlobal(global_pos)
        if not self._keys:
            return 0, 8
        for i, key in enumerate(self._keys):
            btn = self._btns[key]
            tl = btn.mapTo(self, QPoint(0, 0))
            mid_x = tl.x() + btn.width() // 2
            if local.x() < mid_x:
                return i, max(2, tl.x())
        last_btn = self._btns[self._keys[-1]]
        br_x = last_btn.mapTo(self, QPoint(last_btn.width(), 0)).x()
        return len(self._keys), min(self.width() - 3, br_x)

    def show_drop_indicator(self, global_pos: QPoint) -> int:
        idx, x = self.drop_index_for_global_pos(global_pos)
        self._indicator.setGeometry(x - 1, 8, 2, self.height() - 11)
        self._indicator.show()
        self._indicator.raise_()
        return idx

    def _hide_drag_ghost(self) -> None:
        if self._drag_ghost is not None:
            self._drag_ghost.hide()

    def clear_drop_indicator(self) -> None:
        self._indicator.hide()
        self.set_drop_highlight(False)
        self._hide_drag_ghost()

    def _on_tab_drag_moved(self, _key: str, gpos: QPoint) -> None:
        self._hide_drag_ghost()
        self.show_drop_indicator(gpos)

    def _on_tab_drag_outside(self, key: str, gpos: QPoint) -> None:
        self._indicator.hide()
        self.set_drop_highlight(False)
        btn = self._btns.get(key)
        title = btn.text() if btn is not None else key
        if self._drag_ghost is None:
            self._drag_ghost = _TabDragGhost(self)
        self._drag_ghost.show_at(title, gpos)

    def _on_tab_drag_finished(self, key: str, gpos: QPoint) -> None:
        idx, _ = self.drop_index_for_global_pos(gpos)
        self.clear_drop_indicator()
        if key not in self._keys:
            return
        old_idx = self._keys.index(key)
        target = idx - 1 if idx > old_idx else idx
        target = max(0, min(target, len(self._keys) - 1))
        if target != old_idx:
            self.tabMoved.emit(key, target)

    def _on_tab_detach_triggered(self, key: str, gpos: QPoint) -> None:
        self.clear_drop_indicator()
        self.tabDetachRequested.emit(key, gpos)


class DetachedTabWindow(QWidget):
    """由检查器标签页拖出的独立浮动窗口：可自由移动缩放，并可拖回主标签栏任意位置停靠。"""

    redock_requested = Signal(str, int)  # (tab_id, target_index; -1 = saved slot)

    def __init__(
        self,
        owner_panel: "PriorityResultPanel",
        owner_key: object,
        tab_id: str,
        raw_title: str,
        content_widget: QWidget,
        return_index: int = 0,
    ):
        super().__init__(None, Qt.WindowType.Window)
        self._owner_panel = owner_panel
        self.owner_key = owner_key
        self.tab_id = tab_id
        self.raw_title = raw_title
        self.content_widget: QWidget | None = content_widget
        self.return_index = int(return_index)
        self._closing_for_redock = False
        self._disposing = False
        self._header_drag_offset: QPoint | None = None
        self._native_drag_active = False
        self._native_hover_idx: int | None = None
        self._native_release_timer = QTimer(self)
        self._native_release_timer.setInterval(40)
        self._native_release_timer.timeout.connect(self._poll_native_drag_release)

        self.setObjectName("detachedTabWindow")
        self.setWindowTitle(f"{tr(raw_title)} — OrcaView")
        self.resize(400, 560)
        self.setMinimumSize(300, 260)
        self.setStyleSheet(f"QWidget#detachedTabWindow {{ background: {T.SURFACE}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 浏览器式单页拖拽头：拖动此条靠近检查器顶栏即可可视化插入停靠
        self._header = QFrame(self)
        self._header.setObjectName("detachedTabHeader")
        self._header.setFixedHeight(36)
        self._header.setCursor(Qt.CursorShape.OpenHandCursor)
        self._header.setStyleSheet(
            f"QFrame#detachedTabHeader {{ background: {T.CHROME}; border-bottom: 1px solid {T.LINE_STRONG}; }}"
        )
        hrow = QHBoxLayout(self._header)
        hrow.setContentsMargins(8, 5, 8, 0)
        hrow.setSpacing(6)

        self._tab_chip = QLabel(tr(raw_title), self._header)
        self._tab_chip.setFont(make_font(T.FONT_CAPTION, 600))
        self._tab_chip.setStyleSheet(
            f"QLabel {{ background: {T.SURFACE}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE_STRONG}; border-bottom: none;"
            f" border-top: 2px solid {T.ACCENT};"
            " border-top-left-radius: 6px; border-top-right-radius: 6px;"
            " padding: 3px 12px; }"
        )
        self._tab_chip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hrow.addWidget(self._tab_chip, 0, Qt.AlignmentFlag.AlignBottom)

        self._hint_lbl = QLabel("", self._header)
        self._hint_lbl.setFont(make_font(8.0))
        self._hint_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
        self._hint_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hrow.addWidget(self._hint_lbl, 1, Qt.AlignmentFlag.AlignVCenter)

        self._btn_dock = IconButton(
            draw_line_icon("dock_in", 15, T.TEXT_2), tr("停靠回面板"), self._header, size=26
        )
        self._btn_dock.clicked.connect(lambda: self.redock_requested.emit(self.tab_id, -1))
        hrow.addWidget(self._btn_dock, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(self._header)

        self._body_lay = QVBoxLayout()
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        self._body_lay.setSpacing(0)
        outer.addLayout(self._body_lay, 1)

        self._header.installEventFilter(self)
        self.set_content(content_widget)

    def set_content(self, widget: QWidget) -> None:
        if self.content_widget is not None and self.content_widget is not widget:
            self._body_lay.removeWidget(self.content_widget)
            if self.content_widget.property("_ephemeral_tab"):
                self.content_widget.setParent(None)
                self.content_widget.deleteLater()
        self.content_widget = widget
        widget.setParent(self)
        self._body_lay.addWidget(widget, 1)
        widget.show()

    def take_content(self) -> QWidget | None:
        w = self.content_widget
        self.content_widget = None
        if w is not None:
            self._body_lay.removeWidget(w)
            w.setParent(None)
        return w

    def set_raw_title(self, raw_title: str) -> None:
        self.raw_title = raw_title
        disp = tr(raw_title)
        self.setWindowTitle(f"{disp} — OrcaView")
        self._tab_chip.setText(disp)
        self._btn_dock.setToolTip(tr("停靠回面板"))

    def begin_follow_drag(self, global_pos: QPoint) -> None:
        """从主标签栏拖出瞬间立即定位到光标下方，用户继续按住或拖动页眉即可自由摆放。"""
        self.move(global_pos.x() - 90, global_pos.y() - 18)
        self.show()
        self.raise_()
        self.activateWindow()

    def _hit_dock_strip(self, gpos: QPoint) -> int | None:
        panel = self._owner_panel
        if panel is None or not panel.can_accept_redock(self.owner_key):
            return None
        strip = panel.tab_strip
        if not panel.isVisible():
            # 若因全部标签均已拖出导致面板暂时隐藏，监测主窗右侧停靠区边缘以便拖回
            win = panel.window()
            if win is None or not win.isVisible():
                return None
            wrect = QRect(win.mapToGlobal(QPoint(0, 0)), win.size())
            zone = QRect(wrect.right() - 280, wrect.top() + 36, 280, 90)
            if zone.contains(gpos):
                return 0
            return None
        srect = QRect(strip.mapToGlobal(QPoint(0, 0)), strip.size()).adjusted(-24, -24, 24, 34)
        if srect.contains(gpos):
            strip.set_drop_highlight(True)
            return strip.show_drop_indicator(gpos)
        strip.clear_drop_indicator()
        return None

    def eventFilter(self, obj, event) -> bool:
        if obj is self._header:
            et = event.type()
            if et == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                self.redock_requested.emit(self.tab_id, -1)
                return True
            if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._header_drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                self._header.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
            if et == QEvent.Type.MouseMove and self._header_drag_offset is not None:
                gpos = event.globalPosition().toPoint()
                self.move(gpos - self._header_drag_offset)
                self._hit_dock_strip(gpos)
                return True
            if et == QEvent.Type.MouseButtonRelease and self._header_drag_offset is not None:
                gpos = event.globalPosition().toPoint()
                self._header_drag_offset = None
                self._header.setCursor(Qt.CursorShape.OpenHandCursor)
                drop_idx = self._hit_dock_strip(gpos)
                if self._owner_panel is not None:
                    self._owner_panel.tab_strip.clear_drop_indicator()
                if drop_idx is not None:
                    self.redock_requested.emit(self.tab_id, drop_idx)
                return True
        return super().eventFilter(obj, event)

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._header_drag_offset is not None or self._closing_for_redock or self._disposing:
            return
        if QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            gpos = QCursor.pos()
            idx = self._hit_dock_strip(gpos)
            self._native_hover_idx = idx
            if idx is not None:
                self._native_drag_active = True
                if not self._native_release_timer.isActive():
                    self._native_release_timer.start()

    def _poll_native_drag_release(self) -> None:
        if self._closing_for_redock or self._disposing:
            self._native_release_timer.stop()
            return
        if not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._native_release_timer.stop()
            gpos = QCursor.pos()
            idx = self._hit_dock_strip(gpos)
            if idx is None:
                idx = self._native_hover_idx
            self._native_drag_active = False
            self._native_hover_idx = None
            if self._owner_panel is not None:
                self._owner_panel.tab_strip.clear_drop_indicator()
            if idx is not None:
                self.redock_requested.emit(self.tab_id, idx)

    def closeEvent(self, event) -> None:
        self._native_release_timer.stop()
        if self._owner_panel is not None:
            self._owner_panel.tab_strip.clear_drop_indicator()
        if self._disposing or self._closing_for_redock:
            super().closeEvent(event)
            return
        # 用户点关闭独立标签窗：默认安全停靠回主面板（避免误删文档结果页）
        event.ignore()
        self.redock_requested.emit(self.tab_id, -1)


class DeferredPage(QWidget):
    """A lightweight tab whose content is created only when actually requested."""

    def __init__(self, build, *, persistent=False):
        super().__init__()
        self._build = build
        self.content = None
        self.setProperty("_ephemeral_tab", not persistent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setMinimumWidth(0)

    def resolve(self):
        if self._build is not None:
            build, self._build = self._build, None
            try:
                widget = build()
            except Exception:
                self._build = build
                raise
            self.content = widget
            self.layout().addWidget(widget)
        return self.content

    def showEvent(self, event):
        super().showEvent(event)
        # QTabWidget can briefly show several pages while replacing old tabs.
        if self.content is None:
            QTimer.singleShot(0, self, self._shown)

    def _shown(self):
        if self.isVisible():
            self.resolve()


class DockGrip(QWidget):
    """Resize a visible dock or restore one parked at the workspace edge."""

    toggle_requested = Signal()

    def __init__(self, workspace, dock):
        super().__init__(workspace)
        self.workspace, self.dock = workspace, dock
        self.origin = None
        self.collapsed = False
        self.right = True
        self.setFixedSize(15, 48)
        self.setCursor(Qt.SplitHCursor)
        self.hide()
        dock.installEventFilter(self)
        workspace.installEventFilter(self)
        dock.dockLocationChanged.connect(self.sync)
        dock.topLevelChanged.connect(self.sync)
        dock.visibilityChanged.connect(self.sync)
        self.retranslate_ui()

    def set_collapsed(self, on):
        self.collapsed = bool(on)
        self.origin = None
        self.setCursor(Qt.PointingHandCursor if self.collapsed else Qt.SplitHCursor)
        self.retranslate_ui()
        self.sync()

    def retranslate_ui(self):
        tip = tr("展开结果栏") if self.collapsed else tr("拖动调整宽度，单击收起结果栏")
        self.setToolTip(tip)
        self.setAccessibleName(tip)

    def eventFilter(self, obj, event):
        if obj is self.workspace and event.type() in (QEvent.Resize, QEvent.Show):
            self.sync()
        if obj is self.dock and event.type() in (QEvent.Resize, QEvent.Move, QEvent.Show, QEvent.Hide):
            self.sync()
        return False

    def sync(self, *_):
        dock = self.dock
        if self.collapsed and dock.isHidden() and not dock.isFloating():
            edge = self.workspace.width()-self.width()-1 if self.right else 1
            self.move(edge, max(0,(self.workspace.height()-self.height())//2))
            self.show()
            self.raise_()
            self.update()
            return
        if dock.isHidden() or dock.isFloating():
            self.hide()
            return
        self.right = self.workspace.dockWidgetArea(dock) == Qt.RightDockWidgetArea
        edge = dock.x() - 3 if self.right else dock.x() + dock.width() + 3
        self.move(edge - self.width() // 2, dock.y() + (dock.height() - self.height()) // 2)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(T.SURFACE))
        p.setPen(QColor(T.LINE))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 7, 7)
        p.setPen(QPen(QColor(T.TEXT_2), 1.6))
        delta = 2 if self.right != self.collapsed else -2
        for sign in (-1, 1):
            p.drawLine(7 - delta, 24 + 5 * sign, 7 + delta, 24)
            for y in (11, 15):
                p.drawPoint(7, 24 + y * sign)
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.origin = e.globalPosition().toPoint()
            self.width0 = self.dock.width()
            self.dragging = False
            e.accept()

    def mouseMoveEvent(self, e):
        if self.origin is not None and not self.collapsed:
            delta = e.globalPosition().toPoint() - self.origin
            if self.dragging or delta.manhattanLength() >= QApplication.startDragDistance():
                self.dragging = True
                width = self.width0 + (-delta.x() if self.right else delta.x())
                self.workspace.resizeDocks([self.dock], [max(self.dock.minimumWidth(), width)], Qt.Horizontal)

    def mouseReleaseEvent(self, e):
        if self.origin is not None and e.button() == Qt.LeftButton:
            if not self.dragging:
                self.mouseMoveEvent(e)
            self.origin = None
            if not self.dragging:
                self.toggle_requested.emit()


class PriorityResultPanel(QWidget):
    """右侧统一检查器容器：浏览器式连通标签页眉 + 无边框内容区 + 拖出/拖回管理。"""

    active_tab_changed = Signal(str)
    close_requested = Signal()
    dock_show_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inspectorPanel")
        self.setStyleSheet(
            f"QWidget#inspectorPanel {{ background: {T.SURFACE}; "
            f"border-left: 1px solid {T.LINE}; }}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 浏览器式连通页眉（40px）：左侧连通标签条 + 右侧 × 关闭
        header = QFrame(self)
        self._header = header
        header.setObjectName("inspectorHeader")
        header.setFixedHeight(40)
        header.setStyleSheet(
            f"QFrame#inspectorHeader {{ background: {T.CHROME}; border: none; }}"
        )
        hrow = QHBoxLayout(header)
        hrow.setContentsMargins(0, 0, 4, 0)
        hrow.setSpacing(2)

        self.tab_strip = BrowserTabStrip(header)
        self.seg_tabs = self.tab_strip  # 兼容旧调用方访问 .seg_tabs
        self.tab_strip.currentChanged.connect(self._on_strip_changed)
        self.tab_strip.tabMoved.connect(self._on_strip_tab_moved)
        self.tab_strip.tabDetachRequested.connect(self.detach_tab)
        self.tab_strip.tabContextMenuRequested.connect(self._show_tab_context_menu)
        hrow.addWidget(self.tab_strip, 1)

        close_wrap = QFrame(header)
        close_wrap.setStyleSheet(
            f"QFrame {{ background: {T.CHROME}; border: none; border-bottom: 1px solid {T.LINE_STRONG}; }}"
        )
        cw_lay = QHBoxLayout(close_wrap)
        cw_lay.setContentsMargins(2, 4, 2, 4)
        cw_lay.setSpacing(0)
        self.close_button = IconButton(
            draw_line_icon("close", 15, T.TEXT_2), tr("关闭检查器"), close_wrap, size=26
        )
        self.close_button.clicked.connect(self.close_requested.emit)
        cw_lay.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        hrow.addWidget(close_wrap, 0)
        lay.addWidget(header)

        # 内容栈（保留 QTabWidget 兼容读取 .tabs 的调用方，隐藏原生 tabBar）
        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()
        self.tabs.setStyleSheet(
            f"QTabWidget::pane {{ border: none; background: {T.SURFACE}; }}"
        )
        self.tabs.currentChanged.connect(self._on_changed)
        lay.addWidget(self.tabs, 1)

        self._tab_ids: list[str] = []
        self._tab_prios: list[int] = []
        self._tab_raw_titles: dict[str, str] = {}
        self._owner_key: object = "default"
        self._detached_by_owner: dict[object, dict[str, DetachedTabWindow]] = {}
        self._custom_order_by_owner: dict[object, list[str]] = {}
        self._transferring: bool = False
        self._loading_overlay = LoadingProgressOverlay(self)

    def _layout_loading_overlay(self) -> None:
        ov = getattr(self, "_loading_overlay", None)
        if ov is None:
            return
        top = self._header.height() if getattr(self, "_header", None) is not None else 40
        ov.place(QRect(0, top, self.width(), max(0, self.height() - top)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_loading_overlay()

    def set_loading(self, active: bool, text: str = "", pct: int | None = None) -> None:
        """Show result progress below the tab strip and keep the close button usable."""
        ov = self._loading_overlay
        if not active:
            ov.hide_progress()
            return
        self._layout_loading_overlay()
        ov.show_progress(pct, text or tr("三维分子已就绪，正在后台解析优化曲线与计算详情"),
                         title=tr("正在加载计算结果…"), opaque=True, rect=ov.geometry(), task=self._owner_key)

    def is_loading(self) -> bool:
        return bool(getattr(self, "_loading_overlay", None) is not None and not self._loading_overlay.isHidden())

    def minimumSizeHint(self):
        return QSize(220, 48)

    # ------------------------------------------------------------ 文档归属与独立窗管理

    def _detached_map(self, owner_key: object | None = None) -> dict[str, DetachedTabWindow]:
        key = self._owner_key if owner_key is None else owner_key
        return self._detached_by_owner.setdefault(key, {})

    def set_owner(self, owner_key: object) -> None:
        """切换当前活动文档：隐藏旧文档的独立浮动标签窗，恢复新文档的独立浮动标签窗。"""
        if owner_key == self._owner_key:
            return
        for win in self._detached_map(self._owner_key).values():
            try:
                win.hide()
            except RuntimeError:
                pass
        self._owner_key = owner_key
        for win in self._detached_map(self._owner_key).values():
            try:
                win.show()
                win.raise_()
            except RuntimeError:
                pass

    def can_accept_redock(self, owner_key: object) -> bool:
        return owner_key == self._owner_key

    def dispose_owner(self, owner_key: object) -> None:
        """文档关闭时彻底销毁其所有拖出的独立标签窗口及临时控件，禁止触发回停。"""
        detached = self._detached_by_owner.pop(owner_key, {})
        self._custom_order_by_owner.pop(owner_key, None)
        for win in list(detached.values()):
            try:
                win._disposing = True
                w = win.take_content()
                if w is not None and w.property("_ephemeral_tab"):
                    w.deleteLater()
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass

    def close_all_detached(self) -> None:
        for key in list(self._detached_by_owner.keys()):
            self.dispose_owner(key)

    def detached_windows(self, owner_key: object | None = None) -> dict[str, DetachedTabWindow]:
        return dict(self._detached_map(owner_key))

    def widget_for_tab(self, tab_id: str, *, create=True) -> QWidget | None:
        if tab_id in self._tab_ids:
            widget = self.tabs.widget(self._tab_ids.index(tab_id))
        else:
            win = self._detached_map().get(tab_id)
            widget = win.content_widget if win is not None else None
        if isinstance(widget, DeferredPage):
            return widget.resolve() if create else widget.content
        return widget

    def retranslate_ui(self) -> None:
        if hasattr(self, "grip"):
            self.grip.retranslate_ui()
        self.close_button.setToolTip(tr("关闭检查器"))
        self.tab_strip.retranslate_ui()
        for i, tid in enumerate(self._tab_ids):
            raw = self._tab_raw_titles.get(tid, self.tabs.tabText(i))
            self.tabs.setTabText(i, tr(raw))
        for dmap in self._detached_by_owner.values():
            for win in dmap.values():
                try:
                    win.set_raw_title(win.raw_title)
                except RuntimeError:
                    pass

    # ------------------------------------------------------------ 拖出 / 拖回 / 排序

    def _record_custom_order(self) -> None:
        order = list(self._tab_ids)
        for tid in self._detached_map():
            if tid not in order:
                order.append(tid)
        self._custom_order_by_owner[self._owner_key] = order

    def _on_strip_tab_moved(self, tab_id: str, target_idx: int) -> None:
        self.move_tab(tab_id, target_idx)

    def move_tab(self, tab_id: str, target_idx: int) -> bool:
        if tab_id not in self._tab_ids:
            return False
        old_idx = self._tab_ids.index(tab_id)
        new_idx = max(0, min(int(target_idx), len(self._tab_ids) - 1))
        if old_idx == new_idx:
            return False
        self._transferring = True
        self.tabs.blockSignals(True)
        self.tab_strip.blockSignals(True)
        try:
            cur_id = self.current_tab_id()
            self.tabs.tabBar().moveTab(old_idx, new_idx)
            self.tab_strip.move_tab_key(tab_id, new_idx)
            self._tab_ids.insert(new_idx, self._tab_ids.pop(old_idx))
            self._tab_prios.insert(new_idx, self._tab_prios.pop(old_idx))
            if cur_id and cur_id in self._tab_ids:
                cidx = self._tab_ids.index(cur_id)
                self.tabs.setCurrentIndex(cidx)
                self.tab_strip.set_current(cur_id, emit=False)
        finally:
            self.tab_strip.blockSignals(False)
            self.tabs.blockSignals(False)
            self._transferring = False
        self._record_custom_order()
        return True

    def detach_tab(self, tab_id: str, global_pos: QPoint | None = None) -> DetachedTabWindow | None:
        """将指定标签页从右侧检查器拖出为独立可移动窗口。"""
        if tab_id not in self._tab_ids:
            return self._detached_map().get(tab_id)
        idx = self._tab_ids.index(tab_id)
        raw_title = self._tab_raw_titles.get(tab_id, self.tabs.tabText(idx))
        widget = self.tabs.widget(idx)
        if widget is None:
            return None

        self._transferring = True
        self.tabs.blockSignals(True)
        self.tab_strip.blockSignals(True)
        try:
            self.tabs.removeTab(idx)
            self.tab_strip.remove_tab(tab_id)
            self._tab_ids.pop(idx)
            self._tab_prios.pop(idx)
            cur = self.current_tab_id()
            if cur:
                self.tab_strip.set_current(cur, emit=False)
        finally:
            self.tab_strip.blockSignals(False)
            self.tabs.blockSignals(False)
            self._transferring = False

        win = DetachedTabWindow(
            self, self._owner_key, tab_id, raw_title, widget, return_index=idx
        )
        win.redock_requested.connect(self._on_detached_redock)
        self._detached_map()[tab_id] = win
        if global_pos is not None:
            win.begin_follow_drag(global_pos)
        else:
            anchor = self.mapToGlobal(QPoint(20, 40))
            win.move(anchor.x() - 40, anchor.y() + 20)
            win.show()
            win.raise_()
        cur_after = self.current_tab_id()
        if cur_after is not None:
            self.active_tab_changed.emit(cur_after)
        return win

    def _on_detached_redock(self, tab_id: str, target_index: int) -> None:
        idx = None if target_index < 0 else int(target_index)
        self.redock_tab(tab_id, index=idx)

    def redock_tab(self, tab_id: str, *, index: int | None = None) -> bool:
        """将已拖出的独立窗口重新停靠回检查器标签栏（支持指定插入槽位，实现任意顺序重排）。"""
        dmap = self._detached_map()
        win = dmap.pop(tab_id, None)
        if win is None:
            return False
        widget = win.take_content()
        raw_title = win.raw_title
        fallback_idx = win.return_index
        win._closing_for_redock = True
        try:
            win.close()
            win.deleteLater()
        except RuntimeError:
            pass
        if widget is None:
            return False

        ins = fallback_idx if index is None else int(index)
        ins = max(0, min(ins, len(self._tab_ids)))
        prio = DEFAULT_PRIORITY.get(tab_id, 100)

        self._transferring = True
        self.tabs.blockSignals(True)
        self.tab_strip.blockSignals(True)
        try:
            self._tab_raw_titles[tab_id] = raw_title
            self.tabs.insertTab(ins, widget, tr(raw_title))
            self.tab_strip.insert_tab(ins, tab_id, raw_title)
            self._tab_ids.insert(ins, tab_id)
            self._tab_prios.insert(ins, prio)
            self.tabs.setCurrentIndex(ins)
            self.tab_strip.set_current(tab_id, emit=False)
        finally:
            self.tab_strip.blockSignals(False)
            self.tabs.blockSignals(False)
            self._transferring = False

        if index is not None:
            self._record_custom_order()
        self.dock_show_requested.emit()
        self.active_tab_changed.emit(tab_id)
        return True

    def _show_tab_context_menu(self, tab_id: str, global_pos: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction(
            draw_line_icon("pop_out", 14, T.TEXT_2),
            tr("弹出为独立窗口"),
            lambda: self.detach_tab(tab_id),
        )
        menu.exec(global_pos)

    # ------------------------------------------------------------ 标准标签页接口（向后兼容）

    def _on_strip_changed(self, tab_id: str) -> None:
        if self._transferring:
            return
        if tab_id in self._tab_ids:
            idx = self._tab_ids.index(tab_id)
            if self.tabs.currentIndex() != idx:
                self.tabs.setCurrentIndex(idx)

    def _sort_entries(self, normalized: list[tuple[int, str, str, QWidget]]) -> list[tuple[int, str, str, QWidget]]:
        custom = self._custom_order_by_owner.get(self._owner_key)
        if custom:
            rank = {tid: i for i, tid in enumerate(custom)}
            return sorted(
                normalized,
                key=lambda x: (0, rank[x[1]]) if x[1] in rank else (1, x[0]),
            )
        return sorted(normalized, key=lambda x: x[0])

    def set_available_tabs(
        self,
        items: list[tuple[str, str, QWidget]] | list[tuple[str, str, QWidget, int]],
        *,
        preferred_tab: str | None = None,
        owner_key: object | None = None,
    ):
        """设置当前文件可用的结果标签页：[(tab_id, title, widget[, priority]), ...]。"""
        if owner_key is not None:
            self.set_owner(owner_key)

        dmap = self._detached_map()
        incoming_ids = {entry[0] for entry in items}
        # 清理当前文档中不再存在的独立窗口
        for stale_id in [tid for tid in dmap if tid not in incoming_ids]:
            win = dmap.pop(stale_id)
            try:
                win._disposing = True
                w = win.take_content()
                if w is not None and w.property("_ephemeral_tab"):
                    w.deleteLater()
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass

        self.tabs.blockSignals(True)
        self.tab_strip.blockSignals(True)
        keep_widgets = {entry[2] for entry in items}
        for win in dmap.values():
            if win.content_widget is not None:
                keep_widgets.add(win.content_widget)
        while self.tabs.count():
            old_w = self.tabs.widget(0)
            self.tabs.removeTab(0)
            if (old_w is not None and old_w not in keep_widgets
                    and old_w.property("_ephemeral_tab")):
                old_w.setParent(None)
                old_w.deleteLater()
        self.tab_strip.clear()
        self._tab_ids.clear()
        self._tab_prios.clear()

        docked_entries: list[tuple[int, str, str, QWidget]] = []
        for entry in items:
            if len(entry) == 4:
                tid, title, w, prio = entry
            else:
                tid, title, w = entry
                prio = DEFAULT_PRIORITY.get(tid, 100)
            self._tab_raw_titles[tid] = title
            if tid in dmap:
                # 若该标签页正以独立窗口形式打开，原地更新其内容而不强制收回
                win = dmap[tid]
                win.set_raw_title(title)
                if win.content_widget is not w:
                    win.set_content(w)
                continue
            docked_entries.append((prio, tid, title, w))

        for prio, tid, title, w in self._sort_entries(docked_entries):
            self.tabs.addTab(w, tr(title))
            self.tab_strip.add_tab(tid, title)
            self._tab_ids.append(tid)
            self._tab_prios.append(prio)

        if self._tab_ids:
            if preferred_tab and preferred_tab in self._tab_ids:
                idx = self._tab_ids.index(preferred_tab)
            else:
                idx = 0
            self.tabs.setCurrentIndex(idx)
            self.tab_strip.set_current(self._tab_ids[idx], emit=False)

        self.tab_strip.blockSignals(False)
        self.tabs.blockSignals(False)
        cur = self.current_tab_id()
        if cur is not None:
            self.active_tab_changed.emit(cur)

    def upsert_tab(
        self,
        tab_id: str,
        title: str,
        widget: QWidget,
        *,
        priority: int | None = None,
        select: bool = False,
    ) -> None:
        """按优先级（或已自定义顺序）插入或更新单个标签页，不打断其他标签页。"""
        prio = DEFAULT_PRIORITY.get(tab_id, 100) if priority is None else int(priority)
        self._tab_raw_titles[tab_id] = title

        # 若该标签页当前正以独立窗口形式打开，直接原地更新并聚焦
        dmap = self._detached_map()
        if tab_id in dmap:
            win = dmap[tab_id]
            win.set_raw_title(title)
            if win.content_widget is not widget:
                win.set_content(widget)
            if select:
                win.show()
                win.raise_()
                win.activateWindow()
                self.active_tab_changed.emit(tab_id)
            return

        self.tabs.blockSignals(True)
        self.tab_strip.blockSignals(True)
        if tab_id in self._tab_ids:
            idx = self._tab_ids.index(tab_id)
            if self.tabs.widget(idx) is widget:
                self.tabs.setTabText(idx, tr(title))
                self.tab_strip.set_tab_text(tab_id, title)
                self._tab_prios[idx] = prio
                if select:
                    self.tabs.setCurrentIndex(idx)
                    self.tab_strip.set_current(tab_id, emit=False)
                self.tab_strip.blockSignals(False)
                self.tabs.blockSignals(False)
                if select:
                    self.active_tab_changed.emit(tab_id)
                return
            old_w = self.tabs.widget(idx)
            self.tabs.removeTab(idx)
            if old_w is not None and old_w is not widget and old_w.property("_ephemeral_tab"):
                old_w.setParent(None)
                old_w.deleteLater()
            self.tab_strip.remove_tab(tab_id)
            self._tab_ids.pop(idx)
            self._tab_prios.pop(idx)

        ins = 0
        while ins < len(self._tab_prios) and self._tab_prios[ins] <= prio:
            ins += 1
        self.tabs.insertTab(ins, widget, tr(title))
        self.tab_strip.insert_tab(ins, tab_id, title)
        self._tab_ids.insert(ins, tab_id)
        self._tab_prios.insert(ins, prio)
        if select or len(self._tab_ids) == 1:
            self.tabs.setCurrentIndex(ins)
            self.tab_strip.set_current(tab_id, emit=False)
        self.tab_strip.blockSignals(False)
        self.tabs.blockSignals(False)
        if select or len(self._tab_ids) == 1:
            self.active_tab_changed.emit(tab_id)

    def remove_tab(self, tab_id: str) -> None:
        dmap = self._detached_map()
        if tab_id in dmap:
            win = dmap.pop(tab_id)
            try:
                win._disposing = True
                w = win.take_content()
                if w is not None and w.property("_ephemeral_tab"):
                    w.deleteLater()
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass
            return
        if tab_id not in self._tab_ids:
            return
        idx = self._tab_ids.index(tab_id)
        self.tabs.blockSignals(True)
        self.tab_strip.blockSignals(True)
        self.tabs.removeTab(idx)
        self.tab_strip.remove_tab(tab_id)
        self._tab_ids.pop(idx)
        self._tab_prios.pop(idx)
        cur = self.current_tab_id()
        if cur:
            self.tab_strip.set_current(cur, emit=False)
        self.tab_strip.blockSignals(False)
        self.tabs.blockSignals(False)

    def clear_tabs(self) -> None:
        self.tabs.blockSignals(True)
        self.tab_strip.blockSignals(True)
        while self.tabs.count():
            old_w = self.tabs.widget(0)
            self.tabs.removeTab(0)
            if old_w is not None and old_w.property("_ephemeral_tab"):
                old_w.setParent(None)
                old_w.deleteLater()
        self.tab_strip.clear()
        self._tab_ids.clear()
        self._tab_prios.clear()
        self.tab_strip.blockSignals(False)
        self.tabs.blockSignals(False)

    def select_tab(self, tab_id: str) -> bool:
        if tab_id in self._tab_ids:
            idx = self._tab_ids.index(tab_id)
            self.tabs.setCurrentIndex(idx)
            self.tab_strip.set_current(tab_id, emit=False)
            return True
        win = self._detached_map().get(tab_id)
        if win is not None:
            win.show()
            win.raise_()
            win.activateWindow()
            return True
        return False

    def current_tab_id(self) -> str | None:
        idx = self.tabs.currentIndex()
        if 0 <= idx < len(self._tab_ids):
            return self._tab_ids[idx]
        return None

    def available_tab_ids(self) -> list[str]:
        ids = list(self._tab_ids)
        for tid in self._detached_map():
            if tid not in ids:
                ids.append(tid)
        return ids

    def _on_changed(self, idx: int):
        if self._transferring:
            return
        if 0 <= idx < len(self._tab_ids):
            tid = self._tab_ids[idx]
            self.tab_strip.set_current(tid, emit=False)
            self.active_tab_changed.emit(tid)
