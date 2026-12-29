"""Analytic feature positions for the workbench's planar geometry."""

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from fractions import Fraction
from math import cos, dist, isfinite, radians, remainder, sin
import re
from typing import Literal

from .document import Drawing
from .geometry import Arc, BezierPath, CurveChain, Bounds, Circle, DesignPoint, EditableText, Ellipse, Geometry, Line, Point, Polyline, arc_span, bounds_of, bulge_span, number, point
from .path_text import PathText
from .segments import Segment, intersections, same_support, segments_of


type SnapKind = Literal["endpoint", "midpoint", "center", "intersection"]
SNAP_ORDER: dict[SnapKind, int] = {"endpoint": 0, "midpoint": 1, "center": 2, "intersection": 3}
DEFAULT_SNAP_KINDS = ("endpoint", "midpoint", "center")
type AlignMode = Literal["left", "center_x", "right", "bottom", "center_y", "top"]
ARRAY_LIMIT = 10_000


# Desktop point-entry helpers. The public snap_point schema and existing feature
# candidate ordering deliberately remain unchanged.
_POINT_ENTRY_LIMIT = 160
_EXPRESSION_NODE_LIMIT = 48
_EXPRESSION_DEPTH_LIMIT = 16
_DECIMAL_EXPRESSION = re.compile(r"[0-9eE+*/(). \t-]+")


def _coordinate_number(text: str) -> float:
    text = text.strip()
    if not text or not _DECIMAL_EXPRESSION.fullmatch(text):
        raise ValueError("请输入有限十进制数字或 +、-、*、/ 算式。")
    try:
        parsed = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError, RecursionError) as error:
        raise ValueError("坐标算式无效。") from error
    if sum(1 for _ in ast.walk(parsed)) > _EXPRESSION_NODE_LIMIT:
        raise ValueError("坐标算式过于复杂。")

    def read(node, depth=0) -> Fraction:
        if depth > _EXPRESSION_DEPTH_LIMIT:
            raise ValueError("坐标算式嵌套过深。")
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            # Use the typed decimal, not the rounded float from the AST.
            # Reject extreme exponents before constructing a large denominator.
            number(node.value)
            token = text[node.col_offset:node.end_col_offset]
            if node.value == 0:
                if re.search(r"[1-9]", token.lower().partition("e")[0]):
                    raise ValueError("坐标小于可表示精度。")
                return Fraction(0)
            return Fraction(token)
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            value = read(node.operand, depth + 1)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            a, b = read(node.left, depth + 1), read(node.right, depth + 1)
            if isinstance(node.op, ast.Add):
                result = a + b
            elif isinstance(node.op, ast.Sub):
                result = a - b
            elif isinstance(node.op, ast.Mult):
                result = a * b
            else:
                result = a / b
            if result and not float(result):
                raise ValueError("坐标算式结果小于可表示精度。")
            return result
        raise ValueError("坐标仅支持数字、括号及加减乘除。")

    try:
        return number(float(read(parsed.body)))
    except (OverflowError, ZeroDivisionError) as error:
        raise ValueError("坐标算式溢出或除以零。") from error


def parse_point_entry(text: str, anchor: Point | None = None) -> Point:
    """Read explicit absolute, previous-point relative or polar coordinates in mm/degrees.

    This local input is not a Python program, and is intentionally bounded.
    Relative precision loss cannot silently turn a nonzero component into zero.
    """
    if not isinstance(text, str) or not 0 < len(text) <= _POINT_ENTRY_LIMIT:
        raise ValueError("请输入不超过 160 字符的两个坐标分量。")
    text = text.strip().replace("，", ",")
    mode = text[:1]
    if mode in ("@", "~"):
        text = text[1:]
    if text.count(",") != 1:
        raise ValueError("请用逗号分隔两个坐标分量。")
    a, b = (_coordinate_number(item) for item in text.split(","))
    if mode not in ("@", "~"):
        return point((a, b))
    if anchor is None:
        raise ValueError("相对或极坐标需要先确定上一点。")
    x, y = point(anchor)
    if mode == "~":
        angle = remainder(b, 360)
        # Cardinal directions must not acquire floating-point sine/cosine residue.
        cardinal = {0: (1, 0), 90: (0, 1), -90: (0, -1), 180: (-1, 0), -180: (-1, 0)}
        ux, uy = cardinal[angle] if angle in cardinal else (cos(radians(angle)), sin(radians(angle)))
        length = a
        a, b = number(length * ux), number(length * uy)
        if length and angle not in cardinal and (a == 0 or b == 0):
            raise ValueError("极坐标位移小于可表示精度。")
    result = point((x + a, y + b))
    if (a and result[0] == x) or (b and result[1] == y):
        raise ValueError("相对位移小于当前坐标精度。")
    return result


