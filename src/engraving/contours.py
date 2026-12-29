"""Path construction and node, intersection and corner editing."""

from collections import defaultdict
from collections.abc import Sequence
from math import dist, floor, hypot, sqrt

from .geometry import Arc, ArcSpan, Circle, Geometry, Line, Point, Polyline, Vertex
from .segments import (
    EPSILON, Segment, angle_at, cross, dot, intersections, is_closed, polyline_from_segments,
    same_support, segments_of, subtract,
)


def require_segments(geometry: Geometry) -> tuple[Segment, ...]:
    result = segments_of(geometry)
    if not result:
        raise ValueError("轮廓没有有效的线段或圆弧。")
    return result


def endpoint_links(paths: Sequence[Sequence[Segment]], tolerance: float, *, max_links: int | None = None,
                   reject_branches: bool = False):
    """Index ends within the user tolerance, keeping ambiguous matches visible."""
    ends = {(index, side): position for index, path in enumerate(paths)
            for side, position in enumerate((path[0].start, path[-1].end))}
    links = {key: [] for key in ends}
    cells = defaultdict(list)
    link_count = 0
    for key, position in ends.items():
        x, y = position
        if tolerance == 0 or max(abs(x), abs(y)) > tolerance * 1e15:
            cell = position
            neighbors = (cell,)
        else:
            cell = floor(x / tolerance), floor(y / tolerance)
            neighbors = ((cell[0] + dx, cell[1] + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
        for neighbor in neighbors:
            for other in cells[neighbor]:
                path = paths[key[0]]
                if key[0] == other[0] and len(path) == 1 and path[0].arc is None:
                    continue
                if dist(ends[other], position) <= tolerance:
                    if reject_branches and (links[key] or links[other]):
                        raise ValueError("端点存在分叉或多种连接，请缩小选区或容差。")
                    link_count += 1
                    if max_links is not None and link_count > max_links:
                        raise ValueError("端点过于密集，无法完整列出关系，请缩小选区或容差。")
                    links[key].append(other)
                    links[other].append(key)
        cells[cell].append(key)
    return ends, links


def join_paths(geometries: Sequence[Geometry], tolerance: float) -> Polyline:
    if any(is_closed(geometry) for geometry in geometries):
        raise ValueError("拼接需要开放轮廓。")
    paths = [require_segments(geometry) for geometry in geometries]
    if not paths:
        raise ValueError("请选择要拼接的开放轮廓。")
    ends, links = endpoint_links(paths, tolerance, reject_branches=True)
    start = next((key for key, neighbors in links.items() if not neighbors), (0, 0))
    current = start
    visited = set()
    joined = []
    closed = False
    while current[0] not in visited:
        index, side = current
        visited.add(index)
        path = paths[index] if side == 0 else tuple(piece.reversed() for piece in reversed(paths[index]))
        if joined and joined[-1].end != path[0].start:
            joined.append(Segment(joined[-1].end, path[0].start))
        joined.extend(path)
        unpaired = links[(index, 1 - side)]
        if not unpaired:
            break
        current = unpaired[0]
        if current == start:
            closed = True
            if joined[-1].end != ends[start]:
                joined.append(Segment(joined[-1].end, ends[start]))
            break
    if len(visited) != len(paths):
        raise ValueError("选区含无法在容差内连接的多个轮廓。")
    if closed and all(piece.arc is None and same_support(joined[0], piece) for piece in joined):
        raise ValueError("共线线段无法形成闭合轮廓。")
    return polyline_from_segments(joined, closed=closed)


def close_path(geometry: Geometry) -> Geometry:
    if is_closed(geometry):
        return geometry
    path = require_segments(geometry)
    if all(piece.arc is None and same_support(path[0], piece) for piece in path):
        raise ValueError("共线线段无法形成闭合轮廓。")
    if path[-1].end != path[0].start:
        path += (Segment(path[-1].end, path[0].start),)
    return polyline_from_segments(path, closed=True)


def edit_path_node(geometry: Geometry, operation: str, index: int, position: Point | None) -> Polyline:
    if not isinstance(geometry, Polyline):
        raise ValueError("节点编辑需要多段线。")
    vertices = list(geometry.vertices)
    if type(index) is not int or not 0 <= index < len(vertices):
        raise ValueError("节点编号超出轮廓范围。")
    vertex = vertices[index]
    if operation == "move" and position is not None:
        vertices[index] = Vertex(*position, vertex.bulge)
        adjacent = (index - 1, index + 1) if geometry.closed else tuple(
            i for i in (index - 1, index + 1) if 0 <= i < len(vertices)
        )
        if any(vertices[i % len(vertices)].xy == position for i in adjacent):
            raise ValueError("节点不能与相邻节点重合。")
    elif operation == "delete":
        if len(vertices) <= (3 if geometry.closed and not any(v.bulge for v in vertices) else 2):
            raise ValueError("删除后轮廓的节点不足。")
        if index > 0 or geometry.closed:
            previous = vertices[index - 1]
            vertices[index - 1] = Vertex(*previous.xy)
        del vertices[index]
    elif operation == "insert" and position is not None:
        if not geometry.closed and index == len(vertices) - 1:
            raise ValueError("请选择一段的起始节点。")
        following = vertices[(index + 1) % len(vertices)]
        segment = require_segments(Polyline((vertex, following)))[0]
        fraction = segment.closest_parameter(position)
        if fraction in (0, 1):
            raise ValueError("插入点需要位于该段内部。")
        first, second = segment.portion(0, fraction), segment.portion(fraction, 1)
        vertices[index] = Vertex(*first.start, first.bulge)
        vertices.insert(index + 1, Vertex(*first.end, second.bulge))
    else:
        raise ValueError("节点操作应为移动、插入或删除。")
    return Polyline(tuple(vertices), geometry.closed)


def _position(path: Sequence[Segment], picked: Point) -> float:
    candidates = []
    for index, segment in enumerate(path):
        fraction = segment.closest_parameter(picked)
        candidates.append((dist(segment.at(fraction), picked), index + fraction))
    return min(candidates)[1]


def _path_slice(path: Sequence[Segment], start: float, end: float) -> tuple[Segment, ...]:
    result = []
    for index in range(floor(start), floor(end) + 1):
        piece = path[index % len(path)]
        low, high = max(0.0, start - index), min(1.0, end - index)
        if high > low and (high - low) * piece.length > EPSILON:
            result.append(piece.portion(low, high))
    return tuple(result)


def _edited_geometry(source: Geometry, path: tuple[Segment, ...]) -> Geometry:
    if not isinstance(source, Polyline):
        if len(path) == 1:
            return path[0].as_geometry()
        first, last = path[0], path[-1]
        if first.arc is not None and all(same_support(first, piece) and piece.arc is not None
                                         for piece in path):
            sweep = sum(piece.arc.sweep for piece in path if piece.arc is not None)
            if abs(sweep) < 360 - 1e-10:
                merged = ArcSpan(first.arc.center, first.arc.radius, first.arc.start, sweep)
                return Segment(first.start, last.end, merged).as_geometry()
    return polyline_from_segments(path, closed=False)


def break_path(geometry: Geometry, picked: Point) -> tuple[Geometry, ...]:
    path = require_segments(geometry)
    cut = _position(path, picked)
    if is_closed(geometry):
        opened = _path_slice(path, cut, cut + len(path))
        return (polyline_from_segments(opened, closed=False),)
    before, after = _path_slice(path, 0, cut), _path_slice(path, cut, len(path))
    if not before or not after:
        raise ValueError("打断点需要位于开放轮廓内部。")
    return _edited_geometry(geometry, before), _edited_geometry(geometry, after)


def trim_path(geometry: Geometry, cutters: Sequence[Geometry], picked: Point) -> tuple[Geometry, ...]:
    path = require_segments(geometry)
    edges = tuple(piece for cutter in cutters for piece in segments_of(cutter))
    closed = is_closed(geometry)
    count = len(path)
    cuts = []
    for index, target in enumerate(path):
        for edge in edges:
            for hit in intersections(target, edge):
                location = index + target.closest_parameter(hit)
                if closed:
                    location %= count
                if (closed or 0 < location < count) and all(abs(location - previous) > 1e-10 for previous in cuts):
                    cuts.append(location)
    if len(cuts) < (2 if closed else 1):
        raise ValueError("边界没有给出足够的有效修剪交点。")
    cuts.sort()
    pick = _position(path, picked)
    if closed:
        pick %= count
        if pick < cuts[0]:
            pick += count
        cuts.append(cuts[0] + count)
    else:
        cuts = [0.0, *cuts, float(count)]
    interval = next(((low, high) for low, high in zip(cuts, cuts[1:]) if low + 1e-10 < pick < high - 1e-10), None)
    if interval is None and not closed:
        interval = (cuts[0], cuts[1]) if pick == 0 else (cuts[-2], cuts[-1]) if pick == count else None
    if interval is None:
        raise ValueError("请在要移除的段内拾取一点。")
    low, high = interval
    if closed:
        keep = (_path_slice(path, high, low + count),)
    else:
        keep = (_path_slice(path, 0, low), _path_slice(path, high, count))
    return tuple(_edited_geometry(geometry, pieces) for pieces in keep if pieces)


def extend_path(geometry: Geometry, cutters: Sequence[Geometry], endpoint: str) -> Geometry:
    if is_closed(geometry) or endpoint not in ("start", "end"):
        raise ValueError("延伸需要开放轮廓和指定的起点或终点。")
    path = require_segments(geometry)
    target = path[0].reversed() if endpoint == "start" else path[-1]
    options = []
    for cutter in cutters:
        for edge in segments_of(cutter):
            for hit in intersections(target, edge, extend_first=True):
                fraction = target.parameter(hit)
                if fraction > 1 and (fraction - 1) * target.length > EPSILON:
                    options.append(fraction)
    if not options:
        raise ValueError("指定端点的延伸方向没有边界交点。")
    segment = target.portion(0, min(options))
    if endpoint == "start":
        revised = (segment.reversed(), *path[1:])
    else:
        revised = (*path[:-1], segment)
    return _edited_geometry(geometry, revised)


def _corner(first: Point, joint: Point, second: Point, radius: float | None,
            distances: tuple[float, float] | None) -> Segment:
    a, b = subtract(first, joint), subtract(second, joint)
    length_a, length_b = hypot(*a), hypot(*b)
    if not length_a or not length_b:
        raise ValueError("角点邻边均需为非零直线。")
    u, v = (a[0] / length_a, a[1] / length_a), (b[0] / length_b, b[1] / length_b)
    turn = cross(u, v)
    if abs(turn) <= 1e-10:
        raise ValueError("平行或共线邻边无法生成角部。")
    cosine = dot(u, v)
    if radius is not None:
        tangent = radius * ((1 + cosine) / abs(turn) if cosine >= 0 else abs(turn) / (1 - cosine))
        distances = tangent, tangent
    if distances is None or not (0 < distances[0] < length_a and 0 < distances[1] < length_b):
        raise ValueError("角部尺寸超出邻边可用长度。")
    p = joint[0] + distances[0] * u[0], joint[1] + distances[0] * u[1]
    q = joint[0] + distances[1] * v[0], joint[1] + distances[1] * v[1]
    if radius is None:
        return Segment(p, q)
    sign = 1 if turn < 0 else -1
    center = p[0] + sign * u[1] * radius, p[1] - sign * u[0] * radius
    start, end = angle_at(center, p), angle_at(center, q)
    sweep = sign * ((sign * (end - start)) % 360)
    return Segment(p, q, ArcSpan(center, radius, start, sweep))


def line_corner(first: Line, second: Line, picked: Point, radius: float | None,
                distances: tuple[float, float] | None) -> tuple[Line, Line, Geometry]:
    pairs = [(a, b) for a in (first.start, first.end) for b in (second.start, second.end) if dist(a, b) <= EPSILON]
    if len(pairs) != 1:
        raise ValueError("请选择恰好共享一个端点的两条直线。")
    left, right = min(pairs, key=lambda pair: dist(pair[0], picked))
    far_a = first.end if left == first.start else first.start
    far_b = second.end if right == second.start else second.start
    cap = _corner(far_a, left, far_b, radius, distances)
    edited_a = Line(cap.start, far_a) if left == first.start else Line(far_a, cap.start)
    edited_b = Line(cap.end, far_b) if right == second.start else Line(far_b, cap.end)
    return edited_a, edited_b, cap.as_geometry()


def polyline_corner(geometry: Polyline, picked: Point, radius: float | None,
                    distances: tuple[float, float] | None) -> Polyline:
    vertices = geometry.vertices
    count = len(vertices)
    candidates = range(count) if geometry.closed else range(1, count - 1)
    candidates = [index for index in candidates if vertices[index - 1].bulge == vertices[index].bulge == 0]
    if not candidates:
        raise ValueError("未找到由两条直段组成的角点。")
    index = min(candidates, key=lambda candidate: dist(picked, vertices[candidate].xy))
    cap = _corner(vertices[index - 1].xy, vertices[index].xy, vertices[(index + 1) % count].xy, radius, distances)
    return Polyline(vertices[:index] + (Vertex(*cap.start, cap.bulge), Vertex(*cap.end)) + vertices[index + 1:],
                    geometry.closed)
