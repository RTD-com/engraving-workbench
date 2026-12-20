"""Read and validate a bounded offline audit artifact without opening its project."""

from decimal import Decimal, ROUND_CEILING
from fractions import Fraction
from hashlib import sha256
import json
from math import cos, dist, fsum, hypot, isclose, isfinite, radians, sin, sqrt, ulp
from pathlib import Path
import re

from .cam import _has_duplicate_centers
from .cam_audit import (AUDIT_MODES, CIRCLE_ISLAND_REPORT_VERSION, CUTOUT_AUDIT_MODES, DRILL_MODE,
                        DRILL_SWEEP_BASIS, MAX_REPORT_ROWS, PLAIN_RECTANGLE_MODE, PLAIN_ROUND_MODE,
                        SCAN_AUDIT_MODES, TWO_ISLAND_REPORT_VERSION, _stock_sweep, drill_footprint_sweep)
from .document import WorkbenchError
from .segments import EPSILON
from .storage import MAX_AUDIT_REPORT_BYTES, validate_cam_audit_filename

_DIGEST = re.compile(r"[0-9a-fA-F]{64}")
_DOCUMENT_ID = re.compile(r"[0-9a-f]{32}")


_ARC_ROUNDING_FLOOR_MM = 1e-9
_ARC_ROUNDING_CEILING_MM = 1e-5


def _require(condition, where: str, reason: str) -> None:
    if not condition:
        raise WorkbenchError("INVALID_AUDIT_REPORT", f"{where}：{reason}")


def _fields(row, names: str, where: str) -> None:
    _require(type(row) is dict and row.keys() == set(names.split()), where, "字段不符合审核报告格式。")


def _num(value, where: str) -> float:
    try:
        if type(value) in (int, float) and isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise WorkbenchError("INVALID_AUDIT_REPORT", f"{where}：需要有限数字。")


def _vector(value, n: int, where: str) -> tuple[float, ...]:
    _require(type(value) is list and len(value) == n, where, f"需要 {n} 个坐标或边界值。")
    return tuple(_num(x, where) for x in value)


def _index(value, expected: int, where: str) -> None:
    _require(type(value) is int and value == expected, where, f"索引或计数必须等于 {expected}。")


def _parse_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("报告含重复 JSON 键。")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("报告含非有限 JSON 数字。")


def _validate_stock_sweep(data, where, *, basis="ideal_circular_xy_cut_only"):
    _fields(data, "basis status cutter_radius_mm tolerance_mm stock_bounds_mm swept_bounds_mm edge_margins_mm", where)
    _require(data["basis"] == basis
             and data["status"] in ("inside", "at_boundary", "overhang"), where, "扫掠声明无效。")
    _require(_num(data["cutter_radius_mm"], where) > 0 and _num(data["tolerance_mm"], where) > 0,
             where, "扫掠半径或容差无效。")
    l, b, r, t = _vector(data["stock_bounds_mm"], 4, where)
    x, y, a, high = _vector(data["swept_bounds_mm"], 4, where)
    _require(l < r and b < t and x <= a and y <= high, where, "边界范围无效。")
    margins = data["edge_margins_mm"]
    _fields(margins, "left bottom right top", where)
    for margin in margins.values():
        if margin is not None:
            _num(margin, where)


def _check_arc_geometry(a, b, center, radius: float, sweep: float, where: str) -> None:
    # Budget for subtracting quantized world coordinates, hypot, and the
    # products/sums of a rotation. Cap it instead of accepting coarse input.
    rounding = max(_ARC_ROUNDING_FLOOR_MM, 16 * max(ulp(value) for value in
                                                   (*a[:2], *b[:2], *center[:2], radius)))
    start = (a[0] - center[0], a[1] - center[1])
    end = (b[0] - center[0], b[1] - center[1])
    angle = radians(sweep)
    full = abs(sweep) == 360
    # Previously valid closed profiles at a far origin need not be rejected
    # merely because a worst-case world ULP overestimates the actual error.
    # Assess the actual relative vectors, but never enlarge the tolerance.
    rounding = min(rounding, _ARC_ROUNDING_CEILING_MM, radius / 4)
    _require(full or start != end, where, "非整周圆弧端点重合。")
    _require(abs(hypot(*start) - radius) <= rounding and abs(hypot(*end) - radius) <= rounding,
             where, "首末端到圆心的距离与声明半径不符。")
    c, s = cos(angle), sin(angle)
    rotated = start if full else (start[0] * c - start[1] * s, start[0] * s + start[1] * c)
    _require(dist(rotated, end) <= rounding, where, "按带符号扫角旋转不能到达所写末端。")


def _check_on_line_arc(a, b, center, radius: float, sweep: float, where: str) -> None:
    # Budget for subtracting quantized world coordinates, hypot, and the
    # products/sums of a rotation. Cap it instead of accepting coarse input.
    rounding = max(_ARC_ROUNDING_FLOOR_MM, 16 * max(ulp(value) for value in
                                                   (*a[:2], *b[:2], *center[:2], radius)))
    _require(rounding <= _ARC_ROUNDING_CEILING_MM, where, "坐标精度不足以独立核验圆弧。")
    start = (a[0] - center[0], a[1] - center[1])
    end = (b[0] - center[0], b[1] - center[1])
    angle = radians(sweep)
    full = abs(sweep) == 360
    chord = 2 * radius * abs(sin(angle / 2))
    _require(radius > 4 * rounding and (full or chord > 4 * rounding),
             where, "圆弧过小或端点位移不可分辨。")
    _require(abs(hypot(*start) - radius) <= rounding and abs(hypot(*end) - radius) <= rounding,
             where, "首末端到圆心的距离与声明半径不符。")
    c, s = cos(angle), sin(angle)
    rotated = start if full else (start[0] * c - start[1] * s, start[0] * s + start[1] * c)
    _require(dist(rotated, end) <= rounding, where, "按带符号扫角旋转不能到达所写末端。")


