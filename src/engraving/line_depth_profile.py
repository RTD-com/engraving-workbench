"""Read-only piecewise-linear depth geometry for one directed 2D line."""

from bisect import bisect_right
from math import dist

from .document import WorkbenchError
from .geometry import Line, Point


MAX_DEPTH_ANCHORS = 32
MAX_DEPTH_SAMPLES = 64
MAX_GEOMETRY_MM = 1_000_000.0
MIN_SPACING_MM = 1e-6
MIN_FRACTION_SPACING = 1e-9


def _number(value: object, lower: float, upper: float, field: str) -> float:
    if type(value) not in (float, int) or not lower <= value <= upper:
        raise WorkbenchError("INVALID_ARGUMENT", f"{field} 需要 {lower:g} 至 {upper:g} 的有限数字。")
    return float(value) if value else 0.0


def _xy(values: object, field: str) -> Point:
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        raise WorkbenchError("INVALID_ARGUMENT", f"{field} 需要 X、Y 两个毫米坐标。")
    return (_number(values[0], -MAX_GEOMETRY_MM, MAX_GEOMETRY_MM, field),
            _number(values[1], -MAX_GEOMETRY_MM, MAX_GEOMETRY_MM, field))


def _check_spacing(fractions: list[float], length: float, field: str) -> None:
    # Coordinates are bounded so that the minimum supported separation remains
    # much larger than the ULP of either drawing or work coordinates.
    minimum = max(MIN_FRACTION_SPACING, MIN_SPACING_MM / length)
    if any(b - a < minimum for a, b in zip(fractions, fractions[1:])):
        raise WorkbenchError("INVALID_DEPTH_PROFILE", f"{field}比例须严格递增、不得重复或过近。")


def _profile_inputs(anchors, sample_fractions, length: float) -> tuple[list[float], list[float], list[float]]:
    if type(anchors) is not list or not 2 <= len(anchors) <= MAX_DEPTH_ANCHORS:
        raise WorkbenchError("INVALID_DEPTH_PROFILE", f"请提供 2 至 {MAX_DEPTH_ANCHORS} 个深度锚点。")
    fractions, depths = [], []
    for index, row in enumerate(anchors):
        if type(row) is not dict or row.keys() != {"fraction", "depth_mm"}:
            raise WorkbenchError("INVALID_DEPTH_PROFILE", f"锚点 {index} 只接受 fraction 与 depth_mm。")
        fractions.append(_number(row["fraction"], 0, 1, f"锚点 {index} 比例"))
        depths.append(_number(row["depth_mm"], 0, MAX_GEOMETRY_MM, f"锚点 {index} 深度"))
    if fractions[0] != 0 or fractions[-1] != 1:
        raise WorkbenchError("INVALID_DEPTH_PROFILE", "锚点必须从比例 0 起，至比例 1 止，不作外推。")
    _check_spacing(fractions, length, "锚点")
    if sample_fractions is None:
        sample_fractions = []
    if type(sample_fractions) is not list or len(sample_fractions) > MAX_DEPTH_SAMPLES:
        raise WorkbenchError("INVALID_DEPTH_PROFILE", f"抽查比例须为列表，最多 {MAX_DEPTH_SAMPLES} 个。")
    samples = [_number(t, 0, 1, f"抽查 {i} 比例") for i, t in enumerate(sample_fractions)]
    _check_spacing(samples, length, "抽查")

    return fractions, depths, samples


def _depth_at(t: float, fractions: list[float], depths: list[float]) -> float:
    i = bisect_right(fractions, t) - 1
    if fractions[i] == t:
        return depths[i]
    if depths[i] == depths[i + 1]:
        return depths[i]
    # Measure the smaller weight directly. Subtracting a rounded progress
    # from one can turn a positive taper into zero or flip a width decision.
    left, right = fractions[i], fractions[i + 1]
    if right - t < t - left:
        remaining = (right - t) / (right - left)
        return remaining * depths[i] + (1 - remaining) * depths[i + 1]
    progress = (t - left) / (right - left)
    return (1 - progress) * depths[i] + progress * depths[i + 1]


def inspect_line(line: Line, *, work_origin_mm: Point, anchors: list[dict],
                 sample_fractions: list[float] | None = None) -> dict:
    if not isinstance(line, Line):
        raise WorkbenchError("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", "变深剖面只支持单条二维直线。")
    start, end = _xy(line.start, "直线起点"), _xy(line.end, "直线末点")
    origin = _xy(work_origin_mm, "工件原点")
    length = dist(start, end)
    if length < MIN_SPACING_MM:
        raise WorkbenchError("DEGENERATE_DEPTH_PROFILE_LINE", "直线长度不足以区分变深剖面的端点。")
    fractions, depths, samples = _profile_inputs(anchors, sample_fractions, length)

    a = (start[0] - origin[0], start[1] - origin[1])
    b = (end[0] - origin[0], end[1] - origin[1])
    dx, dy = end[0] - start[0], end[1] - start[1]

    def at(t: float, depth: float) -> dict:
        xy = a if t == 0 else b if t == 1 else (a[0] + dx * t, a[1] + dy * t)
        return {"fraction": t, "distance_mm": length * t, "work_xy_mm": list(xy), "depth_mm": depth}

    points = [at(fraction, depth) for fraction, depth in zip(fractions, depths, strict=True)]
    return {
        "scope": "offline_line_engraving_depth_geometry_only",
        "units": "mm",
        "profile_interpolation": "piecewise_linear",
        "depth_reference": "nonnegative_below_surface",
        "direction": "source_start_to_end",
        "source_endpoints_mm": [list(start), list(end)],
        "work_origin_mm": list(origin),
        "total_length_mm": length,
        "min_depth_mm": min(depths),
        "max_depth_mm": max(depths),
        "anchors": points,
        "segments": [{"segment_index": i, "start": first, "end": second}
                     for i, (first, second) in enumerate(zip(points, points[1:]))],
        "samples": [at(t, _depth_at(t, fractions, depths)) for t in samples],
        "machine_acceptance": "not_assessed",
    }
