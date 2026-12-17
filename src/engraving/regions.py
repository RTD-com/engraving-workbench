"""Planar region operations on line segments and analytic circular arcs."""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from math import atan2, copysign, degrees, dist, floor, fsum, hypot, radians, sin, sqrt, ulp

from .geometry import Arc, ArcSpan, Circle, Geometry, Point, number, point, translate
from .segments import (
    EPSILON, Segment, angle_at, circular_segment, cross, dot, intersections, is_closed,
    point_on_segment, polyline_from_segments, same_support, segments_of, subtract,
)

type Box = tuple[float, float, float, float]


def _bounds(edge: Segment) -> Box:
    points = [edge.start, edge.end]
    if edge.arc is not None:
        points.extend(edge.arc.at(angle) for angle in (0, 90, 180, 270) if edge.arc.includes(angle))
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def _overlapping_pairs(boxes: Sequence[Box]) -> Iterator[tuple[int, int]]:
    active = []
    for index in sorted(range(len(boxes)), key=lambda index: boxes[index][0]):
        left, bottom, _, top = boxes[index]
        active = [other for other in active if boxes[other][2] >= left - EPSILON]
        for other in active:
            if bottom - EPSILON <= boxes[other][3] and boxes[other][1] <= top + EPSILON:
                yield other, index
        active.append(index)


def _edge_area(edge: Segment, origin: Point) -> float:
    chord = cross(subtract(edge.start, origin), subtract(edge.end, origin))
    if edge.arc is None:
        return chord / 2
    angle = radians(edge.arc.sweep)
    if abs(angle) < 0.01:
        square = angle * angle
        cap = angle * (1 / 6 - square / 120 + square * square / 5040)
    else:
        cap = (angle - sin(angle)) / (angle * angle)
    return chord / 2 + (edge.length / 2) * edge.length * cap


def _signed_area(edges: Sequence[Segment]) -> float:
    origin = edges[0].start
    return number(fsum(_edge_area(edge, origin) for edge in edges))


def _parameter(edge: Segment, point: Point) -> float:
    if dist(point, edge.start) <= EPSILON:
        return 0.0
    if dist(point, edge.end) <= EPSILON:
        return 1.0
    return min(1.0, max(0.0, edge.parameter(point)))


def _intervals(edge: Segment, cuts: Iterable[float]) -> Iterator[Segment]:
    last = 0.0
    for current in sorted(cuts):
        if (current - last) * edge.length > EPSILON and (1.0 - current) * edge.length > EPSILON:
            yield edge.portion(last, current)
            last = current
    if (1.0 - last) * edge.length > EPSILON:
        yield edge if last == 0 else edge.portion(last, 1.0)


def _split(edges: Sequence[Segment], pairs: Iterable[tuple[int, int]]) -> Iterator[tuple[int, Segment]]:
    cuts = defaultdict(set)
    for first, second in pairs:
        for point in intersections(edges[first], edges[second]):
            cuts[first].add(_parameter(edges[first], point))
            cuts[second].add(_parameter(edges[second], point))
    for index, edge in enumerate(edges):
        for piece in _intervals(edge, cuts[index]):
            yield index, piece


def _ray_pieces(edges: Iterable[Segment]) -> Iterator[Segment]:
    for edge in edges:
        span = edge.arc
        if span is None:
            yield edge
        else:
            yield from _intervals(edge, (_parameter(edge, span.at(angle)) for angle in (90, 270)
                                         if span.includes(angle)))


def _winding(edges: Iterable[Segment], position: Point) -> int:
    """Test a rightward ray using edges monotone in Y and half-open endpoints."""
    x, y = position
    winding = 0
    for edge in edges:
        start, end = edge.start[1], edge.end[1]
        if (start > y) == (end > y):
            continue
        if edge.arc is None:
            ray_x = edge.start[0] + (y - start) / (end - start) * (edge.end[0] - edge.start[0])
        else:
            center = edge.arc.center
            height = abs(y - center[1])
            horizontal = sqrt(max(0.0, edge.arc.radius - height)) * sqrt(edge.arc.radius + height)
            ray_x = center[0] + copysign(horizontal, edge.at(0.5)[0] - center[0])
        if ray_x > x:
            winding += 1 if end > start else -1
    return winding


