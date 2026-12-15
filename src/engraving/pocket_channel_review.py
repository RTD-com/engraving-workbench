"""Bounded orthogonal free bands, nominal cutter position proof only."""

from collections import Counter
from fractions import Fraction as F
from itertools import pairwise

from . import cam, pocket_slanted as exact
from .document import WorkbenchError
from .geometry import number

SCOPE = "offline_engraving_orthogonal_channels"
XY_LIMIT_MM = 1_000_000
MAX_RING_VERTICES = 8
MAX_BANDS = 32
_AXES = {"x": 0, "y": 1}
_FRAMES = ("drawing", "work_exact", "work_represented", "drawing_roundtrip")


def _ratio(v):
    return {"numerator": str(v.numerator), "denominator": str(v.denominator)}


def _coordinates(values):
    return [_ratio(v) for v in values]


def _settings(units, width_axis, frame_id, origin_drawing_xy_mm, cutter_diameter_mm):
    if (type(units) is not str or units != "mm" or type(width_axis) is not str or width_axis not in _AXES
            or type(frame_id) is not str or not frame_id.strip() or len(frame_id) > 128
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in frame_id)
            or type(origin_drawing_xy_mm) is not list or len(origin_drawing_xy_mm) != 2):
        raise WorkbenchError("INVALID_ARGUMENT", "须明确毫米、宽度轴 x/y、工件坐标 ID 及图纸 XY 原点。")
    try:
        origin = tuple(map(number, origin_drawing_xy_mm))
        diameter = number(cutter_diameter_mm)
        if not 0 < diameter <= XY_LIMIT_MM or any(abs(v) > XY_LIMIT_MM for v in origin):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise WorkbenchError("INVALID_ARGUMENT", "工件原点与刀径须为有限数；刀径为正，绝对值不超过一百万毫米。") from None
    return origin, diameter


def _axis_of(a, b):
    if a[0] == b[0] and a[1] != b[1]:
        return 1
    if a[1] == b[1] and a[0] != b[0]:
        return 0
    return None


def _require_orthogonal(rings):
    if (not rings or not 2 <= len(rings) <= 3 or any(len(ring) not in (4, 6, MAX_RING_VERTICES) for ring in rings)
            or sum(map(len, rings)) > 16):
        raise WorkbenchError("ENGRAVING_REGION_NOT_ELIGIBLE", "只复核已通过拓扑的有限原生正交直边外框与一或两个已选岛。")
    for ring in rings:
        axes = [_axis_of(a, b) for a, b in ring]
        if None in axes or any(a == axes[i - 1] for i, a in enumerate(axes)):
            raise WorkbenchError("ENGRAVING_REGION_NOT_ELIGIBLE", "每条原边须水平或垂直，且相邻原边必须为真实正交转角。")


def _points(axes, across, along):
    return (across, along) if axes == 0 else (along, across)


def _bounds(axis, lo, hi, lower, upper):
    return (*_points(axis, lo, lower), *_points(axis, hi, upper))


def _inside(p, rings):
    return exact._inside(p, rings[0]) and not any(exact._inside(p, ring) for ring in rings[1:])


def _maps(rings, origin):
    # Each coordinate transforms independently without rotation. Strict order
    # of every distinct original coordinate is a sufficient topology witness:
    # crossings, finite intervals, all strip walls and inside/outside retain
    # the same order, even when represented distances change.
    coordinates = [sorted({p[axis] for ring in rings for p, _ in ring}) for axis in (0, 1)]
    originals = [{a: a for a in col} for col in coordinates]
    shifted = [{a: a - shift for a in col} for col, shift in zip(coordinates, origin, strict=True)]
    if any(abs(v) > XY_LIMIT_MM for col in shifted for v in col.values()):
        raise WorkbenchError("TOO_COMPLEX", "平移后的工件边界超出一百万毫米，未核任何条带。")
    represented = [{a: F(float(b)) for a, b in col.items()} for col in shifted]
    returned = [{a: F(float(b + shift)) for a, b in col.items()}
                for col, shift in zip(represented, origin, strict=True)]
    maps = (originals, shifted, represented, returned)
    preserves_order = all(a < b for mapping in maps for col in mapping for a, b in pairwise(col.values()))
    return dict(zip(_FRAMES, maps, strict=True)), preserves_order


def _mapped_point(p, mapping):
    return tuple(col[v] for col, v in zip(mapping, p, strict=True))


def _mapped_rings(rings, mapping):
    return tuple(tuple((_mapped_point(a, mapping), _mapped_point(b, mapping)) for a, b in ring) for ring in rings)


def _free_bands(rings, axis):
    along = 1 - axis
    events = sorted({a[along] for ring in rings for a, _ in ring})
    walls = [(a[axis], poly, edge, sorted((a[along], b[along])))
             for poly, ring in enumerate(rings) for edge, (a, b) in enumerate(ring) if a[axis] == b[axis]]
    for low, high in pairwise(events):
        # A strip is open between consecutive original endpoint coordinates.
        # Each active finite wall spans the whole strip; no other boundary can
        # cross its interior. So region membership is constant across each
        # adjacent wall pair's entire open rectangular cell, not a sample guess.
        active = sorted(wall for wall in walls if wall[3][0] <= low < high <= wall[3][1])
        for left, right in pairwise(active):
            lo, hi = left[0], right[0]
            p = _points(axis, (lo + hi) / 2, (low + high) / 2)
            if lo < hi and _inside(p, rings):
                yield lo, hi, low, high, (left[1:3], right[1:3])


