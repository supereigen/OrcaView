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
    OptMetricPlot, ResourceLinePlot, ScfSinglePlot, make_nav_icon,
)
from .parser import OutMonitor, extract_route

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
        self._monitor = OutMonitor(self.output_path)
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

        # 默认永远进入第一个「几何优化」视图
        self._active_tab = "opt"
        self._selected_opt_step: int | None = None
        self._scf_block_idx: int | None = None
        self._log_mode = "all"
        self._log_last_len = -1
        self._log_rendered_mode = ""
        self._log_rendered_query = ""
        self._log_appended_chars = 0
        self._footer_raw_text = "点击优化点锁定该步并同步 SCF · ←/→ 切步 · 滚轮缩放 · 双击复位"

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
        self._switch_view("opt")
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
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=lambda: self.select_opt_step(None))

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
        self._hdr_left_wrap.setStyleSheet("background: transparent; border: none;")
        left_v = QVBoxLayout(self._hdr_left_wrap)
        left_v.setContentsMargins(0, 0, 0, 0)
        left_v.setSpacing(0)
        self._hdr_left_v = left_v

        self._hdr_top_wrap = QWidget(self._hdr_left_wrap)
        self._hdr_top_wrap.setStyleSheet("background: transparent; border: none;")
        top_row = QHBoxLayout(self._hdr_top_wrap)
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)
        self._hdr_top_row = top_row

        self._status_dot = QLabel("", self._hdr_top_wrap)
        self._status_dot.setFixedSize(7, 7)
        self._status_dot.setStyleSheet("background: #18181B; border: none; border-radius: 3px;")
        top_row.addWidget(self._status_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self._lbl_job_name = QLabel(self._full_job_name, self._hdr_top_wrap)
        self._lbl_job_name.setFont(_ui_font(9.8, bold=True))
        self._lbl_job_name.setToolTip(self._full_job_name)
        self._lbl_job_name.setStyleSheet("color: #111827; background: transparent; border: none;")
        top_row.addWidget(self._lbl_job_name, 0, Qt.AlignmentFlag.AlignVCenter)

        self._badges_bar = QWidget(self._hdr_top_wrap)
        self._badges_bar.setStyleSheet("background: transparent; border: none;")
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
        self._hdr_sub_wrap.setStyleSheet("background: transparent; border: none;")
        sub_row = QHBoxLayout(self._hdr_sub_wrap)
        sub_row.setContentsMargins(15, 0, 0, 0)
        sub_row.setSpacing(6)
        sub_row.addStretch(1)
        self._hdr_sub_row = sub_row
        self._hdr_sub_wrap.hide()
        left_v.addWidget(self._hdr_sub_wrap)

        hl.addWidget(self._hdr_left_wrap, 0, Qt.AlignmentFlag.AlignVCenter)
        hl.addStretch(1)

        # 中部：浅雾灰凹槽分段导航（固定不裁剪尺寸策略，确保四个标签文字始终完整显示）
        nav_track = QFrame(hdr)
        nav_track.setObjectName("jmNavTrack")
        nav_track.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._nav_track = nav_track
        nl = QHBoxLayout(nav_track)
        nl.setContentsMargins(3, 3, 3, 3)
        nl.setSpacing(2)

        self._nav_btns: dict[str, QPushButton] = {}
        for idx, (key, title) in enumerate((
            ("opt", "几何优化"),
            ("scf", "SCF 迭代"),
            ("resources", "资源监控"),
            ("log", "实时日志"),
        )):
            btn = QPushButton(title, nav_track)
            btn.setObjectName("jmNavBtn")
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setIcon(make_nav_icon(key, "#18181B" if idx == 0 else "#9CA3AF", 13))
            btn.setIconSize(QSize(13, 13))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._switch_view(k))
            nl.addWidget(btn)
            self._nav_btns[key] = btn
        hl.addWidget(nav_track, 0, Qt.AlignmentFlag.AlignVCenter)

        hl.addStretch(1)

        # 右侧：统一细发丝边框单色线稿按钮组（固定不挤压尺寸）
        right_wrap = QWidget(hdr)
        right_wrap.setStyleSheet("background: transparent; border: none;")
        right_wrap.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._hdr_right_wrap = right_wrap
        rl = QHBoxLayout(right_wrap)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(7)
        self._hdr_right_layout = rl

        self.btn_start = QPushButton("启动", right_wrap)
        self.btn_start.setObjectName("jmPrimaryBtn")
        self.btn_start.setIconSize(QSize(12, 12))
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.clicked.connect(lambda: self.start_orca())
        rl.addWidget(self.btn_start)

        self.btn_stop = QPushButton("停止", right_wrap)
        self.btn_stop.setObjectName("jmDangerBtn")
        self.btn_stop.setIconSize(QSize(11, 11))
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop.clicked.connect(self._confirm_stop)
        rl.addWidget(self.btn_stop)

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
        targets = [*self._nav_btns.values(), self.btn_start, self.btn_stop, self.btn_open_3d, self.btn_sync]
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
        if self._active_tab != "opt":
            return
        steps = self._available_opt_steps()
        if not steps:
            return
        if self._selected_opt_step is None:
            target = steps[-1] if delta < 0 else steps[0]
        else:
            try:
                pos = steps.index(self._selected_opt_step)
            except ValueError:
                pos = len(steps) - 1
            pos = max(0, min(len(steps) - 1, pos + delta))
            target = steps[pos]
        self.select_opt_step(target)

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

    def _update_selected_footer(self, snap: dict) -> None:
        if self._selected_opt_step is None:
            self._set_footer_text("点击优化点锁定该步并同步 SCF · ←/→ 切步 · 滚轮缩放 · 双击复位")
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

    def _on_chart_hover_text(self, text: str) -> None:
        if text:
            self._set_footer_text(text)
        elif self._selected_opt_step is not None and self._last_snap:
            self._update_selected_footer(self._last_snap)

    # ------------------------------------------------------------ 视图切换与辅助

    def _switch_view(self, key: str) -> None:
        if key not in self._view_index:
            return
        self._active_tab = key
        for k, btn in self._nav_btns.items():
            active = k == key
            btn.setChecked(active)
            btn.setIcon(make_nav_icon(k, "#18181B" if active else "#9CA3AF", 13))
        self._stack.setCurrentIndex(self._view_index[key])
        if key == "log":
            self._refresh_log(force=True)
        elif key == "scf" and self._last_snap:
            self._update_scf(self._last_snap)
        elif key == "resources" and self._last_snap:
            running = self._is_running()
            root_pid = self._proc.pid if running else None
            ext_watch = (not running) and (not self._last_snap.get("terminated")) and (not self._last_snap.get("error_terminated"))
            res = self._res_mon.sample(root_pid=root_pid, monitor_external_orca=ext_watch)
            self._last_res = res
            self._update_resources(self._last_snap, res, update_memory=True)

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
                cur_sig = (
                    len(snap.get("opt_cycles") or []),
                    int(snap.get("n_energy") or 0),
                    bool(snap.get("terminated")),
                )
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
                return extract_route(fh.read(4096))
        except OSError:
            return None

    # ------------------------------------------------------------ ORCA 进程启停

    def _is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _sync_buttons(self) -> None:
        running = self._is_running()
        can_start = self.is_inp and (not running) and os.path.isfile(self.inp_path)
        self.btn_start.setEnabled(can_start)
        self.btn_start.setIcon(make_nav_icon("play", "#18181B" if can_start else "#A1A1AA", 12))

        self.btn_stop.setEnabled(running)
        self.btn_stop.setIcon(make_nav_icon("stop", "#C53030" if running else "#A1A1AA", 11))

        if hasattr(self, "btn_open_3d"):
            can_open = os.path.isfile(self.output_path)
            self.btn_open_3d.setEnabled(can_open)
            self.btn_open_3d.setIcon(make_nav_icon("cube", "#27272A" if can_open else "#A1A1AA", 13))
        if hasattr(self, "btn_sync"):
            can_sync = os.path.isfile(self.output_path) or self.is_inp
            self.btn_sync.setEnabled(can_sync)
            sync_col = T.SUCCESS_HOVER if (can_sync and self._live_sync) else ("#27272A" if can_sync else "#A1A1AA")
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
            self._res_mon.reset_io_totals(job_handle=jh)
            self._cpu_plot.reset_series()
            self._mem_plot.reset_series()
            self._scr_plot.reset_series()
            self._monitor.reset()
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

    def _tick(self) -> None:
        new_data = self._monitor.read_new()
        snap = self._monitor.snapshot(task_hint=self._task_hint, include_details=False)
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
            res = self._res_mon.sample(root_pid=root_pid, monitor_external_orca=ext_watch)
            self._last_res = res
        else:
            res = self._last_res

        self._sync_buttons()
        if new_data or need_res or not self._has_rendered_snap:
            self._update_header_footer(snap, res, running)
        if new_data or not self._has_rendered_snap:
            self._update_opt(snap)
            self._update_scf(snap)
        if need_res:
            self._update_resources(snap, res, update_memory=(new_data or not self._has_rendered_snap))
        self._has_rendered_snap = True

        if self._active_tab == "log" and new_data:
            self._refresh_log(force=False)

        if self._live_sync and os.path.isfile(self.output_path):
            cur_sig = (
                len(snap.get("opt_cycles") or []),
                int(snap.get("n_energy") or 0),
                bool(snap.get("terminated")),
            )
            sig_changed = (new_data and cur_sig != self._last_synced_sig and (cur_sig[0] > 0 or cur_sig[1] > 0 or cur_sig[2]))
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
        delta_text, cur_len, was_reset = self._monitor.consume_log_delta()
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

        full_text = self._monitor.text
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

    def showEvent(self, event) -> None:
        super().showEvent(event)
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
        self._timer.stop()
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
