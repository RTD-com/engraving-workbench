"""One conservative no-island raster bound by the actual ordered original LINEs."""

from fractions import Fraction as F
from math import ceil

from . import cam, convex_line_contour_toolpath as source, machining_setup, pocket, toolpath_preview
from .document import WorkbenchError
from .geometry import Line, bounds_of

MODE = "convex_pocket"
SCOPE = "offline_split_convex_line_region_toolpath"
VERIFICATION = "exact_rational_split_convex_plane_clearance"
_PRECISION = "SPLIT_CONVEX_POCKET_PRECISION"
_SETTINGS = {"mode", "work_origin_mm", "tool_diameter_mm", "stepover_mm", "depth_mm",
             "max_stepdown_mm", "safety_z_mm", "stock_bounds_mm"}


def normalize(spec, setup):
    if (type(spec) is not dict or spec.get("mode") != MODE or not _SETTINGS <= spec.keys()
            or set(spec) - _SETTINGS - {"compensation"}):
        raise WorkbenchError("INVALID_ARGUMENT", "须完整声明无岛凸外域的步距、工件坐标、刀具、层深及安全 Z。")
    parameters = cam.parameters(spec)
    try:
        declared = machining_setup.normalize(setup, parameters, allow_offline_trial=True)
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_MACHINING_SETUP", str(error)) from error
    if declared["tool"]["kind"] != "flat_end":
        raise WorkbenchError("UNSUPPORTED_TOOLPATH_TOOL", "分散原线凸外域仅支持声明的平底刀。")
    if parameters["depth_mm"] >= declared["stock"]["thickness_mm"]:
        raise WorkbenchError("INVALID_CONTOUR_DEPTH", "无岛清料深度必须小于声明料厚，不允许切穿。")
    return parameters, declared


def _planes(points, sign):
    """Unnormalised inward lines keep signs and distances comparable exactly."""
    result = []
    for a, b in source._pairs(points):
        dx, dy = source._sub(b, a)
        normal = (-sign*dy, sign*dx)
        result.append((*normal, source._dot(normal, a), source._dot(normal, normal)))
    return tuple(result)


def _inner(points, planes, required, sign):
    inward = tuple((x, y, k + required*source._sqrt(length2)[1]) for x, y, k, length2 in planes)
    clipped = pocket._clip_inward(list(points), inward, F(0))
    # Exact clipping can emit the same edge endpoint twice. Remove only adjacent
    # identical representations, never merge a narrow but spatially real side.
    vertices = tuple(vertex for i, vertex in enumerate(clipped) if vertex != clipped[i-1])
    if len(vertices) != len(points) or not source._convex(vertices, sign):
        raise WorkbenchError("OFFSET_COLLAPSE", "刀具内移后外域不能保留所有真实原边及严格凸性。")
    for nx, ny, k in inward:
        touching = [q for q in vertices if nx*q[0] + ny*q[1] == k]
        if len(touching) != 2:
            raise WorkbenchError("OFFSET_COLLAPSE", "刀具内移后至少一条原边消失或夹角塌缩。")
        difference = source._sub(*touching)
        if source._dot(difference, difference) <= source._MIN_FEATURE**2:
            raise WorkbenchError("OFFSET_COLLAPSE", "内移外域留下不可核的短边。")
    return inward, vertices


def _inside_stock(point, stock):
    x, y = point
    return stock[0] <= x <= stock[2] and stock[1] <= y <= stock[3]


def _require_clear(point, planes, radius_sq):
    x, y = point
    for nx, ny, k, length2 in planes:
        distance = nx*x + ny*y - k
        if distance <= 0 or distance*distance <= radius_sq*length2:
            raise WorkbenchError(_PRECISION, "实际扫描段不能严格保留原边的刀具半径净距。")


def _checked_rim(entities, ordered, parameters):
    """Preserve original native edges in the canonical and represented work frames."""
    drawing, directions, sign = source._outline(entities, ordered)
    origin = tuple(map(F, parameters["work_origin_mm"]))
    exact = tuple(source._sub(p, origin) for p in drawing)
    stock = tuple(map(F, parameters["stock_bounds_mm"]))
    radius = F(parameters["tool_diameter_mm"])/2
    if radius <= source._MIN_FEATURE:
        raise WorkbenchError(_PRECISION, "刀具半径低于可核最小尺寸。")
    budget = min(source._MAX_ERROR, radius / 1_000_000)
    anchors = tuple(source._position(source._point_box(p), origin, budget, original=d)
                    for p, d in zip(exact, drawing, strict=True))
    represented = tuple(tuple(map(F, p.work)) for p in anchors)
    reprojected = tuple(p.reprojected for p in anchors)
    if not source._convex(represented, sign):
        raise WorkbenchError(_PRECISION, "原线回到实际工件坐标时失去严格凸性。")
    for (a, b), vector in zip(source._pairs(anchors), directions, strict=True):
        source._directions_match(a, b, vector)
    if any(not _inside_stock(q, stock) for frame in (exact, represented, reprojected) for q in frame):
        raise WorkbenchError("OUT_OF_BOUNDS", "原闭合外域在精确或实际工件坐标超出声明的毛坯。")
    return exact, represented, reprojected, sign, origin, stock, radius, budget


