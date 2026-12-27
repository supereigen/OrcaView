"""Length-preserving ORCA input comments and result tokens."""

from __future__ import annotations

import re

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
ENERGY = r"FINAL SINGLE POINT ENERGY[ \t]+(" + NUMBER + r")(?=\s|$)"
ECHO = re.compile(r"(?m)^[ \t]*\|[ \t]*\d+[ \t]*>[^\r\n]*")
COMMENTS = re.compile(r""""(?:\\.|[^"\r\n])*"|'(?:\\.|[^'\r\n])*'|#[^#\r\n]*#?""")


def number(s):
    return float(s.upper().replace("D", "E"))


def uncomment(text):
    """A closing hash resumes the same input line. Keep all source offsets."""
    if "#" not in text:
        return text
    return COMMENTS.sub(lambda m: " " * len(m[0]) if m[0][0] == "#" else m[0], text)


def runtime(text):
    return ECHO.sub(lambda m: " " * len(m[0]), text) if "|" in text else text