def _arc_positions(path: dict) -> dict:
    """Indexed by cut ordinal, not row index (later levels may start with travel)."""
    cuts = (row for row in path["rows"] if row["motion"] == "cut")
    return {i: (row["row_index"], (tuple(row["start_mm"][:2]), tuple(row["end_mm"][:2]),
                                  tuple(row["center_mm"][:2]), row["radius_mm"], row["sweep_deg"]))
            for i, row in enumerate(cuts) if row["geometry"] == "arc"}


def _read_path(path, path_index, mode, z, previous, safe_z, where, *, circle_island=False, two_islands=False):
    fields = "path_index entity_id role closed side cut_length_mm stock_sweep total_rows rows"
    if two_islands:
        fields += " scan_row island_entity_ids island_clearances"
    elif circle_island:
        fields += " scan_row island_entity_id island_clearance"
    _fields(path, fields, where)
    _index(path["path_index"], path_index, where)
    _require(type(path["entity_id"]) is str and path["entity_id"], where, "图元 ID 无效。")
    sides = ("keep_island",) if circle_island or two_islands else ("none", "inside", "outside")
    _require(type(path["closed"]) is bool and path["side"] in sides, where, "路径标记无效。")
    scanning = mode in SCAN_AUDIT_MODES
    scan_name = {PLAIN_RECTANGLE_MODE: "矩形扫描", PLAIN_ROUND_MODE: "圆形扫描"}.get(mode, "凹口")
    if scanning:
        side = "keep_island" if circle_island or two_islands else "inside"
        role_matches = not path["closed"] and path["role"] == "pocket_scan" and path["side"] == side
    elif mode == "closed_profile":
        role_matches = path["closed"] and path["role"] in ("hole", "outer")
    else:
        role_matches = path["role"] == "centerline" and path["side"] == "none"
    _require(role_matches, where, "路径角色或补偿方向与模式不一致。")
    _validate_stock_sweep(path["stock_sweep"], where + ".stock_sweep")

    rows = path["rows"]
    _require(type(rows) is list and len(rows) >= 3, where, "动作缺失。")
    has_travel = isinstance(rows[0], dict) and rows[0].get("motion") == "travel"
    _require(not has_travel or (previous is not None and len(rows) >= 4), where, "空移动作位置无效。")
    if scanning:
        _require(len(rows) == 3 + int(has_travel), where, f"{scan_name}路径必须恰有一个切削段。")
    _index(path["total_rows"], len(rows), where)
    cut_lengths = []
    first_cut, last_cut = None, None
    for i, row in enumerate(rows):
        location = f"{where}.rows[{i}]"
        expected_motion = ("travel" if has_travel and i == 0 else
                           "approach" if i == int(has_travel) else
                           "retract" if i == len(rows) - 1 else "cut")
        is_arc = isinstance(row, dict) and row.get("geometry") == "arc"
        fields = "row_index motion geometry start_mm end_mm"
        _fields(row, fields + (" center_mm radius_mm sweep_deg" if is_arc else ""), location)
        _index(row["row_index"], i, location)
        _require(row["motion"] == expected_motion and
                 (expected_motion == "cut" if is_arc else row["geometry"] == "line"), location, "动作或几何类型无效。")
        a, b = (_vector(row[key], 3, location) for key in ("start_mm", "end_mm"))
        _require(previous is None or a == previous, location, "与上一动作的末点不连续。")
        previous = b
        if expected_motion == "travel":
            _require(a[:2] != b[:2] and a[2] == b[2] == safe_z, location, "空移与前面的安全平面不一致或没有位移。")
        elif expected_motion == "approach":
            if safe_z is None:
                safe_z = a[2]
            _require(a[:2] == b[:2] and a[2] == safe_z > 0 and b[2] == z, location, "下刀不匹配预览深度。")
        elif expected_motion == "retract":
            _require(a[:2] == b[:2] and a[2] == z and b[2] == safe_z, location, "退刀不匹配预览深度。")
        else:
            _require(a[2] == b[2] == z, location, "切削动作深度无效。")
            if scanning:
                _require(not is_arc and a[1] == b[1] and a[0] != b[0], location,
                         f"{scan_name}切削段必须是非零的水平直线。")
            if first_cut is None:
                first_cut = a
            last_cut = b
            if is_arc:
                center = _vector(row["center_mm"], 3, location)
                radius = _num(row["radius_mm"], location)
                sweep = _num(row["sweep_deg"], location)
                _require(center[2] == z and radius > 0 and 0 < abs(sweep) <= 360, location, "圆弧字段无效。")
                if mode == "closed_profile":
                    _check_arc_geometry(a, b, center, radius, sweep, location)
                elif mode == "on_line":
                    _check_on_line_arc(a, b, center, radius, sweep, location)
                cut_lengths.append(radius * radians(abs(sweep)))
            else:
                cut_lengths.append(dist(a, b))
    _require(not path["closed"] or first_cut == last_cut, where, "闭合路径的切削首尾坐标不同。")
    try:
        length = fsum(cut_lengths)
    except OverflowError:
        length = float("inf")
    recorded = _num(path["cut_length_mm"], where)
    _require(isfinite(length) and length > 0 and recorded > 0
             and isclose(length, recorded, rel_tol=1e-9, abs_tol=1e-8), where, "切削长度与线段和圆弧不一致。")
    scan = None
    if scanning:
        scan = (first_cut[:2], last_cut[:2])
        # Independently check XY bounds against the cut and the stated
        # rectangular stock. The original pocket boundary is not in this file.
        sweep = path["stock_sweep"]
        a, b = scan
        bounds = dict(min_x=min(a[0], b[0]), min_y=a[1], max_x=max(a[0], b[0]), max_y=a[1])
        diameter = 2 * sweep["cutter_radius_mm"]
        expected = _stock_sweep(bounds, {"tool_diameter_mm": diameter,
                                         "stock_bounds_mm": sweep["stock_bounds_mm"]})
        _require(expected == sweep and all(isfinite(x) for x in expected["swept_bounds_mm"]),
                 where, "扫掠边界与切段、刀径或毛坯不一致。")
    return previous, safe_z, scan


