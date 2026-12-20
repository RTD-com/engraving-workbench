"""Bind an existing offline on-line audit to the two exact source drawings."""

from hashlib import sha256
from math import atan2, degrees, isfinite, ulp
from pathlib import Path
from re import fullmatch

from .cam_audit_verify import _parse_report_json, validate_report
from .document import WorkbenchError
from .geometry import ArcSpan, Point
from .jdp_dxf_compare import _validate_args
from .jdp_dxf_open_chain import _Edge, _correspondence, _read_dxf, _read_jdp, _recognize
from .jdp_rounded_evidence import MAX_SOURCE_BYTES, _snapshot, _workspace_path
from .storage import validate_cam_audit_filename


_XY_MM = 1e-5
_SWEEP_DEG = 2e-5
_MAX_AUDIT_BYTES = 256 * 1024
_MISMATCH = "OPEN_CHAIN_SOURCE_MISMATCH"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise WorkbenchError(_MISMATCH, message)


def _precise(xy: Point) -> Point:
    # Reject large coordinates that cannot preserve the fixed comparison
    # budget through translation, including apparently cancelling origins.
    _require(all(isfinite(x) and 16 * ulp(x) <= _XY_MM for x in xy),
             "坐标或原点的数值精度不足以做固定公差对照。")
    return xy


def _translated(edges: tuple[_Edge, ...], origin: Point) -> tuple[_Edge, ...]:
    def shift(point: Point) -> Point:
        x, y = _precise(point)
        return _precise((x - origin[0], y - origin[1]))

    rows = []
    for e in edges:
        a = e.arc
        arc = None if a is None else ArcSpan(shift(a.center), a.radius, a.start % 360, a.sweep)
        rows.append(_Edge(shift(e.start), shift(e.end), arc))
    return tuple(rows)


def _archived_edges(group: dict, index: int) -> tuple[_Edge, ...]:
    where = f"levels[{index}]"
    paths = group["paths"]
    _require(len(paths) == 1, f"{where}：必须只有一条开放描线路径。")
    path, = paths
    _require(path["closed"] is False and path["side"] == "none" and path["role"] == "centerline",
             f"{where}：必须是开放、无补偿的中心线。")
    cuts = [r for r in path["rows"] if r["motion"] == "cut"]
    _require([r["geometry"] for r in cuts] == ["line", "arc", "line"],
             f"{where}：切削必须恰好为直线、真圆弧、直线。")
    edges = []
    for r in cuts:
        start = _precise(tuple(r["start_mm"][:2]))
        end = _precise(tuple(r["end_mm"][:2]))
        arc = None
        if r["geometry"] == "arc":
            center = _precise(tuple(r["center_mm"][:2]))
            start_deg = degrees(atan2(start[1] - center[1], start[0] - center[0])) % 360
            arc = ArcSpan(center, r["radius_mm"], start_deg, r["sweep_deg"])
        edges.append(_Edge(start, end, arc))
    return tuple(edges)


def _measure(a: tuple[_Edge, ...], b: tuple[_Edge, ...], *, location: str,
             allow_reverse: bool = False) -> tuple[bool, float, float]:
    candidates = []
    for reverse in ((False, True) if allow_reverse else (False,)):
        try:
            rows = _correspondence(a, b, reverse=reverse)
        except OverflowError:
            continue
        arc = rows[1]
        first_sweep, other_sweep = (arc[key]["sweep_deg"] for key in ("jdp", "dxf"))
        sweep = abs(first_sweep - other_sweep)
        first = next((row["segment"] for row in rows if row["deviation_bound_mm"] > _XY_MM
                      or (row["kind"] == "arc" and (sweep > _SWEEP_DEG
                          or (first_sweep > 0) != (other_sweep > 0)))), None)
        bound = max(row["deviation_bound_mm"] for row in rows)
        candidates.append((first is not None, bound, reverse, sweep, first))
    _require(bool(candidates), f"{location}：偏差超出可表示范围。")
    missing, bound, reverse, sweep, first = min(candidates)
    _require(not missing, f"{location} 第 {first} 段：位置、圆弧参数或方向不匹配。")
    return reverse, bound, sweep


