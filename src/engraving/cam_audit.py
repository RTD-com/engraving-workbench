"""Read-only analytical view of a fixed-depth CAM preview, not machine instructions."""

from math import fsum, isfinite

from .document import WorkbenchError
from .geometry import Circle, geometry_from_dict
from .segments import EPSILON, segments_of

MAX_AUDIT_PAGE = 64
MAX_REPORT_ROWS = 10_000
CUTOUT_AUDIT_MODES = ("notched_pocket", "corner_pocket")
DRILL_MODE = "drill_points"
PLAIN_RECTANGLE_MODE = "pocket_raster"
PLAIN_ROUND_MODE = "round_pocket"
DRILL_SWEEP_BASIS = "ideal_circular_xy_drill_footprint"
SCAN_AUDIT_MODES = (*CUTOUT_AUDIT_MODES, PLAIN_RECTANGLE_MODE)
AUDIT_MODES = ("on_line", "closed_profile", *SCAN_AUDIT_MODES, DRILL_MODE)
PAGE_AUDIT_MODES = (*AUDIT_MODES, PLAIN_ROUND_MODE)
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


def _check_audit_mode(preview: dict, supported_modes: tuple[str, ...]) -> None:
    mode = preview["parameters"]["mode"]
    if mode not in supported_modes:
        raise WorkbenchError("AUDIT_UNSUPPORTED", "当前离线核查不支持此刀路模式。")
    if mode in _SINGLE_OUTLINE_SCANS:
        label, verification = _SINGLE_OUTLINE_SCANS[mode]
        ids = preview.get("entity_ids")
        if (preview.get("verification") != verification
                or type(ids) is not list or len(ids) != 1 or type(ids[0]) is not str or not ids[0]):
            raise WorkbenchError("AUDIT_UNSUPPORTED", f"{label}口袋核查仅支持明确选中的单个无岛{label}。")


def audit_page(preview: dict, level_index: int, path_index: int, offset: int, limit: int) -> dict:
    """Select one depth and one path in the original execution order."""
    _check_audit_mode(preview, PAGE_AUDIT_MODES)
    return _audit_path(preview, level_index, path_index, offset, limit)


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


def _audit_path(preview: dict, level_index: int, path_index: int, offset: int,
                limit: int | None, *, budget: int | None = None) -> dict:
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
        segments = segments_of(geometry_from_dict(shape["type"], shape))
        total = len(segments) + len(motions) - 1  # replace the one cut marker with its geometry
        sweep = _stock_sweep(path["bounds_mm"], params)
        extra = {}
        if params["mode"] in _SINGLE_OUTLINE_SCANS:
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


def audit_report(preview: dict) -> dict:
    """Collect a complete, bounded offline report from one verified plan."""
    _check_audit_mode(preview, AUDIT_MODES)
    params = preview["parameters"]
    levels = []
    row_count = 0
    previous = None
    for level_index, level in enumerate(preview["levels"]):
        paths = []
        for path_index in range(len(level["paths"])):
            audit = _audit_path(preview, level_index, path_index, 0, None,
                                budget=MAX_REPORT_ROWS - row_count)
            rows = audit["rows"]
            if previous is not None and previous != rows[0]["start_mm"]:
                raise WorkbenchError("AUDIT_DISCONTINUITY", "预览各路径端点未连续，不自动添加连接段。")
            previous = rows[-1]["end_mm"]
            row_count += audit["total_rows"]
            paths.append({k: audit[k] for k in (
                "path_index", "entity_id", "role", "closed", "side",
                "cut_length_mm", "stock_sweep", "total_rows", "rows",
            )})
        levels.append({"level_index": level_index, "z_mm": level["z_mm"], "paths": paths})
    return {
        "schema_version": 1, "scope": "offline_preview_only", "units": preview["units"],
        "document_id": preview["document_id"], "revision": preview["revision"],
        "plan_hash": preview["plan_hash"], "mode": params["mode"],
        "work_origin_mm": params["work_origin_mm"], "row_count": row_count, "levels": levels,
    }