def resolve_mouse_snap(position: Point, hit: dict | None, anchor: Point | None = None) -> dict | None:
    """Apply an optional exact axis constraint to the existing nearest feature.

    A feature off the chosen axis is not projected and called a feature. We
    intentionally do not search for a different, farther feature.
    """
    if anchor is None:
        return hit
    x, y = position
    ax, ay = anchor
    dx, dy = abs(x - ax), abs(y - ay)
    if not isfinite(dx) or not isfinite(dy):
        dx, dy = abs(x / 2 - ax / 2), abs(y / 2 - ay / 2)
    horizontal = dx >= dy
    axis = "horizontal" if horizontal else "vertical"
    if hit is not None and (hit["point_mm"][1] == ay if horizontal else hit["point_mm"][0] == ax):
        return {**hit, "orthogonal_axis": axis}
    projected = (x, ay) if horizontal else (ax, y)
    return {"kind": "orthogonal", "orthogonal_axis": axis, "point_mm": list(projected)}


def alignment_delta(reference: Bounds, moving: Bounds, mode: AlignMode) -> Point:
    match mode:
        case "left":
            return reference.min_x - moving.min_x, 0.0
        case "center_x":
            return ((reference.min_x / 2 + reference.max_x / 2) -
                    (moving.min_x / 2 + moving.max_x / 2), 0.0)
        case "right":
            return reference.max_x - moving.max_x, 0.0
        case "bottom":
            return 0.0, reference.min_y - moving.min_y
        case "center_y":
            return (0.0, (reference.min_y / 2 + reference.max_y / 2) -
                    (moving.min_y / 2 + moving.max_y / 2))
        case "top":
            return 0.0, reference.max_y - moving.max_y
        case _:
            raise ValueError("请选择有效的对齐方向。")


def array_copy_count(rows: int, columns: int, selection_size: int) -> int:
    if type(rows) is not int or type(columns) is not int or min(rows, columns) < 1:
        raise ValueError("阵列行数和列数必须是正整数。")
    return (rows * columns - 1) * selection_size


def rectangular_offsets(rows, columns, selection_size, dx, dy, limit):
    count = array_copy_count(rows, columns, selection_size)
    if count > limit or (columns > 1 and dx == 0) or (rows > 1 and dy == 0):
        raise ValueError(f"阵列步距须非零，单次新增上限为 {limit:,}。")
    return (point((column * dx, row * dy))
            for row in range(rows) for column in range(columns) if row or column)


def polar_angles(count, selection_size, sweep, limit):
    if type(count) is not int or count < 2 or not selection_size or (count - 1) * selection_size > limit:
        raise ValueError(f"环形阵列需至少两个位置，单次最多新增 {limit:,} 个对象。")
    sweep = number(sweep)
    if not 0 < abs(sweep) <= 360:
        raise ValueError("环形阵列的总角度绝对值须大于 0° 且不超过 360°。")
    step = sweep / (count if abs(sweep) == 360 else count - 1)
    return (index * step for index in range(1, count))


@dataclass(frozen=True, slots=True)
class SnapCandidate:
    entity_id: str
    kind: SnapKind
    point: Point


def _midpoint(left: Point, right: Point) -> Point:
    return (left[0] / 2 + right[0] / 2, left[1] / 2 + right[1] / 2)


