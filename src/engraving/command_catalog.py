"""Read-only identity and preconditions for existing workbench commands (A-101).

Metadata is not a dispatcher, does not grant tools access and never stores a document snapshot.
The existing QAction/Commands/bridge callbacks remain responsible for their own guards.
"""

from dataclasses import asdict, dataclass
from re import fullmatch

from .catalog_editing import ALIASES as EDIT_ALIASES, EDITING
from .catalog_workflows import WORKFLOWS
from .geometry import MAX_EDIT_VERTICES, geometry_type
from .segments import is_closed


LINE = (("start_mm", "mm"), ("end_mm", "mm"), ("layer", "name"))
MOVE = (("entity_ids", "id[]"), ("delta_mm", "mm"))
SELECT = (("entity_ids", "id[]"),)

# Separate gesture/form ids retain their actual inputs; logical ids below group equivalents.
BASIC = {
    "view.catalog": ("read", "none", (), (), ()),
    "view.help": ("read", "none", (), (), ()),
    "view.operation_impact": ("read", "none", ("read_operation_impact",), (),
                              (("operation_id", "current saved ID"),)),
    "view.handoff_review": ("read", "none", ("read_handoff_context",), (),
                            (("page", "ordered selection"), ("target", "current selected ID"))),
    "history.undo": ("document", "undo", ("undo",), ("undo",), ()),
    "history.redo": ("document", "redo", ("redo",), ("redo",), ()),
    "selection.all": ("selection", "select_all", ("select_entities",), (), ()),
    "selection.cancel_or_clear": ("selection", "none", ("select_entities",), (), ()),
    "selection.candidates": (
        "workflow", "none", ("query_selection_candidates", "read_selection_candidates", "confirm_selection_candidates"),
        (), (("filters", "entity/layer/source/role"), ("entity_ids", "id[]"))),
    "edit.transaction": (
        "workflow", "none", ("preview_edit_transaction", "confirm_edit_transaction"), (),
        (("steps", "guarded edit steps"), ("entity_ids", "id[]"))),
    "edit.chinese": (
        "workflow", "none", ("preview_chinese_edit_task", "confirm_chinese_edit_task"), (),
        (("request", "text"),)),
    "draw.sculpt.effect": ("workflow","none",("preview_sculpt_effect",),("preview_sculpt_effect",),(("grid_id","sculpt model"),)),
    "view.sculpt.section": ("read","none",("inspect_sculpt_section","inspect_sculpt_properties"),("inspect_sculpt_section","inspect_sculpt_properties"),()),
    "draw.sculpt.deform": ("workflow","none",("preview_sculpt_deform",),("preview_sculpt_deform",),(("grid_id","sculpt model"),)),
    "draw.sculpt.brush": ("workflow","none",("preview_sculpt_brush",),("preview_sculpt_brush",),(("grid_id","sculpt model"),)),
    "draw.sculpt.layers": ("workflow","none",("preview_sculpt_layers",),("preview_sculpt_layers",),(("grid_id","source or sculpt model"),)),
    "edit.sculpt.review": ("workflow","none",(),(),()),
    "view.sculpt.layers": ("read","none",("inspect_sculpt_layers",),("inspect_sculpt_layers",),()),
    "draw.scan_mesh": ("workflow","none",("preview_scan_mesh",),("preview_scan_mesh",),(("mode","OBJ or indexed triangle repair"),)),
    "edit.scan_mesh.review": ("workflow","none",(),(),()),
    "view.scan_mesh": ("read","none",("inspect_scan_mesh",),("inspect_scan_mesh",),()),
    "file.scan_mesh.export": ("file","none",("_export_scan_obj",),(),(("path","new local OBJ"),)),
    "draw.basic_surface": ("workflow","none",("preview_basic_surface",),("preview_basic_surface",),
                           (("source_ids","ordered lines or quad patches"),("mode","basic / free / repair design surface"),
                            ("edges","per-source directed boundary index for edge edits"))),
    "edit.basic_surface.review": ("workflow","none",(),(),()),
    "view.basic_surface.history": ("read","none",("inspect_basic_surface",),("inspect_basic_surface",),()),
    "draw.spatial_curve": ("workflow", "none", ("preview_spatial_curve",), ("preview_spatial_curve",),
                           (("surface_id","finite planar face"),("vector","explicit design-space direction"))),
    "edit.spatial_curve.review": ("workflow", "none", (), (), ()),
    "view.spatial_curve.history": ("read", "none", ("inspect_spatial_curve",), ("inspect_spatial_curve",), ()),
    "draw.art_surface": ("workflow", "none", ("preview_art_surface",), ("preview_art_surface",),
                         (("grid_ids","ordered sources"), ("station_pitch_mm/zero_mm","design mm"))),
    "edit.art_surface.review": ("workflow", "none", (), (), ()),
    "draw.section_relief": ("workflow", "none", ("preview_section_relief",), ("preview_section_relief",),
                            (("entity_ids","current selection"), ("max_pitch_xy_mm/width_mm","design mm"))),
    "edit.section_relief.review": ("workflow", "none", (), (), ()),
    "draw.image_height": ("workflow", "none", ("preview_image_height",), ("preview_image_height",),
                          (("anchor_xy_mm/pitch_xy_mm", "mm"), ("black_z_mm/white_z_mm", "design mm"))),
    "edit.image_height.review": ("workflow", "none", (), (), ()),
    "draw.chinese": (
        "workflow", "none", ("preview_chinese_drawing_task", "confirm_chinese_drawing_task"), (),
        (("request", "text"),)),
    "transform.move": ("document", "edit_selection", ("move_entities",), ("move_entities",), MOVE),
    "transform.copy": ("document", "edit_selection", ("copy_entities",), ("copy_entities",), MOVE),
    "transform.align": (
        "document", "align_selection", ("align_entities",), ("align_entities",),
        SELECT + (("reference_id", "id"), ("mode", "enum"), ("as_group", "bool"))),
    "transform.array": (
        "document", "edit_selection", ("array_rectangular",), ("array_rectangular",),
        SELECT + (("rows/columns", "count"), ("step_x_mm/step_y_mm", "mm"), ("spacing_mode", "enum"))),
    "transform.rotate": (
        "document", "edit_selection", ("rotate_entities",), ("rotate_entities",),
        SELECT + (("pivot_mm", "mm"), ("angle_deg", "deg"), ("keep_original", "bool"))),
    "transform.mirror": (
        "document", "edit_selection", ("mirror_entities",), ("mirror_entities",),
        SELECT + (("axis_start_mm/axis_end_mm", "mm"), ("keep_original", "bool"))),
    "transform.scale": (
        "document", "edit_selection", ("scale_entities",), ("scale_entities",),
        SELECT + (("pivot_mm", "mm"), ("factor", "ratio"), ("keep_original", "bool"))),
    "draw.text.editable": ("workflow", "active_layer", ("preview_editable_text",), ("preview_editable_text",),
                           (("selection_epoch", "empty selection"), ("specification", "text, font and layout mm"))),
    "edit.text.editable": ("workflow", "single_edit", ("preview_editable_text",), ("preview_editable_text",),
                           (("entity_ids", "one editable text"), ("specification", "text, font and layout mm"))),
    "edit.text.review": ("workflow", "none", ("review_editable_text_preview",), (),
                         (("text_preview_id", "current desktop proposal"),)),
    "draw.path_text.bind": ("workflow", "single_or_pair_edit", ("preview_path_text",), ("preview_path_text",),
                            (("entity_ids", "text then reference"), ("layout", "distance/offset in mm, alignment, direction"))),
    "edit.path_text.detach": ("workflow", "single_edit", ("preview_path_text",), ("preview_path_text",),
                              (("entity_ids", "one bound text"), ("action", "detach"))),
    "edit.path_text.outlines": ("workflow", "single_edit", ("preview_path_text",), ("preview_path_text",),
                                (("entity_ids", "one bound text"), ("action", "outlines"))),
    "edit.path_text.review": ("workflow", "none", ("review_path_text_preview",), (),
                              (("path_text_preview_id", "current desktop proposal"),)),
    "measure.associative.read": ("read", "selection", ("review_design_measurement",), ("review_design_measurement",),
                                 (("entity_ids", "ordered selection"), ("kind/anchors", "entity feature; display in mm or deg"))),
    "view.sheet.inventory": ("workflow", "none", ("review_sheet_inventory", "preview_sheet_restore",
                                              "preview_sheet_role_resolution"),
                             ("review_sheet_inventory", "preview_sheet_restore", "preview_sheet_role_resolution"),
                             (("ordinal", "original modelspace, 1-based"), ("entity_id", "exact stable ID"))),
    "edit.sheet.review": ("workflow", "none", ("review_sheet_preview",), (),
                          (("sheet_preview_id", "desktop only"),)),
    "view.industry.routes": ("read", "none", ("list_industry_routes",), ("list_industry_routes",), ()),
    "draw.industry.circle_fill": ("workflow", "edit_selection", ("preview_industry_circles",),
                                  ("preview_industry_circles",), (("entity_ids", "boundary ID"),
                                  ("radius_mm", "mm"), ("pitch_mm", "mm XY"), ("anchor_mm", "mm XY"),
                                  ("edge_gap_mm", "mm"))),
    "edit.industry.review": ("workflow", "none", ("review_industry_circle_preview",), (),
                             (("industry_preview_id", "desktop only"),)),
    "file.artwork.capture": ("workflow", "edit_selection", ("preview_artwork_library",), ("preview_artwork_library",),
                             (("specification", "name; anchor mm"),)),
    "file.artwork.insert": ("workflow", "none", ("preview_artwork_library",), ("preview_artwork_library",),
                            (("specification", "saved name; anchor mm"),)),
    "file.artwork.serial": ("workflow", "none", ("preview_artwork_library",), ("preview_artwork_library",),
                            (("specification", "anchor/pitch mm; variable rows"),)),
    "edit.artwork.number_selection": ("workflow", "edit_selection", ("preview_artwork_library",), ("preview_artwork_library",),
                                      (("specification", "ordered editable text; variable rows"),)),
    "edit.artwork.replace": ("workflow", "edit_selection", ("preview_artwork_library",), ("preview_artwork_library",),
                             (("specification", "literal find/replacement"),)),
    "file.artwork.import": ("workflow", "none", ("_preview_artwork_file",), (), (("path", "local chooser"),)),
    "file.artwork.export": ("file", "none", ("_save_artwork_file",), (), (("path", "local new file"),)),
    "edit.artwork.review": ("workflow", "none", ("review_artwork_library_preview",), (), (("artwork_preview_id", "desktop only"),)),
    "file.paper.preview": ("read", "geometry", ("review_paper_preview",), ("review_paper_preview",),
                           (("page_size_mm/margins_mm", "paper mm"), ("scale_denominator", "model:paper"))),
    "draw.dimension.create": ("workflow", "edit_selection", ("preview_design_dimension",), ("preview_design_dimension",),
                              (("entity_ids", "ordered selection"), ("placement_mm", "label position, mm"))),
    "edit.dimension.update": ("workflow", "edit_selection", ("preview_design_dimension",), ("preview_design_dimension",),
                              (("dimension_id", "existing dimension"), ("decimals/prefix", "presentation only"))),
    "edit.dimension.remove": ("workflow", "none", ("preview_design_dimension",), ("preview_design_dimension",),
                              (("dimension_id", "exact id; select all surviving references"),)),
    "edit.dimension.review": ("workflow", "none", ("review_design_dimension_preview",), (),
                              (("dimension_preview_id", "local confirmation only"),)),
    "edit.design_paint.style": ("workflow", "edit_selection", ("preview_design_paint",), ("preview_design_paint",),
                                (("entity_ids", "1–32 ordered design objects"), ("action", "apply/clear/front/back"),
                                 ("specification", "fill/stroke RGB, stroke visibility, opacity 0–100%"))),
    "edit.design_paint.review": ("workflow", "none", ("review_design_paint_preview",), (),
                                 (("design_paint_preview_id", "current local confirmation only"),)),
    "draw.line.form": ("document", "active_layer", ("create_line",), ("create_line",), LINE),
    "draw.line.mouse": ("document", "active_layer", ("create_line",), ("create_line",), LINE),
    "draw.circle.form": (
        "document", "active_layer", ("create_circle",), ("create_circle",),
        (("center_mm", "mm"), ("diameter_mm", "mm"), ("layer", "name"))),
    "draw.circle.mouse": (
        "document", "active_layer", ("create_circle",), ("create_circle",),
        (("center_mm", "mm"), ("point_on_circle_mm", "mm"), ("layer", "name"))),
    # create_polyline is the implementation, not a dedicated rectangle API.
    "draw.rectangle.form": (
        "document", "active_layer", ("create_polyline",), (),
        (("lower_left_mm", "mm"), ("width_mm/height_mm", "mm"), ("layer", "name"))),
    "draw.rectangle.mouse": (
        "document", "active_layer", ("create_polyline",), (),
        (("opposite_corners_mm", "mm"), ("layer", "name"))),
    "draw.rounded_rectangle": (
        "document", "active_layer", ("create_rounded_rectangle",), ("create_rounded_rectangle",),
        (("lower_left_mm", "mm"), ("width_mm/height_mm", "mm"), ("radius_mm", "mm"), ("layer", "name"))),
    "view.fit": ("view", "none", (), (), ()),
    "view.zoom_in": ("view", "none", (), (), ()),
    "view.zoom_out": ("view", "none", (), (), ()),
    "view.fit_selection": ("view", "selection", (), (), ()),
    "view.window": ("view", "none", (), (), ()),
    "view.previous": ("view", "none", (), (), ()),
    "view.redraw": ("view", "none", (), (), ()),
    "view.spatial.inspect": ("view", "none", (), (), ()),
    "view.inspector": ("view", "none", (), (), (("visible", "bool"),)),
    "view.builtin_assistant": ("view", "none", (), (), (("visible", "bool"),)),
    "cam.process_catalog": ("workflow","none",("query_process_catalog","preview_process_catalog"),("query_process_catalog","preview_process_catalog"),()),
    "cam.declared_region": ("workflow","none",("read_fixture_setup","query_process_catalog","preview_process_tree"),("read_fixture_setup","query_process_catalog","preview_process_tree"),()),
    "cam.declared_contour": ("workflow","none",("read_fixture_setup","query_process_catalog","preview_process_tree"),("read_fixture_setup","query_process_catalog","preview_process_tree"),()),
    "cam.declared_drill": ("workflow","none",("read_fixture_setup","query_process_catalog","preview_process_tree"),("read_fixture_setup","query_process_catalog","preview_process_tree"),()),
    "cam.surface_paths": ("read","none",("read_surface_paths",),("read_surface_paths",),()),
    "cam.rest_cleanup": ("read","none",("read_corner_rest","read_relief_rest"),("read_corner_rest","read_relief_rest"),()),
    "cam.relief_finish_zones": ("read","none",("read_relief_finish_zones",),("read_relief_finish_zones",),()),
    "cam.relief_rough_stock": ("read","none",("read_relief_rough_stock",),("read_relief_rough_stock",),()),
    "cam.path_edit": ("workflow","none",("path_edit_catalog","read_path_edit","preview_path_edit"),
                      ("path_edit_catalog","read_path_edit","preview_path_edit"),()),
    "cam.path_edit.review": ("workflow","none",(),(),()),
    "cam.process_review": ("read","none",("read_process_review",),("read_process_review",),()),
    "cam.material_frame": ("read","none",("read_material_frame",),("read_material_frame",),()),
    "cam.process_sequence": ("read","none",("read_process_sequence",),("read_process_sequence",),()),
    "cam.process_tree": ("workflow","none",("read_process_tree","preview_process_tree"),("read_process_tree","preview_process_tree"),()),
    "cam.process_tree.review": ("workflow","none",(),(),()),
    "cam.fixture_setup": ("workflow","none",("read_fixture_setup","preview_fixture_setup"),("read_fixture_setup","preview_fixture_setup"),()),
    "cam.fixture_setup.review": ("workflow","none",(),(),()),
    "cam.process_catalog.review": ("workflow","none",(),(),()),
    "file.jdp_design_bundle": ("preview","none",("preview_jdp_design_bundle",),("preview_jdp_design_bundle",),()),
    "edit.jdp_bundle.review": ("workflow","none",(),(),()),
    "edit.sculpt.handoff": ("workflow","none",("inspect_sculpt_handoff","select_sculpt_handoff","preview_sculpt_handoff"),
                            ("inspect_sculpt_handoff","select_sculpt_handoff","preview_sculpt_handoff"),()),
    "view.workspace_properties": ("view", "none", (), (), ()),
    "view.workspace_layers": ("view", "none", (), (), ()),
    "view.workspace_operations": ("view", "none", (), (), ()),
    "view.workspace_reset": ("view", "none", (), (), ()),
}
ALIASES = {
    **EDIT_ALIASES,
    **{f"draw.{kind}.{entry}": f"draw.{kind}" for kind in ("line", "circle", "rectangle")
       for entry in ("form", "mouse")},
}
EFFECTS = frozenset(("read", "view", "preview", "selection", "document", "file", "workflow"))
PLANS = {
    "rectangle_plan": "rectangle_contour_plan", "capsule_plan": "capsule_contour_plan",
    "convex_line_plan": "convex_line_contour_plan", "recipe_pair_plan": "recipe_pair_plan",
    "split_convex_plan": "split_convex_recipe_pair_plan", "r12_trace_plan": "r12_trace_plan",
}
REQUIREMENTS = frozenset((
    "none", "undo", "redo", "operation", "geometry", "grid", "group", "selection", "active_layer",
    "select_all", "edit_selection", "single_edit", "two_edit", "three_edit", "pair_edit", "multi_edit",
    "single_or_pair_edit", "align_selection", "cut_selection", "pick_geometry", "empty_layer",
    "selected_arc_active_layer", "r12_source_index", "planar_operation", "relief_playback_operation",
    "operations_two", "operation_and_recipe_pair_plan", *PLANS,
))
ROWS = tuple(item for table in (BASIC, EDITING, WORKFLOWS) for item in table.items())


