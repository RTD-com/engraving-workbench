"""Descriptive desktop editing entries; no dispatch or permissions are defined here.

Each row describes the existing operation, not a new executable command.
Parameter units refer to model coordinates; mode-dependent input is identified as such.
For paired preview/confirm tools, both stages must retain their existing guards.
"""

_REPAIR = ("preview_contour_repair", "confirm_contour_repair")
_JOIN = (("entity_ids", "id[]"), ("tolerance_mm", "mm"), ("allow_close", "bool"))
_TRIM = (("entity_id", "id"), ("boundary_ids", "id[]"), ("point_mm", "mm"))
_CLOSE = (("entity_id", "id"),)
_ARC = (("start_mm", "mm"), ("through_mm", "mm"), ("end_mm", "mm"), ("layer", "name"))
_POLYLINE = (("vertices_mm", "xy:mm; bulge:ratio"), ("closed", "bool"), ("layer", "name"))
_TEXT = (("text", "text"), ("font_family", "name"), ("height_mm", "mm"),
         ("letter_spacing_mm", "mm"), ("alignment", "enum"), ("layer", "name"))

# entry ID -> (effect, requirement, existing Commands methods, optional MCP peers, parameters)
EDITING: dict[str, tuple[str, str, tuple[str, ...], tuple[str, ...], tuple[tuple[str, str], ...]]] = {
    "draw.points.mouse": (
        "workflow", "active_layer", ("preview_drawing_batch", "confirm_drawing_batch"),
        ("preview_drawing_batch", "confirm_drawing_batch"), (("positions_mm", "picked mm[]"),)),
    "draw.native_spline": (
        "workflow", "active_layer", ("preview_drawing_batch", "confirm_drawing_batch"),
        ("preview_drawing_batch", "confirm_drawing_batch"), (("items", "fit anchors:mm; optional tangent directions"),)),
    "draw.native_chain": (
        "workflow", "active_layer", ("preview_drawing_batch", "confirm_drawing_batch"),
        ("preview_drawing_batch", "confirm_drawing_batch"), (("items", "ordered line/arc/cubic; anchors and handles:mm; explicit closure"),)),
    "draw.basic": (
        "workflow", "active_layer", ("preview_drawing_batch", "confirm_drawing_batch"),
        ("preview_drawing_batch", "confirm_drawing_batch"), (("items", "mode-specific:mm/count/side"),)),
    "draw.constrained_line": (
        "document", "active_layer", ("construct_line",), ("construct_line",),
        (("spec", "mode-specific:mm/deg/id"), ("solution", "index"), ("layer", "name"))),
    "draw.segmented_polyline": (
        "document", "active_layer", ("create_polyline_from_segments",), ("create_polyline_from_segments",),
        (("start_mm", "mm"), ("segments", "mode-specific:mm/deg"), ("closed", "bool"),
         ("smooth", "bool"), ("auto_connect", "bool"), ("layer", "name"))),
    "draw.constrained_arc": (
        "document", "active_layer", ("construct_arc",), ("construct_arc",),
        (("spec", "mode-specific:mm/deg/id"), ("solution", "index"), ("layer", "name"))),
    "draw.spline": (
        "document", "active_layer", ("create_spline",), ("create_spline",),
        (("points_mm", "mm"), ("closed", "bool"), ("start_tangent_mm", "mm"),
         ("end_tangent_mm", "mm"), ("layer", "name"))),
    "draw.double_line": (
        "document", "active_layer", ("create_double_line",), ("create_double_line",),
        (("points_mm", "mm"), ("width_mm", "mm"), ("layer", "name"), ("group_name", "optional name"))),
    "draw.arc.form": ("document", "active_layer", ("create_arc",), ("create_arc",), _ARC),
    "draw.arc.mouse": ("document", "active_layer", ("create_arc",), ("create_arc",), _ARC),
    "draw.polyline.mouse": ("document", "active_layer", ("create_polyline",), ("create_polyline",), _POLYLINE),
    "draw.polyline.form": ("document", "active_layer", ("create_polyline",), ("create_polyline",), _POLYLINE),
    "draw.closed_polyline.mouse": ("document", "active_layer", ("create_polyline",), ("create_polyline",), _POLYLINE),
    "draw.polygon": (
        "document", "active_layer", ("create_polygon",), ("create_polygon",),
        (("center_mm", "mm"), ("radius_mm", "mm"), ("sides", "count"), ("angle_deg", "deg"), ("layer", "name"))),
    "draw.text_outline": (
        "document", "active_layer", ("create_text_outlines",), ("create_text_outlines",),
        _TEXT + (("baseline_mm", "mm"),)),
    "draw.arc_text": (
        "document", "selected_arc_active_layer", ("create_arc_text_outlines",), ("create_arc_text_outlines",),
        _TEXT + (("arc_entity_id", "id"), ("reverse", "bool"))),
    "contour.join.form": ("workflow", "two_edit", _REPAIR, _REPAIR, _JOIN),
    "contour.join.mouse": ("workflow", "pick_geometry", _REPAIR, _REPAIR, _JOIN),
    "contour.close.form": ("document", "single_edit", ("close_contour",), ("close_contour",), _CLOSE),
    "contour.close.mouse": ("document", "pick_geometry", ("close_contour",), ("close_contour",), _CLOSE),
    "contour.inspect": (
        "read", "geometry", ("inspect_contours",), ("inspect_contours",),
        (("entity_ids", "id[]"), ("tolerance_mm", "mm"), ("issue_offset", "index"))),
    # Present on main. Actual menu construction determines whether this entry exists in a checkout.
    "contour.locate_unassigned": (
        "selection", "geometry", ("list_contour_roles", "select_entities"), (),
        (("entity_id", "id"),)),
    "contour.set_roles": (
        "document", "edit_selection", ("set_contour_roles",), ("set_contour_roles",),
        (("assignments", "id/role[]"),)),
    "transform.layout.review": ("workflow", "edit_selection", ("preview_design_repair",), ("preview_design_repair",),
        (("entity_ids", "ordered current selection"), ("selection_epoch", "index"),
         ("specification", "layout: mode / reference / axis / mm"))),
    "transform.design.review": ("workflow","edit_selection",("preview_design_repair",),("preview_design_repair",),
        (("entity_ids","id[]"),("selection_epoch","index"),("specification","object"))),
    "region.design.review": ("read", "selection", ("review_design_region",), ("review_design_region",),
        (("entity_ids","id[]"), ("selection_epoch","index"))),
    "region.design.boolean": ("workflow", "cut_selection", ("preview_design_repair",), ("preview_design_repair",),
        (("entity_ids","id[]"), ("selection_epoch","index"), ("specification","object"))),
    "contour.design.repair": ("workflow","selection",("preview_design_repair",),("preview_design_repair",),
                              (("entity_ids","ordered current selection"),("specification","mm/mode"))),
    "contour.design.review": ("workflow","selection",("preview_design_repair",),(),
                              (("repair_preview_id","local current proposal"),)),
    "node.native.edit": ("workflow", "single_or_pair_edit", ("preview_node_edit",), ("preview_node_edit",),
                         (("entity_ids","ordered current selection"),("specification","native node edit"))),
    "node.native.review": ("workflow", "single_or_pair_edit", ("preview_node_edit",), (),
                           (("node_preview_id","local attached proposal"),)),
    "contour.edit_node": (
        "document", "single_edit", ("edit_node",), ("edit_node",),
        (("entity_id", "id"), ("operation", "enum"), ("index", "index"), ("point_mm", "mm"))),
    "contour.break": (
        "document", "single_edit", ("break_contour",), ("break_contour",),
        (("entity_id", "id"), ("point_mm", "mm"))),
    "contour.explode": (
        "document", "edit_selection", ("explode_contours",), ("explode_contours",), (("entity_ids", "id[]"),)),
    "contour.trim.form": ("workflow", "cut_selection", _REPAIR, _REPAIR, _TRIM),
    "contour.trim.mouse": ("workflow", "pick_geometry", _REPAIR, _REPAIR, _TRIM),
    "contour.extend": (
        "document", "cut_selection", ("extend_contour",), ("extend_contour",),
        (("entity_id", "id"), ("boundary_ids", "id[]"), ("endpoint", "start/end"))),
    "contour.fillet": (
        "document", "single_or_pair_edit", ("edit_corner",), ("edit_corner",),
        (("first_id", "id"), ("second_id", "id"), ("point_mm", "mm"), ("radius_mm", "mm"))),
    "contour.chamfer": (
        "document", "single_or_pair_edit", ("edit_corner",), ("edit_corner",),
        (("first_id", "id"), ("second_id", "id"), ("point_mm", "mm"), ("distances_mm", "mm"))),
    "contour.offset": (
        "workflow", "edit_selection", _REPAIR, _REPAIR,
        (("entity_ids", "id[]"), ("distance_mm", "mm"), ("side", "enum"), ("side_point_mm", "mm"),
         ("join", "enum"), ("keep_original", "bool"))),
    "contour.boolean": (
        "document", "cut_selection", ("boolean_contours",), ("boolean_contours",),
        (("subject_ids", "id[]"), ("tool_ids", "id[]"), ("operation", "enum"), ("keep_original", "bool"))),
    "edit.geometry": (
        "document", "single_edit", ("edit_entity_geometry",), ("edit_entity_geometry",),
        (("entity_id", "id"), ("geometry", "type-specific:mm/deg/bulge"))),
    "group.create": (
        "document", "edit_selection", ("create_drawing_group",), ("create_drawing_group",),
        (("name", "text"), ("entity_ids", "id[]"), ("parent_id", "id"))),
    "group.select": (
        "selection", "group", ("select_drawing_group",), ("select_drawing_group",), (("group_id", "id"),)),
    "group.rename": (
        "document", "group", ("rename_drawing_group",), ("rename_drawing_group",),
        (("group_id", "id"), ("name", "text"))),
    "group.ungroup": (
        "document", "group", ("ungroup_drawing_group",), ("ungroup_drawing_group",), (("group_id", "id"),)),
    "layer.create": (
        "document", "none", ("create_layer",), ("create_layer",), (("name", "text"), ("color", "ACI"))),
    "layer.attributes": (
        "document", "none", ("update_layer",), ("update_layer",),
        (("name", "text"), ("new_name", "text"), ("color", "ACI"), ("off", "bool"), ("frozen", "bool"),
         ("locked", "bool"))),
    "layer.delete_empty": (
        "document", "empty_layer", ("delete_layer",), ("delete_layer",), (("name", "text"),)),
    "layer.entity_style": (
        "document", "edit_selection", ("set_entity_style",), ("set_entity_style",),
        (("entity_ids", "id[]"), ("layer", "name"), ("color", "ACI"))),
    "transform.polar_array": (
        "document", "edit_selection", ("array_polar",), ("array_polar",),
        (("entity_ids", "id[]"), ("center_mm", "mm"), ("count", "count"), ("sweep_deg", "deg"),
         ("rotate_items", "bool"))),
    "transform.distribute.x": (
        "document", "three_edit", ("distribute_entities",), ("distribute_entities",),
        (("entity_ids", "id[]"), ("axis", "x"))),
    "transform.distribute.y": (
        "document", "three_edit", ("distribute_entities",), ("distribute_entities",),
        (("entity_ids", "id[]"), ("axis", "y"))),
    "measure.distance": (
        "read", "none", ("measure_geometry",), ("measure_geometry",), (("points_mm", "mm"),)),
    "measure.contours": (
        "read", "geometry", ("measure_geometry",), ("measure_geometry",), (("entity_ids", "id[]"),)),
    "view.layout_frame.set": (
        "view", "none", ("check_layout_frame",), (),
        (("minimum_mm", "mm"), ("maximum_mm", "mm"), ("entity_ids", "id[]"))),
    "view.layout_frame.clear": ("view", "none", (), (), ()),
}


ALIASES = {
    "draw.arc.form": "draw.arc",
    "draw.arc.mouse": "draw.arc",
    "draw.polyline.form": "draw.polyline",
    "draw.polyline.mouse": "draw.polyline",
    "draw.closed_polyline.mouse": "draw.polyline",
    "contour.join.form": "contour.join",
    "contour.join.mouse": "contour.join",
    "contour.close.form": "contour.close",
    "contour.close.mouse": "contour.close",
    "contour.trim.form": "contour.trim",
    "contour.trim.mouse": "contour.trim",
}
