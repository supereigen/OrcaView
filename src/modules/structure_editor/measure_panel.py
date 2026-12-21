# -*- coding: utf-8 -*-
"""建模盘旁的悬浮几何测量与编辑卡片（支持逐原子设置固定 / 移动原子 / 移动基团）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QSlider,
    QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr
from display.ui_kit import (
    IconButton, PrimaryButton, SecondaryButton, SegmentedControl, draw_line_icon, make_font,
)

_ATOM_MOVE_MODES: tuple[tuple[str, str], ...] = (
    ("固定", "fixed"),
    ("移动原子", "atom"),
    ("移动基团", "group"),
)


class MeasurePanel(QFrame):
    """按点选顺序测量原子间的距离、键角或二面角，并支持逐原子独立选择固定/移动原子/移动基团。"""

    mode_changed = Signal(object)  # str | None

    MODES = [("键长 / 键级", "bond", 2), ("键角", "angle", 3), ("二面角", "dihedral", 4)]

    def __init__(self, vc, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation, True)
        self.setObjectName("inlineMeasureCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(288)
        self.vc = vc
        self.mode: str | None = None
        self.picks: list[int] = []
        self._suspend = False
        self._slider_bounds = (0.5, 4.0)

        self.setStyleSheet(
            "QFrame#inlineMeasureCard { background: #FFFFFF; border-radius: 12px;"
            " border: 1px solid #E5E7EB; border-bottom: 2px solid #D9DFE8; }"
            f"QFrame#inlineMeasureCard QDoubleSpinBox {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE_STRONG}; border-radius: 6px; padding: 2px 6px;"
            " font-size: 9.5pt; font-weight: 500; }"
            f"QFrame#inlineMeasureCard QDoubleSpinBox:focus {{ background: {T.SURFACE};"
            f" border: 1.5px solid {T.ACCENT}; }}"
            f"QFrame#inlineMeasureCard QDoubleSpinBox:disabled {{ color: {T.TEXT_3};"
            f" background: {T.SURFACE_SUNKEN}; border-color: {T.LINE}; }}"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(7)

        header = QHBoxLayout()
        header.setSpacing(7)
        self.hint = QLabel(self)
        self.hint.setFont(make_font(T.FONT_CAPTION))
        self.hint.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        header.addWidget(self.hint, 1)

        self.value_lbl = QLabel(self)
        self.value_lbl.setFont(make_font(T.FONT_LABEL, 600))
        self.value_lbl.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        self.value_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.value_lbl, 1)
        close_btn = IconButton(draw_line_icon("close", 13, T.TEXT_3), tr("退出测量"), size=22)
        close_btn.clicked.connect(lambda: self.set_mode(None))
        header.addWidget(close_btn)
        layout.addLayout(header)

        self._num_host = QWidget(self)
        controls = QVBoxLayout(self._num_host)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(7)
        layout.addWidget(self._num_host)

        num_row = QHBoxLayout()
        num_row.setSpacing(7)
        self.target = QDoubleSpinBox(self._num_host)
        self.target.setDecimals(3)
        self.target.setSingleStep(0.01)
        self.target.setRange(0.0, 999.0)
        self.target.setSuffix(" Å")
        self.target.setFixedHeight(28)
        self.target.valueChanged.connect(self._on_target)
        num_row.addWidget(self.target, 1)
        self.apply_btn = PrimaryButton(tr("应用"), self._num_host)
        self.apply_btn.setFixedHeight(30)
        self.apply_btn.setMinimumWidth(82)
        self.apply_btn.setToolTip(tr("应用当前几何调整。关闭面板将取消未应用的预览。"))
        self.apply_btn.clicked.connect(self._commit)
        num_row.addWidget(self.apply_btn)
        controls.addLayout(num_row)

        self._slider = QSlider(Qt.Orientation.Horizontal, self._num_host)
        self._slider.setRange(0, 1000)
        from PySide6.QtCore import QTimer
        self._motion = QTimer(self)
        self._motion.setSingleShot(True)
        self._motion.setInterval(16)
        self._motion.timeout.connect(self._flush_slider)
        self._pending_pos = None
        self._slider.sliderReleased.connect(self._release_slider)
        self._slider.valueChanged.connect(self._on_slider)
        controls.addWidget(self._slider)

        # 向后兼容旧 scope 属性（隐藏，始终与末端可移动原子模式同步）
        self.scope = QComboBox(self._num_host)
        self.scope.addItem(tr("仅移动目标原子（其余固定）"), False)
        self.scope.addItem(tr("连带移动末端基团"), True)
        self.scope.setCurrentIndex(1)
        self.scope.hide()
        self.scope.currentIndexChanged.connect(self._on_legacy_scope_changed)

        # 逐原子移动方式控制区：分别设置 1 / 2 / 3 / 4 号原子的固定、移动原子、移动基团
        self._atom_modes_host = QFrame(self._num_host)
        self._atom_modes_host.setObjectName("atomModesBox")
        self._atom_modes_host.setStyleSheet(
            f"QFrame#atomModesBox {{ background: {T.SURFACE_SUNKEN}; border: 1px solid {T.LINE};"
            " border-radius: 7px; }"
            f"QFrame#atomModesBox QComboBox {{ background: {T.SURFACE}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE_STRONG}; border-radius: 5px; padding: 1px 8px; font-size: 9pt; }}"
            f"QFrame#atomModesBox QComboBox:hover {{ border-color: {T.ACCENT}; }}"
            f"QFrame#atomModesBox QComboBox::drop-down {{ border: none; width: 18px; }}"
            f"QFrame#atomModesBox QComboBox QAbstractItemView {{ background: {T.SURFACE}; color: {T.TEXT};"
            f" selection-background-color: {T.ACCENT_SOFT}; selection-color: {T.ACCENT}; }}"
        )
        am_lay = QVBoxLayout(self._atom_modes_host)
        am_lay.setContentsMargins(8, 6, 8, 6)
        am_lay.setSpacing(5)

        self._atom_rows: list[QWidget] = []
        self._atom_labels: list[QLabel] = []
        self.atom_mode_combos: list[QComboBox] = []
        for slot in range(4):
            row_w = QWidget(self._atom_modes_host)
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(6)
            lbl = QLabel(f"{slot + 1}", row_w)
            lbl.setFixedWidth(64)
            lbl.setFont(make_font(T.FONT_CAPTION, 600, mono=True))
            lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
            cmb = QComboBox(row_w)
            cmb.setFixedHeight(25)
            for txt, key in _ATOM_MOVE_MODES:
                cmb.addItem(tr(txt), key)
            cmb.currentIndexChanged.connect(self._on_atom_mode_changed)
            rl.addWidget(lbl)
            rl.addWidget(cmb, 1)
            am_lay.addWidget(row_w)
            self._atom_rows.append(row_w)
            self._atom_labels.append(lbl)
            self.atom_mode_combos.append(cmb)

        # 二面角 2–3 旋转轴提示行
        self._axis_row = QWidget(self._atom_modes_host)
        ax_l = QHBoxLayout(self._axis_row)
        ax_l.setContentsMargins(0, 0, 0, 0)
        ax_l.setSpacing(6)
        self._axis_lbl = QLabel("2–3", self._axis_row)
        self._axis_lbl.setFixedWidth(64)
        self._axis_lbl.setFont(make_font(T.FONT_CAPTION, 600, mono=True))
        self._axis_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
        self._axis_badge = QLabel(tr("旋转轴固定"), self._axis_row)
        self._axis_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._axis_badge.setFixedHeight(24)
        self._axis_badge.setFont(make_font(T.FONT_CAPTION))
        self._axis_badge.setStyleSheet(
            f"color: {T.TEXT_3}; background: {T.SURFACE}; border: 1px solid {T.LINE};"
            " border-radius: 5px; padding: 0 6px;"
        )
        ax_l.addWidget(self._axis_lbl)
        ax_l.addWidget(self._axis_badge, 1)
        am_lay.insertWidget(1, self._axis_row)
        self._axis_row.hide()

        self._fixed_warn = QLabel(tr("请至少将一端设为可移动"), self._atom_modes_host)
        self._fixed_warn.setFont(make_font(T.FONT_CAPTION))
        self._fixed_warn.setStyleSheet(f"color: {T.WARNING}; background: transparent; border: none;")
        self._fixed_warn.hide()
        am_lay.addWidget(self._fixed_warn)

        controls.addWidget(self._atom_modes_host)

        self.order = QComboBox(self._num_host)
        for label, value in (
            (tr("半键 0.5"), 0.5),
            (tr("单键"), 1),
            (tr("芳香 1.5"), 15),
            (tr("双键"), 2),
            (tr("三键"), 3),
            (tr("断键"), 0),
        ):
            self.order.addItem(label, value)
        self.order.hide()
        self._order_seg = SegmentedControl(
            self._order_labels(),
            self._num_host,
            compact=True,
        )
        for key, tip in zip(("0", "0.5", "1", "15", "2", "3"),
                            (tr("断键"), tr("半键 0.5"), tr("单键"), tr("芳香 1.5"), tr("双键"), tr("三键"))):
            self._order_seg.set_item_tooltip(key, tip)
        self._order_seg.set_current("1", emit=False)
        self._order_seg.currentChanged.connect(
            lambda key: self._apply_bond_order(float(key) if "." in key else int(key))
        )
        self.order.currentIndexChanged.connect(
            lambda _: self._order_seg.set_current(str(self.order.currentData()), emit=False)
        )
        controls.addWidget(self._order_seg)

        self._custom_order_host = QWidget(self._num_host)
        co_row = QHBoxLayout(self._custom_order_host)
        co_row.setContentsMargins(0, 0, 0, 0)
        co_row.setSpacing(6)
        lbl_co = QLabel(tr("自定义键级"), self._custom_order_host)
        lbl_co.setFont(make_font(T.FONT_CAPTION, 500))
        lbl_co.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        co_row.addWidget(lbl_co)
        self.custom_order_spin = QDoubleSpinBox(self._custom_order_host)
        self.custom_order_spin.setRange(0.0, 6.0)
        self.custom_order_spin.setSingleStep(0.25)
        self.custom_order_spin.setDecimals(2)
        self.custom_order_spin.setValue(1.0)
        self.custom_order_spin.setFixedHeight(26)
        co_row.addWidget(self.custom_order_spin, 1)
        self.btn_custom_order = SecondaryButton(tr("设键级"), self._custom_order_host)
        self.btn_custom_order.setFixedHeight(26)
        self.btn_custom_order.clicked.connect(
            lambda: self._apply_bond_order(round(float(self.custom_order_spin.value()), 3))
        )
        co_row.addWidget(self.btn_custom_order)
        controls.addWidget(self._custom_order_host)

        self.hide()
        self._refresh()
        attach_retranslator(self)

    @staticmethod
    def _order_labels():
        labels = tr("断 半 一 芳 二 三").split()
        return list(zip(("0", "0.5", "1", "15", "2", "3"), labels))

    def on_language_changed(self):
        for key, label in self._order_labels():
            self._order_seg._btns[key].setText(label)
        if self.mode and self.hint.isHidden():
            self._refresh_atom_mode_rows()
        elif self.mode:
            self._refresh()

    # ------------------------------------------------------------ 逐原子移动模式同步

    @staticmethod
    def _set_combo_mode(cmb: QComboBox, mode_key: str) -> None:
        idx = cmb.findData(mode_key)
        if idx >= 0:
            cmb.blockSignals(True)
            cmb.setCurrentIndex(idx)
            cmb.blockSignals(False)

    def _reset_default_atom_modes(self) -> None:
        """默认规则：前序原子固定，末端原子连带基团移动（与常规量子化学建模习惯一致）。"""
        if self.mode == "bond":
            self._set_combo_mode(self.atom_mode_combos[0], "fixed")
            self._set_combo_mode(self.atom_mode_combos[1], "group")
        elif self.mode == "angle":
            self._set_combo_mode(self.atom_mode_combos[0], "fixed")
            self._set_combo_mode(self.atom_mode_combos[1], "fixed")
            self._set_combo_mode(self.atom_mode_combos[2], "group")
        elif self.mode == "dihedral":
            self._set_combo_mode(self.atom_mode_combos[0], "fixed")
            self._set_combo_mode(self.atom_mode_combos[3], "group")
        self._sync_legacy_scope_from_combos()

    def _active_mode_keys(self) -> tuple[str, ...]:
        if self.mode == "bond":
            return (
                str(self.atom_mode_combos[0].currentData() or "fixed"),
                str(self.atom_mode_combos[1].currentData() or "fixed"),
            )
        if self.mode == "angle":
            return (
                str(self.atom_mode_combos[0].currentData() or "fixed"),
                str(self.atom_mode_combos[1].currentData() or "fixed"),
                str(self.atom_mode_combos[2].currentData() or "fixed"),
            )
        if self.mode == "dihedral":
            return (
                str(self.atom_mode_combos[0].currentData() or "fixed"),
                str(self.atom_mode_combos[3].currentData() or "fixed"),
            )
        return ()

    def _sync_legacy_scope_from_combos(self) -> None:
        keys = self._active_mode_keys()
        if not keys:
            return
        last_k = keys[-1]
        self.scope.blockSignals(True)
        self.scope.setCurrentIndex(1 if last_k == "group" else 0)
        self.scope.blockSignals(False)

    def _on_legacy_scope_changed(self, _idx: int) -> None:
        if self._suspend:
            return
        want = "group" if bool(self.scope.currentData()) else "atom"
        if self.mode == "bond":
            self._set_combo_mode(self.atom_mode_combos[1], want)
        elif self.mode == "angle":
            self._set_combo_mode(self.atom_mode_combos[2], want)
        elif self.mode == "dihedral":
            self._set_combo_mode(self.atom_mode_combos[3], want)
        self._update_movable_state()

    def _update_movable_state(self) -> bool:
        keys = self._active_mode_keys()
        exact = bool(self.mode and len(self.picks) == next((n for _, k, n in self.MODES if k == self.mode), 0))
        any_move = any(k != "fixed" for k in keys)
        can_edit = exact and any_move
        self.target.setEnabled(can_edit)
        self._slider.setEnabled(can_edit)
        self.apply_btn.setEnabled(can_edit)
        self._fixed_warn.setVisible(exact and not any_move)
        return can_edit

    def _on_atom_mode_changed(self, _idx: int) -> None:
        if self._suspend:
            return
        self._sync_legacy_scope_from_combos()
        can_edit = self._update_movable_state()
        # 若正在实时拖动预览，则按新选中的固定/移动模式即时重演当前目标值
        if can_edit and getattr(self.vc, "_live_snapshot", None) is not None:
            self._on_target(self.target.value())
        self.adjustSize()

    def position_beside(self, anchor: QWidget) -> None:
        if hasattr(anchor, "kind"):
            from .builder import position_parameter
            position_parameter(self, anchor)
            return
        parent = self.parentWidget()
        if parent is None or anchor.parentWidget() is not parent:
            return
        x = anchor.x() + anchor.width() + 8
        y = anchor.y()
        if x + self.width() > parent.width():
            x = anchor.x()
            y += anchor.height() + 8
        self.move(max(0, min(x, parent.width() - self.width())),
                  max(0, min(y, parent.height() - self.height())))
        self.raise_()

    # ------------------------------------------------------------ 模式控制

    def set_mode(self, key: str | None, *, force_open: bool = False) -> None:
        self._motion.stop()
        self._pending_pos=None
        self.vc._live_cancel()
        if key == "order":
            key = "bond"
        need = next((count for _, mode, count in self.MODES if mode == key), 0)
        selection = self.vc._selected
        if key:
            if not self.mode:
                self._prev_tool_mode = getattr(self.vc, "_tool_mode", "rotate")
            self.vc._place_mode = None
            if self.vc._atom_tool:
                self.vc._cancel_atom_tool()
            if self.vc.gimbal_active():
                self.vc._deactivate_gimbal()
            self.vc._tool_mode = "rotate"
        elif self.mode and getattr(self, "_prev_tool_mode", None):
            self.vc._tool_mode = self._prev_tool_mode
            self._prev_tool_mode = None
        self.mode = key
        if key:
            if len(selection) <= need:
                self.picks = list(selection)
            elif force_open and need > 0:
                self.picks = list(selection[:need])
            else:
                self.picks = []
        else:
            self.picks = []
        self.vc.measure_mode = key
        self.vc.measure_picks = self.picks
        self._reset_default_atom_modes()
        self.setVisible(bool(key))
        self._refresh()
        self.vc._draw_selection()
        self.vc._refresh_builder()
        self.mode_changed.emit(key)

    def pick_atom(self, index, *, keep_empty: bool = False) -> None:
        if index is None and keep_empty:
            return
        self._motion.stop()
        self._pending_pos=None
        self.vc._live_cancel()
        need = next((count for _, mode, count in self.MODES if mode == self.mode), 0)
        if not need:
            return
        if index is None:
            self.picks.clear()
        elif index in self.picks:
            self.picks.remove(index)
        elif len(self.picks) == need:
            self.picks[:] = [index]
        else:
            self.picks.append(index)
        if len(self.picks) == need:
            self._reset_default_atom_modes()
        self._refresh()
        self.vc._draw_selection()
        self.vc._refresh_builder()

    def clear(self) -> None:
        self.picks.clear()
        self.vc.measure_picks = self.picks
        self._refresh()

    def _sync_slider(self, value: float) -> None:
        lo, hi = self._slider_bounds
        if hi <= lo:
            return
        pos = int(round((value - lo) / (hi - lo) * 1000.0))
        self._slider.blockSignals(True)
        self._slider.setValue(max(0, min(1000, pos)))
        self._slider.blockSignals(False)

    def _on_slider(self, pos: int) -> None:
        if self._suspend:
            return
        self._pending_pos=pos
        if not self._slider.isSliderDown():
            self._flush_slider()
        elif not self._motion.isActive():
            self._motion.start()

    def _release_slider(self):
        self._flush_slider()

    def closeEvent(self, event):
        if self.mode:
            self.set_mode(None)
        super().closeEvent(event)

    def _flush_slider(self):
        self._motion.stop()
        pos,self._pending_pos=self._pending_pos,None
        if pos is None:
            return
        if self._suspend or not self.target.isEnabled():
            return
        lo, hi = self._slider_bounds
        self.target.setValue(lo + (hi - lo) * (pos / 1000.0))

    def _apply_bond_order(self, order_val: int | float) -> None:
        if self._suspend or self.mode != "bond" or len(self.picks) != 2:
            return
        i, j = self.picks
        self._flush_slider()
        vc = self.vc
        vc._live_end()
        from .wheel_tools import ORDERS, remember
        chosen = next((f"order:{k}" for k, v in ORDERS.items() if v == order_val), None)
        if chosen:
            remember("order", chosen)
        if float(order_val) <= 1e-6:
            vc._mutate(tr("断键"), lambda: vc.struct.remove_bond(i, j))
        else:
            vc._mutate(tr("改键级"), lambda: vc.struct.set_bond_order(i, j, order_val))
        self._refresh()

    def _update_measurement(self) -> float:
        struct = self.vc.struct
        if self.mode == "dihedral":
            atoms = "–".join(str(i + 1) for i in self.picks)
        else:
            atoms = "–".join(f"{struct.symbol(i)}{i + 1}" for i in self.picks)

        if self.mode == "bond":
            value = struct.distance(*self.picks)
            reading = f"{value:.3f} Å"
        elif self.mode == "angle":
            value = struct.angle(*self.picks)
            reading = f"{value:.2f}°"
        else:
            value = struct.dihedral(*self.picks)
            reading = f"{value:.2f}°"
        text = f"{atoms}  {reading}"
        self.value_lbl.setText(text)
        self.value_lbl.setToolTip(text)
        return value

    def _refresh_atom_mode_rows(self) -> None:
        struct = self.vc.struct
        for r in self._atom_rows:
            r.hide()
        self._axis_row.hide()
        if self.mode == "bond" and len(self.picks) == 2:
            i, j = self.picks
            self._atom_labels[0].setText(f"1  {struct.symbol(i)}{i + 1}")
            self._atom_labels[1].setText(f"2  {struct.symbol(j)}{j + 1}")
            self._atom_rows[0].show()
            self._atom_rows[1].show()
        elif self.mode == "angle" and len(self.picks) == 3:
            i, j, k = self.picks
            self._atom_labels[0].setText(f"1  {struct.symbol(i)}{i + 1}")
            self._atom_labels[1].setText(f"2  {struct.symbol(j)}{j + 1}")
            self._atom_labels[2].setText(f"3  {struct.symbol(k)}{k + 1}")
            self.atom_mode_combos[1].setToolTip(tr("默认作为顶点支点固定；当 1、3 均固定时可沿角平分线移动顶点"))
            self._atom_rows[0].show()
            self._atom_rows[1].show()
            self._atom_rows[2].show()
        elif self.mode == "dihedral" and len(self.picks) == 4:
            i, j, k, l = self.picks
            self._atom_labels[0].setText(f"1  {struct.symbol(i)}{i + 1}")
            self._axis_lbl.setText("2–3")
            self._axis_badge.setText(f"{struct.symbol(j)}{j + 1}–{struct.symbol(k)}{k + 1} · " + tr("旋转轴"))
            self._atom_labels[3].setText(f"4  {struct.symbol(l)}{l + 1}")
            self._atom_rows[0].show()
            self._axis_row.show()
            self._atom_rows[3].show()

    def _refresh(self) -> None:
        label, need = next(((label, n) for label, key, n in self.MODES if key == self.mode), ("", 0))
        exact = bool(need and len(self.picks) == need)
        self.hint.setVisible(not exact)
        self.value_lbl.setVisible(exact)
        self._num_host.setVisible(exact)
        self._order_seg.setVisible(exact and self.mode == "bond")
        self._custom_order_host.setVisible(exact and self.mode == "bond")

        if not exact:
            self.target.setEnabled(False)
            self._slider.setEnabled(False)
            self.apply_btn.setEnabled(False)
            self._fixed_warn.hide()
            if self.mode == "bond":
                label = "键长"
            self.hint.setText(f"{tr(label)} · {len(self.picks)}/{need}" if need else "")
            self.value_lbl.clear()
            self.adjustSize()
            return

        self._refresh_atom_mode_rows()
        self._update_movable_state()
        value = self._update_measurement()
        self._suspend = True
        try:
            if self.mode == "bond":
                self.target.setDecimals(3)
                self.target.setRange(0.2, max(20.0, value + 2.0))
                self.target.setSingleStep(0.01)
                self.target.setSuffix(" Å")
                self._slider_bounds = (max(0.2, value - 1.2), value + 1.8)
                order = self.vc.struct.bond_order(*self.picks)
                idx_ord = self.order.findData(order)
                self.order.blockSignals(True)
                self.order.setCurrentIndex(idx_ord)
                self.order.blockSignals(False)
                seg_key = "15" if (order == 15 or abs(float(order) - 1.5) < 1e-4) else (
                    "0.5" if abs(float(order) - 0.5) < 1e-4 else f"{order:g}"
                )
                self._order_seg.set_current(seg_key, emit=False)
                self.custom_order_spin.setValue(1.5 if order == 15 else float(order))
            elif self.mode == "angle":
                self.target.setDecimals(2)
                self.target.setRange(1.0, 179.0)
                self.target.setSingleStep(0.5)
                self.target.setSuffix(" °")
                self._slider_bounds = (10.0, 179.0)
            else:
                self.target.setDecimals(2)
                self.target.setRange(-180.0, 180.0)
                self.target.setSingleStep(1.0)
                self.target.setSuffix(" °")
                self._slider_bounds = (-180.0, 180.0)
            self.target.setValue(value)
            self._sync_slider(value)
        finally:
            self._suspend = False
        self.adjustSize()

    # ------------------------------------------------------------ 实时编辑

    def _on_target(self, value: float) -> None:
        if self._suspend or not self.mode or not self.target.isEnabled():
            return
        self._sync_slider(value)
        vc = self.vc
        if self.mode == "bond" and len(self.picks) == 2:
            i, j = self.picks
            m1 = str(self.atom_mode_combos[0].currentData() or "fixed")
            m2 = str(self.atom_mode_combos[1].currentData() or "fixed")
            vc._live_apply(lambda: vc.struct.set_distance(i, j, value, mode_i=m1, mode_j=m2))
        elif self.mode == "angle" and len(self.picks) == 3:
            i, j, k = self.picks
            m1 = str(self.atom_mode_combos[0].currentData() or "fixed")
            m2 = str(self.atom_mode_combos[1].currentData() or "fixed")
            m3 = str(self.atom_mode_combos[2].currentData() or "fixed")
            vc._live_apply(lambda: vc.struct.set_angle(i, j, k, value, mode_i=m1, mode_j=m2, mode_k=m3))
        elif self.mode == "dihedral" and len(self.picks) == 4:
            i, j, k, l = self.picks
            m1 = str(self.atom_mode_combos[0].currentData() or "fixed")
            m4 = str(self.atom_mode_combos[3].currentData() or "fixed")
            vc._live_apply(lambda: vc.struct.set_dihedral(i, j, k, l, value, mode_i=m1, mode_l=m4))
        if self.target.isEnabled():
            self._update_measurement()

    def _commit(self) -> None:
        self._flush_slider()
        vc = self.vc
        vc._live_end(commit=True)
        self.clear()
        vc._draw_selection()
        vc.canvas.native.setFocus()
