"""S22 cut-only nominal points in two independently declared temporary work frames."""

import json

from . import cam, engraving_recipe, planar_playback, pocket_split_convex, relief_playback, split_convex_recipe_pair_plan
from . import toolpath_model
from .document import WorkbenchError
from .recipe_pair_probe import LANE_IDENTITY_FIELDS, MAX_REPORT_BYTES, witness_actions

SCOPE = "offline_split_convex_recipe_pair_point_probe"
SAVED_SCOPE = "offline_project_split_convex_recipe_pair_point_probe"


def _mismatch(message):
    return WorkbenchError("PREVIEW_MISMATCH", message)


def _edge_reference(edge_index, edges):
    return {"edge_index": edge_index, **edges[edge_index]}


def scan_witness(report, path_ref):
    """Describe the original limiting edges from the checked scan-row table."""
    layer, scan = path_ref
    edges, row = report["source_edges"], report["scan_rows"][scan]
    return {
        "layer_index": layer, "scan_row": scan,
        "start_edges": [_edge_reference(i, edges) for i in row["start_edge_indices"]],
        "end_edges": [_edge_reference(i, edges) for i in row["end_edge_indices"]],
    }


def _scan_cut_actions(source, frames, report):
    actions = witness_actions(source.operation, frames, report["entity_ids"])
    if report["kind"] == engraving_recipe.SPLIT_CONVEX_PAIR_KIND:
        for action in actions:
            action["scan_witness"] = scan_witness(report, action["path_ref"])
    return actions


def _bind(lane, op, report, request, context):
    kind = request["kind"]
    if (type(op) is not toolpath_model.PathOperation or report.get("kind") != kind
            or any(report.get(key) != lane[key] for key in LANE_IDENTITY_FIELDS)
            or report.get("recipe_hash") != request["recipe_hash"] or report.get("machine_ready") is not False):
        raise _mismatch("样点的原对象、工件系或刀路摘要不属于当前道。")
    if kind == "on_line":
        engraving_recipe.require_trial_pair_model(context, request["recipe"], request["recipe_hash"], kind, op, report)
    else:
        edges, recipe = request["edges"], request["recipe"]
        parameters = report.get("parameters")
        if (report.get("scope") != pocket_split_convex.SCOPE
                or any(report.get(key) != recipe.get(key) for key in ("stock", "tool", "frame"))
                or report.get("source") != op.source.as_dict()
                or type(parameters) is not dict or parameters.get("safety_z_mm") != recipe["safety_z_mm"]
                or report["frame"] != op.frame.as_dict() or report["tool"] != op.tool.as_dict()
                or report.get("region_hash") != request["region_hash"]
                or report.get("source_edges") != edges
                or report["entity_ids"] != [edge["entity_id"] for edge in edges]
                or report.get("boundary_path_anchor_id") != edges[0]["entity_id"]
                or report.get("split_convex_pair_witness_hash") != engraving_recipe.split_convex_witness_hash(report)):
            raise _mismatch("样点清料道不属于当前逐条声明的原 LINE 或扫描见证。")
        engraving_recipe.verify_split_convex_witness(op, report)
    stock = report["stock"]
    return planar_playback.Source(context["document_id"], context["expected_revision"], report["model_hash"], op,
                                  stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                  report["parameters"]["safety_z_mm"])


