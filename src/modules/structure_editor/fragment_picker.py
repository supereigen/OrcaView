# -*- coding: utf-8 -*-
"""modules.structure_editor.fragment_picker —— 片段库窗口。

布局：顶栏（标题 · 检索 · 导入 · 关闭，可拖动）｜左侧库列表（可拖动排序，含「新建库」）｜中部键线卡片网格
（列数随宽度自适应，可拖动排序 / 拖到左侧库加入）｜右侧三维连接位点预览（原子、氢或平面环中心 η 位点）。
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import numpy as np
from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QDrag, QFont, QIcon, QPainter, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox, QStyle, QStyledItemDelegate,
    QToolButton, QVBoxLayout, QWidget,
)

from core import settings
from core import ui_tokens as T
from core.elements import lookup
from core.i18n import attach_retranslator, get_language, option_text, tr
from .editor_labels import fragment_name
from display.ui_kit import (
    GhostButton, IconButton, Popover, PrimaryButton, SecondaryButton, draw_line_icon, make_font,
)

from . import fragment_attach, fragment_library
from .fragment_attach import FragmentSite, RingSite
from .fragment_library import FAVORITES, RECENT, FragmentLibrary, LibraryEntry

_SITES_KEY = "fragment_sites"
_LAST_KEY = "fragment_last"
_LAST_CAT_KEY = "fragment_last_category"
_RECENT_MAX = 12
_MIME = "application/x-orcaview-fragment"
_ROLE_KEY = Qt.ItemDataRole.UserRole
_ROLE_COUNT = Qt.ItemDataRole.UserRole + 1
_ROLE_KIND = Qt.ItemDataRole.UserRole + 2
_SLIM_SCROLL = (
    "QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 1px; }}"
    "QScrollBar::handle:vertical {{ background: {h}; border-radius: 3px; min-height: 28px; }}"
    "QScrollBar::handle:vertical:hover {{ background: {hh}; }}"
    "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
    "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}"
).format(h=T.LINE_STRONG, hh="#B8BFCA")
_MENU_QSS = (
    f"QMenu {{ background: {T.SURFACE}; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG};"
    f" border-radius: {T.RADIUS_TILE}px; padding: 5px; }}"
    f"QMenu::item {{ padding: 6px 18px 6px 12px; border-radius: {T.RADIUS_CONTROL}px; color: {T.TEXT}; }}"
    f"QMenu::item:selected {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT}; }}"
    f"QMenu::item:disabled {{ color: {T.TEXT_3}; }}"
    f"QMenu::separator {{ height: 1px; background: {T.LINE}; margin: 4px 8px; }}"
)


def _new_light_menu(parent: QWidget | None = None) -> QMenu:
    """创建与浅色界面一致的菜单，避免工具浮层属性导致透明/黑底渲染异常。"""
    menu = QMenu(parent)
    menu.setStyleSheet(_MENU_QSS)
    return menu


# ── 数据：预览 SVG / 记忆的位点 / 最近使用 ──────────────────────────────
@lru_cache(maxsize=1)
def _preview_catalog() -> dict[str, str]:
    path = Path(__file__).with_name("fragment_previews_baked.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else None
        return items if isinstance(items, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def remembered_site(entry_key: str, default):
    """读取该片段上次选择的连接位点（JSON 形式：[原子, 氢或 None] 或 ["ring", k]）。"""
    sites = settings.get(_SITES_KEY, {}) or {}
    raw = sites.get(entry_key) if isinstance(sites, dict) else None
    return raw if raw is not None else default


def _remember_site(entry_key: str, site_json, default) -> None:
    sites = settings.get(_SITES_KEY, {}) or {}
    sites = dict(sites) if isinstance(sites, dict) else {}
    if _same_site(site_json, default):
        sites.pop(entry_key, None)
    else:
        sites[entry_key] = site_json
    settings.set(_SITES_KEY, sites)


def _same_site(a, b) -> bool:
    def norm(x):
        if isinstance(x, (list, tuple)):
            if len(x) == 2 and x[0] == "ring":
                return ("ring", int(x[1]))
            if len(x) == 2:
                return (int(x[0]), None if x[1] is None else int(x[1]))
        if isinstance(x, int):
            return (x, None)
        return x
    return norm(a) == norm(b)


def _push_recent(entry_key: str, site=None) -> None:
    from .wheel_tools import remember
    recent = settings.get(fragment_library.RECENT_KEY, []) or []
    recent = [k for k in recent if isinstance(k, str) and k != entry_key]
    recent.insert(0, entry_key)
    extra = {fragment_library.RECENT_KEY: recent[:_RECENT_MAX], _LAST_KEY: entry_key}
    if site is None:
        settings.update(extra)
    else:
        remember("ring", entry_key, site, **extra)


def attached_formula(symbols: list[str], *, remove_h: bool = True) -> str:
    """接入后片段的 Hill 式（取代氢接入时扣除一个氢）。"""
    counts: dict[str, int] = {}
    for s in symbols:
        counts[s] = counts.get(s, 0) + 1
    if remove_h and counts.get("H"):
        counts["H"] -= 1
        if counts["H"] == 0:
            del counts["H"]
    if "C" in counts:
        order = ["C"] + (["H"] if "H" in counts else []) + sorted(k for k in counts if k not in ("C", "H"))
    else:
        order = sorted(counts)
    sub = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
    return "".join(f"{el}{'' if counts[el] == 1 else str(counts[el]).translate(sub)}" for el in order)


def site_caption(struct, site_json) -> str:
    """位点的简短说明：「C3」「H7（经 C2）」「η⁶ 环中心」。"""
    if struct is None:
        return "—"
    site = fragment_attach.parse_site(struct, site_json)
    if isinstance(site, RingSite):
        rings = fragment_attach.planar_rings(struct)
        n = len(rings[site.ring]) if site.ring < len(rings) else 0
        count = str(n).translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))
        return tr("η{n} 环中心", n=count)
    return f"{struct.symbol(site.atom)}{site.atom + 1}"


def _element_qcolor(sym: str) -> QColor:
    if sym == "C":
        return QColor(96, 104, 116)
    if sym == "H":
        return QColor(236, 238, 242)
    try:
        r, g, b = lookup(sym)["color"]
    except Exception:  # noqa: BLE001
        r, g, b = (180, 180, 180)
    return QColor(int(r), int(g), int(b))


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])


def _rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


# ── 三维连接位点预览 ────────────────────────────────────────────────────
class FragmentSiteView(QWidget):
    """轻量三维球棍预览：拖动旋转；单击原子 / 氢设为取代位点，单击环中心标记设为 η 配位位点。"""

    siteChanged = Signal(object)        # 位点 JSON
    hoverChanged = Signal(str)
    rejected = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, interactive: bool = True):
        super().__init__(parent)
        self._interactive = interactive
        self.setMouseTracking(interactive)
        self.setMinimumSize(120, 90) if interactive else self.setMinimumSize(1, 1)
        if interactive:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._struct = None
        self._xyz = np.zeros((0, 3))
        self._rot = np.eye(3)
        self._site = None                 # FragmentSite | RingSite
        self._site_h: int | None = None
        self._rings: list[tuple[int, ...]] = []
        self._hover = None                # ("atom", i) | ("ring", k)
        self._press: QPointF | None = None
        self._dragged = False
        self._screen = np.zeros((0, 2))
        self._radii_px = np.zeros(0)
        self._ring_px: list[tuple[float, float]] = []
        self.show_ring_markers = True
        self.background = True

    # 数据
    def set_fragment(self, struct, site) -> None:
        self._hover = None
        if struct is None or struct.n_atoms == 0:
            self._struct = None
            self._xyz = np.zeros((0, 3))
            self._site = None
            self._site_h = None
            self._rings = []
            self.update()
            return
        self._struct = struct
        xyz = np.array([a.position for a in struct.atoms], dtype=np.float64)
        xyz -= xyz.mean(axis=0)
        self._xyz = xyz
        self._rings = fragment_attach.planar_rings(struct)
        self._rot = self._initial_rotation(xyz, struct)
        self.set_site(site, emit=False)

    def set_site(self, site, *, emit: bool = True) -> None:
        if self._struct is None:
            return
        parsed = fragment_attach.parse_site(self._struct, site)
        self._site = parsed
        self._site_h = (fragment_attach.resolve_hydrogen(self._struct, parsed)
                        if isinstance(parsed, FragmentSite) else None)
        self.update()
        if emit:
            self.siteChanged.emit(self.site())

    def site(self):
        """当前位点的 JSON 形式；取代位点仅在用户指定了具体氢时记录氢序号。"""
        if self._site is None:
            return None
        return fragment_attach.site_to_json(self._site)

    def rings(self) -> list[tuple[int, ...]]:
        return list(self._rings)

    @staticmethod
    def _initial_rotation(xyz: np.ndarray, struct) -> np.ndarray:
        heavy = [i for i, a in enumerate(struct.atoms) if a.symbol != "H"]
        pts = xyz[heavy] if len(heavy) >= 3 else xyz
        base = np.eye(3)
        if len(pts) >= 3:
            c = pts - pts.mean(axis=0)
            _u, _s, vt = np.linalg.svd(c, full_matrices=False)
            base = vt.copy()  # 主轴、次轴、法向 → 屏幕 x、y、z：平面分子正对观察者
            if np.linalg.det(base) < 0:
                base[2] *= -1
        return _rot_y(math.radians(16.0)) @ _rot_x(math.radians(-24.0)) @ base

    # 几何
    def _layout(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        p = self._xyz @ self._rot.T
        radii = np.array([0.20 if a.symbol == "H" else 0.34 for a in self._struct.atoms])
        ext = float(np.max(np.linalg.norm(p[:, :2], axis=1) + radii))
        w, h = self.width(), self.height()
        scale = 0.88 * min(w, h) / (2.0 * max(ext, 1.6))
        scr = np.column_stack([w / 2.0 + p[:, 0] * scale, h / 2.0 - p[:, 1] * scale])
        return p, scr, radii * scale

    def _hit(self, pos: QPointF):
        if self._struct is None or not len(self._screen):
            return None
        d = np.hypot(self._screen[:, 0] - pos.x(), self._screen[:, 1] - pos.y())
        depth = (self._xyz @ self._rot.T)[:, 2]
        hits = [i for i in range(len(d)) if d[i] <= max(6.0, self._radii_px[i] + 3.0)]
        if hits:
            return ("atom", max(hits, key=lambda i: depth[i]))
        if self.show_ring_markers:
            for k, (x, y) in enumerate(self._ring_px):
                if math.hypot(x - pos.x(), y - pos.y()) <= 11.0:
                    return ("ring", k)
        return None

    # 绘制
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.background:
            p.setPen(QPen(QColor(T.LINE), 1.0))
            p.setBrush(QColor(T.SURFACE_SUNKEN))
            p.drawRoundedRect(rect, T.RADIUS_TILE, T.RADIUS_TILE)
        if self._struct is None:
            if self.background:
                p.setPen(QColor(T.TEXT_3))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, tr("选择片段以预览"))
            p.end()
            return
        proj, scr, rpx = self._layout()
        self._screen, self._radii_px = scr, rpx
        atoms = self._struct.atoms
        depth = proj[:, 2]
        dmin, span = float(depth.min()), max(1e-6, float(depth.max() - depth.min()))
        accent = QColor(T.ACCENT)
        ring_site = self._site.ring if isinstance(self._site, RingSite) else None

        def fade(i: int) -> float:
            return 0.55 + 0.45 * (depth[i] - dmin) / span

        bond_w = max(1.6, 0.30 * float(rpx.max()))
        for b in sorted(self._struct.bonds(), key=lambda b: depth[b.i] + depth[b.j]):
            i, j = b.i, b.j
            if self._site_h is not None and self._site_h in (i, j):
                continue
            a, c = QPointF(*scr[i]), QPointF(*scr[j])
            mid = (a + c) / 2.0
            for end, k in ((a, i), (c, j)):
                col = _element_qcolor(atoms[k].symbol).darker(122)
                col.setAlphaF(fade(k))
                p.setPen(QPen(col, bond_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(end, mid)

        if isinstance(self._site, FragmentSite) and self._site_h is not None:
            p.setPen(QPen(accent, 2.0, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(*scr[self._site.atom]), QPointF(*scr[self._site_h]))

        # 平面环中心 η 配位标记：选中时画出垂直于环面的配位方向
        self._ring_px = []
        if self.show_ring_markers:
            for k, ring in enumerate(self._rings):
                pts = scr[list(ring)]
                cx, cy = float(pts[:, 0].mean()), float(pts[:, 1].mean())
                self._ring_px.append((cx, cy))
                selected = k == ring_site
                hovered = self._hover == ("ring", k)
                if selected:
                    centroid, normal = fragment_attach.ring_geometry(self._struct, ring)
                    centroid_rel = centroid - self._struct_center()
                    others = [i for i in range(len(atoms)) if i not in ring]
                    off = (self._xyz[others] - centroid_rel) @ normal if others else np.zeros(0)
                    far = off[np.abs(off) > 0.3]
                    n_pos = -normal if len(far) and float(far.sum()) < 0 else normal
                    # 接入时取代基朝远离配位原子一侧，配位原子位于另一侧的环法线上
                    tip = self._project(centroid_rel - n_pos * 1.6)
                    p.setPen(QPen(accent, 2.0, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(QPointF(cx, cy), QPointF(*tip))
                    p.setBrush(accent)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawEllipse(QPointF(*tip), 4.0, 4.0)
                if selected or hovered or self._interactive:
                    fill = QColor(accent)
                    fill.setAlphaF(0.95 if selected else (0.35 if hovered else 0.14))
                    p.setBrush(fill)
                    p.setPen(QPen(accent if (selected or hovered) else QColor(T.ACCENT_RING), 1.3))
                    p.drawEllipse(QPointF(cx, cy), 7.5, 7.5)
                    f = QFont(self.font())
                    f.setPixelSize(9)
                    f.setBold(True)
                    p.setFont(f)
                    p.setPen(QColor(255, 255, 255) if selected else accent)
                    p.drawText(QRectF(cx - 7.5, cy - 7.5, 15, 15), Qt.AlignmentFlag.AlignCenter, "η")

        for i in (int(k) for k in np.argsort(depth)):
            center = QPointF(*scr[i])
            r = float(rpx[i])
            col = _element_qcolor(atoms[i].symbol)
            if i == self._site_h:
                fill = QColor(accent)
                fill.setAlphaF(0.14)
                p.setBrush(fill)
                p.setPen(QPen(accent, 1.6, Qt.PenStyle.DashLine))
                p.drawEllipse(center, r + 1.5, r + 1.5)
                continue
            grad = QRadialGradient(center + QPointF(-0.35 * r, -0.4 * r), 1.25 * r)
            light, dark = QColor(col).lighter(135), QColor(col).darker(135)
            light.setAlphaF(fade(i))
            dark.setAlphaF(fade(i))
            grad.setColorAt(0.0, light)
            grad.setColorAt(1.0, dark)
            p.setBrush(QBrush(grad))
            p.setPen(QPen(QColor(0, 0, 0, 60) if atoms[i].symbol != "H" else QColor(120, 128, 140, 150), 0.8))
            p.drawEllipse(center, r, r)
            if isinstance(self._site, FragmentSite) and i == self._site.atom:
                halo = QColor(accent)
                halo.setAlphaF(0.20)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(center, r + 6.0, r + 6.0)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(accent, 2.2))
                p.drawEllipse(center, r + 3.0, r + 3.0)
            elif self._hover == ("atom", i):
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(T.ACCENT_RING), 1.6))
                p.drawEllipse(center, r + 2.5, r + 2.5)
            if atoms[i].symbol not in ("C", "H") and r >= 7.0:
                f = QFont(self.font())
                f.setPixelSize(max(8, int(r * 0.95)))
                f.setBold(True)
                p.setFont(f)
                p.setPen(QColor(255, 255, 255) if col.lightness() < 150 else QColor(30, 30, 30))
                p.drawText(QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r),
                           Qt.AlignmentFlag.AlignCenter, atoms[i].symbol)
        p.end()

    def _struct_center(self) -> np.ndarray:
        return np.array([a.position for a in self._struct.atoms], dtype=np.float64).mean(axis=0)

    def _project(self, rel3: np.ndarray) -> tuple[float, float]:
        p = self._xyz @ self._rot.T
        radii = np.array([0.20 if a.symbol == "H" else 0.34 for a in self._struct.atoms])
        ext = float(np.max(np.linalg.norm(p[:, :2], axis=1) + radii))
        w, h = self.width(), self.height()
        scale = 0.88 * min(w, h) / (2.0 * max(ext, 1.6))
        q = self._rot @ rel3
        return (w / 2.0 + q[0] * scale, h / 2.0 - q[1] * scale)

    # 交互
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._interactive and event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()
            self._dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._interactive:
            return
        pos = event.position()
        if self._press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            dx, dy = pos.x() - self._press.x(), pos.y() - self._press.y()
            if not self._dragged and abs(dx) + abs(dy) > 3:
                self._dragged = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._dragged:
                self._rot = _rot_x(math.radians(dy * 0.6)) @ _rot_y(math.radians(dx * 0.6)) @ self._rot
                self._press = pos
                self.update()
            return
        hit = self._hit(pos)
        if hit != self._hover:
            self._hover = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit is not None else Qt.CursorShape.OpenHandCursor)
            self.hoverChanged.emit(self.describe(hit) if hit is not None else "")
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._interactive and event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if not self._dragged:
                self.pick(self._hit(event.position()))
            self._press = None
            self._dragged = False
            self.setCursor(Qt.CursorShape.PointingHandCursor if self._hover is not None
                           else Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover is not None:
            self._hover = None
            self.hoverChanged.emit("")
            self.update()
        super().leaveEvent(event)

    def describe(self, hit) -> str:
        st = self._struct
        if hit is None or st is None:
            return ""
        kind, i = hit
        if kind == "ring":
            n = len(self._rings[i])
            return tr("η{n} 环中心：单击设为配位位点，接入时环面垂直于轴向（不逐一成单键）", n=n)
        sym = st.symbol(i)
        if sym == "H":
            nbrs = st.neighbors(i)
            if len(nbrs) == 1:
                return tr("H{n}：取代此氢，经 {atom} 连接", n=i + 1, atom=f"{st.symbol(nbrs[0])}{nbrs[0] + 1}")
            return f"H{i + 1}"
        if not any(st.symbol(nb) == "H" for nb in st.neighbors(i)):
            return tr("{atom}：没有可取代的氢", atom=f"{sym}{i + 1}")
        return tr("{atom}：单击设为连接位点", atom=f"{sym}{i + 1}")

    def pick(self, hit) -> None:
        """hit 可为 ("atom", i) / ("ring", k) / 原子序号。"""
        if hit is None or self._struct is None:
            return
        if isinstance(hit, int):
            hit = ("atom", hit)
        kind, i = hit
        st = self._struct
        if kind == "ring":
            self.set_site(["ring", int(i)])
            return
        if st.symbol(i) == "H":
            nbrs = st.neighbors(i)
            if len(nbrs) == 1:
                self.set_site([nbrs[0], i])
            return
        if not any(st.symbol(nb) == "H" for nb in st.neighbors(i)):
            self.rejected.emit(tr("{atom} 没有可取代的氢，不能作为连接位点。", atom=f"{st.symbol(i)}{i + 1}"))
            return
        self.set_site([i, None])


def library_icon(entry, lib, size):
    svg = None if entry.custom else _preview_catalog().get(entry.key)
    if svg:
        w, h = size.width(), size.height()
        pix = QPixmap(w * 2, h * 2)
        pix.setDevicePixelRatio(2.0)
        pix.fill(Qt.GlobalColor.transparent)
        renderer = QSvgRenderer(svg.encode("utf-8"))
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        vb = renderer.viewBoxF()
        s = min(w / vb.width(), h / vb.height()) if vb.width() > 0 and vb.height() > 0 else 1.0
        tw, th = vb.width() * s, vb.height() * s
        renderer.render(painter, QRectF((w - tw) / 2, (h - th) / 2, tw, th))
        painter.end()
        icon = QIcon(pix)
    else:
        try:
            icon = render_fragment_icon(lib.structure(entry.key), entry.site, size)
        except Exception:  # noqa: BLE001
            icon = QIcon()
    return icon


def render_fragment_icon(struct, site, size: QSize, *, mark_site=False) -> QIcon:
    """无预烘焙键线图（自定义片段）时，用三维投影球棍图作为卡片缩略图。"""
    view = FragmentSiteView(interactive=False)
    view.background = False
    view.show_ring_markers = False
    view.resize(size)
    view.set_fragment(struct, site)
    pix = QPixmap(size.width() * 2, size.height() * 2)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.GlobalColor.transparent)
    from PySide6.QtGui import QRegion
    view.render(pix, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    if mark_site:
        # 所有位点使用同一相机。圈表示环中心，实心点表示连接原子，橙线标出特定氢。
        parsed = fragment_attach.parse_site(struct, site)
        _, scr, _ = view._layout()
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        if isinstance(parsed, RingSite):
            center = scr[list(view.rings()[parsed.ring])].mean(axis=0)
            painter.setPen(QPen(QColor(T.ACCENT), 2))
            painter.drawEllipse(QPointF(*center), 5, 5)
        else:
            point = QPointF(*scr[parsed.atom])
            if parsed.hydrogen is not None:
                other = QPointF(*scr[parsed.hydrogen])
                painter.setPen(QPen(QColor(T.WARNING), 2.5))
                painter.drawLine(point, other)
                painter.setBrush(QColor(T.WARNING))
                painter.drawEllipse(other, 1.5, 1.5)
            painter.setBrush(QColor(T.ACCENT))
            painter.setPen(QPen(QColor(T.SURFACE), 1))
            painter.drawEllipse(point, 3, 3)
        painter.end()
    view.deleteLater()
    return QIcon(pix)


# ── 左侧库列表 ──────────────────────────────────────────────────────────
class _NavDelegate(QStyledItemDelegate):
    _GLYPH = {FAVORITES: "★", "custom": "▤", RECENT: "◷"}

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(option.rect).adjusted(2, 1, -2, -1)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        drop = bool(index.data(Qt.ItemDataRole.UserRole + 9))
        if selected or hovered or drop:
            painter.setPen(QPen(QColor(T.ACCENT), 1.2) if drop else Qt.PenStyle.NoPen)
            painter.setBrush(QColor(T.ACCENT_SOFT if (selected or drop) else T.HOVER))
            painter.drawRoundedRect(r, T.RADIUS_CONTROL, T.RADIUS_CONTROL)
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(T.ACCENT))
            painter.drawRoundedRect(QRectF(r.left(), r.top() + 8, 3, r.height() - 16), 1.5, 1.5)
        kind = index.data(_ROLE_KIND)
        glyph = self._GLYPH.get(kind, "")
        x0 = 12
        if glyph:
            painter.setFont(make_font(T.FONT_CAPTION))
            painter.setPen(QColor(T.ACCENT if selected or kind == FAVORITES else T.TEXT_3))
            painter.drawText(r.adjusted(10, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, glyph)
            x0 = 26
        f = make_font(T.FONT_LABEL)
        f.setBold(selected)
        painter.setFont(f)
        painter.setPen(QColor(T.ACCENT if selected else T.TEXT))
        text = painter.fontMetrics().elidedText(str(index.data(Qt.ItemDataRole.DisplayRole)),
                                                Qt.TextElideMode.ElideRight, int(r.width() - x0 - 34))
        painter.drawText(r.adjusted(x0, 0, -30, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        count = index.data(_ROLE_COUNT)
        if count is not None:
            painter.setFont(make_font(T.FONT_CAPTION))
            painter.setPen(QColor(T.ACCENT if selected else T.TEXT_3))
            painter.drawText(r.adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                             str(count))
        painter.restore()

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(140, 30)


class _NavList(QListWidget):
    """库列表：内部拖动调整顺序；接收从卡片拖来的片段加入常用 / 自定义库。"""

    fragmentDropped = Signal(str, str)   # (库键, 片段键)
    orderChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setAcceptDrops(True)
        self._drop_row = -1

    def _set_drop_row(self, row: int) -> None:
        if row == self._drop_row:
            return
        for r in (self._drop_row, row):
            it = self.item(r) if r >= 0 else None
            if it is not None:
                it.setData(Qt.ItemDataRole.UserRole + 9, r == row)
        self._drop_row = row

    def _target_row(self, event) -> int:
        it = self.itemAt(event.position().toPoint())
        if it is None or it.data(_ROLE_KIND) not in (FAVORITES, "custom"):
            return -1
        return self.row(it)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_MIME):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_MIME):
            row = self._target_row(event)
            self._set_drop_row(row)
            if row >= 0:
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            else:
                event.ignore()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop_row(-1)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_MIME):
            row = self._target_row(event)
            self._set_drop_row(-1)
            if row >= 0:
                key = bytes(event.mimeData().data(_MIME)).decode("utf-8")
                self.fragmentDropped.emit(str(self.item(row).data(_ROLE_KEY)), key)
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            else:
                event.ignore()
            return
        super().dropEvent(event)
        QTimer.singleShot(0, self.orderChanged.emit)


# ── 卡片网格 ────────────────────────────────────────────────────────────
class _FragmentGrid(QListWidget):
    """卡片网格：列数随可用宽度自适应；拖动卡片可在可编辑库内排序，或拖到左侧库中加入。"""

    reordered = Signal(list)

    MIN_CELL = 108
    CELL_H = 100

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setWordWrap(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.reorder_enabled = False
        self._columns = 4
        self._drag_press_pos: QPoint | None = None
        self._drag_item_key: str | None = None
        self._drop_index: int = -1
        self._armed = None

    def columns(self) -> int:
        return self._columns

    def relayout(self, force: bool = False) -> None:
        # 始终为纵向滚动条预留宽度：滚动条出现 / 消失时不会因视口变窄而换行或在右侧留白
        vw = max(1, self.width() - 2 * self.frameWidth() - 12)
        cols = max(2, vw // self.MIN_CELL)
        cell_w = vw // cols
        if not force and self._columns == cols and self.gridSize().width() == cell_w:
            self.doItemsLayout()
            return
        self._columns = cols
        self.setGridSize(QSize(cell_w, self.CELL_H))
        hint = QSize(cell_w - 8, self.CELL_H - 8)
        for row in range(self.count()):
            self.item(row).setSizeHint(hint)
        self.doItemsLayout()

    def viewportEvent(self, event) -> bool:  # noqa: N802
        # 滚动条出现 / 消失只改变视口宽度，须据视口尺寸重算列数，避免右侧留白或换行
        if event.type() == event.Type.Resize:
            QTimer.singleShot(0, self.relayout)
        return super().viewportEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.relayout()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            it = self.itemAt(pos)
            self._drag_press_pos = pos if it is not None else None
            self._drag_item_key = str(it.data(_ROLE_KEY)) if it is not None else None
        else:
            self._drag_press_pos = None
            self._drag_item_key = None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (self._drag_press_pos is not None and self._drag_item_key is not None
                and event.buttons() & Qt.MouseButton.LeftButton):
            dist = (event.position().toPoint() - self._drag_press_pos).manhattanLength()
            if dist >= QApplication.startDragDistance():
                self._drag_press_pos = self._armed = None
                self.startDrag(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction)
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        key = item.data(_ROLE_KEY) if item is not None else None
        click = (event.button() == Qt.LeftButton and self._drag_press_pos is not None
                 and key and key == self._drag_item_key
                 and (self._drag_press_pos-pos).manhattanLength() < QApplication.startDragDistance())
        self._drag_press_pos = self._drag_item_key = None
        super().mouseReleaseEvent(event)
        if click and self._armed == key and self.currentItem() is item:
            self._armed = None
            self.itemActivated.emit(item)
        else:
            self._armed = key if click else None

    def mouseDoubleClickEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item is not None and event.button() == Qt.LeftButton:
            self._drag_press_pos = self._drag_item_key = self._armed = None
            self.setCurrentItem(item)
            event.accept()
            self.itemActivated.emit(item)
            return
        super().mouseDoubleClickEvent(event)

    def _compute_drop_index(self, pos: QPoint) -> int:
        """按鼠标落点计算插入位置（0..count，兼顾卡片左右半区与网格间隙）。"""
        n = self.count()
        if n <= 0:
            return 0
        it = self.itemAt(pos)
        if it is not None:
            row = self.row(it)
            rect = self.visualItemRect(it)
            return row + 1 if pos.x() > rect.center().x() else row
        best_row = n - 1
        best_d2 = float("inf")
        best_right = True
        for row in range(n):
            rect = self.visualItemRect(self.item(row))
            cx, cy = rect.center().x(), rect.center().y()
            d2 = (pos.x() - cx) ** 2 + (pos.y() - cy) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_row = row
                best_right = pos.x() > cx
        return best_row + (1 if best_right else 0)

    def _set_drop_index(self, idx: int) -> None:
        if idx != self._drop_index:
            self._drop_index = idx
            self.viewport().update()

    def startDrag(self, supported) -> None:  # noqa: N802
        it = self.currentItem()
        if it is None and self._drag_item_key is not None:
            for row in range(self.count()):
                cand = self.item(row)
                if cand is not None and str(cand.data(_ROLE_KEY)) == self._drag_item_key:
                    it = cand
                    break
        if it is None:
            return
        md = QMimeData()
        md.setData(_MIME, str(it.data(_ROLE_KEY)).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(md)
        icon = it.icon()
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(QSize(72, 48)))
            drag.setHotSpot(QPoint(36, 24))
        actions = Qt.DropAction.CopyAction | (Qt.DropAction.MoveAction if self.reorder_enabled else Qt.DropAction.CopyAction)
        drag.exec(actions, Qt.DropAction.MoveAction if self.reorder_enabled else Qt.DropAction.CopyAction)
        self._set_drop_index(-1)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_MIME) and self.reorder_enabled and event.source() is self:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            self._set_drop_index(self._compute_drop_index(event.position().toPoint()))
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasFormat(_MIME) and self.reorder_enabled and event.source() is self:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            self._set_drop_index(self._compute_drop_index(event.position().toPoint()))
        else:
            self._set_drop_index(-1)
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop_index(-1)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self._set_drop_index(-1)
        if not (event.mimeData().hasFormat(_MIME) and self.reorder_enabled and event.source() is self):
            event.ignore()
            return
        key = bytes(event.mimeData().data(_MIME)).decode("utf-8")
        keys = [str(self.item(r).data(_ROLE_KEY)) for r in range(self.count())]
        if key not in keys:
            event.ignore()
            return
        old_idx = keys.index(key)
        dest = self._compute_drop_index(event.position().toPoint())
        if dest > old_idx:
            dest -= 1
        dest = max(0, min(dest, len(keys) - 1))
        if dest != old_idx:
            keys.pop(old_idx)
            keys.insert(dest, key)
            QTimer.singleShot(0, lambda ks=list(keys): self.reordered.emit(ks))
        event.setDropAction(Qt.DropAction.CopyAction)   # 自行重排，阻止视图删除源条目
        event.accept()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._drop_index < 0 or not self.reorder_enabled or self.count() <= 0:
            return
        n = self.count()
        if self._drop_index < n:
            rect = self.visualItemRect(self.item(self._drop_index))
            x = max(2, rect.left() - 2)
        else:
            rect = self.visualItemRect(self.item(n - 1))
            x = min(self.viewport().width() - 3, rect.right() + 2)
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(T.ACCENT), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(x, rect.top() + 6, x, rect.bottom() - 6)
        p.end()


# ── 片段库窗口 ──────────────────────────────────────────────────────────
class FragmentPickerPopover(Popover):
    """片段库：库列表 + 键线卡片 + 三维连接位点预览；支持常用、自定义库、自定义片段与拖动排序。"""

    selected = Signal(str, str, object)  # (名称, 模板引用：SMILES 或自定义片段键, 位点 JSON)

    def __init__(self, parent: QWidget | None = None, *, initial_tab: int = 0, action_hint: str | Callable[[], str] = "",
                 selection_provider=None):
        super().__init__(parent)
        # 工具窗口：不因点击画布等外部操作自动关闭（便于导入文件、命名等对话框交互），Esc / ✕ / 放置后关闭
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.lib = FragmentLibrary()
        self._selection_provider = selection_provider
        self._current: LibraryEntry | None = None
        self._struct = None
        self._icons: dict[str, QIcon] = {}
        self._action_hint = action_hint
        self.wheel_entry: str | None = None
        self._wheel_filter: str | None = None
        self._committed = False
        self._drag_origin: QPoint | None = None
        self._cats = []

        self.setFixedWidth(self._fit_width())
        self.body.setContentsMargins(16, 12, 16, 14)
        self.body.setSpacing(10)

        # 顶栏（可拖动窗口）
        self._header = QWidget(self)
        hdr = QHBoxLayout(self._header)
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(10)
        title = QLabel(tr("片段库"), self._header)
        title.setFont(make_font(T.FONT_TITLE))
        title.setStyleSheet(f"color: {T.TEXT}; font-weight: 600; background: transparent;")
        hdr.addWidget(title)
        hdr.addSpacing(4)
        self.search_edit = QLineEdit(self._header)
        self.search_edit.setObjectName("fragSearch")
        self.search_edit.setFixedHeight(30)
        self.search_edit.setPlaceholderText(tr("搜索名称、英文名或 SMILES"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.addAction(draw_line_icon("search", 14, T.TEXT_3), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.setStyleSheet(
            f"QLineEdit#fragSearch {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE}; border-radius: {T.RADIUS_CONTROL}px; padding: 0 8px; }}"
            f"QLineEdit#fragSearch:focus {{ background: {T.SURFACE}; border: 1.5px solid {T.ACCENT}; }}"
        )
        self.search_edit.textChanged.connect(self._apply_filter)
        self.search_edit.returnPressed.connect(self._commit_current)
        hdr.addWidget(self.search_edit, 1)
        self.btn_import = QToolButton(self._header)
        self.btn_import.setText(tr("导入"))
        self.btn_import.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.btn_import.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_import.setFixedHeight(30)
        self.btn_import.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import.setStyleSheet(
            f"QToolButton {{ color: {T.TEXT}; background: {T.SURFACE}; border: 1px solid {T.LINE_STRONG};"
            f" border-radius: {T.RADIUS_CONTROL}px; padding: 0 12px; }}"
            f"QToolButton:hover {{ background: {T.HOVER}; }}"
            "QToolButton::menu-indicator { image: none; width: 0; }"
        )
        imp = _new_light_menu(self.btn_import)
        imp.addAction(tr("从文件导入片段…"), self.import_fragment_file)
        self.act_from_selection = imp.addAction(tr("将当前选区存为片段…"), self.import_from_selection)
        imp.addSeparator()
        imp.addAction(tr("导入片段库文件…"), self.import_library_file)
        imp.addAction(tr("导出全部自定义库…"), lambda: self.export_library(None))
        imp.aboutToShow.connect(self._refresh_import_menu)
        self.btn_import.setMenu(imp)
        hdr.addWidget(self.btn_import)
        btn_close = IconButton(draw_line_icon("close", 15, T.TEXT_2), tr("关闭"), self._header, size=28)
        btn_close.clicked.connect(self.close)
        hdr.addWidget(btn_close)
        self._header.setAttribute(Qt.WA_NoMousePropagation)
        self._header.setCursor(Qt.OpenHandCursor)
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._header.installEventFilter(self)
        self._surface.installEventFilter(self)
        self.setAttribute(Qt.WA_NoMousePropagation)
        self._surface.setAttribute(Qt.WA_NoMousePropagation)
        self._surface.setCursor(Qt.ArrowCursor)
        self.search_edit.setCursor(Qt.IBeamCursor)
        self.body.addWidget(self._header)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(12)

        # 左：库列表 + 新建库
        nav_col = QVBoxLayout()
        nav_col.setSpacing(6)
        self.nav = _NavList(self)
        self.nav.setObjectName("fragNav")
        self.nav.setFixedWidth(150)
        self.nav.setItemDelegate(_NavDelegate(self.nav))
        self.nav.setMouseTracking(True)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.nav.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.nav.customContextMenuRequested.connect(self._nav_menu)
        self.nav.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.nav.setStyleSheet(
            "QListWidget#fragNav { background: transparent; border: none; outline: none; }"
            "QListWidget#fragNav::item { border: none; }" + _SLIM_SCROLL
        )
        self.nav.currentRowChanged.connect(self._on_category_changed)
        self.nav.fragmentDropped.connect(self._add_to_category)
        self.nav.orderChanged.connect(self._persist_nav_order)
        self.nav.itemChanged.connect(self._on_nav_item_renamed)
        nav_col.addWidget(self.nav, 1)
        self.btn_new_lib = GhostButton(tr("＋ 新建库"), self)
        self.btn_new_lib.setFixedHeight(28)
        self.btn_new_lib.setToolTip(tr("新建自定义片段库"))
        self.btn_new_lib.clicked.connect(lambda: self.create_library(rename=True))
        nav_col.addWidget(self.btn_new_lib)
        nav_w = QWidget(self)
        nav_w.setFixedWidth(150)
        nav_w.setLayout(nav_col)
        content.addWidget(nav_w)

        sep = QWidget(self)
        sep.setFixedWidth(1)
        sep.setStyleSheet(f"background: {T.LINE};")
        content.addWidget(sep)

        # 中：卡片网格（自适应列数）
        self.grid = _FragmentGrid(self)
        self.grid.setObjectName("fragGrid")
        self.grid.setIconSize(QSize(92, 58))
        self.grid.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.grid.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._card_menu)
        self.grid.setStyleSheet(
            f"QListWidget#fragGrid {{ background: {T.SURFACE}; border: none; outline: none; }}"
            f"QListWidget#fragGrid::item {{ background: {T.SURFACE}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE}; border-radius: {T.RADIUS_TILE}px;"
            f" margin: 4px; padding: 4px 2px 4px 2px; font-size: {T.FONT_CAPTION}pt; }}"
            f"QListWidget#fragGrid::item:hover {{ background: {T.HOVER}; border-color: {T.LINE_STRONG}; }}"
            f"QListWidget#fragGrid::item:selected {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
            f" border: 1.5px solid {T.ACCENT_RING}; }}" + _SLIM_SCROLL
        )
        self.grid.currentItemChanged.connect(self._on_card_changed)
        self.grid.itemActivated.connect(lambda _it: self._commit_current())
        self.grid.reordered.connect(self._on_grid_reordered)
        self.empty_lbl = QLabel("", self.grid)
        self.empty_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        self.empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_lbl.setWordWrap(True)
        self.empty_lbl.hide()
        content.addWidget(self.grid, 1)

        # 右：连接位点预览
        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(6)
        name_row = QHBoxLayout()
        name_row.setSpacing(4)
        self.name_lbl = QLabel("", self)
        self.name_lbl.setFont(make_font(T.FONT_TITLE))
        self.name_lbl.setStyleSheet(f"color: {T.TEXT}; font-weight: 600; background: transparent;")
        name_row.addWidget(self.name_lbl, 1)
        self.btn_fav = QToolButton(self)
        self.btn_fav.setCheckable(True)
        self.btn_fav.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav.setFixedSize(28, 28)
        self.btn_fav.setStyleSheet(
            f"QToolButton {{ border: none; border-radius: {T.RADIUS_CONTROL}px; color: {T.TEXT_3};"
            f" font-size: 15pt; background: transparent; }}"
            f"QToolButton:hover {{ background: {T.HOVER}; }}"
            f"QToolButton:checked {{ color: #F59E0B; }}"
        )
        self.btn_fav.setText("☆")
        self.btn_fav.toggled.connect(self._toggle_favorite)
        name_row.addWidget(self.btn_fav)
        side.addLayout(name_row)
        self.meta_lbl = QLabel("", self)
        self.meta_lbl.setFont(make_font(T.FONT_CAPTION))
        self.meta_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        side.addWidget(self.meta_lbl)
        self.site_view = FragmentSiteView(self)
        self.site_view.setFixedSize(248, 198)
        self.site_view.siteChanged.connect(self._on_site_changed)
        self.site_view.hoverChanged.connect(self._on_hover_text)
        self.site_view.rejected.connect(self._on_reject)
        side.addWidget(self.site_view)
        site_row = QHBoxLayout()
        site_row.setSpacing(6)
        cap = QLabel(tr("连接位点"), self)
        cap.setFont(make_font(T.FONT_CAPTION))
        cap.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        site_row.addWidget(cap)
        self.site_lbl = QLabel("—", self)
        self.site_lbl.setFont(make_font(T.FONT_LABEL))
        self.site_lbl.setStyleSheet(
            f"color: {T.ACCENT}; background: {T.ACCENT_SOFT}; border-radius: {T.RADIUS_CONTROL}px;"
            f" padding: 2px 8px; font-weight: 600;"
        )
        site_row.addWidget(self.site_lbl)
        site_row.addStretch(1)
        self.btn_reset_site = GhostButton(tr("恢复默认"), self)
        self.btn_reset_site.setFixedHeight(26)
        self.btn_reset_site.setToolTip(tr("恢复该片段的默认连接位点"))
        self.btn_reset_site.clicked.connect(self._reset_site)
        site_row.addWidget(self.btn_reset_site)
        side.addLayout(site_row)
        self.hint_lbl = QLabel("", self)
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setFont(make_font(T.FONT_CAPTION))
        self.hint_lbl.setMinimumHeight(44)
        self.hint_lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        side.addWidget(self.hint_lbl)
        side.addStretch(1)
        lib_row = QHBoxLayout()
        lib_row.setContentsMargins(0, 0, 0, 0)
        lib_row.setSpacing(6)
        self.btn_add_fav = SecondaryButton(tr("加入常用"), self)
        self.btn_add_fav.setFixedHeight(28)
        self.btn_add_fav.setToolTip(tr("将当前片段加入或移出「常用」库"))
        self.btn_add_fav.clicked.connect(self._on_add_fav_clicked)
        lib_row.addWidget(self.btn_add_fav, 1)
        self.btn_add_lib = SecondaryButton(tr("加入库…"), self)
        self.btn_add_lib.setFixedHeight(28)
        self.btn_add_lib.setToolTip(tr("将当前片段加入自定义库"))
        self.btn_add_lib.clicked.connect(self._open_add_lib_menu)
        lib_row.addWidget(self.btn_add_lib, 1)
        side.addLayout(lib_row)
        self.btn_place = PrimaryButton(tr("放置"), self)
        self.btn_place.setFixedHeight(32)
        self.btn_place.clicked.connect(self._commit_current)
        side.addWidget(self.btn_place)
        side_w = QWidget(self)
        side_w.setFixedWidth(248)
        side_w.setLayout(side)
        content.addWidget(side_w)

        holder = QWidget(self)
        holder.setLayout(content)
        holder.setFixedHeight(self._fit_content_height())
        self.body.addWidget(holder)

        self._rebuild_nav()
        self._select_initial(initial_tab)
        attach_retranslator(self)

    def select_wheel_entry(self, key: str) -> None:
        self.wheel_entry = key
        entry = self.lib.entry(key)
        if entry is not None:
            self._wheel_filter = fragment_name(entry)
            self.search_edit.setText(self._wheel_filter)
            self._select_key(key)

    @staticmethod
    def _entry_tip(entry: LibraryEntry) -> str:
        tip = f"{entry.name} · {entry.en}" if entry.en and get_language() == "zh_CN" else fragment_name(entry)
        return tip + (tr("（自定义）") if entry.custom else "")

    def on_language_changed(self):
        for action in self.btn_import.menu().actions():
            if not action.isSeparator():
                action.setText(option_text(action.text()))
        # Keep the current site (including the selected H) and any user search.
        if (self._wheel_filter and not self.search_edit.isModified()
                and self.search_edit.text() == self._wheel_filter):
            entry = self.lib.entry(self.wheel_entry)
            if entry is not None:
                with QSignalBlocker(self.search_edit):
                    self._wheel_filter = fragment_name(entry)
                    self.search_edit.setText(self._wheel_filter)
        for index, cat in enumerate(self._cats):
            if cat.kind != "custom":
                self.nav.item(index).setText(tr(cat.label))
        for index in range(self.grid.count()):
            item = self.grid.item(index)
            entry = self.lib.entry(item.data(_ROLE_KEY))
            if entry:
                item.setText(fragment_name(entry))
                item.setToolTip(self._entry_tip(entry))
        if self._current:
            self.name_lbl.setText(fragment_name(self._current))
            self._refresh_site_label()
            self._refresh_meta()
            self._show_default_hint()
        self.grid.viewport().update()

    # ── 尺寸 ───────────────────────────────────────────────────────────
    def _avail(self):
        from PySide6.QtGui import QGuiApplication
        anchor = self.parentWidget()
        screen = anchor.screen() if anchor is not None else QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else None

    def _fit_width(self) -> int:
        geo = self._avail()
        avail = geo.width() if geo is not None else 1600
        return int(max(720, min(1000, avail - 120)))

    def _fit_content_height(self) -> int:
        geo = self._avail()
        avail = geo.height() if geo is not None else 900
        return int(max(320, min(460, avail - 150)))

    # ── 拖动窗口 ───────────────────────────────────────────────────────
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        et = event.type()
        if obj not in (self._header, self._surface):
            return super().eventFilter(obj, event)
        if et == event.Type.MouseButtonPress and event.button() == Qt.LeftButton:
            if obj is self._surface and event.position().y() > self._header.geometry().bottom() + 6:
                return False
            self._drag_origin = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            obj.grabMouse()
            self._header.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return True
        if et == event.Type.MouseMove and self._drag_origin is not None:
            point = event.globalPosition().toPoint()
            area = (QApplication.screenAt(point) or self.screen()).availableGeometry()
            target = point - self._drag_origin
            target.setX(max(area.left()-self.width()+110, min(area.right()-110, target.x())))
            target.setY(max(area.top()-12, min(area.bottom()-54, target.y())))
            self.move(target)
            event.accept()
            return True
        if et in (event.Type.MouseButtonRelease, event.Type.Hide, event.Type.UngrabMouse) and self._drag_origin is not None:
            self._drag_origin = None
            if QWidget.mouseGrabber() is obj:
                obj.releaseMouse()
            self._header.setCursor(Qt.OpenHandCursor)
            return et == event.Type.MouseButtonRelease
        return super().eventFilter(obj, event)

    # ── 库列表 ─────────────────────────────────────────────────────────
    def _category_name(self, key: str) -> str:
        return next((c.label if c.kind == "custom" else tr(c.label)
                     for c in self._cats if c.key == key), "")

    def _rebuild_nav(self, select_key: str | None = None) -> None:
        cur_key = select_key or self._current_cat_key()
        self.nav.blockSignals(True)
        self.nav.clear()
        self._cats = self.lib.categories()
        for cat in self._cats:
            it = QListWidgetItem(cat.label if cat.kind == "custom" else tr(cat.label))
            it.setData(_ROLE_KEY, cat.key)
            it.setData(_ROLE_COUNT, len(cat.entries))
            it.setData(_ROLE_KIND, cat.kind)
            flags = it.flags() | Qt.ItemFlag.ItemIsDragEnabled
            if cat.kind == "custom":
                flags |= Qt.ItemFlag.ItemIsEditable
            if cat.kind == RECENT:
                flags &= ~Qt.ItemFlag.ItemIsDragEnabled
            it.setFlags(flags & ~Qt.ItemFlag.ItemIsDropEnabled)
            self.nav.addItem(it)
        self.nav.blockSignals(False)
        if cur_key is not None:
            keys = [c.key for c in self._cats]
            if cur_key in keys:
                self.nav.blockSignals(True)
                self.nav.setCurrentRow(keys.index(cur_key))
                self.nav.blockSignals(False)

    def _current_cat_key(self) -> str | None:
        it = self.nav.currentItem() if hasattr(self, "nav") else None
        return str(it.data(_ROLE_KEY)) if it is not None else None

    def _current_cat(self):
        key = self._current_cat_key()
        return next((c for c in self._cats if c.key == key), None)

    def _select_initial(self, initial_tab: int) -> None:
        keys = [c.key for c in self._cats]
        saved = settings.get(_LAST_CAT_KEY, "")
        row = initial_tab if isinstance(initial_tab, int) and 0 <= initial_tab < self.nav.count() else 0
        if isinstance(saved, str) and saved in keys:
            row = keys.index(saved)
        self.nav.blockSignals(True)
        self.nav.setCurrentRow(row)
        self.nav.blockSignals(False)
        self._on_category_changed(row)
        last = settings.get(_LAST_KEY, "")
        if isinstance(last, str):
            self._select_key(last)

    def current_tab_index(self) -> int:
        return max(0, self.nav.currentRow())

    def _on_category_changed(self, row: int) -> None:
        if self.search_edit.text().strip():
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
        cat = self._cats[row] if 0 <= row < len(self._cats) else None
        self.grid.reorder_enabled = bool(cat is not None and cat.editable)
        self._fill_grid(list(cat.entries) if cat else [], empty_text=self._empty_text(cat))

    @staticmethod
    def _empty_text(cat) -> str:
        if cat is not None and cat.kind == "custom":
            return tr("此库还没有片段。\n可将左侧任意库中的卡片拖到此库，或在卡片右键菜单中选择「加入库」。")
        if cat is not None and cat.kind == FAVORITES:
            return tr("常用为空。\n在卡片右键菜单或预览区 ☆ 中加入常用。")
        return tr("未找到匹配的片段")

    def _persist_nav_order(self) -> None:
        keys = [str(self.nav.item(r).data(_ROLE_KEY)) for r in range(self.nav.count())]
        self.lib.reorder_categories(keys)
        self.lib.save()
        self._rebuild_nav()

    def _on_nav_item_renamed(self, item) -> None:
        if item.data(_ROLE_KIND) != "custom":
            return
        key = str(item.data(_ROLE_KEY))
        label = item.text().strip()
        if not label:
            self._rebuild_nav()
            return
        self.lib.rename_library(key, label)
        self.lib.save()

    def create_library(self, *, rename: bool = False, label: str | None = None) -> str:
        names = {lbl for _k, lbl in self.lib.custom_libraries()}
        if not label:
            n = 1
            while tr("新建库 {n}", n=n) in names:
                n += 1
            label = tr("新建库 {n}", n=n)
        key = self.lib.create_library(label)
        self.lib.save()
        self._rebuild_nav(select_key=key)
        self._on_category_changed(self.nav.currentRow())
        if rename:
            self.nav.editItem(self.nav.currentItem())
        return key

    def _nav_menu(self, pos) -> None:
        it = self.nav.itemAt(pos)
        if it is None:
            menu = _new_light_menu(self)
            menu.addAction(tr("新建库"), lambda: self.create_library(rename=True))
            menu.exec(self.nav.mapToGlobal(pos))
            return
        key, kind = str(it.data(_ROLE_KEY)), it.data(_ROLE_KIND)
        menu = _new_light_menu(self)
        if kind == "custom":
            menu.addAction(tr("重命名"), lambda: self.nav.editItem(it))
            menu.addAction(tr("导出此库…"), lambda: self.export_library(key))
            menu.addSeparator()
            menu.addAction(tr("删除此库"), lambda: self.delete_library(key))
        elif kind == FAVORITES:
            menu.addAction(tr("导出常用…"), lambda: self.export_library(FAVORITES))
            menu.addAction(tr("恢复默认常用"), self.reset_favorites)
        else:
            act = menu.addAction(tr("内置分类（可拖动调整顺序）"))
            act.setEnabled(False)
        menu.addSeparator()
        menu.addAction(tr("新建库"), lambda: self.create_library(rename=True))
        menu.exec(self.nav.mapToGlobal(pos))

    def delete_library(self, key: str, *, confirm: bool = True) -> None:
        label = next((lbl for k, lbl in self.lib.custom_libraries() if k == key), "")
        if confirm and QMessageBox.question(
            self, tr("删除库"), tr("删除自定义库「{label}」？\n库中引用的片段不会被删除。", label=label),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.lib.delete_library(key)
        self.lib.save()
        self._rebuild_nav(select_key=FAVORITES)
        self._on_category_changed(self.nav.currentRow())

    def reset_favorites(self) -> None:
        self.lib.reset_favorites()
        self._refresh_after_change()

    # ── 卡片 ───────────────────────────────────────────────────────────
    def _fill_grid(self, entries: list[LibraryEntry], *, empty_text: str | None = None) -> None:
        keep = self._current.key if self._current is not None else None
        self.grid.blockSignals(True)
        self.grid.clear()
        self.grid._armed = None
        target = None
        for entry in entries:
            it = QListWidgetItem(self._icon_for(entry), fragment_name(entry))
            it.setData(_ROLE_KEY, entry.key)
            it.setToolTip(self._entry_tip(entry))
            self.grid.addItem(it)
            if entry.key == keep:
                target = it
        self.grid.relayout(force=True)
        self.grid.blockSignals(False)
        self.empty_lbl.setText(empty_text or tr("未找到匹配的片段"))
        self.empty_lbl.setVisible(self.grid.count() == 0)
        self.empty_lbl.setGeometry(16, 0, max(160, self.grid.width() - 32), 180)
        if self.grid.count():
            item = target or self.grid.item(0)
            self.grid.setCurrentItem(item)
            self._on_card_changed(item, None, force=True)
        else:
            self._clear_preview()

    def _icon_for(self, entry: LibraryEntry) -> QIcon:
        icon = self._icons.get(entry.key)
        if icon is not None:
            return icon
        size = QSize(92, 58)
        icon = library_icon(entry, self.lib, size)
        self._icons[entry.key] = icon
        return icon

    def _apply_filter(self, text: str) -> None:
        q = (text or "").strip()
        if not q:
            self._on_category_changed(self.nav.currentRow())
            return
        self.grid.reorder_enabled = False
        self._fill_grid(self.lib.search(q))

    def _select_key(self, key: str) -> None:
        for row in range(self.grid.count()):
            it = self.grid.item(row)
            if it.data(_ROLE_KEY) == key:
                self.grid.setCurrentItem(it)
                self.grid.scrollToItem(it)
                return

    def _on_grid_reordered(self, keys: list) -> None:
        cat = self._current_cat()
        if cat is None or not cat.editable or self.search_edit.text().strip():
            return
        self.lib.reorder_entries(cat.key, keys)
        self.lib.save()
        self._refresh_after_change()

    def _add_to_category(self, cat_key: str, entry_key: str) -> None:
        if self.lib.add_to(cat_key, entry_key):
            self.lib.save()
            label = self._category_name(cat_key)
            self._refresh_after_change()
            self._set_hint(tr("已加入「{label}」。", label=label), T.SUCCESS)
        else:
            self._set_hint(tr("该片段已在此库中。"), T.TEXT_3)

    def _remove_from_current(self, entry_key: str) -> None:
        cat = self._current_cat()
        if cat is None or not cat.editable:
            return
        self.lib.remove_from(cat.key, entry_key)
        self.lib.save()
        self._refresh_after_change()

    def _refresh_after_change(self) -> None:
        cur_key = self._current_cat_key()
        self._rebuild_nav(select_key=cur_key)
        if self.search_edit.text().strip():
            self._apply_filter(self.search_edit.text())
        else:
            self._on_category_changed(self.nav.currentRow())
        self._sync_fav_button()

    def _populate_add_library_menu(self, menu: QMenu, key: str) -> None:
        """填充「加入库」子菜单或下拉菜单（列出全部自定义库及新建库选项）。"""
        for lib_key, label in self.lib.custom_libraries():
            act = menu.addAction(label, lambda _=False, lk=lib_key: self._add_to_category(lk, key))
            act.setEnabled(key not in [e.key for c in self._cats if c.key == lib_key for e in c.entries])
        if self.lib.custom_libraries():
            menu.addSeparator()
        menu.addAction(tr("新建库并加入…"), lambda: self._new_library_with(key))

    def _on_add_fav_clicked(self) -> None:
        if self._current is None:
            return
        self._set_favorite(self._current.key, not self.lib.is_favorite(self._current.key))

    def _open_add_lib_menu(self) -> None:
        if self._current is None:
            return
        menu = _new_light_menu(self)
        self._populate_add_library_menu(menu, self._current.key)
        menu.exec(self.btn_add_lib.mapToGlobal(QPoint(0, self.btn_add_lib.height())))

    def _card_menu(self, pos) -> None:
        it = self.grid.itemAt(pos)
        if it is None:
            return
        self.grid.setCurrentItem(it)
        key = str(it.data(_ROLE_KEY))
        entry = self.lib.entry(key)
        if entry is None:
            return
        menu = _new_light_menu(self)
        menu.addAction(tr("放置"), self._commit_current)
        menu.addSeparator()
        if self.lib.is_favorite(key):
            menu.addAction(tr("从常用移除"), lambda: self._set_favorite(key, False))
        else:
            menu.addAction(tr("加入常用"), lambda: self._set_favorite(key, True))
        sub = menu.addMenu(tr("加入库"))
        sub.setStyleSheet(_MENU_QSS)
        self._populate_add_library_menu(sub, key)
        cat = self._current_cat()
        if cat is not None and cat.kind == "custom" and not self.search_edit.text().strip():
            menu.addAction(tr("从「{label}」移除", label=cat.label if cat.kind == "custom" else tr(cat.label)), lambda: self._remove_from_current(key))
        if entry.custom:
            menu.addSeparator()
            menu.addAction(tr("重命名片段…"), lambda: self.rename_custom(key))
            menu.addAction(tr("删除片段"), lambda: self.delete_custom(key))
        menu.exec(self.grid.viewport().mapToGlobal(pos))

    def _new_library_with(self, entry_key: str) -> None:
        label, ok = QInputDialog.getText(self, tr("新建库"), tr("库名称："), text="")
        if not ok:
            return
        lib_key = self.lib.create_library(label)
        self.lib.add_to(lib_key, entry_key)
        self.lib.save()
        self._refresh_after_change()

    def _set_favorite(self, key: str, on: bool) -> None:
        if on:
            self.lib.add_to(FAVORITES, key)
        else:
            self.lib.remove_from(FAVORITES, key)
        self.lib.save()
        self._refresh_after_change()

    def _toggle_favorite(self, on: bool) -> None:
        if self._current is None or on == self.lib.is_favorite(self._current.key):
            self._sync_fav_button()
            return
        self._set_favorite(self._current.key, on)

    def _sync_fav_button(self) -> None:
        has_cur = self._current is not None
        fav = has_cur and self.lib.is_favorite(self._current.key)
        self.btn_fav.blockSignals(True)
        self.btn_fav.setChecked(fav)
        self.btn_fav.setText("★" if fav else "☆")
        self.btn_fav.setToolTip(tr("从常用移除") if fav else tr("加入常用"))
        self.btn_fav.setEnabled(has_cur)
        self.btn_fav.blockSignals(False)
        if hasattr(self, "btn_add_fav"):
            self.btn_add_fav.setText(tr("移出常用") if fav else tr("加入常用"))
            self.btn_add_fav.setEnabled(has_cur)
        if hasattr(self, "btn_add_lib"):
            self.btn_add_lib.setEnabled(has_cur)

    def rename_custom(self, key: str) -> None:
        entry = self.lib.entry(key)
        if entry is None:
            return
        name, ok = QInputDialog.getText(self, tr("重命名片段"), tr("片段名称："), text=entry.name)
        if ok and name.strip():
            self.lib.rename_custom(key, name)
            self.lib.save()
            self._icons.pop(key, None)
            self._current = None
            self._refresh_after_change()
            self._select_key(key)

    def delete_custom(self, key: str, *, confirm: bool = True) -> None:
        entry = self.lib.entry(key)
        if entry is None:
            return
        if confirm and QMessageBox.question(
            self, tr("删除片段"), tr("删除自定义片段「{name}」？该操作会将其从所有库中移除。", name=entry.name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.lib.delete_custom(key)
        self.lib.save()
        self._icons.pop(key, None)
        self._current = None
        self._refresh_after_change()

    # ── 导入 / 导出 ────────────────────────────────────────────────────
    def _refresh_import_menu(self) -> None:
        sel = self._selection()
        self.act_from_selection.setEnabled(sel is not None)

    def _selection(self):
        if self._selection_provider is None:
            return None
        try:
            struct, indices = self._selection_provider()
        except Exception:  # noqa: BLE001
            return None
        if struct is None or not indices:
            return None
        return struct, list(indices)

    def _target_library_for_new(self) -> str:
        cat = self._current_cat()
        return cat.key if cat is not None and cat.editable else FAVORITES

    def add_custom_fragment(self, name: str, struct, site=None, *, source: str = "") -> str:
        target = self._target_library_for_new()
        key = self.lib.add_custom(name, struct, site, source=source, library=target)
        self.lib.save()
        self._rebuild_nav(select_key=target)
        self._on_category_changed(self.nav.currentRow())
        self._select_key(key)
        label = self._category_name(target)
        self._set_hint(tr("已创建 {name} 并加入 {label}。", name=name, label=label), T.SUCCESS)
        return key

    def import_fragment_file(self) -> None:
        path, _sel = QFileDialog.getOpenFileName(self, tr("从文件导入片段"), settings.get("last_dir", "") or "",
                                                 fragment_library.FILE_FILTER)
        if not path:
            return
        from core.tasks import run_in_background

        self._set_hint(tr("正在为 {name} 生成三维结构…", name=Path(path).name), T.TEXT_2)
        self.btn_import.setEnabled(False)

        def _done(struct, err):
            if not self.isVisible():
                return
            self.btn_import.setEnabled(True)
            if err is not None or struct is None:
                self._set_hint(tr("导入失败：{err}", err=err), T.DANGER)
                return
            name, ok = QInputDialog.getText(self, tr("导入片段"), tr("片段名称："), text=Path(path).stem)
            if not ok:
                self._show_default_hint()
                return
            self.add_custom_fragment(name.strip() or Path(path).stem, struct, None, source=Path(path).name)

        # 二维格式需生成三维构象，放到后台线程，避免界面卡顿
        run_in_background(fragment_library.structure_from_file, (path,), on_done=_done)

    def import_from_selection(self) -> None:
        sel = self._selection()
        if sel is None:
            self._set_hint(tr("请先在画布中选中要保存为片段的原子。"), T.DANGER)
            return
        try:
            frag, site = fragment_library.structure_from_selection(*sel)
        except ValueError as exc:
            self._set_hint(str(exc), T.DANGER)
            return
        name, ok = QInputDialog.getText(self, tr("存为片段"), tr("片段名称："), text=tr("我的片段"))
        if not ok:
            return
        self.add_custom_fragment(name.strip() or tr("我的片段"), frag, site, source="选区")

    def import_library_file(self) -> None:
        path, _sel = QFileDialog.getOpenFileName(self, tr("导入片段库"), "", fragment_library.LIBRARY_FILTER)
        if not path:
            return
        try:
            n = self.lib.import_from(path)
        except ValueError as exc:
            self._set_hint(str(exc), T.DANGER)
            return
        self.lib.save()
        self._refresh_after_change()
        self._set_hint(tr("已导入 {n} 个片段条目。", n=n), T.SUCCESS)

    def export_library(self, cat_key: str | None) -> None:
        label = tr("常用") if cat_key == FAVORITES else next(
            (lbl for k, lbl in self.lib.custom_libraries() if k == cat_key), tr("片段库"))
        from display.save_guard import pick_output
        path, guard = pick_output(self, tr("导出片段库"), f"{label}.ovfrag.json",
                                                 fragment_library.LIBRARY_FILTER)
        if not path:
            return
        try:
            self.lib.export_to(path, cat_key, target=guard)
        except Exception as exc:  # noqa: BLE001
            self._set_hint(tr("导出失败：{exc}", exc=exc), T.DANGER)
            return
        self._set_hint(tr("已导出到 {name}。", name=Path(path).name), T.SUCCESS)

    # ── 预览与位点 ─────────────────────────────────────────────────────
    def _on_card_changed(self, item, _prev, *, force: bool = False) -> None:
        if item is None:
            return
        entry = self.lib.entry(str(item.data(_ROLE_KEY)))
        if entry is None:
            return
        if not force and self._current is not None and entry.key == self._current.key and self._struct is not None:
            return
        self.grid._armed = None
        self._current = entry
        self.name_lbl.setText(fragment_name(entry))
        self._sync_fav_button()
        try:
            struct = self.lib.structure(entry.key)
        except Exception as exc:  # noqa: BLE001
            self._struct = None
            self.site_view.set_fragment(None, None)
            self.meta_lbl.setText(entry.en)
            self._set_hint(tr("无法生成三维模板：{exc}", exc=exc), T.DANGER)
            self.btn_place.setEnabled(False)
            return
        self.btn_place.setEnabled(True)
        self._struct = struct
        from .wheel_tools import site_default, site_options
        site = site_default(entry, struct, site_options(struct))
        self.site_view.set_fragment(struct, site if site is not None else entry.site)
        self._refresh_meta()
        self._refresh_site_label()
        self._show_default_hint()

    def _refresh_meta(self) -> None:
        if self._current is None or self._struct is None:
            return
        ring = isinstance(fragment_attach.parse_site(self._struct, self.site_view.site()), RingSite)
        formula = attached_formula([a.symbol for a in self._struct.atoms], remove_h=not ring)
        en = self._current.en if get_language() == "zh_CN" else ""
        if self._current.custom:
            en = tr("自定义片段")
        self.meta_lbl.setText(f"{en} · {formula}" if en else formula)

    def _clear_preview(self) -> None:
        self._current = None
        self._struct = None
        self.site_view.set_fragment(None, None)
        self.name_lbl.setText("")
        self.meta_lbl.setText("")
        self.site_lbl.setText("—")
        self.btn_reset_site.setEnabled(False)
        self.btn_place.setEnabled(False)
        self._sync_fav_button()
        self._set_hint("", T.TEXT_3)

    def _refresh_site_label(self) -> None:
        site = self.site_view.site()
        if site is None or self._struct is None:
            self.site_lbl.setText("—")
            self.btn_reset_site.setEnabled(False)
            return
        self.site_lbl.setText(site_caption(self._struct, site))
        default = self._current.site if self._current is not None else 0
        norm_default = fragment_attach.site_to_json(fragment_attach.parse_site(self._struct, default))
        self.btn_reset_site.setEnabled(not _same_site(site, norm_default))

    def _set_hint(self, text: str, color: str) -> None:
        self.hint_lbl.setStyleSheet(f"color: {color}; background: transparent;")
        self.hint_lbl.setText(text)

    def _show_default_hint(self) -> None:
        base = tr("单击原子或氢更改连接位点；平面环可选 η 环中心配位；拖动旋转视图。")
        hint = self._action_hint() if callable(self._action_hint) else self._action_hint
        self._set_hint(f"{hint}\n{base}" if hint else base, T.TEXT_3)

    def _on_site_changed(self, site) -> None:
        if (self._current is not None and self._struct is not None
                and self.wheel_entry is None):
            default = fragment_attach.site_to_json(fragment_attach.parse_site(self._struct, self._current.site))
            _remember_site(self._current.key, site, default)
        self._refresh_site_label()
        self._refresh_meta()
        self._show_default_hint()

    def _on_hover_text(self, text: str) -> None:
        if text:
            self._set_hint(text, T.TEXT_2)
        else:
            self._show_default_hint()

    def _on_reject(self, text: str) -> None:
        self._set_hint(text, T.DANGER)

    def _reset_site(self) -> None:
        if self._current is not None:
            self.site_view.set_site(self._current.site)

    # ── 确认 ───────────────────────────────────────────────────────────
    def _commit_current(self) -> None:
        if self._committed or self._current is None or self._struct is None or self.grid.currentItem() is None:
            return
        site = self.site_view.site()
        if self.wheel_entry is not None:
            from .wheel_tools import site_options, verified_site
            fresh = FragmentLibrary()
            current = fresh.entry(self._current.key)
            st = fresh.structure(current.key) if current else None
            if st is None or verified_site(st, site, site_options(st)) is None:
                self._on_reject(tr("连接位点已失效，请在片段库中重新选择。"))
                return
            _remember_site(current.key, site, verified_site(st, current.site, site_options(st)))
        self._committed = True
        _push_recent(self._current.key, site)
        cat_key = self._current_cat_key()
        if not self.search_edit.text().strip() and cat_key and cat_key != RECENT:
            settings.set(_LAST_CAT_KEY, cat_key)
        ref = self._current.key if self._current.custom else self._current.smiles
        self.selected.emit(self._current.name, ref, site)
        self.close()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.grid.relayout()
        QTimer.singleShot(0, self.search_edit.setFocus)
