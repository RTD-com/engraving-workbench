"""Lossless adapter from the existing software preview, not a path generator."""

from . import cam, machining_setup, toolpath_model
from .cam import preview_segments
from .document import WorkbenchError
from .geometry import geometry_from_dict
from .toolpath_model import MAX_OPERATIONS, MAX_STEPS, SCOPE, VERSION, parse_toolpath


def normalize_design_setup(spec, setup, intent, *, source_kind="computed_offline_preview"):
    """Normalize the explicit S13 declaration and check S17 contour intent/depth."""
    parameters = cam.parameters(spec)
    mode = parameters["mode"]
    if mode not in ("on_line", "closed_profile"):
        raise WorkbenchError("UNSUPPORTED_TOOLPATH_SOURCE", "独立设计刀路预览只接受沿线或闭环轮廓。")
    if (type(intent) is not str or intent not in ("trace", "profile", "through_cut")
            or (mode == "on_line") != (intent == "trace")):
        raise WorkbenchError("INVALID_CONTOUR_INTENT", "沿线只接受 trace；闭环轮廓用 profile 或 through_cut。")
    try:
        declaration = machining_setup.normalize(setup, parameters,
                                                allow_offline_trial=source_kind == toolpath_model.OFFLINE_RECIPE_SOURCE)
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_MACHINING_SETUP", str(error)) from error
    if declaration["tool"]["kind"] != "flat_end":
        raise WorkbenchError("UNSUPPORTED_TOOLPATH_TOOL", "独立轮廓预览暂只接受声明的平底刀。")
    depth, bottom = parameters["depth_mm"], declaration["stock"]["thickness_mm"]
    if intent == "through_cut":
        if depth != bottom:
            raise WorkbenchError("INVALID_CONTOUR_DEPTH", "切穿意图的深度须正好等于声明的毛坯厚度，不补过切。")
    elif not depth < bottom:
        raise WorkbenchError("INVALID_CONTOUR_DEPTH", "沿线或普通轮廓的深度必须小于声明的毛坯厚度。")

    return parameters, declaration


def order_four_contour_edges(edges):
    if (type(edges) is not list or len(edges) != 4 or any(
        type(row) is not dict or row.keys() != {"entity_id", "reverse"}
        or not isinstance(row["entity_id"], str) or not 1 <= len(row["entity_id"]) <= 128
        or type(row["reverse"]) is not bool for row in edges
    ) or len({row["entity_id"] for row in edges}) != 4):
        raise WorkbenchError("INVALID_ARGUMENT", "须按明确闭环顺序逐一声明 4 个不同的原对象 ID 与 reverse 布尔值。")
    return tuple((row["entity_id"], row["reverse"]) for row in edges)


def _steps(preview, remaining):
    if (preview.get("schema_version"), preview.get("scope"), preview.get("units")) != (1, "offline_preview_only", "mm"):
        raise WorkbenchError("UNSUPPORTED_TOOLPATH_SOURCE", "只接受当前软件的毫米离线几何预览。")
    if not preview["levels"]:
        raise WorkbenchError("INVALID_TOOLPATH", "没有可读取的预览深度。")
    drilling = preview["parameters"]["mode"] == "drill_points"
    count = 0
    for level_index, level in enumerate(preview["levels"]):
        z = level["z_mm"]
        if not level["paths"]:
            raise WorkbenchError("INVALID_TOOLPATH", "预览深度没有有效路径。")
        for path_index, path in enumerate(level["paths"]):
            # A drilling circle is an XY footprint, not a closed cutter motion.
            source = dict(entity_id=path["entity_id"], path_ref=[level_index, path_index],
                          path_closed=False if drilling else path["closed"])
            for item in path["motions"]:
                motion = item["kind"]
                if motion == "cut":
                    if item["z_mm"] != z or "centerline" not in path:
                        raise WorkbenchError("INVALID_TOOLPATH", "切削动作缺少几何或层深不一致。")
                    outline = path["centerline"]
                    segments = preview_segments(geometry_from_dict(outline["type"], outline))
                    if not segments:
                        raise WorkbenchError("INVALID_TOOLPATH", "离线预览的切削段为空。")
                    for segment in segments:
                        count += 1
                        if count > remaining:
                            raise WorkbenchError("TOOLPATH_LIMIT", f"所选工序合计最多 {MAX_STEPS} 个统一动作。")
                        arc = segment.arc
                        row = dict(type="arc" if arc else "line", motion="cut",
                                   start_mm=[*segment.start, z], end_mm=[*segment.end, z], **source)
                        if arc is not None:
                            row.update(center_mm=[*arc.center, z], radius_mm=arc.radius,
                                       start_angle_deg=arc.start % 360, sweep_deg=arc.sweep)
                        yield row
                else:
                    if motion not in ("travel", "approach", "retract", "drill"):
                        raise WorkbenchError("UNSUPPORTED_TOOLPATH_SOURCE", "离线预览里有未知动作。")
                    count += 1
                    if count > remaining:
                        raise WorkbenchError("TOOLPATH_LIMIT", f"所选工序合计最多 {MAX_STEPS} 个统一动作。")
                    yield dict(type="line", motion="connect" if motion == "travel" else motion,
                               start_mm=item["from_mm"], end_mm=item["to_mm"], **source)


def _operation_row(operation_id, entities, setup, steps, source_kind):
    return {"operation_id": operation_id, "tool": setup["tool"], "frame": setup["frame"],
            "source": {"kind": source_kind, "record_id": operation_id,
                       "entity_ids": list(entities), "parameter_sources": setup["sources"]},
            "steps": steps}


def from_native_steps(operation_id, entities, setup, steps, *, source_kind="computed_offline_preview"):
    """Package a native analytic producer without converting true arcs to bulges and back."""
    row = _operation_row(operation_id, entities, setup, steps, source_kind)
    return parse_toolpath({"schema_version": VERSION, "scope": SCOPE, "units": "mm", "operations": [row]})


def from_previews(records, *, source_kind="computed_offline_preview"):
    """Adapt (operation id, entity IDs, declared S13 setup, existing preview) in supplied order."""
    rows = []
    remaining = MAX_STEPS
    for operation_id, entities, setup, preview in records:
        if len(rows) >= MAX_OPERATIONS:
            raise WorkbenchError("TOOLPATH_LIMIT", "工序数量过多，请减少选区。")
        steps = list(_steps(preview, remaining))
        remaining -= len(steps)
        rows.append(_operation_row(operation_id, entities, setup, steps, source_kind))
    return parse_toolpath({"schema_version": VERSION, "scope": SCOPE, "units": "mm", "operations": rows})