def _read_drill_path(path, path_index, z, previous, safe_z, where):
    _fields(path, "path_index entity_id role closed side cut_length_mm stock_sweep total_rows rows", where)
    _index(path["path_index"], path_index, where)
    _require(type(path["entity_id"]) is str and path["entity_id"], where, "图元 ID 无效。")
    _require(path["closed"] is False and path["role"] == "drill_target" and path["side"] == "none",
             where, "钻孔不能标为闭环、补偿路径或非钻孔角色。")
    _require(_num(path["cut_length_mm"], where) == 0, where, "钻孔没有 XY 切削长度。")

    rows = path["rows"]
    _require(len(rows) in (2, 3), where, "钻孔只允许空移（如需）、钻入和退刀。")
    _index(path["total_rows"], len(rows), where)
    expected = ("travel", "drill", "retract") if len(rows) == 3 else ("drill", "retract")
    hole = None
    for i, (row, kind) in enumerate(zip(rows, expected, strict=True)):
        location = f"{where}.rows[{i}]"
        _fields(row, "row_index motion geometry start_mm end_mm", location)
        _index(row["row_index"], i, location)
        _require(row["motion"] == kind and row["geometry"] == "line", location, "钻孔动作或几何类型无效。")
        a, b = (_vector(row[key], 3, location) for key in ("start_mm", "end_mm"))
        if kind == "travel":
            _require(previous is not None and a == previous, location, "与上一孔的退刀端点不连续。")
            _require(a[:2] != b[:2] and a[2] == b[2] == safe_z, location, "空移不在虚拟安全平面或没有位移。")
        else:
            _require(previous is None or a == previous, location, "与上一动作的末点不连续。")
            _require(a[:2] == b[:2], location, "钻入和退刀必须沿同一孔心垂直运动。")
            if kind == "drill":
                if safe_z is None:
                    safe_z = a[2]
                _require(a[2] == safe_z > 0 and b[2] == z, location, "钻入深度或虚拟安全平面不匹配。")
                hole = a[:2]
            else:
                _require(a[2] == z and b[2] == safe_z, location, "退刀深度或虚拟安全平面不匹配。")
        previous = b

    sweep = path["stock_sweep"]
    _validate_stock_sweep(sweep, where + ".stock_sweep", basis=DRILL_SWEEP_BASIS)
    diameter = 2 * _num(sweep["cutter_radius_mm"], where)
    _require(isfinite(diameter), where, "刀径超出可表示范围。")
    computed = drill_footprint_sweep(hole, {"tool_diameter_mm": diameter,
                                            "stock_bounds_mm": sweep["stock_bounds_mm"]})
    _require(computed == sweep and all(isfinite(x) for x in computed["swept_bounds_mm"]),
             where, "钻孔投影与孔心、刀径或毛坯不一致。")
    return previous, safe_z, hole


def _midpoint(a: float, b: float) -> float:
    # Avoid overflow even if both endpoints are near the largest finite coordinate.
    return a * 0.5 + b * 0.5


def _round_tolerance(*values: float) -> float:
    # Millimetre floor plus the representational error of translated coordinates.
    # Relative tolerance on absolute X or Y would hide large shifts from the axis.
    return max(EPSILON, 8 * max(ulp(value) for value in values))


def _check_round_scan(scans, label: str) -> None:
    """Prove the chords agree internally; this cannot recover the absent source circle."""
    (first_x, first_y), (last_x, _) = scans[0]
    final_y = scans[-1][0][1]
    center_x = _midpoint(first_x, last_x)
    center_y = _midpoint(first_y, final_y)
    span = final_y - first_y
    _require(isfinite(span), label, "圆形扫描 Y 范围超出可表示范围。")
    reference_radius = hypot(abs(first_x - last_x) * 0.5, first_y - center_y)
    _require(isfinite(reference_radius), label, "圆形扫描端点范围超出可表示范围。")
    for j, ((x1, y), (x2, _)) in enumerate(scans):
        where = f"{label}.paths[{j}]"
        midpoint = _midpoint(x1, x2)
        _require(abs(midpoint - center_x) <= _round_tolerance(x1, x2, first_x, last_x),
                 where, "圆形扫描各行 X 中点不一致。")
        if len(scans) == 1:
            continue  # A single chord cannot show curvature or spacing.
        expected_y = first_y + span * (j / (len(scans) - 1))
        _require(abs(y - expected_y) <= _round_tolerance(first_y, final_y, y, span),
                 where, "圆形扫描行距不均匀。")
        inferred_radius = hypot(abs(x1 - x2) * 0.5, y - center_y)
        _require(isfinite(inferred_radius)
                 and abs(inferred_radius - reference_radius) <= _round_tolerance(
                     x1, x2, first_x, last_x, y, first_y, final_y, reference_radius, inferred_radius),
                 where, "圆形扫描弦线端点不在同一内部圆周上。")


