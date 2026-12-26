# -*- coding: utf-8 -*-
"""job_runner.ui —— 极简高级科研风 ORCA 实时作业监控台。

设计要点（Dieter Rams × Swiss Lab × Linear Minimal）：
- 克制统一的精密实验室浅色语言：纯净白顶栏与浅雾灰画布（`#F4F6F9`）、细发丝边框白卡、
  无多余彩条装饰，聚焦瑞士双层等宽数值排版与高信噪比实时曲线；
- 统一出版级收敛墨色体系：总能量用静谧钴蓝，五项几何收敛指标统一深岩蓝灰，
  翠绿专用于收敛达标（`YES` / 阈值线），琥珀专用于未收敛提示（`NO`）；
- 默认始终进入「几何优化」2×3 六联实时收敛视图，支持跨 6 图与「SCF 迭代」同步选步；
- 「实时日志」内置类 IDE 语义代码高亮（输入指令、章节标题、指标键、数值/单位、算法切换、
  收敛里程碑与告警/错误），清晰易读且不增冗余结构。
"""
from __future__ import annotations

from collections import deque
import os
import re
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QIcon, QKeySequence, QShortcut,
    QSyntaxHighlighter, QTextCharFormat, QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QSizePolicy, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from core import settings, ui_tokens as T
from core.i18n import attach_retranslator, get_language, option_text, tr
from core.tasks import run_in_background

from . import runner
from .units import ENERGY, SYMBOL, coordinate_unit, difference, fmt, ratio
from html import escape
from .remote_ui import RemoteMonitorMixin
from .charts import (
    COL_AMBER, COL_BLUE, COL_EMERALD, COL_GRAPHITE, COL_INDIGO, COL_ROSE,
    COL_SKY, COL_SLATE, COL_TEAL, COL_VIOLET, EnergyPlot, MemoryModulePlot,
    OptMetricPlot, ProfileLinePlot, ResourceLinePlot, ScfSinglePlot,
    DisplacementMap, StickSpectrumPlot, ThresholdMetricPlot, make_nav_icon,
)
from .parser import OutMonitor, local_hints
from .task_status import format_elapsed as _fmt_elapsed, format_runtime as _fmt_orca_runtime


_MON_QSS = f"""
QMainWindow#jobMonitorWindow {{
    background: {T.CHROME};
}}
QWidget#jmRoot {{
    background: {T.CHROME};
}}
QFrame#jmHeader {{
    background: {T.SURFACE};
    border: none;
    border-bottom: 1px solid {T.LINE};
}}
QFrame#jmFooter {{
    background: {T.SURFACE};
    border: none;
    border-top: 1px solid {T.LINE};
}}
QFrame#jmCard {{
    background: {T.SURFACE};
    border: 1px solid {T.LINE};
    border-radius: 10px;
}}
QFrame#jmHairline {{
    background: {T.BORDER_SUBTLE};
    border: none;
}}
QFrame#jmNavTrack {{
    background: {T.CHROME};
    border: 1px solid {T.LINE};
    border-radius: 9px;
}}
QPushButton#jmNavBtn {{
    background: transparent;
    color: {T.TEXT_MUTED};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 13px;
    font-size: 9.5pt;
    font-weight: 500;
}}
QPushButton#jmNavBtn[compact="true"] {{
    padding: 4px 7px;
}}
QPushButton#jmNavBtn:hover {{
    color: {T.TEXT};
    background: rgba(255, 255, 255, 0.72);
}}
QPushButton#jmNavBtn:checked {{
    background: {T.SURFACE};
    color: {T.TEXT};
    font-weight: 600;
    border: 1px solid {T.LINE_STRONG};
}}
QFrame#jmMiniTrack {{
    background: {T.CHROME};
    border: 1px solid {T.LINE};
    border-radius: 6px;
}}
QPushButton#jmSubPill {{
    background: transparent;
    color: {T.TEXT_MUTED};
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 1px 7px;
    font-size: 8.5pt;
    font-weight: 500;
}}
QPushButton#jmSubPill:hover {{
    color: {T.TEXT};
    background: rgba(255, 255, 255, 0.72);
}}
QPushButton#jmSubPill:checked {{
    background: {T.SURFACE};
    color: {T.TEXT};
    border: 1px solid {T.LINE_STRONG};
    font-weight: 600;
}}
QPushButton#jmStepChip {{
    background: {T.CHROME};
    color: {T.TEXT};
    border: 1px solid {T.LINE_STRONG};
    border-radius: 11px;
    padding: 0px 9px;
    font-size: 8.5pt;
    font-weight: 600;
}}
QPushButton#jmStepChip:hover {{
    background: {T.PRESSED};
    border-color: {T.TEXT_3};
}}
QPushButton#jmPrimaryBtn {{
    background: {T.SURFACE};
    color: {T.TEXT};
    border: 1px solid {T.LINE_STRONG};
    border-radius: 7px;
    padding: 4px 11px;
    font-size: 8.5pt;
    font-weight: 600;
}}
QPushButton#jmPrimaryBtn[compact="true"] {{
    padding: 4px 7px;
}}
QPushButton#jmPrimaryBtn:hover:enabled {{
    background: {T.CHROME};
    border-color: {T.TEXT_3};
}}
QPushButton#jmPrimaryBtn:disabled {{
    background: {T.SURFACE_SUNKEN};
    border-color: {T.LINE};
    color: {T.TEXT_3};
}}
QPushButton#jmDangerBtn {{
    background: {T.DANGER_SOFT};
    color: {T.DANGER};
    border: 1px solid {T.DANGER_BORDER};
    border-radius: 7px;
    padding: 4px 10px;
    font-size: 8.5pt;
    font-weight: 600;
}}
QPushButton#jmDangerBtn[compact="true"] {{
    padding: 4px 7px;
}}
QPushButton#jmDangerBtn:hover:enabled {{
    background: {T.DANGER_HOVER};
    border-color: {T.DANGER};
}}
QPushButton#jmDangerBtn:disabled {{
    background: {T.SURFACE_SUNKEN};
    color: {T.TEXT_3};
    border-color: {T.LINE};
}}
QPushButton#jmHeaderGhostBtn {{
    background: {T.SURFACE};
    color: {T.TEXT};
    border: 1px solid {T.LINE_STRONG};
    border-radius: 7px;
    padding: 4px 10px;
    font-size: 8.5pt;
    font-weight: 500;
}}
QPushButton#jmHeaderGhostBtn[compact="true"] {{
    padding: 4px 7px;
}}
QPushButton#jmHeaderGhostBtn:checked {{
    background: {T.SUCCESS_SOFT};
    color: {T.SUCCESS_HOVER};
    border: 1px solid rgb(110, 231, 183);
    font-weight: 600;
}}
QPushButton#jmHeaderGhostBtn:checked:hover:enabled {{
    background: rgb(209, 250, 229);
    color: {T.SUCCESS_HOVER};
    border-color: {T.SUCCESS};
}}
QPushButton#jmHeaderGhostBtn:hover:enabled {{
    background: {T.CHROME};
    border-color: {T.TEXT_3};
    color: {T.TEXT};
}}
QPushButton#jmHeaderGhostBtn:disabled {{
    color: {T.TEXT_3};
    background: {T.SURFACE_SUNKEN};
    border-color: {T.LINE};
}}
QPushButton#jmHeaderIconBtn {{
    background: {T.SURFACE};
    color: {T.TEXT_2};
    border: 1px solid {T.LINE_STRONG};
    border-radius: 7px;
    padding: 0px;
}}
QPushButton#jmHeaderIconBtn:hover:enabled {{
    background: {T.CHROME};
    border-color: {T.TEXT_3};
}}
QPushButton#jmGhostBtn {{
    background: {T.SURFACE};
    color: {T.TEXT_2};
    border: 1px solid {T.LINE_STRONG};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 8.5pt;
    font-weight: 500;
}}
QPushButton#jmGhostBtn:hover:enabled {{
    background: {T.CHROME};
    border-color: {T.TEXT_3};
    color: {T.TEXT};
}}
QPushButton#jmGhostBtn:disabled {{
    color: {T.TEXT_3};
    background: {T.SURFACE_SUNKEN};
    border-color: {T.LINE};
}}
QPushButton#jmMiniStep {{
    background: {T.SURFACE};
    color: {T.TEXT_2};
    border: 1px solid {T.LINE};
    border-radius: 4px;
    padding: 0px 6px;
    font-size: 8.5pt;
    font-weight: 600;
}}
QPushButton#jmMiniStep:hover:enabled {{
    background: {T.CHROME};
    color: {T.TEXT};
    border-color: {T.LINE_STRONG};
}}
QPushButton#jmMiniStep:disabled {{
    background: transparent;
    color: {T.LINE_STRONG};
    border-color: transparent;
}}
QTableWidget#jmTable {{
    color: {T.TEXT};
    background: {T.SURFACE};
    border: 1px solid {T.BORDER_SUBTLE};
    border-radius: 6px;
    gridline-color: {T.CHROME};
    font-size: 8.5pt;
    selection-background-color: {T.CHROME};
    selection-color: {T.TEXT};
}}
QTableWidget#jmTable QHeaderView::section {{
    background: {T.SURFACE_SUNKEN};
    color: {T.TEXT_MUTED};
    border: none;
    border-bottom: 1px solid {T.LINE};
    padding: 5px 8px;
    font-size: 8.5pt;
    font-weight: 600;
}}
QPlainTextEdit#jmLog {{
    background: {T.SURFACE};
    color: {T.TEXT};
    border: none;
    border-bottom-left-radius: 9px;
    border-bottom-right-radius: 9px;
    padding: 10px 14px;
    selection-background-color: {T.PRESSED};
    selection-color: {T.TEXT};
}}
QLineEdit#jmSearch {{
    background: {T.SURFACE_SUNKEN};
    border: 1px solid {T.LINE};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 8.5pt;
    color: {T.TEXT};
}}
QLineEdit#jmSearch:focus {{
    background: {T.SURFACE};
    border: 1.5px solid {T.TEXT};
}}
QCheckBox#jmCheck {{
    color: {T.TEXT_2};
    spacing: 5px;
}}
QWidget#jmHdrLeft, QWidget#jmHdrTop, QWidget#jmBadgesBar, QWidget#jmHdrSub, QWidget#jmHdrRight {{
    background: transparent;
    border: none;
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
"""



def _ui_font(pt: float = 8.8, bold: bool = False, mono: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(T.MONO_FAMILIES if mono else T.FONT_FAMILIES)
    f.setPointSizeF(pt)
    if bold:
        f.setBold(True)
    return f


def _fmt_mb(mb: float) -> str:
    return f"{mb / 1024.0:.2f} GiB" if mb >= 1024.0 else f"{mb:.1f} MiB"


def _fmt_val(val: float | None) -> str:
    if val is None:
        return "—"
    if abs(val) < 1e-3 or abs(val) >= 1e3:
        return f"{val:.2e}"
    return f"{val:.5f}"


def _unit_choice(parent, changed):
    combo = QComboBox(parent)
    combo.setAccessibleName(tr("能量单位"))
    for unit in ("kcal", "eh", "kj", "ev"):
        combo.addItem(SYMBOL[unit],unit)
    combo.currentIndexChanged.connect(lambda *_: changed(combo.currentData()))
    return combo


def _coord_values(labels, row):
    return " · ".join(f"{label} {value:.4g} {coordinate_unit(label)}".rstrip()
                      for label,value in zip(labels,row.get("coords",())) if value is not None)


def _make_pill_switcher(
    options: list[tuple[str, str]],
    on_change,
    parent: QWidget | None = None,
) -> tuple[QFrame, dict[str, QPushButton]]:
    box = QFrame(parent)
    box.setObjectName("jmMiniTrack")
    lay = QHBoxLayout(box)
    lay.setContentsMargins(2, 2, 2, 2)
    lay.setSpacing(2)
    btns: dict[str, QPushButton] = {}

    def _select(key: str):
        for k, b in btns.items():
            b.setChecked(k == key)
        on_change(key)

    for idx, (key, label) in enumerate(options):
        btn = QPushButton(label, box)
        btn.setObjectName("jmSubPill")
        btn.setCheckable(True)
        btn.setChecked(idx == 0)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _=False, k=key: _select(k))
        lay.addWidget(btn)
        btns[key] = btn
    return box, btns


class _OrcaLogHighlighter(QSyntaxHighlighter):
    """类 IDE 科研代码风格 ORCA 日志语法高亮（按可视块惰性着染，零卡顿）。

    规则按优先级从低到高分层叠染：
    数值/单位 → 属性键与表头 → 输入回显/块指令 → 算法与方法词 → 章节主标题 →
    布尔收敛项 → 告警 → 收敛/正常结束里程碑 → 错误/虚频。
    """

    def __init__(self, document):
        super().__init__(document)

        def _fmt(
            color: str,
            *,
            bold: bool = False,
            italic: bool = False,
            bg: str | None = None,
        ) -> QTextCharFormat:
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.Weight.Bold)
            if italic:
                f.setFontItalic(True)
            if bg:
                f.setBackground(QColor(bg))
            return f

        self._rules: list[tuple[re.Pattern, QTextCharFormat]] = [
            # 1. 浮点 / 科学计数法数值与常见物理单位（代码字面量青蓝）
            (
                re.compile(r"(?<![A-Za-z_])[-+]?\d+\.\d+(?:[eE][-+]?\d+)?(?![A-Za-z_])"),
                _fmt(T.LOG_ENERGY),
            ),
            (
                re.compile(
                    r"\b\d+(?:\.\d+)?\s*(?:Eh|eV|kcal/mol|cm\*\*-1|nm|MB|GB|days?|hours?|minutes?|seconds?|sec|min|msec|%)\b"
                ),
                _fmt(T.LOG_VALUE),
            ),
            # 2. 收敛表字段 / 遥测属性键 / 模块计时条目
            (
                re.compile(
                    r"\b(?:Energy change|RMS gradient|MAX gradient|RMS step|MAX step|"
                    r"Current trust radius|New trust radius|Maximum memory used|"
                    r"Expectation value of <S\*\*2>|Ideal value|Deviation|"
                    r"Sum of individual times|SCF iterations|SCF Gradient evaluation|"
                    r"Geometry relaxation|DFT grid generation|Startup calculation|"
                    r"Number of atoms|Total Charge|Multiplicity)\b"
                ),
                _fmt(T.LOG_PROPERTY),
            ),
            # 3. 表格列名行（Iteration / Energy / Delta-E / Item / Tolerance）
            (
                re.compile(
                    r"^\s*(?:Iteration\s+Energy|Item\s+value\s+Tolerance|Transition\s+Energy).*$"
                ),
                _fmt(T.TEXT_2, bold=True),
            ),
            # 4. 输入回显行号前缀与关键字 / %块指令
            (re.compile(r"^\|\s*\d+>"), _fmt(T.TEXT_3)),
            (re.compile(r"(?<=>\s)!\s*[^\r\n]+"), _fmt(T.ACCENT_HOVER, bold=True)),
            (
                re.compile(r"(?:%[a-zA-Z_][a-zA-Z0-9_]*|\*\s*(?:xyz|xyzfile|int|gzmt)\b|\bend\b)", re.I),
                _fmt(T.LOG_SECTION, bold=True),
            ),
            # 5. 算法 / 理论方法标识词
            (
                re.compile(
                    r"\b(?:D-I-I-S|S-O-S-C-F|T-R-A-H|K-D-I-I-S|DIIS|SOSCF|TRAH|"
                    r"RIJCOSX|RI-JK|D3BJ|D4|CPCM|SMD|TD-DFT|LEANSCF|GRAD|PROP|STARTUP|GUESS)\b|"
                    r"Turning on [A-Za-z0-9\-]+"
                ),
                _fmt(T.LOG_METHOD, bold=True),
            ),
            # 6. 分隔线与注释（弱化视觉噪音）
            (re.compile(r"^\s*[\*\-=\.]{8,}.*$"), _fmt(T.TEXT_3)),
            (re.compile(r"#[^\r\n]*$"), _fmt(T.TEXT_MUTED, italic=True)),
            # 7. 主要章节与优化步标题
            (
                re.compile(
                    r"GEOMETRY OPTIMIZATION CYCLE\s+\d+|FINAL SINGLE POINT ENERGY|"
                    r"Geometry convergence|VIBRATIONAL FREQUENCIES|ABSORPTION SPECTRUM[^\r\n]*|"
                    r"CARTESIAN COORDINATES[^\r\n]*|Timings for individual modules:|"
                    r"TOTAL RUN TIME:|Program Version\s+[\d\.]+|STATE\s+\d+:",
                    re.I,
                ),
                _fmt(T.ACCENT_PRESSED, bold=True),
            ),
            # 8. 布尔收敛状态（YES 统一翠绿，NO 统一正红）
            (re.compile(r"\bYES\b"), _fmt(T.SUCCESS_HOVER, bold=True)),
            (re.compile(r"\bNO\b"), _fmt(T.DANGER_TEXT, bold=True)),
            # 9. 告警行
            (re.compile(r"(?:WARNING|Warning:)[^\r\n]*"), _fmt(T.WARNING_TEXT, bold=True, bg=T.WARNING_SOFT)),
            # 10. 收敛与正常结束里程碑
            (
                re.compile(
                    r"HURRAY|THE OPTIMIZATION HAS CONVERGED|OPTIMIZATION HAS CONVERGED|"
                    r"SCF CONVERGED AFTER\s+\d+\s+CYCLES|ORCA TERMINATED NORMALLY",
                    re.I,
                ),
                _fmt(T.SUCCESS_HOVER, bold=True, bg=T.SUCCESS_SOFT),
            ),
            # 11. 错误 / 异常终止 / 虚频
            (
                re.compile(
                    r"FATAL ERROR[^\r\n]*|error termination[^\r\n]*|SCF NOT CONVERGED|"
                    r"ABORTING[^\r\n]*|did not converge|\*\*\*imaginary mode\*\*\*",
                    re.I,
                ),
                _fmt(T.DANGER_TEXT, bold=True, bg=T.DANGER_SOFT),
            ),
        ]

    def highlightBlock(self, text: str) -> None:
        for pat, style in self._rules:
            for m in pat.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), style)


