"""Read-only analytical view of a fixed-depth CAM preview, not machine instructions."""

from dataclasses import dataclass
from fractions import Fraction
from math import fsum, hypot, isfinite

from . import pocket
from .cam import preview_segments
from .document import Entity, WorkbenchError
from .geometry import Circle, Line, bounds_of, geometry_from_dict
from .segments import EPSILON

MAX_AUDIT_PAGE = 64
MAX_REPORT_ROWS = 10_000
CUTOUT_AUDIT_MODES = ("notched_pocket", "corner_pocket")
DRILL_MODE = "drill_points"
PLAIN_RECTANGLE_MODE = "pocket_raster"
PLAIN_ROUND_MODE = "round_pocket"
CIRCLE_ISLAND_VERIFICATION = "analytic_2d_circle_island_clearance"
TWO_ISLAND_VERIFICATION = "analytic_2d_multiple_circle_island_clearance"
CIRCLE_ISLAND_REPORT_VERSION = 2
TWO_ISLAND_REPORT_VERSION = 3
DRILL_SWEEP_BASIS = "ideal_circular_xy_drill_footprint"
SCAN_AUDIT_MODES = (*CUTOUT_AUDIT_MODES, PLAIN_RECTANGLE_MODE, PLAIN_ROUND_MODE)
AUDIT_MODES = ("on_line", "closed_profile", *SCAN_AUDIT_MODES, DRILL_MODE)
PREVALIDATED_REPORT_MODES = (*SCAN_AUDIT_MODES, DRILL_MODE)
_SINGLE_OUTLINE_SCANS = {
    PLAIN_RECTANGLE_MODE: ("矩形", "analytic_2d_rectangular_clearance"),
    PLAIN_ROUND_MODE: ("圆形", "analytic_2d_round_pocket_clearance"),
}


def validate_plan_hash(plan_hash: str) -> None:
    if (not isinstance(plan_hash, str) or len(plan_hash) != 64
            or any(c not in "0123456789abcdef" for c in plan_hash)):
        raise WorkbenchError("INVALID_ARGUMENT", "需要 cam_preview 返回的完整预览哈希。")


def validate_options(plan_hash: str, level_index: int, path_index: int, offset: int, limit: int) -> None:
    validate_plan_hash(plan_hash)
    if (any(type(n) is not int or n < 0 for n in (level_index, path_index, offset))
            or type(limit) is not int or not 1 <= limit <= MAX_AUDIT_PAGE):
        raise WorkbenchError("INVALID_ARGUMENT", f"层、路径和偏移从 0 起，每页 1 至 {MAX_AUDIT_PAGE} 行。")


def _stock_sweep(bounds: dict, parameters: dict) -> dict:
    """Bounds of the cutter disc along the cutting XY geometry, not the 3D tool."""
    radius = parameters["tool_diameter_mm"] / 2
    stock = parameters["stock_bounds_mm"]
    left, bottom, right, top = stock
    x0, y0, x1, y1 = (bounds[k] for k in ("min_x", "min_y", "max_x", "max_y"))
    swept = [x0 - radius, y0 - radius, x1 + radius, y1 + radius]
    # Subtract nearby positions first to avoid losing a small radius in a large translated coordinate.
    margins = dict(left=(x0 - left) - radius, bottom=(y0 - bottom) - radius,
                   right=(right - x1) - radius, top=(top - y1) - radius)
    minimum = min(margins.values())
    if minimum < -EPSILON:
        state = "overhang"
    elif minimum <= EPSILON:
        state = "at_boundary"
    else:
        state = "inside"
    return {
        "basis": "ideal_circular_xy_cut_only", "status": state,
        "cutter_radius_mm": radius, "tolerance_mm": EPSILON,
        "stock_bounds_mm": stock, "swept_bounds_mm": swept,
        # JSON has no infinity. Even a valid stock rectangle can have an unrepresentable distant margin.
        "edge_margins_mm": {edge: gap if isfinite(gap) else None for edge, gap in margins.items()},
    }