def _simple(edges: Sequence[Segment], *, closed: bool) -> bool:
    for first, second in _overlapping_pairs(tuple(map(_bounds, edges))):
        first, second = min(first, second), max(first, second)
        a, b = edges[first], edges[second]
        shared = []
        if second == first + 1:
            shared.append(a.end)
        if closed and (first, second) == (0, len(edges) - 1):
            shared.append(a.start)
        hits = intersections(a, b)
        if any(all(dist(hit, point) > EPSILON for point in shared) for hit in hits):
            return False
        if hits and same_support(a, b) and (point_on_segment(a, b.at(0.5)) or point_on_segment(b, a.at(0.5))):
            return False
    return True


@dataclass(frozen=True, slots=True)
class _Ring:
    edges: tuple[Segment, ...]
    ray_edges: tuple[Segment, ...]
    bounds: Box
    signed_area: float

    def contains(self, position: Point) -> bool:
        x, y = position
        return self.bounds[0] <= x <= self.bounds[2] and self.bounds[1] <= y <= self.bounds[3] and bool(
            _winding(self.ray_edges, position)
        )


def _ring(geometry: Geometry) -> _Ring:
    if not is_closed(geometry):
        raise ValueError("面积与布尔运算需要闭合轮廓。")
    edges = segments_of(geometry)
    if len(edges) < 2 or not _simple(edges, closed=True):
        raise ValueError("轮廓存在自交、重叠或退化边。")
    area = _signed_area(edges)
    if abs(area) <= EPSILON ** 2:
        raise ValueError("闭合轮廓面积为零。")
    left, bottom, right, top = zip(*(_bounds(edge) for edge in edges))
    return _Ring(edges, tuple(_ray_pieces(edges)), (min(left), min(bottom), max(right), max(top)), area)


def validate_simple_ring(geometry: Geometry) -> None:
    """Reject an open, self-intersecting or degenerate region boundary."""
    _ring(geometry)


def _nesting(first: _Ring, second: _Ring) -> tuple[bool, bool]:
    """Return which boundary lies inside the other, allowing point contacts."""
    edges = first.edges + second.edges
    split = len(first.edges)
    pairs = [(a, b) for a, b in _overlapping_pairs(tuple(map(_bounds, edges))) if (a < split) != (b < split)]
    contacts = [(a, b) for a, b in pairs if intersections(edges[a], edges[b])]
    if not contacts:
        return second.contains(first.edges[0].at(0.5)), first.contains(second.edges[0].at(0.5))

    # Splitting at contacts distinguishes a crossing at a vertex from a touch.
    contacted = defaultdict(list)
    for a, b in contacts:
        contacted[a].append(edges[b])
        contacted[b].append(edges[a])
    inside = [set(), set()]
    for index, piece in _split(edges, contacts):
        probe = piece.at(0.5)
        if any(same_support(piece, other) and point_on_segment(other, probe) for other in contacted[index]):
            raise ValueError("同一组闭合轮廓存在重合边，请分别指定主体与工具。")
        owner = int(index >= split)
        other = first if owner else second
        inside[owner].add(other.contains(probe))
    if any(len(states) > 1 for states in inside):
        raise ValueError("同一组闭合轮廓相交，请分别指定主体与工具。")
    return True in inside[0], True in inside[1]


def _operand(geometries: Iterable[Geometry]) -> tuple[list[_Ring], list[bool]]:
    rings = [_ring(geometry) for geometry in geometries]
    depths = [0] * len(rings)
    for a, b in _overlapping_pairs([ring.bounds for ring in rings]):
        inside_a, inside_b = _nesting(rings[a], rings[b])
        depths[a] += int(inside_a)
        depths[b] += int(inside_b)
    return rings, [depth % 2 == 0 for depth in depths]


def net_area(geometries: Iterable[Geometry]) -> float:
    """Area of closed noncrossing loops with holes inferred from nesting."""
    rings, filled = _operand(geometries)
    return number(fsum(abs(ring.signed_area) if outer else -abs(ring.signed_area)
                       for ring, outer in zip(rings, filled)))


def _oriented_edges(rings: Sequence[_Ring], filled: Sequence[bool]) -> tuple[Segment, ...]:
    return tuple(edge for ring, outer in zip(rings, filled)
                 for edge in (ring.edges if (ring.signed_area > 0) == outer
                              else tuple(piece.reversed() for piece in reversed(ring.edges))))


def _vertex_index() -> tuple[dict, list]:
    return defaultdict(list), []


def _node(position: Point, buckets: dict, points: list[Point]) -> int:
    def grid(value: float) -> int:
        numerator, denominator = value.as_integer_ratio()
        return numerator * 100_000_000 // denominator

    ix, iy = map(grid, position)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for index in buckets.get((ix + dx, iy + dy), ()):
                if dist(points[index], position) <= EPSILON:
                    return index
    index = len(points)
    buckets[ix, iy].append(index)
    points.append(position)
    return index


