# -*- coding: utf-8 -*-
"""display.canvas_hud —— 3D 画布顶部居中浮动胶囊工具条。

承载画布级通用操作（点选/框选/套索 | 隐藏/全部显示 | 编辑撤销/重做 | 重置视图 | 选中计数），
使“一个工具只出现一次”，替代原底部选区条并大幅精简左侧建模抽屉。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from core import ui_tokens as T
from .ui_kit import IconButton, apply_shadow, draw_line_icon, make_font


def _v_divider(parent: QWidget) -> QFrame:
    line = QFrame(parent)
    line.setFixedSize(1, 18)
    line.setStyleSheet(f"background: {T.LINE}; border: none;")
    return line


class CanvasHud(QFrame):
    """悬浮于 3D 画布顶部居中的高阶工具胶囊（查看与建模共用）。"""

    mode_selected = Signal(str)       # "rotate" | "box" | "lasso"
    hide_requested = Signal()
    unhide_requested = Signal()
    undo_requested = Signal()
    redo_requested = Signal()
    reset_view_requested = Signal()

    _TOP_OFFSET = 12

    def __init__(self, parent: QWidget | None = None, *, edit_mode: bool = False):
        super().__init__(parent)
        self.setObjectName("canvasHud")
        self.setFixedHeight(T.HUD_H)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            f"QFrame#canvasHud {{"
            f"  background: rgba(255, 255, 255, 246);"
            f"  border: 1px solid {T.LINE_STRONG};"
            f"  border-bottom: 2px solid #D9DFE8;"
            f"  border-radius: {T.RADIUS_POPOVER}px;"
            f"}}"
        )

        row = QHBoxLayout(self)
        row.setContentsMargins(6, 4, 6, 4)
        row.setSpacing(3)

        # 1. 选择模式（互斥）
        self.tools: dict[str, IconButton] = {}
        mode_specs = (
            ("rotate", "cursor", "点选 / 旋转 — 单击选原子，左键拖动旋转视角"),
            ("box", "box_select", "方框选择 — 拖动框选原子（Ctrl 追加）"),
            ("lasso", "lasso", "套索选择 — 自由圈选原子（Ctrl 追加）"),
        )
        for key, icon_name, tip in mode_specs:
            btn = IconButton(draw_line_icon(icon_name, 17, T.TEXT_2), tip, self, size=28)
            btn.setCheckable(True)
            btn.setIconSize(QSize(17, 17))
            btn.clicked.connect(lambda _=False, k=key: self.mode_selected.emit(k))
            self.tools[key] = btn
            row.addWidget(btn)

        row.addSpacing(2)
        row.addWidget(_v_divider(self))
        row.addSpacing(2)

        # 2. 可见性控制
        self.btn_hide = IconButton(
            draw_line_icon("eye_off", 17, T.TEXT_2), "隐藏所选原子 (Ctrl+H)", self, size=28
        )
        self.btn_hide.clicked.connect(self.hide_requested.emit)
        row.addWidget(self.btn_hide)

        self.btn_unhide = IconButton(
            draw_line_icon("eye", 17, T.TEXT_2), "显示全部原子 (Ctrl+Shift+H)", self, size=28
        )
        self.btn_unhide.clicked.connect(self.unhide_requested.emit)
        row.addWidget(self.btn_unhide)

        # 3. 历史（仅编辑模式可见）
        self._hist_sep = _v_divider(self)
        row.addSpacing(2)
        row.addWidget(self._hist_sep)
        row.addSpacing(2)

        self.btn_undo = IconButton(
            draw_line_icon("undo", 17, T.TEXT_2), "撤销 (Ctrl+Z)", self, size=28
        )
        self.btn_undo.clicked.connect(self.undo_requested.emit)
        row.addWidget(self.btn_undo)

        self.btn_redo = IconButton(
            draw_line_icon("redo", 17, T.TEXT_2), "重做 (Ctrl+Y)", self, size=28
        )
        self.btn_redo.clicked.connect(self.redo_requested.emit)
        row.addWidget(self.btn_redo)

        # 4. 视图重置
        row.addSpacing(2)
        row.addWidget(_v_divider(self))
        row.addSpacing(2)

        self.btn_reset = IconButton(
            draw_line_icon("reset_view", 17, T.TEXT_2), "重置视角", self, size=28
        )
        self.btn_reset.clicked.connect(self.reset_view_requested.emit)
        row.addWidget(self.btn_reset)

        # 5. 选中计数胶囊（count 属性兼容旧 SelectionTools 测试契约）
        self._count_sep = _v_divider(self)
        row.addWidget(self._count_sep)

        self.count = QLabel("已选 0", self)
        self.count.setObjectName("hudCountBadge")
        self.count.setFont(make_font(T.FONT_CAPTION, 600))
        self.count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count.setStyleSheet(
            f"QLabel#hudCountBadge {{"
            f"  background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
            f"  border-radius: 10px; padding: 2px 9px; margin-left: 2px;"
            f"}}"
        )
        row.addWidget(self.count)

        self._host: QWidget | None = None
        self.set_edit_mode(edit_mode)
        self.sync("rotate", 0, hidden_count=0, can_undo=False, can_redo=False)
        if parent is not None:
            self.attach_to(parent)

    def attach_to(self, host: QWidget) -> None:
        """将 HUD 挂载到指定画布（或其容器）并监听尺寸变化，自动顶部居中。"""
        if self._host is not None and self._host is not host:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
        self._host = host
        self.setParent(host)
        host.installEventFilter(self)
        self.reposition()
        self.show()
        self.raise_()

    def detach(self, fallback_parent: QWidget | None = None) -> None:
        """在宿主画布销毁前安全摘离，避免随父控件被释放。"""
        if self._host is not None:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
            self._host = None
        self.hide()
        self.setParent(fallback_parent)

    def reposition(self) -> None:
        host = self._host or self.parentWidget()
        if host is None:
            return
        self.adjustSize()
        w = self.sizeHint().width()
        x = max(8, (host.width() - w) // 2)
        self.setGeometry(x, self._TOP_OFFSET, w, T.HUD_H)
        self.raise_()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._host and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.reposition()
        return super().eventFilter(obj, event)

    def set_edit_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._hist_sep.setVisible(enabled)
        self.btn_undo.setVisible(enabled)
        self.btn_redo.setVisible(enabled)
        self.reposition()

    def sync(
        self,
        mode: str,
        count: int,
        *,
        hidden_count: int = 0,
        can_undo: bool = False,
        can_redo: bool = False,
    ) -> None:
        for key, btn in self.tools.items():
            active = (key == mode)
            btn.blockSignals(True)
            btn.setChecked(active)
            btn.blockSignals(False)
            icon_name = {"rotate": "cursor", "box": "box_select", "lasso": "lasso"}[key]
            btn.setIcon(draw_line_icon(icon_name, 17, T.ACCENT if active else T.TEXT_2))
        self.btn_hide.setEnabled(count > 0)
        self.btn_unhide.setEnabled(hidden_count > 0)
        self.btn_undo.setEnabled(bool(can_undo))
        self.btn_redo.setEnabled(bool(can_redo))
        self.count.setText(f"已选 {count}")
        show_badge = count > 0
        self._count_sep.setVisible(show_badge)
        self.count.setVisible(show_badge)
        self.reposition()