@dataclass(frozen=True, slots=True)
class CircleIslandEvidence:
    boundary_id: str
    island_id: str
    center_mm: tuple[Fraction, Fraction]
    radius_mm: float
    drawing_center: tuple[float, float]
    drawing_bounds: tuple[float, float, float, float]


def circle_island_evidence(preview: dict, entities: list[Entity]) -> CircleIslandEvidence:
    """Bind the audit to original source geometry, not the preview label alone."""
    if (preview.get("parameters", {}).get("mode") != PLAIN_RECTANGLE_MODE
            or preview.get("verification") != CIRCLE_ISLAND_VERIFICATION
            or len(entities) != 2 or preview.get("entity_ids") != [item.id for item in entities]):
        raise WorkbenchError("AUDIT_UNSUPPORTED", "仅支持绑定当前选区的矩形外框和单个圆岛。")
    try:
        boundary, islands = pocket.identify(entities)
    except WorkbenchError as exc:
        raise WorkbenchError("AUDIT_GEOMETRY", "无法从原始选区确认矩形外框和圆岛。") from exc
    if len(islands) != 1 or not isinstance(islands[0].geometry, Circle):
        raise WorkbenchError("AUDIT_GEOMETRY", "缺少独立的原图圆岛几何。")
    return _circle_geometry(boundary, islands[0], preview["parameters"]["work_origin_mm"])


def _circle_geometry(boundary: Entity, island: Entity, origin) -> CircleIslandEvidence:
    circle = island.geometry
    ox, oy = origin
    x, y = circle.center
    center = (Fraction(x) - Fraction(ox), Fraction(y) - Fraction(oy))
    limits = bounds_of(boundary.geometry)
    return CircleIslandEvidence(boundary.id, island.id, center, circle.radius, circle.center,
                                (limits.min_x, limits.min_y, limits.max_x, limits.max_y))


@dataclass(frozen=True, slots=True)
class TwoCircleIslandsEvidence:
    boundary_id: str
    circles: tuple[CircleIslandEvidence, CircleIslandEvidence]

    @property
    def island_ids(self) -> list[str]:
        return [circle.island_id for circle in self.circles]


def two_island_evidence(preview: dict, entities: list[Entity]) -> TwoCircleIslandsEvidence:
    """Only the explicitly selected rectangle and exactly two source circles."""
    if (preview.get("parameters", {}).get("mode") != PLAIN_RECTANGLE_MODE
            or preview.get("verification") != TWO_ISLAND_VERIFICATION
            or len(entities) != 3 or preview.get("entity_ids") != [item.id for item in entities]):
        raise WorkbenchError("AUDIT_UNSUPPORTED", "双圆岛核查只支持一个矩形外框和恰好两个圆岛。")
    try:
        boundary, islands = pocket.identify(entities)
    except WorkbenchError as exc:
        raise WorkbenchError("AUDIT_GEOMETRY", "无法确认双圆岛和轴对齐矩形的原图几何。") from exc
    if len(islands) != 2:
        raise WorkbenchError("AUDIT_GEOMETRY", "原图未提供两个不同圆岛。")
    a, b = islands  # pocket.identify orders circles by ID, not selection or coordinates.
    origin = preview["parameters"]["work_origin_mm"]
    return TwoCircleIslandsEvidence(boundary.id, (_circle_geometry(boundary, a, origin),
                                                 _circle_geometry(boundary, b, origin)))


