"""Offline multi-span raster for reviewed original simple oblique concave boundaries."""

from dataclasses import dataclass
from fractions import Fraction as F
from itertools import combinations, zip_longest
from math import ceil

from . import cam, convex_line_contour_toolpath as exact, pocket, pocket_slanted as finite
from . import pocket_slanted_islands, pocket_split_slanted as original, toolpath_model, toolpath_preview
from .document import WorkbenchError
from .geometry import Line, bounds_of

MODE = "multispan_line_pocket"
SCOPE = "offline_multispan_line_region_toolpath"
VERIFICATION = "rational_multispan_native_line_capsule_clearance"
RIM_CIRCLE_VERIFICATION = "rational_multispan_native_polygon_and_circle_clearance"
RIM_CIRCLE_SCOPE = "standalone_region_recipe_multispan_circle"
PRECISION = "MULTISPAN_POCKET_PRECISION"
TOPOLOGY = "MULTISPAN_POCKET_TOPOLOGY"
MAX_SPANS = 384
# In the same order as _frames(): represented work, exact work after mapping
# through the drawing, and represented work after mapping back once more.
_LINE_CLEARANCE_FRAMES = ("实际工件坐标", "回映图纸后的精确工件坐标", "回映图纸后再换算的实际工件坐标")


def normalize(spec, setup):
    if type(spec) is not dict or spec.get("mode") != MODE:
        raise WorkbenchError("INVALID_ARGUMENT", "须明确选择凹外域多区间离线清料。")
    parameters, declared = original.normalize(spec | {"mode": original.MODE}, setup)
    return parameters | {"mode": MODE}, declared


order = original.order


def _topology(points, guard_sq, *, line_witness=None):
    edges = tuple(zip(points, points[1:] + points[:1], strict=True))
    turns = tuple(finite._cross(points[i-1], p, points[(i+1) % len(points)]) for i, p in enumerate(points))
    if (len(set(points)) != len(points) or any(not t for t in turns)
            or not (min(turns) < 0 < max(turns))
            or not any(a[0] != b[0] and a[1] != b[1] for a, b in edges)
            or any(finite._point_segment_sq(a, b, b) <= exact._MIN_FEATURE**2 for a, b in edges)):
        raise WorkbenchError(TOPOLOGY, "须为无重复、无平直退化接点且有斜边的简单凹外环。")
    pairs = tuple((i, j) for i, j in combinations(range(len(edges)), 2)
                  if j-i not in (1, len(edges)-1))
    if any(finite._intersects(*edges[i], *edges[j]) for i, j in pairs):
        raise WorkbenchError(TOPOLOGY, "原外环自交、接触或重叠。")
    # In each frame the closed protected-edge capsules only intersect their
    # incident neighbours. Convex capsules, adjacent intersection and
    # positive non-neighbour separation give the single cycle of their union
    # regardless of where the example scan rows happen to land.
    for i, j in pairs:
        gap_sq = finite._segment_distance_sq(*edges[i], *edges[j])
        if gap_sq <= guard_sq:
            if line_witness is None:
                raise WorkbenchError("POCKET_CLEARANCE", "整段原边之间有过窄净空或相切，不按抽样行跳过。")
            ids, frame, diameter_sq = line_witness
            relation = "<" if gap_sq < diameter_sq else "=" if gap_sq == diameter_sq else ">"
            reason = (f"首个未通过的有限边对（{frame}）：第 {i+1} 条原 LINE {ids[i]} 与第 {j+1} 条原 LINE {ids[j]}。"
                      f"有限净距平方 {relation} 声明刀径平方（精确比较）；不按抽样行跳过。")
            if gap_sq > diameter_sq:
                reason += "仅表示本次保守余量未获证明，不判定区域可达或不可达。"
            raise WorkbenchError("POCKET_CLEARANCE", reason)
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


