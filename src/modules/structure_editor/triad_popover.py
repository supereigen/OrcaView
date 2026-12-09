# -*- coding: utf-8 -*-
"""structure_editor.triad_popover —— 万向节双击原位精确数值输入浮窗。

支持 4 类紧凑原位输入：
- 单轴平移箭头（X/Y/Z）：单行 Δ (Å)，↑/↓ 步进 ±0.1 Å
- 局部旋转圆弧 / 外围旋转环：单行 Δθ (°)，↑/↓ 步进 ±5°
- 双轴平面扇形翼（XY/YZ/XZ）：双栏 ΔU / ΔV (Å)，Tab 切换，↑/↓ 步进 ±0.1 Å
- 中心枢轴原点球：三坐标输入 + 模式切换（相对位移 ΔX/ΔY/ΔZ vs 目标绝对坐标 X/Y/Z）

所有改动均基于初始快照 coords_0 实时预览；Enter 提交单条 Undo，Esc 或点空白回滚。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QLocale, QPoint, Qt, Signal
from PySide6.QtGui import QDoubleValidator, QFont
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)


class _NumericLineEdit(QLineEdit):
    """支持 ↑/↓ 按化学步长微调、Enter 提交、Esc 取消、Tab 顺畅切换的紧凑数值框。"""

    step_triggered = Signal(float)
    commit_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, *, step: float, decimals: int, min_val: float, max_val: float,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._step = float(step)
        self._decimals = int(decimals)
        self._min_val = float(min_val)
        self._max_val = float(max_val)
        val = QDoubleValidator(self._min_val, self._max_val, max(4, decimals + 2), self)
        val.setLocale(QLocale.c())
        val.setNotation(QDoubleValidator.Notation.StandardNotation)
        self.setValidator(val)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        f = QFont("Consolas", 9)
        f.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(f)
        self.setFixedHeight(25)
        self.setMinimumWidth(72)

    def numeric_value(self) -> float | None:
        txt = self.text().strip().replace("+", "")
        if not txt or txt in ("-", ".", "-."):
            return 0.0
        try:
            v = float(txt)
        except ValueError:
            return None
        return max(self._min_val, min(self._max_val, v))

    def set_numeric(self, value: float, *, select_all: bool = False) -> None:
        if abs(value) < 0.5 * (10.0 ** -(self._decimals + 2)):
            value = 0.0
        self.blockSignals(True)
        self.setText(f"{value:.{self._decimals}f}")
        self.blockSignals(False)
        if select_all:
            self.selectAll()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit_requested.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            cur = self.numeric_value()
            if cur is None:
                cur = 0.0
            mult = 1.0 if key == Qt.Key.Key_Up else -1.0
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                mult *= 5.0
            nxt = max(self._min_val, min(self._max_val, cur + mult * self._step))
            self.set_numeric(nxt, select_all=True)
            self.textChanged.emit(self.text())
            event.accept()
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy == 0:
            return
        cur = self.numeric_value()
        if cur is None:
            cur = 0.0
        mult = 1.0 if dy > 0 else -1.0
        nxt = max(self._min_val, min(self._max_val, cur + mult * self._step))
        self.set_numeric(nxt, select_all=True)
        self.textChanged.emit(self.text())
        event.accept()


class TriadInlinePopover(QFrame):
    """双击万向节子部件弹出的轻量级原位数值输入浮窗。"""

    preview_changed = Signal(dict)   # {"kind": ..., "axis": ..., "values": (...), "abs_mode": bool}
    committed = Signal(dict)
    cancelled = Signal()

    def __init__(
        self,
        parent: QWidget,
        *,
        kind: str,
        axis: int,
        anchor_px: tuple[float, float],
        axis_labels: tuple[str, str, str] = ("X", "Y", "Z"),
        pivot_world: tuple[float, float, float] = (0.0, 0.0, 0.0),
        alt_pivot_only: bool = False,
        initial_text: str | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("triadInlinePopover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._kind = kind
        self._axis = int(axis)
        self._pivot0 = tuple(float(v) for v in pivot_world)
        self._abs_mode = False
        self._alt_pivot_only = bool(alt_pivot_only)
        self._initial_text = (initial_text or "").strip()
        self._finished = False
        self._edits: list[_NumericLineEdit] = []
        self._field_labels: list[QLabel] = []
        self._mode_btns: dict[bool, QPushButton] = {}

        self.setStyleSheet(
            "QFrame#triadInlinePopover {"
            "  background: rgba(255, 255, 255, 248);"
            "  border: 1.5px solid #26A8E8;"
            "  border-radius: 9px;"
            "}"
            "QFrame#triadInlinePopover QLabel {"
            "  color: #334155; background: transparent; border: none;"
            "  font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 8.5pt;"
            "}"
            "QFrame#triadInlinePopover QLabel#popTitle {"
            "  color: #0F172A; font-weight: 600; font-size: 8.5pt;"
            "}"
            "QFrame#triadInlinePopover QLabel#popUnit {"
            "  color: #64748B; font-size: 8.5pt; font-weight: 600;"
            "}"
            "QFrame#triadInlinePopover QLineEdit {"
            "  background: #F8FAFC; color: #0F172A;"
            "  border: 1px solid #CBD5E1; border-radius: 5px;"
            "  padding: 1px 6px; selection-background-color: #26A8E8;"
            "  selection-color: #FFFFFF;"
            "}"
            "QFrame#triadInlinePopover QLineEdit:focus {"
            "  background: #FFFFFF; border: 1.5px solid #26A8E8;"
            "}"
            "QPushButton#modeTab {"
            "  background: #F1F5F9; color: #475569; border: 1px solid #E2E8F0;"
            "  border-radius: 4px; padding: 2px 8px; font-size: 8pt;"
            "}"
            "QPushButton#modeTab:checked {"
            "  background: #1D6FD6; color: #FFFFFF; border-color: #1D6FD6; font-weight: 600;"
            "}"
            "QPushButton#popOk {"
            "  background: #1D6FD6; color: #FFFFFF; border: none;"
            "  border-radius: 5px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600;"
            "}"
            "QPushButton#popOk:hover { background: #175BB3; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(9, 7, 9, 7)
        root.setSpacing(6)

        prefix = "枢轴 " if self._alt_pivot_only else ""
        if kind == "translate":
            lbl_name = axis_labels[axis]
            row = QHBoxLayout()
            row.setSpacing(5)
            tl = QLabel(f"{prefix}Δ{lbl_name}", self)
            tl.setObjectName("popTitle")
            ed = self._make_edit(0.0, step=0.1, decimals=2, min_v=-9999.0, max_v=9999.0)
            unit = QLabel("Å", self)
            unit.setObjectName("popUnit")
            row.addWidget(tl)
            row.addWidget(ed)
            row.addWidget(unit)
            row.addWidget(self._make_ok_btn())
            root.addLayout(row)
        elif kind in ("rotate", "view_rotate"):
            if kind == "view_rotate":
                title = f"{prefix}视轴旋转"
            else:
                u_i, v_i = (axis + 1) % 3, (axis + 2) % 3
                title = f"{prefix}{axis_labels[u_i]}{axis_labels[v_i]} (绕{axis_labels[axis]})"
            row = QHBoxLayout()
            row.setSpacing(5)
            tl = QLabel(title, self)
            tl.setObjectName("popTitle")
            ed = self._make_edit(0.0, step=5.0, decimals=1, min_v=-3600.0, max_v=3600.0)
            unit = QLabel("°", self)
            unit.setObjectName("popUnit")
            row.addWidget(tl)
            row.addWidget(ed)
            row.addWidget(unit)
            row.addWidget(self._make_ok_btn())
            root.addLayout(row)
        elif kind == "plane":
            u_i, v_i = (axis + 1) % 3, (axis + 2) % 3
            hdr = QLabel(f"{prefix}{axis_labels[u_i]}{axis_labels[v_i]} 平面平移 (Å)", self)
            hdr.setObjectName("popTitle")
            root.addWidget(hdr)
            row = QHBoxLayout()
            row.setSpacing(5)
            for idx_ax in (u_i, v_i):
                lb = QLabel(f"Δ{axis_labels[idx_ax]}", self)
                ed = self._make_edit(0.0, step=0.1, decimals=2, min_v=-9999.0, max_v=9999.0)
                ed.setFixedWidth(68)
                row.addWidget(lb)
                row.addWidget(ed)
            row.addWidget(self._make_ok_btn())
            root.addLayout(row)
        else:
            # 中心枢轴原点球：相对位移 ΔX/ΔY/ΔZ vs 目标绝对坐标 X/Y/Z
            top = QHBoxLayout()
            top.setSpacing(4)
            btn_rel = QPushButton("相对位移 (Δ)", self)
            btn_abs = QPushButton("绝对坐标", self)
            for is_abs, btn in ((False, btn_rel), (True, btn_abs)):
                btn.setObjectName("modeTab")
                btn.setCheckable(True)
                btn.setChecked(not is_abs)
                btn.clicked.connect(lambda _=False, m=is_abs: self.set_abs_mode(m))
                top.addWidget(btn)
                self._mode_btns[is_abs] = btn
            top.addStretch(1)
            unit = QLabel("Å", self)
            unit.setObjectName("popUnit")
            top.addWidget(unit)
            root.addLayout(top)

            row = QHBoxLayout()
            row.setSpacing(5)
            for nm in ("X", "Y", "Z"):
                lb = QLabel(f"Δ{nm}", self)
                lb.setObjectName("popTitle")
                self._field_labels.append(lb)
                ed = self._make_edit(0.0, step=0.1, decimals=2, min_v=-9999.0, max_v=9999.0)
                ed.setFixedWidth(64)
                row.addWidget(lb)
                row.addWidget(ed)
            row.addWidget(self._make_ok_btn())
            root.addLayout(row)

        # Tab 键顺序
        for a, b in zip(self._edits, self._edits[1:]):
            self.setTabOrder(a, b)

        self.adjustSize()
        self.position_near(anchor_px)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

        # 若由聚焦期直接敲击数字 / + / - / . 唤起，将该字符作为首个输入框的初始输入内容
        if self._initial_text and self._edits:
            first_ed = self._edits[0]
            first_ed.blockSignals(True)
            first_ed.setText(self._initial_text)
            first_ed.blockSignals(False)

        self.show()
        self.raise_()

    def focus_initial(self) -> None:
        """在调用方完成引用登记后再转移焦点，避免触发临时 W 模式的 FocusOut 中断。"""
        if self._edits:
            ed = self._edits[0]
            ed.setFocus(Qt.FocusReason.PopupFocusReason)
            if self._initial_text:
                ed.deselect()
                ed.setCursorPosition(len(ed.text()))
            else:
                ed.selectAll()

    def _make_edit(self, init_val: float, *, step: float, decimals: int,
                   min_v: float, max_v: float) -> _NumericLineEdit:
        ed = _NumericLineEdit(step=step, decimals=decimals, min_val=min_v, max_val=max_v, parent=self)
        ed.set_numeric(init_val)
        ed.textChanged.connect(self._emit_preview)
        ed.commit_requested.connect(self.commit)
        ed.cancel_requested.connect(self.cancel)
        self._edits.append(ed)
        return ed

    def _make_ok_btn(self) -> QPushButton:
        btn = QPushButton("✓", self)
        btn.setObjectName("popOk")
        btn.setFixedSize(26, 25)
        btn.setToolTip("应用 (Enter)")
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.clicked.connect(self.commit)
        return btn

    def set_abs_mode(self, abs_mode: bool) -> None:
        abs_mode = bool(abs_mode)
        if abs_mode == self._abs_mode or self._kind != "free":
            for m, b in self._mode_btns.items():
                b.setChecked(m == self._abs_mode)
            return
        cur_vals = self.current_values()
        if cur_vals is None:
            cur_vals = (0.0, 0.0, 0.0) if not self._abs_mode else self._pivot0
        if abs_mode:
            # 相对 -> 绝对：target = pivot0 + delta
            converted = tuple(self._pivot0[i] + cur_vals[i] for i in range(3))
            names = ("X", "Y", "Z")
        else:
            # 绝对 -> 相对：delta = target - pivot0
            converted = tuple(cur_vals[i] - self._pivot0[i] for i in range(3))
            names = ("ΔX", "ΔY", "ΔZ")
        self._abs_mode = abs_mode
        for m, b in self._mode_btns.items():
            b.setChecked(m == self._abs_mode)
        for lb, nm in zip(self._field_labels, names):
            lb.setText(nm)
        for ed, val in zip(self._edits, converted):
            ed.set_numeric(val)
        if self._edits:
            self._edits[0].setFocus()
            self._edits[0].selectAll()
        self._emit_preview()

    def current_values(self) -> tuple[float, ...] | None:
        vals: list[float] = []
        for ed in self._edits:
            v = ed.numeric_value()
            if v is None:
                return None
            vals.append(v)
        return tuple(vals)

    def payload(self) -> dict | None:
        vals = self.current_values()
        if vals is None:
            return None
        return {
            "kind": self._kind,
            "axis": self._axis,
            "values": vals,
            "abs_mode": self._abs_mode,
            "alt_pivot_only": self._alt_pivot_only,
        }

    def _emit_preview(self, *_a) -> None:
        if self._finished:
            return
        p = self.payload()
        if p is not None:
            self.preview_changed.emit(p)

    def position_near(self, anchor_px: tuple[float, float]) -> None:
        host = self.parentWidget()
        if host is None:
            return
        self.adjustSize()
        ax, ay = float(anchor_px[0]), float(anchor_px[1])
        x = int(round(ax + 16))
        y = int(round(ay - self.height() * 0.5))
        if x + self.width() + 8 > host.width():
            x = int(round(ax - self.width() - 16))
        x = max(8, min(x, max(8, host.width() - self.width() - 8)))
        y = max(8, min(y, max(8, host.height() - self.height() - 8)))
        self.move(QPoint(x, y))

    def _cleanup(self) -> None:
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:  # noqa: BLE001
                pass
        self.hide()
        self.deleteLater()

    def commit(self) -> None:
        if self._finished:
            return
        p = self.payload()
        self._finished = True
        self._cleanup()
        if p is not None:
            self.committed.emit(p)
        else:
            self.cancelled.emit()

    def cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self._cleanup()
        self.cancelled.emit()

    def eventFilter(self, watched, event) -> bool:
        if self._finished:
            return False
        et = event.type()
        if et == QEvent.Type.MouseButtonPress:
            if isinstance(watched, QWidget) and (watched is self or self.isAncestorOf(watched)):
                return False
            self.cancel()
            return False
        if et == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel()
            return True
        return False
