"""A412. Independent, bounded design-frame engraving-tip loci, not machine motion."""
from decimal import Context, Decimal, localcontext
from fractions import Fraction as F
from math import isfinite, ulp

from .basic_surface import PI, SurfaceRecipe, dec, sincos
from .geometry import Line, Polyline, number
from .spatial_curve import corners, cross, dot, rational, sub, _face
from .spatial_design import _id

MAX_POINTS = 240  # cap complete reports, including all row endpoints
FIELDS = {
    "project": {"entity_id", "face_index"},
    "wrap": {"entity_id", "flat_origin_mm"},
    "rotate": {"axial_range_mm", "angle_range_deg", "row_count", "alternating"},
}


def scalar(value):
    n = number(value)
    if type(value) is int and n != value:
        raise ValueError("超出工程坐标的精确数值范围。")
    return F(n)


def pair(value):
    if type(value) not in (list, tuple) or len(value) != 2:
        raise ValueError("需要两个显式数值。")
    return tuple(map(scalar, value))


def design_chain(drawing, key):
    entity = next((e for e in drawing.entities if e.id == _id(key)), None)
    if entity is None or entity.layer.casefold() not in {
            layer.name.casefold() for layer in drawing.layers if layer.visible}:
        raise ValueError("设计来源必须是当前工程可见图层内的直线或直边折线。")
    if dict(drawing.contour_roles).get(key) == "ignore":
        raise ValueError("已排除的设计对象不能用作来源。")
    g = entity.geometry
    if type(g) is Line:
        pts = g.start, g.end
    elif type(g) is Polyline and 2 <= len(g.vertices) <= MAX_POINTS and not any(v.bulge for v in g.vertices):
        pts = tuple(v.xy for v in g.vertices)
        if g.closed:
            pts += pts[:1]
    else:
        raise ValueError("仅支持独立设计直线或直边折线；不折直圆弧、不读取已有路径。")
    pts = tuple(pair(p) for p in pts)
    if any(a == b for a, b in zip(pts, pts[1:])):
        raise ValueError("来源包含退化线段。")
    return pts


def projection(surface, idx, recipe, depth):
    # Do not use any tessellation of an analytic or repaired surface.
    if surface.kind == "triangle_mesh" and recipe is not None:
        raise ValueError("不能把曲面的显示网格作为加工母面。")
    p = tuple(map(rational, corners(surface, idx)))
    a, b, c = p[:3]
    if len(p) == 4:
        d = p[3]
        ex, ey = sub(b, a), sub(d, a)
        determinant = ex[0]*ey[1] - ex[1]*ey[0]
        if determinant and all(c[i] == b[i]+d[i]-a[i] for i in (0, 1)):
            # All four Zs participate: even on a saddle this is not two triangles.
            twist = c[2]-b[2]-d[2]+a[2]

            def on_patch(q):
                dx, dy = q[0]-a[0], q[1]-a[1]
                u = (dx*ey[1]-dy*ey[0])/determinant
                v = (ex[0]*dy-ex[1]*dx)/determinant
                if not (0 <= u <= 1 and 0 <= v <= 1):
                    raise ValueError("设计路径超出有限母面。不裁剪或连接缺段。")
                return (*q, a[2]+ex[2]*u+ey[2]*v+twist*u*v-depth)

            return on_patch
    p, normal = _face(p)
    if not normal[2]:
        raise ValueError("设计 Z 方向与平面平行，没有唯一投影。")

    def on_plane(q):
        z = a[2]-(normal[0]*(q[0]-a[0])+normal[1]*(q[1]-a[1]))/normal[2]
        hit = (*q, z)
        for i, org in enumerate(p):
            if dot(cross(sub(p[(i+1) % len(p)], org), sub(hit, org)), normal) < 0:
                raise ValueError("设计路径超出有限面域。")
        return (*q, z-depth)

    return on_plane


def divisions(bound, tol, remaining):
    # A quadratic projection's maximum error on n equal intervals is bound/n².
    # A cylindrical helix satisfies the same scaling by the second derivative bound.
    n = 1
    while bound > tol*n*n/2:
        n *= 2
        if n > remaining:
            break
    if n > remaining:
        raise ValueError("完整轨迹超出取样预算；缩小选区或显式调整弦差，未输出截断路径。")
    return n


def interp(a, b, t):
    return tuple(x+(y-x)*t for x, y in zip(a, b))


def rounded(p, tol):
    out = tuple(map(float, p))
    if any(not isfinite(x) or F(ulp(x))*16 > tol for x in out):
        raise ValueError("工程坐标精度不足以满足指定弦差。")
    return out


def extend(out, values, tol):
    for p in values:
        v = rounded(p, tol)
        if out and v == out[-1]:
            raise ValueError("不同路径采样点在工程精度下重合。")
        out.append(v)


def projected(surface, recipe, pts, face_index, depth, tol):
    at = projection(surface, face_index, recipe, depth)
    out = [rounded(at(pts[0]), tol)]
    for a, b in zip(pts, pts[1:]):
        z0, z1 = at(a)[2], at(b)[2]
        error = abs(at(interp(a, b, F(1, 2)))[2] - (z0+z1)/2)
        n = divisions(error, tol, MAX_POINTS-len(out))
        extend(out, (at(interp(a, b, F(j, n))) for j in range(1, n+1)), tol)
    return [out]


