"""Read-only, metric comparison of two explicitly selected elementary profiles."""

from collections.abc import Iterable
from math import degrees, dist, floor, fsum, isfinite, radians, sin
from pathlib import Path

from .document import WorkbenchError
from .geometry import Arc, ArcSpan, Circle, Geometry, Line, Polyline, arc_span
from .jdp import JDP_LAYER_NAME_LIMIT, read_jdp
from .storage import UNIT_CODES, _dxf_input, _geometry, _scale


MIN_COMPARE_TOLERANCE_MM = 1e-9
MAX_COMPARE_TOLERANCE_MM = 1000.0
MAX_DXF_COMPARE_LAYER = 255
_ARC_GUARD_DEG = degrees(1e-6)


def _layer_arg(name: str, maximum: int) -> None:
    if not isinstance(name, str) or not 1 <= len(name) <= maximum or "\0" in name:
        raise WorkbenchError("INVALID_ARGUMENT", "必须给出一个非空、无 NUL 的确切来源图层名。")


def _one[T](items: Iterable[T], source: str) -> T:
    found = iter(items)
    item = next(found, None)
    if item is None or next(found, None) is not None:
        raise WorkbenchError("COMPARE_ENTITY_COUNT", f"{source} 指定图层必须恰有一个实体。")
    return item


def _primitive(geometry) -> Line | Circle:
    if isinstance(geometry, Polyline):
        if not geometry.closed and len(geometry.vertices) == 2 and all(v.bulge == 0 for v in geometry.vertices):
            first, second = geometry.vertices
            geometry = Line(first.xy, second.xy)
    if isinstance(geometry, Line) and geometry.start != geometry.end:
        return geometry
    if isinstance(geometry, Circle) and all(
            c + geometry.radius != c and c - geometry.radius != c for c in geometry.center):
        return geometry
    raise WorkbenchError("COMPARE_PRIMITIVE", "只对照非退化直线或完整圆。不拼接、扩展或近似其他轮廓。")


def _checked_arc(geometry: Geometry) -> ArcSpan:
    if not isinstance(geometry, Arc):
        raise WorkbenchError("COMPARE_ARC", "指定图层只对照一条独立圆弧，不对照整圆或复合轮廓。")
    difference = geometry.end_angle - geometry.start_angle
    if not isfinite(difference) or abs(difference) >= 360 - _ARC_GUARD_DEG:
        raise WorkbenchError("COMPARE_ARC", "圆弧角区间不能是整周、跨多周或接近整周的歧义记录。")
    span = arc_span(geometry)
    if not _ARC_GUARD_DEG < span.sweep < 360 - _ARC_GUARD_DEG:
        raise WorkbenchError("COMPARE_ARC", "圆弧扫角不得为零、近零或接近整周。")
    if (any(c + span.radius == c or c - span.radius == c for c in span.center)
            or span.at(span.start) == span.at(span.start + span.sweep)):
        raise WorkbenchError("COMPARE_ARC", "圆弧在来源坐标精度下已退化。")
    return span


