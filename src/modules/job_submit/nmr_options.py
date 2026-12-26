"""Nuclear-spin coupling requests. The visible atom numbers are one-based."""

from __future__ import annotations

import math
import re
from itertools import combinations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import ui_tokens as T
from core.i18n import tr

BLOCK = re.compile(r"(?ims)^[ \t]*%eprnmr\b.*?^[ \t]*end\b[ \t]*;?[ \t]*$")
_NUC = re.compile(
    r"nuclei\s*=\s*all\s+([a-z]{1,2})\s*\{\s*shift\s*,\s*ssall"
    r"(?:\s*,\s*ist\s*=\s*(\d+))?\s*\}\s*;?",
    re.IGNORECASE,
)
_MASS = {"H": 1, "C": 13, "F": 19, "P": 31}
_PAIR = re.compile(r"\{\s*(\d+)\s+(\d+)\s*\}")


def parse_pairs(text, symbols, selected):
    if not text.strip():
        return ()
    pairs = []
    for part in re.split("[,;，；]", text):
        m = re.fullmatch(r"\s*(\d{1,7})\s*[-:–]\s*(\d{1,7})\s*", part)
        if m:
            a, b = sorted((int(m[1]) - 1, int(m[2]) - 1))
            if (
                0 <= a < b < len(symbols)
                and symbols[a] in selected
                and symbols[b] in selected
            ):
                if (a, b) not in pairs:
                    pairs.append((a, b))
                continue
        raise ValueError(tr("核对格式为 1-2, 2-3。请检查原子编号和所选核种。"))
    return tuple(pairs)


def request(selected, pairs, cutoff):
    result = ["%eprnmr"]
    for symbol in selected:
        isotope = f", ist={_MASS[symbol]}" if symbol in _MASS else ""
        result.append(f"  Nuclei = all {symbol} {{ shift, ssall{isotope} }}")
    if pairs:
        result.append(
            "  SpinSpinAtomPairs " + " ".join(f"{{{a} {b}}}" for a, b in pairs)
        )
    return "\n".join([*result, f"  SpinSpinRThresh {cutoff:g}", "end"])


def _recognize(text):
    hits = list(BLOCK.finditer(text))
    if not hits:
        return None
    if len(hits) != 1:
        return False
    selected, pairs, limit = [], [], 5.0
    for line in hits[0][0].splitlines()[1:-1]:
        s = line.strip()
        if match := _NUC.fullmatch(s):
            nu = match[1].capitalize()
            if match[2] and int(match[2]) != _MASS.get(nu):
                return False
            selected.append(nu)
        elif match := re.fullmatch(r"(?i)SpinSpinRThresh\s+(\d+(?:\.\d+)?)", s):
            limit = float(match[1])
        elif s.lower().startswith("spinspinatompairs"):
            raw = s[len("SpinSpinAtomPairs") :]
            if _PAIR.sub("", raw).strip():
                return False
            pairs.extend((int(a) + 1, int(b) + 1) for a, b in _PAIR.findall(raw))
        elif s:
            return False
    if not selected or not 0.01 <= limit <= 1000:
        return False
    return selected, pairs, limit


