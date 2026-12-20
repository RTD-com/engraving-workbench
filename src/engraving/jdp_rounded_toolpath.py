"""Bind one already-archived offline rounded outline to its two source drawings."""

from dataclasses import dataclass
from hashlib import sha256
from math import dist
from pathlib import Path
from re import fullmatch

from .cam_audit_verify import _parse_report_json, validate_report
from .document import WorkbenchError
from .geometry import Point
from .jdp_rounded_evidence import _load_rounded_reference_evidence, _snapshot, _workspace_path
from .storage import validate_cam_audit_filename

# The user's caller cannot widen the comparison or pass in different settings.
_XY_MM = 0.00001
_SWEEP_DEG = 0.00002
_ORIGIN = (-30.0, -20.0)
_DEPTHS = (-1, -2, -2.5)
_TOOL_RADIUS = 2
_SAFETY_Z = 5
_MAX_AUDIT_BYTES = 256 * 1024
_EXPECTED_MOTIONS = ("approach",) + ("cut",) * 8 + ("retract",)


@dataclass(frozen=True, slots=True)
class _ExpectedCut:
    segment: str
    start: Point
    end: Point
    center: Point | None = None
    radius: float | None = None
    sweep: float | None = None


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise WorkbenchError("REFERENCE_TOOLPATH_MISMATCH", reason)


def _work_point(xy: Point) -> Point:
    return xy[0] - _ORIGIN[0], xy[1] - _ORIGIN[1]


def _expected_cuts(segments: list[dict], source: str) -> tuple[_ExpectedCut, ...]:
    cuts = []
    # 084 returns sides/corners in counterclockwise spatial order. Flip it,
    # and derive the tool centerline by elementary parallel/concentric offsets.
    for row in reversed(segments):
        label = row["segment"]
        if row["kind"] == "line":
            first, second = row[f"{source}_endpoints_mm"]
            a, b = (second, first) if label in {"bottom", "right"} else (first, second)
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = dist(a, b)
            offset = (-_TOOL_RADIUS * dy / length, _TOOL_RADIUS * dx / length)
            cut = _ExpectedCut(label, _work_point((a[0] + offset[0], a[1] + offset[1])),
                               _work_point((b[0] + offset[0], b[1] + offset[1])))
        else:
            arc = row[source]
            center = arc["center_mm"]
            radius = arc["radius_mm"]
            offset_radius = radius + _TOOL_RADIUS
            _require(abs(offset_radius - 7) <= _XY_MM, f"{source} {label}：补偿半径不在 R7 支持范围。")
            a, b = reversed(arc["endpoints_mm"])

            def offset_point(p) -> Point:
                return _work_point((center[0] + (p[0] - center[0]) * offset_radius / radius,
                                    center[1] + (p[1] - center[1]) * offset_radius / radius))

            cut = _ExpectedCut(label, offset_point(a), offset_point(b), _work_point(center),
                               offset_radius, -arc["sweep_deg"])
        cuts.append(cut)
    return tuple(cuts)


def _read_archived_cuts(report: dict) -> tuple[list[dict], ...]:
    # The archive reader has already checked every row/field, including exact
    # continuity, layer Zs, and the report's own sum of section lengths.
    _require(tuple(report["work_origin_mm"]) == _ORIGIN, "审核报告的工件原点不是 (-30, -20) mm。")
    _require(len(report["levels"]) == len(_DEPTHS), "审核报告必须恰有三层。")
    cuts = []
    for i, (group, depth) in enumerate(zip(report["levels"], _DEPTHS, strict=True)):
        prefix = f"levels[{i}]"
        _require(group["z_mm"] == depth and len(group["paths"]) == 1,
                 f"{prefix}：深度不符或不是单一路径。")
        path, = group["paths"]
        _require(path["role"] == "outer" and path["side"] == "outside" and path["closed"]
                 and path["stock_sweep"]["cutter_radius_mm"] == _TOOL_RADIUS,
                 f"{prefix}：须为 Ø4 顺时针闭环的外补偿。")
        rows = path["rows"]
        _require(tuple(row["motion"] for row in rows) == _EXPECTED_MOTIONS,
                 f"{prefix}：须为一次下刀、八段切削、一次退刀，不能插入其他动作。")
        _require(rows[0]["start_mm"][2] == rows[-1]["end_mm"][2] == _SAFETY_Z,
                 f"{prefix}：虚拟安全平面应是 5 mm。")
        cuts.append(rows[1:-1])
    return tuple(cuts)