def _read_r12_shape(path: Path, layer: str, source_unit: str | None, *,
                    allow_arc: bool = False, allow_polyline: bool = False, snapshot: bytes | None = None,
                    require_visible_layer: bool = False
                    ) -> tuple[Line | Circle | ArcSpan | Polyline, str]:
    with _dxf_input(path, errors="strict", snapshot=snapshot) as source:
        if source.loaded_dxfversion != "AC1009":
            raise WorkbenchError("UNSUPPORTED_DXF_VERSION", "基础图元对照只接受 R12 DXF。")
        header = source.header.get("$INSUNITS", 0)
        if header not in (0, UNIT_CODES["mm"]):
            raise WorkbenchError("UNIT_MISMATCH", "基础图元对照只接受毫米 DXF。")
        scale = _scale(source, source_unit)
        if require_visible_layer and layer in source.layers:
            selected = source.layers.get(layer)
            if selected.is_off() or selected.is_frozen():
                raise WorkbenchError("COMPARE_HIDDEN_LAYER", "DXF 指定图层不可见。")
        if any(not layout.is_modelspace and len(layout) for layout in source.layouts):
            raise WorkbenchError("COMPARE_PRIMITIVE", "基础图元对照不忽略图纸空间实体。")

        model = source.modelspace()
        supported = {"LINE": ("start", "end"), "CIRCLE": ("center", "radius")}
        if allow_arc:
            supported["ARC"] = ("center", "radius", "start_angle", "end_angle")
        if allow_polyline:
            supported["POLYLINE"] = ("flags",)

        def rows():
            # Never project a small nonzero Z to XY or let a missing coordinate
            # silently become a default. Reject unsupported entities in every layer.
            for item in model:
                fields = supported.get(item.dxftype())
                if fields is None or not all(item.dxf.hasattr(key) for key in fields):
                    kinds = "/".join(supported)
                    raise WorkbenchError("COMPARE_PRIMITIVE", f"DXF 模型空间只支持完整 {kinds}，不跳过别层实体。")
                if (item.dxf.get("invisible", 0) or item.dxf.get("thickness", 0) != 0
                        or tuple(item.dxf.get("extrusion", (0, 0, 1))) != (0, 0, 1)
                        or any(item.dxf.get(key).z != 0 for key in fields if key in ("start", "end", "center"))):
                    raise WorkbenchError("COMPARE_PRIMITIVE", "DXF 含非平面或隐藏实体。")
                if item.dxftype() == "POLYLINE":
                    if (item.dxf.flags & ~129 or tuple(item.dxf.elevation) != (0, 0, 0)
                            or any(not v.dxf.hasattr("location") or v.dxf.flags or v.dxf.location.z != 0
                                   or v.dxf.get("invisible", 0) for v in item.vertices)):
                        raise WorkbenchError("COMPARE_ROUNDED_RECTANGLE", "DXF 多段线或顶点含非平面、隐藏或拟合标志。")
                geometry = _geometry(item, scale, None, 0, ellipse_arc=False)
                if isinstance(geometry, Arc):
                    shape = _checked_arc(geometry)
                elif isinstance(geometry, Polyline):
                    shape = geometry
                else:
                    shape = _primitive(geometry)
                if item.dxf.layer == layer:
                    yield shape

        # The generator has no file effects; _one consumes the entire modelspace
        # for a valid result, including validation after the selected row.
        return _one(rows(), "DXF"), ("header" if header else "explicit")


def _line_deviations(jdp: Line, dxf: Line) -> tuple[float, dict]:
    direct = (dist(jdp.start, dxf.start), dist(jdp.end, dxf.end))
    reverse = (dist(jdp.start, dxf.end), dist(jdp.end, dxf.start))
    reversed_pair = max(reverse) < max(direct)
    deviations = reverse if reversed_pair else direct
    return max(deviations), dict(dxf_reversed=reversed_pair, endpoint_deviations_mm=list(deviations),
                                 jdp_endpoints_mm=[list(jdp.start), list(jdp.end)],
                                 dxf_endpoints_mm=[list(dxf.start), list(dxf.end)])


def _circle_deviations(jdp: Circle, dxf: Circle) -> tuple[float, dict]:
    center = dist(jdp.center, dxf.center)
    radius = abs(jdp.radius - dxf.radius)
    return fsum((center, radius)), dict(center_deviation_mm=center, radius_difference_mm=radius,
                                      jdp_center_mm=list(jdp.center), dxf_center_mm=list(dxf.center),
                                      jdp_radius_mm=jdp.radius, dxf_radius_mm=dxf.radius)


def _validate_args(jdp_layer: str, dxf_layer: str, tolerance_mm: float, dxf_source_unit: str | None) -> None:
    _layer_arg(jdp_layer, JDP_LAYER_NAME_LIMIT)
    _layer_arg(dxf_layer, MAX_DXF_COMPARE_LAYER)
    if (type(tolerance_mm) not in (int, float)
            or not MIN_COMPARE_TOLERANCE_MM <= tolerance_mm <= MAX_COMPARE_TOLERANCE_MM):
        raise WorkbenchError("INVALID_ARGUMENT", "公差必须是 0.000000001 至 1000 mm 的有限数字。")
    if dxf_source_unit is not None and dxf_source_unit != "mm":
        raise WorkbenchError("UNIT_MISMATCH", "DXF 来源单位只能明确指定 mm。")


def _selected_jdp_geometry(path: Path, layer: str) -> Geometry:
    work = read_jdp(path, "mm")
    return _one((e.geometry for e in work.entities if e.layer == layer), "JDP")


