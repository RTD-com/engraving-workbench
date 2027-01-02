"""A415: inspect declarations, independently compare alternatives and trace design impact.
This command is deliberately read-only and does not reserve an edit/confirmation ticket.
"""
from copy import deepcopy
from math import isfinite

from . import process_catalog
from .document import WorkbenchError
from .process_tree import JOB_REVIEW

PLANAR_FIELDS = {"depth_mm", "max_stepdown_mm", "safety_z_mm", "stepover_mm"}
FINISH_FIELDS = {"ball_tool_ref", "stepover_mm", "max_span_mm", "safety_z_mm", "zone", "grade_threshold"}
FRAME_FIELDS = {"nx", "ny", "reference_z_mm", "cursor", "holders"}
UNVERIFIED = ("physical_setup", "tool_stickout_and_flute", "coverage_and_actual_removal",
              "external_simulation", "device_compatibility", "finished_part")


def require(test, explanation):
    if not test:
        raise WorkbenchError("PROCESS_REVIEW_INPUT", explanation)


def evidence(drawing, kind, ref):
    """A name, a matching diameter or a newer catalog version is never a binding."""
    rec = next((r for r in drawing.process_catalog if r.kind == kind and r.identity == ref), None)
    if rec is None:
        return {"reference": ref, "status": "unknown" if ref is None else "not_in_versioned_catalog"}
    archived = any(r.kind == kind and r.key == rec.key and r.archived for r in drawing.process_catalog)
    return {"reference": ref, "status": "archived" if archived else "declared_not_measured",
            "source": "A402", "entry": process_catalog.snapshot(rec)}


def edits(catalog, op_id):
    templates = {t["name"]: t for t in catalog["templates"]}
    summaries = []
    for row in catalog["edits"]:
        if row["operation"] != op_id:
            continue
        chain, ref = [], row["template"]
        while ref is not None:
            t = templates[ref]
            chain.append({"name": ref, "declared_fields": deepcopy(t["fields"])})
            ref = t["parent"]
        summaries.append({"rest_tool": row["rest_tool"], "base": row["base"], "edit_hash": row["edit_hash"],
                          "parent_first": chain[::-1], "overrides": deepcopy(row["fields"]),
                          "manual_order_count": len(row["order"]), "applied_to_comparison": False})
    return summaries


def planar(c, ids, spec, guard):
    p = c.cam_preview(ids, spec, **guard)
    levels = p["levels"]
    return {"digest": p["plan_hash"], "basis": "native_planar_recompute",
            "metrics": {"layers": len(levels), "paths_across_layers": sum(len(l["paths"]) for l in levels),
                        "bottom_z_mm": min(l["z_mm"] for l in levels)},
            "method": spec["mode"], "geometry_recomputed": True}


def ball(c, op_id, params, guard):
    p = c.read_relief_finish_zones(op_id, **params, **guard, offset=0, limit=1)
    return {"digest": p["model_hash"], "basis": "same_grid_independent_ball_finish",
            "method": p["zone"], "metrics": {"moves": p["move_count"], **p["counts"]},
            "geometry_recomputed": True, "rough_stock_assumed_removed": False}


