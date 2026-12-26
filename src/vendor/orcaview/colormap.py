# -*- coding: utf-8 -*-
"""vendor.orcaview.colormap —— 科学可视化色带（属性着色 / ESP 表面共用）。

不依赖 matplotlib：预计算 LUT 查表。
- 原子电荷 / 发散属性默认采用蓝-白-红（蓝=负 → 白=0 → 红=正，精确翻转原 RdBu 锚点），
  并支持多预设样式与正负极性翻转（通过 ``get_charge_lut`` 读取）；
- ESP 静电势保留标准富电子红 → 缺电子蓝等预设；
- 也提供顺序色带供非对称数据。
"""
from __future__ import annotations

import numpy as np

from core.i18n import tr
from core.table_colors import get_charge_anchors_255

# 传统 RdBu 锚点（深红 → 浅红 → 白 → 浅蓝 → 深蓝，供 ESP 静电势等使用）
_RDBU_LEGACY_ANCHORS = np.array([
    (0.404, 0.000, 0.121),   # 深红
    (0.816, 0.408, 0.408),   # 浅红
    (0.965, 0.965, 0.965),   # 近白（0）
    (0.408, 0.588, 0.816),   # 浅蓝
    (0.020, 0.188, 0.510),   # 深蓝
], dtype=np.float64)

# 默认电荷锚点：精确翻转原 RdBu（深蓝=负 → 浅蓝 → 白=0 → 浅红 → 深红=正）
_RDBU_ANCHORS = _RDBU_LEGACY_ANCHORS[::-1].copy()

# 顺序色带（蓝 → 青 → 黄 → 红），用于非对称数据
_JET_ANCHORS = np.array([
    (0.000, 0.000, 0.510),
    (0.000, 0.000, 1.000),
    (0.000, 0.800, 1.000),
    (0.500, 1.000, 0.500),
    (1.000, 0.800, 0.000),
    (1.000, 0.300, 0.000),
    (0.510, 0.000, 0.000),
], dtype=np.float64)


# ESP 静电势鲜明红-白-蓝色带（负电势鲜红 → 0 近白 → 正电势鲜蓝，通透玻璃表面高对比度）
_ESP_RWB_ANCHORS = np.array([
    # Hold a bright primary channel at both ends and distinguish weak
    # potentials before the colour is mixed with a white background.
    (.904, .018, .053), (.969, .040, .071), (1., .095, .115),
    (1., .186, .191), (1., .303, .282), (1., .462, .421),
    (1., .645, .604), (1., .829, .806), (1., 1., 1.),
    (.796, .871, 1.), (.583, .738, 1.), (.379, .587, 1.),
    (.203, .431, 1.), (.107, .298, 1.), (.056, .195, 1.),
    (.046, .122, .979), (.042, .081, .897),
], dtype=np.float64)


def _interp(anchors: np.ndarray, n: int) -> np.ndarray:
    xs = np.linspace(0.0, 1.0, len(anchors))
    xq = np.linspace(0.0, 1.0, n)
    return np.stack([np.interp(xq, xs, anchors[:, c]) for c in range(3)], axis=1)


def _build_turbo_lut(n: int = 256) -> np.ndarray:
    """高分辨彩虹色带（多项式近似，零外部依赖）。"""
    t = np.linspace(0.0, 1.0, n, dtype=np.float64)
    r = np.clip(
        0.13572138 + t * (4.61539260 + t * (-42.66032258 + t * (132.13108234 + t * (-152.94239396 + t * 59.28637943)))),
        0.0, 1.0,
    )
    g = np.clip(
        0.09140261 + t * (2.19418839 + t * (4.84296658 + t * (-14.18503333 + t * (4.27729857 + t * 2.82956604)))),
        0.0, 1.0,
    )
    b = np.clip(
        0.10667330 + t * (12.64194608 + t * (-60.58204836 + t * (110.36276771 + t * (-89.90310912 + t * 27.34824973)))),
        0.0, 1.0,
    )
    return np.stack([r, g, b], axis=1)


RDBU = _interp(_RDBU_ANCHORS, 256)
RDBU_LEGACY = _interp(_RDBU_LEGACY_ANCHORS, 256)
ESP_RWB = _interp(_ESP_RWB_ANCHORS, 257)
JET = _interp(_JET_ANCHORS, 256)
TURBO = _build_turbo_lut(256)
# ESP 专用彩虹色带（红=负电势/富电子 → 绿=中性 → 蓝=正电势/缺电子）
TURBO_ESP = TURBO[::-1].copy()  # legacy 256-entry array exposed by viewport3d
# A separate, high-key rainbow for signed potentials. Avoid the dark
# brown/purple tips of Turbo; other scalar fields keep their original LUT.
ESP_RAINBOW = _interp(np.array([
    [.955,.032,.059], [1.,.325,.041], [1.,.72,.032], [.813,.933,.092],
    [.123,.856,.36], [.032,.856,.784], [.027,.703,.998],
    [.055,.398,1.], [.05,.126,.948],
]), 257)