def cylinder(recipe, depth, tol):
    if type(recipe) is not SurfaceRecipe or recipe.mode != "revolve":
        raise ValueError("需要原生解析旋转面，不能由网格拟合旋转轴或半径。")
    org = rational(recipe.origin_mm)
    vx, vy, vz = recipe.vector
    start, end = map(F, (recipe.start_deg, recipe.end_deg))
    a, b = map(rational, recipe.source_xyz_mm[0])
    if vy or vz or not vx or a[1:] != b[1:] or a[0] == b[0]:
        raise ValueError("限平行设计 X 轴、母线平行轴的有限圆柱侧面；非圆柱不作等长包裹。")
    # Ratio bound protects decimal trig/sqrt rounding, also for large translated origins.
    if max(map(abs, (*a, *b, *org, depth))) > tol*10**48:
        raise ValueError("圆柱尺度与弦差的比值超出计算范围。")
    y, z = dec(a[1]-org[1]), dec(a[2]-org[2])
    radius = (y*y+z*z).sqrt()
    if dec(depth) >= radius:
        raise ValueError("径向刻深必须小于母圆柱半径。")
    factor = 1-dec(depth)/radius
    sign = 1 if vx > 0 else -1
    axis_len = abs(b[0]-a[0])
    xsign = 1 if b[0] > a[0] else -1

    def xyz(s, deg):
        if not (0 <= s <= axis_len and start <= deg <= end):
            raise ValueError("超出有限母线或原面展开角域；不回绕、不延伸。")
        sn, cs = sincos(deg)
        return (a[0]+s*xsign,
                dec(org[1])+factor*(y*cs-sign*z*sn),
                dec(org[2])+factor*(z*cs+sign*y*sn))
    return xyz, radius, axis_len, start, end


def curved(recipe, pts, opts, depth, tol):
    with localcontext(Context(prec=74)):
        at, radius, axlen, start, end = cylinder(recipe, depth, tol)
        if opts["mode"] == "rotate":
            s0, s1 = pair(opts["axial_range_mm"])
            angle0, angle1 = pair(opts["angle_range_deg"])
            count, alternating = opts["row_count"], opts["alternating"]
            if (type(count) is not int or not 2 <= count <= MAX_POINTS//2
                    or type(alternating) is not bool or s0 == s1 or angle0 == angle1):
                raise ValueError("需要非退化轴向/角向范围、2–120 行及明确正反走向。")
            if not all(start <= ang <= end for ang in (angle0, angle1)):
                raise ValueError("设计旋转范围超出有限母面。")
            # A full turn is half-open so the seam is not machined twice.
            den = count if abs(angle1-angle0) == 360 else count-1
            rows, stations = [], set()
            for i in range(count):
                angle = angle0+(angle1-angle0)*F(i, den)
                row = []
                extend(row, (at(s, angle) for s in ((s1, s0) if alternating and i%2 else (s0, s1))), tol)
                key = tuple(sorted(row))
                if key in stations:
                    raise ValueError("两个角站在工程精度下不可区分。")
                stations.add(key)
                rows.append(row)
            return rows
        ox, oy = pair(opts["flat_origin_mm"])
        # Flat X follows the directed generator; flat +Y follows positive angular travel.
        # The developed coordinates refer to the original design radius, not the depth-adjusted radius.
        params = [(x-ox, start+F(dec(y-oy)*180/(PI*radius))) for x, y in pts]
        out = [rounded(at(*params[0]), tol)]
        for a, b in zip(params, params[1:]):
            at(*b)  # check domain before potentially expensive subdivision
            theta = dec(abs(b[1]-a[1]))*PI/180
            err = F((radius-dec(depth))*theta*theta/8)
            n = divisions(err, tol, MAX_POINTS-len(out))
            # A full turn with a lax tolerance must not degenerate to a zero chord.
            while abs(b[1]-a[1]) >= 180*n:
                n *= 2
            if n > MAX_POINTS-len(out):
                raise ValueError("圆柱弦段超过取样预算。")
            extend(out, (at(*interp(a, b, F(i, n))) for i in range(1, n+1)), tol)
        return [out]


def build(drawing, opts):
    if type(opts) is not dict or type(opts.get("mode")) is not str or opts["mode"] not in FIELDS:
        raise ValueError("请明确选择投影、圆柱包裹或圆柱分行方式。")
    mode = opts["mode"]
    if opts.keys() != ({"mode", "surface_id", "depth_mm", "chord_tol_mm"} | FIELDS[mode]):
        raise ValueError("操作字段不完整或含未支持的工艺参数。")
    depth, tol = map(scalar, (opts["depth_mm"], opts["chord_tol_mm"]))
    if depth < 0 or tol <= 0:
        raise ValueError("需要非负显式刻深和正设计弦差。")
    sid = _id(opts["surface_id"])
    obj = next((o for o in drawing.spatial_objects if o.id == sid), None)
    if obj is None:
        raise ValueError("母面不存在。")
    rec = next((r for r in drawing.surface_recipes if r.result_id == sid), None)
    if rec and (rec.geometry != obj or any(status != "unchanged" for status in
                                            rec.dependencies(drawing.spatial_objects).values())):
        raise ValueError("构面直接来源已变、缺失或与当前原生面不一致；请先复核。")
    pts = None if mode == "rotate" else design_chain(drawing, opts["entity_id"])
    paths = (projected(obj, rec, pts, opts["face_index"], depth, tol) if mode == "project" else
             curved(rec, pts, opts, depth, tol))
    return {"mode": mode, "input_specification": dict(opts), "surface_id": sid, "entity_id": opts.get("entity_id"),
            "coordinate_frame": "design_mm", "depth_basis": "design_minus_Z" if mode == "project" else "inward_radial",
            "depth_mm": float(depth), "chord_tol_mm": float(tol), "paths_design_xyz_mm": paths,
            "quantity": "nominal_uncompensated_engraving_tip", "source_preserved": True,
            "links_generated": False, "tool_reach_verified": False, "stock_removal_verified": False,
            "machine_output_allowed": False, "machining_approved": False}
