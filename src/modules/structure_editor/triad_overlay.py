# -*- coding: utf-8 -*-
"""structure_editor.triad_overlay —— 分子建模三维万向节抗锯齿 Overlay 渲染器。

使用 PySide6 QPainter 在三维画布之上独立绘制（免疫深度遮挡、零锯齿、恒定屏幕像素尺寸）：
- 恒定屏幕外环半径 R = 114 px（较早期 76 px 增大 50%，支持设置中心自由调节尺寸）
- 现代 X / Y / Z 三色轴配色（柔和现代色调，与带高光立体的 CPK 原子球清晰区分）：
  * X 轴箭头 & 绕 X 轴局部旋转环：常态珊瑚红 #E5484D，悬停/选中/激活 #FF6369
  * Y 轴箭头 & 绕 Y 轴局部旋转环：常态翡翠绿 #30A46C，悬停/选中/激活 #3DD68C
  * Z 轴箭头 & 绕 Z 轴局部旋转环：常态钴天蓝 #0090FF，悬停/选中/激活 #52A9FF
  * 双轴象限扇形翼（XY / YZ / XZ）：悬停/选中采用柔和青色半透明填充（Alpha 0.35）
  * 中心枢轴原点球：小巧金属白/浅灰蓝高光圆球
  * 外围视轴大圆环：常态隐藏按需浮现；纯视线旋转时中性亮银白 #E2E8F0；
    局部环掠射角 alpha < 20°（18°/22° 迟滞）代理态时动态染为对应局部轴高亮色并附 0° 正向切线箭头
- 单击选中聚焦态（selected_part）：选中部件高亮略加粗（局部环在平面态延展为完整 3D 圆环），
  其余非关联部件统一降为半透明（Alpha 0.18）
- 化学尺度动态悬浮标尺（Å）与圆弧旋转量角器（°，5°/15°/30° 刻度 + 长力臂 + 在轨磁吸）
"""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter,
    QPainterPath, QPen, QPolygonF, QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from .gimbal_math import linear_ruler_spec

# 恒定屏幕像素尺寸规范
TRIAD_OUTER_RADIUS_PX = 114.0
TRIAD_ARROW_RATIO = 0.95
TRIAD_ARC_RATIO = 0.72
TRIAD_WING_INNER_RATIO = 0.18
TRIAD_WING_OUTER_RATIO = 0.52
TRIAD_PIVOT_RADIUS_PX = 8.0
TRIAD_RULER_OFFSET_PX = 24.0
TRIAD_DIM_ALPHA = 0.13
TRIAD_FOCUS_DIM_ALPHA = 0.18

# 现代 X / Y / Z 三色轴配色表（常态 / 悬停选中激活高亮态 + 3D 圆锥明暗梯度）
AXIS_PALETTE: dict[int, dict[str, QColor]] = {
    0: {  # X 轴：珊瑚红
        "idle": QColor("#E5484D"),
        "idle_light": QColor("#FCA5A8"),
        "idle_dark": QColor("#B42329"),
        "hi": QColor("#FF6369"),
        "hi_light": QColor("#FFC7C9"),
        "hi_dark": QColor("#D43B42"),
    },
    1: {  # Y 轴：翡翠绿
        "idle": QColor("#30A46C"),
        "idle_light": QColor("#86DFB2"),
        "idle_dark": QColor("#1E754A"),
        "hi": QColor("#3DD68C"),
        "hi_light": QColor("#B2F2D1"),
        "hi_dark": QColor("#228B57"),
    },
    2: {  # Z 轴：钴天蓝
        "idle": QColor("#0090FF"),
        "idle_light": QColor("#7BC4FF"),
        "idle_dark": QColor("#0062B8"),
        "hi": QColor("#52A9FF"),
        "hi_light": QColor("#ADD7FF"),
        "hi_dark": QColor("#1A77D2"),
    },
}

# 辅助部件色板（中心金属白/浅灰蓝球、双轴柔和青色翼、中性银白外环、标尺/量角器语义色）
COLOR_PIVOT = QColor("#CBD5E1")
COLOR_PIVOT_LIGHT = QColor("#FFFFFF")
COLOR_PIVOT_MID = QColor("#E2E8F0")
COLOR_PIVOT_DARK = QColor("#64748B")
COLOR_PIVOT_HI_MID = QColor("#BAE6FD")
COLOR_PIVOT_HI_DARK = QColor("#0284C7")
COLOR_WING_ACTIVE = QColor("#38BDF8")
COLOR_WING_ACTIVE_RIM = QColor("#0EA5E9")
COLOR_WING_IDLE = QColor("#94A3B8")
COLOR_OUTER_NEUTRAL = QColor("#E2E8F0")
COLOR_OUTER_NEUTRAL_HALO = QColor("#475569")

# 兼容旧符号别名
COLOR_IDLE = AXIS_PALETTE[0]["idle"]
COLOR_IDLE_LIGHT = AXIS_PALETTE[0]["idle_light"]
COLOR_IDLE_DARK = AXIS_PALETTE[0]["idle_dark"]
COLOR_ACTIVE = QColor("#38BDF8")
COLOR_ACTIVE_LIGHT = QColor("#BAE6FD")
COLOR_ACTIVE_DARK = QColor("#0284C7")

COLOR_GREEN = QColor("#16A34A")
COLOR_AMBER_BAND = QColor("#F59E0B")
COLOR_LEVER_YELLOW = QColor("#EAB308")


def axis_color(axis: int, *, hi: bool = False) -> QColor:
    pal = AXIS_PALETTE.get(int(axis), AXIS_PALETTE[2])
    return pal["hi"] if hi else pal["idle"]