def _cut_circle(sections, circle, y, guard, disk_index):
    cx, cy, radius, _ = circle
    remain = (radius+guard)**2 - (y-cy)**2
    if remain < 0:
        return sections, False
    if remain == 0:
        raise WorkbenchError(PRECISION, "扫描行与保守圆岛边界相切，不能稳定确认两个切段。")
    near, far = exact._sqrt(remain)
    if near <= exact._MIN_FEATURE:
        raise WorkbenchError(PRECISION, "圆岛本行有理弦宽无法与相切区分。")
    # The full conservative chord must belong to exactly one certified outer
    # span, with positive cut lengths on both sides. Do not silently drop an
    # arm, merge with the perimeter collar, or use a floating-point chord.
    low, high = cx-far, cx+far
    parents = [span for span in sections if span.lo < high and low < span.hi]
    if (len(parents) != 1 or min(low-parents[0].lo, parents[0].hi-high) <= exact._MIN_FEATURE):
        raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "圆岛本行不能由一个可靠的外域区间完整保留并证明两侧。")
    parent, = parents
    index = sections.index(parent)
    return sections[:index] + (Interval(parent.lo, low, parent.left, (disk_index,)),
                              Interval(high, parent.hi, (disk_index,), parent.right)) + sections[index+1:], True


def _prove_circle(points, circles, cutter_radius):
    for (a, b), (cx, cy, radius, _) in zip(_frames(points), circles, strict=True):
        center = cx, cy
        if finite._point_segment_sq(center, a, b) <= (radius+cutter_radius)**2:
            raise WorkbenchError("POCKET_ISLAND_CLEARANCE", "实际有限切段或往返回映不能严格避开原圆及刀盘。")


def preview(entities, ordered, params):
    ring = original._directed_ring(entities, ordered)
    drawing = tuple(tuple(map(F, a)) for a, _ in ring)
    return _preview(entities[0], entities, drawing, params, line_ids=tuple(e.id for e in entities))


def preview_polyline_circle(entities, params):
    """Original closed linear DXF ring and the one reviewed CIRCLE, never split into CAD objects."""
    if (len(entities) != 2 or params.get("mode") != pocket_slanted_islands.MODE):
        raise WorkbenchError("INVALID_ARGUMENT", "多区间圆岛只支持已核原生凹多段线与一个明确圆岛。")
    border, islands, drawing, _, circles = pocket_slanted_islands.identify(entities)
    if border.id != entities[0].id or islands[0].id != entities[1].id or len(drawing) > 16:
        raise WorkbenchError("INVALID_ARGUMENT", "只支持按原序的 4 至 16 边闭合凹多段线及一个圆岛。")
    return _preview(border, [border], drawing, params, circle=circles[0])