def _check_audit_mode(preview: dict, circle_island: CircleIslandEvidence | None = None, *,
                      two_islands: TwoCircleIslandsEvidence | None = None) -> None:
    mode = preview["parameters"]["mode"]
    if mode not in AUDIT_MODES:
        raise WorkbenchError("AUDIT_UNSUPPORTED", "当前离线核查不支持此刀路模式。")
    if two_islands is not None:
        ids = preview.get("entity_ids")
        source_ids = {two_islands.boundary_id, *two_islands.island_ids}
        if (circle_island is not None or mode != PLAIN_RECTANGLE_MODE
                or preview.get("verification") != TWO_ISLAND_VERIFICATION
                or type(ids) is not list or len(ids) != 3 or len(source_ids) != 3
                or not all(isinstance(i, str) and i for i in ids) or set(ids) != source_ids):
            raise WorkbenchError("AUDIT_UNSUPPORTED", "双圆岛核查证据与当前预览不匹配。")
        return
    if circle_island is not None:
        ids = preview.get("entity_ids")
        if (mode != PLAIN_RECTANGLE_MODE or preview.get("verification") != CIRCLE_ISLAND_VERIFICATION
                or type(ids) is not list or len(ids) != 2
                or not all(isinstance(i, str) and i for i in ids)
                or set(ids) != {circle_island.boundary_id, circle_island.island_id}):
            raise WorkbenchError("AUDIT_UNSUPPORTED", "圆岛核查证据与当前预览不匹配。")
        return
    if mode in _SINGLE_OUTLINE_SCANS:
        label, verification = _SINGLE_OUTLINE_SCANS[mode]
        ids = preview.get("entity_ids")
        if (preview.get("verification") != verification
                or type(ids) is not list or len(ids) != 1 or type(ids[0]) is not str or not ids[0]):
            raise WorkbenchError("AUDIT_UNSUPPORTED", f"{label}口袋核查仅支持明确选中的单个无岛{label}。")


def audit_page(preview: dict, level_index: int, path_index: int, offset: int, limit: int, *,
               circle_island: CircleIslandEvidence | None = None,
               two_islands: TwoCircleIslandsEvidence | None = None) -> dict:
    """Select one depth and one path in the original execution order."""
    _check_audit_mode(preview, circle_island, two_islands=two_islands)
    return _audit_path(preview, level_index, path_index, offset, limit,
                       circle_island=circle_island, two_islands=two_islands)


def drill_footprint_sweep(xy, parameters: dict) -> dict:
    x, y = xy
    sweep = _stock_sweep(dict(min_x=x, min_y=y, max_x=x, max_y=y), parameters)
    return {**sweep, "basis": DRILL_SWEEP_BASIS}


def _drill_sweep(preview: dict, level_index: int, path_index: int) -> dict:
    levels, params = preview["levels"], preview["parameters"]
    level = levels[level_index]
    path = level["paths"][path_index]
    xy = path["drill_xy_mm"]
    footprint = geometry_from_dict(path["footprint"]["type"], path["footprint"])
    if (not isinstance(footprint, Circle) or list(footprint.center) != xy
            or footprint.radius != params["tool_diameter_mm"] / 2):
        raise WorkbenchError("AUDIT_GEOMETRY", "钻孔的刀具投影与孔心或刀径不一致。")

    safe = params["safety_z_mm"]
    above, bottom = [*xy, safe], [*xy, level["z_mm"]]
    expected = []
    if path_index or level_index:
        prior_level = level if path_index else levels[level_index - 1]
        prior = prior_level["paths"][path_index - 1]
        prior_xy = prior["drill_xy_mm"]
        last = [*prior_xy, safe]
        if prior["motions"][-1:] != [
                {"kind": "retract", "from_mm": [*prior_xy, prior_level["z_mm"]], "to_mm": last}]:
            raise WorkbenchError("AUDIT_DISCONTINUITY", "上一孔退刀未回到虚拟安全平面。")
        if last != above:
            expected.append({"kind": "travel", "from_mm": last, "to_mm": above})
    expected.extend((
        {"kind": "drill", "from_mm": above, "to_mm": bottom},
        {"kind": "retract", "from_mm": bottom, "to_mm": above},
    ))
    if path["motions"] != expected:
        raise WorkbenchError("AUDIT_DISCONTINUITY", "钻孔预览的空移、下刀或退刀与孔心及深度不连续。")

    return drill_footprint_sweep(xy, params)


