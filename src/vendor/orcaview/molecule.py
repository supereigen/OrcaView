# -*- coding: utf-8 -*-
"""vendor.orcaview.molecule —— 分子球棍与多键级圆柱统一网格生成（全查看器 100% 一致外观）。

供 structure_viewer / orbital_viewer / density_viewer 共用，确保轨道查看器与主分子查看器
的原子半径、高饱和论文 CPK 配色、双/三/芳香多线圆柱键与平滑解析法线完全一致。
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from core.elements import lookup
from core.i18n import tr
from vendor.orcaview.bonds import perceive_bond_orders

_BRIGHT_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (248, 250, 252),
    "C":  (94, 100, 110),
    "N":  (42, 96, 245),
    "O":  (232, 34, 38),
    "F":  (76, 196, 86),
    "P":  (245, 130, 18),
    "S":  (235, 198, 20),
    "Cl": (34, 197, 94),
    "Br": (185, 42, 42),
    "I":  (147, 51, 234),
}

_NATURE_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (242, 244, 247),
    "C":  (112, 121, 134),
    "N":  (72, 120, 196),
    "O":  (218, 76, 70),
    "F":  (112, 188, 132),
    "P":  (228, 138, 62),
    "S":  (224, 186, 68),
    "Cl": (76, 178, 114),
    "Br": (176, 78, 72),
    "I":  (142, 92, 186),
    "B":  (232, 168, 138),
    "Si": (182, 154, 126),
    "Al": (166, 178, 194),
    "Fe": (208, 114, 62),
    "Cu": (206, 124, 72),
    "Pt": (162, 168, 184),
    "Pd": (64, 136, 146),
    "Au": (222, 178, 64),
    "Ru": (58, 148, 152),
    "Ir": (66, 112, 164),
}

_SCIENCE_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (248, 250, 252),
    "C":  (74, 84, 98),
    "N":  (37, 99, 235),
    "O":  (225, 29, 72),
    "F":  (16, 185, 129),
    "P":  (234, 88, 12),
    "S":  (234, 179, 8),
    "Cl": (5, 150, 105),
    "Br": (159, 18, 57),
    "I":  (126, 34, 206),
    "Al": (148, 163, 184),
    "Fe": (217, 119, 6),
    "Cu": (217, 119, 6),
    "Pt": (99, 102, 241),
    "Pd": (13, 148, 136),
    "Au": (234, 179, 8),
}

_CYLVIEW_OVERRIDES: dict[str, tuple[int, int, int]] = {
    "H":  (250, 251, 253),
    "C":  (124, 132, 145),
    "N":  (74, 138, 232),
    "O":  (232, 74, 74),
    "F":  (102, 204, 138),
    "P":  (242, 148, 54),
    "S":  (238, 202, 68),
    "Cl": (68, 194, 124),
    "Br": (184, 68, 68),
    "I":  (154, 88, 214),
    "Cu": (218, 136, 78),
    "Pt": (176, 182, 198),
}

# 全软件唯一分子骨架/显示样式预设单一事实来源（设置中心 / 显示设置 / 主查看器 / 编辑器 / 轨道 / 表面共用）
SKELETON_PRESETS: dict[str, dict] = {
    "motong": {
        "label": "陶瓷球棍（默认）",
        "tip": "饱满柔和的陶瓷高光球体与浅灰圆柱化学键，日常浏览与汇报均衡。",
        "material": "ceramic",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 1.25,
        "bond_radius": 0.064,
        "bond_color": (0.69, 0.71, 0.74),
        "color_overrides": None,
        "publication": False,
    },
    "graphite_satin": {
        "label": "石墨球棍",
        "tip": "深石墨碳与纯白氢柔光立体球体，搭配标准粗细的浅灰圆柱化学键。",
        "material": "graphite_satin",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 1.24,
        "bond_radius": 0.064,
        "bond_color": (0.76, 0.78, 0.82),
        "color_overrides": {
            "C": (0.29, 0.32, 0.37),
            "H": (0.98, 0.99, 1.00),
            "N": (0.16, 0.37, 0.95),
            "O": (0.90, 0.14, 0.15),
        },
        "publication": False,
    },
    "gaussview": {
        "label": "高光球棍",
        "tip": "亮灰碳、雪白氢配色与硬质高光塑料质感球棍。",
        "material": "hard_plastic",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 1.08,
        "bond_radius": 0.088,
        "bond_color": (0.855, 0.862, 0.875),
        "color_overrides": {
            "C": (0.585, 0.592, 0.605),
            "H": (0.975, 0.980, 0.990),
            "N": (0.098, 0.098, 0.898),
            "O": (0.898, 0.000, 0.000),
        },
        "publication": False,
    },
    "standard": {
        "label": "经典球棍",
        "tip": "传统 CPK 配色与标准双色半键球棍比例。",
        "material": "standard",
        "bg": "#FFFFFF",
        "scheme": "classic",
        "atom_scale": 1.00,
        "bond_radius": 0.050,
        "bond_color": None,
        "color_overrides": None,
        "publication": False,
    },
    "slim_cpk": {
        "label": "纤细球棍",
        "tip": "紧凑型球径与利落双色键，减少对轨道等值面与表面的遮挡。",
        "material": "standard",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 0.82,
        "bond_radius": 0.055,
        "bond_color": None,
        "color_overrides": None,
        "publication": False,
    },
    "cylview": {
        "label": "柔光渐变",
        "tip": "通透镜面高光与双色跟随原子渐变化学键，适合期刊配图。",
        "material": "cylview",
        "bg": "#FFFFFF",
        "scheme": "cylview",
        "atom_scale": 1.18,
        "bond_radius": 0.080,
        "bond_color": None,
        "color_overrides": None,
        "publication": False,
    },
    "nature_matte": {
        "label": "莫兰迪哑光",
        "tip": "低刺激学术莫兰迪色板、哑光柔射照明与轻柔环境遮蔽。",
        "material": "nature_matte",
        "bg": "#FFFFFF",
        "scheme": "nature",
        "atom_scale": 1.08,
        "bond_radius": 0.074,
        "bond_color": (0.76, 0.79, 0.83),
        "color_overrides": None,
        "publication": True,
    },
    "science_minimal": {
        "label": "高对比描边",
        "tip": "精炼球径、高对比主色与利落深色外轮廓线。",
        "material": "science_minimal",
        "bg": "#FFFFFF",
        "scheme": "science",
        "atom_scale": 0.92,
        "bond_radius": 0.056,
        "bond_color": (0.48, 0.54, 0.62),
        "color_overrides": None,
        "publication": True,
    },
    "organometallic": {
        "label": "金属配位",
        "tip": "针对过渡金属配合物与团簇优化：锐利金属镜面与纤细配体骨架。",
        "material": "metallic",
        "bg": "#FFFFFF",
        "scheme": "science",
        "atom_scale": 1.12,
        "bond_radius": 0.052,
        "bond_color": (0.74, 0.77, 0.82),
        "color_overrides": None,
        "publication": True,
    },
    "vmd_classic_cyan": {
        "label": "青碳球棍",
        "tip": "青色碳原子球棍与高光瓷釉材质。",
        "material": "vmd_glossy",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 0.94,
        "bond_radius": 0.082,
        "bond_color": None,
        "color_overrides": {
            "C": (0.16, 0.68, 0.68),
            "O": (0.94, 0.08, 0.08),
            "N": (0.08, 0.16, 0.94),
            "H": (0.96, 0.96, 0.96),
        },
        "publication": True,
    },
    "vmd_gray_cpk": {
        "label": "灰碳球棍",
        "tip": "中性灰碳紧凑球棍，适合搭配高对比青黄轨道。",
        "material": "vmd_glossy",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 0.88,
        "bond_radius": 0.074,
        "bond_color": None,
        "color_overrides": {"C": (0.44, 0.44, 0.44)},
        "publication": True,
    },
    "tan_opaque": {
        "label": "暖沙球棍",
        "tip": "暖沙棕碳骨架搭配清晰深色轮廓与锐利高光。",
        "material": "tan_opaque",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 0.96,
        "bond_radius": 0.072,
        "bond_color": None,
        "color_overrides": {"C": (0.70, 0.56, 0.36)},
        "publication": True,
    },
    "licorice": {
        "label": "等径棒状",
        "tip": "等径光洁棒状模式，适合大分子、超分子与孔道骨架展示。",
        "material": "nature_matte",
        "bg": "#FFFFFF",
        "scheme": "nature",
        "atom_scale": 0.52,
        "bond_radius": 0.115,
        "bond_color": None,
        "color_overrides": None,
        "publication": True,
    },
    "spacefill": {
        "label": "空间填充",
        "tip": "饱满范德华球填充模式，直观呈现立体位阻与分子堆积。",
        "material": "ceramic",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 2.45,
        "bond_radius": 0.045,
        "bond_color": None,
        "color_overrides": None,
        "publication": True,
    },
    "mono_silver": {
        "label": "单色银灰",
        "tip": "中性银灰单色骨架，适合与高饱和轨道等值面或 ESP 表面搭配。",
        "material": "ceramic",
        "bg": "#FFFFFF",
        "scheme": "mono",
        "mono_color": (188, 194, 204),
        "atom_scale": 1.02,
        "bond_radius": 0.062,
        "bond_color": (0.74, 0.76, 0.80),
        "color_overrides": None,
        "publication": True,
    },
    "goodsell": {
        "label": "扁平插画",
        "tip": "高环境光平涂科研插画风与清晰黑色外轮廓。",
        "material": "goodsell",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 1.10,
        "bond_radius": 0.068,
        "bond_color": None,
        "color_overrides": None,
        "publication": True,
    },
    "edgy": {
        "label": "深描边哑光",
        "tip": "低反光哑光球体搭配锐利深色轮廓边，边界层次清晰。",
        "material": "edgy",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 1.06,
        "bond_radius": 0.064,
        "bond_color": None,
        "color_overrides": None,
        "publication": True,
    },
    "modern_dark": {
        "label": "深灰细棍",
        "tip": "极细深石墨碳骨架，适合搭配冷色调半透明轨道。",
        "material": "standard",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 0.48,
        "bond_radius": 0.044,
        "bond_color": None,
        "color_overrides": {"C": (0.12, 0.13, 0.16)},
        "publication": True,
    },
    "esp_cyan_cpk": {
        "label": tr("亮青球棍", _lang="zh_CN"),
        "tip": tr("青碳球棍与多点高光。所有键显示为单棍，保留原始键级。", _lang="zh_CN"),
        "material": "cyan_beads",
        "bg": "#FFFFFF",
        "scheme": "bright",
        "atom_scale": 1.66,
        "bond_radius": 0.075,
        "bond_color": None,
        "color_overrides": {
            "C": (.08, .74, .74), "O": (1., .015, .025),
            "N": (.03, .045, 1.), "H": (.905, .90, .90),
        },
        "publication": True,
    },
}

STYLE_PRESETS = SKELETON_PRESETS


def resolve_preset_appearance(preset: str, *, bg: str | None = None,
                              base: dict | None = None) -> dict:
    """将预设键名解析为完整外观字典（保证写入设置或跨窗口同步时无残留旧参数）。"""
    key = preset if preset in SKELETON_PRESETS else "motong"
    spec = SKELETON_PRESETS[key]
    out = dict(base) if isinstance(base, dict) else {}
    out.update({
        "preset": key,
        "bg": str(bg) if bg else str(spec.get("bg", "#FFFFFF")),
        "scheme": str(spec.get("scheme", "bright")),
        "atom_scale": float(spec.get("atom_scale", 1.25)),
        "bond_radius": float(spec.get("bond_radius", 0.064)),
        "bond_color": spec.get("bond_color"),
        "bond_uniform_explicit": False,
        "color_overrides": spec.get("color_overrides"),
        "publication": bool(spec.get("publication", False)),
    })
    if "mono_color" in spec:
        out["mono_color"] = tuple(spec["mono_color"])
    elif "mono_color" not in out:
        out["mono_color"] = (100, 116, 139)
    return out


def preset_material(preset: str | None) -> str:
    """按统一预设键名返回对应的 MatCap 材质键。"""
    key = str(preset or "motong")
    spec = SKELETON_PRESETS.get(key, SKELETON_PRESETS["motong"])
    return str(spec.get("material", "ceramic"))


def icosphere(subdiv: int) -> tuple[np.ndarray, np.ndarray]:
    """Share generation across canvases, keep callers' writable buffers independent."""
    vertices, faces = _sphere_template(subdiv)
    return vertices.copy(), faces.copy()


