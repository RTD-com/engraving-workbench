"""A408: compose and review freshly calculated, declared planar jobs. No device output."""
from decimal import Decimal, ROUND_CEILING
from fractions import Fraction
from itertools import groupby
from math import isfinite

from . import cam, declared_drill, toolpath_model, toolpath_preview
from .document import CamOperation, WorkbenchError
from .ordered_job_review import valid_digest
from .process_tree import JOB_REVIEW


def refuse(reason):
    raise WorkbenchError("INVALID_PROCESS_SEQUENCE", reason)


def _path_actions(preview, operation, budget):
    # Check local depth/phase invariants independently of the typed geometry decoder.
    spec = preview["parameters"]
    depth = Decimal(str(spec["depth_mm"]))
    stepdown = Decimal(str(spec["max_stepdown_mm"]))
    levels = preview["levels"]
    if len(levels) != int((depth / stepdown).to_integral_value(rounding=ROUND_CEILING)):
        refuse("层数与工序深度及最大吃刀量不一致。")
    safe = spec["safety_z_mm"]
    if not safe > 0:
        refuse("缺少高于工件顶面的明确抬刀高度。")
    stream = toolpath_preview.computed_motion_rows(preview, operation.id, operation.entity_ids, budget)
    groups = iter(groupby(stream, key=lambda m: m.path_ref))
    cursor = None
    for level, layer in enumerate(levels):
        z = -float(min(depth, stepdown * (level + 1)))
        if layer["z_mm"] != z:
            refuse("实际层次与所声明的层深不符。")
        for path_index, path in enumerate(layer["paths"]):
            key, motions = next(groups, (None, ()))
            if key != (level, path_index):
                refuse("缺少动作，或层/路径顺序错乱。")
            phase = "start"
            first_cut = last_cut = None
            drill = spec["mode"] == "declared_drill"
            for m in motions:
                a, b, action = m.start, m.end, m.motion
                if m.entity_id != path["entity_id"] or (cursor is not None and cursor != a):
                    refuse("同一工序中来源或动作端点不连续；不补线。")
                if action == "connect":
                    ok = phase == "start" and cursor is not None and a[2] == b[2] == safe
                    phase = "raised"
                elif action in ("drill", "approach"):
                    ok = phase in ("start","raised") and (action == "drill") == drill and a[2] == safe and b[2] == z
                    phase = "drilled" if drill else "down"
                elif action == "cut":
                    ok = phase in ("down","cut") and a[2] == b[2] == z and not drill
                    if first_cut is None:
                        first_cut = a
                    last_cut = b
                    phase = "cut"
                else:
                    ok = action == "retract" and phase in ("cut","drilled") and a[2] == z and b[2] == safe
                    phase = "up"
                if not ok:
                    refuse("下刀、切削、退刀或空移的次序/高度冲突。")
                cursor = b
                yield dict(operation_id=operation.id, tool_id=spec["tool_id"], **m.as_dict())
            if phase != "up" or (path["closed"] and not drill and first_cut != last_cut):
                refuse("工序缺少退刀，或闭合切削首尾不符。")
    if next(groups, None) is not None or cursor is None:
        refuse("存在多余动作或空工序。")


def _boundary(left, right, la, ra, declaration, fixture):
    fields = {"from_id","to_id","from_tool","to_tool","change_tool","clearance_z_mm"}
    if type(declaration) is not dict or set(declaration) != fields:
        refuse("每个衔接须完整声明起止工序、前后刀具版本、是否换刀及空移高度。")
    before, after = left["tool_id"], right["tool_id"]
    change = before != after
    if ((declaration["from_id"],declaration["to_id"],declaration["from_tool"],declaration["to_tool"]) !=
            (left["operation_id"],right["operation_id"],before,after)
            or type(declaration["change_tool"]) is not bool or declaration["change_tool"] != change):
        refuse("衔接工序顺序、版本刀具或换刀声明不相符。")
    h = declaration["clearance_z_mm"]
    if type(h) not in (float,int) or not 0 < h <= 1_000_000 or not isfinite(h) or h < max(la[2],ra[2]):
        refuse("过渡高度须明确、有限且不低于前后工序的已声明抬刀高度。")
    pos = tuple(la)
    ctx = {"from_id":left["operation_id"], "to_id":right["operation_id"], "scope":"declared_boundary"}
    def check(a,b,r):
        declared_drill._sweep_check(fixture, tuple(map(Fraction,a)), tuple(map(Fraction,b)), r,
                                   "跨工序衔接 "+left["operation_id"]+" → "+right["operation_id"])
    def move(dest, kind, tool, radius):
        nonlocal pos
        if pos == dest:
            return
        check(pos, dest, radius)
        start, pos = pos, dest
        yield dict(ctx,type="line",motion=kind,start_mm=list(start),end_mm=list(pos),tool_id=tool)
    old_radius = Fraction(left["diameter_mm"])/2
    new_radius = Fraction(right["diameter_mm"])/2
    yield from move((*pos[:2],h),"boundary_lift",before,old_radius)
    if change:
        # Location is the explicit nominal handoff above the last point, not the changer.
        check(pos, pos, max(old_radius,new_radius))
        event = toolpath_model.AuxiliaryEvent("tool_change",pos,after)
        yield dict(ctx, **event.as_dict(), previous_tool_id=before, nominal_only=True,
                   tool_station_verified=False, tool_length_verified=False)
    yield from move((*ra[:2],h),"boundary_travel",after,new_radius)
    yield from move(tuple(ra),"boundary_lower_to_entry",after,new_radius)