def _check_single_outline_scan(preview: dict, level_index: int, path_index: int, segments) -> None:
    label, _ = _SINGLE_OUTLINE_SCANS[preview["parameters"]["mode"]]
    levels = preview["levels"]
    level = levels[level_index]
    path = level["paths"][path_index]
    if (path["entity_id"] != preview["entity_ids"][0] or path.get("scan_row") != path_index
            or path["role"] != "pocket_scan" or path["side"] != "inside" or path["closed"] is not False
            or "island_entity_id" in path or "island_entity_ids" in path
            or len(segments) != 1 or segments[0].arc is not None):
        raise WorkbenchError("AUDIT_GEOMETRY", f"无岛{label}扫描行必须是同一外框的单一直线。")
    start, end = segments[0].start, segments[0].end
    if (start[1] != end[1] or start[0] == end[0]
            or (start[0] < end[0]) != (path_index % 2 == 0)):
        raise WorkbenchError("AUDIT_GEOMETRY", f"{label}扫描段不是同一行的横向交替切段。")

    _check_scan_motions(preview, level_index, path_index, start, end, label)


def _check_scan_motions(preview: dict, level_index: int, path_index: int, start, end, label: str) -> None:
    levels = preview["levels"]
    level = levels[level_index]
    path = level["paths"][path_index]
    safe, z = preview["parameters"]["safety_z_mm"], level["z_mm"]
    expected = []
    if path_index or level_index:
        prior_level = level if path_index else levels[level_index - 1]
        prior = prior_level["paths"][path_index - 1]
        prior_end = prior["centerline"]["end"]
        last = [*prior_end, safe]
        if prior["motions"][-1:] != [
                {"kind": "retract", "from_mm": [*prior_end, prior_level["z_mm"]], "to_mm": last}]:
            raise WorkbenchError("AUDIT_DISCONTINUITY", "上一扫描行的退刀未回到虚拟安全平面。")
        if last != [*start, safe]:
            expected.append({"kind": "travel", "from_mm": last, "to_mm": [*start, safe]})
    expected.extend((
        {"kind": "approach", "from_mm": [*start, safe], "to_mm": [*start, z]},
        {"kind": "cut", "z_mm": z},
        {"kind": "retract", "from_mm": [*end, z], "to_mm": [*end, safe]},
    ))
    if path["motions"] != expected:
        raise WorkbenchError("AUDIT_DISCONTINUITY", f"{label}扫描行的空移、切削或退刀与预览不连续。")


def _island_line(path: dict, boundary_id: str, island_ids: list[str]) -> tuple[int, Line]:
    row = path.get("scan_row")
    shape = path["centerline"]
    if len(island_ids) == 1:
        matches = path.get("island_entity_id") == island_ids[0] and "island_entity_ids" not in path
    else:
        matches = path.get("island_entity_ids") == island_ids and "island_entity_id" not in path
    if (path["entity_id"] != boundary_id or not matches or type(row) is not int or row < 0
            or path["role"] != "pocket_scan" or path["side"] != "keep_island" or path["closed"] is not False
            or shape["type"] != "LINE"):
        raise WorkbenchError("AUDIT_GEOMETRY", "扫描直线缺少同一外框、圆岛或有效行号。")
    line = geometry_from_dict("LINE", shape)
    a, b = line.start, line.end
    if a[1] != b[1] or a[0] == b[0] or (a[0] < b[0]) != (row % 2 == 0):
        raise WorkbenchError("AUDIT_GEOMETRY", "圆岛扫描段必须按行号横向交替，分段同向。")
    return row, line


def _island_pair(previous, current, center_x: Fraction) -> None:
    i, first = previous
    j, second = current
    if j == i:
        a, b = first.end[0], second.start[0]
        separated = a < center_x < b if i % 2 == 0 else b < center_x < a
        if first.start[1] != second.start[1] or not separated:
            raise WorkbenchError("AUDIT_GEOMETRY", "同一行的两段必须依序分居圆岛两侧，不可相接。")
    elif j != i + 1 or second.start[1] <= first.start[1]:
        raise WorkbenchError("AUDIT_GEOMETRY", "圆岛扫描行必须依序递增，不能跳行或倒序。")


