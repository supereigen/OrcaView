# -*- coding: utf-8 -*-
"""vendor.orcaview.colorbar —— 色标图例 QWidget（属性着色 / ESP 表面共用）。

垂直渐变条 + 上/中/下刻度数值 + 标题。QPainter 纯绘制，不依赖 matplotlib。
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QPushButton, QWidget

from core.i18n import tr
from vendor.orcaview.colormap import lookup

_TXT = "#0F172A"
_DIM = "#64748B"


class ColorBar(QWidget):
    """垂直色标：左渐变条（上=高值、下=低值），右侧刻度数值，顶部标题，底部「取消着色」按钮；支持双击打开色标编辑菜单。"""

    clearRequested = Signal()
    doubleClicked = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lut = None
        self._vmin = 0.0
        self._vmax = 1.0
        self._title = ""
        self._unit = ""
        self._fmt = "{:.2f}"
        self._ticks = None
        self.setMinimumSize(82, 150)
        self.setMaximumWidth(100)

        self.btn_clear = QPushButton("取消着色", self)
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setToolTip("清除分子着色并恢复默认元素配色")
        self.btn_clear.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #334155; border: 1px solid #CBD5E1;"
            " border-radius: 4px; font-size: 10px; padding: 2px 4px; }"
            " QPushButton:hover { background: #FEF2F2; color: #DC2626; border-color: #FCA5A5; }"
        )
        self.btn_clear.clicked.connect(self.clearRequested.emit)
        self.setToolTip(tr("双击编辑色标样式与正负颜色翻转"))
        self._place_clear_btn()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and not self.btn_clear.geometry().contains(event.position().toPoint()):
            self.doubleClicked.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _place_clear_btn(self) -> None:
        w = max(68, self.width() - 10)
        self.btn_clear.setGeometry(5, max(8, self.height() - 28), w, 22)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_clear_btn()

    def set_data(self, lut, vmin: float, vmax: float, title: str = "",
                 unit: str = "", fmt: str = "{:.2f}", *, ticks=None) -> None:
        self._lut = lut
        self._vmin = float(vmin)
        self._vmax = float(vmax)
        self._title = title
        self._unit = unit
        self._fmt = fmt
        self._ticks = ticks
        self.update()

    def paintEvent(self, _e) -> None:
        if self._lut is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        # 标题
        f_title = QFont("Microsoft YaHei UI", 8)
        f_title.setBold(True)
        p.setFont(f_title)
        p.setPen(QColor(_TXT))
        title = f"{self._title}" + (f" / {self._unit}" if self._unit else "")
        p.drawText(QRectF(0, 0, self.width(), 18), Qt.AlignCenter, title)

        # 渐变条区域（底部预留「取消着色」按钮空间）
        bar_x = 8
        bar_w = 16
        bar_y = 24
        bar_h = max(48, self.height() - 68)
        grad_rect = QRectF(bar_x, bar_y, bar_w, bar_h)

        n = 256
        from PySide6.QtGui import QLinearGradient
        grad = QLinearGradient(0, bar_y, 0, bar_y + bar_h)
        for i in range(n):
            t = 1.0 - i / (n - 1)          # 上 = 高值（t=1 端）
            rgb = lookup(self._lut, np.array([t]))[0]
            c = QColor(int(rgb[0] * 255), int(rgb[1] * 255), int(rgb[2] * 255))
            grad.setColorAt(i / (n - 1), c)
        p.setPen(QColor("#E4E7EC"))
        p.setBrush(grad)
        p.drawRect(grad_rect)

        # 刻度数值
        f = QFont("Consolas", 7)
        p.setFont(f)
        p.setPen(QColor(_DIM))
        ticks = self._ticks or ((self._vmin, 0.0),
                                (0.5 * (self._vmin + self._vmax), 0.5),
                                (self._vmax, 1.0))
        for val, fraction in ticks:
            y = bar_y + (1.0 - fraction) * (bar_h - 16)
            txt = self._fmt.format(val)
            p.drawText(QRectF(bar_x + bar_w + 4, y, self.width() - bar_x - bar_w - 4, 16),
                       Qt.AlignLeft | Qt.AlignVCenter, txt)

        # 底部零线提示（当跨越 0 时）
        if self._vmin < 0 < self._vmax:
            span = (self._vmax - self._vmin) or 1.0
            y0 = bar_y + bar_h * (self._vmax / span)
            p.setPen(QColor("#9AA3B2"))
            p.drawLine(int(bar_x - 3), int(y0), int(bar_x + bar_w + 3), int(y0))
        p.end()
