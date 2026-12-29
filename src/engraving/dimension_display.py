"""A-214: screen overlays from live dimensions; never scene entities, pick targets or CAM input."""
from dataclasses import dataclass
from math import hypot, isfinite

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPen

from .dimension_records import project


@dataclass(frozen=True, slots=True)
class Overlay:
    id: str
    kind: str
    state: str
    text: str
    placement: tuple
    points: tuple


def overlays(drawing, by_id, visible_ids):
    rows = []
    for dim in drawing.dimensions:
        # Hide the complete annotation if a surviving reference is on an invisible layer.
        # A deleted reference, unlike a hidden one, warrants a broken-link marker.
        if any(key in by_id and key not in visible_ids for key in dim.ids):
            continue
        row = project(dim, by_id)
        state = row["state"]
        if state == "current":
            text = row["text"]
            points = tuple(tuple(p) for p in row["measurement"]["points_mm"])
        else:
            text = "标注失去关联：" + str(row.get("reason") or state)
            points = ()
        rows.append(Overlay(dim.id, dim.kind, state, text, dim.placement_mm, points))
    return tuple(rows)


def guide_segments(row):
    """Return display lines only; no snapped, fitted, or rounded points re-enter the drawing."""
    p, at = row.points, row.placement
    if row.state != "current" or not p:
        return ()
    if len(p) >= 2 and row.kind in ("distance", "horizontal", "vertical"):
        a, b = p[:2]
        if row.kind == "horizontal":
            c, d = (a[0], at[1]), (b[0], at[1])
        elif row.kind == "vertical":
            c, d = (at[0], a[1]), (at[0], b[1])
        else:
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = hypot(dx, dy)
            if not length or not isfinite(length):
                return ((a, at),)
            nx, ny = -dy / length, dx / length
            off = (at[0] - a[0]) * nx + (at[1] - a[1]) * ny
            c = (a[0] + nx*off, a[1] + ny*off)
            d = (b[0] + nx*off, b[1] + ny*off)
            if not all(isfinite(v) for v in (*c, *d)):
                return ()
        return ((a, c), (c, d), (d, b))
    if row.kind == "three_point_angle" and len(p) == 3:
        return ((p[0], p[1]), (p[1], p[2]), (p[1], at))
    if row.kind in ("radius", "diameter") and len(p) == 2:
        return ((p[0], p[1]), (p[1], at))
    if row.kind == "arc_sweep" and len(p) == 3:
        return ((p[0], p[1]), (p[0], p[2]), (p[1], at))
    if row.kind == "line_angle" and len(p) == 4:
        return ((p[0], p[1]), (p[2], p[3]), (p[1], at))
    # An annotation leader, not a fitted arc or angular guide inferred from pixels.
    return ((p[0], at),)


def paint(painter, rows):
    if not rows:
        return
    painter.save()
    try:
        transform = painter.worldTransform()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(QColor("#316a72"), 1.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        for row in rows:
            for (ax, ay), (bx, by) in guide_segments(row):
                painter.drawLine(QPointF(ax, -ay), QPointF(bx, -by))
        painter.resetTransform()
        for row in rows:
            x, y = row.placement
            p = transform.map(QPointF(x, -y))
            painter.setPen(QColor("#285e64" if row.state == "current" else "#a44628"))
            painter.drawText(p + QPointF(3, -3), row.text)
    finally:
        painter.restore()
