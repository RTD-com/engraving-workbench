"""Prove planar walls for two round holes in an exact quarter-arc board."""

from dataclasses import dataclass
from fractions import Fraction
from math import isfinite

from . import cam
from .capsule_clearance import ExactXY, _root_bounds
from .capsule_job_preview import _squared_distance_to_segment
from .capsule_mounting_plate import _lower_bound_mm
from .document import WorkbenchError
from .geometry import Circle, Line, Polyline, number, point

_LIMIT = 1_000_000
_MIN_FEATURE = Fraction("0.000001")
# Fixed binary64 representation of tan(22.5 degrees) used for a quarter bulge.
_QUARTER = 0.41421356237309503
_PROFILE_KEYS = {"tool_diameter_mm", "depth_mm", "max_stepdown_mm"}


@dataclass(frozen=True, slots=True)
class _RoundedCore:
    left: Fraction
    bottom: Fraction
    right: Fraction
    top: Fraction
    radius: Fraction


def profile_parameters(*, profile: dict, work_origin_mm, stock_bounds_mm, safety_z_mm) -> dict:
    if type(profile) is not dict or profile.keys() != _PROFILE_KEYS:
        raise WorkbenchError("INVALID_ARGUMENT", "轮廓工艺只接受刀径、终深和最大分层深度。")
    return cam.parameters(dict(profile, mode="closed_profile", compensation="auto",
                               work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm,
                               safety_z_mm=safety_z_mm))


def _outline_data(outline: Polyline) -> tuple[tuple[ExactXY, ...], tuple[float, ...]]:
    if not isinstance(outline, Polyline) or not outline.closed or len(outline.vertices) != 8:
        raise WorkbenchError("ROUNDED_BOARD_OUTLINE_REQUIRED", "外轮廓须为八段闭合的轴对齐真圆角矩形。")
    try:
        xy = tuple(tuple(map(Fraction, point(v.xy))) for v in outline.vertices)
        bulges = tuple(number(v.bulge) for v in outline.vertices)
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError("ROUNDED_BOARD_OUTLINE_REQUIRED", "外轮廓须用有限坐标和圆弧。") from error
    if max(abs(v) for row in xy for v in row) > _LIMIT:
        raise WorkbenchError("ROUNDED_BOARD_OUTLINE_REQUIRED", "图纸坐标必须在 ±1,000,000 mm 范围内。")
    return xy, bulges


def _core(xy: tuple[ExactXY, ...], bulges: tuple[float, ...], *, code: str) -> _RoundedCore:
    xs, ys = zip(*xy, strict=True)
    left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
    r = min(x - left for x, y in xy if y == bottom)
    if min(r, right-left-2*r, top-bottom-2*r) <= _MIN_FEATURE:
        raise WorkbenchError(code, "四个圆角和四段直边必须可区分。")

    # A matching set of directed edges permits cyclic starts and a fully
    # reversed loop, but never an isolated reversed arc, bevel or fitted arc.
    expected = ((left+r,bottom), (right-r,bottom), (right,bottom+r), (right,top-r),
                (right-r,top), (left+r,top), (left,top-r), (left,bottom+r))
    forward = {(a, b, _QUARTER if i % 2 else 0.0)
               for i, (a,b) in enumerate(zip(expected, expected[1:]+expected[:1], strict=True))}
    reverse = {(b,a,-v) for a,b,v in forward}
    actual = set(zip(xy, xy[1:]+xy[:1], bulges, strict=True))
    if actual != forward and actual != reverse:
        raise WorkbenchError(code, "须由四条轴向直边和四条相切、等半径的真 90° 圆弧组成，不能拟合。")
    return _RoundedCore(left+r, bottom+r, right-r, top-r, r)


def _hole_data(hole: Circle, index: int) -> tuple[ExactXY, Fraction]:
    if not isinstance(hole, Circle):
        raise WorkbenchError("ROUNDED_BOARD_CIRCLE_REQUIRED", f"第 {index} 孔须为完整圆。")
    try:
        center = tuple(map(Fraction, point(hole.center)))
        r = Fraction(number(hole.radius))
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError("ROUNDED_BOARD_CIRCLE_REQUIRED", f"第 {index} 孔的坐标或半径无效。") from error
    if r <= _MIN_FEATURE or max(map(abs, center))+r > _LIMIT:
        raise WorkbenchError("ROUNDED_BOARD_CIRCLE_REQUIRED", f"第 {index} 孔半径太小或图纸坐标超出范围。")
    return center, r


