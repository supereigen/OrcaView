"""Small painted glyphs for the monitor's navigation and task list."""

from __future__ import annotations

from functools import lru_cache
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QToolButton
from core import ui_tokens as T

COLORS = {
    "running": T.SUCCESS,
    "queued": T.WARNING,
    "done": T.ACCENT,
    "failed": T.DANGER,
    "unknown": T.TEXT_MUTED,
}


def paint_mark(p, rect, key, color=None):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(rect.topLeft())
    p.scale(rect.width() / 20, rect.height() / 20)
    ink = QColor(color or COLORS.get(key, T.TEXT_2))

    def pen(width=1.7):
        p.setPen(QPen(ink, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))

    def stroke(*points):
        path = QPainterPath(QPointF(*points[0]))
        for xy in points[1:]:
            path.lineTo(*xy)
        p.drawPath(path)

    pen()
    p.setBrush(Qt.NoBrush)
    if key == "running":
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        p.drawEllipse(QPointF(10, 10), 6, 6)
    elif key in ("done", "queued", "failed"):
        p.drawEllipse(QPointF(10, 10), 7.6, 7.6)
        if key == "done":
            stroke((6, 10), (9, 13), (14, 7.5))
        elif key == "queued":
            stroke((10, 5.7), (10, 10), (13.4, 12.3))
        else:
            stroke((10, 5.8), (10, 10.8))
            pen(2.2)
            p.drawPoint(QPointF(10, 14))
    elif key == "unknown":
        stroke((3, 3), (17, 17))
        stroke((10.5, 5), (12, 3.5), (15, 3), (17, 5), (17, 7.5), (14.5, 10))
        stroke((5, 10), (3, 12), (3, 15), (5, 17), (8, 17), (10, 15))
    elif key in ("pin", "pinned"):
        p.translate(10, 10)
        p.rotate(38)
        p.translate(-10, -10)
        if key == "pinned":
            p.setBrush(ink)
        stroke(
            (5.7, 2.6),
            (14.3, 2.6),
            (13.0, 4.6),
            (13.0, 9),
            (15.7, 12),
            (4.3, 12),
            (7, 9),
            (7, 4.6),
            (5.7, 2.6),
        )
        stroke((10, 12), (10, 18))
    elif key == "close":
        stroke((5, 5), (15, 15))
        stroke((5, 15), (15, 5))
    elif key == "plus":
        stroke((3, 10), (17, 10))
        stroke((10, 3), (10, 17))
    elif key in ("split", "collapse"):
        p.drawRoundedRect(QRectF(2, 3, 16, 14), 2, 2)
        if key == "split":
            stroke((10, 3), (10, 17))
        else:
            stroke((6, 3), (6, 17))
            stroke((14, 6.5), (10.5, 10), (14, 13.5))
    elif key == "list":
        for y in (5, 10, 15):
            stroke((7, y), (17, y))
            p.drawPoint(QPointF(3, y))
    elif key == "detach":
        stroke((11, 3), (17, 3), (17, 9))
        stroke((17, 3), (9, 11))
        stroke((8, 4), (3, 4), (3, 17), (16, 17), (16, 12))
    elif key == "restore":
        stroke((4, 16), (16, 4))
        stroke((7, 4), (16, 4), (16, 13))
    elif key == "join":
        stroke((13, 3), (17, 3), (17, 17), (4, 17), (4, 13))
        stroke((10, 4), (4, 4), (4, 10))
        stroke((4, 4), (13, 13))
    p.restore()


@lru_cache(maxsize=72)
def icon(key, color="", size=16):
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)
    with QPainter(pm) as p:
        paint_mark(p, QRectF(0, 0, size, size), key, color or None)
    return QIcon(pm)


def tool(parent, glyph, label, *, small=False):
    b = QToolButton(parent)
    b.setFocusPolicy(Qt.NoFocus)
    b.setCursor(Qt.PointingHandCursor)
    b.setIcon(icon(glyph))
    b.setToolTip(label)
    b.setAccessibleName(label)
    b.setAutoRaise(True)
    side = 21 if small else 29
    b.setFixedSize(side, side)
    b.setStyleSheet(f"""
        QToolButton {{ background:transparent; padding:0; border:0; border-radius:5px; }}
        QToolButton:hover {{ background:{T.HOVER}; }}
        QToolButton:pressed {{ background:{T.PRESSED}; }}
    """)
    return b
