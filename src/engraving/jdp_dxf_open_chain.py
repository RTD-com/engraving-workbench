"""Read-only geometry comparison of one directed open line/arc/line chain."""

from dataclasses import dataclass
from math import degrees, dist, isfinite
from pathlib import Path

from .document import WorkbenchError
from .geometry import ArcSpan, Point, Polyline, bulge_span
from .jdp import _read_selected_composite
from .jdp_dxf_compare import _ARC_GUARD_DEG, _arc_deviations, _read_r12_shape, _validate_args
from .storage import _input_file


_KIND = "open_line_arc_chain"
_ERROR = "COMPARE_OPEN_CHAIN"
_JOINT_MM = 0.001  # Recognition only; gaps are reported and never snapped.
_DXF_MAX_BYTES = 4 * 1024 * 1024


def _bad(source: str, reason: str) -> WorkbenchError:
    return WorkbenchError(_ERROR, f"{source}：{reason}")


@dataclass(frozen=True, slots=True)
class _Edge:
    start: Point
    end: Point
    arc: ArcSpan | None = None

    def reversed(self) -> "_Edge":
        a = self.arc
        return _Edge(self.end, self.start,
                     None if a is None else ArcSpan(a.center, a.radius, a.start + a.sweep, -a.sweep))


def _read_dxf(path: Path, layer: str, unit: str | None, *,
              snapshot: bytes | None = None) -> tuple[tuple[_Edge, ...], str]:
    data = snapshot
    if data is None:
        _input_file(path, ".dxf")
        try:
            with path.open("rb") as source:
                data = source.read(_DXF_MAX_BYTES + 1)
        except OSError as error:
            raise WorkbenchError("INVALID_FILE", f"无法读取 DXF 文件 {path.name}。") from error
    if len(data) > _DXF_MAX_BYTES:
        raise _bad("DXF", "开放线链对照限定 4 MiB 以内的文本 DXF。")
    try:
        shape, evidence = _read_r12_shape(path, layer, unit, allow_arc=True, allow_polyline=True, snapshot=data)
    except WorkbenchError as error:
        if error.code == "COMPARE_ROUNDED_RECTANGLE":
            raise _bad("DXF", "多段线或顶点含非平面、隐藏或拟合标志。") from error
        raise
    if not isinstance(shape, Polyline) or shape.closed or len(shape.vertices) != 4:
        raise _bad("DXF", "须为恰有四个顶点、未标记闭合的二维 POLYLINE。")
    if shape.vertices[-1].bulge != 0:
        raise _bad("DXF", "开放多段线的尾端不能声明未比较的弧。")
    edges = []
    for first, second in shape.segments():
        span = bulge_span(first, second)
        if span is None and first.bulge:
            raise _bad("DXF", "不能把退化的带凸度顶点当作直线。")
        edges.append(_Edge(first.xy, second.xy, span))
    return tuple(edges), evidence


def _read_jdp(path: Path, layer: str, *, snapshot: bytes | None = None) -> tuple[_Edge, ...]:
    try:
        shape = _read_selected_composite(path, layer, snapshot=snapshot)
    except WorkbenchError as error:
        if error.code == "COMPARE_ROUNDED_RECTANGLE":
            raise _bad("JDP", "须为单个开放复合线链。") from error
        raise
    if shape.closed or len(shape.segments) != 3:
        raise _bad("JDP", "须为三段、未标记闭合的复合线链。")
    edges = []
    for row in shape.segments:
        arc = None
        if row.arc is not None:
            if row.source_angles_rad is None:
                raise _bad("JDP", "缺少原始圆弧走向。")
            start, end = row.source_angles_rad
            arc = ArcSpan(row.arc.center, row.arc.radius, degrees(start), degrees(end - start))
        edges.append(_Edge(row.start, row.end, arc))
    return tuple(edges)


