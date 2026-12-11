# -*- coding: utf-8 -*-
"""core.table_colors —— 化学研究语义表格数值着色与电荷发散色标预设（纯 Python，无 Qt 依赖）。

所有调色板遵循量子化学与波谱学惯例，并保持浅底深字高对比度（WCAG AA+）：
- 谱峰强度（IR 强度 / Raman 活性 / UV-Vis fosc）：弱峰冷蓝 → 中峰暖米 → 强峰柔和红；
- 双向发散量（原子电荷 / 自旋布居 / ECD 旋转强度）：默认负值柔蓝 ← 中性白 → 正值柔红（支持多预设与正负翻转，与 3D 色标严格同步）；
- 化学键级（Mayer / Wiberg / Löwdin / 几何推断）：弱接触浅灰蓝 → 单键清青 → 芳香浅琥珀 → 双键暖杏 → 三键柔红；
- 核磁化学位移 δ：高场屏蔽冷蓝 → 低场去屏蔽暖珊瑚。

受 ``core.settings.get("table_value_coloring", True)`` 统一控制，关闭时返回 ``None``。
"""
from __future__ import annotations

import math

from core import settings
from core.i18n import tr

SETTINGS_KEY = "table_value_coloring"
CHARGE_PRESET_KEY = "charge_colormap_preset"
CHARGE_INVERT_KEY = "charge_colormap_inverted"
DEFAULT_CHARGE_PRESET = "classic"

RGB = tuple[int, int, int]
CellColors = tuple[RGB, RGB]  # (bg_rgb, fg_rgb)

# 谱峰强度 5 档柔和渐变：弱蓝 → 浅天蓝 → 暖米 → 暖珊瑚 → 强峰红
_INTENSITY_STOPS: tuple[tuple[float, RGB, RGB], ...] = (
    (0.00, (228, 240, 255), (30, 64, 128)),
    (0.25, (238, 247, 254), (36, 76, 124)),
    (0.50, (254, 248, 232), (112, 66, 20)),
    (0.75, (254, 224, 208), (138, 38, 28)),
    (1.00, (252, 196, 194), (136, 19, 55)),
)

# 电荷与双向发散色标预设目录（默认「经典蓝红」即原 RdBu 精确翻转：蓝=负 → 白=0 → 红=正）
CHARGE_COLORMAP_PRESETS: dict[str, dict[str, object]] = {
    "classic": {
        "name": tr("经典蓝红"),
        "neg_label": tr("蓝"),
        "pos_label": tr("红"),
        "anchors_255": (
            (5, 48, 130),
            (104, 150, 208),
            (246, 246, 246),
            (208, 104, 104),
            (103, 0, 31),
        ),
        "neg_cell": ((202, 224, 254), (30, 64, 175)),
        "pos_cell": ((252, 202, 202), (153, 27, 27)),
    },
    "vivid": {
        "name": tr("鲜明蓝红"),
        "neg_label": tr("钴蓝"),
        "pos_label": tr("鲜红"),
        "anchors_255": (
            (31, 64, 240),
            (133, 161, 252),
            (249, 249, 251),
            (251, 133, 133),
            (235, 31, 38),
        ),
        "neg_cell": ((210, 226, 255), (29, 78, 216)),
        "pos_cell": ((254, 205, 211), (190, 18, 60)),
    },
    "teal_amber": {
        "name": tr("青翠琥珀"),
        "neg_label": tr("青翠"),
        "pos_label": tr("琥珀"),
        "anchors_255": (
            (1, 102, 94),
            (90, 180, 172),
            (246, 246, 246),
            (226, 168, 85),
            (140, 81, 10),
        ),
        "neg_cell": ((204, 238, 233), (15, 118, 110)),
        "pos_cell": ((254, 230, 196), (154, 52, 18)),
    },
    "emerald_plum": {
        "name": tr("翠绿紫晶"),
        "neg_label": tr("翠绿"),
        "pos_label": tr("紫晶"),
        "anchors_255": (
            (27, 120, 55),
            (123, 196, 139),
            (246, 246, 246),
            (175, 141, 195),
            (118, 42, 131),
        ),
        "neg_cell": ((209, 244, 222), (21, 128, 61)),
        "pos_cell": ((239, 218, 250), (107, 33, 168)),
    },
    "slate_coral": {
        "name": tr("钢蓝珊瑚"),
        "neg_label": tr("钢蓝"),
        "pos_label": tr("珊瑚"),
        "anchors_255": (
            (42, 76, 125),
            (126, 160, 199),
            (247, 247, 248),
            (236, 145, 114),
            (184, 61, 37),
        ),
        "neg_cell": ((216, 229, 243), (30, 58, 108)),
        "pos_cell": ((253, 217, 204), (154, 46, 25)),
    },
}