def logical_id(entry_id):
    return ALIASES.get(entry_id, entry_id)


def _problem(code, detail):
    return {"code": code, "detail": detail}


_PROJECT_FILE_READERS = frozenset((
    "file.r12_source_lookup",
    "file.jdp_project_sources",
    "file.grid_inspect",
    "file.artwork.capture",
    "file.artwork.insert",
    "file.artwork.serial",
    "file.paper.preview",
    "view.industry.routes",
    "view.spatial_curve.history", "view.basic_surface.history", "view.scan_mesh", "view.sculpt.layers", "view.sculpt.section",
    "view.sheet.inventory",
))
_DESKTOP_INTERNAL = frozenset(("new_project", "new_blank_project", "discard_unsaved", "save_current_project",
                               "select_entities", "call_local", "write_eng", "machine_start"))


def _local_only(entry_id):
    # A desktop file chooser or pure viewport action has no workspace-scoped MCP peer unless listed.
    # The bundle peer reads a workspace-scoped file to populate a proposal; never commits or writes a file.
    if entry_id in _PROJECT_FILE_READERS or entry_id == "file.jdp_design_bundle":
        return False
    return (entry_id.startswith(("file.", "device.", "view."))
            or entry_id in {"selection.all", "selection.cancel_or_clear"})


