"""A313. One mouse-down/up is a swept circular footprint in engineering XY mm."""
from dataclasses import replace
from math import ceil, floor, hypot, isfinite

from .geometry import number
from .sculpt_layers import F, _sum

MAX_KNOTS = 256
MAX_VISITS = 1_000_000          # maximum bounding-box sample visits per stroke
MAX_XY_MM = 1e9                # explicit coordinate domain, not a machining envelope
MIN_RAD_MM = 1e-9


def _value(x):
    if isinstance(x, bool):
        raise ValueError("数值不能为布尔值。")
    return number(x)


def _pair(p):
    if not isinstance(p, (list, tuple)) or len(p) != 2:
        raise ValueError("笔迹点必须是设计 XY 毫米对。")
    return tuple(_value(v) for v in p)


def _f32(x):
    if not isfinite(x) or abs(x) > 3.4028234663852886e38:
        raise ValueError("笔刷将产生不可表示的高度。")
    return F.unpack(F.pack(x))[0]


def _bounds(g):
    ox, oy = g.origin_xy_mm
    sx, sy = g.pitch_xy_mm
    if not all(1e-12 <= p <= MAX_XY_MM for p in (sx,sy)):
        raise ValueError("采样间距超出此笔刷支持的设计单位范围。")
    end = ox + sx * (g.nx - 1), oy + sy * (g.ny - 1)
    if max(map(abs, (ox, oy, *end))) > MAX_XY_MM:
        raise ValueError("坐标超出笔刷的有限计算范围。")
    for n, o, e, p in ((g.nx, ox, end[0], sx), (g.ny, oy, end[1], sy)):
        if n > 1 and (o + p == o or o + (n - 2) * p == e):
            raise ValueError("相邻采样在当前设计坐标中不可区分。")
    return end


def _window(a, b, rad, origin, pitch, size):
    # Clip in world space before division (also handles 1-wide grids/tiny pitch).
    end = origin + (size - 1) * pitch
    lo, hi = max(min(a, b) - rad, origin), min(max(a, b) + rad, end)
    if lo > hi:
        return range(0)
    if size == 1:
        return range(1)
    # One extra lattice position absorbs cancellation at large origins;
    # final membership is calculated from the actual stored sample coordinates.
    return range(max(0, floor((lo-origin)/pitch) - 1),
                 min(size-1, ceil((hi-origin)/pitch) + 1) + 1)


def _weights(g, path, radius):
    weights = {}
    cost = 0
    sx, sy = g.pitch_xy_mm
    ox, oy = g.origin_xy_mm
    for a, b in zip(path, path[1:] or path[:1]):
        xcols = _window(a[0], b[0], radius, ox, sx, g.nx)
        yrows = _window(a[1], b[1], radius, oy, sy, g.ny)
        cost += len(xcols) * len(yrows)
        if cost > MAX_VISITS:
            raise ValueError("笔迹采样量过大；缩小范围或分成独立笔画。")
        dx, dy = b[0]-a[0], b[1]-a[1]
        length = hypot(dx, dy)
        ux, uy = (dx / length, dy / length) if length else (0., 0.)
        for row in yrows:
            y = oy + row*sy - a[1]
            for col in xcols:
                x = ox + col*sx - a[0]
                along = min(length, max(0., x*ux + y*uy))
                d = hypot(x-along*ux, y-along*uy)
                if d < radius:
                    i = row*g.nx + col
                    weights[i] = max(weights.get(i, 0.), 1.-d/radius)
    return weights


def stroke(g, rec, mode, path_xy_mm, radius_mm, strength, height_mm=None):
    """Change only A312 flow. Union coverage makes self-crossings one application."""
    if mode not in ("raise", "lower", "smooth"):
        raise ValueError("未知的笔刷操作。")
    if not isinstance(path_xy_mm, (list, tuple)) or not 1 <= len(path_xy_mm) <= MAX_KNOTS:
        raise ValueError("单笔需要 1–256 个设计 XY 点。")
    path = tuple(_pair(p) for p in path_xy_mm)
    rad, strength = _value(radius_mm), _value(strength)
    if not MIN_RAD_MM <= rad <= MAX_XY_MM or not 0 < strength <= 1:
        raise ValueError("半径超出支持范围，或强度不在 (0,1]。")
    if max(abs(z) for p in path for z in p) > MAX_XY_MM:
        raise ValueError("笔迹坐标超出支持范围。")
    if (mode == "smooth") != (height_mm is None):
        raise ValueError("增减笔需要显式高度毫米；平滑笔不接受高度。")
    height = 0. if height_mm is None else _value(height_mm)
    if mode != "smooth" and not 0 < height <= 3.4028234663852886e38:
        raise ValueError("高度必须是可表示的正毫米值。")
    _bounds(g)
    w = _weights(g, path, rad)
    before = [z for (z,) in F.iter_unpack(g.elevations)]
    flow = bytearray(rec.flow)
    touched = []
    max_change = 0.
    for i, weight in w.items():
        if not rec.policy.allows(g, rec.labels, i):
            continue
        y, x = divmod(i, g.nx)
        old = before[i]
        if mode == "smooth":
            # Jacobi update: only the immutable prior surface contributes. Never
            # borrow a protected height across a colour/XY mask boundary.
            neighbors = [j for yy, xx in ((y-1,x),(y+1,x),(y,x-1),(y,x+1))
                         if 0 <= yy < g.ny and 0 <= xx < g.nx
                         for j in (yy*g.nx+xx,) if rec.policy.allows(g,rec.labels,j)]
            if not neighbors:
                continue
            delta = sum(before[j]-old for j in neighbors)/len(neighbors)
        else:
            delta = height if mode == "raise" else -height
        dest = _f32(old + delta * strength * weight)
        if dest == old or rec.policy.height_mode == "raise" and dest < old or rec.policy.height_mode == "lower" and dest > old:
            continue
        solid = F.unpack_from(rec.solid, 4*i)[0]
        component = _f32(dest - solid)
        if _sum(solid, component) != dest:
            raise ValueError("笔画目标无法无损拆为已有固化层和流动层；未应用整笔。")
        F.pack_into(flow, 4*i, component)
        touched.append((x,y))
        max_change = max(max_change, abs(dest-old))
    if not touched:
        raise ValueError("这一笔未改变采样；请核对范围、保护、强度和网格精度。")
    model = replace(rec, flow=bytes(flow))
    grid = replace(g, elevations=model.composite())
    xs, ys = zip(*touched)
    report = dict(path_xy_mm=path, radius_mm=rad, strength=strength, height_mm=height_mm,
                  covered_points=len(w), changed_points=len(touched), max_change_mm=max_change,
                  changed_cells_xy=(min(xs), min(ys), max(xs), max(ys)))
    return model, grid, report
