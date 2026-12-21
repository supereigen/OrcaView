"""Atomic-unit fields, atom mapping and quantitative display ranges."""

from __future__ import annotations

from dataclasses import dataclass
import math
import numpy as np

from .cancellation import checkpoint
from .i18n import tr

BOHR = 0.529177210903
ISO = 0.001
QUALITY = "fine"
STYLE = "scientific"
OPACITY = 1.0
PROBE = 1.4
FORMAT = "bwr"
UNITS = {
    "a.u.": 1.0,
    "V": 27.211386246,
    "eV (+e)": 27.211386246,
    "kcal/mol (+e)": 627.509474,
    "kJ/mol (+e)": 2625.49964,
}
CHARGES = {
    "chelpg": "CHELPG",
    "mbis": "MBIS",
    "hirshfeld": "Hirshfeld",
    "npa": "NPA",
    "nbo": "NPA (NBO)",
    "loewdin": "Löwdin",
    "mulliken": "Mulliken",
}


def charges(entries, symbols, net=None):
    """Numbering must be a complete bijection before conversion to zero-based order."""
    n = len(symbols)
    bad = tr("电荷与原子编号、元素或数量不匹配。")
    if entries is None or not n or len(entries) != n:
        raise ValueError(bad)
    if isinstance(entries[0], dict):
        raw, values, tol = [], np.empty(n, dtype=float), 1.0e-8
        try:
            for row in entries:
                number = float(row["index"])
                if not number.is_integer():
                    raise ValueError
                raw.append(int(number))
            base = min(raw)
            if base not in (0, 1) or sorted(raw) != list(range(base, base + n)):
                raise ValueError
            for i, row in zip(raw, entries):
                idx = i - base
                if symbols[idx] and str(row.get("element", "")).strip().title() != symbols[idx].title():
                    raise ValueError
                values[idx] = float(row["charge"])
                decimals = max(0, min(14, int(row.get("decimals", 6))))
                tol += 0.5 * 10.0**-decimals
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError(bad) from None
    else:
        values = np.asarray(entries, dtype=float)
        tol = 0.5e-6 * n + 1.0e-8
    if values.shape != (n,) or not np.isfinite(values).all():
        raise ValueError(bad)
    total = math.fsum(values)
    if net is not None and (not math.isfinite(net) or abs(total - net) > tol):
        raise ValueError(tr("电荷合计 {total:.6g} e，与体系净电荷 {net:g} e 不符。", total=total, net=net))
    return values