@lru_cache(maxsize=6)
def _sphere_template(subdiv: int) -> tuple[np.ndarray, np.ndarray]:
    """单位 icosphere。返回 (verts (V,3), faces (F,3))。"""
    t = (1.0 + 5.0 ** 0.5) / 2.0
    verts = np.array([
        [-1,  t,  0], [1,  t,  0], [-1, -t,  0], [1, -t,  0],
        [0, -1,  t], [0,  1,  t], [0, -1, -t], [0,  1, -t],
        [ t,  0, -1], [t,  0,  1], [-t,  0, -1], [-t,  0,  1],
    ], dtype=np.float64) / np.sqrt(1 + t * t)
    faces = np.array([
        [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
        [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
        [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
        [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
    ], dtype=np.int64)
    for _ in range(subdiv):
        verts, faces = _subdivide(verts, faces)
    return verts, faces


def _subdivide(verts, faces):
    cache: dict[tuple[int, int], int] = {}
    new_points: list[np.ndarray] = []

    def mid_idx(i, j):
        key = (i, j) if i < j else (j, i)
        idx = cache.get(key)
        if idx is None:
            m = verts[i] + verts[j]
            idx = len(verts) + len(new_points)
            new_points.append(m / np.linalg.norm(m))
            cache[key] = idx
        return idx

    out = []
    for a, b, c in faces:
        ab, bc, ca = mid_idx(a, b), mid_idx(b, c), mid_idx(c, a)
        out += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
    if new_points:
        verts = np.vstack([verts, np.array(new_points)])
    return verts, np.array(out, dtype=np.int64)


def cylinder_template(radial: int = 24) -> tuple[np.ndarray, np.ndarray]:
    ang = 2.0 * np.pi * np.arange(radial) / radial
    ring = np.column_stack([np.cos(ang), np.sin(ang), np.zeros(radial)])
    verts = np.vstack([ring, ring + np.array([0.0, 0.0, 1.0])])
    i = np.arange(radial)
    n = (i + 1) % radial
    bottom = np.column_stack([i, n, i + radial])
    top = np.column_stack([n, n + radial, i + radial])
    return verts, np.vstack([bottom, top]).astype(np.int64)


def _capped_cylinder_template(radial: int = 24) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """带两端封盖与轴向法线的圆柱模板（消除芳香虚线柱体的空心开口）。"""
    ang = 2.0 * np.pi * np.arange(radial) / radial
    cos_a, sin_a = np.cos(ang), np.sin(ang)
    ring0 = np.column_stack([cos_a, sin_a, np.zeros(radial)])
    ring1 = np.column_stack([cos_a, sin_a, np.ones(radial)])
    side_n = np.column_stack([cos_a, sin_a, np.zeros(radial)])
    # 独立封盖顶点以保持清晰轴向法线（不与柱面平滑法线混叠）
    c_bot = np.array([[0.0, 0.0, 0.0]])
    c_top = np.array([[0.0, 0.0, 1.0]])
    verts = np.vstack([ring0, ring1, ring0, c_bot, ring1, c_top])
    n_bot = np.tile(np.array([0.0, 0.0, -1.0]), (radial + 1, 1))
    n_top = np.tile(np.array([0.0, 0.0, 1.0]), (radial + 1, 1))
    norms = np.vstack([side_n, side_n, n_bot, n_top])

    i = np.arange(radial)
    n = (i + 1) % radial
    side_f = np.vstack([np.column_stack([i, n, i + radial]), np.column_stack([n, n + radial, i + radial])])
    bot_ring_off = 2 * radial
    bot_ctr = 3 * radial
    # 底盖外向法线朝 -z（顺时针绕序）
    bot_f = np.column_stack([np.full(radial, bot_ctr), bot_ring_off + n, bot_ring_off + i])
    top_ring_off = 3 * radial + 1
    top_ctr = 4 * radial + 1
    # 顶盖外向法线朝 +z（逆时针绕序）
    top_f = np.column_stack([np.full(radial, top_ctr), top_ring_off + i, top_ring_off + n])
    return verts, np.vstack([side_f, bot_f, top_f]).astype(np.int64), norms


_FORWARD_NEIGHBORS = (
    (1, 0, 0), (0, 1, 0), (0, 0, 1),
    (1, 1, 0), (1, -1, 0),
    (1, 0, 1), (1, 0, -1),
    (0, 1, 1), (0, 1, -1),
    (1, 1, 1), (1, 1, -1), (1, -1, 1), (1, -1, -1),
)


def guess_bonds_fast(symbols: list[str], coords: np.ndarray, *,
                     tol: float = 0.45, min_dist: float = 0.4) -> list[tuple[int, int]]:
    """基于空间网格哈希（Cell-List）的 O(N) 线性内存成键推断，彻底消除 5,000 原子 1 GB 全配对矩阵。"""
    n = len(symbols)
    if n < 2:
        return []
    pts = np.asarray(coords, dtype=np.float64).reshape(n, 3)
    rc = np.array([lookup(s)["rcov"] for s in symbols], dtype=np.float64)
    min_d2 = float(min_dist) * float(min_dist)

    if n <= 128:
        diff = pts[:, None, :] - pts[None, :, :]
        d2 = np.einsum("ijk,ijk->ij", diff, diff)
        iu, ju = np.triu_indices(n, k=1)
        cut = rc[iu] + rc[ju] + tol
        ok = (d2[iu, ju] > min_d2) & (d2[iu, ju] < cut * cut)
        return [(int(i), int(j)) for i, j in zip(iu[ok], ju[ok])]

    h = max(1.0, float(2.0 * np.max(rc) + tol))
    cell_ids = np.floor(pts / h).astype(np.int64)
    buckets: dict[tuple[int, int, int], list[int]] = {}
    for idx in range(n):
        key = (int(cell_ids[idx, 0]), int(cell_ids[idx, 1]), int(cell_ids[idx, 2]))
        buckets.setdefault(key, []).append(idx)

    pairs: list[tuple[int, int]] = []
    for key, idxs in buckets.items():
        arr_a = np.asarray(idxs, dtype=np.intp)
        m = len(arr_a)
        if m >= 2:
            pa = pts[arr_a]
            diff = pa[:, None, :] - pa[None, :, :]
            d2 = np.einsum("ijk,ijk->ij", diff, diff)
            iu, ju = np.triu_indices(m, k=1)
            ra = rc[arr_a]
            cut = ra[iu] + ra[ju] + tol
            ok = (d2[iu, ju] > min_d2) & (d2[iu, ju] < cut * cut)
            for a_i, b_i in zip(arr_a[iu[ok]], arr_a[ju[ok]]):
                ai, bi = int(a_i), int(b_i)
                pairs.append((ai, bi) if ai < bi else (bi, ai))

        cx, cy, cz = key
        pa = pts[arr_a]
        ra = rc[arr_a]
        for dx, dy, dz in _FORWARD_NEIGHBORS:
            nb = buckets.get((cx + dx, cy + dy, cz + dz))
            if not nb:
                continue
            arr_b = np.asarray(nb, dtype=np.intp)
            pb = pts[arr_b]
            rb = rc[arr_b]
            diff = pa[:, None, :] - pb[None, :, :]
            d2 = np.einsum("ijk,ijk->ij", diff, diff)
            cut = ra[:, None] + rb[None, :] + tol
            ii, jj = np.nonzero((d2 > min_d2) & (d2 < cut * cut))
            for a_i, b_i in zip(arr_a[ii], arr_b[jj]):
                ai, bi = int(a_i), int(b_i)
                pairs.append((ai, bi) if ai < bi else (bi, ai))

    pairs.sort()
    return pairs


def atom_radius(symbol: str) -> float:
    """与主查看器完全一致的球棍半径（Å）：0.13 + 0.16*rcov。"""
    return 0.13 + 0.16 * lookup(symbol)["rcov"]


def display_color(symbol: str, scheme: str = "bright",
                  mono: tuple[int, int, int] | None = None,
                  color_overrides: dict[str, tuple[float, float, float]] | None = None) -> np.ndarray:
    """全软件统一高饱和/学术 CPK 显示色（RGB 0..1，支持 6 种色板与单元素色表覆写）。"""
    if color_overrides and symbol in color_overrides:
        ov = color_overrides[symbol]
        arr = np.asarray(ov, dtype=np.float64)
        return arr / 255.0 if float(np.max(arr)) > 1.0 else arr
    if scheme == "mono":
        r, g, b = mono or (100, 116, 139)
        return np.array([r, g, b], dtype=np.float64) / 255.0
    r, g, b = lookup(symbol)["color"]
    if scheme == "classic":
        if r > 225 and g > 225 and b > 225:
            r, g, b = 168, 168, 173
        elif r + g + b > 690:
            k = 690.0 / (r + g + b)
            r, g, b = int(r * k), int(g * k), int(b * k)
        return np.array([r, g, b], dtype=np.float64) / 255.0
    palette_map = {
        "bright": _BRIGHT_OVERRIDES,
        "nature": _NATURE_OVERRIDES,
        "science": _SCIENCE_OVERRIDES,
        "cylview": _CYLVIEW_OVERRIDES,
    }
    ov_table = palette_map.get(scheme, _BRIGHT_OVERRIDES)
    if symbol in ov_table:
        r, g, b = ov_table[symbol]
    elif r >= 235 and g >= 235 and b >= 235:
        r, g, b = (242, 244, 247) if scheme == "nature" else (248, 250, 252)
    elif max(r, g, b) < 115:
        t = 0.30 if scheme == "nature" else 0.25
        r, g, b = (int(c + (255 - c) * t) for c in (r, g, b))
    return np.array([r, g, b], dtype=np.float64) / 255.0


def build_atom_mesh(symbols: list[str], coords: np.ndarray,
                    subdiv: int = 3, scale: float = 1.0,
                    scheme: str = "bright",
                    mono: tuple[int, int, int] | None = None,
                    color_overrides: dict[str, tuple[float, float, float]] | None = None) -> dict:
    """所有原子拼成一张球网格，附精确解析球面法线（非索引三角面兼容 GPU 直写）。"""
    tpl_v, tpl_f = icosphere(subdiv)
    n_at = len(symbols)
    if n_at == 0:
        z = np.zeros((0, 3), dtype=np.float32)
        return {"vertices": z, "faces": np.zeros((0, 3), dtype=np.uint32),
                "colors": z, "normals": z}
    nv = len(tpl_v)
    radii = np.array([atom_radius(s) * scale for s in symbols], dtype=np.float64)[:, None]
    verts = (tpl_v[None, :, :] * radii[:, None, :]
             + np.asarray(coords, dtype=np.float64)[:, None, :]).reshape(n_at * nv, 3)
    offsets = (np.arange(n_at) * nv)[:, None]
    faces = (tpl_f[None, :, :] + offsets[:, None, :]).reshape(-1, 3)
    cols = np.array(
        [display_color(s, scheme=scheme, mono=mono, color_overrides=color_overrides) for s in symbols],
        dtype=np.float32,
    )
    colors = np.repeat(cols, nv, axis=0)
    # 单位球模板坐标即精确解析法线
    unit_n = np.tile(tpl_v.astype(np.float32), (n_at, 1))
    return {
        "vertices": verts.astype(np.float32),
        "faces": faces.astype(np.uint32),
        "colors": colors,
        "normals": unit_n,
    }


def build_ball_stick_meshes(symbols: list[str], coords: np.ndarray, *,
                            appearance: dict | None = None,
                            subdiv: int = 3, radial: int = 24) -> tuple[dict, dict]:
    """构建与主分子查看器完全一致的球网格 + 多键级（单/双/三/芳香）圆柱网格。"""
    app = appearance or {}
    scheme = str(app.get("scheme", "bright"))
    mono = tuple(app.get("mono_color", (100, 116, 139)))
    atom_scale = float(app.get("atom_scale", 1.25))
    bond_r = float(app.get("bond_radius", 0.064))
    bond_col = app.get("bond_color", (0.69, 0.71, 0.74)) if "bond_color" in app else (0.69, 0.71, 0.74)
    color_overrides = app.get("color_overrides")

    pts = np.asarray(coords, dtype=np.float64)
    atoms_mesh = build_atom_mesh(symbols, pts, subdiv=subdiv, scale=atom_scale,
                                 scheme=scheme, mono=mono, color_overrides=color_overrides)

    # 基于空间网格哈希推断成键与化学键级（O(N) 线性内存）
    n = len(symbols)
    bonds = guess_bonds_fast(symbols, pts, tol=0.45, min_dist=0.4) if n >= 2 else []
    orders = perceive_bond_orders(symbols, pts, bonds) if bonds else []
    if app.get("preset") == "esp_cyan_cpk":
        orders = [1.] * len(bonds)

    if not bonds:
        z = np.zeros((0, 3), dtype=np.float32)
        return atoms_mesh, {"vertices": z, "faces": np.zeros((0, 3), dtype=np.uint32),
                            "colors": z, "normals": z}

    tpl_v, tpl_f = cylinder_template(radial)
    tpl_n = tpl_v.copy()
    tpl_n[:, 2] = 0.0
    cap_v, cap_f, cap_n = _capped_cylinder_template(radial)

    # 计算相邻键方向以让双键/芳香键位于分子平面内
    nbrs: dict[int, list[int]] = {i: [] for i in range(n)}
    for i, j in bonds:
        nbrs[i].append(j)
        nbrs[j].append(i)

    def _bond_perp(i: int, j: int, z_ax: np.ndarray) -> np.ndarray:
        for nb in nbrs[i] + nbrs[j]:
            if nb != i and nb != j:
                u = pts[nb] - pts[i]
                proj = u - np.dot(u, z_ax) * z_ax
                ln = float(np.linalg.norm(proj))
                if ln > 1e-4:
                    return proj / ln
        ref = np.array([0.0, 0.0, 1.0]) if abs(z_ax[2]) < 0.8 else np.array([1.0, 0.0, 0.0])
        p = np.cross(z_ax, ref)
        return p / max(1e-12, float(np.linalg.norm(p)))

    # 收集柱体实例清单后一次性预分配 float32/uint32 输出缓冲，消除数千次小数组分配与 vstack 拷贝
    cyl_specs: list[tuple[np.ndarray, np.ndarray, float, np.ndarray, bool]] = []
    for (i, j), ov in zip(bonds, orders):
        p0, p1 = pts[i], pts[j]
        vec = p1 - p0
        length = float(np.linalg.norm(vec))
        if length < 1e-6:
            continue
        z_ax = vec / length
        ri = atom_radius(symbols[i]) * atom_scale * 0.42
        rj = atom_radius(symbols[j]) * atom_scale * 0.42
        a0 = p0 + z_ax * min(ri, length * 0.35)
        a1 = p1 - z_ax * min(rj, length * 0.35)
        mid = 0.5 * (a0 + a1)
        ci = np.array(bond_col, dtype=np.float32) if bond_col is not None else display_color(symbols[i], scheme, mono, color_overrides).astype(np.float32)
        cj = np.array(bond_col, dtype=np.float32) if bond_col is not None else display_color(symbols[j], scheme, mono, color_overrides).astype(np.float32)

        ov_f = 1.5 if abs(float(ov) - 15.0) < 0.1 else float(ov)
        if ov_f >= 2.75:  # 三键
            perp = _bond_perp(i, j, z_ax)
            sep = bond_r * 2.15
            for sgn in (-1.0, 0.0, 1.0):
                sh = perp * (sgn * sep)
                cyl_specs.append((a0 + sh, mid + sh, bond_r * 0.72, ci, False))
                cyl_specs.append((mid + sh, a1 + sh, bond_r * 0.72, cj, False))
        elif ov_f >= 2.25:  # 2.5 级键：双实线 + 封口虚线
            perp = _bond_perp(i, j, z_ax)
            sep = bond_r * 1.95
            for sgn in (-1.0, 0.0):
                sh = perp * (sgn * sep)
                cyl_specs.append((a0 + sh, mid + sh, bond_r * 0.74, ci, False))
                cyl_specs.append((mid + sh, a1 + sh, bond_r * 0.74, cj, False))
            span = a1 - a0
            for t0, t1 in ((0.06, 0.28), (0.39, 0.61), (0.72, 0.94)):
                q0 = a0 + span * t0 + perp * sep
                q1 = a0 + span * t1 + perp * sep
                cyl_specs.append((q0, q1, bond_r * 0.58, ci if t1 <= 0.55 else cj, True))
        elif ov_f >= 1.75:  # 双键
            perp = _bond_perp(i, j, z_ax)
            sep = bond_r * 1.45
            for sgn in (-1.0, 1.0):
                sh = perp * (sgn * sep)
                cyl_specs.append((a0 + sh, mid + sh, bond_r * 0.78, ci, False))
                cyl_specs.append((mid + sh, a1 + sh, bond_r * 0.78, cj, False))
        elif ov_f >= 1.25:  # 1.5 芳香键：实线 + 3 段封口虚线
            perp = _bond_perp(i, j, z_ax)
            sep = bond_r * 1.35
            cyl_specs.append((a0 - perp * sep, mid - perp * sep, bond_r * 0.80, ci, False))
            cyl_specs.append((mid - perp * sep, a1 - perp * sep, bond_r * 0.80, cj, False))
            span = a1 - a0
            for t0, t1 in ((0.06, 0.28), (0.39, 0.61), (0.72, 0.94)):
                q0 = a0 + span * t0 + perp * sep
                q1 = a0 + span * t1 + perp * sep
                cyl_specs.append((q0, q1, bond_r * 0.62, ci if t1 <= 0.55 else cj, True))
        elif 0.0 < ov_f < 0.85:  # 0.5 半键 / 过渡态部分成键：中心 4 段封口虚线柱体
            span = a1 - a0
            for t0, t1 in ((0.05, 0.23), (0.30, 0.48), (0.55, 0.73), (0.80, 0.95)):
                q0 = a0 + span * t0
                q1 = a0 + span * t1
                cyl_specs.append((q0, q1, bond_r * 0.76, ci if t1 <= 0.50 else cj, True))
        else:  # 单键
            cyl_specs.append((a0, mid, bond_r, ci, False))
            cyl_specs.append((mid, a1, bond_r, cj, False))

    nv_open, nf_open = len(tpl_v), len(tpl_f)
    nv_cap, nf_cap = len(cap_v), len(cap_f)
    valid_specs = []
    tot_v = 0
    tot_f = 0
    for p0, p1, rad, col, capped in cyl_specs:
        vec = p1 - p0
        length = float(np.linalg.norm(vec))
        if length < 1e-6:
            continue
        valid_specs.append((p0, vec, length, rad, col, capped))
        if capped:
            tot_v += nv_cap
            tot_f += nf_cap
        else:
            tot_v += nv_open
            tot_f += nf_open

    if tot_v == 0:
        z = np.zeros((0, 3), dtype=np.float32)
        return atoms_mesh, {"vertices": z, "faces": np.zeros((0, 3), dtype=np.uint32),
                            "colors": z, "normals": z}

    verts_out = np.empty((tot_v, 3), dtype=np.float32)
    faces_out = np.empty((tot_f, 3), dtype=np.uint32)
    cols_out = np.empty((tot_v, 3), dtype=np.float32)
    norms_out = np.empty((tot_v, 3), dtype=np.float32)

    v_off = 0
    f_off = 0
    for p0, vec, length, rad, col, capped in valid_specs:
        z_ax = vec / length
        ref = np.array([1.0, 0.0, 0.0]) if abs(z_ax[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        x_ax = np.cross(z_ax, ref)
        x_ax /= max(1e-12, float(np.linalg.norm(x_ax)))
        y_ax = np.cross(z_ax, x_ax)
        rot_t = np.vstack([x_ax, y_ax, z_ax])  # rot.T

        if capped:
            tv, tf, tn, nv_i, nf_i = cap_v, cap_f, cap_n, nv_cap, nf_cap
        else:
            tv, tf, tn, nv_i, nf_i = tpl_v, tpl_f, tpl_n, nv_open, nf_open

        scale_rot = rot_t.copy()
        scale_rot[0] *= rad
        scale_rot[1] *= rad
        scale_rot[2] *= length
        verts_out[v_off:v_off + nv_i] = (tv @ scale_rot + p0).astype(np.float32)
        norms_out[v_off:v_off + nv_i] = (tn @ rot_t).astype(np.float32)
        cols_out[v_off:v_off + nv_i] = col
        faces_out[f_off:f_off + nf_i] = tf + v_off
        v_off += nv_i
        f_off += nf_i

    bonds_mesh = {
        "vertices": verts_out,
        "faces": faces_out,
        "colors": cols_out,
        "normals": norms_out,
    }
    return atoms_mesh, bonds_mesh
