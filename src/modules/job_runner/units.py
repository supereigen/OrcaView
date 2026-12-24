"""Monitor quantities. Internally, energies are in Eh and simulation times in fs."""
from __future__ import annotations

import math

from core.dynamics import ENERGY, SYMBOL as SYMBOL, KCAL as KCAL, EV as EV, PATTERN as PATTERN
from core.dynamics import number as number, hartree as hartree, femtosecond as femtosecond, HC as HC


def fmt(value, places=4, *, signed=False, sci=False):
    """Do not silently round a small nonzero quantity to ±0.00."""
    if value is None or not math.isfinite(value):
        return "—"
    value = float(value) or 0.
    sign = "+" if signed and value != 0 else ""
    if sci or (value and (abs(value) < 10**(-places) or abs(value) >= 1.e6)):
        return format(value, f"{sign}.3e")
    return format(value, f"{sign}.{places}f")


def difference(value, reference, unit="kcal"):
    if value is None or reference is None:
        return None
    return (value-reference)*ENERGY[unit]


def ratio(value, tolerance):
    if value is None or tolerance is None or not math.isfinite(tolerance) or tolerance <= 0:
        return None
    return abs(value)/tolerance


def coordinate_unit(label):
    code = (label or "").strip().upper()
    if code.startswith(("D(", "A(", "DIHEDRAL", "IMPROPER", "ANGLE", "TOR", "D ", "A ")) or "°" in code:
        return "°"
    if code.startswith(("B(", "R(", "B ", "R ", "BOND", "DISTANCE")) or "Å" in code:
        return "Å"
    return ""