@dataclass(slots=True)
class _Piece:
    start: int
    end: int
    edge: Segment
    owners: dict[int, bool]


def _group_pieces(parts: Iterable[tuple[int, Segment]]) -> Iterator[_Piece]:
    buckets, points = _vertex_index()
    matches = defaultdict(list)
    for owner, edge in parts:
        start = _node(edge.start, buckets, points)
        end = _node(edge.end, buckets, points)
        if start == end:
            continue
        candidates = matches[min(start, end), max(start, end)]
        for candidate in candidates:
            if same_support(candidate.edge, edge) and dist(candidate.edge.at(0.5), edge.at(0.5)) <= EPSILON:
                candidate.owners[owner] = candidate.start == start
                break
        else:
            candidates.append(_Piece(start, end, edge, {owner: True}))
    for candidates in matches.values():
        yield from candidates


def _selection(operation: str, subject: bool, tool: bool) -> bool:
    match operation:
        case "union":
            return subject or tool
        case "intersection":
            return subject and tool
        case "difference":
            return subject and not tool
    raise ValueError("请选择并集、交集或差集。")


def boolean_contours(subject: Iterable[Geometry], tool: Iterable[Geometry], operation: str) -> tuple[Geometry, ...]:
    """Clip two compound planar regions and return closed boundary contours."""
    _selection(operation, False, False)
    operands = [_operand(geometries) for geometries in (subject, tool)]
    first, second = (_oriented_edges(rings, filled) for rings, filled in operands)
    if not first or not second:
        raise ValueError("主体与工具都需要闭合轮廓。")
    edges = first + second
    split = len(first)
    pairs = ((a, b) for a, b in _overlapping_pairs(tuple(map(_bounds, edges))) if (a < split) != (b < split))
    parts = ((int(index >= split), edge) for index, edge in _split(edges, pairs))

    boundary = []
    for part in _group_pieces(parts):
        # A coincident edge has an explicit filled side in each operand. For
        # other pieces the midpoint is away from that operand's boundary.
        sides = []
        midpoint = part.edge.at(0.5)
        for index, (rings, _) in enumerate(operands):
            if index in part.owners:
                left = part.owners[index]
                sides.append((left, not left))
            else:
                inside = sum(ring.contains(midpoint) for ring in rings) % 2 == 1
                sides.append((inside, inside))
        left, right = (_selection(operation, a, b) for a, b in zip(*sides))
        if left != right:
            boundary.append(_directed(part, left))
    return tuple(_loop_geometry(loop) for loop in _trace(boundary))


def _directed(part: _Piece, forward: bool) -> tuple[int, int, Segment]:
    return (part.start, part.end, part.edge) if forward else (part.end, part.start, part.edge.reversed())


def _trace(boundary: Sequence[tuple[int, int, Segment]]) -> Iterator[tuple[Segment, ...]]:
    incoming, outgoing = defaultdict(list), defaultdict(list)
    for index, (start, end, _) in enumerate(boundary):
        outgoing[start].append(index)
        incoming[end].append(index)
    successors = {}
    for node in incoming.keys() | outgoing.keys():
        entries, exits = incoming[node], outgoing[node]
        if len(entries) != len(exits):
            raise ValueError("计算结果存在未闭合的交点，请检查极短边或重合边。")
        if len(entries) == 1:
            successors[entries[0]] = exits[0]
            continue
        # Ordering chords just before and after contact distinguishes circular
        # tangencies whose tangent directions coincide at the vertex itself.
        outgoing_angles = {index: _near_angle(boundary[index][2], at_end=False) for index in exits}
        choices = {}
        for index in entries:
            back = _near_angle(boundary[index][2], at_end=True)
            choices[index] = min(exits, key=lambda dest: (back - outgoing_angles[dest]) % 360)
        if len(set(choices.values())) != len(exits):
            raise ValueError("计算结果在交点有多条接续路径。")
        successors.update(choices)

    seen = set()
    for first in range(len(boundary)):
        if first in seen:
            continue
        index, loop = first, []
        while index not in seen:
            seen.add(index)
            loop.append(boundary[index][2])
            index = successors[index]
        if index != first:
            raise ValueError("计算结果无法接成独立轮廓。")
        if abs(_signed_area(loop)) > EPSILON ** 2:
            yield tuple(loop)


def _near_angle(edge: Segment, *, at_end: bool) -> float:
    fraction = 0.001
    delta = subtract(edge.at(1 - fraction), edge.end) if at_end else subtract(edge.at(fraction), edge.start)
    return degrees(atan2(delta[1], delta[0])) % 360


