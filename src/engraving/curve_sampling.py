"""Flatten Bézier curves with a bound measured against the finite chord."""

from collections.abc import Iterator, Sequence
from math import hypot

from .geometry import Point, number


def _chord_distance(point: Point, start: Point, end: Point) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = number(hypot(dx, dy))
    px, py = point[0] - start[0], point[1] - start[1]
    if not length:
        return hypot(px, py)
    ux, uy = dx / length, dy / length
    projection = min(length, max(0, px * ux + py * uy))
    return hypot(px - projection * ux, py - projection * uy)


def flatten_bezier(controls: Sequence[Point], tolerance: float, depth: int = 0) -> Iterator[Point]:
    """Yield chord endpoints after the caller's initial point."""
    start, end = controls[0], controls[-1]
    # The Bézier curve is inside the convex hull of its control points.
    if all(_chord_distance(point, start, end) <= tolerance for point in controls[1:-1]):
        yield end
        return
    if depth == 40:
        raise ValueError("曲线尺寸过大，无法按给定弦差生成多段线。")
    left, right = [start], [end]
    level = controls
    while len(level) > 1:
        level = [(a[0] / 2 + b[0] / 2, a[1] / 2 + b[1] / 2) for a, b in zip(level, level[1:])]
        left.append(level[0])
        right.append(level[-1])
    yield from flatten_bezier(left, tolerance, depth + 1)
    yield from flatten_bezier(right[::-1], tolerance, depth + 1)
