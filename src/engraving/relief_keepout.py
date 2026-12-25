"""One explicit closed rectangular keep-out within a rectangular relief domain."""

from fractions import Fraction as F
from functools import cache

from . import relief_finishing as core
from .document import WorkbenchError


def _within(outer, inner):
    x0, y0, x1, y1 = outer
    a, b, c, d = inner
    return x0 < a < c < x1 and y0 < b < d < y1


def parameters(setup, keepout_work_mm):
    try:
        if type(keepout_work_mm) not in (list, tuple) or len(keepout_work_mm) != 4:
            raise ValueError("保留框须明确填写工件毫米 [左、下、右、上]。")
        keepout = list(map(core._bounded, keepout_work_mm))
        if not _within(setup["bounds_work_mm"], keepout):
            raise ValueError("闭合保留矩形须严格位于外矩形内，不能触边、退化或越界。")
        return keepout
    except (TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_RELIEF_RECTANGULAR_KEEPOUT", str(error)) from error


def _domains(outer, keepout, shift):
    canonical = (outer, keepout)
    drawing = tuple(tuple(v + o for v, o in zip(box, shift, strict=True)) for box in canonical)
    shown = tuple(tuple(F(float(v)) for v in box) for box in drawing)
    returned = tuple(tuple(F(float(v) - float(o)) for v, o in zip(box, shift, strict=True)) for box in shown)
    if (any(not _within(*domain) or any(abs(v) > core._LIMIT_MM for box in domain for v in box)
            for domain in (drawing, shown, returned))
            or any(abs(a-b) > core._XY_TOL
                   for exact, represented in ((drawing, shown), (canonical, returned))
                   for before, after in zip(exact, represented, strict=True)
                   for a, b in zip(before, after, strict=True))):
        raise WorkbenchError("RELIEF_FINISHING_PRECISION", "原图、显示或回映坐标无法可靠保持闭合保留框。")
    return canonical, drawing, shown, returned


def _bands(outer, keepout, reserve):
    left, bottom, right, top = core._inset(outer, reserve)
    a, b, c, d = keepout
    return ((left, b, a-reserve, d), (c+reserve, b, right, d),
            (a, bottom, c, b-reserve), (a, d+reserve, c, top))


def _sweep(left, right, row, radius, outer, keepout):
    x0, y0, x1, y1 = left[0]-radius, row[0]-radius, right[1]+radius, row[1]+radius
    a, b, c, d = outer
    i, j, k, l = keepout
    if (not (a < x0 < x1 < c and b < y0 < y1 < d)
            or not (x1 < i or x0 > k or y1 < j or y0 > l)):
        raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "完整刀盘扫掠的方形围界不能触及原外边或内部闭保留框。")
    return x0, y0, x1, y1


