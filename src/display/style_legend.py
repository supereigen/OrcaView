"""An independent, noninteractive legend for document colours, also used when exporting."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics, QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from core import display_labels
from core import ui_tokens as T
from core.display_style import PALETTES, has_groups
from core.i18n import get_language, tr


def capture(owner):
    if not getattr(owner, "_atoms_visible", True):
        return None
    return record(
        getattr(owner, "display_state", None),
        temporary=getattr(owner, "_attr_colors", None) is not None,
        plan=getattr(owner, "_display_plan", None),
    )


def record(state, *, temporary=False, plan=None):
    if not state or state.suspended or not state.data.get("legend", True) or temporary:
        return None
    data = state.data
    prop = data["property"]
    geometric = bool(plan and plan.geometric)
    invisible = (
        {state.ids[i] for i in plan.hidden if i in range(len(state.ids))}
        if plan
        else set()
    )
    extras = [(T.TEXT_MUTED, tr("几何棱（非化学键）"))] if geometric else []
    if data["mode"] == "property" and prop and not state.property_hidden:
        lo, hi = prop["bounds"]
        title = display_labels.generated(
            " · ".join(x for x in (prop["title"], prop["unit"]) if x)
        )
        value = lambda x: f"{x:+.4g}" if prop["diverging"] and x else f"{x:.4g}"
        if prop["missing"]:
            title += " · " + tr("无数据 {n}", n=prop["missing"])
        if prop["clipped"]:
            title += " · " + tr("截断 {n}", n=prop["clipped"])
        return {
            "title": title,
            "stops": prop["stops"],
            "min": value(lo),
            "max": value(hi) if hi != lo else "",
            "middle": prop["diverging"] and lo < 0 < hi,
            "missing": prop["missing"],
        }
    if not has_groups(data):
        return None
    palette = PALETTES[data["palette_name"]]
    lang = get_language()
    entries = []
    isolated = set(data.get("isolated", ()))
    for g in data["groups"]:
        if not g["visible"] or g.get("tag") == "unit" and "color" not in g["style"]:
            continue
        if not set(state.members(g)) - invisible:
            continue
        if isolated and not isolated.intersection(state.members(g)):
            continue
        swatch = g["style"].get("color", palette[g.get("ordinal", 0) % len(palette)])
        entries.append((swatch, display_labels.title(g, lang)))
    if not entries and not extras:
        return None
    if len(entries) > 6:
        counts = {}
        for swatch, name in entries:
            counts.setdefault(swatch, []).append(name)
        entries = [
            (
                swatch,
                names[0]
                if len(names) == 1
                else names[0].split(" · ")[-1] + f" × {len(names)}",
            )
            for swatch, names in counts.items()
        ]
    overflow = len(entries) - 6
    if overflow > 0:
        entries = entries[:5] + [(T.TEXT_3, tr("另有 {n} 项", n=overflow + 1))]
    return {"groups": entries + extras, "geometry": geometric}


def dimensions(data):
    return (236, 14 + len(data["groups"]) * 21) if data.get("groups") else (270, 68)


def draw(painter, info):
    w, h = dimensions(info)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(255, 255, 255, 229))
    painter.setPen(QColor(T.LINE))
    painter.drawRoundedRect(0, 0, w - 1, h - 1, 8, 8)
    font = painter.font()
    font.setPixelSize(12)
    painter.setFont(font)
    metrics = QFontMetrics(font)
    if info.get("groups"):
        for n, (swatch, title) in enumerate(info["groups"]):
            y = 8 + n * 21
            painter.setBrush(QColor(swatch))
            painter.setPen(QColor(T.LINE))
            if info.get("geometry") and n == len(info["groups"]) - 1:
                painter.setPen(QColor(swatch))
                painter.drawLine(9, y + 8, 22, y + 8)
            else:
                painter.drawEllipse(10, y + 3, 11, 11)
            painter.setPen(QColor(T.TEXT))
            painter.drawText(
                QRect(30, y, w - 40, 17),
                Qt.AlignVCenter,
                metrics.elidedText(title, Qt.ElideMiddle, w - 40),
            )
    else:
        painter.setPen(QColor(T.TEXT))
        painter.drawText(
            QRect(10, 5, w - 20, 18),
            Qt.AlignCenter,
            metrics.elidedText(info["title"], Qt.ElideMiddle, w - 20),
        )
        gradient = QLinearGradient(10, 0, w - 10, 0)
        for i, swatch in enumerate(info["stops"]):
            gradient.setColorAt(i / (len(info["stops"]) - 1), QColor(swatch))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(10, 27, w - 20, 11, 3, 3)
        painter.setPen(QColor(T.TEXT_2))
        rect = QRect(10, 42, w - 20, 18)
        painter.drawText(
            rect, Qt.AlignLeft if info["max"] else Qt.AlignCenter, info["min"]
        )
        painter.drawText(rect, Qt.AlignRight, info["max"])
        if info["middle"]:
            painter.drawText(rect, Qt.AlignCenter, "0")


class Legend(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.info = None
        parent.installEventFilter(self)

    def paintEvent(self, event):
        if self.info:
            with QPainter(self) as painter:
                draw(painter, self.info)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.position()
        return False

    def position(self):
        self.move(max(5, self.parentWidget().width() - self.width() - 16), 15)


def refresh(native, state, temporary=False, *, plan=None):
    info = record(state, temporary=temporary, plan=plan)
    legend = getattr(native, "_style_key", None)
    if not info:
        if legend:
            legend.hide()
        return
    if not legend:
        native._style_key = legend = Legend(native)
    legend.info = info
    legend.setFixedSize(*dimensions(info))
    legend.position()
    legend.setToolTip(
        info.get("title") or "\n".join(v[1] for v in info.get("groups", ()))
    )
    legend.show()
    legend.raise_()
    legend.update()


def composite(pixels, info, *, left=False):
    """Draw the captured numeric legend on a copy of a rendered image."""
    if not info:
        return pixels
    import numpy as np

    pixels = np.array(pixels, dtype="uint8", order="C", copy=True)
    height, width, channels = pixels.shape
    if channels not in (3, 4):
        raise ValueError(tr("图像格式不支持图例。"))
    fmt = QImage.Format_RGBA8888 if channels == 4 else QImage.Format_RGB888
    image = QImage(pixels.data, width, height, pixels.strides[0], fmt)
    w, h = dimensions(info)
    scale = min(max(1.0, width / 1400.0), width / (w + 32.0), height / (h + 36.0))
    with QPainter(image) as p:
        p.scale(scale, scale)
        p.translate(16.0 if left else width / scale - w - 16, 16.0)
        draw(p, info)
    return pixels
