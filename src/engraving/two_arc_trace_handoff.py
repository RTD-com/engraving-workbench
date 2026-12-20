"""Verify that a dual-arc handoff links actual source bytes, geometry, and XY/Z evidence."""

from pathlib import Path

from .document import WorkbenchError
from .jdp_dxf_two_arc_chain import SWEEP_TOLERANCE_DEG, XY_TOLERANCE_MM, _TwoArcSourceEvidence, _compare_two_arc_sources
from .jdp_dxf_extended_chain import _segment
from .jdp_dxf_open_chain import _Edge
from .two_arc_trace_audit import _check_two_arc_audit_current, _verify_two_arc_trace_audit_evidence
from .two_arc_trace_depth import _checked_two_arc_trace


_MISMATCH = "TWO_ARC_TRACE_HANDOFF_GEOMETRY_MISMATCH"


def _bind_drawing(geometry, sources: _TwoArcSourceEvidence) -> dict[str, float]:
    _, _, pieces = _checked_two_arc_trace(geometry)
    current = tuple(_Edge(s.start, s.end, s.arc) for s in pieces)
    reverse = sources.report["dxf_reversed"]
    jdp = tuple(e.reversed() for e in reversed(sources.jdp)) if reverse else sources.jdp
    maxima = {"r12_dxf": 0.0, "jdp": 0.0}
    for i, (chosen, dxf_edge, jdp_edge) in enumerate(zip(current, sources.dxf, jdp, strict=True), 1):
        # Do not spend the comparison limit twice. Both origin drawings
        # are compared to the current entity in their original coordinates.
        for key, label, source, ordinal in (
            ("r12_dxf", "R12", dxf_edge, i), ("jdp", "JDP", jdp_edge, len(current) + 1 - i if reverse else i),
        ):
            where = f"源图到工程第 {i} 段（{label} 原第 {ordinal} 段）"
            if (source.arc is None) != (chosen.arc is None):
                raise WorkbenchError(_MISMATCH, f"{where}：直弧类型或方向顺序不同。")
            pair = _segment(source, chosen, i, False, segment_count=len(current))
            if not pair["within_tolerance"]:
                raise WorkbenchError(_MISMATCH, f"{where}：原绝对坐标、方向、真弧或长度不吻合。")
            maxima[key] = max(maxima[key], pair["deviation_bound_mm"])
    return maxima


def verify_two_arc_trace_handoff(
    workspace: Path, *, geometry, entity_id: str,
    jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
    expected_jdp_sha256: str, expected_dxf_sha256: str, audit_path: str, expected_audit_sha256: str,
    expected_work_origin_mm, expected_final_depth_mm: float, expected_max_stepdown_mm: float,
) -> dict:
    workspace = workspace.resolve()
    sources = _compare_two_arc_sources(
        workspace, jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
        dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
        expected_dxf_sha256=expected_dxf_sha256,
    )
    pair = sources.report
    if not pair["geometry_matches"]:
        if pair["status"] == "direction_ambiguous":
            raise WorkbenchError(_MISMATCH, "双源对照：无法唯一确定整链方向，不推断对应段号。")
        raise WorkbenchError(
            _MISMATCH, f"双源对照：JDP 第 {pair['first_excess_jdp_segment']} 段与 "
            f"R12 第 {pair['first_excess_dxf_segment']} 段的几何或原接缝不吻合。",
        )
    bounds = _bind_drawing(geometry, sources)
    audit, audit_snapshot = _verify_two_arc_trace_audit_evidence(
        workspace, geometry=geometry, entity_id=entity_id, audit_path=audit_path,
        expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
        expected_final_depth_mm=expected_final_depth_mm, expected_max_stepdown_mm=expected_max_stepdown_mm,
    )
    sources.check_current(workspace)
    _check_two_arc_audit_current(workspace, audit_snapshot)
    return {
        "scope": "offline_two_arc_source_drawing_audit_handoff_only", "units": "mm",
        "entity_id": entity_id, "source_identity": "not_verified",
        "depth_setup_identity": audit["depth_setup_identity"], "machine_acceptance": "not_assessed",
        "sha256": {**pair["sha256"], "audit": audit["report_sha256"]}, "sha256_matches": True,
        "source_pair_matches": True, "drawing_matches_both_sources": True,
        "audit_matches_drawing": True, "depth_schedule_matches": True,
        "dxf_reversed_from_jdp": pair["dxf_reversed"], "direction": "dxf_and_current_drawing_order",
        "jdp_version": pair["jdp_version"], "jdp_layer": jdp_layer, "dxf_layer": dxf_layer,
        "dxf_source_unit_evidence": pair["dxf_source_unit_evidence"],
        "xy_tolerance_mm": XY_TOLERANCE_MM, "sweep_tolerance_deg": SWEEP_TOLERANCE_DEG,
        "jdp_joint_gaps_mm": pair["jdp_joint_gaps_mm"], "dxf_joint_gaps_mm": pair["dxf_joint_gaps_mm"],
        "direct_source_to_drawing_max_bound_mm": bounds, "work_origin_mm": audit["work_origin_mm"],
        "expected_depths_mm": audit["expected_depths_mm"], "depths_mm": audit["depths_mm"],
        "level_count": audit["level_count"], "cutting_segments": audit["cutting_segments"],
        "row_count": audit["row_count"], "source_length_mm": audit["source_length_mm"],
    }
