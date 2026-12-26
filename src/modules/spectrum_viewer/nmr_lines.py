"""NMR axes in ppm, widths in Hz. Densities integrate to the transition weights."""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from core.cancellation import checkpoint
from core.nmr_reference import frequency, normalize

BROWSE_MARGIN = 0.15
WINDOWS = {"H": (0.0, 11.0), "C": (0.0, 240.0)}
HALF = math.sqrt(math.log(2.0))
SQRT_PI = math.sqrt(math.pi)
MAX_POINTS = 320000


def settings_for(nu, *, nominal=400.0, actual=None):
    nu = normalize(nu)
    return {
        "field": nominal,
        "observed": actual,
        "width_hz": 2.0 if nu in ("C", "P") else 1.0,
        "gaussian_hz": 1.0,
        "shape": "lorentzian",
        "mode": "plain",
        "groups": (),
        "decouple": ("H",) if nu == "C" else (),
        "carbon_satellites": False,
    }


def observed(nu, options):
    return options.get("observed") or frequency(nu, options["field"])


def widths(nu, options):
    """Component FWHM in ppm. No invented observation frequency for an unknown channel."""
    mhz = observed(nu, options)
    if not mhz or not math.isfinite(mhz) or mhz <= 0:
        return 0.0, 0.0
    width = options["width_hz"] / mhz
    if options["shape"] == "gaussian":
        return 0.0, width
    return width, options["gaussian_hz"] / mhz if options["shape"] == "voigt" else 0.0


def effective(widths):
    lorentz, gauss = widths
    if not gauss or not lorentz:
        return max(gauss, lorentz)
    # Olivero–Longbothum estimate for view/sampling limits only, not the line profile.
    return 0.5346 * lorentz + math.sqrt(0.2166 * lorentz**2 + gauss**2)


@lru_cache(maxsize=1)
def _coefficients():
    # Weideman, SIAM J Numer Anal 31 (1994), doi:10.1137/0731077.
    n = 32
    length = math.sqrt(n / math.sqrt(2.0))
    theta = np.arange(1 - 2 * n, 2 * n) * (math.pi / (2 * n))
    arg = length * np.tan(theta / 2)
    samples = np.exp(-arg * arg) * (length * length + arg * arg)
    coefficients = np.fft.rfft(np.roll(np.r_[0.0, samples], 2 * n)).real[1 : n + 1] / (
        4 * n
    )
    return length, coefficients[::-1]


def profile(dx, lorentz, gauss):
    """Unit-area Lorentz, Gaussian or their actual convolution (both FWHM in ppm)."""
    dx = np.asarray(dx, dtype=float)
    if lorentz < 0 or gauss < 0 or not 0 < max(lorentz, gauss) < math.inf:
        raise ValueError("FWHM")
    if gauss == 0.0:
        g = 0.5 * lorentz
        return (g / math.pi) / (dx * dx + g * g)
    factor = 2 * HALF / gauss
    if lorentz == 0.0:
        return (factor / SQRT_PI) * np.exp(-np.square(dx * factor))
    length, coefficients = _coefficients()
    iz = factor * (1j * dx - 0.5 * lorentz)
    inverse = 1.0 / (length - iz)
    poly = np.polyval(coefficients, (length + iz) * inverse)
    w = inverse * (2 * poly * inverse + 1.0 / SQRT_PI)
    return np.maximum(0.0, w.real) * (factor / SQRT_PI)


def limits(spec, peaks, width):
    if spec.get("coordinate") == "δ":
        fixed = WINDOWS.get(normalize(spec["nucleus"]))
        if fixed:
            return fixed
    if not peaks:
        return 0.0, 1.0
    low, high = min(x for x, _ in peaks), max(x for x, _ in peaks)
    pad = max((high - low) * 0.06, 0.5, 6 * width)
    return low - pad, high + pad


def bounds(default, peaks, width):
    lo, hi = default
    span = hi - lo
    left, right = lo - BROWSE_MARGIN * span, hi + BROWSE_MARGIN * span
    if peaks:
        # Extend only where the actual signal would otherwise be inaccessible.
        pad = max(span * 0.012, min(3 * width, span * 0.05))
        low = min(x for x, _ in peaks)
        high = max(x for x, _ in peaks)
        if low < left:
            left = low - pad
        if high > right:
            right = high + pad
    return left, right, 0.0


def clamp(x0, x1, bounds):
    lo,hi,_ = bounds
    left,right=sorted((x0,x1))
    if not math.isfinite(left) or not math.isfinite(right):
        return lo,hi
    span=min(hi-lo,right-left)
    if left<lo:
        left,right=lo,lo+span
    elif right>hi:
        left,right=hi-span,hi
    # Only guard precision collapse. The spectral line width does not set a zoom limit.
    if right<=left:
        if left>=hi:
            return math.nextafter(hi,lo),hi
        return left,math.nextafter(left,hi)
    return left,right



