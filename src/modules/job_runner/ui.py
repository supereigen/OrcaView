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

import os
import re
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QKeySequence, QShortcut,
    QSyntaxHighlighter, QTextCharFormat, QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QSizePolicy, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from core import settings, ui_tokens as T
from core.i18n import tr
from core.tasks import run_in_background

from . import runner
from .charts import (
    COL_AMBER, COL_BLUE, COL_EMERALD, COL_GRAPHITE, COL_INDIGO, COL_ROSE,
    COL_SKY, COL_SLATE, COL_TEAL, COL_VIOLET, EnergyPlot, MemoryModulePlot,
    OptMetricPlot, ProfileLinePlot, ResourceLinePlot, ScfSinglePlot,
    StickSpectrumPlot, ThresholdMetricPlot, make_nav_icon,
)
from .parser import OutMonitor, detect_input_hints, extract_route

_EH_TO_KCAL = 627.5094740631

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
    font-size: 8.5pt;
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
    border: 1px solid #FECACA;
    border-radius: 7px;
    padding: 4px 10px;
    font-size: 8.5pt;
    font-weight: 600;
}}
QPushButton#jmDangerBtn[compact="true"] {{
    padding: 4px 7px;
}}
QPushButton#jmDangerBtn:hover:enabled {{
    background: #FEE2E2;
    border-color: #FCA5A5;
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

_KEY_LOG_RE = re.compile(
    r"GEOMETRY OPTIMIZATION CYCLE|FINAL SINGLE POINT ENERGY|SCF CONVERGED|"
    r"SCF NOT CONVERGED|Geometry convergence|Energy change|RMS gradient|"
    r"MAX gradient|RMS step|MAX step|HURRAY|OPTIMIZATION HAS CONVERGED|"
    r"VIBRATIONAL FREQUENCIES|STATE\s+\d+:|ORCA TERMINATED|"
    r"TOTAL RUN TIME|Maximum memory|FATAL ERROR|error termination|"
    r"RELAXED SURFACE SCAN|NEB",
    re.I,
)
_ALERT_LOG_RE = re.compile(
    r"WARNING|FATAL ERROR|error termination|SCF NOT CONVERGED|ABORTING|"
    r"did not converge|Error calling|Memory allocation",
    re.I,
)


def _ui_font(pt: float = 8.8, bold: bool = False, mono: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(T.MONO_FAMILIES if mono else T.FONT_FAMILIES)
    f.setPointSizeF(pt)
    if bold:
        f.setBold(True)
    return f


def _fmt_elapsed(sec: float) -> str:
    s = max(0, int(sec))
    h, rem = divmod(s, 3600)
    m, sec_i = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec_i:02d}" if h > 0 else f"{m:02d}:{sec_i:02d}"


def _fmt_orca_runtime(raw: str | None) -> str:
    if not raw:
        return ""
    m = re.search(
        r"(\d+)\s*days?\s+(\d+)\s*hours?\s+(\d+)\s*minutes?\s+(\d+)\s*seconds?(?:\s+(\d+)\s*msec)?",
        raw, re.I,
    )
    if not m:
        return raw.strip()
    d, h, mn, s, ms = (int(m.group(i) or 0) for i in range(1, 6))
    parts: list[str] = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    if mn or h or d:
        parts.append(f"{mn}m")
    sec_val = s + ms / 1000.0
    parts.append(f"{sec_val:.1f}s" if not (d or h) else f"{s}s")
    return " ".join(parts)


def _fmt_mb(mb: float) -> str:
    return f"{mb / 1024.0:.2f} GB" if mb >= 1024.0 else f"{mb:.1f} MB"