def verify_open_chain_source_audit(
    workspace: Path, *, jdp_path: str, dxf_path: str, audit_path: str, jdp_layer: str, dxf_layer: str,
    expected_jdp_sha256: str, expected_dxf_sha256: str, expected_audit_sha256: str,
) -> dict:
    _validate_args(jdp_layer, dxf_layer, _XY_MM, "mm")
    workspace = workspace.resolve()
    inputs = (
        ("jdp", jdp_path, ".jdp", MAX_SOURCE_BYTES, expected_jdp_sha256),
        ("r12_dxf", dxf_path, ".dxf", MAX_SOURCE_BYTES, expected_dxf_sha256),
        ("audit", audit_path, ".json", _MAX_AUDIT_BYTES, expected_audit_sha256),
    )
    paths = []
    for name, path, suffix, limit, wanted in inputs:
        if type(wanted) is not str or fullmatch(r"[0-9a-f]{64}", wanted) is None:
            raise WorkbenchError("INVALID_ARGUMENT", f"{name} 须提供独立可信的 64 位小写 SHA-256。")
        paths.append(_workspace_path(workspace, path, suffix))
    validate_cam_audit_filename(paths[2])
    files, digests = [], {}
    for (name, _, _, limit, wanted), path in zip(inputs, paths, strict=True):
        saved = _snapshot(workspace, path, limit)
        digest = sha256(saved.data).hexdigest()
        if digest != wanted:
            code = "AUDIT_REPORT_SHA_MISMATCH" if name == "audit" else "REFERENCE_SHA_MISMATCH"
            raise WorkbenchError(code, f"{name} 文件摘要与可信输入不符。")
        files.append(saved)
        digests[name] = digest
    jdp_file, dxf_file, archived = files
    validate_cam_audit_filename(archived.resolved)
    report = _parse_report_json(archived.data)
    if (type(report) is not dict or type(report.get("schema_version")) is not int
            or report["schema_version"] != 1 or report.get("mode") != "on_line"):
        raise WorkbenchError("INVALID_AUDIT_REPORT", "仅接受 v1 离线 on_line 审核报告。")
    summary = validate_report(report)

    jdp = _read_jdp(jdp_file.resolved, jdp_layer, snapshot=jdp_file.data)
    dxf, units_evidence = _read_dxf(dxf_file.resolved, dxf_layer, "mm", snapshot=dxf_file.data)
    _recognize("JDP", jdp)
    _recognize("R12", dxf)
    origin = _precise(tuple(report["work_origin_mm"]))
    jdp, dxf = _translated(jdp, origin), _translated(dxf, origin)
    reverse, bound, sweep = _measure(jdp, dxf, location="JDP 与 R12 来源对照", allow_reverse=True)
    if reverse:
        dxf = tuple(e.reversed() for e in reversed(dxf))
    agreement = {"jdp_to_r12_dxf": dict(max_bound_mm=bound, max_sweep_delta_deg=sweep)}
    for label in ("jdp", "r12_dxf"):
        agreement[label] = dict(max_bound_mm=0.0, max_sweep_delta_deg=0.0)
    for i, group in enumerate(report["levels"]):
        cuts = _archived_edges(group, i)
        for label, edges in (("jdp", jdp), ("r12_dxf", dxf)):
            _, bound, sweep = _measure(edges, cuts, location=f"{label} levels[{i}]")
            limits = agreement[label]
            limits["max_bound_mm"] = max(limits["max_bound_mm"], bound)
            limits["max_sweep_delta_deg"] = max(limits["max_sweep_delta_deg"], sweep)
    for saved in files:
        saved.check_current(workspace)
    return dict(scope="offline_open_chain_source_audit_only", geometry_matches=True, units="mm", sha256=digests,
                sha256_matches=True, source_identity="not_verified", machine_acceptance="not_assessed",
                audit_plan_hash=summary["plan_hash"], audit_row_count=summary["row_count"],
                depths_mm=[level["z_mm"] for level in report["levels"]],
                cutting_segments=3 * summary["level_count"], work_origin_mm=list(origin),
                dxf_reversed=reverse, dxf_source_unit_evidence=units_evidence, direction="jdp_record_order",
                xy_tolerance_mm=_XY_MM, sweep_tolerance_deg=_SWEEP_DEG, geometry_by_source=agreement,
                jdp_layer=jdp_layer, dxf_layer=dxf_layer)