_NEUTRAL_BG: RGB = (255, 255, 255)
_NEUTRAL_FG: RGB = (17, 24, 39)

# 化学键级分档（弱 / 单 / 芳香 / 双 / 三）
_BOND_WEAK: CellColors = ((238, 244, 252), (71, 85, 105))
_BOND_SINGLE: CellColors = ((236, 249, 244), (17, 94, 89))
_BOND_AROMATIC: CellColors = ((254, 246, 220), (146, 64, 14))
_BOND_DOUBLE: CellColors = ((254, 231, 208), (154, 52, 18))
_BOND_TRIPLE: CellColors = ((252, 206, 206), (153, 27, 27))


def is_enabled() -> bool:
    """是否开启表格数值化学着色（默认开启）。"""
    return bool(settings.get(SETTINGS_KEY, True))


def get_charge_preset_key(preset: str | None = None) -> str:
    """读取当前生效的电荷色标预设键名。"""
    raw = preset if preset is not None else settings.get(CHARGE_PRESET_KEY, DEFAULT_CHARGE_PRESET)
    key = str(raw or DEFAULT_CHARGE_PRESET).strip().lower()
    return key if key in CHARGE_COLORMAP_PRESETS else DEFAULT_CHARGE_PRESET


def is_charge_inverted(inverted: bool | None = None) -> bool:
    """读取是否翻转电荷色标正负极性（默认 False：红=正 / 蓝=负）。"""
    if inverted is not None:
        return bool(inverted)
    return bool(settings.get(CHARGE_INVERT_KEY, False))


def get_charge_anchors_255(
    preset: str | None = None,
    inverted: bool | None = None,
) -> tuple[RGB, ...]:
    """返回当前电荷色标的 5 个 RGB (0..255) 锚点（从负端 t=0 到正端 t=1）。"""
    entry = CHARGE_COLORMAP_PRESETS[get_charge_preset_key(preset)]
    anchors: tuple[RGB, ...] = tuple(entry["anchors_255"])  # type: ignore[arg-type]
    return tuple(reversed(anchors)) if is_charge_inverted(inverted) else anchors


def get_charge_polarity_summary(
    preset: str | None = None,
    inverted: bool | None = None,
) -> tuple[str, str]:
    """返回当前色标的 (负端颜色名, 正端颜色名)。"""
    from core.i18n import _source_text
    entry = CHARGE_COLORMAP_PRESETS[get_charge_preset_key(preset)]
    neg_src = _source_text(str(entry["neg_label"])) or str(entry["neg_label"])
    pos_src = _source_text(str(entry["pos_label"])) or str(entry["pos_label"])
    neg_lbl, pos_lbl = tr(neg_src), tr(pos_src)
    return (pos_lbl, neg_lbl) if is_charge_inverted(inverted) else (neg_lbl, pos_lbl)


def _resolve_charge_cells(
    preset: str | None = None,
    inverted: bool | None = None,
) -> tuple[CellColors, CellColors]:
    entry = CHARGE_COLORMAP_PRESETS[get_charge_preset_key(preset)]
    neg_cell: CellColors = entry["neg_cell"]  # type: ignore[assignment]
    pos_cell: CellColors = entry["pos_cell"]  # type: ignore[assignment]
    return (pos_cell, neg_cell) if is_charge_inverted(inverted) else (neg_cell, pos_cell)