def _check_cutout_scan(scans, mode: str, label: str) -> None:
    """Check raster structure without guessing the opening from an absent outline."""
    prior_y = None
    row = -1
    for i, ((x1, y), (x2, _)) in enumerate(scans):
        where = f"{label}.paths[{i}]"
        if y != prior_y:
            _require(prior_y is None or y > prior_y, where, "凹口扫描行的 Y 必须递增。")
            row += 1
            first = i
        else:
            _require(mode == "notched_pocket" and i == first + 1, where,
                     "L 形每行只能有一段，U 形每行最多两段。")
            prior_end = scans[i - 1][1][0]
            _require(prior_end < x1 if row % 2 == 0 else prior_end > x1, where,
                     "同一行的凹口切段须按扫描方向分离。")
        _require((x1 < x2) == (row % 2 == 0), where, "凹口扫描方向必须逐行交替。")
        prior_y = y


def _island_layout(bounds, center, tool, radius, stepover, origin):
    """Expected v2 rectangular lanes from the archived inputs, with no project reader."""
    ox, oy = origin
    px, py = center[0] - ox, center[1] - oy
    # Fixed protocol padding for this audit format, not a physical safety margin.
    inset = tool + 1e-6
    left, low, right, high = (bounds[0] - ox + inset, bounds[1] - oy + inset,
                              bounds[2] - ox - inset, bounds[3] - oy - inset)
    protected = radius + inset
    _require(all(isfinite(n) for n in (left, low, right, high, px, py, protected, high - low, right - left))
             and left < px - protected < px + protected < right
             and low < py - protected < py + protected < high,
             "圆岛设置", "按刀径补偿后，外框没有完整容纳圆岛。")
    count = max(1, int(((Decimal(str(high)) - Decimal(str(low))) / Decimal(str(stepover)))
                       .to_integral_value(rounding=ROUND_CEILING)))
    _require(count < 250, "圆岛设置", "扫描行数超限。")
    lanes = []
    for row in range(count + 1):
        y = high if row == count else low + (high - low) * row / count
        dy = abs(y - py)
        spans = [(left, right)]
        if dy < protected:
            delta_sq = (protected - dy) * (protected + dy)
            _require(isfinite(delta_sq), "圆岛设置", "圆岛弦线溢出。")
            dx = sqrt(delta_sq)
            spans = [(left, px - dx), (px + dx, right)]
        if row % 2:
            spans = [(b, a) for a, b in reversed(spans)]
        lanes.extend((row, (x0, y), (x1, y)) for x0, x1 in spans)
    return lanes


def _close_binary(actual, expected):
    return abs(actual - expected) <= 2 * max(ulp(actual), ulp(expected))


def _check_island_walls(scan, bounds, origin, cutter, where):
    # A sub-ULP change to the drawing wall can disappear from the reconstructed
    # work-coordinate layout. Compare the issued segment and its drawing overlay.
    (x0, y), (x1, _) = scan
    left, bottom, right, top = map(Fraction, bounds)
    ox, oy = map(Fraction, origin)
    radius = Fraction(cutter)
    lo, hi = sorted((x0, x1))
    for low, high, lower_wall, upper_wall, offset in (
        (lo, hi, left, right, ox), (y, y, bottom, top, oy),
    ):
        a, b = Fraction(low) + offset, Fraction(high) + offset
        _require(lower_wall + radius <= a and b <= upper_wall - radius
                 and lower_wall + radius <= float(a) and float(b) <= upper_wall - radius,
                 where, "按归档图纸坐标复算，刀具超出矩形外框。")


def _check_island_distance(data, scan, center, radius, tool, where, *, island_id=None):
    fields = ("basis island_center_mm island_radius_mm cutter_radius_mm center_distance_mm "
              "required_center_distance_mm clearance_mm")
    _fields(data, fields + (" island_entity_id" if island_id is not None else ""), where)
    if island_id is not None:
        _require(data["island_entity_id"] == island_id, where, "圆岛距离对应的图元 ID 不符。")
    _require(data["basis"] == "ideal_circular_xy_cut_only"
             and _vector(data["island_center_mm"], 2, where) == tuple(map(float, center))
             and _num(data["island_radius_mm"], where) == radius
             and _num(data["cutter_radius_mm"], where) == tool, where, "声明的圆岛或刀具与归档设置不符。")
    (x0, y), (x1, _) = scan
    lo, hi = sorted((Fraction(x0), Fraction(x1)))
    cx, cy = center
    dx, dy = min(max(cx, lo), hi) - cx, Fraction(y) - cy
    required = Fraction(radius) + Fraction(tool)
    _require(dx ** 2 + dy ** 2 >= required ** 2, where, "按归档几何独立复算，刀具侵入圆岛。")
    try:
        distance, minimum = hypot(float(dx), float(dy)), float(required)
    except OverflowError as exc:
        raise WorkbenchError("INVALID_AUDIT_REPORT", f"{where}：距离超出可表示范围。") from exc
    _require(isfinite(distance) and isfinite(minimum), where, "距离超出可表示范围。")
    claimed = [_num(data[k], where) for k in ("center_distance_mm", "required_center_distance_mm", "clearance_mm")]
    expected = (distance, minimum, max(0.0, distance - minimum))
    _require(all(x >= 0 and _close_binary(x, y) for x, y in zip(claimed, expected, strict=True)),
             where, "记录的圆岛距离或余量不等于独立复算值。")