def definition_issues(definitions, business_names, registered_names, allowed_names):
    """Check declared peers, never execute a method or treat a caption as an identifier."""
    issues, seen = [], set()
    for key, (effect, requirement, business, peers, params) in definitions:
        if key in seen:
            issues.append(_problem("DUPLICATE_ENTRY_ID", key))
        seen.add(key)
        if not fullmatch(r"[a-z][a-z0-9_]*(?:[.][a-z][a-z0-9_]*)+", key):
            issues.append(_problem("INVALID_ENTRY_ID", key))
        if effect not in EFFECTS or requirement not in REQUIREMENTS:
            issues.append(_problem("UNKNOWN_RULE", f"{key}: {effect} / {requirement}"))
        if len({name for name, unit in params}) != len(params) or not all(name and unit for name, unit in params):
            issues.append(_problem("INVALID_PARAMETERS", key))
        for name in business:
            if name not in business_names:
                issues.append(_problem("MISSING_BUSINESS", f"{key}: {name}"))
        for name in peers:
            if _local_only(key) or name in _DESKTOP_INTERNAL or name not in allowed_names:
                issues.append(_problem("FORBIDDEN_MCP", f"{key}: {name}"))
            if name not in registered_names or name not in business:
                issues.append(_problem("MISSING_MCP", f"{key}: {name}"))
    return issues


