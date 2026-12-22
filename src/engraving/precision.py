"""Analytic feature positions for the workbench's planar geometry."""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from math import dist
from typing import Literal

from .document import Drawing
from .geometry import Arc, BezierPath, Bounds, Circle, Geometry, Line, Point, Polyline, arc_span, bounds_of, bulge_span
from .segments import Segment, intersections, same_support, segments_of


type SnapKind = Literal["endpoint", "midpoint", "center", "intersection"]
SNAP_ORDER: dict[SnapKind, int] = {"endpoint": 0, "midpoint": 1, "center": 2, "intersection": 3}
DEFAULT_SNAP_KINDS = ("endpoint", "midpoint", "center")
type AlignMode = Literal["left", "center_x", "right", "bottom", "center_y", "top"]
ARRAY_LIMIT = 10_000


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


@dataclass(frozen=True, slots=True)
class SnapCandidate:
    entity_id: str
    kind: SnapKind
    point: Point


def _midpoint(left: Point, right: Point) -> Point:
    return (left[0] / 2 + right[0] / 2, left[1] / 2 + right[1] / 2)


def _feature_points(geometry: Geometry) -> Iterator[tuple[SnapKind, Point]]:
    match geometry:
        case Line(start, end):
            yield "endpoint", start
            yield "endpoint", end
            yield "midpoint", _midpoint(start, end)
        case Circle(center, _):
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
                 and not isinstance(entity.geometry, BezierPath)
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