class _PlotCard(QFrame):
    """瑞士出版纸感科研图表卡：纯白通透版面 + 圆点语义微胶囊 + 1px 发丝隔线 + 炭墨绘图腔。"""

    def __init__(
        self,
        title: str,
        chart: QWidget,
        *,
        unit: str = "",
        right_widget: QWidget | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("jmCard")

        v = QVBoxLayout(self)
        v.setContentsMargins(13, 10, 13, 8)
        v.setSpacing(0)

        # 第一层：炭黑标题 + 淡灰物理单位 │ 圆点语义微胶囊 / 微切换
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 3)
        row1.setSpacing(6)

        self.lbl_title = QLabel(title, self)
        self.lbl_title.setFont(_ui_font(T.FONT_CAPTION, bold=True))
        self.lbl_title.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        row1.addWidget(self.lbl_title)

        self.lbl_unit = QLabel(unit, self)
        self.lbl_unit.setFont(_ui_font(T.FONT_CAPTION, mono=True))
        self.lbl_unit.setStyleSheet(f"color: {T.TEXT_MUTED}; background: transparent; border: none;")
        if not unit:
            self.lbl_unit.hide()
        row1.addWidget(self.lbl_unit)

        row1.addStretch(1)

        # 带前置色点的语义徽标胶囊（lbl_badge.text() 保持纯文本 YES/NO 兼容全部接口）
        self._badge_wrap = QFrame(self)
        bl = QHBoxLayout(self._badge_wrap)
        bl.setContentsMargins(6, 1, 7, 1)
        bl.setSpacing(4)
        self._badge_dot = QLabel("", self._badge_wrap)
        self._badge_dot.setFixedSize(5, 5)
        self.lbl_badge = QLabel("", self._badge_wrap)
        self.lbl_badge.setFont(_ui_font(T.FONT_CAPTION, bold=True, mono=True))
        self.lbl_badge.setStyleSheet("background: transparent; border: none;")
        bl.addWidget(self._badge_dot)
        bl.addWidget(self.lbl_badge)
        self._badge_wrap.hide()
        row1.addWidget(self._badge_wrap)

        if right_widget is not None:
            row1.addWidget(right_widget)

        v.addLayout(row1)

        # 第二层：等宽主读数 │ 静谧副遥测
        row2 = self._readouts = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 7)
        row2.setSpacing(8)

        self.lbl_val = QLabel("—", self)
        self.lbl_val.setFont(_ui_font(10.3, bold=True, mono=True))
        self.lbl_val.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        row2.addWidget(self.lbl_val)

        row2.addStretch(1)

        self.lbl_sub = QLabel("", self)
        self.lbl_sub.setFont(_ui_font(T.FONT_CAPTION, mono=True))
        self.lbl_sub.setStyleSheet(f"color: {T.TEXT_MUTED}; background: transparent; border: none;")
        self.lbl_sub.hide()
        for field in (self.lbl_val,self.lbl_sub):
            field.setMinimumWidth(0)
            field.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        row2.addWidget(self.lbl_sub)

        v.addLayout(row2)

        # 瑞士数据表 1px 发丝水平隔线
        line = QFrame(self)
        line.setObjectName("jmHairline")
        line.setFixedHeight(1)
        v.addWidget(line)

        chart_wrap = QWidget(self)
        cv = QVBoxLayout(chart_wrap)
        cv.setContentsMargins(0, 6, 0, 0)
        cv.setSpacing(0)
        cv.addWidget(chart, 1)
        v.addWidget(chart_wrap, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_values()

    def _fit_values(self):
        from PySide6.QtWidgets import QBoxLayout
        room = max(0, self.width()-30)
        widths = [w.fontMetrics().horizontalAdvance(w.text())+3 for w in (self.lbl_val,self.lbl_sub)]
        compact = bool(self.lbl_sub.text() and (room<348 or sum(widths)+10>room))
        self._readouts.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        self._readouts.setSpacing(1 if compact else 6)
        for w, needed in zip((self.lbl_val,self.lbl_sub),widths):
            policy = QSizePolicy.Ignored if compact else QSizePolicy.Preferred
            if w.sizePolicy().horizontalPolicy() != policy:
                w.setSizePolicy(policy,QSizePolicy.Fixed)
            w.setMinimumWidth(0)
        self.lbl_sub.setAlignment(Qt.AlignLeft | Qt.AlignVCenter if compact else Qt.AlignRight | Qt.AlignVCenter)
        self._readouts.invalidate()

    def set_unit(self, unit: str) -> None:
        self.lbl_unit.setText(unit)
        self.lbl_unit.setVisible(bool(unit))

    def set_readout(
        self,
        text: str,
        tone: str = "neutral",
        badge: str = "",
        sub: str = "",
    ) -> None:
        self.lbl_val.setText(text)
        self.lbl_val.setToolTip(text)
        self.lbl_sub.setToolTip(sub)
        # YES 统一翠绿，NO / 错误统一学术正红（绝不混用橙色）
        colors = {
            "ok": T.SUCCESS_HOVER,
            "warn": T.DANGER_TEXT,
            "blue": T.TEXT,
            "err": T.DANGER_TEXT,
            "neutral": T.TEXT,
        }
        col = colors.get(tone, T.TEXT)
        self.lbl_val.setStyleSheet(f"color: {col}; background: transparent; border: none;")

        if sub:
            self.lbl_sub.setText(sub)
            self.lbl_sub.show()
        else:
            self.lbl_sub.clear()
            self.lbl_sub.hide()

        self._fit_values()
        if badge:
            b_styles = {
                "ok": (T.SUCCESS, T.SUCCESS_HOVER, T.SUCCESS_SOFT, T.SUCCESS_BORDER),
                "warn": (T.DANGER, T.DANGER_TEXT, T.DANGER_SOFT, T.DANGER_BORDER),
                "blue": (T.TEXT, T.TEXT, T.SURFACE_SUNKEN, T.LINE),
                "err": (T.DANGER, T.DANGER_TEXT, T.DANGER_SOFT, T.DANGER_BORDER),
                "neutral": (T.TEXT_MUTED, T.TEXT_2, T.SURFACE_SUNKEN, T.LINE),
            }
            dot_c, fg, bg, bd = b_styles.get(tone, b_styles["neutral"])
            self._badge_dot.setStyleSheet(f"background: {dot_c}; border: none; border-radius: 2px;")
            self.lbl_badge.setText(badge)
            self.lbl_badge.setStyleSheet(f"color: {fg}; background: transparent; border: none;")
            self._badge_wrap.setStyleSheet(
                f"QFrame {{ background: {bg}; border: 1px solid {bd}; border-radius: 6px; }}"
            )
            self._badge_wrap.show()
        else:
            self.lbl_badge.clear()
            self._badge_wrap.hide()



from modules.job_runner.log_view import (
    _ALERT_LOG_RE,
    _KEY_LOG_RE,
)
from modules.job_runner.result_sync import ResultSyncMixin
from modules.job_runner.log_view import LogViewMixin


class JobRunnerWindow(
    ResultSyncMixin,
    LogViewMixin,
    RemoteMonitorMixin,
    QMainWindow,
):
    """One monitor session. Its widgets can be reparented without restarting the reader."""
    monitor_updated = Signal()
    monitor_closed = Signal()

    def __init__(
        self,
        path: str,
        parent=None,
        auto_start: bool = True,
        on_open_result=None,
        on_sync_result=None,
        on_select_step=None,
        *, remote=None, managed=False, scheduled=None, on_background_sync=None,
    ):
        super().__init__(parent)
        self._managed = managed
        self._presented = not managed
        self._on_background_sync = on_background_sync
        self._scheduled = scheduled
        self._last_received = None
        self._last_growth = float("-inf")
        self._transport_issue = ""
        self._display_dirty = False
        self._received_once = False
        self._observed_offset = None
        if managed:
            self.setWindowFlags(Qt.Widget)
        self.setObjectName("jobMonitorWindow")
        self.setStyleSheet(_MON_QSS)

        self.remote = remote
        self._remote_paused = False
        p = Path(remote.local if remote else path).resolve()
        self.is_inp = remote is None and p.suffix.lower() == ".inp"
        self.inp_path = str(p) if self.is_inp else str(p.with_suffix(".inp"))
        self.output_path = runner.out_path_for(p) if self.is_inp else str(p)
        self.job_dir = str(p.parent)
        self.job_stem = p.stem
        self._on_open_result = on_open_result
        self._on_sync_result = on_sync_result
        self._on_select_step = on_select_step
        self._linked_to_main = False
        self._live_sync = False
        self._live_sync_pending = False
        self._last_live_sync_ts = 0.0
        self._last_synced_sig: tuple | None = None
        self._hdr_compact = False
        self._hdr_two_row = False

        self._proc = None
        self._started_at: float | None = None
        self._monitor = OutMonitor(self.output_path, tail_limit=512_000)
        self._reading = None
        self._sampling = None
        self._closed = False
        self._log_request = 0
        self._search_active = False
        self._search_again = False
        self._resource_pending = deque(maxlen=300)
        self._last_sample = float("-inf")
        self._res_mon = None if remote else runner.JobResourceMonitor(
            self.job_dir,self.job_stem,output_path=self.output_path)
        self._t0 = time.monotonic()
        self._task_hint = None if remote else self._read_inp_route()
        self._last_snap: dict = {}
        self._last_res: dict = {}
        self._has_rendered_snap = False
        self._2mkl_started = False
        self._ever_launched_local = False
        self._monitor_saw_running = False
        self._auto_opened_out = False

        # 根据计算类型自动路由初始视图（纯单点自动进入 SCF，其余进入对应任务主视图）
        self._active_tab = "opt"
        self._user_picked_tab = False
        self._visible_nav_keys: tuple[str, ...] = ()
        self._run_toggle_mode = ""
        self._selected_opt_step: int | None = None
        self._selected_irc_step: int | None = None
        self._selected_scan_step: int | None = None
        self._selected_neb_img: int | None = None
        self._tddft_unit = "nm"
        self._td_user_table = None
        self._td_selected = None
        self._td_key = None
        self._scf_block_idx: int | None = None
        self._log_mode = "all"
        self._log_last_len = -1
        self._log_rendered_mode = ""
        self._log_rendered_query = ""
        self._log_appended_chars = 0
        self._footer_raw_text = tr("左键平移 · 滚轮缩放 · 右键框选放大 · 双击复位")

        self._title_suffix = f"SSH · {remote.name}" if remote else p.name
        self.setWindowTitle(tr("ORCA 作业监控") + " — " + self._title_suffix)
        self.resize(1166, 660)
        self.setMinimumSize(880, 570)

        self._build_ui()
        self._install_shortcuts()
        self._sync_buttons()

        self._timer = QTimer(self)
        self._timer.setInterval(2500 if remote else 1000)
        self._timer.timeout.connect(self._tick)

        if auto_start and self.is_inp:
            self.start_orca()
        if not managed:
            self.begin_monitoring()
        attach_retranslator(self)

    def begin_monitoring(self):
        if self._closed or self._timer.isActive() or self._remote_paused:
            return
        self._tick()
        self._timer.start()

    def present(self, visible):
        """Expose the latest snapshot once. Never change the session's live-sync preference."""
        if self._closed or self._presented == visible:
            return
        self._presented = visible
        if visible and self._last_snap:
            self._render_view(self._display_dirty, self._last_snap, self._is_running(), True)
            self._display_dirty = False

    def _status_changed(self):
        if self._closed:
            return
        if self._presented:
            self._sync_buttons()
            self._update_header_footer(self._last_snap, self._last_res, self._is_running())
            self._update_property(self._last_snap)
            if self._active_tab == "freq" and "freq" in self._view_index:
                self._update_freq(self._last_snap, status_only=True)
        if self._managed:
            self.monitor_updated.emit()

    def watch_scheduled(self, job):
        """A later queued run can reuse a filename, never the old output or stop handle."""
        if self._scheduled is job or self._is_running():
            return
        self._scheduled = job
        self._proc = self._started_at = None
        self.is_inp = False
        self.btn_run_toggle.hide()
        if self._waiting_for_output():
            self._monitor = OutMonitor(self.output_path, tail_limit=512_000)
            self._last_snap = {}
            self._received_once = self._has_rendered_snap = False
            self._selected_opt_step = self._scf_block_idx = None
            self._last_growth = float("-inf")
            self._last_received = None
            self._resource_pending.clear()
            self._log_request += 1
            if "log" in self._view_index:
                self._log_view.clear()
        self._tick()

    def _waiting_for_output(self):
        job = self._scheduled
        return job is not None and (
            job.status == "queued"
            or job.status in ("failed", "cancelled")
            and job.returncode is None
            and job._proc is None
        )

    def _has_current_output(self):
        if self.remote and getattr(getattr(self, "_scheduler_job", None), "state", None) in (
            "PENDING",
            "SUBMITTED",
        ):
            return False
        job = self._scheduled
        return (
            job is None
            or not self._waiting_for_output()
            and bool(job._active_run_inp)
            and str(Path(job._active_run_inp).with_suffix(".out")) == self.output_path
        )

    def _scheduled_path(self):
        job = self._scheduled
        if job is None:
            return True
        if self._waiting_for_output():
            return False
        actual = Path(job._active_run_inp or job.inp_path)
        new_output = str(actual.with_suffix(".out"))
        if self.output_path != new_output:
            self.output_path, self.inp_path = new_output, str(actual)
            self.job_stem = actual.stem
            self._full_job_name = self._title_suffix = Path(new_output).name
            self._monitor = OutMonitor(new_output, tail_limit=512_000)
            self._task_hint = self._read_inp_route()
            self._log_request += 1
            self._last_snap = {}
            self._last_res = {}
            self._has_rendered_snap = False
            self._received_once = False
            previous = self._res_mon
            self._res_mon = runner.JobResourceMonitor(
                self.job_dir, self.job_stem, output_path=self.output_path
            )
            if previous is not self._sampling:
                previous.close()
        return True

    def on_language_changed(self):
        if self._closed:
            return
        self.setWindowTitle(tr("ORCA 作业监控") + " — " + self._title_suffix)
        if "resources" in self._view_index:
            self._mem_plot.memory_kind = tr("私有提交量") if os.name == "nt" else "RSS"
        for name in ("_opt_unit", "_scan_units", "_irc_units", "_neb_units", "_md_units"):
            if (combo := getattr(self, name, None)) is not None:
                combo.setAccessibleName(tr("能量单位"))
                combo.setToolTip(tr("能量单位"))
        if "opt" in self._view_index:
            self._fit_opt_controls()
            QTimer.singleShot(0, self, self._fit_opt_controls)
        if "esd" in self._view_index and self._last_snap:
            self.esd_page.refresh(self._last_snap)
        if "tddft" in self._view_index:
            self._td_tables.setAccessibleName(tr("吸收表"))
            for n in range(self._td_tables.count()):
                self._td_tables.setItemText(n, tr("吸收表") + " " + str(n + 1))
        from .charts import _CanvasChart

        for chart in self.findChildren(_CanvasChart):
            if isinstance(chart, OptMetricPlot):
                chart.display_name = option_text(chart.display_name)
                chart._empty_msg = tr("等待 {name}…", name=chart.display_name)
            else:
                chart._empty_msg = option_text(chart._empty_msg)
            chart.update()
        self._footer_raw_text = self._default_footer_for_tab()
        self._set_footer_text(self._footer_raw_text)
        self._sync_buttons()
        self._relayout_header()
        if self.remote:
            message = option_text(self._file_status)
            if self._remote_paused:
                message = tr("已暂停读取，远程作业不受影响。")
            elif self._transport_issue:
                message = tr("连接中断")
            elif getattr(self, "_remote_read_succeeded", False):
                message = (
                    self.remote.transfer_label() if hasattr(self.remote, "transfer_label") else message
                )
            self._remote_message(message)
            if getattr(self, "_queue_feed", None) and not self._remote_paused:
                self._queue_changed()
        snap = self._last_snap
        if snap and not self._presented:
            self._display_dirty = True
        if snap and self._presented:
            self._update_header_footer(snap, self._last_res, self._is_running())
            if "resources" in self._view_index and (not self._managed or self._active_tab=="resources"):
                self._update_resources(snap, self._last_res, update_memory=False, append=False)
            if self._active_tab in self._view_index and self._active_tab in ("opt", "irc", "scan", "neb", "freq", "tddft", "md"):
                getattr(self, "_update_" + self._active_tab)(snap)
            if self._active_tab == "scf" or not self._managed and snap.get("scf_blocks"):
                self._update_scf(snap)
            self._update_property(snap)
            self._update_history(snap)
            self._update_selected_footer(snap)

    # ------------------------------------------------------------ UI 装配

    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("jmRoot")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())
        if self.remote:
            outer.addWidget(self._remote_banner(root))
        footer = self._build_footer()

        body = QWidget(root)
        bv = QVBoxLayout(body)
        bv.setContentsMargins(12, 11, 12, 10)
        bv.setSpacing(0)

        self._stack = QStackedWidget(body)
        self._view_index: dict[str, int] = {}
        self._response_pages = {}
        self._analysis_keys = (
            "opt",
            "irc",
            "scan",
            "neb",
            "freq",
            "esd",
            "tddft",
            "md",
            "scf",
            "resources",
            "log",
        )
        if not self._managed:
            # Keep the public stand-alone viewer's programmatic controls available.
            for key in self._analysis_keys:
                self._ensure_analysis(key)
        else:
            loading = QLabel(tr("正在读取输出…"), self._stack)
            loading.setAlignment(Qt.AlignCenter)
            loading.setStyleSheet(f"color:{T.TEXT_MUTED}; background:transparent;")
            self._stack.addWidget(loading)
        bv.addWidget(self._stack, 1)
        outer.addWidget(body, 1)
        outer.addWidget(footer)

    def _ensure_analysis(self, key):
        """Build each analysis page at most once and keep its actual widgets alive."""
        if key in self._view_index:
            return
        if key in self._analysis_keys:
            page = getattr(self, f"_build_{key}_page")()
            self._view_index[key] = self._stack.addWidget(page)
        elif key in ("nmr", "response"):
            from .response_page import ResponsePage

            page = ResponsePage(key, _PlotCard, self._wire_sync_group, self._stack)
            self._response_pages[key] = page
            self._view_index[key] = self._stack.addWidget(page)
            page.openResult.connect(self._show_property_result)

    def _install_shortcuts(self) -> None:
        self._chart_shortcuts = []
        for key, action in (
            (Qt.Key.Key_Left, lambda: self._nudge_selected_step(-1)),
            (Qt.Key.Key_Right, lambda: self._nudge_selected_step(+1)),
            (Qt.Key.Key_Escape, self._clear_active_selection),
        ):
            shortcut = QShortcut(QKeySequence(key), self, activated=action)
            self._chart_shortcuts.append(shortcut)

    def enable_chart_shortcuts(self, active):
        for shortcut in self._chart_shortcuts:
            shortcut.setEnabled(active)

    def _build_header(self) -> QFrame:
        hdr = QFrame(self)
        hdr.setObjectName("jmHeader")
        hdr.setFixedHeight(50)
        self._hdr_frame = hdr
        lines = QVBoxLayout(hdr)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(0)
        hl = QHBoxLayout()
        lines.addLayout(hl)
        self._nav_row = QHBoxLayout()
        lines.addLayout(self._nav_row)
        self._wrapped_nav=False
        hl.setContentsMargins(16, 7, 16, 7)
        hl.setSpacing(9)
        self._hdr_main_layout = hl

        # 左侧自适应容器：宽裕/微压缩时单行横排，空间仍不足时自动将状态与步骤胶囊折入第二行
        self._full_job_name = self.remote.name if self.remote else Path(self.output_path).name
        self._hdr_left_wrap = QWidget(hdr)
        self._hdr_left_wrap.setObjectName("jmHdrLeft")
        left_v = QVBoxLayout(self._hdr_left_wrap)
        left_v.setContentsMargins(0, 0, 0, 0)
        left_v.setSpacing(0)
        self._hdr_left_v = left_v

        self._hdr_top_wrap = QWidget(self._hdr_left_wrap)
        self._hdr_top_wrap.setObjectName("jmHdrTop")
        top_row = QHBoxLayout(self._hdr_top_wrap)
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)
        self._hdr_top_row = top_row

        self._status_dot = QLabel("", self._hdr_top_wrap)
        self._status_dot.setFixedSize(7, 7)
        self._status_dot.setStyleSheet(f"background: {T.TEXT}; border: none; border-radius: 3px;")
        top_row.addWidget(self._status_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self._lbl_job_name = QLabel(self._full_job_name, self._hdr_top_wrap)
        self._lbl_job_name.setFont(_ui_font(9.8, bold=True))
        self._lbl_job_name.setTextFormat(Qt.TextFormat.PlainText)
        self._lbl_job_name.setToolTip(escape(self._full_job_name))
        self._lbl_job_name.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        top_row.addWidget(self._lbl_job_name, 0, Qt.AlignmentFlag.AlignVCenter)

        self._badges_bar = QWidget(self._hdr_top_wrap)
        self._badges_bar.setObjectName("jmBadgesBar")
        badges_lay = QHBoxLayout(self._badges_bar)
        badges_lay.setContentsMargins(0, 0, 0, 0)
        badges_lay.setSpacing(6)
        self._badges_lay = badges_lay

        self._lbl_status_pill = QLabel(tr("就绪"), self._badges_bar)
        self._lbl_status_pill.setFixedHeight(22)
        self._lbl_status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_status_pill.setFont(_ui_font(T.FONT_CAPTION, bold=True, mono=True))
        self._lbl_status_pill.setStyleSheet(
            f"color: {T.TEXT_2}; background: {T.CHROME}; border: 1px solid {T.LINE};"
            " border-radius: 11px; padding: 0px 9px;"
        )
        badges_lay.addWidget(self._lbl_status_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self._btn_step_chip = QPushButton("", self._badges_bar)
        self._btn_step_chip.setObjectName("jmStepChip")
        self._btn_step_chip.setFixedHeight(22)
        self._btn_step_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_step_chip.setToolTip(tr("当前锁定查看的优化步（Esc）"))
        self._btn_step_chip.clicked.connect(lambda: self.select_opt_step(None))
        self._btn_step_chip.hide()
        badges_lay.addWidget(self._btn_step_chip, 0, Qt.AlignmentFlag.AlignVCenter)

        top_row.addWidget(self._badges_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        top_row.addStretch(1)
        left_v.addWidget(self._hdr_top_wrap)

        self._hdr_sub_wrap = QWidget(self._hdr_left_wrap)
        self._hdr_sub_wrap.setObjectName("jmHdrSub")
        sub_row = QHBoxLayout(self._hdr_sub_wrap)
        sub_row.setContentsMargins(15, 0, 0, 0)
        sub_row.setSpacing(6)
        sub_row.addStretch(1)
        self._hdr_sub_row = sub_row
        self._hdr_sub_wrap.hide()
        left_v.addWidget(self._hdr_sub_wrap)

        hl.addWidget(self._hdr_left_wrap, 0, Qt.AlignmentFlag.AlignVCenter)
        hl.addStretch(1)

        # 中部：浅雾灰凹槽分段导航（按检测到的计算类型自动显示对应标签，文字完整不裁剪）
        nav_track = QFrame(hdr)
        nav_track.setObjectName("jmNavTrack")
        nav_track.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._nav_track = nav_track
        nl = QHBoxLayout(nav_track)
        nl.setContentsMargins(3, 3, 3, 3)
        nl.setSpacing(2)

        self._nav_btns: dict[str, QPushButton] = {}
        nav_specs = (
            ("opt", tr("几何优化")),
            ("irc", tr("IRC 路径")),
            ("scan", tr("坐标扫描")),
            ("neb", tr("NEB 路径")),
            ("freq", tr("频率分析")),
            ("nmr",tr("核磁共振")),
            ("response",tr("响应方程")),
            ("esd", "ESD"),
            ("tddft", tr("激发态")),
            ("md", tr("分子动力学")),
            ("scf", tr("SCF 迭代")),
            ("resources", tr("资源监控")),
            ("log", tr("实时日志")),
        )
        for idx, (key, title) in enumerate(nav_specs):
            btn = QPushButton(title, nav_track)
            btn.setObjectName("jmNavBtn")
            btn.setToolTip(title)
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setIcon(make_nav_icon(key, T.TEXT if idx == 0 else T.TEXT_MUTED, 13))
            btn.setIconSize(QSize(13, 13))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._on_nav_clicked(k))
            if key in ("irc", "scan", "neb", "freq", "tddft", "esd", "md","nmr","response"):
                btn.hide()
            nl.addWidget(btn)
            self._nav_btns[key] = btn
        hl.addWidget(nav_track, 0, Qt.AlignmentFlag.AlignVCenter)

        hl.addStretch(1)

        # 右侧：统一细发丝边框单色线稿按钮组（启动与停止合并为双态单键，置于原停止位）
        right_wrap = QWidget(hdr)
        right_wrap.setObjectName("jmHdrRight")
        right_wrap.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._hdr_right_wrap = right_wrap
        rl = QHBoxLayout(right_wrap)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(7)
        self._hdr_right_layout = rl

        self.btn_run_toggle = QPushButton(tr("启动"), right_wrap)
        self.btn_run_toggle.setObjectName("jmPrimaryBtn")
        self.btn_run_toggle.setIconSize(QSize(12, 12))
        self.btn_run_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_toggle.clicked.connect(self._on_run_toggle_clicked)
        rl.addWidget(self.btn_run_toggle)
        if self._managed:
            if self.is_inp:
                rl.addSpacing(10)
            elif not self.remote:
                self.btn_run_toggle.hide()

        self.btn_open_3d = QPushButton(tr("主窗口"), right_wrap)
        self.btn_open_3d.setObjectName("jmHeaderGhostBtn")
        self.btn_open_3d.setIconSize(QSize(13, 13))
        self.btn_open_3d.setToolTip(tr("在主窗口三维视图中载入此计算结果"))
        self.btn_open_3d.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_3d.clicked.connect(self._open_in_main_viewer)
        if self._on_open_result is None:
            self.btn_open_3d.hide()
        rl.addWidget(self.btn_open_3d)

        self.btn_sync = QPushButton(tr("实时同步"), right_wrap)
        self.btn_sync.setObjectName("jmHeaderGhostBtn")
        self.btn_sync.setCheckable(True)
        self.btn_sync.setIconSize(QSize(13, 13))
        self.btn_sync.setToolTip(tr("点击开启持续实时同步：计算产生新数据时自动更新到主窗口"))
        self.btn_sync.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync.toggled.connect(self._on_toggle_live_sync)
        if self._on_sync_result is None:
            self.btn_sync.hide()
        rl.addWidget(self.btn_sync)
        self.wave_button = QPushButton(tr("从超算加载轨道") if self.remote else tr("轨道转换"), right_wrap)
        self.wave_button.setObjectName("jmHeaderGhostBtn")
        self.wave_button.setVisible(bool(self.remote))
        rl.addWidget(self.wave_button)
        self.wave_result = None
        self._wave_token = None

        btn_dir = QPushButton("", right_wrap)
        btn_dir.setObjectName("jmHeaderIconBtn")
        btn_dir.setFixedSize(29, 27)
        btn_dir.setIcon(make_nav_icon("folder", T.TEXT_2, 13))
        btn_dir.setIconSize(QSize(13, 13))
        btn_dir.setToolTip(tr("打开本地临时副本所在目录") if self.remote else tr("打开作业所在目录"))
        btn_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_dir.clicked.connect(self._open_job_dir)
        rl.addWidget(btn_dir)
        hl.addWidget(right_wrap, 0, Qt.AlignmentFlag.AlignVCenter)
        return hdr

    def _apply_header_compact(self, compact: bool) -> None:
        if self._hdr_compact == compact:
            return
        self._hdr_compact = compact
        if compact:
            self._hdr_main_layout.setContentsMargins(10, 6, 10, 6)
            self._hdr_main_layout.setSpacing(6)
            self._hdr_top_row.setSpacing(6)
            self._hdr_right_layout.setSpacing(5)
        else:
            self._hdr_main_layout.setContentsMargins(16, 7, 16, 7)
            self._hdr_main_layout.setSpacing(9)
            self._hdr_top_row.setSpacing(8)
            self._hdr_right_layout.setSpacing(7)
        targets = [*self._nav_btns.values(), self.btn_run_toggle, self.btn_open_3d, self.btn_sync]
        for w in targets:
            w.setProperty("compact", compact)
            w.style().unpolish(w)
            w.style().polish(w)
            w.updateGeometry()
        self._nav_track.updateGeometry()
        self._hdr_right_wrap.updateGeometry()

    def _apply_header_two_row(self, two_row: bool) -> None:
        if self._hdr_two_row == two_row:
            return
        self._hdr_two_row = two_row
        if two_row:
            self._hdr_top_row.removeWidget(self._badges_bar)
            self._hdr_sub_row.insertWidget(0, self._badges_bar, 0, Qt.AlignmentFlag.AlignVCenter)
            self._hdr_sub_wrap.show()
            self._hdr_left_v.setSpacing(3)
            self._hdr_frame.setFixedHeight(max(68, self._hdr_main_layout.sizeHint().height()))
        else:
            self._hdr_sub_row.removeWidget(self._badges_bar)
            self._hdr_top_row.insertWidget(2, self._badges_bar, 0, Qt.AlignmentFlag.AlignVCenter)
            self._hdr_sub_wrap.hide()
            self._hdr_left_v.setSpacing(0)
            self._hdr_frame.setFixedHeight(max(50, self._hdr_main_layout.sizeHint().height()))

    def _wrap_nav(self, wrap):
        if wrap != self._wrapped_nav:
            self._wrapped_nav = wrap
            if wrap:
                self._hdr_main_layout.removeWidget(self._nav_track)
                self._nav_row.setContentsMargins(0, 0, 0, 6)
                self._nav_row.addWidget(self._nav_track, 0, Qt.AlignHCenter)
            else:
                self._nav_row.removeWidget(self._nav_track)
                self._nav_row.setContentsMargins(0, 0, 0, 0)
                self._hdr_main_layout.insertWidget(2, self._nav_track, 0, Qt.AlignVCenter)
        self._hdr_frame.setFixedHeight(
            max(
                68 if self._hdr_two_row else 50,
                self._hdr_main_layout.sizeHint().height()
                + (self._nav_row.sizeHint().height() if wrap else 0),
            )
        )

    def _relayout_header(self) -> None:
        """三级顶栏自适应排版：1) 宽裕单行 → 2) 紧凑压缩单行 → 3) 状态与步骤胶囊折入文件名下方双行并加高顶栏。"""
        if not hasattr(self, "_hdr_frame"):
            return
        avail_w = int(self.width() or self._hdr_frame.width() or 1166)
        if avail_w <= 100:
            avail_w = max(880, int(self._hdr_frame.width() or 1166))

        compact_names = {
            "nmr": ("NMR", tr("核磁共振")),
            "response": ("CP-SCF", tr("响应方程")),
            "opt": ("Opt", tr("几何优化")),
            "freq": ("Freq", tr("频率分析")),
            "scf": ("SCF", tr("SCF 迭代")),
            "log": ("Log", tr("实时日志")),
            "resources": ("CPU / I/O", tr("资源监控")),
            "md": ("MD", tr("分子动力学")),
            "esd": ("ESD", "ESD"),
            "tddft": ("UV–Vis", tr("激发态")),
            "neb": ("NEB", tr("NEB 路径")),
            "irc": ("IRC", tr("IRC 路径")),
        }
        short = (
            (get_language().startswith("en") and (avail_w < 1150 or len(self._visible_nav_keys) > 5))
            or len(self._visible_nav_keys) >= 6
            and avail_w < 1090
        )
        for key, (brief, title) in compact_names.items():
            btn = self._nav_btns[key]
            text = brief if short else title
            if btn.text() != text:
                btn.setText(text)
            btn.setToolTip(title)
            btn.setAccessibleName(title)
            btn.setMinimumWidth(
                btn.fontMetrics().horizontalAdvance(text) + 46
                if short
                else btn.fontMetrics().horizontalAdvance(text) + 50
            )

        fm_name = self._lbl_job_name.fontMetrics()
        full_name_w = int(fm_name.horizontalAdvance(self._full_job_name)) + 4
        dot_w = self._status_dot.width()
        pill_w = int(self._lbl_status_pill.sizeHint().width())
        chip_vis = self._selected_opt_step is not None
        chip_w = (6 + int(self._btn_step_chip.sizeHint().width())) if chip_vis else 0
        badges_w = pill_w + chip_w

        # Re-polishing every button on each elapsed-time tick is unnecessary.
        layout_key = (
            avail_w,
            get_language(),
            self.devicePixelRatioF(),
            fm_name.height(),
            full_name_w,
            self._full_job_name,
            badges_w,
            dot_w,
            tuple((k, b.text()) for k, b in self._nav_btns.items() if not b.isHidden()),
            tuple(
                (b.isHidden(), b.text())
                for b in (self.btn_run_toggle, self.btn_open_3d, self.btn_sync, self.wave_button)
            ),
        )
        if layout_key == getattr(self, "_header_key", None):
            return
        self._header_key = layout_key
        if not self.wave_button.isHidden():
            self.wave_button.setMinimumWidth(
                self.wave_button.fontMetrics().horizontalAdvance(self.wave_button.text()) + 32
            )
        self._apply_header_compact(False)
        nav_norm_w = int(self._nav_track.sizeHint().width())
        right_norm_w = int(self._hdr_right_wrap.sizeHint().width())
        need_norm = 32 + (dot_w + 8 + full_name_w + 8 + badges_w) + 18 + nav_norm_w + right_norm_w + 16
        if need_norm <= avail_w:
            self._apply_header_two_row(False)
            self._wrap_nav(False)
            self._lbl_job_name.setText(self._full_job_name)
            return

        # 空间不足时第一步：稍微压缩间距与按钮内边距，检查单行是否能完整显示
        self._apply_header_compact(True)
        nav_comp_w = int(self._nav_track.sizeHint().width())
        right_comp_w = int(self._hdr_right_wrap.sizeHint().width())
        need_comp = 20 + (dot_w + 6 + full_name_w + 6 + badges_w) + 12 + nav_comp_w + right_comp_w + 10
        if need_comp <= avail_w:
            self._apply_header_two_row(False)
            self._wrap_nav(False)
            self._lbl_job_name.setText(self._full_job_name)
            return

        # 压缩后单行仍不足以完整显示：将状态耗时胶囊与步骤胶囊自动移至文件名下方改为两行，并加高标题栏
        left_budget = avail_w - 20 - nav_comp_w - right_comp_w - 24
        # Preserve every action and status on narrow English layouts, using
        # the same navigation strip on a separate line only when it cannot fit.
        wrap = left_budget < max(130, badges_w + 24)
        if wrap:
            left_budget = avail_w - right_comp_w - 44
        two_rows = not wrap or left_budget - badges_w < max(145, full_name_w + dot_w + 20)
        self._apply_header_two_row(two_rows)
        self._wrap_nav(wrap)
        name_budget = max(66,left_budget-dot_w-12-(0 if two_rows else badges_w+8))
        if full_name_w > name_budget:
            self._lbl_job_name.setText(
                fm_name.elidedText(self._full_job_name, Qt.TextElideMode.ElideMiddle, name_budget)
            )
        else:
            self._lbl_job_name.setText(self._full_job_name)

    def _build_footer(self) -> QFrame:
        ft = QFrame(self)
        ft.setObjectName("jmFooter")
        ft.setFixedHeight(26)
        fl = QHBoxLayout(ft)
        fl.setContentsMargins(16, 0, 16, 0)
        fl.setSpacing(8)

        dot = QLabel("", ft)
        dot.setFixedSize(5, 5)
        dot.setStyleSheet(f"background: {T.TEXT_3}; border: none; border-radius: 2px;")
        fl.addWidget(dot)
        self._jobs_button = QPushButton(ft)
        self._jobs_button.setObjectName("jmGhostBtn")
        self._jobs_button.setToolTip(tr("作业历史"))
        self._jobs_button.setCursor(Qt.PointingHandCursor)
        self._jobs_button.setStyleSheet(
            f"QPushButton#jmGhostBtn {{padding:0 7px; min-height:0; color:{T.ACCENT}; border:none;}}")
        self._jobs_button.setFixedHeight(22)
        self._jobs_button.clicked.connect(self._show_history)
        self._jobs_button.hide()
        fl.addWidget(self._jobs_button)

        self._lbl_hover = QLabel(self._footer_raw_text, ft)
        self._lbl_hover.setFont(_ui_font(T.FONT_CAPTION, mono=True))
        self._lbl_hover.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        self._lbl_hover.setMinimumWidth(0)
        self._lbl_hover.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        fl.addWidget(self._lbl_hover, 1)

        self._lbl_meta = QLabel("", ft)
        self._lbl_meta.setFont(_ui_font(T.FONT_CAPTION, mono=True))
        self._lbl_meta.setStyleSheet(f"color: {T.TEXT_MUTED}; background: transparent; border: none;")
        fl.addWidget(self._lbl_meta)
        return ft

    def _wire_sync_group(self, charts: list, *, selectable: bool = False) -> None:
        for ch in charts:
            ch.hoverReadout.connect(self._on_chart_hover_text)
            ch.hoverXChanged.connect(
                lambda x, src=ch, grp=charts: [
                    other.set_sync_x(x) for other in grp if other is not src
                ]
            )
            if selectable:
                ch.pointSelected.connect(self._on_opt_point_clicked)

    def _fit_opt_controls(self):
        for box in (self._opt_ref, self._opt_unit, self._opt_raw):
            fm = box.fontMetrics()
            longest = max(fm.horizontalAdvance(box.itemText(i)) for i in range(box.count()))
            box.setMinimumWidth(longest + 70)
            box.view().setMinimumWidth(longest + 54)

    def _build_opt_page(self) -> QWidget:
        """经典几何优化 2×3 六联实时收敛监控视图（统一克制墨色 + 全图选步同步 + SCF 联动）。"""
        page = QWidget(self._stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(6)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        layout.addLayout(controls)
        grid = QGridLayout()
        grid.setSpacing(10)
        layout.addLayout(grid, 1)
        self.energy_plot = EnergyPlot(page)
        self._opt_log = True
        def refresh(*_):
            if self._last_snap:
                self._update_opt(self._last_snap)
                self._update_selected_footer(self._last_snap)

        def choice(label, options):
            box = QComboBox(page)
            box.setAccessibleName(label)
            box.setToolTip(label)
            for key, caption in options:
                box.addItem(caption, key)
            box.currentIndexChanged.connect(refresh)
            controls.addWidget(box)
            return box

        self._opt_ref = choice(tr("能量参考点"), [
            ("magnitude",tr("距最新步的能量差绝对值")),
            ("first",tr("相对首步")), ("last",tr("相对最新步")),
            ("min",tr("相对最低点")), ("absolute",tr("绝对能量"))])
        self._opt_unit = choice(tr("能量单位"),[(k,SYMBOL[k]) for k in ("kcal","eh","kj","ev")])
        self._opt_raw = choice(tr("收敛曲线纵轴"),[("ratio",tr("相对阈值")), ("raw",tr("原始值"))])
        self._fit_opt_controls()
        self._opt_warning = QLabel(page)
        self._opt_warning.setFont(_ui_font(T.FONT_CAPTION))
        self._opt_warning.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        controls.addWidget(self._opt_warning, 1)
        def scale(key):
            self._opt_log = key == "lg"
            refresh()
        switch, self._opt_scale = _make_pill_switcher([("lg","lg"),("linear","Linear")],scale,page)
        controls.addWidget(switch)
        self._card_energy = _PlotCard(tr("电子能量"),self.energy_plot,unit="|E−Eₙ| · kcal/mol",parent=page)
        grid.addWidget(self._card_energy,0,0)
        specs = (
            (0, 1, "energy_change", tr("能量变化 ΔE"), "", COL_GRAPHITE),
            (0, 2, "rms_grad", tr("均方根梯度"), "", COL_GRAPHITE),
            (1, 0, "max_grad", tr("最大梯度"), "", COL_GRAPHITE),
            (1, 1, "rms_step", tr("均方根步长"), "", COL_GRAPHITE),
            (1, 2, "max_step", tr("最大步长"), "", COL_GRAPHITE),
        )
        self._opt_plots: dict[str, OptMetricPlot] = {}
        self._opt_cards: dict[str, _PlotCard] = {}
        for row, col, key, title, unit, color in specs:
            plt = OptMetricPlot(key, title, color=color, parent=page)
            card = _PlotCard(title, plt, unit=unit, parent=page)
            self._opt_plots[key] = plt
            self._opt_cards[key] = card
            grid.addWidget(card, row, col)

        self._wire_sync_group([self.energy_plot, *self._opt_plots.values()], selectable=True)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        for r in range(2):
            grid.setRowStretch(r, 1)
        return page

    def _make_table(self, headers: list[str], *, selectable: bool = False) -> QTableWidget:
        tbl = QTableWidget(0, len(headers), self)
        tbl.setObjectName("jmTable")
        tbl.setHorizontalHeaderLabels(headers)
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.setSelectionMode(
            QTableWidget.SelectionMode.SingleSelection
            if selectable else QTableWidget.SelectionMode.NoSelection
        )
        tbl.setAlternatingRowColors(False)
        hdr = tbl.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setStretchLastSection(True)
        return tbl

    def _build_irc_page(self) -> QWidget:
        page = QWidget(self._stack)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._irc_energy_plot = ProfileLinePlot(
            selectable=True, x_integer=True, empty_msg=tr("等待 IRC 路径步输出…"), parent=page
        )

        def _on_irc_unit(u: str) -> None:
            self._irc_energy_plot.set_unit(u)
            if self._last_snap:
                self._update_irc(self._last_snap)
                self._update_selected_footer(self._last_snap)

        irc_sw = self._irc_units = _unit_choice(page, _on_irc_unit)
        self._card_irc_e = _PlotCard(
            tr("IRC 能量剖面"), self._irc_energy_plot, unit="kcal/mol", right_widget=irc_sw, parent=page
        )
        grid.addWidget(self._card_irc_e, 0, 0, 1, 2)

        self._irc_grad_plot = ThresholdMetricPlot(
            empty_msg=tr("等待 IRC 梯度收敛数据…"), selectable=True, parent=page
        )
        self._card_irc_g = _PlotCard(
            tr("IRC 梯度收敛"), self._irc_grad_plot, unit="Eh/Bohr", parent=page
        )
        grid.addWidget(self._card_irc_g, 1, 0)

        self._irc_table = self._make_table(
            [tr("编号"), tr("方向"), tr("步数"), tr("相对能量"), tr("能量 (Eh)"), tr("最大梯度")],
            selectable=True,
        )
        self._irc_table.cellClicked.connect(self._on_irc_row_clicked)
        self._card_irc_tbl = _PlotCard(tr("反应路径点明细"), self._irc_table, unit="kcal/mol", parent=page)
        grid.addWidget(self._card_irc_tbl, 1, 1)

        self._irc_energy_plot.pointSelected.connect(self.select_irc_step)
        self._irc_grad_plot.pointSelected.connect(self.select_irc_step)
        self._wire_sync_group([self._irc_energy_plot, self._irc_grad_plot], selectable=False)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        return page

    def _build_scan_page(self) -> QWidget:
        page = QWidget(self._stack)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._scan_pes_plot = ProfileLinePlot(
            selectable=True, x_integer=False, empty_msg=tr("等待扫描势能面数据…"), parent=page
        )

        def _on_scan_unit(u: str) -> None:
            self._scan_pes_plot.set_unit(u)
            if self._last_snap:
                self._update_scan(self._last_snap)
                self._update_selected_footer(self._last_snap)

        scan_sw = self._scan_units = _unit_choice(page, _on_scan_unit)
        self._card_scan_pes = _PlotCard(
            tr("扫描势能面"), self._scan_pes_plot, unit="kcal/mol", right_widget=scan_sw, parent=page
        )
        grid.addWidget(self._card_scan_pes, 0, 0, 1, 2)

        self._scan_sub_stack = QStackedWidget(page)
        self._scan_opt_plot = ThresholdMetricPlot(
            empty_msg=tr("等待扫描步内收敛数据…"), selectable=False, parent=page
        )
        self._scan_rigid_plot = ProfileLinePlot(
            selectable=True, x_integer=True, empty_msg=tr("等待刚性扫描 SCF 统计…"), parent=page
        )
        self._scan_sub_stack.addWidget(self._scan_opt_plot)
        self._scan_sub_stack.addWidget(self._scan_rigid_plot)
        self._card_scan_sub = _PlotCard(
            tr("步内几何优化收敛"), self._scan_sub_stack, unit="Eh/Bohr", parent=page
        )
        grid.addWidget(self._card_scan_sub, 1, 0)

        self._scan_table = self._make_table(
            [tr("扫描步"), tr("扫描坐标"), tr("能量 (Eh)"), tr("相对能量"), tr("优化步 / 状态")],
            selectable=True,
        )
        self._scan_table.cellClicked.connect(self._on_scan_row_clicked)
        self._card_scan_tbl = _PlotCard(tr("扫描步明细"), self._scan_table, unit="", parent=page)
        grid.addWidget(self._card_scan_tbl, 1, 1)

        self._scan_pes_plot.pointSelected.connect(self.select_scan_step)
        self._scan_rigid_plot.pointSelected.connect(self.select_scan_step)
        self._wire_sync_group([self._scan_pes_plot])
        self._wire_sync_group([self._scan_opt_plot])
        self._wire_sync_group([self._scan_rigid_plot])
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        return page

    def _build_neb_page(self) -> QWidget:
        page = QWidget(self._stack)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._neb_mep_plot = ProfileLinePlot(
            selectable=True, x_integer=False, empty_msg=tr("等待 NEB 路径汇总…"), parent=page
        )

        def _on_neb_unit(u: str) -> None:
            self._neb_mep_plot.set_unit(u)
            if self._last_snap:
                self._update_neb(self._last_snap)
                self._update_selected_footer(self._last_snap)

        neb_sw = self._neb_units = _unit_choice(page, _on_neb_unit)
        self._card_neb_mep = _PlotCard(
            tr("NEB 最小能量路径"), self._neb_mep_plot, unit="kcal/mol", right_widget=neb_sw, parent=page
        )
        grid.addWidget(self._card_neb_mep, 0, 0, 1, 2)

        self._neb_force_plot = ThresholdMetricPlot(
            empty_msg=tr("等待 NEB 力收敛迭代…"), selectable=False, parent=page
        )
        self._card_neb_f = _PlotCard(
            tr("NEB 力收敛趋势"), self._neb_force_plot, unit="Eh/Bohr", parent=page
        )
        grid.addWidget(self._card_neb_f, 1, 0)

        self._neb_table = self._make_table(
            [tr("像点"), tr("距离 (Å)"), tr("相对能量"), tr("能量 (Eh)"), "Max|Fp|"],
            selectable=True,
        )
        self._neb_table.cellClicked.connect(self._on_neb_row_clicked)
        self._card_neb_tbl = _PlotCard(tr("像点能量表"), self._neb_table, unit="", parent=page)
        grid.addWidget(self._card_neb_tbl, 1, 1)

        self._neb_mep_plot.pointSelected.connect(self.select_neb_image)
        self._wire_sync_group([self._neb_mep_plot])
        self._wire_sync_group([self._neb_force_plot])
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        return page

    def _build_freq_page(self) -> QWidget:
        page = QWidget(self._stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self._freq_progress = QProgressBar(page)
        self._freq_progress.setTextVisible(False)
        self._freq_progress.setFixedHeight(9)
        self._freq_progress.setStyleSheet(
            f"QProgressBar {{ background: {T.SURFACE_SUNKEN}; border: none; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background: {T.ACCENT}; border-radius: 4px; }}"
        )
        self._freq_status = _PlotCard(tr("频率计算进度"), self._freq_progress, parent=page)
        layout.addWidget(self._freq_status)
        self._freq_charts = QWidget(page)
        grid = QGridLayout(self._freq_charts)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        self._cp_error = ThresholdMetricPlot(parent=page)
        self._cp_done = ProfileLinePlot(parent=page)
        self._cp_time = ProfileLinePlot(parent=page)
        for plot in (self._cp_done,self._cp_time):
            plot.setMinimumHeight(67)
        self._cp_error_card = _PlotCard(tr("最大残差"), self._cp_error, unit="‖err‖ₘₐₓ · lg", parent=page)
        self._cp_done_card = _PlotCard(tr("已收敛方程"), self._cp_done, unit="CP-SCF", parent=page)
        self._cp_time_card = _PlotCard(tr("单次迭代耗时"), self._cp_time, unit="s", parent=page)
        grid.addWidget(self._cp_error_card, 0, 0, 2, 1)
        grid.addWidget(self._cp_done_card, 0, 1)
        grid.addWidget(self._cp_time_card, 1, 1)
        grid.setColumnStretch(0, 5)
        grid.setColumnStretch(1, 4)
        layout.addWidget(self._freq_charts, 1)
        self._wire_sync_group([self._cp_error, self._cp_done, self._cp_time])
        self._displacements = DisplacementMap(page)
        self._displacement_card = _PlotCard(tr("数值位移"), self._displacements, parent=page)
        layout.addWidget(self._displacement_card, 1)
        self._freq_idle = QLabel(page)
        self._freq_idle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._freq_idle.setStyleSheet(f"color: {T.TEXT_2}; font-size: 11pt;")
        layout.addWidget(self._freq_idle, 1)
        return page

    def _build_esd_page(self):
        from .esd_progress import EsdPage
        self.esd_page = EsdPage(self)
        return self.esd_page

    def _build_tddft_page(self) -> QWidget:
        page = QWidget(self._stack)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._tddft_uv_plot = StickSpectrumPlot(empty_msg=tr("等待激发态输出…"), parent=page)

        def _on_td_unit(u: str) -> None:
            self._tddft_unit = u
            self._card_tddft_uv.set_unit(("nm" if u == "nm" else "eV")+" · f")
            if self._last_snap:
                self._update_tddft(self._last_snap)

        td_sw, _ = _make_pill_switcher([("nm", "nm"), ("ev", "eV")], _on_td_unit, page)
        self._card_tddft_uv = _PlotCard(
            tr("紫外-可见吸收棒谱"), self._tddft_uv_plot, unit="nm · f", right_widget=td_sw, parent=page
        )
        grid.addWidget(self._card_tddft_uv, 0, 0)

        self._tddft_table = self._make_table(
            [tr("跃迁"),tr("能量 (eV)"),tr("波长 (nm)"),tr("振子强度 f")],selectable=True)
        self._td_tables = QComboBox(page)
        self._td_tables.setAccessibleName(tr("吸收表"))
        self._td_tables.currentIndexChanged.connect(self._td_change_table)
        self._td_tables.hide()
        self._tddft_table.cellClicked.connect(lambda i,_: self._td_select(i))
        self._tddft_uv_plot._selectable = True
        self._tddft_uv_plot.pointSelected.connect(self._td_select)
        self._card_tddft_tbl = _PlotCard(tr("电子激发态列表"), self._tddft_table,
                                        right_widget=self._td_tables, parent=page)
        grid.addWidget(self._card_tddft_tbl, 1, 0)

        self._wire_sync_group([self._tddft_uv_plot])
        grid.setColumnStretch(0, 1)
        grid.setRowStretch(0, 3)
        grid.setRowStretch(1, 2)
        return page

    def _build_md_page(self) -> QWidget:
        page = QWidget(self._stack)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._md_etot_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)
        self._md_epot_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)
        self._md_temp_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)
        self._md_ekin_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)

        def _on_md_unit(u: str) -> None:
            for plot in (self._md_etot_plot, self._md_epot_plot, self._md_ekin_plot):
                plot.set_unit(u)
            if self._last_snap:
                self._update_md(self._last_snap)

        md_sw = self._md_units = _unit_choice(page,_on_md_unit)
        self._card_md_etot = _PlotCard(
            tr("总能量 (Etot)"), self._md_etot_plot, unit="kcal/mol", right_widget=md_sw, parent=page
        )
        self._card_md_epot = _PlotCard(tr("势能 (Epot)"), self._md_epot_plot, unit="kcal/mol", parent=page)
        self._card_md_temp = _PlotCard(tr("体系温度"), self._md_temp_plot, unit="K", parent=page)
        self._card_md_ekin = _PlotCard(tr("动能 (Ekin)"), self._md_ekin_plot, unit="kcal/mol", parent=page)

        grid.addWidget(self._card_md_etot, 0, 0)
        grid.addWidget(self._card_md_epot, 0, 1)
        grid.addWidget(self._card_md_temp, 1, 0)
        grid.addWidget(self._card_md_ekin, 1, 1)

        self._wire_sync_group([self._md_etot_plot, self._md_epot_plot, self._md_temp_plot, self._md_ekin_plot])
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        return page

    def _build_scf_page(self) -> QWidget:
        """SCF 迭代 2×2 四联实时监控视图（自动与几何优化所选步同步，也支持手动前后切轮）。"""
        page = QWidget(self._stack)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        cyc_bar = QFrame(page)
        cyc_bar.setObjectName("jmMiniTrack")
        cl = QHBoxLayout(cyc_bar)
        cl.setContentsMargins(2, 2, 2, 2)
        cl.setSpacing(3)
        self._btn_scf_prev = QPushButton("‹", cyc_bar)
        self._btn_scf_prev.setObjectName("jmMiniStep")
        self._btn_scf_prev.setToolTip(tr("上一轮 SCF"))
        self._btn_scf_prev.clicked.connect(lambda: self._step_scf_block(-1))
        self._lbl_scf_cyc = QLabel(tr("最新"), cyc_bar)
        self._lbl_scf_cyc.setFont(_ui_font(T.FONT_CAPTION, bold=True, mono=True))
        self._lbl_scf_cyc.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none; padding: 0 4px;")
        self._btn_scf_next = QPushButton("›", cyc_bar)
        self._btn_scf_next.setObjectName("jmMiniStep")
        self._btn_scf_next.setToolTip(tr("下一轮 SCF / 回到最新"))
        self._btn_scf_next.clicked.connect(lambda: self._step_scf_block(+1))
        cl.addWidget(self._btn_scf_prev)
        cl.addWidget(self._lbl_scf_cyc)
        cl.addWidget(self._btn_scf_next)
        self._scf_cyc_bar = cyc_bar

        self._scf_energy_plot = ScfSinglePlot("energy", page)
        self._scf_de_plot = ScfSinglePlot("delta_e", page)
        self._scf_dp_plot = ScfSinglePlot("density", page)
        self._scf_res_plot = ScfSinglePlot("residual", page)

        self._card_scf_e = _PlotCard(
            tr("SCF 能量"), self._scf_energy_plot, unit="|E−Eₙ| · Eh · lg", right_widget=cyc_bar, parent=page
        )
        self._card_scf_de = _PlotCard(
            tr("能量变化 |ΔE|"), self._scf_de_plot, unit="Eh · lg", parent=page
        )
        self._card_scf_dp = _PlotCard(
            tr("密度变化"), self._scf_dp_plot, unit="lg", parent=page
        )
        self._card_scf_res = _PlotCard(
            tr("收敛残差"), self._scf_res_plot, unit="lg", parent=page
        )

        grid.addWidget(self._card_scf_e, 0, 0)
        grid.addWidget(self._card_scf_de, 0, 1)
        grid.addWidget(self._card_scf_dp, 1, 0)
        grid.addWidget(self._card_scf_res, 1, 1)

        self._wire_sync_group([
            self._scf_energy_plot, self._scf_de_plot,
            self._scf_dp_plot, self._scf_res_plot,
        ])
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        return page

    def _build_resources_page(self) -> QWidget:
        """2×2 实时资源监控视图。"""
        page = QWidget(self._stack)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._cpu_plot = ResourceLinePlot("cpu", page)
        self._card_cpu = _PlotCard(tr("CPU 占用率"), self._cpu_plot, unit="%", parent=page)
        grid.addWidget(self._card_cpu, 0, 0)

        self._mem_plot = ResourceLinePlot("mem", page)
        self._card_mem = _PlotCard(tr("内存占用"), self._mem_plot, unit=tr("左侧 % · 右侧 MiB"), parent=page)
        grid.addWidget(self._card_mem, 0, 1)

        self._scr_plot = ResourceLinePlot("disk_io", page)
        self._card_scr = _PlotCard(
            tr("ORCA 磁盘使用量"),
            self._scr_plot,
            unit=tr("速率 MiB/s · 累计 MiB"),
            parent=page,
        )
        grid.addWidget(self._card_scr, 1, 0)

        self._mod_stack = QStackedWidget(page)
        self.memory_plot = MemoryModulePlot(self._mod_stack)
        self.memory_plot.hoverReadout.connect(self._on_chart_hover_text)
        self._proc_table = QTableWidget(0, 8, self._mod_stack)
        self._proc_table.setObjectName("jmTable")
        self._proc_table.setHorizontalHeaderLabels([
            "PID", tr("进程"), tr("私有提交量 MiB") if os.name == "nt" else "RSS (MiB)", tr("全机 CPU %"),
            tr("读速 MiB/s"), tr("写速 MiB/s"), tr("累计读 MiB"), tr("累计写 MiB"),
        ])
        self._proc_table.verticalHeader().setVisible(False)
        self._proc_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._proc_table.horizontalHeader().setStretchLastSection(True)
        self._proc_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._mod_stack.addWidget(self.memory_plot)
        self._mod_stack.addWidget(self._proc_table)

        mod_sw, _ = _make_pill_switcher(
            [("mod", tr("模块")), ("proc", tr("进程"))],
            lambda k: self._mod_stack.setCurrentIndex(0 if k == "mod" else 1),
            page,
        )
        self._card_mod = _PlotCard(tr("内存"), self._mod_stack, unit="MB", right_widget=mod_sw, parent=page)
        self._mod_stack.currentChanged.connect(lambda *_: self._resource_summary(
            self._last_snap or {}, self._last_res or {}))
        self._mem_plot.memory_kind = tr("私有提交量") if os.name == "nt" else "RSS"
        if self.remote:
            for card in (self._card_cpu, self._card_mem, self._card_scr):
                card.set_readout("—", sub=tr("远程资源采样不可用"))
        grid.addWidget(self._card_mod, 1, 1)

        self._wire_sync_group([self._cpu_plot, self._mem_plot, self._scr_plot])
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        return page

    def _build_log_page(self) -> QWidget:
        """类 IDE 语义代码高亮的实时输出日志控制台卡片（纯白通透 + 1px 发丝隔线）。"""
        card = QFrame(self._stack)
        card.setObjectName("jmCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        head = QWidget(card)
        bar = QHBoxLayout(head)
        bar.setContentsMargins(13, 9, 13, 9)
        bar.setSpacing(8)

        flt_sw, _ = _make_pill_switcher(
            [("all", tr("全部")), ("key", tr("关键步")), ("alert", tr("告警/错误"))],
            self._set_log_mode,
            head,
        )
        bar.addWidget(flt_sw)

        self._log_search = QLineEdit(head)
        self._log_search.setObjectName("jmSearch")
        self._log_search.setPlaceholderText(tr("检索 ORCA 输出内容…"))
        self._log_search.textChanged.connect(lambda _t: self._refresh_log(force=True))
        bar.addWidget(self._log_search, 1)

        self._chk_autoscroll = QCheckBox(tr("自动滚动"), head)
        self._chk_autoscroll.setObjectName("jmCheck")
        self._chk_autoscroll.setChecked(True)
        self._chk_autoscroll.setFont(_ui_font(T.FONT_CAPTION))
        bar.addWidget(self._chk_autoscroll)

        btn_copy = QPushButton(tr("复制"), head)
        btn_copy.setObjectName("jmGhostBtn")
        btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self._log_view.toPlainText()))
        bar.addWidget(btn_copy)

        btn_bot = QPushButton(tr("末尾"), head)
        btn_bot.setObjectName("jmGhostBtn")
        btn_bot.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_bot.clicked.connect(self._scroll_log_bottom)
        bar.addWidget(btn_bot)
        v.addWidget(head)

        line = QFrame(card)
        line.setObjectName("jmHairline")
        line.setFixedHeight(1)
        v.addWidget(line)

        self._log_view = QPlainTextEdit(card)
        self._log_view.setObjectName("jmLog")
        self._log_view.setReadOnly(True)
        self._log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._log_view.setFont(_ui_font(8.6, mono=True))
        self._log_view.document().setMaximumBlockCount(4000)
        self._log_highlighter = _OrcaLogHighlighter(self._log_view.document())
        v.addWidget(self._log_view, 1)
        return card

    # ------------------------------------------------------------ 跨图与 SCF 同步选步

    def _available_opt_steps(self) -> list[int]:
        snap = self._last_snap or {}
        cycles = snap.get("opt_cycles") or []
        if cycles:
            return sorted({int(c["cycle"]) for c in cycles} | (self.energy_plot.final_steps if "opt" in self._view_index else set()))
        n = len(snap.get("energies") or [])
        return list(range(1, n + 1))

    @staticmethod
    def _find_scf_block_index(blocks: list[dict], step: int) -> int | None:
        if not blocks:
            return None
        for idx, blk in enumerate(blocks):
            if blk.get("opt_cycle") == int(step):
                return idx
        for idx, blk in enumerate(blocks):
            if blk.get("phase") == "final" and int(step) == max(
                    (item.get("opt_cycle") or 0 for item in blocks),default=0)+1:
                return idx
        if not any(b.get("opt_cycle") for b in blocks) and 1 <= int(step) <= len(blocks):
            return int(step)-1
        return None

    def _on_opt_point_clicked(self, step: int) -> None:
        if self._selected_opt_step == int(step):
            self.select_opt_step(None)
        else:
            self.select_opt_step(int(step))

    def _nudge_selected_step(self, delta: int) -> None:
        if self._active_tab == "irc":
            path = (self._last_snap.get("irc_data") or {}).get("path") or []
            steps = [int(pt.get("idx", i + 1)) for i, pt in enumerate(path)]
            cur = self._selected_irc_step
            fn = self.select_irc_step
        elif self._active_tab == "scan":
            s_steps = (self._last_snap.get("scan_data") or {}).get("steps") or []
            steps = [int(s.get("step", i + 1)) for i, s in enumerate(s_steps)]
            cur = self._selected_scan_step
            fn = self.select_scan_step
        elif self._active_tab == "neb":
            imgs = (self._last_snap.get("neb_data") or {}).get("images") or []
            steps = [int(im.get("image", i)) for i, im in enumerate(imgs)]
            cur = self._selected_neb_img
            fn = self.select_neb_image
        elif self._active_tab == "opt":
            steps = self._available_opt_steps()
            cur = self._selected_opt_step
            fn = self.select_opt_step
        else:
            return
        if not steps:
            return
        if cur is None:
            target = steps[-1] if delta < 0 else steps[0]
        else:
            try:
                pos = steps.index(cur)
            except ValueError:
                pos = len(steps) - 1
            pos = max(0, min(len(steps) - 1, pos + delta))
            target = steps[pos]
        fn(target)

    def _clear_active_selection(self) -> None:
        if self._active_tab == "irc":
            self.select_irc_step(None)
        elif self._active_tab == "scan":
            self.select_scan_step(None)
        elif self._active_tab == "neb":
            self.select_neb_image(None)
        else:
            self.select_opt_step(None)

    def select_irc_step(self, idx: int | None) -> None:
        self._selected_irc_step = None if (idx is None or self._selected_irc_step == int(idx)) else int(idx)
        sel_x = float(self._selected_irc_step) if self._selected_irc_step is not None else None
        self._irc_energy_plot.set_selected_x(sel_x)
        self._irc_grad_plot.set_selected_x(sel_x)
        if hasattr(self, "_irc_table"):
            self._irc_table.blockSignals(True)
            try:
                self._irc_table.clearSelection()
                if self._selected_irc_step is not None:
                    for r in range(self._irc_table.rowCount()):
                        it = self._irc_table.item(r, 0)
                        if it is not None and it.data(Qt.ItemDataRole.UserRole) == self._selected_irc_step:
                            self._irc_table.selectRow(r)
                            break
            finally:
                self._irc_table.blockSignals(False)
        if self._last_snap:
            self._refresh_irc_readouts(self._last_snap)
            self._update_selected_footer(self._last_snap)
        if self._linked_to_main and self._selected_irc_step is not None and self._on_select_step is not None:
            self._on_select_step(self.output_path, int(self._selected_irc_step), self._live_sync)

    def _on_irc_row_clicked(self, row: int, _col: int) -> None:
        it = self._irc_table.item(row, 0)
        if it is not None:
            sid = it.data(Qt.ItemDataRole.UserRole)
            if sid is not None:
                self.select_irc_step(int(sid))

    def select_scan_step(self, step: int | None) -> None:
        self._selected_scan_step = None if (step is None or self._selected_scan_step == int(step)) else int(step)
        sel_x = float(self._selected_scan_step) if self._selected_scan_step is not None else None
        self._scan_pes_plot.set_selected_x(sel_x)
        self._scan_rigid_plot.set_selected_x(sel_x)
        if hasattr(self, "_scan_table"):
            self._scan_table.blockSignals(True)
            try:
                self._scan_table.clearSelection()
                if self._selected_scan_step is not None:
                    for r in range(self._scan_table.rowCount()):
                        it = self._scan_table.item(r, 0)
                        if it is not None and it.data(Qt.ItemDataRole.UserRole) == self._selected_scan_step:
                            self._scan_table.selectRow(r)
                            break
            finally:
                self._scan_table.blockSignals(False)
        if self._last_snap:
            self._refresh_scan_sub_panel(self._last_snap)
            self._refresh_scan_readouts(self._last_snap)
            self._update_selected_footer(self._last_snap)
        if self._linked_to_main and self._selected_scan_step is not None and self._on_select_step is not None:
            self._on_select_step(self.output_path, int(self._selected_scan_step), self._live_sync)

    def _on_scan_row_clicked(self, row: int, _col: int) -> None:
        it = self._scan_table.item(row, 0)
        if it is not None:
            sid = it.data(Qt.ItemDataRole.UserRole)
            if sid is not None:
                self.select_scan_step(int(sid))

    def select_neb_image(self, img: int | None) -> None:
        self._selected_neb_img = None if (img is None or self._selected_neb_img == int(img)) else int(img)
        sel_x = float(self._selected_neb_img) if self._selected_neb_img is not None else None
        self._neb_mep_plot.set_selected_x(sel_x)
        if hasattr(self, "_neb_table"):
            self._neb_table.blockSignals(True)
            try:
                self._neb_table.clearSelection()
                if self._selected_neb_img is not None:
                    for r in range(self._neb_table.rowCount()):
                        it = self._neb_table.item(r, 0)
                        if it is not None and it.data(Qt.ItemDataRole.UserRole) == self._selected_neb_img:
                            self._neb_table.selectRow(r)
                            break
            finally:
                self._neb_table.blockSignals(False)
        if self._last_snap:
            self._refresh_neb_readouts(self._last_snap)
            self._update_selected_footer(self._last_snap)
        if self._linked_to_main and self._selected_neb_img is not None and self._on_select_step is not None:
            self._on_select_step(self.output_path, int(self._selected_neb_img) + 1, self._live_sync)

    def _on_neb_row_clicked(self, row: int, _col: int) -> None:
        it = self._neb_table.item(row, 0)
        if it is not None:
            sid = it.data(Qt.ItemDataRole.UserRole)
            if sid is not None:
                self.select_neb_image(int(sid))

    def select_opt_step(self, step: int | None) -> None:
        """选中（或取消选中）指定几何优化步：同步高亮全部 6 图、更新数值，并切换对应 SCF 轮次。"""
        if "opt" not in self._view_index:
            if step is None:
                return
            self._ensure_analysis("opt")
            self._update_opt(self._last_snap)
        self._selected_opt_step = int(step) if step is not None else None
        sel_x = float(self._selected_opt_step) if self._selected_opt_step is not None else None

        self.energy_plot.set_selected_x(sel_x)
        for plt in self._opt_plots.values():
            plt.set_selected_x(sel_x)

        snap = self._last_snap or {}
        blocks = snap.get("scf_blocks") or []
        if self._selected_opt_step is not None:
            self._scf_block_idx = self._find_scf_block_index(blocks, self._selected_opt_step)
        else:
            self._scf_block_idx = None

        self._update_step_chip()
        self._relayout_header()
        if snap:
            self._refresh_opt_readouts(snap)
            if self._active_tab=="scf" or not self._managed:
                self._update_scf(snap)
            self._update_selected_footer(snap)
        if (
            self._linked_to_main
            and self._selected_opt_step is not None
            and self._on_select_step is not None
        ):
            self._on_select_step(self.output_path, int(self._selected_opt_step), self._live_sync)

    def _update_step_chip(self) -> None:
        if self._selected_opt_step is None:
            self._btn_step_chip.hide()
            return
        steps = self._available_opt_steps()
        tot = f" / {steps[-1]}" if steps else ""
        self._btn_step_chip.setText(self.energy_plot.label(self._selected_opt_step) + ("" if self._selected_opt_step in self.energy_plot.final_steps else tot) + "  ×")
        self._btn_step_chip.show()

    def _set_footer_text(self, text: str) -> None:
        self._footer_raw_text = text
        self._lbl_hover.setToolTip(text)
        extra=self._jobs_button.sizeHint().width()+8 if not self._jobs_button.isHidden() else 0
        room = max(120,self.width()-58-extra)
        fm = self._lbl_hover.fontMetrics()
        info = getattr(self,"_footer_meta","")
        full = fm.horizontalAdvance(text)
        space = room - full - 12
        if space < 118:
            space = 0
        self._lbl_meta.setVisible(space>0)
        self._lbl_meta.setText(self._lbl_meta.fontMetrics().elidedText(info,Qt.ElideRight,max(0,space)))
        self._lbl_hover.setText(fm.elidedText(text, Qt.ElideRight, room))

    def _default_footer_for_tab(self) -> str:
        if self._active_tab == "log":
            return tr("实时日志")
        if self._active_tab == "freq" and not (self._last_snap or {}).get("freq", {}).get("iterations"):
            return tr("运行状态以输出文件为准")
        gesture = tr("左键平移 · 滚轮缩放 · 右键框选放大 · 双击复位")
        if self._active_tab == "opt":
            return tr("单击选步 · ←/→ 切步") + " · " + gesture
        if self._active_tab in ("irc", "scan", "neb"):
            return tr("单击同步结构") + " · " + gesture
        return gesture

    def _update_selected_footer(self, snap: dict) -> None:
        if self._active_tab == "opt":
            if self._selected_opt_step is None:
                self._set_footer_text(self._default_footer_for_tab())
                return
            step = self._selected_opt_step
            parts = [self.energy_plot.label(step)]
            ev = self.energy_plot.value_at_step(step)
            if ev is not None:
                e, de_k = ev
                parts.append(f"E {e:.6f} Eh")
                if de_k is not None:
                    parts.append(f"ΔE {fmt(de_k,5,signed=True)} {SYMBOL[self.energy_plot._unit]}")
            rg = self._opt_plots["rms_grad"].value_at_step(step)
            mg = self._opt_plots["max_grad"].value_at_step(step)
            if rg is not None and mg is not None:
                parts.append(f"Grad {rg[0]:.3e}/{mg[0]:.3e} {self._opt_plots['rms_grad']._unit}")
            blocks = snap.get("scf_blocks") or []
            scf_i = self._find_scf_block_index(blocks, step)
            if scf_i is not None:
                parts.append(tr("SCF #{i}（{n} 步）", i=scf_i + 1,
                                n=len(blocks[scf_i].get("rows") or [])))
            self._set_footer_text(" │ ".join(parts))
            return
        if self._active_tab == "irc" and self._selected_irc_step is not None:
            res = self._irc_energy_plot.value_at_step(self._selected_irc_step)
            if res is not None:
                pt, yv = res
                self._set_footer_text(self._irc_energy_plot.hover_text(pt,yv))
                return
        if self._active_tab == "scan" and self._selected_scan_step is not None:
            res = self._scan_pes_plot.value_at_step(self._selected_scan_step)
            if res is not None:
                pt, yv = res
                self._set_footer_text(self._scan_pes_plot.hover_text(pt,yv))
                return
        if self._active_tab == "neb" and self._selected_neb_img is not None:
            res = self._neb_mep_plot.value_at_step(self._selected_neb_img)
            if res is not None:
                pt, yv = res
                self._set_footer_text(self._neb_mep_plot.hover_text(pt,yv))
                return
        self._set_footer_text(self._default_footer_for_tab())

    def _on_chart_hover_text(self, text: str) -> None:
        if text:
            self._set_footer_text(text)
        elif self._last_snap:
            self._update_selected_footer(self._last_snap)
        else:
            self._set_footer_text(self._default_footer_for_tab())

    # ------------------------------------------------------------ 视图切换与辅助

    def _on_nav_clicked(self, key: str) -> None:
        self._user_picked_tab = True
        self._switch_view(key)

    def _switch_view(self, key: str, *, _auto: bool = False) -> None:
        self._ensure_analysis(key)
        if key not in self._view_index:
            return
        if not _auto:
            self._user_picked_tab = True
        self._active_tab = key
        for k, btn in self._nav_btns.items():
            active = k == key
            btn.setChecked(active)
            btn.setIcon(make_nav_icon(k, T.TEXT if active else T.TEXT_MUTED, 13))
        self._stack.setCurrentIndex(self._view_index[key])
        if key == "log":
            self._refresh_log(force=True)
        elif key == "opt" and self._last_snap:
            self._update_opt(self._last_snap)
        elif key == "scf" and self._last_snap:
            self._update_scf(self._last_snap)
        elif key == "irc" and self._last_snap:
            self._update_irc(self._last_snap)
        elif key == "scan" and self._last_snap:
            self._update_scan(self._last_snap)
        elif key == "neb" and self._last_snap:
            self._update_neb(self._last_snap)
        elif key in ("nmr","response") and self._last_snap:
            self._update_property(self._last_snap)
        elif key == "freq" and self._last_snap:
            self._update_freq(self._last_snap)
        elif key == "esd" and self._last_snap:
            self.esd_page.refresh(self._last_snap)
        elif key == "tddft" and self._last_snap:
            self._update_tddft(self._last_snap)
        elif key == "md" and self._last_snap:
            self._update_md(self._last_snap)
        elif key == "resources" and self._last_snap:
            root_pid,ext_watch = self._sample_target(self._last_snap)
            if self._managed:
                self._flush_samples()
            if not self._resource_finished(self._last_snap):
                self._sample_resources(root_pid, ext_watch)
            self._resource_summary(self._last_snap, self._last_res)
            self.memory_plot.update_memory(self._last_snap.get("memory") or [], maxcore_mb=self._last_snap.get("maxcore_mb"))
        if self._last_snap:
            self._update_selected_footer(self._last_snap)
        else:
            self._set_footer_text(self._default_footer_for_tab())

    def _step_scf_block(self, delta: int) -> None:
        blocks = self._last_snap.get("scf_blocks") or []
        if len(blocks) <= 1:
            self._scf_block_idx = None
            return
        cur = (len(blocks) - 1) if self._scf_block_idx is None else self._scf_block_idx
        nxt = max(0, min(len(blocks) - 1, cur + delta))
        if nxt == len(blocks) - 1 and self._selected_opt_step is None:
            self._scf_block_idx = None
        else:
            self._scf_block_idx = nxt
            oc = blocks[nxt].get("opt_cycle")
            if oc is not None and self._selected_opt_step is not None:
                if "opt" not in self._view_index:
                    self._ensure_analysis("opt")
                    self._update_opt(self._last_snap)
                self._selected_opt_step = int(oc)
                self.energy_plot.set_selected_x(float(oc))
                for plt in self._opt_plots.values():
                    plt.set_selected_x(float(oc))
                self._update_step_chip()
                self._relayout_header()
                self._refresh_opt_readouts(self._last_snap)
                if self._linked_to_main and self._on_select_step is not None:
                    self._on_select_step(self.output_path, int(oc), self._live_sync)
        self._update_scf(self._last_snap)

    def _set_log_mode(self, mode: str) -> None:
        self._log_mode = mode
        self._refresh_log(force=True)

    def _scroll_log_bottom(self) -> None:
        c = self._log_view.textCursor()
        c.movePosition(QTextCursor.MoveOperation.End)
        self._log_view.setTextCursor(c)
        self._log_view.ensureCursorVisible()


    def _read_inp_route(self):
        if not os.path.isfile(self.inp_path):
            return None
        try:
            if (not self.is_inp and os.path.isfile(self.output_path)
                    and os.stat(self.inp_path).st_mtime_ns>os.stat(self.output_path).st_mtime_ns):
                return None
            with open(self.inp_path, "r", encoding="utf-8-sig", errors="replace") as fh:
                raw = fh.read(65536)
            return local_hints(raw)
        except OSError:
            return None

    # ------------------------------------------------------------ ORCA 进程启停

    def _is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _on_run_toggle_clicked(self) -> None:
        if self.remote:
            self._toggle_remote()
            return
        if self._is_running():
            self._confirm_stop()
        elif getattr(self, "_request_launch", None):
            self._request_launch(self.inp_path)
        else:
            from display.save_guard import confirm
            from core.job_files import reserve
            approved = confirm(self, self.inp_path, run=True, save=False)
            if approved is not None:
                try:
                    with reserve(self.inp_path, approved):
                        self.start_orca(raise_error=True)
                except (OSError, ValueError) as exc:
                    QMessageBox.warning(self, tr("启动 ORCA 计算失败"), str(exc))

    def _sync_buttons(self) -> None:
        running = self._is_running()
        can_start = self.is_inp and (not running) and os.path.isfile(self.inp_path)
        mode = "running" if running else "idle"
        btn = self.btn_run_toggle
        if self._run_toggle_mode != mode:
            self._run_toggle_mode = mode
            btn.setObjectName("jmDangerBtn" if running else "jmPrimaryBtn")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if running:
            btn.setText(tr("停止"))
            btn.setEnabled(True)
            btn.setIcon(make_nav_icon("stop", COL_ROSE, 11))
            btn.setIconSize(QSize(11, 11))
        else:
            btn.setText(tr("启动"))
            btn.setEnabled(can_start)
            btn.setIcon(make_nav_icon("play", T.TEXT if can_start else T.TEXT_MUTED, 12))
            btn.setIconSize(QSize(12, 12))
        btn.setToolTip(tr("点击启动按钮开始 ORCA 计算，或停止运行中的作业"))

        if self.remote:
            btn.setText(tr("继续监控") if self._remote_paused else tr("暂停监控"))
            btn.setEnabled(True)
            btn.setIcon(QIcon())
            btn.setToolTip(tr("仅控制本地读取，不会启动或停止远程作业。"))

        if hasattr(self, "btn_open_3d"):
            can_open = os.path.isfile(self.output_path) and self._has_current_output()
            self.btn_open_3d.setEnabled(can_open)
            self.btn_open_3d.setIcon(make_nav_icon("cube", T.TEXT_2 if can_open else T.TEXT_MUTED, 13))
        if hasattr(self, "btn_sync"):
            can_sync = (os.path.isfile(self.output_path) and self._has_current_output()) or self.is_inp
            self.btn_sync.setEnabled(can_sync)
            sync_col = T.SUCCESS_HOVER if (can_sync and self._live_sync) else (T.TEXT_2 if can_sync else T.TEXT_MUTED)
            self.btn_sync.setIcon(make_nav_icon("sync", sync_col, 13))

    def start_orca(self, *, raise_error: bool = False, process=None) -> None:
        if self.remote or not self.is_inp or self._is_running():
            return
        try:
            self._proc = process if process is not None else runner.launch(self.inp_path)
            self._started_at = time.monotonic()
            self._t0 = self._started_at
            self._2mkl_started = False
            if self._wave_token:
                self._wave_token.cancel()
            self.wave_button.hide()
            self.wave_result = None
            self._ever_launched_local = True
            self._monitor_saw_running = True
            self._auto_opened_out = False
            self._selected_opt_step = None
            self._scf_block_idx = None
            self._has_rendered_snap = False
            self._log_last_len = -1
            self._log_appended_chars = 0
            jh = getattr(self._proc, "_orca_job_handle", None)
            if jh is not None:
                setattr(self._proc, "_orca_job_handle", None)
            if self._sampling is self._res_mon:
                self._res_mon = runner.JobResourceMonitor(self.job_dir, self.job_stem)
            self._resource_pending.clear()
            self._res_mon.reset_io_totals(job_handle=jh)
            if "resources" in self._view_index:
                self._cpu_plot.reset_series()
                self._mem_plot.reset_series()
                self._scr_plot.reset_series()
            self._monitor = OutMonitor(self.output_path, tail_limit=512_000)
            self._log_request += 1
            self._last_snap = {}
            self._last_res = {}
        except OSError as exc:
            self._proc = None
            self._sync_buttons()
            if raise_error:
                raise
            QMessageBox.warning(self, tr("启动 ORCA 失败"), str(exc))
            return
        self._sync_buttons()

    def _confirm_stop(self) -> None:
        if self.remote or not self.is_inp or not self._is_running():
            return
        proc = self._proc
        answer = QMessageBox.question(
            self, tr("终止计算"),
            tr("确定终止本机计算 {name} 吗？\n{path}\n进程号 {pid}\n尚未写出的进度将丢失。",
               name=Path(self.output_path).name,path=self.inp_path,pid=proc.pid),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        # A modal question continues to process timer events.
        if answer==QMessageBox.StandardButton.Yes and not self._closed and self._proc is proc:
            self.stop_orca()

    def stop_orca(self) -> None:
        if self.remote or not self.is_inp or not self._is_running():
            return
        proc = self._proc
        pid = getattr(proc, "pid", None)
        try:
            if pid:
                runner.terminate_process_tree(pid)
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass
        self._sync_buttons()

    # ------------------------------------------------------------ 实时采样与刷新

    @staticmethod
    def _sync_signature(snap: dict) -> tuple:
        return (
            len(snap.get("opt_cycles") or []),
            int(snap.get("n_energy") or 0),
            len((snap.get("irc_data") or {}).get("path") or []),
            len((snap.get("scan_data") or {}).get("steps") or []),
            len((snap.get("neb_data") or {}).get("images") or []),
            len((snap.get("md_data") or {}).get("steps") or []),
            bool(snap.get("terminated")),
        )

    def _task_tabs_for_snap(self, snap: dict) -> tuple[tuple[str, ...], str]:
        task = str(snap.get("task") or "sp")
        has_opt = bool(snap.get("opt_cycles"))
        freq_info = snap.get("freq") or {}
        has_freq = bool(
            snap.get("has_freq")
            or freq_info.get("found")
            or freq_info.get("ir_peaks")
            or freq_info.get("numfreq_done")
            or task == "freq"
        )
        has_tddft = bool(snap.get("has_tddft") or snap.get("tddft") or task == "tddft")
        irc_info = snap.get("irc_data") or {}
        has_irc = bool(task == "irc" or irc_info.get("path"))
        scan_info = snap.get("scan_data") or {}
        has_scan = bool(task == "scan" or scan_info.get("steps"))
        neb_info = snap.get("neb_data") or {}
        has_neb = bool(task == "neb" or neb_info.get("images") or neb_info.get("iters"))
        md_info = snap.get("md_data") or {}
        has_md = bool(task == "md" or md_info.get("steps"))

        has_nmr = bool(snap.get("has_nmr") or task=="nmr")
        has_response = bool(snap.get("has_response") or task=="response")
        tabs = [key for key,enabled in (("irc",has_irc),("scan",has_scan),("neb",has_neb),
                ("md",has_md),("opt",task=="opt" or has_opt and not (has_irc or has_scan or has_neb)),
                ("freq",has_freq),("nmr",has_nmr),("response",has_response),("tddft",has_tddft)) if enabled]
        primary = tabs[0] if tabs else "scf"
        if not snap.get("active_property") and task=="tddft" and not has_opt:
            primary = "tddft"
        active = snap.get("active_property")
        if active=="electric":
            active = "response"
        if active in tabs and primary not in ("neb","scan","irc","md") and (primary!="opt" or snap.get("converged") or
                               not has_opt or freq_info.get("phase") in ("output","written")):
            primary = active
        elif not active and primary=="opt" and has_freq and freq_info.get("phase") and snap.get("converged"):
            primary = "freq"
        if (snap.get("esd") or {}).get("kind"):
            tabs.insert(0, "esd")
            primary = "esd"
        return tuple(tabs+["scf","resources","log"]),primary

    def _update_history(self,snap):
        available = bool(snap.get("history") or snap.get("job_count",1)>1 or len(snap.get("responses",[]))>1)
        self._jobs_button.setVisible(available)
        if available:
            label = (tr("作业 {n}",n=snap.get("job",1))+"/"+str(snap["job_count"])
                     if snap.get("job_count",1)>1 else tr("作业历史"))
            self._jobs_button.setText(label+"  ▾")

    def _show_history(self):
        from .response_page import history_dialog
        if self._last_snap:
            self._history_window = history_dialog(self,self._last_snap)

    def _result_ready(self,snap):
        if self._scheduled and self._scheduled.status!="done":
            return False
        if self.remote and (self._transport_issue or self._remote_paused):
            return False
        if (not snap.get("terminated") or snap.get("error_terminated")
                or not snap.get("properties_complete",True) or self._is_running()):
            return False
        if self._proc is not None and self._proc.poll() not in (0,None):
            return False
        job = getattr(self,"_scheduler_job",None)
        if job and job.state!="COMPLETED":
            return False
        if self.remote:
            if getattr(self,"_queue_job_id",None) and not job:
                return False
            return bool(getattr(self,"_remote_output_stable",False))
        return True

    def _show_property_result(self):
        if not self._result_ready(self._last_snap):
            return
        if self._on_sync_result:
            self._sync_to_main_viewer()
        else:
            self._open_in_main_viewer()

    def _update_property(self,snap):
        page = self._response_pages.get(self._active_tab)
        if page is not None:
            from core.cluster_jobs import FAILURES
            job = getattr(self,"_scheduler_job",None)
            failed = bool(job and job.state in FAILURES or self._proc and self._proc.poll() not in (0,None)
                          or self._scheduled and self._scheduled.status in ("failed","cancelled"))
            can_open = bool(self._result_ready(snap) and (self._on_open_result or self._on_sync_result))
            elapsed = time.monotonic()-self._started_at if self._started_at is not None else None
            page.refresh(snap,can_open,failed,elapsed,self._result_ready(snap))

    def _apply_task_mode(self, snap: dict) -> None:
        visible, primary = self._task_tabs_for_snap(snap)
        if self.remote:
            visible = tuple(tab for tab in visible if tab != "resources")
        changed = visible != self._visible_nav_keys

        scan_mode = (snap.get("scan_data") or {}).get("mode")
        scan_title = (
            tr("柔性扫描") if scan_mode == "relaxed"
            else (tr("刚性扫描") if scan_mode == "rigid" else tr("坐标扫描"))
        )
        if self._nav_btns["scan"].text() != scan_title:
            self._nav_btns["scan"].setText(scan_title)
            changed = True

        if visible != self._visible_nav_keys:
            self._visible_nav_keys = visible
            vis_set = set(visible)
            for k, btn in self._nav_btns.items():
                btn.setVisible(k in vis_set)

        target_tab = self._active_tab
        if target_tab not in visible or (not self._user_picked_tab and target_tab != primary):
            target_tab = primary

        if target_tab != self._active_tab or not self._has_rendered_snap:
            self._switch_view(target_tab, _auto=True)
        if changed and hasattr(self, "_nav_track"):
            self._nav_track.adjustSize()
            self._relayout_header()

    def _resource_finished(self, snap):
        if self._scheduled:
            return self._scheduled.status in ("done", "failed", "cancelled")
        if self._proc is not None:
            return self._proc.poll() is not None
        return bool(snap.get("terminated") or snap.get("error_terminated"))

    def _sample_target(self, snap):
        if self._scheduled:
            proc = self._scheduled._proc if self._scheduled.status == "running" else None
            return getattr(proc, "pid", None), False
        running = self._is_running()
        external = (
            not self.is_inp
            and not self._ever_launched_local
            and not running
            and not snap.get("terminated")
            and not snap.get("error_terminated")
        )
        return (self._proc.pid if running else None), external

    def _flush_samples(self):
        # Up to 300 distinct samples per job. Rebuild each plot only once on reveal.
        if not self._resource_pending:
            return
        plots = self._cpu_plot, self._mem_plot, self._scr_plot
        for plot in plots:
            plot.host_only = not self._last_res.get("attributed", True)
        while self._resource_pending:
            t, cpu, ram, disk = self._resource_pending.popleft()
            for plot, values in zip(plots, (cpu, ram, disk)):
                plot.append_point(t, *values, redraw=not self._resource_pending)
        self._update_resources(self._last_snap, self._last_res, update_memory=False, append=False)

    def _sample_resources(self, root_pid, ext_watch):
        if (self.remote or self._closed or self._resource_finished(self._last_snap)
                or not (root_pid or ext_watch)):
            return
        monitor = self._res_mon
        if self._sampling is monitor:
            return
        self._sampling = monitor
        reader = self._monitor
        self._last_sample = time.monotonic()

        def ready(res, err):
            if self._sampling is monitor:
                self._sampling = None
            from shiboken6 import isValid
            if self._closed or not isValid(self) or self._res_mon is not monitor:
                monitor.close()
                return
            # A background sample may return after the final line was read.
            if self._resource_finished(self._last_snap) or self._monitor is not reader:
                return
            if err is None:
                self._last_res = res
                if self._managed:
                    self._resource_pending.append(
                        (
                            time.monotonic() - self._t0,
                            (res.get("host_cpu_pct") or 0.0, res.get("orca_cpu_machine_pct") or 0.0),
                            (res.get("host_ram_pct") or 0.0, res.get("orca_private_mb") or 0.0),
                            tuple(
                                res.get(k) or 0.0
                                for k in (
                                    "orca_disk_read_mb_s",
                                    "orca_disk_write_mb_s",
                                    "orca_disk_read_total_mb",
                                    "orca_disk_write_total_mb",
                                )
                            ),
                        )
                    )
                    if self._presented and self._active_tab == "resources":
                        self._flush_samples()
                    self.monitor_updated.emit()
                elif self._presented:
                    self._update_resources(self._last_snap, res, update_memory=False)

        run_in_background(lambda: monitor.sample(root_pid=root_pid, monitor_external_orca=ext_watch),
                          on_done=ready, control=True)

    def _tick(self) -> None:
        if self._closed:
            return
        if self.remote:
            self._remote_tick()
            return
        if not self._scheduled_path():
            self._render_snapshot(False,self._monitor.snapshot(include_details=False))
            return
        monitor, hint = self._monitor, self._task_hint
        exited = (self._proc is not None and not self._is_running()) or (
             self._scheduled is not None and self._scheduled.status in ("done","failed","cancelled"))
        if self._reading is monitor:
            self._read_again = True
            return
        self._read_again = False

        def read():
            changed = monitor.read_new(cancelled=lambda: self._closed or self._monitor is not monitor,
                                       max_bytes=65536 if small else None)
            terminal = exited or not changed and monitor.terminal_tail
            snap = monitor.snapshot(task_hint=hint,include_details=False,finalize=terminal)
            return changed or snap is not self._last_snap,snap

        def ready(result, err):
            if self._reading is monitor:
                self._reading = None
            from shiboken6 import isValid
            if self._closed or not isValid(self) or self._monitor is not monitor or err is not None:
                return
            self._render_snapshot(*result)
            if self._read_again:
                self._tick()

        # A bounded fast path for tiny local files keeps the first status available
        # immediately. Large files, including subsequent increments, stay off Qt.
        try:
            small = max(monitor.offset, os.path.getsize(self.output_path)) <= 65536
        except OSError:
            small = not monitor.offset
        if small and (not self._managed or self._presented):
            ready(read(), None)
        else:
            self._reading = monitor
            run_in_background(read, on_done=ready)

    def _render_snapshot(self, new_data, snap):
        if self._last_snap and any(self._last_snap.get(k)!=snap.get(k) for k in ("job","file_revision","start_line")):
            self._user_picked_tab = False
            self._auto_opened_out = self._2mkl_started = False
            self._last_synced_sig = None
            self._monitor_saw_running = False
            self._selected_opt_step = self._selected_scan_step = self._selected_irc_step = None
            self._selected_neb_img = self._scf_block_idx = None
            self._has_rendered_snap = False
            self._received_once = False
            self._last_growth = float("-inf")
            self._last_received = self._observed_offset = None
            self._reset_plot_selection = True
        if new_data and self._monitor.offset and self._monitor.offset != self._observed_offset:
            if self._received_once:
                self._last_growth = time.monotonic()
            self._last_received = time.time()
        self._observed_offset = self._monitor.offset
        self._last_snap = snap

        running = self._is_running()
        if running:
            self._monitor_saw_running = True
        elif not self.remote and not self.is_inp and not self._received_once and os.path.isfile(self.output_path):
            # 打开一个尚未结束的外部 .out 文件进行实时跟踪时，完成后同样允许自动打开最新结果
            if not snap.get("terminated") and not snap.get("error_terminated"):
                self._monitor_saw_running = True
        self._received_once = True
        root_pid,ext_watch=self._sample_target(snap)
        # The module peak is part of the saved output. Preserve it and existing
        # traces while stopping all process/host sampling, even on tab re-entry.
        need_res = bool(root_pid or ext_watch or self._active_tab == "resources" or not self._has_rendered_snap)
        if (root_pid or ext_watch) and not self._resource_finished(snap) and (
            self._presented or time.monotonic() - self._last_sample >= 5.0
        ):
            self._sample_resources(root_pid, ext_watch)
        if self._managed:
            self.monitor_updated.emit()
        if self._presented:
            self._render_view(new_data, snap, running, need_res)
        else:
            self._display_dirty |= new_data or not self._has_rendered_snap
        self._follow_output(new_data, snap, running)

    def _render_view(self, new_data, snap, running, need_res):
        if getattr(self, "_reset_plot_selection", False):
            self._reset_plot_selection = False
            for name in (
                "energy_plot",
                "_scan_pes_plot",
                "_irc_energy_plot",
                "_irc_grad_plot",
                "_neb_mep_plot",
            ):
                if (plot := getattr(self, name, None)) is not None:
                    plot.set_selected_x(None)
            for plot in getattr(self, "_opt_plots", {}).values():
                plot.set_selected_x(None)
        res = self._last_res

        self._sync_buttons()
        old_tab=self._active_tab
        self._apply_task_mode(snap)
        just_switched = not self._has_rendered_snap or old_tab!=self._active_tab
        if self._managed and self._active_tab=="resources":
            self._flush_samples()
        self._update_property(snap)
        if new_data or need_res or not self._has_rendered_snap or not running:
            self._update_history(snap)
            self._update_header_footer(snap, res, running)
        if (new_data or not self._has_rendered_snap) and not (just_switched and self._managed):
            vis = {self._active_tab} if self._managed or self._has_rendered_snap else set(self._visible_nav_keys)
            if "opt" in vis:
                self._update_opt(snap)
            if "irc" in vis:
                self._update_irc(snap)
            if "scan" in vis:
                self._update_scan(snap)
            if "neb" in vis:
                self._update_neb(snap)
            if "freq" in vis:
                self._update_freq(snap)
            if "esd" in vis:
                self.esd_page.refresh(snap)
            if "tddft" in vis:
                self._update_tddft(snap)
            if "md" in vis:
                self._update_md(snap)
            if self._active_tab == "scf" or not self._managed and not self._has_rendered_snap:
                self._update_scf(snap)
        if need_res and (not self._managed or self._active_tab=="resources") and (new_data or not self._has_rendered_snap):
            self.memory_plot.update_memory(snap.get("memory") or [], maxcore_mb=snap.get("maxcore_mb"))
            self._resource_summary(snap, res)
        self._has_rendered_snap = True

        if self._active_tab == "log" and not just_switched and (new_data or self._log_last_len < 0):
            self._refresh_log(force=False)

    def _follow_output(self, new_data, snap, running):
        # A background reader may refresh an already linked document but never open
        # or select a different molecule. Explicit Main window and sync buttons still work.
        if self._live_sync and self._has_current_output() and os.path.isfile(self.output_path):
            cur_sig = self._sync_signature(snap)
            # Keep the latest step even when the next poll brings no new bytes.
            if new_data and cur_sig != self._last_synced_sig and any(cur_sig):
                self._live_sync_pending = True
            now_m = time.monotonic()
            due = bool(snap.get("terminated") and cur_sig != self._last_synced_sig) or (
                now_m - self._last_live_sync_ts >= 1.2
            )
            if self._live_sync_pending and due:
                accepted = self._sync_to_main_viewer(
                    target_step=self._selected_opt_step,
                    live_banner=True,
                    background=self._managed,
                )
                if accepted is not False:
                    self._live_sync_pending = False
                    self._last_synced_sig = cur_sig
                    self._last_live_sync_ts = now_m

        if not running and self._result_ready(snap):
            if self.is_inp and self._ever_launched_local and not self._2mkl_started:
                self._2mkl_started = True
                mode = settings.get("auto_molden", "molden")
                if mode:
                    from core.cancellation import CancellationToken
                    from core import wave
                    from shiboken6 import isValid

                    self._wave_token = token = CancellationToken()

                    def converted(pair, error):
                        if not isValid(self) or self._closed or self._wave_token is not token:
                            return
                        if not pair:
                            pair = (
                                wave.Request(str(Path(self.inp_path).with_suffix(".gbw"))),
                                wave.Result(category="invalid"),
                            )
                        self.wave_result = pair
                        result = pair[1]
                        self.wave_button.setText(
                            tr("查看轨道") if result.ok else tr("转换未完成 · 重试")
                        )
                        self.wave_button.setToolTip(
                            tr("查看轨道") if result.ok else wave.message(result.category)
                        )
                        self.wave_button.show()

                    run_in_background(
                        runner.run_orca_2mkl,
                        (self.inp_path,),
                        kwargs={"molden_mode": mode, "detailed": True},
                        token=token,
                        on_done=converted,
                    )
            if (
                self._monitor_saw_running
                and not self._auto_opened_out
                and os.path.isfile(self.output_path)
            ):
                # An enabled live link already handles the terminal step and any
                # retries. A second reload would discard its selected frame.
                if self._live_sync:
                    self._auto_opened_out = not self._live_sync_pending
                elif (self._on_background_sync if self._managed else self._on_sync_result) is not None:
                    accepted = self._sync_to_main_viewer(background=self._managed)
                    self._auto_opened_out = accepted is not False
                else:
                    self._auto_opened_out = True
                    if self._on_open_result is not None and not self._managed:
                        self._open_in_main_viewer()

    def _update_header_footer(self, snap: dict, res: dict, running: bool) -> None:
        terminated = bool(snap.get("terminated"))
        err_term = bool(snap.get("error_terminated") or self._proc and self._proc.poll() not in (None,0))
        converged = bool(snap.get("converged"))

        elapsed_tag = ""
        if running and self._started_at is not None:
            elapsed_tag = f" {_fmt_elapsed(time.monotonic() - self._started_at)}"
        elif snap.get("total_run_time"):
            elapsed_tag = f" {_fmt_orca_runtime(snap['total_run_time'])}"

        # 顶栏语义状态（完成态采用柔和薄荷绿底栏微染 + 醒目精致翠绿完成胶囊，克制而不刻意）
        done_ok = False
        job = getattr(self, "_scheduler_job", None)
        if job:
            from core.cluster_jobs import FAILURES, status_text
            err_term = err_term or job.state in FAILURES
        if self._scheduled and self._scheduled.status in ("queued", "running", "cancelled", "failed"):
            from core.orca_scheduler import get_shared_scheduler

            err_term = self._scheduled.status in ("cancelled", "failed")
            tone = T.DANGER if err_term else T.ACCENT
            dot, txt, fg, bg, bd = (
                tone,
                get_shared_scheduler().status_text(self._scheduled),
                tone,
                T.SURFACE,
                tone,
            )
        elif job and job.state in FAILURES:
            dot, txt, fg, bg, bd = (T.DANGER, status_text(job.state), T.DANGER, T.SURFACE, T.DANGER)
        elif self.remote and (self._transport_issue == "disconnected" or self._remote_paused is True):
            label = tr("已暂停读取") if self._remote_paused else tr("连接中断")
            dot, txt, fg, bg, bd = T.TEXT_3, label, T.TEXT_2, T.SURFACE_SUNKEN, T.LINE
        elif (
            self.remote
            and not err_term
            and (
                (job is None and getattr(self, "_queue_job_id", ""))
                or (job and job.state == "UNKNOWN")
                or (
                    getattr(getattr(self, "_queue_feed", None), "warning", "")
                    and (not job or job.state != "COMPLETED")
                )
            )
        ):
            dot, txt, fg, bg, bd = T.TEXT_3, tr("状态待核实"), T.TEXT_2, T.SURFACE_SUNKEN, T.LINE
        elif job and job.state in {"PENDING", "RUNNING", "SUBMITTED", "SUSPENDED", "FINISHING"}:
            label = status_text(job.state)
            if terminated or err_term:
                label += tr(" · 待核对输出")
            dot, txt, fg, bg, bd = (T.ACCENT, label, T.TEXT, T.ACCENT_SOFT, T.ACCENT_BORDER)
        elif job and not err_term and not terminated:
            label = tr("调度已结束 · 待核对输出") if job.state=="COMPLETED" and snap else status_text(job.state)
            dot, txt, fg, bg, bd = (T.ACCENT, label, T.TEXT, T.ACCENT_SOFT, T.ACCENT_BORDER)
        elif running:
            dot, txt, fg, bg, bd = (T.TEXT, tr("运行中") + elapsed_tag, T.TEXT_2, T.SURFACE_SUNKEN, T.LINE)
        elif err_term:
            dot, txt, fg, bg, bd = (T.DANGER, tr("错误终止"), T.DANGER_TEXT, T.DANGER_SOFT, T.DANGER_BORDER)
        elif terminated and not snap.get("properties_complete",True):
            dot, txt, fg, bg, bd = (T.WARNING, tr("输出不完整"), T.WARNING_TEXT, T.WARNING_SOFT, T.WARNING_BORDER)
        elif terminated and not self._result_ready(snap):
            dot, txt, fg, bg, bd = (T.ACCENT, tr("待核对输出"), T.TEXT, T.ACCENT_SOFT, T.ACCENT_BORDER)
        elif terminated:
            done_ok = True
            done_lbl = tr("✓ 已完成") + elapsed_tag
            dot, txt, fg, bg, bd = (T.SUCCESS, done_lbl, T.SUCCESS_HOVER, T.SUCCESS_SOFT, T.SUCCESS_BORDER)
        elif self._proc is not None and not running:
            dot, txt, fg, bg, bd = (T.WARNING,tr("输出不完整"),T.WARNING_TEXT,T.WARNING_SOFT,T.WARNING_BORDER)
        elif converged and snap.get("task")=="opt" and not snap.get("active_property"):
            dot, txt, fg, bg, bd = (T.ACCENT,tr("优化已收敛 · 监控中"),T.TEXT,T.ACCENT_SOFT,T.ACCENT_BORDER)
        elif self.is_inp and not os.path.isfile(self.output_path):
            dot, txt, fg, bg, bd = (T.TEXT_3, tr("待启动"), T.TEXT_2, T.SURFACE_SUNKEN, T.LINE)
        elif res.get("orca_alive"):
            dot, txt, fg, bg, bd = (T.TEXT, tr("外部运行中"), T.TEXT_2, T.SURFACE_SUNKEN, T.LINE)
        else:
            dot, txt, fg, bg, bd = (T.TEXT, tr("监控中"), T.TEXT_2, T.SURFACE_SUNKEN, T.LINE)

        if hasattr(self, "_hdr_frame"):
            if done_ok:
                self._hdr_frame.setStyleSheet(
                    "QFrame#jmHeader {"
                    " background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
                    " stop:0 rgb(238, 253, 245), stop:0.42 rgb(247, 254, 250), stop:1 rgb(255, 255, 255));"
                    " border-bottom: 1.5px solid rgb(110, 231, 183); }"
                )
            elif err_term and not running:
                self._hdr_frame.setStyleSheet(
                    "QFrame#jmHeader {"
                    " background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
                    " stop:0 rgb(254, 242, 242), stop:0.40 rgb(255, 250, 250), stop:1 rgb(255, 255, 255));"
                    " border-bottom: 1.5px solid rgb(252, 165, 165); }"
                )
            else:
                self._hdr_frame.setStyleSheet("")

        dot_sz = 8 if done_ok else 7
        self._status_dot.setFixedSize(dot_sz, dot_sz)
        self._status_dot.setStyleSheet(
            f"background: {dot}; border: none; border-radius: {dot_sz // 2}px;"
        )
        self._lbl_status_pill.setFixedHeight(24 if done_ok else 22)
        self._lbl_status_pill.setText(txt)
        self._lbl_status_pill.setToolTip(txt)
        pill_pad = "0px 12px" if done_ok else "0px 9px"
        pill_bd_w = "1.2px" if done_ok else "1px"
        self._lbl_status_pill.setStyleSheet(
            f"color: {fg}; background: {bg}; border: {pill_bd_w} solid {bd};"
            f" border-radius: 12px; padding: {pill_pad}; font-weight: 700;"
        )

        meta = snap.get("job_meta") or {}
        parts: list[str] = []
        if snap.get("version"):
            parts.append(f"ORCA {snap['version']}")
        if snap.get("route"):
            r = snap["route"]
            parts.append(r if len(r) <= 32 else r[:29] + "…")
        if meta.get("nprocs"):
            parts.append(tr("{n} 核", n=meta['nprocs']))
        if meta.get("maxcore_mb"):
            parts.append(tr("MaxCore {mb:.0f} MB/进程", mb=meta['maxcore_mb']))
        if res.get("orca_alive"):
            o_mb = float(res.get("orca_private_mb") or 0.0)
            dr = float(res.get("orca_disk_read_mb_s") or 0.0)
            dw = float(res.get("orca_disk_write_mb_s") or 0.0)
            dr_tot = float(res.get("orca_disk_read_total_mb") or 0.0)
            dw_tot = float(res.get("orca_disk_write_total_mb") or 0.0)
            parts.append(tr("内存 {m}").format(m=_fmt_mb(o_mb)))
            parts.append(
                tr("ORCA 磁盘 读{r:.1f}/写{w:.1f} MiB/s · 累计 {rt}/{wt}").format(
                    r=dr, w=dw, rt=_fmt_mb(dr_tot), wt=_fmt_mb(dw_tot),
                )
            )
        self._footer_meta = " · ".join(parts)
        self._lbl_meta.setToolTip(self._footer_meta)
        self._set_footer_text(self._footer_raw_text)
        self._relayout_header()

    def _update_opt(self, snap: dict) -> None:
        cycles = snap.get("opt_cycles") or []
        energies, ids = [], []
        self.energy_plot.final_steps.clear()
        if cycles:
            for c in cycles:
                if c.get("energy") is not None:
                    ids.append(int(c["cycle"]))
                    energies.append(c["energy"])
            last = max(int(c["cycle"]) for c in cycles)
            for point in snap.get("opt_points", ()):
                if point["phase"]=="final":
                    last += 1
                    ids.append(last)
                    energies.append(point["energy"])
                    self.energy_plot.final_steps.add(last)
        else:
            energies = snap.get("energies") or []
        unit = self._opt_unit.currentData()
        mode = self._opt_ref.currentData()
        ratios = self._opt_raw.currentData()=="ratio"
        self.energy_plot.configure(unit,mode,self._opt_log)
        self.energy_plot.update_energies(energies, cycles=ids)
        self._card_energy.set_unit(f"{self.energy_plot.ordinate()} · {SYMBOL[unit]}")
        self._card_energy.lbl_title.setText(tr("能量"))
        signed = bool(energies and self._opt_log and self.energy_plot._y_mode=="linear")
        cartesian = bool(cycles and all(c.get("coord_system")=="cartesian" for c in cycles))
        for key, plt in self._opt_plots.items():
            plt.configure(unit,self._opt_log,ratios,cartesian)
            plt.update_cycles(cycles)
            signed |= bool(plt._display and self._opt_log and plt._y_mode=="linear")
            ordinate = "|v|/tol" if ratios else plt._unit
            self._opt_cards[key].set_unit(ordinate if not self._opt_log or not plt._display or plt._y_mode=="log_sci" else f"{ordinate} · Linear")
        hint = tr("负值用线性轴") if signed else ""
        self._opt_warning.setText(hint)
        self._opt_warning.setToolTip(hint)
        if self._selected_opt_step is not None:
            self.energy_plot.set_selected_x(float(self._selected_opt_step))
            for plt in self._opt_plots.values():
                plt.set_selected_x(float(self._selected_opt_step))
        self._update_step_chip()
        self._relayout_header()
        self._refresh_opt_readouts(snap)

    def _update_irc(self, snap: dict) -> None:
        irc = snap.get("irc_data") or {}
        path = irc.get("path") or []
        labels = irc.get("coord_labels") or []
        plot = self._irc_energy_plot
        unit = plot.unit_text
        self._card_irc_e.set_unit(f"E−Eₘᵢₙ · {unit}")
        self._card_irc_tbl.set_unit("")
        self._irc_table.setColumnCount(6+len(labels))
        self._irc_table.setHorizontalHeaderLabels([
            tr("编号"),tr("方向"),tr("步数"),f"ΔE ({unit})", "E (Eh)", "Max G (Eh/Bohr)",
            *[f"{name} {coordinate_unit(name)}".strip() for name in labels]])
        valid_e = [float(p["energy"]) for p in path if p.get("energy") is not None]
        ref_e = min(valid_e) if valid_e else 0.0

        pts: list[dict] = []
        g_xs: list[float] = []
        g_sids: list[int] = []
        g_max: list[float | None] = []
        g_rms: list[float | None] = []

        for idx_i, pt in enumerate(path, 1):
            sid = int(pt.get("idx", idx_i))
            e_val = pt.get("energy")
            if e_val is None:
                continue
            is_ts = bool(pt.get("is_ts"))
            lbl = str(pt.get("label") or f"#{sid}")
            coord = _coord_values(labels,pt)
            pts.append({
                "x": float(sid),
                "step": sid,
                "raw_eh": float(e_val),
                "label": lbl, "detail": coord,
                "short_lbl": lbl,
                "is_ts": is_ts,
                "highlight": is_ts,
                "vline": "TS" if is_ts else None,
                "vline_color": COL_ROSE if is_ts else None,
                "marker_color": COL_ROSE if is_ts else (COL_BLUE if pt.get("direction") == "Forward" else COL_SLATE),
            })
            mg = pt.get("max_grad")
            rg = pt.get("rms_grad")
            if mg is not None or rg is not None:
                g_xs.append(float(sid))
                g_sids.append(sid)
                g_max.append(mg)
                g_rms.append(rg)

        self._irc_energy_plot.set_profile(pts, series_name="IRC", val_label="E", ref_mode="min", x_integer=True)
        tol_mg = irc.get("tol_max_g")
        tol_rg = irc.get("tol_rms_g")
        specs = []
        if any(v is not None for v in g_max):
            specs.append({"name": tr("最大梯度"), "short_name": "MaxG", "xs": g_xs, "step_ids": g_sids, "raw_vals": g_max, "tol": tol_mg, "color": COL_GRAPHITE, "dashed": False})
        if any(v is not None for v in g_rms):
            specs.append({"name": tr("均方根梯度"), "short_name": "RMSG", "xs": g_xs, "step_ids": g_sids, "raw_vals": g_rms, "tol": tol_rg, "color": COL_BLUE, "dashed": True})
        hlines = []
        if tol_mg:
            hlines.append((tol_mg, COL_ROSE, f"Max Tol {tol_mg:.1e}"))
        if tol_rg:
            hlines.append((tol_rg, COL_BLUE, f"RMS Tol {tol_rg:.1e}"))
        self._irc_grad_plot.quantity_unit = "Eh/Bohr"
        self._irc_grad_plot.set_metrics(specs, hlines=hlines, show_legend=len(specs) > 1)

        if self._selected_irc_step is not None:
            self._irc_energy_plot.set_selected_x(float(self._selected_irc_step))
            self._irc_grad_plot.set_selected_x(float(self._selected_irc_step))

        self._irc_table.setUpdatesEnabled(False)
        try:
            self._irc_table.setRowCount(len(pts))
            mono = _ui_font(8.3, mono=True)
            dir_map = {"Forward": tr("正向"), "Backward": tr("反向"), "TS": tr("过渡态")}
            raw_by_sid = {int(p.get("idx", i)): p for i, p in enumerate(path, 1)}
            for r_i, pt in enumerate(pts):
                sid = int(pt["step"])
                raw = raw_by_sid.get(sid, {})
                d_str = dir_map.get(str(raw.get("direction") or ""), str(raw.get("direction") or "—"))
                de_rel = difference(float(pt["raw_eh"]), ref_e, plot._unit)
                vals = [
                    pt["label"],
                    d_str,
                    str(raw.get("step", sid)),
                    fmt(de_rel,6 if plot._unit=="eh" else 4,signed=True),
                    f"{float(pt['raw_eh']):.6f}",
                    _fmt_val(raw.get("max_grad")),
                    *[fmt(val,4) for val in raw.get("coords",())[:len(labels)]],
                ]
                for c_i, text in enumerate(vals):
                    prior=self._irc_table.item(r_i,c_i)
                    if (prior is not None and prior.text()==text and
                            (c_i!=0 or prior.data(Qt.UserRole)==sid) and
                            bool(prior.foreground().style()!=Qt.NoBrush)==bool(raw.get("is_ts"))):
                        continue
                    it = QTableWidgetItem(text)
                    if c_i == 0:
                        it.setData(Qt.ItemDataRole.UserRole, sid)
                    if c_i in (2, 3, 4, 5):
                        it.setFont(mono)
                    if raw.get("is_ts"):
                        it.setForeground(QColor(COL_ROSE))
                    self._irc_table.setItem(r_i, c_i, it)
        finally:
            self._irc_table.setUpdatesEnabled(True)
        self._refresh_irc_readouts(snap)

    def _refresh_irc_readouts(self, snap: dict) -> None:
        irc = snap.get("irc_data") or {}
        path = irc.get("path") or []
        fwd = irc.get("forward") or []
        bwd = irc.get("backward") or []
        if not path:
            self._card_irc_e.set_readout("—", sub=tr("暂无路径点数据"))
            self._card_irc_g.set_readout("—")
            self._card_irc_tbl.set_readout("—")
            return

        sel = self._selected_irc_step
        plot = self._irc_energy_plot
        conv = bool(irc.get("converged"))
        if sel is not None:
            got = plot.value_at_step(sel)
            if got is not None:
                pt, yv = got
                self._card_irc_e.set_readout(f"{pt['label']}  {pt['raw_eh']:.7f} Eh",
                                             "blue",sub="ΔE "+plot.rel_text(yv))
            else:
                self._card_irc_e.set_readout("—")
        else:
            ts_e = irc.get("ts_energy")
            es = [float(p["energy"]) for p in path if p.get("energy") is not None]
            if ts_e is not None and es:
                barriers = []
                for label, branch in ((tr("正向"),fwd), (tr("反向"),bwd)):
                    if branch and branch[-1].get("energy") is not None:
                        de = difference(ts_e,branch[-1]["energy"],plot._unit)
                        barriers.append(f"{label} {plot.rel_text(de)}")
                sub = " · ".join(barriers) if barriers else (
                    tr("能量跨度")+" "+plot.rel_text(difference(max(es),min(es),plot._unit)))
                if barriers and not conv:
                    sub = tr("暂估")+" · "+sub
                self._card_irc_e.set_readout(f"TS {ts_e:.7f} Eh","blue",sub=sub)
            elif es:
                span = difference(max(es), min(es), plot._unit)
                self._card_irc_e.set_readout(f"{es[-1]:.7f} Eh","blue",sub=tr("能量跨度")+" "+plot.rel_text(span))
        last_g = next((p for p in reversed(path) if p.get("max_grad") is not None
                       and (sel is None or p.get("idx")==sel)),None)
        if last_g:
            tol = irc.get("tol_max_g")
            ok = conv or (tol is not None and last_g["max_grad"] <= tol)
            badge = tr("双向完成") if conv else ("YES" if ok else "NO")
            sub = tr("阈值 {tol:.1e}").format(tol=tol) if tol else ""
            self._card_irc_g.set_readout(_fmt_val(last_g["max_grad"]), "ok" if ok else "warn", badge=badge, sub=sub)
        else:
            self._card_irc_g.set_readout("—")

        self._card_irc_tbl.set_readout(
            tr("共 {n} 点").format(n=len(path)),
            "neutral",
            sub=tr("向前 {n} · 向后 {m}").format(n=len(fwd), m=len(bwd)),
        )

    def _update_scan(self, snap: dict) -> None:
        sd = snap.get("scan_data") or {}
        steps = sd.get("steps") or []
        mode = sd.get("mode") or "relaxed"
        coord_lbl = sd.get("coord_label") or tr("坐标值")

        # Signed scan coordinates remain in the tooltip and table. Plot by step
        # when a dihedral would otherwise fall outside the nonnegative axis.
        use_int = any(s.get("coord_val") is None or s["coord_val"] < 0 for s in steps)
        plot = self._scan_pes_plot
        unit, cu = plot.unit_text, coordinate_unit(coord_lbl)
        axis = tr("扫描步") if use_int else f"{coord_lbl} {cu}".strip()
        self._card_scan_pes.set_unit(f"E−Eₘᵢₙ · {unit} · x {axis}")
        self._scan_table.setHorizontalHeaderLabels([
            tr("扫描步"), f"{coord_lbl} {cu}".strip(), "E (Eh)", f"ΔE ({unit})", tr("优化步 / 状态")])
        valid_e = [float(s["energy"]) for s in steps if s.get("energy") is not None]
        ref_e = min(valid_e) if valid_e else 0.0
        pts: list[dict] = []
        for idx_i, s in enumerate(steps, 1):
            e_val = s.get("energy")
            if e_val is None:
                continue
            step_no = int(s.get("step", idx_i))
            cv = s.get("coord_val")
            xv = float(step_no) if use_int or cv is None else float(cv)
            cv_txt = f"{cv:.5g} {cu}".strip() if isinstance(cv, (int, float)) else f"#{step_no}"
            conv = bool(s.get("converged", True))
            pts.append({
                "x": xv,
                "step": step_no,
                "raw_eh": float(e_val),
                "label": f"#{step_no} · {coord_lbl} {cv_txt}",
                "short_lbl": cv_txt,
                "marker_color": COL_EMERALD if conv else COL_AMBER,
            })
        self._scan_pes_plot.set_profile(pts, series_name="Scan PES", val_label="E", ref_mode="min", x_integer=use_int)
        if self._selected_scan_step is not None:
            self._scan_pes_plot.set_selected_x(float(self._selected_scan_step))
            self._scan_rigid_plot.set_selected_x(float(self._selected_scan_step))

        self._refresh_scan_sub_panel(snap)

        self._scan_table.setUpdatesEnabled(False)
        try:
            self._scan_table.setRowCount(len(steps))
            mono = _ui_font(8.3, mono=True)
            for r_i, s in enumerate(steps):
                step_no = int(s.get("step", r_i + 1))
                cv = s.get("coord_val")
                e_val = s.get("energy")
                de_txt = fmt(difference(e_val,ref_e,plot._unit),6 if plot._unit=="eh" else 4,signed=True)
                if mode == "rigid":
                    st_txt = f"{int(s.get('scf_iters') or 0)} SCF · " + (tr("已收敛") if s.get("converged", True) else tr("进行中"))
                else:
                    st_txt = f"{int(s.get('opt_cycles') or 0)} opt · " + (tr("已收敛") if s.get("converged", False) else tr("进行中"))
                vals = [
                    f"#{step_no}",
                    f"{cv:.4f}" if isinstance(cv, (int, float)) else "—",
                    f"{float(e_val):.6f}" if e_val is not None else "—",
                    de_txt,
                    st_txt,
                ]
                for c_i, text in enumerate(vals):
                    prior=self._scan_table.item(r_i,c_i)
                    if (prior is not None and prior.text()==text and
                            (c_i!=0 or prior.data(Qt.UserRole)==step_no) and
                            bool(prior.foreground().style()!=Qt.NoBrush)==bool(False)):
                        continue
                    it = QTableWidgetItem(text)
                    if c_i == 0:
                        it.setData(Qt.ItemDataRole.UserRole, step_no)
                    if c_i in (1, 2, 3):
                        it.setFont(mono)
                    self._scan_table.setItem(r_i, c_i, it)
        finally:
            self._scan_table.setUpdatesEnabled(True)
        self._refresh_scan_readouts(snap)

    def _refresh_scan_sub_panel(self, snap: dict) -> None:
        sd = snap.get("scan_data") or {}
        steps = sd.get("steps") or []
        mode = sd.get("mode") or "relaxed"
        if mode == "rigid":
            self._scan_sub_stack.setCurrentIndex(1)
            self._card_scan_sub.lbl_title.setText(tr("各扫描步 SCF 迭代次数"))
            self._card_scan_sub.set_unit("iters")
            r_pts = [
                {
                    "x": float(int(s.get("step", i))),
                    "step": int(s.get("step", i)),
                    "y": float(s.get("scf_iters") or 0),
                    "label": f"Step {s.get('step', i)}",
                    "short_lbl": f"#{s.get('step', i)}",
                    "marker_color": COL_EMERALD if s.get("converged", True) else COL_AMBER,
                }
                for i, s in enumerate(steps, 1)
            ]
            self._scan_rigid_plot.set_profile(r_pts, series_name="SCF Iters", val_label="SCF", x_integer=True)
            return

        self._scan_sub_stack.setCurrentIndex(0)
        self._card_scan_sub.lbl_title.setText(tr("步内几何优化收敛"))
        self._card_scan_sub.set_unit("a.u.")
        by_step = sd.get("opt_cycles_by_step") or {}
        if not by_step:
            self._scan_opt_plot.set_metrics([])
            return
        target = self._selected_scan_step if self._selected_scan_step is not None else max(by_step.keys())
        cycs = by_step.get(target) or []
        self._scan_opt_plot.quantity_unit = ("Eh/Bohr" if cycs and
            all(c.get("coord_system")=="cartesian" for c in cycs) else "a.u.")
        self._card_scan_sub.set_unit(self._scan_opt_plot.quantity_unit)
        xs = [float(i) for i in range(1, len(cycs) + 1)]
        sids = list(range(1, len(cycs) + 1))
        mg_vals = [(c.get("criteria") or {}).get("max_grad", {}).get("value") for c in cycs]
        rg_vals = [(c.get("criteria") or {}).get("rms_grad", {}).get("value") for c in cycs]
        mg_tol = next(((c.get("criteria") or {}).get("max_grad", {}).get("tol") for c in cycs if (c.get("criteria") or {}).get("max_grad")), None)
        rg_tol = next(((c.get("criteria") or {}).get("rms_grad", {}).get("tol") for c in cycs if (c.get("criteria") or {}).get("rms_grad")), None)
        specs = []
        if any(v is not None for v in mg_vals):
            specs.append({"name": tr("最大梯度"), "short_name": "MaxG", "xs": xs, "step_ids": sids, "raw_vals": mg_vals, "tol": mg_tol, "color": COL_GRAPHITE, "dashed": False})
        if any(v is not None for v in rg_vals):
            specs.append({"name": tr("均方根梯度"), "short_name": "RMSG", "xs": xs, "step_ids": sids, "raw_vals": rg_vals, "tol": rg_tol, "color": COL_BLUE, "dashed": True})
        hlines = []
        if mg_tol:
            hlines.append((mg_tol, COL_ROSE, f"Max Tol {mg_tol:.1e}"))
        if rg_tol:
            hlines.append((rg_tol, COL_BLUE, f"RMS Tol {rg_tol:.1e}"))
        self._scan_opt_plot.set_metrics(specs, hlines=hlines, show_legend=len(specs) > 1)

    def _refresh_scan_readouts(self, snap: dict) -> None:
        sd = snap.get("scan_data") or {}
        steps = sd.get("steps") or []
        mode = sd.get("mode") or "relaxed"
        total = sd.get("total_steps") or len(steps)
        if not steps:
            self._card_scan_pes.set_readout("—")
            self._card_scan_sub.set_readout("—")
            self._card_scan_tbl.set_readout("—")
            return
        plot = self._scan_pes_plot
        es = [float(s["energy"]) for s in steps if s.get("energy") is not None]
        if self._selected_scan_step is not None:
            got = self._scan_pes_plot.value_at_step(self._selected_scan_step)
            if got is not None:
                pt, yv = got
                self._card_scan_pes.set_readout(f"#{self._selected_scan_step}  {float(pt['raw_eh']):.6f} Eh", "blue", sub="ΔE "+plot.rel_text(yv))
            else:
                self._card_scan_pes.set_readout("—")
        elif es:
            span = difference(max(es),min(es),plot._unit)
            self._card_scan_pes.set_readout(f"{es[-1]:.6f} Eh", "blue", sub=tr("能量跨度")+" "+plot.rel_text(span))

        if mode == "rigid":
            iters = [int(s.get("scf_iters") or 0) for s in steps]
            active_iters = next((int(r.get("scf_iters") or 0) for r in steps
                                 if r["step"] == self._selected_scan_step),iters[-1])
            self._card_scan_sub.set_readout(f"{active_iters} SCF", "blue", sub=tr("最高 {m} 轮").format(m=max(iters)) if iters else "")
        else:
            by_step = sd.get("opt_cycles_by_step") or {}
            if by_step:
                target = self._selected_scan_step if self._selected_scan_step is not None else max(by_step.keys())
                cycs = by_step.get(target) or []
                last_c = cycs[-1] if cycs else {}
                mg = (last_c.get("criteria") or {}).get("max_grad") or {}
                ok = bool(mg.get("converged"))
                self._card_scan_sub.set_readout(
                    _fmt_val(mg.get("value")),
                    "ok" if ok else "warn",
                    badge=("YES" if ok else "NO") if mg else "",
                    sub=tr("第 {s} 步 · {n} 轮优化").format(s=target, n=len(cycs)),
                )
            else:
                self._card_scan_sub.set_readout("—")

        done_cnt = sum(1 for s in steps if s.get("energy") is not None)
        self._card_scan_tbl.set_readout(
            tr("共 {d}/{t} 步").format(d=done_cnt, t=total),
            "ok" if sd.get("done") else "blue",
            badge=tr("已完成") if sd.get("done") else tr("进行中"),
        )

    def _update_neb(self, snap: dict) -> None:
        nb = snap.get("neb_data") or {}
        images = nb.get("images") or []
        iters = nb.get("iters") or []
        valid_e = [float(im["energy"]) for im in images if im.get("energy") is not None]
        ref_e = valid_e[0] if valid_e else 0.0

        use_int = any(im.get("dist") is None for im in images)
        plot = self._neb_mep_plot
        unit = plot.unit_text
        self._card_neb_mep.set_unit(f"E−E₀ · {unit} · x " + (tr("像点") if use_int else "Å"))
        self._neb_table.setHorizontalHeaderLabels(
            [tr("像点"),tr("距离 (Å)"), f"ΔE ({unit})","E (Eh)","Max|Fp| (Eh/Bohr)"])
        pts: list[dict] = []
        for idx_i, im in enumerate(images):
            e_val = im.get("energy")
            if e_val is None:
                continue
            im_no = int(im.get("image", idx_i))
            dist = im.get("dist")
            xv = float(im_no) if (use_int or dist is None) else float(dist)
            is_ts = bool(im.get("is_ts") or im.get("is_ci"))
            lbl = str(im.get("label") or f"Img {im_no}")
            pts.append({
                "x": xv,
                "step": im_no,
                "raw_eh": float(e_val),
                "label": lbl, "detail": f"{dist:.5g} Å" if dist is not None else "",
                "short_lbl": lbl,
                "is_ts": is_ts,
                "highlight": is_ts,
                "vline": lbl if is_ts else None,
                "vline_color": COL_ROSE if is_ts else None,
                "marker_color": COL_ROSE if is_ts else (COL_BLUE if idx_i in (0, len(images) - 1) else T.ACCENT),
            })
        self._neb_mep_plot.set_profile(pts, series_name="NEB MEP", val_label="E", ref_mode="first", x_integer=use_int)
        if self._selected_neb_img is not None:
            self._neb_mep_plot.set_selected_x(float(self._selected_neb_img))

        xs = [float(it.get("idx", i)) for i, it in enumerate(iters, 1)]
        sids = [int(it.get("idx", i)) for i, it in enumerate(iters, 1)]
        tol_fp = nb.get("tol_max_fp")
        tol_fci = nb.get("tol_max_fci")
        max_fp = [it.get("max_fp") for it in iters]
        max_fci = [it.get("max_fci") for it in iters]
        specs = []
        if any(v is not None for v in max_fp):
            specs.append({"name": "Max|Fp|", "short_name": "Max|Fp|", "xs": xs, "step_ids": sids, "raw_vals": max_fp, "tol": tol_fp, "color": COL_GRAPHITE, "dashed": False})
        if any(v is not None for v in max_fci):
            specs.append({"name": "Max|FCI|", "short_name": "Max|FCI|", "xs": xs, "step_ids": sids, "raw_vals": max_fci, "tol": tol_fci, "color": COL_ROSE, "dashed": True})
        hlines = []
        if tol_fp:
            hlines.append((tol_fp, COL_BLUE, f"Tol Fp {tol_fp:.1e}"))
        if tol_fci:
            hlines.append((tol_fci, COL_ROSE, f"Tol FCI {tol_fci:.1e}"))
        self._neb_force_plot.quantity_unit = "Eh/Bohr"
        self._neb_force_plot.set_metrics(specs, hlines=hlines, show_legend=len(specs) > 1)

        self._neb_table.setUpdatesEnabled(False)
        try:
            self._neb_table.setRowCount(len(images))
            mono = _ui_font(8.3, mono=True)
            for r_i, im in enumerate(images):
                im_no = int(im.get("image", r_i))
                lbl = str(im.get("label") or str(im_no))
                if im.get("is_ts"):
                    lbl = f"{lbl} (TS)"
                elif im.get("is_ci"):
                    lbl = f"{lbl} (CI)"
                dist = im.get("dist")
                e_val = im.get("energy")
                de_rel = difference(e_val,ref_e,plot._unit)
                vals = [
                    lbl,
                    f"{dist:.3f}" if isinstance(dist, (int, float)) else "—",
                    fmt(de_rel,6 if plot._unit=="eh" else 4,signed=True),
                    f"{float(e_val):.6f}" if e_val is not None else "—",
                    _fmt_val(im.get("max_fp")),
                ]
                for c_i, text in enumerate(vals):
                    prior=self._neb_table.item(r_i,c_i)
                    if (prior is not None and prior.text()==text and
                            (c_i!=0 or prior.data(Qt.UserRole)==im_no) and
                            bool(prior.foreground().style()!=Qt.NoBrush)==bool(im.get("is_ts") or im.get("is_ci"))):
                        continue
                    it = QTableWidgetItem(text)
                    if c_i == 0:
                        it.setData(Qt.ItemDataRole.UserRole, im_no)
                    if c_i in (1, 2, 3, 4):
                        it.setFont(mono)
                    if im.get("is_ts") or im.get("is_ci"):
                        it.setForeground(QColor(COL_ROSE))
                    self._neb_table.setItem(r_i, c_i, it)
        finally:
            self._neb_table.setUpdatesEnabled(True)
        self._refresh_neb_readouts(snap)

    def _refresh_neb_readouts(self, snap: dict) -> None:
        nb = snap.get("neb_data") or {}
        images = nb.get("images") or []
        iters = nb.get("iters") or []
        es = [float(im["energy"]) for im in images if im.get("energy") is not None]
        plot = self._neb_mep_plot
        if len(es) >= 2:
            e_max = max(es)
            fwd_b = difference(e_max,es[0],plot._unit)
            rev_b = difference(e_max,es[-1],plot._unit)
            hei_idx = max((i for i,im in enumerate(images) if im.get("energy") is not None),
                          key=lambda i:images[i]["energy"])
            chosen = plot.value_at_step(self._selected_neb_img) if self._selected_neb_img is not None else None
            if chosen:
                point,value = chosen
                self._card_neb_mep.set_readout(f"{point['label']} · {point['raw_eh']:.7f} Eh","blue",
                                               sub="ΔE "+plot.rel_text(value))
            else:
                label = tr("能垒") if nb.get("converged") else tr("暂估能垒")
                sub = f"{tr('正向')} {plot.rel_text(fwd_b)} · {tr('反向')} {plot.rel_text(rev_b)}"
                self._card_neb_mep.set_readout(label,"blue",sub=sub)
            self._card_neb_tbl.set_readout(
                f"{len(images)} images",
                "neutral",
                sub=tr("最高像点 Image {idx}").format(idx=images[hei_idx].get("label") or hei_idx),
            )
        else:
            self._card_neb_mep.set_readout("—")
            self._card_neb_tbl.set_readout("—")

        if iters:
            last = iters[-1]
            v = last.get("max_fci") if last.get("max_fci") is not None else last.get("max_fp")
            ok = bool(nb.get("converged"))
            stage = last.get("stage")
            st_badge = (
                f"Stage {stage}" if isinstance(stage, int) and stage > 0
                else (str(stage) if isinstance(stage, str) and stage else "NEB")
            )
            self._card_neb_f.set_readout(
                _fmt_val(v),
                "ok" if ok else "blue",
                badge=tr("已收敛") if ok else st_badge,
                sub=tr("迭代 {n}").format(n=len(iters)),
            )
        else:
            self._card_neb_f.set_readout("—")

    def _update_freq(self, snap: dict, *, status_only=False) -> None:
        fq = snap.get("freq") or {}
        rows = fq.get("iterations") or []
        phase = fq.get("phase")
        current = fq.get("numfreq_current")
        numerical = current is not None or phase == "numerical"
        stage = {
            "geometry": tr("准备几何扰动"), "response": tr("求解响应方程"),
            "solved": tr("响应方程求解完成"), "numerical": tr("数值梯度计算"),
            "hessian": tr("组装 Hessian 矩阵"), "diagonalize": tr("求解简正模式"),
            "output": tr("写入频率"), "written": tr("频率已输出"),
        }.get(phase, tr("等待频率计算"))
        from core.cluster_jobs import FAILURES

        job = getattr(self, "_scheduler_job", None)
        failed = bool(
            snap.get("error_terminated")
            or job
            and job.state in FAILURES
            or self._scheduled
            and self._scheduled.status in ("cancelled", "failed")
            or self._proc
            and self._proc.poll() not in (None, 0)
        )
        ready = self._result_ready(snap)
        if failed:
            stage = tr("计算异常结束")
        elif self.remote and (self._remote_paused or self._transport_issue):
            stage = tr("已暂停读取") if self._remote_paused else tr("连接中断")
        elif ready and (phase=="written" or fq.get("found")):
            stage = tr("已完成")
        elif snap.get("terminated") and not ready:
            stage = tr("待核对输出")
        last = rows[-1] if rows else {}
        total = last.get("total") if rows else fq.get("numfreq_total")
        count = last.get("done") if rows else current
        summary = ""
        if count is not None:
            title = tr("当前位移") if numerical else tr("已收敛方程")
            summary = f"{title}  {count}" + (f" / {total}" if total else "")
        # 'Calculating gradient ... n (of N)' announces a start, not completion.
        completed = (max(0, count - 1) if numerical and count is not None and
                     phase == "numerical" else count)
        if not total or completed is None:
            self._freq_progress.hide()
        else:
            self._freq_progress.show()
            self._freq_progress.setRange(0, total)
            self._freq_progress.setValue(min(total, completed))
        tone = "err" if failed else "ok" if ready else "blue"
        self._freq_status.set_readout(stage, tone, sub=summary)
        if status_only:
            return
        self._freq_charts.setVisible(bool(rows))
        show_grid = bool(numerical and total and current is not None)
        self._displacement_card.setVisible(show_grid)
        self._freq_idle.setVisible(not rows and not show_grid)
        if show_grid:
            self._displacements.set_progress(current, total, phase != "numerical")
            self._displacement_card.set_readout(tr("已完成 {n} 个位移", n=completed),
                                                sub=tr("方格编号为起始位移序号"))
        if not rows:
            self._freq_idle.setText(summary or stage)
            if self._cp_error._series:
                self._cp_error.set_metrics([])
                self._cp_time.set_profile([])
                self._cp_done.set_profile([])
            return
        xs = [r["iteration"] for r in rows]
        self._cp_done._y_fixed = (0.0, total * 1.05)
        self._cp_time._y_fixed = (0.0, max(0.1, max(r["seconds"] for r in rows) * 1.1))
        self._cp_error.set_metrics([dict(name="‖err‖ max", xs=xs,
                                         raw_vals=[r["error"] for r in rows], color=COL_GRAPHITE)])
        self._cp_error_card.set_readout(f'{last["error"]:.4e}', sub=tr("迭代 {i}", i=xs[-1]))
        self._cp_done_card.set_readout(f"{count} / {total}", "ok" if count == total else "blue",
                                      sub=f"{100 * count / total:.1f}%")
        elapsed = fq.get("response_seconds")
        if elapsed is None:
            elapsed = sum(r["seconds"] for r in rows)
        self._cp_time_card.set_readout(f'{last["seconds"]:.1f} s', sub=tr("累计 {t:.1f} s", t=elapsed))
        for plot, key in ((self._cp_done, "done"), (self._cp_time, "seconds")):
            points = [dict(x=r["iteration"], step=r["iteration"], y=r[key],
                           hover=(f'#{r["iteration"]} · {r["done"]}/{r["total"]} · '
                                  f'‖err‖ max {r["error"]:.4e} · {r["seconds"]:.1f} s')) for r in rows]
            plot.set_profile(points, val_label=key)

    def _td_change_table(self, index):
        if index < 0:
            return
        self._td_user_table = index
        self._td_selected = None
        self._update_tddft(self._last_snap or {})

    def _td_select(self, index):
        if not 0 <= index < self._tddft_table.rowCount():
            return
        self._td_selected = index
        self._tddft_table.selectRow(index)
        self._tddft_uv_plot.set_selected_x(index)
        item = self._tddft_table.item(index,0)
        if item:
            self._set_footer_text(item.toolTip())

    def _update_tddft(self, snap: dict) -> None:
        tables = snap.get("absorption_tables") or []
        job = snap.get("job",1)
        if self._td_key and self._td_key[0] != job:
            self._td_user_table = None
        selected = self._td_user_table
        if selected is None or selected >= len(tables):
            selected = len(tables)-1
        key = (job,selected)
        if self._td_key != key:
            self._td_selected = None
            self._td_key = key
            self._tddft_table.clearSelection()
            self._tddft_uv_plot.set_selected_x(None)
        self._td_tables.blockSignals(True)
        try:
            if self._td_tables.count() != len(tables):
                self._td_tables.clear()
                for label in tables:
                    self._td_tables.addItem(tr("吸收表")+" "+str(label["table"]))
            self._td_tables.setCurrentIndex(selected)
            self._td_tables.setVisible(len(tables)>1)
        finally:
            self._td_tables.blockSignals(False)
        states = tables[selected]["rows"] if tables else (snap.get("tddft") or [])
        use_ev = self._tddft_unit == "ev"
        sticks, conflicts = [], 0
        self._tddft_table.setUpdatesEnabled(False)
        try:
            self._tddft_table.setRowCount(len(states))
            for index, state in enumerate(states):
                ev,wl,fosc = (state.get(k) for k in ("energy_ev","wavelength_nm","fosc"))
                name = f"S{state['state']}"
                if state.get("final_spin"):
                    name = (f"{state['initial']}-{state['initial_spin']} → "
                            f"{state['state']}-{state['final_spin']}")
                desc = f"{name} · {fmt(ev,6)} eV · {fmt(wl,2)} nm · f = {fmt(fosc,8)}"
                if state.get("inconsistent"):
                    conflicts += 1
                    desc += " · "+tr("能量与波长不符")
                xv = ev if use_ev else wl
                if xv is not None and fosc is not None:
                    sticks.append(dict(x=xv,y=fosc,color=COL_AMBER if state.get("inconsistent")
                                       else COL_INDIGO,hover=desc,step=index,label=name))
                for col,text in enumerate((name,fmt(ev,6),fmt(wl,2),fmt(fosc,9))):
                    cell = self._tddft_table.item(index,col)
                    if cell is None:
                        cell = QTableWidgetItem()
                        self._tddft_table.setItem(index,col,cell)
                    cell.setText(text)
                    cell.setToolTip(desc)
                    cell.setForeground(QColor(COL_AMBER if state.get("inconsistent") else T.TEXT))
        finally:
            self._tddft_table.setUpdatesEnabled(True)
        self._tddft_uv_plot.set_sticks(sticks,bar_width=.06 if use_ev else 12.)
        if self._td_selected is not None:
            self._td_select(self._td_selected)
        strongest = max(sticks,key=lambda st:st["y"],default=None)
        summary = tr("共 {n} 态",n=len(states))
        if strongest and strongest["y"]>0:
            axis = "eV" if use_ev else "nm"
            peak = tr("最强峰")+" "+fmt(strongest["x"],4 if use_ev else 1)+" "+axis
            self._card_tddft_uv.set_readout(summary,"blue",sub=peak)
            self._card_tddft_tbl.set_readout(strongest["label"],"neutral",sub=f"f = {strongest['y']:.7g}")
        else:
            self._card_tddft_uv.set_readout(summary if states else "—","blue")
            self._card_tddft_tbl.set_readout(summary if states else "—")
        if conflicts:
            self._card_tddft_tbl.set_readout(tr("能量与波长不符"),"warn",badge=str(conflicts))

    def _update_md(self, snap: dict) -> None:
        md = snap.get("md_data") or {}
        steps = md.get("steps") or []
        timed = bool(steps and all(s.get("time_fs") is not None and s["time_fs"]>=0 for s in steps))
        x_unit = "fs" if timed else tr("步号")
        for plot,card,key,label in (
            (self._md_etot_plot,self._card_md_etot,"e_tot","Etot"),
            (self._md_epot_plot,self._card_md_epot,"e_pot","Epot"),
            (self._md_ekin_plot,self._card_md_ekin,"e_kin","Ekin"),
            (self._md_temp_plot,self._card_md_temp,"temp_k","T")):
            thermal = key=="temp_k"
            pts = []
            for entry in steps:
                value = entry.get(key)
                if value is None:
                    continue
                step = entry["step"]
                t = entry["time_fs"] if timed else step
                desc = f"#{step}" + (f" · {t:.7g} fs" if timed else "")
                point = dict(x=t,step=step,label=desc)
                if thermal:
                    point.update(y=value,marker_color=COL_AMBER,hover=f"{desc} · T = {value:.4g} K")
                else:
                    point["raw_eh"] = value
                pts.append(point)
            plot.set_profile(pts,series_name=label,val_label=label,ref_mode="first",x_integer=not timed)
            units = "K" if thermal else plot.unit_text
            card.set_unit(f"{units} · x {x_unit}")
            if not thermal:
                ref = tr("相对首帧") if not steps or steps[0].get(key) is not None else tr("相对首个有效值")
                card.lbl_title.setText(f"Δ{label} · {ref}")
            if not steps or steps[-1].get(key) is None:
                unknown = bool(steps and key in steps[-1].get("raw",{}))
                card.set_readout("—",sub=tr("单位未识别") if unknown else "")
            elif thermal:
                avg = sum(p["y"] for p in pts)/len(pts)
                card.set_readout(f"{pts[-1]['y']:.2f} K","warn",sub=tr("均值 {t:.1f} K",t=avg))
            else:
                last = pts[-1]
                dy = difference(last["raw_eh"],pts[0]["raw_eh"],plot._unit)
                card.set_readout(plot.rel_text(dy),"blue",sub=f"{last['label']} · {last['raw_eh']:.7f} Eh")

    def _refresh_md_readouts(self, snap: dict) -> None:
        self._update_md(snap)

    def _refresh_opt_readouts(self, snap: dict) -> None:
        sel = self._selected_opt_step
        energy = self.energy_plot
        step = sel if sel is not None else (energy._cycles[-1] if energy._cycles else None)
        entry = energy.value_at_step(step)
        if entry is None:
            self._card_energy.set_readout("—")
        else:
            e, de = entry
            adj = ("ΔE " + fmt(de,5,signed=True) + " " + SYMBOL[energy._unit]
                   if de is not None else tr("起始构型"))
            self._card_energy.set_readout(f"{energy.label(step)}  {e:.7f} Eh","blue",sub=adj)
            self._card_energy.lbl_sub.setToolTip(tr("相邻步") + " · " + adj)
        cycles = snap.get("opt_cycles") or []
        criterion = sel if sel is not None else (cycles[-1]["cycle"] if cycles else None)
        for key, plot in self._opt_plots.items():
            card = self._opt_cards[key]
            data = plot.value_at_step(criterion)
            if data is None:
                card.set_readout("—", sub=tr("无对应判据") if sel is not None else "")
                continue
            value, tol, passed = data
            text = fmt(value,sci=True) + " " + plot._unit
            badge = "—" if passed is None else "YES" if passed else "NO"
            sub = tr("阈值") + " " + fmt(tol,sci=True)
            if sel is None and step in energy.final_steps:
                sub = f"#{criterion} · " + sub
            card.set_readout(text, "neutral" if passed is None else "ok" if passed else "warn",
                             badge=badge, sub=sub)
            card.lbl_sub.setToolTip(f"{sub} {plot._unit} · |v|/tol {fmt(ratio(value,tol),5)}")

    def _update_scf(self, snap: dict) -> None:
        blocks = snap.get("scf_blocks") or []
        if not blocks:
            for p in (self._scf_energy_plot, self._scf_de_plot, self._scf_dp_plot, self._scf_res_plot):
                p.update_scf([])
            self._scf_cyc_bar.hide()
            self._card_scf_e.set_readout("—")
            self._card_scf_de.set_readout("—")
            self._card_scf_dp.set_readout("—")
            self._card_scf_res.set_readout("—")
            return

        if self._selected_opt_step is not None and self._scf_block_idx is None:
            self._scf_block_idx = self._find_scf_block_index(blocks, self._selected_opt_step)

        if len(blocks) > 1 or self._selected_opt_step is not None:
            self._scf_cyc_bar.show()
            idx = (len(blocks) - 1) if self._scf_block_idx is None else max(0, min(self._scf_block_idx, len(blocks) - 1))
            blk = blocks[idx]
            oc = blk.get("opt_cycle")
            if self._selected_opt_step is not None and oc == self._selected_opt_step:
                self._lbl_scf_cyc.setText(f"Cycle {oc} · #{idx + 1}/{len(blocks)}")
            elif oc is not None:
                self._lbl_scf_cyc.setText(f"Cycle {oc} ({idx + 1}/{len(blocks)})")
            else:
                is_latest = self._scf_block_idx is None or idx == len(blocks) - 1
                self._lbl_scf_cyc.setText(f"#{idx + 1}/{len(blocks)}" + ("*" if is_latest else ""))
            self._btn_scf_prev.setEnabled(idx > 0)
            self._btn_scf_next.setEnabled(idx < len(blocks) - 1)
        else:
            self._scf_cyc_bar.hide()
            blk = blocks[-1]

        rows = blk.get("rows") or []
        blk_tols = blk.get("tols") or snap.get("scf_tols") or {}
        self._scf_energy_plot.update_scf(rows, tols=blk_tols)
        self._scf_de_plot.update_scf(rows, tols=blk_tols)
        self._scf_dp_plot.update_scf(rows, tols=blk_tols)
        self._scf_res_plot.update_scf(rows, tols=blk_tols)

        if rows:
            last = rows[-1]
            conv = bool(blk.get("converged"))
            algo = last.get("algo") or "SCF"
            self._card_scf_e.set_readout(
                f"{last['energy']:.6f} Eh",
                "ok" if conv else "blue",
                badge=(tr("已收敛") if conv else f"Iter {last['iter']}"),
                sub=tr("共 {n} 步 · {algo}", n=len(rows), algo=algo),
            )
            tol_e = blk_tols.get("tol_e")
            de_sub = tr("Iter {i} · 阈值 {tol:.0e}", i=last['iter'], tol=tol_e) if tol_e else f"Iter {last['iter']}"
            self._card_scf_de.set_readout(
                fmt(abs(last["delta_e"]) if last.get("delta_e") is not None else None,sci=True) + " Eh",
                "blue",
                sub=de_sub,
            )
            self._card_scf_dp.set_readout(
                f"RMS {_fmt_val(last.get('rms_dp'))}",
                "neutral",
                sub=(f"Max {_fmt_val(last.get('max_dp'))}" if last.get("max_dp") is not None else ""),
            )
            is_diis = last.get("diis_err") is not None
            res_lbl = "DIISErr" if is_diis else "MaxGrad" if last.get("max_grad") is not None else "—"
            res_val = last.get("diis_err") if is_diis else last.get("max_grad")
            res_tol = blk_tols.get("tol_diis" if is_diis else "tol_grad")
            res_sub = (tr("{name} · 阈值 {tol:.0e}", name=res_lbl, tol=res_tol)
                       if res_tol and res_val is not None else res_lbl)
            self._card_scf_res.set_readout(
                _fmt_val(res_val),
                "neutral",
                sub=res_sub,
            )

    def _update_resources(self, snap: dict, res: dict, *, update_memory: bool = True, append=True) -> None:
        if self.remote:
            self._resource_summary(snap, {})
            return
        t = time.monotonic() - self._t0
        meta = snap.get("job_meta") or {}
        h_cpu = res.get("host_cpu_pct") or 0.0
        o_cpu = res.get("orca_cpu_machine_pct") or 0.0
        h_ram = res.get("host_ram_pct") or 0.0
        o_mb = res.get("orca_private_mb") or 0.0
        scr_mb = res.get("scratch_mb") or 0.0
        disk_r = float(res.get("orca_disk_read_mb_s") or 0.0)
        disk_w = float(res.get("orca_disk_write_mb_s") or 0.0)
        disk_r_tot = float(res.get("orca_disk_read_total_mb") or 0.0)
        disk_w_tot = float(res.get("orca_disk_write_total_mb") or 0.0)

        if append:
            self._cpu_plot.append_point(t, h_cpu, o_cpu)
            self._mem_plot.append_point(t, h_ram, o_mb)
            self._scr_plot.append_point(t, disk_r, disk_w, disk_r_tot, disk_w_tot)

        self._card_cpu.set_readout(
            f"ORCA {o_cpu:.1f}%",
            "blue" if res.get("orca_alive") else "neutral",
            sub=tr("整机") + f" {h_cpu:.1f}%",
        )
        self._card_mem.set_readout(
            f"{h_ram:.0f}%",
            "blue" if res.get("orca_alive") else "neutral",
            sub=(
                f"{self._mem_plot.memory_kind} {_fmt_mb(o_mb)}"
                if res.get("orca_alive")
                else f"{res.get('host_ram_used_gb', 0.0):.1f} / {res.get('host_ram_total_gb', 0.0):.0f} GiB"
            ),
        )
        self._card_scr.set_readout(
            tr("读 {r:.2f} / 写 {w:.2f}").format(r=disk_r, w=disk_w),
            "blue" if (disk_r > 0.01 or disk_w > 0.01 or disk_r_tot > 0.01 or disk_w_tot > 0.01) else "neutral",
            sub=tr("累计 R {rt} / W {wt}").format(
                rt=_fmt_mb(disk_r_tot), wt=_fmt_mb(disk_w_tot),
            ),
        )

        if self._managed and res.get("attributed") is False:
            self._card_cpu.set_readout("—",sub=tr("整机") + f" {h_cpu:.1f}%")
            self._card_mem.set_readout(f"{h_ram:.0f}%",sub=tr("无法确认此任务的进程"))
            self._card_scr.set_readout("—",sub=tr("未关联进程"))

        if update_memory:
            self.memory_plot.update_memory(snap.get("memory") or [], maxcore_mb=snap.get("maxcore_mb"))

        procs = res.get("processes") or []
        self._proc_table.setUpdatesEnabled(False)
        try:
            self._proc_table.setRowCount(len(procs))
            mono = _ui_font(T.FONT_CAPTION, mono=True)
            for r_i, pr in enumerate(procs):
                vals = [
                    str(pr["pid"]),
                    str(pr["name"]),
                    f"{pr['private_mb']:.1f}",
                    f"{pr.get('cpu_machine_pct',pr.get('cpu_pct',0.) / max(1,res.get('cpu_count',1))):.1f}%",
                    f"{pr.get('disk_read_mb_s', 0.0):.2f}",
                    f"{pr.get('disk_write_mb_s', 0.0):.2f}",
                    f"{pr.get('disk_read_total_mb', 0.0):.1f}",
                    f"{pr.get('disk_write_total_mb', 0.0):.1f}",
                ]
                for c_i, text in enumerate(vals):
                    prior=self._proc_table.item(r_i,c_i)
                    if (prior is not None and prior.text()==text and
                            (c_i!=0 or prior.data(Qt.UserRole)==None) and
                            bool(prior.foreground().style()!=Qt.NoBrush)==bool(False)):
                        continue
                    it = QTableWidgetItem(text)
                    if c_i != 1:
                        it.setFont(mono)
                    self._proc_table.setItem(r_i, c_i, it)
        finally:
            self._proc_table.setUpdatesEnabled(True)

        self._resource_summary(snap,res)

    def _resource_summary(self, snap, res):
        procs = res.get("processes") or []
        o_mb = res.get("orca_private_mb") or 0.
        peak_m = snap.get("memory_mb")
        process = self._mod_stack.currentWidget() is self._proc_table
        self._card_mod.set_unit("MiB" if process else "MB")
        if self._resource_finished(snap):
            hint = tr("最后一次采样") if res else tr("任务已结束，无采样记录")
            for card in (self._card_cpu, self._card_mem, self._card_scr):
                card.set_readout("—", sub=hint)
            if res:
                self._card_cpu.set_readout(
                    f"{res['host_cpu_pct']:.1f}%" if res.get("host_cpu_pct") is not None else "—",
                    sub=tr("整机") + " · " + hint,
                )
                self._card_mem.set_readout(
                    f"{res['host_ram_pct']:.1f}%" if res.get("host_ram_pct") is not None else "—",
                    sub=tr("整机") + " · " + hint,
                )
            self._proc_table.setRowCount(0)
            if process:
                self._card_mod.set_readout("—", sub=tr("任务已结束"))
                return
        if process and self.remote:
            self._card_mod.set_readout("—", sub=tr("远程资源采样不可用"))
        elif process and procs:
            self._card_mod.set_readout(tr("{n} 进程", n=len(procs)), "blue", sub=_fmt_mb(o_mb))
        elif not process and peak_m is not None:
            self._card_mod.set_readout(f"{peak_m:.1f} MB","neutral",sub=tr("模块峰值"))
        else:
            self._card_mod.set_readout("—")


    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._managed:
            self._closed = False
        self._relayout_header()
        if getattr(self, "_footer_raw_text", ""):
            QTimer.singleShot(0, self, lambda: self._set_footer_text(self._footer_raw_text))
        if not self._managed and not self._closed and not self._remote_paused and hasattr(self, "_timer") and not self._timer.isActive():
            self._tick()
            self._timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout_header()
        if hasattr(self, "_lbl_hover"):
            self._set_footer_text(self._footer_raw_text)

    def closeEvent(self, event) -> None:
        # Closing a viewer must never terminate a job it launched.
        if self._closed:
            event.accept()
            return
        self._closed = True
        if getattr(self, "_wave_token", None):
            self._wave_token.cancel()
        self._detach_queue()
        self._timer.stop()
        if self.remote:
            self.remote.stop()
            if self._reading is None:
                self.remote.close()
        elif self._sampling is not self._res_mon:
            self._res_mon.close()
        super().closeEvent(event)
        self.monitor_closed.emit()


def open_window(
    path: str,
    parent=None,
    auto_start: bool = True,
    on_open_result=None,
    on_sync_result=None,
    on_select_step=None,
) -> JobRunnerWindow:
    win = JobRunnerWindow(
        path, parent=parent, auto_start=auto_start, on_open_result=on_open_result,
        on_sync_result=on_sync_result, on_select_step=on_select_step,
    )
    win.show()
    return win
