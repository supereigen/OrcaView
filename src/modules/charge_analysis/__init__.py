# -*- coding: utf-8 -*-
"""modules.charge_analysis —— 电荷显示模块（GaussView 6 对标版）。

支持 NBO / Hirshfeld / Mulliken / Löwdin / MBIS 全方案展示（保留未计算方案并给出 ORCA 开启指引）、
内嵌实时渐变色标条与对称/固定/自定义色标范围、3D 原子数值直接标注（Show Numbers）、
实时按电荷或自旋密度着色 3D 原子、以及偶极矩矢量（显示/缩放/原点）联动。

完全独立，不 import 其他功能模块；导出经由 file_output 调度。
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
    QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QMenu, QPushButton,
    QSlider, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import file_output
from core import settings, ui_tokens as T
from core.i18n import _source_text, attach_retranslator, tr
from core.table_colors import (
    CHARGE_COLORMAP_PRESETS,
    CHARGE_INVERT_KEY,
    CHARGE_PRESET_KEY,
    DEFAULT_CHARGE_PRESET,
    diverging_colors,
    get_charge_anchors_255,
    get_charge_polarity_summary,
    get_charge_preset_key,
    is_charge_inverted,
)

__version__ = "0.3.0"

MODULE_INFO = {
    "id": "charge_analysis",
    "name": "电荷显示",
    "category": "analysis",
    "version": __version__,
    "right_panel_priority": 50,
}

CHARGE_SCHEMES: tuple[tuple[str, str], ...] = (
    ("nbo", "NBO"),
    ("chelpg","CHELPG"),
    ("esp_fit","ESP fit"),
    ("cm5","CM5"),
    ("hirshfeld", "Hirshfeld"),
    ("mulliken", "Mulliken"),
    ("loewdin", "Löwdin"),
    ("mbis", "MBIS"),
)

AU_TO_DEBYE = 2.541746473


class _NumericTableItem(QTableWidgetItem):
    """按数值排序的表格项（避免序号与电荷按字符串字典序错排）。"""

    def __init__(self, text: str, sort_val: float):
        super().__init__(text)
        self._sort_val = float(sort_val)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, _NumericTableItem):
            return self._sort_val < other._sort_val
        return super().__lt__(other)


def _make_preset_swatch_icon(preset_key: str, inverted: bool, width: int = 38, height: int = 12) -> QIcon:
    """绘制与色标预设严格一致的横向渐变预览图标。"""
    pix = QPixmap(width, height)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    rect = QRectF(0.5, 0.5, width - 1.0, height - 1.0)
    grad = QLinearGradient(rect.left(), 0.0, rect.right(), 0.0)
    anchors = get_charge_anchors_255(preset=preset_key, inverted=inverted)
    denom = max(1, len(anchors) - 1)
    for i, rgb in enumerate(anchors):
        grad.setColorAt(i / denom, QColor(rgb[0], rgb[1], rgb[2]))
    p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
    p.setBrush(grad)
    p.drawRoundedRect(rect, 3.0, 3.0)
    p.end()
    return QIcon(pix)


class _ChargeColorBar(QWidget):
    """内嵌式实时渐变色标条（与 3D 视口 LUT 及列表单元格着色严格对齐，支持双击编辑样式与翻转极性）。"""

    editRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._vmin = -1.0
        self._vmax = 1.0
        self._unit = "e"
        self._enabled_bar = True
        self._preset: str | None = None
        self._inverted: bool | None = None
        self.setFixedHeight(36)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("双击编辑色标样式、翻转正负颜色与范围"))

    def set_style_override(self, preset: str | None = None, inverted: bool | None = None) -> None:
        self._preset = preset
        self._inverted = inverted
        self.update()

    def set_range(self, vmin: float, vmax: float, *, unit: str = "e", enabled: bool = True) -> None:
        self._vmin = float(vmin)
        self._vmax = float(vmax) if vmax > vmin else float(vmin) + 1e-4
        self._unit = str(unit)
        self._enabled_bar = bool(enabled)
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.editRequested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        self.editRequested.emit(event.globalPos())
        event.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        bar_rect = QRectF(2.0, 2.0, max(20.0, w - 4.0), 13.0)

        grad = QLinearGradient(bar_rect.left(), 0.0, bar_rect.right(), 0.0)
        if self._enabled_bar:
            anchors = get_charge_anchors_255(preset=self._preset, inverted=self._inverted)
            denom = max(1, len(anchors) - 1)
            for i, rgb in enumerate(anchors):
                grad.setColorAt(i / denom, QColor(rgb[0], rgb[1], rgb[2]))
        else:
            grad.setColorAt(0.0, QColor(226, 232, 240))
            grad.setColorAt(1.0, QColor(226, 232, 240))

        p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
        p.setBrush(grad)
        p.drawRoundedRect(bar_rect, 4.0, 4.0)

        # 0 点刻度线（当范围跨越 0 时）
        span = self._vmax - self._vmin
        if self._enabled_bar and self._vmin < 0.0 < self._vmax and span > 1e-9:
            t0 = (0.0 - self._vmin) / span
            x0 = bar_rect.left() + t0 * bar_rect.width()
            p.setPen(QPen(QColor(T.TEXT_2), 1.2))
            p.drawLine(int(round(x0)), int(bar_rect.top()), int(round(x0)), int(bar_rect.bottom()) + 2)

        f = QFont()
        f.setPointSizeF(T.FONT_CAPTION)
        p.setFont(f)
        p.setPen(QColor(T.TEXT_2) if self._enabled_bar else QColor(T.TEXT_3))
        text_y = 17.0
        text_h = 16.0
        u = f" {self._unit}" if self._unit else ""
        p.drawText(QRectF(2.0, text_y, w * 0.36, text_h),
                   Qt.AlignLeft | Qt.AlignVCenter, f"{self._vmin:+.3f}")
        mid_txt = "0.000" if (self._vmin < 0.0 < self._vmax) else f"{0.5 * (self._vmin + self._vmax):+.3f}"
        p.drawText(QRectF(w * 0.30, text_y, w * 0.40, text_h),
                   Qt.AlignCenter, f"{mid_txt}{u}")
        p.drawText(QRectF(w * 0.64, text_y, w * 0.36 - 2.0, text_h),
                   Qt.AlignRight | Qt.AlignVCenter, f"{self._vmax:+.3f}")


def _atom_zero_index(scheme_key: str, row: dict, fallback: int) -> int:
    raw = row.get("index")
    if raw is None:
        return fallback
    idx = int(raw)
    if scheme_key == "nbo" and idx > 0 and not row.get("normalized"):
        return idx - 1
    return idx


def extract_charges(doc: dict) -> dict[str, list[dict]]:
    """从标准解析 JSON 中汇总全部可用电荷方案。"""
    raw = doc.get("charges") or {}
    out: dict[str, list[dict]] = {}
    nbo_charges = raw.get("nbo") or (doc.get("nbo") or {}).get("charges") or []
    if nbo_charges:
        base=min((row.get("index",0) for row in nbo_charges),default=0)
        if base in (0,1) and sorted(row.get("index",-1) for row in nbo_charges)==list(range(base,base+len(nbo_charges))):
            out["nbo"] = [dict(row,index=row["index"]-base,normalized=True) for row in nbo_charges]
    for key in ("hirshfeld", "mulliken", "loewdin", "mbis","chelpg","esp_fit","cm5"):
        rows = raw.get(key) or []
        if rows:
            out[key] = list(rows)
    return out


class ChargeAnalysisWidget(QWidget):
    """GaussView 6 对标版电荷分析面板。

    - 保留全部 5 种电荷方案（已计算优先展示，未计算方案明确标注并附 ORCA 关键词一键复制）；
    - 内嵌实时渐变色标条，支持对称范围 / 固定 ±1.0 / 自定义 [min, max] 范围；
    - 勾选「数值标签」将电荷/自旋数值以标签形式显示在 3D 原子旁；
    - 勾选「按数值着色 3D 原子」实时驱动 3D 着色与范围更新；
    - 集成偶极矩矢量开关、比例缩放与原点切换（几何中心 / 质心 / 核电荷中心）。
    """

    color_requested = Signal(str, list)                              # 兼容旧信号: (scheme_key, rows)
    color_range_requested = Signal(str, list, float)                 # 兼容旧信号: (scheme_key, rows, vmax)
    color_spec_requested = Signal(str, list, float, float, str)      # 新信号: (scheme, rows, vmin, vmax, field)
    clear_color_requested = Signal()
    labels_requested = Signal(object)                                # list[str] | None -> 3D 原子数值标注
    dipole_requested = Signal(object, float, str)                    # [x,y,z] | None, scale, origin_mode
    atom_selected = Signal(int)                                      # 0-based atom index -> 3D highlight
    style_changed = Signal()                                         # 色标预设或翻转状态变更
    calc_input_requested = Signal(str)                               # 一键跳转预置计算输入生成器 ("charge:<scheme>")

    def __init__(self, doc: dict | None = None, parent=None):
        super().__init__(parent)
        self._schemes: dict[str, list[dict]] = {}
        self._doc: dict = {}
        self._n_atoms: int = 0
        self._field: str = "charge"      # "charge" | "spin"
        self._syncing_range = False
        self._dipole_vec: list[float] | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(9, 9, 9, 9)
        lay.setSpacing(7)

        # 1. 电荷方案选择（保留全部 5 种方案，不悄悄删除未计算方案）
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self._lbl_scheme = QLabel(tr("方案"))
        self._lbl_scheme.setFixedWidth(48)
        self._lbl_scheme.setStyleSheet(f"font-size: 9pt; font-weight: 600; color: {T.TEXT_2};")
        bar.addWidget(self._lbl_scheme)
        self.combo = QComboBox()
        self.combo.setFixedHeight(26)
        self.combo.currentIndexChanged.connect(self._on_scheme_changed)
        bar.addWidget(self.combo, 1)
        lay.addLayout(bar)

        # 开壳层电荷/自旋密度切换条（闭壳层自动隐藏）
        self._field_bar = QWidget(self)
        fb_lay = QHBoxLayout(self._field_bar)
        fb_lay.setContentsMargins(0, 0, 0, 0)
        fb_lay.setSpacing(4)
        self._field_group = QButtonGroup(self)
        self.btn_field_charge = QPushButton(tr("电荷 q (e)"))
        self.btn_field_spin = QPushButton(tr("自旋布居"))
        for b, fk in ((self.btn_field_charge, "charge"), (self.btn_field_spin, "spin")):
            b.setCheckable(True)
            b.setFixedHeight(24)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT_2}; border: 1px solid {T.LINE_STRONG};"
                " border-radius: 5px; font-size: 8.5pt; padding: 0 8px; }"
                f"QPushButton:checked {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER};"
                f" border-color: {T.ACCENT}; font-weight: 600; }}"
            )
            b.clicked.connect(lambda _c=False, f=fk: self._set_field(f))
            self._field_group.addButton(b)
            fb_lay.addWidget(b, 1)
        self.btn_field_charge.setChecked(True)
        self._field_bar.hide()
        lay.addWidget(self._field_bar)

        # 2. 实时 3D 展示与色标范围卡片
        ctrl_card = QFrame(self)
        ctrl_card.setObjectName("chargeCtrlCard")
        ctrl_card.setStyleSheet(
            f"QFrame#chargeCtrlCard {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        cv = QVBoxLayout(ctrl_card)
        cv.setContentsMargins(9, 8, 9, 8)
        cv.setSpacing(6)

        # 2a. 3D 开关行：Show Numbers + Color Atoms + 叠加显示
        chk_row = QHBoxLayout()
        chk_row.setContentsMargins(0, 0, 0, 0)
        chk_row.setSpacing(6)
        self.chk_show_numbers = QCheckBox(tr("数值标签"))
        self.chk_show_numbers.setToolTip(tr("在原子旁显示电荷或自旋布居"))
        self.chk_show_numbers.setStyleSheet(f"font-size: 11px; color: {T.TEXT}; font-weight: 500;")
        self.chk_show_numbers.toggled.connect(self._on_show_numbers_toggled)
        chk_row.addWidget(self.chk_show_numbers)

        self.chk_color_atoms = QCheckBox(tr("按值着色"))
        self.chk_color_atoms.setToolTip(tr("按下方色标范围将电荷/自旋数值实时映射到 3D 原子与相连化学键颜色"))
        self.chk_color_atoms.setStyleSheet(f"font-size: 11px; color: {T.TEXT}; font-weight: 500;")
        self.chk_color_atoms.toggled.connect(self._on_color_atoms_toggled)
        chk_row.addWidget(self.chk_color_atoms)

        self.chk_pin = QCheckBox(tr("叠加显示"))
        self.chk_pin.setChecked(False)
        self.chk_pin.setToolTip(tr("切换分析页时保留电荷着色与数值标签"))
        self.chk_pin.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_MUTED};")
        chk_row.addWidget(self.chk_pin)
        chk_row.addStretch(1)
        cv.addLayout(chk_row)

        # 2b. 实时内嵌渐变色标条（默认蓝=负 / 白=中性 / 红=正，双击可编辑样式与翻转极性）
        self.colorbar = _ChargeColorBar(ctrl_card)
        self.colorbar.editRequested.connect(self.open_colorbar_menu)
        cv.addWidget(self.colorbar)

        # 2c. 范围数值输入行：[min] 至 [max] + 自动重置
        rng_row = QHBoxLayout()
        rng_row.setContentsMargins(0, 0, 0, 0)
        rng_row.setSpacing(4)
        self._lbl_range = QLabel(tr("范围"))
        self._lbl_range.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_MUTED};")
        self._lbl_range.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self._lbl_range.setMinimumHeight(30)
        rng_row.addWidget(self._lbl_range)

        self.spin_vmin = QDoubleSpinBox()
        self.spin_vmin.setRange(-10.0, 9.99)
        self.spin_vmin.setSingleStep(0.05)
        self.spin_vmin.setDecimals(3)
        self.spin_vmin.setValue(-1.0)
        self.spin_vmin.setMinimumHeight(30)
        self.spin_vmin.valueChanged.connect(self._on_vmin_changed)
        rng_row.addWidget(self.spin_vmin, 1)

        self._lbl_to = QLabel(tr("至"))
        self._lbl_to.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_MUTED};")
        self._lbl_to.setAlignment(Qt.AlignCenter)
        self._lbl_to.setMinimumHeight(30)
        rng_row.addWidget(self._lbl_to)

        self.spin_vmax = QDoubleSpinBox()
        self.spin_vmax.setRange(-9.99, 10.0)
        self.spin_vmax.setSingleStep(0.05)
        self.spin_vmax.setDecimals(3)
        self.spin_vmax.setValue(1.0)
        self.spin_vmax.setMinimumHeight(30)
        self.spin_vmax.valueChanged.connect(self._on_vmax_changed)
        rng_row.addWidget(self.spin_vmax, 1)

        self.btn_auto_range = QPushButton(tr("自动"))
        self.btn_auto_range.setToolTip(tr("按当前分子最大电荷幅值自动设置对称范围"))
        self.btn_auto_range.setFixedHeight(23)
        self.btn_auto_range.setCursor(Qt.PointingHandCursor)
        self.btn_auto_range.setStyleSheet(
            f"QPushButton {{ background: {T.SURFACE_ALT}; color: {T.TEXT_2}; border: 1px solid {T.LINE_STRONG};"
            " border-radius: 4px; padding: 0 7px; font-size: 8.5pt; }"
            f"QPushButton:hover {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER}; border-color: {T.ACCENT_RING}; }}"
        )
        self.btn_auto_range.clicked.connect(self._reset_auto_range)
        rng_row.addWidget(self.btn_auto_range)
        cv.addLayout(rng_row)

        # 2d. 对称范围 / 固定 ±1.0 e / 导出 CSV
        opt_row = QHBoxLayout()
        opt_row.setContentsMargins(0, 0, 0, 0)
        opt_row.setSpacing(8)
        self.chk_symmetric = QCheckBox(tr("对称范围"))
        self.chk_symmetric.setChecked(True)
        self.chk_symmetric.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_2};")
        self.chk_symmetric.toggled.connect(self._on_symmetric_toggled)
        opt_row.addWidget(self.chk_symmetric)

        self.chk_fixed = QCheckBox(tr("固定 ±1.0"))
        self.chk_fixed.setChecked(False)
        self.chk_fixed.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_2};")
        self.chk_fixed.toggled.connect(self._on_fixed_toggled)
        opt_row.addWidget(self.chk_fixed)

        opt_row.addStretch(1)
        self.btn_export = QPushButton(tr("导出 CSV"))
        self.btn_export.setFixedHeight(22)
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setStyleSheet(
            f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT_2}; border: 1px solid {T.LINE_STRONG};"
            " border-radius: 4px; padding: 0 8px; font-size: 8.5pt; }"
            f"QPushButton:hover {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER}; border-color: {T.ACCENT_RING}; }}"
        )
        self.btn_export.clicked.connect(self._export)
        opt_row.addWidget(self.btn_export)
        cv.addLayout(opt_row)
        lay.addWidget(ctrl_card)

        # 3. 偶极矩矢量控制卡（有偶极矩数据时自动显示）
        self.dipole_card = QFrame(self)
        self.dipole_card.setObjectName("dipoleCard")
        self.dipole_card.setStyleSheet(
            f"QFrame#dipoleCard {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        dv = QVBoxLayout(self.dipole_card)
        dv.setContentsMargins(9, 7, 9, 7)
        dv.setSpacing(5)

        dtop = QHBoxLayout()
        dtop.setContentsMargins(0, 0, 0, 0)
        dtop.setSpacing(6)
        self.chk_dipole = QCheckBox(tr("显示偶极矩箭头"))
        self.chk_dipole.setStyleSheet(f"font-size: 11px; color: {T.TEXT}; font-weight: 500;")
        self.chk_dipole.toggled.connect(self._emit_dipole)
        dtop.addWidget(self.chk_dipole)
        dtop.addStretch(1)
        self.lbl_dipole_val = QLabel("")
        self.lbl_dipole_val.setStyleSheet(f"font-size: 8.5pt; color: {T.ACCENT_HOVER}; font-weight: 600;")
        dtop.addWidget(self.lbl_dipole_val)
        dv.addLayout(dtop)

        dsub = QHBoxLayout()
        dsub.setContentsMargins(0, 0, 0, 0)
        dsub.setSpacing(5)
        self._lbl_dipole_scale = QLabel(tr("比例"))
        self._lbl_dipole_scale.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_MUTED};")
        dsub.addWidget(self._lbl_dipole_scale)
        self.slider_dipole_scale = QSlider(Qt.Horizontal)
        self.slider_dipole_scale.setRange(40, 250)
        self.slider_dipole_scale.setValue(100)
        self.slider_dipole_scale.valueChanged.connect(self._emit_dipole)
        dsub.addWidget(self.slider_dipole_scale, 1)

        self.combo_dipole_origin = QComboBox()
        self.combo_dipole_origin.setFixedHeight(26)
        self.combo_dipole_origin.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._dipole_origin_items = (("几何中心", "geometry"), ("质心", "mass"), ("核电荷中心", "nuclear"))
        for olbl, okey in self._dipole_origin_items:
            self.combo_dipole_origin.addItem(tr(olbl), okey)
        self.combo_dipole_origin.currentIndexChanged.connect(self._emit_dipole)
        dsub.addWidget(self.combo_dipole_origin)
        dv.addLayout(dsub)
        self.dipole_card.hide()
        lay.addWidget(self.dipole_card)

        # 4. 未计算方案一键生成输入卡片（直接跳转预选对应电荷方案的输入文件生成页）
        self.missing_card = QFrame(self)
        self.missing_card.setObjectName("chargeMissingCard")
        self.missing_card.setStyleSheet(
            f"QFrame#chargeMissingCard {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        mv = QHBoxLayout(self.missing_card)
        mv.setContentsMargins(10, 8, 10, 8)
        mv.setSpacing(8)
        self.lbl_missing = QLabel("")
        self.lbl_missing.setWordWrap(True)
        self.lbl_missing.setStyleSheet(f"color: {T.TEXT_2}; font-size: 8.6pt; background: transparent; border: none;")
        mv.addWidget(self.lbl_missing, 1)
        self.btn_calc_input = QPushButton(tr("生成输入文件计算…"))
        self.btn_calc_input.setFixedHeight(26)
        self.btn_calc_input.setCursor(Qt.PointingHandCursor)
        self.btn_calc_input.setStyleSheet(
            f"QPushButton {{ background: {T.ACCENT}; color: {T.SURFACE}; border: 1px solid {T.ACCENT};"
            " border-radius: 5px; padding: 0 10px; font-size: 8.5pt; font-weight: 600; }"
            f"QPushButton:hover {{ background: {T.ACCENT_HOVER}; border-color: {T.ACCENT_HOVER}; }}"
        )
        self.btn_calc_input.clicked.connect(self._request_missing_calc_input)
        self.btn_copy_kw = self.btn_calc_input
        mv.addWidget(self.btn_calc_input)
        self.missing_card.hide()
        lay.addWidget(self.missing_card)

        # 5. 简洁汇总行 + 原子数值表
        self.lbl_summary = QLabel(tr("暂无电荷数据"))
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet(
            f"color: {T.TEXT_2}; font-size: 8.6pt; background: {T.SURFACE_ALT}; "
            f"border: 1px solid {T.LINE}; border-radius: 6px; padding: 4px 8px;"
        )
        lay.addWidget(self.lbl_summary)

        from display.value_table import ValueTable
        self.table = ValueTable(4)
        from display.ui_kit import ValueColorDelegate
        self.table.setItemDelegate(ValueColorDelegate(self.table))
        self.table.setHorizontalHeaderLabels([tr("原子"), tr("元素"), tr("电荷 (e)"), tr("自旋布居")])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.cellClicked.connect(self._on_row_clicked)
        lay.addWidget(self.table, 1)

        attach_retranslator(self)
        if doc:
            self.set_document(doc)

    def on_language_changed(self) -> None:
        self._lbl_scheme.setText(tr("方案"))
        self.colorbar.setToolTip(tr("双击编辑色标样式、翻转正负颜色与范围"))
        self.btn_field_charge.setText(tr("电荷 q (e)"))
        self.btn_field_spin.setText(tr("自旋布居"))
        self.chk_show_numbers.setText(tr("数值标签"))
        self.chk_show_numbers.setToolTip(tr("在原子旁显示电荷或自旋布居"))
        self.chk_color_atoms.setText(tr("按值着色"))
        self.chk_color_atoms.setToolTip(tr("按下方色标范围将电荷/自旋数值实时映射到 3D 原子与相连化学键颜色"))
        self.chk_pin.setText(tr("叠加显示"))
        self.chk_pin.setToolTip(tr("切换分析页时保留电荷着色与数值标签"))
        self._lbl_range.setText(tr("范围"))
        self._lbl_to.setText(tr("至"))
        self.btn_auto_range.setText(tr("自动"))
        self.btn_auto_range.setToolTip(tr("按当前分子最大电荷幅值自动设置对称范围"))
        self.chk_symmetric.setText(tr("对称范围"))
        self.chk_fixed.setText(tr("固定 ±1.0"))
        self.btn_export.setText(tr("导出 CSV"))
        self.chk_dipole.setText(tr("显示偶极矩箭头"))
        self._lbl_dipole_scale.setText(tr("比例"))
        for i, (olbl, _okey) in enumerate(self._dipole_origin_items):
            if i < self.combo_dipole_origin.count():
                self.combo_dipole_origin.setItemText(i, tr(olbl))
        self.btn_calc_input.setText(tr("生成输入文件计算…"))
        self.table.setHorizontalHeaderLabels([tr("原子"), tr("元素"), tr("电荷 (e)"), tr("自旋布居")])
        cur_key = self._current_key()
        self.combo.blockSignals(True)
        label_map = dict(CHARGE_SCHEMES)
        for i in range(self.combo.count()):
            k = str(self.combo.itemData(i) or "")
            base = tr(label_map.get(k, k))
            self.combo.setItemText(i, base if k in self._schemes else f"{base}{tr('（未计算）')}")
        if cur_key:
            idx = self.combo.findData(cur_key)
            if idx >= 0:
                self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)
        if self._doc:
            dip = self._doc.get("dipole") or {}
            if all(dip.get(ax) is not None for ax in ("x", "y", "z")):
                vx, vy, vz = float(dip["x"]), float(dip["y"]), float(dip["z"])
                dx, dy, dz = vx * AU_TO_DEBYE, vy * AU_TO_DEBYE, vz * AU_TO_DEBYE
                self.lbl_dipole_val.setToolTip(
                    tr("偶极矩分量（Debye）：X = {dx:+.4f}, Y = {dy:+.4f}, Z = {dz:+.4f}", dx=dx, dy=dy, dz=dz)
                )
            key, rows = self._current_rows()
            if not rows:
                base_lbl = tr(dict(CHARGE_SCHEMES).get(key or "", key or ""))
                self.lbl_missing.setText(tr("当前文件未计算 {scheme}", scheme=base_lbl))
            self._refresh_table()
        else:
            self.lbl_summary.setText(tr("暂无电荷数据"))

    # ------------------------------------------------------------ 数据装填

    def set_document(self, doc: dict):
        self._doc = dict(doc or {})
        self._schemes = extract_charges(self._doc)
        geom = self._doc.get("geometry") or []
        self._n_atoms = len(geom)
        if not self._n_atoms:
            for rows in self._schemes.values():
                self._n_atoms = max(self._n_atoms, len(rows))

        # 保留全部 5 种方案：已计算方案排在前面并自动默认选中，未计算方案明确标示（不删除）
        self.combo.blockSignals(True)
        self.combo.clear()
        computed = [(k, lbl) for k, lbl in CHARGE_SCHEMES if k in self._schemes]
        uncomputed = [(k, lbl) for k, lbl in CHARGE_SCHEMES if k not in self._schemes and k not in ("chelpg","cm5","esp_fit")]
        for key, label in computed:
            self.combo.addItem(tr(label), key)
        for key, label in uncomputed:
            self.combo.addItem(f"{tr(label)}{tr('（未计算）')}", key)
        self.combo.setCurrentIndex(0)
        self.combo.blockSignals(False)

        # 偶极矩信息
        dip = self._doc.get("dipole") or {}
        if all(dip.get(ax) is not None for ax in ("x", "y", "z")):
            vx, vy, vz = float(dip["x"]), float(dip["y"]), float(dip["z"])
            self._dipole_vec = [vx, vy, vz]
            dx, dy, dz = vx * AU_TO_DEBYE, vy * AU_TO_DEBYE, vz * AU_TO_DEBYE
            mag_d = float(dip.get("magnitude_debye") or math.sqrt(dx * dx + dy * dy + dz * dz))
            self.lbl_dipole_val.setText(f"|μ| = {mag_d:.4f} D")
            self.lbl_dipole_val.setToolTip(
                tr("偶极矩分量（Debye）：X = {dx:+.4f}, Y = {dy:+.4f}, Z = {dz:+.4f}", dx=dx, dy=dy, dz=dz)
            )
            self.dipole_card.show()
        else:
            self._dipole_vec = None
            self.dipole_card.hide()

        self._on_scheme_changed()

    def _current_key(self) -> str | None:
        key = self.combo.currentData()
        return str(key) if key else None

    def _current_rows(self) -> tuple[str | None, list[dict]]:
        key = self._current_key()
        if not key or key not in self._schemes:
            return key, []
        return key, self._schemes[key]

    def _scheme_has_spin(self, rows: list[dict]) -> bool:
        return any(
            r.get("spin") is not None and abs(float(r.get("spin") or 0.0)) > 1e-6
            for r in rows
        )

    def _active_values(self, rows: list[dict]) -> list[float]:
        fld = "spin" if (self._field == "spin" and self._scheme_has_spin(rows)) else "charge"
        return [float(r.get(fld) or 0.0) for r in rows]

    def _on_scheme_changed(self):
        key, rows = self._current_rows()
        has_data = bool(rows)
        has_spin = self._scheme_has_spin(rows) if has_data else False
        if not has_spin:
            self._field = "charge"
            self.btn_field_charge.setChecked(True)
        self._field_bar.setVisible(has_spin)

        self.chk_show_numbers.setEnabled(has_data)
        self.chk_color_atoms.setEnabled(has_data)
        self.btn_export.setEnabled(has_data)
        self.btn_auto_range.setEnabled(has_data)
        self.chk_symmetric.setEnabled(has_data)
        self.chk_fixed.setEnabled(has_data)
        self.spin_vmin.setEnabled(has_data and not self.chk_fixed.isChecked())
        self.spin_vmax.setEnabled(has_data and not self.chk_fixed.isChecked())

        if not has_data:
            if self.chk_show_numbers.isChecked():
                self.chk_show_numbers.blockSignals(True)
                self.chk_show_numbers.setChecked(False)
                self.chk_show_numbers.blockSignals(False)
                self.labels_requested.emit(None)
            if self.chk_color_atoms.isChecked():
                self.chk_color_atoms.blockSignals(True)
                self.chk_color_atoms.setChecked(False)
                self.chk_color_atoms.blockSignals(False)
                self.clear_color_requested.emit()
            base_lbl = tr(dict(CHARGE_SCHEMES).get(key or "", key or ""))
            self.lbl_missing.setText(tr("当前文件未计算 {scheme}", scheme=base_lbl))
            self.btn_calc_input.setProperty("_scheme_key", key or "nbo")
            self.btn_calc_input.setText(tr("生成输入文件计算…"))
            self.missing_card.show()
            self.colorbar.set_range(-1.0, 1.0, unit="e", enabled=False)
        else:
            self.missing_card.hide()
            if not self.chk_fixed.isChecked():
                self._apply_auto_range_from_rows(rows)
            else:
                self._set_range_ui(-1.0, 1.0)

        self._refresh_table()
        if has_data:
            if self.chk_show_numbers.isChecked():
                self._emit_labels()
            if self.chk_color_atoms.isChecked():
                self._emit_color()

    def _set_field(self, field: str):
        self._field = "spin" if field == "spin" else "charge"
        self.btn_field_charge.setChecked(self._field == "charge")
        self.btn_field_spin.setChecked(self._field == "spin")
        _key, rows = self._current_rows()
        if rows:
            if not self.chk_fixed.isChecked():
                self._apply_auto_range_from_rows(rows)
            else:
                self._update_colorbar()
            if self.chk_show_numbers.isChecked():
                self._emit_labels()
            if self.chk_color_atoms.isChecked():
                self._emit_color()

    # ------------------------------------------------------------ 色标范围控制

    def _apply_auto_range_from_rows(self, rows: list[dict]):
        vals = self._active_values(rows)
        vmax = max((abs(v) for v in vals), default=0.0)
        vmax = round(max(vmax, 0.05), 3)
        self._set_range_ui(-vmax, vmax)

    def _set_range_ui(self, vmin: float, vmax: float):
        self._syncing_range = True
        try:
            self.spin_vmin.setValue(float(vmin))
            self.spin_vmax.setValue(float(vmax))
        finally:
            self._syncing_range = False
        self._update_colorbar()

    def _update_colorbar(self):
        unit = "e" if self._field == "charge" else ""
        _k, rows = self._current_rows()
        self.colorbar.set_range(
            self.spin_vmin.value(), self.spin_vmax.value(),
            unit=unit, enabled=bool(rows),
        )

    def _reset_auto_range(self):
        if self.chk_fixed.isChecked():
            self.chk_fixed.setChecked(False)
        _k, rows = self._current_rows()
        if rows:
            self._apply_auto_range_from_rows(rows)
            if self.chk_color_atoms.isChecked():
                self._emit_color()

    def _on_vmin_changed(self, val: float):
        if self._syncing_range:
            return
        self._syncing_range = True
        try:
            if self.chk_symmetric.isChecked():
                hi = max(0.01, abs(float(val)))
                self.spin_vmin.setValue(-hi)
                self.spin_vmax.setValue(hi)
            elif val >= self.spin_vmax.value():
                self.spin_vmax.setValue(val + 0.05)
        finally:
            self._syncing_range = False
        self._update_colorbar()
        if self.chk_color_atoms.isChecked():
            self._emit_color()

    def _on_vmax_changed(self, val: float):
        if self._syncing_range:
            return
        self._syncing_range = True
        try:
            if self.chk_symmetric.isChecked():
                hi = max(0.01, abs(float(val)))
                self.spin_vmax.setValue(hi)
                self.spin_vmin.setValue(-hi)
            elif val <= self.spin_vmin.value():
                self.spin_vmin.setValue(val - 0.05)
        finally:
            self._syncing_range = False
        self._update_colorbar()
        if self.chk_color_atoms.isChecked():
            self._emit_color()

    def _on_symmetric_toggled(self, checked: bool):
        if checked and not self.chk_fixed.isChecked():
            hi = max(abs(self.spin_vmin.value()), abs(self.spin_vmax.value()), 0.05)
            self._set_range_ui(-hi, hi)
            if self.chk_color_atoms.isChecked():
                self._emit_color()

    def _on_fixed_toggled(self, checked: bool):
        _k, rows = self._current_rows()
        has_data = bool(rows)
        self.spin_vmin.setEnabled(has_data and not checked)
        self.spin_vmax.setEnabled(has_data and not checked)
        if checked:
            self._set_range_ui(-1.0, 1.0)
        elif rows:
            self._apply_auto_range_from_rows(rows)
        if has_data and self.chk_color_atoms.isChecked():
            self._emit_color()

    # ------------------------------------------------------------ 表格与 3D 联动

    def _refresh_table(self):
        key, rows = self._current_rows()
        from core.table_colors import is_enabled
        if not rows or not key:
            self.lbl_summary.setText(tr("当前方案无计算数据，可切换其他已计算方案或复制上方 ORCA 关键词。"))
            self.table.setColumnHidden(3, True)
            self.table.replace_rows(0, None)
            return

        vals = [float(r.get("charge", 0.0)) for r in rows]
        q_vmax = max((abs(v) for v in vals), default=0.0)
        has_spin = self._scheme_has_spin(rows)
        s_vmax = max((abs(float(r["spin"])) for r in rows if r.get("spin") is not None), default=0.0)
        self.table.setColumnHidden(3, not has_spin)
        self.lbl_summary.setText(
            tr(
                "{n} 原子 · 总电荷 {qsum:+.4f} e · [{qmin:+.3f}, {qmax:+.3f}] e",
                n=len(rows), qsum=sum(vals), qmin=min(vals), qmax=max(vals),
            )
        )
        palette = dict(enabled=is_enabled(), preset=get_charge_preset_key(), inverted=is_charge_inverted())

        def values(i):
            r = rows[i]
            z_idx = _atom_zero_index(key, r, i)
            disp_idx = z_idx + 1
            q_val = float(r.get("charge", 0.0))
            spin = r.get("spin")
            it0 = _NumericTableItem(str(disp_idx), disp_idx)
            it0.setData(Qt.UserRole, z_idx)
            it1 = QTableWidgetItem(str(r.get("element", "")))
            it2 = _NumericTableItem(f"{q_val:+.4f}", q_val)
            it2.setToolTip(f"{q_val:+.6f} e")
            q_cols = diverging_colors(q_val, q_vmax, **palette)
            if q_cols is not None:
                it2.setBackground(QColor(*q_cols[0]))
                it2.setForeground(QColor(*q_cols[1]))
            if spin is not None:
                s_val = float(spin)
                it3 = _NumericTableItem(f"{s_val:+.4f}", s_val)
                s_cols = diverging_colors(s_val, s_vmax, **palette)
                if s_cols is not None:
                    it3.setBackground(QColor(*s_cols[0]))
                    it3.setForeground(QColor(*s_cols[1]))
            else:
                it3 = _NumericTableItem("—", 0.0)
            for item in (it0, it1, it2, it3):
                item.setTextAlignment(Qt.AlignCenter)
            return it0, it1, it2, it3

        def sort_value(i, column):
            row = rows[i]
            if column == 0:
                return _atom_zero_index(key, row, i)
            if column == 1:
                return str(row.get("element") or "")
            return float(row.get("charge" if column == 2 else "spin") or 0.)

        self.table.replace_rows(len(rows), values, sort_value)

    def refresh_table_colors(self) -> None:
        self.colorbar.update()
        self._refresh_table()

    # ------------------------------------------------------------ 色标样式编辑与翻转联动

    def colormap_preset(self) -> str:
        return get_charge_preset_key()

    def is_colormap_inverted(self) -> bool:
        return is_charge_inverted()

    def set_colormap_preset(self, preset_key: str) -> None:
        key = get_charge_preset_key(preset_key)
        settings.set(CHARGE_PRESET_KEY, key)
        self._apply_colormap_style_change()

    def set_colormap_inverted(self, inverted: bool) -> None:
        settings.set(CHARGE_INVERT_KEY, bool(inverted))
        self._apply_colormap_style_change()

    def toggle_colormap_inverted(self) -> None:
        self.set_colormap_inverted(not self.is_colormap_inverted())

    def reset_colormap_style(self) -> None:
        settings.set(CHARGE_PRESET_KEY, DEFAULT_CHARGE_PRESET)
        settings.set(CHARGE_INVERT_KEY, False)
        self._apply_colormap_style_change()

    def _apply_colormap_style_change(self) -> None:
        self.colorbar.update()
        self._refresh_table()
        if self.chk_color_atoms.isChecked():
            self._emit_color()
        self.style_changed.emit()

    def build_colorbar_menu(self, parent: QWidget | None = None) -> QMenu:
        menu = QMenu(parent or self)
        menu.setStyleSheet(
            f"QMenu {{ background: {T.SURFACE}; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG};"
            " border-radius: 8px; padding: 5px; }"
            f"QMenu::item {{ padding: 6px 20px 6px 10px; border-radius: 5px; }}"
            f"QMenu::item:selected {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER}; }}"
            f"QMenu::separator {{ height: 1px; background: {T.LINE}; margin: 4px 6px; }}"
        )
        cur_preset = self.colormap_preset()
        cur_inv = self.is_colormap_inverted()
        neg_lbl, pos_lbl = get_charge_polarity_summary(cur_preset, cur_inv)

        hdr_act = QAction(
            tr("当前极性：负值={neg} / 正值={pos}", neg=tr(neg_lbl), pos=tr(pos_lbl)),
            menu,
        )
        hdr_act.setEnabled(False)
        menu.addAction(hdr_act)
        menu.addSeparator()

        grp = QActionGroup(menu)
        grp.setExclusive(True)
        for pkey, meta in CHARGE_COLORMAP_PRESETS.items():
            raw_name = _source_text(str(meta["name"])) or str(meta["name"])
            act = QAction(
                _make_preset_swatch_icon(pkey, cur_inv),
                tr(raw_name),
                menu,
            )
            act.setCheckable(True)
            act.setChecked(pkey == cur_preset)
            act.triggered.connect(lambda _c=False, k=pkey: self.set_colormap_preset(k))
            grp.addAction(act)
            menu.addAction(act)

        menu.addSeparator()
        act_flip = QAction(tr("翻转正负颜色"), menu)
        act_flip.setCheckable(True)
        act_flip.setChecked(cur_inv)
        act_flip.triggered.connect(self.set_colormap_inverted)
        menu.addAction(act_flip)

        menu.addSeparator()
        _k, rows = self._current_rows()
        has_data = bool(rows)
        act_sym = QAction(tr("对称范围"), menu)
        act_sym.setCheckable(True)
        act_sym.setChecked(self.chk_symmetric.isChecked())
        act_sym.setEnabled(has_data)
        act_sym.triggered.connect(self.chk_symmetric.setChecked)
        menu.addAction(act_sym)

        act_fix = QAction(tr("固定 ±1.0"), menu)
        act_fix.setCheckable(True)
        act_fix.setChecked(self.chk_fixed.isChecked())
        act_fix.setEnabled(has_data)
        act_fix.triggered.connect(self.chk_fixed.setChecked)
        menu.addAction(act_fix)

        act_auto = QAction(tr("自动适配范围"), menu)
        act_auto.setEnabled(has_data)
        act_auto.triggered.connect(self._reset_auto_range)
        menu.addAction(act_auto)

        menu.addSeparator()
        act_dlg = QAction(tr("更多色标设置…"), menu)
        act_dlg.triggered.connect(self.open_colorbar_dialog)
        menu.addAction(act_dlg)

        act_reset = QAction(tr("恢复默认色标"), menu)
        act_reset.triggered.connect(self.reset_colormap_style)
        menu.addAction(act_reset)
        return menu

    def open_colorbar_menu(self, global_pos=None) -> None:
        menu = self.build_colorbar_menu(self)
        if isinstance(global_pos, QPoint):
            pos = global_pos
        else:
            pos = self.colorbar.mapToGlobal(QPoint(8, self.colorbar.height()))
        menu.exec(pos)

    def open_colorbar_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("电荷色标设置"))
        dlg.setMinimumWidth(330)
        dlg.setStyleSheet(f"QDialog {{ background: {T.SURFACE}; }}")
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        preview = _ChargeColorBar(dlg)
        preview.set_range(self.spin_vmin.value(), self.spin_vmax.value(), unit="e", enabled=True)
        lay.addWidget(preview)

        lbl_pol = QLabel(dlg)
        lbl_pol.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_2};")
        lay.addWidget(lbl_pol)

        row_style = QHBoxLayout()
        lbl_st = QLabel(tr("配色风格"), dlg)
        lbl_st.setStyleSheet(f"color: {T.TEXT_2}; font-weight: 600;")
        row_style.addWidget(lbl_st)
        cb_style = QComboBox(dlg)
        cb_style.setFixedHeight(28)
        for pkey, meta in CHARGE_COLORMAP_PRESETS.items():
            raw_name = _source_text(str(meta["name"])) or str(meta["name"])
            cb_style.addItem(_make_preset_swatch_icon(pkey, self.is_colormap_inverted()), tr(raw_name), pkey)
        idx_cur = cb_style.findData(self.colormap_preset())
        if idx_cur >= 0:
            cb_style.setCurrentIndex(idx_cur)
        row_style.addWidget(cb_style, 1)
        lay.addLayout(row_style)

        chk_inv = QCheckBox(tr("翻转正负颜色"), dlg)
        chk_inv.setChecked(self.is_colormap_inverted())
        chk_inv.setStyleSheet(f"color: {T.TEXT}; font-weight: 500;")
        lay.addWidget(chk_inv)

        lbl_hint = QLabel(tr("表格列表背景色随色标风格同步更新"), dlg)
        lbl_hint.setStyleSheet(f"font-size: 8.5pt; color: {T.TEXT_MUTED};")
        lay.addWidget(lbl_hint)

        def _sync_live():
            pkey = str(cb_style.currentData() or DEFAULT_CHARGE_PRESET)
            inv = bool(chk_inv.isChecked())
            for i in range(cb_style.count()):
                k = str(cb_style.itemData(i) or DEFAULT_CHARGE_PRESET)
                cb_style.setItemIcon(i, _make_preset_swatch_icon(k, inv))
            neg_l, pos_l = get_charge_polarity_summary(pkey, inv)
            lbl_pol.setText(tr("当前极性：负值={neg} / 正值={pos}", neg=tr(neg_l), pos=tr(pos_l)))
            settings.set(CHARGE_PRESET_KEY, pkey)
            settings.set(CHARGE_INVERT_KEY, inv)
            preview.update()
            self._apply_colormap_style_change()

        _sync_live()
        cb_style.currentIndexChanged.connect(lambda _i: _sync_live())
        chk_inv.toggled.connect(lambda _c: _sync_live())

        btn_row = QHBoxLayout()
        btn_rst = QPushButton(tr("恢复默认"), dlg)
        btn_rst.setFixedHeight(28)
        btn_rst.clicked.connect(lambda: (
            cb_style.setCurrentIndex(max(0, cb_style.findData(DEFAULT_CHARGE_PRESET))),
            chk_inv.setChecked(False),
            _sync_live(),
        ))
        btn_row.addWidget(btn_rst)
        btn_row.addStretch(1)
        btn_ok = QPushButton(tr("关闭"), dlg)
        btn_ok.setFixedHeight(28)
        btn_ok.setStyleSheet(
            f"QPushButton {{ background: {T.ACCENT}; color: {T.SURFACE}; border: none;"
            " border-radius: 6px; padding: 0 16px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.ACCENT_HOVER}; }}"
        )
        btn_ok.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)
        dlg.exec()

    def _on_row_clicked(self, row: int, _col: int):
        item = self.table.item(row, 0)
        if item is None:
            return
        idx = item.data(Qt.UserRole)
        if isinstance(idx, int) and idx >= 0:
            self.atom_selected.emit(idx)

    def _on_show_numbers_toggled(self, checked: bool):
        if checked:
            self._emit_labels()
        else:
            self.labels_requested.emit(None)

    def is_pinned(self) -> bool:
        return bool(self.chk_pin.isChecked())

    def clear_3d_overlays(self) -> None:
        """切离电荷标签页时自动清理未勾选「叠加显示」的三维着色、数值标注与偶极矩箭头。"""
        if self.chk_show_numbers.isChecked():
            self.chk_show_numbers.blockSignals(True)
            self.chk_show_numbers.setChecked(False)
            self.chk_show_numbers.blockSignals(False)
            self.labels_requested.emit(None)
        if self.chk_color_atoms.isChecked():
            self.chk_color_atoms.blockSignals(True)
            self.chk_color_atoms.setChecked(False)
            self.chk_color_atoms.blockSignals(False)
            self.clear_color_requested.emit()
        if self.chk_dipole.isChecked():
            self.chk_dipole.blockSignals(True)
            self.chk_dipole.setChecked(False)
            self.chk_dipole.blockSignals(False)
            self.dipole_requested.emit(None, 1.0, "geometry")

    def _emit_labels(self):
        key, rows = self._current_rows()
        if not key or not rows:
            self.labels_requested.emit(None)
            return
        n = max(self._n_atoms, len(rows))
        labels = [""] * n
        fld = "spin" if (self._field == "spin" and self._scheme_has_spin(rows)) else "charge"
        fmt = "{:+.2f}" if n > 40 else "{:+.3f}"
        for i, r in enumerate(rows):
            z_idx = _atom_zero_index(key, r, i)
            if 0 <= z_idx < n:
                v = float(r.get(fld) or 0.0)
                labels[z_idx] = fmt.format(v)
        self.labels_requested.emit(labels)

    def _on_color_atoms_toggled(self, checked: bool):
        if checked:
            self._emit_color()
        else:
            self.clear_color_requested.emit()

    def _emit_color(self):
        key, rows = self._current_rows()
        if not key or not rows:
            return
        vmin = float(self.spin_vmin.value())
        vmax = float(self.spin_vmax.value())
        fld = "spin" if (self._field == "spin" and self._scheme_has_spin(rows)) else "charge"
        self.color_requested.emit(key, rows)
        self.color_range_requested.emit(key, rows, max(abs(vmin), abs(vmax)))
        self.color_spec_requested.emit(key, rows, vmin, vmax, fld)

    def _emit_dipole(self, *_args):
        if not self._dipole_vec or not self.chk_dipole.isChecked():
            self.dipole_requested.emit(None, 1.0, "geometry")
            return
        scale = float(self.slider_dipole_scale.value()) / 100.0
        origin = str(self.combo_dipole_origin.currentData() or "geometry")
        self.dipole_requested.emit(list(self._dipole_vec), scale, origin)

    def _request_missing_calc_input(self):
        key = str(self.btn_calc_input.property("_scheme_key") or self._current_key() or "nbo")
        self.calc_input_requested.emit(f"charge:{key}")

    def _export(self):
        key, rows = self._current_rows()
        if not key or not rows:
            return
        from display.save_guard import pick_output
        path, guard = pick_output(
            self, tr("导出原子电荷"), f"charges_{key}.csv", "CSV (*.csv);;TXT (*.txt)")
        if not path:
            return
        fmt = "txt" if path.lower().endswith(".txt") else "csv"
        result = file_output.export_table(
            path,
            ["AtomIndex(1-based)", "Element", "Charge(e)", "Spin"],
            [[_atom_zero_index(key, r, i) + 1, r.get("element", ""), r.get("charge", 0.0), r.get("spin", "")]
             for i, r in enumerate(rows)],
            fmt=fmt, overwrite=True, target=guard,
        )
        if not result.ok:
            from PySide6.QtWidgets import QMessageBox
            from core.i18n import tr as translate
            QMessageBox.warning(self, translate("导出失败"), result.message)


def build_widget(doc: dict | None = None, parent=None) -> ChargeAnalysisWidget:
    return ChargeAnalysisWidget(doc, parent=parent)