def _inside_bounds(p, box):
    return box[0] < p[0] < box[2] and box[1] < p[1] < box[3]


def _point_witness(point, origin, frames, bounds, radius_sq):
    work_exact = exact._delta(point, origin)
    work = tuple(F(float(v)) for v in work_exact)
    drawing_exact = tuple(a + b for a, b in zip(work, origin, strict=True))
    returned = tuple(F(float(v)) for v in drawing_exact)
    locations = (
        (drawing_exact, frames["drawing"], bounds["drawing"]),
        (work, frames["work_exact"], bounds["work_exact"]),
        (work, frames["work_represented"], bounds["work_represented"]),
        (returned, frames["drawing"], bounds["drawing"]),
        (returned, frames["drawing_roundtrip"], bounds["drawing_roundtrip"]),
    )
    clearance_sq = None
    for position, frame_rings, box in locations:
        if not _inside_bounds(position, box) or not _inside(position, frame_rings):
            return None
        closest = min(exact._point_segment_sq(position, a, b) for ring in frame_rings for a, b in ring)
        if closest <= radius_sq:
            return None
        clearance_sq = closest if clearance_sq is None else min(clearance_sq, closest)
    return {"work_xy_mm": _coordinates(work), "drawing_roundtrip_xy_mm": _coordinates(returned),
            "smallest_checked_clearance_squared_mm2": _ratio(clearance_sq)}


def inspect(region, rings, *, units, width_axis, frame_id, origin_drawing_xy_mm, cutter_diameter_mm):
    origin_mm, diameter_mm = _settings(units, width_axis, frame_id, origin_drawing_xy_mm, cutter_diameter_mm)
    _require_orthogonal(rings)
    ax = _AXES[width_axis]
    along = 1 - ax
    origin, diameter = tuple(map(F, origin_mm)), F(diameter_mm)
    maps, representable = _maps(rings, origin)
    frame_rings = {key: _mapped_rings(rings, value) for key, value in maps.items()} if representable else {}
    ids = [region["perimeter"]["entity_id"], *(island["entity_id"] for island in region["islands"])]
    rows = []
    for lo, hi, low, high, walls in _free_bands(rings, ax):
        if len(rows) == MAX_BANDS:
            raise WorkbenchError("TOO_COMPLEX", "原正交通道超出只读条带上限，不返回部分。")
        bands = {key: _bounds(ax, cols[ax][lo], cols[ax][hi], cols[along][low], cols[along][high])
                 for key, cols in maps.items()}
        widths = {key: box[ax + 2] - box[ax] for key, box in bands.items()}
        witness = None
        if not representable:
            status, reason = "unknown", "frame_coordinate_order_lost"
        elif all(w <= diameter for w in widths.values()):
            # At every position in the open band, the nearer perpendicular
            # projection lies on one real finite wall at distance <= width/2.
            # A strict > cutter-radius center cannot exist here; this says
            # nothing about adjacent bands or getting to their other side.
            status, reason = "locally_closed", "positive_width_at_most_declared_diameter"
        elif all(w > diameter for w in widths.values()):
            point = _points(ax, (lo + hi) / 2, (low + high) / 2)
            witness = _point_witness(point, origin, frame_rings, bands, (diameter / 2) ** 2)
            status, reason = (("candidate", "single_center_strictly_clear") if witness else
                              ("unknown", "midpoint_clearance_not_proven"))
        else:
            status, reason = "unknown", "represented_width_crosses_diameter_threshold"
        rows.append({
            "index": len(rows), "status": status, "reason": reason,
            "walls": [{"entity_id": ids[poly], "edge_index": edge} for poly, edge in walls],
            "open_bounds_xy_mm": {key: _coordinates(box) for key, box in bands.items()},
            "width_mm": {key: _ratio(width) for key, width in widths.items()},
            "width_vs_diameter": {key: "less" if w < diameter else "greater" if w > diameter else "equal"
                                  for key, w in widths.items()},
            "nominal_center_witness": witness,
        })
    report = {
        "scope": SCOPE, "schema_version": 1, "units": "mm", "document_id": region["document_id"],
        "revision": region["revision"], "draft_hash": region["draft_hash"], "region_hash": region["region_hash"],
        "pocket_id": ids[0], "island_ids": ids[1:], "width_axis": width_axis, "frame_id": frame_id,
        "origin_drawing_xy_mm": list(origin_mm), "cutter_diameter_mm": diameter_mm,
        "frame_preserves_coordinate_order": representable, "band_count": len(rows),
        "counts": dict(Counter(row["status"] for row in rows)), "bands": rows,
        "global_accessibility_verified": False, "material_removal_verified": False,
        "toolpath_generated": False, "writes_files": False, "machine_ready": False,
    }
    return report | {"channel_hash": cam.canonical_digest(report)}
