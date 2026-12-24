# -*- coding: utf-8 -*-
"""structure_viewer.panel —— 右侧控制面板（Qt 部件，纯 UI 不含业务）。

设计遵循“行为活化能极小化”（任务书 v1.2 第 2 节）：
- 默认面板只放马上会用的东西（显示开关、测量、元素图例）；
- 渲染精度属于“有需要的人自会去找”的信息 → 收进默认折叠的高级设置。
- 浅色主题：跟随电脑默认的白色，不让用户适应软件。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core.elements import lookup

# ---- 现代浅色主题（与 app/theme.py 同一套色值；模块不 import app，故复制常量） ----
BG = "#F6F7F9"
BG_2 = "#FFFFFF"
BORDER = "#E4E7EC"
BORDER_STRONG = "#D0D5DD"
TXT = "#101828"
TXT_DIM = "#667085"
ACCENT = "#2563EB"
ACCENT_SOFT = "#EAF0FE"

QUALITY_ORDER = ["balanced", "high", "ultra", "extreme"]
QUALITY_LABEL = {"balanced": "流畅", "high": "标准", "ultra": "高清", "extreme": "极致"}
QUALITY_HINT = {
    "balanced": "320 面/原子",
    "high": "1,280 面/原子（默认）",
    "ultra": "5,120 面/原子",
    "extreme": "20,480 面/原子",
}


def _card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    frame.setStyleSheet(
        f"QFrame#card {{ background: {BG_2}; border: 1px solid {BORDER};"
        " border-radius: 12px; }")
    box = QVBoxLayout(frame)
    box.setContentsMargins(14, 12, 14, 13)
    box.setSpacing(7)
    return frame, box


def _h2(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet(
        f"color: {TXT}; font-size: 12px; font-weight: 600; border: none;")
    return lab


def _dim(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet(f"color: {TXT_DIM}; font-size: 11px; border: none;")
    lab.setWordWrap(True)
    return lab


from core.i18n import attach_retranslator, tr


class StructurePanel(QWidget):
    """右侧面板。只发信号，不干活。"""

    qualityChanged = Signal(str)     # 新档位名
    labelsToggled = Signal(bool)     # 原子标签开/关
    resetViewRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"background: {BG}; color: {TXT};")
        self.setMinimumWidth(240)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # 老板要求（v1.35）：去掉「显示」「测量」「元素图例」三个框框，主界面纯净；
        # 只保留默认折叠的「渲染精度」。原子标签/复位视角走右键菜单，选中原子信息走底部状态栏。

        # -- 高级：网格质量（默认折叠——不必要的信息不展示） --
        self._adv_toggle = QPushButton(tr("高级设置 ▸"))
        self._adv_toggle.setCursor(Qt.PointingHandCursor)
        self._adv_toggle.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {TXT_DIM}; font-size: 11px; padding: 2px 4px; text-align: left; }}"
            f"QPushButton:hover {{ color: {ACCENT}; }}")
        self._adv_toggle.clicked.connect(self._toggle_advanced)
        root.addWidget(self._adv_toggle)

        self._adv_frame, adv_box = _card()
        adv_box.addWidget(_h2(tr("渲染精度")))
        self._quality_hint = _dim(tr(QUALITY_HINT["high"]))
        adv_box.addWidget(self._quality_hint)
        row = QHBoxLayout()
        row.setSpacing(6)
        self._q_buttons: dict[str, QPushButton] = {}
        self._q_group = QButtonGroup(self)
        for name in QUALITY_ORDER:
            btn = QPushButton(tr(QUALITY_LABEL[name]))
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background: {BG_2}; border: 1px solid {BORDER_STRONG}; color: {TXT_DIM}; border-radius: 8px; padding: 5px 0; font-size: 11px; }}"
                f"QPushButton:hover {{ background: #F3F6FC; border-color: #B9C6DB; color: {TXT}; }}"
                f"QPushButton:checked {{ background: {ACCENT}; color: #FFFFFF; border-color: {ACCENT}; font-weight: 600; }}")
            btn.clicked.connect(lambda _=False, n=name: self._on_quality(n))
            self._q_group.addButton(btn)
            self._q_buttons[name] = btn
            row.addWidget(btn)
        adv_box.addLayout(row)
        self._q_buttons["high"].setChecked(True)
        self._adv_frame.hide()          # 默认折叠
        root.addWidget(self._adv_frame)

        root.addStretch(1)
        attach_retranslator(self)

    def on_language_changed(self):
        self._adv_toggle.setText(tr("高级设置 ▸") if self._adv_frame.isHidden() else tr("高级设置 ▾"))
        for key, button in self._q_buttons.items():
            button.setText(tr(QUALITY_LABEL[key]))
            if button.isChecked():
                self._quality_hint.setText(tr(QUALITY_HINT[key]))

    # ------------------------------------------------------------ 对外

    def set_quality(self, name: str) -> None:
        if name in self._q_buttons:
            self._q_buttons[name].setChecked(True)
            self._quality_hint.setText(tr(QUALITY_HINT[name]))

    def show_selection(self, text: str) -> None:
        # 测量框已移除（v1.35）：选中原子信息改由 app 壳写底部状态栏
        pass

    def set_elements(self, symbols: list[str]) -> None:
        # 元素图例框已移除（v1.35）
        pass

    # ------------------------------------------------------------ 内部

    def _toggle_advanced(self):
        visible = self._adv_frame.isHidden()
        self._adv_frame.setVisible(visible)
        self._adv_toggle.setText(tr("高级设置 ▾") if visible else tr("高级设置 ▸"))

    def _on_quality(self, name: str):
        self._quality_hint.setText(tr(QUALITY_HINT[name]))
        self.qualityChanged.emit(name)