class NmrOptions(QWidget):
    def __init__(self, owner, parent):
        super().__init__(parent)
        self.owner = owner
        self.editor = None
        self.problem = ""
        self.check = QCheckBox(tr("计算耦合常数"), self)
        self.fields = QWidget(self)
        self.picker = QPushButton(self.fields)
        self.picker.setAutoDefault(False)
        menu = QMenu(self.picker)
        self.symbols = owner.structure["symbols"]
        self.actions = {}
        for element in dict.fromkeys(self.symbols):
            action = menu.addAction(element)
            action.setCheckable(True)
            self.actions[element] = action
            action.triggered.connect(self._write)
        self.picker.setMenu(menu)
        self.pairs = QLineEdit(self.fields)
        self.pairs.setPlaceholderText(tr("留空计算全部核对，或填写 1-2, 2-3"))
        self.pairs.setToolTip(
            tr("按界面编号填写，从 1 开始。生成输入时自动转为从 0 开始。")
        )
        self.radius = QDoubleSpinBox(self.fields)
        self.radius.setRange(0.01, 1000.0)
        self.radius.setDecimals(2)
        self.radius.setSuffix(" Å")
        self.radius.setValue(5.0)
        self.radius.setKeyboardTracking(False)
        self.radius.setButtonSymbols(QDoubleSpinBox.NoButtons)
        form = QFormLayout(self.fields)
        form.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(self.picker, 1)
        row.addWidget(QLabel(tr("距离上限")))
        row.addWidget(self.radius)
        form.addRow(tr("核种"), row)
        form.addRow(tr("指定核对"), self.pairs)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.PlainText)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        for widget in (self.check, self.fields, self.notice):
            layout.addWidget(widget)
        self.fields.hide()
        self.notice.hide()
        self.check.clicked.connect(self._write)
        self.pairs.textEdited.connect(self._write)
        self.radius.valueChanged.connect(self._write)
        self._writing = False
        self._default()

    def _default(self):
        default = "H" if self.symbols.count("H") > 1 else None
        for name, action in self.actions.items():
            action.setChecked(name == default if default else name in _MASS)
        self.pairs.clear()
        with QSignalBlocker(self.radius):
            self.radius.setValue(5.0)
        self._names()

    def _names(self):
        keys = [name for name, action in self.actions.items() if action.isChecked()]
        self.picker.setText(", ".join(keys) or tr("选择核种"))
        return keys

    def bind(self, editor):
        self.editor = editor
        editor.textChanged.connect(self.read)
        self.read()

    def read(self):
        if self._writing:
            return
        self.problem = ""
        raw = self.editor.toPlainText()
        try:
            config = _recognize(raw)
        except (ValueError, OverflowError):
            config = False
        custom = config is False or (
            config is None and re.search(r"(?im)^\s*%eprnmr\b", raw)
        )
        if config and not set(config[0]).issubset(self.actions):
            custom = True
        self.check.setEnabled(not custom)
        self.check.setChecked(
            bool(
                config or custom and re.search(r"(?i)\bss(?:all|fc|sd|pso|dso)\b", raw)
            )
        )
        self.fields.setVisible(bool(config and not custom))
        self.notice.setVisible(bool(custom))
        if custom:
            self.notice.setText(tr("自定义 %eprnmr 请在预览中编辑。"))
        elif config:
            selected, pairs, limit = config
            for name, action in self.actions.items():
                action.setChecked(name in selected)
            self._names()
            self.pairs.setText(", ".join(f"{a}-{b}" for a, b in pairs))
            with QSignalBlocker(self.radius):
                self.radius.setValue(limit)
            try:
                self._check()
            except ValueError as exc:
                self.problem = str(exc)
                self.notice.setStyleSheet(f"color:{T.DANGER_TEXT}")
                self.notice.setText(self.problem)
                self.notice.show()
        else:
            self._default()

    def _check(self):
        selected = self._names()
        if not selected or sum(s in selected for s in self.symbols) < 2:
            raise ValueError(tr("请至少选择两个原子对应的核种。"))
        pairs = parse_pairs(self.pairs.text(), self.symbols, selected)
        points = self.owner._coords
        limit = self.radius.value()
        members = [i for i, name in enumerate(self.symbols) if name in selected]
        candidates = pairs or combinations(members, 2)
        if len(members) > 300 and not pairs:
            message = tr("只计算距离上限内的核对。")
        else:
            excluded = sum(
                math.dist(points[a], points[b]) > limit for a, b in candidates
            )
            message = (
                tr("{n} 对原子超过距离上限，将不计算其 J。", n=excluded)
                if excluded
                else ""
            )
        self.notice.setStyleSheet(f"color:{T.WARNING_TEXT}")
        self.notice.setText(message)
        self.notice.setVisible(bool(message))
        return request(selected, pairs, limit)

    def _write(self, *_):
        if self.editor is None or self._writing or self.owner._syncing_controls:
            return
        self.problem = ""
        self.fields.setVisible(self.check.isChecked())
        self.notice.hide()
        raw = self.editor.toPlainText()
        try:
            block = self._check() if self.check.isChecked() else ""
        except ValueError as exc:
            self.problem = str(exc)
            self.notice.setStyleSheet(f"color:{T.DANGER_TEXT}")
            self.notice.setText(self.problem)
            self.notice.show()
            return
        self._writing = True
        try:
            if BLOCK.search(raw):
                result = BLOCK.sub(lambda _: block, raw)
            else:
                result = (raw.rstrip() + "\n\n" + block).strip()
            self.editor.setPlainText(result.strip())
        finally:
            self._writing = False
