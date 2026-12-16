"""Offline multi-span raster for one original simple, oblique concave LINE ring."""

from dataclasses import dataclass
from fractions import Fraction as F
from itertools import combinations, zip_longest
from math import ceil

from . import cam, convex_line_contour_toolpath as exact, pocket, pocket_slanted as finite
from . import pocket_split_slanted as original, toolpath_model, toolpath_preview
from .document import WorkbenchError
from .geometry import Line, bounds_of

MODE = "multispan_line_pocket"
SCOPE = "offline_multispan_line_region_toolpath"
VERIFICATION = "rational_multispan_native_line_capsule_clearance"
PRECISION = "MULTISPAN_POCKET_PRECISION"
TOPOLOGY = "MULTISPAN_POCKET_TOPOLOGY"
MAX_SPANS = 384


def normalize(spec, setup):
    if type(spec) is not dict or spec.get("mode") != MODE:
        raise WorkbenchError("INVALID_ARGUMENT", "须明确选择凹外域多区间离线清料。")
    parameters, declared = original.normalize(spec | {"mode": original.MODE}, setup)
    return parameters | {"mode": MODE}, declared


order = original.order


def _topology(points, guard_sq):
    edges = tuple(zip(points, points[1:] + points[:1], strict=True))
    turns = tuple(finite._cross(points[i-1], p, points[(i+1) % len(points)]) for i, p in enumerate(points))
    if (len(set(points)) != len(points) or any(not t for t in turns)
            or not (min(turns) < 0 < max(turns))
            or not any(a[0] != b[0] and a[1] != b[1] for a, b in edges)
            or any(finite._point_segment_sq(a, b, b) <= exact._MIN_FEATURE**2 for a, b in edges)):
        raise WorkbenchError(TOPOLOGY, "须为无重复、无平直退化接点且有斜边的简单凹外环。")
    pairs = tuple((edges[i], edges[j]) for i, j in combinations(range(len(edges)), 2)
                  if j-i not in (1, len(edges)-1))
    if any(finite._intersects(*a, *b) for a, b in pairs):
        raise WorkbenchError(TOPOLOGY, "原外环自交、接触或重叠。")
    # In each frame the closed protected-edge capsules only intersect their
    # incident neighbours. Convex capsules, adjacent intersection and
    # positive non-neighbour separation give the single cycle of their union
    # regardless of where the example scan rows happen to land.
    if any(finite._segment_distance_sq(*a, *b) <= guard_sq for a, b in pairs):
        raise WorkbenchError("POCKET_CLEARANCE", "整段原边之间有过窄净空或相切，不按抽样行跳过。")
    return edges, tuple(1 if t > 0 else -1 for t in turns), len(pairs)


def _within_stock(q, bounds):
    return bounds[0] <= q[0] <= bounds[2] and bounds[1] <= q[1] <= bounds[3]


@dataclass(frozen=True, slots=True)
class Interval:
    lo: F
    hi: F
    left: tuple[int, ...]
    right: tuple[int, ...]


def _sector(x0, x1, index):
    return Interval(x0, x1, (index,), (index,))


def _interior_row(edges, y):
    crossings = []
    for i, (a, b) in enumerate(edges):
        if y in (a[1], b[1]):
            raise WorkbenchError(PRECISION, "扫描行与原转点等高，不能稳定标明两侧来源。")
        if min(a[1], b[1]) < y < max(a[1], b[1]):
            x = a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1])
            crossings.append((x, i))
    crossings.sort()
    if len(crossings) % 2 or any(a[0] >= b[0] for a, b in zip(crossings, crossings[1:])):
        raise WorkbenchError(TOPOLOGY, "扫描行交点次序不能可靠配对。")
    return tuple(Interval(a, b, (i,), (j,)) for (a, i), (b, j) in zip(crossings[::2], crossings[1::2], strict=True))


