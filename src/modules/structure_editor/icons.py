# -*- coding: utf-8 -*-
"""structure_editor.icons —— 原创纯矢量 QPainter 工具图标集。

设计原则：
- 100% 纯 PySide6 QPainter 矢量绘制（2x HiDPI 抗锯齿），零外部图片依赖；
- 原创现代科研图标语言（元素周期表用 H 而非 C，新增原子采用轨道核+加号，
  键长/键级/键角/二面角分别用 2/2(=)/3(∠)/4(扭转弧) 球棍直观表达，
  删除用键上红叉 ✕），不抄袭任何旧软件位图。
"""
from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap,
    QRadialGradient,
)

# 品牌主视觉统一三色系（深海虎鲸藏青 + 宝石蓝波函数瓣 + 绯红波函数瓣 + 纯白空心核环）
NAVY = QColor(18, 31, 66)
SAPPHIRE = QColor(43, 99, 217)
SAPPHIRE_SOFT = QColor(43, 99, 217, 36)
SAPPHIRE_MIST = QColor(43, 99, 217, 20)
RUBY = QColor(224, 62, 82)
RUBY_SOFT = QColor(224, 62, 82, 38)
EMERALD = QColor(16, 185, 129)
MUTED = QColor(100, 116, 139)
MUTED_SOFT = QColor(148, 163, 184)
WHITE = QColor(255, 255, 255)


