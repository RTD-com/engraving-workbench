"""Bind an existing offline four-segment centerline report to a current drawing."""

from collections.abc import Callable
from hashlib import sha256
from math import atan2, degrees, dist, fsum, isfinite, radians, ulp
from pathlib import Path
from re import fullmatch
from stat import S_ISREG

from .cam_audit_verify import _parse_report_json, validate_report
from .document import WorkbenchError
from .extended_mixed_trace_depth import _checked_extended_mixed_trace
from .geometry import ArcSpan, Point
from .jdp_dxf_compare import _arc_deviations
from .jdp_rounded_evidence import _Snapshot, _snapshot, _workspace_path
from .line_depth_profile import _xy
from .segments import Segment
from .storage import validate_cam_audit_filename


XY_TOLERANCE_MM = 1e-5
SWEEP_TOLERANCE_DEG = 2e-5
_MAX_BYTES = 256 * 1024
_MISMATCH = "EXTENDED_TRACE_AUDIT_SOURCE_MISMATCH"


def _require(condition: bool, message: str, error_code: str = _MISMATCH) -> None:
    if not condition:
        raise WorkbenchError(error_code, message)


def _plain_file(workspace: Path, path: Path, *, trace_name: str = "四段线稿") -> None:
    try:
        for component in (path, *path.parents):
            if component == workspace:
                break
            if component.is_symlink() or component.is_junction():
                raise WorkbenchError("INVALID_FILE", "审核报告及父目录不接受链接。")
        info = path.lstat()
    except FileNotFoundError as error:
        raise WorkbenchError("FILE_NOT_FOUND", f"找不到{trace_name}审核报告。") from error
    except OSError as error:
        raise WorkbenchError("INVALID_FILE", "无法检查审核报告文件。") from error
    if not S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise WorkbenchError("INVALID_FILE", "审核报告须为独立普通文件。")


def _precise(point, where: str, error_code: str) -> Point:
    x, y = point
    _require(all(isfinite(v) and 16 * ulp(v) <= XY_TOLERANCE_MM for v in (x, y)),
             f"{where}：坐标精度不足以进行固定差限的核对。", error_code)
    return x, y


def _work_segments(source: tuple[Segment, ...], origin: Point, error_code: str) -> tuple[Segment, ...]:
    def work(point: Point) -> Point:
        x, y = _precise(point, "原图坐标", error_code)
        return _precise((x - origin[0], y - origin[1]), "工件坐标", error_code)

    return tuple(Segment(work(s.start), work(s.end), None if s.arc is None else
                         ArcSpan(work(s.arc.center), s.arc.radius, s.arc.start, s.arc.sweep)) for s in source)


def _compare(edge: Segment, row: dict, where: str, error_code: str) -> tuple[float, float, float, float, float, float]:
    start, end = (_precise(row[name][:2], where, error_code) for name in ("start_mm", "end_mm"))
    _require(row["geometry"] == ("line" if edge.arc is None else "arc"), f"{where}：直线/圆弧段型或顺序不匹配。", error_code)
    bound = max(dist(edge.start, start), dist(edge.end, end))
    center_delta = radius_delta = sweep_delta = 0.0
    if edge.arc is None:
        source_dx, source_dy = edge.end[0]-edge.start[0], edge.end[1]-edge.start[1]
        _require(source_dx*(end[0]-start[0]) + source_dy*(end[1]-start[1]) > 0,
                 f"{where}：直段零长、反向或方向不匹配。", error_code)
        length = dist(start, end)
    else:
        source = edge.arc
        center = _precise(row["center_mm"][:2], where, error_code)
        sweep, radius = row["sweep_deg"], row["radius_mm"]
        sweep_delta = abs(source.sweep - sweep)
        _require((source.sweep > 0) == (sweep > 0) and sweep_delta <= SWEEP_TOLERANCE_DEG,
                 f"{where}：圆弧的有符号扫角不匹配。", error_code)
        arc = ArcSpan(center, radius, degrees(atan2(start[1]-center[1], start[0]-center[0])), sweep)
        # Endpoint agreement alone cannot exclude a different or complementary arc.
        curve_bound, details = _arc_deviations(source, arc)
        center_delta = details["center_deviation_mm"]
        radius_delta = details["radius_difference_mm"]
        bound = max(bound, curve_bound)
        length = radius * radians(abs(sweep))
    length_delta = abs(length - edge.length)
    _require(bound <= XY_TOLERANCE_MM and length_delta <= XY_TOLERANCE_MM,
             f"{where}：坐标、圆心、半径或几何长度超出差限。", error_code)
    return bound, length_delta, center_delta, radius_delta, sweep_delta, length


