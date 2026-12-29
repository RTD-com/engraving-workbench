"""Read-only inventory of existing MCP tool declarations (A-101).

Registration metadata is shared with the real server. It is not a connected
client, an execution interface, a permission grant, or proof that a workspace
or particular document can satisfy a tool's inputs. No tool body is called.
"""

from dataclasses import dataclass
from inspect import Parameter, formatannotation, signature
from pathlib import Path


# Effects are an audited, explicit classification of tool semantics, not a
# privilege table. New/unclassified tools remain "unknown"; never infer that a
# tool is read-only from its spelling. Preview can create a temporary ticket,
# but does not commit an edit. Workflow can preview OR commit, or start a job.
# File includes writes inside the existing workspace guard; save-as additionally
# updates the current project's saved-state/path. All executable validation and
# permission checks remain in the original bridge/dispatcher.
_EFFECT_GROUPS = {
    'preview': frozenset({
        'apply_image_trace', 'preview_sheet_restore', 'preview_sheet_role_resolution', 'preview_industry_circles', 'preview_artwork_library', 'preview_design_dimension', 'preview_design_paint', 'preview_path_text', 'preview_editable_text', 'preview_design_repair', 'preview_node_edit', 'preview_jdp_height_grid_import', 'preview_height_grid_design_datum', 'preview_relief_finishing',
        'preview_relief_finishing_ball_end', 'preview_relief_finishing_l_boundary',
        'preview_relief_finishing_rectangular_keepout', 'preview_relief_process',
        'preview_relief_process_two_tools', 'preview_relief_process_rough_ball_finish',
        'preview_relief_process_l_boundary', 'preview_relief_process_rectangular_keepout',
        'cam_refresh_relief_process_preview', 'cam_refresh_relief_process_l_boundary_preview',
        'cam_refresh_relief_process_rectangular_keepout_preview',
        'cam_refresh_relief_process_two_tools_preview',
        'cam_refresh_relief_process_rough_ball_finish_preview', 'relief_preview', 'relief_level_preview',
        'relief_level_batch', 'preview_edit_transaction', 'preview_r12_contour_role_edit',
        'preview_drawing_batch', 'preview_chinese_drawing_task',
        'prepare_chinese_drawing_rectangle_profile', 'preview_chinese_drawing_rectangle_profile',
        'preview_chinese_edit_task', 'prepare_chinese_edit_engraving_pair',
        'preview_chinese_edit_engraving_pair', 'preview_chinese_edit_dxf', 'preview_chinese_drawing_dxf',
        'preview_rounded_board_holes_then_profile', 'preview_rounded_board_engrave_then_profile',
        'preview_capsule_plate_engrave_then_profile', 'preview_capsule_plate_multiline_then_profile',
        'preview_capsule_plate_polyline_then_profile', 'preview_capsule_plate_semicircle_then_profile',
        'preview_capsule_plate_line_arc_then_profile', 'preview_capsule_plate_by_role_layers',
        'preview_capsule_plate_batch_by_role_layers', 'preview_engraving_intent',
        'preview_engraving_region_toolpath', 'preview_engraving_recipe_toolpath',
        'prepare_engraving_recipe_pair', 'capture_engraving_recipe_pair_preset',
        'rebind_engraving_recipe_pair_preset', 'rebind_project_recipe_pair_draft',
        'preview_engraving_recipe_pair', 'preview_contour_repair', 'cam_preview',
        'preview_design_toolpath', 'preview_r12_trace_toolpath', 'preview_capsule_contour_toolpath',
        'preview_rectangle_contour_toolpath', 'preview_convex_line_contour_toolpath',
        'preview_convex_line_region_toolpath', 'preview_multispan_line_region_toolpath',
        'preview_slanted_line_region_toolpath', 'preview_convex_line_round_island_toolpath',
        'preview_machining_setup', 'cam_refresh_preview',
    }),
    'document': frozenset({
        'import_dxf', 'open_project', 'import_jdp_design_only', 'import_jdp_height_grid',
        'confirm_jdp_height_grid_import', 'import_gray_height_grid', 'confirm_height_grid_design_datum',
        'cam_commit_relief_process', 'cam_refresh_relief_process_commit',
        'cam_commit_relief_process_l_boundary', 'cam_refresh_relief_process_l_boundary_commit',
        'cam_commit_relief_process_rectangular_keepout',
        'cam_refresh_relief_process_rectangular_keepout_commit', 'cam_commit_relief_process_two_tools',
        'cam_refresh_relief_process_two_tools_commit', 'cam_commit_relief_process_rough_ball_finish',
        'cam_refresh_relief_process_rough_ball_finish_commit', 'import_jdp', 'confirm_edit_transaction',
        'confirm_drawing_batch', 'confirm_chinese_drawing_task', 'confirm_chinese_edit_task',
        'confirm_chinese_edit_engraving_pair_plan', 'create_drawing_group', 'rename_drawing_group',
        'ungroup_drawing_group', 'create_line', 'create_circle', 'create_arc', 'create_polygon',
        'store_project_recipe_pair_draft', 'remove_project_recipe_pair_draft',
        'confirm_project_recipe_pair_plan', 'remove_project_recipe_pair_plan',
        'confirm_project_mixed_recipe_pair_plan', 'remove_project_mixed_recipe_pair_plan',
        'confirm_project_split_convex_recipe_pair_plan', 'remove_project_split_convex_recipe_pair_plan',
        'confirm_contour_repair', 'set_contour_roles', 'cam_commit', 'confirm_project_r12_trace_plan',
        'remove_project_r12_trace_plan', 'confirm_project_capsule_contour_plan',
        'remove_project_capsule_contour_plan', 'confirm_project_convex_line_contour_plan',
        'remove_project_convex_line_contour_plan', 'confirm_project_rectangle_contour_plan',
        'remove_project_rectangle_contour_plan', 'commit_machining_setup', 'cam_reorder',
        'cam_set_enabled', 'cam_delete', 'cam_refresh_commit', 'create_layer', 'update_layer',
        'delete_layer', 'set_entity_style', 'move_entities', 'copy_entities', 'rotate_entities',
        'mirror_entities', 'scale_entities', 'align_entities', 'array_rectangular', 'array_polar',
        'distribute_entities', 'undo', 'redo',
    }),
    'file': frozenset({
        'relief_export_obj', 'relief_crop_png', 'relief_export_level_dxf', 'relief_export_batch_dxf',
        'confirm_chinese_edit_dxf', 'confirm_chinese_drawing_dxf', 'save_paired_plaque_setup',
        'save_paired_plaque_check', 'cam_export_audit_json', 'save_mixed_trace_v_groove_width_plan',
        'save_mixed_trace_depth_recipe', 'save_part_measurement_report', 'save_project_as', 'export_dxf',
    }),
    'workflow': frozenset({
        'edit_height_grid', 'edit_entity_geometry', 'construct_line', 'construct_arc',
        'create_rounded_rectangle', 'create_capsule_outline', 'create_capsule_mounting_plate',
        'resize_capsule_mounting_outline', 'move_capsule_mounting_holes', 'create_polyline',
        'create_polyline_from_segments', 'create_spline', 'create_double_line', 'join_contours',
        'close_contour', 'edit_node', 'break_contour', 'explode_contours', 'trim_contour',
        'extend_contour', 'edit_corner', 'offset_contours', 'boolean_contours', 'create_text_outlines',
        'create_arc_text_outlines', 'start_image_trace',
    }),
    'selection': frozenset({
        'confirm_selection_candidates', 'select_drawing_group',
    }),
    'read': frozenset({
        'get_document', 'get_bridge_status', 'review_file_exchange', 'preflight_dxf', 'inspect_r12_source_index', 'preflight_jdp',
        'inspect_jdp_layer_blockers', 'inspect_jdp_curve_record', 'inspect_project_jdp_sources',
        'inspect_jdp_sections', 'inspect_eng_reference', 'inspect_eng_block_motion',
        'inspect_jdp_relief_grid', 'inspect_jdp_reference_path', 'inspect_jdp_relief_sources',
        'list_height_grids', 'get_height_grid', 'cam_read_relief_process',
        'cam_read_relief_process_l_boundary', 'cam_read_relief_process_rectangular_keepout',
        'cam_read_relief_process_two_tools', 'cam_read_relief_process_rough_ball_finish',
        'inspect_relief_playback', 'inspect_relief_playback_explicit_points',
        'read_relief_playback_explicit_points_frame', 'inspect_relief_playback_l_boundary',
        'read_relief_playback_l_boundary_frame', 'inspect_relief_playback_rectangular_keepout',
        'read_relief_playback_rectangular_keepout_frame', 'inspect_relief_playback_two_tools',
        'read_relief_playback_two_tools_frame', 'inspect_relief_rough_ball_finish_allowance',
        'inspect_relief_playback_rough_ball_finish', 'read_relief_playback_rough_ball_finish_frame',
        'read_relief_playback_frame', 'inspect_planar_playback', 'inspect_planar_playback_cells',
        'inspect_planar_playback_cell_union', 'read_planar_playback_frame', 'height_grid_section',
        'view_height_grid', 'compare_jdp_dxf_primitive', 'compare_jdp_dxf_arc',
        'compare_jdp_dxf_rounded_rectangle', 'compare_jdp_dxf_open_line_arc_chain',
        'compare_jdp_dxf_extended_open_chain', 'compare_jdp_dxf_two_arc_open_chain',
        'inspect_rounded_reference_evidence', 'verify_rounded_reference_toolpath',
        'verify_open_chain_source_audit', 'verify_extended_trace_offline_audit',
        'verify_extended_trace_offline_depth_schedule', 'verify_two_arc_trace_offline_audit',
        'verify_extended_trace_source_handoff', 'verify_two_arc_trace_source_handoff', 'relief_section',
        'relief_measure', 'relief_level_paths', 'get_selection', 'query_selection_candidates', 'validate_edit_intent',
        'read_selection_candidates', 'read_drawing_batch_result', 'read_chinese_drawing_result',
        'resolve_chinese_edit_task', 'read_chinese_edit_result', 'read_chinese_edit_dxf',
        'read_chinese_drawing_dxf', 'list_entities', 'get_entity', 'list_drawing_groups',
        'get_drawing_group', 'measure_bounds', 'check_capsule_mounting_clearance',
        'verify_capsule_plate_offline_audit', 'inspect_saved_paired_plaque_setup',
        'verify_saved_paired_plaque_check', 'render_paired_plaque_setup_review',
        'render_capsule_plate_layer_review', 'verify_capsule_plate_layer_handoff',
        'verify_capsule_semicircle_handoff', 'inspect_contours', 'review_sheet_inventory', 'list_industry_routes', 'list_artwork_library', 'review_paper_preview', 'review_design_measurement', 'list_design_dimensions', 'review_design_region', 'inspect_engraving_region',
        'inspect_engraving_orthogonal_channels', 'inspect_engraving_linear_island_clearance',
        'inspect_engraving_round_island_clearance', 'inspect_engraving_region_recipe',
        'inspect_engraving_region_preview_points', 'inspect_engraving_region_preview_cells',
        'inspect_engraving_region_preview_cell_union', 'inspect_engraving_recipe',
        'inspect_project_recipe_pair_draft', 'inspect_project_recipe_pair_plan',
        'read_project_recipe_pair_plan', 'inspect_project_mixed_recipe_pair_plan',
        'read_project_mixed_recipe_pair_plan', 'inspect_project_mixed_recipe_pair_plan_points',
        'inspect_project_split_convex_recipe_pair_plan', 'read_project_split_convex_recipe_pair_plan',
        'inspect_project_split_convex_recipe_pair_plan_points',
        'inspect_engraving_split_convex_recipe_pair_points',
        'inspect_engraving_recipe_pair_eng_requirements', 'list_contour_roles', 'review_r12_contour_roles',
        'cam_inspect', 'cam_audit', 'cam_verify_audit_json', 'cam_get', 'cam_list',
        'check_part_measurements', 'inspect_line_engraving_depth_profile',
        'inspect_polyline_engraving_depth_profile', 'inspect_arc_engraving_depth_profile',
        'inspect_mixed_trace_engraving_depth_profile', 'inspect_extended_mixed_trace_depth_profile',
        'inspect_two_arc_trace_depth_profile', 'render_mixed_trace_engraving_depth_review',
        'inspect_mixed_trace_v_groove_width', 'inspect_mixed_trace_v_groove_target_width',
        'check_mixed_trace_v_groove_width_targets', 'check_mixed_trace_v_groove_width_span',
        'check_mixed_trace_v_groove_width_batch', 'inspect_saved_mixed_trace_v_groove_width_plan',
        'inspect_saved_mixed_trace_depth_recipe', 'verify_part_measurement_report',
        'inspect_project_r12_trace_plan', 'read_project_r12_trace_plan',
        'inspect_project_r12_trace_plan_points', 'inspect_convex_line_round_island_preview_points',
        'inspect_project_capsule_contour_plan', 'read_project_capsule_contour_plan',
        'inspect_project_capsule_contour_plan_points', 'inspect_project_convex_line_contour_plan',
        'read_project_convex_line_contour_plan', 'inspect_project_rectangle_contour_plan',
        'read_project_rectangle_contour_plan', 'inspect_project_rectangle_contour_plan_points',
        'inspect_toolpath_model', 'read_toolpath_model_steps', 'inspect_ordered_offline_job',
        'read_ordered_offline_job_steps', 'inspect_ordered_offline_job_eng_requirements',
        'inspect_project_split_convex_recipe_pair_eng_requirements',
        'inspect_relief_process_rough_ball_finish_eng_requirements', 'inspect_eng_write_preflight',
        'read_eng_write_preflight_steps', 'compare_eng_reference', 'read_eng_comparison_rows',
        'compare_eng_reference_to_project_r12_trace_plan', 'read_project_r12_trace_eng_comparison_rows',
        'compare_eng_reference_to_ordered_job', 'read_ordered_job_eng_comparison_rows',
        'compare_eng_reference_to_split_convex_recipe_pair',
        'read_split_convex_recipe_pair_eng_comparison_rows',
        'compare_eng_reference_to_relief_process_rough_ball_finish',
        'read_rough_ball_relief_eng_comparison_rows', 'get_machining_setup', 'cam_check_setup',
        'list_layers', 'measure_geometry', 'snap_point', 'check_layout_frame', 'get_image_trace',
    }),
}