def _lerp_rgb(a: RGB, b: RGB, t: float) -> RGB:
    t = max(0.0, min(1.0, float(t)))
    return (
        int(round(a[0] + (b[0] - a[0]) * t)),
        int(round(a[1] + (b[1] - a[1]) * t)),
        int(round(a[2] + (b[2] - a[2]) * t)),
    )


def _sample_stops(stops: tuple[tuple[float, RGB, RGB], ...], t: float) -> CellColors:
    t = max(0.0, min(1.0, float(t)))
    for i in range(len(stops) - 1):
        t0, bg0, fg0 = stops[i]
        t1, bg1, fg1 = stops[i + 1]
        if t <= t1 or i == len(stops) - 2:
            span = max(1e-12, t1 - t0)
            local = (t - t0) / span
            return _lerp_rgb(bg0, bg1, local), _lerp_rgb(fg0, fg1, local)
    return stops[-1][1], stops[-1][2]


def intensity_colors(
    value: float | None,
    vmax: float,
    *,
    enabled: bool | None = None,
) -> CellColors | None:
    """非负谱峰强度着色（IR 强度 / Raman 活性 / UV-Vis 振子强度）：越蓝越弱，越红越强。

    采用平方根压缩使中等强度特征峰与极强峰均具清晰层次。
    """
    if enabled is None:
        enabled = is_enabled()
    if not enabled or value is None or not math.isfinite(value):
        return None
    v = max(0.0, float(value))
    if not math.isfinite(vmax) or vmax <= 1e-12:
        return _INTENSITY_STOPS[0][1], _INTENSITY_STOPS[0][2]
    frac = min(1.0, v / float(vmax))
    t = math.sqrt(frac)
    return _sample_stops(_INTENSITY_STOPS, t)


def diverging_colors(
    value: float | None,
    vmax: float,
    *,
    enabled: bool | None = None,
    preset: str | None = None,
    inverted: bool | None = None,
) -> CellColors | None:
    """正负对称发散量着色（电荷 / 自旋 / ECD 旋转强度）：随电荷色标预设与翻转设置同步变化。"""
    if enabled is None:
        enabled = is_enabled()
    if not enabled or value is None or not math.isfinite(value):
        return None
    if not math.isfinite(vmax) or vmax <= 1e-12:
        return None
    u = max(-1.0, min(1.0, float(value) / float(vmax)))
    mag = abs(u) ** 0.8
    if mag < 0.03:
        return None
    (neg_bg, neg_fg), (pos_bg, pos_fg) = _resolve_charge_cells(preset, inverted)
    if u < 0.0:
        return _lerp_rgb(_NEUTRAL_BG, neg_bg, mag), _lerp_rgb(_NEUTRAL_FG, neg_fg, min(1.0, mag * 1.15))
    return _lerp_rgb(_NEUTRAL_BG, pos_bg, mag), _lerp_rgb(_NEUTRAL_FG, pos_fg, min(1.0, mag * 1.15))


def bond_order_colors(order: float | None, *, enabled: bool | None = None) -> CellColors | None:
    """化学键级语义着色（弱相互作用 / 单键 / 芳香键 / 双键 / 三键）。"""
    if enabled is None:
        enabled = is_enabled()
    if not enabled or order is None or not math.isfinite(order):
        return None
    val = float(order)
    if val < 0.50:
        return _BOND_WEAK
    if val < 1.25:
        return _BOND_SINGLE
    if val < 1.75:
        return _BOND_AROMATIC
    if val < 2.45:
        return _BOND_DOUBLE
    return _BOND_TRIPLE


def shift_colors(
    value: float | None,
    vmin: float,
    vmax: float,
    *,
    enabled: bool | None = None,
) -> CellColors | None:
    """NMR 化学位移 δ 着色：高场（低 δ，屏蔽）偏冷蓝，低场（高 δ，去屏蔽）偏暖红。"""
    if enabled is None:
        enabled = is_enabled()
    if not enabled or value is None or not math.isfinite(value):
        return None
    if not (math.isfinite(vmin) and math.isfinite(vmax)) or vmax - vmin <= 1e-9:
        return None
    t = max(0.0, min(1.0, (float(value) - float(vmin)) / float(vmax - vmin)))
    return _sample_stops(_INTENSITY_STOPS, t)