def point_potential(points, coords, q):
    pts = np.asarray(points, dtype=float)
    xyz = np.asarray(coords, dtype=float)
    q = np.asarray(q, dtype=float)
    if xyz.shape != (len(q), 3) or not np.isfinite(q).all() or not len(q):
        raise ValueError(tr("电荷与原子编号、元素或数量不匹配。"))
    out = np.empty(len(pts))
    batch = min(16384, max(1, 450000 // len(q)))
    for i in range(0, len(out), batch):
        checkpoint()
        diff = pts[i : i + batch, None, :] - xyz[None, :, :]
        r = np.sqrt(np.einsum("ijk,ijk->ij", diff, diff))
        # Finite cap only within 1e-5 bohr of a point charge. Use the same rule for Cube.
        out[i : i + batch] = (BOHR / np.maximum(r, 1.0e-5 * BOHR)) @ q
    return out


def areas(vertices, faces):
    points = np.asarray(vertices, dtype=float)
    w = np.zeros(len(points))
    for start in range(0, len(faces), 65536):
        checkpoint()
        f = faces[start : start + 65536]
        t = points[f]
        a = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1) / 6.0
        w += np.bincount(f.ravel(), weights=np.repeat(a, 3), minlength=len(points))
    return w if w.sum() > 0 else np.ones(len(points))


def quantile(v, w, fraction):
    order = np.argsort(v)
    cumulative = np.cumsum(w[order])
    return float(v[order[min(len(v) - 1, np.searchsorted(cumulative, cumulative[-1] * fraction))]])


@dataclass(frozen=True)
class Scale:
    low: float
    high: float
    minimum: float
    maximum: float
    clipped: float
    flat: bool

    def ticks(self):
        if self.flat and self.minimum == self.maximum:
            return [self.minimum]
        if self.low < 0 < self.high:
            return [self.low, self.low / 2.0, 0.0, self.high / 2.0, self.high]
        return list(np.linspace(self.low, self.high, 5))


def density_level(data, requested=ISO, *, automatic=False):
    """Retain the standard contour whenever it is enclosed in the supplied grid.

    For a cropped grid use the nearest interior contour with a 5% margin
    above the boundary density. Never silently override an explicit cutoff.
    """
    if not automatic:
        return requested
    edge = max(float(data.take([0, -1], axis=i).max()) for i in range(3))
    peak = float(np.max(data))
    if not np.isfinite([peak, edge]).all() or peak <= max(0., edge):
        raise ValueError(tr("没有闭合的电子密度等值面，请扩大网格。"))
    if edge < requested < peak:
        return requested
    if edge >= requested:
        level = min(edge * 1.05, (edge + peak) * .5)
    else:
        level = max((edge + peak) * .5, peak * .95)
    level = round(level, 8)
    if not edge < level < peak or not 1.e-6 <= level <= 10.:
        raise ValueError(tr("没有闭合的电子密度等值面，请扩大网格。"))
    return level


def inset_limits(lo, hi):
    """Separate small margins for each sign. Keep weak lobes resolvable."""
    if lo == hi:
        radius = max(1.e-4, abs(lo) * .02)
        return lo - radius, hi + radius
    margin = (hi - lo) * .02
    if lo < 0. < hi:
        left, right = lo * .97, hi * .97
    else:
        left, right = lo + margin, hi - margin
    # Four decimals for normal ESP scales. Avoid merging the endpoints
    # or erasing a sign in a particularly narrow numerical range.
    for places in (4, 5, 6, 7, 8):
        a, b = round(left, places), round(right, places)
        if (lo < a < b < hi and (lo >= 0 or a < 0) and (hi <= 0 or b > 0)):
            return a, b
    return left, right


def scale(values, weights=None, mode="smart", limits=None):
    v = np.asarray(values, dtype=float)
    if v.ndim != 1 or not len(v) or not np.isfinite(v).all():
        raise ValueError(tr("电势为空或含无效值。"))
    w = np.ones(len(v)) if weights is None else np.asarray(weights, dtype=float)
    lo, hi = float(v.min()), float(v.max())
    flat = hi - lo <= max(1.0e-10, max(abs(hi), abs(lo)) * 1.0e-7)
    if mode == "fixed":
        lower, upper = limits
        if (
            not (np.isfinite([lower, upper]).all() and lower < upper)
            or (lo < 0 and lower >= 0)
            or (hi > 0 and upper <= 0)
        ):
            raise ValueError(tr("范围必须递增并覆盖实际正负号。"))
    elif mode == "inset":
        lower, upper = inset_limits(lo, hi)
    elif mode == "full" or flat:
        lower, upper = min(0.0, lo), max(0.0, hi)
    elif mode == "local" and (lo >= 0 or hi <= 0):
        lower, upper = lo, hi
    else:
        vmax = quantile(abs(v), w, 0.98)
        if vmax <= 1e-12:
            vmax = max(abs(lo), abs(hi))
        lower = -vmax if lo < 0 or mode == "symmetric" else 0.0
        upper = vmax if hi > 0 or mode == "symmetric" else 0.0
    clipped = w[(v < lower) | (v > upper)].sum() / w.sum()
    return Scale(lower, upper, lo, hi, float(clipped), flat)


def tick(value):
    return "0" if abs(value) < 1.0e-15 else f"{value:.4g}"


def ticks(s):
    if s.high <= s.low:
        return [(s.low, 0.5)]
    return [(x, (x - s.low) / (s.high - s.low)) for x in s.ticks()]


TIERS = {
    "coarse": {
        "label": tr("流畅"),
        "min_step": 0.16,
        "max_points": 500_000,
        "target_axis": 115,
        "orca_n": 65,
    },
    "medium": {
        "label": tr("标准"),
        "min_step": 0.10,
        "max_points": 1_400_000,
        "target_axis": 165,
        "orca_n": 90,
    },
    "fine": {
        "label": tr("精细"),
        "min_step": 0.068,
        "max_points": 3_200_000,
        "target_axis": 225,
        "orca_n": 120,
    },
    "ultra": {
        "label": tr("极细"),
        "min_step": 0.048,
        "max_points": 6_400_000,
        "target_axis": 290,
        "orca_n": 150,
    },
}