def _check_circle_island_scan(preview: dict, level_index: int, path_index: int,
                              evidence: CircleIslandEvidence) -> dict:
    level = preview["levels"][level_index]
    paths = level["paths"]
    path = paths[path_index]
    args = (evidence.boundary_id, [evidence.island_id])
    row, line = _island_line(path, *args)
    start, end = line.start, line.end
    if path["bounds_mm"] != bounds_of(line).as_dict():
        raise WorkbenchError("AUDIT_GEOMETRY", "圆岛扫描段的边界框与直线不符。")
    cx, _ = evidence.center_mm
    if not path_index and row:
        raise WorkbenchError("AUDIT_GEOMETRY", "圆岛首条扫描段必须位于第 0 行。")
    if path_index:
        _island_pair(_island_line(paths[path_index - 1], *args), (row, line), cx)
    if path_index + 1 < len(paths):
        _island_pair((row, line), _island_line(paths[path_index + 1], *args), cx)
    cutter = preview["parameters"]["tool_diameter_mm"] / 2
    clearance = _island_cut_clearance(line, evidence, cutter)
    _check_scan_motions(preview, level_index, path_index, start, end, "单圆岛")
    return {"scan_row": row, "island_entity_id": evidence.island_id, "island_clearance": clearance}


def _island_cut_clearance(line: Line, evidence: CircleIslandEvidence, cutter: float) -> dict:
    x0, x1 = sorted((line.start[0], line.end[0]))
    y = line.start[1]
    cx, cy = evidence.center_mm
    # Evaluate the nearest XY point with the actual endpoint coordinates and exact
    # represented inputs. A rounded distance must not hide a negative clearance.
    nearest = min(max(cx, Fraction(x0)), Fraction(x1))
    dx, dy = nearest - cx, Fraction(y) - cy
    required = Fraction(evidence.radius_mm) + Fraction(cutter)
    if dx * dx + dy * dy < required * required:
        raise WorkbenchError("AUDIT_CLEARANCE", "扫描切削段会侵入圆岛的理想刀具边界。")
    try:
        distance = hypot(float(dx), float(dy))
        minimum = float(required)
        center = [float(cx), float(cy)]
    except OverflowError as exc:
        raise WorkbenchError("AUDIT_GEOMETRY", "圆岛复核距离或坐标超出可表示范围。") from exc
    if not all(isfinite(n) for n in (distance, minimum, *center)):
        raise WorkbenchError("AUDIT_GEOMETRY", "圆岛复核距离或坐标超出可表示范围。")
    return {"basis": "ideal_circular_xy_cut_only",
            "island_center_mm": center, "island_radius_mm": evidence.radius_mm,
            "cutter_radius_mm": cutter, "center_distance_mm": distance,
            "required_center_distance_mm": minimum, "clearance_mm": max(0.0, distance - minimum)}


def _check_two_island_scan(preview: dict, level_index: int, path_index: int,
                           evidence: TwoCircleIslandsEvidence) -> dict:
    paths = preview["levels"][level_index]["paths"]
    args = (evidence.boundary_id, evidence.island_ids)
    row, cut = _island_line(paths[path_index], *args)
    y = cut.start[1]
    cutter = preview["parameters"]["tool_diameter_mm"] / 2
    # The existing preview clips a tiny padded circle. Use its row-crossing
    # rule to count gaps, but independently prove exact ideal-cutter clearance.
    inset = cutter + pocket._CLEARANCE_MM
    hit = sorted((circle.center_mm[0] for circle in evidence.circles
                  if abs(y - float(circle.center_mm[1])) < circle.radius_mm + inset),
                 reverse=bool(row % 2))
    first, stop = path_index, path_index + 1
    while first and paths[first - 1].get("scan_row") == row:
        first -= 1
        if stop - first > 3:
            raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛一行最多切成三段。")
    while stop < len(paths) and paths[stop].get("scan_row") == row:
        stop += 1
        if stop - first > 3:
            raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛一行最多切成三段。")
    if stop - first != len(hit) + 1:
        raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛扫描行的分段数量与原图圆岛不符。")
    if first == 0 and row != 0:
        raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛首条扫描段必须位于第 0 行。")
    for j, next_row, before in ((first - 1, row - 1, True), (stop, row + 1, False)):
        if 0 <= j < len(paths):
            other_row, other = _island_line(paths[j], *args)
            if other_row != next_row or not (other.start[1] < y if before else other.start[1] > y):
                raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛扫描行跳跃或未按 Y 严格递增。")
    group = [_island_line(path, *args)[1] for path in paths[first:stop]]
    if any(line.start[1] != y for line in group):
        raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛同一行的切段必须共线。")
    for left, right, center in zip(group[:-1], group[1:], hit, strict=True):
        low, high = sorted((left.end[0], right.start[0]))
        if not (low < center < high and (left.end[0] < right.start[0]) == (row % 2 == 0)):
            raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛缺口与原图圆心或扫描方向不符。")
    if paths[path_index]["bounds_mm"] != bounds_of(cut).as_dict():
        raise WorkbenchError("AUDIT_GEOMETRY", "双圆岛扫描段的边界框与直线不符。")
    clearances = [{"island_entity_id": circle.island_id, **_island_cut_clearance(cut, circle, cutter)}
                  for circle in evidence.circles]
    _check_scan_motions(preview, level_index, path_index, cut.start, cut.end, "双圆岛")
    return {"scan_row": row, "island_entity_ids": evidence.island_ids, "island_clearances": clearances}


