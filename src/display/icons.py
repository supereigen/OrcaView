# -*- coding: utf-8 -*-
"""display.icons —— 工具栏的 SVG 与 QPainter 高分辨率图标。"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from core import ui_tokens as T

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QRadialGradient,
)

# 品牌主视觉三色系（深海虎鲸藏青 + 宝石蓝波函数瓣 + 绯红波函数瓣 + 纯白空心核环）
NAVY = QColor(18, 31, 66)
SAPPHIRE = QColor(43, 99, 217)
SAPPHIRE_FILL = QColor(43, 99, 217, 50)
SAPPHIRE_MIST = QColor(43, 99, 217, 24)
RUBY = QColor(224, 62, 82)
RUBY_FILL = QColor(224, 62, 82, 52)
RUBY_MIST = QColor(224, 62, 82, 24)
EMERALD = QColor(16, 185, 129)
MUTED = QColor(100, 116, 139)
WHITE = QColor(255, 255, 255)

ARTWORK = {
    "tools": "T4-tools.svg", "settings": "S3-settings.svg",
    "mol_info": "B3-mol-info.svg", "editor": "M26-F-editor.svg",
    "job_submit": "F2-job-submit.svg", "surfaces": "V3-surfaces.svg",
}

# 兼容旧导出名
INK = NAVY
ACCENT = SAPPHIRE
RED = RUBY
ORANGE = RUBY
GREEN = EMERALD
SOFT = SAPPHIRE_FILL


def _pen(color: QColor = NAVY, width: float = 1.75,
         style: Qt.PenStyle = Qt.SolidLine) -> QPen:
    return QPen(color, width, style, Qt.RoundCap, Qt.RoundJoin)


def _ring_atom(p: QPainter, cx: float, cy: float, r: float = 2.8,
               color: QColor = NAVY, stroke: float = 1.85) -> None:
    """绘制与主视觉徽标中心一致的空心白核圆环原子节点。"""
    p.save()
    p.setPen(_pen(color, stroke))
    p.setBrush(WHITE)
    p.drawEllipse(QPointF(cx, cy), r, r)
    p.restore()


def _solid_atom(p: QPainter, cx: float, cy: float, r: float = 2.05,
                color: QColor = NAVY) -> None:
    """绘制实心终端原子节点。"""
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(cx, cy), r, r)
    p.restore()


def _lobe_brush(cx: float, cy: float, r: float, base: QColor,
                peak_alpha: int = 138, edge_alpha: int = 26) -> QRadialGradient:
    """生成半透轨道叶瓣径向渐变（呼应主视觉红蓝双相轨道心）。"""
    rg = QRadialGradient(cx - r * 0.2, cy - r * 0.2, r * 1.25)
    c0 = QColor(base.red(), base.green(), base.blue(), peak_alpha)
    c1 = QColor(base.red(), base.green(), base.blue(), edge_alpha)
    rg.setColorAt(0.0, c0)
    rg.setColorAt(0.72, QColor(base.red(), base.green(), base.blue(), (peak_alpha + edge_alpha) // 2))
    rg.setColorAt(1.0, c1)
    return rg


def make_tool_icon(action_id: str, size: int = 28) -> QIcon:
    """为指定工具 ID 生成与新版虎鲸轨道徽标同源的高清矢量 QIcon（2x HiDPI）。"""
    if action_id in ARTWORK:
        from PySide6.QtSvg import QSvgRenderer
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
        renderer = QSvgRenderer(str(root / "assets" / "toolbar" / ARTWORK[action_id]))
        if renderer.isValid():
            # Leave a distinct chevron beside the 20 px tools symbol.
            width = size + (12 if action_id == "tools" else 0)
            pix = QPixmap(3 * width, 3 * size)
            pix.fill(Qt.transparent)
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.scale(3, 3)
            renderer.render(painter, QRectF(0, 0, size, size))
            if action_id == "tools":
                painter.setPen(_pen(QColor(T.TEXT_2), 1.6))
                y = size / 2 - 1
                painter.drawLine(QPointF(size+3, y), QPointF(size+6, y+3))
                painter.drawLine(QPointF(size+6, y+3), QPointF(size+9, y))
            painter.end()
            pix.setDevicePixelRatio(3)
            return QIcon(pix)
    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    s = size / 24.0
    p.scale(s, s)
    p.setPen(_pen())
    p.setBrush(Qt.NoBrush)

    if action_id == "open":
        path = QPainterPath()
        path.moveTo(3.2, 6.8)
        path.lineTo(9.0, 6.8)
        path.lineTo(11.0, 9.2)
        path.lineTo(20.6, 9.2)
        path.lineTo(20.6, 18.6)
        path.lineTo(3.2, 18.6)
        path.closeSubpath()
        p.setPen(_pen(NAVY, 1.7))
        p.setBrush(SAPPHIRE_MIST)
        p.drawPath(path)
        p.setPen(_pen(SAPPHIRE, 1.85))
        p.drawLine(QPointF(12.0, 16.4), QPointF(12.0, 11.4))
        p.drawLine(QPointF(9.7, 13.6), QPointF(12.0, 11.3))
        p.drawLine(QPointF(14.3, 13.6), QPointF(12.0, 11.3))

    elif action_id == "mol_info":
        # 主视觉同款 V 形三原子分子（空心白核中心环 + 双终端节点）+ 宝石蓝结构基准尺
        p.setPen(Qt.NoPen)
        p.setBrush(_lobe_brush(12.0, 9.6, 7.6, SAPPHIRE, 46, 0))
        p.drawEllipse(QPointF(12.0, 9.6), 7.6, 6.0)
        p.setPen(_pen(NAVY, 2.05))
        p.drawLine(QPointF(12.0, 11.0), QPointF(5.8, 6.4))
        p.drawLine(QPointF(12.0, 11.0), QPointF(18.2, 6.4))
        _solid_atom(p, 5.8, 6.4, 2.0, NAVY)
        _solid_atom(p, 18.2, 6.4, 2.0, NAVY)
        _ring_atom(p, 12.0, 11.0, 2.95, NAVY, 1.9)
        p.setPen(_pen(SAPPHIRE, 1.6))
        p.drawLine(QPointF(5.2, 19.0), QPointF(18.8, 19.0))
        for x in (5.2, 12.0, 18.8):
            p.drawLine(QPointF(x, 17.4), QPointF(x, 20.1))

    elif action_id == "save":
        # 经典保存简笔图标
        p.setPen(_pen(QColor(30, 41, 59), 1.7))
        p.setBrush(QColor(248, 250, 252))
        p.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2)
        p.setBrush(QColor(219, 234, 254))
        p.drawRect(QRectF(7.5, 4, 8, 5.5))
        p.setPen(_pen(QColor(37, 99, 235), 1.6))
        p.drawRect(QRectF(7, 13, 10, 7))

    elif action_id == "editor":
        # 斜铅笔 + 分子节点
        p.setPen(_pen(QColor(37, 99, 235), 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(5, 19), QPointF(16.5, 7.5))
        p.drawLine(QPointF(8, 19), QPointF(19, 8))
        p.drawLine(QPointF(16.5, 7.5), QPointF(19, 10))
        p.setPen(_pen(QColor(30, 41, 59), 1.6))
        p.drawLine(QPointF(5, 19), QPointF(4, 20.5))
        p.drawLine(QPointF(4, 20.5), QPointF(8, 19))
        p.setBrush(QColor(219, 234, 254))
        p.drawEllipse(QPointF(7, 7), 2.5, 2.5)

    elif action_id == "atom_groups":
        p.setPen(_pen(QColor(37, 99, 235), 1.7))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(2, 4, 20, 16), 5, 5)
        for x, y in ((7, 13), (12, 8), (17, 14)):
            p.setBrush(QColor(219, 234, 254))
            p.drawEllipse(QPointF(x, y), 2, 2)

    elif action_id == "symmetry":
        # 竖直虚线对称轴 + 左右镜像对称三角
        p.setPen(_pen(QColor(37, 99, 235), 1.5, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(12, 3), QPointF(12, 21))
        p.setPen(_pen(QColor(30, 41, 59), 1.6))
        p.setBrush(QColor(219, 234, 254))
        left = QPainterPath()
        left.moveTo(9.5, 7)
        left.lineTo(4, 16.5)
        left.lineTo(9.5, 16.5)
        left.closeSubpath()
        p.drawPath(left)
        p.setBrush(WHITE)
        right = QPainterPath()
        right.moveTo(14.5, 7)
        right.lineTo(20, 16.5)
        right.lineTo(14.5, 16.5)
        right.closeSubpath()
        p.drawPath(right)

    elif action_id == "results":
        p.setPen(_pen(QColor(30, 41, 59), 1.7))
        p.setBrush(Qt.NoBrush)
        for i, height in enumerate((6, 11, 15)):
            p.fillRect(QRectF(3 + i * 5, 19 - height, 3, height), QColor(37, 99, 235))
        p.drawLine(QPointF(18, 13), QPointF(21, 16))
        p.drawLine(QPointF(21, 16), QPointF(18, 19))

    elif action_id in ("opt", "vib"):
        path = QPainterPath(QPointF(2, 7 if action_id == "opt" else 12))
        points = ((7, 16), (12, 11), (17, 17), (22, 17)) if action_id == "opt" else (
            (6, 12), (9, 4), (13, 20), (16, 8), (19, 12), (22, 12))
        for x, y in points:
            path.lineTo(x, y)
        p.setPen(_pen(QColor(37, 99, 235), 1.7))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    elif action_id == "spectra":
        # 坐标系 + 尖锐光谱峰
        p.setPen(_pen(QColor(30, 41, 59), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(4, 19), QPointF(20, 19))
        p.drawLine(QPointF(4, 5), QPointF(4, 19))
        p.setPen(_pen(QColor(37, 99, 235), 1.7))
        path = QPainterPath()
        path.moveTo(4.5, 18.5)
        path.lineTo(7, 18.2); path.lineTo(8.5, 9); path.lineTo(10, 18)
        path.lineTo(13, 18); path.lineTo(14.8, 5.5); path.lineTo(16.6, 18)
        path.lineTo(19.5, 18.5)
        p.drawPath(path)

    elif action_id == "charges":
        # 红正蓝负偶极电荷球
        p.setPen(_pen(QColor(220, 38, 38), 1.6))
        p.setBrush(QColor(254, 226, 226))
        p.drawEllipse(QPointF(7.5, 12), 4.5, 4.5)
        p.drawLine(QPointF(5.5, 12), QPointF(9.5, 12))
        p.drawLine(QPointF(7.5, 10), QPointF(7.5, 14))
        p.setPen(_pen(QColor(37, 99, 235), 1.6))
        p.setBrush(QColor(219, 234, 254))
        p.drawEllipse(QPointF(16.5, 12), 4.5, 4.5)
        p.drawLine(QPointF(14.5, 12), QPointF(18.5, 12))

    elif action_id == "bond_orders":
        p.setPen(_pen(QColor(37, 99, 235), 1.7))
        for off in (-2, 2):
            p.drawLine(QPointF(5, 16 + off), QPointF(19, 8 + off))
        p.setBrush(WHITE)
        for x, y in ((4, 16), (20, 8)):
            p.drawEllipse(QPointF(x, y), 2.4, 2.4)

    elif action_id == "surfaces":
        # 主视觉同款红蓝双相等值面包络壳 + 内部双原子分子
        hull = QPainterPath()
        hull.addRoundedRect(QRectF(2.8, 5.4, 18.4, 13.2), 6.6, 6.6)
        grad = QLinearGradient(3.0, 17.5, 20.5, 6.5)
        grad.setColorAt(0.0, QColor(224, 62, 82, 115))
        grad.setColorAt(0.48, QColor(255, 255, 255, 45))
        grad.setColorAt(1.0, QColor(43, 99, 217, 120))
        p.setBrush(grad)
        p.setPen(_pen(SAPPHIRE, 1.5))
        p.drawPath(hull)

        p.setPen(_pen(NAVY, 1.9))
        p.drawLine(QPointF(8.6, 12.0), QPointF(15.6, 12.0))
        _ring_atom(p, 8.6, 12.0, 2.35, NAVY, 1.75)
        _solid_atom(p, 15.6, 12.0, 2.0, NAVY)

    elif action_id == "orbitals":
        # 经典红/蓝双瓣 p 轨道 ∞
        p.setPen(_pen(QColor(220, 38, 38), 1.6))
        p.setBrush(QColor(252, 165, 165))
        p.drawEllipse(QRectF(3.5, 7.5, 8.2, 9))
        p.setPen(_pen(QColor(37, 99, 235), 1.6))
        p.setBrush(QColor(147, 197, 253))
        p.drawEllipse(QRectF(12.3, 7.5, 8.2, 9))
        p.setPen(_pen(QColor(30, 41, 59), 1.5))
        p.setBrush(QColor(30, 41, 59))
        p.drawEllipse(QPointF(12, 12), 1.3, 1.3)

    elif action_id == "thermo":
        # 温度计简笔
        p.setPen(_pen(QColor(30, 41, 59), 1.6))
        p.setBrush(WHITE)
        p.drawRoundedRect(QRectF(9.5, 4, 5, 11.5), 2.5, 2.5)
        p.setBrush(QColor(252, 165, 165))
        p.setPen(_pen(QColor(220, 38, 38), 1.6))
        p.drawEllipse(QPointF(12, 17), 3.3, 3.3)
        p.drawLine(QPointF(12, 9), QPointF(12, 16))

    elif action_id == "compute":
        # CPU 芯片 + 引脚（核数与内存）
        p.setPen(_pen(QColor(30, 41, 59), 1.6))
        p.setBrush(QColor(219, 234, 254))
        p.drawRoundedRect(QRectF(7, 7, 10, 10), 1.8, 1.8)
        p.setPen(_pen(QColor(37, 99, 235), 1.5))
        for k in (9, 12, 15):
            p.drawLine(QPointF(k, 4), QPointF(k, 7))
            p.drawLine(QPointF(k, 17), QPointF(k, 20))
            p.drawLine(QPointF(4, k), QPointF(7, k))
            p.drawLine(QPointF(17, k), QPointF(20, k))

    elif action_id == "input":
        p.setPen(_pen(QColor(30, 41, 59), 1.7))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(5, 3, 14, 18), 2, 2)
        p.setPen(_pen(QColor(37, 99, 235), 1.7))
        for y in (8, 12, 16):
            p.drawLine(QPointF(8, y), QPointF(16, y))

    elif action_id == "job_submit":
        # 创建输入与提交：藏青输入页 + 右下宝石蓝圆标启动箭头
        p.setPen(_pen(NAVY, 1.7))
        p.setBrush(WHITE)
        p.drawRoundedRect(QRectF(4.0, 3.4, 13.4, 16.8), 2.4, 2.4)
        p.setPen(_pen(SAPPHIRE, 1.7))
        p.drawLine(QPointF(7.0, 7.8), QPointF(14.2, 7.8))
        p.setPen(_pen(NAVY, 1.45))
        p.drawLine(QPointF(7.0, 11.4), QPointF(13.4, 11.4))
        p.drawLine(QPointF(7.0, 15.0), QPointF(11.0, 15.0))

        p.setPen(_pen(WHITE, 1.4))
        p.setBrush(SAPPHIRE)
        p.drawEllipse(QPointF(17.2, 16.4), 4.2, 4.2)
        tri = QPainterPath(QPointF(16.0, 14.5))
        tri.lineTo(19.2, 16.4)
        tri.lineTo(16.0, 18.3)
        tri.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(WHITE)
        p.drawPath(tri)

    elif action_id == "job_runner":
        # 作业实时监控：藏青仪器视窗 + 宝石蓝脉冲波形 + 绯红/翠绿实时信标点
        p.setPen(_pen(NAVY, 1.7))
        p.setBrush(SAPPHIRE_MIST)
        p.drawRoundedRect(QRectF(3.2, 4.6, 17.6, 14.8), 2.6, 2.6)
        wave = QPainterPath(QPointF(5.2, 12.8))
        wave.lineTo(8.0, 12.8)
        wave.lineTo(10.0, 7.8)
        wave.lineTo(12.6, 16.2)
        wave.lineTo(14.8, 11.6)
        wave.lineTo(17.4, 11.6)
        p.setPen(_pen(SAPPHIRE, 1.85))
        p.setBrush(Qt.NoBrush)
        p.drawPath(wave)
        _solid_atom(p, 18.0, 11.6, 1.65, EMERALD)

    elif action_id in ("forcefield", "ed_forcefield"):
        p.setPen(_pen(SAPPHIRE, 1.65))
        pts = [QPointF(6.6, 12.0), QPointF(8.6, 8.4), QPointF(10.6, 15.6),
               QPointF(12.6, 8.4), QPointF(14.6, 15.6), QPointF(16.6, 12.0)]
        for a, b in zip(pts, pts[1:]):
            p.drawLine(a, b)
        _ring_atom(p, 4.8, 12.0, 2.5, NAVY, 1.75)
        _ring_atom(p, 19.2, 12.0, 2.5, RUBY, 1.75)

    elif action_id == "scheduler":
        p.setPen(Qt.NoPen)
        p.setBrush(NAVY)
        p.drawRoundedRect(QRectF(3.8, 5.4, 10.2, 3.2), 1.5, 1.5)
        p.setBrush(SAPPHIRE)
        p.drawRoundedRect(QRectF(8.0, 10.4, 12.2, 3.2), 1.5, 1.5)
        p.setBrush(RUBY)
        p.drawRoundedRect(QRectF(3.8, 15.4, 7.8, 3.2), 1.5, 1.5)
        p.setBrush(SAPPHIRE_FILL)
        p.setPen(_pen(SAPPHIRE, 1.2))
        p.drawRoundedRect(QRectF(13.4, 15.4, 6.8, 3.2), 1.5, 1.5)

    elif action_id == "processes":
        p.setPen(_pen(NAVY, 1.75))
        p.drawLine(QPointF(4.0, 7.0), QPointF(14.0, 7.0))
        p.drawLine(QPointF(4.0, 12.0), QPointF(12.5, 12.0))
        p.drawLine(QPointF(4.0, 17.0), QPointF(11.0, 17.0))
        p.setPen(_pen(RUBY, 1.65))
        p.setBrush(RUBY_FILL)
        p.drawRoundedRect(QRectF(14.4, 11.4, 6.0, 6.0), 1.4, 1.4)

    elif action_id == "md":
        # 轨迹弧线 + 运动拖影三球（分子动力学）
        p.setPen(_pen(QColor(37, 99, 235), 1.5, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.moveTo(4, 16); path.quadTo(12, 5, 20, 13)
        p.drawPath(path)
        p.setPen(_pen(QColor(30, 41, 59), 1.3))
        p.setBrush(QColor(226, 232, 240)); p.drawEllipse(QPointF(6, 14.5), 2.0, 2.0)
        p.setBrush(QColor(147, 197, 253)); p.drawEllipse(QPointF(12, 10.5), 2.3, 2.3)
        p.setBrush(QColor(37, 99, 235)); p.drawEllipse(QPointF(18.5, 12.8), 2.6, 2.6)

    elif action_id in ("em", "em_props"):
        # U 形磁铁简笔（极化率/磁化率/超精细耦合）
        p.setPen(_pen(QColor(37, 99, 235), 2.2))
        p.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.moveTo(6.5, 6); path.lineTo(6.5, 13)
        path.arcTo(QRectF(6.5, 7.5, 11, 11), 180, 180)
        path.lineTo(17.5, 6)
        p.drawPath(path)
        p.setPen(_pen(QColor(220, 38, 38), 2.4))
        p.drawLine(QPointF(6.5, 5.5), QPointF(6.5, 8))
        p.drawLine(QPointF(17.5, 5.5), QPointF(17.5, 8))

    elif action_id == "batch":
        p.setPen(_pen(MUTED, 1.5))
        p.setBrush(SAPPHIRE_MIST)
        p.drawRoundedRect(QRectF(7.2, 3.8, 12.2, 13.2), 2.0, 2.0)
        p.setPen(_pen(NAVY, 1.7))
        p.setBrush(WHITE)
        p.drawRoundedRect(QRectF(4.4, 6.8, 12.2, 13.2), 2.0, 2.0)
        p.setPen(_pen(SAPPHIRE, 1.65))
        p.drawLine(QPointF(7.4, 11.2), QPointF(13.6, 11.2))
        p.drawLine(QPointF(7.4, 15.0), QPointF(12.0, 15.0))

    elif action_id == "help_guide":
        p.setBrush(SAPPHIRE_MIST)
        p.setPen(_pen(NAVY, 1.75))
        p.drawEllipse(QPointF(12.0, 12.0), 8.2, 8.2)
        path = QPainterPath(QPointF(9.8, 9.6))
        path.cubicTo(9.8, 7.5, 14.3, 7.5, 14.3, 9.8)
        path.cubicTo(14.3, 11.3, 12.0, 11.6, 12.0, 13.4)
        p.setPen(_pen(SAPPHIRE, 1.85))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        _solid_atom(p, 12.0, 16.3, 1.15, RUBY)

    # ---- 编辑器细项图标 ----
    elif action_id == "ed_element":
        p.setPen(_pen(NAVY, 1.7))
        p.setBrush(WHITE)
        p.drawRoundedRect(QRectF(4.8, 4.8, 14.4, 14.4), 2.4, 2.4)
        p.setPen(_pen(SAPPHIRE, 1.85))
        p.drawLine(QPointF(9.0, 8.4), QPointF(9.0, 15.6))
        p.drawLine(QPointF(15.0, 8.4), QPointF(15.0, 15.6))
        p.drawLine(QPointF(9.0, 12.0), QPointF(15.0, 12.0))

    elif action_id == "ed_add_h":
        p.setPen(_pen(SAPPHIRE, 1.9))
        p.drawLine(QPointF(5.5, 12.0), QPointF(11.5, 12.0))
        p.drawLine(QPointF(8.5, 9.0), QPointF(8.5, 15.0))
        _ring_atom(p, 16.6, 12.0, 3.0, NAVY, 1.85)

    elif action_id == "ed_bond_order":
        p.setPen(_pen(NAVY, 1.85))
        p.drawLine(QPointF(5.4, 9.8), QPointF(18.6, 9.8))
        p.setPen(_pen(SAPPHIRE, 1.85))
        p.drawLine(QPointF(5.4, 14.2), QPointF(18.6, 14.2))
        _ring_atom(p, 5.2, 12.0, 2.3, NAVY, 1.7)
        _ring_atom(p, 18.8, 12.0, 2.3, NAVY, 1.7)

    elif action_id == "ed_measure":
        p.setPen(_pen(NAVY, 1.75))
        p.drawLine(QPointF(17.8, 6.2), QPointF(6.8, 17.2))
        p.drawLine(QPointF(6.8, 17.2), QPointF(19.0, 17.2))
        p.setPen(_pen(RUBY, 1.55))
        p.drawArc(QRectF(7.8, 12.0, 9.2, 9.2), 0, 50 * 16)
        _ring_atom(p, 6.8, 17.2, 2.1, NAVY, 1.65)

    elif action_id == "ed_rings":
        path = QPainterPath()
        for k in range(6):
            th = math.radians(60 * k - 30)
            pt = QPointF(12.0 + 7.2 * math.cos(th), 12.0 + 7.2 * math.sin(th))
            if k == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        p.setPen(_pen(NAVY, 1.75))
        p.drawPath(path)
        p.setPen(_pen(SAPPHIRE, 1.5))
        p.drawEllipse(QPointF(12.0, 12.0), 3.9, 3.9)

    elif action_id == "ed_gimbal":
        p.setPen(_pen(MUTED, 1.2, Qt.DashLine))
        p.drawEllipse(QPointF(12.0, 12.0), 6.8, 6.8)
        p.setPen(_pen(RUBY, 1.75)); p.drawLine(QPointF(12.0, 12.0), QPointF(19.2, 12.0))
        p.setPen(_pen(NAVY, 1.75)); p.drawLine(QPointF(12.0, 12.0), QPointF(12.0, 4.8))
        p.setPen(_pen(SAPPHIRE, 1.75)); p.drawLine(QPointF(12.0, 12.0), QPointF(6.6, 17.4))
        _ring_atom(p, 12.0, 12.0, 2.0, NAVY, 1.65)

    elif action_id == "ed_delete":
        p.setPen(_pen(RUBY, 2.05))
        p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
        p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))

    elif action_id == "ed_undo":
        p.setPen(_pen(NAVY, 1.8))
        p.drawArc(QRectF(6.0, 9.0, 12.0, 10.0), 0, 150 * 16)
        p.drawLine(QPointF(6.0, 11.0), QPointF(9.5, 8.5))
        p.drawLine(QPointF(6.0, 11.0), QPointF(9.5, 13.5))

    elif action_id == "ed_redo":
        p.setPen(_pen(NAVY, 1.8))
        p.drawArc(QRectF(6.0, 9.0, 12.0, 10.0), 30 * 16, 150 * 16)
        p.drawLine(QPointF(18.0, 11.0), QPointF(14.5, 8.5))
        p.drawLine(QPointF(18.0, 11.0), QPointF(14.5, 13.5))

    else:
        _ring_atom(p, 12.0, 12.0, 5.2, NAVY, 1.9)

    p.end()
    return QIcon(pm)


def _rgb_to_qcolor(val, fallback: tuple[int, int, int]) -> QColor:
    if val is None:
        return QColor(*fallback)
    r, g, b = float(val[0]), float(val[1]), float(val[2])
    scale = 255.0 if max(r, g, b) <= 1.0 else 1.0
    ri = max(0, min(255, int(round(r * scale))))
    gi = max(0, min(255, int(round(g * scale))))
    bi = max(0, min(255, int(round(b * scale))))
    if len(val) >= 4:
        a = float(val[3])
        ai = max(0, min(255, int(round(a * (255.0 if a <= 1.0 else 1.0)))))
        return QColor(ri, gi, bi, ai)
    return QColor(ri, gi, bi)


def make_skeleton_icon(
    preset_key: str,
    *,
    spec: dict | None = None,
    width: int = 26,
    height: int = 14,
) -> QIcon:
    """生成 C–H 双原子连接骨架小图标（2x HiDPI，精确映射统一 SKELETON_PRESETS 的原子色、键色与质感）。"""
    from vendor.orcaview.molecule import SKELETON_PRESETS, display_color

    cfg = dict(spec or SKELETON_PRESETS.get(preset_key) or SKELETON_PRESETS["motong"])
    scheme = str(cfg.get("scheme") or "bright")
    material = str(cfg.get("material") or "ceramic")
    atom_scale = float(cfg.get("atom_scale", 1.0))
    bond_rad = float(cfg.get("bond_radius", 0.065))
    overrides = cfg.get("color_overrides") or None
    mono = tuple(cfg["mono_color"]) if "mono_color" in cfg else None

    if scheme == "mono":
        mcol = mono or (188, 194, 204)
        c_col = _rgb_to_qcolor(mcol, (188, 194, 204))
        h_col = _rgb_to_qcolor(mcol, (188, 194, 204)).lighter(110)
    else:
        c_col = _rgb_to_qcolor(display_color("C", scheme=scheme, mono=mono, color_overrides=overrides), (94, 100, 110))
        h_col = _rgb_to_qcolor(display_color("H", scheme=scheme, mono=mono, color_overrides=overrides), (248, 250, 252))

    bond_raw = cfg.get("bond_color")
    bond_uniform = _rgb_to_qcolor(bond_raw, (180, 185, 194)) if bond_raw is not None else None

    # 根据样式比例决定 C / H 球径与键棒粗细
    is_licorice = atom_scale <= 0.56 and bond_rad >= 0.09
    is_spacefill = atom_scale >= 1.8
    is_slim = atom_scale <= 0.85 and not is_licorice
    if is_spacefill:
        r_c, r_h, b_half = 5.4, 4.0, 1.4
        x_c, x_h = 9.0, 17.5
    elif is_licorice:
        r_c, r_h, b_half = 3.0, 2.8, 2.3
        x_c, x_h = 6.8, 19.2
    elif is_slim:
        r_c, r_h, b_half = 3.7, 2.6, 1.25
        x_c, x_h = 7.0, 19.4
    else:
        r_c, r_h, b_half = 4.6, 3.2, 1.55
        x_c, x_h = 7.2, 19.4
    cy = height * 0.5

    has_dark_outline = material in ("goodsell", "edgy", "tan_opaque")
    is_flat = material == "goodsell"

    dpr = 2
    pm = QPixmap(width * dpr, height * dpr)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    def _draw_bond_seg(x0: float, x1: float, base_col: QColor) -> None:
        grad = QLinearGradient(0.0, cy - b_half, 0.0, cy + b_half)
        if is_flat:
            grad.setColorAt(0.0, base_col)
            grad.setColorAt(1.0, base_col)
        else:
            grad.setColorAt(0.0, base_col.lighter(122))
            grad.setColorAt(0.45, base_col)
            grad.setColorAt(1.0, base_col.darker(128))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRect(QRectF(x0, cy - b_half, max(0.5, x1 - x0), b_half * 2.0))

    # 1. 中间 C–H 连接键（统一键色或 C/H 双色半键）
    mid_x = 0.5 * (x_c + x_h) + 0.6
    if bond_uniform is not None:
        _draw_bond_seg(x_c, x_h, bond_uniform)
    else:
        _draw_bond_seg(x_c, mid_x, c_col)
        _draw_bond_seg(mid_x, x_h, h_col)
    if has_dark_outline:
        p.setPen(QPen(QColor("#1E293B"), 0.85))
        p.drawLine(QPointF(x_c, cy - b_half), QPointF(x_h, cy - b_half))
        p.drawLine(QPointF(x_c, cy + b_half), QPointF(x_h, cy + b_half))
    elif (bond_uniform is not None and bond_uniform.lightness() > 215) or (
        bond_uniform is None and h_col.lightness() > 225
    ):
        p.setPen(QPen(QColor(100, 116, 139, 90), 0.65))
        x_start = x_c if bond_uniform is not None else mid_x
        p.drawLine(QPointF(x_start, cy - b_half), QPointF(x_h, cy - b_half))
        p.drawLine(QPointF(x_start, cy + b_half), QPointF(x_h, cy + b_half))

    # 2. 绘制球体（左 C、右 H）
    def _draw_atom(cx: float, radius: float, base_col: QColor) -> None:
        if is_flat:
            p.setBrush(base_col)
        else:
            rg = QRadialGradient(cx - radius * 0.34, cy - radius * 0.34, radius * 1.28)
            hi = QColor(255, 255, 255) if base_col.lightness() > 210 else base_col.lighter(155)
            rg.setColorAt(0.0, hi)
            rg.setColorAt(0.45, base_col)
            rg.setColorAt(1.0, base_col.darker(136 if base_col.lightness() < 215 else 118))
            p.setBrush(rg)
        if has_dark_outline:
            p.setPen(QPen(QColor("#1E293B"), 1.05))
        elif base_col.lightness() > 210:
            p.setPen(QPen(QColor(100, 116, 139, 130), 0.75))
        else:
            p.setPen(QPen(base_col.darker(145), 0.55))
        p.drawEllipse(QPointF(cx, cy), radius, radius)

    _draw_atom(x_c, r_c, c_col)
    _draw_atom(x_h, r_h, h_col)
    p.end()
    return QIcon(pm)
