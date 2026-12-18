"""Nominal cut-only workpiece samples of one confirmed original R12 trace."""

from hashlib import sha256
import json

from . import cam, convex_line_contour_plan, planar_playback, r12_trace_plan, recipe_pair_probe, toolpath_model
from .document import WorkbenchError

SCOPE = "offline_project_r12_trace_point_probe"
MAX_POINTS = 16
_MAX_REPORT_BYTES = 256 * 1024


def _mismatch(message):
    return WorkbenchError("PREVIEW_MISMATCH", message)


def _source(operation, report, record, identity):
    spec, setup, intent = (record["recipe"][key] for key in ("spec", "setup", "intent"))
    ids = [row["entity_id"] for row in record["r12_source"]["members"]]
    expected = {
        "scope": "offline_r12_trace_toolpath", "model_scope": toolpath_model.SCOPE,
        "schema_version": toolpath_model.VERSION, "document_id": identity["document_id"],
        "revision": identity["revision"], "units": "mm", "intent": intent, "parameters": spec,
        "stock": setup["stock"], "tool": setup["tool"], "frame": setup["frame"],
        "entity_ids": ids, "source": operation.source.as_dict(), "operation_id": operation.operation_id,
        "step_count": len(operation.steps), "r12_source": record["r12_source"], "model_hash": identity["s17_model_hash"],
    }
    if (any(report.get(key) != value for key, value in expected.items())
            or list(operation.source.entity_ids) != ids
            or operation.tool.as_dict() != setup["tool"] or operation.frame.as_dict() != setup["frame"]
            or dict(operation.source.parameter_sources) != setup["sources"]):
        raise _mismatch("样点来源不是当前完整的原序沿线声明、模型和工件配置。")
    try:
        actual_hash = sha256(toolpath_model.Toolpath((operation,)).to_json().encode("utf-8")).hexdigest()
    except (TypeError, ValueError, OverflowError) as error:
        raise _mismatch("无法核对当前完整 S14 动作摘要。") from error
    if actual_hash != expected["model_hash"]:
        raise _mismatch("实际 S14 动作与本次复算摘要不符，未返回样点。")
    stock = setup["stock"]
    return planar_playback.Source(identity["document_id"], identity["revision"], actual_hash, operation,
                                  stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                  spec["safety_z_mm"])


def _check_path_members(operation, ordinals):
    """After full S22 validation, bind every layer/path to its original R12 member."""
    required = set(range(len(ordinals)))
    layers = {}
    for step in operation.steps:
        layer, path = step.path_ref
        if path not in required or step.entity_id != ordinals[path]["entity_id"] or step.path_closed is not False:
            raise _mismatch("开放路径动作不属于声明中的有序原件。")
        if step.motion == "cut":
            layers.setdefault(layer, set()).add(path)
    if not layers or any(cuts != required for cuts in layers.values()):
        raise _mismatch("原序沿线试算没有完整复算每层的所有原件。")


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
    _check_path_members(operation, members)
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
