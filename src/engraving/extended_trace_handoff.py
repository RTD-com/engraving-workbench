"""Read-only handoff verification across exact source bytes, current XY, and archived XY/Z."""

from pathlib import Path

from .document import WorkbenchError
from .extended_mixed_trace_depth import _checked_extended_mixed_trace
from .extended_trace_audit import _check_audit_current, _verify_extended_trace_audit_evidence
from .extended_trace_depth_schedule import expected_depth_schedule, verify_depth_schedule
from .jdp_dxf_extended_chain import (
    SWEEP_TOLERANCE_DEG, XY_TOLERANCE_MM, _compare_extended_sources, _recognize, _segment,
)
from .jdp_dxf_open_chain import _Edge


_MISMATCH = "EXTENDED_TRACE_HANDOFF_GEOMETRY_MISMATCH"


def _bind_drawing(geometry, sources) -> dict:
    _, _, segments, _ = _checked_extended_mixed_trace(geometry)
    current = tuple(_Edge(s.start, s.end, s.arc) for s in segments)
    _recognize("当前工程", current)
    reverse = sources.report["dxf_reversed"]
    jdp = tuple(e.reversed() for e in reversed(sources.jdp)) if reverse else sources.jdp
    bounds = {"r12_dxf": 0.0, "jdp": 0.0}
    for i, (drawing, dxf, j) in enumerate(zip(current, sources.dxf, jdp, strict=True), 1):
        for key, label, source, ordinal in (
            ("r12_dxf", "R12", dxf, i), ("jdp", "JDP", j, 5-i if reverse else i),
        ):
            where = f"源图到工程第 {i} 段（{label} 原第 {ordinal} 段）"
            if (source.arc is None) != (drawing.arc is None):
                raise WorkbenchError(_MISMATCH, f"{where}：直弧类型或方向顺序不同。")
            pair = _segment(source, drawing, i, False)
            if not pair["within_tolerance"]:
                raise WorkbenchError(_MISMATCH, f"{where}：绝对坐标、方向、弧或长度不吻合。")
            bounds[key] = max(bounds[key], pair["deviation_bound_mm"])
    return bounds


def verify_extended_trace_handoff(
    workspace: Path, *, geometry, entity_id: str,
    jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
    expected_jdp_sha256: str, expected_dxf_sha256: str, audit_path: str,
    expected_audit_sha256: str, expected_work_origin_mm,
    expected_final_depth_mm: float, expected_max_stepdown_mm: float,
) -> dict:
    expected = expected_depth_schedule(expected_final_depth_mm, expected_max_stepdown_mm)
    workspace = workspace.resolve()
    sources = _compare_extended_sources(
        workspace, jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
        dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
        expected_dxf_sha256=expected_dxf_sha256,
    )
    pair = sources.report
    if not pair["geometry_matches"]:
        raise WorkbenchError(
            _MISMATCH, f"双源对照：JDP 第 {pair['first_excess_jdp_segment']} 段与 "
            f"R12 第 {pair['first_excess_dxf_segment']} 段的几何或原接缝不吻合。",
        )
    bounds = _bind_drawing(geometry, sources)
    audit, snapshot = _verify_extended_trace_audit_evidence(
        workspace, geometry=geometry, entity_id=entity_id, audit_path=audit_path,
        expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
    )
    verified = verify_depth_schedule(audit, expected)
    sources.check_current(workspace)
    _check_audit_current(workspace, snapshot)
    return {
        "scope": "offline_four_segment_source_drawing_audit_handoff_only", "units": "mm",
        "entity_id": entity_id, "source_identity": "not_verified",
        "depth_setup_identity": verified["depth_setup_identity"], "machine_acceptance": "not_assessed",
        "sha256": {**pair["sha256"], "audit": verified["report_sha256"]}, "sha256_matches": True,
        "source_pair_matches": True, "drawing_matches_both_sources": True,
        "audit_matches_drawing": True, "depth_schedule_matches": True,
        "dxf_reversed_from_jdp": pair["dxf_reversed"], "direction": "dxf_and_current_drawing_order",
        "jdp_layer": jdp_layer, "dxf_layer": dxf_layer,
        "dxf_source_unit_evidence": pair["dxf_source_unit_evidence"],
        "xy_tolerance_mm": XY_TOLERANCE_MM, "sweep_tolerance_deg": SWEEP_TOLERANCE_DEG,
        "direct_source_to_drawing_max_bound_mm": bounds, "work_origin_mm": verified["work_origin_mm"],
        "expected_depths_mm": verified["expected_depths_mm"], "depths_mm": verified["depths_mm"],
        "level_count": verified["level_count"], "cutting_segments": verified["cutting_segments"],
        "row_count": verified["row_count"], "source_length_mm": verified["source_length_mm"],
    }