def _rectangle_clip(a, b, y, extent, index):
    """Horizontal slice of the perpendicular finite-edge strip; projection is clipped to [A,B]."""
    ax, ay = a
    dx, dy = b[0]-ax, b[1]-ay
    oy, length_sq = y-ay, dx*dx + dy*dy
    if dx:
        left, right = sorted((ax-dy*oy/dx, ax+(length_sq-dy*oy)/dx))
    elif not 0 <= dy*oy <= length_sq:
        return None
    if dy:
        center, reach = ax+dx*oy/dy, extent/abs(dy)
        low, high = center-reach, center+reach
        if dx:
            low, high = max(low, left), min(high, right)
    elif abs(dx*oy) <= extent:
        low, high = left, right
    else:
        return None
    return _sector(low, high, index) if low <= high else None


def _collars(edges, y, radius):
    lower, upper = [], []
    for i, (a, b) in enumerate(edges):
        for cx, cy in (a, b):
            rest = radius*radius-(y-cy)**2
            if rest >= 0:
                near, far = exact._sqrt(rest)
                lower.append(_sector(cx-near, cx+near, i))
                upper.append(_sector(cx-far, cx+far, i))
        dx, dy = b[0]-a[0], b[1]-a[1]
        near, far = exact._sqrt(radius*radius*(dx*dx+dy*dy))
        for result, extent in ((lower, near), (upper, far)):
            if segment := _rectangle_clip(a, b, y, extent, i):
                result.append(segment)
    return lower, upper


def _union(intervals):
    merged = []
    for item in sorted(intervals, key=lambda x: (x.lo, x.hi, x.left)):
        if merged and item.lo <= merged[-1].hi:
            last = merged[-1]
            left = tuple(sorted(set(last.left) | set(item.left))) if item.lo == last.lo else last.left
            if item.hi == last.hi:
                right = tuple(sorted(set(last.right) | set(item.right)))
            else:
                right = last.right if last.hi > item.hi else item.right
            merged[-1] = Interval(last.lo, max(last.hi, item.hi), left, right)
        else:
            merged.append(item)
    return merged


def _gaps(interior, forbidden):
    result = []
    merged = _union(forbidden)
    for span in interior:
        x, left_sources = span.lo, span.left
        for cut in merged:
            if cut.hi <= span.lo:
                continue
            if cut.lo >= span.hi:
                break
            if cut.lo > x:
                result.append(Interval(x, cut.lo, left_sources, cut.left))
            if cut.hi > x:
                x, left_sources = cut.hi, cut.right
        if x < span.hi:
            result.append(Interval(x, span.hi, left_sources, span.right))
    return tuple(result)


def _row(edges, y, radius):
    original_spans = _interior_row(edges, y)
    small, large = _collars(edges, y, radius)
    possible, proven = _gaps(original_spans, small), _gaps(original_spans, large)
    if (len(possible) != len(proven) or any(not a.lo <= b.lo < b.hi <= a.hi
                                           for a, b in zip(possible, proven))):
        raise WorkbenchError(PRECISION, "有限刀盘禁入区的有理夹逼不能证实本行全部区间。")
    return proven


def _intersection(parts):
    lo, hi = max(p.lo for p in parts), min(p.hi for p in parts)
    if hi-lo <= exact._MIN_FEATURE:
        raise WorkbenchError(PRECISION, "来回坐标没有共同可核的扫描区间。")
    return Interval(lo, hi, tuple(sorted({i for p in parts if p.lo == lo for i in p.left})),
                    tuple(sorted({i for p in parts if p.hi == hi for i in p.right})))


def _frames(points):
    return (tuple(tuple(map(F, p.work)) for p in points), tuple(p.roundtrip for p in points),
            tuple(p.reprojected for p in points))