@dataclass(frozen=True)
class _Object:
    kind: str
    closed: bool
    editable: bool
    vertices: int
    grouped: bool


class _Context:
    """One projection per query, not one scan of the drawing per action."""
    def __init__(self, window):
        document = window.commands.document
        drawing = document.drawing
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        grouped = {member for group in drawing.groups for member in group.entity_ids}
        entities = {}
        used = set()
        for item in drawing.entities:
            key = item.layer.casefold()
            used.add(key)
            layer = layers.get(key)
            if layer and layer.visible:
                geometry = item.geometry
                entities[item.id] = _Object(geometry_type(geometry), is_closed(geometry), not layer.locked,
                                             len(getattr(geometry, "vertices", ())), item.id in grouped)
        self.selected = tuple(entities[key] for key in document.selection if key in entities)
        visible = tuple(entities.values())
        self.visible = len(visible)
        self.editable = sum(x.editable for x in self.selected)
        self.open_editable = sum(x.editable and not x.closed and x.kind in {"LINE", "ARC", "POLYLINE"}
                                 for x in visible)
        usable = tuple(x for x in visible if x.kind in {"LINE", "ARC", "POLYLINE", "CIRCLE"})
        self.cuttable = len(usable)
        self.cuttable_editable = any(x.editable for x in usable)
        self.empty_layer = any(key not in used and key not in {"0", "defpoints"} for key in layers)
        self.active_layer = window.active_layer().casefold() in {
            key for key, layer in layers.items() if layer.visible and not layer.locked}
        self.picking = window.canvas.picking
        from .document import CamOperation, LReliefOperation, ReliefOperation, SavedRecipePairPlan
        planar = any(isinstance(op, CamOperation) for op in drawing.cam_operations)
        self.present = {"operations_two": len(drawing.cam_operations) >= 2,
                        "operation_and_recipe_pair_plan": planar and type(drawing.recipe_pair_plan) is SavedRecipePairPlan,
                        "planar_operation": planar,
                        "relief_playback_operation": any(type(op) in (ReliefOperation, LReliefOperation)
                                                        for op in drawing.cam_operations),
                        "r12_source_index": drawing.r12_source_index is not None,
                        "grid": bool(drawing.height_grids), "operation": bool(drawing.cam_operations),
                        "group": bool(drawing.groups), "undo": document.can_undo, "redo": document.can_redo,
                        **{key: getattr(drawing, field, None) is not None for key, field in PLANS.items()}}


