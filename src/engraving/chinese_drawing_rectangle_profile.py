"""S30 confirmed native drawing → explicitly reviewed S17 rectangle profile."""

from . import chinese_drawing_task, machining_setup, rectangle_contour_toolpath, selection_candidates, toolpath_preview
from .cam import canonical_digest
from .chinese_edit_task import Context, _epoch
from .document import WorkbenchError
from .geometry import Line, bounds_of

REVIEW_SCOPE = "chinese_drawing_rectangle_profile_review"
PREVIEW_SCOPE = "chinese_drawing_rectangle_profile_preview"
_SPEC_FIELDS = {"mode", "compensation", "direction", "tool_diameter_mm", "depth_mm", "max_stepdown_mm",
                "safety_z_mm", "stock_bounds_mm", "work_origin_mm"}


def _read_current(commands, context, result_id, result_hash):
    if not context.matches(commands.document):
        raise WorkbenchError("STALE_DOCUMENT", "复核期间原工程、图纸或选区发生变化。")
    receipt = commands.read_chinese_drawing_result(result_id, result_hash, context.document.id,
                                                   context.revision, context.selection_epoch)
    if (not context.matches(commands.document) or receipt.get("scope") != chinese_drawing_task.SCOPE
            or receipt.get("applied") is not True or receipt.get("readback_status") != "current"):
        raise WorkbenchError("INVALID_DRAWING_RECTANGLE_RECEIPT", "必须使用同一当前中文绘制的真实定稿。")
    return receipt


def _prepare(commands, context, result_id, result_hash, edges, spec, setup, intent):
    receipt = _read_current(commands, context, result_id, result_hash)
    if (type(spec) is not dict or spec.keys() != _SPEC_FIELDS
            or spec.get("direction") not in ("clockwise", "counterclockwise")):
        raise WorkbenchError("INVALID_DRAWING_RECTANGLE_SPEC", "须完整声明模式、补偿侧、顺逆方向、平底刀、原点、毛坯、层深和安全 Z。")
    ordered = toolpath_preview.order_four_contour_edges(edges)
    rows = {row["id"]: row for row in receipt["entities"]}
    if any(key not in rows or rows[key].get("type") != "LINE" for key, _ in ordered):
        raise WorkbenchError("INVALID_DRAWING_RECTANGLE_SOURCE", "四条原生 LINE 必须明确来自同一份当前中文绘制定稿。")
    ordered, params, declaration, entities = commands._rectangle_contour_inputs(
        context.document, context.drawing, edges, spec, setup, intent,
    )
    roles = dict(context.drawing.contour_roles)
    actual_sources = []
    for index, (entity, (key, reverse)) in enumerate(zip(entities, ordered, strict=True)):
        actual = entity.as_dict() | {"bounds_mm": bounds_of(entity.geometry).as_dict()}
        row = rows[key]
        if (entity.id != key or not isinstance(entity.geometry, Line)
                or actual != {k: v for k, v in row.items() if k != "index"}):
            raise WorkbenchError("INVALID_DRAWING_RECTANGLE_SOURCE", "实际原边已不对应本次定稿和顺序。")
        actual_sources.append(actual | {"entity_id": key, "edge_index": index, "reverse": reverse,
                                        "drawing_order": row["index"], "stored_role": roles.get(key)})
    _, _, sign, bounds = rectangle_contour_toolpath._outline(entities, ordered)
    winding = "clockwise" if sign < 0 else "counterclockwise"
    if winding != params["direction"]:
        raise WorkbenchError("INVALID_DIRECTION", "明确的方向与定稿所选原线的定向闭环不符。")
    machining_setup.check_geometry(declaration, entities)
    public = {
        "scope": REVIEW_SCOPE, **context.report(), "units": "mm",
        "result_id": result_id, "result_hash": result_hash,
        "source_edges": [{"entity_id": key, "reverse": reverse} for key, reverse in ordered],
        "profile_sources": actual_sources,
        "excluded_entities": [row for row in receipt["entities"] if row["id"] not in {key for key, _ in ordered}],
        "source_bounds_drawing_xy_mm": list(map(float, bounds)),
        "winding": winding, "intent": intent, "parameters": params, "machining_setup": declaration,
        "toolpath_generated": False, "machine_ready": False, "toolpath_exportable": False, "writes_files": False,
    }
    _read_current(commands, context, result_id, result_hash)
    return public | {"review_hash": canonical_digest(public)}


def prepare(commands, result_id, result_hash, edges, spec, setup, intent, document_id, expected_revision,
            expected_selection_epoch):
    context = Context.capture(commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch)))
    return _prepare(commands, context, result_id, result_hash, edges, spec, setup, intent)


def preview(commands, result_id, result_hash, edges, spec, setup, intent, review_hash, document_id, expected_revision,
            expected_selection_epoch, offset, limit, model_hash):
    context = Context.capture(commands._candidate_context(document_id, expected_revision, _epoch(expected_selection_epoch)))
    commands._guard_design_toolpath_page(offset, limit, model_hash)
    if not selection_candidates.valid_hash(review_hash):
        raise WorkbenchError("INVALID_ARGUMENT", "须先核对本次明确配置，并提交有效复核摘要。")
    review = _prepare(commands, context, result_id, result_hash, edges, spec, setup, intent)
    if review["review_hash"] != review_hash:
        raise WorkbenchError("DRAWING_RECTANGLE_REVIEW_MISMATCH", "定稿、原边、工件声明或复核摘要不符。")
    # Reuse the real S17 source/engine and its frozen, validated S14 action page.
    snapshot = commands._rectangle_contour_toolpath_snapshot(
        review["source_edges"], review["parameters"], review["machining_setup"], intent,
        document_id, expected_revision,
    )
    raw = snapshot[1]
    original_model = raw["model_hash"]
    ids = [edge["entity_id"] for edge in review["source_edges"]]
    if (raw["source_edges"] != review["source_edges"] or raw["source"]["entity_ids"] != ids
            or raw["winding"] != review["winding"]
            or raw["source_bounds_drawing_xy_mm"] != review["source_bounds_drawing_xy_mm"]):
        raise WorkbenchError("INVALID_DRAWING_RECTANGLE_SOURCE", "实际 S17 模型未绑定当前复核的全部原边。")
    bound_model = canonical_digest({"scope": PREVIEW_SCOPE, "review_hash": review_hash, "s17_model_hash": original_model})
    if model_hash is not None and model_hash != bound_model:
        raise WorkbenchError("PREVIEW_MISMATCH", "分页须用同一次中文定稿与轮廓复核的摘要。")
    page = commands._page_rectangle_contour_toolpath(snapshot, offset, limit, original_model)
    _read_current(commands, context, result_id, result_hash)
    return page | {
        "scope": PREVIEW_SCOPE, "engine_scope": raw["scope"], "s17_model_hash": original_model,
        "model_hash": bound_model, "review_hash": review_hash, "toolpath_generated": True,
        "result_id": result_id, "result_hash": result_hash, "selection_epoch": context.selection_epoch,
        "profile_sources": review["profile_sources"], "excluded_entities": review["excluded_entities"],
        "machine_ready": False, "toolpath_exportable": False, "writes_files": False,
    }
