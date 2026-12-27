"""A-114 dependency evidence only; never generate or update a machining path."""

from .document import CamOperation, ReliefOperation, SavedMixedRecipePairPlan, WorkbenchError
from .relief_job import PLANAR

_STATE = ("stale", "dependency_status", "stale_reasons")
_PLAN_STATE = ("status", "source_issue_count", "source_issues")
_BLOCKED_SOURCES = {"MISSING_OPERATION_GEOMETRY", "OPERATION_SOURCE_IGNORED", "POCKET_ROLE_CONFLICT"}


def dependency_state(row):
    return {key: row[key] for key in _STATE}


def next_action(row):
    """Explicit next entry, not a guarantee that recalculating will succeed."""
    if not row["enabled"]:
        return "enable_first"
    if row["kind"] != PLANAR:
        return "inspect_typed_relief"
    if _BLOCKED_SOURCES.intersection(row["stale_reasons"]):
        return "repair_sources_first"
    if row["stale"] or row["dependency_status"] != "current":
        return "recalculate_preview"
    return "inspect_current"


def _transition(before, after, related):
    if not before["stale"] and before["dependency_status"] == "current" and after["stale"]:
        return "newly_stale"
    if before["stale"] and not after["stale"] and after["dependency_status"] == "current":
        return "restored_current"
    if before["stale"] and after["stale"]:
        return "already_stale"
    if "unknown" in (before["dependency_status"], after["dependency_status"]):
        return "unknown_dependency"
    return "related_no_new_stale" if related else "unchanged"


def planar_and_relief_reviews(original_doc, review_doc, original, final, changed_ids, check_cam, check_relief):
    """Project the same S21 metadata before/after drawing-only edits in saved order."""
    before_roles = dict(original_doc.drawing.contour_roles)
    after_roles = dict(review_doc.drawing.contour_roles)
    grids = {grid.id: grid for grid in original_doc.drawing.height_grids}
    sources = {}
    newly_stale, related, all_rows = [], [], []
    for op in original_doc.drawing.cam_operations:
        if isinstance(op, CamOperation):
            changed = list(dict.fromkeys(key for key in op.entity_ids if key in changed_ids))
            before, _ = check_cam(original_doc, op, index=original, roles=before_roles)
            # S29 verifies every non-target entity, role and non-design field.
            after = (check_cam(review_doc, op, index=final, roles=after_roles)[0] if changed else before)
        elif isinstance(op, ReliefOperation):
            changed = []
            # S29 cannot change a grid or saved relief recipe. Hash each
            # original grid at most once, as cam_list does; no relief calculation.
            before, _ = check_relief(original_doc, op, grids=grids, sources=sources)
            after = before
        else:
            raise WorkbenchError("INVALID_EDIT_SOURCE", "无法核实未知类型的已存工序。")
        old_state, new_state = dependency_state(before), dependency_state(after)
        transition = _transition(old_state, new_state, bool(changed))
        newly = transition == "newly_stale"
        if newly:
            newly_stale.append({name: after[name] for name in ("operation_id", "kind", "enabled", "stale_reasons")})
        base = {"operation_id": after["operation_id"], "kind": after["kind"], "enabled": after["enabled"],
                "affected_entity_ids": changed, "before": old_state, "after": new_state, "newly_stale": newly}
        if changed:
            related.append(base)  # Keep A110's exact related-only shape.
        all_rows.append({**base, "relationship": "related" if changed else "unrelated",
                         "transition": transition, "next_action": next_action(after)})
    return newly_stale, related, all_rows


