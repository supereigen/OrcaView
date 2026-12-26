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


_NORMAL = {"1H": "H", "13C": "C", "19F": "F", "31P": "P", "D": "2H", "T": "3H"}
_DISPLAY = {"H": "1H", "C": "13C", "F": "19F", "P": "31P"}
_SUPER = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_PLAIN = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
# Frequencies at 9.39798 T in MHz, relative to the proton channel.
# https://www.cup.lmu.de/ac/krumm/site/assets/files/1040/ac_lmu_nmr-frequency-table.pdf
_MHZ = {"H": 400.130, "2H": 61.422, "7Li": 155.506, "9Be": 56.226,
        "11B": 128.378, "C": 100.613, "14N": 28.915, "15N": 40.560, "17O": 54.243,
        "F": 376.498, "23Na": 105.842, "27Al": 104.261, "29Si": 79.495, "P": 161.976,
        "33S": 30.714, "35Cl": 39.204, "59Co": 94.939, "63Cu": 106.096}
_MOST_COMMON = {"Li": "7Li", "Be": "9Be", "B": "11B", "N": "14N", "O": "17O",
                "Na": "23Na", "Al": "27Al", "Si": "29Si", "S": "33S", "Cl": "35Cl",
                "Co": "59Co", "Cu": "63Cu"}


def normalize(text):
    import re
    key = str(text or "").translate(_PLAIN).strip().replace(" ", "").replace("^", "")
    m = re.fullmatch(r"(\d*)([a-zA-Z]{1,2})", key)
    if m:
        key = m[1] + m[2].capitalize()
    return _NORMAL.get(key, key)


def display(key):
    key = normalize(key)
    return _DISPLAY.get(key, key).translate(_SUPER)


def frequency(key, proton_mhz):
    key = normalize(key)
    mhz = _MHZ.get(_MOST_COMMON.get(key, key))
    return float(proton_mhz) * (mhz / _MHZ["H"]) if mhz else None


def nucleus(row):
    element = str(row.get("element") or "").translate(_PLAIN)
    isotope = str(row.get("isotope") or "").strip().translate(_PLAIN)
    return normalize((isotope + element.lstrip("0123456789") if isotope.isdigit() else isotope) or element)


def reference(row, custom):
    key = nucleus(row)
    if key in custom:
        return custom[key]
    aliases = [k for k in custom if normalize(k) == key]
    if aliases:
        return custom[aliases[0]]
    return PRESETS.get(key.lstrip("0123456789"))


def value(row, custom):
    sigma = float(row["isotropic"])
    ref = reference(row, custom)
    return (float(ref) - sigma, "δ") if ref is not None else (sigma, "σ")
