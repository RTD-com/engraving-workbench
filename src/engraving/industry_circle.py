"""Independent, bounded orthogonal circle-array construction, in design millimetres.

The boundary is a single circle or an explicitly closed, axis-aligned rectangle.
Grid anchor and pitch are specified in drawing space. There is no hole/obstacle
inference, relaxation, material-removal meaning, or attempt to reproduce a
proprietary placement algorithm. No document, selection or history is mutated.
"""
from fractions import Fraction
from math import ceil, floor
from uuid import uuid4

from .document import Entity
from .geometry import Circle, Polyline, number, validate_extents
from .geometry_review import require_new_shape


MAX_PATTERN_CIRCLES = 256
MAX_GRID_PROBES = 1024


def _mm(value):
    try:
        f = number(value)
    except OverflowError as exc:
        raise ValueError("毫米数值超过可表示范围。") from exc
    if isinstance(value, int) and f != value:
        raise ValueError("毫米整数在工程坐标中不能精确表示。")
    return Fraction(f)


def _pair(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("需要明确的 X、Y 毫米数值。")
    return _mm(value[0]), _mm(value[1])


def _region(shape, inset, radius):
    """Return exact centre limits (including disk radius) and optional disk test."""
    if isinstance(shape, Circle):
        cx, cy = _pair(shape.center)
        outer = _mm(shape.radius)
        if outer <= 0:
            raise ValueError("圆形设计边界半径必须为正。")
        require_new_shape(shape)
        validate_extents(shape)
        if radius == outer:
            raise ValueError("填充圆不能与原圆边界重合。")
        span = outer - inset
        if span < 0:
            raise ValueError("圆半径和边界净距超过可用区域。")
        return (cx-span, cy-span, cx+span, cy+span), (cx, cy, span*span)

    if isinstance(shape, Polyline) and shape.closed is True and len(shape.vertices) == 4:
        vertices = tuple(_pair(v.xy) for v in shape.vertices)
        if any(_mm(v.bulge) != 0 for v in shape.vertices):
            raise ValueError("含弧段的边界不能按矩形填充。")
        xs = {x for x, _ in vertices}
        ys = {y for _, y in vertices}
        if len(xs) == 2 and len(ys) == 2 and len(set(vertices)) == 4 and all(
                (x1 == x2) != (y1 == y2)
                for (x1, y1), (x2, y2) in zip(vertices, vertices[1:] + vertices[:1])):
            return (min(xs)+inset, min(ys)+inset, max(xs)-inset, max(ys)-inset), None
    raise ValueError("仅支持单个真圆或依边顺序闭合的四角轴对齐直线矩形，不按包围框代替轮廓。")


def _in_disk(x, y, disk):
    if disk is None:
        return True
    cx, cy, span2 = disk
    return (x-cx)**2 + (y-cy)**2 <= span2


def circle_pattern(boundary: Entity, *, radius_mm, pitch_mm, anchor_mm, edge_gap_mm) -> tuple[Entity, ...]:
    """Return fresh native design circles, in ascending row (Y) then column (X).

    pitch_mm is centre-to-centre, and the edge gap is *only* to the chosen
    boundary. Zero edge gap permits tangency. No other drawing or reference
    entity is read, copied or considered as an obstacle. Caller binds the exact
    preview, validates the layer and project IDs, and commits one transaction.
    """
    r, gap = _mm(radius_mm), _mm(edge_gap_mm)
    px, py = _pair(pitch_mm)
    ax, ay = _pair(anchor_mm)
    if r <= 0 or gap < 0 or min(px, py) < 2*r:
        raise ValueError("半径须为正，边界净距不得为负，X 和 Y 的圆心距均不得小于直径。")
    box, disk = _region(boundary.geometry, r + gap, r)
    xmin, ymin, xmax, ymax = box
    i0, i1 = ceil((xmin-ax)/px), floor((xmax-ax)/px)
    j0, j1 = ceil((ymin-ay)/py), floor((ymax-ay)/py)
    if i0 > i1 or j0 > j1:
        raise ValueError("当前半径、边界净距及网格定位没有可放置的圆。")
    if (i1-i0+1)*(j1-j0+1) > MAX_GRID_PROBES:
        raise ValueError(f"网格超过 {MAX_GRID_PROBES} 个候选格位，请增大间距或缩小边界。")

    shapes = []
    accepted = []  # actual stored centres, for a final non-overlap witness
    diameter = 2*r
    for j in range(j0, j1+1):
        y = ay + j*py
        for i in range(i0, i1+1):
            x = ax + i*px
            if not _in_disk(x, y, disk):
                continue
            # Only one rounding from rational lattice to stored binary64.
            # A centre cannot shift across half a cell or outside the inset,
            # even for subnormal pitch / a far-origin or tangent boundary.
            cx, cy = float(x), float(y)
            sx, sy = Fraction(cx), Fraction(cy)
            if (abs(sx-x)*2 >= px or abs(sy-y)*2 >= py or
                    not (xmin <= sx <= xmax and ymin <= sy <= ymax and _in_disk(sx, sy, disk))):
                raise ValueError("圆心写入工程后的坐标不能保持网格位置或边界净距。")
            # Stored Y is nondecreasing; only rows closer than one diameter
            # can overlap. Exact comparisons allow real tangencies with no
            # hidden epsilon, and catch collisions introduced by rounding.
            for oldx, oldy in reversed(accepted):
                dy = sy-oldy
                if dy >= diameter:
                    break
                dx = sx-oldx
                if abs(dx) < diameter and dx*dx + dy*dy < diameter*diameter:
                    raise ValueError("工程坐标舍入会使填充圆相交或重合，未生成。")
            if len(shapes) == MAX_PATTERN_CIRCLES:
                raise ValueError(f"此排列超过 {MAX_PATTERN_CIRCLES} 个圆，不截断结果。")
            shape = Circle((cx, cy), float(r))
            require_new_shape(shape)
            validate_extents(shape)
            shapes.append(shape)
            accepted.append((sx, sy))
    if not shapes:
        raise ValueError("当前圆形边界内没有符合净距的网格圆心。")

    result = tuple(Entity(uuid4().hex, shape, boundary.layer, boundary.color) for shape in shapes)
    if len({boundary.id, *(item.id for item in result)}) != len(result) + 1:
        raise ValueError("不能分配唯一的新图元 ID。")
    return result
