"""元素片段的键线示意。位点顺序与放置模板一致。"""
from functools import lru_cache
from math import atan2, cos, hypot, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF

from .chemistry import COORDINATION_GEOMS, ELEMENT_FRAGMENTS


@lru_cache(maxsize=256)
def fragment_icon(symbol, key):
    fragment = ELEMENT_FRAGMENTS[key]
    pix = QPixmap(144, 104)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(2, 2)
    ink = QColor("#27394c")
    center = QPointF(36, 26)
    angles = []
    for (x, y, z), order in zip(COORDINATION_GEOMS[fragment.geometry]["vectors"], fragment.orders):
        dx, dy = x + 0.41 * z, -0.81 * y + 0.56 * z
        length = hypot(dx, dy)
        unit = QPointF(dx / length, dy / length)
        normal = QPointF(-unit.y(), unit.x())
        start = center + unit * 9
        end = center + unit * (15 + 8 * min(1, length))
        angles.append(atan2(dy, dx) % (2 * pi))
        painter.setPen(QPen(ink, 1.35))
        if order == 1 and z > 0.32:
            painter.setBrush(ink)
            painter.drawPolygon(QPolygonF([start, end + normal * 2.4, end - normal * 2.4]))
        elif order == 1 and z < -0.32:
            for step in range(1, 6):
                point = start + (end - start) * (step / 5)
                half = normal * (step * 0.46)
                painter.drawLine(point - half, point + half)
        else:
            offsets = {0.5: (0,), 1: (0,), 2: (-1.6, 1.6), 3: (-2.8, 0, 2.8), 15: (-1.6, 1.6)}.get(order, (0,))
            for offset in offsets:
                style = Qt.DashLine if (order == 0.5 or (order == 15 and offset > 0)) else Qt.SolidLine
                painter.setPen(QPen(ink, 1.35, style))
                painter.drawLine(start + normal * offset, end + normal * offset)
    painter.setBrush(ink)
    painter.setPen(Qt.NoPen)
    for _ in range(fragment.lone_pairs):
        ordered = sorted(angles)
        gaps = [(b - a, a) for a, b in zip(ordered, ordered[1:] + [ordered[0] + 2 * pi])]
        gap, a = max(gaps)
        angle = (a + gap / 2) % (2 * pi)
        angles.append(angle)
        for delta in (-0.16, 0.16):
            dot = center + QPointF(cos(angle + delta), sin(angle + delta)) * 12
            painter.drawEllipse(dot, 1.25, 1.25)
    painter.setPen(ink)
    font = QFont()
    font.setPixelSize(13)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(QRectF(21, 14, 30, 24), Qt.AlignCenter, symbol)
    painter.end()
    return QIcon(pix)