_DENIALS = {
    "EMPTY_SELECTION_REQUIRED": "先清空选区再新建文字。",
    "NO_UNDO": "没有可撤销的编辑。", "NO_REDO": "没有可重做的编辑。",
    "NEED_TWO_OPERATIONS": "调整顺序至少需要两道已保存的工序。",
    "NO_PLANAR_OPERATION": "需要已保存的二维工序。", "NO_RELIEF_OPERATION": "需要支持回放的已存浮雕工序。",
    "NO_ORDERED_SOURCES": "需要已存二维工序和已存两道方案。",
    "NO_R12_SOURCE": "当前工程没有 R12 源记录索引。", "NO_SAVED_OPERATION": "需要先保存一道适用的工序。", "NO_SAVED_PLAN": "需要此类已保存的方案。",
    "NO_GRID": "当前工程没有高度网格。", "NO_GROUP": "当前工程没有可选分组。",
    "NO_VISIBLE_GEOMETRY": "没有可供选择的可见图形。", "NO_ACTIVE_LAYER": "当前绘制图层不可写。",
    "NO_SELECTION": "需要先选择目标。", "SINGLE_TARGET_REQUIRED": "需要恰好一个选中对象。",
    "COUNT_REQUIRED": "选中或可拾取的目标数量不符合此命令。",
    "LAYER_NOT_EDITABLE": "目标在锁定或隐藏图层上；可以读取可见锁层对象，但不能改写。",
    "INCOMPATIBLE_GEOMETRY": "对象类型或轮廓开闭状态不符合此命令。",
    "NO_EMPTY_LAYER": "没有可删除的非保留空图层。", "PICK_IN_PROGRESS": "当前正在拾取；结束或取消后再全选。",
    "ALREADY_GROUPED": "有对象已属于分组。", "ACTION_DISABLED": "当前桌面入口已禁用。",
    "UNSUPPORTED_RULE": "该入口的条件尚未登记。",
}