ESP_COLORMAPS: dict[str, tuple[str, np.ndarray]] = {
    "bwr": (tr("红白蓝", _lang="zh_CN"), ESP_RWB),
    "turbo": (tr("彩虹渐变", _lang="zh_CN"), ESP_RAINBOW),
    "rdbu": (tr("经典红蓝", _lang="zh_CN"), RDBU_LEGACY),
    "rgyb": (tr("红灰蓝", _lang="zh_CN"), _interp(np.array([[.87,.1,.12],[.74,.75,.77],[.1,.27,.93]]), 257)),
    "rwg": (tr("红白绿", _lang="zh_CN"), _interp(np.array([[.83,.08,.15],[1.,1.,1.],[0.,.59,.36]]), 257)),
    "pwo": (tr("紫白橙", _lang="zh_CN"), _interp(np.array([[.37,.18,.70],[1.,1.,1.],[.93,.42,.03]]), 257)),
    "primary": (tr("线性红白蓝", _lang="zh_CN"),
                _interp(np.array([[1., 0., 0.], [1., 1., 1.], [0., 0., 1.]]), 257)),
}


def get_esp_lut(key: str) -> np.ndarray:
    name = str(key or "bwr").lower()
    lut = ESP_COLORMAPS.get(name.removesuffix("_r"), ESP_COLORMAPS["bwr"])[1]
    return lut[::-1] if name.endswith("_r") else lut


def get_charge_lut(
    preset: str | None = None,
    inverted: bool | None = None,
    n: int = 256,
) -> np.ndarray:
    """构建当前生效的电荷/自旋双向发散 256 级 LUT（与侧栏色标及表格单元格配色严格一致）。"""
    anchors_255 = get_charge_anchors_255(preset=preset, inverted=inverted)
    anchors = np.asarray(anchors_255, dtype=np.float64) / 255.0
    return _interp(anchors, n)


def map_esp_range(values, vmin: float, vmax: float, lut: np.ndarray = ESP_RWB) -> np.ndarray:
    """将标量按 [vmin, vmax] 映射为 RGB (N, 3)，支持对称或自定义截断区间。"""
    vals = np.asarray(values, dtype=np.float64).ravel()
    if vals.size == 0:
        return np.zeros((0, 3), dtype=np.float64)
    lo, hi = float(vmin), float(vmax)
    if hi <= lo:
        t = np.full_like(vals,.5)
    elif lo >= 0:
        t = .5 + .5*np.clip((vals-lo)/(hi-lo), 0., 1.)
    elif hi <= 0:
        t = .5*np.clip((vals-lo)/(hi-lo), 0., 1.)
    else:
        t = .5 + .5 * vals / np.where(vals<0, -lo, hi)
    # Interpolation makes reversal exact and avoids colour steps on narrow ranges.
    x = np.clip(t, 0., 1.) * (len(lut)-1)
    i = x.astype(np.intp)
    colors = lut[i] + (lut[np.minimum(i+1, len(lut)-1)] - lut[i]) * (x-i)[:, None]
    if np.shares_memory(lut, ESP_RWB):
        colors[np.abs(vals)<1.e-15] = 1.
    return colors


def esp_palette(scale, key="bwr", n=257):
    lut = get_esp_lut(key)
    samples = np.linspace(scale.low,scale.high,n)
    if scale.flat:
        samples[:] = (scale.minimum+scale.maximum)*.5
    return map_esp_range(samples,scale.low,scale.high,lut)


def lookup(lut: np.ndarray, t: np.ndarray) -> np.ndarray:
    """t ∈ [0,1] → RGB (…,3)。越界 clamp。"""
    u = np.clip(np.asarray(t, dtype=np.float64), 0.0, 1.0)
    i = np.clip((u * (len(lut) - 1)).astype(int), 0, len(lut) - 1)
    return lut[i]


def map_diverging(values, vmax: float | None = None, lut: np.ndarray | None = None) -> np.ndarray:
    """标量 → RGB (N,3)，按对称范围 [-vmax, +vmax] 映射（默认跟随当前电荷色标预设）。"""
    active_lut = get_charge_lut() if lut is None else lut
    vals = np.asarray(values, dtype=np.float64).ravel()
    if vmax is None or vmax <= 0:
        vmax = float(np.abs(vals).max()) if vals.size else 0.0
        vmax = vmax or 1.0
    t = 0.5 + 0.5 * (vals / vmax)
    return lookup(active_lut, t)


def map_sequential(values, vmin: float | None = None, vmax: float | None = None,
                   lut: np.ndarray = JET) -> np.ndarray:
    """标量 → RGB (N,3)，按 [vmin, vmax] 线性映射（顺序色带）。"""
    vals = np.asarray(values, dtype=np.float64).ravel()
    if vals.size == 0:
        return np.zeros((0, 3))
    if vmin is None:
        vmin = float(vals.min())
    if vmax is None:
        vmax = float(vals.max())
    span = (vmax - vmin) or 1.0
    t = (vals - vmin) / span
    return lookup(lut, t)