def _report_header(report, version, extra=""):
    _fields(report, "schema_version scope units document_id revision plan_hash mode work_origin_mm row_count levels"
            + extra, "报告")
    _index(report["schema_version"], version, "版本")
    _require(report["scope"] == "offline_preview_only" and report["units"] == "mm", "报告", "只接受毫米离线审核报告。")
    _require(type(report["document_id"]) is str and _DOCUMENT_ID.fullmatch(report["document_id"]), "报告", "文档 ID 无效。")
    _require(type(report["plan_hash"]) is str and _DIGEST.fullmatch(report["plan_hash"]), "报告", "预览哈希无效。")
    _require(type(report["revision"]) is int and report["revision"] >= 0, "报告", "修订号无效。")
    _require(type(report["row_count"]) is int and report["row_count"] > 0, "报告", "动作计数无效。")
    if report["row_count"] > MAX_REPORT_ROWS:
        raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告动作超过上限。")
    return _vector(report["work_origin_mm"], 2, "工件原点")


def _validate_circle_island_report(report):
    origin = _report_header(report, CIRCLE_ISLAND_REPORT_VERSION, " circle_island_setup")
    _require(report["mode"] == PLAIN_RECTANGLE_MODE, "报告", "版本 2 仅允许矩形单圆岛。")
    setup = report["circle_island_setup"]
    label = "circle_island_setup"
    _fields(setup, "boundary_entity_id island_entity_id boundary_drawing_bounds_mm island_center_drawing_mm "
                    "island_radius_mm tool_diameter_mm stepover_mm stock_bounds_mm safety_z_mm", label)
    border, island = setup["boundary_entity_id"], setup["island_entity_id"]
    _require(type(border) is str and border and type(island) is str and island and border != island,
             label, "外框和圆岛需要两个不同的图元 ID。")
    original_bounds = _vector(setup["boundary_drawing_bounds_mm"], 4, label)
    original_center = _vector(setup["island_center_drawing_mm"], 2, label)
    stock = _vector(setup["stock_bounds_mm"], 4, label)
    radius, diameter, step, safe = (_num(setup[key], label) for key in (
        "island_radius_mm", "tool_diameter_mm", "stepover_mm", "safety_z_mm",
    ))
    _require(radius > EPSILON and EPSILON < diameter <= 1_000_000 and EPSILON < step <= diameter
             and EPSILON < safe <= 1_000_000 and stock[0] < stock[2] and stock[1] < stock[3],
             label, "圆岛、刀径、步距、毛坯或虚拟安全高度无效。")
    cutter = diameter / 2
    lanes = _island_layout(original_bounds, original_center, cutter, radius, step, origin)
    center = tuple(Fraction(p) - Fraction(q) for p, q in zip(original_center, origin, strict=True))
    levels = report["levels"]
    _require(type(levels) is list and 1 <= len(levels) <= 100, "报告", "深度层数无效。")
    prior_z, previous, row_count, reference = 0, None, 0, None
    for i, level in enumerate(levels):
        where = f"levels[{i}]"
        _fields(level, "level_index z_mm paths", where)
        _index(level["level_index"], i, where)
        z = _num(level["z_mm"], where)
        _require(z < prior_z, where, "深度层必须从零以下按顺序递深。")
        prior_z = z
        paths = level["paths"]
        _require(type(paths) is list and len(paths) == len(lanes), where, "与归档设置复算的扫描段数量不同。")
        xy = []
        for j, (path, (row, start, end)) in enumerate(zip(paths, lanes, strict=True)):
            at = f"{where}.paths[{j}]"
            _require(type(path) is dict and type(path.get("rows")) is list, at, "缺少动作列表。")
            row_count += len(path["rows"])
            if row_count > MAX_REPORT_ROWS:
                raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告动作超过上限。")
            previous, _, scan = _read_path(path, j, PLAIN_RECTANGLE_MODE, z, previous, safe, at,
                                          circle_island=True)
            _index(path["scan_row"], row, at)
            _require(path["entity_id"] == border and path["island_entity_id"] == island, at, "外框或圆岛 ID 不符。")
            sweep = path["stock_sweep"]
            _require(tuple(sweep["stock_bounds_mm"]) == stock and sweep["cutter_radius_mm"] == cutter,
                     at, "毛坯或刀径与归档设置不符。")
            a, b = scan
            _require((a[0] < b[0]) == (row % 2 == 0)
                     and all(_close_binary(x, y) for x, y in zip((*a, *b), (*start, *end), strict=True)),
                     at, "横向扫描分段、端点或行序与归档设置不符。")
            _check_island_distance(path["island_clearance"], scan, center, radius, cutter, at)
            _check_island_walls(scan, original_bounds, origin, cutter, at)
            xy.append((row, a, b))
        if reference is None:
            reference = xy
        _require(xy == reference, where, "所有深度层必须有完全相同的 XY 分段和次序。")
    _index(report["row_count"], row_count, "报告动作计数")
    return {"schema_version": CIRCLE_ISLAND_REPORT_VERSION, "scope": report["scope"], "units": report["units"],
            "mode": PLAIN_RECTANGLE_MODE, "audit_profile": "rectangle_single_circle_island",
            "plan_hash": report["plan_hash"], "row_count": row_count, "level_count": len(levels),
            "path_count": len(levels) * len(lanes)}


