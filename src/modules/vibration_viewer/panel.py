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
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QSlider, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import tr
from core.table_colors import intensity_colors, is_enabled
from display.value_table import ValueTable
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



class _SqueezeTable(ValueTable):
    """列保持自然宽度：容器变窄时从右往左「吞掉」裁剪（只留最左列），变宽时按比例均分。

    满足老板要求——挤压到最小只剩「模式」列可读，拉宽时各列同步变宽（不只最后一列）。
    """

    def __init__(self, natural: list[int], parent=None):
        super().__init__(len(natural), parent)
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
        # Hidden sections report a width of zero; visible ones may still
        # include spare width from the previous language. Measure independently.
        head = self.horizontalHeader().fontMetrics()
        body = self.fontMetrics()
        digits = max(4, len(str(self.rowCount())))
        samples = ("0"*digits, "-0000.0", "00000.0", "+0.00")
        self._natural = []
        for i, value in enumerate(samples):
            label = self.horizontalHeaderItem(i).text().splitlines()
            width = max(head.horizontalAdvance(t) for t in label) + 28
            width = max(width, body.horizontalAdvance(value) + 25)
            self._natural.append(max(min_w, min(max_w, width)))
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
    inputRequested = Signal()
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
        self._draft: float | None = None
        self._manual_pause = False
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
        self.list.enable_header_sort()
        hdr.setFixedHeight(34)   # 表头两行（数值 + 单位）放得下
        for i, nw in enumerate(_NATURAL_WIDTHS):
            self.list.setColumnWidth(i, nw)
        # 偏移列默认隐藏：只有拖动滑杆/改数值时才弹出这一列
        self.list.set_offset_visible(False)
        self.list.setStyleSheet(
            f"QTableView {{ border:1px solid {BORDER}; border-radius:{T.RADIUS_CONTROL}px;"
            f" background:{T.SURFACE}; font-size:12px; color:{TXT}; padding:0px; }}"
            f" QTableView::item {{ padding:3px 6px; border:none;"
            f" border-bottom:1px solid {T.BORDER_SUBTLE}; }}"
            f" QTableView::item:hover {{ background:{T.HOVER}; }}"
            f" QTableView::item:selected {{ background:{ACCENT_SOFT}; color:{TXT}; }}"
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
        self.play_mode = QComboBox()
        self.play_mode.addItem(tr("独立振动"), False)
        self.play_mode.addItem(tr("叠加偏移"), True)
        self.play_mode.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.play_mode.setToolTip(tr("独立振动以平衡结构为中心。叠加偏移以已设定的结构为中心。"))
        self.play_mode.currentIndexChanged.connect(lambda _: self._emit())
        hint_row.addWidget(self.play_mode)
        self.hint = QLabel(tr("请切到末帧后播放或编辑振动位移"))
        self.hint.setFont(caption_font)
        self.hint.setWordWrap(True)
        self.hint.hide()
        hint_row.addWidget(self.hint, 1)
        self.lbl_info = QLabel("")
        self.lbl_info.setFont(caption_font)
        self.lbl_info.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_info.setStyleSheet(f"color: {DIM}; background: transparent;")
        self.lbl_info.setWordWrap(True)
        hint_row.addWidget(self.lbl_info, 1)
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
        self.slider.sliderPressed.connect(self._begin_preview)
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.setToolTip(tr("拖动仅预览，单击“设定偏移”后保留。"))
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
        self.spin.setKeyboardTracking(False)
        self.spin.setToolTip(self.slider.toolTip())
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

        self.btn_commit = PrimaryButton(tr("设定偏移"))
        self.btn_commit.setToolTip(tr("保留当前模式的偏移。设为零可移除此项。"))
        self.btn_commit.clicked.connect(self.commit_offset)
        btns.addWidget(self.btn_commit, 1)
        control_layout.addLayout(btns)

        output_row = QHBoxLayout()
        output_row.setSpacing(6)
        self.btn_save = SecondaryButton(tr("保存结构"))
        self.btn_input = SecondaryButton(tr("转到输入文件"))
        for btn in (self.btn_save, self.btn_input):
            btn.setToolTip(tr("使用已设定偏移的结构，忽略临时预览。"))
            output_row.addWidget(btn, 1)
        self.btn_save.clicked.connect(lambda: self._handoff(self.saveRequested))
        self.btn_input.clicked.connect(lambda: self._handoff(self.inputRequested))
        control_layout.addLayout(output_row)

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

        disp_row = self._vector_grid = QGridLayout()
        disp_row.setContentsMargins(0, 0, 0, 0)
        disp_row.setSpacing(10)
        self.chk_vectors = QCheckBox(tr("位移矢量"))
        self.chk_vectors.setFont(body_font)
        self.chk_vectors.setChecked(True)
        self.chk_vectors.setToolTip(tr("显示当前简正模式中各原子的位移矢量，随振动动画同步变化。"))
        self.chk_vectors.setStyleSheet(chk_style)
        self.chk_vectors.toggled.connect(self._on_vectors_toggled)
        disp_row.addWidget(self.chk_vectors, 0, 0)

        self.chk_pin = QCheckBox(tr("叠加显示"))
        self.chk_pin.setFont(body_font)
        self.chk_pin.setChecked(False)
        self.chk_pin.setToolTip(tr("切换分析页时保留振动位移与箭头"))
        self.chk_pin.setStyleSheet(chk_style)
        disp_row.addWidget(self.chk_pin, 0, 1)

        disp_row.setColumnStretch(2, 1)
        self.lbl_arrow = QLabel(tr("长度"))
        self.lbl_arrow.setFont(body_font)
        self.lbl_arrow.setStyleSheet(lbl_style)
        disp_row.addWidget(self.lbl_arrow, 0, 3)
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
        disp_row.addWidget(self.spin_arrow, 0, 4)
        self._vector_layout = None
        self._fit_vector_controls(compact=True)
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
        self.spin_scale.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin_scale.setKeyboardTracking(False)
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

    def _fit_vector_controls(self, *, compact=False):
        grid = self._vector_grid
        controls = (self.chk_vectors, self.chk_pin, self.lbl_arrow, self.spin_arrow)
        required = sum(w.sizeHint().width() if w is not self.spin_arrow else w.width() for w in controls)
        narrow = compact or self.width() < required + 4*grid.horizontalSpacing() + 50
        if self._vector_layout is narrow:
            return
        self._vector_layout = narrow
        grid.removeWidget(self.chk_pin)
        if narrow:
            grid.addWidget(self.chk_pin, 1, 0, 1, 5)
        else:
            grid.addWidget(self.chk_pin, 0, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.controls.setVisible(True)
        self._fit_vector_controls()

    def on_language_changed(self) -> None:
        """语言切换：刷新带状态 / 参数的动态文本（静态文本由 attach_retranslator 统一重译）。"""
        self.btn_play.setText(tr("暂停") if self.btn_play.isChecked() else tr("播放"))
        self.play_mode.setItemText(0, tr("独立振动"))
        self.play_mode.setItemText(1, tr("叠加偏移"))
        if hasattr(self, "_last_stats"):
            self.set_stats(*self._last_stats)
        self._update_vibration_headers()
        self.list.invalidate()
        self.list.refresh_natural_widths()
        self._fit_vector_controls()

    def has_thermo_context(self) -> bool:
        return bool(self._thermo_ctx)

    # ------------------------------------------------------------ 数据

    def _update_vibration_headers(self):
        headers = [tr(label) for label in _HEADERS]
        self._raw_t2 = any(m.ir_t2 is not None for m in self.modes) and all(
            m.intensity is None for m in self.modes
        )
        if self._raw_t2:
            headers[2] = tr("T²\n原始值")
        self.list.setHorizontalHeaderLabels(headers)

    def set_modes(self, modes: list[Mode]):
        self._suspend = True
        self.modes = modes
        self._update_vibration_headers()
        self._max_ir = max(
            (float(m.intensity) for m in modes
             if not m.is_transrot and not m.imaginary and m.intensity is not None),
            default=0.0,
        )
        self.offsets.clear()
        self._preview_mode = self._draft = None
        self._manual_pause = False
        self.btn_play.setChecked(False)
        self.btn_play.setText(tr("播放"))
        self.list.setUpdatesEnabled(False)
        prev_block = self.list.blockSignals(True)
        try:
            self._color_enabled = is_enabled()
            self.list.replace_rows(len(modes), self._mode_items, self._sort_value)
            self.list.reset_sort()
            self.list.set_offset_visible(False)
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
            QTimer.singleShot(0, self, lambda r=default: self._scroll_to_row(r))

    def _scroll_to_row(self, row: int):
        if 0 <= row < self.list.rowCount():
            self.list.scrollTo(self.list.model().index(self.list.view_row(row), 0), QAbstractItemView.PositionAtCenter)

    def _mode_cell(self, m: Mode) -> str:
        return str(m.index)

    def _freq_cell(self, m: Mode) -> str:
        if m.is_transrot:
            return "0"            # 平动/转动频率为 0（整数，不用浮点）
        return f"{m.freq * self._freq_scale:.1f}"

    def _apply_scale_refresh(self) -> None:
        self.list.invalidate()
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
        if self._raw_t2 and m.ir_t2 is not None:
            return f"{m.ir_t2:.5g}"
        if m.imaginary or m.intensity is None:
            return ""
        return f"{m.intensity:.1f}"

    def _off_cell(self, m: Mode) -> str:
        off = self.offsets.get(m.index, 0.0)
        return f"{off:+.2f}" if abs(off) > 1e-9 else ""

    def _sort_value(self, source, column):
        mode = self.modes[source]
        if column == 0:
            return mode.index
        if column == 1:
            return 0. if mode.is_transrot else mode.freq * self._freq_scale
        if column == 2:
            return None if mode.is_transrot or mode.imaginary else (mode.ir_t2 if self._raw_t2 else mode.intensity)
        return self.offsets.get(mode.index)

    def _mode_items(self, row: int):
        m = self.modes[row]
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

        c2 = QTableWidgetItem(self._ir_cell(m))
        c2.setTextAlignment(Qt.AlignCenter)
        ir_cols = (
            intensity_colors(m.intensity, self._max_ir, enabled=self._color_enabled)
            if (not m.is_transrot and not m.imaginary and m.intensity is not None)
            else None
        )
        if ir_cols is not None:
            bg_rgb, fg_rgb = ir_cols
            c2.setBackground(QBrush(QColor(*bg_rgb)))
            c2.setForeground(QBrush(QColor(*fg_rgb)))
        else:
            c2.setForeground(base)

        c3 = QTableWidgetItem(self._off_cell(m))
        c3.setTextAlignment(Qt.AlignCenter)
        c3.setForeground(off_brush)
        return c0, c1, c2, c3

    def _refresh_row(self, row: int):
        if 0 <= row < len(self.modes):
            self.list.invalidate(row)

    def refresh_table_colors(self) -> None:
        """响应系统设置「表格数值按化学意义着色」开关即时刷新列表配色。"""
        self._color_enabled = is_enabled()
        self.list.invalidate()

    def is_pinned(self) -> bool:
        return bool(self.chk_pin.isChecked())

    def current_index(self) -> int | None:
        source = self.list.source_row(self.list.currentRow())
        return source if 0 <= source < len(self.modes) else None

    def current_mode(self) -> Mode | None:
        row = self.current_index()
        return self.modes[row] if row is not None else None

    def select_mode(self, mode_number: int) -> bool:
        """按 ORCA mode 号选中（Raman 表联动用）。"""
        for row, m in enumerate(self.modes):
            if m.index == mode_number:
                view = self.list.view_row(row)
                self.list.setCurrentCell(view, 0)
                self._preview_row(view)
                return True
        return False

    def state(self) -> dict:
        playing = self.btn_play.isChecked()
        static = dict(self.offsets) if not playing or self.play_mode.currentData() else {}
        current = self.current_mode()
        if not playing and self._draft is not None and current and current.can_animate:
            # Preview replaces the selected offset, never adds it a second time.
            static[current.index] = self._draft
        return {"offsets": static, "playing": playing,
                "mode": self._preview_mode if playing else None,
                "amplitude": self._preview_amp}

    def _begin_preview(self):
        if self._suspend:
            return
        self._manual_pause = True
        self._preview_mode = None
        if self.btn_play.isChecked():
            self.set_playing(False)
            self._emit()

    def commit_offset(self):
        mode = self.current_mode()
        if mode is None or not mode.can_animate or not self._ensure_motion_ready():
            return
        self._begin_preview()
        value = self.spin.value()
        if abs(value) < 1.e-9:
            self.offsets.pop(mode.index, None)
        else:
            self.offsets[mode.index] = value
        self._draft = None
        if not self.offsets and self.list.horizontalHeader().sortIndicatorSection() == _OFFSET_COL:
            self.list.reset_sort()
        self.list.set_offset_visible(bool(self.offsets))
        self._refresh_row(self.list.currentRow())
        self.list.resort(_OFFSET_COL)
        self.btn_commit.setEnabled(False)
        self._emit()

    def pause_preview(self):
        self._preview_mode = self._draft = None
        self.set_playing(False)
        self._load_offset_for_row(self.list.currentRow())

    def _handoff(self, signal):
        if self._ensure_motion_ready():
            self.pause_preview()
            self._emit()
            signal.emit()

    def set_stats(self, max_disp: float, rms_disp: float):
        self._last_stats = max_disp, rms_disp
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
        changed = bool(self.offsets) or self._preview_mode is not None
        self.offsets.clear()
        self._preview_mode = self._draft = None
        self._manual_pause = False
        self.btn_commit.setEnabled(False)
        if changed:
            self.list.invalidate()
        self.slider.setValue(0)
        self.spin.setValue(0.0)
        self.btn_play.setChecked(False)
        self.btn_play.setText(tr("播放"))
        if self.list.horizontalHeader().sortIndicatorSection() == _OFFSET_COL:
            self.list.reset_sort()
        self.list.set_offset_visible(False)   # 偏移全清零后隐藏偏移列
        self._suspend = False
        if emit:
            self._emit()

    # ------------------------------------------------------------ 事件

    def set_motion_available(self, available):
        self._motion_available = available
        self.hint.setVisible(not available)
        self.play_mode.setVisible(available)
        self.lbl_info.setVisible(available)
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
            m = self.modes[self.list.source_row(row)]
            val = self.offsets.get(m.index, 0.0)
            can_move = m.can_animate
        self._suspend = True
        if self._draft is not None and can_move:
            val = self._draft
        self.btn_commit.setEnabled(can_move and self._draft is not None)
        self.spin.setValue(val)
        self.slider.setValue(max(-200, min(200, int(round(val * 100)))))
        self.spin.setEnabled(can_move)
        self.slider.setEnabled(can_move)
        self.btn_play.setEnabled(can_move)
        self._suspend = False

    def _on_current_cell(self, row: int, _col: int, previous: int, _prev_col: int):
        if self._suspend or row == previous:
            return
        self._preview_mode = self._draft = None
        self.set_playing(False)
        self._load_offset_for_row(row)
        self.currentModeChanged.emit()
        self._emit()

    def _on_cell_clicked(self, row: int, _col: int):
        self._preview_row(row, toggle=True)

    def _preview_row(self, row, *, toggle=False):
        if self._suspend or not (0 <= row < len(self.modes)):
            return
        mode = self.modes[self.list.source_row(row)]
        if not mode.can_animate:
            return
        if not self._ensure_motion_ready():
            return
        if (self._manual_pause or self.offsets) and not self.btn_play.isChecked():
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
        self._manual_pause = True
        self._preview_mode = None
        self.set_playing(False)
        self._draft = value
        self.btn_commit.setEnabled(value != self.offsets.get(mode.index, 0.0))
        self._suspend = True
        self.spin.setValue(value)
        self.slider.setValue(int(round(value * 100)))
        self._suspend = False
        self._emit()

    def _on_slider(self, value: int):
        if not self._suspend:
            self._set_offset(value / 100.0)

    def _on_spin(self, value: float):
        if not self._suspend:
            self._set_offset(value)

    def _on_play(self, on: bool):
        if self._suspend:
            return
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
        self._draft = None
        self._preview_mode = self.modes[row].index if on else None
        self._load_offset_for_row(self.list.currentRow())
        self._emit()

    def _emit(self):
        if not self._suspend:
            self.stateChanged.emit()
