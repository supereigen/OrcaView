"""Place wavenumber labels in plot coordinates for screen and vector output."""
from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from dataclasses import dataclass
from math import ceil, floor

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen
from core import ui_tokens as T


@dataclass(frozen=True)
class Mark:
    index: int
    text: str
    rect: QRectF
    tip: QPointF
    end: QPointF
    vertical: bool


STRONG_FRACTION = 0.10


def label_mask(peaks,assigned):
    """Labels identify peaks. A position label never asserts a chemical assignment."""
    threshold = max((v for _,v in peaks if np.isfinite(v)),default=0.) * STRONG_FRACTION
    return tuple(v>0 and np.isfinite(v) and
                 (v>=threshold or (i<len(assigned) and assigned[i]))
                 for i,(_,v) in enumerate(peaks))


def layout(plot, area, xs, ys, font, ref):
    """Keep labels on the outward side of the simulated absorption band.

    The label is the scaled harmonic wavenumber of the mode, not a new
    measurement at the maximum of a potentially unresolved envelope.
    """
    if not len(xs) or plot.assignment_mask is None:
        return []
    show=label_mask(plot.peaks,plot.assignment_mask)
    strong=max((y for _,y in plot.peaks),default=0.)*STRONG_FRACTION
    down = plot.y_mode == "transmittance"
    sign = 1 if down else -1
    margin = 4
    inner = area.adjusted(margin, margin, -margin, -margin)
    base = plot._y_to_px(100. if down else 0.)
    # Track the curve and stick extent at each pixel, so labels don't sit
    # on the spectrum. Include the unsampled tip of very narrow sticks.
    width = int(ceil(area.width())) + 1
    extent = np.full(width, sign * base, dtype=float)
    columns = np.linspace(0., width-1., len(xs))
    if plot.invert_x:
        columns = columns[::-1]
    trace = area.bottom() - (ys-plot._ymin)*area.height()/(plot._ymax-plot._ymin)
    np.maximum.at(extent, np.rint(columns).astype(int), sign*trace)
    candidates = []
    for i, (x, intensity) in enumerate(plot.peaks):
        if intensity <= 0 or not plot._xmin <= x <= plot._xmax:
            continue
        px = plot._x_to_px(x)
        py = plot._y_to_px(plot._peak_display_y(intensity, ref))
        column = int(round(px-area.left()))
        extent[column] = max(extent[column], sign*py)
        if not show[i]:
            continue
        py = sign * max(sign*py, sign * float(np.interp(x,xs,trace)))
        if area.contains(QPointF(px,py)):
            candidates.append((i, px, py, intensity, f"{x:.1f}"))
    placed = []
    # Stronger peaks take priority. Zooming re-evaluates the layout and
    # exposes close doublets that do not fit in the full-spectrum view.
    candidates.sort(key=lambda row: -row[3])
    resolved = []
    anchors = []
    # On a dense trace label the strongest members of a crowded band,
    # not dozens of nearly coincident sticks along its sloping sides.
    spacing = 2.5
    if len(candidates) > area.width() / 3:
        spacing = max(font.height()*.6, min(font.height(), .4*plot.fwhm*area.width()/(plot._xmax-plot._xmin)))
    for item in candidates:
        x = item[1]
        gap=.01 if item[3]>=strong else spacing
        if bisect_left(anchors, x-gap) != bisect_right(anchors, x+gap):
            continue
        insort(anchors, x)
        resolved.append(item)

    reserved = []
    for i, x, y, intensity, text in resolved:
        h = font.height() + 2.
        w = font.horizontalAdvance(text) + 6.
        if len(placed) >= max(1, area.width() // h):
            break
        # Spread the leaders of a close multiplet in the same order as the
        # sticks. Keep isolated labels horizontal.
        lo = bisect_left(anchors, x-w)
        hi = bisect_right(anchors, x+w)
        crowded = hi-lo > 1
        rank = bisect_left(anchors, x) - (hi+lo-1)*.5
        spread = max(-1.75, min(1.75, rank)) * (h+3) if crowded else 0.
        choice = None
        for vertical in (crowded, not crowded):
            ww, hh = (h,w) if vertical else (w,h)
            if ww > inner.width():
                continue
            offsets = (0., -ww*.40, ww*.40, -ww*.82, ww*.82)
            if crowded:
                offsets = (spread, *offsets, -ww*1.15, ww*1.15, -ww*1.9, ww*1.9)
            for delta in offsets:
                left = min(max(x+delta-ww*.5, inner.left()), inner.right()-ww)
                a = max(0, floor(left-area.left()-1))
                b = min(width, ceil(left+ww-area.left()+2))
                edge = max(sign*y, float(extent[a:b].max())) + 8.
                if edge-sign*y > max(42., .18*area.height()):
                    continue
                for level in range(3):
                    end = (edge + level*(hh+4.))*sign
                    rect = QRectF(left,end if down else end-hh,ww,hh)
                    if not inner.contains(rect):
                        break
                    line = QRectF(QPointF(x,y), QPointF(rect.center().x(),end)).normalized()
                    cost = abs(end-y) + abs(rect.center().x()-x-spread)
                    if vertical != crowded:
                        cost += 21.
                    if choice and choice[0] <= cost:
                        break
                    guard = rect.adjusted(-2,-2,2,2)
                    stroke = line.adjusted(-1,-1,1,1)
                    if any(label.intersects(guard) or label.intersects(stroke)
                           or tail.intersects(rect) for label,tail in reserved):
                        continue
                    if delta:
                        # Reject leaders through a deeper adjacent band. A
                        # handful of scalar samples avoids tiny NumPy arrays
                        # for each candidate placement on a crowded chart.
                        step = (rect.center().x()-x)/8.
                        dy = (end-y)/8.
                        if any(extent[round(x-area.left()+k*step)] > sign*(y+dy*k)+2.
                               for k in range(1,8)):
                            continue
                    if not choice or cost < choice[0]:
                        choice = cost, Mark(i,text,rect,QPointF(x,y),QPointF(rect.center().x(),end),vertical)
                    break
            if choice and choice[0] <= 10.:
                break
        if not choice and intensity>=strong:
            # Deep minima and strong doublets can leave no room beyond the tip.
            # Put a leader to the side in a clear, in-bounds lane.
            for side in (-1,1):
                for distance in range(1,8):
                    for vertical in (False,True):
                        ww,hh=(h,w) if vertical else (w,h)
                        left=x+side*(distance*h+ww*.5)-ww*.5
                        if left<inner.left() or left+ww>inner.right():
                            continue
                        a=max(0,floor(left-area.left()-2))
                        b=min(width,ceil(left+ww-area.left()+2))
                        boundary=float(extent[a:b].max())+4.
                        far=sign*(inner.bottom() if down else inner.top())
                        if far-boundary<hh:
                            continue
                        edge=min(far-hh,max(boundary,sign*y-hh*.5))
                        end=sign*edge
                        rect=QRectF(left,end if down else end-hh,ww,hh)
                        tip=QPointF(x,y)
                        dest=QPointF(rect.left() if side>0 else rect.right(),rect.center().y())
                        line=QRectF(tip,dest).normalized().adjusted(-1,-1,1,1)
                        if any(label.intersects(rect.adjusted(-2,-2,2,2)) or label.intersects(line)
                               or tail.intersects(rect) for label,tail in reserved):
                            continue
                        cost=abs(dest.x()-x)+abs(dest.y()-y)
                        if not choice or cost<choice[0]:
                            choice=cost,Mark(i,text,rect,tip,dest,vertical)
        if choice:
            mark = choice[1]
            placed.append(mark)
            reserved.append((mark.rect, QRectF(mark.tip,mark.end).normalized().adjusted(-1,-1,1,1)))
    return placed


def draw(plot, painter, bounds, xs, ys, ref):
    painter.save()
    label_font = painter.font()
    label_font.setPixelSize(max(10, round(plot.font_size*1.32)))
    painter.setFont(label_font)
    labels = layout(plot, bounds, xs, ys, painter.fontMetrics(), ref)
    for mark in labels:
        painter.setPen(QPen(QColor(T.TEXT_MUTED), .85))
        p0, p1 = mark.tip, mark.end
        stem = 1. if p1.y() > p0.y() else -1.
        painter.drawLine(QPointF(p0.x(),p0.y()+stem*2), p1)
        painter.save()
        painter.setPen(QColor(T.TEXT))
        painter.translate(mark.rect.center())
        if mark.vertical:
            painter.rotate(-90)
        w,h = mark.rect.width(), mark.rect.height()
        if mark.vertical:
            w,h = h,w
        painter.drawText(QRectF(-.5*w,-.5*h,w,h), Qt.AlignCenter,mark.text)
        painter.restore()
    painter.restore()
    return labels
