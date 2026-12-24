"""UV–visible response evaluated on a physical width axis and displayed on another."""

from __future__ import annotations

import math

import numpy as np

from core.absorption import HC
from core.i18n import tr
from .plot import evaluate

UNITS = ("eV", "cm⁻¹", "nm")
DEFAULTS = {"eV": 0.40, "cm⁻¹": 3000.0, "nm": 15.0}


def axis_title(unit):
    return {"eV": tr("光子能量 (eV)"), "nm": tr("波长 (nm)"), "cm⁻¹": tr("波数 (cm⁻¹)")}[unit]


def convert(x, source, target):
    """Convert a coordinate, not a density. Invalid photon coordinates have no response."""
    if source not in UNITS or target not in UNITS:
        raise ValueError((source, target))
    x = np.asarray(x, dtype=float)
    x = np.where(np.isfinite(x) & (x > 0), x, np.nan)
    if source == target:
        return x
    with np.errstate(divide="ignore", invalid="ignore"):
        if "nm" in (source, target):
            return (HC if "eV" in (source, target) else 1.0e7) / x
    return x * (HC / 1.0e7 if source == "cm⁻¹" else 1.0e7 / HC)


def make_spec(rows, table=1, kind="UV-Vis"):
    """Keep the original transition IDs, wavelengths and strengths for repeatable exports."""
    filtered = []
    for idx, item in enumerate(rows, 1):
        f = item.get("fosc")
        if f is None or not math.isfinite(f):
            continue
        coords = {}
        for unit, key in zip(UNITS, ("energy_ev", "energy_cm", "wavelength_nm")):
            v = item.get(key)
            if v is not None and math.isfinite(v) and v > 0:
                coords[unit] = float(v)
        if not coords:
            continue
        first = next(iter(coords))
        for key in UNITS:
            if key not in coords:
                coords[key] = float(convert(coords[first], first, key))
        filtered.append((str(item.get("transition", idx)), f, coords, item.get("inconsistent", False)))
    if not filtered:
        return None
    return dict(
        peaks=[(c["nm"], f) for _, f, c, _ in filtered],
        ids=[i for i, *_ in filtered],
        coordinates={unit: [c[unit] for _, _, c, _ in filtered] for unit in UNITS},
        inconsistent=any(row[3] for row in filtered),
        table=table,
        kind=kind,
        id_kind="state",
        xlabel=axis_title("nm"),
        optical=True,
        fwhm=DEFAULTS["eV"],
    )


def displayed_peaks(spec, width, display):
    centers = spec["coordinates"][width]
    return [(float(x), peak[1]) for x, peak in zip(convert(centers, width, display), spec["peaks"])]


def limits(peaks, fwhm, width, display):
    """Use margins in the physical kernel coordinate, also on a reciprocal display axis."""
    if not peaks:
        return 0.0, 1.0
    coords = convert([x for x, _ in peaks], display, width)
    lo, hi = float(np.min(coords)), float(np.max(coords))
    pad = max(0.06 * (hi - lo), 2.5 * fwhm)
    # Do not cross the pole at zero when plotting a high-width band in wavelength.
    if "nm" in (display, width) and display != width:
        low = max(lo * 0.25, lo - pad)
    else:
        low = max(lo * 1e-6, lo - pad)
    ends = convert([low, hi + pad], width, display)
    return float(min(ends)), float(max(ends))


def response(peaks, xs, *, width="eV", display="nm", fwhm=0.4, shape="gaussian", area=False):
    """Relative absorption response. Relabelling x does not imply a density Jacobian."""
    center = convert([p[0] for p in peaks], display, width)
    amplitudes = [p[1] for p in peaks]
    xx = convert(xs, display, width)
    ok = np.isfinite(xx)
    values = np.zeros_like(xx)
    if fwhm <= 0 or not np.any(ok):
        return values
    values[ok] = evaluate(
        [(x, f) for x, f in zip(center, amplitudes) if np.isfinite(x)], xx[ok], fwhm, shape, area=area
    )
    return values


def reference(peaks, width, display, fwhm, shape, area):
    """Find the band maximum on the full kernel axis, independent of zoom and display units."""
    if not peaks:
        return 1.0
    centers = convert([p[0] for p in peaks], display, width)
    lines = [(x, p[1]) for x, p in zip(centers, peaks)]
    xs = np.linspace(min(centers), max(centers), 3001)
    if len(lines) <= 4096:
        xs = np.unique(np.r_[xs, centers])
    ys = evaluate(lines, xs, fwhm, shape, area=area)
    i = int(np.argmax(ys))
    high = ys[i]
    if 0 < i < len(xs) - 1:
        left, right = xs[i - 1], xs[i + 1]
        for _ in range(3):
            x = np.linspace(left, right, 33)
            y = evaluate(lines, x, fwhm, shape, area=area)
            j = int(np.argmax(y))
            high = max(high, y[j])
            left, right = x[max(0, j - 1)], x[min(32, j + 1)]
    return float(high) if high > 0 else 1.0