def _reason(key, rule, ctx):
    selected, count = ctx.selected, len(ctx.selected)
    if rule in ctx.present:
        if ctx.present[rule]:
            return ""
        return {"operations_two": "NEED_TWO_OPERATIONS", "operation_and_recipe_pair_plan": "NO_ORDERED_SOURCES",
                "r12_source_index": "NO_R12_SOURCE", "planar_operation": "NO_PLANAR_OPERATION",
                "relief_playback_operation": "NO_RELIEF_OPERATION", "grid": "NO_GRID", "operation": "NO_SAVED_OPERATION", "group": "NO_GROUP",
                "undo": "NO_UNDO", "redo": "NO_REDO"}.get(rule, "NO_SAVED_PLAN")
    if rule in {"active_layer", "selected_arc_active_layer"} and not ctx.active_layer:
        return "NO_ACTIVE_LAYER"
    if rule == "selected_arc_active_layer":
        return "NO_SELECTION" if not count else "" if selected[0].kind == "ARC" else "INCOMPATIBLE_GEOMETRY"
    if key in {"file.artwork.insert", "file.artwork.serial"} and count:
        return "EMPTY_SELECTION_REQUIRED"
    if key in {"file.artwork.capture", "edit.artwork.number_selection", "edit.artwork.replace"} and count > 64:
        return "COUNT_REQUIRED"
    if (key in {"edit.artwork.number_selection", "edit.artwork.replace"}
            and any(e.kind != "EDITABLE_TEXT" for e in selected)):
        return "INCOMPATIBLE_GEOMETRY"
    if key == "draw.text.editable" and count:
        return "EMPTY_SELECTION_REQUIRED"
    if key == "edit.text.editable" and count == 1 and selected[0].kind not in {"EDITABLE_TEXT", "PATH_TEXT"}:
        return "INCOMPATIBLE_GEOMETRY"
    if key == "edit.design_paint.style":
        from .design_paint import MAX_MEMBERS
        if count > MAX_MEMBERS:
            return "COUNT_REQUIRED"
    if key == "draw.path_text.bind":
        if count not in (1, 2):
            return "COUNT_REQUIRED"
        if selected[0].kind not in {"EDITABLE_TEXT", "PATH_TEXT"}:
            return "INCOMPATIBLE_GEOMETRY"
        if count == 2 and selected[1].kind not in {"LINE", "ARC", "CIRCLE", "POLYLINE", "CURVECHAIN"}:
            return "INCOMPATIBLE_GEOMETRY"
        # The second object is a reference, not a geometry change.
        return "" if selected[0].editable else "LAYER_NOT_EDITABLE"
    if key in {"edit.path_text.detach", "edit.path_text.outlines"} and count == 1 and selected[0].kind != "PATH_TEXT":
        return "INCOMPATIBLE_GEOMETRY"
    if rule in {"none", "active_layer"}:
        return ""
    if rule == "empty_layer":
        return "" if ctx.empty_layer else "NO_EMPTY_LAYER"
    if rule in {"select_all", "geometry", "pick_geometry"}:
        if rule == "select_all" and ctx.picking:
            return "PICK_IN_PROGRESS"
        if key in {"measure.contours", "contour.inspect", "contour.locate_unassigned"} and not ctx.visible:
            return ""  # the existing read/list operation can legitimately report hidden or zero objects
        if not ctx.visible:
            return "NO_VISIBLE_GEOMETRY"
        if rule == "pick_geometry":
            if key in {"contour.join.mouse", "contour.close.mouse"}:
                if ctx.open_editable < (2 if key == "contour.join.mouse" else 1):
                    return "COUNT_REQUIRED"
            elif ctx.cuttable < 2 or not ctx.cuttable_editable:
                return "INCOMPATIBLE_GEOMETRY"
        return ""
    if not count:
        return "NO_SELECTION"
    if rule == "single_edit" and count != 1:
        return "SINGLE_TARGET_REQUIRED"
    if (rule in {"align_selection", "two_edit", "multi_edit", "cut_selection"} and count < 2
            or rule == "pair_edit" and count != 2 or rule == "three_edit" and count < 3
            or rule == "single_or_pair_edit" and not 1 <= count <= 2):
        return "COUNT_REQUIRED"
    if rule == "align_selection":
        return "" if ctx.editable >= count - 1 else "LAYER_NOT_EDITABLE"
    if rule == "cut_selection":
        if not ctx.editable:
            return "LAYER_NOT_EDITABLE"
        if key == "region.design.boolean":
            if len(selected) > 32 or any(not x.closed or x.kind not in {"POLYLINE", "ARC", "CIRCLE"} for x in selected):
                return "INCOMPATIBLE_GEOMETRY"
            if ctx.editable != count:
                return "LAYER_NOT_EDITABLE"
        elif key == "contour.boolean":
            candidates = [x for x in selected if x.closed and x.kind not in {"ELLIPSE", "BEZIERPATH", "CURVECHAIN", "EDITABLE_TEXT", "PATH_TEXT"}]
            if len(candidates) < 2 or not any(x.editable for x in candidates):
                return "INCOMPATIBLE_GEOMETRY"
        else:
            if any(x.kind in {"BEZIERPATH", "CURVECHAIN", "POINT", "ELLIPSE", "EDITABLE_TEXT", "PATH_TEXT"} for x in selected):
                return "INCOMPATIBLE_GEOMETRY"
            if key == "contour.extend" and not any(x.editable and not x.closed for x in selected):
                return "INCOMPATIBLE_GEOMETRY"
        return ""
    if rule == "selection":
        return ""
    if rule not in {"edit_selection", "single_edit", "two_edit", "three_edit", "pair_edit",
                    "single_or_pair_edit", "multi_edit"}:
        return "UNSUPPORTED_RULE"
    if ctx.editable < count:
        return "LAYER_NOT_EDITABLE"
    if (key == "edit.geometry" and (selected[0].kind in {"BEZIERPATH", "CURVECHAIN"} or selected[0].vertices > MAX_EDIT_VERTICES)
            or key.startswith("node.native.") and count==2 and any(x.kind in {"POINT","CIRCLE","ELLIPSE"} for x in selected)
            or key.startswith("node.native.") and any(x.kind not in {"POINT","CIRCLE","ELLIPSE","ARC","LINE","POLYLINE","BEZIERPATH","CURVECHAIN"} for x in selected)
            or key in {"contour.edit_node", "contour.explode"} and any(x.kind != "POLYLINE" for x in selected)
            or key == "contour.join.form" and any(x.closed or x.kind in {"BEZIERPATH", "CURVECHAIN", "POINT", "ELLIPSE", "EDITABLE_TEXT", "PATH_TEXT"} for x in selected)
            or key in {"contour.break", "contour.close.form"} and selected[0].kind in {"POINT", "BEZIERPATH", "CURVECHAIN", "ELLIPSE", "EDITABLE_TEXT", "PATH_TEXT"}
            or key == "contour.offset" and (len({x.closed for x in selected}) > 1
                                            or any(x.kind in {"BEZIERPATH", "CURVECHAIN", "POINT", "ELLIPSE", "EDITABLE_TEXT", "PATH_TEXT"} for x in selected))
            or key in {"contour.fillet", "contour.chamfer"} and not (
                count == 1 and selected[0].kind == "POLYLINE" or count == 2 and all(x.kind == "LINE" for x in selected))):
        return "INCOMPATIBLE_GEOMETRY"
    if key == "group.create" and any(x.grouped for x in selected):
        return "ALREADY_GROUPED"
    return ""


