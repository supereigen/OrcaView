# -*- coding: utf-8 -*-
"""spectrum_viewer.plot —— 线状谱展宽与数据导出（纯 numpy，可单测）。

把离散峰（x, y）按洛伦兹/高斯展宽成连续谱；供窗口绘制与导出。
"""
from __future__ import annotations

import math

import numpy as np


def broaden(peaks: list[tuple[float, float]], xmin: float, xmax: float,
            n: int = 2000, fwhm: float = 20.0,
            shape: str = "lorentzian") -> tuple[np.ndarray, np.ndarray]:
    """峰列表 -> (xs, ys)。**峰高保持**（峰高=强度，FWHM 只改变宽度，256 峰分块矩阵向量化）。

    - Lorentzian: L = A · (γ/2)² / ((x−x0)² + (γ/2)²)，γ = FWHM
    - Gaussian:   G = A · exp(−4ln2 (x−x0)² / FWHM²)
    """
    if not peaks or fwhm <= 0:
        return np.zeros(n), np.zeros(n)
    xs = np.linspace(xmin, xmax, n, dtype=np.float64)
    return xs,evaluate(peaks,xs,fwhm,shape)


def evaluate(peaks, xs, fwhm, shape, *, area=False):
    """Evaluate line profiles at arbitrary coordinates, optionally at unit integral."""
    xs = np.asarray(xs,dtype=float)
    ys = np.zeros_like(xs)
    nz_peaks = [(float(x0), float(a)) for x0, a in peaks if a != 0.0]
    if not nz_peaks:
        return ys
    pts = np.asarray(nz_peaks, dtype=np.float64)
    x0_all = pts[:, 0]
    a_all = pts[:, 1]
    fwhm_f = float(fwhm)
    if area:
        factor = (2.0*math.sqrt(math.log(2.)/math.pi) if shape=="gaussian" else 2.0/math.pi)
        a_all = a_all * (factor/fwhm_f)
    chunk = min(256,max(1,524288//max(1,len(xs))))
    if shape == "gaussian":
        inv_w2 = -4.0 * math.log(2.0) / (fwhm_f * fwhm_f)
        for s0 in range(0, len(x0_all), chunk):
            s1 = min(len(x0_all), s0 + chunk)
            dx = xs[None, :] - x0_all[s0:s1, None]
            ys += np.sum(a_all[s0:s1, None] * np.exp(inv_w2 * (dx * dx)), axis=0)
    else:  # lorentzian（默认）
        g2_sq = (0.5 * fwhm_f) ** 2
        for s0 in range(0, len(x0_all), chunk):
            s1 = min(len(x0_all), s0 + chunk)
            dx = xs[None, :] - x0_all[s0:s1, None]
            ys += np.sum((a_all[s0:s1, None] * g2_sq) / (dx * dx + g2_sq), axis=0)
    return ys


def autoscale(peaks: list[tuple[float, float]], pad: float = 0.06,
              fwhm: float = 0.0):
    """按峰位置与半峰宽给 x 范围（两端留足够展宽边距，防止边界峰被切）。"""
    if not peaks:
        return 0.0, 1.0
    xs = [p[0] for p in peaks]
    lo, hi = min(xs), max(xs)
    span = hi - lo
    if span <= 0:
        span = max(1.0, float(fwhm) * 6.0 if fwhm > 0 else 10.0)
    margin = max(pad * span, 2.5 * float(fwhm))
    return lo - margin, hi + margin


def to_transmittance(ys: np.ndarray, ref_max: float | None = None) -> np.ndarray:
    """吸光度/强度 → 红外透过率（%T），Beer–Lambert 律：T = 100 × 10^(-A)。

    将最大峰标定到 A_max = 1.0（最深峰约 10% T，基线严格 100% T），符合常规 IR 透过率谱习惯。
    """
    arr = np.asarray(ys, dtype=np.float64)
    if arr.size == 0:
        return arr.copy()
    peak = float(ref_max) if ref_max is not None else float(np.max(arr))
    if peak <= 1e-12:
        return np.full_like(arr, 100.0)
    norm_a = np.maximum(0.0, arr) / peak
    return 100.0 * np.power(10.0, -norm_a)


def export_xy(xs: np.ndarray, ys: np.ndarray, path: str) -> None:
    import file_output
    rows = [[f"{float(x):.6f}", f"{float(y):.6e}"] for x, y in zip(xs, ys)]
    file_output.export_table(path, ["x", "y"], rows, fmt="txt", overwrite=True).require_success()


def export_peaks(peaks: list[tuple[float, float]], path: str) -> None:
    import file_output
    rows = [[f"{float(x):.6f}", f"{float(y):.6e}"] for x, y in peaks]
    file_output.export_table(path, ["x", "intensity"], rows, fmt="txt", overwrite=True).require_success()