def inspect(frozen, lanes, operations, *, document_id, revision, draft_hash, batch_hash):
    paths, batch = frozen
    if (batch.get("scope") != "offline_engraving_recipe_pair" or batch.get("document_id") != document_id
            or batch.get("revision") != revision or batch.get("draft_hash") != draft_hash
            or batch.get("batch_hash") != batch_hash or len(paths) != 2 or len(batch["operations"]) != 2):
        raise _mismatch("样点仅接受当前未存两道的完整实算与原整组摘要。")
    context = {"document_id": document_id, "expected_revision": revision, "draft_hash": draft_hash}
    probes = []
    for lane, op, report, request in zip(lanes, paths, batch["operations"], operations, strict=True):
        try:
            source = _bind(lane, op, report, request, context)
            prepared = planar_playback.prepare_recipe_cut_probe(source, lane["points_work_xy_mm"])
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"第 {lane['operation_index']+1} 道（{request['kind']}）：{error}") from error
        probes.append((lane, source, report, prepared))
    checks = sum(prepared.checks for _, _, _, prepared in probes)
    if checks > relief_playback.MAX_POINT_TESTS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两道合计样点与切段检查量超限，未返回任何样点。")
    outputs = []
    for lane, source, report, prepared in probes:
        output = prepared.evaluate()
        entry = {key: lane[key] for key in LANE_IDENTITY_FIELDS}
        entry |= {"kind": report["kind"], "source": report["source"], "stock": source.stock(), "tool": report["tool"],
                  "recipe_hash": report["recipe_hash"], "s14_model_hash": report["s14_model_hash"],
                  "safety_z_mm": source.safety_z_mm, "point_count": len(prepared.points),
                  "cut_actions": _scan_cut_actions(source, output["frames"], report), **output}
        if report["kind"] == engraving_recipe.SPLIT_CONVEX_PAIR_KIND:
            entry |= {key: report[key] for key in ("region_hash", "source_edges", "outer_geometry_hash",
                                                   "split_convex_pair_witness_hash")}
        outputs.append(entry)
    result = {"scope": SCOPE, "schema_version": 1, "units": "mm", "document_id": document_id, "revision": revision,
              "draft_hash": draft_hash, "source_batch_hash": batch_hash, "point_action_checks": checks,
              "lanes": outputs, "evaluated_motion": "cut_only", "model": "conservative_nominal_flat_end_cut_points_separate_lanes",
              **dict.fromkeys(("coverage_verified", "physical_verified", "machine_ready", "active_cam_operation",
                               "inter_operation_motions_generated", "supports_save", "supports_export", "writes_files"), False)}
    return _seal(result)


def bind_saved_report(trial, review):
    """Keep the same samples, but bind them to the original verified v19 replay."""
    if (review.get("scope") != split_convex_recipe_pair_plan.REVIEW_SCOPE or review.get("status") != "recalculated"
            or trial.get("scope") != SCOPE or trial.get("source_batch_hash") != review["current_batch_hash"]
            or trial.get("evaluated_motion") != "cut_only"
            or any(trial.get(k) != review.get(k) for k in ("document_id", "revision"))
            or any(trial.get(k) is not False for k in ("coverage_verified", "physical_verified", "machine_ready",
                                                      "active_cam_operation", "inter_operation_motions_generated",
                                                      "supports_save", "supports_export", "writes_files"))
            or len(trial["lanes"]) != 2 or len(review["operations"]) != 2
            or any(lane.get(k) != operation.get(k) for lane, operation in zip(trial["lanes"], review["operations"], strict=True)
                   for k in ("kind", *LANE_IDENTITY_FIELDS))):
        raise _mismatch("逐道样点不属于当前 v19 已存方案的两道完整复算。")
    result = {key: value for key, value in trial.items() if key != "probe_hash"}
    if trial.get("probe_hash") != cam.canonical_digest(result):
        raise _mismatch("逐道样点在绑定已存方案前已改变。")
    result |= {"scope": SAVED_SCOPE, "source_review_scope": review["scope"], "source_review_hash": review["review_hash"],
               "plan_id": review["plan_id"], "name": review["name"], "record_hash": review["record_hash"],
               "source_replay_evidence_hash": review["replay_evidence_hash"], "can_write_eng": False}
    return _seal(result)


def _seal(result):
    result["probe_hash"] = cam.canonical_digest(result)
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两道样点报告体积超限；请减少明确样点，不返回部分。")
    return result