def generate(grid, setup, keepout_work_mm):
    """One native heightfield and bounded split runs, each proved across the original coordinate frames."""
    frame = setup["frame"]
    ox, oy = frame["origin_drawing_xy_mm"]
    shift = tuple(map(F, (ox, oy, ox, oy)))
    outer, keepout = tuple(map(F, setup["bounds_work_mm"])), tuple(map(F, keepout_work_mm))
    domains = _domains(outer, keepout, shift)
    surface = core._Surface(grid, F(frame["design_height_at_stock_top_mm"]))
    for (left, bottom, right, top), _ in domains[1:3]:
        if not (surface.x <= left < right <= surface.last_x and surface.y <= bottom < top <= surface.last_y):
            raise WorkbenchError("RELIEF_FINISHING_BOUNDS", "所声明保留框域的整个外矩形须位于原生设计网格内。")

    radius = F(setup["tool"]["diameter_mm"]) / 2
    reserve = radius + 2 * core._XY_TOL
    bands = tuple(_bands(*domain, reserve) for domain in domains)
    if any(not core._positive_bounds(box) for positions in bands for box in positions):
        raise WorkbenchError("RELIEF_TOOL_CLEARANCE", "原保留框四侧各须有可验证的正刀心走廊。")
    left, bottom, right, top = core._inset(outer, reserve)
    kl, kb, kr, kt = core._inset(keepout, -reserve)
    dx, dy = F(setup["max_span_mm"]), F(setup["stepover_mm"])
    ys = core._positions(bottom, top, dy, core.MAX_ROWS-1)
    # Include actual rows in the two transverse corridors and within the
    # keep-out's Y band, rather than inferring clearance from a theoretical gap.
    for _, low, _, high in (bands[0][0], bands[0][2], bands[0][3]):
        if not any(low < F(y) < high for y in ys):
            ys.append(float((low + high) / 2))
    ys.sort()
    y_axes = tuple(core._project_axis(y, oy, label="矩形保留框") for y in ys)
    core._projected_spacing(y_axes, dy, label="矩形保留框")
    axes, runs = {}, []
    cut_count = 0
    for y, yy in zip(ys, y_axes, strict=True):
        intervals = ((left, kl), (kr, right)) if kb <= F(y) <= kt else ((left, right),)
        for interval in intervals:
            if interval not in axes:
                xs = core._positions(*interval, dx, core.MAX_CUTS)
                xx = tuple(core._project_axis(x, ox, label="矩形保留框") for x in xs)
                core._projected_spacing(xx, dx, label="矩形保留框")
                axes[interval] = xs, xx
            xs, xx = axes[interval]
            runs.append((y, yy, xs, xx))
            cut_count += len(xs)-1
            if len(runs) > core.MAX_ROWS or cut_count > core.MAX_CUTS:
                raise WorkbenchError("TOOLPATH_LIMIT", "矩形保留框的独立切削行段或切线超出上限。")

    safe = setup["safety_z_mm"]
    stock_bottom = -F(setup["stock_thickness_mm"])
    steps, per_y, vertical = [], {}, {}
    cursor = None
    for row_index, (y, yy, xs, xx) in enumerate(runs):
        roofs, observed = [], []
        for j, (a, b) in enumerate(zip(xx, xx[1:])):
            work, draw = (a[0], b[0], yy[0]), (a[1], b[1], yy[1])
            frames = (work, draw, draw, work)
            boxes = tuple(_sweep(*coords, radius, *domain) for coords, domain in zip(frames, domains, strict=True))
            low, high = surface.envelope(*boxes[1])
            if low < stock_bottom or high > 0:
                raise WorkbenchError("RELIEF_FINISHING_Z_RANGE", "保留框周围实际扫掠区的高程超出声明料底或料顶。")
            roofs.append((low, high))
            for i, name in enumerate(core.KEEP_OUT_WITNESS_NAMES):
                if all(core._band_witness(*coords, bounds[i]) for coords, bounds in zip(frames, bands, strict=True)):
                    observed.append((name, j))
        before = len(steps)
        cursor = core._append_row(steps, cursor, row_index, y, xs, roofs, safe)
        by_span = {row.span_index: n for n, row in enumerate(steps[before:], before) if row.motion == "cut"}
        for name, span in observed:
            if name in ("left", "right"):
                per_y.setdefault(y, {}).setdefault(name, by_span[span])
            else:
                vertical.setdefault(name, by_span[span])
    paired = next((sides for sides in per_y.values() if {"left", "right"} <= sides.keys()), None)
    if paired is None or {"below", "above"} - vertical.keys():
        raise WorkbenchError("RELIEF_TOOL_CLEARANCE", "未能在真实扫掠中证实保留框同高左右及上下四侧均有切段。")
    indices = paired | vertical
    return tuple(steps), tuple(indices[key] for key in core.KEEP_OUT_WITNESS_NAMES)


def cut_statistics(actions, thickness):
    if (type(actions) is not tuple or not 0 < len(actions) <= core.MAX_CUTS + 3 * core.MAX_ROWS
            or any(not isinstance(step, core.ReliefStep) for step in actions)):
        raise WorkbenchError("PREVIEW_MISMATCH", "保留框须有完整的原生精加工动作。")
    values = [action.residual_upper_mm for action in actions if action.motion == "cut"]
    if (not 0 < len(values) <= core.MAX_CUTS
            or any(type(v) not in (int, float) or not 0 <= v <= thickness for v in values)):
        raise WorkbenchError("PREVIEW_MISMATCH", "保留框切段没有有效的保守间隙摘要。")
    return len(values), max(values)


