"""Read-only, source-bound comparison of a saved horizontal capsule plate audit."""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from math import dist, fsum, ulp
from pathlib import Path
from re import fullmatch

from .cam_audit_verify import _parse_report_json, validate_report
from .capsule_clearance import _capsule_axis, _checked_hole, check_clearances
from .document import WorkbenchError
from .extended_trace_audit import (
    SWEEP_TOLERANCE_DEG, XY_TOLERANCE_MM, _MAX_BYTES, _check_audit_current,
    _compare, _plain_file, _require, _work_segments,
)
from .extended_trace_depth_schedule import expected_depth_schedule, verify_depth_schedule
from .geometry import ArcSpan, Circle, Polyline
from .jdp_rounded_evidence import _snapshot, _workspace_path
from .line_depth_profile import MAX_GEOMETRY_MM, _xy
from .segments import EPSILON, Segment
from .storage import validate_cam_audit_filename


_SCOPE = "offline_capsule_plate_source_and_depth_audit_only"
_MISMATCH = "CAPSULE_PLATE_AUDIT_SOURCE_MISMATCH"
_GEOMETRY = "UNSUPPORTED_CAPSULE_PLATE_AUDIT_GEOMETRY"


@dataclass(frozen=True, slots=True)
class _ExpectedPath:
    entity_id: str
    label: str
    role: str
    side: str
    segments: tuple[Segment, ...]


def _expected_paths(outline: Polyline, holes: tuple[Circle, Circle], outline_id: str,
                    hole_ids: tuple[str, str], cutter: Fraction) -> tuple[_ExpectedPath, ...]:
    axis = _capsule_axis(outline)
    low, high, across, radius = axis.low, axis.high, axis.across, axis.radius
    want_vertices = ((low, across-radius, 0), (high, across-radius, 1),
                     (high, across+radius, 0), (low, across+radius, 1))
    _require(axis.major == 0 and tuple((v.x, v.y, v.bulge) for v in outline.vertices) == want_vertices,
             "只接受 113/114 水平长圆的默认起点及正向四接点。", _GEOMETRY)
    # Require disjoint holes strictly inside the source. This is a narrow
    # topology check, not the caller's production wall requirement.
    _require(check_clearances(outline, holes, EPSILON)["fits"],
             "两个圆孔须不相交且严格位于长圆内。", _GEOMETRY)

    paths = []
    for index, (hole, entity_id) in enumerate(zip(holes, hole_ids, strict=True), 1):
        (x, y), r = _checked_hole(hole, index)
        offset_radius = r - cutter
        _require(offset_radius > Fraction(EPSILON), f"孔 {index}：刀径太大，不能保留可区分的内补偿圆。", _GEOMETRY)
        center = float(x), float(y)
        a, b = (float(x+offset_radius), float(y)), (float(x-offset_radius), float(y))
        segments = (Segment(a, b, ArcSpan(center, float(offset_radius), 0, 180)),
                    Segment(b, a, ArcSpan(center, float(offset_radius), 180, 180)))
        paths.append(_ExpectedPath(entity_id, f"孔 {index}", "hole", "inside", segments))

    r = radius + cutter
    bottom, top = float(across-r), float(across+r)
    x1, x2, y = float(low), float(high), float(across)
    a, b, c, d = (x1, bottom), (x2, bottom), (x2, top), (x1, top)
    outer = (Segment(a, b), Segment(b, c, ArcSpan((x2, y), float(r), -90, 180)),
             Segment(c, d), Segment(d, a, ArcSpan((x1, y), float(r), 90, 180)))
    paths.append(_ExpectedPath(outline_id, "外轮廓", "outer", "outside", outer))
    return tuple(paths)


def _check_representable(segments: tuple[Segment, ...], label: str) -> None:
    for edge in segments:
        points = (edge.start, edge.end) if edge.arc is None else (edge.start, edge.end, edge.arc.center)
        floor = 16 * max(ulp(v) for pt in points for v in pt)
        scale = dist(edge.start, edge.end) if edge.arc is None else min(
            edge.arc.radius, dist(edge.start, edge.end),
        )
        _require(scale > floor, f"{label}：补偿段在当前坐标下不能可靠表示。", _GEOMETRY)