def _ring_node(p: QPainter, cx: float, cy: float, r: float,
               color: QColor = NAVY, stroke: float = 4.2) -> None:
    """绘制与主视觉中心一致的空心纯白内核圆环原子节点。"""
    p.save()
    p.setPen(QPen(color, stroke, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(WHITE)
    p.drawEllipse(QPointF(cx, cy), r, r)
    p.restore()


def _solid_node(p: QPainter, cx: float, cy: float, r: float,
                color: QColor = NAVY, white_rim: float = 0.0) -> None:
    """绘制利落实心终端原子节点。"""
    p.save()
    if white_rim > 0.0:
        p.setPen(QPen(WHITE, white_rim))
    else:
        p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(cx, cy), r, r)
    p.restore()


def _halo(p: QPainter, cx: float, cy: float, r: float,
          base: QColor, peak_alpha: int = 110) -> None:
    """绘制半透明轨道波函数光晕。"""
    p.save()
    rg = QRadialGradient(cx, cy, r)
    rg.setColorAt(0.0, QColor(base.red(), base.green(), base.blue(), peak_alpha))
    rg.setColorAt(0.65, QColor(base.red(), base.green(), base.blue(), peak_alpha // 3))
    rg.setColorAt(1.0, QColor(base.red(), base.green(), base.blue(), 0))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(rg))
    p.drawEllipse(QPointF(cx, cy), r, r)
    p.restore()


def _stick(p: QPainter, x1: float, y1: float, x2: float, y2: float,
           color: QColor = NAVY, width: float = 3.8) -> None:
    p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _draw_select_click(p: QPainter) -> None:
    _halo(p, 44.0, 19.0, 12.5, SAPPHIRE, 96)
    _ring_node(p, 44.0, 19.0, 6.6, SAPPHIRE, 3.6)
    path = QPainterPath()
    path.moveTo(15.0, 12.0)
    path.lineTo(15.0, 46.5)
    path.lineTo(24.2, 37.5)
    path.lineTo(31.0, 50.5)
    path.lineTo(37.2, 47.4)
    path.lineTo(30.4, 34.4)
    path.lineTo(42.5, 34.4)
    path.closeSubpath()
    p.setPen(QPen(NAVY, 2.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(WHITE)
    p.drawPath(path)


def _draw_select_box(p: QPainter) -> None:
    p.setPen(QPen(SAPPHIRE, 2.5, Qt.DashLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(SAPPHIRE_MIST)
    p.drawRoundedRect(QRectF(10.0, 12.0, 44.0, 40.0), 5.0, 5.0)
    _stick(p, 23.0, 35.0, 41.0, 26.0, NAVY, 3.4)
    _ring_node(p, 23.0, 35.0, 5.8, NAVY, 3.4)
    _solid_node(p, 41.0, 26.0, 5.0, SAPPHIRE)
    p.setPen(Qt.NoPen)
    p.setBrush(SAPPHIRE)
    for x, y in ((10.0, 12.0), (54.0, 12.0), (10.0, 52.0), (54.0, 52.0)):
        p.drawRoundedRect(QRectF(x - 2.8, y - 2.8, 5.6, 5.6), 1.4, 1.4)


def _draw_select_lasso(p: QPainter) -> None:
    path = QPainterPath(QPointF(14.0, 38.0))
    path.cubicTo(8.0, 16.0, 30.0, 8.0, 46.0, 16.0)
    path.cubicTo(58.0, 22.0, 56.0, 46.0, 38.0, 48.0)
    path.cubicTo(26.0, 50.0, 20.0, 44.0, 14.0, 38.0)
    p.setPen(QPen(SAPPHIRE, 2.6, Qt.DashLine, Qt.RoundCap))
    p.setBrush(SAPPHIRE_MIST)
    p.drawPath(path)
    p.setPen(QPen(SAPPHIRE, 2.6, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(16.0, 41.5), QPointF(10.0, 53.5))
    _solid_node(p, 10.0, 53.5, 2.6, SAPPHIRE)
    _stick(p, 28.0, 28.0, 42.0, 33.5, NAVY, 3.2)
    _ring_node(p, 28.0, 28.0, 5.4, NAVY, 3.3)
    _solid_node(p, 42.0, 33.5, 4.6, SAPPHIRE)


def _draw_hide_atoms(p: QPainter) -> None:
    eye = QPainterPath(QPointF(9.5, 32.0))
    eye.quadTo(32.0, 14.0, 54.5, 32.0)
    eye.quadTo(32.0, 50.0, 9.5, 32.0)
    p.setPen(QPen(NAVY, 2.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(SAPPHIRE_MIST)
    p.drawPath(eye)
    _ring_node(p, 32.0, 32.0, 6.2, MUTED, 3.2)
    p.setPen(QPen(WHITE, 5.6, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(14.0, 50.0), QPointF(50.0, 14.0))
    p.setPen(QPen(RUBY, 3.2, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(14.0, 50.0), QPointF(50.0, 14.0))


def _draw_unhide_atoms(p: QPainter) -> None:
    eye = QPainterPath(QPointF(9.5, 32.0))
    eye.quadTo(32.0, 13.5, 54.5, 32.0)
    eye.quadTo(32.0, 50.5, 9.5, 32.0)
    p.setPen(QPen(NAVY, 2.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(SAPPHIRE_SOFT)
    p.drawPath(eye)
    _ring_node(p, 32.0, 32.0, 6.8, SAPPHIRE, 3.8)


def _draw_element_h(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 2.8))
    p.setBrush(WHITE)
    p.drawRoundedRect(QRectF(9.5, 9.5, 45.0, 45.0), 8.0, 8.0)
    p.setPen(Qt.NoPen)
    p.setBrush(SAPPHIRE)
    p.drawRoundedRect(QRectF(12.5, 12.5, 39.0, 5.5), 2.5, 2.5)
    p.setPen(MUTED)
    p.setFont(QFont("Segoe UI", 8, QFont.Bold))
    p.drawText(QRectF(13.5, 19.0, 12.0, 12.0), Qt.AlignLeft | Qt.AlignTop, "1")
    p.setPen(NAVY)
    p.setFont(QFont("Segoe UI", 19, QFont.Bold))
    p.drawText(QRectF(14.0, 22.0, 38.0, 30.0), Qt.AlignCenter, "H")


def _draw_add_atom(p: QPainter) -> None:
    _halo(p, 27.0, 35.0, 19.5, SAPPHIRE, 78)
    p.setPen(QPen(SAPPHIRE, 2.3, Qt.DashLine))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(27.0, 35.0), 17.5, 17.5)
    _ring_node(p, 27.0, 35.0, 8.6, NAVY, 4.4)
    p.setPen(QPen(WHITE, 2.6))
    p.setBrush(SAPPHIRE)
    p.drawEllipse(QPointF(47.0, 17.0), 11.0, 11.0)
    p.setPen(QPen(WHITE, 3.0, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(47.0, 12.0), QPointF(47.0, 22.0))
    p.drawLine(QPointF(42.0, 17.0), QPointF(52.0, 17.0))


def _draw_fragment_ring(p: QPainter) -> None:
    cx, cy, r = 32.0, 32.0, 19.8
    pts = [
        QPointF(cx + r * math.cos(math.radians(60 * k - 30)),
                cy + r * math.sin(math.radians(60 * k - 30)))
        for k in range(6)
    ]
    path = QPainterPath(pts[0])
    for pt in pts[1:]:
        path.lineTo(pt)
    path.closeSubpath()
    p.setPen(QPen(NAVY, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(SAPPHIRE_MIST)
    p.drawPath(path)
    p.setPen(QPen(SAPPHIRE, 2.4))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(cx, cy), 10.2, 10.2)
    for k, pt in enumerate(pts):
        if k == 0:
            _ring_node(p, pt.x(), pt.y(), 3.8, NAVY, 2.6)
        else:
            _solid_node(p, pt.x(), pt.y(), 2.9, NAVY)


def _draw_bond_len(p: QPainter) -> None:
    _stick(p, 15.5, 25.0, 48.5, 25.0, NAVY, 4.0)
    _ring_node(p, 15.5, 25.0, 7.6, NAVY, 4.0)
    _ring_node(p, 48.5, 25.0, 7.6, SAPPHIRE, 4.0)
    y = 47.0
    p.setPen(QPen(RUBY, 2.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(14.5, y), QPointF(49.5, y))
    p.drawLine(QPointF(14.5, y), QPointF(20.5, y - 4.6))
    p.drawLine(QPointF(14.5, y), QPointF(20.5, y + 4.6))
    p.drawLine(QPointF(49.5, y), QPointF(43.5, y - 4.6))
    p.drawLine(QPointF(49.5, y), QPointF(43.5, y + 4.6))


def _draw_bond_order(p: QPainter) -> None:
    _stick(p, 16.0, 27.2, 48.0, 27.2, NAVY, 3.4)
    _stick(p, 16.0, 36.8, 48.0, 36.8, SAPPHIRE, 3.4)
    _ring_node(p, 15.0, 32.0, 7.8, NAVY, 4.2)
    _ring_node(p, 49.0, 32.0, 7.8, NAVY, 4.2)


def _draw_bond_angle(p: QPainter) -> None:
    ax, ay = 16.0, 47.5
    bx, by = 45.5, 16.0
    cx, cy = 50.0, 47.5
    p.setPen(QPen(RUBY, 2.8, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(RUBY_SOFT)
    sector = QPainterPath(QPointF(ax, ay))
    sector.arcTo(QRectF(ax - 17.5, ay - 17.5, 35.0, 35.0), 0, 47)
    sector.closeSubpath()
    p.drawPath(sector)
    _stick(p, ax, ay, bx, by, NAVY, 3.6)
    _stick(p, ax, ay, cx, cy, NAVY, 3.6)
    _ring_node(p, ax, ay, 6.8, SAPPHIRE, 3.8)
    _solid_node(p, bx, by, 5.4, NAVY)
    _solid_node(p, cx, cy, 5.4, NAVY)


def _draw_dihedral(p: QPainter) -> None:
    p1 = (11.0, 46.0)
    p2 = (24.0, 21.5)
    p3 = (40.0, 42.5)
    p4 = (53.0, 18.0)
    _stick(p, *p1, *p2, NAVY, 3.3)
    _stick(p, *p2, *p3, SAPPHIRE, 3.8)
    _stick(p, *p3, *p4, NAVY, 3.3)
    p.setPen(QPen(RUBY, 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(21.0, 22.0, 22.0, 20.0), 22 * 16, 198 * 16)
    p.drawLine(QPointF(22.0, 36.0), QPointF(27.2, 38.0))
    p.drawLine(QPointF(22.0, 36.0), QPointF(23.0, 30.2))
    _solid_node(p, *p1, 5.0, NAVY)
    _ring_node(p, *p2, 5.8, SAPPHIRE, 3.4)
    _ring_node(p, *p3, 5.8, SAPPHIRE, 3.4)
    _solid_node(p, *p4, 5.0, NAVY)


def _draw_add_h(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 3.0))
    p.setBrush(WHITE)
    p.drawEllipse(QPointF(22.0, 33.0), 12.5, 12.5)
    p.setPen(NAVY)
    p.setFont(QFont("Segoe UI", 13, QFont.Bold))
    p.drawText(QRectF(9.5, 20.5, 25.0, 25.0), Qt.AlignCenter, "H")
    p.setPen(QPen(SAPPHIRE, 3.8, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(47.0, 22.5), QPointF(47.0, 43.5))
    p.drawLine(QPointF(36.5, 33.0), QPointF(57.5, 33.0))


def _draw_optimize(p: QPainter) -> None:
    path = QPainterPath(QPointF(9.5, 15.5))
    path.cubicTo(17.5, 15.5, 21.5, 48.5, 34.5, 48.5)
    path.cubicTo(45.5, 48.5, 48.5, 29.0, 54.5, 24.5)
    fill = QPainterPath(path)
    fill.lineTo(54.5, 53.0)
    fill.lineTo(9.5, 53.0)
    fill.closeSubpath()
    p.setPen(Qt.NoPen)
    p.setBrush(SAPPHIRE_MIST)
    p.drawPath(fill)

    p.setPen(QPen(SAPPHIRE, 3.3, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    _ring_node(p, 34.5, 48.5, 6.0, NAVY, 3.6)
    p.setPen(QPen(RUBY, 2.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(34.5, 13.5), QPointF(34.5, 33.5))
    p.drawLine(QPointF(29.2, 28.0), QPointF(34.5, 33.5))
    p.drawLine(QPointF(39.8, 28.0), QPointF(34.5, 33.5))


def _draw_chirality(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 2.3, Qt.DashLine))
    p.drawLine(QPointF(32.0, 10.0), QPointF(32.0, 54.0))
    _halo(p, 16.0, 37.0, 11.5, RUBY, 92)
    _halo(p, 48.0, 37.0, 11.5, SAPPHIRE, 92)
    _ring_node(p, 16.0, 37.0, 6.8, RUBY, 3.6)
    _ring_node(p, 48.0, 37.0, 6.8, SAPPHIRE, 3.6)
    p.setPen(QPen(NAVY, 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(17.0, 12.0, 30.0, 18.0), 15 * 16, 150 * 16)
    p.drawLine(QPointF(18.0, 19.0), QPointF(23.2, 15.8))
    p.drawLine(QPointF(18.0, 19.0), QPointF(21.2, 24.2))
    p.drawLine(QPointF(46.0, 19.0), QPointF(40.8, 15.8))
    p.drawLine(QPointF(46.0, 19.0), QPointF(42.8, 24.2))


def _draw_delete_item(p: QPainter) -> None:
    _halo(p, 26.0, 27.5, 19.5, SAPPHIRE, 70)
    _ring_node(p, 26.0, 27.5, 12.8, NAVY, 4.8)
    p.setPen(QPen(WHITE, 3.0))
    p.setBrush(RUBY)
    p.drawEllipse(QPointF(45.5, 45.5), 11.8, 11.8)
    p.setPen(QPen(WHITE, 3.0, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(40.8, 40.8), QPointF(50.2, 50.2))
    p.drawLine(QPointF(50.2, 40.8), QPointF(40.8, 50.2))


def _draw_clean_h(p: QPainter) -> None:
    path = QPainterPath(QPointF(8.0, 16.5))
    path.cubicTo(16.0, 16.5, 20.0, 50.0, 31.0, 50.0)
    path.cubicTo(41.0, 50.0, 44.0, 34.5, 49.5, 30.5)
    p.setPen(QPen(SAPPHIRE, 3.2, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    _ring_node(p, 31.0, 50.0, 5.4, NAVY, 3.3)
    p.setPen(QPen(NAVY, 2.6))
    p.setBrush(WHITE)
    p.drawEllipse(QPointF(45.5, 17.5), 11.2, 11.2)
    p.setPen(NAVY)
    p.setFont(QFont("Segoe UI", 11, QFont.Bold))
    p.drawText(QRectF(34.3, 6.3, 22.4, 22.4), Qt.AlignCenter, "H")


def _draw_import_2d(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 2.2))
    p.setBrush(WHITE)
    p.drawRoundedRect(QRectF(5.5, 10.5, 31.5, 42.0), 4.5, 4.5)
    cx, cy, r = 19.5, 34.0, 8.6
    pts = [
        QPointF(cx + r * math.cos(math.radians(60 * k - 90)),
                cy + r * math.sin(math.radians(60 * k - 90)))
        for k in range(6)
    ]
    ring = QPainterPath(pts[0])
    for pt in pts[1:]:
        ring.lineTo(pt)
    ring.closeSubpath()
    p.setPen(QPen(NAVY, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(SAPPHIRE_MIST)
    p.drawPath(ring)
    chain = QPainterPath(pts[0])
    chain.lineTo(cx + 6.4, cy - r - 5.8)
    chain.lineTo(cx + 6.4, cy - r - 13.0)
    p.setBrush(Qt.NoBrush)
    p.drawPath(chain)
    _solid_node(p, cx + 6.4, cy - r - 13.4, 2.6, RUBY)

    p.setPen(QPen(SAPPHIRE, 2.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(36.0, 31.0), QPointF(46.5, 31.0))
    p.drawLine(QPointF(46.5, 31.0), QPointF(42.0, 26.5))
    p.drawLine(QPointF(46.5, 31.0), QPointF(42.0, 35.5))

    _stick(p, 52.0, 21.5, 56.0, 41.0, NAVY, 3.0)
    _ring_node(p, 52.0, 21.5, 5.2, NAVY, 3.2)
    _solid_node(p, 56.0, 41.5, 4.6, SAPPHIRE)


def _draw_import_smiles(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 2.3))
    p.setBrush(WHITE)
    p.drawRoundedRect(QRectF(5.5, 15.0, 31.0, 33.0), 5.0, 5.0)
    p.setPen(SAPPHIRE)
    p.setFont(QFont("Cascadia Mono", 9, QFont.Bold))
    p.drawText(QRectF(6.5, 18.0, 29.0, 27.0), Qt.AlignCenter, "C=O")
    p.setPen(QPen(SAPPHIRE, 2.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(37.5, 31.5), QPointF(47.0, 31.5))
    p.drawLine(QPointF(47.0, 31.5), QPointF(42.5, 27.0))
    p.drawLine(QPointF(47.0, 31.5), QPointF(42.5, 36.0))
    _stick(p, 52.5, 21.5, 56.0, 41.5, NAVY, 3.0)
    _ring_node(p, 52.5, 21.5, 5.2, NAVY, 3.2)
    _solid_node(p, 56.0, 41.5, 4.6, RUBY)


def _draw_undo(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(18.0, 25.0))
    path.lineTo(38.0, 25.0)
    path.cubicTo(50.0, 25.0, 50.0, 46.0, 36.0, 46.0)
    path.lineTo(24.0, 46.0)
    p.drawPath(path)
    p.setPen(QPen(SAPPHIRE, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(16.0, 25.0), QPointF(26.0, 16.0))
    p.drawLine(QPointF(16.0, 25.0), QPointF(26.0, 34.0))


def _draw_redo(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(46.0, 25.0))
    path.lineTo(26.0, 25.0)
    path.cubicTo(14.0, 25.0, 14.0, 46.0, 28.0, 46.0)
    path.lineTo(40.0, 46.0)
    p.drawPath(path)
    p.setPen(QPen(SAPPHIRE, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(48.0, 25.0), QPointF(38.0, 16.0))
    p.drawLine(QPointF(48.0, 25.0), QPointF(38.0, 34.0))


def _draw_open_file(p: QPainter) -> None:
    p.setPen(QPen(NAVY, 2.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(WHITE)
    back = QPainterPath(QPointF(10.0, 17.5))
    back.lineTo(25.0, 17.5)
    back.lineTo(30.0, 23.5)
    back.lineTo(52.0, 23.5)
    back.lineTo(52.0, 48.0)
    back.lineTo(10.0, 48.0)
    back.closeSubpath()
    p.drawPath(back)
    front = QPainterPath(QPointF(10.0, 48.0))
    front.lineTo(15.5, 30.5)
    front.lineTo(55.5, 30.5)
    front.lineTo(50.0, 48.0)
    front.closeSubpath()
    p.setPen(QPen(SAPPHIRE, 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(SAPPHIRE_SOFT)
    p.drawPath(front)


def _draw_save_file(p: QPainter) -> None:
    tray = QPainterPath(QPointF(12.0, 37.0))
    tray.lineTo(12.0, 46.5)
    tray.quadTo(12.0, 51.5, 17.0, 51.5)
    tray.lineTo(47.0, 51.5)
    tray.quadTo(52.0, 51.5, 52.0, 46.5)
    tray.lineTo(52.0, 37.0)
    p.setPen(QPen(NAVY, 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(tray)
    p.setPen(QPen(SAPPHIRE, 3.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(32.0, 18.0), QPointF(32.0, 40.5))
    p.drawLine(QPointF(23.0, 31.5), QPointF(32.0, 40.8))
    p.drawLine(QPointF(41.0, 31.5), QPointF(32.0, 40.8))
    _ring_node(p, 32.0, 14.0, 4.6, NAVY, 3.2)


def _draw_gimbal(p: QPainter) -> None:
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(MUTED_SOFT, 2.0, Qt.DashLine))
    p.drawEllipse(QRectF(12.5, 12.5, 39.0, 39.0))
    for color, end in ((RUBY, QPointF(55.5, 38.5)), (NAVY, QPointF(32.0, 8.0)),
                       (SAPPHIRE, QPointF(10.5, 48.5))):
        p.setPen(QPen(color, 3.8, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(32.0, 32.0), end)
    _ring_node(p, 32.0, 32.0, 5.8, NAVY, 3.6)


_DRAWERS = {
    "gimbal": _draw_gimbal,
    "select_click": _draw_select_click,
    "select_box": _draw_select_box,
    "select_lasso": _draw_select_lasso,
    "hide_atoms": _draw_hide_atoms,
    "unhide_atoms": _draw_unhide_atoms,
    "element_h": _draw_element_h,
    "add_atom": _draw_add_atom,
    "fragment_ring": _draw_fragment_ring,
    "bond_len": _draw_bond_len,
    "bond_order": _draw_bond_order,
    "bond_angle": _draw_bond_angle,
    "dihedral": _draw_dihedral,
    "add_h": _draw_add_h,
    "clean_h": _draw_clean_h,
    "import_smiles": _draw_import_smiles,
    "import_2d": _draw_import_2d,
    "optimize": _draw_optimize,
    "chirality": _draw_chirality,
    "delete_item": _draw_delete_item,
    "undo": _draw_undo,
    "redo": _draw_redo,
    "open_file": _draw_open_file,
    "save_file": _draw_save_file,
}


@lru_cache(maxsize=64)
def make_icon(name: str, size: int = 28) -> QIcon:
    """按名称返回抗锯齿 2x HiDPI 矢量 QIcon。"""
    px_size = 64
    pm = QPixmap(px_size, px_size)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    fn = _DRAWERS.get(name)
    if fn is not None:
        fn(painter)
    painter.end()
    pm.setDevicePixelRatio(px_size / float(size))
    return QIcon(pm)