def review(cmd, ids, links, document_id, revision, offset, limit, expected_hash, *, _rows_sink=None):
    doc = cmd._write_guard(document_id,revision)
    drawing = doc.drawing
    if (type(ids) is not list or not 1 <= len(ids) <= toolpath_model.MAX_OPERATIONS
            or any(type(k) is not str for k in ids) or len(ids) != len(set(ids))
            or type(links) is not list or len(links) != len(ids)-1):
        refuse("请选择按工艺树实际顺序排列的连续工序，每对相邻工序都要有衔接声明。")
    if (type(offset) is not int or not 0 <= offset <= toolpath_model.MAX_STEPS
            or type(limit) is not int or not 1 <= limit <= 100
            or (offset or expected_hash is not None) and not valid_digest(expected_hash)):
        refuse("页范围无效，续页须绑定首次读取的顺序摘要。")
    order = [op.id for op in drawing.cam_operations]
    start = order.index(ids[0]) if ids[0] in order else -1
    if start < 0 or order[start:start+len(ids)] != ids:
        refuse("只复核真实连续工序；不能跳过、重排或引用未知工序。")
    fixture, _, _ = declared_drill.fixture_fields(drawing)
    journal, summary = [], []
    def append(row):
        if len(journal) >= toolpath_model.MAX_STEPS:
            refuse("包含衔接在内的总动作数超过复核上限，整组拒绝。")
        journal.append(row)
    previous_end = None
    for i, op in enumerate(drawing.cam_operations[start:start+len(ids)]):
        if type(op) is not CamOperation or not op.enabled:
            refuse("本组只接受已启用的 A405–A407 二维工序。")
        info, _ = cmd._cam_entry(doc,op)
        spec = info["parameters"]
        if info["stale"] or info["dependency_status"] != "current" or spec.get("mode") not in JOB_REVIEW:
            refuse("不复用过期、未知依赖或其他来源的轨迹；须先复核并确认工序。")
        guard = dict(document_id=document_id,expected_revision=revision)
        result = cmd.cam_preview(list(op.entity_ids),spec,**guard)
        meta = dict(operation_id=op.id, tree_order=start+i+1, mode=spec["mode"], tool_id=spec["tool_id"],
                    diameter_mm=spec["tool_diameter_mm"], safety_z_mm=spec["safety_z_mm"],
                    layers_work_z_mm=[l["z_mm"] for l in result["levels"]], plan_hash=result["plan_hash"])
        motions = iter(_path_actions(result,op,toolpath_model.MAX_STEPS-len(journal)))
        first = next(motions,None)
        if first is None:
            refuse("空工序不能组成衔接。")
        if i:
            for row in _boundary(summary[-1],meta,previous_end,first["start_mm"],links[i-1],fixture):
                append(row)
        meta["first_index"] = len(journal)
        append(first)
        for row in motions:
            append(row)
        meta["last_index"] = len(journal)-1
        previous_end = journal[-1]["end_mm"]
        summary.append(meta)
    if cmd._write_guard(document_id,revision) is not doc or doc.drawing is not drawing:
        refuse("复核过程中工程发生变化。")
    digest = cam.canonical_digest({"document_id":document_id,"revision":revision,"operations":summary,
                                   "links":links,"actions":journal})
    if expected_hash is not None and expected_hash != digest:
        raise WorkbenchError("PREVIEW_MISMATCH","边界、工序、刀具、动作或修订有变化，请重新读取第一页。")
    if offset > len(journal):
        refuse("页偏移超过动作总数。")
    if _rows_sink is not None:
        _rows_sink.extend(journal)  # Internal read-only consumers; public pages remain bounded.
    end = offset + limit
    return dict(scope="declared_planar_sequence_review",units="workpiece_mm",document_id=document_id,
                revision=revision,sequence_hash=digest,operations=summary,step_count=len(journal),
                offset=offset,next_offset=end if end<len(journal) else None,
                steps=[dict(index=j,**row) for j,row in enumerate(journal[offset:end],offset)],
                links=[dict(link) for link in links], initial_position_known=False, final_park_known=False,
                tool_length_verified=False, holder_clearance_verified=False, machine_output_allowed=False,
                machining_approved=False, writes_files=False)
