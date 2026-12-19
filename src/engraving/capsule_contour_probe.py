"""Read-only, explicitly sampled nominal S22 cut footprints for one confirmed S21 capsule."""

from hashlib import sha256
import json

from . import cam, capsule_contour_plan, capsule_contour_toolpath, planar_playback, toolpath_model
from .document import WorkbenchError

SCOPE = "offline_project_capsule_contour_point_probe"
MAX_POINTS = 16
MAX_REPORT_BYTES = 256 * 1024


def coordinates(raw):
    return planar_playback.probe_coordinates(raw, max_count=MAX_POINTS, exact=True)


def _mismatch(message):
    return WorkbenchError("PREVIEW_MISMATCH", message)


def _cut_sources(operation, bindings, edges):
    """Correlate every exact S14 cut to the original ordered source, never the path anchor."""
    labels = []
    if len(operation.steps) % 6:
        raise _mismatch("长圆逐层来源不完整，未返回任何样点。")
    for layer_offset in range(0, len(operation.steps), 6):
        for edge_index, edge in enumerate(edges):
            index = layer_offset + 1 + edge_index
            step = operation.steps[index]
            if step.motion != "cut" or step.path_ref != (layer_offset // 6, 0) or step.path_closed is not True:
                raise _mismatch("长圆原件与实际切段编号不符，未返回任何样点。")
            labels.append({"action_index": index, "edge_index": edge_index, **edge})
    if bindings != labels:
        raise _mismatch("长圆实际切段与四个原件的顺序、方向或编号不符，未返回任何样点。")
    return labels


def inspect(plan, frozen, points, document_id, revision, review_hash):
    (operation, report, cut_bindings), summary, _, _ = frozen
    recipe = capsule_contour_plan.entry(plan)["recipe"]
    expected_review = {
        "scope": capsule_contour_plan.REVIEW_SCOPE, "record_schema_version": capsule_contour_plan.VERSION,
        "document_id": document_id, "revision": revision, "plan_id": plan.id, "name": plan.name,
        "record_hash": plan.record_hash, "current_model_hash": report.get("model_hash"),
    }
    if (not capsule_contour_plan.valid_hash(expected_review["current_model_hash"])
            or any(summary.get(k) != v for k, v in expected_review.items())
            or summary.get("review_hash") != review_hash or cam.canonical_digest(expected_review) != review_hash
            or summary.get("source_preview_scope") != capsule_contour_toolpath.SCOPE):
        raise _mismatch("已核长圆样点需要同一工程、记录和当前完整复算摘要。")
    edges, spec, setup = (recipe[k] for k in ("edges", "spec", "setup"))
    ids = [edge["entity_id"] for edge in edges]
    expected_model = {
        "scope": capsule_contour_toolpath.SCOPE, "document_id": document_id, "revision": revision,
        "units": "mm", "verification": capsule_contour_toolpath.VERIFICATION,
        "entity_ids": ids, "source_edges": edges, "parameters": spec, "intent": recipe["intent"],
        "stock": setup["stock"], "tool": setup["tool"], "frame": setup["frame"],
        "operation_id": operation.operation_id, "step_count": len(operation.steps), "source": operation.source.as_dict(),
    }
    if (any(report.get(k) != v for k, v in expected_model.items()) or list(operation.source.entity_ids) != ids
            or operation.tool.as_dict() != setup["tool"] or operation.frame.as_dict() != setup["frame"]
            or dict(operation.source.parameter_sources) != setup["sources"]):
        raise _mismatch("样点来源不是当前四件长圆的原声明和实际 S14 路径。")

    stock = setup["stock"]
    source = planar_playback.Source(document_id, revision, report["model_hash"], operation, stock["stock_id"],
                                    tuple(stock["bounds_work_mm"]), stock["thickness_mm"], spec["safety_z_mm"])
    # S22 must inspect the entire path and locate invalid actions, even at
    # unprobed positions. No frames leave this module until all bindings pass.
    frames = planar_playback.probe_capsule_cuts(source, points)
    actual_hash = sha256(toolpath_model.Toolpath((operation,)).to_json().encode("utf-8")).hexdigest()
    if actual_hash != report["model_hash"]:
        raise _mismatch("当前实际 S14 动作与已核长圆模型摘要不符，未返回任何样点。")
    labels = _cut_sources(operation, cut_bindings, edges)
    output = {
        "scope": SCOPE, "schema_version": 1, "units": "mm", "document_id": document_id, "revision": revision,
        "plan_id": plan.id, "name": plan.name, "record_hash": plan.record_hash, "source_review_hash": review_hash,
        "source_model_hash": actual_hash, "operation_id": operation.operation_id, "source_edges": edges,
        "cut_sources": labels, "stock": source.stock(), "tool": expected_model["tool"], "frame": expected_model["frame"],
        "safety_z_mm": source.safety_z_mm, "point_count": len(points),
        "model": "conservative_nominal_flat_end_cut_point_samples", "evaluated_motion": "cut_only",
        "coverage_verified": False, "physical_verified": False, "machine_ready": False,
        "active_cam_operation": False, "supports_export": False, "writes_files": False, **frames,
    }
    result = output | {"probe_hash": cam.canonical_digest(output)}
    data = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_REPORT_BYTES:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "已核长圆样点报告超限，请减少明确样点。")
    return result
