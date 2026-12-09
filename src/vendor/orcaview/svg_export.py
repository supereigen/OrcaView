# -*- coding: utf-8 -*-
"""vendor.orcaview.svg_export —— 出版级矢量导出（SVG / PDF）。

把当前视角下的球棍分子导出为可编辑矢量图：
- 复用 vispy 相机的完整场景变换（world → 屏幕像素）做 3D→2D 投影；
- 球画成 ``<circle>`` + 径向渐变（中心亮、边缘暗，模拟立体感）；
- 键画成圆头 ``<line>``，键级 2/3 画多根平行线，芳香键(1.5)实线+虚线；
- 画家算法深度排序（远的先画）；
- SVG 单位 pt，viewBox 自适应内容，可直接插图 Word/LaTeX；
- PDF 走 Qt ``QSvgRenderer`` + ``QPdfWriter``（SVG→PDF，Qt 自带，无第三方依赖）。

只依赖 core/ 与 vendor/orcaview/，不 import 任何 modules/。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from core.elements import lookup
from vendor.orcaview.molecule import atom_radius

# SVG 目标物理尺寸：内容包围盒的最大边缩放到这个点数（pt，1pt = 1/72 英寸）
_TARGET_MAX_PT = 320.0
_MARGIN_FRAC = 0.06      # 包围盒外留白比例
_MIN_MARGIN_PT = 6.0


# ---------------------------------------------------------------- 相机投影

def _scene_transform(camera):
    """取相机的完整场景变换（world → 屏幕像素，含透视除法需 /w）。"""
    vb = getattr(camera, "_viewbox", None)
    if vb is not None and getattr(vb, "scene", None) is not None:
        return vb.scene.transform
    tr = getattr(camera, "_scene_transform", None)
    if tr is not None:
        return tr
    raise ValueError("相机未挂到 viewbox，无法投影（请用 StructureCanvas 的相机）")


def _project(tr, pts):
    """世界坐标 → 屏幕像素 (N,2) + 透视 w（w 越大越远，作深度用）。"""
    pts = np.asarray(pts, dtype=np.float64)
    q = np.asarray(tr.map(pts), dtype=np.float64)
    w = q[..., 3:4]
    w = np.where(np.abs(w) < 1e-12, 1.0, w)
    return q[..., :2] / w, w[:, 0]


def _screen_scale(tr, pts):
    """各点处的屏幕缩放（像素/Å）：局部 Jacobian 的最大奇异值。

    一个世界单位球投影成屏幕圆，其半径 = 球半径 × σ_max(J)。逐点计算可
    正确处理透视（近大远小）与画布纵横比校正。
    """
    pts = np.asarray(pts, dtype=np.float64)
    p0, _ = _project(tr, pts)
    d = np.empty((len(pts), 3, 2), dtype=np.float64)
    for k in range(3):
        e = np.zeros(3, dtype=np.float64)
        e[k] = 1.0
        pk, _ = _project(tr, pts + e)
        d[:, k, :] = pk - p0
    # J^T J（每点 2×2）：a=Σdx², c=Σdy², b=Σdx·dy；σ_max = √λ_max
    a = (d[:, :, 0] ** 2).sum(axis=1)
    c = (d[:, :, 1] ** 2).sum(axis=1)
    b = (d[:, :, 0] * d[:, :, 1]).sum(axis=1)
    lam = 0.5 * ((a + c) + np.sqrt((a - c) ** 2 + 4.0 * b * b))
    return np.sqrt(lam)


# ---------------------------------------------------------------- 颜色

_PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "bright": {
        "H": (248, 250, 252), "C": (94, 100, 110), "N": (42, 96, 245),
        "O": (232, 34, 38), "F": (76, 196, 86), "P": (245, 130, 18),
        "S": (235, 198, 20), "Cl": (34, 197, 94), "Br": (185, 42, 42),
        "I": (147, 51, 234),
    },
    "nature": {
        "H": (242, 244, 247), "C": (112, 121, 134), "N": (72, 120, 196),
        "O": (218, 76, 70), "F": (112, 188, 132), "P": (228, 138, 62),
        "S": (224, 186, 68), "Cl": (76, 178, 114), "Br": (176, 78, 72),
        "I": (142, 92, 186), "Al": (166, 178, 194), "Fe": (208, 114, 62),
        "Cu": (206, 124, 72), "Pt": (162, 168, 184), "Pd": (64, 136, 146),
        "Au": (222, 178, 64),
    },
    "science": {
        "H": (248, 250, 252), "C": (74, 84, 98), "N": (37, 99, 235),
        "O": (225, 29, 72), "F": (16, 185, 129), "P": (234, 88, 12),
        "S": (234, 179, 8), "Cl": (5, 150, 105), "Br": (159, 18, 57),
        "I": (126, 34, 206), "Al": (148, 163, 184), "Fe": (217, 119, 6),
        "Cu": (217, 119, 6), "Pt": (99, 102, 241), "Pd": (13, 148, 136),
        "Au": (234, 179, 8),
    },
    "cylview": {
        "H": (250, 251, 253), "C": (124, 132, 145), "N": (74, 138, 232),
        "O": (232, 74, 74), "F": (102, 204, 138), "P": (242, 148, 54),
        "S": (238, 202, 68), "Cl": (68, 194, 124), "Br": (184, 68, 68),
        "I": (154, 88, 214), "Cu": (218, 136, 78), "Pt": (176, 182, 198),
    },
}


def _display_color(symbol: str, scheme: str = "bright",
                   mono: tuple[int, int, int] | None = None) -> tuple[int, int, int]:
    """显示色（与 structure_viewer.geometry.display_color 同一套 6 档方案）。"""
    if scheme == "mono":
        r, g, b = mono or (100, 116, 139)
        return int(r), int(g), int(b)

    pal = _PALETTES.get(scheme)
    if pal and symbol in pal:
        return pal[symbol]

    r, g, b = lookup(symbol)["color"]
    if scheme == "classic":
        if r > 225 and g > 225 and b > 225:
            return (168, 168, 173)
        if r + g + b > 690:
            k = 690 / (r + g + b)
            return (int(r * k), int(g * k), int(b * k))
        return (r, g, b)

    if r >= 235 and g >= 235 and b >= 235:
        return (248, 250, 252)
    if scheme == "nature":
        return tuple(min(255, int(c * 0.86 + 24)) for c in (r, g, b))
    if max(r, g, b) < 115:
        r, g, b = (int(c + (255 - c) * 0.25) for c in (r, g, b))
    return (r, g, b)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*[int(round(c)) for c in rgb])


def _blend(c1: tuple[int, int, int], c2: tuple[int, int, int],
           t: float = 0.5) -> tuple[int, int, int]:
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def _lighten(c: tuple[int, int, int], t: float = 0.6) -> tuple[int, int, int]:
    return tuple(int(x + (255 - x) * t) for x in c)


def _darken(c: tuple[int, int, int], t: float = 0.45) -> tuple[int, int, int]:
    return tuple(int(x * (1.0 - t)) for x in c)


# ---------------------------------------------------------------- 键级归一

def _normalize_bonds(bonds):
    """把 bonds（2 元组 / 3 元组 / Bond 对象）归一成 [(i,j), ...] + 默认键级。"""
    pairs: list[tuple[int, int]] = []
    orders: list[float] = []
    for b in bonds:
        if isinstance(b, (tuple, list)):
            i, j = int(b[0]), int(b[1])
            o = float(b[2]) if len(b) >= 3 else 1.0
        else:  # Bond 对象（有 .i/.j/.order）
            i, j = int(b.i), int(b.j)
            o = float(getattr(b, "order", 1.0))
        pairs.append((i, j))
        orders.append(o)
    return pairs, orders


def _resolve_bond_orders(pairs, bond_orders, default_orders):
    """归一成与 bonds 等长的键级列表（bond_orders 优先）。"""
    n = len(pairs)
    if bond_orders is None:
        return [float(o) for o in default_orders]
    if isinstance(bond_orders, dict):
        out: list[float] = []
        for (i, j), d in zip(pairs, default_orders):
            k = (i, j) if i < j else (j, i)
            out.append(float(bond_orders.get(k, d)))
        return out
    arr = np.asarray(bond_orders, dtype=np.float64)
    if arr.ndim == 0:
        return [float(arr)] * n
    if arr.shape[0] != n:
        raise ValueError(f"bond_orders 长度 {arr.shape[0]} 与 bonds 长度 {n} 不匹配")
    return [float(x) for x in arr]


# ---------------------------------------------------------------- 主流程

def _build(symbols, coords, camera, bonds, appearance, bond_orders=None):
    """生成 (svg 文本, 宽 pt, 高 pt)。"""
    symbols = list(symbols)
    coords = np.asarray(coords, dtype=np.float64).reshape(-1, 3)
    n = len(symbols)

    app = dict(appearance or {})
    scheme = app.get("scheme", "bright")
    mono = tuple(app.get("mono_color", (100, 116, 139)))
    atom_scale = float(app.get("atom_scale", 1.0))
    bond_radius = float(app.get("bond_radius", 0.13))
    bond_color = app.get("bond_color", None)
    bg = app.get("bg", "#FFFFFF")

    tr = _scene_transform(camera)
    pairs, default_orders = _normalize_bonds(bonds)
    orders = _resolve_bond_orders(pairs, bond_orders, default_orders)

    atom_cols = [_display_color(s, scheme, mono) for s in symbols]
    if bond_color is not None:
        bond_col = tuple(int(round(c * 255.0)) for c in bond_color)
    else:
        bond_col = None

    # 空分子：给一个最小占位
    if n == 0:
        prims: list[dict] = []
    else:
        centers, w_atom = _project(tr, coords)
        r_world = np.array([atom_radius(s) * atom_scale for s in symbols])
        r_px = r_world * _screen_scale(tr, coords)

        prims = []
        for i in range(n):
            prims.append({"kind": "atom", "depth": float(w_atom[i]),
                          "x": float(centers[i, 0]), "y": float(centers[i, 1]),
                          "r": float(r_px[i]), "fill": atom_cols[i]})

    # 键
    if pairs:
        ii = np.array([p[0] for p in pairs])
        jj = np.array([p[1] for p in pairs])
        a_px = centers[ii]
        b_px = centers[jj]
        mid_world = 0.5 * (coords[ii] + coords[jj])
        mid_px, w_mid = _project(tr, mid_world)
        w_px = 2.0 * bond_radius * _screen_scale(tr, mid_world)
        for m, (i, j) in enumerate(pairs):
            depth = float(w_mid[m])
            col_i = bond_col if bond_col is not None else atom_cols[i]
            col_j = bond_col if bond_col is not None else atom_cols[j]
            prims.append({"kind": "bond", "depth": depth,
                          "x1": float(a_px[m, 0]), "y1": float(a_px[m, 1]),
                          "x2": float(b_px[m, 0]), "y2": float(b_px[m, 1]),
                          "w": float(w_px[m]), "order": orders[m],
                          "c1": col_i, "c2": col_j})

    # 包围盒（像素空间）
    minx = miny = float("inf")
    maxx = maxy = float("-inf")
    for p in prims:
        if p["kind"] == "atom":
            minx = min(minx, p["x"] - p["r"]); maxx = max(maxx, p["x"] + p["r"])
            miny = min(miny, p["y"] - p["r"]); maxy = max(maxy, p["y"] + p["r"])
        else:
            hw = 0.5 * p["w"]
            for x, y in _bond_line_px(p):
                minx = min(minx, x - hw); maxx = max(maxx, x + hw)
                miny = min(miny, y - hw); maxy = max(maxy, y + hw)
    if not prims:
        minx = miny = 0.0
        maxx = maxy = 10.0

    spanx = maxx - minx
    spany = maxy - miny
    margin_px = max(_MIN_MARGIN_PT, _MARGIN_FRAC * max(spanx, spany))
    content_w = spanx + 2.0 * margin_px
    content_h = spany + 2.0 * margin_px
    s = _TARGET_MAX_PT / max(content_w, content_h)
    width = content_w * s
    height = content_h * s

    def tx(x: float) -> float:
        return (x - minx + margin_px) * s

    def ty(y: float) -> float:
        return (y - miny + margin_px) * s

    # 深度排序：w 越大越远，先画（画家算法）
    prims.sort(key=lambda p: -p["depth"])

    preset = str(app.get("preset", "motong"))
    is_matte = preset in ("nature_matte", "licorice")
    is_outlined = bool(app.get("publication", False)) or preset in (
        "nature_matte", "science_minimal", "organometallic",
    )
    light_t = 0.34 if is_matte else 0.62
    dark_t = 0.28 if is_matte else 0.44
    stroke_w = 0.65 if preset == "science_minimal" else (0.45 if is_outlined else 0.28)
    stroke_op = 0.62 if preset == "science_minimal" else (0.42 if is_outlined else 0.22)

    # 径向渐变：每个唯一原子色一个
    unique_colors = list(dict.fromkeys(p["fill"] for p in prims if p["kind"] == "atom"))
    grad_id = {c: f"g{k}" for k, c in enumerate(unique_colors)}

    defs = []
    for k, c in enumerate(unique_colors):
        defs.append(
            f'    <radialGradient id="g{k}" cx="36%" cy="28%" r="72%">'
            f'<stop offset="0%" stop-color="{_hex(_lighten(c, light_t))}"/>'
            f'<stop offset="48%" stop-color="{_hex(c)}"/>'
            f'<stop offset="100%" stop-color="{_hex(_darken(c, dark_t))}"/>'
            f'</radialGradient>')

    body = []
    if bg and str(bg).lower() != "transparent":
        body.append(f'  <rect x="0" y="0" width="{width:.2f}" height="{height:.2f}" '
                    f'fill="{bg}"/>')
    for p in prims:
        if p["kind"] == "atom":
            body.append(
                f'  <circle cx="{tx(p["x"]):.2f}" cy="{ty(p["y"]):.2f}" '
                f'r="{p["r"] * s:.2f}" fill="url(#{grad_id[p["fill"]]})" '
                f'stroke="#1E293B" stroke-width="{stroke_w:.2f}" '
                f'stroke-opacity="{stroke_op:.2f}"/>'
            )
        else:
            body.extend(_bond_elements(p, s, tx, ty))

    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{width:.2f}pt" height="{height:.2f}pt" '
        f'viewBox="0 0 {width:.2f} {height:.2f}" version="1.1">\n'
    )
    if defs:
        svg += "  <defs>\n" + "\n".join(defs) + "\n  </defs>\n"
    svg += "\n".join(body) + "\n</svg>\n"
    return svg, width, height


def _bond_line_px(p: dict):
    """一根键的多线（含偏移）端点（像素空间），供包围盒计算。"""
    x1, y1, x2, y2 = p["x1"], p["y1"], p["x2"], p["y2"]
    dx, dy = x2 - x1, y2 - y1
    length = float(np.hypot(dx, dy))
    if length < 1e-9:
        return [(x1, y1)]
    px, py = -dy / length, dx / length   # 屏幕空间法向
    order = p["order"]
    if 1.5 <= order < 2.0:
        offs = [-0.575, 0.575]
    elif order >= 3:
        offs = [-1.15, 0.0, 1.15]
    elif order >= 2:
        offs = [-0.575, 0.575]
    else:
        offs = [0.0]
    w = p["w"]
    out = []
    for o in offs:
        ox, oy = px * o * w, py * o * w
        out.append((x1 + ox, y1 + oy))
        out.append((x2 + ox, y2 + oy))
    return out


def _bond_elements(p: dict, s: float, tx, ty):
    """一根键的 SVG 元素（双色调：半根染一端原子色；芳香键实线+虚线）。"""
    x1, y1, x2, y2 = p["x1"], p["y1"], p["x2"], p["y2"]
    dx, dy = x2 - x1, y2 - y1
    length = float(np.hypot(dx, dy))
    if length < 1e-9:
        return []
    ux, uy = dx / length, dy / length
    px, py = -uy, ux                       # 屏幕空间法向
    w = p["w"] * s
    order = p["order"]

    if 1.5 <= order < 2.0:
        lines = [( -0.575, False), (0.575, True)]
    elif order >= 3:
        lines = [(-1.15, False), (0.0, False), (1.15, False)]
    elif order >= 2:
        lines = [(-0.575, False), (0.575, False)]
    else:
        lines = [(0.0, False)]

    elems = []
    for o, dashed in lines:
        ox, oy = px * o * p["w"], py * o * p["w"]
        ax, ay = x1 + ox, y1 + oy
        bx, by = x2 + ox, y2 + oy
        if dashed:
            col = _blend(p["c1"], p["c2"])
            elems.append(
                f'  <line x1="{tx(ax):.2f}" y1="{ty(ay):.2f}" '
                f'x2="{tx(bx):.2f}" y2="{ty(by):.2f}" stroke="{_hex(col)}" '
                f'stroke-width="{w:.2f}" stroke-linecap="round" '
                f'stroke-dasharray="{max(2.0, w * 1.5):.2f} {max(1.5, w * 1.2):.2f}"/>')
        else:
            mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
            elems.append(
                f'  <line x1="{tx(ax):.2f}" y1="{ty(ay):.2f}" '
                f'x2="{tx(mx):.2f}" y2="{ty(my):.2f}" stroke="{_hex(p["c1"])}" '
                f'stroke-width="{w:.2f}" stroke-linecap="round"/>')
            elems.append(
                f'  <line x1="{tx(mx):.2f}" y1="{ty(my):.2f}" '
                f'x2="{tx(bx):.2f}" y2="{ty(by):.2f}" stroke="{_hex(p["c2"])}" '
                f'stroke-width="{w:.2f}" stroke-linecap="round"/>')
    return elems


# ---------------------------------------------------------------- 对外 API

def render_svg(symbols, coords, camera, bonds, appearance=None,
               bond_orders=None) -> str:
    """生成 SVG 文本（不写文件）。"""
    svg, _w, _h = _build(symbols, coords, camera, bonds, appearance, bond_orders)
    return svg


def export_svg(symbols, coords, camera, bonds, appearance, path,
               bond_orders=None) -> None:
    """导出出版级 SVG 到 ``path``。"""
    svg, _w, _h = _build(symbols, coords, camera, bonds, appearance, bond_orders)
    Path(path).write_text(svg, encoding="utf-8")


def export_pdf(symbols, coords, camera, bonds, appearance, path,
               bond_orders=None) -> None:
    """导出 PDF：SVG → Qt QSvgRenderer + QPdfWriter（Qt 自带）。"""
    svg, w, h = _build(symbols, coords, camera, bonds, appearance, bond_orders)
    _svg_to_pdf(svg, w, h, path)


def _svg_to_pdf(svg_text: str, width_pt: float, height_pt: float, path) -> None:
    """用 Qt 把 SVG 文本栅格化写入 PDF（矢量）。"""
    import sys

    from PySide6.QtCore import QByteArray, QMarginsF, QRectF, QSizeF
    from PySide6.QtGui import QGuiApplication, QPainter, QPdfWriter, QPageSize
    from PySide6.QtSvg import QSvgRenderer

    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication(sys.argv)

    renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("生成的 SVG 无法被 Qt 解析，PDF 导出失败")

    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QSizeF(width_pt, height_pt), QPageSize.Point))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(72)
    painter = QPainter(writer)
    try:
        renderer.render(painter, QRectF(0.0, 0.0, width_pt, height_pt))
    finally:
        painter.end()
