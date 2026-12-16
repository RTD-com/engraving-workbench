"""Offline exact evidence: original slanted convex LINE rim and one native round keepout."""

from fractions import Fraction as F
from itertools import zip_longest
from math import ceil

from . import cam, convex_line_contour_toolpath as source, pocket, pocket_slanted, pocket_split_convex as rim
from . import toolpath_model, toolpath_preview
from .document import WorkbenchError
from .geometry import Circle, Line, bounds_of

MODE = "split_convex_line_round_island_pocket"
SCOPE = "offline_split_convex_line_round_island_toolpath"
VERIFICATION = "exact_split_convex_halfplanes_and_finite_round_island_clearance"
_PRECISION = "SPLIT_CONVEX_ROUND_ISLAND_PRECISION"
_WITNESS_FIELDS = (
    "verification", "scanline_axis", "cutter_clearance_proof", "corridor_proof",
    "outer_geometry_hash", "outer_winding", "island_geometry_hash", "island",
    "inward_margin_mm", "xy_encoding_error_limit_mm", "row_count", "span_count_per_layer",
    "depths_mm", "scan_spans", "both_sides_of_original_island_scan_rows",
    "coverage_verified", "residual_material_possible", "machine_ready", "toolpath_exportable", "writes_files",
)


def witness_digest(edges, report):
    """Bind the same geometry evidence whether reading its core or its packaged report."""
    return cam.canonical_digest({"scope": SCOPE, "edges": edges, **{key: report[key] for key in _WITNESS_FIELDS}})


def source_binding(edges, roles, island_id, witness_hash):
    return {"scope": SCOPE, "source_edges": edges, "source_roles": roles, "island_id": island_id,
            "scan_witness_hash": witness_hash}


def normalize(spec, setup):
    if type(spec) is not dict or spec.get("mode") != MODE:
        raise WorkbenchError("INVALID_ARGUMENT", "须明确选择原 LINE 斜凸外域与一个圆岛的离线清料。")
    parameters, declared = rim.normalize(spec | {"mode": rim.MODE}, setup)
    return parameters | {"mode": MODE}, declared


def _fits(center, planes, radius):
    """Compare the whole disk to every inward supporting line without sqrt or epsilon."""
    x, y = center
    for nx, ny, k, length_sq in planes:
        inward = nx*x + ny*y - k
        if inward <= 0 or inward**2 <= radius**2 * length_sq:
            return False
    return True


def require_original_disk(center, planes, radius):
    """The entire original closed disk must be inside the original open rim."""
    if not _fits(center, planes, radius):
        raise WorkbenchError("POCKET_ISLAND_OUTSIDE", "整个原圆岛须严格位于原斜凸外边内，不可相切或越界。")


def _cut_intervals(y, left, right, center, protected_radius):
    cx, cy = center
    chord_sq = protected_radius**2 - (y-cy)**2
    if chord_sq < 0:
        return ((left, right, "whole"),)
    if chord_sq == 0:
        raise WorkbenchError(_PRECISION, "扫描行与保守圆缓冲相切；不猜导入方向或省略切段。")
    # Using the upper exact rational root bound rejects no protected part
    # of the disk. It is not a square bounding-box subtraction.
    reach = source._sqrt(chord_sq)[1]
    first, last = cx - reach, cx + reach
    if min(first-left, right-last) <= source._MIN_FEATURE:
        raise WorkbenchError("POCKET_CLEARANCE", "圆岛左右的实扫切段不能完整且稳定地表示。")
    return (left, first, "left_of_island"), (last, right, "right_of_island")


def _positions(a, b):
    return ((tuple(map(F, a.work)), tuple(map(F, b.work))),
            (a.roundtrip, b.roundtrip), (a.reprojected, b.reprojected))


def _verify_span(frames, planes, centers, stock, radius, protected_radius):
    for a, b in frames:
        if a[1] != b[1] or b[0]-a[0] <= source._MIN_FEATURE:
            raise WorkbenchError(_PRECISION, "实际或来回扫描段变形、反向或塌缩。")
        if not all(rim._inside_stock(point, stock) for point in (a, b)):
            raise WorkbenchError("OUT_OF_BOUNDS", "实际或来回扫描段超出声明的毛坯。")
        for support in planes:
            for point in (a, b):
                # Convex inward distance is affine along the entire span.
                if not _fits(point, support, radius):
                    raise WorkbenchError(_PRECISION, "整条有限扫描段不能严格避让原斜凸外边。")
        for center in centers:
            # Exact nearest point on the finite cutter-center segment.
            if pocket_slanted._point_segment_sq(center, a, b) <= protected_radius**2:
                raise WorkbenchError(_PRECISION, "整条有限扫描段不能严格避让原圆岛。")


