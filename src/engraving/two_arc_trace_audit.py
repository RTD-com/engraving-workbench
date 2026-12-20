"""Audit the layers of an archived offline arc–line–arc centerline."""

from pathlib import Path

from .extended_trace_audit import _check_audit_current, _verify_trace_audit_evidence
from .extended_trace_depth_schedule import expected_depth_schedule, verify_depth_schedule
from .jdp_rounded_evidence import _Snapshot
from .two_arc_trace_depth import _checked_two_arc_trace


_SCOPE = "offline_two_arc_source_and_depth_schedule_audit_only"


def _verify_two_arc_trace_audit_evidence(
    workspace: Path, *, geometry, entity_id: str, audit_path: str, expected_audit_sha256: str,
    expected_work_origin_mm, expected_final_depth_mm: float, expected_max_stepdown_mm: float,
) -> tuple[dict, _Snapshot]:
    depth_schedule = expected_depth_schedule(
        expected_final_depth_mm, expected_max_stepdown_mm, invalid_code="INVALID_TWO_ARC_AUDIT_DEPTH_SCHEDULE",
    )
    verified, snapshot = _verify_trace_audit_evidence(
        workspace,
        checked_source=lambda: _checked_two_arc_trace(geometry, work_origin_mm=expected_work_origin_mm)[2],
        entity_id=entity_id,
        audit_path=audit_path, expected_audit_sha256=expected_audit_sha256,
        expected_work_origin_mm=expected_work_origin_mm, scope=_SCOPE, trace_name="双真弧线稿",
        cut_count_label="三个", mismatch_code="TWO_ARC_TRACE_AUDIT_SOURCE_MISMATCH",
    )
    result = verify_depth_schedule(
        verified, depth_schedule, scope=_SCOPE, mismatch_code="TWO_ARC_TRACE_AUDIT_DEPTH_SCHEDULE_MISMATCH",
    )
    return result, snapshot


def _check_two_arc_audit_current(workspace: Path, snapshot: _Snapshot) -> None:
    _check_audit_current(workspace, snapshot, error_code="TWO_ARC_TRACE_AUDIT_FILE_CHANGED")


def verify_two_arc_trace_audit(
    workspace: Path, *, geometry, entity_id: str, audit_path: str, expected_audit_sha256: str,
    expected_work_origin_mm, expected_final_depth_mm: float, expected_max_stepdown_mm: float,
) -> dict:
    result, snapshot = _verify_two_arc_trace_audit_evidence(
        workspace, geometry=geometry, entity_id=entity_id, audit_path=audit_path,
        expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
        expected_final_depth_mm=expected_final_depth_mm, expected_max_stepdown_mm=expected_max_stepdown_mm,
    )
    _check_two_arc_audit_current(workspace.resolve(), snapshot)
    return result
