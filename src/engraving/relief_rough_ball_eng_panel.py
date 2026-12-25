"""Readable S23 evidence from the separately owned current saved v20 view."""

from . import cam, eng_write_preflight, relief_job, relief_rough_ball
from .document import WorkbenchError

PHASE_LABELS = {"rough": "平底粗相", "finish": "球头精相"}
_TOOL_LABELS = {"flat_end": "平底刀", "ball_end": "球头刀"}
_MOTIONS = {"approach": "竖直进刀", "cut": "实际切段", "connect": "虚拟横移（非切削）", "retract": "竖直退刀"}


def _bad():
    return WorkbenchError("PREVIEW_MISMATCH", "ENG 缺项与当前已存 v20 完整两相或原动作不符。")


def _xyz(point):
    return "(" + ", ".join(map(str, point)) + ")"


def _position(saved, location, *, phase_index):
    if location["phase_index"] != phase_index or location["phase"] != relief_rough_ball.PHASES[phase_index]:
        raise _bad()
    source = saved.preview.operands[phase_index]
    index = location["action_index"]
    if type(index) is not int or not 0 <= index < source.count or location["operation_id"] != saved.operation_id:
        raise _bad()
    action, = source.rows(index, 1)
    keys = ("motion", "row_index", "span_index", "stage_id", "layer_index", "source_s19_action_index", "start_mm", "end_mm")
    if (any(location[key] != action[key] for key in keys)
            or location["frame_id"] != source.source.parameters["frame"]["frame_id"] or location["units"] != "mm"):
        raise _bad()
    if action["motion"] == "connect" and location["virtual_safety_plane_z_mm"] != source.source.parameters["safety_z_mm"]:
        raise _bad()
    scan = "" if action["span_index"] is None else f" / 段 {action['span_index']+1}"
    original = action["source_s19_action_index"]
    s19 = "无单一 S19 动作" if original is None else f"原 S19 动作 {original+1}"
    return (f"{PHASE_LABELS[location['phase']]}动作 {index+1} · {_MOTIONS[action['motion']]} · "
            f"阶段 {action['stage_id']} / 层 {action['layer_index']+1} / 行 {action['row_index']+1}{scan} · {s19}\n"
            f"      工件系 {location['frame_id']} XYZ {_xyz(action['start_mm'])} → {_xyz(action['end_mm'])} mm")


def _phase_text(saved, index, row):
    phase = relief_rough_ball.PHASES[index]
    operand = saved.preview.operands[index]
    source, setup, stage = operand.source, operand.source.parameters, operand.stage
    stock = {"stock_id": saved.preview.stock_id, "material_id": saved.preview.material_id,
             "thickness_mm": setup["stock_thickness_mm"], "bounds_work_mm": setup["bounds_work_mm"]}
    expected = {"phase": phase, "phase_index": index, "operation_id": saved.operation_id,
                "kind": relief_job.ROUGH_BALL_KIND, "source_scope": relief_job.ROUGH_BALL_SAVED_SCOPE,
                "source_hash": operand.phase_hash, "step_count": operand.count, "tool": setup["tool"],
                "frame": setup["frame"], "stock": stock, "safety_z_mm": setup["safety_z_mm"], "layer_count": len(stage.layers),
                "design_preview_available": True, "eligible_eng_source": False}
    bound = {"phase": phase, "grid_id": source.grid_id, "boundary_id": source.boundary_id,
             "source_s19_plan_hash": source.plan_hash, "source_scope": source.scope, "stage": stage.report()}
    if (any(row.get(key) != value for key, value in expected.items()) or row["source"] != bound
            or row["observational_machine_parameters"] != {"feed_mm_min": None, "spindle_rpm": None}):
        raise _bad()
    tool, frame, facts = row["tool"], row["frame"], row["observed_motion"]
    if facts["explicit_tool_change_count"] != 0:
        raise _bad()
    lines = [
        f"{PHASE_LABELS[phase]} · {_TOOL_LABELS[tool['kind']]} {tool['tool_id']} / Ø{tool['diameter_mm']} mm",
        f"  工件系 {frame['frame_id']}；图纸 XY 原点 {_xyz(frame['origin_drawing_xy_mm'])} mm；"
        f"工件 Z=0 对应料顶设计 Z {frame['design_height_at_stock_top_mm']} mm。",
        f"  {row['layer_count']} 层 / {row['step_count']} 动作；真变 Z 切段 {facts['variable_z_cut_count']}；"
        f"虚拟横移 {facts['virtual_connection_count']}；虚拟安全 Z {row['safety_z_mm']} mm；"
        f"最低名义切削 Z {facts['minimum_cut_z_mm']} mm。进给、转速未证。",
        f"  首切：{_position(saved, facts['first_cut'], phase_index=index)}",
        f"  末切：{_position(saved, facts['last_cut'], phase_index=index)}",
    ]
    for req in row["action_requirements"]:
        witnesses = req["locations"]
        if not 0 < len(witnesses) <= min(req["affected_count"], eng_write_preflight.MAX_REQUIREMENT_LOCATIONS):
            raise _bad()
        lines.append(f"  [{req['code']}] {req['reason']} 共 {req['affected_count']} 处，列出 {len(witnesses)} 处。")
        lines.extend(f"    {_position(saved, where, phase_index=index)}" for where in witnesses)
    return lines


