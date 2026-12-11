# -*- coding: utf-8 -*-
"""vibration_viewer.panel —— 振动模式面板（Qt 6，模块自包含）。

交互（本轮重做，低活化能）：
- 模式表（带表头）：模式号（0 起，ORCA 惯例）/ 频率 / IR 强度 / 偏移；
- 选一个模式 → 拖滑杆/输入偏移量 → 该模式的位移被记住；
- 再选另一个模式继续设置，**偏移可以无限叠加**；
- 每个模式独立保留偏移量；「回到平衡」一键清零；
- 播放只作为可选预览，默认不自动播放，避免“一打开就动”。
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDoubleSpinBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QSlider, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import tr
from core.table_colors import intensity_colors
from display.ui_kit import PrimaryButton, SecondaryButton, make_font
from modules.vibration_viewer.model import Mode

TXT = T.TEXT
DIM = T.TEXT_MUTED
BORDER = T.LINE
BORDER_STRONG = T.LINE_STRONG
ACCENT = T.ACCENT
ACCENT_SOFT = T.ACCENT_SOFT
IMAG = T.DANGER
OFFSET = T.ORANGE_ACCENT

_HEADERS = ["模式", "频率\ncm⁻¹", "IR 强度\nkm/mol", "偏移\nÅ"]
_OFFSET_COL = 3
_NATURAL_WIDTHS = [52, 66, 66, 56]
_ROLE_IMAGINARY = int(Qt.UserRole) + 1


class _ModeDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        selected = bool(option.state & QStyle.State_Selected)
        if not selected:
            bg = index.data(Qt.BackgroundRole)
            color = bg.color() if isinstance(bg, QBrush) and bg.style() != Qt.NoBrush else (
                bg if isinstance(bg, QColor) else None
            )
            if color is not None and color.isValid() and color.alpha() > 0:
                painter.save()
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(option.rect.adjusted(3, 2, -3, -2), 4, 4)
                painter.restore()
        if not (index.data(_ROLE_IMAGINARY) and selected):
            super().paint(painter, option, index)
            return
        base = QStyleOptionViewItem(option)
        self.initStyleOption(base, index)
        text, base.text = base.text, ""
        base.widget.style().drawControl(QStyle.CE_ItemViewItem, base, painter, base.widget)
        painter.save()
        painter.setFont(base.font)
        painter.setPen(QColor(IMAG))
        painter.drawText(base.rect, Qt.AlignCenter, text)
        painter.restore()



class _SqueezeTable(QTableWidget):
    """列保持自然宽度：容器变窄时从右往左「吞掉」裁剪（只留最左列），变宽时按比例均分。

    满足老板要求——挤压到最小只剩「模式」列可读，拉宽时各列同步变宽（不只最后一列）。
    """

    def __init__(self, natural: list[int], parent=None):
        super().__init__(0, len(natural), parent)
        self._natural = list(natural)
        self._offset_visible = False
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumWidth(0)
        self.setMinimumSize(0, 0)

    def minimumSizeHint(self):
        # 允许 dock 挤到很窄：从右往左「吞掉」列，直到只剩最左一列
        return QSize(16, 36)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._redistribute()

    def set_offset_visible(self, visible):
        self._offset_visible = visible
        self._redistribute()

    def refresh_natural_widths(self, min_w: int = 40, max_w: int = 170):
        """按当前内容（含表头）重算最合适的自然列宽，带 padding 与上下限。"""
        self.resizeColumnsToContents()
        nat = []
        for i in range(self.columnCount()):
            w = self.columnWidth(i)
            nat.append(max(min_w, min(max_w, w + 16)))
        self._natural = nat
        self._redistribute()

    def _redistribute(self):
        width = self.viewport().width()
        available = len(self._natural) if self._offset_visible else _OFFSET_COL
        visible = 1
        width_used = self._natural[0]
        for requested in self._natural[1:available]:
            if width_used + requested > width:
                break
            width_used += requested
            visible += 1
        spare = max(0, width - width_used)
        for index, natural in enumerate(self._natural):
            self.setColumnHidden(index, index >= visible)
            if index < visible:
                self.setColumnWidth(index, natural + spare // visible)



class VibrationPanel(QWidget):
    """模式表（带表头）+ 位移箭头/频率缩放/光谱联动 + 每模式偏移量（可叠加）+ 播放/回到平衡/保存。"""

    stateChanged = Signal()
    saveRequested = Signal()
    jumpLastFrameRequested = Signal()
    vectorsVisibilityChanged = Signal(bool)
    currentModeChanged = Signal()
    spectrumRequested = Signal()
    arrowScaleChanged = Signal(float)
    scaleChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.modes: list[Mode] = []
        self.offsets: dict[int, float] = {}       # 用户手调固定叠加的偏移 {mode: Å}
        self._preview_mode: int | None = None     # 当前点击播放预览的单模式（不污染 offsets）
        self._preview_amp: float = 0.35
        self._freq_scale: float = 1.0
        self._max_ir: float = 0.0
        self._motion_available = True
        self._suspend = False
        self._thermo_ctx: dict | None = None
        self.thermo_dialog = None
        self._build_ui()
        from core.i18n import attach_retranslator
        attach_retranslator(self)

    # ------------------------------------------------------------ UI

    def _build_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(8)

        # 1. 置顶核心区：简正模式列表（打开即见频率与强度，点击即选）
        self.list = _SqueezeTable(_NATURAL_WIDTHS)
        self.list.setHorizontalHeaderLabels([tr(header) for header in _HEADERS])
        self.list.setItemDelegate(_ModeDelegate(self.list))
        self.list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.list.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setShowGrid(False)
        self.list.verticalHeader().setVisible(False)
        self.list.verticalHeader().setDefaultSectionSize(26)   # 正文单行
        hdr = self.list.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setStretchLastSection(False)
        hdr.setMinimumSectionSize(24)
        hdr.setSectionsClickable(False)
        hdr.setFixedHeight(34)   # 表头两行（数值 + 单位）放得下
        for i, nw in enumerate(_NATURAL_WIDTHS):
            self.list.setColumnWidth(i, nw)
        # 偏移列默认隐藏：只有拖动滑杆/改数值时才弹出这一列
        self.list.set_offset_visible(False)
        self.list.setStyleSheet(
            f"QTableWidget {{ border:1px solid {BORDER}; border-radius:{T.RADIUS_CONTROL}px;"
            f" background:{T.SURFACE}; font-size:12px; color:{TXT}; padding:0px; }}"
            f" QTableWidget::item {{ padding:3px 6px; border:none;"
            f" border-bottom:1px solid {T.BORDER_SUBTLE}; }}"
            f" QTableWidget::item:hover {{ background:{T.HOVER}; }}"
            f" QTableWidget::item:selected {{ background:{ACCENT_SOFT}; color:{TXT}; }}"
            f" QHeaderView::section {{ background:{T.SURFACE_ALT}; color:{DIM};"
            f" border:none; border-bottom:1px solid {BORDER};"
            f" padding:5px 6px; font-size:11px; font-weight:600; }}")
        _lf = QFont()
        _lf.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI"])
        _lf.setPointSize(9)
        self.list.setFont(_lf)
        self.list.currentCellChanged.connect(self._on_current_cell)
        self.list.cellClicked.connect(self._on_cell_clicked)
        v.addWidget(self.list, 1)

        # 2. 中部核心操作区：当前模式位移调节 + 动画播放 / 平衡 / 保存
        body_font = make_font(T.FONT_BODY)
        caption_font = make_font(T.FONT_CAPTION)
        lbl_style = f"color: {T.TEXT_2}; background: transparent; border: none;"
        chk_style = f"color: {TXT}; background: transparent;"

        self.controls = QWidget()
        control_layout = QVBoxLayout(self.controls)
        control_layout.setContentsMargins(0, 0, 0, 0)
        control_layout.setSpacing(6)
        v.addWidget(self.controls)

        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(0, 0, 0, 0)
        hint_row.setSpacing(6)
        self.hint = QLabel(tr("可以叠加"))
        self.hint.setFont(caption_font)
        self.hint.setStyleSheet(f"color: {DIM}; background: transparent;")
        self.hint.setWordWrap(True)
        hint_row.addWidget(self.hint, 1)
        self.lbl_info = QLabel("")
        self.lbl_info.setFont(caption_font)
        self.lbl_info.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_info.setStyleSheet(f"color: {DIM}; background: transparent;")
        hint_row.addWidget(self.lbl_info)
        control_layout.addLayout(hint_row)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        lab = QLabel(tr("偏移"))
        lab.setFont(body_font)
        lab.setStyleSheet(lbl_style)
        row.addWidget(lab)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(-200, 200)     # -2.00 … +2.00 Å
        self.slider.setValue(0)
        self.slider.valueChanged.connect(self._on_slider)
        row.addWidget(self.slider, 1)
        self.spin = QDoubleSpinBox()
        self.spin.setFont(body_font)
        self.spin.setRange(-2.0, 2.0)
        self.spin.setSingleStep(0.05)
        self.spin.setDecimals(2)
        self.spin.setValue(0.0)
        self.spin.setSuffix(" Å")
        self.spin.setFixedWidth(86)
        self.spin.setFixedHeight(T.CONTROL_H)
        self.spin.valueChanged.connect(self._on_spin)
        row.addWidget(self.spin)
        control_layout.addLayout(row)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.btn_play = SecondaryButton(tr("播放"))
        self.btn_play.setCheckable(True)
        self.btn_play.toggled.connect(self._on_play)
        btns.addWidget(self.btn_play, 1)

        self.btn_reset = SecondaryButton(tr("回到平衡"))
        self.btn_reset.clicked.connect(lambda: self.reset_offsets())
        btns.addWidget(self.btn_reset, 1)

        self.btn_save = PrimaryButton(tr("保存结构"))
        self.btn_save.clicked.connect(self.saveRequested.emit)
        btns.addWidget(self.btn_save, 1)
        control_layout.addLayout(btns)

        # 3. 底部参数与关联分析卡片（三维显示选项 + 频率校正与热力学/红外入口）
        self.params_card = QFrame(self)
        self.params_card.setObjectName("vibParamsCard")
        self.params_card.setStyleSheet(
            f"QFrame#vibParamsCard {{ background: {T.SURFACE_ALT};"
            f" border: 1px solid {BORDER}; border-radius: {T.RADIUS_TILE}px; }}"
        )
        pc = QVBoxLayout(self.params_card)
        pc.setContentsMargins(10, 9, 10, 9)
        pc.setSpacing(8)

        disp_row = QHBoxLayout()
        disp_row.setContentsMargins(0, 0, 0, 0)
        disp_row.setSpacing(10)
        self.chk_vectors = QCheckBox(tr("矢量箭头"))
        self.chk_vectors.setFont(body_font)
        self.chk_vectors.setChecked(True)
        self.chk_vectors.setToolTip(tr("在原子上显示当前简正模式的三维位移矢量箭头，随振动动画同步移动"))
        self.chk_vectors.setStyleSheet(chk_style)
        self.chk_vectors.toggled.connect(self._on_vectors_toggled)
        disp_row.addWidget(self.chk_vectors)

        self.chk_pin = QCheckBox(tr("叠加保留"))
        self.chk_pin.setFont(body_font)
        self.chk_pin.setChecked(False)
        self.chk_pin.setToolTip(tr("切换分析页时保留振动位移与箭头"))
        self.chk_pin.setStyleSheet(chk_style)
        disp_row.addWidget(self.chk_pin)

        disp_row.addStretch(1)
        self.lbl_arrow = QLabel(tr("长度"))
        self.lbl_arrow.setFont(body_font)
        self.lbl_arrow.setStyleSheet(lbl_style)
        disp_row.addWidget(self.lbl_arrow)
        self.spin_arrow = QDoubleSpinBox()
        self.spin_arrow.setFont(body_font)
        self.spin_arrow.setRange(0.3, 4.0)
        self.spin_arrow.setSingleStep(0.1)
        self.spin_arrow.setDecimals(1)
        self.spin_arrow.setValue(1.0)
        self.spin_arrow.setSuffix(" ×")
        self.spin_arrow.setFixedWidth(80)
        self.spin_arrow.setFixedHeight(T.CONTROL_H)
        self.spin_arrow.setToolTip(tr("位移箭头的长度倍率"))
        self.spin_arrow.valueChanged.connect(lambda val: self.arrowScaleChanged.emit(float(val)))
        disp_row.addWidget(self.spin_arrow)
        pc.addLayout(disp_row)

        sep = QFrame(self.params_card)
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background: {BORDER}; border: none;")
        pc.addWidget(sep)

        tool_bar = QHBoxLayout()
        tool_bar.setContentsMargins(0, 0, 0, 0)
        tool_bar.setSpacing(6)
        lbl_sc = QLabel(tr("校正因子"))
        lbl_sc.setFont(body_font)
        lbl_sc.setStyleSheet(lbl_style)
        tool_bar.addWidget(lbl_sc)
        self.spin_scale = QDoubleSpinBox()
        self.spin_scale.setFont(body_font)
        self.spin_scale.setRange(0.5000, 1.5000)
        self.spin_scale.setSingleStep(0.001)
        self.spin_scale.setDecimals(4)
        self.spin_scale.setValue(1.0000)
        self.spin_scale.setFixedWidth(94)
        self.spin_scale.setFixedHeight(T.CONTROL_H)
        self.spin_scale.setToolTip(tr("谐振频率校正因子，作用于频率列表、光谱与热力学计算"))
        self._pending_scale_flush = False
        self._scale_timer = QTimer(self)
        self._scale_timer.setSingleShot(True)
        self._scale_timer.setInterval(60)
        self._scale_timer.timeout.connect(self._flush_pending_scale)
        self.spin_scale.valueChanged.connect(self._on_scale_changed)
        tool_bar.addWidget(self.spin_scale)
        tool_bar.addStretch(1)

        self.btn_thermo = SecondaryButton(tr("热力学"))
        self.btn_thermo.setMinimumWidth(68)
        self.btn_thermo.setToolTip(tr("频率校正与热力学分析：重新计算零点能、焓、熵与吉布斯自由能校正"))
        self.btn_thermo.setEnabled(False)
        self.btn_thermo.clicked.connect(self.open_thermo_dialog)
        tool_bar.addWidget(self.btn_thermo)

        self.btn_spectrum = SecondaryButton(tr("红外"))
        self.btn_spectrum.setMinimumWidth(62)
        self.btn_spectrum.setToolTip(tr("红外光谱（IR），与当前振动模式双向联动"))
        self.btn_spectrum.clicked.connect(self.spectrumRequested.emit)
        tool_bar.addWidget(self.btn_spectrum)
        pc.addLayout(tool_bar)

        v.addWidget(self.params_card)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.controls.setVisible(True)

    def on_language_changed(self) -> None:
        """语言切换：刷新带状态 / 参数的动态文本（静态文本由 attach_retranslator 统一重译）。"""
        self.btn_play.setText(tr("暂停") if self.btn_play.isChecked() else tr("播放"))
        self.hint.setText(tr("可以叠加") if self._motion_available else tr("请切到末帧后播放或编辑振动位移"))
        for row in range(len(self.modes)):
            self._refresh_row(row)

    def has_thermo_context(self) -> bool:
        return bool(self._thermo_ctx)

    # ------------------------------------------------------------ 数据

    def set_modes(self, modes: list[Mode]):
        self._suspend = True
        self.modes = modes
        self._max_ir = max(
            (float(m.intensity) for m in modes
             if not m.is_transrot and not m.imaginary and m.intensity is not None),
            default=0.0,
        )
        self.offsets.clear()
        self._preview_mode = None
        self.list.setUpdatesEnabled(False)
        prev_block = self.list.blockSignals(True)
        try:
            self.list.setRowCount(len(modes))
            for i, m in enumerate(modes):
                self._fill_row(i, m)
        finally:
            self.list.blockSignals(prev_block)
            self.list.setUpdatesEnabled(True)
        # 按内容自动算出最合适的默认列宽（而不是写死 [52,66,66,56]）
        self.list.refresh_natural_widths()
        # 默认选中：优先虚频（消虚频场景），否则第一个真实振动（跳过平动/转动）
        default = next((i for i, m in enumerate(modes) if m.imaginary and m.can_animate), None)
        if default is None:
            default = next((i for i, m in enumerate(modes) if m.can_animate), 0)
        if modes:
            self.list.setCurrentCell(default, 0)
        self._load_offset_for_row(self.list.currentRow())
        self._suspend = False
        self._emit()
        if modes and 0 <= default < len(modes):
            QTimer.singleShot(0, lambda r=default: self._scroll_to_row(r))

    def _scroll_to_row(self, row: int):
        if 0 <= row < self.list.rowCount():
            it = self.list.item(row, 0)
            if it is not None:
                self.list.scrollToItem(it, QAbstractItemView.PositionAtCenter)

    def _mode_cell(self, m: Mode) -> str:
        return str(m.index)

    def _freq_cell(self, m: Mode) -> str:
        if m.is_transrot:
            return "0"            # 平动/转动频率为 0（整数，不用浮点）
        return f"{m.freq * self._freq_scale:.1f}"

    def _apply_scale_refresh(self) -> None:
        self.list.setUpdatesEnabled(False)
        prev_block = self.list.blockSignals(True)
        try:
            for row in range(len(self.modes)):
                self._refresh_row(row)
        finally:
            self.list.blockSignals(prev_block)
            self.list.setUpdatesEnabled(True)
        if self.thermo_dialog is not None:
            self.thermo_dialog.set_freq_scale(self._freq_scale)
        self.scaleChanged.emit(self._freq_scale)

    def _flush_pending_scale(self) -> None:
        if self._pending_scale_flush:
            self._pending_scale_flush = False
            self._apply_scale_refresh()

    def _on_scale_changed(self, value: float):
        self._freq_scale = float(value)
        if not self._scale_timer.isActive():
            self._pending_scale_flush = False
            self._apply_scale_refresh()
            self._scale_timer.start(60)
        else:
            self._pending_scale_flush = True

    def freq_scale(self) -> float:
        return self._freq_scale

    def arrow_scale(self) -> float:
        return float(self.spin_arrow.value())

    def _on_vectors_toggled(self, on: bool):
        self.spin_arrow.setEnabled(on)
        self.lbl_arrow.setEnabled(on)
        self.vectorsVisibilityChanged.emit(bool(on))

    # ------------------------------------------------------------ 热力学

    def set_thermo_context(self, context: dict | None):
        """context: symbols / coords / frequencies / electronic_energy_eh / multiplicity /
        symmetry_number / point_group / reference；None 表示不可用。"""
        self._thermo_ctx = dict(context) if context else None
        self.btn_thermo.setEnabled(bool(self._thermo_ctx))
        if self.thermo_dialog is not None:
            if self._thermo_ctx:
                self.thermo_dialog.set_context(freq_scale=self._freq_scale, **self._thermo_ctx)
            else:
                self.thermo_dialog.close()

    def open_thermo_dialog(self):
        if not self._thermo_ctx:
            return None
        if self.thermo_dialog is None:
            from modules.vibration_viewer.thermo_dialog import ThermoDialog
            self.thermo_dialog = ThermoDialog(self.window())
            dlg = self.thermo_dialog
            # 随来源振动面板（文档）一同销毁，不残留可导出的旧结果
            self.destroyed.connect(lambda *_a, d=dlg: (d.close(), d.deleteLater()))
            self.thermo_dialog.freqScaleChanged.connect(self._on_dialog_scale)
            self.thermo_dialog.modeActivated.connect(self.select_mode)
            self.thermo_dialog.set_context(freq_scale=self._freq_scale, **self._thermo_ctx)
        self.thermo_dialog.show()
        self.thermo_dialog.raise_()
        self.thermo_dialog.activateWindow()
        return self.thermo_dialog

    def _on_dialog_scale(self, value: float):
        if abs(self.spin_scale.value() - value) > 1e-9:
            self.spin_scale.setValue(value)

    def _ir_cell(self, m: Mode) -> str:
        if m.kind == "translation":
            return tr("平动")          # 只写平动/转动（不写 0）
        if m.kind == "rotation":
            return tr("转动")
        if m.imaginary or m.intensity is None:
            return ""
        return f"{m.intensity:.1f}"

    def _off_cell(self, m: Mode) -> str:
        off = self.offsets.get(m.index, 0.0)
        return f"{off:+.2f}" if abs(off) > 1e-9 else ""

    def _fill_row(self, row: int, m: Mode):
        off = self.offsets.get(m.index, 0.0)
        if m.is_transrot:
            base = QBrush(QColor(DIM))
        elif m.imaginary:
            base = QBrush(QColor(IMAG))
        else:
            base = QBrush(QColor(TXT))
        off_brush = QBrush(QColor(OFFSET)) if abs(off) > 1e-9 else base

        c0 = QTableWidgetItem(str(m.index))
        c0.setTextAlignment(Qt.AlignCenter)
        c0.setForeground(base)
        c0.setData(Qt.UserRole, m.index)
        c0.setData(_ROLE_IMAGINARY, m.imaginary)
        self.list.setItem(row, 0, c0)

        c1 = QTableWidgetItem(self._freq_cell(m))
        c1.setTextAlignment(Qt.AlignCenter)
        c1.setForeground(base)
        c1.setData(_ROLE_IMAGINARY, m.imaginary)
        if m.imaginary:
            c1.setToolTip(tr("虚频 (cm⁻¹)"))
            c1.setData(Qt.AccessibleDescriptionRole, tr("虚频"))
        elif not m.is_transrot and abs(self._freq_scale - 1.0) > 1e-6:
            c1.setToolTip(tr("原始谐频 {frequency:.2f} cm⁻¹ × {scale:.4f}", frequency=m.freq, scale=self._freq_scale))
        if not m.is_transrot and not m.has_vectors:
            c1.setToolTip(tr("输出文件提供了频率，缺少此模式的位移向量。"))
        self.list.setItem(row, 1, c1)

        c2 = QTableWidgetItem(self._ir_cell(m))
        c2.setTextAlignment(Qt.AlignCenter)
        ir_cols = (
            intensity_colors(m.intensity, self._max_ir)
            if (not m.is_transrot and not m.imaginary and m.intensity is not None)
            else None
        )
        if ir_cols is not None:
            bg_rgb, fg_rgb = ir_cols
            c2.setBackground(QBrush(QColor(*bg_rgb)))
            c2.setForeground(QBrush(QColor(*fg_rgb)))
        else:
            c2.setForeground(base)
        self.list.setItem(row, 2, c2)

        c3 = QTableWidgetItem(self._off_cell(m))
        c3.setTextAlignment(Qt.AlignCenter)
        c3.setForeground(off_brush)
        self.list.setItem(row, 3, c3)

    def _refresh_row(self, row: int):
        if 0 <= row < len(self.modes):
            self._fill_row(row, self.modes[row])

    def refresh_table_colors(self) -> None:
        """响应系统设置「表格数值按化学意义着色」开关即时刷新列表配色。"""
        for row in range(len(self.modes)):
            self._refresh_row(row)

    def is_pinned(self) -> bool:
        return bool(self.chk_pin.isChecked())

    def current_index(self) -> int | None:
        row = self.list.currentRow()
        return row if 0 <= row < len(self.modes) else None

    def current_mode(self) -> Mode | None:
        row = self.current_index()
        return self.modes[row] if row is not None else None

    def select_mode(self, mode_number: int) -> bool:
        """按 ORCA mode 号选中（Raman 表联动用）。"""
        for row, m in enumerate(self.modes):
            if m.index == mode_number:
                self.list.setCurrentCell(row, 0)
                self._preview_row(row)
                return True
        return False

    def state(self) -> dict:
        eff = dict(self.offsets)
        # 点击某模式播放预览时：若用户未手调该模式偏移，则仅在播放态临时预览它（不污染其他模式）
        if (self.btn_play.isChecked() and self._preview_mode is not None
                and self._preview_mode not in eff):
            eff[self._preview_mode] = self._preview_amp
        return {"offsets": eff,
                "playing": bool(self.btn_play.isChecked())}

    def set_stats(self, max_disp: float, rms_disp: float):
        self.lbl_info.setText(
            tr("最大位移 {maximum:.3f} Å · RMS {rms:.3f} Å", maximum=max_disp, rms=rms_disp))

    def set_playing(self, on: bool):
        self._suspend = True
        self.btn_play.setChecked(on)
        self.btn_play.setText(tr("暂停") if on else tr("播放"))
        self._suspend = False

    def reset_offsets(self, emit: bool = True):
        """一键回到平衡：所有模式偏移与预览清零。"""
        self._suspend = True
        self.offsets.clear()
        self._preview_mode = None
        for row in range(len(self.modes)):
            self._refresh_row(row)
        self.slider.setValue(0)
        self.spin.setValue(0.0)
        self.btn_play.setChecked(False)
        self.btn_play.setText(tr("播放"))
        self.list.set_offset_visible(False)   # 偏移全清零后隐藏偏移列
        self._suspend = False
        if emit:
            self._emit()

    # ------------------------------------------------------------ 事件

    def set_motion_available(self, available):
        self._motion_available = available
        self.hint.setText(tr("可以叠加") if available else tr("请切到末帧后播放或编辑振动位移"))
        self._load_offset_for_row(self.list.currentRow())

    def _ensure_motion_ready(self) -> bool:
        if self._motion_available:
            return True
        self.jumpLastFrameRequested.emit()
        return self._motion_available

    def _load_offset_for_row(self, row: int):
        can_move = False
        if not (0 <= row < len(self.modes)):
            val = 0.0
        else:
            m = self.modes[row]
            val = self.offsets.get(m.index, 0.0)
            can_move = m.can_animate
        self._suspend = True
        self.spin.setValue(val)
        self.slider.setValue(max(-200, min(200, int(round(val * 100)))))
        self.spin.setEnabled(can_move)
        self.slider.setEnabled(can_move)
        self.btn_play.setEnabled(can_move)
        self._suspend = False

    def _on_current_cell(self, row: int, _col: int, previous: int, _prev_col: int):
        if self._suspend or row == previous:
            return
        self._load_offset_for_row(row)
        self.currentModeChanged.emit()
        if not (0 <= row < len(self.modes)) or not self.modes[row].can_animate:
            self._preview_mode = None
            self.set_playing(False)
            self._emit()

    def _on_cell_clicked(self, row: int, _col: int):
        self._preview_row(row, toggle=True)

    def _preview_row(self, row, *, toggle=False):
        if self._suspend or not (0 <= row < len(self.modes)):
            return
        mode = self.modes[row]
        if not mode.can_animate:
            return
        if not self._ensure_motion_ready():
            return
        playing = (toggle and self.btn_play.isChecked() and self._preview_mode == mode.index)
        self._preview_mode = None if playing else mode.index
        self.set_playing(not playing)
        self._emit()

    def _set_offset(self, value: float):
        row = self.current_index()
        if row is None:
            return
        mode = self.modes[row]
        if not mode.can_animate:
            return  # 平动/转动不可偏移
        if not self._ensure_motion_ready():
            return
        value = max(-2.0, min(2.0, round(float(value), 2)))
        if abs(value) < 1e-9:
            self.offsets.pop(mode.index, None)
        else:
            self.offsets[mode.index] = value
        # 手调偏移时停掉纯预览播放，实时冻结展示精确位移（按播放可叠加振荡）
        self._suspend = True
        self.spin.setValue(value)
        self.slider.setValue(int(round(value * 100)))
        self._suspend = False
        self._refresh_row(row)
        self.list.set_offset_visible(bool(self.offsets))   # 调整偏移时才弹出偏移列
        self._emit()

    def _on_slider(self, value: int):
        if not self._suspend:
            self._set_offset(value / 100.0)

    def _on_spin(self, value: float):
        if not self._suspend:
            self._set_offset(value)

    def _on_play(self, on: bool):
        row = self.current_index()
        if on and (row is None or not self.modes[row].can_animate):
            self._suspend = True
            self.btn_play.setChecked(False)
            self.btn_play.setText(tr("播放"))
            self._suspend = False
            return
        if on and not self._ensure_motion_ready():
            self._suspend = True
            self.btn_play.setChecked(False)
            self.btn_play.setText(tr("播放"))
            self._suspend = False
            return
        self.btn_play.setText(tr("暂停") if on else tr("播放"))
        if on and self._preview_mode is None and row is not None:
            self._preview_mode = self.modes[row].index
        elif not on and not self.offsets:
            self._preview_mode = None
        if not self._suspend:
            self._emit()

    def _emit(self):
        if not self._suspend:
            self.stateChanged.emit()