@dataclass(frozen=True)
class ParameterInfo:
    name: str
    annotation: str
    required: bool
    unit: str | None = None


@dataclass(frozen=True)
class ToolInfo:
    name: str
    parameters: tuple[ParameterInfo, ...]
    effect: str
    description: str
    strict: bool
    registered: bool
    admitted: bool
    reason: str | None = None


def _parameter_unit(name: str) -> str | None:
    """Only standardized explicit unit-bearing field spellings are interpreted."""
    if name == "vertices_mm":
        return "mm (XY); bulge dimensionless"
    if name == "factor":
        return "ratio"
    for suffix, unit in (("_mm_per_min", "mm/min"), ("_mm2", "mm²"),
                         ("_mm3", "mm³"), ("_mm", "mm"), ("_deg", "deg"),
                         ("_px", "px"), ("_rpm", "rpm")):
        if name.endswith(suffix):
            return unit
    # Composite specs and fields without explicit units retain the exact
    # annotation and declaration docstring, rather than guessing a unit.
    return None


def _declared_effect(name: str) -> str:
    for effect, names in _EFFECT_GROUPS.items():
        if name in names:
            return effect
    return "unknown"


class _RegistrationCatalog:
    """Decorator sink used by the same registration block as make_server()."""

    def __init__(self):
        self.entries = {}

    def _record(self, function, *, strict: bool):
        name = function.__name__
        if name in self.entries:
            raise ValueError(f"duplicate MCP tool declaration: {name}")
        parameters = tuple(
            ParameterInfo(
                p.name,
                "" if p.annotation is Parameter.empty else formatannotation(p.annotation),
                p.default is Parameter.empty,
                _parameter_unit(p.name),
            )
            for p in signature(function).parameters.values()
        )
        self.entries[name] = (parameters, function.__doc__ or "", strict)
        return function

    def tool(self, *, structured_output: bool):
        # Match the only generic decorator currently used by actual registration.
        # Other registration styles must be accounted for explicitly.
        if not structured_output:
            raise ValueError("unsupported MCP declaration style")
        return lambda function: self._record(function, strict=False)

    def strict_tool(self, function):
        return self._record(function, strict=True)