def verify_capsule_plate_audit(
    workspace: Path, *, outline: Polyline, holes: tuple[Circle, Circle],
    outline_id: str, hole_ids: tuple[str, str], audit_path: str, expected_audit_sha256: str,
    expected_work_origin_mm, expected_tool_diameter_mm: float, expected_final_depth_mm: float,
    expected_max_stepdown_mm: float,
) -> dict:
    origin = _xy(expected_work_origin_mm, "调用者的工件原点")
    diameter = expected_tool_diameter_mm
    if type(diameter) not in (int, float) or not EPSILON < diameter <= MAX_GEOMETRY_MM:
        raise WorkbenchError("INVALID_ARGUMENT", "请提供有限的正数刀径（毫米）。")
    if type(expected_audit_sha256) is not str or fullmatch(r"[a-fA-F0-9]{64}", expected_audit_sha256) is None:
        raise WorkbenchError("INVALID_ARGUMENT", "请提供独立可信的 64 位 SHA-256。")
    depth = expected_depth_schedule(
        expected_final_depth_mm, expected_max_stepdown_mm, invalid_code="INVALID_CAPSULE_PLATE_AUDIT_DEPTH_SCHEDULE",
    )
    cutter_radius = diameter / 2
    expected = []
    for path in _expected_paths(outline, holes, outline_id, hole_ids, Fraction(cutter_radius)):
        _check_representable(path.segments, path.label)
        edges = _work_segments(path.segments, origin, _GEOMETRY)
        _check_representable(edges, path.label)
        expected.append((path, edges, fsum(edge.length for edge in edges)))

    workspace = workspace.resolve()
    path = _workspace_path(workspace, audit_path, ".json")
    validate_cam_audit_filename(path)
    _plain_file(workspace, path, trace_name="长圆双孔木牌")
    snap = _snapshot(workspace, path, _MAX_BYTES)
    if snap.resolved != path:
        raise WorkbenchError("INVALID_FILE", "不通过链接读取审核报告。")
    digest = sha256(snap.data).hexdigest()
    if digest != expected_audit_sha256.lower():
        raise WorkbenchError("AUDIT_REPORT_SHA_MISMATCH", "审核文件与提供的可信摘要不符。")
    report = _parse_report_json(snap.data)
    if (type(report) is not dict or type(report.get("schema_version")) is not int
            or report["schema_version"] != 1 or report.get("mode") != "closed_profile"):
        raise WorkbenchError("INVALID_AUDIT_REPORT", "只接受版本 1 的离线 closed_profile 审核报告。")
    summary = validate_report(report)

    def require(condition: bool, message: str) -> None:
        _require(condition, message, _MISMATCH)

    require(tuple(report["work_origin_mm"]) == origin, "报告的工件原点与调用者明确指定的原点不符。")
    maxima = [0.0] * 5
    for level_index, level in enumerate(report["levels"], 1):
        layer = f"第 {level_index} 层"
        require(len(level["paths"]) == 3, f"{layer}：必须有两孔内补偿和一个长圆外补偿。")
        for (wanted, edges, length), got in zip(expected, level["paths"], strict=True):
            here = f"{layer}{wanted.label}"
            require(got["entity_id"] == wanted.entity_id, f"{here}：图元 ID 或孔顺序与明确指定的对象不符。")
            require((got["closed"], got["role"], got["side"]) == (True, wanted.role, wanted.side),
                    f"{here}：闭合角色或内/外补偿不符。")
            require(got["stock_sweep"]["cutter_radius_mm"] == cutter_radius, f"{here}：报告刀半径与独立刀径不符。")
            cuts = [row for row in got["rows"] if row["motion"] == "cut"]
            require(len(cuts) == len(edges), f"{here}：切段数与真半圆轮廓不符。")
            lengths = []
            for i, (edge, row) in enumerate(zip(edges, cuts, strict=True), 1):
                *deltas, measured = _compare(edge, row, f"{here}第 {i} 段", _MISMATCH)
                maxima = [max(a, b) for a, b in zip(maxima, deltas, strict=True)]
                lengths.append(measured)
            require(max(abs(fsum(lengths)-length), abs(got["cut_length_mm"]-length)) <= XY_TOLERANCE_MM,
                    f"{here}：切段总长与独立补偿计算不符。")

    result = verify_depth_schedule({
        "schema_version": summary["schema_version"], "units": "mm",
        "outline_entity_id": outline_id, "hole_entity_ids": list(hole_ids),
        "report_sha256": digest, "sha256_matches": True, "report_structure_valid": True, "geometry_matches": True,
        "work_origin_mm": list(origin), "expected_tool_diameter_mm": float(diameter),
        "cutter_radius_matches": True, "path_entity_order": [*hole_ids, outline_id],
        "level_count": summary["level_count"], "path_count": summary["path_count"], "row_count": summary["row_count"],
        "cutting_segments": sum(len(edges) for _, edges, _ in expected) * summary["level_count"],
        "depths_mm": [level["z_mm"] for level in report["levels"]], "plan_hash": summary["plan_hash"],
        "max_xy_deviation_bound_mm": maxima[0], "max_segment_length_delta_mm": maxima[1],
        "max_arc_center_delta_mm": maxima[2], "max_arc_radius_delta_mm": maxima[3],
        "max_arc_sweep_delta_deg": maxima[4], "xy_tolerance_mm": XY_TOLERANCE_MM,
        "sweep_tolerance_deg": SWEEP_TOLERANCE_DEG, "source_identity": "not_verified",
        "machine_acceptance": "not_assessed",
    }, depth, scope=_SCOPE, mismatch_code="CAPSULE_PLATE_AUDIT_DEPTH_SCHEDULE_MISMATCH")
    _check_audit_current(workspace, snap, error_code="CAPSULE_PLATE_AUDIT_FILE_CHANGED")
    return result
