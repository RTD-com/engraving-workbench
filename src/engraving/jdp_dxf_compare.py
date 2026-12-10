"""Read-only, metric comparison of two explicitly selected elementary profiles."""

from math import dist, fsum, isfinite
from pathlib import Path

from .document import WorkbenchError
from .geometry import Circle, Line, Polyline
from .jdp import JDP_LAYER_NAME_LIMIT, read_jdp
from .storage import UNIT_CODES, _dxf_input, _geometry, _scale


MIN_COMPARE_TOLERANCE_MM = 1e-9
MAX_COMPARE_TOLERANCE_MM = 1000.0
MAX_DXF_COMPARE_LAYER = 255


def _layer_arg(name: str, maximum: int) -> None:
    if not isinstance(name, str) or not 1 <= len(name) <= maximum or "\0" in name:
        raise WorkbenchError("INVALID_ARGUMENT", "必须给出一个非空、无 NUL 的确切来源图层名。")


def _one(items, source: str) -> Line | Circle | Polyline:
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


def _read_r12_primitive(path: Path, layer: str, source_unit: str | None) -> tuple[Line | Circle, str]:
    with _dxf_input(path, errors="strict") as source:
        if source.loaded_dxfversion != "AC1009":
            raise WorkbenchError("UNSUPPORTED_DXF_VERSION", "基础图元对照只接受 R12 DXF。")
        header = source.header.get("$INSUNITS", 0)
        if header not in (0, UNIT_CODES["mm"]):
            raise WorkbenchError("UNIT_MISMATCH", "基础图元对照只接受毫米 DXF。")
        scale = _scale(source, source_unit)
        if any(not layout.is_modelspace and len(layout) for layout in source.layouts):
            raise WorkbenchError("COMPARE_PRIMITIVE", "基础图元对照不忽略图纸空间实体。")

        model = source.modelspace()

        def rows():
            # Never project a small nonzero Z to XY or let a missing coordinate
            # silently become a default. Reject unsupported entities in every layer.
            for item in model:
                fields = {"LINE": ("start", "end"), "CIRCLE": ("center", "radius")}.get(item.dxftype())
                if fields is None or not all(item.dxf.hasattr(key) for key in fields):
                    raise WorkbenchError("COMPARE_PRIMITIVE", "DXF 模型空间只支持完整 LINE/CIRCLE，不跳过别层实体。")
                if (item.dxf.get("invisible", 0) or item.dxf.get("thickness", 0) != 0
                        or tuple(item.dxf.get("extrusion", (0, 0, 1))) != (0, 0, 1)
                        or any(key != "radius" and item.dxf.get(key).z != 0 for key in fields)):
                    raise WorkbenchError("COMPARE_PRIMITIVE", "DXF 含非平面或隐藏实体。")
                geometry = _primitive(_geometry(item, scale, None, 0, ellipse_arc=False))
                if item.dxf.layer == layer:
                    yield geometry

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


def compare_jdp_dxf_primitive(jdp_path: Path, dxf_path: Path, *, jdp_layer: str, dxf_layer: str,
                              tolerance_mm: float, dxf_source_unit: str | None = None) -> dict:
    """Compare two selected decoded primitives without replacing an active drawing."""
    _layer_arg(jdp_layer, JDP_LAYER_NAME_LIMIT)
    _layer_arg(dxf_layer, MAX_DXF_COMPARE_LAYER)
    if (type(tolerance_mm) not in (int, float)
            or not MIN_COMPARE_TOLERANCE_MM <= tolerance_mm <= MAX_COMPARE_TOLERANCE_MM):
        raise WorkbenchError("INVALID_ARGUMENT", "公差必须是 0.000000001 至 1000 mm 的有限数字。")
    if dxf_source_unit is not None and dxf_source_unit != "mm":
        raise WorkbenchError("UNIT_MISMATCH", "DXF 来源单位只能明确指定 mm。")
    work = read_jdp(jdp_path, "mm")
    jdp = _primitive(_one((e.geometry for e in work.entities if e.layer == jdp_layer), "JDP"))
    dxf, unit_evidence = _read_r12_primitive(dxf_path, dxf_layer, dxf_source_unit)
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
