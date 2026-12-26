"""Read a standalone orca_nmrspectrum line list, not a second set of shieldings."""

from __future__ import annotations

import math
import re

from .cancellation import checkpoint
from .elements import ELEMENTS
from .i18n import tr
from .textio import read_text

_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[DEde][+-]?\d+)?"
_HEADER = re.compile(
    rf"NMR Peaks for atom type\s+(\d+),\s*ref value\s+({_NUM})\s+ppm\s*:", re.IGNORECASE
)
_COLUMNS = re.compile(r"Atom\s+shift\[ppm\]\s+rel\.\s*intensity", re.IGNORECASE)
_LINE = re.compile(rf"(\d+)\s+({_NUM})\s+({_NUM})")
_FIELD = re.compile(
    rf"Simulated spectrometer frequency\s*:\s*({_NUM})\s+MHz", re.IGNORECASE
)
_CUT = re.compile(rf"Lines coalesce below\s+({_NUM})\s+Hz", re.IGNORECASE)


def _number(text):
    value = float(text.replace("D", "e").replace("d", "e"))
    if not math.isfinite(value):
        raise ValueError(tr("无效的核磁跃迁表。"))
    return value


def read_peaks(path):
    text, _ = read_text(path)
    numbers = {data["z"]: symbol for symbol, data in ELEMENTS.items()}
    tables = {}
    table = None
    ready = False
    field = coalesce = None
    for i, line in enumerate(text.splitlines()):
        if not i % 1024:
            checkpoint()
        line = line.strip()
        if not line or not line.strip("- *"):
            continue
        if line.startswith("NMR Spectrum simulated"):
            tables = {}
            field = coalesce = table = None
        elif m := _FIELD.match(line):
            field = _number(m[1])
        elif m := _CUT.match(line):
            coalesce = _number(m[1])
        elif m := _HEADER.fullmatch(line):
            symbol = numbers.get(int(m[1]))
            if not symbol or symbol in tables:
                raise ValueError(tr("无效的核磁跃迁表。"))
            table = tables[symbol] = {"reference": _number(m[2]), "rows": []}
            ready = False
        elif table and _COLUMNS.fullmatch(line):
            ready = True
        elif table and ready:
            if m := _LINE.fullmatch(line):
                x, weight = _number(m[2]), _number(m[3])
                if weight < 0:
                    raise ValueError(tr("无效的核磁跃迁表。"))
                table["rows"].append((int(m[1]), x, weight))
            elif line[0].isdigit():
                raise ValueError(tr("无效的核磁跃迁表。"))
            else:
                table = None
    if (
        not tables
        or any(not t["rows"] for t in tables.values())
        or (field is not None and field <= 0)
    ):
        raise ValueError(tr("无效的核磁跃迁表。"))
    return {"nmr_transitions": tables, "nmr_field": field, "nmr_coalescence": coalesce}
