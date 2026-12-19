"""Nominal cut-only workpiece samples of one confirmed original R12 trace."""

import json

from . import cam, convex_line_contour_plan, planar_playback, r12_trace_plan, recipe_pair_probe
from .document import WorkbenchError

SCOPE = "offline_project_r12_trace_point_probe"
MAX_POINTS = 16
_MAX_REPORT_BYTES = 256 * 1024


def _source(operation, report, record, identity):
    actual_hash = r12_trace_plan.check_recalculated_model(operation, report, record, identity, evidence_name="样点")
    spec, stock = record["recipe"]["spec"], record["recipe"]["setup"]["stock"]
    return planar_playback.Source(identity["document_id"], identity["revision"], actual_hash, operation,
                                  stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                  spec["safety_z_mm"])


def inspect(commands, plan_id, name, record_hash, review_hash, points_work_xy_mm, document_id, expected_revision):
    doc = commands._write_guard(document_id, expected_revision)
    drawing = doc.drawing
    if not convex_line_contour_plan.valid_hash(review_hash):
        raise WorkbenchError("INVALID_ARGUMENT", "须提供当前原序沿线声明完整复算的复核摘要。")
    points = planar_playback.probe_coordinates(points_work_xy_mm, max_count=MAX_POINTS, exact=True)
    operation, report, record, identity, digest = r12_trace_plan._recalculated_snapshot(
        commands, doc, drawing, plan_id, name, record_hash, expected_revision, review_hash)
    r12_trace_plan._current(commands, doc, drawing, expected_revision)
    source = _source(operation, report, record, identity)
    # Validate every move before producing frames. Only 'cut' contributes
    # nominal contact; entry, retract and virtual XY transfers are not witnesses.
    prepared = planar_playback.prepare_preview_cut_probe(source, points)
    members = record["r12_source"]["members"]
    r12_trace_plan.check_path_members(operation, members)
    frames = prepared.evaluate()
    originals = {row["entity_id"]: row for row in members}
    cuts = [row | {"ordinal": originals[row["entity_id"]]["ordinal"],
                   "original_type": originals[row["entity_id"]]["original_type"]}
            for row in recipe_pair_probe.witness_actions(operation, frames["frames"], originals)]
    body = {key: value for key, value in identity.items() if key not in ("scope", "s17_model_hash")} | {
        "scope": SCOPE, "schema_version": 1, "units": "mm", "source_review_hash": digest,
        "source_model_hash": source.model_hash, "source_preview_scope": report["scope"],
        "operation_id": operation.operation_id, "r12_source": record["r12_source"],
        "stock": source.stock(), "tool": operation.tool.as_dict(), "frame": operation.frame.as_dict(),
        "safety_z_mm": source.safety_z_mm, "point_count": len(points), "cut_actions": cuts,
        "model": "conservative_nominal_flat_end_cut_point_samples", "evaluated_motion": "cut_only",
        "coverage_verified": False, "physical_verified": False, "machine_ready": False,
        "active_cam_operation": False, "supports_export": False, "writes_files": False, **frames,
    }
    result = body | {"probe_hash": cam.canonical_digest(body)}
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")) > _MAX_REPORT_BYTES:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "原序沿线样点报告超限，请减少明确样点。")
    r12_trace_plan._current(commands, doc, drawing, expected_revision)
    return result
