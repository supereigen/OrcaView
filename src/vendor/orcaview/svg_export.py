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

from vendor.orcaview.molecule import atom_radius,display_color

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

def _rgb(rgb):
    return tuple(int(round(float(c)*255)) for c in rgb[:3])


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*[int(round(c)) for c in rgb])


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
    plan=app.get("_resolved")
    overlay=app.get("_attribute")
    if plan is not None:
        pairs,orders=plan.bonds,plan.orders
        atom_cols=[_rgb(rgb) for rgb in plan.rgb]
        hidden=plan.hidden
        bond_color=None
    else:
        pairs,default_orders=_normalize_bonds(bonds)
        orders=_resolve_bond_orders(pairs,bond_orders,default_orders)
        atom_cols=([_rgb(rgb) for rgb in overlay] if overlay is not None else
                   [_rgb(display_color(s,scheme,mono,app.get("color_overrides"))) for s in symbols])
        if overlay is not None:
            bond_color=None
        hidden=app.get("_hidden",())
    bond_col=_rgb(bond_color) if bond_color is not None else None
    if app.get("preset")=="esp_cyan_cpk":
        orders=[1.]*len(pairs)

    # 空分子：给一个最小占位
    if n == 0:
        prims: list[dict] = []
    else:
        centers, w_atom = _project(tr, coords)
        r_world = plan.radii if plan is not None else np.array([atom_radius(s) * atom_scale for s in symbols])
        r_px = r_world * _screen_scale(tr, coords)

        prims = []
        for i in range(n):
            if i in hidden:
                continue
            alpha=1. if plan is None else float(plan.opacity[i])
            prims.append({"kind": "atom","alpha":alpha, "depth": float(w_atom[i]),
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
        w_px = 2.0 * (plan.widths if plan is not None else bond_radius) * _screen_scale(tr, mid_world)
        for m, (i, j) in enumerate(pairs):
            depth = float(w_mid[m])
            if i in hidden or j in hidden:
                continue
            fixed,alpha=bond_col,1.
            if plan is not None:
                rgb,alpha=plan.bond_rule(i,j)
                fixed=_rgb(rgb) if rgb is not None else None
                alpha=min(alpha,plan.opacity[i],plan.opacity[j])
            col_i = fixed if fixed is not None else atom_cols[i]
            col_j = fixed if fixed is not None else atom_cols[j]
            prims.append({"kind": "bond", "depth": depth, "alpha":alpha,"mid":mid_px[m],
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
    prims.sort(key=lambda p: (-p["depth"],p["kind"]=="atom"))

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
    for p in prims:
        if p["kind"] == "atom":
            body.append(
                f'  <circle cx="{tx(p["x"]):.2f}" cy="{ty(p["y"]):.2f}" '
                f'r="{p["r"] * s:.2f}" fill="url(#{grad_id[p["fill"]]})" '
                f'stroke="#1E293B" stroke-width="{stroke_w:.2f}" '
                f'stroke-opacity="{stroke_op:.2f}" opacity="{p["alpha"]:.4f}"/>'
            )
        else:
            body.extend(_bond_elements(p, s, tx, ty))

    legend=app.get("_legend")
    if legend:
        from unicodedata import east_asian_width
        names=[v[1] for v in legend.get("groups",())] or [legend["title"]]
        estimate=max(sum(9 if east_asian_width(c) in "WF" else 5 for c in name) for name in names)
        requested=max(width,180.,min(480.,estimate+42.))
        if requested>width:
            body=[f'<g transform="translate({(requested-width)*.5:.3f} 0)">',*body,"</g>"]
        width,height=_legend(legend,requested,height,body,defs)
    if bg and str(bg).lower() != "transparent":
        body.insert(0,f'  <rect x="0" y="0" width="{width:.2f}" height="{height:.2f}" fill="{bg}"/>')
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


def _line_styles(order):
    if order >= 2.9:
        return ((-1.15,False),(0.,False),(1.15,False))
    if order >= 2.4:
        return ((-1.15,False),(0.,False),(1.15,True))
    if order >= 1.9:
        return ((-.575,False),(.575,False))
    if order >= 1.4:
        return ((-.575,False),(.575,True))
    return ((0.,order<.9),)


def _bond_line_px(p: dict):
    x1,y1,x2,y2=(p[k] for k in ("x1","y1","x2","y2"))
    dx,dy=x2-x1,y2-y1
    length=float(np.hypot(dx,dy))
    if length<1.e-9:
        return [(x1,y1)]
    points=[]
    for o,_ in _line_styles(p["order"]):
        ox=-dy/length*o*p["w"]
        oy=dx/length*o*p["w"]
        points.extend(((x1+ox,y1+oy),(x2+ox,y2+oy)))
    return points


def _bond_elements(p: dict, s: float, tx, ty):
    """Split solids and dashes at the projected 3D midpoint, without mixing colours."""
    x1,y1,x2,y2=(p[k] for k in ("x1","y1","x2","y2"))
    dx,dy=x2-x1,y2-y1
    length=float(np.hypot(dx,dy))
    if length<1.e-9:
        return []
    mx,my=p.get("mid",((x1+x2)/2.,(y1+y2)/2.))
    w=p["w"]*s
    elements=[]
    for o,dashed in _line_styles(p["order"]):
        ox=-dy/length*o*p["w"]
        oy=dx/length*o*p["w"]
        for x,y,col in ((x1,y1,p["c1"]),(x2,y2,p["c2"])):
            dash=""
            if dashed:
                # Each side starts at the seam. Maintain a centred gap for fractional bonds.
                half=float(np.hypot(mx-x,my-y))*s
                period=half/max(2,min(12,round(half/max(1.,w*2.5))))
                dash=f' stroke-dasharray="{.6*period:.3f} {.4*period:.3f}" stroke-dashoffset="{-.20*period:.3f}"'
            elements.append(
                f'  <line x1="{tx(mx+ox):.3f}" y1="{ty(my+oy):.3f}" '
                f'x2="{tx(x+ox):.3f}" y2="{ty(y+oy):.3f}" stroke="{_hex(col)}" '
                f'stroke-width="{w:.3f}" stroke-linecap="butt"'
                f' opacity="{p.get("alpha",1.):.4f}"{dash}/>')
    return elements


def _legend(info, width, height, body, defs):
    """Place a vector key below the scene, with no overlap on small structures."""
    from xml.sax.saxutils import escape
    width=max(width,180.)
    swatches=info.get("groups")
    if swatches:
        for color,name in swatches:
            body.append(f'<circle cx="14" cy="{height+7:.2f}" r="3.2" fill="{color}"/>')
            text=escape(name if len(name)<=48 else name[:45]+"…")
            body.append(f'<text x="22" y="{height+10:.2f}" font-size="8">{text}</text>')
            height+=13
        return width,height+6
    stops=info["stops"]
    gradient="".join(f'<stop offset="{i/(len(stops)-1):.6f}" stop-color="{c}"/>' for i,c in enumerate(stops))
    defs.append(f'<linearGradient id="property">{gradient}</linearGradient>')
    body.append(f'<text x="{width/2:.2f}" y="{height+9:.2f}" font-size="8" text-anchor="middle">{escape(info["title"])}</text>')
    body.append(f'<rect x="10" y="{height+14:.2f}" width="{width-20:.2f}" height="6" fill="url(#property)"/>')
    items=[(10.,"start",info["min"]),(width-10.,"end",info["max"])] if info["max"] else [(width/2,"middle",info["min"])]
    if info["middle"]:
        items.append((width/2,"middle","0"))
    for x,anchor,label in items:
        body.append(f'<text x="{x:.2f}" y="{height+31:.2f}" font-size="8" text-anchor="{anchor}">{escape(label)}</text>')
    return width,height+39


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
