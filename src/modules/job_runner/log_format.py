"""Presentation rules only. Never infer job status or numerical results here."""

from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat

from core import ui_tokens as T

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[DEde][+-]?\d+)?"
_NUM = re.compile(r"(?<![\w.])" + NUMBER + r"(?![\w.])")
_UNITS = re.compile(
    r"(?<![A-Za-z])(?:ppm|Hz|MHz|kcal/mol|kJ/mol|Eh|eV|cm(?:\*\*|\^)?-1|nm|MB|GB|days?|hours?|minutes?|seconds?|sec|min|msec)(?![A-Za-z])|%",
    re.IGNORECASE,
)
_LINES = re.compile(r"^[-*.= ]{5,}$")
_ALERT = re.compile(
    r"\b(?:fatal error|error termination|error calling|SCF NOT CONVERGED|aborting|did not converge|memory allocation (?:failed|error)|ORCA finished by error|ORCA TERMINATED ABNORMALLY|segmentation fault|out of memory|errors? in the input)\b|^(?:\*+\s*)?(?:ERROR|FATAL)\s*[:!]",
    re.IGNORECASE,
)
_WARNING = re.compile(
    r"^(?:[*!\[\]-]+\s*)?warning(?:\s+\d+)?(?:\s*[:!]|[ \t]+\S|\])", re.IGNORECASE
)
_IMAGINARY = re.compile(r"\bimaginary (?:mode|frequency)\b", re.IGNORECASE)
_SUCCESS = re.compile(
    r"\b(?:HURRAY|(?:THE )?OPTIMIZATION HAS CONVERGED|SCF CONVERGED|ORCA TERMINATED NORMALLY|NEB CONVERGED)\b",
    re.IGNORECASE,
)
_KEY = re.compile(
    r"(?:GEOMETRY OPTIMIZATION CYCLE|FINAL SINGLE POINT ENERGY|Geometry convergence|VIBRATIONAL FREQUENCIES|STATE\s+\d+:|TOTAL RUN TIME|Maximum memory used|RELAXED SURFACE SCAN|ABSORPTION SPECTRUM|^IR SPECTRUM(?:\s*\(.+?\))?$|TD-DFT EXCITED STATES|ORCA JOB NUMBER|JOB NUMBER\s+\d+|(?:^|^\*+\s*)(?:NEB|IRC)(?:\s+|:|-)(?!implementation)|^\d+\s*:\s*"
    + NUMBER
    + r"\s+cm|^(?:SCF|CP-SCF) ITERATIONS$|^\s*ITERATION\s+\d+\s*:.*(?:err|done)|^(?:LAST )?(?:Energy change|(?:RMS|MAX) (?:gradient|step))\s)",
    re.IGNORECASE,
)
_NMR = re.compile(
    r"^(?:Nucleus\s+\d+\s*[a-z]{1,2}\s*:|Nucleus A\s*=.*Nucleus B\s*=|Total shielding tensor\b|Total\s+.*?\biso\s*=|J\[.*?\]\(Total\)|SPIN-SPIN COUPLING CONSTANTS|CHEMICAL SHIELDING SUMMARY|SUMMARY OF ISOTROPIC COUPLING CONSTANTS)",
    re.IGNORECASE,
)
_SUMMARY = re.compile(
    r"^(\d+)\s+([A-Za-z]{1,2})\s+(" + NUMBER + r")\s+(" + NUMBER + r")\s*$"
)
_JROW = re.compile(r"^\d+\s*[A-Za-z]{1,2}\s+(?:" + NUMBER + r"(?:\s+|$))+$")
_JCOLS = re.compile(r"^(?:\d+\s*[A-Za-z]{1,2}\s*)+$")
_CRITERION = re.compile(
    r"^((?:Energy change|(?:RMS|MAX) (?:gradient|step))\s+)("
    + NUMBER
    + r")\s+("
    + NUMBER
    + r")\s+(YES|NO)\b",
    re.IGNORECASE,
)
_ISO = re.compile(r"\biso\s*=\s*" + NUMBER, re.IGNORECASE)
_HEADER = re.compile(
    r"^(?:Iteration\s+Energy|Item\s+value\s+Tolerance|Transition\s+Energy|NO\s+LB\s+ZA\s+FRAG\s+MASS|Orientation:)",
    re.IGNORECASE,
)
_METHOD = re.compile(
    r"\b(?:D-I-I-S|S-O-S-C-F|T-R-A-H|K-D-I-I-S|DIIS|SOSCF|TRAH|RIJCOSX|RI-JK|D3BJ|D4|CPCM|SMD|TD-DFT|LEANSCF|GRAD|PROP|STARTUP|GUESS)\b",
    re.IGNORECASE,
)
_PROPERTY = re.compile(
    r"^(?:Current trust radius|New trust radius|Maximum memory used|Expectation value of <S\*\*2>|Ideal value|Deviation|Sum of individual times|SCF iterations|SCF Gradient evaluation|Geometry relaxation|DFT grid generation|Startup calculation|Number of atoms|Total Charge|Multiplicity)\b",
    re.IGNORECASE,
)
_MATRIX = re.compile(r"^" + NUMBER + r"(?:\s+" + NUMBER + r"){1,}$")
_NONE, SHIELD, COUPLING = 0, 1, 2