def _prove(points, boundaries, stock, radius):
    radius_sq = radius*radius
    for (a, b), edges in zip(_frames(points), boundaries, strict=True):
        if (a[1] != b[1] or b[0]-a[0] <= exact._MIN_FEATURE
                or not all(_within_stock(q, stock) for q in (a, b))
                or not finite._inside(((a[0]+b[0])/2, a[1]), edges)
                or any(finite._segment_distance_sq(a, b, c, d) <= radius_sq for c, d in edges)):
            raise WorkbenchError(PRECISION, "实际有限切段或回映不能严格证实原图、毛坯及完整刀盘净空。")


def preview(entities, ordered, params):
    ring = original._directed_ring(entities, ordered)
    drawing = tuple(tuple(map(F, a)) for a, _ in ring)
    origin, stock = tuple(map(F, params["work_origin_mm"])), tuple(map(F, params["stock_bounds_mm"]))
    ideal = tuple(finite._delta(p, origin) for p in drawing)
    radius, spacing = F(params["tool_diameter_mm"])/2, F(params["stepover_mm"])
    if radius <= exact._MIN_FEATURE:
        raise WorkbenchError(PRECISION, "刀具半径低于可核最小尺寸。")
    budget = min(exact._MAX_ERROR, radius/1_000_000)
    guard = radius+F(pocket._CLEARANCE_MM)
    anchors = tuple(exact._position(exact._point_box(p), origin, budget, original=d)
                    for p, d in zip(ideal, drawing, strict=True))
    anchor_frames = _frames(anchors)
    if anchor_frames[1] != ideal or not all(_within_stock(q, stock) for line in anchor_frames for q in line):
        raise WorkbenchError("OUT_OF_BOUNDS", "整个原外环须在精确、实际和来回工件毛坯框内。")
    checks = tuple(_topology(points, (2*guard+exact._MIN_FEATURE)**2) for points in anchor_frames)
    boundaries = tuple(row[0] for row in checks)
    if any(row[1] != checks[0][1] for row in checks):
        raise WorkbenchError(PRECISION, "原转点在实际／来回工件坐标改变。")
    step = spacing - 2*budget
    low, high = min(y for _, y in ideal)+guard, max(y for _, y in ideal)-guard
    if step <= 0 or high-low <= exact._MIN_FEATURE:
        raise WorkbenchError(PRECISION, "扫描高度或可表示的步距不足。")
    rows = ceil((high-low)/step)
    if not 1 <= rows <= pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"最多复核 {pocket.MAX_SCAN_ROWS} 个扫描行。")
    depths = tuple(toolpath_preview.split_contour_depths(params, precision_code=PRECISION, label="多区间凹外域"))
    slots, empty, coords, spans, last_y = [], [], [], [], None
    for row in range(rows):
        y = low+(high-low)*F(2*row+1, 2*rows)
        position = exact._position(exact._point_box((ideal[0][0], y)), origin, budget)
        ys = (F(position.work[1]), position.roundtrip[1], position.reprojected[1])
        if last_y is not None and any(not 0 < v-u <= spacing for u, v in zip(last_y, ys, strict=True)):
            raise WorkbenchError(PRECISION, "计划的实际或回映扫描行次序或最大步距无法保持。")
        last_y = ys
        sections = tuple(_row(edges, scan_y, guard) for edges, scan_y in zip(boundaries, ys, strict=True))
        if any(len(s) != len(sections[0]) for s in sections):
            raise WorkbenchError(PRECISION, "实际与来回工件的区间数不一致。")
        by_x = tuple(_intersection(parts) for parts in zip(*sections, strict=True))
        if not by_x:
            empty.append(row)
            continue
        if len(spans)+len(by_x) > min(MAX_SPANS, cam.MAX_PATHS//len(depths)):
            raise WorkbenchError("TOO_COMPLEX", "多区间扫描段数或分层路径总量超限。")
        slots.append({"scan_row": row, "work_y_mm": position.work[1], "span_count": len(by_x)})
        verified, previous = [], None
        for interval in by_x:
            points = tuple(exact._position(exact._point_box((x, y)), origin, budget)
                           for x in (interval.lo, interval.hi))
            _prove(points, boundaries, stock, radius)
            xs = tuple((a[0], b[0]) for a, b in _frames(points))
            if previous is not None and any(lo-hi <= exact._MIN_FEATURE
                                            for (lo, _), (_, hi) in zip(xs, previous, strict=True)):
                raise WorkbenchError(PRECISION, "同排切段之间的间隔在实际或回映框内不能严格区分。")
            previous = xs
            verified.append((interval, points))
        for ordinal, (interval, points) in enumerate(reversed(verified) if row % 2 else verified):
            a, b = (points[1].work, points[0].work) if row % 2 else (points[0].work, points[1].work)
            start, end = (interval.right, interval.left) if row % 2 else (interval.left, interval.right)
            line = Line(a, b)
            index = len(spans)
            spans.append({"path_index": index, "scan_row": row, "span_in_travel_order": ordinal,
                          "start_work_xy_mm": list(a), "end_work_xy_mm": list(b),
                          "start_edge_indices": list(start), "end_edge_indices": list(end)})
            coords.append(({"entity_id": entities[0].id, "scan_row": row, "role": "pocket_scan",
                            "closed": False, "nesting_depth": None}, line, "inside", bounds_of(line)))
    if not slots or max(r["span_count"] for r in slots) < 2:
        raise WorkbenchError(TOPOLOGY, "当前步距下没有证明同排两个实际切段，不返回单带替代结果。")
    area2 = sum(a[0]*b[1]-a[1]*b[0] for a, b in zip(drawing, drawing[1:]+drawing[:1], strict=True))
    report = {"verification": VERIFICATION, "cutter_clearance_proof": "finite_original_edges_three_coordinate_frames",
              "all_nonadjacent_pairs_checked_per_frame": checks[0][2],
              "outer_winding": "counterclockwise" if area2 > 0 else "clockwise",
              "outer_geometry_hash": cam.geometry_fingerprint(entities), "scanline_axis": "work_x",
              "sampled_row_count": rows, "empty_scan_rows": empty, "scan_rows": slots, "scan_spans": spans,
              "depths_mm": list(depths), "coverage_verified": False, "residual_material_possible": True,
              "machine_ready": False, "toolpath_exportable": False, "writes_files": False}
    return cam._finish_preview(coords, params, VERIFICATION, depths=depths), report


def verify_packaged(operation, evidence, ids, safety_z):
    def expected():
        prior = None
        for layer, depth in enumerate(evidence["depths_mm"]):
            for index, row in enumerate(evidence["scan_spans"]):
                a, b = row["start_work_xy_mm"], row["end_work_xy_mm"]
                if row["path_index"] != index:
                    raise WorkbenchError("INVALID_TOOLPATH", "多区间扫描段序号失配。")
                ref = layer, index
                if prior is not None and prior != a:
                    yield "connect", (*prior, safety_z), (*a, safety_z), ref
                yield "approach", (*a, safety_z), (*a, depth), ref
                yield "cut", (*a, depth), (*b, depth), ref
                yield "retract", (*b, depth), (*b, safety_z), ref
                prior = b

    if (operation.source.entity_ids != tuple(ids) or not evidence["scan_spans"] or not evidence["depths_mm"]):
        raise WorkbenchError("INVALID_TOOLPATH", "多区间试算缺少完整原边或分层证据。")
    for motion, witness in zip_longest(operation.steps, expected()):
        if (type(motion) is not toolpath_model.Motion or motion.arc is not None or motion.entity_id != ids[0]
                or motion.path_closed is not False
                or (motion.motion, motion.start, motion.end, motion.path_ref) != witness):
            raise WorkbenchError("INVALID_TOOLPATH", "多区间实际切段或虚拟连接不符合原扫描证据。")
