# -*- coding: utf-8 -*-
"""ORCA View 2.0 视觉主题（「精密实验室」· Qt 6 / Fusion + QSS）。

所有色值、字号、圆角均源自 core.ui_tokens；运行时生成高 DPI 复选框/单选框/下拉箭头
矢量资产（存于系统临时目录），彻底替换 Fusion 默认黑方框与老旧灰三角。
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QEvent, QLibraryInfo, QLocale, QObject, QPointF, QRect, QTranslator, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter,
    QPainterPath, QPalette, QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle, QToolTip, QWidget

from core import settings, ui_tokens as T

# ---------------------------------------------------------------- 兼容色板导出
BG = T.CHROME
SURFACE = T.SURFACE
SURFACE_2 = T.SURFACE_SUNKEN
BORDER = T.LINE
BORDER_STRONG = T.LINE_STRONG
TXT = T.TEXT
TXT_DIM = T.TEXT_2
TXT_FAINT = T.TEXT_3
ACCENT = T.ACCENT
ACCENT_HOVER = T.ACCENT_HOVER
ACCENT_PRESSED = T.ACCENT_PRESSED
ACCENT_SOFT = T.ACCENT_SOFT
OK = T.SUCCESS
WARN = T.WARNING
DANGER = T.DANGER

RADIUS = T.RADIUS_CONTROL
FONT_SIZE = 10  # pt

FONT_CANDIDATES = list(T.FONT_FAMILIES)
MONO_CANDIDATES = list(T.MONO_FAMILIES)


def _font_with_families(families: list[str], size: float) -> QFont:
    f = QFont()
    try:
        f.setFamilies(families)
    except AttributeError:
        f.setFamily(families[0])
    f.setPointSizeF(float(size))
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


def ui_font() -> QFont:
    families = set(QFontDatabase.families())
    ordered = [n for n in FONT_CANDIDATES if n in families] or FONT_CANDIDATES
    return _font_with_families(ordered, T.FONT_BODY)


def mono_font(size: int = 9) -> QFont:
    families = set(QFontDatabase.families())
    ordered = [n for n in MONO_CANDIDATES if n in families] or MONO_CANDIDATES
    return _font_with_families(ordered, size)


# ---------------------------------------------------------------- 运行时 QSS 矢量图资产

def _render_asset_png(path: Path, draw_fn, size: int = 24) -> str:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    draw_fn(p, size)
    p.end()
    pm.save(str(path), "PNG")
    return path.as_posix()


def _ensure_qss_assets() -> dict[str, str]:
    """生成复选框对勾、单选圆点与下拉/数字调节箭头 PNG，供全局 QSS 引用。"""
    asset_dir = Path(tempfile.gettempdir()) / "orcaview_ui2_assets"
    asset_dir.mkdir(parents=True, exist_ok=True)

    def draw_check(p: QPainter, s: int):
        pen = QPen(QColor("#FFFFFF"), s * 0.13, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        path = QPainterPath(QPointF(s * 0.22, s * 0.52))
        path.lineTo(s * 0.42, s * 0.72)
        path.lineTo(s * 0.78, s * 0.30)
        p.drawPath(path)

    def draw_chevron(color: str, up: bool):
        def _fn(p: QPainter, s: int):
            pen = QPen(QColor(color), s * 0.11, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            path = QPainterPath()
            if up:
                path.moveTo(s * 0.26, s * 0.62)
                path.lineTo(s * 0.50, s * 0.38)
                path.lineTo(s * 0.74, s * 0.62)
            else:
                path.moveTo(s * 0.26, s * 0.38)
                path.lineTo(s * 0.50, s * 0.62)
                path.lineTo(s * 0.74, s * 0.38)
            p.drawPath(path)
        return _fn

    def draw_radio(p: QPainter, s: int):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        r = s * 0.24
        p.drawEllipse(QPointF(s * 0.5, s * 0.5), r, r)

    return {
        "check": _render_asset_png(asset_dir / "check_white.png", draw_check, 24),
        "radio": _render_asset_png(asset_dir / "radio_white.png", draw_radio, 24),
        "chev_down": _render_asset_png(asset_dir / "chev_down.png", draw_chevron(T.TEXT_2, False), 24),
        "chev_down_dim": _render_asset_png(asset_dir / "chev_down_dim.png", draw_chevron(T.TEXT_3, False), 24),
        "chev_up": _render_asset_png(asset_dir / "chev_up.png", draw_chevron(T.TEXT_2, True), 20),
        "chev_down_sm": _render_asset_png(asset_dir / "chev_down_sm.png", draw_chevron(T.TEXT_2, False), 20),
    }


def _build_qss(assets: dict[str, str] | None = None) -> str:
    a = assets or {}
    chk_rule = f"image: url({a['check']});" if "check" in a else ""
    rad_rule = f"image: url({a['radio']});" if "radio" in a else ""
    cd_rule = f"image: url({a['chev_down']});" if "chev_down" in a else ""
    cdd_rule = f"image: url({a['chev_down_dim']});" if "chev_down_dim" in a else ""
    su_rule = f"image: url({a['chev_up']});" if "chev_up" in a else ""
    sd_rule = f"image: url({a['chev_down_sm']});" if "chev_down_sm" in a else ""

    return f"""
