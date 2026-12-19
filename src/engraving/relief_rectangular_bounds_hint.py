"""S20 remediation for rounded native grid boundaries. Never edits a declaration."""

from fractions import Fraction as F
from math import isfinite

from . import relief_finishing as base


def _projections(bounds, shifts):
    # Flat checks the exact box. Ball also checks the drawing view and the
    # drawing→work→drawing representation (relief_ball_finishing._build).
    exact = tuple(v + d for v, d in zip(bounds, shifts, strict=True))
    shown = tuple(F(float(v)) for v in exact)
    returned = tuple(F(float(v) - float(d)) + d for v, d in zip(shown, shifts, strict=True))
    return exact, shown, returned


def _inside(box, area):
    l, b, r, t = box
    x, y, right, top = area
    return x <= l < r <= right and y <= b < t <= top


def inner_candidate(grid, setup):
    """Return narrower bound inputs only if all existing rectangular XY projections fit.

    The caller supplies a normalized setup and an existing bounds failure.
    This does not check cutter clearance, paths, available machining data or
    physical safety, and is not a different acceptance rule for either solver.
    """
    if grid.nx < 2 or grid.ny < 2:
        return None
    work = tuple(map(F, setup["bounds_work_mm"]))
    ox, oy = setup["frame"]["origin_drawing_xy_mm"]
    offsets = (ox, oy, ox, oy)
    shifts = tuple(map(F, offsets))

    # Diagnose a handoff from the rounded grid extent, not an arbitrarily
    # oversized request. A different rectangle is for the operator to choose.
    shown = tuple(a - b for a, b in zip((*grid.origin_xy_mm, *grid.last_xy_mm), offsets, strict=True))
    if not all(map(isfinite, shown)) or not _inside(work, tuple(map(F, shown))):
        return None

    x, y = map(F, grid.origin_xy_mm)
    dx, dy = map(F, grid.pitch_xy_mm)
    limit = F(base._LIMIT_MM)
    area = (max(x, -limit), max(y, -limit),
            min(x + dx * (grid.nx - 1), limit), min(y + dy * (grid.ny - 1), limit))
    if not base._positive_bounds(area) or all(_inside(box, area) for box in _projections(work, shifts)):
        return None

    # Round inwards in drawing coordinates before providing a work value.
    # A single work-frame ULP is not enough when the drawing origin is far away.
    display = (base._up(area[0]), base._up(area[1]), base._down(area[2]), base._down(area[3]))
    caps = tuple(F(v) - d for v, d in zip(display, shifts, strict=True))
    narrower = (base._up(max(work[0], caps[0])), base._up(max(work[1], caps[1])),
                base._down(min(work[2], caps[2])), base._down(min(work[3], caps[3])))
    candidate = tuple(map(F, narrower))
    if not _inside(candidate, work) or candidate == work:
        return None
    if not all(_inside(box, area) for box in _projections(candidate, shifts)):
        return None
    return narrower


def explain(error, grid, setup):
    unchanged = str(error)
    if error.code != "RELIEF_FINISHING_BOUNDS":
        return unchanged
    candidate = inner_candidate(grid, setup)
    if candidate is None:
        return unchanged
    return (f"{unchanged}\n"
            f"可核对的网格内侧输入（当前工件 XY 毫米，左、下、右、上）：{list(candidate)}。\n"
            "请自行核对并手动填入；这里只证明该矩形在原生网格内，不验证刀具、路径或设备安全。")