# Bound Python methods are stable across menu translations and relocations. Lambdas
# (including different modes of the same callback) are explicitly tagged at the call site.
_BOUND_ENTRIES = {
    "Canvas.fit_all": "view.fit",
    "Canvas.select_all": "selection.all",
    "DrawingTools.arc": "draw.constrained_arc",
    "EditorTools.draw_points_on_canvas": "draw.points.mouse",
    "DrawingTools.native_spline": "draw.native_spline",
    "DrawingTools.native_chain": "draw.native_chain",
    "DrawingTools.basic": "draw.basic",
    "DrawingTools.double_line": "draw.double_line",
    "DrawingTools.line": "draw.constrained_line",
    "DrawingTools.polyline": "draw.segmented_polyline",
    "DrawingTools.spline": "draw.spline",
    "EditorTools.add_arc": "draw.arc.form",
    "EditorTools.add_arc_text": "draw.arc_text",
    "EditorTools.add_layer": "layer.create",
    "EditorTools.add_polygon": "draw.polygon",
    "EditorTools.add_precise_polyline": "draw.polyline.form",
    "EditorTools.add_text": "draw.text_outline",
    "EditorTools.boolean": "contour.boolean",
    "EditorTools.break_path": "contour.break",
    "EditorTools.close": "contour.close.form",
    "EditorTools.create_group": "group.create",
    "EditorTools.distance": "measure.distance",
    "EditorTools.draw_arc_on_canvas": "draw.arc.mouse",
    "EditorTools.draw_circle_on_canvas": "draw.circle.mouse",
    "EditorTools.draw_line_on_canvas": "draw.line.mouse",
    "EditorTools.draw_rectangle_on_canvas": "draw.rectangle.mouse",
    "EditorTools.edit_geometry": "edit.geometry",
    "EditorTools.edit_layer": "layer.attributes",
    "EditorTools.edit_node": "contour.edit_node",
    "EditorTools.explode": "contour.explode",
    "EditorTools.inspect": "contour.inspect",
    "EditorTools.join": "contour.join.form",
    "EditorTools.layout_frame": "view.layout_frame.set",
    "EditorTools.locate_unassigned": "contour.locate_unassigned",
    "EditorTools.measure": "measure.contours",
    "EditorTools.mouse_close": "contour.close.mouse",
    "EditorTools.mouse_join": "contour.join.mouse",
    "EditorTools.mouse_trim": "contour.trim.mouse",
    "EditorTools.offset": "contour.offset",
    "EditorTools.polar": "transform.polar_array",
    "EditorTools.remove_layer": "layer.delete_empty",
    "EditorTools.set_roles": "contour.set_roles",
    "EditorTools.set_style": "layer.entity_style",
    "WorkbenchWindow._cancel_pick_or_clear": "selection.cancel_or_clear",
    "WorkbenchWindow._toggle_inspector": "view.inspector",
    "WorkbenchWindow.reset_workspace_layout": "view.workspace_reset",
    "WorkbenchWindow.add_circle": "draw.circle.form",
    "WorkbenchWindow.add_line": "draw.line.form",
    "WorkbenchWindow.add_rectangle": "draw.rectangle.form",
    "WorkbenchWindow.add_rounded_rectangle": "draw.rounded_rectangle",
    "WorkbenchWindow.align_selection": "transform.align",
    "WorkbenchWindow.array_selection": "transform.array",
    "WorkbenchWindow.copy_selection": "transform.copy",
    "WorkbenchWindow.delete_saved_cam_operation": "cam.operation_delete",
    "WorkbenchWindow.export": "file.export_dxf",
    "WorkbenchWindow.import_dxf": "file.import_dxf",
    "WorkbenchWindow.import_jdp": "file.import_jdp",
    "WorkbenchWindow.import_jdp_design_only": "file.import_jdp_design",
    "WorkbenchWindow.import_jdp_height_grid": "file.jdp_height_grid_import",
    "WorkbenchWindow.inspect_eng_block_motion": "file.eng_block_motion",
    "WorkbenchWindow.inspect_eng_reference": "file.eng_reference",
    "WorkbenchWindow.inspect_height_grids": "file.grid_inspect",
    "WorkbenchWindow.inspect_jdp_sections": "file.jdp_sections",
    "WorkbenchWindow.mirror_selection": "transform.mirror",
    "WorkbenchWindow.move": "transform.move",
    "WorkbenchWindow.new_project": "file.new",
    "WorkbenchWindow.open_cam_preview": "cam.contour_preview",
    "WorkbenchWindow.open_cam_reorder": "cam.operation_reorder",
    "WorkbenchWindow.open_project": "file.open",
    "WorkbenchWindow.open_saved_cam_preview": "cam.saved_operation",
    "WorkbenchWindow.open_trace_image": "file.image_trace",
    "WorkbenchWindow.preflight_dxf": "file.preflight_dxf",
    "WorkbenchWindow.preflight_jdp": "file.preflight_jdp",
    "WorkbenchWindow.rotate_selection": "transform.rotate",
    "WorkbenchWindow.save": "file.save",
    "WorkbenchWindow.save_as": "file.save_as",
    "WorkbenchWindow.scale_selection": "transform.scale",
    "WorkbenchWindow.show_command_catalog": "view.catalog",
}


def tag_entry(entry_id, callback):
    """Attach identity to an existing anonymous action callback; do not wrap or execute it."""
    callback._catalog_entry_id = entry_id
    return callback


def bind_action(action, callback):
    key = getattr(callback, "_catalog_entry_id", None) or _BOUND_ENTRIES.get(
        getattr(callback, "__qualname__", ""))
    if key is not None:
        action.setProperty("catalogEntryId", key)
        action.setProperty("catalogCommandId", logical_id(key))


def _entry_paths(window, actions):
    from PySide6.QtWidgets import QToolButton

    menus = {action: [] for action in actions}
    bars = {action: [] for action in actions}

    def visit(menu, path):
        for action in menu.actions():
            if action.isSeparator():
                continue
            if child := action.menu():
                visit(child, (*path, child.title()))
            elif action in menus:
                menus[action].append(" / ".join((*path, action.text())))

    for item in window.menuBar().actions():
        if menu := item.menu():
            visit(menu, (menu.title(),))
    for button in window.findChildren(QToolButton):
        if (action := button.defaultAction()) in bars:
            bars[action].append("顶部快捷栏 / " + action.text())
        if button.objectName() == "commandTab" and (menu := button.menu()):
            for action in menu.actions():
                if action in bars:
                    bars[action].append("顶部 / " + button.text() + " / " + action.text())
    return menus, bars