* {{ outline: 0; }}
QWidget {{
    color: {T.TEXT};
    font-size: {T.FONT_BODY}pt;
}}
QMainWindow {{ background: {T.SURFACE}; }}
QMainWindow::separator {{
    background: {T.LINE};
    width: 1px;
    height: 1px;
}}
QMainWindow::separator:hover {{
    background: {T.ACCENT_RING};
}}
QDialog {{ background: {T.SURFACE}; }}
QWidget#root, QWidget#page {{ background: {T.SURFACE}; }}

QFrame#card, QWidget#card {{
    background: {T.SURFACE};
    border: 1px solid {T.LINE};
    border-radius: {T.RADIUS_TILE}px;
}}
QFrame#toolbar, QWidget#toolbar {{
    background: {T.CHROME};
    border: none;
    border-bottom: 1px solid {T.LINE};
}}

/* ---- 通用按钮 ---- */
QPushButton {{
    background: {T.SURFACE};
    color: {T.TEXT};
    border: 1px solid {T.LINE_STRONG};
    border-radius: {T.RADIUS_CONTROL}px;
    padding: 4px 12px;
    min-height: 20px;
}}
QPushButton:hover {{
    background: {T.HOVER};
    border-color: {T.LINE_STRONG};
}}
QPushButton:pressed {{
    background: {T.PRESSED};
    border-color: {T.LINE_STRONG};
}}
QPushButton:checked {{
    background: {T.ACCENT_SOFT};
    border-color: {T.ACCENT_RING};
    color: {T.ACCENT};
    font-weight: 600;
}}
QPushButton:disabled {{
    color: {T.TEXT_3};
    background: {T.SURFACE_SUNKEN};
    border-color: {T.LINE};
}}
QPushButton[primary="true"] {{
    background: {T.ACCENT};
    color: #FFFFFF;
    border: 1px solid {T.ACCENT};
    font-weight: 600;
}}
QPushButton[primary="true"]:hover {{
    background: {T.ACCENT_HOVER};
    border-color: {T.ACCENT_HOVER};
}}
QPushButton[primary="true"]:pressed {{
    background: {T.ACCENT_PRESSED};
    border-color: {T.ACCENT_PRESSED};
}}
QPushButton[flat="true"] {{
    background: transparent;
    border: none;
    padding: 4px 8px;
    color: {T.TEXT_2};
}}
QPushButton[flat="true"]:hover {{
    background: {T.HOVER};
    color: {T.TEXT};
}}