def _edge_wall(core: _RoundedCore, center: ExactXY, r: Fraction, needed: Fraction) -> tuple[bool, Fraction, str]:
    # This profile is exactly a finite rectangle offset by a disk. Outside
    # the inner box the closest point is on a finite side or corner; inside
    # it, the signed distance is the distance to the nearest side plus R.
    x, y = center
    offsets = (x-core.left, y-core.bottom, core.right-x, core.top-y)
    x_tag = "left" if offsets[0] < 0 else "right" if offsets[2] < 0 else ""
    y_tag = "bottom" if offsets[1] < 0 else "top" if offsets[3] < 0 else ""
    dx = max(0, -offsets[0], -offsets[2])
    dy = max(0, -offsets[1], -offsets[3])
    if dx or dy:
        square = dx*dx + dy*dy
        _, upper = _root_bounds(square)
        available = core.radius - r - needed
        region = f"{y_tag}_{x_tag}_corner" if dx and dy else f"{x_tag or y_tag}_side"
        return available >= 0 and square <= available*available, core.radius-r-upper, region
    side = min(range(4), key=offsets.__getitem__)
    margin = min(offsets)+core.radius-r
    return margin >= needed, margin, ("left_side","bottom_side","right_side","top_side")[side]


def _prove(core: _RoundedCore, pair: tuple, needed: Fraction, coordinate: str) -> dict:
    rows = []
    for i,(center,r) in enumerate(pair, 1):
        ok, margin, region = _edge_wall(core, center, r, needed)
        lower = _lower_bound_mm(margin)
        if not ok:
            raise WorkbenchError("ROUNDED_BOARD_WALL_INSUFFICIENT",
                                 f"{coordinate}第 {i} 孔到外壁的净距不足（{region}，下界 {lower} mm）。")
        rows.append({"nearest_region":region,"wall_lower_bound_mm":lower})
    (a,ra),(b,rb) = pair
    square = sum((x-y)**2 for x,y in zip(a,b,strict=True))
    if square < (ra+rb+needed)**2:
        raise WorkbenchError("ROUNDED_BOARD_WALL_INSUFFICIENT", f"{coordinate}两孔之间的净壁不足。")
    lower,_ = _root_bounds(square)
    return {"holes":rows,"between_holes_wall_lower_bound_mm":_lower_bound_mm(lower-ra-rb)}


def _to_work(p: ExactXY, origin: list[float]) -> ExactXY:
    coordinates = []
    for v, off in zip(p,origin,strict=True):
        at = float(v)-off
        if (not isfinite(at) or abs(at) > _LIMIT
                or Fraction(at)+Fraction(off) != v):
            # Reject any geometry loss in this deliberately narrow subset;
            # a rounded equality may not stand in for the exact requested wall.
            raise WorkbenchError("DEGENERATE_GEOMETRY", "工件坐标不能无损保留圆角板接点和圆心。")
        coordinates.append(Fraction(at))
    return tuple(coordinates)


def clearance(outline: Polyline, holes: tuple[Circle, Circle], *, minimum_wall_mm: float, spec: dict) -> dict:
    try:
        needed = Fraction(number(minimum_wall_mm))
        if not 0 < needed <= _LIMIT:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_ARGUMENT", "最小净壁厚须为有效正值。") from error
    xy, bulges = _outline_data(outline)
    core = _core(xy,bulges,code="ROUNDED_BOARD_OUTLINE_REQUIRED")
    pair = tuple(_hole_data(hole,i) for i,hole in enumerate(holes,1))
    drawing_wall = _prove(core,pair,needed,"图纸坐标：")

    origin = spec["work_origin_mm"]
    adjusted = _core(tuple(_to_work(p,origin) for p in xy),bulges,code="DEGENERATE_GEOMETRY")
    adjusted_pair = tuple((_to_work(center,origin),r) for center,r in pair)
    work_wall = _prove(adjusted,adjusted_pair,needed,"工件坐标：")
    # Reuse the existing CAM offset later. Here check the ideal outer
    # centerline box relative to stock exactly, before rounding display bounds.
    left,bottom,right,top = map(Fraction,spec["stock_bounds_mm"])
    pad = adjusted.radius + Fraction(spec["tool_diameter_mm"])/2
    if not (left <= adjusted.left-pad and bottom <= adjusted.bottom-pad
            and adjusted.right+pad <= right and adjusted.top+pad <= top):
        raise WorkbenchError("OUT_OF_BOUNDS", "真圆角外形补偿后的刀心范围超出毛坯检查框。")
    return {"minimum_wall_mm":float(needed),"corner_radius_mm":float(core.radius),
            "drawing_coordinates":drawing_wall,"work_coordinates":work_wall}