def _knots(centers, width, lo, hi):
    """Include centres, half heights, dense cores and logarithmic tails even at high field."""
    base = np.linspace(
        lo, hi, min(4097, max(257, math.ceil(12 * (hi - lo) / width) + 1))
    )
    nearby = centers[(centers >= lo - 128 * width) & (centers <= hi + 128 * width)]
    if not nearby.size:
        return base
    grid = [base, nearby]
    # Use uniform sampling when it is more economical than per-line refinement.
    steps = math.ceil(12 * (hi - lo) / width)
    if steps <= min(MAX_POINTS, max(4096, nearby.size * 256)):
        grid = [
            np.linspace(lo, hi, max(steps + 1, 257)),
            nearby,
            nearby - width / 2,
            nearby + width / 2,
        ]
    else:
        # Cap the total allocation independently of the field and spin-system dimension.
        n = max(1, min(144, (MAX_POINTS - len(base)) // (2 * nearby.size)))
        if n >= 60:
            near = np.arange(1, min(96, n - 18) + 1) / 12.0
            offsets = np.r_[near, np.geomspace(near[-1] * 1.1, 1024, n - len(near))]
        else:
            offsets = np.r_[0.5, np.geomspace(0.1, 64.0, max(n - 1, 1))]
        delta = width * np.r_[-offsets, offsets]
        grid.append((nearby[:, None] + delta).ravel())
    values = np.concatenate(grid)
    return np.unique(values[(values >= lo) & (values <= hi)])


def _many(xs, centers, weights, widths, width):
    """Dense systems: exact cores with smooth far tails on successively coarser grids.

    Evaluate each line only over its own neighbourhood, plus the gradually decaying
    part beyond it. Interpolate smooth tails directly, never wrap them periodically.
    """
    ys = np.zeros_like(xs)
    # A dimensionless table avoids evaluating the complex profile for every sample.
    offsets = (
        width * np.r_[np.linspace(0.0, 12.0, 4801), np.geomspace(12.01, 1.0e10, 7600)]
    )
    table = profile(offsets, *widths)
    left = np.searchsorted(xs, centers - 12.0 * width)
    right = np.searchsorted(xs, centers + 12.0 * width, side="right")
    for i, (x, weight) in enumerate(zip(centers, weights)):
        if not i % 128:
            checkpoint()
        a, b = left[i], right[i]
        ys[a:b] += weight * np.interp(np.abs(xs[a:b] - x), offsets, table)
    if not widths[0]:
        return ys
    # Interpolate far values as a sum of bounded segments, retaining weak peaks.
    step = width * np.geomspace(
        12.0,
        max(12.01, (max(xs[-1], centers[-1]) - min(xs[0], centers[0])) / width + 1),
        384,
    )
    values = profile(step, *widths)
    slopes = np.zeros(len(xs) + 1)
    levels = np.zeros(len(xs) + 1)
    for start in range(0, len(centers), 256):
        checkpoint()
        sl = slice(start, start + 256)
        for sign in (-1, 1):
            loc = centers[sl, None] + sign * step
            pos = np.searchsorted(xs, loc, side="left" if sign < 0 else "right")
            a, b = (pos[:, 1:], pos[:, :-1]) if sign < 0 else (pos[:, :-1], pos[:, 1:])
            keep = b > a
            if not keep.any():
                continue
            rows, cols = np.nonzero(keep)
            m = (np.diff(values) / np.diff(step))[cols] * weights[sl][rows] * sign
            first = a[keep]
            last = b[keep]
            y = weights[sl][rows] * values[cols] + m * (xs[first] - loc[rows, cols])
            stop = y + m * (xs[np.minimum(last, len(xs) - 1)] - xs[first])
            np.add.at(slopes, first, m)
            np.add.at(slopes, last, -m)
            np.add.at(levels, first, y)
            np.add.at(levels, last, -stop)
    levels[1:-1] += np.cumsum(slopes[:-2]) * np.diff(xs)
    return ys + np.maximum(np.cumsum(levels[:-1]), 0.0)


def sample(peaks, lo, hi, widths, *, export=False):
    """Same physical response for side panel, viewport and data export."""
    width = effective(widths)
    if not len(peaks) or width <= 0:
        return np.array([lo, hi]), np.zeros(2)
    centers, weights = np.asarray(sorted(peaks), dtype=float).T
    # Equal frequencies add linearly, without treating the nuclei as equivalent.
    centers, idx = np.unique(centers, return_index=True)
    weights = np.add.reduceat(weights, idx)
    steps = math.ceil(12 * (hi - lo) / width)
    if export and steps <= MAX_POINTS:
        xs = np.linspace(lo, hi, max(steps + 1, 257))
    else:
        xs = _knots(centers, width, lo, hi)
    work = len(centers) * len(xs)
    if work > (1000000 if all(widths) else 8000000):
        return xs, _many(xs, centers, weights, widths, width)
    ys = np.zeros_like(xs)
    for i, (x, weight) in enumerate(zip(centers, weights)):
        if not i % 16:
            checkpoint()
        ys += weight * profile(xs - x, *widths)
    return xs, ys


def reduce_columns(x, y, pixels):
    """Decimate for painting only. Uniform sample indices fail on a nonuniform mesh."""
    if len(x) <= 2 * pixels or x[-1] <= x[0]:
        return x, y
    col = np.minimum(pixels - 1, ((x - x[0]) * (pixels / (x[-1] - x[0]))).astype(int))
    starts = np.r_[0, np.flatnonzero(np.diff(col)) + 1]
    lows = np.minimum.reduceat(y, starts)
    highs = np.maximum.reduceat(y, starts)
    group = np.cumsum(np.r_[0, np.diff(col) != 0])

    # Retain first occurrence of each extremum, including flat baselines.
    def indices(vals):
        hits = np.flatnonzero(y == vals[group])
        return hits[np.r_[True, np.diff(group[hits]) != 0]]

    idx = np.unique(np.r_[0, indices(lows), indices(highs), len(x) - 1])
    return x[idx], y[idx]