/* ---- 输入控件 ---- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {T.SURFACE};
    color: {T.TEXT};
    border: 1px solid {T.LINE_STRONG};
    border-radius: {T.RADIUS_CONTROL}px;
    padding: 3px 8px;
    min-height: 22px;
    selection-background-color: {T.ACCENT};
    selection-color: #FFFFFF;
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: #B8C0CC;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1.5px solid {T.ACCENT};
    background: {T.SURFACE};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background: {T.SURFACE_SUNKEN};
    color: {T.TEXT_3};
    border-color: {T.LINE};
}}
QComboBox {{
    padding-right: 26px;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    width: 12px;
    height: 12px;
    {cd_rule}
}}
QComboBox::down-arrow:disabled {{
    {cdd_rule}
}}
QComboBox QAbstractItemView {{
    background-color: {T.SURFACE};
    color: {T.TEXT};
    border: 1px solid {T.LINE_STRONG};
    border-radius: {T.RADIUS_TILE}px;
    selection-background-color: {T.ACCENT_SOFT};
    selection-color: {T.ACCENT};
    padding: 4px;
    outline: 0;
}}
QComboBox QAbstractItemView::item {{
    background-color: {T.SURFACE};
    color: {T.TEXT};
    min-height: 24px;
    padding: 3px 8px;
    border-radius: 4px;
}}
QComboBox QAbstractItemView::item:hover,
QComboBox QAbstractItemView::item:selected {{
    background-color: {T.ACCENT_SOFT};
    color: {T.ACCENT};
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    width: 18px;
    border: none;
    margin: 1px 1px 1px 0px;
    background: transparent;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-position: top right;
    border-top-right-radius: {T.RADIUS_CONTROL - 1}px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-position: bottom right;
    border-bottom-right-radius: {T.RADIUS_CONTROL - 1}px;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {T.HOVER};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    width: 10px;
    height: 10px;
    {su_rule}
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    width: 10px;
    height: 10px;
    {sd_rule}
}}

/* ---- 复选框 / 单选框（彻底告别 Fusion 默认黑方框） ---- */
QCheckBox, QRadioButton {{
    spacing: 8px;
    color: {T.TEXT};
}}
QCheckBox:disabled, QRadioButton:disabled {{
    color: {T.TEXT_3};
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid {T.LINE_STRONG};
    background: {T.SURFACE};
}}
QCheckBox::indicator:hover {{
    border-color: {T.ACCENT};
}}
QCheckBox::indicator:checked {{
    background: {T.ACCENT};
    border-color: {T.ACCENT};
    {chk_rule}
}}
QCheckBox::indicator:disabled {{
    background: {T.SURFACE_SUNKEN};
    border-color: {T.LINE};
}}
QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 8px;
    border: 1.5px solid {T.LINE_STRONG};
    background: {T.SURFACE};
}}
QRadioButton::indicator:hover {{
    border-color: {T.ACCENT};
}}
QRadioButton::indicator:checked {{
    background: {T.ACCENT};
    border-color: {T.ACCENT};
    {rad_rule}
}}

/* ---- 列表与表格 ---- */
QListWidget, QListView {{
    background: {T.SURFACE};
    border: 1px solid {T.LINE};
    border-radius: {T.RADIUS_TILE}px;
    padding: 4px;
}}
QListWidget::item, QListView::item {{
    border-radius: {T.RADIUS_CONTROL}px;
    padding: 6px 8px;
    margin: 1px 0px;
}}
QListWidget::item:hover, QListView::item:hover {{
    background: {T.HOVER};
}}
QListWidget::item:selected, QListView::item:selected {{
    background: {T.ACCENT_SOFT};
    color: {T.TEXT};
}}
QTableWidget, QTableView {{
    background: {T.SURFACE};
    alternate-background-color: {T.SURFACE_SUNKEN};
    border: none;
    gridline-color: {T.LINE};
    selection-background-color: {T.ACCENT_SOFT};
    selection-color: {T.TEXT};
}}
QTableWidget::item, QTableView::item {{
    padding: 5px 8px;
}}
QHeaderView::section {{
    background: {T.SURFACE_SUNKEN};
    color: {T.TEXT_2};
    border: none;
    border-bottom: 1px solid {T.LINE};
    padding: 6px 8px;
    font-weight: 600;
    font-size: {T.FONT_CAPTION}pt;
}}
QTableCornerButton::section {{
    background: {T.SURFACE_SUNKEN};
    border: none;
}}

/* ---- 选项卡（下划线式） ---- */
QTabWidget::pane {{
    border: none;
    border-top: 1px solid {T.LINE};
    background: transparent;
}}
QTabBar::tab {{
    background: transparent;
    color: {T.TEXT_2};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 14px;
    margin-right: 2px;
}}
QTabBar::tab:hover {{
    color: {T.TEXT};
}}
QTabBar::tab:selected {{
    color: {T.ACCENT};
    border-bottom: 2px solid {T.ACCENT};
    font-weight: 600;
}}

/* ---- 极细圆角滚动条（6px） ---- */
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 1px;
}}
QScrollBar::handle:vertical {{
    background: #D0D5DD;
    border-radius: 3px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: #9CA3AF;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 1px 2px;
}}
QScrollBar::handle:horizontal {{
    background: #D0D5DD;
    border-radius: 3px;
    min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{
    background: #9CA3AF;
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
}}
QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
}}