def classify(text, state=0):
    s = text.strip()
    if not s or _LINES.fullmatch(s):
        return "rule" if s else "", state
    if state == SHIELD:
        if s.lower().startswith("nucleus") and "isotropic" in s.lower():
            return "columns", state
        if _SUMMARY.fullmatch(s):
            return "shield", state
    if state == COUPLING:
        if _JCOLS.fullmatch(s):
            return "columns", state
        if _JROW.fullmatch(s):
            return "coupling", state
    if s[0] in "+-.0123456789" and _MATRIX.fullmatch(s):
        return "matrix", 0
    if s[0] == "|":
        return "input", 0
    if _NMR.match(s):
        if s.upper().startswith("CHEMICAL SHIELDING SUMMARY"):
            return "section", SHIELD
        if s.upper().startswith("SUMMARY OF ISOTROPIC"):
            return "section", COUPLING
        if _ISO.search(s):
            return "iso", 0
        return "nmr", 0
    if _ALERT.search(s):
        return "error", 0
    if _IMAGINARY.search(s):
        return "imaginary", 0
    if _WARNING.search(s):
        return "warning", 0
    if _SUCCESS.search(s):
        return "success", 0
    if _CRITERION.match(s):
        return "criterion", 0
    if _KEY.search(s) and not re.search(r"\bTolE\b", s):
        return "section", 0
    if _HEADER.match(s):
        return "header", 0
    return "text", 0


def matches(kind, mode):
    if mode == "alert":
        return kind in ("error", "warning", "imaginary")
    if mode == "key":
        return kind in (
            "section",
            "columns",
            "shield",
            "coupling",
            "iso",
            "nmr",
            "criterion",
            "success",
            "error",
            "imaginary",
        )
    return True


def _style(color, bold=False, bg=None):
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    if bold:
        fmt.setFontWeight(QFont.Bold)
    if bg:
        fmt.setBackground(QColor(bg))
    return fmt


class OrcaLogHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self.formats = {
            "text": _style(T.TEXT_2),
            "matrix": _style(T.TEXT_MUTED),
            "rule": _style(T.TEXT_3),
            "header": _style(T.TEXT_2, True),
            "columns": _style(T.LOG_PROPERTY, True),
            "nmr": _style(T.LOG_SECTION, True),
            "iso": _style(T.LOG_ENERGY, True),
            "property": _style(T.LOG_PROPERTY),
            "section": _style(T.ACCENT_PRESSED, True),
            "method": _style(T.LOG_METHOD, True),
            "input": _style(T.TEXT_MUTED),
            "success": _style(T.SUCCESS_HOVER, True),
            "error": _style(T.DANGER_TEXT, True, T.DANGER_SOFT),
            "warning": _style(T.WARNING_TEXT, True, T.WARNING_SOFT),
            "imaginary": _style(T.WARNING_TEXT, True, T.WARNING_SOFT),
        }
        self._recent = {}

    def _tokens(self, s, kind):
        if not s:
            return ()
        if kind in (
            "success",
            "rule",
            "columns",
            "header",
            "matrix",
            "error",
            "warning",
            "imaginary",
        ):
            return [(0, len(s), kind)]
        if kind == "shield":
            m = _SUMMARY.fullmatch(s)
            return [(0, len(s), "matrix"), (0, m.end(2), "nmr"), (*m.span(3), "iso")]
        if kind == "coupling":
            return (
                [(0, len(s), "iso"), (0, s.index(" "), "nmr")]
                if " " in s
                else [(0, len(s), "iso")]
            )
        if kind == "iso":
            return [(0, len(s), "matrix"), (*_ISO.search(s).span(), "iso")]
        if kind == "criterion":
            m = _CRITERION.match(s)
            return [
                (0, len(s), "matrix"),
                (*m.span(1), "property"),
                (*m.span(2), "iso"),
                (*m.span(4), "success" if m[4].upper() == "YES" else "error"),
            ]
        if kind == "input":
            return [(0, len(s), "input")] + [
                (m.start(), m.end(), "section")
                for m in re.finditer(
                    r"!\s*.*|%[a-zA-Z_0-9]+|\*\s*(?:xyz|xyzfile|int|gzmt)\b|\bend\b",
                    s,
                    re.IGNORECASE,
                )
            ]
        runs = [(0, len(s), kind)]
        if kind == "nmr":
            if s.lower().startswith("total"):
                runs = [(0, len(s), "property")]
        else:
            runs.extend(
                (*m.span(), "iso" if kind == "section" else "matrix")
                for m in _NUM.finditer(s)
            )
            runs.extend((*m.span(), "method") for m in _METHOD.finditer(s))
            if m := _PROPERTY.match(s):
                runs.append((*m.span(), "property"))
        runs.extend((*m.span(), "matrix") for m in _UNITS.finditer(s))
        return runs

    def highlightBlock(self, text):
        if len(text) > 16384:
            self.setCurrentBlockState(0)
            return
        state = max(self.previousBlockState(), 0)
        s = text.strip()
        key = (s, state)
        item = self._recent.get(key)
        if item is None:
            kind, after = classify(s, state)
            item = (after, self._tokens(s, kind))
            if len(self._recent) >= 256:
                self._recent.clear()
            if len(s) < 512:
                self._recent[key] = item
        self.setCurrentBlockState(item[0])
        offset = len(text) - len(text.lstrip())
        for a, b, token in item[1]:
            if not text.isascii():
                a, b = (
                    len(text[: offset + k].encode("utf-16-le")) // 2 - offset
                    for k in (a, b)
                )
            self.setFormat(offset + a, b - a, self.formats[token])