def registered_catalog_tools(workspace: Path) -> dict[str, ToolInfo]:
    """Collect declarations and report dispatcher alignment without calling tools.

    Both unallowlisted registrations and allowlisted names lacking registration
    are reported (admitted=False). The same registration block is used by the
    runtime server, but live client discovery is a separate check. In particular
    TRACE_TOOLS retain their existing per-session availability guards.
    """
    # Import lazily so catalog callers need not initialize the MCP layer during
    # the desktop's startup. The collector creates no server or IPC objects.
    from .commands import Commands, PUBLIC_TOOLS, TRACE_TOOLS
    from .mcp_bridge import _register_tools
    from .trace_session import TraceSession

    catalog = _RegistrationCatalog()
    _register_tools(catalog, workspace)
    result = {}
    for name in sorted(set(catalog.entries) | PUBLIC_TOOLS):
        registered = name in catalog.entries
        parameters, description, strict = catalog.entries.get(name, ((), "", False))
        target = TraceSession if name in TRACE_TOOLS else Commands
        reason = None
        if not registered:
            reason = "not_registered"
        elif name not in PUBLIC_TOOLS:
            reason = "not_public"
        elif not callable(getattr(target, name, None)):
            reason = "missing_handler"
        result[name] = ToolInfo(
            name, parameters, _declared_effect(name), description, strict,
            registered, reason is None, reason,
        )
    return result