/* ---- 滑杆 ---- */
QSlider::groove:horizontal {{
    height: 4px;
    background: {T.LINE};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {T.ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
    background: {T.SURFACE};
    border: 2px solid {T.ACCENT};
}}
QSlider::handle:horizontal:hover {{
    background: {T.ACCENT_SOFT};
}}

/* ---- 菜单与深色提示 ---- */
QMenu {{
    background: {T.SURFACE};
    border: 1px solid {T.LINE};
    border-radius: {T.RADIUS_POPOVER}px;
    padding: 5px;
}}
QMenu::item {{
    padding: 7px 18px 7px 12px;
    border-radius: {T.RADIUS_CONTROL}px;
    color: {T.TEXT};
}}
QMenu::item:selected {{
    background: {T.ACCENT_SOFT};
    color: {T.ACCENT};
}}
QMenu::item:disabled {{
    color: {T.TEXT_3};
}}
QMenu::separator {{
    height: 1px;
    background: {T.LINE};
    margin: 5px 8px;
}}
QToolTip {{
    background-color: {T.TOOLTIP_BG};
    color: {T.TOOLTIP_TEXT};
    border: 1px solid {T.TOOLTIP_BORDER};
    border-radius: 5px;
    padding: 3px 8px;
    margin: 0px;
    font-size: 9.5pt;
    font-weight: 500;
}}

/* ---- 状态栏（28px） ---- */
QStatusBar {{
    background: {T.CHROME};
    border-top: 1px solid {T.LINE};
    min-height: {T.STATUS_H}px;
    max-height: {T.STATUS_H}px;
    padding: 0px 4px 1px 4px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QLabel {{
    color: {T.TEXT_2};
}}

/* ---- 无嵌套描边分组框 ---- */
QGroupBox {{
    border: none;
    border-top: 1px solid {T.LINE};
    margin-top: 18px;
    padding: 10px 0px 4px 0px;
    background: transparent;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 0px;
    top: 2px;
    padding: 0 6px 0 0;
    color: {T.TEXT_3};
    font-size: {T.FONT_SECTION}pt;
    font-weight: 600;
    background: transparent;
}}

/* ---- Dock 统一白底 ---- */
QDockWidget {{
    background: {T.SURFACE};
    border: none;
}}
"""


# 静态导出供检查，apply() 时自动填入运行时矢量资源路径
QSS = _build_qss()


def _find_brand_asset(filename: str, subdir: str = "") -> Path | None:
    import sys
    rel = Path(subdir) / filename if subdir else Path(filename)
    cands: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cands.append(Path(meipass) / "assets" / rel)
        cands.append(Path(sys.executable).resolve().parent / "assets" / rel)
    src_root = Path(__file__).resolve().parents[1]
    cands.append(src_root.parent / "assets" / rel)
    cands.append(src_root / "assets" / rel)
    for c in cands:
        if c.is_file():
            return c
    return None


def app_icon() -> QIcon:
    """程序图标：无黑边圆角虎鲸+ESP 水分子矢量徽标（自动读取 assets/orca_view.ico/.png）。"""
    for fname in ("orca_view.ico", "orca_view.png"):
        asset = _find_brand_asset(fname)
        if asset is not None:
            ico = QIcon(str(asset))
            if not ico.isNull():
                return ico
    pm = QPixmap(256, 256)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(0, 0, 256, 256)
    grad.setColorAt(0.0, QColor("#3B82F6"))
    grad.setColorAt(1.0, QColor("#1D4ED8"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(QRect(8, 8, 240, 240), 54, 54)
    p.setPen(QColor("#FFFFFF"))
    f = QFont("Segoe UI", 86)
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRect(8, 4, 240, 240), Qt.AlignmentFlag.AlignCenter, "OV")
    p.end()
    return QIcon(pm)


def hero_icon(size: int = 72) -> QPixmap:
    """空态与顶栏品牌图标：优先使用高清透明圆角 PNG 徽标（2x HiDPI）。"""
    for fname in ("orca_view.png", "orca_view.ico"):
        asset = _find_brand_asset(fname)
        if asset is not None:
            raw = QPixmap(str(asset))
            if not raw.isNull():
                scaled = raw.scaled(
                    size * 2, size * 2,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                scaled.setDevicePixelRatio(2.0)
                return scaled
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(2.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#4F8DF5"))
    grad.setColorAt(1.0, QColor("#1D4ED8"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(0, 0, size, size)

    cx = cy = size / 2.0

    def ring(radius: float, phase_deg: float) -> QPolygonF:
        pts = []
        for k in range(6):
            a = math.radians(60 * k + phase_deg)
            pts.append(QPointF(cx + radius * math.cos(a),
                               cy + radius * math.sin(a)))
        return QPolygonF(pts)

    p.setPen(QPen(QColor("#FFFFFF"), max(1.5, size * 0.042),
                  Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolygon(ring(size * 0.34, 0.0))
    p.setPen(QPen(QColor(255, 255, 255, 195), max(1.0, size * 0.022)))
    p.drawPolygon(ring(size * 0.19, 30.0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(QPointF(cx, cy), size * 0.040, size * 0.040)
    p.end()
    return pm


_TOOLTIP_LEAF_QSS = (
    f"QToolTip {{ background-color: {T.TOOLTIP_BG}; color: {T.TOOLTIP_TEXT};"
    f" border: 1px solid {T.TOOLTIP_BORDER}; border-radius: 5px;"
    " padding: 3px 8px; margin: 0px; font-size: 9.5pt; font-weight: 500; }"
)


def _tooltip_palette(base_pal: QPalette | None = None) -> QPalette:
    pal = QPalette(base_pal) if base_pal is not None else QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(T.TOOLTIP_BG))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(T.TOOLTIP_TEXT))
    pal.setColor(QPalette.ColorRole.Base, QColor(T.TOOLTIP_BG))
    pal.setColor(QPalette.ColorRole.Text, QColor(T.TOOLTIP_TEXT))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(T.TOOLTIP_BG))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(T.TOOLTIP_TEXT))
    return pal


class _ToolTipStyleGuard(QObject):
    """拦截 Qt 6 QTipLabel::reuseTip() 清空样式表后的黑底级联并统一白底胶囊视觉。"""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._guarding = False

    def eventFilter(self, obj, ev) -> bool:
        if self._guarding:
            return False
        t = ev.type()
        if t in (QEvent.Type.Show, QEvent.Type.StyleChange, QEvent.Type.PolishRequest):
            try:
                if isinstance(obj, QWidget) and obj.metaObject().className() == "QTipLabel":
                    if obj.styleSheet() != _TOOLTIP_LEAF_QSS:
                        self._guarding = True
                        try:
                            if hasattr(obj, "setMargin"):
                                obj.setMargin(0)
                            obj.setPalette(_tooltip_palette(obj.palette()))
                            obj.setStyleSheet(_TOOLTIP_LEAF_QSS)
                            obj.adjustSize()
                        finally:
                            self._guarding = False
            except Exception:  # noqa: BLE001
                self._guarding = False
        return False


class _OrcaProxyStyle(QProxyStyle):
    """基于 Fusion 的轻量样式代理：缩短悬停提示唤醒延迟并消除 QTipLabel 双重内边距膨胀。"""

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return 240
        if hint == QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
            return 1200
        return super().styleHint(hint, option, widget, returnData)

    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QStyle.PixelMetric.PM_ToolTipLabelFrameWidth:
            return 0
        return super().pixelMetric(metric, option, widget)

    def polish(self, arg):
        super().polish(arg)
        # Qt6 Fusion + QSS 会叠加 QLabel::margin() 与 contentsMargins，导致悬浮提示框过大；
        # 归零 QTipLabel 内建 margin，使尺寸严格贴合 QSS 的 3px/8px 内边距。
        try:
            if isinstance(arg, QWidget) and arg.metaObject().className() == "QTipLabel":
                if hasattr(arg, "setMargin"):
                    arg.setMargin(0)
        except Exception:  # noqa: BLE001
            pass


def apply_font_size(app: QApplication | None, body_pt: float) -> float:
    """即时调整全局界面字号并刷新全应用默认字体与样式表。"""
    val = T.apply_ui_font_size(body_pt)
    if app is None:
        return val
    app.setFont(ui_font())
    try:
        assets = _ensure_qss_assets()
    except Exception:  # noqa: BLE001
        assets = None
    global QSS
    QSS = _build_qss(assets)
    app.setStyleSheet(QSS)
    return val


def register_bundled_fonts() -> list[str]:
    """注册随包分发的字体（Noto Sans CJK 子集与 DejaVu Sans Mono）。

    关键修正：当 Linux 系统已安装完整 `Noto Sans CJK SC`（含 Regular/Bold 全字集）时，
    不得再用随包 Regular-only 子集覆盖同名字族，避免新字/生僻字与粗体退化为缺字方块；
    仅在系统缺失该字体时才加载随包子集兜底。
    """
    loaded: list[str] = []
    try:
        existing = set(QFontDatabase.families())
    except Exception:  # noqa: BLE001
        existing = set()

    has_sys_cjk = "Noto Sans CJK SC" in existing
    candidates: list[tuple[str, bool]] = [
        ("orcaview-cjk-regular.otf", not has_sys_cjk),
        ("orcaview-cjk-regular.ttf", not has_sys_cjk),
        ("DejaVuSansMono.ttf", "DejaVu Sans Mono" not in existing),
    ]
    for fname, should_load in candidates:
        if not should_load:
            continue
        asset = _find_brand_asset(fname, subdir="fonts")
        if asset is None:
            continue
        try:
            font_id = QFontDatabase.addApplicationFont(str(asset))
            if font_id >= 0:
                fams = QFontDatabase.applicationFontFamilies(font_id)
                loaded.extend(fams)
                if fname.startswith("orcaview-cjk"):
                    has_sys_cjk = True
        except Exception:  # noqa: BLE001
            continue
    return loaded


def _qt_translation_dirs() -> list[Path]:
    dirs: list[Path] = []
    try:
        p = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if p and os.path.isdir(p):
            dirs.append(Path(p))
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cand = Path(meipass) / "PySide6" / "Qt" / "translations"
            if cand.is_dir() and cand not in dirs:
                dirs.append(cand)
    return dirs


def sync_qt_locale(app: QApplication | None, lang: str | None = None) -> None:
    """按当前界面语言同步 Qt 默认区域与内置翻译（qtbase_zh_CN.qm）。

    Linux/WSL 默认常为 LANG=C.UTF-8；若不显式加载 qtbase_zh_CN.qm，
    文件选择框、消息框按钮（OK/Cancel）与输入框右键菜单都会显示为英文。
    """
    from core import i18n
    target = (lang or i18n.get_language() or "zh_CN").strip()
    is_zh = target.lower().startswith("zh")
    try:
        QLocale.setDefault(QLocale("zh_CN" if is_zh else "en_US"))
    except Exception:  # noqa: BLE001
        pass
    if app is None:
        return
    prev = getattr(app, "_ov_qt_translators", None) or []
    for tr_obj in prev:
        try:
            app.removeTranslator(tr_obj)
        except Exception:  # noqa: BLE001
            pass
    installed: list[QTranslator] = []
    if is_zh:
        tdirs = _qt_translation_dirs()
        for qm_name in ("qtbase_zh_CN", "qt_zh_CN"):
            for d in tdirs:
                tr_obj = QTranslator(app)
                if tr_obj.load(qm_name, str(d)):
                    app.installTranslator(tr_obj)
                    installed.append(tr_obj)
                    break
    app._ov_qt_translators = installed  # type: ignore[attr-defined]


def apply(app: QApplication) -> None:
    """在 QApplication 建好后调用一次：统一皮肤、浅色调色板、字体、QSS 与图标。"""
    register_bundled_fonts()
    sync_qt_locale(app)
    if not hasattr(app, "_ov_locale_listener"):
        from core import i18n
        cb = lambda: sync_qt_locale(app)  # noqa: E731
        i18n.register_listener(cb)
        app._ov_locale_listener = cb  # type: ignore[attr-defined]
    T.apply_ui_font_size(float(settings.get("ui_font_size", T.FONT_BODY_DEFAULT) or T.FONT_BODY_DEFAULT))
    app.setStyle(_OrcaProxyStyle("Fusion"))
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    except Exception:  # noqa: BLE001
        pass
    app.setFont(ui_font())
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(T.SURFACE))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(T.TEXT))
    pal.setColor(QPalette.ColorRole.Base, QColor(T.SURFACE))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(T.SURFACE_SUNKEN))
    pal.setColor(QPalette.ColorRole.Text, QColor(T.TEXT))
    pal.setColor(QPalette.ColorRole.Button, QColor(T.SURFACE))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(T.TEXT))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(T.ACCENT_SOFT))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(T.ACCENT))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(T.TEXT_3))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(T.TOOLTIP_BG))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(T.TOOLTIP_TEXT))
    app.setPalette(pal)
    try:
        QToolTip.setPalette(_tooltip_palette(pal))
    except Exception:  # noqa: BLE001
        pass
    if not hasattr(app, "_ov_tooltip_guard"):
        guard = _ToolTipStyleGuard(app)
        app.installEventFilter(guard)
        app._ov_tooltip_guard = guard
    try:
        assets = _ensure_qss_assets()
    except Exception:  # noqa: BLE001
        assets = None
    global QSS
    QSS = _build_qss(assets)
    app.setStyleSheet(QSS)
    app.setWindowIcon(app_icon())