def _fmt_val(val: float | None) -> str:
    if val is None:
        return "—"
    if abs(val) < 1e-3 or abs(val) >= 1e3:
        return f"{val:.2e}"
    return f"{val:.5f}"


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
                _fmt("#0369A1"),
            ),
            (
                re.compile(
                    r"\b\d+(?:\.\d+)?\s*(?:Eh|eV|kcal/mol|cm\*\*-1|nm|MB|GB|days?|hours?|minutes?|seconds?|sec|min|msec|%)\b"
                ),
                _fmt("#0284C7"),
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
                _fmt("#0F766E"),
            ),
            # 3. 表格列名行（Iteration / Energy / Delta-E / Item / Tolerance）
            (
                re.compile(
                    r"^\s*(?:Iteration\s+Energy|Item\s+value\s+Tolerance|Transition\s+Energy).*$"
                ),
                _fmt("#475569", bold=True),
            ),
            # 4. 输入回显行号前缀与关键字 / %块指令
            (re.compile(r"^\|\s*\d+>"), _fmt("#94A3B8")),
            (re.compile(r"(?<=>\s)!\s*[^\r\n]+"), _fmt("#1D4ED8", bold=True)),
            (
                re.compile(r"(?:%[a-zA-Z_][a-zA-Z0-9_]*|\*\s*(?:xyz|xyzfile|int|gzmt)\b|\bend\b)", re.I),
                _fmt("#7C3AED", bold=True),
            ),
            # 5. 算法 / 理论方法标识词
            (
                re.compile(
                    r"\b(?:D-I-I-S|S-O-S-C-F|T-R-A-H|K-D-I-I-S|DIIS|SOSCF|TRAH|"
                    r"RIJCOSX|RI-JK|D3BJ|D4|CPCM|SMD|TD-DFT|LEANSCF|GRAD|PROP|STARTUP|GUESS)\b|"
                    r"Turning on [A-Za-z0-9\-]+"
                ),
                _fmt("#6D28D9", bold=True),
            ),
            # 6. 分隔线与注释（弱化视觉噪音）
            (re.compile(r"^\s*[\*\-=\.]{8,}.*$"), _fmt("#94A3B8")),
            (re.compile(r"#[^\r\n]*$"), _fmt("#64748B", italic=True)),
            # 7. 主要章节与优化步标题
            (
                re.compile(
                    r"GEOMETRY OPTIMIZATION CYCLE\s+\d+|FINAL SINGLE POINT ENERGY|"
                    r"Geometry convergence|VIBRATIONAL FREQUENCIES|ABSORPTION SPECTRUM[^\r\n]*|"
                    r"CARTESIAN COORDINATES[^\r\n]*|Timings for individual modules:|"
                    r"TOTAL RUN TIME:|Program Version\s+[\d\.]+|STATE\s+\d+:",
                    re.I,
                ),
                _fmt("#1E40AF", bold=True),
            ),
            # 8. 布尔收敛状态（YES 统一翠绿，NO 统一正红）
            (re.compile(r"\bYES\b"), _fmt("#15803D", bold=True)),
            (re.compile(r"\bNO\b"), _fmt("#C53030", bold=True)),
            # 9. 告警行
            (re.compile(r"(?:WARNING|Warning:)[^\r\n]*"), _fmt("#B45309", bold=True, bg="#FFFBEB")),
            # 10. 收敛与正常结束里程碑
            (
                re.compile(
                    r"HURRAY|THE OPTIMIZATION HAS CONVERGED|OPTIMIZATION HAS CONVERGED|"
                    r"SCF CONVERGED AFTER\s+\d+\s+CYCLES|ORCA TERMINATED NORMALLY",
                    re.I,
                ),
                _fmt("#047857", bold=True, bg="#ECFDF5"),
            ),
            # 11. 错误 / 异常终止 / 虚频
            (
                re.compile(
                    r"FATAL ERROR[^\r\n]*|error termination[^\r\n]*|SCF NOT CONVERGED|"
                    r"ABORTING[^\r\n]*|did not converge|\*\*\*imaginary mode\*\*\*",
                    re.I,
                ),
                _fmt("#BE123C", bold=True, bg="#FFF1F2"),
            ),
        ]

    def highlightBlock(self, text: str) -> None:
        for pat, fmt in self._rules:
            for m in pat.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)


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
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 7)
        row2.setSpacing(8)

        self.lbl_val = QLabel("—", self)
        self.lbl_val.setFont(_ui_font(10.3, bold=True, mono=True))
        self.lbl_val.setStyleSheet("color: #111827; background: transparent; border: none;")
        row2.addWidget(self.lbl_val)

        row2.addStretch(1)

        self.lbl_sub = QLabel("", self)
        self.lbl_sub.setFont(_ui_font(T.FONT_CAPTION, mono=True))
        self.lbl_sub.setStyleSheet(f"color: {T.TEXT_MUTED}; background: transparent; border: none;")
        self.lbl_sub.hide()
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
        # YES 统一翠绿，NO / 错误统一学术正红（绝不混用橙色）
        colors = {
            "ok": "#15803D",
            "warn": "#C53030",
            "blue": "#111827",
            "err": "#C53030",
            "neutral": "#111827",
        }
        col = colors.get(tone, "#111827")
        self.lbl_val.setStyleSheet(f"color: {col}; background: transparent; border: none;")

        if sub:
            self.lbl_sub.setText(sub)
            self.lbl_sub.show()
        else:
            self.lbl_sub.hide()

        if badge:
            b_styles = {
                "ok": ("#16A34A", "#15803D", "#ECFDF5", "#D1FAE5"),
                "warn": ("#DC2626", "#C53030", "#FEF2F2", "#FECACA"),
                "blue": ("#18181B", "#27272A", "#F4F5F7", "#E4E4E7"),
                "err": ("#DC2626", "#C53030", "#FEF2F2", "#FECACA"),
                "neutral": ("#71717A", "#52525B", "#F4F5F7", "#E4E4E7"),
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
            self._badge_wrap.hide()


class JobRunnerWindow(QMainWindow):
    """极简高级科研风 ORCA 实时作业监控窗口（默认显示几何优化，支持跨图与 SCF 同步选步）。"""

    def __init__(
        self,
        path: str,
        parent=None,
        auto_start: bool = True,
        on_open_result=None,
        on_sync_result=None,
        on_select_step=None,
    ):
        super().__init__(parent)
        self.setObjectName("jobMonitorWindow")
        self.setStyleSheet(_MON_QSS)

        p = Path(path).resolve()
        self.is_inp = p.suffix.lower() == ".inp"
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
        self._res_mon = runner.JobResourceMonitor(self.job_dir, self.job_stem)
        self._t0 = time.monotonic()
        self._task_hint: str | None = self._read_inp_route()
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
        self._scf_block_idx: int | None = None
        self._log_mode = "all"
        self._log_last_len = -1
        self._log_rendered_mode = ""
        self._log_rendered_query = ""
        self._log_appended_chars = 0
        self._footer_raw_text = tr("点击优化点锁定该步并同步 SCF · ←/→ 切步 · 滚轮缩放 · 双击复位")

        self.setWindowTitle(f"ORCA 作业监控 — {p.name}")
        self.resize(1060, 660)
        self.setMinimumSize(880, 570)

        self._build_ui()
        self._install_shortcuts()
        self._sync_buttons()

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

        if auto_start and self.is_inp:
            self.start_orca()
        self._tick()
        self._timer.start()

    # ------------------------------------------------------------ UI 装配

    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("jmRoot")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())
        footer = self._build_footer()

        body = QWidget(root)
        bv = QVBoxLayout(body)
        bv.setContentsMargins(12, 11, 12, 10)
        bv.setSpacing(0)

        self._stack = QStackedWidget(body)
        self._view_index: dict[str, int] = {}
        for key, page in (
            ("opt", self._build_opt_page()),
            ("irc", self._build_irc_page()),
            ("scan", self._build_scan_page()),
            ("neb", self._build_neb_page()),
            ("freq", self._build_freq_page()),
            ("tddft", self._build_tddft_page()),
            ("md", self._build_md_page()),
            ("scf", self._build_scf_page()),
            ("resources", self._build_resources_page()),
            ("log", self._build_log_page()),
        ):
            self._view_index[key] = self._stack.addWidget(page)
        bv.addWidget(self._stack, 1)
        outer.addWidget(body, 1)
        outer.addWidget(footer)

    def _install_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, activated=lambda: self._nudge_selected_step(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, activated=lambda: self._nudge_selected_step(+1))
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self._clear_active_selection)

    def _build_header(self) -> QFrame:
        hdr = QFrame(self)
        hdr.setObjectName("jmHeader")
        hdr.setFixedHeight(50)
        self._hdr_frame = hdr
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(16, 7, 16, 7)
        hl.setSpacing(9)
        self._hdr_main_layout = hl

        # 左侧自适应容器：宽裕/微压缩时单行横排，空间仍不足时自动将状态与步骤胶囊折入第二行
        self._full_job_name = Path(self.output_path).name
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
        self._lbl_job_name.setToolTip(self._full_job_name)
        self._lbl_job_name.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        top_row.addWidget(self._lbl_job_name, 0, Qt.AlignmentFlag.AlignVCenter)

        self._badges_bar = QWidget(self._hdr_top_wrap)
        self._badges_bar.setObjectName("jmBadgesBar")
        badges_lay = QHBoxLayout(self._badges_bar)
        badges_lay.setContentsMargins(0, 0, 0, 0)
        badges_lay.setSpacing(6)
        self._badges_lay = badges_lay

        self._lbl_status_pill = QLabel("就绪", self._badges_bar)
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
        self._btn_step_chip.setToolTip("当前锁定查看的优化步（Esc）")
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
            ("tddft", tr("激发态")),
            ("md", tr("分子动力学")),
            ("scf", tr("SCF 迭代")),
            ("resources", tr("资源监控")),
            ("log", tr("实时日志")),
        )
        for idx, (key, title) in enumerate(nav_specs):
            btn = QPushButton(title, nav_track)
            btn.setObjectName("jmNavBtn")
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setIcon(make_nav_icon(key, T.TEXT if idx == 0 else T.TEXT_MUTED, 13))
            btn.setIconSize(QSize(13, 13))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._on_nav_clicked(k))
            if key in ("irc", "scan", "neb", "freq", "tddft", "md"):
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

        self.btn_open_3d = QPushButton("主窗口", right_wrap)
        self.btn_open_3d.setObjectName("jmHeaderGhostBtn")
        self.btn_open_3d.setIconSize(QSize(13, 13))
        self.btn_open_3d.setToolTip("在主窗口三维视图中载入此计算结果")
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

        btn_dir = QPushButton("", right_wrap)
        btn_dir.setObjectName("jmHeaderIconBtn")
        btn_dir.setFixedSize(29, 27)
        btn_dir.setIcon(make_nav_icon("folder", "#52525B", 13))
        btn_dir.setIconSize(QSize(13, 13))
        btn_dir.setToolTip("打开作业所在目录")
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

    def _relayout_header(self) -> None:
        """三级顶栏自适应排版：1) 宽裕单行 → 2) 紧凑压缩单行 → 3) 状态与步骤胶囊折入文件名下方双行并加高顶栏。"""
        if not hasattr(self, "_hdr_frame"):
            return
        avail_w = int(self.width() or self._hdr_frame.width() or 1060)
        if avail_w <= 100:
            avail_w = max(880, int(self._hdr_frame.width() or 1060))

        fm_name = self._lbl_job_name.fontMetrics()
        full_name_w = int(fm_name.horizontalAdvance(self._full_job_name)) + 4
        dot_w = self._status_dot.width()
        pill_w = int(self._lbl_status_pill.sizeHint().width())
        chip_vis = self._selected_opt_step is not None
        chip_w = (6 + int(self._btn_step_chip.sizeHint().width())) if chip_vis else 0
        badges_w = pill_w + chip_w

        # 先评估标准间距单行所需总宽度
        self._apply_header_compact(False)
        nav_norm_w = int(self._nav_track.sizeHint().width())
        right_norm_w = int(self._hdr_right_wrap.sizeHint().width())
        need_norm = 32 + (dot_w + 8 + full_name_w + 8 + badges_w) + 18 + nav_norm_w + right_norm_w + 16
        if need_norm <= avail_w:
            self._apply_header_two_row(False)
            self._lbl_job_name.setText(self._full_job_name)
            return

        # 空间不足时第一步：稍微压缩间距与按钮内边距，检查单行是否能完整显示
        self._apply_header_compact(True)
        nav_comp_w = int(self._nav_track.sizeHint().width())
        right_comp_w = int(self._hdr_right_wrap.sizeHint().width())
        need_comp = 20 + (dot_w + 6 + full_name_w + 6 + badges_w) + 12 + nav_comp_w + right_comp_w + 10
        if need_comp <= avail_w:
            self._apply_header_two_row(False)
            self._lbl_job_name.setText(self._full_job_name)
            return

        # 压缩后单行仍不足以完整显示：将状态耗时胶囊与步骤胶囊自动移至文件名下方改为两行，并加高标题栏
        self._apply_header_two_row(True)
        left_budget = max(130, avail_w - 20 - nav_comp_w - right_comp_w - 16)
        name_budget = max(96, left_budget - dot_w - 8)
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
        dot.setStyleSheet("background: #94A3B8; border: none; border-radius: 2px;")
        fl.addWidget(dot)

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

    def _build_opt_page(self) -> QWidget:
        """经典几何优化 2×3 六联实时收敛监控视图（统一克制墨色 + 全图选步同步 + SCF 联动）。"""
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self.energy_plot = EnergyPlot(page)

        def _on_energy_unit(u: str) -> None:
            self.energy_plot.set_unit(u)
            self._card_energy.set_unit("|E-E(last)| log" if u == "kcal" else "Eh")

        e_sw, _ = _make_pill_switcher([("kcal", "|ΔE| log"), ("eh", "Eh")], _on_energy_unit, page)
        self._card_energy = _PlotCard(
            "电子能量", self.energy_plot, unit="|E-E(last)| log", right_widget=e_sw, parent=page
        )
        grid.addWidget(self._card_energy, 0, 0)

        # 五项收敛指标统一与主页面优化曲线一致：value / threshold (log) + 10⁰ 琥珀阈值虚线 + 绿/红达标点
        specs = (
            (0, 1, "energy_change", tr("能量变化 |ΔE|"), "value/tol (log)", COL_GRAPHITE),
            (0, 2, "rms_grad", tr("均方根梯度"), "value/tol (log)", COL_GRAPHITE),
            (1, 0, "max_grad", tr("最大梯度"), "value/tol (log)", COL_GRAPHITE),
            (1, 1, "rms_step", tr("均方根步长"), "value/tol (log)", COL_GRAPHITE),
            (1, 2, "max_step", tr("最大步长"), "value/tol (log)", COL_GRAPHITE),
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
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._irc_energy_plot = ProfileLinePlot(
            selectable=True, x_integer=True, empty_msg=tr("等待 IRC 路径步输出…"), parent=page
        )

        def _on_irc_unit(u: str) -> None:
            self._irc_energy_plot.set_unit(u)
            self._card_irc_e.set_unit("kcal/mol" if u == "kcal" else "Eh")
            if self._last_snap:
                self._refresh_irc_readouts(self._last_snap)

        irc_sw, _ = _make_pill_switcher([("kcal", "kcal/mol"), ("eh", "Eh")], _on_irc_unit, page)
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
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._scan_pes_plot = ProfileLinePlot(
            selectable=True, x_integer=False, empty_msg=tr("等待扫描势能面数据…"), parent=page
        )

        def _on_scan_unit(u: str) -> None:
            self._scan_pes_plot.set_unit(u)
            self._card_scan_pes.set_unit("kcal/mol" if u == "kcal" else "Eh")
            if self._last_snap:
                self._refresh_scan_readouts(self._last_snap)

        scan_sw, _ = _make_pill_switcher([("kcal", "kcal/mol"), ("eh", "Eh")], _on_scan_unit, page)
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
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._neb_mep_plot = ProfileLinePlot(
            selectable=True, x_integer=False, empty_msg=tr("等待 NEB 路径汇总…"), parent=page
        )

        def _on_neb_unit(u: str) -> None:
            self._neb_mep_plot.set_unit(u)
            self._card_neb_mep.set_unit("kcal/mol" if u == "kcal" else "Eh")
            if self._last_snap:
                self._refresh_neb_readouts(self._last_snap)

        neb_sw, _ = _make_pill_switcher([("kcal", "kcal/mol"), ("eh", "Eh")], _on_neb_unit, page)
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
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._freq_ir_plot = StickSpectrumPlot(empty_msg=tr("等待振动频率输出…"), parent=page)
        self._card_freq_ir = _PlotCard(tr("红外吸收棒谱"), self._freq_ir_plot, unit="cm⁻¹", parent=page)
        grid.addWidget(self._card_freq_ir, 0, 0)

        self._freq_table = self._make_table(
            [tr("编号"), tr("波数 (cm⁻¹)"), tr("IR 强度 (km/mol)"), tr("状态")],
            selectable=False,
        )
        self._card_freq_tbl = _PlotCard(tr("简正振动模式"), self._freq_table, unit="", parent=page)
        grid.addWidget(self._card_freq_tbl, 1, 0)

        self._wire_sync_group([self._freq_ir_plot])
        grid.setColumnStretch(0, 1)
        grid.setRowStretch(0, 3)
        grid.setRowStretch(1, 2)
        return page

    def _build_tddft_page(self) -> QWidget:
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._tddft_uv_plot = StickSpectrumPlot(empty_msg=tr("等待激发态输出…"), parent=page)

        def _on_td_unit(u: str) -> None:
            self._tddft_unit = u
            self._card_tddft_uv.set_unit("nm" if u == "nm" else "eV")
            if self._last_snap:
                self._update_tddft(self._last_snap)

        td_sw, _ = _make_pill_switcher([("nm", "nm"), ("ev", "eV")], _on_td_unit, page)
        self._card_tddft_uv = _PlotCard(
            tr("紫外-可见吸收棒谱"), self._tddft_uv_plot, unit="nm", right_widget=td_sw, parent=page
        )
        grid.addWidget(self._card_tddft_uv, 0, 0)

        self._tddft_table = self._make_table(
            [tr("态"), tr("能量 (eV)"), tr("波长 (nm)"), tr("振子强度 f")],
            selectable=False,
        )
        self._card_tddft_tbl = _PlotCard(tr("电子激发态列表"), self._tddft_table, unit="", parent=page)
        grid.addWidget(self._card_tddft_tbl, 1, 0)

        self._wire_sync_group([self._tddft_uv_plot])
        grid.setColumnStretch(0, 1)
        grid.setRowStretch(0, 3)
        grid.setRowStretch(1, 2)
        return page

    def _build_md_page(self) -> QWidget:
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._md_etot_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)
        self._md_epot_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)
        self._md_temp_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)
        self._md_ekin_plot = ProfileLinePlot(x_integer=False, empty_msg=tr("等待分子动力学步输出…"), parent=page)

        def _on_md_unit(u: str) -> None:
            unit_lbl = "kcal/mol" if u == "kcal" else "Eh"
            for plt, card in (
                (self._md_etot_plot, self._card_md_etot),
                (self._md_epot_plot, self._card_md_epot),
                (self._md_ekin_plot, self._card_md_ekin),
            ):
                plt.set_unit(u)
                card.set_unit(unit_lbl)
            if self._last_snap:
                self._refresh_md_readouts(self._last_snap)

        md_sw, _ = _make_pill_switcher([("kcal", "kcal/mol"), ("eh", "Eh")], _on_md_unit, page)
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
        page = QWidget(self)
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
        self._btn_scf_prev.setToolTip("上一轮 SCF")
        self._btn_scf_prev.clicked.connect(lambda: self._step_scf_block(-1))
        self._lbl_scf_cyc = QLabel("最新", cyc_bar)
        self._lbl_scf_cyc.setFont(_ui_font(T.FONT_CAPTION, bold=True, mono=True))
        self._lbl_scf_cyc.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none; padding: 0 4px;")
        self._btn_scf_next = QPushButton("›", cyc_bar)
        self._btn_scf_next.setObjectName("jmMiniStep")
        self._btn_scf_next.setToolTip("下一轮 SCF / 回到最新")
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
            tr("SCF 能量"), self._scf_energy_plot, unit="Eh · log", right_widget=cyc_bar, parent=page
        )
        self._card_scf_de = _PlotCard(
            "能量变化 |ΔE|", self._scf_de_plot, unit="Eh · log", parent=page
        )
        self._card_scf_dp = _PlotCard(
            tr("密度变化"), self._scf_dp_plot, unit="log", parent=page
        )
        self._card_scf_res = _PlotCard(
            tr("收敛残差"), self._scf_res_plot, unit="log", parent=page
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
        page = QWidget(self)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        self._cpu_plot = ResourceLinePlot("cpu", page)
        self._card_cpu = _PlotCard("CPU 占用率", self._cpu_plot, unit="%", parent=page)
        grid.addWidget(self._card_cpu, 0, 0)

        self._mem_plot = ResourceLinePlot("mem", page)
        self._card_mem = _PlotCard(tr("内存占用"), self._mem_plot, unit=tr("左:% · 右:MB"), parent=page)
        grid.addWidget(self._card_mem, 0, 1)

        self._scr_plot = ResourceLinePlot("disk_io", page)
        self._card_scr = _PlotCard(
            tr("ORCA 磁盘使用量"),
            self._scr_plot,
            unit=tr("左:MB/s · 右:MB"),
            parent=page,
        )
        grid.addWidget(self._card_scr, 1, 0)

        self._mod_stack = QStackedWidget(page)
        self.memory_plot = MemoryModulePlot(self._mod_stack)
        self.memory_plot.hoverReadout.connect(self._on_chart_hover_text)
        self._proc_table = QTableWidget(0, 8, self._mod_stack)
        self._proc_table.setObjectName("jmTable")
        self._proc_table.setHorizontalHeaderLabels([
            "PID", tr("进程"), tr("独占内存 MB"), "CPU%",
            tr("读速 MB/s"), tr("写速 MB/s"), tr("累计读 MB"), tr("累计写 MB"),
        ])
        self._proc_table.verticalHeader().setVisible(False)
        self._proc_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._proc_table.horizontalHeader().setStretchLastSection(True)
        self._proc_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._mod_stack.addWidget(self.memory_plot)
        self._mod_stack.addWidget(self._proc_table)

        mod_sw, _ = _make_pill_switcher(
            [("mod", "模块峰值内存"), ("proc", "活跃进程")],
            lambda k: self._mod_stack.setCurrentIndex(0 if k == "mod" else 1),
            page,
        )
        self._card_mod = _PlotCard("ORCA 内存与进程", self._mod_stack, unit="MB", right_widget=mod_sw, parent=page)
        grid.addWidget(self._card_mod, 1, 1)

        self._wire_sync_group([self._cpu_plot, self._mem_plot, self._scr_plot])
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        return page

    def _build_log_page(self) -> QWidget:
        """类 IDE 语义代码高亮的实时输出日志控制台卡片（纯白通透 + 1px 发丝隔线）。"""
        card = QFrame(self)
        card.setObjectName("jmCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        head = QWidget(card)
        bar = QHBoxLayout(head)
        bar.setContentsMargins(13, 9, 13, 9)
        bar.setSpacing(8)

        flt_sw, _ = _make_pill_switcher(
            [("all", "全部"), ("key", "关键步"), ("alert", "告警/错误")],
            self._set_log_mode,
            head,
        )
        bar.addWidget(flt_sw)

        self._log_search = QLineEdit(head)
        self._log_search.setObjectName("jmSearch")
        self._log_search.setPlaceholderText("检索 ORCA 输出内容…")
        self._log_search.textChanged.connect(lambda _t: self._refresh_log(force=True))
        bar.addWidget(self._log_search, 1)

        self._chk_autoscroll = QCheckBox("自动滚动", head)
        self._chk_autoscroll.setObjectName("jmCheck")
        self._chk_autoscroll.setChecked(True)
        self._chk_autoscroll.setFont(_ui_font(T.FONT_CAPTION))
        bar.addWidget(self._chk_autoscroll)

        btn_copy = QPushButton("复制", head)
        btn_copy.setObjectName("jmGhostBtn")
        btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self._log_view.toPlainText()))
        bar.addWidget(btn_copy)

        btn_bot = QPushButton("末尾", head)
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
            return [int(c["cycle"]) for c in cycles]
        n = len(snap.get("energies") or [])
        return list(range(1, n + 1))

    @staticmethod
    def _find_scf_block_index(blocks: list[dict], step: int) -> int | None:
        if not blocks:
            return None
        for idx, blk in enumerate(blocks):
            if blk.get("opt_cycle") == int(step):
                return idx
        if 1 <= int(step) <= len(blocks):
            return int(step) - 1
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
        self._btn_step_chip.setText(f"Step {self._selected_opt_step}{tot}  ×")
        self._btn_step_chip.show()

    def _set_footer_text(self, text: str) -> None:
        self._footer_raw_text = text
        self._lbl_hover.setToolTip(text)
        w = max(200, self._lbl_hover.contentsRect().width() - 4)
        elided = self._lbl_hover.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, w)
        self._lbl_hover.setText(elided)

    def _default_footer_for_tab(self) -> str:
        tab = self._active_tab
        if tab == "irc":
            return tr("点击IRC路径点同步结构 · 左键拖框放大 · 右键复位")
        if tab == "scan":
            return tr("点击扫描步查看步内优化并同步结构 · 左键拖框放大 · 右键复位")
        if tab == "neb":
            return tr("点击NEB像点或表格行同步三维结构 · 滚轮缩放 · 双击复位")
        if tab == "freq":
            return tr("红外棒谱：红色虚频 / 蓝色实频 · 滚轮缩放 · 右键复位")
        if tab == "tddft":
            return tr("激发态吸收谱：纵轴为振子强度 f · 滚轮缩放 · 右键复位")
        if tab == "md":
            return tr("分子动力学轨迹实时监控 · 滚轮缩放 · 右键复位")
        if tab == "scf" and "opt" not in self._visible_nav_keys:
            return tr("单点计算 SCF 实时收敛监控 · 滚轮缩放 · 双击复位")
        return tr("点击优化点锁定该步并同步 SCF · ←/→ 切步 · 滚轮缩放 · 双击复位")

    def _update_selected_footer(self, snap: dict) -> None:
        if self._active_tab == "opt":
            if self._selected_opt_step is None:
                self._set_footer_text(self._default_footer_for_tab())
                return
            step = self._selected_opt_step
            parts = [f"Cycle {step}"]
            ev = self.energy_plot.value_at_step(step)
            if ev is not None:
                e, de_k = ev
                parts.append(f"E {e:.6f} Eh")
                if de_k is not None:
                    parts.append(f"ΔE {de_k:+.2f} kcal/mol")
            rg = self._opt_plots["rms_grad"].value_at_step(step)
            mg = self._opt_plots["max_grad"].value_at_step(step)
            if rg is not None and mg is not None:
                parts.append(f"Grad {rg[0]:.1e}/{mg[0]:.1e}")
            blocks = snap.get("scf_blocks") or []
            scf_i = self._find_scf_block_index(blocks, step)
            if scf_i is not None:
                parts.append(f"SCF #{scf_i + 1} ({len(blocks[scf_i].get('rows') or [])}步)")
            self._set_footer_text(" │ ".join(parts))
            return
        if self._active_tab == "irc" and self._selected_irc_step is not None:
            res = self._irc_energy_plot.value_at_step(self._selected_irc_step)
            if res is not None:
                pt, yv = res
                self._set_footer_text(str(pt.get("hover") or f"{pt.get('label', '')} · {yv:.4f}"))
                return
        if self._active_tab == "scan" and self._selected_scan_step is not None:
            res = self._scan_pes_plot.value_at_step(self._selected_scan_step)
            if res is not None:
                pt, yv = res
                self._set_footer_text(str(pt.get("hover") or f"Step {self._selected_scan_step} · {yv:.4f}"))
                return
        if self._active_tab == "neb" and self._selected_neb_img is not None:
            res = self._neb_mep_plot.value_at_step(self._selected_neb_img)
            if res is not None:
                pt, yv = res
                self._set_footer_text(str(pt.get("hover") or f"Image {self._selected_neb_img} · {yv:.4f}"))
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
        elif key == "freq" and self._last_snap:
            self._update_freq(self._last_snap)
        elif key == "tddft" and self._last_snap:
            self._update_tddft(self._last_snap)
        elif key == "md" and self._last_snap:
            self._update_md(self._last_snap)
        elif key == "resources" and self._last_snap:
            running = self._is_running()
            root_pid = self._proc.pid if running else None
            ext_watch = (not running) and (not self._last_snap.get("terminated")) and (not self._last_snap.get("error_terminated"))
            self._sample_resources(root_pid, ext_watch)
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

    def _open_job_dir(self) -> None:
        if os.path.isdir(self.job_dir):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.job_dir))

    def _open_in_main_viewer(self) -> None:
        if self._on_open_result is not None and os.path.isfile(self.output_path):
            self._linked_to_main = True
            self._on_open_result(self.output_path)
            if self._selected_opt_step is not None and self._on_select_step is not None:
                self._on_select_step(self.output_path, int(self._selected_opt_step), self._live_sync)

    def _on_toggle_live_sync(self, checked: bool) -> None:
        """切换持续实时同步：开启后立即同步一次，并在计算产生新步骤/能量时自动热更新主窗口。"""
        self._live_sync = bool(checked)
        if self._live_sync:
            self._linked_to_main = True
            self.btn_sync.setToolTip(tr("实时同步已开启：新步骤产生时自动更新主窗口（点击关闭）"))
            if os.path.isfile(self.output_path):
                snap = self._last_snap or {}
                cur_sig = self._sync_signature(snap)
                accepted = self._sync_to_main_viewer(
                    target_step=self._selected_opt_step,
                    live_banner=True,
                )
                if accepted is False:
                    self._live_sync_pending = True
                else:
                    self._live_sync_pending = False
                    self._last_synced_sig = cur_sig
                    self._last_live_sync_ts = time.monotonic()
            else:
                self._live_sync_pending = True
        else:
            self._live_sync_pending = False
            self.btn_sync.setToolTip(tr("点击开启持续实时同步：计算产生新数据时自动更新到主窗口"))
            self._set_footer_text(tr("已关闭实时同步"))
        self._sync_buttons()

    def _sync_to_main_viewer(
        self,
        *,
        target_step: int | None = None,
        live_banner: bool = False,
    ) -> bool | None:
        """将主窗口中的同名文档替换为磁盘上最新的输出文件（未打开时直接打开）。"""
        if self._on_sync_result is None or not os.path.isfile(self.output_path):
            return False
        self._linked_to_main = True
        try:
            accepted = self._on_sync_result(self.output_path, target_step)
        except TypeError:
            accepted = self._on_sync_result(self.output_path)
            if accepted is not False and target_step is not None and self._on_select_step is not None:
                self._on_select_step(self.output_path, int(target_step), self._live_sync)
        name = Path(self.output_path).name
        if accepted is False:
            if not live_banner:
                self._set_footer_text(f"未同步：主窗口暂时无法重新载入 {name}（详见主窗口状态栏）")
        else:
            if live_banner:
                self._set_footer_text(tr("实时同步中：主窗口已关联并持续跟踪 {name}").format(name=name))
            else:
                self._set_footer_text(f"已发起同步：主窗口正在载入最新文件 {name}")
        return accepted

    def _read_inp_route(self) -> str | None:
        if not os.path.isfile(self.inp_path):
            return None
        try:
            with open(self.inp_path, "r", encoding="utf-8", errors="replace") as fh:
                raw = fh.read(16384)
            return detect_input_hints(raw) or extract_route(raw)
        except OSError:
            return None

    # ------------------------------------------------------------ ORCA 进程启停

    def _is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _on_run_toggle_clicked(self) -> None:
        if self._is_running():
            self._confirm_stop()
        else:
            self.start_orca()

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

        if hasattr(self, "btn_open_3d"):
            can_open = os.path.isfile(self.output_path)
            self.btn_open_3d.setEnabled(can_open)
            self.btn_open_3d.setIcon(make_nav_icon("cube", T.TEXT_2 if can_open else T.TEXT_MUTED, 13))
        if hasattr(self, "btn_sync"):
            can_sync = os.path.isfile(self.output_path) or self.is_inp
            self.btn_sync.setEnabled(can_sync)
            sync_col = T.SUCCESS_HOVER if (can_sync and self._live_sync) else (T.TEXT_2 if can_sync else T.TEXT_MUTED)
            self.btn_sync.setIcon(make_nav_icon("sync", sync_col, 13))

    def start_orca(self, *, raise_error: bool = False) -> None:
        if self._is_running():
            return
        try:
            self._proc = runner.launch(self.inp_path)
            self._started_at = time.monotonic()
            self._t0 = self._started_at
            self._2mkl_started = False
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
            self._res_mon.reset_io_totals(job_handle=jh)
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
            QMessageBox.warning(self, "启动 ORCA 失败", str(exc))
            return
        self._sync_buttons()

    def _confirm_stop(self) -> None:
        """停止按钮：终止进程树前确认，默认焦点为「取消」，避免误触毁掉长时间计算。"""
        if not self._is_running():
            return
        ans = QMessageBox.question(
            self, "终止计算", "确定终止当前 ORCA 计算吗？已运行的计算进度将丢失。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if ans == QMessageBox.StandardButton.Yes:
            self.stop_orca()

    def stop_orca(self) -> None:
        if not self._is_running():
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

        tabs: list[str] = []
        primary = "scf"
        if task == "irc" or (has_irc and task not in ("neb", "scan")):
            tabs.append("irc")
            primary = "irc"
            if has_freq:
                tabs.append("freq")
        elif task == "scan" or (has_scan and task != "neb"):
            tabs.append("scan")
            primary = "scan"
            if has_freq:
                tabs.append("freq")
        elif task == "neb" or has_neb:
            tabs.append("neb")
            primary = "neb"
            if has_freq:
                tabs.append("freq")
        elif task == "md" or has_md:
            tabs.append("md")
            primary = "md"
        elif task == "opt" or (has_opt and task not in ("freq", "tddft", "sp")):
            tabs.append("opt")
            primary = "opt"
            if has_freq:
                tabs.append("freq")
            if has_tddft:
                tabs.append("tddft")
        elif task == "freq" or (has_freq and task != "tddft"):
            if has_opt:
                tabs.append("opt")
                primary = "opt"
            tabs.append("freq")
            if primary != "opt":
                primary = "freq"
        elif task == "tddft" or has_tddft:
            if has_opt:
                tabs.append("opt")
                primary = "opt"
            tabs.append("tddft")
            if primary != "opt":
                primary = "tddft"
        else:
            primary = "scf"

        tabs.extend(("scf", "resources", "log"))
        return tuple(dict.fromkeys(tabs)), primary

    def _apply_task_mode(self, snap: dict) -> None:
        visible, primary = self._task_tabs_for_snap(snap)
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

    def _sample_resources(self, root_pid, ext_watch):
        monitor = self._res_mon
        if self._sampling is monitor:
            return
        self._sampling = monitor

        def ready(res, err):
            if self._sampling is monitor:
                self._sampling = None
            from shiboken6 import isValid
            if self._closed or not isValid(self) or self._res_mon is not monitor:
                monitor.close()
                return
            if err is None:
                self._last_res = res
                self._update_resources(self._last_snap, res, update_memory=False)

        run_in_background(lambda: monitor.sample(root_pid=root_pid, monitor_external_orca=ext_watch),
                          on_done=ready, control=True)

    def _tick(self) -> None:
        monitor, hint = self._monitor, self._task_hint
        if self._closed:
            return
        if self._reading is monitor:
            self._read_again = True
            return
        self._read_again = False

        def read():
            changed = monitor.read_new(cancelled=lambda: self._closed or self._monitor is not monitor,
                                       max_bytes=65536 if small else None)
            return changed, monitor.snapshot(task_hint=hint, include_details=False)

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
        if small:
            ready(read(), None)
        else:
            self._reading = monitor
            run_in_background(read, on_done=ready)

    def _render_snapshot(self, new_data, snap):
        self._last_snap = snap

        running = self._is_running()
        if running:
            self._monitor_saw_running = True
        elif not self._has_rendered_snap and os.path.isfile(self.output_path):
            # 打开一个尚未结束的外部 .out 文件进行实时跟踪时，完成后同样允许自动打开最新结果
            if not snap.get("terminated") and not snap.get("error_terminated"):
                self._monitor_saw_running = True
        root_pid = self._proc.pid if running else None
        ext_watch = (
            (not self.is_inp)
            and (not self._ever_launched_local)
            and (not running)
            and (not snap.get("terminated"))
            and (not snap.get("error_terminated"))
        )
        need_res = running or ext_watch or self._active_tab == "resources" or not self._has_rendered_snap
        if need_res:
            self._sample_resources(root_pid, ext_watch)
        res = self._last_res

        self._sync_buttons()
        self._apply_task_mode(snap)
        if new_data or need_res or not self._has_rendered_snap:
            self._update_header_footer(snap, res, running)
        if new_data or not self._has_rendered_snap:
            vis = {self._active_tab} if self._has_rendered_snap else set(self._visible_nav_keys)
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
            if "tddft" in vis:
                self._update_tddft(snap)
            if "md" in vis:
                self._update_md(snap)
            if self._active_tab == "scf" or not self._has_rendered_snap:
                self._update_scf(snap)
        if need_res and (new_data or not self._has_rendered_snap):
            self.memory_plot.update_memory(snap.get("memory") or [], maxcore_mb=snap.get("maxcore_mb"))
        self._has_rendered_snap = True

        if self._active_tab == "log" and (new_data or self._log_last_len < 0):
            self._refresh_log(force=False)

        if self._live_sync and os.path.isfile(self.output_path):
            cur_sig = self._sync_signature(snap)
            sig_changed = new_data and cur_sig != self._last_synced_sig and any(cur_sig)
            now_m = time.monotonic()
            due = bool(snap.get("terminated") and cur_sig != self._last_synced_sig) or (now_m - self._last_live_sync_ts >= 1.2)
            if (sig_changed or self._live_sync_pending) and due:
                accepted = self._sync_to_main_viewer(
                    target_step=self._selected_opt_step,
                    live_banner=True,
                )
                if accepted is False:
                    self._live_sync_pending = True
                else:
                    self._live_sync_pending = False
                    self._last_synced_sig = cur_sig
                    self._last_live_sync_ts = now_m

        if not running and snap.get("terminated"):
            if self.is_inp and not self._2mkl_started:
                self._2mkl_started = True
                mode = settings.get("auto_molden", "molden")
                if mode:
                    run_in_background(
                        runner.run_orca_2mkl, (self.inp_path,), kwargs={"molden_mode": mode}
                    )
            if (
                self._monitor_saw_running
                and not self._auto_opened_out
                and os.path.isfile(self.output_path)
            ):
                self._auto_opened_out = True
                if self._on_sync_result is not None:
                    self._sync_to_main_viewer()
                elif self._on_open_result is not None:
                    self._open_in_main_viewer()

    def _update_header_footer(self, snap: dict, res: dict, running: bool) -> None:
        terminated = bool(snap.get("terminated"))
        err_term = bool(snap.get("error_terminated"))
        converged = bool(snap.get("converged"))

        elapsed_tag = ""
        if running and self._started_at is not None:
            elapsed_tag = f" {_fmt_elapsed(time.monotonic() - self._started_at)}"
        elif snap.get("total_run_time"):
            elapsed_tag = f" {_fmt_orca_runtime(snap['total_run_time'])}"

        # 顶栏语义状态（完成态采用柔和薄荷绿底栏微染 + 醒目精致翠绿完成胶囊，克制而不刻意）
        done_ok = False
        if running:
            dot, txt, fg, bg, bd = ("#18181B", f"运行中{elapsed_tag}", "#3F3F46", "#F4F5F7", "#E4E4E7")
        elif err_term:
            dot, txt, fg, bg, bd = ("#DC2626", "错误终止", "#C53030", "#FEF2F2", "#FECACA")
        elif terminated:
            done_ok = True
            done_lbl = tr("✓ 已完成") + elapsed_tag
            dot, txt, fg, bg, bd = (T.SUCCESS, done_lbl, T.SUCCESS_HOVER, T.SUCCESS_SOFT, "rgb(110, 231, 183)")
        elif converged:
            done_ok = True
            dot, txt, fg, bg, bd = (T.SUCCESS, tr("✓ 已收敛"), T.SUCCESS_HOVER, T.SUCCESS_SOFT, "rgb(110, 231, 183)")
        elif self.is_inp and not os.path.isfile(self.output_path):
            dot, txt, fg, bg, bd = ("#A1A1AA", "待启动", "#52525B", "#F4F5F7", "#E4E4E7")
        elif res.get("orca_alive"):
            dot, txt, fg, bg, bd = ("#18181B", "外部运行中", "#3F3F46", "#F4F5F7", "#E4E4E7")
        else:
            dot, txt, fg, bg, bd = ("#18181B", "监控中", "#3F3F46", "#F4F5F7", "#E4E4E7")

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
            parts.append(f"{meta['nprocs']}核")
        if meta.get("maxcore_mb"):
            parts.append(f"{meta['maxcore_mb']:.0f}MB/核")
        if res.get("orca_alive"):
            o_mb = float(res.get("orca_private_mb") or 0.0)
            dr = float(res.get("orca_disk_read_mb_s") or 0.0)
            dw = float(res.get("orca_disk_write_mb_s") or 0.0)
            dr_tot = float(res.get("orca_disk_read_total_mb") or 0.0)
            dw_tot = float(res.get("orca_disk_write_total_mb") or 0.0)
            parts.append(tr("内存 {m}").format(m=_fmt_mb(o_mb)))
            parts.append(
                tr("ORCA磁盘 读{r:.1f}/写{w:.1f} MB/s · 累计 {rt}/{wt}").format(
                    r=dr, w=dw, rt=_fmt_mb(dr_tot), wt=_fmt_mb(dw_tot),
                )
            )
        self._lbl_meta.setText(" · ".join(parts))
        self._set_footer_text(self._footer_raw_text)
        self._relayout_header()

    def _update_opt(self, snap: dict) -> None:
        cycles = snap.get("opt_cycles") or []
        energies = snap.get("energies") or []
        cyc_nums = [int(c["cycle"]) for c in cycles] if len(cycles) == len(energies) else None
        self.energy_plot.update_energies(energies, cycles=cyc_nums)

        for key, plt in self._opt_plots.items():
            plt.update_cycles(cycles)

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
            de_rel = (float(e_val) - ref_e) * _EH_TO_KCAL
            pts.append({
                "x": float(sid),
                "step": sid,
                "raw_eh": float(e_val),
                "label": lbl,
                "short_lbl": lbl,
                "is_ts": is_ts,
                "highlight": is_ts,
                "vline": "TS" if is_ts else None,
                "vline_color": COL_ROSE if is_ts else None,
                "marker_color": COL_ROSE if is_ts else (COL_BLUE if pt.get("direction") == "Forward" else COL_SLATE),
                "hover": f"{lbl} ({pt.get('direction', '')}) · {float(e_val):.6f} Eh · {de_rel:+.2f} kcal/mol",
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
                de_rel = (float(pt["raw_eh"]) - ref_e) * _EH_TO_KCAL
                vals = [
                    pt["label"],
                    d_str,
                    str(raw.get("step", sid)),
                    f"{de_rel:+.2f}",
                    f"{float(pt['raw_eh']):.6f}",
                    _fmt_val(raw.get("max_grad")),
                ]
                for c_i, text in enumerate(vals):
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
        if sel is not None:
            got = self._irc_energy_plot.value_at_step(sel)
            if got is not None:
                pt, yv = got
                lbl = pt.get("label") or f"#{sel}"
                self._card_irc_e.set_readout(f"{lbl}  {float(pt['raw_eh']):.6f} Eh", "blue", sub=f"Rel {yv:+.2f}")
        else:
            ts_e = irc.get("ts_energy")
            es = [float(p["energy"]) for p in path if p.get("energy") is not None]
            if ts_e is not None and es:
                bar_fwd = (ts_e - fwd[-1]["energy"]) * _EH_TO_KCAL if fwd and fwd[-1].get("energy") is not None else None
                bar_bwd = (ts_e - bwd[-1]["energy"]) * _EH_TO_KCAL if bwd and bwd[-1].get("energy") is not None else None
                if bar_fwd is not None and bar_bwd is not None:
                    sub = tr("正向 {f:+.2f} · 反向 {r:+.2f}").format(f=bar_fwd, r=bar_bwd)
                else:
                    sub = tr("最高能垒 {b:+.2f} kcal/mol").format(b=(max(es) - min(es)) * _EH_TO_KCAL)
                self._card_irc_e.set_readout(f"TS {ts_e:.6f} Eh", "blue", sub=sub)
            elif es:
                span = (max(es) - min(es)) * _EH_TO_KCAL
                self._card_irc_e.set_readout(f"{es[-1]:.6f} Eh", "blue", sub=tr("跨度 {span:.2f} kcal/mol").format(span=span))

        conv = bool(irc.get("converged"))
        last_g = next((p for p in reversed(path) if p.get("max_grad") is not None), None)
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

        use_int = all(s.get("coord_val") is None for s in steps)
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
            de_rel = (float(e_val) - ref_e) * _EH_TO_KCAL
            cv_txt = f"{cv:.4g}" if isinstance(cv, (int, float)) else f"#{step_no}"
            conv = bool(s.get("converged", True))
            pts.append({
                "x": xv,
                "step": step_no,
                "raw_eh": float(e_val),
                "label": f"Step {step_no} ({cv_txt})",
                "short_lbl": cv_txt,
                "marker_color": COL_EMERALD if conv else COL_AMBER,
                "hover": f"Scan #{step_no} ({coord_lbl}={cv_txt}) · {float(e_val):.6f} Eh · {de_rel:+.2f} kcal/mol",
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
                de_txt = f"{(float(e_val) - ref_e) * _EH_TO_KCAL:+.2f}" if e_val is not None else "—"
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
        self._card_scan_sub.set_unit("Eh/Bohr")
        by_step = sd.get("opt_cycles_by_step") or {}
        if not by_step:
            self._scan_opt_plot.set_metrics([])
            return
        target = self._selected_scan_step if (self._selected_scan_step in by_step) else max(by_step.keys())
        cycs = by_step.get(target) or []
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
        es = [float(s["energy"]) for s in steps if s.get("energy") is not None]
        if self._selected_scan_step is not None:
            got = self._scan_pes_plot.value_at_step(self._selected_scan_step)
            if got is not None:
                pt, yv = got
                self._card_scan_pes.set_readout(f"#{self._selected_scan_step}  {float(pt['raw_eh']):.6f} Eh", "blue", sub=f"Rel {yv:+.2f}")
        elif es:
            span = (max(es) - min(es)) * _EH_TO_KCAL
            self._card_scan_pes.set_readout(f"{es[-1]:.6f} Eh", "blue", sub=tr("跨度 {span:.2f} kcal/mol").format(span=span))

        if mode == "rigid":
            iters = [int(s.get("scf_iters") or 0) for s in steps]
            self._card_scan_sub.set_readout(f"{iters[-1]} SCF", "blue", sub=tr("最高 {m} 轮").format(m=max(iters)) if iters else "")
        else:
            by_step = sd.get("opt_cycles_by_step") or {}
            if by_step:
                target = self._selected_scan_step if (self._selected_scan_step in by_step) else max(by_step.keys())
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

        use_int = all(im.get("dist") is None for im in images)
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
            de_rel = (float(e_val) - ref_e) * _EH_TO_KCAL
            pts.append({
                "x": xv,
                "step": im_no,
                "raw_eh": float(e_val),
                "label": lbl,
                "short_lbl": lbl,
                "is_ts": is_ts,
                "highlight": is_ts,
                "vline": lbl if is_ts else None,
                "vline_color": COL_ROSE if is_ts else None,
                "marker_color": COL_ROSE if is_ts else (COL_BLUE if idx_i in (0, len(images) - 1) else T.ACCENT),
                "hover": f"{lbl} · {float(e_val):.6f} Eh · {de_rel:+.2f} kcal/mol",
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
                de_rel = (float(e_val) - ref_e) * _EH_TO_KCAL if e_val is not None else None
                vals = [
                    lbl,
                    f"{dist:.3f}" if isinstance(dist, (int, float)) else "—",
                    f"{de_rel:+.2f}" if de_rel is not None else "—",
                    f"{float(e_val):.6f}" if e_val is not None else "—",
                    _fmt_val(im.get("max_fp")),
                ]
                for c_i, text in enumerate(vals):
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
        if len(es) >= 2:
            e_max = max(es)
            fwd_b = (e_max - es[0]) * _EH_TO_KCAL
            rev_b = (e_max - es[-1]) * _EH_TO_KCAL
            hei_idx = max(range(len(images)), key=lambda i: images[i].get("energy") or -1e99)
            self._card_neb_mep.set_readout(
                f"Ea+ {fwd_b:.2f} kcal/mol",
                "blue",
                sub=tr("前垒 {f:.2f} · 逆垒 {r:.2f} kcal/mol").format(f=fwd_b, r=rev_b),
            )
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

    def _update_freq(self, snap: dict) -> None:
        fq = snap.get("freq") or {}
        vals = fq.get("frequencies") or []
        peaks = fq.get("ir_peaks") or []
        nf_done = int(fq.get("numfreq_done") or 0)
        nf_tot = int(fq.get("numfreq_total") or 0)

        sticks: list[dict] = []
        if peaks:
            for pk in peaks:
                fv = float(pk.get("freq") or 0.0)
                inten = float(pk.get("int_km") or 0.0)
                is_imag = fv < -0.5
                sticks.append({
                    "x": fv,
                    "y": inten,
                    "color": COL_ROSE if is_imag else COL_BLUE,
                    "hover": f"Mode {pk.get('mode', '?')} · {fv:.1f} cm⁻¹ · IR {inten:.2f} km/mol",
                })
        elif vals:
            for idx_v, fv in enumerate(vals, 1):
                is_imag = float(fv) < -0.5
                sticks.append({
                    "x": float(fv),
                    "y": 1.0,
                    "color": COL_ROSE if is_imag else COL_BLUE,
                    "hover": f"Mode {idx_v} · {float(fv):.1f} cm⁻¹",
                })
        self._freq_ir_plot.set_sticks(sticks)

        rows_src = peaks if peaks else [{"mode": i, "freq": f, "int_km": None} for i, f in enumerate(vals, 1)]
        self._freq_table.setUpdatesEnabled(False)
        try:
            self._freq_table.setRowCount(len(rows_src))
            mono = _ui_font(8.3, mono=True)
            for r_i, item in enumerate(rows_src):
                fv = float(item.get("freq") or 0.0)
                ikm = item.get("int_km")
                if fv < -0.5:
                    st_lbl, st_col = tr("虚频"), COL_ROSE
                elif abs(fv) < 1.0:
                    st_lbl, st_col = tr("平转"), COL_SLATE
                else:
                    st_lbl, st_col = tr("实频"), COL_EMERALD
                cells = [
                    str(item.get("mode", r_i + 1)),
                    f"{fv:.2f}",
                    f"{float(ikm):.2f}" if ikm is not None else "—",
                    st_lbl,
                ]
                for c_i, text in enumerate(cells):
                    it = QTableWidgetItem(text)
                    if c_i in (0, 1, 2):
                        it.setFont(mono)
                    if c_i == 3 or fv < -0.5:
                        it.setForeground(QColor(st_col))
                    self._freq_table.setItem(r_i, c_i, it)
        finally:
            self._freq_table.setUpdatesEnabled(True)

        imag_cnt = int(fq.get("imaginary") or 0)
        if rows_src:
            max_pk = max(peaks, key=lambda p: float(p.get("int_km") or 0.0)) if peaks else None
            self._card_freq_ir.set_readout(
                tr("{n} 个模态").format(n=len(rows_src)),
                "warn" if imag_cnt > 0 else "ok",
                badge=tr("{m} 个虚频").format(m=imag_cnt) if imag_cnt > 0 else tr("无虚频"),
                sub=tr("最高峰 {f:.1f} cm⁻¹").format(f=float(max_pk["freq"])) if max_pk else "",
            )
            self._card_freq_tbl.set_readout(tr("{n} 个模态").format(n=len(rows_src)), "neutral")
        elif nf_tot > 0:
            msg = tr("数值频率进度 {d}/{t}").format(d=nf_done, t=nf_tot)
            self._card_freq_ir.set_readout(msg, "blue", badge=tr("进行中"))
            self._card_freq_tbl.set_readout(msg, "blue")
        else:
            self._card_freq_ir.set_readout("—")
            self._card_freq_tbl.set_readout("—")

    def _update_tddft(self, snap: dict) -> None:
        states = snap.get("tddft") or []
        use_ev = self._tddft_unit == "ev"
        sticks: list[dict] = []
        for st in states:
            xv = st.get("energy_ev") if use_ev else st.get("wavelength_nm")
            fosc = st.get("fosc")
            if xv is None or fosc is None:
                continue
            sticks.append({
                "x": float(xv),
                "y": float(fosc),
                "color": COL_INDIGO,
                "hover": f"S{st['state']} · {float(st.get('wavelength_nm') or 0):.1f} nm ({float(st.get('energy_ev') or 0):.3f} eV) · f = {float(fosc):.4f}",
            })
        self._tddft_uv_plot.set_sticks(sticks)

        self._tddft_table.setUpdatesEnabled(False)
        try:
            self._tddft_table.setRowCount(len(states))
            mono = _ui_font(8.3, mono=True)
            for r_i, st in enumerate(states):
                ev = st.get("energy_ev")
                wl = st.get("wavelength_nm")
                fosc = st.get("fosc")
                cells = [
                    f"S{st['state']}",
                    f"{float(ev):.4f}" if ev is not None else "—",
                    f"{float(wl):.2f}" if wl is not None else "—",
                    f"{float(fosc):.5f}" if fosc is not None else "—",
                ]
                for c_i, text in enumerate(cells):
                    it = QTableWidgetItem(text)
                    if c_i in (1, 2, 3):
                        it.setFont(mono)
                    self._tddft_table.setItem(r_i, c_i, it)
        finally:
            self._tddft_table.setUpdatesEnabled(True)

        with_f = [st for st in states if st.get("fosc") is not None and st.get("wavelength_nm") is not None]
        if with_f:
            strongest = max(with_f, key=lambda s: float(s["fosc"]))
            self._card_tddft_uv.set_readout(
                tr("共 {n} 态").format(n=len(states)),
                "blue",
                sub=tr("最强峰 {wl:.1f} nm").format(wl=float(strongest["wavelength_nm"])),
            )
            self._card_tddft_tbl.set_readout(
                tr("主跃迁 S0 → S{st}").format(st=strongest["state"]),
                "neutral",
                sub=f"f = {float(strongest['fosc']):.4f}",
            )
        elif states:
            self._card_tddft_uv.set_readout(tr("共 {n} 态").format(n=len(states)), "blue")
            self._card_tddft_tbl.set_readout(tr("共 {n} 态").format(n=len(states)), "neutral")
        else:
            self._card_tddft_uv.set_readout("—")
            self._card_tddft_tbl.set_readout("—")

    def _update_md(self, snap: dict) -> None:
        md = snap.get("md_data") or {}
        steps = md.get("steps") or []
        pts_etot: list[dict] = []
        pts_epot: list[dict] = []
        pts_temp: list[dict] = []
        pts_ekin: list[dict] = []

        for idx_i, s in enumerate(steps, 1):
            t_fs = float(s.get("time_fs") if s.get("time_fs") is not None else idx_i)
            st_no = int(s.get("step", idx_i))
            if s.get("e_tot") is not None:
                pts_etot.append({"x": t_fs, "step": st_no, "raw_eh": float(s["e_tot"]), "label": f"{t_fs:.1f} fs"})
            if s.get("e_pot") is not None:
                pts_epot.append({"x": t_fs, "step": st_no, "raw_eh": float(s["e_pot"]), "label": f"{t_fs:.1f} fs"})
            if s.get("temp_k") is not None:
                pts_temp.append({"x": t_fs, "step": st_no, "y": float(s["temp_k"]), "label": f"{t_fs:.1f} fs", "marker_color": COL_AMBER})
            if s.get("e_kin") is not None:
                pts_ekin.append({"x": t_fs, "step": st_no, "raw_eh": float(s["e_kin"]), "label": f"{t_fs:.1f} fs", "marker_color": COL_TEAL})

        self._md_etot_plot.set_profile(pts_etot, series_name="Etot", val_label="Etot", ref_mode="first", x_integer=False)
        self._md_epot_plot.set_profile(pts_epot, series_name="Epot", val_label="Epot", ref_mode="first", x_integer=False)
        self._md_temp_plot.set_profile(pts_temp, series_name="T", val_label="T (K)", x_integer=False)
        self._md_ekin_plot.set_profile(pts_ekin, series_name="Ekin", val_label="Ekin", ref_mode="first", x_integer=False)
        self._refresh_md_readouts(snap)

    def _refresh_md_readouts(self, snap: dict) -> None:
        md = snap.get("md_data") or {}
        steps = md.get("steps") or []
        if not steps:
            for c in (self._card_md_etot, self._card_md_epot, self._card_md_temp, self._card_md_ekin):
                c.set_readout("—")
            return
        last = steps[-1]
        planned = md.get("planned_steps")
        cnt_sub = f"Step {last.get('step', len(steps))}" + (f" / {planned}" if planned else "")
        if last.get("e_tot") is not None:
            self._card_md_etot.set_readout(f"{float(last['e_tot']):.6f} Eh", "blue", sub=cnt_sub)
        if last.get("e_pot") is not None:
            self._card_md_epot.set_readout(f"{float(last['e_pot']):.6f} Eh", "neutral")
        temps = [float(s["temp_k"]) for s in steps if s.get("temp_k") is not None]
        if temps:
            mean_t = sum(temps) / len(temps)
            self._card_md_temp.set_readout(f"{temps[-1]:.1f} K", "warn", sub=tr("均值 {t:.1f} K").format(t=mean_t))
        if last.get("e_kin") is not None:
            self._card_md_ekin.set_readout(f"{float(last['e_kin']):.6f} Eh", "neutral")

    def _refresh_opt_readouts(self, snap: dict) -> None:
        energies = snap.get("energies") or []
        sel = self._selected_opt_step

        if sel is not None:
            ev = self.energy_plot.value_at_step(sel)
            if ev is not None:
                e, de_k = ev
                sub = f"较上步 {de_k:+.2f} kcal/mol" if de_k is not None else "起始构型"
                self._card_energy.set_readout(f"#{sel}  {e:.6f} Eh", "blue", sub=sub)
            elif energies:
                self._card_energy.set_readout(f"#{len(energies)}  {energies[-1]:.6f} Eh", "blue")
            else:
                self._card_energy.set_readout("—")
        elif energies:
            last_step = self.energy_plot._cycles[-1] if self.energy_plot._cycles else len(energies)
            ev = self.energy_plot.value_at_step(last_step)
            sub = (
                f"较上步 {ev[1]:+.2f} kcal/mol"
                if (ev is not None and ev[1] is not None)
                else f"共 {len(energies)} 步"
            )
            self._card_energy.set_readout(f"#{last_step}  {energies[-1]:.6f} Eh", "blue", sub=sub)
        else:
            self._card_energy.set_readout("—")

        cycles = snap.get("opt_cycles") or []
        for key, plt in self._opt_plots.items():
            card = self._opt_cards[key]
            if sel is not None:
                v = plt.value_at_step(sel)
                if v is not None:
                    val, tol, ok = v
                    card.set_readout(
                        _fmt_val(val),
                        "ok" if ok else "warn",
                        badge=("YES" if ok else "NO"),
                        sub=f"阈值 {tol:.1e}",
                    )
                    continue
            latest = None
            for c in reversed(cycles):
                info = (c.get("criteria") or {}).get(key)
                if info and info.get("value") is not None:
                    latest = info
                    break
            if latest is not None:
                ok = bool(latest.get("converged"))
                tol = latest.get("tol")
                sub = f"阈值 {tol:.1e}" if tol is not None else ""
                card.set_readout(
                    _fmt_val(latest["value"]),
                    "ok" if ok else "warn",
                    badge=("YES" if ok else "NO"),
                    sub=sub,
                )
            else:
                card.set_readout("—")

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
                badge=("已收敛" if conv else f"Iter {last['iter']}"),
                sub=f"共 {len(rows)} 步 · {algo}",
            )
            tol_e = blk_tols.get("tol_e")
            de_sub = f"Iter {last['iter']} · 阈值 {tol_e:.0e}" if tol_e else f"Iter {last['iter']}"
            self._card_scf_de.set_readout(
                _fmt_val(last.get("delta_e")),
                "blue",
                sub=de_sub,
            )
            self._card_scf_dp.set_readout(
                f"RMS {_fmt_val(last.get('rms_dp'))}",
                "neutral",
                sub=(f"Max {_fmt_val(last.get('max_dp'))}" if last.get("max_dp") is not None else ""),
            )
            is_diis = last.get("diis_err") is not None
            res_lbl = "DIISErr" if is_diis else "MaxGrad"
            res_val = last.get("diis_err") if is_diis else last.get("max_grad")
            res_tol = blk_tols.get("tol_diis" if is_diis else "tol_grad")
            res_sub = f"{res_lbl} · 阈值 {res_tol:.0e}" if res_tol else res_lbl
            self._card_scf_res.set_readout(
                _fmt_val(res_val),
                "neutral",
                sub=res_sub,
            )

    def _update_resources(self, snap: dict, res: dict, *, update_memory: bool = True) -> None:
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

        self._cpu_plot.append_point(t, h_cpu, o_cpu)
        self._mem_plot.set_budget(meta.get("maxcore_mb"), meta.get("nprocs"))
        self._mem_plot.append_point(t, h_ram, o_mb)
        self._scr_plot.append_point(t, disk_r, disk_w, disk_r_tot, disk_w_tot)

        self._card_cpu.set_readout(
            f"{h_cpu:.0f}%",
            "blue" if res.get("orca_alive") else "neutral",
            sub=f"ORCA {res.get('orca_cpu_pct', 0.0):.0f}%",
        )
        self._card_mem.set_readout(
            f"{h_ram:.0f}%",
            "blue" if res.get("orca_alive") else "neutral",
            sub=(
                f"ORCA {_fmt_mb(o_mb)}"
                if res.get("orca_alive")
                else f"{res.get('host_ram_used_gb', 0.0):.1f} / {res.get('host_ram_total_gb', 0.0):.0f} GB"
            ),
        )
        self._card_scr.set_readout(
            tr("读 {r:.2f} / 写 {w:.2f}").format(r=disk_r, w=disk_w),
            "blue" if (disk_r > 0.01 or disk_w > 0.01 or disk_r_tot > 0.01 or disk_w_tot > 0.01) else "neutral",
            sub=tr("累计 读 {rt} / 写 {wt}").format(
                rt=_fmt_mb(disk_r_tot), wt=_fmt_mb(disk_w_tot),
            ),
        )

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
                    f"{pr['cpu_pct']:.1f}%",
                    f"{pr.get('disk_read_mb_s', 0.0):.2f}",
                    f"{pr.get('disk_write_mb_s', 0.0):.2f}",
                    f"{pr.get('disk_read_total_mb', 0.0):.1f}",
                    f"{pr.get('disk_write_total_mb', 0.0):.1f}",
                ]
                for c_i, text in enumerate(vals):
                    it = QTableWidgetItem(text)
                    if c_i != 1:
                        it.setFont(mono)
                    self._proc_table.setItem(r_i, c_i, it)
        finally:
            self._proc_table.setUpdatesEnabled(True)

        peak_m = snap.get("memory_mb")
        if procs:
            self._card_mod.set_readout(f"{len(procs)} 进程", "blue", sub=_fmt_mb(o_mb))
        elif peak_m is not None:
            self._card_mod.set_readout(_fmt_mb(peak_m), "neutral", sub="模块峰值")
        else:
            self._card_mod.set_readout("—")

    def _refresh_log(self, *, force: bool = False) -> None:
        if force:
            self._log_request += 1
        if self._reading is self._monitor:
            self._log_last_len = -1
            return
        delta_text, cur_len, was_reset = self._monitor.consume_log_delta()
        if was_reset:
            self._log_request += 1
        if not force and not was_reset and cur_len == self._log_last_len:
            return
        self._log_last_len = cur_len

        query = self._log_search.text().strip().lower() if hasattr(self, "_log_search") else ""
        sb = self._log_view.verticalScrollBar()
        old_val = sb.value()
        at_bottom = old_val >= sb.maximum() - 4

        # 无筛选且未重置时：配合 setMaximumBlockCount(4000) 始终走 O(ΔN) 增量游标追加（彻底移除 4500 行上限）
        can_append = (
            not force
            and not was_reset
            and self._log_mode == "all"
            and not query
            and self._log_rendered_mode == "all"
            and not self._log_rendered_query
            and self._log_appended_chars > 0
            and len(delta_text) > 0
        )
        if can_append:
            if len(delta_text) > 200_000:
                tail_lines = delta_text[-280_000:].splitlines()[-4000:]
                self._log_view.setPlainText("\n".join(tail_lines))
            else:
                cur = QTextCursor(self._log_view.document())
                cur.movePosition(QTextCursor.MoveOperation.End)
                cur.insertText(delta_text)
            self._log_appended_chars = cur_len
            if self._chk_autoscroll.isChecked() and at_bottom:
                self._scroll_log_bottom()
            else:
                sb.setValue(min(old_val, sb.maximum()))
            return

        if (query or self._log_mode != "all") and cur_len > 512_000:
            self._search_history(query)
            return
        full_text = self._monitor.tail_text
        if self._log_mode == "all" and not query:
            tail_src = full_text[-512_000:] if len(full_text) > 512_000 else full_text
            lines = tail_src.splitlines()
            if len(full_text) > 512_000 and len(lines) > 1:
                lines = lines[1:]
            if len(lines) > 4000:
                shown = "\n".join(lines[-4000:])
            else:
                shown = tail_src if len(full_text) <= 512_000 else "\n".join(lines)
        else:
            out_lines: list[str] = []
            for ln in full_text.splitlines():
                if self._log_mode == "key" and not _KEY_LOG_RE.search(ln):
                    continue
                if self._log_mode == "alert" and not _ALERT_LOG_RE.search(ln):
                    continue
                if query and query not in ln.lower():
                    continue
                out_lines.append(ln)
            if len(out_lines) > 4000:
                out_lines = out_lines[-4000:]
            shown = "\n".join(out_lines)

        self._log_view.setPlainText(shown)
        self._log_rendered_mode = self._log_mode
        self._log_rendered_query = query
        self._log_appended_chars = len(full_text) if (self._log_mode == "all" and not query) else 0
        if self._chk_autoscroll.isChecked() and (at_bottom or force):
            self._scroll_log_bottom()
        else:
            sb.setValue(min(old_val, sb.maximum()))

    def _search_history(self, query):
        """Stream the original file on demand, never queue a scan per keystroke."""
        from collections import deque
        if self._search_active:
            self._search_again = True
            return
        self._search_again = False
        self._search_active = True
        monitor, token = self._monitor, self._log_request
        encoding = monitor._encoding or "utf-8"
        end = monitor.offset
        pattern = {"key": _KEY_LOG_RE, "alert": _ALERT_LOG_RE}.get(self._log_mode)

        def scan():
            matches = deque(maxlen=4000)
            with open(monitor.path, encoding=encoding, errors="replace") as stream:
                while stream.tell() < end:
                    line = stream.readline()
                    if not line or token != self._log_request or self._closed:
                        break
                    if pattern and not pattern.search(line):
                        continue
                    if not query or query in line.lower():
                        matches.append(line.rstrip())
            return "\n".join(matches)

        def ready(shown, err):
            self._search_active = False
            from shiboken6 import isValid
            if self._closed or not isValid(self):
                return
            if token != self._log_request:
                self._refresh_log(force=True)
            elif err is None:
                self._log_appended_chars = 0
                self._log_view.setPlainText(shown)
                if self._chk_autoscroll.isChecked():
                    self._scroll_log_bottom()

                if self._search_again:
                    self._refresh_log(force=True)

        run_in_background(scan, on_done=ready)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._closed = False
        self._relayout_header()
        if getattr(self, "_footer_raw_text", ""):
            QTimer.singleShot(0, lambda: self._set_footer_text(self._footer_raw_text))
        if hasattr(self, "_timer") and not self._timer.isActive():
            self._tick()
            self._timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout_header()
        if hasattr(self, "_lbl_hover"):
            self._set_footer_text(self._footer_raw_text)

    def closeEvent(self, event) -> None:
        if (
            self._is_running()
            and self.isVisible()
            and os.environ.get("QT_QPA_PLATFORM") != "offscreen"
        ):
            box = QMessageBox(self)
            box.setWindowTitle("作业仍在运行")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("当前 ORCA 计算尚未结束，关闭监控窗口前请选择处理方式：")
            btn_bg = box.addButton("保持后台运行", QMessageBox.ButtonRole.AcceptRole)
            btn_stop = box.addButton("终止计算并关闭", QMessageBox.ButtonRole.DestructiveRole)
            btn_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(btn_bg)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_cancel:
                event.ignore()
                return
            if clicked is btn_stop:
                self.stop_orca()
        self._closed = True
        self._timer.stop()
        if self._sampling is not self._res_mon:
            self._res_mon.close()
        super().closeEvent(event)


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