def _two_island_lanes(bounds, circles, cutter, step, origin):
    """Independently derive v3 lanes in the archived workpiece coordinates."""
    label = "双圆岛设置"
    ox, oy = origin
    inset = cutter + 1e-6  # v3 layout convention, not a real machine allowance
    left, bottom = bounds[0] - ox + inset, bounds[1] - oy + inset
    right, top = bounds[2] - ox - inset, bounds[3] - oy - inset
    width, height = right - left, top - bottom
    _require(all(isfinite(n) for n in (left, bottom, right, top, width, height))
             and width > EPSILON and height > EPSILON, label, "外框内缩后没有可用范围。")
    disks = [(cx - ox, cy - oy, radius + inset) for (cx, cy), radius in circles]
    _require(all(all(isfinite(n) for n in (cx, cy, r))
                 and left + EPSILON < cx - r < cx + r < right - EPSILON
                 and bottom + EPSILON < cy - r < cy + r < top - EPSILON
                 for cx, cy, r in disks), label, "外框不能完整容纳两个圆岛。")
    ((x1, y1, r1), (x2, y2, r2)) = disks
    _require(hypot(x1 - x2, y1 - y2) > r1 + r2 + EPSILON, label, "两圆岛之间的间距不足。")
    intervals = max(1, int(((Decimal(str(top)) - Decimal(str(bottom))) / Decimal(str(step)))
                           .to_integral_value(rounding=ROUND_CEILING)))
    _require(intervals < 250, label, "扫描行数超限。")
    lanes = []
    for row in range(intervals + 1):
        y = top if row == intervals else bottom + height * row / intervals
        gaps = []
        for cx, cy, radius in disks:
            dy = abs(y - cy)
            if dy < radius:
                squared = (radius - dy) * (radius + dy)
                _require(isfinite(squared), label, "圆岛弦线溢出。")
                dx = sqrt(squared)
                gaps.append((cx - dx, cx + dx))
        spans = []
        cursor = left
        for start, end in sorted(gaps):
            _require(cursor < start <= end < right, label, "圆岛行内缺口重叠或越过外框。")
            spans.append((cursor, start))
            cursor = end
        spans.append((cursor, right))
        if row % 2:
            spans = [(b, a) for a, b in reversed(spans)]
        _require(all(abs(b - a) > EPSILON for a, b in spans), label, "存在过短或不可分辨的切段。")
        lanes.extend((row, (a, y), (b, y)) for a, b in spans)
    return lanes