def report_text(report, saved):
    """Confirm this is the shared report and its displayed examples cite real saved actions."""
    group = saved.preview
    earliest = group.operands[0].source
    identity = {"scope": eng_write_preflight.ROUGH_BALL_REVIEW_SCOPE, "schema_version": eng_write_preflight.VERSION,
                "units": "mm", "document_id": earliest.document_id, "revision": earliest.revision,
                "operation_id": saved.operation_id, "source_scope": relief_job.ROUGH_BALL_SAVED_SCOPE,
                "source_plan_hash": saved.plan_hash, "preview_plan_hash": group.plan_hash,
                "phase_order": list(relief_rough_ball.PHASES), "phase_count": 2, "status": "blocked",
                "inter_phase_connection": None, "action_count": sum(p.count for p in group.operands)}
    blocked = ("tool_change_planned", "stock_transition_verified", "physical_verified", "coverage_verified",
               "target_event_semantics_verified", "active_cam_operation", "executable_model", "machine_ready",
               "supports_export", "can_write_eng", "writes_files")
    if (any(key not in report or report[key] != val for key, val in identity.items())
            or any(report.get(key) is not False for key in blocked)
            or cam.canonical_digest({k: v for k, v in report.items() if k != "diagnostic_hash"}) != report["diagnostic_hash"]):
        raise _bad()
    rough, finish = report["phases"]
    edge, = report["transitions"]
    if ((edge["from_phase"], edge["to_phase"], edge["status"]) != ("rough", "finish", "unresolved")
            or edge["same_declared_context"] != {"stock": True, "frame": True, "tool": False}
            or any(edge[key] is not False for key in ("inter_phase_motion_present", "tool_change_planned",
                                                      "same_mechanical_setup_verified", "stock_transition_verified"))
            or edge["outgoing_last_original_action"]["action_index"] != group.operands[0].count-1
            or edge["incoming_first_original_action"]["action_index"] != 0):
        raise _bad()
    lines = [
        "ENG 写出阻断 · 当前已存 v20 的只读缺项",
        "复核只说明离线计划已有动作和还缺的证据；不写出、不读取参考或运行仿真，不证明机床可用。",
        f"工序 {saved.operation_id} · 修订 {report['revision']}",
        f"已存组摘要：{report['source_plan_hash']}",
        f"两相复算摘要：{report['preview_plan_hash']}",
        f"缺项诊断摘要：{report['diagnostic_hash']}",
        "", "两相中已经核到的独立动作",
        *_phase_text(saved, 0, rough), "", *_phase_text(saved, 1, finish),
        "", "两相共用但没有验证的目标格式及控制器条件",
    ]
    lines.extend(f"  [{req['code']}] {req['reason']}" for req in report["requirements"] if req["affected_count"] is None)
    lines += [
        "", "相间缺证 · 两个独立端点，不是连接",
        f"  粗相原末动作：{_position(saved, edge['outgoing_last_original_action'], phase_index=0)}",
        f"  精相原首动作：{_position(saved, edge['incoming_first_original_action'], phase_index=1)}",
        "  同声明工件系及毛坯不证明同装夹或真实毛坯状态；精相独立从名义原料顶计算。",
    ]
    lines.extend(f"  [{req['code']}] {req['reason']}" for req in edge["requirements"])
    return "\n".join(lines)


def failure_text(issue):
    # Presentation only: the shared S22 check uses the full XY projection of
    # each cutter radius, not flat-bottom cutting for a spherical operand.
    reason = str(issue).replace("完整平底圆盘扫掠", "完整刀具 XY 投影圆盘扫掠")
    return f"未显示任何写出缺项 [{issue.code}]：{reason}"