def compare_jdp_dxf_primitive(jdp_path: Path, dxf_path: Path, *, jdp_layer: str, dxf_layer: str,
                              tolerance_mm: float, dxf_source_unit: str | None = None) -> dict:
    """Compare two selected decoded primitives without replacing an active drawing."""
    _validate_args(jdp_layer, dxf_layer, tolerance_mm, dxf_source_unit)
    jdp = _primitive(_selected_jdp_geometry(jdp_path, jdp_layer))
    dxf, unit_evidence = _read_r12_shape(dxf_path, dxf_layer, dxf_source_unit)
    if type(jdp) is not type(dxf):
        raise WorkbenchError("COMPARE_PRIMITIVE", "两个图层必须选择相同类型的图元。")
    try:
        if isinstance(jdp, Line):
            kind = "line"
            deviation, details = _line_deviations(jdp, dxf)
        else:
            kind = "circle"
            deviation, details = _circle_deviations(jdp, dxf)
        if not isfinite(deviation):
            raise OverflowError
    except OverflowError as error:
        raise WorkbenchError("COMPARE_PRIMITIVE", "图元偏差超出可表示范围。") from error
    within = deviation <= tolerance_mm
    return dict(status="within_tolerance" if within else "outside_tolerance", within_tolerance=within,
                scope="selected_primitive_only", kind=kind, units="mm", tolerance_mm=float(tolerance_mm),
                max_deviation_mm=deviation, dxf_source_unit_evidence=unit_evidence, jdp_layer=jdp_layer,
                dxf_layer=dxf_layer, details=details)


def _arc_deviations(jdp: ArcSpan, dxf: ArcSpan) -> tuple[float, dict]:
    end_a, end_b = jdp.start + jdp.sweep, dxf.start + dxf.sweep
    mid_a = jdp.start + jdp.sweep / 2
    mid_b = dxf.start + dxf.sweep / 2
    # Minimizing the midpoint difference also minimizes max(|start diff|, |end diff|).
    # Apply ONE whole turn offset to both ends; separately wrapping them can
    # disguise the complementary arc as a small deviation.
    turns = floor((mid_a - mid_b) / 360 + 0.5)
    start_b, end_b_aligned = dxf.start + turns * 360, end_b + turns * 360
    angle = max(abs(jdp.start - start_b), abs(end_a - end_b_aligned))
    center = dist(jdp.center, dxf.center)
    radius = abs(jdp.radius - dxf.radius)
    angular = (2 * sin(radians(min(angle, 180)) / 2)) * min(jdp.radius, dxf.radius)
    frames = {}
    for label, span in (("jdp", jdp), ("dxf", dxf)):
        end = span.start + span.sweep
        frames[label] = dict(center_mm=list(span.center), radius_mm=span.radius, start_deg=span.start,
                             end_unwrapped_deg=end, sweep_deg=span.sweep,
                             endpoints_mm=[list(span.at(span.start)), list(span.at(end))])
    details = dict(jdp=frames["jdp"], dxf=frames["dxf"], dxf_alignment_turns=turns,
                   max_unwrapped_angle_difference_deg=angle, center_deviation_mm=center,
                   radius_difference_mm=radius, angular_displacement_bound_mm=angular,
                   endpoint_deviations_mm=[dist(jdp.at(jdp.start), dxf.at(dxf.start)),
                                           dist(jdp.at(end_a), dxf.at(end_b))])
    return fsum((center, radius, angular)), details


def compare_jdp_dxf_arc(jdp_path: Path, dxf_path: Path, *, jdp_layer: str, dxf_layer: str,
                        tolerance_mm: float, dxf_source_unit: str | None = None) -> dict:
    """Compare one independent circular arc at equal sweep fractions, read-only."""
    _validate_args(jdp_layer, dxf_layer, tolerance_mm, dxf_source_unit)
    jdp = _checked_arc(_selected_jdp_geometry(jdp_path, jdp_layer))
    dxf, unit_evidence = _read_r12_shape(dxf_path, dxf_layer, dxf_source_unit, allow_arc=True)
    if not isinstance(dxf, ArcSpan):
        raise WorkbenchError("COMPARE_ARC", "DXF 指定图层只对照一条独立 ARC。")
    try:
        deviation, details = _arc_deviations(jdp, dxf)
        if not isfinite(deviation) or not all(isfinite(v) for v in details["endpoint_deviations_mm"]):
            raise OverflowError
    except OverflowError as error:
        raise WorkbenchError("COMPARE_ARC", "圆弧偏差超出可表示范围。") from error
    within = deviation <= tolerance_mm
    return dict(status="within_tolerance" if within else "outside_tolerance", within_tolerance=within,
                scope="same_fraction_arc_bound_only", kind="arc", units="mm", tolerance_mm=float(tolerance_mm),
                deviation_bound_mm=deviation, dxf_source_unit_evidence=unit_evidence, jdp_layer=jdp_layer,
                dxf_layer=dxf_layer, details=details)