def _feature_points(geometry: Geometry) -> Iterator[tuple[SnapKind, Point]]:
    match geometry:
        case PathText():
            return  # the detached master anchor is not a visible baseline/contour endpoint
        case EditableText(anchor_mm=location):
            yield "endpoint", location  # insertion anchor, not a contour or glyph corner
        case DesignPoint(location):
            yield "endpoint", location
        case Line(start, end):
            yield "endpoint", start
            yield "endpoint", end
            yield "midpoint", _midpoint(start, end)
        case Ellipse(center, _, _) | Circle(center, _):
            yield "center", center
        case Arc():
            span = arc_span(geometry)
            yield "endpoint", span.at(geometry.start_angle)
            yield "endpoint", span.at(geometry.end_angle)
            yield "midpoint", span.at(span.start + span.sweep / 2)
            yield "center", span.center
        case Polyline(vertices, _):
            for vertex in vertices:
                yield "endpoint", vertex.xy
            for first, second in geometry.segments():
                if first.xy == second.xy:
                    continue
                middle = _midpoint(first.xy, second.xy)
                span = bulge_span(first, second)
                if span is None:
                    yield "midpoint", middle
                else:
                    # Compute the sagitta from the chord so a distant center does not cancel it.
                    half_bulge = first.bulge / 2
                    yield "midpoint", (middle[0] + (second.y - first.y) * half_bulge,
                                       middle[1] - (second.x - first.x) * half_bulge)
                    yield "center", span.center
        case CurveChain(start, steps, closed):
            yield "endpoint", start
            for i, step in enumerate(steps):
                if not closed or i < len(steps)-1:
                    yield "endpoint", step.end
        case BezierPath(points):
            for anchor in points[::3]:
                yield "endpoint", anchor


def snap_candidates(drawing: Drawing) -> tuple[SnapCandidate, ...]:
    hidden = {layer.name.casefold() for layer in drawing.layers if not layer.visible}
    return tuple(SnapCandidate(entity.id, kind, position)
                 for entity in drawing.entities if entity.layer.casefold() not in hidden
                 for kind, position in _feature_points(entity.geometry))


def nearest_snap(candidates: tuple[SnapCandidate, ...], position: Point,
                 tolerance: float, kinds: set[SnapKind]) -> dict | None:
    nearest = min(
        ((dist(position, candidate.point), candidate) for candidate in candidates if candidate.kind in kinds),
        key=lambda entry: (entry[0], SNAP_ORDER[entry[1].kind]),
        default=None,
    )
    if nearest is None or nearest[0] > tolerance:
        return None
    distance, candidate = nearest
    return {"point_mm": list(candidate.point), "kind": candidate.kind,
            "entity_id": candidate.entity_id, "distance_mm": distance}


def intersection_segments(drawing: Drawing) -> tuple[tuple[str, Bounds, Segment], ...]:
    hidden = {layer.name.casefold() for layer in drawing.layers if not layer.visible}
    return tuple((entity.id, bounds_of(segment.as_geometry()), segment)
                 for entity in drawing.entities if entity.layer.casefold() not in hidden
                 and not isinstance(entity.geometry, (BezierPath, CurveChain, EditableText, Ellipse))
                 for segment in segments_of(entity.geometry))


def nearest_intersection(segments: tuple[tuple[str, Bounds, Segment], ...], position: Point,
                         tolerance: float) -> dict | None:
    x, y = position
    candidates = [(entity_id, segment) for entity_id, bounds, segment in segments
                  if bounds.min_x - tolerance <= x <= bounds.max_x + tolerance
                  and bounds.min_y - tolerance <= y <= bounds.max_y + tolerance]
    best = None
    for (first_id, first), (second_id, second) in combinations(candidates, 2):
        if same_support(first, second):
            continue
        shared_ends = (set((first.start, first.end)) & set((second.start, second.end))
                       if first_id == second_id else ())
        for point in intersections(first, second):
            distance = dist(point, position)
            if (distance <= tolerance and point not in shared_ends
                    and (best is None or distance < best["distance_mm"])):
                best = {"point_mm": list(point), "kind": "intersection", "entity_id": first_id,
                        "entity_ids": list(dict.fromkeys((first_id, second_id))), "distance_mm": distance}
                if distance == 0:
                    return best
    return best