def _rim_limits(inward, x, y, ordered):
    limits = [{"kind": "outer_edge", "edge_index": i, "entity_id": entity_id, "reverse": reverse}
              for i, ((nx, ny, k), (entity_id, reverse)) in enumerate(zip(inward, ordered, strict=True))
              if nx*x + ny*y == k]
    if not limits:
        raise WorkbenchError(_PRECISION, "实际扫描端未能绑定限制它的原外边。")
    return limits


def preview(entities, ordered, island, parameters):
    if type(island.geometry) is not Circle:
        raise WorkbenchError("POCKET_ISLAND_TYPE", "唯一明确保留岛必须为原生 CIRCLE，不接受近似或外包框。")
    exact, represented, reprojected, sign, origin, stock, radius, budget = rim._checked_rim(entities, ordered, parameters)
    if not source._convex(reprojected, sign):
        raise WorkbenchError(_PRECISION, "往返图纸后的原边失去严格凸性。")
    planes = tuple(rim._planes(frame, sign) for frame in (exact, represented, reprojected))
    drawing_center = tuple(map(F, island.geometry.center))
    center = source._sub(drawing_center, origin)
    circle_radius = F(island.geometry.radius)
    if circle_radius <= source._MIN_FEATURE:
        raise WorkbenchError(_PRECISION, "原圆岛低于可核最小半径。")
    anchor = source._position(source._point_box(center), origin, budget, original=drawing_center)
    centers = (center, tuple(map(F, anchor.work)), anchor.reprojected)
    reserve = F(pocket._CLEARANCE_MM)
    inset = radius + reserve
    protected = circle_radius + radius
    # Preserve a positive corridor around the *whole* island, not merely
    # on the discrete scan rows. Test actual source contact separately.
    require_original_disk(center, planes[0], circle_radius)
    if not all(_fits(c, support, circle_radius + 2*inset) for c in centers for support in planes):
        raise WorkbenchError("POCKET_CLEARANCE", "圆岛到外边的净距须严格大于刀径及两侧保守余量。")

    # Same underlying inward convex grid as the native no-island mode.
    inward, vertices = rim._inner(exact, planes[0], inset, sign)
    low, bottom, high, top = source._extent([source._point_box(p) for p in vertices])
    stepover = F(parameters["stepover_mm"])
    spacing_limit = stepover - 2*budget
    if spacing_limit <= 0 or top-bottom <= source._MIN_FEATURE:
        raise WorkbenchError(_PRECISION, "不能保留正的扫描范围或步距。")
    rows = ceil((top-bottom)/spacing_limit)
    if not 1 <= rows <= pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"原 LINE 斜凸外域与圆岛最多生成 {pocket.MAX_SCAN_ROWS} 条扫描行。")

    coords, spans, split_rows = [], [], []
    last_y = None
    island_limit = [{"kind": "island", "entity_id": island.id}]
    for row in range(rows):
        y = bottom + (top-bottom)*F(2*row+1, 2*rows)
        left, right = pocket._convex_scan_interval(inward, low, high, y, F(0))
        if right-left <= source._MIN_FEATURE:
            raise WorkbenchError("POCKET_CLEARANCE", "最外层扫描行没有可表示的净长度。")
        parts = _cut_intervals(y, left, right, center, circle_radius+inset)
        outer_left = _rim_limits(inward, left, y, ordered)
        outer_right = _rim_limits(inward, right, y, ordered)
        row_y = None
        for x0, x1, side in (parts if row % 2 == 0 else reversed(parts)):
            begin = source._position(source._point_box((x0, y)), origin, budget)
            end = source._position(source._point_box((x1, y)), origin, budget)
            frames = _positions(begin, end)
            _verify_span(frames, planes, centers, stock, radius, protected)
            actual_y = tuple(frame[0][1] for frame in frames)
            if row_y is not None and actual_y != row_y:
                raise WorkbenchError(_PRECISION, "同一清料行的两段未保留相同的实际 Y。")
            row_y = actual_y
            start_limit = outer_left if x0 == left else island_limit
            finish_limit = outer_right if x1 == right else island_limit
            start, finish = begin.work, end.work
            if row % 2:
                start, finish = finish, start
                start_limit, finish_limit = finish_limit, start_limit
            line = Line(start, finish)
            coords.append(({"entity_id": ordered[0][0], "role": "pocket_scan", "closed": False,
                            "nesting_depth": None, "scan_row": row}, line, "keep_island", bounds_of(line)))
            spans.append({"path_index": len(spans), "scan_row": row, "fragment": side, "start_work_xy_mm": list(start),
                          "end_work_xy_mm": list(finish), "start_limits": start_limit, "end_limits": finish_limit})
        if last_y is not None and any(not 0 < a-b <= stepover for a, b in zip(row_y, last_y, strict=True)):
            raise WorkbenchError(_PRECISION, "实际或往返图纸的相邻扫描步距超限。")
        last_y = row_y
        if len(parts) == 2 and all(abs(value-c[1]) < circle_radius for value in row_y for c in centers):
            split_rows.append(row)
    if not split_rows:
        raise WorkbenchError("POCKET_CLEARANCE", "没有真实扫描行横过原圆岛投影且两侧均有可核切段；请明确重选步距。")

    depths = tuple(toolpath_preview.split_contour_depths(parameters, precision_code=_PRECISION, label="原 LINE 圆岛区域"))
    result = cam._finish_preview(coords, parameters, VERIFICATION, depths=depths)
    evidence = {
        "verification": VERIFICATION, "scanline_axis": "work_x",
        "cutter_clearance_proof": "strict_inward_halfplanes_and_original_finite_segment_circle_distance",
        "corridor_proof": "entire_protected_disk_strictly_inside_inset_halfplanes",
        "outer_geometry_hash": cam.geometry_fingerprint(entities),
        "outer_winding": "counterclockwise" if sign > 0 else "clockwise",
        "island_geometry_hash": cam.geometry_fingerprint([island]),
        "island": {"entity_id": island.id, "type": "CIRCLE", "drawing_center_mm": list(island.geometry.center),
                   "work_center_mm": list(anchor.work), "radius_mm": island.geometry.radius},
        "inward_margin_mm": float(reserve), "xy_encoding_error_limit_mm": source._directed(budget, True),
        "row_count": rows, "span_count_per_layer": len(spans), "depths_mm": list(depths), "scan_spans": spans,
        "both_sides_of_original_island_scan_rows": split_rows,
        "coverage_verified": False, "residual_material_possible": True, "machine_ready": False,
        "toolpath_exportable": False, "writes_files": False,
    }
    return result, evidence