def project_plan_states(commands):
    """Read all confirmed named slots with their own S21 validated record inspectors."""
    doc = commands.document
    drawing, guard = doc.drawing, commands.guard()
    mixed = isinstance(drawing.recipe_pair_plan, SavedMixedRecipePairPlan)
    inspections = (
        (drawing.recipe_pair_plan, "mixed_recipe_pair" if mixed else "recipe_pair",
         commands.inspect_project_mixed_recipe_pair_plan if mixed else commands.inspect_project_recipe_pair_plan),
        (drawing.capsule_contour_plan, "capsule_contour", commands.inspect_project_capsule_contour_plan),
        (drawing.convex_line_contour_plan, "convex_line_contour", commands.inspect_project_convex_line_contour_plan),
        (drawing.split_convex_recipe_pair_plan, "split_convex_recipe_pair", commands.inspect_project_split_convex_recipe_pair_plan),
        (drawing.rectangle_contour_plan, "rectangle_contour", commands.inspect_project_rectangle_contour_plan),
        (drawing.r12_trace_plan, "r12_trace", commands.inspect_project_r12_trace_plan),
    )
    states = {}
    for plan, kind, inspect in inspections:
        if plan is None:
            continue
        status = inspect(**guard)
        record = status["plan"]
        if (status["status"] not in {"stale", "ready_to_recalculate"} or record is None
                or (record["id"], record["name"], record["record_hash"]) != (plan.id, plan.name, plan.record_hash)):
            raise WorkbenchError("INVALID_EDIT_SOURCE", "无法核实已保存方案的身份或原件状态。")
        issues = status["source_issues"]
        result = {"kind": kind, "name": plan.name, "plan_id": plan.id, "record_hash": plan.record_hash,
                  "status": status["status"], "source_issue_count": status.get("source_issue_count", len(issues)),
                  "source_issues": issues}
        # Source identities come from the validated declaration, not merely its
        # potentially truncated issue list (some issues concern the whole source).
        if kind == "r12_trace":
            refs = (item["entity_id"] for item in record["r12_source"]["members"])
        elif kind == "recipe_pair":
            refs = record["preset"]["source_geometry"]
        else:
            refs = record["source_geometry"]
        states[kind] = result, tuple(refs)
    if commands.document is not doc or doc.drawing is not drawing or commands.guard() != guard:
        raise WorkbenchError("STALE_DOCUMENT", "核对具名方案期间工程已变化。")
    return states


def stale_plans(states):
    return {kind: row for kind, (row, _) in states.items() if row["status"] == "stale"}


def named_reviews(before, after, changed_ids):
    """Inactive declarations are never counted as live operations."""
    if before.keys() != after.keys():
        raise WorkbenchError("EDIT_SCOPE_CHANGED", "阶段编辑改变了已核方案槽。")
    rows = []
    for kind, (old, refs) in before.items():
        new, new_refs = after[kind]
        if ((old["plan_id"], old["name"], old["record_hash"], refs) !=
                (new["plan_id"], new["name"], new["record_hash"], new_refs)):
            raise WorkbenchError("EDIT_SCOPE_CHANGED", "阶段编辑改变了已核方案身份或绑定原件。")
        changed = list(dict.fromkeys(key for key in refs if key in changed_ids))
        old_state, new_state = ({key: row[key] for key in _PLAN_STATE} for row in (old, new))
        if not changed and old_state != new_state:
            raise WorkbenchError("INVALID_EDIT_SOURCE", "无关联的具名方案原件状态发生变化，不能准确归因。")
        if old["status"] == "ready_to_recalculate" and new["status"] == "stale":
            transition = "newly_stale"
        elif old["status"] == "stale" and new["status"] == "ready_to_recalculate":
            transition = "restored_current"
        elif old["status"] == "stale":
            transition = "already_stale"
        else:
            transition = "related_no_new_stale" if changed else "unchanged"
        rows.append({**{key: old[key] for key in ("kind", "name", "plan_id", "record_hash")},
                     "affected_entity_ids": changed, "relationship": "related" if changed else "unrelated",
                     "transition": transition, "before": old_state, "after": new_state,
                     "next_action": "inspect_named_sources" if new["status"] == "stale" else "inspect_named_plan"})
    return rows


def current_inventory(commands, document_id, expected_revision, expected_selection_epoch):
    """One current local-only view, not evidence of the last edit or its approval."""
    if type(expected_selection_epoch) is not int or expected_selection_epoch < 0:
        raise WorkbenchError("INVALID_ARGUMENT", "需要当前选区代数。")
    doc = commands._candidate_context(document_id, expected_revision, expected_selection_epoch)
    drawing, selection = doc.drawing, doc.selection
    operations = commands.cam_list(document_id)["operations"]
    plans = project_plan_states(commands)
    rows = [{**{key: row[key] for key in ("operation_id", "kind", "enabled")},
             **dependency_state(row), "next_action": next_action(row)} for row in operations]
    if (commands._candidate_context(document_id, expected_revision, expected_selection_epoch) is not doc
            or doc.drawing is not drawing or doc.selection != selection):
        raise WorkbenchError("STALE_DOCUMENT", "查看工序期间工程已变化，请重新读取。")
    return {"document_id": document_id, "revision": expected_revision,
            "selection_epoch": expected_selection_epoch, "scope": "current_operation_status",
            "operations": rows, "project_plans": [row for row, _ in plans.values()],
            "recalculation_performed": False, "machine_ready": False, "writes_files": False}


def review_report(operations, plans):
    return {"scope": "staged_dependency_impact", "operations": operations, "project_plans": plans,
            "recalculation_performed": False, "machine_ready": False, "writes_files": False}