def _prove_mark(core: _RoundedCore, pair: tuple, ends: tuple[ExactXY, ExactXY],
                radius: Fraction, needed: Fraction, coordinate: str) -> dict:
    # Eroding a convex board by the disk (cutter radius + clearance) is
    # convex. Both endpoints in that set prove the entire finite mark fits.
    walls = []
    for i, p in enumerate(ends, 1):
        ok, margin, region = _edge_wall(core, p, radius, needed)
        lower = _lower_bound_mm(margin)
        if not ok:
            raise WorkbenchError("ROUNDED_BOARD_MARK_CLEARANCE_INSUFFICIENT",
                                 f"{coordinate}刻线第 {i} 端到外壁的净距不足（{region}，下界 {lower} mm）。")
        walls.append({"nearest_region": region, "clearance_lower_bound_mm": lower})

    gaps = []
    for i, (center, hole_radius) in enumerate(pair, 1):
        square = _squared_distance_to_segment(center, *ends)
        threshold = radius + hole_radius + needed
        low, _ = _root_bounds(square)
        lower = _lower_bound_mm(low - radius - hole_radius)
        if square < threshold**2:
            raise WorkbenchError("ROUNDED_BOARD_MARK_CLEARANCE_INSUFFICIENT",
                                 f"{coordinate}刻线到第 {i} 孔的净距不足（下界 {lower} mm）。")
        gaps.append({"clearance_lower_bound_mm": lower})
    return {"outer_clearance_lower_bound_mm": min(row["clearance_lower_bound_mm"] for row in walls),
            "endpoint_walls": walls, "holes": gaps}


def mark_clearance(outline: Polyline, holes: tuple[Circle, Circle], trace: Line, *,
                   minimum_mark_clearance_mm: float, spec: dict) -> dict:
    """Check a single straight mark against the same true board in both frames."""
    try:
        needed = Fraction(number(minimum_mark_clearance_mm))
        if not 0 < needed <= _LIMIT:
            raise ValueError
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError("INVALID_ARGUMENT", "最小刻线净距须为有效正值。") from error
    code = "ROUNDED_BOARD_MARK_LINE_REQUIRED"
    if not isinstance(trace, Line):
        raise WorkbenchError(code, "刻线须为单独的直线图元。")
    try:
        ends = tuple(tuple(map(Fraction, point(p))) for p in (trace.start, trace.end))
    except (ValueError, TypeError, OverflowError) as error:
        raise WorkbenchError(code, "刻线端点须为有效的二维坐标。") from error
    if (max(abs(v) for row in ends for v in row) > _LIMIT
            or sum((a-b)**2 for a,b in zip(*ends, strict=True)) <= _MIN_FEATURE**2):
        raise WorkbenchError(code, "刻线太短或图纸坐标超出范围。")
    xy, bulges = _outline_data(outline)
    core = _core(xy, bulges, code="ROUNDED_BOARD_OUTLINE_REQUIRED")
    pair = tuple(_hole_data(hole, i) for i, hole in enumerate(holes, 1))
    radius = Fraction(spec["tool_diameter_mm"]) / 2
    drawing = _prove_mark(core, pair, ends, radius, needed, "图纸坐标：")
    origin = spec["work_origin_mm"]
    adjusted = _core(tuple(_to_work(p, origin) for p in xy), bulges, code="DEGENERATE_GEOMETRY")
    adjusted_pair = tuple((_to_work(center, origin), r) for center, r in pair)
    try:
        adjusted_ends = tuple(_to_work(p, origin) for p in ends)
    except WorkbenchError as error:
        raise WorkbenchError(error.code, "工件坐标不能无损保留刻线的两个端点。") from error
    work = _prove_mark(adjusted, adjusted_pair, adjusted_ends, radius, needed, "工件坐标：")
    return {"minimum_mark_clearance_mm": float(needed), "drawing_coordinates": drawing,
            "work_coordinates": work}
