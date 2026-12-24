"""Typed emission and core-ionization tables. A heading alone is not a peak."""

from __future__ import annotations
import re
from core.absorption import number, HC


def _region(text, title):
    """Yield only contiguous rows following a matching column header."""
    match = None
    for match in re.finditer(r"(?im)^[ \t*\-]*" + title + r"\b[^\n]*", text):
        pass
    if not match:
        return
    header = [match[0]]
    started = False
    for i, line in enumerate(text[match.end() :].splitlines()):
        if not line.strip() or re.match(r"^\s*[-=_*]+\s*$", line):
            if started:
                break
            continue
        if not started and i > 14:
            break
        fields = line.split()
        if len(fields) == 3 and number(fields[1]) is not None and number(fields[2]) is not None:
            started = True
            yield " ".join(header).lower(), fields
        elif started or re.search(
            r"(?i)\b(?:TERMINATED|SPECTRUM|TIMINGS|ANALYSIS|COORDINATES)\b", line
        ):
            break
        else:
            header.append(line)


def emission(text, kind):
    peaks = []
    for header, values in _region(text, kind + r"\s+(?:EMISSION\s+)?SPECTRUM"):
        if not ("nm" in header and re.search(r"int(?:ensity)?\b|strength|rate", header)):
            break
        if not re.search(r"cm(?:\*\*|\^)?-?1|\bev\b", header):
            break
        first, wl, intensity = map(number, values)
        if first is None or first <= 0 or wl <= 0 or intensity < 0:
            break
        cm = first * 1.0e7 / HC if re.search(r"\bev\b", header) else first
        if abs(1.0e7 / cm - wl) > max(0.5, 0.01 * wl):
            break
        peaks.append(dict(energy_cm=cm, wavelength_nm=wl, intensity=intensity))
    return peaks


def core_photoemission(text):
    peaks = []
    for header, fields in _region(
        text, r"(?:XPS SPECTRUM|CORE IONIZATION ENERGIES|IONIZATION POTENTIALS)"
    ):
        if not (
            "ev" in header
            and ("xps" in header or "core" in header or "binding" in header)
            and re.search(r"int(?:ensity)?\b|strength|cross.section", header)
        ):
            break
        energy, weight = map(number, fields[1:])
        if energy <= 0 or weight < 0:
            break
        peaks.append(dict(label=fields[0], binding_ev=energy, intensity=weight))
    return peaks
