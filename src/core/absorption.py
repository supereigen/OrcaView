"""Spectral records shared by output parsing and incremental monitoring."""

from __future__ import annotations

import math
import re

HC = 1239.8419843320026  # eV nm


def number(text):
    try:
        value = float(str(text).replace("D", "E").replace("d", "e"))
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def _half_step(token):
    mantissa, _, exponent = token.lower().replace("d", "e").partition("e")
    try:
        return 0.5 * 10.0 ** min(300, int(exponent or 0) - len(mantissa.partition(".")[2]))
    except ValueError:
        return 0.0


_TRANSITION = re.compile(r"^\s*(\d+)(?:-([^\s>]+?))?\s*->\s*(\d+)(?:-(\S+))?\s+(.*)$")
_SINGLE = re.compile(r"^\s*(\d+)\s+(.+)$")
_SPECTRUM_UNIT = re.compile(r"\(\s*(eV|nm|cm(?:\*\*|\^)?-?1)\s*\)", re.I)


class Absorption:
    """Never merge STATE lines or rows from different absorption tables."""

    def __init__(self):
        self.tables = []
        self.pending = None
        self.units = ()
        self.has_strength = True

    def finish(self):
        if self.pending and self.pending["rows"]:
            self.tables.append(self.pending)
        self.pending = None

    def feed(self, line, upper, job):
        if "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE" in upper:
            if "CORRECTED" in upper:
                self.finish()
                return False
            self.finish()
            self.pending = dict(job=job, table=len(self.tables) + 1, rows=[])
            self.units = ()
            self.has_strength = True
            return True
        if self.pending is None:
            return False
        rows = self.pending["rows"]
        if not rows:
            if "WAVELENGTH" in upper or "ENERGY" in upper:
                self.has_strength = bool(re.search(r"\b(?:FOSC|F\b|OSC\.?\s*STR)", upper))
            units = _SPECTRUM_UNIT.findall(line)
            if units:
                self.units = tuple("cm" if s.lower().startswith("cm") else s.lower() for s in units)
                self.pending["units"] = self.units
                return True
        modern = _TRANSITION.match(line)
        old = None if modern else _SINGLE.match(line)
        if not modern and not old:
            if rows or "SPECTRUM VIA" in upper or "TERMINATED" in upper:
                self.finish()
            return False
        if modern:
            source, spin0, state, spin1, rest = modern.groups()
            spin0, spin1 = spin0 or "", spin1 or ""
            units = self.units or ("ev", "cm", "nm")
        else:
            state, rest = old.groups()
            source, spin0, spin1 = "0", "", ""
            units = self.units or ("cm", "nm")
        parts = rest.split()
        if len(parts) < len(units):
            return True
        values = dict(zip(units, parts))
        ev, wn, wl = (number(values.get(k)) for k in ("ev", "cm", "nm"))
        if ev is None and wn is not None:
            ev = wn * HC / 1.0e7
        if ev is None and wn is None and wl is not None and wl > 0 and self.units == ("nm",):
            ev = HC / wl
        if ev is None or ev <= 0:
            return True
        strength = number(parts[len(units)]) if self.has_strength and len(parts) > len(units) else None
        if wl is None and "nm" not in values:
            wl = HC / ev
        conflict = False
        if wl is not None and "nm" in values and ("ev" in values or "cm" in values):
            precision = (
                _half_step(values["ev"]) if "ev" in values else _half_step(values["cm"]) * HC / 1.0e7
            )
            conflict = abs(wl - HC / ev) > _half_step(values["nm"]) + HC * precision / ev**2 + 1.0e-4
        if wl is not None and "nm" in values and wn is not None and wn > 0:
            conflict |= abs(wl - 1.0e7 / wn) > (
                _half_step(values["nm"]) + 1.0e7 * _half_step(values["cm"]) / wn**2 + 1.0e-4
            )
        if "ev" in values and wn is not None:
            conflict |= (
                abs(wn * HC / 1.0e7 - ev)
                > _half_step(values["ev"]) + _half_step(values["cm"]) * HC / 1.0e7 + 2.0e-6
            )
        rows.append(
            dict(
                state=int(state),
                initial=int(source),
                initial_spin=spin0,
                final_spin=spin1,
                job=job,
                table=self.pending["table"],
                energy_ev=ev,
                wavelength_nm=wl,
                wavenumber_cm=wn,
                fosc=strength,
                inconsistent=bool(conflict),
                source_values=tuple(parts[: len(units) + int(self.has_strength)]),
            )
        )
        return True

    def snapshot(self, final=False):
        tables = [dict(t, rows=[dict(r) for r in t["rows"]], complete=True) for t in self.tables]
        if self.pending and self.pending["rows"] and (final or not tables):
            t = self.pending
            tables.append(dict(t, rows=[dict(r) for r in t["rows"]], complete=final))
        return tables


def transition_key(row):
    """Unique only within one output job. The suffix includes spin and symmetry."""
    if "state" not in row:
        return None
    return (
        row.get("table", 1),
        row.get("initial", 0),
        row.get("initial_spin", ""),
        row["state"],
        row.get("final_spin", ""),
    )