def _recognize(source: str, edges: tuple[_Edge, ...]) -> tuple[float, ...]:
    if [edge.arc is not None for edge in edges] != [False, True, False]:
        raise _bad(source, "必须依次为直线、真圆弧、直线。")
    for edge in edges:
        length = dist(edge.start, edge.end)
        if not isfinite(length) or length <= _JOINT_MM:
            raise _bad(source, "段端点距离无效或退化。")
        a = edge.arc
        if a is not None and (
            not all(map(isfinite, (*a.center, a.radius, a.start, a.sweep)))
            or not _ARC_GUARD_DEG < abs(a.sweep) < 360 - _ARC_GUARD_DEG
            or a.radius <= 0 or any(c + a.radius == c or c - a.radius == c for c in a.center)
            or not max(dist(edge.start, a.at(a.start)),
                       dist(edge.end, a.at(a.start + a.sweep))) <= _JOINT_MM
        ):
            raise _bad(source, "必须是可用原参数表示的非退化、不满一周的真圆弧。")
    gaps = tuple(dist(a.end, b.start) for a, b in zip(edges, edges[1:]))
    if not all(gap <= _JOINT_MM for gap in gaps):
        raise _bad(source, "相邻段有缺口或仅局部反向，不补线或吸附。")
    separation = dist(edges[0].start, edges[-1].end)
    if not isfinite(separation) or separation <= _JOINT_MM:
        raise _bad(source, "首末端必须实际分离，不只依赖开放标志。")
    return gaps


def _correspondence(jdp: tuple[_Edge, ...], dxf: tuple[_Edge, ...], *, reverse: bool) -> list[dict]:
    matched = tuple(e.reversed() for e in reversed(dxf)) if reverse else dxf
    details = []
    for i, (a, b) in enumerate(zip(jdp, matched, strict=True), 1):
        endpoints = [dist(a.start, b.start), dist(a.end, b.end)]
        bound, curve = _arc_deviations(a.arc, b.arc) if a.arc is not None else (0.0, {})
        # Prefer recorded endpoints, not trigonometric reconstruction, for these fields.
        bound = max(bound, *endpoints)
        if not isfinite(bound) or not all(map(isfinite, endpoints)):
            raise OverflowError
        details.append(dict(curve, segment=i, dxf_source_segment=4 - i if reverse else i,
                            kind="arc" if a.arc is not None else "line",
                            deviation_bound_mm=bound, endpoint_deviations_mm=endpoints,
                            jdp_endpoints_mm=[list(a.start), list(a.end)],
                            dxf_endpoints_mm=[list(b.start), list(b.end)]))
    return details


def compare_jdp_dxf_open_line_arc_chain(
    jdp_path: Path, dxf_path: Path, *, jdp_layer: str, dxf_layer: str, tolerance_mm: float,
    dxf_source_unit: str | None = None,
) -> dict:
    """Compare intact 2D chains, allowing only one global reversal."""
    _validate_args(jdp_layer, dxf_layer, tolerance_mm, dxf_source_unit)
    jdp = _read_jdp(jdp_path, jdp_layer)
    jdp_gaps = _recognize("JDP", jdp)
    dxf, unit_evidence = _read_dxf(dxf_path, dxf_layer, dxf_source_unit)
    dxf_gaps = _recognize("DXF", dxf)
    choices = []
    for reverse in (False, True):
        try:
            rows = _correspondence(jdp, dxf, reverse=reverse)
        except OverflowError:
            continue
        choices.append((max(row["deviation_bound_mm"] for row in rows), reverse, rows))
    if not choices:
        raise _bad("对照", "偏差超出可表示范围。")
    bound, reverse, rows = min(choices, key=lambda candidate: candidate[:2])
    first = next((r["segment"] for r in rows if r["deviation_bound_mm"] > tolerance_mm), None)
    return dict(status="within_tolerance" if first is None else "outside_tolerance",
                within_tolerance=first is None, scope="selected_open_chain_geometry_only", kind=_KIND,
                units="mm", tolerance_mm=float(tolerance_mm), deviation_bound_mm=bound,
                first_excess_segment=first, dxf_reversed=reverse, dxf_source_unit_evidence=unit_evidence,
                jdp_layer=jdp_layer, dxf_layer=dxf_layer, shape_recognition_mm=_JOINT_MM,
                jdp_joint_gaps_mm=list(jdp_gaps), dxf_joint_gaps_mm=list(dxf_gaps), segments=rows,
                source_identity="not_verified", machine_acceptance="not_assessed")