def _with_alpha(color: QColor, alpha: float) -> QColor:
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, float(alpha))))
    return c


class TriadOverlay(QWidget):
    """覆盖整个三维画布的透明鼠标穿透层，负责绘制 3D 万向节与动态化学标尺/量角器。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._state: dict | None = None
        self.hide()

    def set_triad_state(self, state: dict | None) -> None:
        self._state = state
        if state is None:
            self.hide()
            return
        parent = self.parentWidget()
        if parent is not None and self.size() != parent.size():
            self.setGeometry(parent.rect())
        if self.isHidden():
            self.show()
        self.update()

    def sync_geometry(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
            if self._state is not None:
                self.update()

    # ------------------------------------------------------------ 绘制总入口

    def paintEvent(self, _event) -> None:
        st = self._state
        if not st:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        try:
            self._paint_triad(p, st)
        finally:
            p.end()

    def _paint_triad(self, p: QPainter, st: dict) -> None:
        cx, cy = st["center_px"]
        R = float(st.get("outer_r_px", TRIAD_OUTER_RADIUS_PX))
        allow_rotate = bool(st.get("allow_rotate", True))
        hovered = st.get("hovered")       # (kind, axis) | None
        selected = st.get("selected")     # (kind, axis) | None
        dragging = st.get("dragging")     # (kind, axis) | None
        drag_info = st.get("drag_info")   # dict | None
        alt_mode = bool(st.get("alt_mode", False))
        show_outer_ring = bool(st.get("show_outer_ring", False))
        proxy_axis = st.get("outer_ring_proxy_axis")  # int (0/1/2) | None
        proxy_zero_angle = st.get("proxy_zero_angle")
        proxy_sign = float(st.get("proxy_sign", -1.0))
        focused_ring_px = st.get("focused_ring_px")
        focused_ring_axis = st.get("focused_ring_axis")

        is_dragging = dragging is not None
        drag_kind = dragging[0] if dragging else None
        drag_axis = dragging[1] if dragging else None
        sel_kind = selected[0] if (selected and not is_dragging) else None
        sel_axis = selected[1] if (selected and not is_dragging) else None
        hov_kind = hovered[0] if (hovered and not is_dragging) else None
        hov_axis = hovered[1] if (hovered and not is_dragging) else None

        # 局部圆弧旋转拖拽时隐藏平移箭头，将焦点留给分子构象与量角器
        hide_arrows = (drag_kind == "rotate")

        def part_style(kind: str, axis: int) -> tuple[bool, float, bool]:
            """返回 (is_highlighted, opacity, is_focused)。"""
            if is_dragging:
                if drag_kind == kind and drag_axis == axis:
                    return True, 1.0, True
                if drag_kind == "plane" and kind == "translate" and axis != drag_axis:
                    return False, 0.52, False
                return False, TRIAD_DIM_ALPHA, False
            if sel_kind is not None:
                if sel_kind == kind and sel_axis == axis:
                    return True, 1.0, True
                if sel_kind == "plane" and kind == "translate" and axis != sel_axis:
                    if hov_kind == kind and hov_axis == axis:
                        return True, 0.85, False
                    return False, 0.55, False
                if hov_kind == kind and hov_axis == axis:
                    return True, 0.62, False
                return False, TRIAD_FOCUS_DIM_ALPHA, False
            if hov_kind == kind and hov_axis == axis:
                return True, 1.0, False
            return False, 1.0, False

        # 1) 外围屏幕对齐旋转环（按需显隐：常态隐藏；仅悬停/选中视轴旋转或分支 B 代理态显示）
        if allow_rotate and show_outer_ring:
            if proxy_axis in (0, 1, 2):
                is_proxy_active = is_dragging or (hov_kind == "rotate" and hov_axis == proxy_axis)
                # 拖拽期由量角器 HUD 绘制底轨与 0° 正向切线箭头；聚焦待拖期绘制同色代理外环与 0° 提示
                if not (is_dragging and drag_kind == "rotate"):
                    self._draw_outer_ring(
                        p, cx, cy, R,
                        hi=True, alpha=1.0, focused=True,
                        proxy_axis=int(proxy_axis),
                        extra_bold=is_proxy_active,
                    )
                    if proxy_zero_angle is not None:
                        self._draw_proxy_tangent_hint(
                            p, cx, cy, R,
                            float(proxy_zero_angle), proxy_sign,
                            axis_color(int(proxy_axis), hi=True),
                        )
            elif not (is_dragging and drag_kind == "rotate"):
                hi, alpha, focused = part_style("view_rotate", -1)
                self._draw_outer_ring(
                    p, cx, cy, R,
                    hi=hi, alpha=alpha, focused=focused,
                    proxy_axis=None,
                )

        # 2) 双轴象限扇形翼（0.18–0.52 R）：常态极淡，悬停/选中/拖拽填柔和青色 (Alpha 0.35)
        for wing in st.get("wings", ()):
            ax = wing["axis"]
            if is_dragging and not (drag_kind == "plane" and drag_axis == ax):
                continue
            hi, alpha, focused = part_style("plane", ax)
            self._draw_planar_wing(
                p, wing["poly_px"], axis=ax, hi=hi, alpha=alpha, focused=focused,
            )

        # 3) 分支 A 单击聚焦局部旋转环时，在 3D 对应平面延展为完整单圆环以清晰展示旋转平面
        if (allow_rotate and not is_dragging
                and focused_ring_px is not None
                and focused_ring_axis in (0, 1, 2)):
            self._draw_focused_3d_ring(p, focused_ring_px, axis=int(focused_ring_axis))

        # 4) 三段紧凑局部旋转圆弧（70° 弧带，r = 0.72 R，X 珊瑚红 / Y 翡翠绿 / Z 钴天蓝）
        if allow_rotate:
            for arc in st.get("arcs", ()):
                ax = arc["axis"]
                hi, alpha, focused = part_style("rotate", ax)
                if alpha <= 0.01:
                    continue
                self._draw_local_arc(
                    p, arc["pts_px"], axis=ax, hi=hi, alpha=alpha, focused=focused,
                )

        # 5) 三根正交单轴平移箭头（按深度从远到近排序绘制，含三色实体圆锥 + 无锯齿 X/Y/Z）
        if not hide_arrows:
            arrows = sorted(st.get("arrows", ()), key=lambda a: a.get("depth", 0.0), reverse=True)
            pivot_scale = max(0.7, min(1.5, R / TRIAD_OUTER_RADIUS_PX))
            for arr in arrows:
                ax = arr["axis"]
                hi, alpha, focused = part_style("translate", ax)
                self._draw_axis_arrow(
                    p, cx, cy, arr, hi=hi, alpha=alpha, focused=focused,
                    pivot_r=TRIAD_PIVOT_RADIUS_PX * pivot_scale,
                )

        # 6) 激活拖拽期的动态化学标尺 / 量角器 HUD
        if is_dragging and drag_info:
            if drag_kind == "translate":
                self._draw_linear_ruler_hud(p, drag_info)
            elif drag_kind in ("rotate", "view_rotate"):
                self._draw_angular_protractor_hud(p, st, drag_info)
            elif drag_kind in ("plane", "free"):
                self._draw_vector_hud(p, drag_info)

        # 7) 中心枢轴原点球（金属白/浅灰蓝高光圆球）
        hi_c, alpha_c, focused_c = part_style("free", -1)
        min_pivot_alpha = 0.48 if is_dragging else (0.52 if sel_kind is not None else 1.0)
        pivot_r = TRIAD_PIVOT_RADIUS_PX * max(0.7, min(1.5, R / TRIAD_OUTER_RADIUS_PX))
        self._draw_pivot_sphere(
            p, cx, cy, hi=hi_c, alpha=max(alpha_c, min_pivot_alpha),
            focused=focused_c, alt_mode=alt_mode, pivot_r=pivot_r,
        )

        # 8) 可选微型上下文徽章（仅在 Alt 重定位或已自定义原子/键轴锚定时显示，无独立窗口）
        badge = st.get("anchor_badge")
        if badge:
            self._draw_anchor_badge(p, cx, cy + R + 18.0, badge, accent=alt_mode)

    # ------------------------------------------------------------ 子部件绘制

    def _draw_outer_ring(self, p: QPainter, cx: float, cy: float, R: float, *,
                         hi: bool, alpha: float, focused: bool = False,
                         proxy_axis: int | None = None,
                         extra_bold: bool = False) -> None:
        center = QPointF(cx, cy)
        if proxy_axis in (0, 1, 2):
            col = axis_color(proxy_axis, hi=True)
            stroke = 3.8 if extra_bold else 3.3
            if alpha > 0.25:
                halo_pen = QPen(_with_alpha(QColor("#FFFFFF"), 0.78 * alpha), stroke + 2.2)
                p.setPen(halo_pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(center, R, R)
            pen = QPen(_with_alpha(col, alpha), stroke)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, R, R)
            return

        # 纯视轴旋转模式：中性亮银白 #E2E8F0 + 柔和冷灰描边衬底（浅色/深色背景均清晰锐利）
        stroke = 3.4 if focused else (3.0 if hi else 2.2)
        if alpha > 0.2:
            halo_pen = QPen(_with_alpha(COLOR_OUTER_NEUTRAL_HALO, 0.56 * alpha), stroke + 2.0)
            p.setPen(halo_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, R, R)

        pen = QPen(_with_alpha(COLOR_OUTER_NEUTRAL, alpha), stroke)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, R, R)

    def _draw_proxy_tangent_hint(self, p: QPainter, cx: float, cy: float, R: float,
                                 a0: float, sign: float, color: QColor) -> None:
        """在同色视轴代理外环 0° 刻度旁绘制微小正向切线箭头，直观指示 +θ 旋转方向。"""
        sgn = -1.0 if float(sign) < 0.0 else 1.0
        # 1) 0° 短基准刻度线
        r0_in = np.array([cx + (R - 3.5) * math.cos(a0), cy + (R - 3.5) * math.sin(a0)])
        r0_out = np.array([cx + (R + 6.5) * math.cos(a0), cy + (R + 6.5) * math.sin(a0)])
        p.setPen(QPen(_with_alpha(QColor("#FFFFFF"), 0.85), 3.4))
        p.drawLine(QPointF(*r0_in), QPointF(*r0_out))
        p.setPen(QPen(color, 1.8))
        p.drawLine(QPointF(*r0_in), QPointF(*r0_out))

        # 2) 沿正向 +θ 偏置外侧短弧 + 锐利三角箭头尖（角度跨度 4° -> 20°）
        r_arc = R + 9.0
        arc_angs = [a0 + sgn * math.radians(deg) for deg in (4.0, 9.0, 14.0, 19.0)]
        pts = [np.array([cx + r_arc * math.cos(th), cy + r_arc * math.sin(th)]) for th in arc_angs]
        path = QPainterPath()
        path.moveTo(float(pts[0][0]), float(pts[0][1]))
        for pt in pts[1:]:
            path.lineTo(float(pt[0]), float(pt[1]))
        halo = QPen(_with_alpha(QColor("#FFFFFF"), 0.82), 3.6)
        halo.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(halo)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        arc_pen = QPen(color, 2.0)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        p.drawPath(path)

        # 末端正向切线小箭头
        th_end = arc_angs[-1]
        tx = sgn * (-math.sin(th_end))
        ty = sgn * math.cos(th_end)
        nx, ny = -ty, tx
        end_pt = pts[-1]
        tip = end_pt + np.array([tx, ty]) * 4.2
        base = end_pt - np.array([tx, ty]) * 2.2
        wing = 3.2
        tri = QPolygonF([
            QPointF(float(tip[0]), float(tip[1])),
            QPointF(float(base[0] + nx * wing), float(base[1] + ny * wing)),
            QPointF(float(base[0] - nx * wing), float(base[1] - ny * wing)),
        ])
        p.setPen(QPen(_with_alpha(QColor("#FFFFFF"), 0.78), 0.9))
        p.setBrush(QBrush(color))
        p.drawPolygon(tri)

    def _draw_focused_3d_ring(self, p: QPainter, pts_px: np.ndarray, *, axis: int) -> None:
        """分支 A 单击聚焦局部旋转环时，在 3D 对应平面内绘制完整高亮圆环。"""
        if len(pts_px) < 3:
            return
        path = QPainterPath()
        path.moveTo(float(pts_px[0, 0]), float(pts_px[0, 1]))
        for x, y in pts_px[1:]:
            path.lineTo(float(x), float(y))
        col = axis_color(axis, hi=True)
        halo = QPen(_with_alpha(QColor("#FFFFFF"), 0.72), 4.8)
        halo.setCapStyle(Qt.PenCapStyle.RoundCap)
        halo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(halo)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        pen = QPen(_with_alpha(col, 0.86), 2.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPath(path)

    def _draw_planar_wing(self, p: QPainter, poly_px: np.ndarray, *,
                          axis: int, hi: bool, alpha: float,
                          focused: bool = False) -> None:
        if len(poly_px) < 3:
            return
        poly = QPolygonF([QPointF(float(x), float(y)) for x, y in poly_px])
        if hi:
            fill = _with_alpha(COLOR_WING_ACTIVE, 0.35 * alpha)
            rim = _with_alpha(COLOR_WING_ACTIVE_RIM, 0.94 * alpha)
            p.setBrush(QBrush(fill))
            p.setPen(QPen(rim, 2.2 if focused else 1.8))
            p.drawPolygon(poly)
        else:
            # 常态极淡双轴混合色/中性轮廓，保持分子核心通透无遮挡
            u_col = axis_color((axis + 1) % 3, hi=False)
            v_col = axis_color((axis + 2) % 3, hi=False)
            blend = QColor(
                (u_col.red() + v_col.red()) // 2,
                (u_col.green() + v_col.green()) // 2,
                (u_col.blue() + v_col.blue()) // 2,
            )
            fill = _with_alpha(blend, 0.06 * alpha)
            rim = _with_alpha(blend, 0.24 * alpha)
            p.setBrush(QBrush(fill))
            p.setPen(QPen(rim, 1.0))
            p.drawPolygon(poly)

    def _draw_local_arc(self, p: QPainter, pts_px: np.ndarray, *,
                        axis: int, hi: bool, alpha: float,
                        focused: bool = False) -> None:
        if len(pts_px) < 2:
            return
        path = QPainterPath()
        path.moveTo(float(pts_px[0, 0]), float(pts_px[0, 1]))
        for x, y in pts_px[1:]:
            path.lineTo(float(x), float(y))

        width = 4.8 if focused else (4.2 if hi else 3.0)
        if alpha > 0.3:
            halo = QPen(_with_alpha(QColor("#FFFFFF"), 0.72 * alpha), width + 2.0)
            halo.setCapStyle(Qt.PenCapStyle.RoundCap)
            halo.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(halo)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        col = axis_color(axis, hi=hi)
        pen = QPen(_with_alpha(col, alpha), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        # 弧带两端轻盈高光切线小端帽（提示旋转方向）
        if alpha > 0.35 and len(pts_px) >= 4:
            for a_idx, b_idx in ((0, 1), (-1, -2)):
                end_pt = pts_px[a_idx]
                prv_pt = pts_px[b_idx]
                t = end_pt - prv_pt
                tn = float(math.hypot(t[0], t[1]))
                if tn < 1.0:
                    continue
                ux, uy = t[0] / tn, t[1] / tn
                nx, ny = -uy, ux
                sz = 5.0 if focused else (4.6 if hi else 3.6)
                wing = sz * 0.58
                base = end_pt - np.array([ux, uy]) * (sz * 0.75)
                tri = QPolygonF([
                    QPointF(float(end_pt[0] + ux * 1.5), float(end_pt[1] + uy * 1.5)),
                    QPointF(float(base[0] + nx * wing), float(base[1] + ny * wing)),
                    QPointF(float(base[0] - nx * wing), float(base[1] - ny * wing)),
                ])
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(_with_alpha(col, alpha)))
                p.drawPolygon(tri)

    def _draw_axis_arrow(self, p: QPainter, cx: float, cy: float, arr: dict, *,
                         hi: bool, alpha: float, focused: bool = False,
                         pivot_r: float = TRIAD_PIVOT_RADIUS_PX) -> None:
        tip = arr["tip_px"]
        tx, ty = float(tip[0]), float(tip[1])
        dx, dy = tx - cx, ty - cy
        length = math.hypot(dx, dy)
        if length < 5.0:
            return
        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux

        pal = AXIS_PALETTE.get(int(arr.get("axis", 0)), AXIS_PALETTE[0])
        col_main = pal["hi"] if hi else pal["idle"]
        col_hi = pal["hi_light"] if hi else pal["idle_light"]
        col_dk = pal["hi_dark"] if hi else pal["idle_dark"]

        cone_len = min(15.2 if focused else (14.5 if hi else 13.0), length * 0.42)
        cone_r = 5.8 if focused else (5.4 if hi else 4.7)
        shaft_w = 4.2 if focused else (3.6 if hi else 2.8)
        shaft_start = min(pivot_r + 2.0, length * 0.3)
        shaft_end = max(shaft_start, length - cone_len * 0.85)

        p0 = QPointF(cx + ux * shaft_start, cy + uy * shaft_start)
        p1 = QPointF(cx + ux * shaft_end, cy + uy * shaft_end)
        p_base = QPointF(cx + ux * (length - cone_len), cy + uy * (length - cone_len))
        p_tip = QPointF(tx, ty)

        # 白色微描边让箭头在深色/浅色原子上都利落分离
        if alpha > 0.3:
            halo_pen = QPen(_with_alpha(QColor("#FFFFFF"), 0.72 * alpha), shaft_w + 1.8)
            halo_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(halo_pen)
            p.drawLine(p0, p1)

        # 立体感圆柱箭杆（主杆 + 细亮脊线）
        shaft_pen = QPen(_with_alpha(col_main, alpha), shaft_w)
        shaft_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(shaft_pen)
        p.drawLine(p0, p1)

        if alpha > 0.4:
            ridge_pen = QPen(_with_alpha(col_hi, 0.55 * alpha), 1.1)
            ridge_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(ridge_pen)
            p.drawLine(
                QPointF(p0.x() - nx * 0.6, p0.y() - ny * 0.6),
                QPointF(p1.x() - nx * 0.6, p1.y() - ny * 0.6),
            )

        # 实心 3D 渐变圆锥箭头尖
        left_pt = QPointF(p_base.x() + nx * cone_r, p_base.y() + ny * cone_r)
        right_pt = QPointF(p_base.x() - nx * cone_r, p_base.y() - ny * cone_r)
        grad = QLinearGradient(left_pt, right_pt)
        grad.setColorAt(0.0, _with_alpha(col_dk, alpha))
        grad.setColorAt(0.35, _with_alpha(col_main, alpha))
        grad.setColorAt(0.75, _with_alpha(col_hi, alpha))
        grad.setColorAt(1.0, _with_alpha(col_main, alpha))

        cone_poly = QPolygonF([p_tip, left_pt, right_pt])
        p.setPen(QPen(_with_alpha(QColor("#FFFFFF"), 0.55 * alpha), 0.9) if alpha > 0.35 else Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawPolygon(cone_poly)

        # 始终正对屏幕的无锯齿轴字母 X / Y / Z
        label = arr.get("label", "")
        if label and alpha > 0.08:
            lx = tx + ux * 12.5
            ly = ty + uy * 12.5
            self._draw_outlined_text(
                p, lx, ly, label,
                color=_with_alpha(col_main, alpha),
                halo_alpha=0.88 * alpha,
                pt_size=10.0 if focused else (9.5 if hi else 9.0),
                bold=True,
            )

    def _draw_pivot_sphere(self, p: QPainter, cx: float, cy: float, *,
                           hi: bool, alpha: float, focused: bool = False,
                           alt_mode: bool = False,
                           pivot_r: float = TRIAD_PIVOT_RADIUS_PX) -> None:
        r = pivot_r + (1.4 if focused else (1.0 if hi else 0.0))
        center = QPointF(cx, cy)

        # 柔和冷灰外环衬底，使金属白/浅灰蓝高光圆球在浅色/深色背景都轮廓锐利
        p.setPen(QPen(_with_alpha(QColor("#FFFFFF"), 0.92 * alpha), 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, r + 0.6, r + 0.6)

        grad = QRadialGradient(QPointF(cx - r * 0.36, cy - r * 0.38), r * 1.48)
        if hi:
            grad.setColorAt(0.0, _with_alpha(COLOR_PIVOT_LIGHT, alpha))
            grad.setColorAt(0.38, _with_alpha(COLOR_PIVOT_HI_MID, alpha))
            grad.setColorAt(0.78, _with_alpha(COLOR_WING_ACTIVE, alpha))
            grad.setColorAt(1.0, _with_alpha(COLOR_PIVOT_HI_DARK, alpha))
            rim_col = COLOR_PIVOT_HI_DARK
        else:
            grad.setColorAt(0.0, _with_alpha(COLOR_PIVOT_LIGHT, alpha))
            grad.setColorAt(0.42, _with_alpha(COLOR_PIVOT_MID, alpha))
            grad.setColorAt(0.82, _with_alpha(COLOR_WING_IDLE, alpha))
            grad.setColorAt(1.0, _with_alpha(COLOR_PIVOT_DARK, alpha))
            rim_col = COLOR_PIVOT_DARK

        p.setPen(QPen(_with_alpha(rim_col, 0.90 * alpha), 1.15 if focused else 1.0))
        p.setBrush(QBrush(grad))
        p.drawEllipse(center, r, r)

        # Alt 重定位态虚线十字准星
        if alt_mode:
            cross_pen = QPen(_with_alpha(COLOR_WING_ACTIVE_RIM, 0.95), 1.4, Qt.PenStyle.DashLine)
            p.setPen(cross_pen)
            p.drawLine(QPointF(cx - r - 6, cy), QPointF(cx - r - 2, cy))
            p.drawLine(QPointF(cx + r + 2, cy), QPointF(cx + r + 6, cy))
            p.drawLine(QPointF(cx, cy - r - 6), QPointF(cx, cy - r - 2))
            p.drawLine(QPointF(cx, cy + r + 2), QPointF(cx, cy + r + 6))

    # ------------------------------------------------------------ 化学尺度 HUD 标尺 (Å)

    def _draw_linear_ruler_hud(self, p: QPainter, info: dict) -> None:
        o0 = np.asarray(info["origin_px"], dtype=float)
        u_hat = np.asarray(info["axis_dir_px"], dtype=float)
        n_hat = np.asarray(info["offset_dir_px"], dtype=float)
        px_per_ang = float(info["px_per_ang"])
        val_ang = float(info["value"])
        snapped = bool(info.get("snapped", False))
        axis_name = str(info.get("axis_name", ""))
        if px_per_ang < 1e-4:
            return

        spec = linear_ruler_spec(px_per_ang, val_ang, min_span_px=190.0)
        minor, medium, major = spec["minor"], spec["medium"], spec["major"]
        v_min, v_max = spec["v_min"], spec["v_max"]

        # 标尺轴线：平行偏移激活平移轴 24 px
        ruler_o = o0 + n_hat * TRIAD_RULER_OFFSET_PX
        pt_min = ruler_o + u_hat * (v_min * px_per_ang)
        pt_max = ruler_o + u_hat * (v_max * px_per_ang)
        pt_zero = ruler_o
        pt_cur = ruler_o + u_hat * (val_ang * px_per_ang)

        # 1) 轻盈半透明白底衬条（确保标尺刻度与数字不与分子背景打架）
        bar_h = 15.0
        back_poly = QPolygonF([
            QPointF(*(pt_min - n_hat * 2.0)),
            QPointF(*(pt_max - n_hat * 2.0)),
            QPointF(*(pt_max + n_hat * bar_h)),
            QPointF(*(pt_min + n_hat * bar_h)),
        ])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 212)))
        p.drawPolygon(back_poly)

        # 2) 0 -> 当前位移 半透明琥珀黄进度带
        if abs(val_ang) > 1e-5:
            band_poly = QPolygonF([
                QPointF(*(pt_zero)),
                QPointF(*(pt_cur)),
                QPointF(*(pt_cur + n_hat * 12.0)),
                QPointF(*(pt_zero + n_hat * 12.0)),
            ])
            p.setBrush(QBrush(_with_alpha(COLOR_AMBER_BAND, 0.34)))
            p.drawPolygon(band_poly)

        # 3) 标尺基线（在轨磁吸时亮绿加粗提示）
        base_col = COLOR_GREEN if snapped else QColor("#64748B")
        p.setPen(QPen(base_col, 2.0 if snapped else 1.3))
        p.drawLine(QPointF(*pt_min), QPointF(*pt_max))

        # 4) 分级刻度（小 minor / 中 medium / 带数字大 major）
        n_steps = int(round((v_max - v_min) / minor))
        if n_steps > 240:
            step_stride = max(1, n_steps // 160)
        else:
            step_stride = 1
        for k in range(0, n_steps + 1, step_stride):
            v = v_min + k * minor
            if abs(v) < minor * 0.25:
                v = 0.0
            pos = ruler_o + u_hat * (v * px_per_ang)
            is_major = abs((v / major) - round(v / major)) < 1e-3
            is_med = (not is_major) and abs((v / medium) - round(v / medium)) < 1e-3
            if is_major:
                t_len = 11.5
                t_pen = QPen(QColor("#334155"), 1.5)
            elif is_med:
                t_len = 7.5
                t_pen = QPen(QColor("#64748B"), 1.2)
            else:
                t_len = 4.2
                t_pen = QPen(QColor("#94A3B8"), 1.0)
            p.setPen(t_pen)
            p.drawLine(QPointF(*pos), QPointF(*(pos + n_hat * t_len)))
            if is_major:
                lbl_pos = pos + n_hat * 21.0
                txt = "0" if v == 0.0 else (f"{v:+.0f}" if major >= 1.0 else f"{v:+.1f}")
                self._draw_outlined_text(
                    p, float(lbl_pos[0]), float(lbl_pos[1]), txt,
                    color=QColor("#334155"), halo_alpha=0.92, pt_size=7.8, bold=False,
                )

        # 5) 0.00 Å 亮绿色基准线（横跨轴与标尺）
        p.setPen(QPen(COLOR_GREEN, 2.0))
        p.drawLine(QPointF(*(o0 - n_hat * 4.0)), QPointF(*(pt_zero + n_hat * 14.0)))

        # 6) 当前位移亮绿色指针 + 实时数值气泡
        p.setPen(QPen(COLOR_GREEN, 2.2))
        p.drawLine(QPointF(*(o0 + u_hat * (val_ang * px_per_ang) - n_hat * 3.0)),
                   QPointF(*(pt_cur + n_hat * 15.0)))
        tri = QPolygonF([
            QPointF(*pt_cur),
            QPointF(*(pt_cur + n_hat * (-7.0) + u_hat * (-4.5))),
            QPointF(*(pt_cur + n_hat * (-7.0) + u_hat * 4.5)),
        ])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(COLOR_GREEN))
        p.drawPolygon(tri)

        axis_idx = info.get("axis")
        accent = axis_color(int(axis_idx), hi=True) if axis_idx in (0, 1, 2) else COLOR_ACTIVE
        readout = f"{axis_name} {val_ang:+.2f} Å"
        if snapped:
            readout += " · 磁吸"
        pill_pos = pt_cur + n_hat * 42.0
        self._draw_readout_pill(
            p, float(pill_pos[0]), float(pill_pos[1]), readout,
            border_color=COLOR_GREEN if snapped else accent,
            text_color=COLOR_GREEN if snapped else QColor("#0F172A"),
        )

    # ------------------------------------------------------------ 圆弧旋转量角器 (°)

    def _draw_angular_protractor_hud(self, p: QPainter, st: dict, info: dict) -> None:
        cx, cy = float(info["center_px"][0]), float(info["center_px"][1])
        R = float(info.get("radius_px", TRIAD_OUTER_RADIUS_PX))
        angle_deg = float(info["angle_deg"])
        snapped = bool(info.get("snapped", False))
        cursor_px = np.asarray(info["cursor_px"], dtype=float)
        ring_pts = info.get("ring_pts_px")         # optional 3D projected full ring (N, 2)
        sector_pts = info.get("sector_pts_px")     # optional 3D projected swept sector (M, 2)
        zero_rim = info.get("zero_rim_px")         # optional 2D rim point for 0°
        cur_rim = info.get("cur_rim_px")           # optional 2D rim point for current angle
        ticks_3d = info.get("ticks_px")            # optional list of (deg, p_in, p_out, p_lbl)
        axis_name = str(info.get("axis_name", ""))
        axis_idx = info.get("axis")
        is_proxy = bool(info.get("is_proxy", False))
        zero_angle = info.get("zero_angle")
        proxy_sign = float(info.get("proxy_sign", -1.0))

        accent = (
            axis_color(int(axis_idx), hi=True)
            if axis_idx in (0, 1, 2)
            else COLOR_OUTER_NEUTRAL_HALO
        )

        # 1) 半透明琥珀黄已扫过角度扇形
        if sector_pts is not None and len(sector_pts) >= 3:
            sec_poly = QPolygonF([QPointF(float(x), float(y)) for x, y in sector_pts])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(_with_alpha(COLOR_AMBER_BAND, 0.26)))
            p.drawPolygon(sec_poly)

        # 2) 量角器圆环底轨（分支 B 代理态保持对应轴高亮色；在轨磁吸时亮绿高亮）
        if is_proxy and not snapped:
            track_col = accent
        elif snapped:
            track_col = COLOR_GREEN
        elif axis_idx in (0, 1, 2):
            track_col = _with_alpha(accent, 0.82)
        else:
            track_col = COLOR_OUTER_NEUTRAL

        if ring_pts is not None and len(ring_pts) >= 3:
            rpath = QPainterPath()
            rpath.moveTo(float(ring_pts[0, 0]), float(ring_pts[0, 1]))
            for x, y in ring_pts[1:]:
                rpath.lineTo(float(x), float(y))
            p.setPen(QPen(_with_alpha(QColor("#FFFFFF"), 0.65), 4.0 if snapped else 3.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(rpath)
            p.setPen(QPen(track_col, 2.4 if snapped else 1.9))
            p.drawPath(rpath)
        else:
            if is_proxy:
                p.setPen(QPen(_with_alpha(QColor("#FFFFFF"), 0.78), 5.6 if snapped else 5.2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(cx, cy), R, R)
                p.setPen(QPen(track_col, 3.6 if snapped else 3.2))
                p.drawEllipse(QPointF(cx, cy), R, R)
            else:
                # 纯视轴旋转圆环底轨（中性亮银白 + 冷灰衬底；磁吸亮绿）
                halo_c = COLOR_OUTER_NEUTRAL_HALO if not snapped else QColor("#FFFFFF")
                p.setPen(QPen(_with_alpha(halo_c, 0.56), 4.6 if snapped else 4.2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(cx, cy), R, R)
                p.setPen(QPen(track_col, 2.6 if snapped else 2.4))
                p.drawEllipse(QPointF(cx, cy), R, R)

        # 3) 5° / 15° / 30° 量角器外侧刻度
        if ticks_3d:
            for deg_val, p_in, p_out, p_lbl in ticks_3d:
                is_major = (deg_val % 30 == 0)
                is_med = (not is_major) and (deg_val % 15 == 0)
                if is_major:
                    t_pen = QPen(QColor("#334155"), 1.5)
                elif is_med:
                    t_pen = QPen(QColor("#64748B"), 1.2)
                else:
                    t_pen = QPen(QColor("#94A3B8"), 0.95)
                p.setPen(t_pen)
                p.drawLine(QPointF(float(p_in[0]), float(p_in[1])),
                           QPointF(float(p_out[0]), float(p_out[1])))
                if is_major and p_lbl is not None:
                    self._draw_outlined_text(
                        p, float(p_lbl[0]), float(p_lbl[1]), f"{deg_val}°",
                        color=QColor("#334155"), halo_alpha=0.90, pt_size=7.6, bold=False,
                    )

        # 3b) 分支 B 代理态：在 0° 刻度旁绘制微小正向切线箭头，确保旋转手感与刻度正方向直观对齐
        if is_proxy and zero_angle is not None:
            self._draw_proxy_tangent_hint(p, cx, cy, R, float(zero_angle), proxy_sign, accent)

        # 4) 0° 亮绿色基准半径线
        if zero_rim is not None:
            p.setPen(QPen(COLOR_GREEN, 1.8))
            p.drawLine(QPointF(cx, cy), QPointF(float(zero_rim[0]), float(zero_rim[1])))

        # 5) 黄色半径实线 + 超出半径自动延伸为黄色虚线长力臂（拉越远微调越精细）
        c_vec = cursor_px - np.array([cx, cy])
        c_dist = float(math.hypot(c_vec[0], c_vec[1]))
        if c_dist > 3.0:
            c_dir = c_vec / c_dist
            rim_dist = min(c_dist, R)
            rim_pt = np.array([cx, cy]) + c_dir * rim_dist
            solid_pen = QPen(COLOR_LEVER_YELLOW, 2.0)
            solid_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(solid_pen)
            p.drawLine(QPointF(cx, cy), QPointF(float(rim_pt[0]), float(rim_pt[1])))
            if c_dist > R + 2.0:
                dash_pen = QPen(COLOR_LEVER_YELLOW, 1.8, Qt.PenStyle.DashLine)
                dash_pen.setDashPattern([5.0, 4.0])
                p.setPen(dash_pen)
                p.drawLine(QPointF(float(rim_pt[0]), float(rim_pt[1])),
                           QPointF(float(cursor_px[0]), float(cursor_px[1])))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(COLOR_LEVER_YELLOW))
                p.drawEllipse(QPointF(float(cursor_px[0]), float(cursor_px[1])), 3.2, 3.2)

        # 6) 亮绿当前角度指针 + 读数气泡
        if cur_rim is not None:
            p.setPen(QPen(COLOR_GREEN, 2.2))
            p.drawLine(QPointF(cx, cy), QPointF(float(cur_rim[0]), float(cur_rim[1])))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(COLOR_GREEN))
            p.drawEllipse(QPointF(float(cur_rim[0]), float(cur_rim[1])), 3.5, 3.5)

        readout = f"{axis_name} {angle_deg:+.1f}°"
        if snapped:
            readout += " · 磁吸"
        pill_x = float(cursor_px[0]) + 18.0
        pill_y = float(cursor_px[1]) - 22.0
        self._draw_readout_pill(
            p, pill_x, pill_y, readout,
            border_color=COLOR_GREEN if snapped else accent,
            text_color=COLOR_GREEN if snapped else QColor("#0F172A"),
        )

    def _draw_vector_hud(self, p: QPainter, info: dict) -> None:
        o0 = info.get("origin_px")
        c1 = info.get("current_px")
        text = str(info.get("text", ""))
        if o0 is not None and c1 is not None:
            pen = QPen(COLOR_GREEN, 1.8, Qt.PenStyle.DashLine)
            pen.setDashPattern([4.0, 4.0])
            p.setPen(pen)
            p.drawLine(QPointF(float(o0[0]), float(o0[1])),
                       QPointF(float(c1[0]), float(c1[1])))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(COLOR_GREEN))
            p.drawEllipse(QPointF(float(o0[0]), float(o0[1])), 3.0, 3.0)
        if text and c1 is not None:
            self._draw_readout_pill(
                p, float(c1[0]) + 18.0, float(c1[1]) - 24.0, text,
                border_color=COLOR_ACTIVE, text_color=QColor("#0F172A"),
            )

    # ------------------------------------------------------------ 文本与微胶囊绘制

    def _draw_outlined_text(self, p: QPainter, x: float, y: float, text: str, *,
                            color: QColor, halo_alpha: float, pt_size: float,
                            bold: bool) -> None:
        font = QFont("Segoe UI", int(round(pt_size)))
        font.setPointSizeF(pt_size)
        font.setBold(bold)
        p.setFont(font)
        fm = QFontMetricsF(font)
        w = fm.horizontalAdvance(text)
        h = fm.height()
        rect = QRectF(x - w * 0.5 - 2.0, y - h * 0.5, w + 4.0, h)
        if halo_alpha > 0.05:
            halo_col = _with_alpha(QColor("#FFFFFF"), halo_alpha)
            p.setPen(QPen(halo_col))
            for ox, oy in ((-1.0, 0.0), (1.0, 0.0), (0.0, -1.0), (0.0, 1.0)):
                p.drawText(rect.translated(ox, oy), Qt.AlignmentFlag.AlignCenter, text)
        p.setPen(QPen(color))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_readout_pill(self, p: QPainter, x: float, y: float, text: str, *,
                           border_color: QColor, text_color: QColor) -> None:
        font = QFont("Consolas", 9)
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetricsF(font)
        tw = fm.horizontalAdvance(text)
        th = fm.height()
        pw, ph = tw + 16.0, th + 8.0
        px = max(8.0, min(x - pw * 0.5, max(8.0, self.width() - pw - 8.0)))
        py = max(8.0, min(y - ph * 0.5, max(8.0, self.height() - ph - 8.0)))
        rect = QRectF(px, py, pw, ph)
        p.setPen(QPen(border_color, 1.4))
        p.setBrush(QBrush(QColor(255, 255, 255, 242)))
        p.drawRoundedRect(rect, 7.0, 7.0)
        p.setPen(QPen(text_color))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_anchor_badge(self, p: QPainter, x: float, y: float, text: str, *,
                           accent: bool) -> None:
        font = QFont("Microsoft YaHei UI", 8)
        font.setBold(accent)
        p.setFont(font)
        fm = QFontMetricsF(font)
        pw, ph = fm.horizontalAdvance(text) + 14.0, fm.height() + 6.0
        px = max(8.0, min(x - pw * 0.5, max(8.0, self.width() - pw - 8.0)))
        py = max(8.0, min(y - ph * 0.5, max(8.0, self.height() - ph - 8.0)))
        rect = QRectF(px, py, pw, ph)
        border = COLOR_ACTIVE if accent else QColor("#CBD5E1")
        fg = QColor("#0369A1") if accent else QColor("#475569")
        p.setPen(QPen(border, 1.1))
        p.setBrush(QBrush(QColor(248, 250, 252, 232)))
        p.drawRoundedRect(rect, 6.0, 6.0)
        p.setPen(QPen(fg))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