def preview(entities, ordered, parameters):
    exact, represented, _, sign, origin, stock, radius, budget = _checked_rim(entities, ordered, parameters)
    radius_sq = radius**2
    reserve = F(pocket._CLEARANCE_MM)
    planes = _planes(exact, sign)
    represented_planes = _planes(represented, sign)
    # The original drawing roundtrip must exactly retain the original LINE anchors.
    # Check rounded work coordinates against their represented rim as well as the
    # original exact rim. Reprojected cutter points never receive a weaker guard.
    inward, vertices = _inner(exact, planes, radius + reserve, sign)
    low, bottom, high, top = source._extent([source._point_box(p) for p in vertices])
    stepover = F(parameters["stepover_mm"])
    row_spacing_limit = stepover - 2*budget
    if not row_spacing_limit > 0 or top-bottom <= source._MIN_FEATURE:
        raise WorkbenchError(_PRECISION, "不能保留正的扫描范围或步距。")
    count = ceil((top-bottom)/row_spacing_limit)
    if count > pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"分散原线凸外域最多生成 {pocket.MAX_SCAN_ROWS} 条扫描行。")
    last_y, coords, bindings = None, [], []
    for i in range(count):
        y = bottom + (top-bottom)*F(2*i+1, 2*count)
        left, right = pocket._convex_scan_interval(inward, low, high, y, F(0))
        if right-left <= source._MIN_FEATURE:
            raise WorkbenchError("POCKET_CLEARANCE", "最外层扫描行在内移边界间没有可表示的净长度。")
        points = tuple(source._position(source._point_box((x, y)), origin, budget) for x in (left, right))
        frames = (tuple(tuple(map(F, p.work)) for p in points),
                  tuple(p.roundtrip for p in points), tuple(p.reprojected for p in points))
        actual_y = tuple(frame[0][1] for frame in frames)
        if last_y is not None and any(not 0 < a-b <= stepover for a, b in zip(actual_y, last_y, strict=True)):
            raise WorkbenchError(_PRECISION, "实际或往返图纸的相邻扫描步距超限。")
        last_y = actual_y
        for a, b in frames:
            if a[1] != b[1] or b[0]-a[0] <= source._MIN_FEATURE:
                raise WorkbenchError(_PRECISION, "扫描段在实际或来回坐标中变形或塌缩。")
            for point in (a, b):
                if not _inside_stock(point, stock):
                    raise WorkbenchError("OUT_OF_BOUNDS", "实际或来回扫描段超出毛坯。")
                # Distance to each supporting line is affine along a finite
                # segment. Two strict endpoints prove containment of every disk
                # in the segment sweep in this convex intersection.
                _require_clear(point, planes, radius_sq)
                _require_clear(point, represented_planes, radius_sq)
        limits = [[j for j, (nx, ny, k) in enumerate(inward) if nx*x+ny*y == k] for x in (left, right)]
        if not all(limits):
            raise WorkbenchError(_PRECISION, "扫描端未能绑定实际内移原边。")
        start, end = (points[1].work, points[0].work) if i % 2 else (points[0].work, points[1].work)
        begin, finish = reversed(limits) if i % 2 else limits
        line = Line(start, end)
        coords.append(({"entity_id": ordered[0][0], "role": "pocket_scan", "closed": False,
                        "scan_row": i, "nesting_depth": None}, line, "inside", bounds_of(line)))
        bindings.append({"scan_row": i, "start_edge_indices": begin, "end_edge_indices": finish})
    depths = tuple(toolpath_preview.split_contour_depths(parameters, precision_code=_PRECISION, label="凸外域"))
    result = cam._finish_preview(coords, parameters, VERIFICATION, depths=depths)
    evidence = {"verification": VERIFICATION, "scanline_axis": "work_x",
                "cutter_clearance_proof": "strict_original_and_represented_inward_halfplanes",
                "inward_margin_mm": float(reserve), "xy_encoding_error_limit_mm": source._directed(budget, True),
                "outer_geometry_hash": cam.geometry_fingerprint(entities),
                "outer_winding": "counterclockwise" if sign > 0 else "clockwise",
                "row_count": count, "scan_rows": bindings, "coverage_verified": False, "residual_material_possible": True,
                "machine_ready": False, "toolpath_exportable": False, "writes_files": False}
    return result, evidence
