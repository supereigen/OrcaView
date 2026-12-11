# -*- coding: utf-8 -*-
"""display.axes_overlay —— 共享三维场景左下角实时联动 XYZ 坐标轴 HUD。

供 structure_viewer 与 structure_editor 共用，避免在两个模块内重复维护同一份投影与绘制代码。
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


class AxesOverlay(QWidget):
    """左下角实时联动 XYZ 坐标轴：随三维相机旋转同步投影并按深度前后排序绘制。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFixedSize(88, 88)
        self._vecs = [
            ("X", (0.82, 0.14, -0.55), QColor("#E11D48")),
            ("Y", (0.00, -0.98, 0.20), QColor("#16A34A")),
            ("Z", (-0.57, 0.17, 0.80), QColor("#2563EB")),
        ]

    def sync_from_view(self, view) -> None:
        """从 VisPy ViewBox 的实时场景变换投影世界单位轴 (1,0,0)/(0,1,0)/(0,0,1)。"""
        try:
            cam = view.camera
            tr = view.scene.transform
            c = np.asarray(cam.center, dtype=np.float64)
            pts = np.vstack([
                c,
                c + [1.0, 0.0, 0.0],
                c + [0.0, 1.0, 0.0],
                c + [0.0, 0.0, 1.0],
            ])
            proj = tr.map(pts)
            w = np.where(proj[:, 3:4] == 0.0, 1.0, proj[:, 3:4])
            scr = proj[:, :3] / w
            d = scr[1:] - scr[0:1]
            norms2d = np.hypot(d[:, 0], d[:, 1])
            scale_px = float(np.sqrt(np.sum(d[:, :2] ** 2) / 2.0))
            if scale_px < 1e-6:
                scale_px = float(norms2d.max()) or 1.0
            ux = d[:, 0] / scale_px
            uy = d[:, 1] / scale_px
            dz = d[:, 2]
            z_span = float(np.abs(dz).max()) or 1.0
            uz = dz / z_span
            colors = (QColor("#E11D48"), QColor("#16A34A"), QColor("#2563EB"))
            labels = ("X", "Y", "Z")
            self._vecs = [
                (labels[i], (float(np.clip(ux[i], -1.05, 1.05)),
                             float(np.clip(uy[i], -1.05, 1.05)),
                             float(uz[i])), colors[i])
                for i in range(3)
            ]
            self.update()
        except Exception:  # noqa: BLE001
            pass

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        cx, cy = 44.0, 44.0
        arm = 27.0
        o = QPointF(cx, cy)

        ordered = sorted(self._vecs, key=lambda it: it[1][2], reverse=True)
        f = QFont("Segoe UI", 8)
        f.setBold(True)
        p.setFont(f)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#64748B"))
        p.drawEllipse(o, 2.8, 2.8)

        for label, (vx, vy, _vz), color in ordered:
            tip = QPointF(cx + vx * arm, cy + vy * arm)
            pen = QPen(color, 2.4)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(o, tip)
            dx, dy = tip.x() - cx, tip.y() - cy
            L = (dx * dx + dy * dy) ** 0.5
            if L >= 5.0:
                ux, uy = dx / L, dy / L
                px, py = -uy, ux
                head = min(7.5, L * 0.45)
                wing = head * 0.48
                base = tip - QPointF(ux * head, uy * head)
                p.setBrush(color)
                p.setPen(Qt.NoPen)
                p.drawPolygon(QPolygonF([
                    tip,
                    base + QPointF(px * wing, py * wing),
                    base - QPointF(px * wing, py * wing),
                ]))
                lbl_pt = tip + QPointF(ux * 9.5, uy * 9.5)
            else:
                lbl_pt = tip + QPointF(0.0, -8.0)
            p.setPen(QPen(color))
            p.drawText(QRectF(lbl_pt.x() - 9, lbl_pt.y() - 8, 18, 16),
                       Qt.AlignCenter, label)
        p.end()