def _validate_two_islands_report(report):
    origin = _report_header(report, TWO_ISLAND_REPORT_VERSION, " two_circle_islands_setup")
    _require(report["mode"] == PLAIN_RECTANGLE_MODE, "报告", "版本 3 仅允许矩形双圆岛。")
    label = "two_circle_islands_setup"
    setup = report[label]
    _fields(setup, "boundary_entity_id boundary_drawing_bounds_mm islands "
                   "tool_diameter_mm stepover_mm stock_bounds_mm safety_z_mm", label)
    boundary = setup["boundary_entity_id"]
    _require(type(boundary) is str and boundary, label, "外框图元 ID 无效。")
    items = setup["islands"]
    _require(type(items) is list and len(items) == 2, label, "需要恰好两个独立圆岛。")
    ids, circles = [], []
    for i, circle in enumerate(items):
        where = f"{label}.islands[{i}]"
        _fields(circle, "island_entity_id island_center_drawing_mm island_radius_mm", where)
        island_id = circle["island_entity_id"]
        radius = _num(circle["island_radius_mm"], where)
        xy = _vector(circle["island_center_drawing_mm"], 2, where)
        _require(type(island_id) is str and island_id and island_id != boundary and radius > EPSILON,
                 where, "圆岛 ID 或半径无效。")
        ids.append(island_id)
        circles.append((xy, radius))
    _require(ids[0] < ids[1], label, "圆岛 ID 不得重复，必须稳定排序。")
    bounds = _vector(setup["boundary_drawing_bounds_mm"], 4, label)
    stock = _vector(setup["stock_bounds_mm"], 4, label)
    dia, step, safe = (_num(setup[k], label) for k in ("tool_diameter_mm", "stepover_mm", "safety_z_mm"))
    _require(EPSILON < dia <= 1_000_000 and EPSILON < step <= dia and EPSILON < safe <= 1_000_000
             and stock[0] < stock[2] and stock[1] < stock[3], label, "刀径、步距、毛坯或虚拟安全高度无效。")
    cutter = dia / 2
    lanes = _two_island_lanes(bounds, circles, cutter, step, origin)
    exact = [(tuple(Fraction(x) - Fraction(o) for x, o in zip(c, origin, strict=True)), r) for c, r in circles]
    levels = report["levels"]
    _require(type(levels) is list and 1 <= len(levels) <= 100, "报告", "深度层数无效。")
    previous, previous_z, reference, rows = None, 0, None, 0
    for i, level in enumerate(levels):
        where = f"levels[{i}]"
        _fields(level, "level_index z_mm paths", where)
        _index(level["level_index"], i, where)
        z = _num(level["z_mm"], where)
        _require(z < previous_z, where, "深度必须从零以下按顺序递深。")
        previous_z = z
        paths = level["paths"]
        _require(type(paths) is list and len(paths) == len(lanes), where, "双圆岛分段数量不符。")
        signature = []
        for j, (path, (row, expected_a, expected_b)) in enumerate(zip(paths, lanes, strict=True)):
            at = f"{where}.paths[{j}]"
            _require(type(path) is dict and type(path.get("rows")) is list, at, "缺少动作列表。")
            rows += len(path["rows"])
            if rows > MAX_REPORT_ROWS:
                raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告动作超过上限。")
            previous, _, scan = _read_path(path, j, PLAIN_RECTANGLE_MODE, z, previous, safe, at, two_islands=True)
            _index(path["scan_row"], row, at)
            _require(path["entity_id"] == boundary and path["island_entity_ids"] == ids,
                     at, "双圆岛或矩形外框的 ID 不符。")
            sweep = path["stock_sweep"]
            _require(tuple(sweep["stock_bounds_mm"]) == stock and sweep["cutter_radius_mm"] == cutter,
                     at, "毛坯或刀径不符。")
            clearances = path["island_clearances"]
            _require(type(clearances) is list and len(clearances) == 2, at, "每段须独立记录两岛余量。")
            for k, (claim, (point, radius), island_id) in enumerate(zip(clearances, exact, ids, strict=True)):
                _check_island_distance(claim, scan, point, radius, cutter, f"{at}.island_clearances[{k}]",
                                       island_id=island_id)
            a, b = scan
            _require((a[0] < b[0]) == (row % 2 == 0)
                     and all(_close_binary(x, y) for x, y in zip((*a, *b), (*expected_a, *expected_b), strict=True)),
                     at, "复算的行组、方向或分段端点与归档不符。")
            _check_island_walls(scan, bounds, origin, cutter, at)
            signature.append((row, a, b))
        if reference is None:
            reference = signature
        _require(signature == reference, where, "各深度必须有完全相同的 XY 分段及顺序。")
    _index(report["row_count"], rows, "报告动作计数")
    return {"schema_version": TWO_ISLAND_REPORT_VERSION, "scope": report["scope"], "units": report["units"],
            "mode": PLAIN_RECTANGLE_MODE, "audit_profile": "rectangle_two_circle_islands",
            "plan_hash": report["plan_hash"], "row_count": rows, "level_count": len(levels),
            "path_count": len(lanes) * len(levels)}


