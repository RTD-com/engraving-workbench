"""Bounded, read-only inspection of finite planar line and arc segments."""

from collections import Counter
from math import dist

from . import contours
from .document import WorkbenchError
from .geometry import BezierPath, CurveChain, DesignPoint, Ellipse, Line, Polyline, bounds_of, bulge_span, number
from .segments import EPSILON, Segment, intersections, is_closed, point_on_segment, same_support, segments_of


MAX_SEGMENTS = 4096
MAX_CANDIDATE_PAIRS = 250_000
MAX_ENDPOINT_LINKS = 65_536
ISSUE_LIMIT = 256


def _pieces(shape):
    # Do not skip a degenerate polyline vertex and renumber subsequent source segments.
    if isinstance(shape, Polyline):
        def poly_pieces():
            for a, b in shape.segments():
                span = bulge_span(a, b)
                if a.bulge and a.xy != b.xy and span is None:
                    raise WorkbenchError("UNSUPPORTED_GEOMETRY", "多段线凸度无法保留为真实圆弧。")
                yield Segment(a.xy, b.xy, span)
        return poly_pieces()
    elif isinstance(shape, Line):
        return (Segment(shape.start, shape.end),)
    return iter(segments_of(shape))


def require_repairable(items):
    n = 0
    for item in items:
        has_piece = False
        for edge in _pieces(item.geometry):
            if number(edge.length) == 0:
                raise ValueError(f"轮廓 {item.id} 含零长段，请先处理该节点。")
            has_piece = True
            n += 1
            if n > MAX_SEGMENTS:
                raise WorkbenchError("TOO_COMPLEX", f"一次修整最多处理 {MAX_SEGMENTS} 个线弧段。")
        if not has_piece:
            raise ValueError(f"轮廓 {item.id} 没有有效线弧段。")


def _near(a, b):
    return dist(a, b) <= EPSILON


def _overlap(first, second, hits):
    """Positive-length overlapping intervals on the first piece, not just common vertices."""
    cuts = sorted({0.0, 1.0, *(first.closest_parameter(hit) for hit in hits)})
    intervals = [(a, b) for a, b in zip(cuts, cuts[1:])
                 if (b - a) * first.length > EPSILON and point_on_segment(second, first.at((a + b) / 2))]
    return intervals


def _candidate_pairs(edges):
    ordered = sorted(edges, key=lambda row: row[-1].min_x)
    tested = 0
    for index, first in enumerate(ordered):
        x = first[-1]
        for other_index in range(index + 1, len(ordered)):
            second = ordered[other_index]
            y = second[-1]
            if x.max_x + EPSILON < y.min_x:
                break
            if x.max_y + EPSILON < y.min_y or y.max_y + EPSILON < x.min_y:
                continue
            tested += 1
            if tested > MAX_CANDIDATE_PAIRS:
                raise WorkbenchError("TOO_COMPLEX", "轮廓交叠过于密集，无法完整检查，请缩小选区。")
            yield first, second


