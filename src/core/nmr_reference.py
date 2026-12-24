"""Per-document reference policy shared by atom labels, tables and spectra."""

from __future__ import annotations

# Approximate application presets, not method-specific calibrated standards.
PRESETS = {
    "H": 31.8,
    "C": 182.5,
    "N": 245.0,
    "F": 188.7,
    "O": 283.0,
    "Si": 368.5,
    "P": 328.0,
    "B": 96.0,
}


def nucleus(row):
    element = row.get("element", "")
    isotope = str(row.get("isotope") or "").strip()
    return (isotope + element if isotope.isdigit() else isotope) or element


def reference(row, custom):
    key = nucleus(row)
    if key in custom:  # None explicitly disables a preset, zero is valid.
        return custom[key]
    return PRESETS.get(row.get("element", ""))


def value(row, custom):
    sigma = float(row["isotropic"])
    ref = reference(row, custom)
    return (float(ref) - sigma, "δ") if ref is not None else (sigma, "σ")