def _preview(outer, fingerprint_entities, drawing, params, *, circle=None, line_ids=None):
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
    guard_sq = (2*guard+exact._MIN_FEATURE)**2
    if line_ids is None:
        checks = tuple(_topology(points, guard_sq) for points in anchor_frames)
    else:
        diameter_sq = (2*radius)**2
        checks = tuple(_topology(points, guard_sq, line_witness=(line_ids, frame, diameter_sq))
                       for points, frame in zip(anchor_frames, _LINE_CLEARANCE_FRAMES, strict=True))
    boundaries = tuple(row[0] for row in checks)
    if any(row[1] != checks[0][1] for row in checks):
        raise WorkbenchError(PRECISION, "原转点在实际／来回工件坐标改变。")
    circles = ()
    if circle is not None:
        cx, cy, ir, island_id = circle
        centre = exact._position(exact._point_box(finite._delta((cx, cy), origin)), origin, budget,
                                 original=(cx, cy))
        circles = tuple((*p, ir, island_id) for (p,) in _frames((centre,)))
        for edges, disk in zip(boundaries, circles, strict=True):
            # Covers the entire original island and cutter allowance to every
            # finite original outside edge, including between sampled rows.
            pocket_slanted_islands._clearance(edges, (disk,), guard)
    step = spacing - 2*budget
    low, high = min(y for _, y in ideal)+guard, max(y for _, y in ideal)-guard
    if step <= 0 or high-low <= exact._MIN_FEATURE:
        raise WorkbenchError(PRECISION, "扫描高度或可表示的步距不足。")
    rows = ceil((high-low)/step)
    if not 1 <= rows <= pocket.MAX_SCAN_ROWS:
        raise WorkbenchError("TOO_COMPLEX", f"最多复核 {pocket.MAX_SCAN_ROWS} 个扫描行。")
    depths = tuple(toolpath_preview.split_contour_depths(params, precision_code=PRECISION, label="多区间凹外域"))
    slots, empty, coords, spans, last_y = [], [], [], [], None
    outer_multispan_rows, disk_rows = [], []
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
        if circle is not None:
            if len(sections[0]) >= 2:
                for parts in zip(*sections, strict=True):
                    _intersection(parts)
                outer_multispan_rows.append(row)
            results = tuple(_cut_circle(section, disk, at_y, guard, len(drawing))
                            for section, disk, at_y in zip(sections, circles, ys, strict=True))
            if any(used != results[0][1] for _, used in results):
                raise WorkbenchError(PRECISION, "原圆岛与扫描行的相交状态在三种坐标中不一致。")
            sections = tuple(section for section, _ in results)
            if results[0][1]:
                disk_rows.append(row)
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
            if circles:
                _prove_circle(points, circles, radius)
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
            witness = {"path_index": index, "scan_row": row, "span_in_travel_order": ordinal,
                       "start_work_xy_mm": list(a), "end_work_xy_mm": list(b)}
            if circle is None:
                witness.update(start_edge_indices=list(start), end_edge_indices=list(end))
            else:
                def limits(indices):
                    return [{"entity_id": outer.id, "edge_index": i} if i < len(drawing)
                            else {"entity_id": circle[3], "edge_index": None} for i in indices]
                witness.update(start_sources=limits(start), end_sources=limits(end))
            spans.append(witness)
            coords.append(({"entity_id": outer.id, "scan_row": row, "role": "pocket_scan",
                            "closed": False, "nesting_depth": None}, line,
                           "inside" if circle is None else "keep_island", bounds_of(line)))
    if not slots or max(r["span_count"] for r in slots) < 2:
        raise WorkbenchError(TOPOLOGY, "当前步距下没有证明同排两个实际切段，不返回单带替代结果。")
    if circle is not None and (not outer_multispan_rows or not disk_rows):
        raise WorkbenchError(TOPOLOGY, "须分别有原凹外环多区间与原圆岛两侧的实际切段见证。")
    area2 = sum(a[0]*b[1]-a[1]*b[0] for a, b in zip(drawing, drawing[1:]+drawing[:1], strict=True))
    verification = VERIFICATION if circle is None else RIM_CIRCLE_VERIFICATION
    report = {"verification": verification, "cutter_clearance_proof": "finite_original_edges_three_coordinate_frames",
              "all_nonadjacent_pairs_checked_per_frame": checks[0][2],
              "outer_winding": "counterclockwise" if area2 > 0 else "clockwise",
              "outer_geometry_hash": cam.geometry_fingerprint(fingerprint_entities), "scanline_axis": "work_x",
              "sampled_row_count": rows, "empty_scan_rows": empty, "scan_rows": slots, "scan_spans": spans,
              "depths_mm": list(depths), "coverage_verified": False, "residual_material_possible": True,
              "machine_ready": False, "toolpath_exportable": False, "writes_files": False}
    if circle is not None:
        report |= {"raster_variant": RIM_CIRCLE_SCOPE, "outer_id": outer.id,
                   "rim_edge_count": len(drawing), "outer_multispan_scan_rows": outer_multispan_rows,
                   "original_circle_split_scan_rows": disk_rows, "keepout_buffer": "exact_circle_with_rational_chord_upper",
                   "circle_source": {"entity_id": circle[3], "center_drawing_mm": list(map(float, circle[:2])),
                                     "radius_mm": float(circle[2])},
                   "supports_save": False, "supports_export": False}
    return cam._finish_preview(coords, params, verification, depths=depths), report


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