def _audit_path(preview: dict, level_index: int, path_index: int, offset: int,
                limit: int | None, *, budget: int | None = None,
                circle_island: CircleIslandEvidence | None = None,
                two_islands: TwoCircleIslandsEvidence | None = None) -> dict:
    levels = preview["levels"]
    if level_index >= len(levels):
        raise WorkbenchError("AUDIT_RANGE", "深度层索引超出预览范围。")
    level = levels[level_index]
    paths = level["paths"]
    if path_index >= len(paths):
        raise WorkbenchError("AUDIT_RANGE", "路径索引超出所选深度层范围。")
    path = paths[path_index]
    z = level["z_mm"]
    params = preview["parameters"]
    drilling = params["mode"] == DRILL_MODE
    motions = path["motions"]
    if drilling:
        sweep = _drill_sweep(preview, level_index, path_index)
        extra = {"drill_xy_mm": path["drill_xy_mm"], "footprint": path["footprint"]}
        segments, total = (), len(motions)
    else:
        shape = path["centerline"]
        segments = preview_segments(geometry_from_dict(shape["type"], shape))
        total = len(segments) + len(motions) - 1  # replace the one cut marker with its geometry
        sweep = _stock_sweep(path["bounds_mm"], params)
        extra = {}
        if two_islands is not None:
            extra = _check_two_island_scan(preview, level_index, path_index, two_islands)
        elif circle_island is not None:
            extra = _check_circle_island_scan(preview, level_index, path_index, circle_island)
        elif params["mode"] in _SINGLE_OUTLINE_SCANS:
            _check_single_outline_scan(preview, level_index, path_index, segments)
            extra["scan_row"] = path["scan_row"]
    if budget is not None and total > budget:
        raise WorkbenchError("AUDIT_REPORT_LIMIT", f"审核报告最多支持 {MAX_REPORT_ROWS} 行，未保存部分结果。")
    if offset >= total:
        raise WorkbenchError("AUDIT_RANGE", "行偏移超出所选路径范围。")

    def rows():
        for motion in motions:
            kind = motion["kind"]
            if kind != "cut":
                yield {"motion": kind, "geometry": "line",
                       "start_mm": motion["from_mm"], "end_mm": motion["to_mm"]}
                continue
            for segment in segments:
                row = {"motion": "cut", "geometry": "line",
                       "start_mm": [*segment.start, z], "end_mm": [*segment.end, z]}
                if arc := segment.arc:
                    row.update(geometry="arc", center_mm=[*arc.center, z],
                               radius_mm=arc.radius, sweep_deg=arc.sweep)
                yield row

    page = []
    end = total if limit is None else offset + limit
    previous = None
    for index, row in enumerate(rows()):
        if previous is not None and previous != row["start_mm"]:
            raise WorkbenchError("AUDIT_DISCONTINUITY", "预览几何与动作端点未连续，不自动添加连接段。")
        previous = row["end_mm"]
        if offset <= index < end:
            page.append({"row_index": index, **row})

    try:
        cut_length = fsum(segment.length for segment in segments)
    except OverflowError as exc:
        raise WorkbenchError("AUDIT_GEOMETRY", "预览切削段长度超出可表示范围。") from exc
    if not isfinite(cut_length):
        raise WorkbenchError("AUDIT_GEOMETRY", "预览切削段长度超出可表示范围。")
    return {
        "schema_version": 1, "scope": preview["scope"], "units": preview["units"],
        "document_id": preview["document_id"], "revision": preview["revision"],
        "plan_hash": preview["plan_hash"], "mode": params["mode"],
        "work_origin_mm": params["work_origin_mm"],
        "level_count": len(levels), "level_index": level_index, "z_mm": z,
        "path_count": len(paths), "path_index": path_index,
        "entity_id": path["entity_id"], "role": path["role"], "closed": False if drilling else path["closed"],
        "side": path["side"], "cut_length_mm": cut_length,
        "stock_sweep": sweep,
        "total_rows": total, "offset": offset,
        "next_offset": offset + len(page) if offset + len(page) < total else None,
        "rows": page, **extra,
    }


