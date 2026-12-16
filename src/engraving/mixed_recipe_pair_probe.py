"""S22 nominal point evidence for the two original lanes of one verified v15 plan."""

import json

from . import cam, engraving_recipe, engraving_recipe_pair_preset, mixed_recipe_pair_plan, planar_playback
from . import pocket_mixed_islands, relief_playback, toolpath_model
from .document import WorkbenchError
from .recipe_pair_probe import LANE_IDENTITY_FIELDS, MAX_REPORT_BYTES, requests, witness_actions
# Existing v15 desktop point editor reads this limit from the stored-plan probe.
from .recipe_pair_probe import MAX_POINTS_PER_LANE as MAX_POINTS_PER_LANE

SCOPE = "offline_project_mixed_recipe_pair_point_probe"


def _mismatch(message):
    return WorkbenchError("PREVIEW_MISMATCH", message)


def _binding(lane, op, report, record, context, roles):
    index, kind, recipe = lane["operation_index"], record["kind"], record["recipe"]
    if (type(op) is not toolpath_model.PathOperation or report.get("kind") != kind
            or any(report.get(key) != lane[key] for key in ("operation_index", "operation_id", "model_hash", "entity_ids", "frame"))
            or report.get("machine_ready") is not False
            or not engraving_recipe_pair_preset.valid_record_hash(report.get("recipe_hash"))):
        raise _mismatch(f"第 {index+1} 道样点的原对象、工件坐标或模型摘要不属于当前已核复算。")
    if kind == "on_line":
        engraving_recipe.require_trial_pair_model(context, recipe, report["recipe_hash"], kind, op, report)
    else:
        if (kind != pocket_mixed_islands.MODE or report.get("pocket_id") != record["pocket_id"]
                or report.get("island_ids") != record["island_ids"]
                or not engraving_recipe_pair_preset.valid_record_hash(report.get("region_hash"))):
            raise _mismatch("样点混合道不对应原外框和依原顺序的两种保留岛。")
        mixed_context = context | {key: report[key] for key in ("pocket_id", "island_ids", "region_hash")}
        engraving_recipe.require_mixed_island_snapshot(
            mixed_context, recipe, report["recipe_hash"], op, report, roles,
        )
    stock = report["stock"]
    return planar_playback.Source(context["document_id"], context["expected_revision"], report["model_hash"], op,
                                  stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                  report["parameters"]["safety_z_mm"])


def inspect(plan, frozen, lanes, document_id, revision, review_hash):
    (paths, batch), review = frozen
    row = mixed_recipe_pair_plan.entry(plan)
    identity = {
        "scope": mixed_recipe_pair_plan.REVIEW_SCOPE, "schema_version": 1, "document_id": document_id,
        "revision": revision, "plan_id": plan.id, "name": plan.name, "record_hash": plan.record_hash,
        "current_batch_hash": batch.get("batch_hash"),
    }
    if (not engraving_recipe_pair_preset.valid_record_hash(identity["current_batch_hash"])
            or any(review.get(k) != v for k, v in identity.items()) or review.get("status") != "recalculated"
            or review.get("review_hash") != review_hash or cam.canonical_digest(identity) != review_hash
            or review.get("operations") != batch.get("operations") or len(paths) != 2
            or type(review.get("operations")) is not list or len(review["operations"]) != 2):
        raise _mismatch("样点仅接受当前同一工程和原有序混合方案的完整真实复算。")

    context = {"document_id": document_id, "expected_revision": revision, "draft_hash": batch["draft_hash"]}
    roles = {item["entity_id"]: item["shape"] for item in row["islands"]}
    probes = []
    for lane, op, report, record in zip(lanes, paths, review["operations"], row["operations"], strict=True):
        try:
            source = _binding(lane, op, report, record, context, roles)
            prepared = planar_playback.prepare_recipe_cut_probe(source, lane["points_work_xy_mm"])
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"第 {lane['operation_index']+1} 道（{record['kind']}）：{error}") from error
        probes.append((lane, source, report, prepared))

    checks = sum(prepared.checks for _, _, _, prepared in probes)
    if checks > relief_playback.MAX_POINT_TESTS:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两道合计样点与切段检查量超限，未返回任何样点。")
    output_lanes = []
    for lane, source, report, prepared in probes:
        result = prepared.evaluate()
        entry = {key: lane[key] for key in LANE_IDENTITY_FIELDS}
        entry |= {
            "kind": report["kind"], "source": report["source"], "stock": source.stock(), "tool": report["tool"],
            "safety_z_mm": source.safety_z_mm, "point_count": len(prepared.points),
            "cut_actions": witness_actions(source.operation, result["frames"], lane["entity_ids"]), **result,
        }
        if report["kind"] == pocket_mixed_islands.MODE:
            entry |= {"pocket_id": report["pocket_id"], "islands": row["islands"],
                      "source_mixed_witness_hash": report["mixed_island_pair_witness_hash"]}
        output_lanes.append(entry)
    result = {
        "scope": SCOPE, "schema_version": 1, "units": "mm", "document_id": document_id, "revision": revision,
        "plan_id": plan.id, "name": plan.name, "record_hash": plan.record_hash,
        "source_review_hash": review_hash, "source_batch_hash": identity["current_batch_hash"],
        "point_action_checks": checks, "lanes": output_lanes, "evaluated_motion": "cut_only",
        "model": "conservative_nominal_flat_end_cut_points_separate_lanes",
        "coverage_verified": False, "physical_verified": False, "machine_ready": False,
        "active_cam_operation": False, "inter_operation_motions_generated": False, "supports_export": False,
        "writes_files": False,
    }
    result |= {"probe_hash": cam.canonical_digest(result)}
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "两道样点报告体积超限；请减少明确样点，不返回部分。")
    return result
