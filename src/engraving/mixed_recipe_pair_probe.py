"""S22 nominal point evidence for the two original lanes of one verified v15 plan."""

import json

from . import cam, engraving_intent, engraving_recipe, engraving_recipe_pair_preset, mixed_recipe_pair_plan, planar_playback
from . import pocket_mixed_islands, relief_playback, toolpath_model
from .document import WorkbenchError

SCOPE = "offline_project_mixed_recipe_pair_point_probe"
MAX_POINTS_PER_LANE = 16
MAX_REPORT_BYTES = 256 * 1024
_LANE_FIELDS = {"operation_index", "operation_id", "model_hash", "entity_ids", "frame", "points_work_xy_mm"}
_FRAME_FIELDS = {"frame_id", "origin_drawing_xy_mm", "xy_axes", "z_zero"}
_INDEX_FIELDS = ("first_contact_action_index", "last_lowering_action_index")


def _invalid(message):
    return WorkbenchError("INVALID_ARGUMENT", message)


def _mismatch(message):
    return WorkbenchError("PREVIEW_MISMATCH", message)


def _id(value):
    return type(value) is str and 1 <= len(value) <= 128


def requests(lanes):
    """Detach two strictly ordered, explicit point lists from the caller."""
    if type(lanes) is not list or len(lanes) != 2:
        raise _invalid("须明确按已核原顺序提供两道各自的工件样点。")
    result = []
    for index, row in enumerate(lanes):
        if (type(row) is not dict or row.keys() != _LANE_FIELDS or type(row["operation_index"]) is not int
                or row["operation_index"] != index or not _id(row["operation_id"])
                or not engraving_recipe_pair_preset.valid_record_hash(row["model_hash"])):
            raise _invalid("两道样点须按零起原顺序、原实际工序 ID 和完整模型摘要分别给定。")
        ids, frame = row["entity_ids"], row["frame"]
        if (type(ids) is not list or not 1 <= len(ids) <= engraving_intent.MAX_ASSIGNMENTS or not all(map(_id, ids))
                or len(set(ids)) != len(ids)):
            raise _invalid(f"第 {index+1} 道须明确给出按原顺序的不同原对象 ID。")
        if (type(frame) is not dict or frame.keys() != _FRAME_FIELDS or not _id(frame["frame_id"])
                or frame["xy_axes"] != "drawing_xy_aligned" or frame["z_zero"] != "stock_top"):
            raise _invalid(f"第 {index+1} 道须明确提供原工件系、图纸毫米原点、同向 XY 与料顶 Z=0。")
        try:
            origin, = planar_playback.probe_coordinates([frame["origin_drawing_xy_mm"]], max_count=1, exact=True)
            points = planar_playback.probe_coordinates(row["points_work_xy_mm"], max_count=MAX_POINTS_PER_LANE, exact=True)
        except WorkbenchError as error:
            raise _invalid(f"第 {index+1} 道的工件系或样点无效：{error}") from error
        result.append(row | {"entity_ids": list(ids), "frame": frame | {"origin_drawing_xy_mm": list(origin)},
                             "points_work_xy_mm": points})
    return tuple(result)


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


def _witness_actions(operation, frames, entities):
    indices = {sample[key] for frame in frames for sample in frame["samples"]
               for key in _INDEX_FIELDS if sample[key] is not None}
    cut_actions = []
    original = set(entities)
    for index in sorted(indices):
        if not 0 <= index < len(operation.steps):
            raise _mismatch("样点见证动作超出本道真实范围。")
        step = operation.steps[index]
        if not isinstance(step, toolpath_model.Motion) or step.motion != "cut" or step.entity_id not in original:
            raise _mismatch("样点证据不能引用虚拟动作或其它道的原对象。")
        cut_actions.append({"index": index, **step.as_dict()})
    return cut_actions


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
        entry = {key: lane[key] for key in ("operation_index", "operation_id", "model_hash", "entity_ids", "frame")}
        entry |= {
            "kind": report["kind"], "source": report["source"], "stock": source.stock(), "tool": report["tool"],
            "safety_z_mm": source.safety_z_mm, "point_count": len(prepared.points),
            "cut_actions": _witness_actions(source.operation, result["frames"], lane["entity_ids"]), **result,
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