def audit_report(preview: dict, *, circle_island: CircleIslandEvidence | None = None,
                 two_islands: TwoCircleIslandsEvidence | None = None) -> dict:
    """Collect a complete, bounded offline report from one verified plan."""
    _check_audit_mode(preview, circle_island, two_islands=two_islands)
    params = preview["parameters"]
    levels = []
    row_count = 0
    previous = None
    for level_index, level in enumerate(preview["levels"]):
        paths = []
        for path_index in range(len(level["paths"])):
            audit = _audit_path(preview, level_index, path_index, 0, None,
                                budget=MAX_REPORT_ROWS - row_count,
                                circle_island=circle_island, two_islands=two_islands)
            rows = audit["rows"]
            if previous is not None and previous != rows[0]["start_mm"]:
                raise WorkbenchError("AUDIT_DISCONTINUITY", "预览各路径端点未连续，不自动添加连接段。")
            previous = rows[-1]["end_mm"]
            row_count += audit["total_rows"]
            archived = {k: audit[k] for k in (
                "path_index", "entity_id", "role", "closed", "side",
                "cut_length_mm", "stock_sweep", "total_rows", "rows",
            )}
            if circle_island is not None:
                archived.update({k: audit[k] for k in ("scan_row", "island_entity_id", "island_clearance")})
            elif two_islands is not None:
                archived.update({k: audit[k] for k in ("scan_row", "island_entity_ids", "island_clearances")})
            paths.append(archived)
        levels.append({"level_index": level_index, "z_mm": level["z_mm"], "paths": paths})
    report = {
        "schema_version": 1, "scope": "offline_preview_only", "units": preview["units"],
        "document_id": preview["document_id"], "revision": preview["revision"],
        "plan_hash": preview["plan_hash"], "mode": params["mode"],
        "work_origin_mm": params["work_origin_mm"], "row_count": row_count, "levels": levels,
    }
    if circle_island is not None:
        report["schema_version"] = CIRCLE_ISLAND_REPORT_VERSION
        report["circle_island_setup"] = {
            "boundary_entity_id": circle_island.boundary_id,
            "island_entity_id": circle_island.island_id,
            "boundary_drawing_bounds_mm": list(circle_island.drawing_bounds),
            "island_center_drawing_mm": list(circle_island.drawing_center),
            "island_radius_mm": circle_island.radius_mm,
            **{k: params[k] for k in ("tool_diameter_mm", "stepover_mm", "stock_bounds_mm", "safety_z_mm")},
        }
    elif two_islands is not None:
        report["schema_version"] = TWO_ISLAND_REPORT_VERSION
        report["two_circle_islands_setup"] = {
            "boundary_entity_id": two_islands.boundary_id,
            "boundary_drawing_bounds_mm": list(two_islands.circles[0].drawing_bounds),
            "islands": [
                {"island_entity_id": circle.island_id,
                 "island_center_drawing_mm": list(circle.drawing_center), "island_radius_mm": circle.radius_mm}
                for circle in two_islands.circles
            ],
            **{k: params[k] for k in ("tool_diameter_mm", "stepover_mm", "stock_bounds_mm", "safety_z_mm")},
        }
    return report