def _loop_geometry(loop: tuple[Segment, ...]) -> Geometry:
    arc = loop[0].arc
    if arc is not None and all(edge.arc is not None and edge.arc.sweep > 0 and same_support(loop[0], edge)
                               for edge in loop) and abs(fsum(edge.arc.sweep for edge in loop) - 360) <= 1e-8:
        return Circle(arc.center, arc.radius)
    return polyline_from_segments(loop, closed=True)


def _tangent(edge: Segment, fraction: float) -> Point:
    if edge.arc is None:
        x, y = subtract(edge.end, edge.start)
    else:
        dx, dy = subtract(edge.at(fraction), edge.arc.center)
        orientation = copysign(1, edge.arc.sweep)
        x, y = -dy * orientation, dx * orientation
    length = hypot(x, y)
    if length == 0:
        raise ValueError("轮廓切线无法定位。")
    return x / length, y / length


def _distance(edge: Segment, point: Point) -> float:
    return dist(edge.at(edge.closest_parameter(point)), point)


def _shift(edge: Segment, amount: float) -> Segment | None:
    if edge.arc is not None:
        span = edge.arc
        radius = number(span.radius - amount * copysign(1, span.sweep))
        if radius <= EPSILON:
            return None
        return circular_segment(ArcSpan(span.center, radius, span.start, span.sweep))
    tx, ty = _tangent(edge, 0)
    dx, dy = -ty * amount, tx * amount
    return Segment((number(edge.start[0] + dx), number(edge.start[1] + dy)),
                   (number(edge.end[0] + dx), number(edge.end[1] + dy)))


def _around_corner(a: Segment, b: Segment, amount: float) -> Segment | None:
    first, last = _tangent(a, 1.0), _tangent(b, 0.0)
    turn = degrees(atan2(cross(first, last), dot(first, last)))
    if abs(turn) < 1e-9 or turn * amount >= 0:
        return None
    start = degrees(atan2(first[0] * amount, -first[1] * amount)) % 360
    return circular_segment(ArcSpan(a.end, abs(amount), start, turn))


def _nearest_parameter(edge: Segment, point: Point, anchor: float) -> float:
    value = edge.parameter(point)
    if edge.arc is not None:
        period = 360 / abs(edge.arc.sweep)
        value += round((anchor - value) / period) * period
    return value


def _offset_chain(edges: Sequence[Segment], *, closed: bool, amount: float, join: str) -> tuple[Segment, ...]:
    shifted = tuple(_shift(edge, amount) for edge in edges)
    if any(edge is None for edge in shifted):
        raise ValueError("偏移后圆弧半径消失，请减小距离。")
    starts, ends = [0.0] * len(edges), [1.0] * len(edges)
    connectors = {}
    for index in range(len(edges) if closed else len(edges) - 1):
        following = (index + 1) % len(edges)
        a, b = shifted[index], shifted[following]
        if dist(a.end, b.start) <= EPSILON:
            continue
        corner = edges[index].end
        if join == "round":
            connector = _around_corner(edges[index], edges[following], amount)
            if connector is not None:
                connectors[index] = connector
                continue
        hits = intersections(a, b, extend_first=True, extend_second=True)
        if not hits:
            raise ValueError("偏移边在角部无交点，请减小距离。")
        hit = min(hits, key=lambda point: dist(corner, point))
        if dist(corner, hit) > abs(amount) * 100 + EPSILON:
            raise ValueError("尖角偏移延长超过偏移距离的 100 倍，请改用圆角连接。")
        ends[index] = _nearest_parameter(a, hit, 1.0)
        starts[following] = _nearest_parameter(b, hit, 0.0)

    result = []
    for index, (edge, first, last) in enumerate(zip(shifted, starts, ends)):
        if not closed and last <= first:
            raise ValueError("偏移后开放轮廓的边消失，请减小距离。")
        piece = edge.portion(first, last)
        if piece.arc is not None and abs(piece.arc.sweep) >= 360:
            raise ValueError("偏移后圆弧超过一周，请减小距离。")
        if piece.length > EPSILON:
            result.append(piece)
        if index in connectors:
            result.append(connectors[index])
    return tuple(result)