def _verify_trace_audit_evidence(
    workspace: Path, *, checked_source: Callable[[], tuple[Segment, ...]], entity_id: str, audit_path: str,
    expected_audit_sha256: str, expected_work_origin_mm, scope: str, trace_name: str,
    cut_count_label: str, mismatch_code: str,
) -> tuple[dict, _Snapshot]:
    """Compare the bounded report to source segments supplied by a shape-specific proof."""
    def require(condition: bool, message: str) -> None:
        _require(condition, message, mismatch_code)

    origin = _xy(expected_work_origin_mm, "调用者的工件原点")
    if type(expected_audit_sha256) is not str or fullmatch(r"[a-fA-F0-9]{64}", expected_audit_sha256) is None:
        raise WorkbenchError("INVALID_ARGUMENT", "请提供独立可信的 64 位 SHA-256。")
    expected = _work_segments(checked_source(), origin, mismatch_code)

    workspace = workspace.resolve()
    path = _workspace_path(workspace, audit_path, ".json")
    validate_cam_audit_filename(path)
    _plain_file(workspace, path, trace_name=trace_name)
    snapshot = _snapshot(workspace, path, _MAX_BYTES)
    if snapshot.resolved != path:
        raise WorkbenchError("INVALID_FILE", "不通过链接读取审核报告。")
    digest = sha256(snapshot.data).hexdigest()
    if digest != expected_audit_sha256.lower():
        raise WorkbenchError("AUDIT_REPORT_SHA_MISMATCH", "审核文件与提供的可信摘要不符。")
    report = _parse_report_json(snapshot.data)
    if (type(report) is not dict or type(report.get("schema_version")) is not int
            or report["schema_version"] != 1 or report.get("mode") != "on_line"):
        raise WorkbenchError("INVALID_AUDIT_REPORT", "只接受版本 1 的离线 on_line 审核报告。")
    summary = validate_report(report)
    require(tuple(report["work_origin_mm"]) == origin, "报告的工件原点与调用者明确指定的原点不符。")

    maxima = [0.0] * 5
    total = fsum(s.length for s in expected)
    for level_index, level in enumerate(report["levels"], 1):
        label = f"第 {level_index} 层"
        require(len(level["paths"]) == 1, f"{label}：必须恰有一条开放中心线。")
        row_path, = level["paths"]
        require(row_path["entity_id"] == entity_id, f"{label}：图元 ID 与当前选定对象不同。")
        require(not row_path["closed"] and row_path["role"] == "centerline" and row_path["side"] == "none",
                 f"{label}：须为无补偿的开放中心线。")
        cuts = [row for row in row_path["rows"] if row["motion"] == "cut"]
        require(len(cuts) == len(expected), f"{label}：必须有顺序固定的{cut_count_label}几何切段。")
        read_lengths = []
        for segment_index, (edge, row) in enumerate(zip(expected, cuts, strict=True), 1):
            *errors, length = _compare(edge, row, f"{label}第 {segment_index} 段", mismatch_code)
            maxima = [max(a,b) for a,b in zip(maxima, errors, strict=True)]
            read_lengths.append(length)
        require(abs(fsum(read_lengths) - total) <= XY_TOLERANCE_MM
                 and abs(row_path["cut_length_mm"] - total) <= XY_TOLERANCE_MM,
                 f"{label}：有序切段总长与原图不符。")

    result = {
        "scope": scope, "schema_version": summary["schema_version"],
        "units": "mm", "entity_id": entity_id, "source_identity": "not_verified",
        "report_sha256": digest, "sha256_matches": True, "report_structure_valid": True, "geometry_matches": True,
        "work_origin_mm": list(origin), "direction": "source_vertex_order", "source_length_mm": total,
        "plan_hash": summary["plan_hash"], "level_count": summary["level_count"],
        "depths_mm": [level["z_mm"] for level in report["levels"]],
        "row_count": summary["row_count"], "cutting_segments": len(expected)*summary["level_count"],
        "max_xy_deviation_bound_mm": maxima[0], "max_segment_length_delta_mm": maxima[1],
        "max_arc_center_delta_mm": maxima[2], "max_arc_radius_delta_mm": maxima[3],
        "max_arc_sweep_delta_deg": maxima[4], "xy_tolerance_mm": XY_TOLERANCE_MM,
        "sweep_tolerance_deg": SWEEP_TOLERANCE_DEG, "machine_acceptance": "not_assessed",
    }
    return result, snapshot


def _verify_extended_trace_audit_evidence(workspace: Path, *, geometry, entity_id: str, audit_path: str,
                                          expected_audit_sha256: str, expected_work_origin_mm
                                          ) -> tuple[dict, _Snapshot]:
    return _verify_trace_audit_evidence(
        workspace,
        checked_source=lambda: _checked_extended_mixed_trace(geometry, work_origin_mm=expected_work_origin_mm)[2],
        entity_id=entity_id, audit_path=audit_path, expected_audit_sha256=expected_audit_sha256,
        expected_work_origin_mm=expected_work_origin_mm, scope="offline_four_segment_source_audit_only",
        trace_name="四段线稿", cut_count_label="四个", mismatch_code=_MISMATCH,
    )


def _check_audit_current(workspace: Path, snapshot: _Snapshot, *,
                         error_code: str = "EXTENDED_TRACE_AUDIT_FILE_CHANGED") -> None:
    try:
        _plain_file(workspace, snapshot.original)
        snapshot.check_current(workspace)
    except WorkbenchError as error:
        raise WorkbenchError(error_code, "复核期间审核报告或路径已改变。") from error


def verify_extended_trace_audit(workspace: Path, *, geometry, entity_id: str, audit_path: str,
                                expected_audit_sha256: str, expected_work_origin_mm) -> dict:
    result, snapshot = _verify_extended_trace_audit_evidence(
        workspace, geometry=geometry, entity_id=entity_id, audit_path=audit_path,
        expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
    )
    _check_audit_current(workspace.resolve(), snapshot)
    return result