def validate_snapshot(source):
    """Recheck typed complete rows and bounded geometry before consuming the frozen source."""
    setup = source.parameters
    safe, stock_bottom = setup["safety_z_mm"], -setup["stock_thickness_mm"]
    ox, oy = setup["frame"]["origin_drawing_xy_mm"]
    outer, keepout = tuple(map(F, setup["bounds_work_mm"])), tuple(map(F, setup["keepout_work_mm"]))
    shift = tuple(map(F, (ox, oy, ox, oy)))
    radius = F(setup["tool"]["diameter_mm"]) / 2
    domains = _domains(outer, keepout, shift)
    bands = tuple(_bands(*domain, radius + 2 * core._XY_TOL) for domain in domains)

    @cache
    def axis(value, origin):
        return core._project_axis(value, origin, label="矩形保留框")

    def require(ok, message):
        if not ok:
            raise WorkbenchError("PREVIEW_MISMATCH", message)

    actions = source.steps
    cut_stats = cut_statistics(actions, setup["stock_thickness_mm"])
    require(cut_stats == (source.cut_span_count, source.residual_max_upper_mm), "保留框切段统计与实际动作不符。")
    indices = source.keepout_witnesses
    require(type(indices) is tuple and len(indices) == len(core.KEEP_OUT_WITNESS_NAMES)
            and all(type(i) is int and 0 <= i < len(actions) for i in indices)
            and len(set(indices)) == len(indices), "保留框四侧的原动作位置无效。")
    selected = dict(zip(indices, range(len(indices)), strict=True))
    previous, run = None, -1
    for index, step in enumerate(actions):
        a, b = step.start_mm, step.end_mm
        motion = step.motion
        require(type(a) is tuple and type(b) is tuple and len(a) == len(b) == 3
                and all(type(v) in (int, float) and -core._LIMIT_MM <= v <= core._LIMIT_MM
                                             for v in (*a, *b))
                and (previous is None or previous.end_mm == a), "保留框动作非有限 XYZ 或完整路径不连续。")
        last = None if previous is None else previous.motion
        if motion == "cut":
            require(last in ("approach", "cut") and step.row_index == run
                    and a[0] != b[0] and a[1] == b[1] and stock_bottom <= min(a[2], b[2]) <= max(a[2], b[2]) <= 0
                    and (last != "cut" or (a[0] < b[0]) == (previous.start_mm[0] < a[0])),
                    "保留框切段不能混入非恒定 Y、超 Z、退回或其他行的动作。")
            low, high = step.surface_z_bounds_mm or (None, None)
            require(low is not None and high is not None and stock_bottom <= low <= high <= min(a[2], b[2])
                    and step.residual_upper_mm is not None and 0 <= step.residual_upper_mm <= -stock_bottom,
                    "保留框切段缺少可信的连续包络或保守间隙。")
            left, right = sorted((a[0], b[0]))
            p, q, y = axis(left, ox), axis(right, ox), axis(a[1], oy)
            core._projected_spacing((p, q), F(setup["max_span_mm"]), label="矩形保留框")
            frames = ((p[0], q[0], y[0]), (p[1], q[1], y[1]))
            coordinates = (frames[0], frames[1], frames[1], frames[0])
            for position, domain in zip(coordinates, domains, strict=True):
                _sweep(*position, radius, *domain)
            if index in selected:
                band = selected[index]
                require(all(core._band_witness(*position, rectangles[band])
                            for position, rectangles in zip(coordinates, bands, strict=True)),
                        "原动作不是对应保留框侧的切线见证。")
        elif motion == "approach":
            run += 1
            require(last in (None, "connect", "retract") and step.row_index == run
                    and a[:2] == b[:2] and a[2] == safe and stock_bottom <= b[2] <= 0,
                    "保留框每个独立行段必须从声明的虚拟安全面垂直进入。")
        elif motion == "retract":
            require(last == "cut" and step.row_index == run and a[:2] == b[:2] and b[2] == safe,
                    "保留框每个独立行段必须垂直退出。")
        elif motion == "connect":
            require(last == "retract" and step.row_index == run + 1 and a[2] == b[2] == safe and a[:2] != b[:2],
                    "跨保留框的非切削横移只能在声明的虚拟安全面。")
        else:
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框精加工有未知动作。")
        previous = step
    left, right, *_ = (actions[i] for i in indices)
    require(previous.motion == "retract" and run < core.MAX_ROWS
            and all(actions[i].motion == "cut" for i in indices)
            and left.row_index != right.row_index and left.start_mm[1] == right.start_mm[1],
            "保留框摘要、左右同扫描高度或完整切段范围不符。")