def verify_packaged(operation, evidence, source_ids, safety_z):
    """The published S14 action chain must preserve all certified finite spans."""
    spans, depths = evidence["scan_spans"], evidence["depths_mm"]
    if (type(operation) is not toolpath_model.PathOperation or not spans or not depths
            or operation.source.entity_ids != tuple(source_ids)):
        raise WorkbenchError("INVALID_TOOLPATH", "本次圆岛模型没有绑定全部原来源与扫描证据。")

    def expected():
        previous = None
        for layer, depth in enumerate(depths):
            for path_index, span in enumerate(spans):
                start, end = span["start_work_xy_mm"], span["end_work_xy_mm"]
                ref = (layer, path_index)
                if previous is not None and start != previous:
                    yield "connect", (*previous, safety_z), (*start, safety_z), ref
                yield "approach", (*start, safety_z), (*start, depth), ref
                yield "cut", (*start, depth), (*end, depth), ref
                yield "retract", (*end, depth), (*end, safety_z), ref
                previous = end

    for item, segment in zip_longest(operation.steps, expected()):
        if (type(item) is not toolpath_model.Motion or item.arc is not None or item.entity_id != source_ids[0]
                or item.path_closed is not False or (item.motion, item.start, item.end, item.path_ref) != segment):
            raise WorkbenchError("INVALID_TOOLPATH", "实际切段、逐层来源、进退或虚拟安全动作不属于本次圆岛证据。")
