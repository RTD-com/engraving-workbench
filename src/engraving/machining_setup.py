"""Explicit, per-operation setup records. No path generation or device coordinates."""

from fractions import Fraction
import re

from .document import WorkbenchError
from .geometry import Arc, Circle, Line, Polyline, arc_span, number, point, positive_radius
from .segments import EPSILON, segments_of


PARAMETER_SOURCES = ("operator_confirmed", "drawing_reviewed", "approved_process_sheet")
OFFLINE_TRIAL_SOURCE = "offline_trial_value"
TOOL_KINDS = ("flat_end", "ball_end", "v_bit")
_ROLE_KEYS = {"stock", "tool", "frame"}
_F = Fraction
_EPS = _F(str(EPSILON))


def _fields(obj, fields):
    if type(obj) is not dict or obj.keys() != set(fields):
        raise ValueError("设置字段缺失或包含未知字段。")


def _identifier(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise ValueError("毛坯、刀具和坐标系需要各自非空的标识（最多 64 位字母、数字或 ._-）。")
    return value


def _box(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("工件毛坯边界需要四个毫米坐标。")
    x1, y1, x2, y2 = bounds = [number(n) for n in value]
    if not x1 < x2 or not y1 < y2:
        raise ValueError("毛坯边界必须从最小值到最大值。")
    number(x2 - x1)
    number(y2 - y1)
    return bounds


def normalize_tool(tool):
    """Normalize a declared tool with no inferred default profile."""
    if type(tool) is not dict or tool.get("kind") not in TOOL_KINDS:
        raise ValueError("需明确选择平底、球头或 V 形刀。")
    kind = tool["kind"]
    tool_fields = {"tool_id", "kind", "diameter_mm"}
    if kind == "v_bit":
        tool_fields |= {"included_angle_deg", "tip_diameter_mm"}
    _fields(tool, tool_fields)
    diameter = positive_radius(tool["diameter_mm"])
    tool_data = {"tool_id": _identifier(tool["tool_id"]), "kind": kind, "diameter_mm": diameter}
    if kind == "v_bit":
        angle = number(tool["included_angle_deg"])
        tip = number(tool["tip_diameter_mm"])
        if not 0 < angle < 180 or not 0 <= tip < diameter:
            raise ValueError("V 形刀夹角需在 0° 与 180° 之间，尖端直径须非负且小于标称直径。")
        tool_data.update(included_angle_deg=angle, tip_diameter_mm=tip)
    return tool_data


def normalize(spec, parameters, *, allow_offline_trial=False):
    """Validate declared values against the unchanged normalized operation settings."""
    _fields(spec, ("units", "stock", "tool", "frame", "sources"))
    if spec["units"] != "mm":
        raise ValueError("工序设置需明确使用毫米 (mm)。")
    stock, tool, frame, sources = (spec[key] for key in ("stock", "tool", "frame", "sources"))
    _fields(stock, ("stock_id", "bounds_work_mm", "thickness_mm"))
    bounds = _box(stock["bounds_work_mm"])
    if bounds != parameters["stock_bounds_mm"]:
        raise ValueError("毛坯工件边界与原工序不一致；请另建符合新设置的工序。")
    stock = {"stock_id": _identifier(stock["stock_id"]), "bounds_work_mm": bounds,
             "thickness_mm": positive_radius(stock["thickness_mm"])}
    tool_data = normalize_tool(tool)
    if tool_data["diameter_mm"] != parameters["tool_diameter_mm"]:
        raise ValueError("刀具标称直径与原工序不一致；请另建符合新设置的工序。")
    _fields(frame, ("frame_id", "origin_drawing_xy_mm", "xy_axes", "z_zero"))
    origin = list(point(frame["origin_drawing_xy_mm"]))
    if origin != parameters["work_origin_mm"]:
        raise ValueError("图纸上的工件原点与原工序不一致；请另建符合新设置的工序。")
    if frame["xy_axes"] != "drawing_xy_aligned" or frame["z_zero"] != "stock_top":
        raise ValueError("先明确确认右手同向 XY 平移和毛坯上表面 Z=0；不支持旋转、镜像或设备基准。")
    frame = {"frame_id": _identifier(frame["frame_id"]), "origin_drawing_xy_mm": origin,
             "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"}
    _fields(sources, _ROLE_KEYS | parameters.keys())
    allowed = PARAMETER_SOURCES + ((OFFLINE_TRIAL_SOURCE,) if allow_offline_trial else ())
    if any(type(value) is not str or value not in allowed for value in sources.values()):
        raise ValueError("须给毛坯、刀具、坐标系及每项工序参数声明有效的来源。")
    return {"units": "mm", "stock": stock, "tool": tool_data, "frame": frame,
            "sources": {key: sources[key] for key in sorted(sources)}}


def check_shared_identities(setups):
    """An explicit tool or frame identifier may be reused, not silently redefined."""
    seen = {"tool": {}, "frame": {}}
    labels = {"tool": "刀具", "frame": "坐标系"}
    for setup in setups:
        for key in seen:
            record = setup[key]
            identifier = record[f"{key}_id"]
            original = seen[key].setdefault(identifier, record)
            if record != original:
                raise ValueError(f"{labels[key]} ID {identifier} 已有不同定义，请选择另一 ID。")


def describe(setup, parameters):
    x, y = setup["frame"]["origin_drawing_xy_mm"]
    warnings = []
    if parameters["depth_mm"] > setup["stock"]["thickness_mm"]:
        warnings.append("DEPTH_EXCEEDS_STOCK_THICKNESS")
    if setup["tool"]["kind"] != "flat_end":
        warnings.append("LEGACY_PREVIEW_DOES_NOT_MODEL_TOOL_PROFILE")
    return {"draft_setup": setup, "drawing_to_work_xy": [1, 0, -x, 0, 1, -y],
            "work_to_drawing_xy": [1, 0, x, 0, 1, y], "warning_codes": warnings,
            "scope": "offline_setup_record_only"}


def _checked(approx, exact):
    if abs(_F(number(approx)) - exact) > _EPS:
        raise ValueError("坐标变换后的数值偏移超过 1e-8 mm。")
    return approx


def _in_work(xy, origin):
    # Check the actual double subtraction and addition, not just an ideal transform.
    work = []
    for value, base in zip(xy, origin):
        actual = _checked(float(value), value)
        shifted = _checked(actual - base, value - _F(base))
        _checked(shifted + base, value)
        work.append(shifted)
    return tuple(work)


def check_geometry(setup, entities):
    """Inspect independent anchors and true cardinal extrema before accepting a frame."""
    origin = setup["frame"]["origin_drawing_xy_mm"]
    left, low, right, high = map(_F, setup["stock"]["bounds_work_mm"])

    def reject(what, action):
        try:
            return action()
        except (ValueError, OverflowError) as error:
            raise WorkbenchError("SETUP_PRECISION", f"{what}：{error}") from error

    def stock_corners():
        drawing = []
        for xy in ((left, low), (right, high)):
            mapped = tuple(_checked(float(value) + base, value + _F(base)) for value, base in zip(xy, origin))
            _in_work(tuple(map(_F, mapped)), origin)
            back = tuple(m - b for m, b in zip(mapped, origin))
            for value, exact in zip(back, xy):
                _checked(value, exact)
            drawing.append(mapped)
        if not all(a < b for a, b in zip(*drawing)):
            raise ValueError("工件毛坯角点回到图纸后折叠。")
    reject("毛坯边界", stock_corners)

    def probe(xy, label, *, require_inside=True):
        w = reject(label, lambda: _in_work(xy, origin))
        if require_inside:
            exact_x, exact_y = (value - _F(base) for value, base in zip(xy, origin))
            if (not left <= exact_x <= right or not low <= exact_y <= high
                    or not left <= _F(w[0]) <= right or not low <= _F(w[1]) <= high):
                raise WorkbenchError("SETUP_OUT_OF_STOCK", f"{label}超出所声明毛坯边界。")
        return w

    def endpoints(a, b, label):
        x = probe(tuple(map(_F, a)), f"{label}起点")
        y = probe(tuple(map(_F, b)), f"{label}终点")
        if x == y:
            raise WorkbenchError("SETUP_PRECISION", f"{label}的两个端点在工件坐标中重合。")

    def check_arc(span, label):
        center = tuple(map(_F, span.center))
        radius = _F(span.radius)
        mapped_center = probe(center, f"{label}圆心", require_inside=False)
        if radius <= 0 or any(c + span.radius == c or c - span.radius == c for c in mapped_center + span.center):
            raise WorkbenchError("SETUP_PRECISION", f"{label}的圆弧半径无法保留。")
        if abs(span.sweep) < 360:
            endpoints(span.at(span.start), span.at(span.start + span.sweep), label)
        else:
            probe(tuple(map(_F, span.at(span.start))), f"{label}整周起点")
        for angle, dx, dy in ((0, 1, 0), (90, 0, 1), (180, -1, 0), (270, 0, -1)):
            if abs(span.sweep) == 360 or span.includes(angle):
                probe((center[0] + radius * dx, center[1] + radius * dy), f"{label}的 {angle}° 极值")

    for item in entities:
        label = f"对象 {item.id} "
        shape = item.geometry
        if isinstance(shape, Circle):
            check_arc(arc_span(Arc(shape.center, shape.radius, 0, 360)), label)
        elif isinstance(shape, Arc):
            span = arc_span(shape)
            if not span.sweep:
                raise WorkbenchError("SETUP_PRECISION", f"{label}圆弧扫角为零。")
            check_arc(span, label)
        elif isinstance(shape, Line):
            endpoints(shape.start, shape.end, label)
        elif isinstance(shape, Polyline):
            segments = tuple(shape.segments())
            if not segments or any(a.xy == b.xy for a, b in segments):
                raise WorkbenchError("SETUP_PRECISION", f"{label}含退化的多段线。")
            for i, (segment, (source, _)) in enumerate(zip(segments_of(shape), segments, strict=True), 1):
                endpoints(segment.start, segment.end, f"{label}第 {i} 段")
                if segment.arc is not None:
                    check_arc(segment.arc, f"{label}第 {i} 段")
                elif source.bulge:
                    raise WorkbenchError("SETUP_PRECISION", f"{label}第 {i} 段的凸度无法保持为圆弧。")
        else:
            raise WorkbenchError("SETUP_UNSUPPORTED_GEOMETRY", f"{label}的曲线类别尚不能验证工件坐标。")