def _compare_cuts(levels: tuple[list[dict], ...], expected: tuple[_ExpectedCut, ...], source: str) -> dict:
    max_xy = max_radius = max_sweep = 0.0
    first_segment = None
    for i, cuts in enumerate(levels):
        start = cuts[0]["start_mm"][:2]
        candidates = [j for j, cut in enumerate(expected) if dist(start, cut.start) <= _XY_MM]
        _require(len(candidates) == 1, f"{source} levels[{i}].rows[1]：切削起点不对应原图外补偿切点。")
        first, = candidates
        if first_segment is None:
            first_segment = expected[first].segment
        ordered = expected[first:] + expected[:first]
        for actual, want in zip(cuts, ordered, strict=True):
            prefix = f"{source} levels[{i}].rows[{actual['row_index']}] ({want.segment})"
            _require(actual["geometry"] == ("arc" if want.center is not None else "line"),
                     f"{prefix}：直线/真圆弧与预期不符。")
            miss = max(dist(actual["start_mm"][:2], want.start), dist(actual["end_mm"][:2], want.end))
            _require(miss <= _XY_MM, f"{prefix}：切削端点偏离原图外补偿，或顺序、方向不同。")
            max_xy = max(max_xy, miss)
            if want.center is not None:
                center = dist(actual["center_mm"][:2], want.center)
                radius = abs(actual["radius_mm"] - want.radius)
                sweep = abs(actual["sweep_deg"] - want.sweep)
                _require(center <= _XY_MM and radius <= _XY_MM and abs(actual["radius_mm"] - 7) <= _XY_MM
                         and sweep <= _SWEEP_DEG and abs(actual["sweep_deg"] + 90) <= _SWEEP_DEG,
                         f"{prefix}：弧心、R7 半径或顺时针 90° 扫角不符。")
                max_xy, max_radius, max_sweep = max(max_xy, center), max(max_radius, radius), max(max_sweep, sweep)
    return dict(first_cut=first_segment, max_point_delta_mm=max_xy, max_radius_delta_mm=max_radius,
                max_sweep_delta_deg=max_sweep)


def verify_rounded_reference_toolpath(workspace: Path, *, path: str, audit_path: str,
                                      expected_audit_sha256: str) -> dict:
    """Check a read-only, fixed offline case without calling the CAM generator."""
    if (type(expected_audit_sha256) is not str
            or fullmatch(r"[a-f0-9]{64}", expected_audit_sha256) is None):
        raise WorkbenchError("INVALID_ARGUMENT", "请提供独立可信的 64 位小写审核文件 SHA-256。")
    workspace = workspace.resolve()
    requested = _workspace_path(workspace, audit_path, ".json")
    validate_cam_audit_filename(requested)
    archived = _snapshot(workspace, requested, _MAX_AUDIT_BYTES)
    validate_cam_audit_filename(archived.resolved)
    digest = sha256(archived.data).hexdigest()
    if digest != expected_audit_sha256:
        raise WorkbenchError("AUDIT_REPORT_SHA_MISMATCH", "审核文件摘要与可信输入不符。")
    report = _parse_report_json(archived.data)
    if (type(report) is not dict or type(report.get("schema_version")) is not int
            or report["schema_version"] != 1 or report.get("mode") != "closed_profile"):
        raise WorkbenchError("INVALID_AUDIT_REPORT", "仅接受 v1 离线闭环轮廓审核文件。")
    summary = validate_report(report)
    levels = _read_archived_cuts(report)

    reference, snapshots = _load_rounded_reference_evidence(workspace, path)
    comparison = reference["geometry_comparison"]
    _require(comparison["within_tolerance"], "JDP 与 R12 轮廓超出清单公差，不核对刀路。")
    matches = {key: _compare_cuts(levels, _expected_cuts(comparison["segments"], source), source)
               for key, source in (("jdp", "jdp"), ("r12_dxf", "dxf"))}
    for snapshot in (*snapshots, archived):
        snapshot.check_current(workspace)
    return dict(scope="offline_rounded_reference_toolpath_only", geometry_matches=True,
                audit_sha256=digest, audit_sha256_matches=True, audit_plan_hash=summary["plan_hash"],
                manifest_sha256=reference["manifest_sha256"], sources=reference["sources"],
                source_declaration=reference["source_declaration"], source_identity="not_verified",
                machine_acceptance="not_assessed", row_count=summary["row_count"], cutting_segments=24,
                tool_diameter_mm=4, compensation="outside", direction="clockwise", safety_z_mm=_SAFETY_Z,
                work_origin_mm=list(_ORIGIN), depths_mm=list(_DEPTHS), xy_tolerance_mm=_XY_MM,
                sweep_tolerance_deg=_SWEEP_DEG, by_source=matches)