def inspect(items, tolerance, offset=0):
    if tolerance < 0:
        raise ValueError("拼接容差不能小于零。")
    if len(items) > MAX_SEGMENTS:
        raise WorkbenchError("TOO_COMPLEX", f"轮廓检查最多选择 {MAX_SEGMENTS} 个对象或线弧段。")
    edges, open_ids, paths = [], [], []
    issues, counts = [], Counter()

    total = 0

    def in_page(index):
        return offset <= index < offset + ISSUE_LIMIT

    def next_offset(count):
        return offset + ISSUE_LIMIT if offset + ISSUE_LIMIT < count else None

    def record(kind, refs, points, **details):
        nonlocal total
        counts[kind] += 1
        total += 1
        if in_page(total - 1):
            issues.append({"kind": kind, "entity_ids": [e for e, _ in refs],
                           "segments": [n for _, n in refs], "points_mm": [list(p) for p in points], **details})

    piece_count = 0
    for item in items:
        shape = item.geometry
        if isinstance(shape, DesignPoint):
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", f"对象 {item.id} 是独立设计点，不是开口轮廓。")
        if isinstance(shape, Ellipse):
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", f"对象 {item.id} 是解析椭圆，不将它离散为线弧链。")
        if isinstance(shape, (BezierPath, CurveChain)):
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", f"轮廓对象 {item.id} 是 Bézier；不折线化或忽略。")
        closed = is_closed(shape)
        if not closed:
            open_ids.append(item.id)
        path = []
        count = len(shape.vertices) - (not shape.closed) if isinstance(shape, Polyline) else (
            2 if closed else 1)
        saw_piece = False
        for index, edge in enumerate(_pieces(shape), 1):
            saw_piece = True
            piece_count += 1
            if piece_count > MAX_SEGMENTS:
                raise WorkbenchError("TOO_COMPLEX", f"轮廓检查最多支持 {MAX_SEGMENTS} 个线弧段。")
            length = number(edge.length)
            if length == 0:
                record("degenerate", [(item.id, index)], [edge.start])
                continue
            bb = bounds_of(edge.as_geometry())
            for value in bb.as_dict().values():
                number(value)
            edges.append((item.id, index, count, closed, closed and not isinstance(shape, Polyline), edge, bb))
            path.append((index, edge))
        if not saw_piece:
            record("degenerate", [(item.id, 0)], [])
        if path and not closed:
            paths.append((item.id, path))

    gaps, branches, unpaired = [], [], []
    n_unpaired = n_branches = 0
    try:
        ends, links = contours.endpoint_links([tuple(edge for _, edge in path) for _, path in paths],
                                             tolerance, max_links=MAX_ENDPOINT_LINKS)
    except ValueError as error:
        raise WorkbenchError("TOO_COMPLEX", str(error)) from error
    for key, matches in links.items():
        name, path = paths[key[0]]
        if not matches:
            if in_page(n_unpaired):
                unpaired.append({"entity_id": name, "point_mm": list(ends[key])})
            n_unpaired += 1
        if len(matches) > 1:
            if in_page(n_branches):
                branches.append({"entity_id": name, "point_mm": list(ends[key])})
            n_branches += 1
        for other in matches:
            if key >= other:
                continue
            separation = dist(ends[key], ends[other])
            if separation == 0:
                continue  # Exact endpoints are accounted for by the finite segment pass.
            match_name, match_path = paths[other[0]]
            refs = [(name, path[0 if key[1] == 0 else -1][0]),
                    (match_name, match_path[0 if other[1] == 0 else -1][0])]
            record("gap", refs, [ends[key], ends[other]], distance_mm=separation)
            if in_page(total - 1):
                gaps.append({"entity_ids": [name, match_name], "points_mm": [list(ends[key]), list(ends[other])],
                             "distance_mm": separation})

    order = {item.id: index for index, item in enumerate(items)}
    for first_row, second_row in _candidate_pairs(edges):
        if (order[first_row[0]], first_row[1]) > (order[second_row[0]], second_row[1]):
            first_row, second_row = second_row, first_row
        a, i, count, closed, circle_a, first, _ = first_row
        b, j, _, _, circle_b, second, _ = second_row
        if circle_a and circle_b and same_support(first, second):
            if a != b and i == j == 1:
                record("duplicate", [(a, i), (b, j)], [first.start, first.end])
            continue
        hits = intersections(first, second)
        if not hits:
            continue
        refs = [(a, i), (b, j)]
        if same_support(first, second):
            overlapping = _overlap(first, second, hits)
            if overlapping:
                whole = (len(overlapping) == 1 and overlapping[0] == (0.0, 1.0)
                         and abs(first.length - second.length) <= EPSILON)
                for low, high in overlapping:
                    record("duplicate" if whole else "overlap", refs, [first.at(low), first.at(high)])
                continue
        # The ordinary joint of adjacent pieces, including a closed path's seam, is not a defect.
        for hit in hits:
            both_ends = (any(_near(hit, p) for p in (first.start, first.end))
                         and any(_near(hit, p) for p in (second.start, second.end)))
            if a == b and both_ends:
                if j == i + 1 and _near(hit, first.end) and _near(hit, second.start):
                    continue
                if closed and i == 1 and j == count and _near(hit, first.start) and _near(hit, second.end):
                    continue
            # Each synthetic half of a full circle owns its start, never its end.
            if (circle_a and _near(hit, first.end)) or (circle_b and _near(hit, second.end)):
                continue
            real_joint = both_ends and not (circle_a or circle_b)
            record("coincident_endpoint" if real_joint else "intersection", refs, [hit])
    return {"open_entity_ids": open_ids, "gaps": gaps, "branches": branches,
            "unpaired_endpoints": unpaired, "issues": issues, "issue_counts": dict(counts),
            "unlisted_issue_count": total - len(issues), "next_issue_offset": next_offset(total),
            "unpaired_endpoint_count": n_unpaired, "next_unpaired_offset": next_offset(n_unpaired),
            "branch_count": n_branches, "next_branch_offset": next_offset(n_branches)}