def shortcut_bindings(window):
    """One declaration per real QAction and portable key, not per visible entrance."""
    from PySide6.QtGui import QKeySequence

    bindings = {}
    for action in window.actions():
        keys = {seq.toString(QKeySequence.SequenceFormat.PortableText)
                for seq in action.shortcuts() if not seq.isEmpty()}
        for key in sorted(keys):
            bindings.setdefault(key, []).append(action)
    return bindings


def shortcut_conflict(window, key, actions):
    """Report both stable identities and navigable locations, even if names collide."""
    menus, bars = _entry_paths(window, actions)
    owners = []
    for action in actions:
        entry = action.property("catalogEntryId") or "未登记"
        places = "；".join(menus[action] + bars[action]) or action.text()
        owners.append(f"{entry}（{places}）")
    return f"{key}: " + " / ".join(owners)


def _unmapped(key, effect, peers):
    if peers:
        return "MCP_BINDING_UNAVAILABLE"
    if key in {"file.new", "selection.all", "selection.cancel_or_clear"}:
        return "DESKTOP_ONLY"
    if key.startswith("file.") or effect == "file":
        return "LOCAL_FILE_OR_DIALOG"
    if effect in {"read", "view"} and key.startswith("view."):
        return "VIEW_ONLY"
    if effect == "workflow":
        return "COMPOSITE_WORKFLOW"
    return "NO_DIRECT_EQUIVALENT"


def snapshot(window):
    """Return fresh JSON-compatible descriptions, never QActions, callable objects or customer fields."""
    from PySide6.QtGui import QKeySequence

    from .catalog_bridge import registered_catalog_tools
    from .commands import PUBLIC_TOOLS, TRACE_TOOLS
    from .trace_session import TraceSession

    tools = registered_catalog_tools(window.workspace)
    actions = window.actions()
    menus, bars = _entry_paths(window, actions)
    definitions = dict(ROWS)
    handlers = {
        name for _, row in ROWS for name in row[2]
        if callable(getattr(TraceSession if name in TRACE_TOOLS else type(window.commands), name, None))
    }
    registered = {name for name, tool in tools.items() if tool.registered}
    issues = definition_issues(ROWS, handlers, registered, PUBLIC_TOOLS)
    ctx = _Context(window)
    entries, groups = {}, {}
    for action in actions:
        key = action.property("catalogEntryId")
        if key not in definitions:
            issues.append(_problem("UNDECLARED_ENTRY", f"{key or '?'}: {action.text()}"))
            continue
        if key in entries:
            issues.append(_problem("DUPLICATE_ENTRY_ID", f"{key}: {entries[key]['title']} / {action.text()}"))
            continue
        canonical = logical_id(key)
        if action.property("catalogCommandId") != canonical:
            issues.append(_problem("COMMAND_ID_MISMATCH", key))
        effect, rule, methods, peers, params = definitions[key]
        reason = _reason(key, rule, ctx)
        if not reason and not action.isEnabled():
            reason = "ACTION_DISABLED"
        keys = [seq.toString(QKeySequence.SequenceFormat.PortableText) for seq in action.shortcuts() if not seq.isEmpty()]
        paired = [name for name in peers if name in methods and name in handlers and name in tools
                  and tools[name].admitted and name not in _DESKTOP_INTERNAL and not _local_only(key)]
        groups.setdefault(canonical, []).append(key)
        entries[key] = {
            "entry_id": key, "command_id": canonical, "title": action.text(),
            "category": canonical.partition(".")[0], "menu_paths": list(menus[action]),
            "toolbar_paths": list(bars[action]), "shortcuts": keys,
            "parameters": [{"name": name, "unit": unit} for name, unit in params],
            "effect": effect, "requirement": rule, "qt_enabled": action.isEnabled(),
            "availability": {"state": "blocked" if reason else "ready", "code": reason,
                             "reason": _DENIALS.get(reason, "")},
            "business": list(methods), "mcp": paired,
            "mcp_reason": "" if paired else _unmapped(key, effect, peers),
        }
    for seq, actions in shortcut_bindings(window).items():
        if len(actions) > 1:
            issues.append(_problem("DUPLICATE_SHORTCUT", shortcut_conflict(window, seq, actions)))
    for name, tool in tools.items():
        if tool.registered and name in _DESKTOP_INTERNAL:
            issues.append(_problem("FORBIDDEN_MCP", f"{name}: 桌面内部或设备动作不应登记为公开工具"))
        if not tool.admitted:
            issues.append(_problem("BRIDGE_DISAGREEMENT", f"{name}: {tool.reason}"))
    # Do not claim an unmapped tool is absent when it can be used as a stage of a local workflow.
    mcp = {name: {**asdict(tool), "policy_conflict": name in _DESKTOP_INTERNAL and tool.registered,
                  "desktop_entries": [], "desktop_business_steps": []}
           for name, tool in tools.items()}
    for key, row in entries.items():
        for name in row["mcp"]:
            mcp[name]["desktop_entries"].append(key)
        for name in row["business"]:
            if name in mcp:
                mcp[name]["desktop_business_steps"].append(key)
    return {"schema_version": 1, "commands": groups, "desktop": entries, "mcp_tools": mcp, "problems": issues}