def verify_polyline_circle_packaged(operation, evidence, entities, params):
    """Check the new row, source, and action witnesses before exposing any page."""
    def invalid():
        return WorkbenchError("INVALID_TOOLPATH", "多区间圆岛的原件、行或端点见证不符合实际路径。")

    border, _, _, edges, ((cx, cy, radius, circle_id),) = pocket_slanted_islands.identify(entities)
    if (evidence.get("verification") != RIM_CIRCLE_VERIFICATION
            or evidence.get("raster_variant") != RIM_CIRCLE_SCOPE or evidence.get("outer_id") != border.id
            or evidence.get("outer_geometry_hash") != cam.geometry_fingerprint([border])
            or evidence.get("rim_edge_count") != len(edges)
            or evidence.get("circle_source") != {"entity_id": circle_id, "center_drawing_mm": [float(cx), float(cy)],
                                                  "radius_mm": float(radius)}):
        raise invalid()
    verify_packaged(operation, evidence, [border.id, circle_id], params["safety_z_mm"])

    # A source label must really identify a nearby finite edge or the true
    # original circle. This upper bound only checks the attribution. A cut
    # must independently keep the strict lower clearance in all three frames.
    influence = F(params["tool_diameter_mm"])/2 + F(pocket._CLEARANCE_MM) + 10*exact._MAX_ERROR
    ox, oy = map(F, params["work_origin_mm"])
    total = evidence["sampled_row_count"]
    spans, rows = evidence["scan_spans"], evidence["scan_rows"]
    empty = set(evidence["empty_scan_rows"])
    if (not 1 <= total <= pocket.MAX_SCAN_ROWS or len(empty) != len(evidence["empty_scan_rows"])
            or any(not 0 <= r < total for r in empty)):
        raise invalid()
    cuts, outer_multispan, disk_rows, last_row, last_y = 0, [], [], None, None
    for report, row in zip_longest(rows, (r for r in range(total) if r not in empty)):
        if row is None or report is None or report.get("scan_row") != row:
            raise invalid()
        y, count = report["work_y_mm"], report["span_count"]
        if (last_y is not None and not 0 < F(y)-F(last_y) <= F(params["stepover_mm"])
                and row == last_row + 1):
            raise invalid()
        if (last_y is not None and y <= last_y) or not 0 < count <= len(spans) - cuts:
            raise invalid()
        last_row, last_y = row, y
        prior, disk_endpoints = None, []
        sign = -1 if row % 2 else 1
        for ordinal, span in enumerate(spans[cuts:cuts+count]):
            a, b = span["start_work_xy_mm"], span["end_work_xy_mm"]
            if (span["scan_row"], span["span_in_travel_order"], a[1], b[1]) != (row, ordinal, y, y):
                raise invalid()
            if not sign*(F(b[0])-F(a[0])) > exact._MIN_FEATURE or (
                    prior is not None and not sign*(F(a[0])-F(prior)) > exact._MIN_FEATURE):
                raise invalid()
            prior = b[0]
            for which, endpoint in (("start_sources", a), ("end_sources", b)):
                q = (F(endpoint[0])+ox, F(endpoint[1])+oy)
                labels = span[which]
                if not labels:
                    raise invalid()
                for label in labels:
                    index = label.get("edge_index")
                    if set(label) != {"entity_id", "edge_index"}:
                        raise invalid()
                    if label["entity_id"] == circle_id and index is None:
                        if (q[0]-cx)**2+(q[1]-cy)**2 > (radius+influence)**2:
                            raise invalid()
                        disk_endpoints.append(q[0])
                    elif (label["entity_id"] != border.id or type(index) is not int or not 0 <= index < len(edges)
                            or finite._point_segment_sq(q, *edges[index]) > influence**2):
                        raise invalid()
        cuts += count
        if disk_endpoints:
            if len(disk_endpoints) != 2 or not min(disk_endpoints) < cx < max(disk_endpoints):
                raise invalid()
            disk_rows.append(row)
        if count - bool(disk_endpoints) > 1:
            outer_multispan.append(row)
    if (cuts != len(spans) or not outer_multispan or not disk_rows
            or outer_multispan != evidence["outer_multispan_scan_rows"]
            or disk_rows != evidence["original_circle_split_scan_rows"]):
        raise invalid()