def validate_report(report) -> dict:
    """Validate structure and internal consistency, not the absent source or physical safety."""
    if type(report) is dict and type(report.get("schema_version")) is int:
        if report["schema_version"] == CIRCLE_ISLAND_REPORT_VERSION:
            return _validate_circle_island_report(report)
        if report["schema_version"] == TWO_ISLAND_REPORT_VERSION:
            return _validate_two_islands_report(report)
    _report_header(report, 1)
    mode = report["mode"]
    _require(mode in AUDIT_MODES, "报告", "刀路模式无效。")
    scanning = mode in SCAN_AUDIT_MODES
    drilling = mode == DRILL_MODE
    rectangle = mode == PLAIN_RECTANGLE_MODE
    circular = mode == PLAIN_ROUND_MODE
    scan_name = {PLAIN_RECTANGLE_MODE: "矩形扫描", PLAIN_ROUND_MODE: "圆形扫描"}.get(mode, "凹口")
    boundary, stock = None, None
    levels = report["levels"]
    _require(type(levels) is list and levels, "报告", "缺少深度层。")
    rows, path_count = 0, 0
    signature = None
    on_line_reference_arcs = []
    previous, safe_z, prior_z = None, None, 0
    for level_index, level in enumerate(levels):
        label = f"levels[{level_index}]"
        _fields(level, "level_index z_mm paths", label)
        _index(level["level_index"], level_index, label)
        z = _num(level["z_mm"], label)
        _require(z < prior_z, label, "深度层必须从零以下按顺序递深。")
        prior_z = z
        paths = level["paths"]
        _require(type(paths) is list and paths, label, "该层缺少路径。")
        if rectangle:
            _require(len(paths) >= 2, label, "无岛矩形每层至少需要两条横向扫描行。")
        entries = []
        x_interval, prior_y = None, None
        seen = set()
        seen_holes = set()
        for path_index, path in enumerate(paths):
            where = f"{label}.paths[{path_index}]"
            _require(type(path) is dict and type(path.get("rows")) is list, where, "缺少动作列表。")
            rows += len(path["rows"])
            if rows > MAX_REPORT_ROWS:
                raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告动作超过上限。")
            if drilling:
                previous, safe_z, hole = _read_drill_path(path, path_index, z, previous, safe_z, where)
            else:
                previous, safe_z, scan = _read_path(path, path_index, mode, z, previous, safe_z, where)
            identifier = path["entity_id"]
            # Compare cut ordinals only. Later levels may start with a travel.
            arcs = ()
            if mode == "closed_profile":
                cuts = (row for row in path["rows"] if row["motion"] == "cut")
                arcs = tuple((i, row["start_mm"][:2], row["end_mm"][:2], row["center_mm"][:2],
                              row["radius_mm"], row["sweep_deg"])
                             for i, row in enumerate(cuts) if row["geometry"] == "arc")
            entry = (identifier, path["role"], path["closed"], path["side"], arcs)
            if scanning:
                sweep = path["stock_sweep"]
                current_stock = (tuple(sweep["stock_bounds_mm"]), sweep["cutter_radius_mm"])
                if boundary is None:
                    boundary, stock = identifier, current_stock
                _require(identifier == boundary, where, f"{scan_name}各段必须来自同一边界图元。")
                _require(current_stock == stock, where, "报告的毛坯或刀径不一致。")
                if rectangle or circular:
                    # This is a structural check, not proof of the absent source boundary or islands.
                    a, b = scan
                    if rectangle:
                        extent = (min(a[0], b[0]), max(a[0], b[0]))
                        if x_interval is None:
                            x_interval = extent
                        _require(extent == x_interval, where, "矩形扫描行的 X 范围不一致。")
                    _require(prior_y is None or a[1] > prior_y, where, f"{scan_name}必须每行一段且 Y 严格递增。")
                    _require((a[0] < b[0]) == (path_index % 2 == 0), where, f"{scan_name}行方向未按顺序交替。")
                    prior_y = a[1]
                else:
                    unordered = tuple(sorted(scan))
                    _require(unordered not in seen, where, "同一深度层重复凹口切段。")
                    seen.add(unordered)
                entry += (scan,)
            else:
                _require(identifier not in seen, where, "同一深度层重复图元路径。")
                seen.add(identifier)
                if drilling:
                    sweep = path["stock_sweep"]
                    current_stock = (tuple(sweep["stock_bounds_mm"]), sweep["cutter_radius_mm"])
                    if stock is None:
                        stock = current_stock
                    _require(current_stock == stock, where, "报告的毛坯或刀径不一致。")
                    _require(hole not in seen_holes, where, "同一深度层重复孔心。")
                    seen_holes.add(hole)
                    entry += (hole,)
            if mode == "on_line":
                arcs = _arc_positions(path)
                if level_index == 0:
                    on_line_reference_arcs.append({i: geometry for i, (_, geometry) in arcs.items()})
                elif path_index < len(on_line_reference_arcs):
                    first = on_line_reference_arcs[path_index]
                    for i, (row_index, geometry) in arcs.items():
                        _require(geometry == first.get(i), f"{where}.rows[{row_index}]",
                                 "圆弧的 XY 几何或方向与第一层不一致。")
                    _require(arcs.keys() == first.keys(), where, "与第一层相比缺少圆弧段。")
            entries.append(entry)
            path_count += 1
        if signature is None:
            if drilling:
                # Subsequent layers must repeat the same XY signature exactly.
                _require(not _has_duplicate_centers(seen_holes), label, "同一深度层重复孔心。")
            elif circular:
                _check_round_scan([entry[-1] for entry in entries], label)
            elif mode in CUTOUT_AUDIT_MODES:
                _check_cutout_scan([entry[-1] for entry in entries], mode, label)
            signature = entries
        _require(entries == signature, label, "切段坐标、方向或顺序与第一层不一致。" if scanning else
                 "孔心、图元或顺序与第一层不一致。" if drilling else "路径顺序、角色或圆弧与第一层不一致。")
    _index(report["row_count"], rows, "报告动作计数")
    return {"schema_version": 1, "scope": report["scope"], "units": report["units"],
            "mode": mode, "plan_hash": report["plan_hash"], "row_count": rows,
            "level_count": len(levels), "path_count": path_count}


def _parse_report_json(raw: bytes) -> object:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_parse_pairs, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise WorkbenchError("INVALID_AUDIT_REPORT", "不是有效的 UTF-8 JSON 审核报告。") from exc


def verify_report(path: Path, expected_sha256: str | None = None) -> dict:
    """Read only; a missing digest never implies integrity or machining validity."""
    validate_cam_audit_filename(path)
    if expected_sha256 is not None and (not isinstance(expected_sha256, str)
                                        or not _DIGEST.fullmatch(expected_sha256)):
        raise WorkbenchError("INVALID_ARGUMENT", "SHA-256 应为完整的 64 位十六进制字符串。")
    if not path.is_file():
        raise WorkbenchError("FILE_NOT_FOUND", f"找不到审核报告 {path.name}。")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_AUDIT_REPORT_BYTES + 1)
    except OSError as exc:
        raise WorkbenchError("IO_ERROR", f"无法读取审核报告 {path.name}。") from exc
    if len(raw) > MAX_AUDIT_REPORT_BYTES:
        raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告文件超过 8 MiB。")
    summary = validate_report(_parse_report_json(raw))
    digest = sha256(raw).hexdigest()
    matches = None if expected_sha256 is None else expected_sha256.lower() == digest
    if summary["schema_version"] in (CIRCLE_ISLAND_REPORT_VERSION, TWO_ISLAND_REPORT_VERSION) and matches is False:
        raise WorkbenchError("AUDIT_REPORT_SHA_MISMATCH", "圆岛审核报告与提供的可信 SHA-256 不符。")
    return {**summary, "bytes_read": len(raw), "sha256": digest, "sha256_matches": matches}