def review(c, operation_id, request, document_id, expected_revision):
    guard = dict(document_id=document_id, expected_revision=expected_revision)
    doc = c._write_guard(**guard)
    drawing = doc.drawing
    require(type(operation_id) is str and 0 < len(operation_id) <= 128, "需要完整工序 ID。")
    require(type(request) is dict and request.keys() <= {"overrides", "changed_source_ids", "ball_finish", "material_frame"},
            "只接受声明参数、设计影响与当前工序的比较选项。")
    tree = c.read_process_tree(**guard)["operations"]
    row = next((r for r in tree if r["operation_id"] == operation_id), None)
    require(row is not None, "工艺树中没有该工序，不用相似名称替代。")
    ids = row["source_ids"]
    changed = request.get("changed_source_ids", [])
    require(type(changed) is list and len(changed) <= 128 and
            all(type(k) is str and k in ids for k in changed) and len(set(changed)) == len(changed),
            "设计影响预览只接受当前来源中明确、不重复的对象或网格 ID。")
    settings = row["settings"]
    finish = request.get("ball_finish")
    planar_job = settings.get("mode") in JOB_REVIEW
    if "ball_finish" in request:
        require(not planar_job and type(finish) is dict and finish.keys() == FINISH_FIELDS,
                "精加工比较需选原设计网格对应的粗加工配方，并完整声明球刀版本、步距、段长、安全面、分区和坡度阈值。")
        require(type(finish["zone"]) is str and finish["zone"] in ("all","steep","gentle") and
                type(finish["ball_tool_ref"]) is str and 0 < len(finish["ball_tool_ref"]) <= 128 and
                all(type(finish[k]) in (float,int) and 0 <= finish[k] <= 1_000_000 and
                    (k == "grade_threshold" or finish[k] > 0) for k in FINISH_FIELDS - {"zone","ball_tool_ref"}),
                "球刀参数类型或范围无效。")
    proposal = request.get("overrides", {})
    allowed = set(settings) & PLANAR_FIELDS if planar_job else FINISH_FIELDS if finish is not None else set()
    require(type(proposal) is dict and proposal.keys() <= allowed, "只比较该方法支持的明确参数，不改来源或偷偷切换工序。")
    baseline_params = finish if finish is not None else settings
    for k,v in proposal.items():
        if k in {"zone","ball_tool_ref"}:
            require(type(v) is str and 0 < len(v) <= 128 and (k!="zone" or v in ("all","steep","gentle")), "球刀版本或分区无效。")
        else:
            require(type(v) in (float,int) and 0 <= v <= 1_000_000 and isfinite(v) and (k=="grade_threshold" or v>0),
                    "备选项必须明确给出有限正数；坡度阈值可为零。")
    frame = request.get("material_frame")
    if "material_frame" in request:
        require((planar_job or finish is not None) and type(frame) is dict and frame.keys()==FRAME_FIELDS,
                "材料复核需要同一基线工序及明确的格数、帧、目标平面和夹头声明。")
    fixture = c.read_fixture_setup(**guard)
    fixture_spec = fixture["specification"]
    missing = [{"field": x["field"], "source":"A403", "status": x["type"]} for x in fixture["issues"] if "field" in x]
    material = evidence(drawing,"material",fixture_spec.get("material_ref"))
    if material["status"] != "declared_not_measured":
        missing.append(dict(field="material_ref",source="A403/A402",status=material["status"]))
    # Relief recipes carry nested setup / tool identities; do not match tool names or sizes.
    def find_tools(value):
        found = set()
        if type(value) is dict:
            for k,v in value.items():
                if k=="tool_id" and type(v) is str:
                    found.add(v)
                elif type(v) in (dict,list):
                    found.update(find_tools(v))
        if type(value) is list:
            for v in value:
                found.update(find_tools(v))
        return found
    tool_ids = find_tools(settings)
    if finish is not None:
        tool_ids.add(finish["ball_tool_ref"])
    if "ball_tool_ref" in proposal:
        tool_ids.add(proposal["ball_tool_ref"])
    tool_evidence = [evidence(drawing,"tool",ref) for ref in sorted(tool_ids)]
    missing.extend(dict(field="tool_ref", source="A402", status=e["status"],reference=e["reference"])
                   for e in tool_evidence if e["status"]!="declared_not_measured")
    if not tool_evidence:
        missing.append(dict(field="tool_ref", source="saved_operation",status="not_in_versioned_catalog"))
    for key in ("feed_mm_min","spindle_rpm"):
        if settings.get(key) is None:
            missing.append(dict(field=key,source="selected_recipe",status="not_declared_in_review"))
    if row["state"] != "current":
        missing.append(dict(field="operation",source="A404",status=row["state"],reason=row["reasons"]))
    saved_edits = edits(c.path_edit_catalog(**guard),operation_id)
    def attempt(fn):
        try:
            return {"status":"computed", **fn()}
        except WorkbenchError as err:
            if err.code in ("STALE_DOCUMENT","REVISION_CONFLICT","DOCUMENT_MISMATCH"):
                raise
            return {"status":"rejected","code":err.code,"reason":str(err)}
    # Read canonical A413 conflict status for the ordinary route only. Rest edits are
    # catalogued, not silently verified or added to the native recipe's base path.
    for entry in saved_edits:
        entry["source_check"]={"status":"not_evaluated"}
        if row["state"]=="current" and entry["rest_tool"] is None:
            def check_edit():
                result=c.read_path_edit(operation_id,**guard,limit=1)
                return {"conflict":result["conflict"],"current_base":result["current_base"],
                        "view":result["scope"],"edited_segment_count":result["count"]}
            entry["source_check"]=attempt(check_edit)
    def compute(spec):
        if row["state"] != "current":
            return {"status":"not_computed","reason":row["state"]}
        if planar_job:
            return attempt(lambda:planar(c,ids,spec,guard))
        if finish is not None:
            return attempt(lambda:ball(c,operation_id,spec,guard))
        return {"status":"not_computed","reason":"inventory_only_for_this_recipe"}
    base = compute(baseline_params)
    candidate = compute({**baseline_params,**proposal}) if proposal else None
    delta = None
    if candidate and base["status"] == candidate["status"] == "computed":
        delta = {k: candidate["metrics"][k]-v for k,v in base["metrics"].items()
                 if type(v) in (float,int) and type(candidate["metrics"].get(k)) in (float,int)}
    material_frame = {"status":"not_requested"}
    if frame is not None and base["status"]=="computed":
        source = (dict(mode="sequence",operation_ids=[operation_id],links=[]) if planar_job else
                  dict(mode="ball_finish",operation_id=operation_id,**finish))
        def measure():
            p=c.read_material_frame(source=source,**frame,**guard)
            keys=("model_hash","source_hash","actions","cursor","reference_z_mm","removed_volume_mm3",
                  "remaining_volume_mm3","holder_unknown_tools","flagged_action_indices","current_holder_hits",
                  "current_stock_hits","coverage_verified","physical_removal_verified")
            return {k:p[k] for k in keys}
        material_frame=attempt(measure)
    elif frame is not None:
        material_frame={"status":"not_computed","reason":"baseline_not_computed"}
    if material_frame["status"] != "computed" or material_frame["holder_unknown_tools"]:
        missing.append(dict(field="holder_envelope",source="A414",status="not_evaluated" if
                            material_frame["status"]!="computed" else "missing_for_tool",
                            tools=material_frame.get("holder_unknown_tools",[])))
    affected,others=[],[]
    for r in tree:
        common=sorted(set(changed).intersection(r["source_ids"]))
        if common:
            affected.append({"operation_id":r["operation_id"],"sources":common,"state":r["state"]})
        else:
            others.append(r["operation_id"])
    native=next(op for op in drawing.cam_operations if op.id==operation_id)
    changes=[dict(field=k,before=baseline_params[k],after=v,source="explicit_review_only")
             for k,v in sorted(proposal.items()) if baseline_params[k]!=v]
    rank=row["order"]-1
    neighbors=[tree[j]["operation_id"] for j in (rank-1,rank+1) if 0 <= j < len(tree)]
    next_step=None
    if changes and planar_job and candidate and candidate["status"]=="computed" and base["status"]=="computed":
        # Not a ticket. The separate existing A404 mechanism re-computes on submission,
        # binds its own revision, requires desktop confirmation and preserves the old recipe.
        next_step={"business":"preview_process_tree","document_id":document_id,
                   "expected_revision":expected_revision,"would_create_additional_operation":True,
                   "desktop_confirmation_required":True,"specification":{"action":"create_planar",
                   "entity_ids":list(ids),"parameters":deepcopy({**settings,**proposal})}}
    if c._write_guard(**guard) is not doc or doc.drawing is not drawing:
        raise WorkbenchError("STALE_DOCUMENT", "工程改变，请在同一版本重新比较。")
    return {"scope":"offline_process_review","document_id":document_id,"revision":expected_revision,
            "operation_id":operation_id,"state":row["state"],"source_ids":list(ids),
            "parameter_basis":{"origin":"saved_operation.settings","fields":deepcopy(settings),
                "source_hash":native.source_hash,"dependency_hash":native.dependency_hash,
                "dependency_status":row["dependency_status"], "stale":row["stale"], "stale_reasons":list(row["reasons"]),
                "fixture_binding":row["fixture_dependency"],
                "process_catalog_tools":tool_evidence,"material":material,"fixture":{"source":"A403","saved":fixture["saved"],
                "specification":fixture_spec},"ball_finish_declarations":deepcopy(finish),"path_edit_intents":saved_edits},
            "missing":missing,"baseline":base,"candidate":candidate,"metric_delta":delta,
            "hypothetical_changes":changes,
            "impact":{"design_change_hypothesis":list(changed),"direct_source_dependents":affected,
                "no_direct_source_match":others,"parameter_target":operation_id if changes else None,
                "other_operation_recipes_edited":False,"adjacent_operations_to_recheck":neighbors if changes else [],
                "edited_path_and_stock_proofs_inherited":False},
            "optional_desktop_handoff":next_step,"baseline_material_frame":material_frame,"candidate_material_checked":False,"missing_is_not_zero":True,
            "unverified":list(UNVERIFIED),"machine_output_allowed":False,"machining_approved":False,"writes_files":False}