def _offset_side(edges: Sequence[Segment], side: str, side_point_mm: Point | None) -> int:
    if side in ("left", "right"):
        return 1 if side == "left" else -1
    if side != "point" or side_point_mm is None:
        raise ValueError("请指定开放轮廓的左、右或拾取侧。")
    picked = point(side_point_mm)
    candidates = []
    for edge in edges:
        fraction = edge.closest_parameter(picked)
        vector = subtract(picked, edge.at(fraction))
        candidates.append((hypot(*vector), cross(_tangent(edge, fraction), vector)))
    nearest = min(distance for distance, _ in candidates)
    signs = {1 if value > 0 else -1 for distance, value in candidates
             if distance <= nearest + EPSILON and abs(value) > EPSILON}
    if len(signs) != 1:
        raise ValueError("拾取点无法确定偏移侧，请在轮廓一侧选择。")
    return signs.pop()


def _offset_boundary(candidates: Sequence[Segment], occupied) -> tuple[Geometry, ...]:
    pairs = _overlapping_pairs(tuple(map(_bounds, candidates)))
    boundaries = []
    for part in _group_pieces((0, edge) for _, edge in _split(candidates, pairs)):
        edge = part.edge
        x, y = edge.at(0.5)
        tx, ty = _tangent(edge, 0.5)
        step = min(edge.length / 100, EPSILON * 16)
        left = occupied((x - ty * step, y + tx * step))
        right = occupied((x + ty * step, y - tx * step))
        if left != right:
            boundaries.append(_directed(part, left))
    return tuple(_loop_geometry(loop) for loop in _trace(boundaries))


def _closed_offset(ring: _Ring, distance: float, *, inside: bool, join: str) -> tuple[Geometry, ...]:
    orientation = 1 if ring.signed_area > 0 else -1
    amount = distance * orientation * (1 if inside else -1)
    if join == "round":
        # The boundary of a disk offset is supported by translated lines,
        # concentric arcs, or circles centered at original vertices. Classify
        # both sides of their split pieces rather than keeping crossed lobes.
        shifted = (_shift(edge, amount) for edge in ring.edges)
        corners = (_around_corner(a, b, amount) for a, b in zip(ring.edges, ring.edges[1:] + ring.edges[:1]))
        candidates = tuple(edge for sequence in (shifted, corners) for edge in sequence if edge is not None)

        def occupied(position: Point) -> bool:
            close = min(_distance(edge, position) for edge in ring.edges) < distance
            contained = ring.contains(position)
            return contained and not close if inside else contained or close

        return _offset_boundary(candidates, occupied)

    chain = _offset_chain(ring.edges, closed=True, amount=amount, join=join)
    rays = tuple(_ray_pieces(chain))

    def occupied(position: Point) -> bool:
        if _winding(rays, position) * orientation <= 0:
            return False
        if inside:
            return ring.contains(position) and min(_distance(edge, position) for edge in ring.edges) >= distance
        return True

    return _offset_boundary(chain, occupied)


def offset_contour(geometry: Geometry, *, distance_mm: float, side: str,
                   side_point_mm: Point | None = None, join: str = "miter") -> tuple[Geometry, ...]:
    """Offset an open path on the picked side or a closed region inward/outward."""
    distance = number(distance_mm)
    if distance <= 0:
        raise ValueError("偏移距离必须大于零。")
    if join not in ("miter", "round"):
        raise ValueError("请选择尖角或圆角连接。")
    if is_closed(geometry):
        if side not in ("inside", "outside"):
            raise ValueError("请指定闭合轮廓向内或向外偏移。")
        if isinstance(geometry, Circle):
            radius = number(geometry.radius + distance * (1 if side == "outside" else -1))
            if radius <= EPSILON:
                raise ValueError("向内偏移后圆半径消失。")
            return (Circle(geometry.center, radius),)
        ring = _ring(geometry)
        origin = ring.edges[0].start
        # Keep the two boundary probes distinct when the drawing is far from the origin.
        recenter = max(map(ulp, origin)) >= EPSILON
        if recenter:
            ring = _ring(translate(geometry, (-origin[0], -origin[1])))
        result = _closed_offset(ring, distance, inside=side == "inside", join=join)
        if not result:
            raise ValueError("偏移后闭合轮廓消失，请减小距离。")
        return tuple(translate(shape, origin) for shape in result) if recenter else result

    edges = segments_of(geometry)
    if not edges or not _simple(edges, closed=False):
        raise ValueError("偏移需要无自交的有效轮廓。")
    amount = distance * _offset_side(edges, side, side_point_mm)
    chain = _offset_chain(edges, closed=False, amount=amount, join=join)
    if not chain or not _simple(chain, closed=False):
        raise ValueError("偏移后的开放轮廓退化或相交，请减小距离。")
    if isinstance(geometry, (Arc,)) or len(chain) == 1:
        return (chain[0].as_geometry(),)
    return (polyline_from_segments(chain, closed=False),)
