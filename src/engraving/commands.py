"""Shared commands for desktop actions and the local MCP bridge."""

from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from itertools import islice
from math import cos, dist, fsum, radians, sin
from pathlib import Path, PureWindowsPath
from time import monotonic
from typing import TYPE_CHECKING, Callable
from uuid import uuid4

from ezdxf.lldxf.validator import is_valid_layer_name

from .document import (
    CONTOUR_ROLES, MAX_PROJECT_METADATA_ROWS, CamOperation, Document, Drawing, DrawingGroup, Entity, KeepoutReliefOperation, LReliefOperation, Layer, ReliefOperation, RoughBallReliefOperation, SavedMixedRecipePairPlan, SavedSplitConvexRecipePairPlan, TwoToolReliefOperation, WorkbenchError,
)
from .geometry import (
    Arc, Circle, Geometry, Line, Polyline, Vertex, bounds_of, combined_bounds, geometry_dict, geometry_from_dict,
    geometry_type, make_polyline, mirror, number, point, positive_radius, replacement_geometry, rotate, scale_uniform, translate,
    validate_extents,
)
from . import file_exchange, node_workflow, design_repair, editable_text_workflow
from .artwork_workflow import ArtworkCommands
from .path_edit import PathEditCommands
from .process_catalog import CatalogCommands
from .process_tree import JOB_REVIEW, ProcessTreeCommands
from .fixture_setup import FixtureCommands
from .section_relief import SectionReliefCommands
from .art_surface import ArtSurfaceCommands
from .scan_mesh_commands import ScanMeshCommands
from .sculpt_layer_commands import SculptLayerCommands
from .sculpt_handoff import SculptHandoff
from .jdp_design_bundle import JdpDesignBundle
from .basic_surface_commands import BasicSurfaceCommands
from .spatial_curve_commands import SpatialCurveCommands
from .image_height import ImageHeightCommands
from .industry_workflow import IndustryCommands
from .sheet_workflow import SheetCommands
from .editable_text import EditableText
from . import path_text_workflow, design_paint_workflow, dimension_workflow
from . import bridge_diagnostics, geometry_review, handoff_context, operation_impact
from . import arc_constructions, cam, cam_audit, capsule_contour_plan, capsule_contour_probe, capsule_contour_toolpath, chinese_edit_dxf, chinese_edit_task, constructions, contour_diagnostics, contours, drawing_curves, edit_transaction, eng_reference_compare, eng_write_preflight, engraving_intent, engraving_recipe, engraving_recipe_pair_preset, engraving_region, machining_setup, mixed_recipe_pair_plan, mixed_recipe_pair_probe, model_suggestion, ordered_job_review, part_measurements, planar_cell_union, planar_playback, pocket_convex_island, pocket_l_island, pocket_l_perimeter, pocket_mixed_islands, pocket_nested, pocket_rectangular_island, pocket_u_island, rectangle_contour_toolpath, regions, relief_finishing, relief_job, relief_keepout, relief_playback, relief_process, selection_candidates, storage, toolpath_model, toolpath_preview
from . import r12_source_index, r12_trace_plan, r12_trace_probe
from .jdp import JDP_BLOCKER_DEFAULT_PAGE
from .eng_reference import ENG_PAGE
from .jdp_sections import JDP_PAGE_DEFAULT, JDP_PAGE_INDEX, JDP_PAGE_LIMIT
from .height_grid import DESIGN_Z, HEIGHT_GRID_NAME_LIMIT, MAX_HEIGHT_GRIDS, MAX_HEIGHT_SAMPLES
from . import chinese_drawing_rectangle_profile, chinese_drawing_task, drawing_batch, jdp_relief_selection
from . import height_grid_datum, relief_ball_finishing, relief_rough_ball
from . import relief_rectangular_bounds_hint
from . import convex_line_contour_plan, convex_line_contour_toolpath, pocket_split_convex, pocket_split_convex_round_island
from . import chinese_edit_engraving_pair
from . import relief_rough_ball_allowance, relief_rough_ball_playback
from . import recipe_pair_probe, relief_two_tool_playback, relief_two_tools, split_convex_recipe_pair_plan, split_convex_recipe_pair_probe
from . import pocket_multispan, pocket_slanted, pocket_slanted_islands, pocket_split_slanted
from . import rectangle_contour_plan, split_convex_round_island_probe
from .precision import (
    ARRAY_LIMIT, DEFAULT_SNAP_KINDS, SNAP_ORDER, SnapCandidate, alignment_delta, array_copy_count, rectangular_offsets, polar_angles,
    intersection_segments, nearest_intersection, nearest_snap, snap_candidates,
)
from .segments import EPSILON, arc_through, is_closed, segments_of

if TYPE_CHECKING:
    from .trace_session import TraceSession

ENTITY_PAGE_LIMIT = 100
GROUP_MEMBER_LIMIT = 10_000
MAX_SAVED_CAM_OPERATIONS = 100
MAX_R12_ROLE_PROPOSALS = r12_source_index.MAX_ROLE_REVIEW_ROWS
TRACE_TOOLS = {"start_image_trace", "get_image_trace", "apply_image_trace"}
DUAL_FILE_TOOLS = {
    "compare_jdp_dxf_primitive", "compare_jdp_dxf_arc", "compare_jdp_dxf_rounded_rectangle",
    "compare_jdp_dxf_open_line_arc_chain",
}
FILE_TOOLS = DUAL_FILE_TOOLS | {"import_dxf", "preflight_dxf", "import_jdp", "preflight_jdp", "inspect_jdp_layer_blockers", "inspect_jdp_curve_record", "cam_verify_audit_json", "verify_part_measurement_report", "open_project", "save_project_as", "export_dxf", "start_image_trace", "relief_preview", "relief_section", "relief_export_obj", "relief_measure", "relief_crop_png", "relief_level_preview", "relief_level_paths", "relief_export_level_dxf", "relief_level_batch", "relief_export_batch_dxf"}
FILE_TOOLS |= {"inspect_jdp_sections", "import_jdp_design_only", "inspect_jdp_relief_grid",
               "inspect_jdp_reference_path", "inspect_eng_reference", "inspect_eng_block_motion", "import_jdp_height_grid", "import_gray_height_grid", "preview_image_height"}
# Preserve these literal workspace-relative names for their own file checks.
RAW_WORKSPACE_FILE_TOOLS = {
    "preview_jdp_design_bundle",
    "preview_sheet_restore",
    "inspect_jdp_relief_sources", "preview_jdp_height_grid_import", "confirm_jdp_height_grid_import",
    "compare_eng_reference", "read_eng_comparison_rows",
    "compare_eng_reference_to_project_r12_trace_plan", "read_project_r12_trace_eng_comparison_rows",
    "compare_eng_reference_to_ordered_job", "read_ordered_job_eng_comparison_rows",
    "compare_eng_reference_to_split_convex_recipe_pair", "read_split_convex_recipe_pair_eng_comparison_rows",
    "compare_eng_reference_to_relief_process_rough_ball_finish", "read_rough_ball_relief_eng_comparison_rows",
    "preview_chinese_edit_dxf", "confirm_chinese_edit_dxf", "read_chinese_edit_dxf",
    "preview_chinese_drawing_dxf", "confirm_chinese_drawing_dxf", "read_chinese_drawing_dxf",
    "save_mixed_trace_v_groove_width_plan", "inspect_saved_mixed_trace_v_groove_width_plan",
    "verify_extended_trace_offline_audit", "compare_jdp_dxf_extended_open_chain",
    "verify_extended_trace_offline_depth_schedule",
    "verify_extended_trace_source_handoff", "verify_two_arc_trace_source_handoff",
    "compare_jdp_dxf_two_arc_open_chain", "verify_two_arc_trace_offline_audit",
    "verify_capsule_plate_offline_audit", "verify_capsule_semicircle_handoff", "verify_capsule_plate_layer_handoff",
    "save_paired_plaque_setup", "inspect_saved_paired_plaque_setup", "render_paired_plaque_setup_review",
    "save_paired_plaque_check", "verify_saved_paired_plaque_check",
}
FILE_TOOLS |= RAW_WORKSPACE_FILE_TOOLS
PUBLIC_TOOLS = FILE_TOOLS | {
    "preview_sculpt_layers", "preview_sculpt_brush", "inspect_sculpt_layers", "preview_sculpt_deform",
    "preview_sculpt_effect", "inspect_sculpt_section", "inspect_sculpt_properties",
    "inspect_sculpt_handoff", "select_sculpt_handoff", "preview_sculpt_handoff",
    "preview_basic_surface", "inspect_basic_surface", "preview_scan_mesh", "inspect_scan_mesh",
    "inspect_spatial_curve", "preview_spatial_curve",
    "preview_art_surface",
    "preview_section_relief",
    "review_sheet_inventory", "preview_sheet_role_resolution",
    "list_industry_routes", "preview_industry_circles",
    "read_process_review", "read_material_frame", "read_path_edit", "path_edit_catalog", "preview_path_edit",
    "query_process_catalog", "preview_process_catalog",
    "read_fixture_setup", "preview_fixture_setup", "read_process_tree", "preview_process_tree", "read_process_sequence", "read_relief_rough_stock", "read_relief_finish_zones", "read_corner_rest", "read_relief_rest", "read_surface_paths",
    "list_artwork_library", "preview_artwork_library", "review_paper_preview",
    "review_design_region", "review_design_measurement", "list_design_dimensions", "preview_design_dimension", "review_file_exchange", "preview_node_edit", "preview_design_repair", "preview_editable_text", "preview_path_text", "preview_design_paint",
    "inspect_project_jdp_sources",
    "inspect_rounded_reference_evidence", "verify_rounded_reference_toolpath", "verify_open_chain_source_audit",
    "inspect_r12_source_index", "get_document", "get_bridge_status", "get_selection", "get_entity", "list_entities", "measure_bounds", "check_part_measurements",
    "query_selection_candidates", "read_selection_candidates", "confirm_selection_candidates",
    "validate_edit_intent", "preview_edit_transaction", "preview_r12_contour_role_edit", "confirm_edit_transaction",
    "resolve_chinese_edit_task", "preview_chinese_edit_task", "confirm_chinese_edit_task", "read_chinese_edit_result",
    "prepare_chinese_edit_engraving_pair", "preview_chinese_edit_engraving_pair", "confirm_chinese_edit_engraving_pair_plan",
    "list_height_grids", "get_height_grid", "edit_height_grid", "height_grid_section", "view_height_grid",
    "preview_height_grid_design_datum", "confirm_height_grid_design_datum",
    "preview_relief_finishing", "preview_relief_finishing_ball_end", "preview_relief_finishing_l_boundary",
    "preview_relief_finishing_rectangular_keepout",
    "preview_relief_process", "preview_relief_process_l_boundary", "preview_relief_process_rectangular_keepout",
    "preview_relief_process_two_tools", "preview_relief_process_rough_ball_finish",
    "cam_commit_relief_process", "cam_read_relief_process",
    "cam_refresh_relief_process_preview", "cam_refresh_relief_process_commit",
    "cam_commit_relief_process_l_boundary", "cam_read_relief_process_l_boundary",
    "cam_refresh_relief_process_l_boundary_preview", "cam_refresh_relief_process_l_boundary_commit",
    "cam_commit_relief_process_rectangular_keepout", "cam_read_relief_process_rectangular_keepout",
    "cam_refresh_relief_process_rectangular_keepout_preview", "cam_refresh_relief_process_rectangular_keepout_commit",
    "cam_commit_relief_process_two_tools", "cam_read_relief_process_two_tools",
    "cam_refresh_relief_process_two_tools_preview", "cam_refresh_relief_process_two_tools_commit",
    "cam_commit_relief_process_rough_ball_finish", "cam_read_relief_process_rough_ball_finish",
    "cam_refresh_relief_process_rough_ball_finish_preview", "cam_refresh_relief_process_rough_ball_finish_commit",
    "inspect_eng_write_preflight", "read_eng_write_preflight_steps", "inspect_engraving_recipe_pair_eng_requirements",
    "inspect_relief_playback", "read_relief_playback_frame", "inspect_planar_playback", "read_planar_playback_frame",
    "inspect_relief_playback_explicit_points", "read_relief_playback_explicit_points_frame",
    "inspect_relief_playback_l_boundary", "read_relief_playback_l_boundary_frame",
    "inspect_relief_playback_rectangular_keepout", "read_relief_playback_rectangular_keepout_frame",
    "inspect_relief_playback_two_tools", "read_relief_playback_two_tools_frame",
    "inspect_relief_playback_rough_ball_finish", "read_relief_playback_rough_ball_finish_frame",
    "inspect_relief_rough_ball_finish_allowance",
    "inspect_planar_playback_cells", "inspect_planar_playback_cell_union",
    "preview_drawing_batch", "confirm_drawing_batch", "read_drawing_batch_result",
    "preview_chinese_drawing_task", "confirm_chinese_drawing_task", "read_chinese_drawing_result",
    "prepare_chinese_drawing_rectangle_profile", "preview_chinese_drawing_rectangle_profile",
    "edit_entity_geometry", "create_drawing_group", "list_drawing_groups", "get_drawing_group",
    "select_drawing_group", "rename_drawing_group", "ungroup_drawing_group",
    "save_part_measurement_report", "inspect_line_engraving_depth_profile",
    "inspect_polyline_engraving_depth_profile", "inspect_arc_engraving_depth_profile",
    "inspect_mixed_trace_engraving_depth_profile", "inspect_extended_mixed_trace_depth_profile",
    "inspect_two_arc_trace_depth_profile",
    "render_mixed_trace_engraving_depth_review",
    "save_mixed_trace_depth_recipe", "inspect_saved_mixed_trace_depth_recipe",
    "inspect_mixed_trace_v_groove_width", "inspect_mixed_trace_v_groove_target_width",
    "check_mixed_trace_v_groove_width_targets", "check_mixed_trace_v_groove_width_span",
    "check_mixed_trace_v_groove_width_batch",
    "create_line", "create_circle", "create_polyline", "create_rounded_rectangle", "create_capsule_outline", "create_capsule_mounting_plate", "check_capsule_mounting_clearance", "move_capsule_mounting_holes",
    "preview_rounded_board_holes_then_profile", "preview_rounded_board_engrave_then_profile",
    "resize_capsule_mounting_outline", "preview_capsule_plate_engrave_then_profile",
    "preview_capsule_plate_multiline_then_profile", "preview_capsule_plate_polyline_then_profile",
    "preview_capsule_plate_semicircle_then_profile", "preview_capsule_plate_line_arc_then_profile",
    "preview_capsule_plate_by_role_layers", "preview_capsule_plate_batch_by_role_layers",
    "render_capsule_plate_layer_review", "move_entities", "undo", "redo",
    "copy_entities", "rotate_entities", "mirror_entities", "scale_entities",
    "snap_point", "align_entities", "array_rectangular",
    "create_arc", "create_polygon", "join_contours", "close_contour", "inspect_contours", "preview_engraving_intent",
    "inspect_engraving_recipe", "preview_engraving_recipe_toolpath", "inspect_engraving_region",
    "inspect_engraving_linear_island_clearance", "inspect_engraving_round_island_clearance",
    "inspect_engraving_orthogonal_channels",
    "inspect_engraving_region_recipe", "preview_engraving_region_toolpath", "inspect_engraving_region_preview_points",
    "inspect_engraving_region_preview_cells", "inspect_engraving_region_preview_cell_union",
    "prepare_engraving_recipe_pair", "preview_engraving_recipe_pair", "inspect_engraving_split_convex_recipe_pair_points",
    "capture_engraving_recipe_pair_preset", "rebind_engraving_recipe_pair_preset",
    "inspect_project_recipe_pair_draft", "store_project_recipe_pair_draft",
    "remove_project_recipe_pair_draft", "rebind_project_recipe_pair_draft",
    "inspect_project_recipe_pair_plan", "confirm_project_recipe_pair_plan",
    "read_project_recipe_pair_plan", "remove_project_recipe_pair_plan",
    "inspect_project_mixed_recipe_pair_plan", "confirm_project_mixed_recipe_pair_plan",
    "read_project_mixed_recipe_pair_plan", "remove_project_mixed_recipe_pair_plan", "inspect_project_mixed_recipe_pair_plan_points",
    "inspect_project_split_convex_recipe_pair_plan", "confirm_project_split_convex_recipe_pair_plan",
    "read_project_split_convex_recipe_pair_plan", "remove_project_split_convex_recipe_pair_plan",
    "inspect_project_split_convex_recipe_pair_plan_points",
    "construct_line", "construct_arc", "create_polyline_from_segments", "create_spline", "create_double_line",
    "edit_node", "break_contour", "explode_contours", "trim_contour", "extend_contour", "edit_corner",
    "preview_contour_repair", "confirm_contour_repair", "list_contour_roles", "review_r12_contour_roles", "set_contour_roles",
    "offset_contours", "boolean_contours", "list_layers", "create_layer", "update_layer", "delete_layer",
    "set_entity_style", "measure_geometry", "create_text_outlines", "create_arc_text_outlines", "array_polar", "distribute_entities",
    "check_layout_frame", "cam_inspect", "cam_preview", "cam_audit", "cam_export_audit_json", "cam_commit", "cam_get", "cam_list", "cam_check_setup", "cam_reorder", "cam_set_enabled", "cam_delete",
    "cam_refresh_preview", "cam_refresh_commit",
    "get_machining_setup", "preview_machining_setup", "commit_machining_setup",
    "inspect_toolpath_model", "read_toolpath_model_steps", "preview_design_toolpath", "preview_r12_trace_toolpath",
    "preview_capsule_contour_toolpath",
    "preview_convex_line_contour_toolpath", "preview_convex_line_region_toolpath", "preview_convex_line_round_island_toolpath",
    "inspect_convex_line_round_island_preview_points", "preview_slanted_line_region_toolpath",
    "preview_multispan_line_region_toolpath",
    "preview_rectangle_contour_toolpath",
    "inspect_project_rectangle_contour_plan", "confirm_project_rectangle_contour_plan",
    "read_project_rectangle_contour_plan", "inspect_project_rectangle_contour_plan_points",
    "remove_project_rectangle_contour_plan",
    "inspect_project_r12_trace_plan", "confirm_project_r12_trace_plan",
    "read_project_r12_trace_plan", "inspect_project_r12_trace_plan_points", "remove_project_r12_trace_plan",
    "inspect_project_capsule_contour_plan", "confirm_project_capsule_contour_plan",
    "read_project_capsule_contour_plan", "remove_project_capsule_contour_plan",
    "inspect_project_capsule_contour_plan_points",
    "inspect_project_convex_line_contour_plan", "confirm_project_convex_line_contour_plan",
    "read_project_convex_line_contour_plan", "remove_project_convex_line_contour_plan",
    "inspect_ordered_offline_job", "read_ordered_offline_job_steps",
    "inspect_ordered_offline_job_eng_requirements", "inspect_project_split_convex_recipe_pair_eng_requirements",
    "inspect_relief_process_rough_ball_finish_eng_requirements",
} | TRACE_TOOLS


class Commands(PathEditCommands, ProcessTreeCommands, FixtureCommands, CatalogCommands, JdpDesignBundle, SculptHandoff, SculptLayerCommands, ScanMeshCommands, BasicSurfaceCommands, SpatialCurveCommands, ArtSurfaceCommands, SectionReliefCommands, ImageHeightCommands, ArtworkCommands, IndustryCommands, SheetCommands):
    def __init__(self, on_change: Callable[[], None] | None = None, *, model_suggestion_transport=None):
        self.document = Document()
        self.on_change = on_change
        self.trace_session: TraceSession | None = None
        self._snap_drawing = None
        self._snap_candidates: tuple[SnapCandidate, ...] = ()
        self._intersection_drawing = None
        self._intersection_segments = ()
        self._height_grid_datum_ticket: height_grid_datum.Ticket | None = None
        self._jdp_relief_selection = jdp_relief_selection.Workflow()
        self._drawing_batch = drawing_batch.Workflow()
        self._chinese_drawing_tasks = chinese_drawing_task.Workflow()
        self._edit_transaction_ticket: edit_transaction.Ticket | None = None
        self._edit_transaction_confirming: edit_transaction.Ticket | None = None
        self._edit_transaction_generation = 0
        self._chinese_edit_tasks = chinese_edit_task.Workflow()
        self._chinese_edit_exports = chinese_edit_dxf.Workflow()
        self._chinese_drawing_exports = chinese_edit_dxf.Workflow(drawing_result=True)
        self._model_suggestions = model_suggestion.Workflow(model_suggestion_transport)
        self._repair_proposal: design_repair.Repair | None = None
        self._node_ticket: node_workflow.Ticket | None = None
        self._artwork_shelf = {}  # deliberate per-workbench, not implicit global disk storage
        self._artwork_ticket = None
        self._sheet_ticket = None
        self._sheet_generation = 0
        self._industry_ticket = None
        self._jdp_bundle = None
        self._catalog_ticket = None
        self._path_edit_ticket = None
        self._tree_ticket = None
        self._fixture_ticket = None
        self._sculpt_ticket = self._sculpt_scope = None
        self._sculpt_generation = 0
        self._scan_ticket = None
        self._surface_ticket = None
        self._spatial_curve_ticket = None
        self._art_surface_ticket = None
        self._section_relief_ticket = None
        self._image_height_ticket = None
        self._spatial_view_pick = None  # view-local observation, never a 2D edit target
        self._dimension_ticket: dimension_workflow.DimensionTicket | None = None
        self._paint_ticket: design_paint_workflow.PaintTicket | None = None
        self._path_text_ticket: path_text_workflow.PathTicket | None = None
        self._text_ticket: editable_text_workflow.TextTicket | None = None
        self._preview_ticket: tuple[str, str] | None = None

    def _issue_preview(self, result: dict, fingerprint: str) -> dict:
        # A new preview supersedes any previous setup or repair, even if identical.
        ticket = uuid4().hex + uuid4().hex
        self._preview_ticket = ticket, fingerprint
        return {**result, "confirmation_token": ticket}

    def cancel_pending_preview(self, token: str | None = None) -> None:
        if token is None or (self._preview_ticket and self._preview_ticket[0] == token):
            self._preview_ticket = None

    def _changed(self) -> None:
        self.cancel_pending_preview()
        ticket = self._edit_transaction_ticket
        doc = self.document
        pt = self._path_edit_ticket
        if pt and (doc is not pt[0] or doc.drawing is not pt[1] or doc.revision != pt[2]):
            self._drop_path_edit(pt[3])
        tt = self._tree_ticket
        if tt and (doc is not tt[0] or doc.drawing is not tt[1] or doc.revision != tt[2]):
            self._drop_tree(tt[3])
        ft = self._fixture_ticket
        if ft and (doc is not ft[0] or doc.drawing is not ft[1] or doc.revision != ft[2]):
            self._drop_fixture(ft[3])
        ct = self._catalog_ticket
        if ct and (doc is not ct[0] or doc.drawing is not ct[1] or doc.revision != ct[2]):
            self._drop_catalog(ct[3])
        if self._jdp_bundle is not None and not self._jdp_bundle.current(doc):
            self._drop_jdp_bundle(self._jdp_bundle.key)
        self._live_sculpt_scope(doc)
        if self._sculpt_ticket is not None and not self._sculpt_ticket.current(doc):
            self._drop_sculpt()
        if self._scan_ticket is not None and not self._scan_ticket.current(doc):
            self._drop_scan()
        if self._surface_ticket is not None and not self._surface_ticket.current(doc):
            self._drop_surface()
        if self._spatial_curve_ticket is not None and not self._spatial_curve_ticket.current(doc):
            self._drop_spatial_curve()
        if self._art_surface_ticket is not None and not self._art_surface_ticket.current(doc):
            self._drop_art_surface()
        if self._section_relief_ticket is not None and not self._section_relief_ticket.current(doc):
            self._drop_section_relief()
        if self._image_height_ticket is not None and not self._image_height_ticket.current(doc):
            self._drop_image_height()
        if self._repair_proposal is not None and not self._repair_proposal.current(doc):
            self._repair_proposal = None
        if self._sheet_ticket is not None and not self._sheet_ticket.current(doc):
            self._drop_sheet_preview()
        if self._industry_ticket is not None and not self._industry_ticket.current(doc):
            self._industry_ticket = None
        if self._artwork_ticket is not None and not self._artwork_ticket.current(doc):
            self._artwork_ticket = None
        if self._dimension_ticket is not None and not self._dimension_ticket.current(doc):
            self._dimension_ticket = None
        if self._paint_ticket is not None and not self._paint_ticket.current(doc):
            self._paint_ticket = None
        if self._path_text_ticket is not None and not self._path_text_ticket.current(doc):
            self._path_text_ticket = None
        if self._text_ticket is not None and not self._text_ticket.current(doc):
            self._text_ticket = None
        if self._node_ticket is not None and not self._node_ticket.current(doc):
            self._node_ticket = None
        if ticket is not None and (ticket.document is not doc or ticket.drawing is not doc.drawing
                                   or ticket.revision != doc.revision or ticket.selection_epoch != doc.selection_epoch
                                   or monotonic() >= ticket.expires_at
                                   or (ticket.handoff is not None and not ticket.handoff.current(doc))):
            self._edit_transaction_ticket = None
        datum = self._height_grid_datum_ticket
        if datum is not None and not datum.current(doc, monotonic()):
            self._height_grid_datum_ticket = None
        self._jdp_relief_selection.invalidate(doc)
        self._drawing_batch.invalidate(doc)
        self._chinese_drawing_tasks.invalidate(doc)
        self._chinese_edit_tasks.invalidate(doc)
        self._chinese_edit_exports.invalidate(doc)
        self._chinese_drawing_exports.invalidate(doc)
        self._model_suggestions.invalidate(doc)
        if self.on_change is not None:
            self.on_change()

    def relief_preview(self, path: Path | str, width_mm, height_mm, z_min_mm, z_max_mm) -> dict:
        from .relief import heightfield

        return heightfield(Path(path), width_mm, height_mm, z_min_mm, z_max_mm)

    def relief_section(self, path: Path | str, width_mm, height_mm, z_min_mm, z_max_mm,
                       start_mm, end_mm, sample_count: int = 51) -> dict:
        from .relief import line_section

        field = self.relief_preview(path, width_mm, height_mm, z_min_mm, z_max_mm)
        return line_section(field, start_mm, end_mm, sample_count)

    def relief_export_obj(self, path: Path | str, output_path: Path | str,
                          width_mm, height_mm, z_min_mm, z_max_mm, *, base_z_mm=None) -> dict:
        from .relief import export_surface_obj

        field = self.relief_preview(path, width_mm, height_mm, z_min_mm, z_max_mm)
        return export_surface_obj(field, Path(output_path), base_z_mm=base_z_mm)

    def relief_measure(self, path: Path | str, width_mm, height_mm, z_min_mm, z_max_mm,
                       *, base_z_mm=None) -> dict:
        from .relief import measure_surface

        field = self.relief_preview(path, width_mm, height_mm, z_min_mm, z_max_mm)
        return measure_surface(field, base_z_mm=base_z_mm)

    def relief_crop_png(self, path: Path | str, output_path: Path | str,
                        left_px: int, top_px: int, width_px: int, height_px: int) -> dict:
        from .relief import crop_gray_png

        return crop_gray_png(Path(path), Path(output_path), left_px=left_px, top_px=top_px,
                             width_px=width_px, height_px=height_px)

    def relief_level_preview(self, path: Path | str, width_mm, height_mm, z_min_mm, z_max_mm, level_z_mm) -> dict:
        from .relief import level_segments

        field = self.relief_preview(path, width_mm, height_mm, z_min_mm, z_max_mm)
        return level_segments(field, level_z_mm)

    def relief_level_paths(self, path: Path | str, width_mm, height_mm, z_min_mm, z_max_mm, level_z_mm) -> dict:
        from .relief import stitch_level_segments

        result = self.relief_level_preview(path, width_mm, height_mm, z_min_mm, z_max_mm, level_z_mm)
        return stitch_level_segments(result)

    def relief_export_level_dxf(self, path: Path | str, output_path: Path | str,
                                width_mm, height_mm, z_min_mm, z_max_mm, level_z_mm) -> dict:
        result = self.relief_level_paths(path, width_mm, height_mm, z_min_mm, z_max_mm, level_z_mm)
        if result["junctions"]:
            raise WorkbenchError("RELIEF_LEVEL_BRANCHES", "该高度有分岔；不导出。请预览分岔或选择其他高度。")
        if not result["paths"]:
            raise WorkbenchError("RELIEF_LEVEL_EMPTY", "该高度没有可导出的等高线。")
        layer = "RELIEF_LEVEL_XY"
        entities = []
        for i, item in enumerate(result["paths"]):
            closed = item["closed"]
            points = item["points_mm"][:-1] if closed else item["points_mm"]
            entities.append(Entity(f"level-{i}", make_polyline(points, closed), layer))
        drawing = Drawing((Layer("0"), Layer(layer)), tuple(entities))
        # Resolve only the parent; the storage writer rejects an occupied leaf.
        requested = Path(output_path)
        destination = requested.parent.resolve() / requested.name
        size = storage.export_dxf(drawing, destination)
        return {"path": str(destination), "format": "dxf-r12", "units": "mm", "projection": "xy",
                "level_z_mm": result["level_z_mm"], "layer": layer, "path_count": len(entities),
                "closed_count": sum(item["closed"] for item in result["paths"]), "bytes_written": size}

    def relief_level_batch(self, path: Path | str, width_mm, height_mm, z_min_mm, z_max_mm, levels_z_mm) -> dict:
        from .relief import level_batch

        field = self.relief_preview(path, width_mm, height_mm, z_min_mm, z_max_mm)
        return level_batch(field, levels_z_mm)

    def relief_export_batch_dxf(self, path: Path | str, output_path: Path | str,
                                width_mm, height_mm, z_min_mm, z_max_mm, levels_z_mm) -> dict:
        result = self.relief_level_batch(path, width_mm, height_mm, z_min_mm, z_max_mm, levels_z_mm)
        layers = [Layer("0")]
        entities = []
        mapping = []
        for index, row in enumerate(result["levels"], start=1):
            z = row["level_z_mm"]
            if row["junctions"]:
                raise WorkbenchError("RELIEF_LEVEL_BRANCHES", f"第 {index} 层（Z = {z!r} mm）有分岔；不导出任何层。")
            paths = row["paths"]
            layer = f"RELIEF_Z_{index:02d}" if paths else None
            mapping.append({"level_index": index, "level_z_mm": z, "layer": layer,
                            "path_count": len(paths), "closed_count": sum(item["closed"] for item in paths)})
            if layer is None:
                continue
            layers.append(Layer(layer))
            for i, item in enumerate(paths):
                closed = item["closed"]
                points = item["points_mm"][:-1] if closed else item["points_mm"]
                entities.append(Entity(f"level-{index}-{i}", make_polyline(points, closed), layer))
        if not entities:
            raise WorkbenchError("RELIEF_LEVEL_EMPTY", "所有高度均无可导出的等高线。")
        requested = Path(output_path)
        destination = requested.parent.resolve() / requested.name
        size = storage.export_dxf(Drawing(tuple(layers), tuple(entities)), destination)
        return {"path": str(destination), "format": "dxf-r12", "units": "mm", "projection": "xy",
                "levels": mapping, "level_count": len(mapping), "exported_layer_count": len(layers) - 1,
                "path_count": len(entities), "bytes_written": size}

    def get_document(self) -> dict:
        doc = self.document
        path = doc.project_path or doc.source_path
        return {
            "document_id": doc.id, "revision": doc.revision,
            "path": str(path) if path is not None else None,
            "project_path": str(doc.project_path) if doc.project_path is not None else None,
            "units": "mm", "dirty": doc.dirty,
            "entity_count": len(doc.drawing.entities),
            "entity_counts": dict(Counter(geometry_type(e.geometry) for e in doc.drawing.entities)),
            "height_grid_count": len(doc.drawing.height_grids),
            "can_undo": doc.can_undo, "can_redo": doc.can_redo,
        }

    def get_bridge_status(self, expected_workspace_key: str | None = None, *, workspace: Path) -> dict:
        """Minimal read-only context probe. Only the transport may attest a received response."""
        return bridge_diagnostics.probe_context(workspace, expected_workspace_key)

    def read_handoff_context(self, workspace: Path, **arguments) -> dict:
        return handoff_context.read_context(self, workspace, **arguments)

    def _local_document(self, workspace: Path, *, review_selection=False,
                        expected_workspace_key=None, expected_document_id=None,
                        expected_revision=None, expected_selection_epoch=None,
                        offset=0, limit=handoff_context.DEFAULT_PAGE) -> dict:
        if type(review_selection) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "交接选区模式必须为布尔值。")
        if not review_selection:
            if (any(value is not None for value in (expected_workspace_key, expected_document_id,
                                                     expected_revision, expected_selection_epoch))
                    or type(offset) is not int or offset != 0
                    or type(limit) is not int or limit != handoff_context.DEFAULT_PAGE):
                raise WorkbenchError("INVALID_ARGUMENT", "交接上下文与分页需显式启用 review_selection。")
            return self.get_document()
        return self.read_handoff_context(
            workspace, expected_workspace_key=expected_workspace_key,
            expected_document_id=expected_document_id, expected_revision=expected_revision,
            expected_selection_epoch=expected_selection_epoch, offset=offset, limit=limit)

    def read_material_frame(self, source, nx, ny, cursor, reference_z_mm, holders, document_id,
                            expected_revision, model_hash=None):
        from . import material_frame
        return material_frame.review(self,source,nx,ny,cursor,reference_z_mm,holders,
                                     document_id,expected_revision,model_hash)

    def guard(self) -> dict:
        return {"document_id": self.document.id, "expected_revision": self.document.revision}

    def _check(self, document_id: str, expected_revision: int | None = None) -> Document:
        doc = self.document
        if doc.id != document_id or (expected_revision is not None and doc.revision != expected_revision):
            raise WorkbenchError("STALE_DOCUMENT", "工程或版本已变化，请重新读取当前状态。")
        return doc

    def _write_guard(self, document_id: str, expected_revision: int) -> Document:
        if type(expected_revision) is not int or expected_revision < 0:
            raise WorkbenchError("INVALID_ARGUMENT", "需要当前工程的非负整数版本。")
        return self._check(document_id, expected_revision)

    def _replace_guard(self, document_id: str, expected_revision: int) -> None:
        if self._write_guard(document_id, expected_revision).dirty:
            raise WorkbenchError("UNSAVED_CHANGES", "先保存当前编辑，再打开其他图纸。")

    def preflight_dxf(self, path: Path | str, source_unit: str | None = None, *,
                      preserve_layer_state: bool = False, spline_tolerance_mm: float | None = None,
                      ellipse_tolerance_mm: float | None = None,
                      ellipse_arc_tolerance_mm: float | None = None,
                      flatten_translated_blocks: bool = False,
                      allow_quarter_turn_blocks: bool = False,
                      allow_uniform_scale_blocks: bool = False) -> dict:
        if type(preserve_layer_state) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "保留图层状态需要布尔值。")
        return storage.preflight_dxf(Path(path), source_unit, preserve_layer_state=preserve_layer_state,
                                     spline_tolerance_mm=spline_tolerance_mm, ellipse_tolerance_mm=ellipse_tolerance_mm,
                                     ellipse_arc_tolerance_mm=ellipse_arc_tolerance_mm,
                                     flatten_translated_blocks=flatten_translated_blocks,
                                     allow_quarter_turn_blocks=allow_quarter_turn_blocks,
                                     allow_uniform_scale_blocks=allow_uniform_scale_blocks)

    def import_dxf(self, path: Path | str, *, document_id: str, expected_revision: int,
                   source_unit: str | None = None, preserve_layer_state: bool = False,
                   spline_tolerance_mm: float | None = None, ellipse_tolerance_mm: float | None = None,
                   ellipse_arc_tolerance_mm: float | None = None,
                   flatten_translated_blocks: bool = False,
                   allow_quarter_turn_blocks: bool = False,
                   allow_uniform_scale_blocks: bool = False,
                   track_r12_source_ordinals: bool = False, _previewed_source_sha256: str | None = None) -> dict:
        self._replace_guard(document_id, expected_revision)
        if type(preserve_layer_state) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "保留图层状态需要布尔值。")
        source = Path(path).resolve()
        digest_options = {"max_bytes": r12_source_index.MAX_BYTES} if track_r12_source_ordinals else {}
        if _previewed_source_sha256 is not None:
            storage.require_dxf_source(source, _previewed_source_sha256, **digest_options)
        drawing = storage.read_dxf(source, source_unit, preserve_layer_state=preserve_layer_state,
                                   spline_tolerance_mm=spline_tolerance_mm, ellipse_tolerance_mm=ellipse_tolerance_mm,
                                   ellipse_arc_tolerance_mm=ellipse_arc_tolerance_mm,
                                   flatten_translated_blocks=flatten_translated_blocks,
                                   allow_quarter_turn_blocks=allow_quarter_turn_blocks,
                                   allow_uniform_scale_blocks=allow_uniform_scale_blocks,
                                   track_r12_source_ordinals=track_r12_source_ordinals)
        if _previewed_source_sha256 is not None:
            if track_r12_source_ordinals and drawing.r12_source_index.source_sha256 != _previewed_source_sha256:
                raise WorkbenchError("DXF_SOURCE_CHANGED", "原序索引绑定的字节与预检不符。")
            storage.require_dxf_source(source, _previewed_source_sha256, **digest_options)
        self._replace_guard(document_id, expected_revision)
        self.document = Document(drawing, source_path=source)
        self._changed()
        return self.get_document()

    def inspect_r12_source_index(self, document_id: str, expected_revision: int, *, source_id=None,
                                 source_sha256=None, ordinals=None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        return {"document_id": doc.id, "revision": doc.revision,
                **r12_source_index.inspect(doc.drawing, source_id, source_sha256, ordinals)}

    def new_blank_project(self, *, document_id: str, expected_revision: int, discard_unsaved: bool = False) -> dict:
        """Desktop-only reset. Discard is explicit and scoped to this one replacement."""
        if type(discard_unsaved) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "是否丢弃未保存编辑需要明确的布尔值。")
        if discard_unsaved:
            self._write_guard(document_id, expected_revision)
        else:
            self._replace_guard(document_id, expected_revision)
        self.document = Document()
        self._changed()
        return self.get_document()

    def open_project(self, path: Path | str, *, document_id: str, expected_revision: int) -> dict:
        self._replace_guard(document_id, expected_revision)
        source = Path(path).resolve()
        drawing = storage.read_project(source)
        self._replace_guard(document_id, expected_revision)
        self.document = Document(drawing, source_path=source, project_path=source)
        self._changed()
        return self.get_document()

    def preflight_jdp(self, path: Path | str, source_unit: str | None = None) -> dict:
        from .jdp import preflight_jdp

        return preflight_jdp(Path(path), source_unit)

    def inspect_jdp_layer_blockers(self, path: Path | str, layer: str, *, offset: int = 0,
                                   limit: int = JDP_BLOCKER_DEFAULT_PAGE) -> dict:
        from .jdp import inspect_jdp_layer_blockers

        return inspect_jdp_layer_blockers(Path(path), layer, offset=offset, limit=limit)

    def inspect_jdp_curve_record(self, path: Path | str, layer: str, object_index: int) -> dict:
        from .jdp import inspect_jdp_curve_record

        return inspect_jdp_curve_record(Path(path), layer, object_index)

    def inspect_jdp_sections(self, path: Path | str, *, offset=0, limit=JDP_PAGE_DEFAULT, review_layers=False,
                             layer=None, index_path=None, source_sha256=None) -> dict:
        from .jdp_sections import inspect_jdp_sections

        return inspect_jdp_sections(Path(path), offset=offset, limit=limit, review_layers=review_layers,
                                    layer=layer, index_path=index_path, source_sha256=source_sha256)

    def inspect_eng_reference(self, path: Path | str, *, offset=0, limit=ENG_PAGE,
                              require_motion: bool = False, snapshot_id: str | None = None) -> dict:
        from .eng_reference import inspect_eng_reference

        return inspect_eng_reference(path, offset=offset, limit=limit, require_motion=require_motion,
                                     snapshot_id=snapshot_id)

    def inspect_eng_block_motion(self, path: Path | str, block_index: int, *, offset=0, limit=ENG_PAGE,
                                 snapshot_id: str | None = None) -> dict:
        from .eng_reference import inspect_eng_block_motion

        return inspect_eng_block_motion(path, block_index, offset=offset, limit=limit, snapshot_id=snapshot_id)

    def read_eng_motion_snapshot(self, path: Path | str, block_index: int, *, snapshot_id: str | None = None):
        """Retain one decoded reference block for immutable desktop pages."""
        from .eng_reference import read_eng_motion_block

        return read_eng_motion_block(path, block_index, snapshot_id=snapshot_id)

    def read_eng_reference_snapshot(self, path: Path | str):
        """Retain a bounded, immutable structure report for an open desktop dialog."""
        from .eng_reference import read_eng_envelope

        return read_eng_envelope(path)

    def inspect_jdp_relief_grid(self, path: Path | str, index: int, *, offset=0, limit=JDP_PAGE_DEFAULT) -> dict:
        from .jdp_sections import inspect_jdp_relief_grid

        return inspect_jdp_relief_grid(Path(path), index, offset=offset, limit=limit)

    def inspect_jdp_reference_path(self, path: Path | str, index: int, *, record_index=None,
                                    offset=0, limit=JDP_PAGE_DEFAULT) -> dict:
        from .jdp_sections import inspect_jdp_reference_path

        return inspect_jdp_reference_path(Path(path), index, record_index=record_index, offset=offset, limit=limit)

    def import_jdp_height_grid(self, path: Path | str, index: int, *, document_id: str, expected_revision: int,
                               name: str | None = None, z_datum_mm: float | None = None) -> dict:
        """Append one design height grid; not a replacement for the drawing or a CAM import."""
        from .jdp_sections import read_jdp_height_grid

        doc = self._write_guard(document_id, expected_revision)
        grids = doc.drawing.height_grids
        if len(grids) >= MAX_HEIGHT_GRIDS:
            raise WorkbenchError("HEIGHT_GRID_LIMIT", "工程高度网格数量已满。")
        if name is None:
            name = f"浮雕 {len(grids) + 1}"
        if (type(name) is not str or not 1 <= len(name) <= HEIGHT_GRID_NAME_LIMIT
                or not name.strip() or not name.isprintable()):
            raise WorkbenchError("INVALID_ARGUMENT", "浮雕名称须为非空可显示文字。")
        if z_datum_mm is not None:
            z_datum_mm = self._calculate(lambda: number(z_datum_mm))
        remaining = MAX_HEIGHT_SAMPLES - sum(grid.count for grid in grids)
        grid = read_jdp_height_grid(Path(path), index, name=name, z_datum_mm=z_datum_mm,
                                    remaining_samples=remaining)
        self._write_guard(document_id, expected_revision)
        doc.edit(replace(doc.drawing, height_grids=(*grids, grid)))
        self._changed()
        return {**self.get_document(), "height_grid": grid.summary()}

    def inspect_jdp_relief_sources(self, path: str, document_id: str, expected_revision: int, *,
                                   workspace: Path) -> dict:
        return self._jdp_relief_selection.inspect(self, workspace, path, document_id, expected_revision)

    def preview_jdp_height_grid_import(self, path: str, source_hash: str, index: int, name: str,
                                       document_id: str, expected_revision: int, *, workspace: Path) -> dict:
        return self._jdp_relief_selection.preview(self, workspace, path, source_hash, index, name,
                                                  document_id, expected_revision)

    def confirm_jdp_height_grid_import(self, preview_id: str, plan_hash: str, confirmed: bool,
                                       document_id: str, expected_revision: int, *, workspace: Path) -> dict:
        return self._jdp_relief_selection.confirm(self, workspace, preview_id, plan_hash, confirmed,
                                                  document_id, expected_revision)

    def _inspect_jdp_relief_sources_with_identity(self, path, document_id, expected_revision, *, workspace):
        return self._jdp_relief_selection.inspect_with_identity(self, workspace, path, document_id, expected_revision)

    def _preview_jdp_height_grid_import_owned(self, path, source_hash, index, name, document_id, expected_revision,
                                              *, workspace, owner):
        return self._jdp_relief_selection.preview(self, workspace, path, source_hash, index, name,
                                                  document_id, expected_revision, owner=owner)

    def _dismiss_jdp_height_grid_import_owned(self, owner):
        self._jdp_relief_selection.dismiss_owned(owner)

    def _jdp_height_grid_import_owned_current(self, owner, preview_id, plan_hash):
        return self._jdp_relief_selection.owned_current(owner, self.document, preview_id, plan_hash)

    def list_height_grids(self, document_id: str) -> dict:
        doc = self._check(document_id)
        return {"document_id": doc.id, "revision": doc.revision, "units": "mm",
                "height_grids": [grid.summary() | grid.source_identity_fields() for grid in doc.drawing.height_grids]}

    def get_height_grid(self, document_id: str, grid_id: str, *, offset=0, limit=JDP_PAGE_DEFAULT) -> dict:
        doc = self._check(document_id)
        if (type(grid_id) is not str or not 1 <= len(grid_id) <= 128 or
                type(offset) is not int or not 0 <= offset <= JDP_PAGE_INDEX or
                type(limit) is not int or not 1 <= limit <= JDP_PAGE_LIMIT):
            raise WorkbenchError("INVALID_ARGUMENT", "需要有效高度网格 ID 和 1 至 512 点的分页参数。")
        grid = self._height_grid(doc, grid_id)
        return {"document_id": doc.id, "revision": doc.revision, "units": "mm", **grid.page(offset, limit), **grid.source_identity_fields()}

    @staticmethod
    def _height_grid(doc, grid_id):
        grid = next((item for item in doc.drawing.height_grids if item.id == grid_id), None)
        if grid is None:
            raise WorkbenchError("OBJECT_NOT_FOUND", "找不到这一高度网格。")
        return grid

    def import_gray_height_grid(self, path: Path | str, width_mm, height_mm, z_min_mm, z_max_mm, origin_xy_mm,
                                *, document_id: str, expected_revision: int,
                                name: str | None = None, z_datum_mm=None) -> dict:
        from .height_design import from_gray

        doc = self._write_guard(document_id, expected_revision)
        current = doc.drawing.height_grids
        if len(current) >= MAX_HEIGHT_GRIDS:
            raise WorkbenchError("HEIGHT_GRID_LIMIT", "工程高度网格数量已满。")
        resolved_name = f"灰度浮雕 {len(current) + 1}" if name is None else name
        grid = self._calculate(lambda: from_gray(path, origin_xy_mm, width_mm, height_mm, z_min_mm, z_max_mm,
                                                  name=resolved_name, z_datum_mm=z_datum_mm))
        self._write_guard(document_id, expected_revision)
        doc.edit(replace(doc.drawing, height_grids=(*current, grid)))
        self._changed()
        return {**self.get_document(), "height_grid": grid.summary()}

    def edit_height_grid(self, grid_id: str, region, operation: str, *, document_id: str, expected_revision: int,
                         amount_mm=None, strength=None, mask_path: Path | str | None = None, mask_entity_id=None,
                         preview=True, plan_hash: str | None = None) -> dict:
        from .height_design import edit_candidate, plan_digest

        doc = self._write_guard(document_id, expected_revision)
        if (type(preview) is not bool or (preview and plan_hash is not None)
                or (not preview and (type(plan_hash) is not str or len(plan_hash) != 64))):
            raise WorkbenchError("INVALID_ARGUMENT", "提交浮雕编辑前须有同一编辑的预览计划。")
        grid = self._height_grid(doc, grid_id)
        mask_entity = None
        if mask_entity_id is not None:
            mask_entity, = self._entities(doc, [mask_entity_id])
            self._require_editable(doc, [mask_entity])
        next_grid, data, signature = self._calculate(
            lambda: edit_candidate(grid, region, operation, amount_mm, strength, mask_path, mask_entity))
        self._write_guard(document_id, expected_revision)
        digest = plan_digest(doc.id, expected_revision, grid.id, signature)
        if not preview and plan_hash != digest:
            raise WorkbenchError("PREVIEW_MISMATCH", "浮雕参数或掩膜已改变，请重新预览。")
        if not preview and next_grid is not grid:
            grids = tuple(next_grid if item.id == grid_id else item for item in doc.drawing.height_grids)
            doc.edit(replace(doc.drawing, height_grids=grids))
            self._changed()
        return {"document_id": doc.id, "revision": doc.revision, "scope": "design_height_edit",
                "preview": preview, "plan_hash": digest, **data}

    def preview_height_grid_design_datum(self, grid_id: str, z_datum_mm: int | float, basis: str,
                                        document_id: str, expected_revision: int, *, submit_to_desktop: bool = False) -> dict:
        """Review a metadata-only design reference declaration; never choose work/machine zero."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if (type(grid_id) is not str or not 1 <= len(grid_id) <= 128
                or type(submit_to_desktop) is not bool
                or type(basis) is not str or basis not in ("operator_confirmed", "drawing_reviewed")
                or type(z_datum_mm) not in (int, float)):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确选择网格、提供有限毫米数值并选择设计基准依据。")
        try:
            datum = number(z_datum_mm)
            if datum != z_datum_mm:
                raise ValueError("设计基准不能在坐标表示中丢失精度。")
        except (ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", "设计 Z 基准须为可表示的有限毫米数值。") from error
        grid = self._height_grid(doc, grid_id)
        preview_id = uuid4().hex
        desktop_review = submit_to_desktop or grid.design_origin is not None
        report = height_grid_datum.preview(doc, grid, preview_id, datum, basis, desktop_review)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "设计基准预览期间工程已变化。")
        self._height_grid_datum_ticket = height_grid_datum.Ticket(
            doc, drawing, expected_revision, grid, preview_id, report["plan_hash"], basis, datum,
            monotonic() + height_grid_datum.PREVIEW_SECONDS, desktop_review,
        )
        return report

    def _review_height_grid_datum_on_desktop(self):
        doc = self.document
        ticket = self._height_grid_datum_ticket
        if ticket is None or not ticket.desktop_review or not ticket.current(doc, monotonic()):
            raise WorkbenchError("HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", "没有可接收的有效桌面基准提案。")
        report = height_grid_datum.preview(doc, ticket.grid, ticket.preview_id, ticket.new_datum_mm,
                                           ticket.basis, True)
        if (self._height_grid_datum_ticket is not ticket or not ticket.current(self.document, monotonic())
                or report["plan_hash"] != ticket.plan_hash):
            raise WorkbenchError("PREVIEW_MISMATCH", "当前基准提案已经变化，请重新接收。")
        return report

    def confirm_height_grid_design_datum(self, grid_id: str, preview_id: str, plan_hash: str, confirmed: bool,
                                        document_id: str, expected_revision: int) -> dict:
        """Trusted desktop path. Remote calls pass through a separate non-overridable gate."""
        return self._consume_grid_datum(grid_id, preview_id, plan_hash, confirmed, document_id,
                                        expected_revision, remote=False)

    def _consume_grid_datum(self, grid_id, preview_id, plan_hash, confirmed, document_id, expected_revision, *, remote):
        doc = self._write_guard(document_id, expected_revision)
        if (type(confirmed) is not bool or not engraving_recipe_pair_preset.valid_draft_id(preview_id)
                or not engraving_recipe_pair_preset.valid_record_hash(plan_hash)
                or type(grid_id) is not str or not 1 <= len(grid_id) <= 128):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确确认或取消，并提供同一网格、预览 ID 和摘要。")
        ticket = self._height_grid_datum_ticket
        if ticket is None or not ticket.current(doc, monotonic()):
            if self._height_grid_datum_ticket is ticket:
                self._height_grid_datum_ticket = None
            raise WorkbenchError("HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", "设计基准预览不存在或已过期，请重新预览。")
        if (grid_id, preview_id, plan_hash) != (ticket.grid.id, ticket.preview_id, ticket.plan_hash):
            raise WorkbenchError("PREVIEW_MISMATCH", "网格或设计基准预览摘要不符。")
        if confirmed and remote and ticket.desktop_review:
            raise WorkbenchError("DESKTOP_CONFIRMATION_REQUIRED", "请在桌面接收并核对基准提案；助手不能代替人工确认。")
        grid = ticket.grid
        updated = grid
        if confirmed and (grid.z_basis != DESIGN_Z or grid.z_datum_mm != ticket.new_datum_mm):
            updated = replace(grid, z_basis=DESIGN_Z, z_datum_mm=ticket.new_datum_mm)
        if (self._write_guard(document_id, expected_revision) is not doc or not ticket.current(doc, monotonic())
                or self._height_grid_datum_ticket is not ticket or self._height_grid(doc, grid_id) is not grid):
            raise WorkbenchError("PREVIEW_MISMATCH", "确认期间原网格或设计基准预览已变化。")
        self._height_grid_datum_ticket = None
        changed = updated is not grid
        if changed:
            doc.edit(replace(ticket.drawing, height_grids=tuple(
                updated if item is grid else item for item in ticket.drawing.height_grids)))
        result = {"scope": height_grid_datum.SCOPE, "document_id": doc.id, "revision": doc.revision,
                  "grid_id": grid.id, "preview_id": preview_id, "plan_hash": plan_hash, "basis": ticket.basis,
                  "confirmed": confirmed, "status": "declared" if changed else "unchanged" if confirmed else "cancelled",
                  "changed": changed, "height_grid": updated.summary(), "sample_values_changed": False,
                  "work_zero_changed": False, "motion_generated": False, "writes_files": False}
        if changed:
            self._changed()
        return result

    def preview_relief_finishing(self, grid_id: str, spec: dict, document_id: str, expected_revision: int, *,
                                 offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        return self._page_relief_finishing(self._relief_finishing_snapshot, grid_id, spec,
                                           document_id, expected_revision, offset, limit, plan_hash)

    def preview_relief_finishing_ball_end(
            self, grid_id: str, spec: dict, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        """Preview one explicitly declared ball-end tool in a rectangular relief domain, without output."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing

        def require_current():
            if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
                raise WorkbenchError("STALE_DOCUMENT", "球刀精加工试算期间原工程或网格已变化。")

        def solve(grid_id, spec, document_id, expected_revision):
            return self._relief_finishing_ball_snapshot(grid_id, spec, document_id, expected_revision,
                                                        _standalone=True)

        page = self._page_relief_finishing(solve, grid_id, spec, document_id, expected_revision, offset, limit, plan_hash)
        require_current()
        return page

    def _relief_finishing_ball_snapshot(self, grid_id, spec, document_id, expected_revision, *, _standalone=False):
        """Share the verified solver; only the standalone tool can recover an ordinary subtile-limit case."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        grid = self._height_grid(doc, grid_id)
        solve = relief_ball_finishing.build_standalone if _standalone else relief_ball_finishing.build
        snapshot = solve(grid, spec, document_id, expected_revision)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "球刀精加工试算期间原工程或网格已变化。")
        return snapshot

    def _require_relief_ball_view_plan(self, snapshot, grid_id, spec, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        relief_ball_finishing.require_current(snapshot, self._height_grid(doc, grid_id), spec,
                                              document_id, expected_revision)
        self._write_guard(document_id, expected_revision)

    def preview_relief_finishing_l_boundary(self, grid_id: str, spec: dict, corner_cutout_work_mm: list[float],
                                            document_id: str, expected_revision: int, *, offset: int = 0,
                                            limit: int = 50, plan_hash: str | None = None) -> dict:
        """Independently switch to one explicitly declared L domain; still offline and read-only."""
        def snapshot(grid_id, spec, document_id, expected_revision):
            return self._relief_finishing_l_snapshot(grid_id, spec, corner_cutout_work_mm, document_id, expected_revision)
        return self._page_relief_finishing(snapshot, grid_id, spec, document_id, expected_revision, offset, limit, plan_hash)

    def preview_relief_finishing_rectangular_keepout(
            self, grid_id: str, spec: dict, keepout_work_mm: list[float], document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        """One expressly excluded internal rectangle in a single native relief grid."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing

        def solve(grid_id, spec, document_id, expected_revision):
            return self._relief_finishing_keepout_snapshot(grid_id, spec, keepout_work_mm, document_id, expected_revision)

        page = self._page_relief_finishing(solve, grid_id, spec, document_id, expected_revision, offset, limit, plan_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "矩形保留框试算期间原工程已变化，不返回旧页。")
        return page

    def _relief_finishing_keepout_snapshot(self, grid_id, spec, keepout_work_mm, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(grid_id) is not str or not 1 <= len(grid_id) <= 128:
            raise WorkbenchError("INVALID_ARGUMENT", "请指定单个有效的高度网格。")
        grid = self._height_grid(doc, grid_id)
        params = relief_finishing.parameters(spec)
        keepout = relief_keepout.parameters(params, keepout_work_mm)
        steps, witnesses = relief_keepout.generate(grid, params, keepout)
        params["keepout_work_mm"] = keepout
        scope = relief_finishing.KEEP_OUT_SCOPE
        boundary_id = relief_finishing.boundary_identity(params)
        count, residual = relief_keepout.cut_statistics(steps, params["stock_thickness_mm"])
        snapshot = relief_finishing.ReliefSnapshot(doc.id, doc.revision, grid.id, boundary_id,
                                                    json.dumps(params, allow_nan=False), "", steps, count,
                                                    residual, scope, witnesses)
        relief_keepout.validate_snapshot(snapshot)
        digest = relief_finishing.plan_identity(doc.id, doc.revision, grid, scope, boundary_id, params, steps,
                                                keepout_witnesses=witnesses)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "矩形保留框试算期间原网格或图纸已变化。")
        return replace(snapshot, plan_hash=digest)

    def _relief_finishing_l_snapshot(self, grid_id, spec, corner_cutout_work_mm, document_id, expected_revision):
        """Sealed standalone L plan shared by desktop and registered pagination."""
        return self._relief_finishing_snapshot(grid_id, spec, document_id, expected_revision,
                                               _use_l_boundary=True, corner_cutout_work_mm=corner_cutout_work_mm)

    def _require_relief_l_view_plan(self, snapshot, document_id, expected_revision):
        """Verify provenance of the frozen actions without generating them again."""
        doc = self._write_guard(document_id, expected_revision)
        grid = self._height_grid(doc, snapshot.grid_id)
        expected = relief_finishing.plan_identity(doc.id, doc.revision, grid, snapshot.scope, snapshot.boundary_id,
                                                   snapshot.parameters, snapshot.steps)
        if snapshot.plan_hash != expected:
            raise WorkbenchError("PREVIEW_MISMATCH", "L 加工域的原生网格或实际切线不符合当前预览摘要。")
        self._write_guard(document_id, expected_revision)

    def _page_relief_finishing(self, solve, grid_id, spec, document_id, expected_revision, offset, limit, plan_hash):
        self._write_guard(document_id, expected_revision)
        if (type(grid_id) is not str or not 1 <= len(grid_id) <= 128
                or type(offset) is not int or not 0 <= offset <= relief_finishing.MAX_CUTS + 3 * relief_finishing.MAX_ROWS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定单个高度网格及有效分页偏移与每页步数（1 至 100）。")
        if plan_hash is None and offset:
            raise WorkbenchError("PREVIEW_MISMATCH", "后续页须使用首屏浮雕精加工预览的摘要。")
        if plan_hash is not None and (type(plan_hash) is not str or len(plan_hash) != 64
                                      or any(c not in "0123456789abcdef" for c in plan_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "需要有效的精加工预览摘要。")

        snapshot = solve(grid_id, spec, document_id, expected_revision)
        if offset > len(snapshot.steps):
            raise WorkbenchError("INVALID_ARGUMENT", "精加工分页偏移超过动作总数。")
        if plan_hash is not None and plan_hash != snapshot.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "网格、加工边界、声明或动作已变化，请重新读首屏。")
        return snapshot.page(offset, limit)

    def _relief_finishing_snapshot(self, grid_id: str, spec: dict, document_id: str,
                                   expected_revision: int, *, _use_l_boundary=False,
                                   corner_cutout_work_mm=None) -> relief_finishing.ReliefSnapshot:
        """Single shared validated S19 calculation, independently of any viewer."""
        doc = self._write_guard(document_id, expected_revision)
        if type(grid_id) is not str or not 1 <= len(grid_id) <= 128:
            raise WorkbenchError("INVALID_ARGUMENT", "请指定单个有效的高度网格。")
        grid = self._height_grid(doc, grid_id)
        drawing = doc.drawing
        params = relief_finishing.parameters(spec)
        if not _use_l_boundary:
            scope = relief_finishing.SCOPE
            steps = relief_finishing.generate(grid, params)
        else:
            corner = relief_finishing.corner_parameters(params, corner_cutout_work_mm)
            scope = relief_finishing.L_SCOPE
            steps = relief_finishing.generate_l_boundary(grid, params, corner)
            params["corner_cutout_work_mm"] = corner
        boundary_id = relief_finishing.boundary_identity(params)
        digest = relief_finishing.plan_identity(doc.id, doc.revision, grid, scope, boundary_id, params, steps)
        cuts = tuple(step for step in steps if step.motion == "cut")
        current = self._write_guard(document_id, expected_revision)
        if _use_l_boundary and (current is not doc or current.drawing is not drawing):
            raise WorkbenchError("STALE_DOCUMENT", "L 工件试算期间网格或图纸已变化，不返回部分结果。")
        return relief_finishing.ReliefSnapshot(doc.id, doc.revision, grid.id, boundary_id,
                                                json.dumps(params, allow_nan=False), digest, steps, len(cuts),
                                                max(step.residual_upper_mm for step in cuts), scope)

    def preview_relief_process(self, grid_id: str, spec: dict, document_id: str, expected_revision: int, *,
                               offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        return self._page_relief_process(self._relief_process_snapshot, grid_id, spec,
                                         document_id, expected_revision, offset, limit, plan_hash)

    def preview_relief_process_two_tools(
            self, grid_id: str, spec: dict, phase: str, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        """One neutral page from two independently validated rectangular tool footprints."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._check_two_tool_page(phase, offset, limit, plan_hash)
        snapshot = self._relief_two_tool_snapshot(grid_id, spec, document_id, expected_revision)
        if plan_hash is not None and plan_hash != snapshot.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "双刀复核组、设置或实际阶段已变化，请重新读首屏。")
        self._two_tool_offset(snapshot, phase, offset)
        page = snapshot.page(phase, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "双刀独立试算分页期间原工程已变化。")
        return page

    def preview_relief_process_rough_ball_finish(
            self, grid_id: str, spec: dict, phase: str, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        """Only one page from a complete, independent flat rough / ball finish review."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._check_two_tool_page(phase, offset, limit, plan_hash)
        snapshot = self._relief_rough_ball_snapshot(grid_id, spec, document_id, expected_revision)
        if plan_hash is not None and plan_hash != snapshot.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "平底粗与球刀精的复核组或设置变化，请重新读首屏。")
        page = snapshot.page(phase, offset, limit)
        snapshot.require_page(page, phase, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "平底粗与球刀精分页期间原工程已变化。")
        return page

    def _relief_rough_ball_snapshot(self, grid_id, spec, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing

        def current():
            if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
                raise WorkbenchError("STALE_DOCUMENT", "平底粗与球刀精试算期间原工程已变化。")

        try:
            relief_job.require_grid_id(grid_id)
        except ValueError as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        stock, material, ((rough_setup, rough_stage), (ball_setup, ball_stage)) = relief_rough_ball.parameters(spec)
        grid = self._height_grid(doc, grid_id)
        try:
            flat = self._relief_finishing_snapshot(grid.id, rough_setup, document_id, expected_revision)
            rough = relief_rough_ball.rough_phase(flat, rough_stage, grid, doc.id, expected_revision, rough_setup)
        except WorkbenchError as error:
            detail = relief_rectangular_bounds_hint.explain(error, grid, rough_setup)
            raise WorkbenchError(error.code, f"平底粗相 {rough_stage.stage_id}：{detail}") from error
        current()
        try:
            ball = self._relief_finishing_ball_snapshot(grid.id, ball_setup, document_id, expected_revision)
            finish = relief_rough_ball.finish_phase(ball, ball_stage, grid, doc.id, expected_revision, ball_setup)
        except WorkbenchError as error:
            detail = relief_rectangular_bounds_hint.explain(error, grid, ball_setup)
            raise WorkbenchError(error.code, f"球刀精相 {ball_stage.stage_id}：{detail}") from error
        current()
        result = relief_rough_ball.assemble(stock, material, rough, finish)
        current()
        return result

    def _check_two_tool_page(self, phase, offset, limit, digest):
        if (type(phase) is not str or phase not in relief_two_tools.PHASES
                or type(offset) is not int or not 0 <= offset <= relief_process.MAX_STEPS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "请明确选择粗或精阶段，并声明合法偏移和 1–100 步页长。")
        if offset and digest is None:
            raise WorkbenchError("PREVIEW_MISMATCH", "后页必须使用本次双刀复核组摘要。")
        if digest is not None:
            self._require_relief_hash(digest)

    def _relief_two_tool_snapshot(self, grid_id, spec, document_id, expected_revision):
        """Build both verified operands once; the desktop only pages this immutable group."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        try:
            relief_job.require_grid_id(grid_id)
        except ValueError as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        stock, material, phases = relief_two_tools.parameters(spec)
        grid = self._height_grid(doc, grid_id)
        plans = []
        for setup, stage in phases:
            try:
                source = self._relief_finishing_snapshot(grid.id, setup, document_id, expected_revision)
                plans.append(relief_two_tools.from_source(source, stage, grid, doc.id, expected_revision, setup))
            except WorkbenchError as error:
                raise WorkbenchError(error.code, f"{stage.kind} 阶段 {stage.stage_id}：{error}") from error
            if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
                raise WorkbenchError("STALE_DOCUMENT", "双刀独立试算期间原工程已变化。")
        snapshot = relief_two_tools.assemble(stock, material, *plans)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "双刀独立试算封存期间原工程已变化。")
        return snapshot

    def preview_relief_process_l_boundary(self, grid_id: str, spec: dict, corner_cutout_work_mm: list[float],
                                          document_id: str, expected_revision: int, *, offset: int = 0,
                                          limit: int = 50, plan_hash: str | None = None) -> dict:
        """Trial-only: every stage inherits the same verified L finishing source and declared frame."""
        def snapshot(grid_id, spec, document_id, expected_revision):
            return self._relief_process_l_snapshot(grid_id, spec, corner_cutout_work_mm, document_id, expected_revision)
        return self._page_relief_process(snapshot, grid_id, spec, document_id, expected_revision, offset, limit, plan_hash)

    def preview_relief_process_rectangular_keepout(
            self, grid_id: str, spec: dict, keepout_work_mm: list[float], document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        """Layer the same already verified split runs with explicit rough/finish stages."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing

        def solve(grid_id, spec, document_id, expected_revision):
            return self._relief_process_keepout_snapshot(grid_id, spec, keepout_work_mm, document_id, expected_revision)

        page = self._page_relief_process(solve, grid_id, spec, document_id, expected_revision, offset, limit, plan_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "矩形保留框分层期间工程已变化，不返回旧页。")
        return page

    def _relief_process_keepout_snapshot(self, grid_id, spec, keepout_work_mm, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        setup, stages = relief_process.parameters(spec)
        keepout = relief_keepout.parameters(setup, keepout_work_mm)
        source = self._relief_finishing_keepout_snapshot(grid_id, setup, keepout, document_id, expected_revision)
        params = setup | {"keepout_work_mm": keepout}
        if (not isinstance(source, relief_finishing.ReliefSnapshot) or source.scope != relief_finishing.KEEP_OUT_SCOPE
                or (source.document_id, source.revision, source.grid_id) != (document_id, expected_revision, grid_id)
                or source.parameters != params or source.boundary_id != relief_finishing.boundary_identity(params)):
            raise WorkbenchError("PREVIEW_MISMATCH", "分层须来自同一网格、工件系及明确闭保留框的已核精加工。")
        self._require_relief_keepout_view_plan(source, document_id, expected_revision)
        snapshot = relief_process.generate(source, stages)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "矩形保留框分层期间原工程已变化。")
        return snapshot

    def _require_relief_keepout_view_plan(self, source, document_id, expected_revision):
        """Check the current native source and complete frozen keep-out actions without solving again."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if (not isinstance(source, relief_finishing.ReliefSnapshot) or source.scope != relief_finishing.KEEP_OUT_SCOPE
                or (source.document_id, source.revision) != (document_id, expected_revision)):
            raise WorkbenchError("PREVIEW_MISMATCH", "须为当前工程的原生保留框精加工快照。")
        relief_keepout.validate_snapshot(source)
        expected = relief_finishing.plan_identity(
            doc.id, doc.revision, self._height_grid(doc, source.grid_id), source.scope, source.boundary_id,
            source.parameters, source.steps, keepout_witnesses=source.keepout_witnesses,
        )
        if source.plan_hash != expected:
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框的原生网格、见证或实际切线不符合当前精加工摘要。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "保留框复核期间工程已变化。")

    def _page_relief_process(self, solve, grid_id, spec, document_id, expected_revision, offset, limit, plan_hash):
        self._write_guard(document_id, expected_revision)
        if (type(offset) is not int or not 0 <= offset <= relief_process.MAX_STEPS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定有效偏移和每页动作数（1 至 100）。")
        if plan_hash is None and offset:
            raise WorkbenchError("PREVIEW_MISMATCH", "后页必须带上首屏粗精加工预览摘要。")
        if plan_hash is not None and (type(plan_hash) is not str or len(plan_hash) != 64
                                      or any(c not in "0123456789abcdef" for c in plan_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "需要有效的粗精加工预览摘要。")

        snapshot = solve(grid_id, spec, document_id, expected_revision)
        if offset > len(snapshot.steps):
            raise WorkbenchError("INVALID_ARGUMENT", "粗精加工分页偏移超过动作总数。")
        if plan_hash is not None and plan_hash != snapshot.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "工程、网格、设置、阶段或步骤已变化，请重新读首屏。")
        return snapshot.page(offset, limit)

    def _relief_process_snapshot(self, grid_id: str, spec: dict, document_id: str,
                                 expected_revision: int) -> relief_process.ProcessSnapshot:
        self._write_guard(document_id, expected_revision)
        setup, stages = relief_process.parameters(spec)
        source = self._relief_finishing_snapshot(grid_id, setup, document_id, expected_revision)
        if source.scope != relief_finishing.SCOPE:
            raise WorkbenchError("PREVIEW_MISMATCH", "原矩形粗精流程不能接收 L 工件试算来源。")
        snapshot = relief_process.generate(source, stages)
        self._write_guard(document_id, expected_revision)
        return snapshot

    def _relief_process_l_snapshot(self, grid_id: str, spec: dict, corner_cutout_work_mm: list[float],
                                   document_id: str, expected_revision: int) -> relief_process.ProcessSnapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        setup, stages = relief_process.parameters(spec)
        corner = relief_finishing.corner_parameters(setup, corner_cutout_work_mm)
        source = self._relief_finishing_l_snapshot(grid_id, setup, corner, document_id, expected_revision)
        params = setup | {"corner_cutout_work_mm": corner}
        if (source.scope != relief_finishing.L_SCOPE
                or (source.document_id, source.revision, source.grid_id) != (document_id, expected_revision, grid_id)
                or source.parameters != params or source.boundary_id != relief_finishing.boundary_identity(params)):
            raise WorkbenchError("PREVIEW_MISMATCH", "粗精分层必须基于同一工程、同一网格和同一已核 L 边界。")
        self._require_relief_l_view_plan(source, document_id, expected_revision)
        snapshot = relief_process.generate(source, stages)
        current = self._write_guard(document_id, expected_revision)
        if current is not doc or current.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "L 工件分层试算期间工程已变化，不返回部分结果。")
        return snapshot

    @staticmethod
    def _require_relief_hash(value):
        if type(value) is not str or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise WorkbenchError("INVALID_ARGUMENT", "需要有效的浮雕工序预览摘要。")

    def cam_commit_relief_process(self, grid_id: str, spec: dict, document_id: str, expected_revision: int,
                                  plan_hash: str, request_id: str) -> dict:
        return self._commit_relief_recipe(ReliefOperation, grid_id, spec, document_id, expected_revision,
                                          plan_hash, request_id)

    def cam_commit_relief_process_l_boundary(self, grid_id: str, spec: dict, corner_cutout_work_mm: list[float],
                                             document_id: str, expected_revision: int, plan_hash: str,
                                             request_id: str) -> dict:
        """Confirm the exact L trial, never a rectangle, for offline review only."""
        return self._commit_relief_recipe(LReliefOperation, grid_id, spec, document_id, expected_revision,
                                          plan_hash, request_id, corner_cutout_work_mm)

    def cam_commit_relief_process_rectangular_keepout(
            self, grid_id: str, spec: dict, keepout_work_mm: list[float], document_id: str, expected_revision: int,
            plan_hash: str, request_id: str) -> dict:
        """Confirm this exact current S20 keep-out trial as declarations in project memory only."""
        return self._confirm_keepout_relief_recipe(grid_id, spec, keepout_work_mm, document_id, expected_revision,
                                                  plan_hash, request_id)

    def cam_commit_relief_process_two_tools(self, grid_id: str, spec: dict, document_id: str, expected_revision: int,
                                           plan_hash: str, request_id: str) -> dict:
        """Confirm a complete current S20 group as one non-executable recipe, never as actions."""
        return self._confirm_two_tool_relief_recipe(grid_id, spec, document_id, expected_revision, plan_hash,
                                                    request_id)

    def cam_commit_relief_process_rough_ball_finish(
            self, grid_id: str, spec: dict, document_id: str, expected_revision: int, plan_hash: str,
            request_id: str) -> dict:
        """Confirm one complete S20 flat rough / ball finish declaration in project memory."""
        return self._confirm_rough_ball_relief_recipe(grid_id, spec, document_id, expected_revision,
                                                      plan_hash, request_id)

    def _confirm_rough_ball_relief_recipe(self, grid_id, spec, document_id, expected_revision, plan_hash,
                                          request_id, *, still_current=None):
        return self._confirm_two_tool_relief_recipe(grid_id, spec, document_id, expected_revision, plan_hash,
                                                    request_id, still_current=still_current,
                                                    expected_type=RoughBallReliefOperation)

    def _confirm_two_tool_relief_recipe(self, grid_id, spec, document_id, expected_revision, plan_hash,
                                        request_id, *, still_current=None, expected_type=TwoToolReliefOperation):
        doc = self._check(document_id)
        if (type(request_id) is not str or not 1 <= len(request_id) <= 128 or not request_id.strip()
                or type(expected_revision) is not int or expected_revision < 0):
            raise WorkbenchError("INVALID_ARGUMENT", "需要有效的请求 ID 及非负工程版本。")
        self._require_relief_hash(plan_hash)
        try:
            relief_job.require_grid_id(grid_id)
        except ValueError as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        if expected_type is RoughBallReliefOperation:
            encode, dependency, solve = (relief_job.rough_ball_settings_json, relief_job.rough_ball_dependency_hash,
                                         self._solve_bound_rough_ball_relief)
        elif expected_type is TwoToolReliefOperation:
            encode, dependency, solve = (relief_job.two_tool_settings_json, relief_job.two_tool_dependency_hash,
                                         self._solve_bound_two_tool_relief)
        else:
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "这不是已声明的双相离线复核类型。")
        settings = encode(spec)
        normalized = json.loads(settings)
        config = dependency(grid_id, normalized)
        for row in doc.drawing.cam_operations:
            if row.request_id == request_id:
                if type(row) is not expected_type or row.plan_hash != plan_hash or row.request_hash != config:
                    raise WorkbenchError("REQUEST_CONFLICT", "请求 ID 已绑定其他预览。")
                return {"operation_id": row.id, "revision": doc.revision, "replayed": True}
        self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if len(drawing.cam_operations) >= MAX_SAVED_CAM_OPERATIONS:
            raise WorkbenchError("TOO_COMPLEX", "单工程最多保存 100 个预览工序。")
        grid = self._height_grid(doc, grid_id)
        candidate = solve(doc, grid, normalized, expected_revision)
        if candidate.plan_hash != plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "双刀复核组已变化，请从当前完整预览单独确认。")
        operation = expected_type(uuid4().hex, request_id, plan_hash, relief_job.source_hash(grid),
                                          grid_id, settings, config, config)
        if ((still_current is not None and not still_current())
                or self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing):
            raise WorkbenchError("STALE_DOCUMENT", "双刀保存确认期间工程或窗口已变化。")
        doc.edit(replace(drawing, cam_operations=(*drawing.cam_operations, operation)))
        self._changed()
        return {"operation_id": operation.id, "revision": doc.revision, "replayed": False}

    def _solve_bound_two_tool_relief(self, doc, grid, spec, expected_revision):
        drawing = doc.drawing
        snapshot = self._relief_two_tool_snapshot(grid.id, spec, doc.id, expected_revision)
        relief_two_tools.require_native_binding(snapshot, grid, spec, doc.id, expected_revision)
        if self._write_guard(doc.id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "双刀复核期间原工程已变化。")
        return snapshot

    def _solve_bound_rough_ball_relief(self, doc, grid, spec, expected_revision):
        drawing = doc.drawing
        snapshot = self._relief_rough_ball_snapshot(grid.id, spec, doc.id, expected_revision)
        relief_rough_ball.require_current(snapshot, grid, spec, doc.id, expected_revision)
        if self._write_guard(doc.id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "平底粗与球刀精复核期间原工程已变化。")
        return snapshot

    def _confirm_keepout_relief_recipe(self, grid_id, spec, keepout_work_mm, document_id, expected_revision,
                                       plan_hash, request_id, *, still_current=None):
        return self._commit_relief_recipe(KeepoutReliefOperation, grid_id, spec, document_id, expected_revision,
                                          plan_hash, request_id, keepout_work_mm=keepout_work_mm,
                                          still_current=still_current)

    def _commit_relief_recipe(self, operation_type, grid_id, spec, document_id, expected_revision,
                               plan_hash, request_id, corner_cutout_work_mm=None, *, keepout_work_mm=None,
                               still_current=None):
        doc = self._check(document_id)
        if (type(request_id) is not str or not 1 <= len(request_id) <= 128 or not request_id.strip()
                or type(expected_revision) is not int or expected_revision < 0):
            raise WorkbenchError("INVALID_ARGUMENT", "需要有效的请求 ID 及非负工程版本。")
        try:
            relief_job.require_grid_id(grid_id)
        except ValueError as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        self._require_relief_hash(plan_hash)
        settings = relief_job.settings_json(spec)
        normalized = json.loads(settings)
        corner = keepout = None
        if operation_type is LReliefOperation:
            corner = relief_job.normalize_l_corner(normalized, corner_cutout_work_mm)
            request_hash = relief_job.l_dependency_hash(grid_id, normalized, corner)
        elif operation_type is KeepoutReliefOperation:
            keepout = relief_job.normalize_keepout(normalized, keepout_work_mm)
            request_hash = relief_job.keepout_dependency_hash(grid_id, normalized, keepout)
        else:
            request_hash = relief_job.dependency_hash(grid_id, normalized)
        for existing in doc.drawing.cam_operations:
            if existing.request_id == request_id:
                if (type(existing) is not operation_type or existing.plan_hash != plan_hash
                        or existing.request_hash != request_hash):
                    raise WorkbenchError("REQUEST_CONFLICT", "请求 ID 已绑定其他预览。")
                return {"operation_id": existing.id, "revision": doc.revision, "replayed": True}
        self._write_guard(document_id, expected_revision)
        if len(doc.drawing.cam_operations) >= MAX_SAVED_CAM_OPERATIONS:
            raise WorkbenchError("TOO_COMPLEX", "单工程最多保存 100 个预览工序。")
        grid = self._height_grid(doc, grid_id)
        drawing = doc.drawing
        if keepout is not None:
            snapshot = self._solve_bound_keepout_recipe(doc, grid.id, normalized, keepout, expected_revision)
        elif corner is not None:
            snapshot = self._solve_bound_l_recipe(doc, grid.id, normalized, corner, expected_revision)
        else:
            snapshot = self._relief_process_snapshot(grid_id, normalized, document_id, expected_revision)
        if snapshot.plan_hash != plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "网格或浮雕配方已变化，请重新预览并确认。")
        args = (uuid4().hex, request_id, plan_hash, relief_job.source_hash(grid), grid_id, settings, request_hash, request_hash)
        if keepout is not None:
            # The desktop can retire its own confirmation without editing the project (e.g. hide/show).
            if ((still_current is not None and not still_current())
                    or self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing):
                raise WorkbenchError("STALE_DOCUMENT", "矩形保留框确认期间工程已变化。")
            operation = KeepoutReliefOperation(*args, keepout_work_mm=keepout)
        elif corner is not None:
            operation = LReliefOperation(*args, corner_cutout_work_mm=corner)
        else:
            operation = ReliefOperation(*args)
        doc.edit(replace(doc.drawing, cam_operations=(*doc.drawing.cam_operations, operation)))
        self._changed()
        return {"operation_id": operation.id, "revision": doc.revision, "replayed": False}

    def _solve_bound_l_recipe(self, doc, grid_id, parameters, corner, expected_revision):
        drawing = doc.drawing
        snapshot = self._relief_process_l_snapshot(grid_id, parameters, corner, doc.id, expected_revision)
        if not isinstance(snapshot, relief_process.ProcessSnapshot) or not isinstance(snapshot.source, relief_finishing.ReliefSnapshot):
            raise WorkbenchError("PREVIEW_MISMATCH", "L 工序需要完整的原生浮雕分层快照。")
        source = snapshot.source
        setup, stages = relief_process.parameters(parameters)
        expected = setup | {"corner_cutout_work_mm": list(corner)}
        if (source.scope != relief_finishing.L_SCOPE or source.parameters != expected
                or (source.document_id, source.revision, source.grid_id) != (doc.id, expected_revision, grid_id)
                or source.boundary_id != relief_finishing.boundary_identity(expected)
                or tuple(plan.stage for plan in snapshot.stages) != stages):
            raise WorkbenchError("PREVIEW_MISMATCH", "当前 L 工序与冻结网格、边界、版本或声明阶段不符。")
        self._require_relief_l_view_plan(source, doc.id, expected_revision)
        if snapshot.plan_hash != relief_process.plan_identity(source, snapshot.stages, snapshot.steps):
            raise WorkbenchError("PREVIEW_MISMATCH", "L 工序的实际分层动作与冻结摘要不一致。")
        if self._write_guard(doc.id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "L 工序复核期间工程已变化。")
        return snapshot

    def _solve_bound_keepout_recipe(self, doc, grid_id, parameters, keepout, expected_revision):
        drawing = doc.drawing
        snapshot = self._relief_process_keepout_snapshot(grid_id, parameters, keepout, doc.id, expected_revision)
        if not isinstance(snapshot, relief_process.ProcessSnapshot) or not isinstance(snapshot.source, relief_finishing.ReliefSnapshot):
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框配方需要完整的原生浮雕分层快照。")
        source = snapshot.source
        setup, stages = relief_process.parameters(parameters)
        expected = setup | {"keepout_work_mm": list(keepout)}
        if (source.scope != relief_finishing.KEEP_OUT_SCOPE or source.parameters != expected
                or (source.document_id, source.revision, source.grid_id) != (doc.id, expected_revision, grid_id)
                or source.boundary_id != relief_finishing.boundary_identity(expected)
                or tuple(plan.stage for plan in snapshot.stages) != stages):
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框配方与原网格、明确闭框、工程修订或阶段不符。")
        self._require_relief_keepout_view_plan(source, doc.id, expected_revision)
        relief_process.keepout_layer_layout(snapshot)
        if snapshot.plan_hash != relief_process.plan_identity(source, snapshot.stages, snapshot.steps):
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框实际分层动作与冻结摘要不一致。")
        if self._write_guard(doc.id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "保留框复核期间工程已变化。")
        return snapshot

    @staticmethod
    def _relief_entry(doc, operation: ReliefOperation, grids=None, sources=None) -> tuple[dict, object | None]:
        if grids is None:
            grids = {grid.id: grid for grid in doc.drawing.height_grids}
        grid = grids.get(operation.grid_id)
        parameters = json.loads(operation.settings_json)
        reasons = []
        if grid is None:
            reasons.append("MISSING_OPERATION_GRID")
        else:
            if sources is None:
                sources = {}
            if grid.id not in sources:
                sources[grid.id] = relief_job.source_hash(grid)
            if operation.source_hash != sources[grid.id]:
                reasons.append("OPERATION_GRID_CHANGED")
        if isinstance(operation, LReliefOperation):
            expected = relief_job.l_dependency_hash(operation.grid_id, parameters, operation.corner_cutout_work_mm)
            current = operation.dependency_hash == operation.request_hash == expected
            bounds = {"corner_cutout_work_mm": list(operation.corner_cutout_work_mm)}
        elif isinstance(operation, KeepoutReliefOperation):
            expected = relief_job.keepout_dependency_hash(operation.grid_id, parameters, operation.keepout_work_mm)
            current = operation.dependency_hash == operation.request_hash == expected
            bounds = {"keepout_work_mm": list(operation.keepout_work_mm)}
        elif isinstance(operation, RoughBallReliefOperation):
            expected = relief_job.rough_ball_dependency_hash(operation.grid_id, parameters)
            current = operation.dependency_hash == operation.request_hash == expected
            bounds = {"review_only": True, "machine_ready": False}
        elif isinstance(operation, TwoToolReliefOperation):
            expected = relief_job.two_tool_dependency_hash(operation.grid_id, parameters)
            current = operation.dependency_hash == operation.request_hash == expected
            bounds = {"review_only": True, "machine_ready": False}
        else:
            current = operation.dependency_hash == relief_job.dependency_hash(operation.grid_id, parameters)
            bounds = {}
        if not current:
            reasons.append("OPERATION_DEPENDENCIES_CHANGED")
        return {"operation_id": operation.id, "kind": relief_job.kind_of(operation), "grid_id": operation.grid_id,
                "parameters": parameters, "enabled": operation.enabled, "stale": bool(reasons),
                "stale_reasons": reasons, "dependency_status": "current" if current else "changed", **bounds}, grid

    def _saved_relief_operation(self, operation_id, document_id, expected_revision, *, expected_type=ReliefOperation):
        doc = self._write_guard(document_id, expected_revision)
        if type(operation_id) is not str or not operation_id:
            raise WorkbenchError("INVALID_ARGUMENT", "请明确指定一个完整工序 ID。")
        operation = next((row for row in doc.drawing.cam_operations if row.id == operation_id), None)
        if operation is None:
            raise WorkbenchError("UNKNOWN_OPERATION", "找不到已保存工序。")
        if type(operation) is not expected_type:
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "该工序不是已保存的浮雕粗精配方。")
        if not operation.enabled:
            raise WorkbenchError("DISABLED_OPERATION", "浮雕工序已停用；不生成或读取预览。")
        info, grid = self._relief_entry(doc, operation)
        if grid is None:
            raise WorkbenchError("MISSING_OPERATION_GRID", "原工序的高度网格缺失，不能以其他网格代替。")
        return doc, operation, grid, info

    def cam_read_relief_process(self, operation_id: str, document_id: str, expected_revision: int, *,
                                offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        return self._page_saved_relief(ReliefOperation, operation_id, document_id, expected_revision,
                                       offset, limit, plan_hash)

    def cam_read_relief_process_l_boundary(self, operation_id: str, document_id: str, expected_revision: int, *,
                                           offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        return self._page_saved_relief(LReliefOperation, operation_id, document_id, expected_revision,
                                       offset, limit, plan_hash)

    def cam_read_relief_process_rectangular_keepout(
            self, operation_id: str, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        return self._page_saved_relief(KeepoutReliefOperation, operation_id, document_id, expected_revision,
                                       offset, limit, plan_hash)

    def _read_saved_two_tool_relief(self, operation_id, document_id, expected_revision):
        doc, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=TwoToolReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "双刀复核项已过期；重算双相并明确确认后才能读取。")
        result = self._solve_bound_two_tool_relief(doc, grid, info["parameters"], expected_revision)
        digest = relief_job.saved_plan_identity(operation, result.plan_hash, relief_job.TWO_TOOL_SAVED_SCOPE)
        return relief_job.SavedTwoToolReliefSnapshot(result, operation.id, digest)

    def cam_read_relief_process_two_tools(
            self, operation_id: str, phase: str, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._check_two_tool_page(phase, offset, limit, plan_hash)
        saved = self._read_saved_two_tool_relief(operation_id, document_id, expected_revision)
        if plan_hash is not None and plan_hash != saved.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "已存双刀项、设置或完整组已变化，请重新读首屏。")
        self._two_tool_offset(saved.preview, phase, offset)
        page = saved.page(phase, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "已存双刀复核分页期间原工程已变化。")
        return page

    def _read_saved_rough_ball_relief(self, operation_id, document_id, expected_revision):
        doc, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=RoughBallReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "平底粗与球刀精复核项已过期；重算完整两相并明确确认后才能读取。")
        result = self._solve_bound_rough_ball_relief(doc, grid, info["parameters"], expected_revision)
        digest = relief_job.saved_plan_identity(operation, result.plan_hash, relief_job.ROUGH_BALL_SAVED_SCOPE)
        return relief_job.SavedRoughBallReliefSnapshot(result, operation.id, digest)

    def cam_read_relief_process_rough_ball_finish(
            self, operation_id: str, phase: str, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, plan_hash: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._check_two_tool_page(phase, offset, limit, plan_hash)
        saved = self._read_saved_rough_ball_relief(operation_id, document_id, expected_revision)
        if plan_hash is not None and plan_hash != saved.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "已存平底粗与球刀精项目或完整组已变化，请重新读首屏。")
        page = saved.page(phase, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "已存平底粗与球刀精复核分页期间原工程已变化。")
        return page

    @staticmethod
    def _two_tool_offset(snapshot, phase, offset):
        if offset > len(snapshot.phases[relief_two_tools.PHASES.index(phase)].snapshot.steps):
            raise WorkbenchError("INVALID_ARGUMENT", "分页偏移超过所选独立阶段的动作总数。")

    def _page_saved_relief(self, expected_type, operation_id, document_id, expected_revision, offset, limit, plan_hash):
        if (type(offset) is not int or not 0 <= offset <= relief_process.MAX_STEPS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定有效偏移和每页动作数（1 至 100）。")
        if plan_hash is None and offset:
            raise WorkbenchError("PREVIEW_MISMATCH", "后页必须使用保存工序预览的摘要。")
        if plan_hash is not None:
            self._require_relief_hash(plan_hash)
        doc = self._write_guard(document_id, expected_revision) if expected_type is KeepoutReliefOperation else None
        drawing = doc.drawing if doc is not None else None
        snapshot = self._read_saved_relief_snapshot(operation_id, document_id, expected_revision,
                                                    expected_type=expected_type)
        if offset > len(snapshot.steps):
            raise WorkbenchError("INVALID_ARGUMENT", "保存浮雕工序的分页偏移超过动作总数。")
        if plan_hash is not None and plan_hash != snapshot.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "保存工序、版本或预览已变化，请重新读首屏。")
        page = snapshot.page(offset, limit)
        if doc is not None and (self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing):
            raise WorkbenchError("STALE_DOCUMENT", "已存保留框分页期间工程已变化。")
        return page

    def _read_saved_relief_snapshot(self, operation_id: str, document_id: str,
                                   expected_revision: int, *, expected_type=ReliefOperation) -> relief_job.SavedReliefSnapshot:
        """Desktop and MCP share the exact saved-ID guard and page digest."""
        if expected_type in (TwoToolReliefOperation, RoughBallReliefOperation):
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "双刀离线复核不是单个浮雕路径。")
        doc, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                expected_type=expected_type)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "浮雕工序已过期；请重算预览并确认。")
        if isinstance(operation, LReliefOperation):
            scope = relief_job.L_SAVED_SCOPE
            snapshot = self._solve_bound_l_recipe(doc, grid.id, info["parameters"],
                                                  operation.corner_cutout_work_mm, expected_revision)
        elif isinstance(operation, KeepoutReliefOperation):
            scope = relief_job.KEEP_OUT_SAVED_SCOPE
            snapshot = self._solve_bound_keepout_recipe(doc, grid.id, info["parameters"],
                                                        operation.keepout_work_mm, expected_revision)
        else:
            scope = relief_job.SAVED_SCOPE
            snapshot = self._relief_process_snapshot(grid.id, info["parameters"], doc.id, expected_revision)
        digest = relief_job.saved_plan_identity(operation, snapshot.plan_hash, scope)
        return relief_job.SavedReliefSnapshot(snapshot, operation.id, digest, scope)

    def _refresh_saved_relief(self, operation_id, spec, document_id, expected_revision, *, expected_type=ReliefOperation):
        if expected_type in (TwoToolReliefOperation, RoughBallReliefOperation):
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "双刀离线复核须独立重算两道。")
        doc, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                expected_type=expected_type)
        if isinstance(operation, LReliefOperation):
            if info["dependency_status"] != "current" or spec is not None:
                raise WorkbenchError("OPERATION_DEPENDENCIES_CHANGED", "L 工序只按原绑定声明重算；不能采纳已变的配方。")
            scope = relief_job.L_REFRESH_SCOPE
            settings, dependency = operation.settings_json, operation.dependency_hash
            snapshot = self._solve_bound_l_recipe(doc, grid.id, info["parameters"],
                                                  operation.corner_cutout_work_mm, expected_revision)
        elif isinstance(operation, KeepoutReliefOperation):
            if info["dependency_status"] != "current" or spec is not None:
                raise WorkbenchError("OPERATION_DEPENDENCIES_CHANGED", "须按原绑定闭保留框和阶段重算，不采纳已变声明。")
            scope = relief_job.KEEP_OUT_REFRESH_SCOPE
            settings, dependency = operation.settings_json, operation.dependency_hash
            snapshot = self._solve_bound_keepout_recipe(doc, grid.id, info["parameters"],
                                                        operation.keepout_work_mm, expected_revision)
        else:
            scope = relief_job.REFRESH_SCOPE
            settings = relief_job.settings_json(info["parameters"] if spec is None else spec)
            recipe = json.loads(settings)
            snapshot = self._relief_process_snapshot(grid.id, recipe, doc.id, expected_revision)
            dependency = relief_job.dependency_hash(grid.id, recipe)
        source = relief_job.source_hash(grid)
        updated = replace(operation, settings_json=settings, source_hash=source, dependency_hash=dependency)
        digest = relief_job.refresh_identity(operation, updated, doc.id, doc.revision, snapshot.plan_hash, scope)
        return doc, operation, updated, info, snapshot, digest

    def cam_refresh_relief_process_preview(self, operation_id: str, *, document_id: str, expected_revision: int,
                                           spec: dict | None = None) -> dict:
        doc, operation, updated, info, snapshot, digest = self._refresh_saved_relief(
            operation_id, spec, document_id, expected_revision)
        return {**info, "document_id": doc.id, "revision": doc.revision, "refresh_hash": digest,
                "would_change": updated != operation, "proposed_parameters": json.loads(updated.settings_json),
                "preview": snapshot.page(0, 50)}

    def cam_refresh_relief_process_commit(self, operation_id: str, *, document_id: str, expected_revision: int,
                                          refresh_hash: str, spec: dict | None = None) -> dict:
        self._require_relief_hash(refresh_hash)
        doc, operation, updated, _, _, digest = self._refresh_saved_relief(
            operation_id, spec, document_id, expected_revision)
        return self._apply_relief_refresh(doc, operation, updated, digest, refresh_hash)

    def cam_refresh_relief_process_l_boundary_preview(self, operation_id: str, *, document_id: str,
                                                       expected_revision: int) -> dict:
        doc, operation, updated, info, snapshot, digest = self._refresh_saved_relief(
            operation_id, None, document_id, expected_revision, expected_type=LReliefOperation)
        return {**info, "document_id": doc.id, "revision": doc.revision, "refresh_hash": digest,
                "would_change": updated != operation, "preview": snapshot.page(0, 50)}

    def cam_refresh_relief_process_l_boundary_commit(self, operation_id: str, *, document_id: str,
                                                      expected_revision: int, refresh_hash: str) -> dict:
        self._require_relief_hash(refresh_hash)
        doc, operation, updated, _, _, digest = self._refresh_saved_relief(
            operation_id, None, document_id, expected_revision, expected_type=LReliefOperation)
        return self._apply_relief_refresh(doc, operation, updated, digest, refresh_hash)

    def cam_refresh_relief_process_rectangular_keepout_preview(
            self, operation_id: str, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        _, operation, updated, info, snapshot, digest = self._refresh_saved_relief(
            operation_id, None, document_id, expected_revision, expected_type=KeepoutReliefOperation)
        page = snapshot.page(0, 50)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "保留框重算预览期间工程已变化。")
        return {**info, "document_id": doc.id, "revision": doc.revision, "refresh_hash": digest,
                "would_change": updated != operation, "preview": page}

    def cam_refresh_relief_process_rectangular_keepout_commit(
            self, operation_id: str, *, document_id: str, expected_revision: int, refresh_hash: str) -> dict:
        return self._confirm_keepout_relief_refresh(operation_id, document_id, expected_revision, refresh_hash)

    def _confirm_keepout_relief_refresh(self, operation_id, document_id, expected_revision, refresh_hash, *,
                                        still_current=None):
        self._require_relief_hash(refresh_hash)
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        _, operation, updated, _, _, digest = self._refresh_saved_relief(
            operation_id, None, document_id, expected_revision, expected_type=KeepoutReliefOperation)
        if ((still_current is not None and not still_current())
                or self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing):
            raise WorkbenchError("STALE_DOCUMENT", "保留框重算确认期间工程已变化。")
        return self._apply_relief_refresh(doc, operation, updated, digest, refresh_hash)

    def _refresh_saved_two_tool_relief(self, operation_id, document_id, expected_revision):
        doc, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=TwoToolReliefOperation)
        if info["dependency_status"] != "current":
            raise WorkbenchError("OPERATION_DEPENDENCIES_CHANGED", "只能沿用原双刀配方，不能重绑已改声明。")
        snapshot = self._solve_bound_two_tool_relief(doc, grid, info["parameters"], expected_revision)
        updated = replace(operation, source_hash=relief_job.source_hash(grid))
        refresh = relief_job.refresh_identity(operation, updated, doc.id, expected_revision, snapshot.plan_hash,
                                              relief_job.TWO_TOOL_REFRESH_SCOPE)
        return operation, updated, info, snapshot, refresh

    def cam_refresh_relief_process_two_tools_preview(
            self, operation_id: str, phase: str, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, refresh_hash: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._check_two_tool_page(phase, offset, limit, refresh_hash)
        operation, updated, info, snapshot, digest = self._refresh_saved_two_tool_relief(operation_id, document_id,
                                                                                          expected_revision)
        if refresh_hash is not None and refresh_hash != digest:
            raise WorkbenchError("PREVIEW_MISMATCH", "原双刀项目、网格或候选组已变化，请重新核对。")
        self._two_tool_offset(snapshot, phase, offset)
        page = relief_job.two_tool_refresh_page(snapshot, operation.id, digest, phase, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "双刀重算候选分页期间原工程已变化。")
        return {**info, "document_id": doc.id, "revision": doc.revision, "refresh_hash": digest,
                "would_change": updated != operation, "preview": page}

    def cam_refresh_relief_process_two_tools_commit(
            self, operation_id: str, *, document_id: str, expected_revision: int, refresh_hash: str) -> dict:
        return self._confirm_two_tool_relief_refresh(operation_id, document_id, expected_revision, refresh_hash)

    def _confirm_two_tool_relief_refresh(self, operation_id, document_id, expected_revision, refresh_hash, *,
                                        still_current=None):
        self._require_relief_hash(refresh_hash)
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        operation, updated, _, _, digest = self._refresh_saved_two_tool_relief(operation_id, document_id,
                                                                               expected_revision)
        if ((still_current is not None and not still_current())
                or self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing):
            raise WorkbenchError("STALE_DOCUMENT", "双刀重算确认期间工程或窗口已变化。")
        return self._apply_relief_refresh(doc, operation, updated, digest, refresh_hash)

    def _refresh_saved_rough_ball_relief(self, operation_id, document_id, expected_revision):
        doc, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=RoughBallReliefOperation)
        if info["dependency_status"] != "current":
            raise WorkbenchError("OPERATION_DEPENDENCIES_CHANGED", "只按原平底粗与球刀精声明重算，不采纳已变声明。")
        snapshot = self._solve_bound_rough_ball_relief(doc, grid, info["parameters"], expected_revision)
        updated = replace(operation, source_hash=relief_job.source_hash(grid))
        digest = relief_job.refresh_identity(operation, updated, doc.id, expected_revision, snapshot.plan_hash,
                                             relief_job.ROUGH_BALL_REFRESH_SCOPE)
        return operation, updated, info, relief_job.SavedRoughBallReliefSnapshot(
            snapshot, operation.id, digest, relief_job.ROUGH_BALL_REFRESH_SCOPE)

    def cam_refresh_relief_process_rough_ball_finish_preview(
            self, operation_id: str, phase: str, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, refresh_hash: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._check_two_tool_page(phase, offset, limit, refresh_hash)
        operation, updated, info, saved = self._refresh_saved_rough_ball_relief(operation_id, document_id,
                                                                              expected_revision)
        if refresh_hash is not None and refresh_hash != saved.plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "原项目、网格或候选组已变化，请重新核对完整两相。")
        page = saved.page(phase, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "平底粗与球刀精重算分页期间原工程已变化。")
        return {**info, "document_id": doc.id, "revision": doc.revision, "refresh_hash": saved.plan_hash,
                "would_change": updated != operation, "preview": page}

    def cam_refresh_relief_process_rough_ball_finish_commit(
            self, operation_id: str, *, document_id: str, expected_revision: int, refresh_hash: str) -> dict:
        return self._confirm_rough_ball_relief_refresh(operation_id, document_id, expected_revision, refresh_hash)

    def _confirm_rough_ball_relief_refresh(self, operation_id, document_id, expected_revision, refresh_hash, *,
                                          still_current=None):
        self._require_relief_hash(refresh_hash)
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        operation, updated, _, saved = self._refresh_saved_rough_ball_relief(operation_id, document_id,
                                                                            expected_revision)
        if ((still_current is not None and not still_current())
                or self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing):
            raise WorkbenchError("STALE_DOCUMENT", "平底粗与球刀精确认期间原工程或窗口已变化。")
        return self._apply_relief_refresh(doc, operation, updated, saved.plan_hash, refresh_hash)

    def _apply_relief_refresh(self, doc, operation, updated, digest, refresh_hash):
        if digest != refresh_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "重算的工序、配方或网格已变化，请重新预览。")
        changed = updated != operation
        if changed:
            doc.edit(replace(doc.drawing, cam_operations=tuple(
                updated if row.id == operation.id else row for row in doc.drawing.cam_operations)))
            self._changed()
        return {"operation_id": operation.id, "revision": doc.revision, "changed": changed}

    def _relief_playback_snapshot(self, operation_id: str, spec: dict, document_id: str,
                                  expected_revision: int) -> relief_playback.PlaybackSnapshot:
        self._write_guard(document_id, expected_revision)
        spacing = relief_playback.parameters(spec)
        source = self._read_saved_relief_snapshot(operation_id, document_id, expected_revision)
        playback = relief_playback.build(source, spacing)
        self._write_guard(document_id, expected_revision)
        return playback

    def inspect_relief_playback(self, operation_id: str, spec: dict, document_id: str,
                               expected_revision: int) -> dict:
        return self._sampled_relief_summary(self._relief_playback_snapshot, operation_id, spec,
                                            document_id, expected_revision)

    def _sampled_relief_summary(self, solve, operation_id, spec, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        summary = solve(operation_id, spec, document_id, expected_revision).summary()
        # The model is frozen; its response must still belong to the live drawing after projection.
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "浮雕名义样点摘要期间工程已变化。")
        return summary

    def _relief_playback_explicit_points_snapshot(
            self, operation_id, spec, source_plan_hash, document_id, expected_revision, *,
            reviewed: relief_job.SavedReliefSnapshot | None = None,
    ) -> relief_playback.ExplicitPlaybackSnapshot:
        """Share current-source validation with the desktop's already reviewed v10 snapshot."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._require_relief_hash(source_plan_hash)
        if type(spec) is not dict or spec.keys() != {"points_work_mm"}:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确声明唯一的工件样点参数 points_work_mm。")
        points = planar_playback.probe_coordinates(spec["points_work_mm"], max_count=relief_playback.MAX_EXPLICIT_POINTS,
                                                    exact=True)
        _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "原矩形浮雕工序已过期；请按原声明重算并明确确认。")
        setup, stages = relief_process.parameters(info["parameters"])
        relief_playback.explicit_point_domain(points, setup["bounds_work_mm"])
        saved = reviewed if reviewed is not None else self._read_saved_relief_snapshot(
            operation_id, document_id, expected_revision)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "复算同刀矩形浮雕期间原工程已变化。")
        if (type(saved) is not relief_job.SavedReliefSnapshot or saved.scope != relief_job.SAVED_SCOPE
                or saved.operation_id != operation.id or type(saved.preview) is not relief_process.ProcessSnapshot
                or saved.plan_hash != source_plan_hash
                or saved.plan_hash != relief_job.saved_plan_identity(operation, saved.preview.plan_hash, saved.scope)):
            raise WorkbenchError("PREVIEW_MISMATCH", "明确样点须绑定同一当前原矩形已存工序的完整复算摘要。")
        source = saved.preview.source
        if (type(source) is not relief_finishing.ReliefSnapshot or source.scope != relief_finishing.SCOPE
                or source.keepout_witnesses or not 1 <= len(source.steps) <= relief_process.MAX_STEPS
                or (source.document_id, source.revision, source.grid_id) != (document_id, expected_revision, grid.id)
                or source.parameters != setup or source.boundary_id != relief_finishing.boundary_identity(setup)
                or tuple(plan.stage for plan in saved.preview.stages) != stages
                or source.plan_hash != relief_finishing.plan_identity(doc.id, expected_revision, grid, source.scope,
                                                                      source.boundary_id, setup, source.steps)):
            raise WorkbenchError("PREVIEW_MISMATCH", "样点原 S19 网格、工件系、同刀阶段或完整来源动作不符。")
        result = relief_playback.build_explicit(saved, points)
        if (type(result) is not relief_playback.ExplicitPlaybackSnapshot or result.source is not saved
                or result.points_work_mm != points):
            raise WorkbenchError("PREVIEW_MISMATCH", "冻结明确样点不属于当前原工序或手填工件坐标。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "计算明确工件样点期间原工程已变化。")
        return result

    def inspect_relief_playback_explicit_points(self, operation_id: str, spec: dict, source_plan_hash: str,
                                                 document_id: str, expected_revision: int) -> dict:
        """Only the current saved same-tool v10 original rectangular process, by explicit work XY."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        result = self._relief_playback_explicit_points_snapshot(
            operation_id, spec, source_plan_hash, document_id, expected_revision,
        ).summary()
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "明确工件样点摘要期间原工程已变化。")
        return result

    def _relief_playback_l_boundary_snapshot(self, operation_id: str, spec: dict, document_id: str,
                                             expected_revision: int) -> relief_playback.LPlaybackSnapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        spacing = relief_playback.parameters(spec)
        _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                expected_type=LReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "L 浮雕工序已过期；请重算预览并确认。")
        saved = self._read_saved_relief_snapshot(operation_id, document_id, expected_revision,
                                                expected_type=LReliefOperation)
        self._require_l_playback_source(saved, operation, grid, info, document_id, expected_revision)
        playback = relief_playback.build_l(saved, spacing)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "L 浮雕样点计算期间工程已变化。")
        if (not isinstance(playback, relief_playback.LPlaybackSnapshot) or playback.source is not saved
                or playback.corner != operation.corner_cutout_work_mm or playback.spacing != spacing):
            raise WorkbenchError("PREVIEW_MISMATCH", "L 浮雕样点模型不属于本次已存工序、原缺角和采样间距。")
        return playback

    def _require_l_playback_source(self, saved, operation, grid, info, document_id, expected_revision):
        if (not isinstance(saved, relief_job.SavedReliefSnapshot) or saved.scope != relief_job.L_SAVED_SCOPE
                or saved.operation_id != operation.id or not isinstance(saved.preview, relief_process.ProcessSnapshot)):
            raise WorkbenchError("PREVIEW_MISMATCH", "L 播放必须来自同一已存 L 浮雕工序。")
        source = saved.preview.source
        params = info["parameters"]["setup"] | {"corner_cutout_work_mm": info["corner_cutout_work_mm"]}
        _, stages = relief_process.parameters(info["parameters"])
        if (not isinstance(source, relief_finishing.ReliefSnapshot) or source.scope != relief_finishing.L_SCOPE
                or (source.document_id, source.revision, source.grid_id) != (document_id, expected_revision, grid.id)
                or source.parameters != params or source.boundary_id != relief_finishing.boundary_identity(params)
                or tuple(plan.stage for plan in saved.preview.stages) != stages
                or saved.plan_hash != relief_job.saved_plan_identity(operation, saved.preview.plan_hash, saved.scope)):
            raise WorkbenchError("PREVIEW_MISMATCH", "L 播放的工件、网格、原缺角或已存动作来源不符。")
        self._require_relief_l_view_plan(source, document_id, expected_revision)

    def _require_l_playback_view(self, snapshot, operation_id, spec, document_id, expected_revision):
        doc, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                  expected_type=LReliefOperation)
        drawing = doc.drawing
        spacing = relief_playback.parameters(spec)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "L 浮雕工序已过期；请重算预览并确认。")
        if (not isinstance(snapshot, relief_playback.LPlaybackSnapshot) or snapshot.spacing != spacing
                or snapshot.corner != operation.corner_cutout_work_mm
                or snapshot.bounds != tuple(info["parameters"]["setup"]["bounds_work_mm"])):
            raise WorkbenchError("PREVIEW_MISMATCH", "冻结 L 播放不属于当前原边界或采样声明。")
        saved = snapshot.source
        self._require_l_playback_source(saved, operation, grid, info, document_id, expected_revision)
        if saved.preview.plan_hash != relief_process.plan_identity(saved.preview.source, saved.preview.stages, saved.steps):
            raise WorkbenchError("PREVIEW_MISMATCH", "冻结 L 播放的原分层动作和摘要不一致。")
        relief_playback.require_l_view_identity(snapshot)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "L 浮雕样点显示期间工程已变化。")

    def inspect_relief_playback_l_boundary(self, operation_id: str, spec: dict, document_id: str,
                                           expected_revision: int) -> dict:
        return self._sampled_relief_summary(self._relief_playback_l_boundary_snapshot, operation_id, spec,
                                            document_id, expected_revision)

    def _relief_playback_keepout_snapshot(self, operation_id: str, spec: dict, document_id: str,
                                          expected_revision: int, *,
                                          reviewed: relief_job.SavedReliefSnapshot | None = None
                                          ) -> relief_playback.KeepoutPlaybackSnapshot:
        """Use the same v16 checks for a fresh MCP read or a desktop's already reviewed snapshot."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(spec) is not dict or spec.keys() != {"points_work_mm"}:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确声明唯一的工件样点参数 points_work_mm。")
        points = planar_playback.probe_coordinates(spec["points_work_mm"],
                                                    max_count=relief_playback.MAX_KEEP_OUT_POINTS, exact=True)
        _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=KeepoutReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "保留框浮雕工序已过期；请按原声明重算并明确确认。")
        setup, stages = relief_process.parameters(info["parameters"])
        relief_playback.explicit_point_domain(points, setup["bounds_work_mm"])
        saved = reviewed if reviewed is not None else self._read_saved_relief_snapshot(
            operation_id, document_id, expected_revision, expected_type=KeepoutReliefOperation)
        if (not isinstance(saved, relief_job.SavedReliefSnapshot) or saved.scope != relief_job.KEEP_OUT_SAVED_SCOPE
                or saved.operation_id != operation.id or not isinstance(saved.preview, relief_process.ProcessSnapshot)):
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框播放必须来自同一已存保留框工序。")
        source = saved.preview.source
        declared = setup | {"keepout_work_mm": list(operation.keepout_work_mm)}
        if (not isinstance(source, relief_finishing.ReliefSnapshot) or source.scope != relief_finishing.KEEP_OUT_SCOPE
                or (source.document_id, source.revision, source.grid_id) != (document_id, expected_revision, grid.id)
                or source.parameters != declared or source.boundary_id != relief_finishing.boundary_identity(declared)
                or tuple(plan.stage for plan in saved.preview.stages) != stages
                or saved.plan_hash != relief_job.saved_plan_identity(operation, saved.preview.plan_hash, saved.scope)):
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框播放的网格、原声明、阶段或已存来源不符。")
        self._require_relief_keepout_view_plan(source, document_id, expected_revision)
        snapshot = relief_playback.build_keepout(saved, points)
        if (not isinstance(snapshot, relief_playback.KeepoutPlaybackSnapshot) or snapshot.source is not saved
                or snapshot.keepout != operation.keepout_work_mm or snapshot.points_work_mm != points):
            raise WorkbenchError("PREVIEW_MISMATCH", "保留框名义样点不属于本次已存工序或明确坐标。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "保留框名义样点计算期间工程已变化。")
        return snapshot

    def inspect_relief_playback_rectangular_keepout(self, operation_id: str, spec: dict, document_id: str,
                                                    expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        summary = self._relief_playback_keepout_snapshot(operation_id, spec, document_id, expected_revision).summary()
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "保留框名义样点摘要期间工程已变化。")
        return summary

    def _relief_playback_two_tools_snapshot(
            self, operation_id: str, spec: dict, document_id: str, expected_revision: int, *,
            reviewed: relief_job.SavedTwoToolReliefSnapshot | None = None
    ) -> relief_two_tool_playback.TwoToolPlaybackSnapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(spec) is not dict or spec.keys() != {"points_work_mm"}:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确声明唯一的双刀共用工件样点参数 points_work_mm。")
        points = planar_playback.probe_coordinates(spec["points_work_mm"], max_count=relief_two_tool_playback.MAX_POINTS,
                                                    exact=True)
        _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=TwoToolReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "双刀复核项已过期；请先重算双相并明确确认。")
        stock_id, material_id, declarations = relief_two_tools.parameters(info["parameters"])
        rough_setup, _ = declarations[0]
        relief_playback.explicit_point_domain(points, rough_setup["bounds_work_mm"])
        saved = reviewed if reviewed is not None else self._read_saved_two_tool_relief(
            operation_id, document_id, expected_revision)
        if (not isinstance(saved, relief_job.SavedTwoToolReliefSnapshot)
                or saved.operation_id != operation.id or not isinstance(saved.preview, relief_two_tools.TwoToolPreview)
                or (saved.preview.stock_id, saved.preview.material_id) != (stock_id, material_id)
                or len(saved.preview.phases) != len(declarations)
                or saved.plan_hash != relief_job.saved_plan_identity(operation, saved.preview.plan_hash,
                                                                    relief_job.TWO_TOOL_SAVED_SCOPE)):
            raise WorkbenchError("PREVIEW_MISMATCH", "双刀播放摘要不属于同一已存复核项。")
        # Desktop may reuse only this exact native read, rechecking its
        # immutable two-phase evidence without solving its paths again.
        if reviewed is not None:
            relief_two_tools.require_native_binding(saved.preview, grid, info["parameters"], document_id,
                                                    expected_revision)
        for phase, (setup, stage) in zip(saved.preview.phases, declarations, strict=True):
            source = phase.snapshot.source
            if ((source.document_id, source.revision, source.grid_id) != (document_id, expected_revision, grid.id)
                    or source.parameters != setup or len(phase.snapshot.stages) != 1
                    or phase.snapshot.stages[0].stage != stage):
                raise WorkbenchError("PREVIEW_MISMATCH", "两相样点须沿用当前原工程、网格及各自声明的刀具与阶段。")
        snapshot = relief_two_tool_playback.build(saved, points)
        if snapshot.source is not saved or snapshot.points_work_mm != points:
            raise WorkbenchError("PREVIEW_MISMATCH", "冻结双刀播放不是当前原工序和明确工件 XY。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "双刀名义样点构建期间工程已变化。")
        return snapshot

    def inspect_relief_playback_two_tools(self, operation_id: str, spec: dict, document_id: str,
                                          expected_revision: int) -> dict:
        """Read two independent nominal histories on the same explicit workpiece XY."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        report = self._relief_playback_two_tools_snapshot(operation_id, spec, document_id, expected_revision).summary()
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "双刀名义样点摘要期间工程已变化。")
        return report

    def read_relief_playback_two_tools_frame(
            self, operation_id: str, spec: dict, phase: str, frame_index: int, playback_hash: str,
            document_id: str, expected_revision: int, *, offset: int = 0, limit: int = 50
    ) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if (type(phase) is not str or phase not in relief_two_tools.PHASES
                or type(frame_index) is not int or not 0 <= frame_index <= relief_process.MAX_LAYERS
                or type(offset) is not int or not 0 <= offset <= relief_two_tool_playback.MAX_POINTS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确指定一个双刀阶段、有效层帧、点偏移及每页样点数。")
        self._require_relief_hash(playback_hash)
        snapshot = self._relief_playback_two_tools_snapshot(operation_id, spec, document_id, expected_revision)
        if snapshot.playback_hash != playback_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "双刀工序、原工程版本、真实路径或样点已变化。")
        page = snapshot.page(phase, frame_index, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "双刀名义样点分页期间工程已变化。")
        return page

    def _relief_playback_rough_ball_snapshot(
            self, operation_id: str, spec: dict, source_plan_hash: str, document_id: str, expected_revision: int, *,
            reviewed: relief_job.SavedRoughBallReliefSnapshot | None = None
    ) -> relief_rough_ball_playback.RoughBallPlaybackSnapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._require_relief_hash(source_plan_hash)
        if type(spec) is not dict or spec.keys() != {"points_work_mm"}:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确声明唯一的共用工件样点参数 points_work_mm。")
        points = planar_playback.probe_coordinates(spec["points_work_mm"],
                                                    max_count=relief_rough_ball_playback.MAX_POINTS, exact=True)
        _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=RoughBallReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "平底粗与球刀精复核项已过期；请先重算完整两相并明确确认。")
        rough_setup = info["parameters"]["phases"][0]["setup"]
        relief_playback.explicit_point_domain(points, rough_setup["bounds_work_mm"])
        saved = (reviewed if reviewed is not None else
                 self._read_saved_rough_ball_relief(operation_id, document_id, expected_revision))
        if (type(saved) is not relief_job.SavedRoughBallReliefSnapshot
                or saved.scope != relief_job.ROUGH_BALL_SAVED_SCOPE or saved.operation_id != operation.id
                or type(saved.preview) is not relief_rough_ball.RoughBallReview
                or saved.plan_hash != source_plan_hash
                or saved.plan_hash != relief_job.saved_plan_identity(operation, saved.preview.plan_hash,
                                                                     relief_job.ROUGH_BALL_SAVED_SCOPE)):
            raise WorkbenchError("PREVIEW_MISMATCH", "样点须绑定当前 v20 已存两相的完整复算，不接受试算或刷新候选。")
        relief_rough_ball.require_current(saved.preview, grid, info["parameters"], document_id, expected_revision)
        snapshot = relief_rough_ball_playback.build(saved, points)
        if snapshot.source is not saved or snapshot.points_work_mm != points:
            raise WorkbenchError("PREVIEW_MISMATCH", "冻结样点不是当前所选已存两相与明确工件 XY。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "两相样点构建期间工程已变化。")
        return snapshot

    def inspect_relief_rough_ball_finish_allowance(
            self, operation_id: str, source_plan_hash: str, action_indices: list[int],
            max_nominal_vertical_allowance_mm: float, document_id: str, expected_revision: int) -> dict:
        """Review only selected real ball cuts against conservative nominal rough sweep certificates."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._require_relief_hash(source_plan_hash)
        indices, cap = relief_rough_ball_allowance.arguments(action_indices, max_nominal_vertical_allowance_mm)
        _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=RoughBallReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "平底粗与球刀精复核项已过期；只接受当前已存两相。")
        saved = self._read_saved_rough_ball_relief(operation_id, document_id, expected_revision)
        if (type(saved) is not relief_job.SavedRoughBallReliefSnapshot
                or saved.operation_id != operation.id or saved.scope != relief_job.ROUGH_BALL_SAVED_SCOPE
                or saved.plan_hash != source_plan_hash or type(saved.preview) is not relief_rough_ball.RoughBallReview
                or saved.plan_hash != relief_job.saved_plan_identity(operation, saved.preview.plan_hash,
                                                                     relief_job.ROUGH_BALL_SAVED_SCOPE)):
            raise WorkbenchError("PREVIEW_MISMATCH", "名义余量须绑定当前 v20 已存且已复算的完整两相。")
        relief_rough_ball.require_current(saved.preview, grid, info["parameters"], document_id, expected_revision)
        result = relief_rough_ball_allowance.build(saved, indices, cap)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "名义余量证据构建期间原工程已变化，不返回旧报告。")
        return result

    def inspect_relief_playback_rough_ball_finish(self, operation_id: str, spec: dict, source_plan_hash: str,
                                                  document_id: str, expected_revision: int) -> dict:
        """Validate both v20 phases before returning any nominal point history."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        snapshot = self._relief_playback_rough_ball_snapshot(operation_id, spec, source_plan_hash,
                                                             document_id, expected_revision)
        result = snapshot.summary()
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "两相样点摘要期间工程已变化。")
        return result

    def read_relief_playback_rough_ball_finish_frame(
            self, operation_id: str, spec: dict, source_plan_hash: str, phase: str, frame_index: int,
            playback_hash: str, document_id: str, expected_revision: int, *, offset: int = 0, limit: int = 50
    ) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if (type(phase) is not str or phase not in relief_rough_ball.PHASES
                or type(frame_index) is not int or not 0 <= frame_index <= relief_process.MAX_LAYERS
                or type(offset) is not int or not 0 <= offset <= relief_rough_ball_playback.MAX_POINTS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确指定相、有效层帧、样点偏移和每页 1–100 点。")
        self._require_relief_hash(playback_hash)
        snapshot = self._relief_playback_rough_ball_snapshot(operation_id, spec, source_plan_hash,
                                                             document_id, expected_revision)
        if snapshot.playback_hash != playback_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "原工程、v20 配方、完整动作或明确样点已变化。")
        page = snapshot.page(phase, frame_index, offset, limit)
        snapshot.require_frozen_page(page, phase, frame_index, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "两相样点分页期间工程已变化。")
        return page

    def read_relief_playback_frame(self, operation_id: str, spec: dict, frame_index: int, playback_hash: str,
                                  document_id: str, expected_revision: int, *, offset: int = 0, limit: int = 50) -> dict:
        return self._page_relief_playback(self._relief_playback_snapshot, operation_id, spec, frame_index, playback_hash,
                                          document_id, expected_revision, offset, limit)

    def read_relief_playback_explicit_points_frame(
            self, operation_id: str, spec: dict, source_plan_hash: str, frame_index: int, playback_hash: str,
            document_id: str, expected_revision: int, *, offset: int = 0, limit: int = 50) -> dict:
        if type(offset) is not int or not 0 <= offset <= relief_playback.MAX_EXPLICIT_POINTS:
            raise WorkbenchError("INVALID_ARGUMENT", "明确工件样点的分页偏移无效。")

        def solve(operation_id, spec, document_id, expected_revision):
            return self._relief_playback_explicit_points_snapshot(operation_id, spec, source_plan_hash,
                                                                  document_id, expected_revision)

        return self._page_relief_playback(solve, operation_id, spec, frame_index, playback_hash, document_id,
                                          expected_revision, offset, limit,
                                          projection_error="明确工件样点分页期间原工程已变化。")

    def read_relief_playback_l_boundary_frame(self, operation_id: str, spec: dict, frame_index: int, playback_hash: str,
                                              document_id: str, expected_revision: int, *, offset: int = 0,
                                              limit: int = 50) -> dict:
        return self._page_relief_playback(self._relief_playback_l_boundary_snapshot, operation_id, spec, frame_index,
                                          playback_hash, document_id, expected_revision, offset, limit)

    def read_relief_playback_rectangular_keepout_frame(
            self, operation_id: str, spec: dict, frame_index: int, playback_hash: str, document_id: str,
            expected_revision: int, *, offset: int = 0, limit: int = 50) -> dict:
        return self._page_relief_playback(self._relief_playback_keepout_snapshot, operation_id, spec, frame_index,
                                          playback_hash, document_id, expected_revision, offset, limit,
                                          projection_error="保留框名义样点分页期间工程已变化。")

    def _page_relief_playback(self, solve, operation_id, spec, frame_index, playback_hash,
                              document_id, expected_revision, offset, limit, *,
                              projection_error="浮雕名义样点分页期间工程已变化。"):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if (type(frame_index) is not int or not 0 <= frame_index <= relief_process.MAX_LAYERS
                or type(offset) is not int or not 0 <= offset <= relief_playback.MAX_POINTS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定有效的浮雕播放帧、分页偏移和每页点数（1 至 100）。")
        self._require_relief_hash(playback_hash)
        snapshot = solve(operation_id, spec, document_id, expected_revision)
        if snapshot.playback_hash != playback_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "工序、工程版本或采样设置已变化，请重新读取播放摘要。")
        if frame_index >= len(snapshot.frames) or offset > len(snapshot.frames[frame_index].points):
            raise WorkbenchError("INVALID_ARGUMENT", "帧序号或点偏移超出此播放模型。")
        page = snapshot.page(frame_index, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", projection_error)
        return page

    def _saved_planar_playback_source(self, operation_id: str, document_id: str,
                                      expected_revision: int) -> planar_playback.Source:
        """Share the saved S14 membership, S13 and S21 guards for both S22 readers."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        model, context = self._offline_toolpath_model([operation_id], document_id, expected_revision)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "已存二维工序复核期间图纸已变化。")
        if (len(model.operations) != 1 or model.operations[0].operation_id != operation_id
                or context.get("document_id") != document_id or context.get("revision") != expected_revision):
            raise WorkbenchError("PREVIEW_MISMATCH", "统一刀路不属于当前选择的已存二维工序。")
        operation, = model.operations
        entry = next((row for row in drawing.cam_operations if row.id == operation_id), None)
        if not isinstance(entry, CamOperation) or entry.machining_setup_json is None:
            raise WorkbenchError("TOOLPATH_SETUP_REQUIRED", "已存二维工序没有当前声明的 S13 工件及刀具。")
        stock = json.loads(entry.machining_setup_json)["stock"]
        safe = json.loads(entry.settings_json)["safety_z_mm"]
        return planar_playback.Source(document_id, expected_revision, context["model_hash"],
                                      operation, stock["stock_id"], tuple(stock["bounds_work_mm"]),
                                      stock["thickness_mm"], safe)

    def _planar_playback_snapshot(self, operation_id: str, spec: dict, document_id: str,
                                  expected_revision: int) -> planar_playback.PlanarPlaybackSnapshot:
        self._write_guard(document_id, expected_revision)
        spacing = relief_playback.parameters(spec, error_code="INVALID_PLANAR_PLAYBACK_SETUP")
        source = self._saved_planar_playback_source(operation_id, document_id, expected_revision)
        playback = planar_playback.build(source, spacing)
        self._write_guard(document_id, expected_revision)
        return playback

    def inspect_planar_playback(self, operation_id: str, spec: dict, document_id: str,
                               expected_revision: int) -> dict:
        return self._planar_playback_snapshot(operation_id, spec, document_id, expected_revision).summary()

    @staticmethod
    def _guard_saved_planar_cell_ids(operation_id, model_hash):
        if (type(operation_id) is not str or not 1 <= len(operation_id) <= 128
                or type(model_hash) is not str or len(model_hash) != 64
                or any(c not in "0123456789abcdef" for c in model_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供一个已存工序 ID 和当前单工序的 S14 模型摘要。")

    def _saved_planar_cell_source(self, operation_id, model_hash, document_id, expected_revision):
        source = self._saved_planar_playback_source(operation_id, document_id, expected_revision)
        if source.model_hash != model_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "工序、版本或路径已变化，请重新读取此单工序的 S14 模型摘要。")
        return source

    def _verify_saved_planar_cell_model(self, source):
        digest = self._offline_toolpath_hash(toolpath_model.Toolpath((source.operation,)), source.document_id, source.revision)
        if digest != source.model_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "已存二维工序的实际 S14 动作与当前模型摘要不符。")

    def inspect_planar_playback_cells(
        self, operation_id: str, model_hash: str, cells_work_xy_mm: list[list[float]],
        document_id: str, expected_revision: int,
    ) -> dict:
        """Whole-cell evidence for one current, enabled, saved straight planar path."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_saved_planar_cell_ids(operation_id, model_hash)
        cells = planar_playback.probe_cells(cells_work_xy_mm)
        source = self._saved_planar_cell_source(operation_id, model_hash, document_id, expected_revision)
        evidence = planar_playback.probe_saved_cells(source, cells)
        operation = source.operation
        self._verify_saved_planar_cell_model(source)
        result = {
            "scope": planar_playback.SAVED_CELL_SCOPE, "schema_version": 1, "units": "mm",
            "document_id": document_id, "revision": expected_revision, "operation_id": operation_id,
            "source_model_hash": model_hash, "source": operation.source.as_dict(), "tool": operation.tool.as_dict(),
            "frame": operation.frame.as_dict(), "stock": source.stock(), "safety_z_mm": source.safety_z_mm,
            "model": "single_cut_closed_flat_end_capsule", "coverage_verified": False,
            "physical_verified": False, "machine_ready": False, **evidence,
        }
        digest = cam.canonical_digest(result)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "已存工序整格复核期间图纸已变化，不返回任何结果。")
        return result | {"cell_probe_hash": digest}

    def inspect_planar_playback_cell_union(
        self, operation_id: str, model_hash: str, target_z_mm: float, cells_work_xy_mm: list[list[float]],
        document_id: str, expected_revision: int,
    ) -> dict:
        """Cover each leaf by one actual straight cut; report only complete local proofs."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_saved_planar_cell_ids(operation_id, model_hash)
        cells = planar_cell_union.request_cells(cells_work_xy_mm)
        target = planar_cell_union.request_depth(target_z_mm)
        source = self._saved_planar_cell_source(operation_id, model_hash, document_id, expected_revision)
        partition = planar_cell_union.prepare(source, cells, target)
        self._verify_saved_planar_cell_model(source)
        evidence = planar_cell_union.certify(partition)
        operation = source.operation
        result = {
            "scope": planar_cell_union.SCOPE, "schema_version": 1, "units": "mm",
            "document_id": document_id, "revision": expected_revision, "operation_id": operation_id,
            "source_model_hash": model_hash, "source": operation.source.as_dict(), "tool": operation.tool.as_dict(),
            "frame": operation.frame.as_dict(), "stock": source.stock(), "safety_z_mm": source.safety_z_mm,
            "model": "exact_dyadic_partition_of_closed_flat_end_capsules",
            "coverage_verified": False, "physical_verified": False, "machine_ready": False, **evidence,
        }
        response = planar_cell_union.bind_report(result)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "已存工序联合复核期间图纸已变化，不返回任何结果。")
        return response

    def read_planar_playback_frame(self, operation_id: str, spec: dict, frame_index: int, playback_hash: str,
                                  document_id: str, expected_revision: int, *, offset: int = 0, limit: int = 50) -> dict:
        self._write_guard(document_id, expected_revision)
        if (type(frame_index) is not int or not 0 <= frame_index <= planar_playback.MAX_LAYERS
                or type(offset) is not int or not 0 <= offset <= relief_playback.MAX_POINTS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定有效的二维播放帧、分页偏移和每页点数（1 至 100）。")
        self._require_relief_hash(playback_hash)
        snapshot = self._planar_playback_snapshot(operation_id, spec, document_id, expected_revision)
        if snapshot.playback_hash != playback_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "工序、工程版本或采样设置已变化，请重新读取播放摘要。")
        if frame_index >= len(snapshot.frames) or offset > len(snapshot.frames[frame_index].points):
            raise WorkbenchError("INVALID_ARGUMENT", "帧序号或点偏移超出此播放模型。")
        return snapshot.page(frame_index, offset, limit)

    def height_grid_section(self, grid_id: str, document_id: str, start_mm, end_mm, sample_count=51) -> dict:
        from .height_design import grid_section

        doc = self._check(document_id)
        grid = self._height_grid(doc, grid_id)
        return self._calculate(lambda: grid_section(grid, start_mm, end_mm, sample_count))

    def view_height_grid(self, grid_id: str, document_id: str, yaw_deg=-35, pitch_deg=35, max_side=32) -> dict:
        from .height_design import wireframe

        doc = self._check(document_id)
        grid = self._height_grid(doc, grid_id)
        return self._calculate(lambda: wireframe(grid, yaw_deg, pitch_deg, max_side))

    def compare_jdp_dxf_primitive(self, jdp_path: Path | str, dxf_path: Path | str, *,
                                  jdp_layer: str, dxf_layer: str, tolerance_mm: float,
                                  dxf_source_unit: str | None = None) -> dict:
        from .jdp_dxf_compare import compare_jdp_dxf_primitive

        return compare_jdp_dxf_primitive(Path(jdp_path), Path(dxf_path), jdp_layer=jdp_layer, dxf_layer=dxf_layer,
                                        tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit)

    def compare_jdp_dxf_arc(self, jdp_path: Path | str, dxf_path: Path | str, *,
                            jdp_layer: str, dxf_layer: str, tolerance_mm: float,
                            dxf_source_unit: str | None = None) -> dict:
        from .jdp_dxf_compare import compare_jdp_dxf_arc

        return compare_jdp_dxf_arc(Path(jdp_path), Path(dxf_path), jdp_layer=jdp_layer, dxf_layer=dxf_layer,
                                  tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit)

    def compare_jdp_dxf_rounded_rectangle(self, jdp_path: Path | str, dxf_path: Path | str, *,
                                          jdp_layer: str, dxf_layer: str, tolerance_mm: float,
                                          dxf_source_unit: str | None = None) -> dict:
        from .jdp_dxf_rectangle import compare_jdp_dxf_rounded_rectangle

        return compare_jdp_dxf_rounded_rectangle(
            Path(jdp_path), Path(dxf_path), jdp_layer=jdp_layer, dxf_layer=dxf_layer,
            tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit,
        )

    def compare_jdp_dxf_open_line_arc_chain(self, jdp_path: Path | str, dxf_path: Path | str, *,
                                            jdp_layer: str, dxf_layer: str, tolerance_mm: float,
                                            dxf_source_unit: str | None = None) -> dict:
        from .jdp_dxf_open_chain import compare_jdp_dxf_open_line_arc_chain

        return compare_jdp_dxf_open_line_arc_chain(
            Path(jdp_path), Path(dxf_path), jdp_layer=jdp_layer, dxf_layer=dxf_layer,
            tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit,
        )

    def compare_jdp_dxf_extended_open_chain(
        self, *, workspace: Path, jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str,
        dxf_source_unit: str, expected_jdp_sha256: str, expected_dxf_sha256: str,
    ) -> dict:
        from .jdp_dxf_extended_chain import compare_jdp_dxf_extended_open_chain

        return compare_jdp_dxf_extended_open_chain(
            workspace, jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
            dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
            expected_dxf_sha256=expected_dxf_sha256,
        )

    def compare_jdp_dxf_two_arc_open_chain(
        self, *, workspace: Path, jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str,
        dxf_source_unit: str, expected_jdp_sha256: str, expected_dxf_sha256: str,
    ) -> dict:
        from .jdp_dxf_two_arc_chain import compare_jdp_dxf_two_arc_open_chain

        return compare_jdp_dxf_two_arc_open_chain(
            workspace, jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
            dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
            expected_dxf_sha256=expected_dxf_sha256,
        )

    def inspect_rounded_reference_evidence(self, path: str, *, workspace: Path) -> dict:
        from .jdp_rounded_evidence import inspect_rounded_reference_evidence

        return inspect_rounded_reference_evidence(workspace, path)

    def verify_rounded_reference_toolpath(self, path: str, audit_path: str, expected_audit_sha256: str, *,
                                          workspace: Path) -> dict:
        from .jdp_rounded_toolpath import verify_rounded_reference_toolpath

        return verify_rounded_reference_toolpath(workspace, path=path, audit_path=audit_path,
                                                 expected_audit_sha256=expected_audit_sha256)

    def verify_open_chain_source_audit(
        self, jdp_path: str, dxf_path: str, audit_path: str, *, jdp_layer: str, dxf_layer: str,
        expected_jdp_sha256: str, expected_dxf_sha256: str, expected_audit_sha256: str, workspace: Path,
    ) -> dict:
        from .jdp_open_audit import verify_open_chain_source_audit

        return verify_open_chain_source_audit(
            workspace, jdp_path=jdp_path, dxf_path=dxf_path, audit_path=audit_path,
            jdp_layer=jdp_layer, dxf_layer=dxf_layer, expected_jdp_sha256=expected_jdp_sha256,
            expected_dxf_sha256=expected_dxf_sha256, expected_audit_sha256=expected_audit_sha256,
        )

    def verify_extended_trace_offline_audit(
        self, *, workspace: Path, document_id: str, expected_revision: int, entity_id: str,
        audit_path: str, expected_audit_sha256: str, expected_work_origin_mm,
    ) -> dict:
        from .extended_trace_audit import verify_extended_trace_audit

        if type(entity_id) is not str or not 1 <= len(entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一个稳定的四段线稿对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = verify_extended_trace_audit(
            workspace, geometry=entity.geometry, entity_id=entity_id, audit_path=audit_path,
            expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
        )
        self._write_guard(document_id, expected_revision)
        return {"document_id": doc.id, "revision": doc.revision, **result}

    def verify_extended_trace_offline_depth_schedule(
        self, *, workspace: Path, document_id: str, expected_revision: int, entity_id: str,
        audit_path: str, expected_audit_sha256: str, expected_work_origin_mm,
        expected_final_depth_mm: float, expected_max_stepdown_mm: float,
    ) -> dict:
        from .extended_trace_depth_schedule import expected_depth_schedule, verify_depth_schedule

        self._write_guard(document_id, expected_revision)
        expected = expected_depth_schedule(expected_final_depth_mm, expected_max_stepdown_mm)
        verified = self.verify_extended_trace_offline_audit(
            workspace=workspace, document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            audit_path=audit_path, expected_audit_sha256=expected_audit_sha256,
            expected_work_origin_mm=expected_work_origin_mm,
        )
        return verify_depth_schedule(verified, expected)

    def verify_two_arc_trace_offline_audit(
        self, *, workspace: Path, document_id: str, expected_revision: int, entity_id: str,
        audit_path: str, expected_audit_sha256: str, expected_work_origin_mm,
        expected_final_depth_mm: float, expected_max_stepdown_mm: float,
    ) -> dict:
        from .two_arc_trace_audit import verify_two_arc_trace_audit

        if type(entity_id) is not str or not 1 <= len(entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一个开放双真弧线稿的稳定对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = verify_two_arc_trace_audit(
            workspace, geometry=entity.geometry, entity_id=entity_id, audit_path=audit_path,
            expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
            expected_final_depth_mm=expected_final_depth_mm, expected_max_stepdown_mm=expected_max_stepdown_mm,
        )
        self._write_guard(document_id, expected_revision)
        return {"document_id": doc.id, "revision": doc.revision, **result}

    def verify_extended_trace_source_handoff(
        self, *, workspace: Path, document_id: str, expected_revision: int, entity_id: str,
        jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
        expected_jdp_sha256: str, expected_dxf_sha256: str, audit_path: str, expected_audit_sha256: str,
        expected_work_origin_mm, expected_final_depth_mm: float, expected_max_stepdown_mm: float,
    ) -> dict:
        from .extended_trace_handoff import verify_extended_trace_handoff

        if type(entity_id) is not str or not 1 <= len(entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一个稳定的四段线稿对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = verify_extended_trace_handoff(
            workspace, geometry=entity.geometry, entity_id=entity_id,
            jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
            dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
            expected_dxf_sha256=expected_dxf_sha256, audit_path=audit_path, expected_audit_sha256=expected_audit_sha256,
            expected_work_origin_mm=expected_work_origin_mm, expected_final_depth_mm=expected_final_depth_mm,
            expected_max_stepdown_mm=expected_max_stepdown_mm,
        )
        self._write_guard(document_id, expected_revision)
        return {"document_id": doc.id, "revision": doc.revision, **result}

    def verify_two_arc_trace_source_handoff(
        self, *, workspace: Path, document_id: str, expected_revision: int, entity_id: str,
        jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
        expected_jdp_sha256: str, expected_dxf_sha256: str, audit_path: str, expected_audit_sha256: str,
        expected_work_origin_mm, expected_final_depth_mm: float, expected_max_stepdown_mm: float,
    ) -> dict:
        from .two_arc_trace_handoff import verify_two_arc_trace_handoff

        if type(entity_id) is not str or not 1 <= len(entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一个稳定的双真弧线稿对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = verify_two_arc_trace_handoff(
            workspace, geometry=entity.geometry, entity_id=entity_id,
            jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
            dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
            expected_dxf_sha256=expected_dxf_sha256, audit_path=audit_path, expected_audit_sha256=expected_audit_sha256,
            expected_work_origin_mm=expected_work_origin_mm, expected_final_depth_mm=expected_final_depth_mm,
            expected_max_stepdown_mm=expected_max_stepdown_mm,
        )
        self._write_guard(document_id, expected_revision)
        return {"document_id": doc.id, "revision": doc.revision, **result}

    def import_jdp(self, path: Path | str, *, document_id: str, expected_revision: int,
                   source_unit: str | None = None) -> dict:
        from .jdp import read_jdp

        self._replace_guard(document_id, expected_revision)
        source = Path(path).resolve()
        drawing = read_jdp(source, source_unit)
        self._replace_guard(document_id, expected_revision)
        self.document = Document(drawing, source_path=source)
        self._changed()
        return self.get_document()

    def inspect_project_jdp_sources(self, document_id: str, expected_revision: int, *,
                                    source_id: str | None = None, offset: int = 0, limit: int = 50) -> dict:
        from .jdp_project_source import inspect

        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        result = inspect(drawing, source_id, offset, limit, ENTITY_PAGE_LIMIT)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "工程或版本已变化，请重新读取当前状态。")
        return {"document_id": document_id, "revision": expected_revision, **result}

    def import_jdp_design_only(self, path: Path | str, *, document_id: str, expected_revision: int,
                               layer: str | None = None, source_sha256: str | None = None) -> dict:
        from .jdp_sections import read_jdp_design_only

        self._replace_guard(document_id, expected_revision)
        source = Path(path).resolve()
        if layer is None and source_sha256 is None:
            drawing, imported = read_jdp_design_only(source)
        else:
            drawing, imported = read_jdp_design_only(source, layer_name=layer, source_sha256=source_sha256)
        self._replace_guard(document_id, expected_revision)
        self.document = Document(drawing, source_path=source)
        self._changed()
        return {**self.get_document(), "jdp_import": imported}

    @staticmethod
    def _entities(doc: Document, entity_ids: list[str] | tuple[str, ...]) -> list[Entity]:
        if not isinstance(entity_ids, (list, tuple)) or any(not isinstance(key, str) for key in entity_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "对象 ID 需要字符串列表。")
        by_id = {entity.id: entity for entity in doc.drawing.entities}
        try:
            return [by_id[key] for key in dict.fromkeys(entity_ids)]
        except KeyError as error:
            raise WorkbenchError("UNKNOWN_ENTITY", "有对象已不在当前文档中。") from error

    def select_entities(self, entity_ids: list[str]) -> None:
        doc = self.document
        hidden = {layer.name.casefold() for layer in doc.drawing.layers if not layer.visible}
        doc.selection = tuple(entity.id for entity in self._entities(doc, entity_ids)
                              if entity.layer.casefold() not in hidden)
        self._changed()

    def get_selection(self, document_id: str) -> dict:
        doc = self._check(document_id)
        entities = [{"id": item.id, "type": geometry_type(item.geometry)}
                    for item in self._entities(doc, doc.selection)]
        result = {"document_id": doc.id, "revision": doc.revision,
                  "count": len(entities), "entities": entities}
        pick = self._spatial_view_pick
        if pick and pick[:2] == (doc.id, doc.revision):
            result["spatial_view_selection"] = {
                "id": pick[2], "kind": pick[3], "depth_rank": pick[4],
                "hit_object_count": pick[5], "read_only": True,
            }
        return result

    def _candidate_context(self, document_id: str, expected_revision: int,
                           selection_epoch: int | None = None) -> Document:
        doc = self._write_guard(document_id, expected_revision)
        if selection_epoch is not None and doc.selection_epoch != selection_epoch:
            raise WorkbenchError("STALE_SELECTION", "选区已经改变，请重新读取候选。")
        return doc

    def _selection_candidates_snapshot(self, query: dict, document_id: str, expected_revision: int,
                                       *, expected_selection_epoch: int | None = None) -> selection_candidates.Snapshot:
        doc = self._candidate_context(document_id, expected_revision, expected_selection_epoch)
        context = selection_candidates.Context(doc.id, doc.revision, doc.selection_epoch)
        drawing, selection = doc.drawing, doc.selection
        normalized = selection_candidates.parameters(query)
        if normalized.layer is not None:
            normalized = replace(normalized, layer=self._find_layer(doc, normalized.layer).name)
        members = None if normalized.group_id is None else self._drawing_group_members(doc, normalized.group_id)
        snapshot = selection_candidates.build(drawing, selection, normalized, context, members)
        self._candidate_context(document_id, expected_revision, context.selection_epoch)
        return snapshot

    @staticmethod
    def _candidate_page_arguments(offset, limit):
        if (type(offset) is not int or not 0 <= offset <= selection_candidates.MAX_CANDIDATES
                or type(limit) is not int or not 1 <= limit <= ENTITY_PAGE_LIMIT):
            raise WorkbenchError("INVALID_ARGUMENT", "须给有效候选偏移和每页 1 至 100 个结果。")

    def query_selection_candidates(self, query: dict, document_id: str, expected_revision: int, *,
                                   limit: int = 50) -> dict:
        self._candidate_page_arguments(0, limit)
        return self._selection_candidates_snapshot(query, document_id, expected_revision).page(0, limit)

    def _validated_selection_candidates(self, query: dict, candidate_hash: str, document_id: str,
                                        expected_revision: int, expected_selection_epoch: int) -> selection_candidates.Snapshot:
        self._write_guard(document_id, expected_revision)
        if (type(expected_selection_epoch) is not int or expected_selection_epoch < 0
                or not selection_candidates.valid_hash(candidate_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "须给出候选摘要和非负整数选区代数。")
        snapshot = self._selection_candidates_snapshot(query, document_id, expected_revision,
                                                       expected_selection_epoch=expected_selection_epoch)
        if snapshot.candidate_hash != candidate_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "查询或候选与原摘要不符，请重新读取候选。")
        return snapshot

    def read_selection_candidates(self, query: dict, candidate_hash: str, document_id: str, expected_revision: int,
                                  expected_selection_epoch: int, *, offset: int = 0, limit: int = 50) -> dict:
        self._candidate_page_arguments(offset, limit)
        snapshot = self._validated_selection_candidates(
            query, candidate_hash, document_id, expected_revision, expected_selection_epoch)
        return snapshot.page(offset, limit)

    def confirm_selection_candidates(self, query: dict, entity_ids: list[str], candidate_hash: str, document_id: str,
                                      expected_revision: int, expected_selection_epoch: int) -> dict:
        """Replace only the drawing selection with the explicitly confirmed IDs."""
        return self._confirm_selection_candidates_mode(query, entity_ids, candidate_hash, document_id,
                                                       expected_revision, expected_selection_epoch, mode="replace")

    def _confirm_selection_candidates_mode(self, query, entity_ids, candidate_hash, document_id,
                                           expected_revision, expected_selection_epoch, *, mode):
        """Desktop-only add/subtract use the same frozen S28 validation. MCP retains replace."""
        if mode not in ("replace", "add", "remove"):
            raise WorkbenchError("INVALID_ARGUMENT", "未知选区确认方式。")
        selection_candidates.choices(entity_ids)
        requested = tuple(entity_ids)
        snapshot = self._validated_selection_candidates(
            query, candidate_hash, document_id, expected_revision, expected_selection_epoch)
        doc = self._candidate_context(document_id, expected_revision, expected_selection_epoch)
        entities = self._entities(doc, requested)
        self._require_editable(doc, entities)
        eligible = {row.entity_id for row in snapshot.rows if row.visible and not row.locked}
        if any(key not in eligible for key in requested):
            raise WorkbenchError("NOT_SELECTION_CANDIDATE", "所选 ID 不在这次候选范围内，不能更改选区。")
        self._candidate_context(document_id, expected_revision, expected_selection_epoch)
        prior = doc.selection
        if mode == "add":
            existing = set(prior)
            requested = prior + tuple(key for key in requested if key not in existing)
        elif mode == "remove":
            removed = set(requested)
            requested = tuple(key for key in prior if key not in removed)
        changed = requested != prior
        if changed:
            self.select_entities(list(requested))
        return {"document_id": doc.id, "revision": doc.revision, "selection_epoch": doc.selection_epoch,
                "entity_ids": list(doc.selection), "changed": changed}

    def _build_edit_transaction(self, drawing: Drawing, steps: tuple[edit_transaction.Step, ...],
                                document_id: str, revision: int, selection_epoch: int) -> edit_transaction.Review:
        stage = Commands()
        stage.document = Document(drawing)
        context = {"document_id": document_id, "revision": revision, "selection_epoch": selection_epoch}
        return edit_transaction.build(stage, steps, context, self._cam_entry)

    def _edit_transaction_context(self, doc: Document, drawing: Drawing, revision: int,
                                  selection_epoch: int, generation: int) -> None:
        current = self._candidate_context(doc.id, revision, selection_epoch)
        if current is not doc or current.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "原图已不在当前工程，请重新预览编辑。")
        if generation != self._edit_transaction_generation:
            raise WorkbenchError("EDIT_PREVIEW_UNAVAILABLE", "编辑预览已被另一份请求替代。")

    def validate_edit_intent(self, steps: list[dict], units: str, expected_workspace_key: str,
                             expected_document_id: str, expected_revision: int, expected_selection_epoch: int,
                             *, workspace: Path) -> dict:
        """A112: validate an explicit selected-object proposal without issuing any ticket."""
        if type(units) is not str or units != "mm":
            raise WorkbenchError("INVALID_INTENT_UNITS", "请明确给出图纸毫米 units=mm；不自动推断或换算单位。")
        context = dict(expected_workspace_key=expected_workspace_key, expected_document_id=expected_document_id,
                       expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)
        if any(value is None for value in context.values()):
            raise WorkbenchError("INVALID_ARGUMENT", "须给同一次交接报告的完整工作区、工程、版本及选区代数。")
        doc = self.document
        drawing, selection = doc.drawing, doc.selection
        project, source, dirty = doc.project_path, doc.source_path, doc.dirty

        def check_context():
            # Reuse A111's actual workspace/path and continuation guard, not a client path.
            # Only its bounded first row is requested; never infer a target from that row.
            self.read_handoff_context(workspace, **context, limit=1)
            if (self.document is not doc or doc.drawing is not drawing
                    or doc.id != expected_document_id or doc.revision != expected_revision
                    or doc.project_path != project or doc.source_path != source or doc.dirty != dirty):
                raise WorkbenchError("STALE_DOCUMENT", "指令核对期间工程已变化，请重新读取。")
            if doc.selection_epoch != expected_selection_epoch or doc.selection != selection:
                raise WorkbenchError("STALE_SELECTION", "指令核对期间选区已变化，请重新读取。")

        check_context()
        self._require_edit_source_selection(drawing, selection)
        normalized = edit_transaction.parameters(steps)
        if not selection:
            raise WorkbenchError("NO_SELECTION", "当前没有选区，请先在工作台明确选择目标并重新读取交接。")
        # Enforce the same bound before building a second entity index.
        if len(drawing.entities) > edit_transaction.MAX_DOCUMENT_ENTITIES:
            raise WorkbenchError("EDIT_PLAN_LIMIT", "图纸对象数超出这个有界编辑入口的范围。")
        by_id = {entity.id: entity for entity in drawing.entities}
        selected = {key: i for i, key in enumerate(selection)}
        targets = {}
        for index, step in enumerate(normalized, 1):
            for key in step.entity_ids:
                entity = by_id.get(key)
                if entity is None:
                    raise WorkbenchError("UNKNOWN_ENTITY", f"步骤 {index}：指定对象不在当前工程。")
                try:
                    self._require_editable(doc, [entity])
                except WorkbenchError as exc:
                    raise WorkbenchError(exc.code, f"步骤 {index}：{exc}") from exc
                if key not in selected:
                    raise WorkbenchError("TARGET_NOT_SELECTED", f"步骤 {index}：指定对象不在本次选区，请先复核明确 ID。")
                if key not in targets:
                    targets[key] = {"id": key, "selection_index": selected[key],
                                    "type": geometry_type(entity.geometry), "layer": entity.layer}
        # S29 stages and checks all operations on an isolated Drawing/Commands snapshot.
        # A110 guards every non-authorized field there. Do not call preview_edit_transaction:
        # that method issues/replaces a ticket even though it does not write the live drawing.
        self._build_edit_transaction(drawing, normalized, doc.id, expected_revision, expected_selection_epoch)
        report = {
            "scope": "edit_intent_validation", "schema_version": 1, "status": "validated",
            "workspace_key": expected_workspace_key, "document_id": expected_document_id,
            "revision": expected_revision, "selection_epoch": expected_selection_epoch, "units": "mm",
            "selection_count": len(selection), "targeted_entity_ids": list(targets), "targets": list(targets.values()),
            "steps": [{"operation": step.operation, **step.parameters()} for step in normalized],
            "applied": False, "preview_required": True, "confirmation_required": True, "writes_files": False,
        }
        # Informational digest only; this is neither a persisted review nor an approval.
        report["intent_hash"] = cam.canonical_digest(report)
        check_context()
        return report

    def preview_edit_transaction(self, steps: list[dict], document_id: str, expected_revision: int, *,
                                 handoff=None, workspace: Path | None = None) -> dict:
        """Return the ordinary S29 review, or bind an A112 proposal to local human approval."""
        doc = self._candidate_context(document_id, expected_revision)
        if handoff is None:
            return self._preview_edit_transaction_at(steps, doc, doc.drawing, expected_revision, doc.selection_epoch,
                                                     self._edit_transaction_generation)
        if (workspace is None or type(handoff) is not dict
                or handoff.keys() != {"expected_workspace_key", "expected_selection_epoch", "units", "intent_hash"}
                or not selection_candidates.valid_hash(handoff["intent_hash"])):
            raise WorkbenchError("INVALID_ARGUMENT", "接回试算需要完整 A112 工作区、选区代数、单位及指令摘要。")
        key = handoff["expected_workspace_key"]
        epoch = handoff["expected_selection_epoch"]
        context = dict(expected_workspace_key=key, expected_document_id=document_id,
                       expected_revision=expected_revision, expected_selection_epoch=epoch)
        drawing, generation = doc.drawing, self._edit_transaction_generation
        self.read_handoff_context(workspace, **context, limit=1)
        self._edit_transaction_context(doc, drawing, expected_revision, epoch, generation)
        # A new explicit trial in the same current context withdraws the earlier
        # managed proposal even if the new parameters fail. A112 read-only checks
        # alone still never replace, retire, or consume a ticket.
        self._cancel_managed_edit_handoff(workspace)
        generation = self._edit_transaction_generation
        binding = edit_transaction.Handoff(key, handoff["intent_hash"], doc.project_path,
                                           doc.source_path, doc.dirty, doc.selection)
        validation = self.validate_edit_intent(steps, handoff["units"], **context, workspace=workspace)
        if validation["intent_hash"] != binding.intent_hash:
            raise WorkbenchError("INTENT_MISMATCH", "试算参数与 A112 核对摘要不符，请重新核对。")
        self._edit_transaction_context(doc, drawing, expected_revision, epoch, generation)
        if not binding.current(doc):
            raise WorkbenchError("STALE_DOCUMENT", "试算期间工程状态已改变，请重新读取。")
        return self._preview_edit_transaction_at(validation["steps"], doc, drawing, expected_revision,
                                                 epoch, generation, handoff=binding)

    @staticmethod
    def _require_edit_source_selection(drawing: Drawing, selection: tuple[str, ...]) -> None:
        if selection:
            visible_layers = {layer.name.casefold() for layer in drawing.layers if layer.visible}
            selected = set(selection)
            if selected != {entity.id for entity in drawing.entities
                            if entity.id in selected and entity.layer.casefold() in visible_layers}:
                raise WorkbenchError("INVALID_EDIT_SOURCE", "当前选区与图纸不一致，无法保证原样保留选区。")

    def _preview_edit_transaction_at(self, steps: list[dict], doc: Document, drawing: Drawing,
                                     revision: int, epoch: int, previous_generation: int, *,
                                     handoff: edit_transaction.Handoff | None = None) -> dict:
        """Stage the same S29 preview only on the exact snapshot checked by the caller."""
        self._edit_transaction_context(doc, drawing, revision, epoch, previous_generation)
        self._edit_transaction_generation += 1
        generation = self._edit_transaction_generation
        self._edit_transaction_ticket = None
        self._require_edit_source_selection(drawing, doc.selection)
        normalized = edit_transaction.parameters(steps)
        review = self._build_edit_transaction(drawing, normalized, doc.id, revision, epoch)
        self._edit_transaction_context(doc, drawing, revision, epoch, generation)
        ticket = edit_transaction.Ticket(uuid4().hex, doc, drawing, revision, epoch, normalized,
                                         review.plan_hash, monotonic() + edit_transaction.TICKET_SECONDS,
                                         handoff=handoff)
        response = {**review.report, "preview_id": ticket.id, "plan_hash": ticket.plan_hash,
                    "confirmation_required": True, "expires_in_seconds": edit_transaction.TICKET_SECONDS}
        if handoff is not None:
            if not handoff.current(doc):
                raise WorkbenchError("STALE_DOCUMENT", "试算期间工程状态已改变，请重新读取。")
            response.update(workspace_key=handoff.workspace_key, intent_hash=handoff.intent_hash,
                            local_confirmation_required=True, applied=False, writes_files=False)
            # Retain the genuine bounded S29 report, not a caller-supplied display.
            # Decode afresh for the local form; modifying an external response
            # cannot change the content to be reviewed or the live ticket.
            snapshot = json.dumps(response, ensure_ascii=False, allow_nan=False,
                                  separators=(",", ":")).encode("utf-8")
            if len(snapshot) > edit_transaction.MAX_REPORT_BYTES:
                raise WorkbenchError("EDIT_PLAN_LIMIT", "完整接回报告过大，请拆分计划。")
            ticket = replace(ticket, report_json=snapshot)
        self._edit_transaction_context(doc, drawing, revision, epoch, generation)
        self._edit_transaction_ticket = ticket
        return response

    def preview_r12_contour_role_edit(self, document_id: str, expected_revision: int, *, source_id: str,
                                      source_sha256: str, proposals: list[dict]) -> dict:
        """Translate newly marked, explicitly verified R12 originals into one ordinary S29 preview."""
        doc = self._candidate_context(document_id, expected_revision)
        drawing, epoch, generation = doc.drawing, doc.selection_epoch, self._edit_transaction_generation
        # Copy possible valid scalar rows before calling the trusted reviewer; S11 owns all input validation.
        if type(proposals) is list and 1 <= len(proposals) <= MAX_R12_ROLE_PROPOSALS:
            proposals = [item.copy() if type(item) is dict and len(item) == 2 else item for item in proposals]
        review = self.review_r12_contour_roles(doc.id, expected_revision, source_id=source_id,
                                               source_sha256=source_sha256, proposals=proposals)
        self._edit_transaction_context(doc, drawing, expected_revision, epoch, generation)
        if review["status"] == "unknown":
            raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "当前工程没有可核对的原 R12 索引，未建立编辑预览。")
        if review["status"] != "reviewable" or review["all_reviewable"] is not True:
            reasons = "；".join(f"#{row['ordinal']} {', '.join(row['blockers'])}"
                               for row in review["rows"] if row["blockers"])
            raise WorkbenchError("R12_ROLE_REVIEW_BLOCKED", f"整批原件角色核对未通过，未建立编辑预览。{reasons}")

        rows = review["rows"]
        if ((review["document_id"], review["revision"], review["source_id"], review["source_sha256"])
                != (doc.id, expected_revision, source_id, source_sha256)
                or [(row["ordinal"], row["proposed_role"]) for row in rows]
                != [(item["ordinal"], item["role"]) for item in proposals]):
            raise WorkbenchError("PREVIEW_MISMATCH", "原序、工程、来源或提议与本次请求不一致。")

        assignments, planned, noops = [], [], []
        current_roles = dict(drawing.contour_roles)
        for row in rows:
            ordinal, key, proposed = row["ordinal"], row["current_id"], row["proposed_role"]
            if (row["reviewable"] is not True or row["blockers"] or row["geometry_status"] != "unchanged"
                    or key is None or key != row["original_id"] or current_roles.get(key) != row["current_role"]):
                raise WorkbenchError("PREVIEW_MISMATCH", f"原件 #{ordinal} 的当前身份或角色与核对结果不一致。")
            if row["current_role"] == proposed:
                noops.append(ordinal)
            elif row["current_role"] is None and proposed in CONTOUR_ROLES:
                assignments.append({"entity_id": key, "role": proposed})
                planned.append(ordinal)
            else:
                raise WorkbenchError("R12_ROLE_REVIEW_BLOCKED", f"原件 #{ordinal} 已有角色，不允许覆盖或清除。")

        preview = None
        if assignments:
            preview = self._preview_edit_transaction_at(
                [{"operation": "set_contour_roles", "assignments": assignments}],
                doc, drawing, expected_revision, epoch, generation,
            )
        return {"scope": "r12_contour_role_edit_preview", "status": "previewed" if preview else "no_role_changes",
                "review": review, "planned_ordinals": planned, "skipped_noop_ordinals": noops,
                "preview": preview, "applied": False}

    def _edit_transaction_preview_is_current(self, preview_id: str, plan_hash: str, document_id: str,
                                             revision: int, selection_epoch: int) -> bool:
        """Lightweight desktop guard; never refresh or recreate an approval."""
        ticket = self._edit_transaction_ticket
        doc = self.document
        return (ticket is not None and (ticket.id, ticket.plan_hash) == (preview_id, plan_hash)
                and ticket.document is doc and ticket.drawing is doc.drawing
                and doc.id == document_id and ticket.revision == doc.revision == revision
                and ticket.selection_epoch == doc.selection_epoch == selection_epoch
                and (ticket.handoff is None or ticket.handoff.current(doc))
                and monotonic() < ticket.expires_at)

    def _cancel_managed_edit_handoff(self, workspace: Path, *, preview_id=None, plan_hash=None) -> None:
        """On listener shutdown, or failure to deliver one exact trial, never retire unrelated tickets."""
        key = handoff_context.workspace_key(workspace)
        for attr in ("_edit_transaction_ticket", "_edit_transaction_confirming"):
            ticket = getattr(self, attr)
            if (ticket is not None and ticket.handoff is not None and ticket.handoff.workspace_key == key
                    and (preview_id is None or (ticket.id, ticket.plan_hash) == (preview_id, plan_hash))):
                setattr(self, attr, None)

    def _read_managed_edit_handoff(self, workspace: Path, context: dict) -> edit_transaction.Ticket:
        """Local desktop only: retrieve the very ticket bound to the displayed handoff."""
        report = self.read_handoff_context(workspace, **context, limit=1)
        ticket = self._edit_transaction_ticket
        if (ticket is None or ticket.handoff is None or ticket.report_json is None
                or ticket.handoff.workspace_key != report["workspace_key"]
                or not self._edit_transaction_preview_is_current(ticket.id, ticket.plan_hash,
                                                                report["document_id"], report["revision"],
                                                                report["selection_epoch"])):
            raise WorkbenchError("EDIT_PREVIEW_UNAVAILABLE", "没有当前可接回的外部试算，请重新核对后试算。")
        return ticket

    def _dismiss_edit_transaction_preview(self, preview_id: str, plan_hash: str) -> None:
        """Retire only the exact ticket a desktop form owns, including reentrant cancellation."""
        for attr in ("_edit_transaction_ticket", "_edit_transaction_confirming"):
            ticket = getattr(self, attr)
            if ticket is not None and (ticket.id, ticket.plan_hash) == (preview_id, plan_hash):
                setattr(self, attr, None)

    def confirm_edit_transaction(self, preview_id: str, plan_hash: str, document_id: str, expected_revision: int,
                                 expected_selection_epoch: int, confirmed: bool) -> dict:
        """Legacy explicit S29 confirmation; an A113 ticket cannot be approved by a remote bool."""
        return self._confirm_edit_transaction(preview_id, plan_hash, document_id, expected_revision,
                                              expected_selection_epoch, confirmed)

    def _confirm_managed_edit_handoff(self, ticket: edit_transaction.Ticket, workspace: Path) -> dict:
        """Only the local user's visible form calls this private entry, with its exact ticket object."""
        if ticket.handoff is None or ticket.handoff.workspace_key != handoff_context.workspace_key(workspace):
            raise WorkbenchError("WORKSPACE_MISMATCH", "外部试算与当前本机工作区不符。")
        return self._confirm_edit_transaction(ticket.id, ticket.plan_hash, ticket.document.id,
                                              ticket.revision, ticket.selection_epoch, True,
                                              local_ticket=ticket)

    def _confirm_edit_transaction(self, preview_id, plan_hash, document_id, expected_revision,
                                  expected_selection_epoch, confirmed, *, local_ticket=None) -> dict:
        """Independently rebuild and commit exactly one genuine current ticket or nothing."""
        if type(confirmed) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "confirmed 必须是布尔值。")
        if not confirmed:
            raise WorkbenchError("CONFIRMATION_REQUIRED", "请先审阅整批明确计划，再单独明确确认。")
        if (type(expected_selection_epoch) is not int or expected_selection_epoch < 0
                or type(preview_id) is not str or len(preview_id) != 32
                or any(char not in "0123456789abcdef" for char in preview_id)
                or not selection_candidates.valid_hash(plan_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "确认需要有效的预览标识、摘要和选区代数。")
        doc = self._candidate_context(document_id, expected_revision, expected_selection_epoch)
        ticket = self._edit_transaction_ticket
        if ticket is None or ticket.id != preview_id or monotonic() >= ticket.expires_at:
            raise WorkbenchError("EDIT_PREVIEW_UNAVAILABLE", "编辑预览不存在、已过期、已替换或已经用过。")
        if (ticket.document is not doc or ticket.drawing is not doc.drawing or ticket.revision != expected_revision
                or ticket.selection_epoch != expected_selection_epoch or ticket.plan_hash != plan_hash):
            raise WorkbenchError("PREVIEW_MISMATCH", "确认与原预览的工程、版本、选区或摘要不一致。")
        if ticket.handoff is not None:
            if not ticket.handoff.current(doc):
                raise WorkbenchError("STALE_DOCUMENT", "接回试算的工程状态已改变。")
            if local_ticket is not ticket:
                raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "此外部试算须由本机桌面实际审阅并明确确认。")
        elif local_ticket is not None:
            raise WorkbenchError("PREVIEW_MISMATCH", "接回票据与原试算不符。")
        # Consume before staging again; a failed/queued duplicate cannot apply this ticket twice.
        self._edit_transaction_ticket = None
        self._edit_transaction_generation += 1
        generation = self._edit_transaction_generation
        self._edit_transaction_confirming = ticket
        try:
            review = self._build_edit_transaction(ticket.drawing, ticket.steps, document_id,
                                                  expected_revision, expected_selection_epoch)
            if review.plan_hash != ticket.plan_hash:
                raise WorkbenchError("PREVIEW_MISMATCH", "重核后的编辑摘要与已审阅计划不同。")
            if monotonic() >= ticket.expires_at:
                raise WorkbenchError("EDIT_PREVIEW_UNAVAILABLE", "编辑预览在重核时过期，请再次预览。")
            self._edit_transaction_context(doc, ticket.drawing, expected_revision, expected_selection_epoch, generation)
            if self._edit_transaction_confirming is not ticket:
                raise WorkbenchError("EDIT_PREVIEW_UNAVAILABLE", "编辑确认已撤回，请重新预览。")
            if ticket.handoff is not None and not ticket.handoff.current(doc):
                raise WorkbenchError("STALE_DOCUMENT", "接回确认期间工程状态改变，请重新试算。")
            if review.report["changed"]:
                doc.edit(review.drawing)  # Only live edit: one revision and one ordinary undo/redo step.
            response = {"document_id": doc.id, "revision": doc.revision, "selection_epoch": doc.selection_epoch,
                        "plan_hash": ticket.plan_hash, **{key: review.report[key] for key in (
                            "changed", "affected_entity_ids", "newly_stale_operations")}}
            if "newly_stale_project_plans" in review.report:
                response["newly_stale_project_plans"] = review.report["newly_stale_project_plans"]
        finally:
            if self._edit_transaction_confirming is ticket:
                self._edit_transaction_confirming = None
        if response["changed"]:
            self._changed()
        return response

    def preview_drawing_batch(self, items: list[dict], document_id: str, expected_revision: int) -> dict:
        """Review new drawing geometry without changing the document or its selection."""
        return self._drawing_batch.preview(self, items, document_id, expected_revision)

    def dismiss_local_drawing_preview(self, preview_id, plan_hash):
        """Local form teardown: revoke only its own matching batch ticket."""
        self._drawing_batch.dismiss(preview_id, plan_hash)

    def confirm_drawing_batch(self, preview_id: str, plan_hash: str, document_id: str, expected_revision: int,
                              expected_selection_epoch: int, confirmed: bool) -> dict:
        """Accept only the current reviewed batch in one undoable memory edit."""
        return self._drawing_batch.confirm(self, preview_id, plan_hash, document_id, expected_revision,
                                           expected_selection_epoch, confirmed)

    def read_drawing_batch_result(self, result_id: str, result_hash: str, document_id: str, expected_revision: int,
                                  expected_selection_epoch: int) -> dict:
        """Read back the matching actual objects from only the current confirmed result."""
        return self._drawing_batch.read(self, result_id, result_hash, document_id, expected_revision,
                                        expected_selection_epoch)

    def preview_chinese_drawing_task(self, task: str, document_id: str, expected_revision: int) -> dict:
        """Translate only the admitted explicit blank-drawing phrases into a native batch preview."""
        return self._chinese_drawing_tasks.preview(self, task, document_id, expected_revision)

    def _chinese_drawing_preview_current(self, snapshot):
        return self._chinese_drawing_tasks.preview_current(self.document, snapshot)

    def _dismiss_chinese_drawing_preview(self, snapshot):
        self._chinese_drawing_tasks.dismiss(snapshot)

    def confirm_chinese_drawing_task(self, preview_id: str, plan_hash: str, document_id: str, expected_revision: int,
                                     expected_selection_epoch: int, confirmed: bool) -> dict:
        """Apply only the approved current Chinese drawing batch, once and in memory."""
        return self._chinese_drawing_tasks.confirm(self, preview_id, plan_hash, document_id, expected_revision,
                                                   expected_selection_epoch, confirmed)

    def read_chinese_drawing_result(self, result_id: str, result_hash: str, document_id: str, expected_revision: int,
                                    expected_selection_epoch: int) -> dict:
        return self._chinese_drawing_tasks.read(self, result_id, result_hash, document_id, expected_revision,
                                                expected_selection_epoch)

    def prepare_chinese_drawing_rectangle_profile(
            self, result_id: str, result_hash: str, edges: list[dict], spec: dict, setup: dict, intent: str,
            document_id: str, expected_revision: int, expected_selection_epoch: int) -> dict:
        """Review exactly four current Chinese-drawn LINEs, not a computed toolpath."""
        return chinese_drawing_rectangle_profile.prepare(self, result_id, result_hash, edges, spec, setup, intent,
                                                          document_id, expected_revision, expected_selection_epoch)

    def preview_chinese_drawing_rectangle_profile(
            self, result_id: str, result_hash: str, edges: list[dict], spec: dict, setup: dict, intent: str,
            review_hash: str, document_id: str, expected_revision: int, expected_selection_epoch: int, *,
            offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Compute and page the separately reviewed S17 rectangle only, never a device path."""
        return chinese_drawing_rectangle_profile.preview(
            self, result_id, result_hash, edges, spec, setup, intent, review_hash, document_id, expected_revision,
            expected_selection_epoch, offset, limit, model_hash,
        )

    def resolve_chinese_edit_task(self, task: str, document_id: str, expected_revision: int) -> dict:
        return self._chinese_edit_tasks.resolve(self, task, document_id, expected_revision)

    def preview_chinese_edit_task(self, task: str, resolution_hash: str, document_id: str, expected_revision: int,
                                  expected_selection_epoch: int, choices: list[dict]) -> dict:
        return self._chinese_edit_tasks.prepare(self, task, resolution_hash, document_id, expected_revision,
                                                expected_selection_epoch, choices)

    def confirm_chinese_edit_task(self, task_preview_id: str, task_hash: str, document_id: str, expected_revision: int,
                                  expected_selection_epoch: int, confirmed: bool) -> dict:
        return self._chinese_edit_tasks.confirm(self, task_preview_id, task_hash, document_id, expected_revision,
                                                expected_selection_epoch, confirmed)

    def read_chinese_edit_result(self, result_id: str, result_hash: str, document_id: str, expected_revision: int,
                                 expected_selection_epoch: int) -> dict:
        return self._chinese_edit_tasks.read(self, result_id, result_hash, document_id, expected_revision,
                                             expected_selection_epoch)

    def prepare_chinese_edit_engraving_pair(
            self, result_id: str, result_hash: str, spec: dict, document_id: str, expected_revision: int,
            expected_selection_epoch: int) -> dict:
        """Review explicit pair inputs against a real S30 receipt without generating paths."""
        return chinese_edit_engraving_pair.prepare(self, result_id, result_hash, spec, document_id, expected_revision,
                                                    expected_selection_epoch)

    def preview_chinese_edit_engraving_pair(
            self, result_id: str, result_hash: str, spec: dict, handoff_hash: str, document_id: str,
            expected_revision: int, expected_selection_epoch: int, *, operation_index: int = 0, offset: int = 0,
            limit: int = 50, review_hash: str | None = None) -> dict:
        """Calculate both independent S18 lanes; page only after the entire group passes."""
        return chinese_edit_engraving_pair.preview(self, result_id, result_hash, spec, handoff_hash, document_id,
                                                    expected_revision, expected_selection_epoch, operation_index,
                                                    offset, limit, review_hash)

    def confirm_chinese_edit_engraving_pair_plan(
            self, name: str, result_id: str, result_hash: str, spec: dict, handoff_hash: str, review_hash: str,
            document_id: str, expected_revision: int, expected_selection_epoch: int, *, confirmed: bool,
            expected_plan_id: str | None = None, expected_record_hash: str | None = None,
    ) -> dict:
        """Explicitly retain the current S30-reviewed pair as ordinary v19 declarations in memory."""
        return chinese_edit_engraving_pair.confirm_plan(
            self, name, result_id, result_hash, spec, handoff_hash, review_hash, document_id, expected_revision,
            expected_selection_epoch, confirmed=confirmed, expected_plan_id=expected_plan_id,
            expected_record_hash=expected_record_hash,
        )

    def _dismiss_chinese_edit_task_preview(self, preview_id: str, task_hash: str) -> None:
        self._chinese_edit_tasks.dismiss_preview(self, preview_id, task_hash)

    def _chinese_edit_task_preview_is_current(self, preview_id: str, task_hash: str) -> bool:
        return self._chinese_edit_tasks.preview_is_current(self, preview_id, task_hash)

    def _chinese_edit_resolution_is_current(self, resolution_hash: str) -> bool:
        return self._chinese_edit_tasks.resolution_is_current(self, resolution_hash)

    def _chinese_edit_result_is_current(self, result_id: str, result_hash: str) -> bool:
        return self._chinese_edit_tasks.result_is_current(self, result_id, result_hash)

    # These are local UI methods, intentionally not PUBLIC_TOOLS or MCP/IPC.
    def prepare_model_suggestion(self, prompt: str, *, endpoint: str, model: str, document_id: str,
                                 expected_revision: int, expected_selection_epoch: int,
                                 protocol: str = model_suggestion.PROTOCOL) -> dict:
        doc = self._candidate_context(document_id, expected_revision, chinese_edit_task._epoch(expected_selection_epoch))
        return self._model_suggestions.prepare(doc, prompt, endpoint, model, protocol)

    def model_suggestion_review_is_current(self, review_id: str, review_hash: str) -> bool:
        return self._model_suggestions.current(self.document, review_id, review_hash)

    def cancel_model_suggestion(self, review_id: str, review_hash: str) -> bool:
        return self._model_suggestions.cancel(review_id, review_hash)

    def begin_model_suggestion(self, review_id: str, review_hash: str, *, api_token: str, authorized: bool,
                               document_id: str, expected_revision: int,
                               expected_selection_epoch: int) -> model_suggestion.Exchange:
        return self._model_suggestions.begin(self.document, review_id, review_hash, api_token, authorized,
                                             (document_id, expected_revision, expected_selection_epoch))

    def finish_model_suggestion(self, exchange: model_suggestion.Exchange) -> dict:
        return self._model_suggestions.finish(self.document, exchange)

    def send_model_suggestion(self, review_id: str, review_hash: str, *, api_token: str, authorized: bool,
                              document_id: str, expected_revision: int, expected_selection_epoch: int) -> dict:
        """Synchronous local seam; a GUI should use begin, worker run, and finish."""
        exchange = self.begin_model_suggestion(review_id, review_hash, api_token=api_token, authorized=authorized,
                    document_id=document_id, expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)
        exchange.run()
        return self.finish_model_suggestion(exchange)

    def _dismiss_chinese_edit_dxf_preview(self, preview_id: str, export_hash: str) -> None:
        self._chinese_edit_exports.dismiss_preview(preview_id, export_hash)

    def _chinese_edit_dxf_preview_is_current(self, preview_id: str, export_hash: str) -> bool:
        return self._chinese_edit_exports.preview_is_current(self, preview_id, export_hash)

    def _chinese_edit_dxf_receipt_is_current(self, export_id: str, file_sha256: str) -> bool:
        return self._chinese_edit_exports.receipt_is_current(self, export_id, file_sha256)

    def preview_chinese_edit_dxf(self, result_id: str, result_hash: str, filename: str, entity_ids: list[str],
                                 format: str, document_id: str, expected_revision: int, expected_selection_epoch: int,
                                 *, workspace: Path) -> dict:
        return self._chinese_edit_exports.preview(self, workspace, result_id, result_hash, filename, entity_ids, format,
                                                   document_id, expected_revision, expected_selection_epoch)

    def confirm_chinese_edit_dxf(self, result_id: str, result_hash: str, filename: str, export_preview_id: str,
                                 export_hash: str, document_id: str, expected_revision: int, expected_selection_epoch: int,
                                 confirmed: bool, *, workspace: Path) -> dict:
        return self._chinese_edit_exports.confirm(self, workspace, result_id, result_hash, filename, export_preview_id,
                                                   export_hash, document_id, expected_revision, expected_selection_epoch,
                                                   confirmed)

    def read_chinese_edit_dxf(self, result_id: str, result_hash: str, filename: str, export_id: str, file_sha256: str,
                              document_id: str, expected_revision: int, expected_selection_epoch: int,
                              *, workspace: Path) -> dict:
        return self._chinese_edit_exports.read(self, workspace, result_id, result_hash, filename, export_id, file_sha256,
                                                document_id, expected_revision, expected_selection_epoch)

    def preview_chinese_drawing_dxf(self, result_id: str, result_hash: str, filename: str, entity_ids: list[str],
                                    format: str, document_id: str, expected_revision: int, expected_selection_epoch: int,
                                    *, workspace: Path) -> dict:
        return self._chinese_drawing_exports.preview(self, workspace, result_id, result_hash, filename, entity_ids, format,
                                                      document_id, expected_revision, expected_selection_epoch)

    def confirm_chinese_drawing_dxf(self, result_id: str, result_hash: str, filename: str, export_preview_id: str,
                                    export_hash: str, document_id: str, expected_revision: int, expected_selection_epoch: int,
                                    confirmed: bool, *, workspace: Path) -> dict:
        return self._chinese_drawing_exports.confirm(self, workspace, result_id, result_hash, filename, export_preview_id,
                                                      export_hash, document_id, expected_revision, expected_selection_epoch,
                                                      confirmed)

    def read_chinese_drawing_dxf(self, result_id: str, result_hash: str, filename: str, export_id: str, file_sha256: str,
                                 document_id: str, expected_revision: int, expected_selection_epoch: int,
                                 *, workspace: Path) -> dict:
        return self._chinese_drawing_exports.read(self, workspace, result_id, result_hash, filename, export_id, file_sha256,
                                                   document_id, expected_revision, expected_selection_epoch)

    def list_entities(self, document_id: str, expected_revision: int, *, offset: int = 0, limit: int = 50,
                      layer: str | None = None) -> dict:
        """Bounded inventory in drawing order, independent of the desktop selection."""
        doc = self._write_guard(document_id, expected_revision)
        if (type(offset) is not int or offset < 0 or type(limit) is not int
                or not 1 <= limit <= ENTITY_PAGE_LIMIT):
            raise WorkbenchError("INVALID_ARGUMENT", f"分页起点为非负整数，每页 1 至 {ENTITY_PAGE_LIMIT} 个。")
        if layer is not None and (not isinstance(layer, str) or not layer.strip()):
            raise WorkbenchError("INVALID_ARGUMENT", "图层名称必须为非空文字。")
        drawing = doc.drawing
        key = self._find_layer(doc, layer).name.casefold() if layer is not None else None
        pool = (entity for entity in drawing.entities if key is None or entity.layer.casefold() == key)
        # Limit islice arguments even if the caller supplies an arbitrarily large offset.
        start = min(offset, len(drawing.entities))
        page = list(islice(pool, start, start + limit + 1))
        more = len(page) > limit
        return {"document_id": doc.id, "revision": doc.revision, "offset": offset,
                "next_offset": offset + limit if more else None,
                "entities": [{"id": entity.id, "type": geometry_type(entity.geometry), "layer": entity.layer}
                             for entity in page[:limit]]}

    def get_entity(self, document_id: str, entity_id: str, *, review_precision: bool = False,
                   expected_revision: int | None = None) -> dict:
        if type(review_precision) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "精度复核选项必须为布尔值。")
        doc = (self._write_guard(document_id, expected_revision) if review_precision or expected_revision is not None
               else self._check(document_id))
        drawing = doc.drawing
        item, = self._entities(doc, [entity_id])
        if not review_precision:
            return item.as_dict()
        # Return a bounded projection rather than the entire raw coordinate array.
        report = geometry_review.review_geometry(item.geometry)
        if drawing.design_paints:
            report["design_paint"] = design_paint_workflow.inspect_item(drawing, item)
        if isinstance(item.geometry, path_text_workflow.PathText):
            report["baseline_state"] = path_text_workflow.baseline_state(item.geometry, {e.id:e for e in drawing.entities})
            report["baseline_id"] = item.geometry.baseline_id
            report["layout"] = item.geometry.layout_diagnostics()
        if self.document is not doc or doc.drawing is not drawing or doc.revision != expected_revision:
            raise WorkbenchError("STALE_DOCUMENT", "工程或版本已变化，请重新读取当前状态。")
        return {"document_id": doc.id, "revision": expected_revision, "entity_id": item.id,
                "geometry_review": report}

    @staticmethod
    def _drawing_group(doc: Document, group_id: str) -> DrawingGroup:
        if not isinstance(group_id, str) or not group_id:
            raise WorkbenchError("INVALID_ARGUMENT", "需要明确的分组 ID。")
        for group in doc.drawing.groups:
            if group.id == group_id:
                return group
        raise WorkbenchError("UNKNOWN_GROUP", "此分组已不在当前工程中。")

    @staticmethod
    def _group_page(doc: Document, total: int, offset: int, limit: int) -> dict:
        if (type(offset) is not int or offset < 0 or type(limit) is not int
                or not 1 <= limit <= ENTITY_PAGE_LIMIT):
            raise WorkbenchError("INVALID_ARGUMENT", f"分页起点为非负整数，每页 1 至 {ENTITY_PAGE_LIMIT} 项。")
        return {"document_id": doc.id, "revision": doc.revision, "offset": offset, "total": total,
                "next_offset": offset + limit if offset + limit < total else None}

    @staticmethod
    def _group_summary(group: DrawingGroup) -> dict:
        return {"id": group.id, "name": group.name, "parent_id": group.parent_id,
                "member_count": len(group.entity_ids),
                **({"kind": group.kind} if group.kind != "group" else {})}

    def list_drawing_groups(self, document_id: str, expected_revision: int, *, offset=0, limit=50) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        groups = doc.drawing.groups
        page = self._group_page(doc, len(groups), offset, limit)
        return {**page, "groups": [self._group_summary(row) for row in groups[offset:offset + limit]]}

    def get_drawing_group(self, group_id: str, *, document_id: str, expected_revision: int,
                          offset=0, limit=50) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        group = self._drawing_group(doc, group_id)
        page = self._group_page(doc, len(group.entity_ids), offset, limit)
        return {**page, "group": self._group_summary(group), "entity_ids": list(group.entity_ids[offset:offset + limit])}

    def create_drawing_group(self, name: str, entity_ids: list[str], *, document_id: str, expected_revision: int,
                             parent_id: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if not isinstance(entity_ids, (list, tuple)) or not 1 <= len(entity_ids) <= GROUP_MEMBER_LIMIT:
            raise WorkbenchError("INVALID_ARGUMENT", f"每次成组需要 1 至 {GROUP_MEMBER_LIMIT:,} 个对象。")
        entities = self._entities(doc, entity_ids)
        if len(entities) != len(entity_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "组内对象 ID 不得重复。")
        self._require_editable(doc, entities)
        if parent_id is not None:
            self._drawing_group(doc, parent_id)
        member_ids = set(entity_ids)
        groups = doc.drawing.groups
        if any(member_ids.intersection(group.entity_ids) for group in groups):
            raise WorkbenchError("ALREADY_GROUPED", "所选对象已有直接归属，请先解除原分组。")
        group = DrawingGroup(uuid4().hex, name, tuple(entity_ids), parent_id)
        doc.edit(replace(doc.drawing, groups=groups + (group,)))
        self._changed()
        return {**self.get_document(), "group": self._group_summary(group)}

    def rename_drawing_group(self, group_id: str, name: str, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        group = self._drawing_group(doc, group_id)
        changed = group.name != name
        if changed:
            group = replace(group, name=name)
            doc.edit(replace(doc.drawing,
                             groups=tuple(group if row.id == group_id else row for row in doc.drawing.groups)))
            self._changed()
        return {**self.get_document(), "group": self._group_summary(group), "changed": changed}

    def _drawing_group_members(self, doc: Document, group_id: str) -> set[str]:
        group = self._drawing_group(doc, group_id)
        children = {}
        for row in doc.drawing.groups:
            children.setdefault(row.parent_id, []).append(row)
        todo, member_ids = [group], set()
        while todo:
            row = todo.pop()
            member_ids.update(row.entity_ids)
            todo.extend(children.get(row.id, ()))
        return member_ids

    def select_drawing_group(self, group_id: str, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        member_ids = self._drawing_group_members(doc, group_id)
        visible_layers = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
        selection = [item.id for item in doc.drawing.entities
                     if item.id in member_ids and item.layer.casefold() in visible_layers]
        self.select_entities(selection)
        return {"document_id": doc.id, "revision": doc.revision, "group_id": group_id,
                "selected_count": len(selection), "hidden_count": len(member_ids) - len(selection)}

    def ungroup_drawing_group(self, group_id: str, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        group = self._drawing_group(doc, group_id)
        self._require_editable(doc, self._entities(doc, group.entity_ids))
        rows, promoted = [], []
        for row in doc.drawing.groups:
            if row.id != group_id:
                if row.parent_id == group_id:
                    row = replace(row, parent_id=group.parent_id)
                    promoted.append(row.id)
                rows.append(row)
        doc.edit(replace(doc.drawing, groups=tuple(rows)))
        self._changed()
        return {**self.get_document(), "group_id": group_id, "released_count": len(group.entity_ids),
                "promoted_group_ids": promoted}

    @staticmethod
    def _layer_edit_blockers(layer: Layer) -> tuple[str, ...]:
        hidden = ("LAYER_HIDDEN",) if not layer.visible else ()
        return hidden + (("LAYER_LOCKED",) if layer.locked else ())

    @classmethod
    def _require_editable(cls, doc: Document, entities: list[Entity]) -> None:
        layers = {layer.name.casefold(): layer for layer in doc.drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            if cls._layer_edit_blockers(layer):
                raise WorkbenchError("LAYER_NOT_EDITABLE", f"图层 {layer.name} 已锁定或隐藏。")

    def measure_bounds(self, document_id: str, entity_ids: list[str] | None = None) -> dict:
        doc = self._check(document_id)
        entities = doc.drawing.entities if entity_ids is None else self._entities(doc, entity_ids)
        bounds = combined_bounds(item.geometry for item in entities)
        return {"document_id": doc.id, "revision": doc.revision, "units": "mm",
                "count": len(entities), "bounds": bounds.as_dict() if bounds is not None else None}

    def check_part_measurements(self, *, document_id: str, expected_revision: int,
                                units: str, checks: list[dict]) -> dict:
        if not isinstance(document_id, str) or not document_id:
            raise WorkbenchError("INVALID_ARGUMENT", "需要当前工程 ID。")
        doc = self._write_guard(document_id, expected_revision)
        report = part_measurements.compare(doc.drawing.entities, units, checks)
        return {"document_id": doc.id, "revision": doc.revision, **report}

    def inspect_line_engraving_depth_profile(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], sample_fractions: list[float] | None = None,
    ) -> dict:
        from .line_depth_profile import inspect_line

        if not isinstance(entity_id, str) or not entity_id or len(entity_id) > part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一条直线的稳定对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = inspect_line(entity.geometry, work_origin_mm=work_origin_mm, anchors=anchors,
                              sample_fractions=sample_fractions)
        return {"document_id": doc.id, "revision": doc.revision, "entity_id": entity.id, **result}

    def inspect_polyline_engraving_depth_profile(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], sample_fractions: list[float] | None = None,
    ) -> dict:
        from .polyline_depth_profile import inspect_polyline

        if not isinstance(entity_id, str) or not entity_id or len(entity_id) > part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一条开放多段线的稳定对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = inspect_polyline(entity.geometry, work_origin_mm=work_origin_mm, anchors=anchors,
                                  sample_fractions=sample_fractions)
        return {"document_id": doc.id, "revision": doc.revision, "entity_id": entity.id, **result}

    def inspect_arc_engraving_depth_profile(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], sample_fractions: list[float] | None = None,
    ) -> dict:
        from .arc_depth_profile import inspect_arc

        if not isinstance(entity_id, str) or not entity_id or len(entity_id) > part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一条开放圆弧的稳定对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = inspect_arc(entity.geometry, work_origin_mm=work_origin_mm, anchors=anchors,
                             sample_fractions=sample_fractions)
        return {"document_id": doc.id, "revision": doc.revision, "entity_id": entity.id, **result}

    def inspect_mixed_trace_engraving_depth_profile(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], sample_fractions: list[float] | None = None,
    ) -> dict:
        from .mixed_trace_depth_profile import inspect_mixed_trace

        if not isinstance(entity_id, str) or not entity_id or len(entity_id) > part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一条开放直弧混合多段线的稳定对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = inspect_mixed_trace(
            entity.geometry, work_origin_mm=work_origin_mm, anchors=anchors, sample_fractions=sample_fractions,
        )
        return {"document_id": doc.id, "revision": doc.revision, "entity_id": entity.id, **result}

    def inspect_extended_mixed_trace_depth_profile(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], sample_fractions: list[float] | None = None,
    ) -> dict:
        from .extended_mixed_trace_depth import inspect_extended_mixed_trace

        if not isinstance(entity_id, str) or not entity_id or len(entity_id) > part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一条开放四段直弧线稿的稳定对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = inspect_extended_mixed_trace(
            entity.geometry, work_origin_mm=work_origin_mm, anchors=anchors, sample_fractions=sample_fractions,
        )
        return {"document_id": doc.id, "revision": doc.revision, "entity_id": entity.id, **result}

    def inspect_two_arc_trace_depth_profile(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], sample_fractions: list[float] | None = None,
    ) -> dict:
        from .two_arc_trace_depth import inspect_two_arc_trace

        if type(entity_id) is not str or not 1 <= len(entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH:
            raise WorkbenchError("INVALID_ARGUMENT", "需要一条开放双圆弧线稿的稳定对象 ID。")
        doc = self._write_guard(document_id, expected_revision)
        entity, = self._entities(doc, [entity_id])
        result = inspect_two_arc_trace(
            entity.geometry, work_origin_mm=work_origin_mm, anchors=anchors, sample_fractions=sample_fractions,
        )
        return {"document_id": doc.id, "revision": doc.revision, "entity_id": entity.id, **result}

    def render_mixed_trace_engraving_depth_review(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], sample_fractions: list[float] | None = None,
    ) -> dict:
        from .mixed_depth_review import render_review

        report = self.inspect_mixed_trace_engraving_depth_profile(
            document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            work_origin_mm=work_origin_mm, anchors=anchors, sample_fractions=sample_fractions,
        )
        return render_review(report)

    def inspect_mixed_trace_v_groove_width(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], cone: dict, sample_fractions: list[float] | None = None,
    ) -> dict:
        from .mixed_v_groove_width import inspect_widths

        report = self.inspect_mixed_trace_engraving_depth_profile(
            document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            work_origin_mm=work_origin_mm, anchors=anchors, sample_fractions=sample_fractions,
        )
        return inspect_widths(report, cone)

    def inspect_mixed_trace_v_groove_target_width(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, width_anchors: list[dict], cone: dict,
        sample_fractions: list[float] | None = None,
    ) -> dict:
        from .mixed_v_groove_target_width import depth_candidates, verify_width_roundtrip

        candidates, targets = depth_candidates(width_anchors, cone)
        forward = self.inspect_mixed_trace_v_groove_width(
            document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            work_origin_mm=work_origin_mm, anchors=candidates, cone=cone, sample_fractions=sample_fractions,
        )
        return verify_width_roundtrip(forward, candidates, targets)

    def check_mixed_trace_v_groove_width_targets(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], cone: dict, checks: list[dict],
    ) -> dict:
        from .mixed_v_groove_width_check import check_widths, width_targets

        targets = width_targets(checks, cone)
        forward = self.inspect_mixed_trace_v_groove_width(
            document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            work_origin_mm=work_origin_mm, anchors=anchors, cone=cone,
            sample_fractions=[row["fraction"] for row in targets],
        )
        return check_widths(forward, targets)

    def check_mixed_trace_v_groove_width_span(
        self, *, document_id: str, expected_revision: int, entity_id: str,
        work_origin_mm, anchors: list[dict], cone: dict, span: dict,
    ) -> dict:
        from .mixed_v_groove_width_span import check_span, width_span

        request = width_span(span, cone)
        forward = self.inspect_mixed_trace_v_groove_width(
            document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            work_origin_mm=work_origin_mm, anchors=anchors, cone=cone,
            sample_fractions=[request["start_fraction"], request["end_fraction"]],
        )
        return check_span(forward, request)

    def check_mixed_trace_v_groove_width_batch(
        self, *, document_id: str, expected_revision: int, work_origin_mm, cone: dict, cases: list[dict],
    ) -> dict:
        from .mixed_v_groove_width_batch import check_batch, width_cases

        doc = self._write_guard(document_id, expected_revision)
        validated = width_cases(cases, work_origin_mm, cone)

        def evaluate(case: dict) -> dict:
            return self.check_mixed_trace_v_groove_width_span(
                document_id=doc.id, expected_revision=expected_revision, work_origin_mm=work_origin_mm,
                cone=cone, **case,
            )

        return check_batch(validated, evaluate)

    def save_mixed_trace_v_groove_width_plan(
        self, *, workspace: Path, output_path: str, document_id: str, expected_revision: int,
        work_origin_mm, cone: dict, cases: list[dict],
    ) -> dict:
        from .mixed_v_width_review_plan import bind_geometry, write_plan

        report = self.check_mixed_trace_v_groove_width_batch(
            document_id=document_id, expected_revision=expected_revision, work_origin_mm=work_origin_mm,
            cone=cone, cases=cases,
        )
        doc = self._write_guard(document_id, expected_revision)
        bindings = bind_geometry(cases, lambda eid: self._entities(doc, [eid])[0].geometry)
        return write_plan(workspace.resolve(), output_path, report, cases, bindings)

    def inspect_saved_mixed_trace_v_groove_width_plan(
        self, *, workspace: Path, path: str, document_id: str, expected_revision: int,
        expected_sha256: str | None = None,
    ) -> dict:
        from .mixed_v_width_review_plan import SCOPE, VERSION, bind_geometry, finish_read, read_plan

        doc = self._write_guard(document_id, expected_revision)
        workspace = workspace.resolve()
        plan, digest, snapshot = read_plan(workspace, path, expected_sha256)
        bindings = bind_geometry(plan["cases"], lambda eid: self._entities(doc, [eid])[0].geometry)
        cases = [{key: row[key] for key in ("entity_id", "anchors", "span")} for row in plan["cases"]]
        report = self.check_mixed_trace_v_groove_width_batch(
            document_id=document_id, expected_revision=expected_revision,
            work_origin_mm=plan["work_origin_mm"], cone=plan["cone"], cases=cases,
        )
        finish_read(workspace, snapshot)
        self._write_guard(document_id, expected_revision)
        return {"scope": SCOPE, "schema_version": VERSION, "units": "mm", "document_id": doc.id,
                "revision": doc.revision, "plan_sha256": digest,
                "expected_sha256_matched": True if expected_sha256 is not None else None,
                "source_matches": True, "machine_acceptance": "not_assessed", "batch": report,
                "source_bindings": [{"entity_id": case["entity_id"], "geometry_sha256": sha}
                                    for case, sha in zip(cases, bindings, strict=True)]}

    def save_mixed_trace_depth_recipe(
        self, *, workspace: Path, output_path: str, document_id: str, expected_revision: int,
        entity_id: str, work_origin_mm, anchors: list[dict],
    ) -> dict:
        from .mixed_depth_recipe import write_recipe

        report = self.inspect_mixed_trace_engraving_depth_profile(
            document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            work_origin_mm=work_origin_mm, anchors=anchors,
        )
        entity, = self._entities(self.document, [entity_id])
        return write_recipe(workspace.resolve(), output_path, report, entity.geometry)

    def inspect_saved_mixed_trace_depth_recipe(
        self, *, workspace: Path, path: str, document_id: str, expected_revision: int,
        expected_sha256: str | None = None, sample_fractions: list[float] | None = None,
    ) -> dict:
        from .mixed_depth_recipe import SCOPE, VERSION, finish_read, geometry_sha256, read_recipe

        doc = self._write_guard(document_id, expected_revision)
        workspace = workspace.resolve()
        recipe, digest, snapshot = read_recipe(workspace, path, expected_sha256)
        entity_id = recipe["entity_id"]
        try:
            entity, = self._entities(doc, [entity_id])
        except WorkbenchError as error:
            if error.code != "UNKNOWN_ENTITY":
                raise
            raise WorkbenchError("DEPTH_RECIPE_SOURCE_MISMATCH", "当前工程没有配方绑定的图形 ID。") from error
        if geometry_sha256(entity.geometry) != recipe["geometry_sha256"]:
            raise WorkbenchError("DEPTH_RECIPE_SOURCE_MISMATCH", "绑定图形的坐标、方向或凸度已改变，未重新应用。")
        report = self.inspect_mixed_trace_engraving_depth_profile(
            document_id=document_id, expected_revision=expected_revision, entity_id=entity_id,
            work_origin_mm=recipe["work_origin_mm"], anchors=recipe["anchors"], sample_fractions=sample_fractions,
        )
        finish_read(workspace, snapshot)
        return {"scope": SCOPE, "schema_version": VERSION, "units": "mm", "document_id": doc.id,
                "revision": doc.revision, "entity_id": entity_id, "geometry_sha256": recipe["geometry_sha256"],
                "recipe_sha256": digest, "expected_sha256_matched": True if expected_sha256 is not None else None,
                "source_matches": True, "profile": report, "machine_acceptance": "not_assessed"}

    def save_part_measurement_report(self, output_path: Path | str, *, document_id: str, expected_revision: int,
                                     units: str, checks: list[dict]) -> dict:
        current = self.check_part_measurements(document_id=document_id, expected_revision=expected_revision,
                                               units=units, checks=checks)
        if not current["checks"]:
            raise WorkbenchError("EMPTY_MEASUREMENT_REPORT", "没有检查项，未写入量测记录。")
        ids = sorted({key for row in current["checks"] for key in row["entity_ids"]})
        selected = self._entities(self.document, ids)
        binding = cam.geometry_fingerprint(selected)
        report = {"format": "engraving-workbench-part-measurements", "schema_version": 1,
                  "measurement_source": "manual_input_only", "geometry_sha256": binding, **current}
        written = storage.write_part_measurement_report(report, Path(output_path))
        return {**written, "schema_version": report["schema_version"], "scope": report["scope"],
                "document_id": current["document_id"], "revision": current["revision"],
                "geometry_sha256": binding, "check_count": current["check_count"],
                "all_passed": current["all_passed"]}

    def verify_part_measurement_report(self, path: Path | str, expected_sha256: str | None = None) -> dict:
        from .part_measurement_verify import verify_part_measurement_report

        return verify_part_measurement_report(Path(path), expected_sha256)

    def snap_point(self, document_id: str, point_mm, tolerance_mm, kinds=None) -> dict:
        doc = self._check(document_id)
        if kinds is None:
            kinds = DEFAULT_SNAP_KINDS
        elif not isinstance(kinds, (list, tuple)) or any(
            not isinstance(kind, str) or kind not in SNAP_ORDER for kind in kinds
        ):
            raise WorkbenchError("INVALID_ARGUMENT", "捕捉类型应为端点、中点、圆心或交点列表。")
        try:
            position = point(point_mm)
            tolerance = number(tolerance_mm)
            if tolerance < 0:
                raise ValueError("捕捉容差不能小于零。")
        except (ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        if doc.drawing is not self._snap_drawing:
            self._snap_candidates = snap_candidates(doc.drawing)
            self._snap_drawing = doc.drawing
        hit = nearest_snap(self._snap_candidates, position, tolerance, set(kinds))
        if "intersection" in kinds and (hit is None or hit["distance_mm"] > 0):
            if doc.drawing is not self._intersection_drawing:
                self._intersection_segments = intersection_segments(doc.drawing)
                self._intersection_drawing = doc.drawing
            limit = tolerance if hit is None else hit["distance_mm"]
            crossing = nearest_intersection(self._intersection_segments, position, limit)
            if crossing is not None and (hit is None or crossing["distance_mm"] < hit["distance_mm"]):
                hit = crossing
        return {"document_id": doc.id, "revision": doc.revision, "hit": hit}

    @staticmethod
    def _find_layer(doc: Document, layer_name: str) -> Layer:
        if not isinstance(layer_name, str):
            raise WorkbenchError("INVALID_ARGUMENT", "图层名必须为文字。")
        layer = next((row for row in doc.drawing.layers if row.name.casefold() == layer_name.casefold()), None)
        if layer is None:
            raise WorkbenchError("UNKNOWN_LAYER", f"图层 {layer_name} 不存在。")
        return layer

    @classmethod
    def _target_layer(cls, doc: Document, layer_name: str) -> Layer:
        layer = cls._find_layer(doc, layer_name)
        if layer.locked or not layer.visible:
            raise WorkbenchError("LAYER_NOT_EDITABLE", f"图层 {layer.name} 已锁定或隐藏。")
        return layer

    def _create(self, make_geometry, document_id: str, expected_revision: int, layer_name: str, *,
                preview: bool = False) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        layer = self._target_layer(doc, layer_name)
        if type(preview) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "预览选项需要布尔值。")
        try:
            geometry = make_geometry()
            validate_extents(geometry)
            geometry_review.require_new_shape(geometry)
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        if preview:
            return {**self.get_document(), "preview": [
                {"type": geometry_type(geometry), **geometry_dict(geometry)}
            ]}
        item = Entity(uuid4().hex, geometry, layer.name)
        doc.edit(replace(doc.drawing, entities=doc.drawing.entities + (item,)))
        doc.selection = (item.id,)
        self._changed()
        return {"entity_id": item.id, "document_id": doc.id, "revision": doc.revision}

    def create_line(self, start_mm, end_mm, *, document_id: str, expected_revision: int,
                    layer: str = "0", preview: bool = False) -> dict:
        return self._create(lambda: Line(point(start_mm), point(end_mm)),
                            document_id, expected_revision, layer, preview=preview)

    def _construction_reference(self, doc: Document, ref: object):
        if not isinstance(ref, dict) or not isinstance(ref.get("entity_id"), str):
            raise ValueError("几何参照需要对象 ID。")
        entity, = self._entities(doc, [ref["entity_id"]])
        if not self._find_layer(doc, entity.layer).visible:
            raise WorkbenchError("INVALID_ARGUMENT", "隐藏图层上的对象不能用作绘制参照。")
        return constructions.reference_part(entity.geometry, ref.get("segment_index"))

    def _constructed(self, spec, solve, *, document_id: str, expected_revision: int, layer: str,
                     preview: bool) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        self._target_layer(doc, layer)
        if not isinstance(spec, dict) or type(preview) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "需要绘制参数对象和布尔值预览选项。")
        try:
            options = solve(spec, lambda ref: self._construction_reference(doc, ref))
            for option in options:
                validate_extents(option)
                geometry_review.require_new_shape(option)
        except KeyError as error:
            raise WorkbenchError("INVALID_ARGUMENT", f"缺少绘制参数 {error.args[0]}。") from error
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        if not options:
            raise WorkbenchError("NO_SOLUTION", "参照之间不存在满足条件的几何。")
        selected = spec.get("solution")
        if selected is not None and (type(selected) is not int or not 0 <= selected < len(options)):
            raise WorkbenchError("INVALID_ARGUMENT", "候选序号超出范围。")
        if preview:
            return {**self.get_document(), "preview": [
                {"type": geometry_type(option), **geometry_dict(option)} for option in options
            ], "candidate_count": len(options)}
        if selected is None and len(options) > 1:
            raise WorkbenchError("AMBIGUOUS_CONSTRUCTION", "请预览并指定要保留的候选序号。")
        return self._create(lambda: options[0 if selected is None else selected], document_id, expected_revision, layer)

    def construct_line(self, spec, *, document_id: str, expected_revision: int, layer: str = "0",
                       preview: bool = False) -> dict:
        return self._constructed(spec, constructions.construct_lines, document_id=document_id,
                                 expected_revision=expected_revision, layer=layer, preview=preview)

    def construct_arc(self, spec, *, document_id: str, expected_revision: int, layer: str = "0",
                      preview: bool = False) -> dict:
        return self._constructed(spec, arc_constructions.construct_arcs, document_id=document_id,
                                 expected_revision=expected_revision, layer=layer, preview=preview)

    def create_circle(self, center_mm, radius_mm, *, document_id: str, expected_revision: int,
                      layer: str = "0", preview: bool = False) -> dict:
        return self._create(lambda: Circle(point(center_mm), positive_radius(radius_mm)),
                            document_id, expected_revision, layer, preview=preview)

    def create_rounded_rectangle(self, lower_left_mm, width_mm, height_mm, radius_mm, *,
                                 document_id: str, expected_revision: int, layer: str = "0",
                                 preview: bool = False) -> dict:
        return self._create(lambda: constructions.rounded_rectangle(lower_left_mm, width_mm, height_mm, radius_mm),
                            document_id, expected_revision, layer, preview=preview)

    def create_capsule_outline(self, lower_left_mm, width_mm, height_mm, *, document_id: str,
                               expected_revision: int, layer: str = "0", preview: bool = False) -> dict:
        return self._create(lambda: constructions.capsule_outline(lower_left_mm, width_mm, height_mm),
                            document_id, expected_revision, layer, preview=preview)

    def create_capsule_mounting_plate(
        self, lower_left_mm, width_mm, height_mm, hole_diameter_mm, minimum_wall_mm, *,
        document_id: str, expected_revision: int, outline_layer: str = "0", hole_layer: str = "0",
        preview: bool = False,
    ) -> dict:
        from .capsule_mounting_plate import mounting_plate

        doc = self._write_guard(document_id, expected_revision)
        outer = self._target_layer(doc, outline_layer)
        holes = self._target_layer(doc, hole_layer)
        if type(preview) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "预览选项需要布尔值。")
        try:
            result = mounting_plate(lower_left_mm, width_mm, height_mm, hole_diameter_mm, minimum_wall_mm)
            geometries = (result.outline, *result.holes)
            for geometry in geometries:
                validate_extents(geometry)
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        targets = (outer.name, holes.name, holes.name)
        details = result.wall_check()
        if preview:
            return {**self.get_document(), "wall_check": details, "preview": [
                {"type": geometry_type(geometry), "layer": layer, "role": role, **geometry_dict(geometry)}
                for geometry, layer, role in zip(geometries, targets, ("outline", "hole", "hole"), strict=True)
            ]}
        added = tuple(Entity(uuid4().hex, geometry, layer)
                      for geometry, layer in zip(geometries, targets, strict=True))
        ids = tuple(e.id for e in added)
        doc.edit(replace(doc.drawing, entities=doc.drawing.entities + added))
        doc.selection = ids
        self._changed()
        return {"document_id": doc.id, "revision": doc.revision, "entity_ids": list(ids),
                "outline_id": ids[0], "hole_ids": list(ids[1:]), "wall_check": details}

    def _capsule_mounting_entities(
        self, doc: Document, outline_entity_id: str, hole_entity_ids: list[str],
    ) -> tuple[Entity, Entity, Entity]:
        if type(hole_entity_ids) is not list or len(hole_entity_ids) != 2:
            raise WorkbenchError("INVALID_ARGUMENT", "需要两个明确的圆孔图元 ID。")
        ids = [outline_entity_id, *hole_entity_ids]
        if any(type(e) is not str or not 1 <= len(e) <= part_measurements.MAX_ENTITY_ID_LENGTH for e in ids):
            raise WorkbenchError("INVALID_ARGUMENT", "需要三个有效的图元 ID。")
        if len(set(ids)) != 3:
            raise WorkbenchError("INVALID_ARGUMENT", "外轮廓与两个孔须是三个不同图元。")
        outline, a, b = self._entities(doc, ids)
        return outline, a, b

    def check_capsule_mounting_clearance(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], minimum_wall_mm: float,
    ) -> dict:
        from .capsule_clearance import check_clearances

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        result = check_clearances(outline.geometry, (a.geometry, b.geometry), minimum_wall_mm)
        self._write_guard(document_id, expected_revision)
        return {**result, "document_id": doc.id, "revision": doc.revision, "outline_entity_id": outline.id,
                "holes": [{"entity_id": entity.id, **row} for entity,row in zip((a,b), result["holes"], strict=True)]}

    def verify_capsule_plate_offline_audit(
        self, *, workspace: Path, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], audit_path: str, expected_audit_sha256: str, expected_work_origin_mm,
        expected_tool_diameter_mm: float, expected_final_depth_mm: float, expected_max_stepdown_mm: float,
    ) -> dict:
        from .capsule_plate_audit import verify_capsule_plate_audit

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        result = verify_capsule_plate_audit(
            workspace, outline=outline.geometry, holes=(a.geometry, b.geometry),
            outline_id=outline.id, hole_ids=(a.id, b.id), audit_path=audit_path,
            expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
            expected_tool_diameter_mm=expected_tool_diameter_mm, expected_final_depth_mm=expected_final_depth_mm,
            expected_max_stepdown_mm=expected_max_stepdown_mm,
        )
        self._write_guard(document_id, expected_revision)
        return {"document_id": doc.id, "revision": doc.revision, **result}

    def move_capsule_mounting_holes(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], target_centers_mm, minimum_wall_mm: float, preview: bool = True,
    ) -> dict:
        from .capsule_clearance import check_clearances

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        self._require_editable(doc, [a, b])
        if type(preview) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "预览选项需要布尔值。")
        if type(target_centers_mm) is not list or len(target_centers_mm) != 2:
            raise WorkbenchError("INVALID_ARGUMENT", "需要按圆孔顺序提供两个绝对目标坐标。")
        try:
            centers = tuple(point(center) for center in target_centers_mm)
        except (ValueError, TypeError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error

        # Existing inputs must be valid shapes, but their present placement
        # may be unsafe for the design. It is the target, not the start, that
        # must meet the caller's minimum wall in order to write.
        current = check_clearances(outline.geometry, (a.geometry, b.geometry), minimum_wall_mm)
        goals = (Circle(centers[0], a.geometry.radius), Circle(centers[1], b.geometry.radius))
        edits = {e.id: replace(e, geometry=g) for e,g in zip((a,b), goals, strict=True) if e.geometry != g}
        proof = check_clearances(outline.geometry, goals, minimum_wall_mm) if edits else current
        doc = self._write_guard(document_id, expected_revision)
        if not proof["fits"]:
            status = "insufficient_wall"
        elif not edits:
            status = "unchanged"
        elif preview:
            status = "preview_only"
        else:
            doc.edit(replace(doc.drawing, entities=tuple(edits.get(e.id, e) for e in doc.drawing.entities)))
            self._changed()
            status = "applied"
        applied = status == "applied"
        return {
            **proof, "document_id": doc.id, "revision": doc.revision, "outline_entity_id": outline.id,
            "preview": preview, "status": status, "applied": applied,
            "moved_entity_ids": list(edits) if applied else [],
            "holes": [
                {"entity_id": entity.id, "original_center_mm": list(entity.geometry.center),
                 "target_center_mm": list(goal.center), **row}
                for entity,goal,row in zip((a,b), goals, proof["holes"], strict=True)
            ],
        }

    def resize_capsule_mounting_outline(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], width_mm: float, height_mm: float, minimum_wall_mm: float,
        preview: bool = True,
    ) -> dict:
        from .capsule_resize import resized_capsule
        from .capsule_clearance import check_clearances

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        self._require_editable(doc, [outline])
        if type(preview) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "预览选项需要布尔值。")
        target, before_box, target_box = resized_capsule(outline.geometry, width_mm, height_mm)
        proof = check_clearances(target, (a.geometry, b.geometry), minimum_wall_mm)
        doc = self._write_guard(document_id, expected_revision)
        if not proof["fits"]:
            status = "insufficient_wall"
        elif target == outline.geometry:
            status = "unchanged"
        elif preview:
            status = "preview_only"
        else:
            # Keep the two hole entities completely unchanged and leave the
            # saved operation intact; its source fingerprint becomes stale.
            edited = replace(outline, geometry=target)
            doc.edit(replace(doc.drawing, entities=tuple(edited if e.id == outline.id else e
                                                          for e in doc.drawing.entities)))
            self._changed()
            status = "applied"
        return {
            **proof, "document_id": doc.id, "revision": doc.revision, "outline_entity_id": outline.id,
            "preview": preview, "status": status, "applied": status == "applied",
            "before_bounds_mm": before_box.as_dict(), "target_bounds_mm": target_box.as_dict(),
            "target_outline": {"type": "POLYLINE", **geometry_dict(target)},
            "holes": [{"entity_id": e.id, "center_mm": list(e.geometry.center), "radius_mm": e.geometry.radius, **row}
                      for e,row in zip((a,b), proof["holes"], strict=True)],
        }

    def preview_rounded_board_holes_then_profile(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], minimum_wall_mm: float, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, profile: dict,
    ) -> dict:
        from .rounded_board_preview import clearance, profile_parameters

        doc = self._write_guard(document_id, expected_revision)
        if type(hole_entity_ids) is not list or len(hole_entity_ids) != 2:
            raise WorkbenchError("INVALID_ARGUMENT", "必须明确提供两个孔的 ID。")
        ids = [outline_entity_id, *hole_entity_ids]
        if (any(type(v) is not str or not 1 <= len(v) <= part_measurements.MAX_ENTITY_ID_LENGTH for v in ids)
                or len(set(ids)) != 3):
            raise WorkbenchError("INVALID_ARGUMENT", "外轮廓和两个孔必须是三个不同的有效 ID。")
        outline, a, b = self._entities(doc, ids)
        visible = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
        for item in (outline, a, b):
            if item.layer.casefold() not in visible:
                raise WorkbenchError("ROUNDED_BOARD_HIDDEN", "外轮廓和两个孔必须在可见层。")
        spec = profile_parameters(profile=profile, work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm,
                                  safety_z_mm=safety_z_mm)
        proof = clearance(outline.geometry, (a.geometry,b.geometry), minimum_wall_mm=minimum_wall_mm, spec=spec)
        preview = self.cam_preview(ids, spec, document_id, expected_revision)
        self._write_guard(document_id, expected_revision)
        return {"document_id":doc.id, "revision":doc.revision, "units":"mm",
                "scope":"offline_rounded_board_holes_profile_preview_only", "machine_acceptance":"not_assessed",
                "outline_entity_id":outline.id, "hole_entity_ids":[a.id,b.id],
                "clearance":proof, "preview":preview}

    def preview_rounded_board_engrave_then_profile(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], engraving_entity_id: str, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        engraving: dict, profile: dict,
    ) -> dict:
        from .capsule_job_preview import capsule_preview_parameters
        from .rounded_board_preview import clearance, mark_clearance

        doc = self._write_guard(document_id, expected_revision)
        if type(hole_entity_ids) is not list or len(hole_entity_ids) != 2:
            raise WorkbenchError("INVALID_ARGUMENT", "必须明确提供两个孔的 ID。")
        ids = [outline_entity_id, *hole_entity_ids, engraving_entity_id]
        if (any(type(v) is not str or not 1 <= len(v) <= part_measurements.MAX_ENTITY_ID_LENGTH for v in ids)
                or len(set(ids)) != 4):
            raise WorkbenchError("INVALID_ARGUMENT", "外轮廓、两个孔和刻线必须是四个不同的有效 ID。")
        outline, a, b, mark = self._entities(doc, ids)
        visible = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
        for label, entity in (("外轮廓", outline), ("第 1 孔", a), ("第 2 孔", b), ("刻线", mark)):
            if entity.layer.casefold() not in visible:
                raise WorkbenchError("ROUNDED_BOARD_HIDDEN", f"{label}必须在可见层。")
        mark_spec, cut_spec = capsule_preview_parameters(
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            engraving=engraving, profile=profile,
        )
        holes = (a.geometry, b.geometry)
        wall = clearance(outline.geometry, holes, minimum_wall_mm=minimum_wall_mm, spec=cut_spec)
        distances = mark_clearance(outline.geometry, holes, mark.geometry,
                                   minimum_mark_clearance_mm=minimum_mark_clearance_mm, spec=mark_spec)
        engraving_preview = self.cam_preview([mark.id], mark_spec, document_id, expected_revision)
        profile_preview = self.cam_preview(ids[:3], cut_spec, document_id, expected_revision)
        self._write_guard(document_id, expected_revision)
        return {
            "document_id": doc.id, "revision": doc.revision, "units": "mm",
            "scope": "offline_rounded_board_engraving_preview_only", "machine_acceptance": "not_assessed",
            "outline_entity_id": outline.id, "hole_entity_ids": [a.id, b.id], "engraving_entity_id": mark.id,
            "work_origin_mm": mark_spec["work_origin_mm"], "stock_bounds_mm": mark_spec["stock_bounds_mm"],
            "mounting_wall_check": wall, "mark_clearance": distances,
            "stage_order": ["engraving_line", "holes_and_outer_profile"],
            "stages": [{"kind": "engraving_line", "preview": engraving_preview},
                       {"kind": "holes_and_outer_profile", "preview": profile_preview}],
        }

    def preview_capsule_plate_engrave_then_profile(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], engraving_entity_id: str, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        engraving: dict, profile: dict,
    ) -> dict:
        from .capsule_job_preview import capsule_preview_parameters, plaque_clearance

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        if (type(engraving_entity_id) is not str or not 1 <= len(engraving_entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH
                or engraving_entity_id in (outline.id, a.id, b.id)):
            raise WorkbenchError("INVALID_ARGUMENT", "刻线须是第四个不同的图元 ID。")
        mark, = self._entities(doc, [engraving_entity_id])
        visible = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
        for label, entity in (("外轮廓", outline), ("孔 1", a), ("孔 2", b), ("刻线", mark)):
            if entity.layer.casefold() not in visible:
                raise WorkbenchError("CAPSULE_JOB_ENTITY_HIDDEN", f"{label}在隐藏图层，不能用于整件预览。")
        mark_spec, cut_spec = capsule_preview_parameters(
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            engraving=engraving, profile=profile,
        )
        proof = plaque_clearance(
            outline.geometry, (a.geometry, b.geometry), mark.geometry, work_origin_mm=mark_spec["work_origin_mm"],
            mark_diameter_mm=mark_spec["tool_diameter_mm"], minimum_wall_mm=minimum_wall_mm,
            minimum_mark_clearance_mm=minimum_mark_clearance_mm,
        )
        for hole, row in zip((a, b), proof["hole_clearances"], strict=True):
            row["entity_id"] = hole.id
        first = self.cam_preview([mark.id], mark_spec, document_id, expected_revision)
        second = self.cam_preview([outline.id, a.id, b.id], cut_spec, document_id, expected_revision)
        self._write_guard(document_id, expected_revision)
        return {
            "document_id": doc.id, "revision": doc.revision, "units": "mm", "scope": "offline_plaque_preview_only",
            "stage_order": ["engraving_line", "holes_and_outer_profile"], "clearance": proof,
            "work_origin_mm": mark_spec["work_origin_mm"], "stock_bounds_mm": mark_spec["stock_bounds_mm"],
            "stages": [{"kind": "engraving_line", "preview": first},
                       {"kind": "holes_and_outer_profile", "preview": second}],
            "machine_acceptance": "not_assessed",
        }

    def preview_capsule_plate_multiline_then_profile(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], engraving_entity_ids: list[str], work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        minimum_between_marks_mm: float, engraving: dict, profile: dict,
    ) -> dict:
        from .capsule_job_preview import capsule_preview_parameters
        from .capsule_multiline_preview import MAX_MARKS, MIN_MARKS, plaque_multiline_clearance

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        if (type(engraving_entity_ids) is not list or not MIN_MARKS <= len(engraving_entity_ids) <= MAX_MARKS
                or any(type(e) is not str or not 1 <= len(e) <= part_measurements.MAX_ENTITY_ID_LENGTH
                       for e in engraving_entity_ids)):
            raise WorkbenchError("INVALID_ARGUMENT", "须按顺序提供 2 至 4 条刻线的有效图元 ID。")
        plate_ids = [outline.id, a.id, b.id]
        if len(set(plate_ids + engraving_entity_ids)) != len(plate_ids) + len(engraving_entity_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "外轮廓、两个孔及各条刻线的图元 ID 须各不相同。")
        marks = self._entities(doc, engraving_entity_ids)
        layers = {layer.name.casefold(): layer.visible for layer in doc.drawing.layers}
        items = [("外轮廓", outline), ("孔 1", a), ("孔 2", b)]
        items.extend((f"刻线 {i}", mark) for i,mark in enumerate(marks,1))
        for label,entity in items:
            if not layers[entity.layer.casefold()]:
                raise WorkbenchError("CAPSULE_JOB_ENTITY_HIDDEN", f"{label}在隐藏图层，不能用于整件预览。")
        mark_spec, cut_spec = capsule_preview_parameters(
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            engraving=engraving, profile=profile,
        )
        proof = plaque_multiline_clearance(
            outline.geometry, (a.geometry, b.geometry), [(e.id,e.geometry) for e in marks], (a.id,b.id),
            mark_diameter_mm=mark_spec["tool_diameter_mm"], work_origin_mm=mark_spec["work_origin_mm"],
            minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
            minimum_between_marks_mm=minimum_between_marks_mm,
        )
        first = self.cam_preview(engraving_entity_ids, mark_spec, document_id, expected_revision)
        second = self.cam_preview(plate_ids, cut_spec, document_id, expected_revision)
        self._write_guard(document_id, expected_revision)
        return {
            "document_id": doc.id, "revision": doc.revision, "units": "mm",
            "scope": "offline_multiline_plaque_preview_only", "machine_acceptance": "not_assessed",
            "stage_order": ["engraving_lines", "holes_and_outer_profile"], "clearance": proof,
            "work_origin_mm": mark_spec["work_origin_mm"], "stock_bounds_mm": mark_spec["stock_bounds_mm"],
            "stages": [{"kind": "engraving_lines", "preview": first},
                       {"kind": "holes_and_outer_profile", "preview": second}],
        }

    def preview_capsule_plate_polyline_then_profile(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], engraving_entity_id: str, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        engraving: dict, profile: dict,
    ) -> dict:
        from .capsule_job_preview import capsule_preview_parameters
        from .capsule_polyline_preview import plaque_polyline_clearance

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        plate_ids = [outline.id, a.id, b.id]
        if (type(engraving_entity_id) is not str or not 1 <= len(engraving_entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH
                or engraving_entity_id in plate_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "连贯刻纹须是第四个不同图元的 ID。")
        trace, = self._entities(doc, [engraving_entity_id])
        layers = {layer.name.casefold(): layer.visible for layer in doc.drawing.layers}
        for label, item in (("外轮廓", outline), ("孔 1", a), ("孔 2", b), ("刻纹", trace)):
            if not layers[item.layer.casefold()]:
                raise WorkbenchError("CAPSULE_JOB_ENTITY_HIDDEN", f"{label}在隐藏图层，不能用于整件预览。")
        mark_spec, cut_spec = capsule_preview_parameters(
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            engraving=engraving, profile=profile,
        )
        proof = plaque_polyline_clearance(
            outline.geometry, (a.geometry,b.geometry), trace.geometry, (a.id,b.id),
            mark_diameter_mm=mark_spec["tool_diameter_mm"], work_origin_mm=mark_spec["work_origin_mm"],
            minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
        )
        first = self.cam_preview([trace.id], mark_spec, document_id, expected_revision)
        second = self.cam_preview(plate_ids, cut_spec, document_id, expected_revision)
        self._write_guard(document_id, expected_revision)
        return {
            "document_id": doc.id, "revision": doc.revision, "units": "mm",
            "scope": "offline_polyline_plaque_preview_only", "machine_acceptance": "not_assessed",
            "stage_order": ["engraving_polyline", "holes_and_outer_profile"], "clearance": proof,
            "work_origin_mm": mark_spec["work_origin_mm"], "stock_bounds_mm": mark_spec["stock_bounds_mm"],
            "stages": [{"kind": "engraving_polyline", "preview": first},
                       {"kind": "holes_and_outer_profile", "preview": second}],
        }

    def preview_capsule_plate_semicircle_then_profile(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], engraving_entity_id: str, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        engraving: dict, profile: dict,
    ) -> dict:
        from .capsule_job_preview import capsule_preview_parameters
        from .capsule_semicircle_preview import plaque_semicircle_clearance

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        plate_ids = [outline.id, a.id, b.id]
        if (type(engraving_entity_id) is not str or not 1 <= len(engraving_entity_id) <= part_measurements.MAX_ENTITY_ID_LENGTH
                or engraving_entity_id in plate_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "半圆刻纹须是第四个不同图元的 ID。")
        trace, = self._entities(doc, [engraving_entity_id])
        layers = {layer.name.casefold(): layer.visible for layer in doc.drawing.layers}
        for label, item in (("外轮廓", outline), ("孔 1", a), ("孔 2", b), ("刻纹", trace)):
            if not layers[item.layer.casefold()]:
                raise WorkbenchError("CAPSULE_JOB_ENTITY_HIDDEN", f"{label}在隐藏图层，不能用于整件预览。")
        mark_spec, cut_spec = capsule_preview_parameters(
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            engraving=engraving, profile=profile,
        )
        proof = plaque_semicircle_clearance(
            outline.geometry, (a.geometry,b.geometry), trace.geometry, (a.id,b.id),
            mark_diameter_mm=mark_spec["tool_diameter_mm"], work_origin_mm=mark_spec["work_origin_mm"],
            minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
        )
        first = self.cam_preview([trace.id], mark_spec, document_id, expected_revision)
        second = self.cam_preview(plate_ids, cut_spec, document_id, expected_revision)
        self._write_guard(document_id, expected_revision)
        return {
            "document_id": doc.id, "revision": doc.revision, "units": "mm",
            "scope": "offline_semicircle_plaque_preview_only", "machine_acceptance": "not_assessed",
            "stage_order": ["engraving_semicircle", "holes_and_outer_profile"], "clearance": proof,
            "work_origin_mm": mark_spec["work_origin_mm"], "stock_bounds_mm": mark_spec["stock_bounds_mm"],
            "stages": [{"kind": "engraving_semicircle", "preview": first},
                       {"kind": "holes_and_outer_profile", "preview": second}],
        }

    def preview_capsule_plate_line_arc_then_profile(
        self, *, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], line_entity_id: str, arc_entity_id: str, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        minimum_between_marks_mm: float, engraving: dict, profile: dict,
    ) -> dict:
        from .capsule_job_preview import capsule_preview_parameters
        from .capsule_line_arc_preview import plaque_line_arc_clearance

        doc = self._write_guard(document_id, expected_revision)
        outline, a, b = self._capsule_mounting_entities(doc, outline_entity_id, hole_entity_ids)
        mark_ids = (line_entity_id, arc_entity_id)
        if any(type(e) is not str or not 1 <= len(e) <= part_measurements.MAX_ENTITY_ID_LENGTH for e in mark_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "直线与半圆须提供各自有效的图元 ID。")
        plate_ids = [outline.id, a.id, b.id]
        if len(set((*plate_ids, *mark_ids))) != 5:
            raise WorkbenchError("INVALID_ARGUMENT", "外轮廓、两个孔、直线和半圆的 ID 须各不相同。")
        line, arc = self._entities(doc, mark_ids)
        layers = {layer.name.casefold(): layer.visible for layer in doc.drawing.layers}
        for label, item in (("外轮廓", outline), ("孔 1", a), ("孔 2", b), ("直刻线", line), ("半圆刻纹", arc)):
            if not layers[item.layer.casefold()]:
                raise WorkbenchError("CAPSULE_JOB_ENTITY_HIDDEN", f"{label}在隐藏图层，不能用于整件预览。")
        mark_spec, cut_spec = capsule_preview_parameters(
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            engraving=engraving, profile=profile,
        )
        proof = plaque_line_arc_clearance(
            outline.geometry, (a.geometry,b.geometry), line.geometry, arc.geometry, mark_ids, (a.id,b.id),
            mark_diameter_mm=mark_spec["tool_diameter_mm"], work_origin_mm=mark_spec["work_origin_mm"],
            minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
            minimum_between_marks_mm=minimum_between_marks_mm,
        )
        first = self.cam_preview(list(mark_ids), mark_spec, document_id, expected_revision)
        second = self.cam_preview(plate_ids, cut_spec, document_id, expected_revision)
        self._write_guard(document_id, expected_revision)
        return {
            "document_id": doc.id, "revision": doc.revision, "units": "mm",
            "scope": "offline_line_arc_plaque_preview_only", "machine_acceptance": "not_assessed",
            "stage_order": ["engraving_line_and_semicircle", "holes_and_outer_profile"], "clearance": proof,
            "work_origin_mm": mark_spec["work_origin_mm"], "stock_bounds_mm": mark_spec["stock_bounds_mm"],
            "stages": [{"kind": "engraving_line_and_semicircle", "preview": first},
                       {"kind": "holes_and_outer_profile", "preview": second}],
        }

    def preview_capsule_plate_by_role_layers(
        self, *, document_id: str, expected_revision: int, role_layers: dict, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        minimum_between_marks_mm: float, engraving: dict, profile: dict,
    ) -> dict:
        from .capsule_layer_workflow import resolve_capsule_roles

        doc = self._write_guard(document_id, expected_revision)
        ids, evidence = resolve_capsule_roles(doc.drawing, role_layers)
        preview = self.preview_capsule_plate_line_arc_then_profile(
            document_id=document_id, expected_revision=expected_revision, **ids, work_origin_mm=work_origin_mm,
            stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm, minimum_wall_mm=minimum_wall_mm,
            minimum_mark_clearance_mm=minimum_mark_clearance_mm, minimum_between_marks_mm=minimum_between_marks_mm,
            engraving=engraving, profile=profile,
        )
        self._write_guard(document_id, expected_revision)
        return {**preview, "role_resolution": "explicit_layers_of_current_drawing", "roles": evidence}

    def preview_capsule_plate_batch_by_role_layers(
        self, *, document_id: str, expected_revision: int, jobs: list[dict],
    ) -> dict:
        from .capsule_layer_batch import preview_capsule_layer_batch

        doc = self._write_guard(document_id, expected_revision)

        def preview(**params):
            return self.preview_capsule_plate_by_role_layers(
                document_id=document_id, expected_revision=expected_revision, **params,
            )

        results = preview_capsule_layer_batch(jobs, preview)
        self._write_guard(document_id, expected_revision)
        return {"scope": "offline_capsule_layer_batch_preview_only", "machine_acceptance": "not_assessed",
                "document_id": doc.id, "revision": expected_revision, "units": "mm",
                "cross_piece_transitions": "not_generated", "jobs": results}

    def save_paired_plaque_setup(
        self, *, workspace: Path, output_path: str, document_id: str, expected_revision: int, jobs: list[dict],
    ) -> dict:
        from . import paired_plaque_setup as setup

        doc = self._write_guard(document_id, expected_revision)
        workspace = workspace.resolve()
        project = setup.project_locator(workspace, doc)

        def check_live():
            current = self._write_guard(document_id, expected_revision)
            if current.dirty or setup.project_locator(workspace, current) != project:
                raise WorkbenchError("PAIRED_SETUP_PROJECT_REQUIRED", "保存配方前须先保存同一份 CAD 工程。")

        check_live()
        normalized = setup.normalize_jobs(jobs)
        self.preview_capsule_plate_batch_by_role_layers(document_id=document_id,
                                                       expected_revision=expected_revision, jobs=normalized)
        bindings = setup.source_bindings(doc.drawing, normalized)
        receipt = setup.write_setup(workspace, output_path, project, normalized, bindings, check_live)
        return {"scope": setup.SCOPE, "schema_version": setup.VERSION, "units": "mm",
                "document_id": doc.id, "revision": expected_revision, "machine_acceptance": "not_assessed",
                "job_count": len(normalized), **receipt}

    def inspect_saved_paired_plaque_setup(
        self, *, workspace: Path, path: str, expected_sha256: str, document_id: str, expected_revision: int,
    ) -> dict:
        return self._read_live_paired_setup(workspace=workspace, path=path, expected_sha256=expected_sha256,
                                            document_id=document_id, expected_revision=expected_revision,
                                            build=lambda verified: verified)

    def _read_live_paired_setup(self, *, workspace: Path, path: str, expected_sha256: str, document_id: str,
                                expected_revision: int, build: Callable[[dict], dict],
                                publish: Callable[[dict, Callable[[], None]], dict] | None = None) -> dict:
        from . import paired_plaque_setup as setup

        doc = self._write_guard(document_id, expected_revision)
        workspace = workspace.resolve()
        recipe, digest, snapshot = setup.read_setup(workspace, path, expected_sha256)
        project = recipe["project"]
        if setup.project_locator(workspace, doc) != project:
            raise WorkbenchError("PAIRED_SETUP_SOURCE_MISMATCH", "当前工程不是配方绑定的原生 CAD 工程。")
        jobs = recipe["jobs"]
        drawing = doc.drawing
        setup.verify_bindings(drawing, jobs, recipe["bindings"])
        preview = self.preview_capsule_plate_batch_by_role_layers(document_id=document_id,
                                                                 expected_revision=expected_revision, jobs=jobs)
        result = build({"scope": setup.SCOPE, "schema_version": setup.VERSION, "units": "mm",
                        "recipe_sha256": digest, "source_matches": True, "machine_acceptance": "not_assessed",
                        "preview": preview})

        def check_live():
            setup.finish_read(workspace, snapshot)
            current = self._write_guard(document_id, expected_revision)
            if setup.project_locator(workspace, current) != project or current.drawing is not drawing:
                raise WorkbenchError("PAIRED_SETUP_SOURCE_MISMATCH", "复算期间工程或图形已变化，未返回结果。")

        # Never publish before validation. A writer repeats this check against
        # the original source after its temporary output is written and verified.
        check_live()
        return result if publish is None else publish(result, check_live)

    def save_paired_plaque_check(
        self, *, workspace: Path, path: str, expected_sha256: str, document_id: str, expected_revision: int,
        output_path: str,
    ) -> dict:
        from .paired_plaque_check import SUFFIX, build_check, write_check
        from .paired_plaque_setup import workspace_filename

        workspace = workspace.resolve()
        output = workspace_filename(workspace, output_path, suffix=SUFFIX)
        return self._read_live_paired_setup(
            workspace=workspace, path=path, expected_sha256=expected_sha256, document_id=document_id,
            expected_revision=expected_revision, build=build_check,
            publish=lambda report, check_live: write_check(output, report, check_live),
        )

    def verify_saved_paired_plaque_check(
        self, *, workspace: Path, path: str, expected_sha256: str, recipe_path: str,
        expected_recipe_sha256: str, document_id: str, expected_revision: int,
    ) -> dict:
        from .paired_plaque_verify import finish_check, read_check, verify_check

        self._write_guard(document_id, expected_revision)
        workspace = workspace.resolve()
        report, digest, snapshot = read_check(workspace, path, expected_sha256)

        def finish(result, check_live):
            # The recipe can change or Save As can rebind the same revision
            # while we check the archive. Recheck the full source guard.
            finish_check(workspace, snapshot)
            check_live()
            return result

        return self._read_live_paired_setup(
            workspace=workspace, path=recipe_path, expected_sha256=expected_recipe_sha256,
            document_id=document_id, expected_revision=expected_revision,
            build=lambda verified: verify_check(report, digest, verified), publish=finish,
        )

    def render_paired_plaque_setup_review(
        self, *, workspace: Path, path: str, expected_sha256: str, document_id: str, expected_revision: int,
        selections: list[dict],
    ) -> dict:
        from .paired_plaque_review import render_paired_plaque_review, validate_selections

        choices = validate_selections(selections)
        return self._read_live_paired_setup(
            workspace=workspace, path=path, expected_sha256=expected_sha256, document_id=document_id,
            expected_revision=expected_revision, build=lambda verified: render_paired_plaque_review(verified, choices),
        )

    def render_capsule_plate_layer_review(
        self, *, document_id: str, expected_revision: int, role_layers: dict, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        minimum_between_marks_mm: float, engraving: dict, profile: dict,
        engraving_level_index: int, profile_level_index: int,
    ) -> dict:
        from .capsule_layer_review import render_capsule_layer_review, validate_indexes

        validate_indexes(engraving_level_index, profile_level_index)
        preview = self.preview_capsule_plate_by_role_layers(
            document_id=document_id, expected_revision=expected_revision, role_layers=role_layers,
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
            minimum_between_marks_mm=minimum_between_marks_mm, engraving=engraving, profile=profile,
        )
        review = render_capsule_layer_review(preview, engraving_level_index, profile_level_index)
        self._write_guard(document_id, expected_revision)
        return review

    def verify_capsule_plate_layer_handoff(
        self, *, workspace: Path, document_id: str, expected_revision: int, role_layers: dict,
        work_origin_mm, stock_bounds_mm, safety_z_mm: float, minimum_wall_mm: float,
        minimum_mark_clearance_mm: float, minimum_between_marks_mm: float, engraving: dict, profile: dict,
        engraving_report: dict, profile_report: dict,
    ) -> dict:
        from .capsule_semicircle_handoff import verify_capsule_plate_layer_handoff

        previews = self.preview_capsule_plate_by_role_layers(
            document_id=document_id, expected_revision=expected_revision, role_layers=role_layers,
            work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
            minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
            minimum_between_marks_mm=minimum_between_marks_mm, engraving=engraving, profile=profile,
        )
        result = verify_capsule_plate_layer_handoff(workspace, previews, engraving_report=engraving_report,
                                                      profile_report=profile_report)
        self._write_guard(document_id, expected_revision)
        return {**result, "document_id": document_id, "revision": expected_revision}

    def verify_capsule_semicircle_handoff(
        self, *, workspace: Path, document_id: str, expected_revision: int, outline_entity_id: str,
        hole_entity_ids: list[str], engraving_entity_id: str, work_origin_mm, stock_bounds_mm,
        safety_z_mm: float, minimum_wall_mm: float, minimum_mark_clearance_mm: float,
        engraving: dict, profile: dict, engraving_report: dict, profile_report: dict,
    ) -> dict:
        from .capsule_semicircle_handoff import verify_capsule_semicircle_handoff

        previews = self.preview_capsule_plate_semicircle_then_profile(
            document_id=document_id, expected_revision=expected_revision, outline_entity_id=outline_entity_id,
            hole_entity_ids=hole_entity_ids, engraving_entity_id=engraving_entity_id, work_origin_mm=work_origin_mm,
            stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm, minimum_wall_mm=minimum_wall_mm,
            minimum_mark_clearance_mm=minimum_mark_clearance_mm, engraving=engraving, profile=profile,
        )
        result = verify_capsule_semicircle_handoff(workspace, previews, engraving_report=engraving_report,
                                                    profile_report=profile_report)
        self._write_guard(document_id, expected_revision)
        return {"document_id": document_id, "revision": expected_revision, **result}

    def create_polyline(self, vertices_mm, closed: bool = False, *, document_id: str,
                        expected_revision: int, layer: str = "0", preview: bool = False) -> dict:
        return self._create(lambda: make_polyline(vertices_mm, closed), document_id, expected_revision, layer,
                            preview=preview)

    def commit_image_trace(self, items: Sequence[tuple[str, Geometry]], *, document_id: str,
                           expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)) or not items:
            raise WorkbenchError("INVALID_ARGUMENT", "描线批次需要至少一个待提交的图元。")
        suffixes = {"body": "BODY", "annotation": "NOTE"}
        validated = []
        for index, item in enumerate(items, 1):
            try:
                if not isinstance(item, Sequence) or len(item) != 2:
                    raise ValueError("每个描线条目需要角色和图元。")
                role, geometry = item
                if not isinstance(role, str) or role not in suffixes:
                    raise ValueError("角色必须为主体或标注。")
                if not isinstance(geometry, (Line, Circle, Arc, Polyline)):
                    raise ValueError("需要二维直线、圆、圆弧或多段线。")
                geometry = geometry_from_dict(geometry_type(geometry), geometry_dict(geometry))
                match geometry:
                    case Line(start, end) if start == end:
                        raise ValueError("直线起点和终点重合。")
                    case Arc(_, _, start, end) if not number(end - start):
                        raise ValueError("圆弧的扫掠角为零。")
                    case Polyline() if any(a.xy == b.xy for a, b in geometry.segments()):
                        raise ValueError("多段线包含重合的相邻顶点。")
                validate_extents(geometry)
            except (AttributeError, TypeError, ValueError, OverflowError) as error:
                raise WorkbenchError("INVALID_ARGUMENT", f"描线图元 {index} 无效。{error}") from error
            validated.append((role, geometry))

        drawing = doc.drawing
        occupied = {layer.name.casefold() for layer in drawing.layers}
        roles = {role for role, _ in validated}
        batch = 1
        while True:
            names = {role: f"TRACE_{batch:03d}_{suffix}" for role, suffix in suffixes.items()}
            if occupied.isdisjoint(name.casefold() for name in names.values()):
                break
            batch += 1
        layer_names = {role: name for role, name in names.items() if role in roles}
        layers = drawing.layers + tuple(Layer(name) for name in layer_names.values())
        added = tuple(Entity(uuid4().hex, geometry, layer_names[role]) for role, geometry in validated)
        entities = drawing.entities + added
        self._verify_extent(entity.geometry for entity in entities)
        doc.edit(replace(doc.drawing, layers=layers, entities=entities))
        entity_ids = [entity.id for entity in added]
        doc.selection = tuple(entity_ids)
        self._changed()
        return {"entity_ids": entity_ids, "layer_names": layer_names, "document_id": doc.id,
                "revision": doc.revision}

    def create_polyline_from_segments(self, start_mm, segments, closed: bool = False, *, document_id: str,
                                      expected_revision: int, layer: str = "0", preview: bool = False,
                                      smooth: bool = False, auto_connect: bool = False) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        target = self._target_layer(doc, layer)
        if type(auto_connect) is not bool or type(preview) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "自动连接和预览选项需要布尔值。")
        consumed = []
        open_paths = []
        if auto_connect:
            layers = {row.name.casefold(): row for row in doc.drawing.layers}
            for item in doc.drawing.entities:
                if not isinstance(item.geometry, Polyline) or item.geometry.closed:
                    continue
                state = layers[item.layer.casefold()]
                if state.visible and not state.locked:
                    edges = segments_of(item.geometry)
                    if edges and dist(edges[0].start, edges[-1].end) > EPSILON:
                        open_paths.append((item.id, edges))

        def connect(at, prepend):
            matches = []
            for key, edges in open_paths:
                if key in consumed:
                    continue
                if dist(at, edges[0].start) <= EPSILON:
                    matches.append((key, edges, prepend))
                if dist(at, edges[-1].end) <= EPSILON:
                    matches.append((key, edges, not prepend))
            if not matches:
                return ()
            if len(matches) > 1:
                raise ValueError("多条现有多义线共享该端点，请先确认需要连接的对象。")
            key, edges, reverse = matches[0]
            consumed.append(key)
            return tuple(edge.reversed() for edge in reversed(edges)) if reverse else edges

        shape = self._calculate(lambda: constructions.build_polyline(
            start_mm, segments, closed, smooth=smooth, connect=connect if auto_connect else None
        ))
        self._calculate(lambda: validate_extents(shape))
        self._calculate(lambda: geometry_review.require_new_shape(shape))
        existing = tuple(item for item in doc.drawing.entities if item.id not in consumed)
        if preview:
            self._verify_extent((*[item.geometry for item in existing], shape))
            return {**self.get_document(), "preview": [
                {"type": "POLYLINE", **geometry_dict(shape)}
            ], "consumed_entity_ids": consumed}
        new_entity = Entity(uuid4().hex, shape, target.name)
        self._publish(doc, (*existing, new_entity), [new_entity.id], removed=consumed)
        return {"entity_id": new_entity.id, "document_id": doc.id, "revision": doc.revision,
                "consumed_entity_ids": consumed}

    def create_spline(self, points_mm, *, closed=False, start_tangent_mm=None, end_tangent_mm=None,
                      document_id: str, expected_revision: int, layer: str = "0", preview: bool = False) -> dict:
        return self._create(lambda: drawing_curves.spline_shape(points_mm, closed=closed,
                            start_tangent_mm=start_tangent_mm, end_tangent_mm=end_tangent_mm),
                            document_id, expected_revision, layer, preview=preview)

    def create_double_line(self, points_mm, width_mm, *, document_id: str, expected_revision: int,
                           layer: str = "0", preview: bool = False, group_name: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        target = self._target_layer(doc, layer)
        shapes = self._calculate(lambda: drawing_curves.double_line_shapes(points_mm, width_mm))
        for shape in shapes:
            self._calculate(lambda: geometry_review.require_new_shape(shape))
        if group_name is not None:
            if (type(group_name) is not str or not 1 <= len(group_name) <= 160 or not group_name.strip()
                    or not group_name.isprintable() or type(preview) is not bool):
                raise WorkbenchError("INVALID_ARGUMENT", "双线组名或预览选项无效。")
            # Stage geometry and grouping together; never leave one rail/group committed on failure.
            members = tuple(Entity(uuid4().hex, shape, target.name) for shape in shapes)
            group = DrawingGroup(uuid4().hex, group_name, tuple(e.id for e in members))
            draft = replace(doc.drawing, entities=doc.drawing.entities + members, groups=doc.drawing.groups + (group,))
            from .document import validate_project_metadata
            self._calculate(lambda: validate_project_metadata(draft))
            self._verify_extent(e.geometry for e in draft.entities)
            if preview:
                return {**self.get_document(), "group_name": group_name,
                        "preview": [{"type": "POLYLINE", **geometry_dict(shape)} for shape in shapes]}
            doc.edit(draft)
            doc.selection = group.entity_ids
            self._changed()
            return {**self.get_document(), "entity_ids": list(group.entity_ids), "group": self._group_summary(group)}
        template = Entity("", shapes[0], target.name)
        return self._edit_paths(doc, [(template, shapes)], preview=preview, keep_original=True)

    def create_arc(self, start_mm, through_mm, end_mm, *, document_id: str, expected_revision: int,
                   layer: str = "0", preview: bool = False) -> dict:
        return self._create(lambda: arc_through(point(start_mm), point(through_mm), point(end_mm)),
                            document_id, expected_revision, layer, preview=preview)

    def create_polygon(self, center_mm, radius_mm, sides: int, angle_deg=0, *,
                       document_id: str, expected_revision: int, layer: str = "0") -> dict:
        def polygon() -> Polyline:
            if type(sides) is not int or not 3 <= sides <= ARRAY_LIMIT:
                raise ValueError(f"正多边形边数须为 3 至 {ARRAY_LIMIT:,} 的整数。")
            x, y = point(center_mm)
            radius = positive_radius(radius_mm)
            start = number(angle_deg) % 360
            angles = (radians(start + index * 360 / sides) for index in range(sides))
            vertices = tuple(Vertex(x + radius * cos(angle), y + radius * sin(angle)) for angle in angles)
            if len({vertex.xy for vertex in vertices}) != sides:
                raise ValueError("正多边形在当前坐标精度下退化。")
            return Polyline(vertices, True)

        return self._create(polygon, document_id, expected_revision, layer)

    @staticmethod
    def _calculate(operation):
        try:
            return operation()
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error

    def _edit_paths(self, doc: Document, edits: list[tuple[Entity, tuple[Geometry, ...]]], *,
                    preview: bool, keep_original: bool = False, fresh_ids: bool = False,
                    preserve_fragment_exclusion: bool = False) -> dict:
        if type(preview) is not bool or type(keep_original) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "预览及保留原件选项需要布尔值。")
        excluded_sources = set()
        if preserve_fragment_exclusion and not keep_original and not fresh_ids:
            stored_roles = dict(doc.drawing.contour_roles)
            excluded_sources = {item.id for item, pieces in edits
                                if len(pieces) > 1 and stored_roles.get(item.id) == "ignore"}
            extra_roles = sum(len(pieces) - 1 for item, pieces in edits if item.id in excluded_sources)
            if len(stored_roles) + extra_roles > MAX_PROJECT_METADATA_ROWS:
                raise WorkbenchError("TOO_COMPLEX", "保留全部忽略片段会超出工程角色上限，未修剪轮廓。")
        shapes = tuple(geometry for _, pieces in edits for geometry in pieces)
        for geometry in shapes:
            self._calculate(lambda: validate_extents(geometry))
        if preview:
            consumed = set() if keep_original else {item.id for item, _ in edits}
            unedited = (item.geometry for item in doc.drawing.entities if item.id not in consumed)
            self._verify_extent((*unedited, *shapes))
            return {**self.get_document(), "preview": [
                {"type": geometry_type(geometry), **geometry_dict(geometry)} for geometry in shapes
            ]}
        replacements = {}
        added = []
        result_ids = []
        for entity, pieces in edits:
            if keep_original:
                results = [replace(entity, id=uuid4().hex, geometry=geometry) for geometry in pieces]
                added.extend(results)
            else:
                results = [
                    replace(entity, id=uuid4().hex if fresh_ids or index else entity.id, geometry=geometry)
                    for index, geometry in enumerate(pieces)
                ]
                replacements[entity.id] = tuple(results)
            result_ids.extend(result.id for result in results)
        updated = tuple(result for item in doc.drawing.entities for result in replacements.get(item.id, (item,)))
        updated += tuple(added)
        removed = [entity_id for entity_id in replacements if entity_id not in result_ids]
        roles = None
        if excluded_sources:
            # Trimming only removes geometry. Both retained parts of an
            # excluded original remain excluded, not new machining targets.
            stored = dict(doc.drawing.contour_roles)
            stored.update((fragment.id, "ignore") for key in excluded_sources for fragment in replacements[key][1:])
            roles = tuple((item.id, stored[item.id]) for item in updated if item.id in stored)
        return self._publish(doc, updated, result_ids, removed=removed, contour_roles=roles)

    @staticmethod
    def _verify_extent(geometries) -> None:
        bounds = combined_bounds(geometries)
        try:
            if bounds is not None:
                number(bounds.width)
                number(bounds.height)
        except ValueError as error:
            raise WorkbenchError("INVALID_ARGUMENT", "编辑后的全图外框超过有限坐标范围。") from error

    def _publish(self, doc: Document, entities: tuple[Entity, ...], result_ids: list[str],
                 *, removed: list[str] | None = None, selection: tuple[str, ...] | None = None,
                 contour_roles: tuple[tuple[str, str], ...] | None = None) -> dict:
        if entities != doc.drawing.entities:
            self._verify_extent(item.geometry for item in entities)
            doc.edit(replace(doc.drawing, entities=entities,
                             contour_roles=doc.drawing.contour_roles if contour_roles is None else contour_roles))
            doc.selection = tuple(result_ids) if selection is None else selection
            self._changed()
        result = {**self.get_document(), "entity_ids": result_ids}
        if removed is not None:
            result["removed_entity_ids"] = removed
        return result

    def inspect_contours(self, document_id: str, entity_ids: list[str], tolerance_mm=0.01, *,
                         issue_offset: int = 0, expected_revision: int | None = None) -> dict:
        if type(issue_offset) is not int or issue_offset < 0 or (issue_offset and expected_revision is None):
            raise WorkbenchError("INVALID_ARGUMENT", "诊断起点须为非负整数，翻页时请提供当前工程版本。")
        doc = self._check(document_id) if expected_revision is None else self._write_guard(document_id, expected_revision)
        revision = doc.revision
        items = self._entities(doc, entity_ids)
        result = self._calculate(lambda: contour_diagnostics.inspect(items, number(tolerance_mm), issue_offset))
        self._check(document_id, revision)
        return {"document_id": doc.id, "revision": revision, **result}

    def preview_engraving_intent(self, assignments: list[dict], document_id: str, expected_revision: int,
                                 *, offset=0, limit=50, draft_hash: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        result = engraving_intent.preview(doc, assignments, offset, limit, draft_hash)
        self._write_guard(document_id, expected_revision)
        return result

    def inspect_engraving_region(self, assignments: list[dict], draft_hash: str, pocket_id: str,
                                 island_ids: list[str], document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        result = engraving_region.inspect(doc, assignments, draft_hash, pocket_id, island_ids)
        self._write_guard(document_id, expected_revision)
        return result

    def inspect_engraving_orthogonal_channels(
            self, assignments: list[dict], draft_hash: str, pocket_id: str, island_ids: list[str], region_hash: str,
            document_id: str, expected_revision: int, *, units: str, width_axis: str, frame_id: str,
            origin_drawing_xy_mm: list[float], cutter_diameter_mm: float) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(island_ids) is not list or not 1 <= len(island_ids) <= 2:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确列出一个或两个原保留岛。")
        result = engraving_region.inspect_orthogonal_channels(
            doc, assignments, draft_hash, pocket_id, island_ids, region_hash, units=units, width_axis=width_axis,
            frame_id=frame_id, origin_drawing_xy_mm=origin_drawing_xy_mm, cutter_diameter_mm=cutter_diameter_mm,
        )
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "通道核对期间工程已变化，不返回旧几何结果。")
        return result

    def inspect_engraving_linear_island_clearance(
            self, assignments: list[dict], draft_hash: str, pocket_id: str, island_id: str, region_hash: str,
            document_id: str, expected_revision: int, cutter_diameter_mm: float | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        result = engraving_region.inspect_linear_island_clearance(
            doc, assignments, draft_hash, pocket_id, island_id, region_hash, cutter_diameter_mm,
        )
        self._write_guard(document_id, expected_revision)
        return result

    def inspect_engraving_round_island_clearance(
            self, assignments: list[dict], draft_hash: str, pocket_id: str, island_id: str, region_hash: str,
            document_id: str, expected_revision: int, cutter_diameter_mm: float | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        result = engraving_region.inspect_round_island_clearance(
            doc, assignments, draft_hash, pocket_id, island_id, region_hash, cutter_diameter_mm,
        )
        self._write_guard(document_id, expected_revision)
        return result

    def list_contour_roles(self, document_id: str, expected_revision: int, *, offset=0, limit=50,
                           unassigned_only: bool = False) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if type(unassigned_only) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "未分类筛选需要布尔值。")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= ENTITY_PAGE_LIMIT:
            raise WorkbenchError("INVALID_ARGUMENT", "角色列表页码或条数无效。")
        drawing = doc.drawing
        rows = drawing.contour_roles
        count = len(rows)
        if unassigned_only:
            assigned = {key for key, _ in rows}
            count = len(drawing.entities) - len(assigned)
            start = min(offset, count)
            missing = ((item.id, None) for item in drawing.entities if item.id not in assigned)
            page = islice(missing, start, start + limit)
        else:
            page = rows[offset:offset + limit]
        return {"document_id": document_id, "revision": expected_revision, "count": count,
                "roles": [{"entity_id": entity_id, "role": role} for entity_id, role in page],
                "next_offset": offset + limit if offset + limit < count else None}

    def review_r12_contour_roles(self, document_id: str, expected_revision: int, *, source_id: str,
                                 source_sha256: str, proposals: list[dict]) -> dict:
        """Reconcile explicit annotations with native R12 origins and current S11 roles, without editing."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(proposals) is not list or not 1 <= len(proposals) <= MAX_R12_ROLE_PROPOSALS:
            raise WorkbenchError("INVALID_ARGUMENT", f"请明确给出 1–{MAX_R12_ROLE_PROPOSALS} 条原序号及提议角色。")
        proposed = {}
        for item in proposals:
            if type(item) is not dict or item.keys() != {"ordinal", "role"}:
                raise WorkbenchError("INVALID_ARGUMENT", "每行须明确给出原序号 ordinal 与提议角色 role。")
            ordinal, role = item["ordinal"], item["role"]
            if type(ordinal) is not int or not 1 <= ordinal <= r12_source_index.MAX_ROWS:
                raise WorkbenchError("INVALID_ARGUMENT", "原序号须为有效的正整数。")
            if ordinal in proposed:
                raise WorkbenchError("INVALID_ARGUMENT", f"同一个原序号 #{ordinal} 不能重复提议角色。")
            if role is not None and (type(role) is not str or role not in CONTOUR_ROLES):
                raise WorkbenchError("INVALID_ARGUMENT", "提议角色须是明确的 S11 角色，或使用 null 明确提议清除。")
            proposed[ordinal] = role

        source = r12_source_index.inspect(drawing, source_id, source_sha256, list(proposed))
        rows = []
        if source["status"] == "recorded":
            roles = dict(drawing.contour_roles)
            layers = {layer.name.casefold(): layer for layer in drawing.layers}
            current_ids = {row["current_id"] for row in source["rows"] if row["current_id"] is not None}
            live = {item.id: item for item in drawing.entities if item.id in current_ids}
            for row in source["rows"]:
                item = live.get(row["current_id"])
                layer, current_role = None, None
                proposed_role = proposed[row["ordinal"]]
                comparison = "unknown"
                blockers = []
                if item is None:
                    blockers.append("ORIGINAL_OBJECT_MISSING")
                else:
                    layer, current_role = layers[item.layer.casefold()], roles.get(item.id)
                    if row["status"] == "modified":
                        blockers.append("ORIGINAL_GEOMETRY_MODIFIED")
                    blockers.extend(self._layer_edit_blockers(layer))
                    if current_role == proposed_role:
                        comparison = "same"
                    elif current_role is None:
                        comparison = "no_current_role"
                    else:
                        comparison = "conflict"
                        blockers.append("ROLE_CONFLICT")
                rows.append({"ordinal": row["ordinal"], "original_id": row["original_id"],
                             "original_type": row["original_type"], "current_id": row["current_id"],
                             "geometry_status": row["status"], "current_role": current_role,
                             "proposed_role": proposed_role, "role_comparison": comparison,
                             "layer": layer.name if layer is not None else None,
                             "layer_visible": layer.visible if layer is not None else None,
                             "layer_locked": layer.locked if layer is not None else None,
                             "blockers": blockers, "reviewable": not blockers})

        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "核对期间工程已变化，不返回旧原件或角色。")
        all_reviewable = bool(rows) and all(row["reviewable"] for row in rows)
        status = "unknown" if source["status"] == "unknown" else ("reviewable" if all_reviewable else "blocked")
        return {"document_id": doc.id, "revision": expected_revision, "scope": "r12_contour_role_review",
                "source_id": source.get("source_id"), "source_sha256": source.get("source_sha256"),
                "ordinal_basis": source["ordinal_basis"], "authenticated": source["authenticated"],
                "status": status, "reason": source.get("reason"), "all_reviewable": all_reviewable,
                "read_only": True, "can_apply": False, "rows": rows}

    def set_contour_roles(self, assignments: list[dict], *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if type(assignments) is not list or not 1 <= len(assignments) <= MAX_PROJECT_METADATA_ROWS:
            raise WorkbenchError("INVALID_ARGUMENT", "请明确指定要分配的轮廓实体和角色。")
        roles = {}
        for assignment in assignments:
            if type(assignment) is not dict or assignment.keys() != {"entity_id", "role"}:
                raise WorkbenchError("INVALID_ARGUMENT", "每行需要实体 ID 和角色。")
            entity_id, role = assignment["entity_id"], assignment["role"]
            if (type(entity_id) is not str or not entity_id or entity_id in roles
                    or (role is not None and (type(role) is not str or role not in CONTOUR_ROLES))):
                raise WorkbenchError("INVALID_ARGUMENT", "轮廓角色或引用无效，或一项重复指定。")
            roles[entity_id] = role
        entities = self._entities(doc, list(roles))
        self._require_editable(doc, entities)
        if any(isinstance(e.geometry, EditableText) and roles[e.id] not in (None, "ignore") for e in entities):
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", "原生文字不是加工轮廓，不能赋予切削角色。")
        updated = dict(doc.drawing.contour_roles)
        for entity_id, role in roles.items():
            if role is None:
                updated.pop(entity_id, None)
            else:
                updated[entity_id] = role
        changed = updated != dict(doc.drawing.contour_roles)
        if changed:
            rows = tuple((e.id, updated[e.id]) for e in doc.drawing.entities if e.id in updated)
            doc.edit(replace(doc.drawing, contour_roles=rows))
            self._changed()
        return {**self.get_document(), "changed": changed, "assigned_count": len(updated)}

    @staticmethod
    def _contour_repair_spec(spec: dict) -> tuple[str, dict]:
        try:
            if type(spec) is not dict:
                raise ValueError("轮廓修整需要一个明确的参数对象。")
            options = dict(spec)
            kind = options.pop("operation", None)

            def ids(values, minimum=1):
                if (type(values) not in (list, tuple) or not minimum <= len(values) <= contour_diagnostics.MAX_SEGMENTS
                        or any(type(value) is not str or not value for value in values)
                        or len(set(values)) != len(values)):
                    raise ValueError("请提供指定数量、不重复的实体 ID。")
                return list(values)

            def flag(name, default):
                value = options.get(name, default)
                if type(value) is not bool:
                    raise ValueError(f"{name} 应为布尔值。")
                return value

            if kind == "join" and options.keys() <= {"entity_ids", "tolerance_mm", "allow_close"}:
                return kind, {"entity_ids": ids(options.get("entity_ids"), 2),
                              "tolerance_mm": number(options.get("tolerance_mm", 0.01)),
                              "allow_close": flag("allow_close", False)}
            if kind == "trim" and options.keys() == {"entity_id", "boundary_ids", "point_mm"}:
                target, = ids([options["entity_id"]])
                return kind, {"entity_id": target, "boundary_ids": ids(options["boundary_ids"]),
                              "point_mm": point(options["point_mm"])}
            if (kind == "offset" and {"entity_ids", "distance_mm", "side"} <= options.keys()
                    <= {"entity_ids", "distance_mm", "side", "side_point_mm", "join", "keep_original"}):
                side, corner = options["side"], options.get("join", "miter")
                if side not in ("inside", "outside", "left", "right", "point") or corner not in ("miter", "round"):
                    raise ValueError("偏移方向或拐角方式无效。")
                point_value = options.get("side_point_mm")
                if (side == "point") != (point_value is not None):
                    raise ValueError("仅拾取侧向时需给参考点。")
                return kind, {"entity_ids": ids(options["entity_ids"]),
                              "distance_mm": positive_radius(options["distance_mm"]), "side": side, "join": corner,
                              "side_point_mm": point(point_value) if point_value is not None else None,
                              "keep_original": flag("keep_original", True)}
            raise ValueError("修整方式或参数不完整、包含未知字段。")
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error

    def preview_contour_repair(self, spec: dict, *, document_id: str, expected_revision: int) -> dict:
        self.cancel_pending_preview()
        return self._issue_preview(*self._evaluate_repair(spec, document_id, expected_revision))

    def _evaluate_repair(self, spec: dict, document_id: str, expected_revision: int) -> tuple[dict, str]:
        doc = self._write_guard(document_id, expected_revision)
        kind, options = self._contour_repair_spec(spec)
        ids = [options["entity_id"], *options["boundary_ids"]] if kind == "trim" else options["entity_ids"]
        items = self._entities(doc, ids)
        self._calculate(lambda: contour_diagnostics.require_repairable(items))
        if kind == "join":
            selected = set(ids)
            assigned = {role for entity_id, role in doc.drawing.contour_roles if entity_id in selected}
            if len(assigned) > 1:
                raise WorkbenchError("ROLE_CONFLICT", "拼接选区含不同的已分配角色，请先明确改为一致或清除。")
        command = {"join": self.join_contours, "trim": self.trim_contour, "offset": self.offset_contours}[kind]
        result = command(**options, document_id=doc.id, expected_revision=doc.revision, preview=True)
        token = cam.canonical_digest({"domain": "contour_repair_v1", "document_id": doc.id,
                                      "revision": doc.revision, "selection_epoch": doc.selection_epoch,
                                      "operation": kind, "parameters": options, "preview": result["preview"]})
        return result, token

    def confirm_contour_repair(self, spec: dict, confirmation_token: str, *,
                               document_id: str, expected_revision: int) -> dict:
        guard = {"document_id": document_id, "expected_revision": expected_revision}
        self._write_guard(**guard)
        ticket = self._preview_ticket
        if (ticket is None or type(confirmation_token) is not str or confirmation_token != ticket[0]
                or self._evaluate_repair(spec, **guard)[1] != ticket[1] or self._preview_ticket is not ticket):
            raise WorkbenchError("PREVIEW_MISMATCH", "轮廓修整预览已变化，请重新预览并确认。")
        self.cancel_pending_preview()
        kind, options = self._contour_repair_spec(spec)
        command = {"join": self.join_contours, "trim": self.trim_contour, "offset": self.offset_contours}[kind]
        return command(**options, **guard)

    @classmethod
    def _cam_entities(cls, doc, entity_ids):
        selected = cls._entities(doc, entity_ids)
        if any(isinstance(e.geometry, EditableText) for e in selected):
            raise WorkbenchError("UNSUPPORTED_GEOMETRY", "文字排版不是刀路几何，不能以字格、墨迹或替代字形参与加工。")
        if len(selected) != len(entity_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "刀路选区不能包含重复对象。")
        return selected

    @staticmethod
    def _ignored_cam_source(entity_ids, roles) -> str | None:
        return next((key for key in entity_ids if roles.get(key) == "ignore"), None)

    @classmethod
    def _require_unignored_cam_sources(cls, doc: Document, entity_ids) -> None:
        excluded = cls._ignored_cam_source(entity_ids, dict(doc.drawing.contour_roles))
        if excluded is not None:
            raise WorkbenchError("ROLE_CONFLICT", f"原对象 {excluded} 已标为“忽略”，不能生成刀路。"
                                 "请取消选择此对象，或明确清除其忽略角色后重新选取。")

    @staticmethod
    def _nested_role_conflict(doc: Document, mode: str, entities: list[Entity], windows) -> str | None:
        if mode != pocket_nested.MODE:
            return None
        selected = {entity.id for entity in entities}
        marked = {key for key in windows if type(key) is str} if type(windows) is list else set()
        return next((key for key, role in doc.drawing.contour_roles if key in selected
                     and (role in ("ignore", "on_line") or (key in marked and role == "outline"))), None)

    @classmethod
    def _require_nested_roles(cls, doc: Document, mode: str, entities: list[Entity], windows) -> None:
        conflict = cls._nested_role_conflict(doc, mode, entities, windows)
        if conflict is not None:
            raise WorkbenchError("POCKET_ROLE_CONFLICT", f"对象 {conflict} 的已存轮廓角色与嵌套区域请求冲突。")

    def cam_inspect(self, entity_ids: list[str], document_id: str, expected_revision: int,
                    mode: str = "closed_profile", *, window_ids: list[str] | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        entities = self._cam_entities(doc, entity_ids)
        self._require_nested_roles(doc, mode, entities, window_ids)
        return cam.inspect(entities, mode, window_ids=window_ids)

    def cam_preview(self, entity_ids: list[str], spec: dict, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if isinstance(spec, dict) and spec.get("mode") == "declared_drill" and isinstance(entity_ids,list):
            existing = {e.id for e in doc.drawing.entities}
            missing = [k for k in entity_ids if isinstance(k,str) and k not in existing]
            if missing:
                raise WorkbenchError("POINT_JOB_SELECTION", f"此工程没有选定的孔源：{missing[:64]}。")
        entities = self._cam_entities(doc, entity_ids)
        if isinstance(spec, dict):
            self._require_nested_roles(doc, spec.get("mode"), entities, spec.get("window_ids"))
        self._require_unignored_cam_sources(doc, entity_ids)
        result = cam.preview(entities, spec, drawing=doc.drawing)
        source_hash = cam.geometry_fingerprint(entities)
        plan_hash = cam.canonical_digest({"document_id": doc.id, "revision": doc.revision,
                                          "source_hash": source_hash, "result": result})
        return {"document_id": doc.id, "revision": doc.revision, "entity_ids": list(entity_ids),
                "plan_hash": plan_hash, **result}

    def cam_audit(self, entity_ids: list[str], spec: dict, document_id: str, expected_revision: int,
                  plan_hash: str, level_index: int, path_index: int, *, offset: int = 0, limit: int = 32) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        cam_audit.validate_options(plan_hash, level_index, path_index, offset, limit)
        result = self._bound_audit_preview(entity_ids, spec, document_id, expected_revision, plan_hash)
        pair = self._two_islands_audit_evidence(result, doc, entity_ids)
        if pair is not None:
            return cam_audit.audit_page(result, level_index, path_index, offset, limit, two_islands=pair)
        evidence = self._circle_island_audit_evidence(result, doc, entity_ids)
        return cam_audit.audit_page(result, level_index, path_index, offset, limit, circle_island=evidence)

    def _two_islands_audit_evidence(self, preview, doc, entity_ids):
        if (preview["parameters"]["mode"] == cam_audit.PLAIN_RECTANGLE_MODE
                and preview.get("verification") == cam_audit.TWO_ISLAND_VERIFICATION):
            return cam_audit.two_island_evidence(preview, self._cam_entities(doc, entity_ids))
        return None

    def _circle_island_audit_evidence(self, preview, doc, entity_ids):
        if (preview["parameters"]["mode"] == cam_audit.PLAIN_RECTANGLE_MODE
                and preview.get("verification") == cam_audit.CIRCLE_ISLAND_VERIFICATION):
            return cam_audit.circle_island_evidence(preview, self._cam_entities(doc, entity_ids))
        return None

    def _bound_audit_preview(self, entity_ids, spec, document_id, expected_revision, plan_hash) -> dict:
        params = cam.parameters(spec)
        if params["mode"] not in cam_audit.AUDIT_MODES:
            raise WorkbenchError("AUDIT_UNSUPPORTED", "当前核查入口不支持此刀路模式。")
        result = self.cam_preview(entity_ids, params, document_id, expected_revision)
        if result["plan_hash"] != plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "预览对象或参数已变化，请重新获取预览哈希。")
        return result

    def cam_export_audit_json(self, output_path: Path | str, *, entity_ids: list[str], spec: dict,
                              document_id: str, expected_revision: int, plan_hash: str) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        cam_audit.validate_plan_hash(plan_hash)
        path = Path(output_path)
        storage.validate_cam_audit_filename(path)
        preview = self._bound_audit_preview(entity_ids, spec, document_id, expected_revision, plan_hash)
        evidence = self._circle_island_audit_evidence(preview, doc, entity_ids)
        if evidence is not None:
            report = cam_audit.audit_report(preview, circle_island=evidence)
        elif (pair := self._two_islands_audit_evidence(preview, doc, entity_ids)) is not None:
            report = cam_audit.audit_report(preview, two_islands=pair)
        else:
            report = cam_audit.audit_report(preview)
        if report["mode"] in cam_audit.PREVALIDATED_REPORT_MODES:
            from .cam_audit_verify import validate_report
            validate_report(report)
        written = storage.write_cam_audit_json(report, path)
        return {**written, "scope": report["scope"], "row_count": report["row_count"],
                "document_id": document_id, "revision": expected_revision, "plan_hash": plan_hash}

    def cam_verify_audit_json(self, path: Path | str, expected_sha256: str | None = None) -> dict:
        from .cam_audit_verify import verify_report

        return verify_report(Path(path), expected_sha256)

    def cam_commit(self, entity_ids: list[str], spec: dict, document_id: str, expected_revision: int,
                   plan_hash: str, request_id: str) -> dict:
        if isinstance(spec, dict) and spec.get("mode") in JOB_REVIEW:
            raise WorkbenchError("DESKTOP_CONFIRMATION_REQUIRED", "请在桌面复核工序清单。")
        return self._store_planar_preview(entity_ids, spec, document_id, expected_revision, plan_hash, request_id)

    def _store_planar_preview(self, entity_ids, spec, document_id, expected_revision, plan_hash, request_id):
        doc = self._check(document_id)
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128 or not request_id.strip():
            raise WorkbenchError("INVALID_ARGUMENT", "需要非空的请求 ID（最长 128 字符）。")
        if not isinstance(plan_hash, str) or len(plan_hash) != 64:
            raise WorkbenchError("INVALID_ARGUMENT", "需要当前预览的哈希。")
        settings = json.dumps(cam.parameters(spec), sort_keys=True)
        for existing in doc.drawing.cam_operations:
            if existing.request_id == request_id:
                if (not isinstance(existing, CamOperation) or existing.plan_hash != plan_hash
                        or existing.entity_ids != tuple(entity_ids)
                        or existing.settings_json != settings):
                    raise WorkbenchError("REQUEST_CONFLICT", "请求 ID 已绑定其他预览。")
                return {"operation_id": existing.id, "revision": doc.revision, "replayed": True}
        if len(doc.drawing.cam_operations) >= MAX_SAVED_CAM_OPERATIONS:
            raise WorkbenchError("TOO_COMPLEX", "单工程最多保存 100 个预览工序。")
        result = self.cam_preview(entity_ids, spec, document_id, expected_revision)
        if result["plan_hash"] != plan_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "参数、对象或预览已变化，请重新预览。")
        entities = self._entities(doc, entity_ids)
        operation = CamOperation(uuid4().hex, request_id, plan_hash, cam.geometry_fingerprint(entities),
                                 tuple(entity_ids), settings)
        operation = replace(operation, dependency_hash=self._cam_dependency_hash(doc, operation))
        doc.edit(replace(doc.drawing, cam_operations=doc.drawing.cam_operations + (operation,)))
        self._changed()
        return {"operation_id": operation.id, "revision": doc.revision, "replayed": False}

    @staticmethod
    def _cam_dependency_hash(doc: Document, operation: CamOperation, roles=None) -> str:
        if roles is None:
            roles = dict(doc.drawing.contour_roles)
        params = json.loads(operation.settings_json)
        bound_job = params.get("mode") in JOB_REVIEW
        if bound_job:
            point_sources = set(operation.entity_ids)
            hidden_layers = {layer.name.casefold() for layer in doc.drawing.layers if not layer.visible}
        return cam.canonical_digest({
            **({"fixture":doc.drawing.fixture_setup_json,
                "hidden_sources":sorted(e.id for e in doc.drawing.entities if e.id in point_sources
                    and e.layer.casefold() in hidden_layers),
                "tool_version":[e.wire() for e in doc.drawing.process_catalog if e.kind == "tool"
                                and (e.identity == params["tool_id"] or (e.archived and
                                     e.key == params["tool_id"].split("..v")[0]))]} if bound_job else {}),
            "schema": 1, "operation_id": operation.id,
            "selected_roles": [[key, roles.get(key)] for key in operation.entity_ids],
            "parameters": json.loads(operation.settings_json),
            "machining_setup": json.loads(operation.machining_setup_json) if operation.machining_setup_json else None,
        })

    @classmethod
    def _cam_entry(cls, doc: Document, operation: CamOperation, *,
                   index: dict[str, Entity] | None = None, roles=None) -> tuple[dict, list[Entity]]:
        if index is None:
            index = {e.id: e for e in doc.drawing.entities}
        if roles is None:
            roles = dict(doc.drawing.contour_roles)
        entities = [index[e] for e in operation.entity_ids if e in index]
        parameters = json.loads(operation.settings_json)
        reasons = []
        if len(entities) != len(operation.entity_ids):
            reasons.append("MISSING_OPERATION_GEOMETRY")
        elif cam.geometry_fingerprint(entities) != operation.source_hash:
            reasons.append("OPERATION_GEOMETRY_CHANGED")
        if cls._nested_role_conflict(doc, parameters.get("mode"), entities, parameters.get("window_ids")) is not None:
            reasons.append("POCKET_ROLE_CONFLICT")
        elif cls._ignored_cam_source((entity.id for entity in entities), roles) is not None:
            reasons.append("OPERATION_SOURCE_IGNORED")
        dependency_status = "unknown"
        if operation.dependency_hash is not None:
            if cls._cam_dependency_hash(doc, operation, roles=roles) == operation.dependency_hash:
                dependency_status = "current"
            else:
                dependency_status = "changed"
                reasons.append("OPERATION_DEPENDENCIES_CHANGED")
        return {"operation_id": operation.id, "kind": relief_job.PLANAR, "entity_ids": list(operation.entity_ids),
                "parameters": parameters, "enabled": operation.enabled, "stale": bool(reasons),
                "stale_reasons": reasons, "dependency_status": dependency_status}, entities

    def cam_list(self, document_id: str) -> dict:
        doc = self._check(document_id)
        index = {item.id: item for item in doc.drawing.entities}
        roles = dict(doc.drawing.contour_roles)
        grids = {grid.id: grid for grid in doc.drawing.height_grids}
        sources = {}
        return {"revision": doc.revision, "operations": [
            self._relief_entry(doc, row, grids=grids, sources=sources)[0] if isinstance(row, ReliefOperation)
            else self._cam_entry(doc, row, index=index, roles=roles)[0] for row in doc.drawing.cam_operations]}

    def read_operation_impact(self, document_id: str, expected_revision: int, expected_selection_epoch: int) -> dict:
        """Local-only visible current-state inventory; neither a receipt nor a path calculation."""
        return operation_impact.current_inventory(self, document_id, expected_revision, expected_selection_epoch)

    def _machining_setup_operation(self, operation_id, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        if type(operation_id) is not str or not operation_id:
            raise WorkbenchError("INVALID_ARGUMENT", "请指定完整工序 ID。")
        entry = next((item for item in doc.drawing.cam_operations if item.id == operation_id), None)
        if entry is None:
            raise WorkbenchError("UNKNOWN_OPERATION", "未找到该工序。")
        if not isinstance(entry, CamOperation):
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "浮雕工序使用自己的 S20 设置，不适用二维设置入口。")
        if json.loads(entry.settings_json).get("mode") in JOB_REVIEW:
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "此工序只绑定 A402/A403，不能附加旧版 S13 设备设置。")
        info, entities = self._cam_entry(doc, entry)
        return doc, entry, info, entities

    def get_machining_setup(self, operation_id: str, *, document_id: str, expected_revision: int) -> dict:
        doc, entry, info, _ = self._machining_setup_operation(operation_id, document_id, expected_revision)
        result = {"document_id": doc.id, "revision": doc.revision, "operation_id": entry.id,
                  "scope": "offline_setup_record_only", "parameters": info["parameters"],
                  **{key: info[key] for key in ("enabled", "stale", "stale_reasons", "dependency_status")}}
        result["required_source_fields"] = sorted({"tool", "frame", "stock", *info["parameters"]})
        if entry.machining_setup_json is None:
            return {**result, "status": "unknown", "setup": None,
                    "missing": ["stock_identity_and_thickness", "tool_identity_and_geometry",
                                "declared_coordinate_frame", "declared_parameter_sources"]}
        view = machining_setup.describe(json.loads(entry.machining_setup_json), info["parameters"])
        result["setup"] = view.pop("draft_setup")
        return {**result, **view, "status": "stale" if info["stale"] else "declared", "missing": []}

    def preview_machining_setup(self, operation_id: str, spec: dict, *,
                                document_id: str, expected_revision: int) -> dict:
        self.cancel_pending_preview()
        return self._issue_preview(*self._evaluate_setup(operation_id, spec, document_id, expected_revision))

    def _evaluate_setup(self, operation_id: str, spec: dict, document_id: str,
                        expected_revision: int) -> tuple[dict, str]:
        doc, entry, info, entities = self._machining_setup_operation(operation_id, document_id, expected_revision)
        if any(reason != "OPERATION_DEPENDENCIES_CHANGED" for reason in info["stale_reasons"]):
            raise WorkbenchError("STALE_OPERATION", "原工序的几何或必需角色已变化；请先检查或重算。")
        try:
            setup = machining_setup.normalize(spec, info["parameters"])
        except (KeyError, ValueError, TypeError, OverflowError) as error:
            raise WorkbenchError("INVALID_MACHINING_SETUP", str(error)) from error
        existing = [json.loads(other.machining_setup_json) for other in doc.drawing.cam_operations
                    if (isinstance(other, CamOperation) and other.id != entry.id
                        and other.machining_setup_json is not None)]
        try:
            machining_setup.check_shared_identities([*existing, setup])
        except ValueError as error:
            raise WorkbenchError("SETUP_ID_CONFLICT", str(error)) from error
        machining_setup.check_geometry(setup, entities)
        view = machining_setup.describe(setup, info["parameters"])
        token = cam.canonical_digest({
            "scope": view["scope"], "document_id": doc.id, "revision": doc.revision,
            "selection_epoch": doc.selection_epoch, "operation_id": entry.id, "geometry": entry.source_hash,
            "parameters": info["parameters"], "setup": setup,
        })
        return {"document_id": doc.id, "revision": doc.revision, "operation_id": entry.id, **view,
                "checked_entity_count": len(entities)}, token

    def commit_machining_setup(self, operation_id: str, spec: dict, confirmation_token: str, *,
                               document_id: str, expected_revision: int) -> dict:
        guard = {"document_id": document_id, "expected_revision": expected_revision}
        doc = self._write_guard(**guard)
        ticket = self._preview_ticket
        if ticket is None or type(confirmation_token) is not str or ticket[0] != confirmation_token:
            raise WorkbenchError("PREVIEW_MISMATCH", "请先预览并提供当前工序设置令牌。")
        p, fingerprint = self._evaluate_setup(operation_id, spec, **guard)
        if ticket[1] != fingerprint or self._preview_ticket is not ticket:
            raise WorkbenchError("PREVIEW_MISMATCH", "已选工序、版本、选区或设置变化，请重新预览确认。")
        self.cancel_pending_preview()
        text = json.dumps(p["draft_setup"], sort_keys=True, allow_nan=False)
        current = next(entry for entry in doc.drawing.cam_operations if entry.id == operation_id)
        changed = current.machining_setup_json != text
        if changed:
            updated = replace(current, machining_setup_json=text)
            # A first explicit declaration may add verified setup to a
            # currently bound operation. Replacement or legacy setup does
            # not silently bless older roles/geometry or recalculate a path.
            if (current.machining_setup_json is None and current.dependency_hash is not None
                    and current.dependency_hash == self._cam_dependency_hash(doc, current)):
                updated = replace(updated, dependency_hash=self._cam_dependency_hash(doc, updated))
            ops = tuple(updated if item.id == operation_id else item for item in doc.drawing.cam_operations)
            doc.edit(replace(doc.drawing, cam_operations=ops))
            self._changed()
        return {**self.get_machining_setup(operation_id, **self.guard()), "changed": changed}


    def preview_design_toolpath(self, entity_ids: list[str], spec: dict, setup: dict, intent: str,
                                document_id: str, expected_revision: int, *,
                                offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Generate one bounded S14 preview from current design geometry, without saving an operation."""
        doc = self._write_guard(document_id, expected_revision)
        self._guard_design_toolpath_page(offset, limit, model_hash)
        operation, report = self._design_toolpath_model(doc, entity_ids, spec, setup, intent)
        self._write_guard(document_id, expected_revision)
        return self._page_design_toolpath(operation, report, offset, limit, model_hash)

    def preview_r12_trace_toolpath(
            self, source_id: str, source_sha256: str, ordinals: list[int], spec: dict, setup: dict, intent: str,
            document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Preview stated R12 originals only, using current S11 on-line marks and S17 geometry."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        operation, report = self._r12_trace_toolpath_snapshot(
            source_id, source_sha256, ordinals, spec, setup, intent, document_id, expected_revision,
        )
        page = self._page_design_toolpath(operation, report, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "原序沿线分页期间工程已变化，不返回旧动作。")
        return page

    def _r12_trace_toolpath_snapshot(self, source_id, source_sha256, ordinals, spec, setup, intent,
                                    document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(ordinals) is not list or not 1 <= len(ordinals) <= MAX_R12_ROLE_PROPOSALS:
            raise WorkbenchError("INVALID_ARGUMENT", f"请按试算顺序明确列出 1–{MAX_R12_ROLE_PROPOSALS} 个不同的原序号。")
        toolpath_preview.validate_r12_trace_spec(spec, intent)

        ordinals = ordinals.copy()
        review = self.review_r12_contour_roles(
            document_id, expected_revision, source_id=source_id, source_sha256=source_sha256,
            proposals=[{"ordinal": ordinal, "role": "on_line"} for ordinal in ordinals])
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "核对原件期间工程已变化，不生成动作。")
        if review["status"] == "unknown":
            raise WorkbenchError("R12_SOURCE_INDEX_UNAVAILABLE", "没有记录的 R12 原序，不能代选沿线原件。")
        rows = review["rows"]
        if ((review["document_id"], review["revision"], review["source_id"], review["source_sha256"])
                != (doc.id, expected_revision, source_id, source_sha256)
                or [row["ordinal"] for row in rows] != ordinals
                or any(row["proposed_role"] != "on_line" for row in rows)):
            raise WorkbenchError("PREVIEW_MISMATCH", "本次沿线请求与已核对的原序、来源或版本不一致。")
        blocked = []
        for row in rows:
            reasons = [f"ROLE_NOT_ON_LINE ({row['current_role'] or 'unassigned'})"
                       if code == "ROLE_NOT_ON_LINE" else code for code in toolpath_preview.r12_trace_blockers(row)]
            if reasons:
                blocked.append(f"#{row['ordinal']} {', '.join(reasons)}")
        if blocked or not review["all_reviewable"]:
            raise WorkbenchError("R12_TRACE_SOURCE_BLOCKED", "整批原件沿线核对未通过：" + "；".join(blocked))

        ids = [row["current_id"] for row in rows]
        index = drawing.r12_source_index
        members = []
        for row, entity in zip(rows, self._entities(doc, ids), strict=True):
            original = index.entries[row["ordinal"] - 1]
            if (row["geometry_status"] != "unchanged" or row["reviewable"] is not True
                    or entity.id != row["original_id"] or entity.id != original.original_id):
                raise WorkbenchError("PREVIEW_MISMATCH", f"原件 #{row['ordinal']} 的当前身份与核对结果不符。")
            g = entity.geometry
            if (type(g) not in (Line, Arc, Polyline) or geometry_type(g) != original.original_type or is_closed(g)
                    or (type(g) is Polyline and (not g.vertices or g.vertices[0].xy == g.vertices[-1].xy))):
                raise WorkbenchError("UNSUPPORTED_R12_TRACE_GEOMETRY",
                                     f"原件 #{row['ordinal']} 不是支持的原生开放直线、圆弧或二维多段线。")
            members.append({"ordinal": original.ordinal, "original_type": original.original_type,
                            "entity_id": entity.id, "geometry_sha256": original.geometry_sha256})

        evidence = {"source_id": source_id, "source_sha256": source_sha256, "authenticated": False,
                    "ordinal_basis": review["ordinal_basis"], "index_sha256": index.wire()["index_sha256"],
                    "members": members}
        operation, report = self._design_toolpath_model(
            doc, ids, spec, setup, intent, binding={"scope": "offline_r12_trace_toolpath_v1", "r12_source": evidence})
        return operation, report | {"scope": "offline_r12_trace_toolpath", "r12_source": evidence}

    def preview_capsule_contour_toolpath(
            self, edges: list[dict], spec: dict, setup: dict, intent: str, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Compute one explicitly ordered native four-source capsule; never join or save CAD objects."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        snapshot = self._capsule_contour_toolpath_snapshot(edges, spec, setup, intent, document_id, expected_revision)
        page = self._page_capsule_contour_toolpath(snapshot, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "四件长圆分页期间原工程已变化，不输出旧页。")
        return page

    def preview_rectangle_contour_toolpath(
            self, edges: list[dict], spec: dict, setup: dict, intent: str, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Compute an explicitly ordered exact four-original-LINE profile without CAD joins or writes."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        snapshot = self._rectangle_contour_toolpath_snapshot(edges, spec, setup, intent, document_id, expected_revision)
        page = self._page_rectangle_contour_toolpath(snapshot, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "四件矩形分页期间原工程已变化，不输出旧页。")
        return page

    def preview_convex_line_contour_toolpath(
            self, edges: list[dict], spec: dict, setup: dict, intent: str, document_id: str, expected_revision: int,
            *, offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Current, ordered native convex straight loop with explicit inner or outer flat-end offset."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        snapshot = self._convex_line_contour_toolpath_snapshot(edges, spec, setup, intent, document_id, expected_revision)
        page = self._page_convex_line_contour_toolpath(snapshot, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "凸直线闭环分页期间工程已变化，不输出旧页。")
        return page

    def preview_convex_line_region_toolpath(
            self, edges: list[dict], spec: dict, setup: dict, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Compute one explicitly ordered native convex LINE rim, no-island and preview only."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        snapshot = self._convex_line_region_toolpath_snapshot(edges, spec, setup, document_id, expected_revision)
        page = self._page_convex_line_region_toolpath(snapshot, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "区域分页期间工程已变化，不输出旧页。")
        return page

    def preview_multispan_line_region_toolpath(
            self, edges: list[dict], spec: dict, setup: dict, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Clear explicit same-row intervals of one concave native LINE boundary, read-only."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        ordered = pocket_multispan.order(edges)
        parameters, declared = pocket_multispan.normalize(spec, setup)
        ids = [key for key, _ in ordered]
        entities = self._cam_entities(doc, ids)
        roles = dict(drawing.contour_roles)
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            if not layer.visible or layer.locked or roles.get(entity.id) not in (None, "outline", "region"):
                raise WorkbenchError("INVALID_MULTISPAN_POCKET_SOURCE",
                                     f"原 LINE {entity.id} 隐藏、锁定或角色冲突。")
        machining_setup.check_geometry(declared, entities)
        preview, evidence = pocket_multispan.preview(entities, ordered, parameters)
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        binding = {"scope": pocket_multispan.SCOPE, "source_edges": source_edges,
                   "source_roles": [roles.get(key) for key in ids]}
        witness_hash = cam.canonical_digest(binding | evidence)
        operation, report = self._package_design_toolpath(
            doc, ids, entities, parameters, declared, "clear_multispan_line_region",
            toolpath_model.OFFLINE_RECIPE_SOURCE, preview,
            binding=binding | {"scan_witness_hash": witness_hash},
        )
        pocket_multispan.verify_packaged(operation, evidence, ids, parameters["safety_z_mm"])
        report |= evidence | binding | {"scan_witness_hash": witness_hash, "island_ids": [],
                                       "boundary_path_anchor_id": ids[0], "supports_save": False,
                                       "supports_export": False, "unresolved_process_parameters": ["feed", "spindle"]}
        page = self._page_design_toolpath(operation, report, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "多区间区域试算期间原工程已变化，不返回旧切段。")
        return page

    def preview_slanted_line_region_toolpath(
            self, edges: list[dict], spec: dict, setup: dict, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Explicit native LINEs around one slanted concavity, no island, read-only."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        algorithm = pocket_split_slanted
        ordered = algorithm.order(edges)
        parameters, declared = algorithm.normalize(spec, setup)
        ids = [key for key, _ in ordered]
        entities = self._cam_entities(doc, ids)
        roles = dict(drawing.contour_roles)
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            if not layer.visible or layer.locked or roles.get(entity.id) not in (None, "outline", "region"):
                raise WorkbenchError("INVALID_SPLIT_SLANTED_POCKET_SOURCE",
                                     f"原 LINE {entity.id} 隐藏、锁定或角色冲突。")
        machining_setup.check_geometry(declared, entities)
        preview, evidence = algorithm.preview(entities, ordered, parameters)
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        witness_hash = cam.canonical_digest({"scope": algorithm.SCOPE, "source_edges": source_edges, **evidence})
        operation, report = self._package_design_toolpath(
            doc, ids, entities, parameters, declared, "clear_split_slanted_region",
            toolpath_model.OFFLINE_RECIPE_SOURCE, preview,
            binding={"scope": algorithm.SCOPE, "source_edges": source_edges, "source_roles": [roles.get(key) for key in ids],
                     "scan_witness_hash": witness_hash},
        )
        algorithm.verify_packaged(operation, evidence, ids, parameters["safety_z_mm"])
        report |= evidence | {
            "scope": algorithm.SCOPE, "source_edges": source_edges, "boundary_path_anchor_id": ids[0], "island_ids": [],
            "scan_witness_hash": witness_hash, "supports_save": False, "supports_export": False,
            "unresolved_process_parameters": ["feed", "spindle"],
        }
        page = self._page_design_toolpath(operation, report, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "斜凹区域试算或分页期间原工程已变化，不返回部分切段。")
        return page

    def preview_convex_line_round_island_toolpath(
            self, edges: list[dict], island_id: str, spec: dict, setup: dict, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, model_hash: str | None = None) -> dict:
        """Keep one original circle in an explicitly ordered slanted convex LINE rim; offline only."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(offset, limit, model_hash)
        snapshot = self._convex_line_round_island_toolpath_snapshot(
            edges, island_id, spec, setup, document_id, expected_revision,
        )
        page = self._page_convex_line_region_toolpath(snapshot, offset, limit, model_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "圆岛区域试算或分页期间原工程已变化，不返回部分切段。")
        return page

    def _convex_line_round_island_toolpath_snapshot(self, edges, island_id, spec, setup,
                                                 document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        ordered = convex_line_contour_toolpath.order(edges)
        ids = [key for key, _ in ordered]
        if type(island_id) is not str or not 1 <= len(island_id) <= 128 or island_id in ids:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供一个独立的原生 CIRCLE 岛 ID，不得也是外边。")
        all_ids = [*ids, island_id]
        entities = self._cam_entities(doc, all_ids)
        roles = dict(drawing.contour_roles)
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            allowed = (None, "region") if entity.id == island_id else (None, "outline", "region")
            if not layer.visible or layer.locked or roles.get(entity.id) not in allowed:
                raise WorkbenchError("INVALID_SPLIT_CONVEX_ROUND_ISLAND_SOURCE",
                                     f"原对象 {entity.id} 隐藏、锁定或已声明不同的工艺角色。")
        algorithm = pocket_split_convex_round_island
        parameters, declared = algorithm.normalize(spec, setup)
        machining_setup.check_geometry(declared, entities)
        preview, evidence = algorithm.preview(entities[:-1], ordered, entities[-1], parameters)
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        scope = algorithm.SCOPE
        witness_hash = algorithm.witness_digest(source_edges, evidence)
        operation, report = self._package_design_toolpath(
            doc, all_ids, entities, parameters, declared, "clear_split_convex_round_island_region",
            toolpath_model.OFFLINE_RECIPE_SOURCE, preview,
            binding=algorithm.source_binding(source_edges, [roles.get(key) for key in all_ids], island_id, witness_hash),
        )
        algorithm.verify_packaged(operation, evidence, all_ids, parameters["safety_z_mm"])
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "圆岛区域试算期间原工程已变化，不返回部分切段。")
        return operation, report | evidence | {
            "scope": scope, "source_edges": source_edges, "boundary_path_anchor_id": ids[0], "island_ids": [island_id],
            "scan_witness_hash": witness_hash, "supports_save": False, "supports_export": False,
            "unresolved_process_parameters": ["feed", "spindle"],
        }

    def inspect_convex_line_round_island_preview_points(
        self, edges: list[dict], island_id: str, spec: dict, setup: dict, model_hash: str, scan_witness_hash: str,
        points_work_xy_mm: list[list[float]], document_id: str, expected_revision: int,
    ) -> dict:
        """Only the current read-only original LINE + CIRCLE S18 single-lane preview is eligible."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(0, 1, model_hash)
        if model_hash is None or not engraving_recipe_pair_preset.valid_record_hash(scan_witness_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "圆岛样点须提供当前实际单道的模型和扫描证据两份摘要。")
        points = planar_playback.probe_coordinates(points_work_xy_mm, max_count=split_convex_round_island_probe.MAX_POINTS,
                                                   exact=True)

        def current():
            if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
                raise WorkbenchError("STALE_DOCUMENT", "圆岛样点复核期间工程已变化，不返回任何帧。")

        frozen = self._convex_line_round_island_toolpath_snapshot(
            edges, island_id, spec, setup, document_id, expected_revision,
        )
        current()
        algorithm = pocket_split_convex_round_island
        parameters, declaration = algorithm.normalize(spec, setup)
        ordered = convex_line_contour_toolpath.order(edges)
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        ids = [key for key, _ in ordered] + [island_id]
        entities = self._cam_entities(doc, ids)
        roles = dict(drawing.contour_roles)
        binding = algorithm.source_binding(source_edges, [roles.get(key) for key in ids], island_id, scan_witness_hash)
        intent = "clear_split_convex_round_island_region"
        request_id = self._design_toolpath_request_id(doc, cam.geometry_fingerprint(entities), parameters,
                                                      declaration, intent, toolpath_model.OFFLINE_RECIPE_SOURCE, binding)
        expected = {"document_id": document_id, "revision": expected_revision, "operation_id": f"preview:{request_id}",
                    "source_edges": source_edges, "entity_ids": ids, "model_hash": model_hash,
                    "scan_witness_hash": scan_witness_hash, "intent": intent, "parameters": parameters,
                    **{key: declaration[key] for key in ("stock", "tool", "frame")}}
        current()
        result = split_convex_round_island_probe.inspect(frozen, points, expected, entities[-1])
        current()
        return result

    def _convex_line_region_toolpath_snapshot(self, edges, spec, setup, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        ordered = convex_line_contour_toolpath.order(edges)
        parameters, declared = pocket_split_convex.normalize(spec, setup)
        ids = [key for key, _ in ordered]
        entities = self._cam_entities(doc, ids)
        roles = dict(drawing.contour_roles)
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            if not layer.visible or layer.locked or roles.get(entity.id) not in (None, "outline", "region"):
                raise WorkbenchError("INVALID_SPLIT_CONVEX_POCKET_SOURCE",
                                     f"原 LINE {entity.id} 隐藏、锁定或已声明不同的工艺角色。")
        machining_setup.check_geometry(declared, entities)
        preview, evidence = pocket_split_convex.preview(entities, ordered, parameters)
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        scope = pocket_split_convex.SCOPE
        operation, report = self._package_design_toolpath(
            doc, ids, entities, parameters, declared, "clear_split_convex_region",
            toolpath_model.OFFLINE_RECIPE_SOURCE, preview,
            binding={"scope": scope, "source_edges": source_edges, "source_roles": [roles.get(key) for key in ids],
                     "verification": evidence["verification"], "scan_rows": evidence["scan_rows"]},
        )

        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "区域试算期间工程已变化，不输出旧页。")
        return operation, report | evidence | {
            "scope": scope, "source_edges": source_edges, "boundary_path_anchor_id": ids[0],
            "island_ids": [], "unresolved_process_parameters": ["feed", "spindle"],
        }

    @staticmethod
    def _page_convex_line_region_toolpath(snapshot, offset, limit, model_hash):
        operation, report = snapshot
        # Multiple desktop pages share this source. No page may share mutable
        # row metadata or machining settings with the frozen model.
        return deepcopy(Commands._page_design_toolpath(operation, report, offset, limit, model_hash))

    def _convex_line_contour_toolpath_snapshot(self, edges, spec, setup, intent, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        ordered = convex_line_contour_toolpath.order(edges)
        parameters, declaration = convex_line_contour_toolpath.normalize_configuration(spec, setup, intent)
        ids = [key for key, _ in ordered]
        entities = self._cam_entities(doc, ids)
        roles = dict(drawing.contour_roles)
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            if not layer.visible or layer.locked or roles.get(entity.id) not in (None, "outline"):
                raise WorkbenchError("INVALID_CONVEX_LINE_PROFILE_SOURCE",
                                     f"原件 {entity.id} 隐藏、锁定或已声明不同的工艺角色。")
        steps, cuts, evidence = convex_line_contour_toolpath.preview(entities, ordered, parameters)
        machining_setup.check_geometry(declaration, entities)
        scope = convex_line_contour_toolpath.SCOPE
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        operation, report = self._package_design_toolpath(
            doc, ids, entities, parameters, declaration, intent, "computed_offline_preview", None,
            binding={"scope": scope, "source_edges": source_edges}, native_steps=steps,
        )
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "凸直线闭环试算期间工程已变化，不输出旧页。")
        return operation, report | evidence | {"scope": scope, "source_edges": source_edges}, cuts

    def _rectangle_contour_inputs(self, doc, drawing, edges, spec, setup, intent):
        ordered = toolpath_preview.order_four_contour_edges(edges)
        parameters, declaration = rectangle_contour_toolpath.normalize_configuration(spec, setup, intent)
        entities = self._cam_entities(doc, [key for key, _ in ordered])
        roles = dict(drawing.contour_roles)
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            if not layer.visible or layer.locked or roles.get(entity.id) not in (None, "outline"):
                raise WorkbenchError("INVALID_RECTANGLE_PROFILE_SOURCE",
                                     f"原件 {entity.id} 隐藏、锁定或已声明不同的工艺角色。")
        return ordered, parameters, declaration, entities

    def _rectangle_contour_toolpath_snapshot(self, edges, spec, setup, intent, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        ordered, parameters, declaration, entities = self._rectangle_contour_inputs(
            doc, drawing, edges, spec, setup, intent,
        )
        ids = [key for key, _ in ordered]
        steps, cuts, evidence = rectangle_contour_toolpath.preview(entities, ordered, parameters)
        machining_setup.check_geometry(declaration, entities)
        scope = rectangle_contour_toolpath.SCOPE
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        operation, report = self._package_design_toolpath(
            doc, ids, entities, parameters, declaration, intent, "computed_offline_preview", None,
            binding={"scope": scope, "source_edges": source_edges}, native_steps=steps,
        )
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "四件矩形预览期间原工程已变化，不输出旧页。")
        return operation, report | evidence | {"scope": scope, "source_edges": source_edges}, cuts

    def _capsule_contour_toolpath_snapshot(self, edges, spec, setup, intent, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        ordered = capsule_contour_toolpath.order(edges)
        parameters, declaration = capsule_contour_toolpath.normalize_configuration(spec, setup, intent)
        ids = [key for key, _ in ordered]
        entities = self._cam_entities(doc, ids)
        roles = dict(drawing.contour_roles)
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        for entity in entities:
            layer = layers[entity.layer.casefold()]
            if not layer.visible or layer.locked or roles.get(entity.id) not in (None, "outline"):
                raise WorkbenchError("INVALID_CAPSULE_PROFILE_SOURCE",
                                     f"原件 {entity.id} 隐藏、锁定或已声明不同的工艺角色。")
        preview, pieces, evidence = capsule_contour_toolpath.preview(entities, ordered, parameters)
        machining_setup.check_geometry(declaration, entities)
        source_edges = [{"entity_id": key, "reverse": reverse} for key, reverse in ordered]
        operation, report = self._package_design_toolpath(
            doc, ids, entities, parameters, declaration, intent, "computed_offline_preview", preview,
            binding={"scope": capsule_contour_toolpath.SCOPE, "source_edges": source_edges},
        )
        cuts = capsule_contour_toolpath.cut_sources(operation, pieces, ordered)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "四件长圆预览期间原工程已变化，不输出旧页。")
        return operation, report | evidence | {"scope": capsule_contour_toolpath.SCOPE, "source_edges": source_edges}, cuts

    @staticmethod
    def _page_split_contour_toolpath(snapshot, offset, limit, model_hash):
        operation, report, cuts = snapshot
        result = Commands._page_design_toolpath(operation, report, offset, limit, model_hash)
        return result | {"cut_sources": [row for row in cuts if offset <= row["action_index"] < offset + limit]}

    _page_capsule_contour_toolpath = _page_split_contour_toolpath
    _page_rectangle_contour_toolpath = _page_split_contour_toolpath
    @staticmethod
    def _page_convex_line_contour_toolpath(snapshot, offset, limit, model_hash):
        # The desktop reuses its frozen source on every page. A returned page
        # must not share writable source labels or setup lists with that source.
        return deepcopy(Commands._page_split_contour_toolpath(snapshot, offset, limit, model_hash))

    @staticmethod
    def _capsule_plan_metadata(doc, plan, *, changed=None):
        result = {
            "scope": capsule_contour_plan.SCOPE, "schema_version": capsule_contour_plan.VERSION,
            "document_id": doc.id, "revision": doc.revision, "status": "empty",
            "plan": None, "source_issues": [], "toolpath_generated": False,
            "active_cam_operation": False, "machine_ready": False, "supports_export": False, "writes_files": False,
        }
        if plan is not None:
            issues = capsule_contour_plan.source_issues(doc.drawing, plan)
            result.update(status="stale" if issues else "ready_to_recalculate",
                          plan=capsule_contour_plan.entry(plan), source_issues=issues)
        return result if changed is None else result | {"changed": changed}

    @staticmethod
    def _require_capsule_plan(drawing, plan_id, record_hash, *, name=None):
        if not capsule_contour_plan.valid_id(plan_id) or not capsule_contour_plan.valid_hash(record_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供当前已核长圆方案的原 ID 与完整记录摘要。")
        plan = drawing.capsule_contour_plan
        if plan is None or plan.id != plan_id or plan.record_hash != record_hash or (name is not None and plan.name != name):
            raise WorkbenchError("STALE_PROJECT_CAPSULE_PLAN", "当前长圆方案与明确指认的名称、身份或记录摘要不符。")
        return plan

    def inspect_project_capsule_contour_plan(self, document_id: str, expected_revision: int) -> dict:
        """Inspect the inactive named recipe's metadata and actual source status without CAM."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        report = self._capsule_plan_metadata(doc, drawing.capsule_contour_plan)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "查看已核长圆声明期间原工程变化。")
        return report

    def confirm_project_capsule_contour_plan(
            self, name: str, edges: list[dict], spec: dict, setup: dict, intent: str, model_hash: str,
            document_id: str, expected_revision: int, *, confirmed: bool,
            expected_plan_id: str | None = None, expected_record_hash: str | None = None) -> dict:
        """Explicit compare-and-set for one currently reviewed, recipe-only slot; no disk write."""
        return self._confirm_project_capsule_contour_plan(
            name, edges, spec, setup, intent, model_hash, document_id, expected_revision, confirmed=confirmed,
            expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash,
        )

    def _confirm_project_capsule_contour_plan(
            self, name, edges, spec, setup, intent, model_hash, document_id, expected_revision, *,
            confirmed, expected_plan_id=None, expected_record_hash=None, view_current=None):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if confirmed is not True:
            raise WorkbenchError("CAPSULE_PLAN_CONFIRMATION_REQUIRED", "须另行确认当前长圆试算，才会存入工程内存。")
        capsule_contour_plan.plan_name(name)
        if not capsule_contour_plan.valid_hash(model_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前实际长圆预览的完整模型摘要。")
        if expected_plan_id is None and expected_record_hash is None:
            if drawing.capsule_contour_plan is not None:
                raise WorkbenchError("PROJECT_CAPSULE_PLAN_EXISTS", "已有长圆方案，替换须明确提供原 ID 与原记录摘要。")
            old = None
        else:
            old = self._require_capsule_plan(drawing, expected_plan_id, expected_record_hash)

        operation, result, _ = self._capsule_contour_toolpath_snapshot(edges, spec, setup, intent, document_id, expected_revision)
        if result["model_hash"] != model_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "原件、配置或经过试算的完整模型已不同，未存入长圆方案。")
        # Archive only the declaration actually used by the frozen preview,
        # never client-supplied action data or the resulting model digest.
        recipe = {"edges": result["source_edges"], "spec": result["parameters"], "intent": result["intent"],
                  "setup": {"units": result["units"], "stock": result["stock"], "tool": operation.tool.as_dict(),
                            "frame": operation.frame.as_dict(), "sources": dict(operation.source.parameter_sources)}}
        candidate = capsule_contour_plan.create(uuid4().hex if old is None else old.id, name, recipe, drawing)
        if capsule_contour_plan.source_issues(drawing, candidate):
            raise WorkbenchError("STALE_PROJECT_CAPSULE_PLAN_SOURCE", "不能保存当前无法验证的原长圆来源。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "确认已核长圆方案期间原工程变化，未存入。")
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_CAPSULE_PLAN_VIEW", "确认窗口已停用或输入已变，未存入长圆方案。")
        changed = candidate != old
        if changed:
            doc.edit(replace(drawing, capsule_contour_plan=candidate))
        report = self._capsule_plan_metadata(doc, candidate, changed=changed)
        if changed:
            self._changed()
        return report

    def read_project_capsule_contour_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, review_hash: str | None = None) -> dict:
        """Recalculate the whole currently bound native source on every request; page a distinct review."""
        self._write_guard(document_id, expected_revision)
        self._guard_design_toolpath_page(offset, limit, review_hash)
        frozen = self._project_capsule_contour_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        return self._page_project_capsule_contour_plan(frozen, offset, limit, review_hash)

    def _project_capsule_contour_plan_snapshot(self, plan_id, name, record_hash, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        capsule_contour_plan.plan_name(name)
        plan = self._require_capsule_plan(drawing, plan_id, record_hash, name=name)
        issues = capsule_contour_plan.source_issues(drawing, plan)
        if issues:
            reason = issues[0]
            raise WorkbenchError("STALE_PROJECT_CAPSULE_PLAN_SOURCE",
                                 f"已核长圆原件 {reason['entity_id']!r} 已失效：{reason['code']}。")
        recipe = capsule_contour_plan.entry(plan)["recipe"]
        frozen = self._capsule_contour_toolpath_snapshot(**recipe, document_id=document_id, expected_revision=expected_revision)
        source = frozen[1]
        identity = {"scope": capsule_contour_plan.REVIEW_SCOPE, "record_schema_version": capsule_contour_plan.VERSION,
                    "document_id": document_id, "revision": expected_revision, "plan_id": plan_id, "name": name,
                    "record_hash": record_hash, "current_model_hash": source["model_hash"]}
        summary = identity | {
            "review_hash": cam.canonical_digest(identity), "source_preview_scope": source["scope"],
            "status": "recalculated", "toolpath_generated": True, "active_cam_operation": False, "supports_export": False,
        }
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "读取已核长圆动作期间原工程变化，不返回旧页。")
        return frozen, summary, doc, drawing

    def _page_project_capsule_contour_plan(self, snapshot, offset, limit, review_hash):
        frozen, summary, doc, drawing = snapshot
        self._guard_design_toolpath_page(offset, limit, review_hash)
        if review_hash is not None and summary["review_hash"] != review_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "原记录、工程版本或实算刀路已变化，请重新读取长圆首屏。")
        page = self._page_capsule_contour_toolpath(frozen, offset, limit, summary["current_model_hash"])
        if self._write_guard(summary["document_id"], summary["revision"]) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "读取已核长圆动作期间原工程变化，不返回旧页。")
        return {k: v for k, v in page.items() if k != "model_hash"} | summary

    def inspect_project_capsule_contour_plan_points(
            self, plan_id: str, name: str, record_hash: str, review_hash: str, points_work_xy_mm: list[list[float]],
            document_id: str, expected_revision: int) -> dict:
        """Nominal cut-only samples of the current complete S21 review, not an active CAM operation."""
        doc = self._write_guard(document_id, expected_revision)
        capsule_contour_plan.plan_name(name)
        self._require_capsule_plan(doc.drawing, plan_id, record_hash, name=name)
        if not capsule_contour_plan.valid_hash(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供当前已核长圆完整复算摘要。")
        points = capsule_contour_probe.coordinates(points_work_xy_mm)
        snapshot = self._project_capsule_contour_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        return self._probe_project_capsule_contour_snapshot(snapshot, points, review_hash)

    def _probe_project_capsule_contour_snapshot(self, snapshot, points, review_hash):
        """Evaluate the same already validated S21 snapshot; desktop does not regenerate its path."""
        _, summary, doc, drawing = snapshot
        document_id, expected_revision = summary["document_id"], summary["revision"]
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "已核长圆样点复核期间工程变化，不返回任何帧。")
        plan = self._require_capsule_plan(drawing, summary["plan_id"], summary["record_hash"], name=summary["name"])
        result = capsule_contour_probe.inspect(plan, snapshot, points, document_id, expected_revision, review_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "已核长圆样点复核期间工程变化，不返回任何帧。")
        return result

    def remove_project_capsule_contour_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            confirmed: bool) -> dict:
        """Remove only the confirmed recipe slot, even if its original source is now stale."""
        return self._remove_project_capsule_contour_plan(
            plan_id, name, record_hash, document_id, expected_revision, confirmed=confirmed,
        )

    def _remove_project_capsule_contour_plan(
            self, plan_id, name, record_hash, document_id, expected_revision, *, confirmed, view_current=None):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if confirmed is not True:
            raise WorkbenchError("CAPSULE_PLAN_CONFIRMATION_REQUIRED", "须明确确认删除当前长圆方案，不删除原图。")
        capsule_contour_plan.plan_name(name)
        self._require_capsule_plan(drawing, plan_id, record_hash, name=name)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "删除已核长圆方案期间原工程变化。")
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_CAPSULE_PLAN_VIEW", "确认窗口已停用或输入已变，未移除长圆方案。")
        doc.edit(replace(drawing, capsule_contour_plan=None))
        report = self._capsule_plan_metadata(doc, None, changed=True)
        self._changed()
        return report

    @staticmethod
    def _convex_line_plan_metadata(doc, plan):
        row = convex_line_contour_plan.entry(plan) if plan is not None else None
        issues = convex_line_contour_plan.source_issues(doc.drawing, plan) if plan is not None else []
        return {
            "scope": convex_line_contour_plan.SCOPE, "schema_version": convex_line_contour_plan.VERSION,
            "document_id": doc.id, "revision": doc.revision, "plan": row, "source_issues": issues,
            "status": "empty" if plan is None else "stale" if issues else "ready_to_recalculate",
            "toolpath_generated": False, "active_cam_operation": False, "machine_ready": False,
            "supports_export": False, "writes_files": False,
        }

    @staticmethod
    def _require_convex_line_plan(drawing, plan_id, record_hash, *, name=None):
        if not convex_line_contour_plan.valid_id(plan_id) or not convex_line_contour_plan.valid_hash(record_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供当前斜边凸闭环方案 ID 与完整记录摘要。")
        plan = drawing.convex_line_contour_plan
        if plan is None or plan.id != plan_id or plan.record_hash != record_hash or (name is not None and plan.name != name):
            raise WorkbenchError("STALE_PROJECT_CONVEX_LINE_PLAN", "当前斜边凸闭环方案与指定名称、ID 或记录摘要不符。")
        return plan

    def _require_current_convex_line_plan_context(self, doc, drawing, document_id, expected_revision):
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "斜边凸闭环方案复核期间原工程变化，拒绝返回或写入旧结果。")

    def inspect_project_convex_line_contour_plan(self, document_id: str, expected_revision: int) -> dict:
        """Read one recipe slot and original-source status without computing a toolpath."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        report = self._convex_line_plan_metadata(doc, drawing.convex_line_contour_plan)
        self._require_current_convex_line_plan_context(doc, drawing, document_id, expected_revision)
        return report

    def confirm_project_convex_line_contour_plan(
            self, name: str, edges: list[dict], spec: dict, setup: dict, intent: str, model_hash: str,
            document_id: str, expected_revision: int, *, confirmed: bool,
            expected_plan_id: str | None = None, expected_record_hash: str | None = None) -> dict:
        """Confirm a complete prior S17 model; compare-and-set canonical inputs in project memory."""
        return self._confirm_project_convex_line_contour_plan(
            name, edges, spec, setup, intent, model_hash, document_id, expected_revision, confirmed=confirmed,
            expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash,
        )

    def _confirm_project_convex_line_contour_plan(
            self, name, edges, spec, setup, intent, model_hash, document_id, expected_revision, *,
            confirmed, expected_plan_id=None, expected_record_hash=None, view_current=None):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if confirmed is not True:
            raise WorkbenchError("CONVEX_LINE_PLAN_CONFIRMATION_REQUIRED", "须另行确认当前 S17 试算，才会存入工程内存。")
        convex_line_contour_plan.plan_name(name)
        if not convex_line_contour_plan.valid_hash(model_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前完整斜边凸闭环试算的模型摘要。")
        if expected_plan_id is None and expected_record_hash is None:
            if drawing.convex_line_contour_plan is not None:
                raise WorkbenchError("PROJECT_CONVEX_LINE_PLAN_EXISTS", "已有斜边凸闭环方案，替换须核对原 ID 与记录摘要。")
            old = None
        else:
            old = self._require_convex_line_plan(drawing, expected_plan_id, expected_record_hash)
        operation, result, _ = self._convex_line_contour_toolpath_snapshot(
            edges, spec, setup, intent, document_id, expected_revision)
        if result["model_hash"] != model_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "当前原 LINE、试算设置或完整模型不符，未存入方案。")
        recipe = {"edges": result["source_edges"], "spec": result["parameters"], "intent": result["intent"],
                  "setup": {"units": result["units"], "stock": result["stock"], "tool": operation.tool.as_dict(),
                            "frame": operation.frame.as_dict(), "sources": dict(operation.source.parameter_sources)}}
        candidate = convex_line_contour_plan.create(uuid4().hex if old is None else old.id, name, recipe, drawing)
        preview = self._convex_line_plan_metadata(doc, candidate)
        if preview["source_issues"]:
            raise WorkbenchError("STALE_PROJECT_CONVEX_LINE_PLAN_SOURCE", "方案原 LINE 失效，未存入。")
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_CONVEX_LINE_PLAN_VIEW", "确认窗口已停用或输入改变，未存入方案。")
        self._require_current_convex_line_plan_context(doc, drawing, document_id, expected_revision)
        changed = candidate != old
        if changed:
            doc.edit(replace(drawing, convex_line_contour_plan=candidate))
        report = preview | {"changed": changed, "revision": doc.revision}
        if changed:
            self._changed()
        return report

    def read_project_convex_line_contour_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, review_hash: str | None = None) -> dict:
        """Recalculate complete original-source geometry before giving any page of distinct S21 review."""
        self._write_guard(document_id, expected_revision)
        self._guard_design_toolpath_page(offset, limit, review_hash)
        snapshot = self._project_convex_line_contour_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        return self._page_project_convex_line_contour_plan(snapshot, offset, limit, review_hash)

    def _project_convex_line_contour_plan_snapshot(self, plan_id, name, record_hash, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        convex_line_contour_plan.plan_name(name)
        plan = self._require_convex_line_plan(drawing, plan_id, record_hash, name=name)
        recipe = convex_line_contour_plan.entry(plan)["recipe"]
        issues = convex_line_contour_plan.source_issues(drawing, plan)
        if issues:
            reason = issues[0]
            raise WorkbenchError("STALE_PROJECT_CONVEX_LINE_PLAN_SOURCE",
                                 f"原 LINE {reason['entity_id']!r} 已失效：{reason['code']}。")
        frozen = self._convex_line_contour_toolpath_snapshot(**recipe, document_id=document_id, expected_revision=expected_revision)
        source = frozen[1]
        identity = {"scope": convex_line_contour_plan.REVIEW_SCOPE,
                    "record_schema_version": convex_line_contour_plan.VERSION, "document_id": document_id,
                    "revision": expected_revision, "plan_id": plan_id, "name": name, "record_hash": record_hash,
                    "current_model_hash": source["model_hash"]}
        summary = identity | {
            "review_hash": cam.canonical_digest(identity), "source_preview_scope": source["scope"],
            "status": "recalculated", "toolpath_generated": True, "active_cam_operation": False,
            "supports_export": False, "machine_ready": False, "writes_files": False,
        }
        self._require_current_convex_line_plan_context(doc, drawing, document_id, expected_revision)
        return frozen, summary, doc, drawing

    def _page_project_convex_line_contour_plan(self, snapshot, offset, limit, review_hash):
        frozen, summary, doc, drawing = snapshot
        self._guard_design_toolpath_page(offset, limit, review_hash)
        document_id, revision = summary["document_id"], summary["revision"]
        self._require_current_convex_line_plan_context(doc, drawing, document_id, revision)
        if review_hash is not None and summary["review_hash"] != review_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "现有声明、工程版本或完整实算已变，请重新读取首屏。")
        page = self._page_convex_line_contour_toolpath(frozen, offset, limit, summary["current_model_hash"])
        self._require_current_convex_line_plan_context(doc, drawing, document_id, revision)
        return {key: value for key, value in page.items() if key != "model_hash"} | summary

    def remove_project_convex_line_contour_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            confirmed: bool) -> dict:
        """Explicitly remove only the matching declaration, including one with obsolete sources."""
        return self._remove_project_convex_line_contour_plan(
            plan_id, name, record_hash, document_id, expected_revision, confirmed=confirmed,
        )

    def _remove_project_convex_line_contour_plan(
            self, plan_id, name, record_hash, document_id, expected_revision, *, confirmed, view_current=None):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if confirmed is not True:
            raise WorkbenchError("CONVEX_LINE_PLAN_CONFIRMATION_REQUIRED", "须明确确认删除斜边凸闭环方案，不删除原图。")
        convex_line_contour_plan.plan_name(name)
        self._require_convex_line_plan(drawing, plan_id, record_hash, name=name)
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_CONVEX_LINE_PLAN_VIEW", "确认窗口已停用或输入改变，未移除方案。")
        self._require_current_convex_line_plan_context(doc, drawing, document_id, expected_revision)
        doc.edit(replace(drawing, convex_line_contour_plan=None))
        result = self._convex_line_plan_metadata(doc, None)
        self._changed()
        return result | {"changed": True}

    def inspect_project_rectangle_contour_plan(self, document_id: str, expected_revision: int) -> dict:
        return rectangle_contour_plan.inspect(self, document_id, expected_revision)

    def confirm_project_rectangle_contour_plan(
            self, name: str, edges: list[dict], spec: dict, setup: dict, intent: str, model_hash: str,
            document_id: str, expected_revision: int, *, confirmed: bool) -> dict:
        return self._confirm_project_rectangle_contour_plan(name, edges, spec, setup, intent, model_hash,
                                                          document_id, expected_revision, confirmed=confirmed)

    def _confirm_project_rectangle_contour_plan(self, name, edges, spec, setup, intent, model_hash,
                                                document_id, expected_revision, *, confirmed, view_current=None):
        # A local UI may retire mid-computation; this callable is not part of the MCP/IPC protocol.
        return rectangle_contour_plan.confirm(self, name, edges, spec, setup, intent, model_hash,
                                              document_id, expected_revision, confirmed, view_current=view_current)

    def read_project_rectangle_contour_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, review_hash: str | None = None) -> dict:
        return rectangle_contour_plan.recalculate(self, plan_id, name, record_hash, document_id, expected_revision,
                                                   offset, limit, review_hash)

    def inspect_project_rectangle_contour_plan_points(
            self, plan_id: str, name: str, record_hash: str, review_hash: str, points_work_xy_mm: list[list[float]],
            document_id: str, expected_revision: int) -> dict:
        """Read-only nominal cut points of the exact, freshly recomputed v21 declaration."""
        return rectangle_contour_plan.inspect_points(self, plan_id, name, record_hash, review_hash, points_work_xy_mm,
                                                      document_id, expected_revision)

    def remove_project_rectangle_contour_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            confirmed: bool) -> dict:
        return self._remove_project_rectangle_contour_plan(plan_id, name, record_hash, document_id, expected_revision,
                                                           confirmed=confirmed)

    def _remove_project_rectangle_contour_plan(self, plan_id, name, record_hash, document_id, expected_revision, *,
                                               confirmed, view_current=None):
        return rectangle_contour_plan.remove(self, plan_id, name, record_hash, document_id, expected_revision,
                                             confirmed, view_current=view_current)

    def inspect_project_r12_trace_plan(self, document_id: str, expected_revision: int) -> dict:
        return r12_trace_plan.inspect(self, document_id, expected_revision)

    def confirm_project_r12_trace_plan(
            self, name: str, source_id: str, source_sha256: str, ordinals: list[int], spec: dict, setup: dict,
            intent: str, model_hash: str, document_id: str, expected_revision: int, *, confirmed: bool) -> dict:
        return self._confirm_project_r12_trace_plan(name, source_id, source_sha256, ordinals, spec, setup, intent,
                                                     model_hash, document_id, expected_revision, confirmed=confirmed)

    def _confirm_project_r12_trace_plan(self, name, source_id, source_sha256, ordinals, spec, setup, intent,
                                        model_hash, document_id, expected_revision, *, confirmed, view_current=None):
        # Local desktop callback only; the registered Commands/MCP mutation does not accept it.
        return r12_trace_plan.confirm(self, name, source_id, source_sha256, ordinals, spec, setup, intent,
                                      model_hash, document_id, expected_revision, confirmed, view_current=view_current)

    def read_project_r12_trace_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            offset: int = 0, limit: int = 50, review_hash: str | None = None) -> dict:
        return r12_trace_plan.recalculate(self, plan_id, name, record_hash, document_id, expected_revision,
                                          offset, limit, review_hash)

    def inspect_project_r12_trace_plan_points(
            self, plan_id: str, name: str, record_hash: str, review_hash: str, points_work_xy_mm: list[list[float]],
            document_id: str, expected_revision: int) -> dict:
        """Sample genuine cuts of the exact freshly recomputed, named original R12 trace."""
        return r12_trace_probe.inspect(self, plan_id, name, record_hash, review_hash, points_work_xy_mm,
                                       document_id, expected_revision)

    def remove_project_r12_trace_plan(
            self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
            confirmed: bool) -> dict:
        return self._remove_project_r12_trace_plan(plan_id, name, record_hash, document_id, expected_revision,
                                                    confirmed=confirmed)

    def _remove_project_r12_trace_plan(self, plan_id, name, record_hash, document_id, expected_revision, *,
                                       confirmed, view_current=None):
        return r12_trace_plan.remove(self, plan_id, name, record_hash, document_id, expected_revision, confirmed,
                                     view_current=view_current)

    @staticmethod
    def _guard_design_toolpath_page(offset, limit, model_hash):
        if (type(offset) is not int or not 0 <= offset <= toolpath_model.MAX_STEPS
                or type(limit) is not int or not 1 <= limit <= 100):
            raise WorkbenchError("INVALID_ARGUMENT", "统一刀路每页需要 1 至 100 个动作及有效偏移。")
        if model_hash is None and offset:
            raise WorkbenchError("PREVIEW_MISMATCH", "后续页需要首屏生成的模型摘要。")
        if model_hash is not None and (type(model_hash) is not str or len(model_hash) != 64
                                       or any(c not in "0123456789abcdef" for c in model_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "需要有效的模型摘要。")

    def _design_toolpath_model(self, doc, entity_ids, spec, setup, intent, *, source_kind="computed_offline_preview",
                               binding=None):
        if (type(entity_ids) is not list or not 1 <= len(entity_ids) <= cam.MAX_SEGMENTS
                or any(type(key) is not str or not key for key in entity_ids)):
            raise WorkbenchError("INVALID_ARGUMENT", "请明确给出非空的设计对象 ID 列表。")
        entities = self._cam_entities(doc, entity_ids)
        self._require_unignored_cam_sources(doc, entity_ids)
        parameters, declaration = toolpath_preview.normalize_design_setup(spec, setup, intent, source_kind=source_kind)
        preview = cam.preview(entities, parameters)
        machining_setup.check_geometry(declaration, entities)
        return self._package_design_toolpath(doc, entity_ids, entities, parameters, declaration, intent, source_kind, preview,
                                             binding=binding)

    @staticmethod
    def _design_toolpath_request_id(doc, geometry_hash, parameters, declaration, intent, source_kind, binding):
        return cam.canonical_digest({
            "scope": "offline_design_toolpath_preview_v1", "document_id": doc.id, "revision": doc.revision,
            "geometry_hash": geometry_hash, "parameters": parameters,
            "machining_setup": declaration, "intent": intent,
            **({"source_kind": source_kind} if source_kind != "computed_offline_preview" else {}),
            **({"binding": binding} if binding is not None else {}),
        })

    @staticmethod
    def _package_design_toolpath(doc, entity_ids, entities, parameters, declaration, intent, source_kind, preview,
                                 *, binding=None, native_steps=None):
        request_id = Commands._design_toolpath_request_id(
            doc, cam.geometry_fingerprint(entities), parameters, declaration, intent, source_kind, binding,
        )
        operation_id = f"preview:{request_id}"
        model = (toolpath_preview.from_previews(((operation_id, entity_ids, declaration, preview),), source_kind=source_kind)
                 if native_steps is None else toolpath_preview.from_native_steps(
                     operation_id, entity_ids, declaration, native_steps, source_kind=source_kind))
        encoded = model.to_json().encode("utf-8")
        if len(encoded) > toolpath_model.MAX_JSON_BYTES:
            raise WorkbenchError("TOOLPATH_LIMIT", "统一模型超过 16 MiB，请减少选区或分层。")
        bound_hash = sha256(encoded).hexdigest()
        operation, = model.operations
        return operation, {
            "document_id": doc.id, "revision": doc.revision, "scope": "offline_design_toolpath_preview",
            "model_scope": toolpath_model.SCOPE, "schema_version": toolpath_model.VERSION, "units": "mm",
            "model_hash": bound_hash, "operation_id": operation_id, "entity_ids": list(entity_ids),
            "intent": intent, "parameters": parameters, "stock": declaration["stock"],
            "tool": operation.tool.as_dict(), "frame": operation.frame.as_dict(), "source": operation.source.as_dict(),
            "step_count": len(operation.steps),
        }

    @staticmethod
    def _page_design_toolpath(operation, report, offset, limit, model_hash):
        if model_hash is not None and model_hash != report["model_hash"]:
            raise WorkbenchError("PREVIEW_MISMATCH", "预览、选区、设置或意图已变化，请重新读首屏。")
        if offset > len(operation.steps):
            raise WorkbenchError("INVALID_ARGUMENT", "预览偏移超过该模型的动作总数。")
        end = offset + limit
        return report | {
            "offset": offset, "next_offset": end if end < len(operation.steps) else None,
            "steps": [{"index": index, **step.as_dict()} for index, step in enumerate(operation.steps[offset:end], offset)],
        }

    def inspect_engraving_recipe(self, assignments: list[dict], draft_hash: str, recipe: dict,
                                 document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        report, _, _ = engraving_recipe.review(doc, assignments, draft_hash, recipe)
        self._write_guard(document_id, expected_revision)
        return report

    def preview_engraving_recipe_toolpath(self, assignments: list[dict], draft_hash: str, recipe: dict,
                                         recipe_hash: str, document_id: str, expected_revision: int, *,
                                         offset=0, limit=50, model_hash: str | None = None) -> dict:
        self._write_guard(document_id, expected_revision)
        self._guard_design_toolpath_page(offset, limit, model_hash)
        operation, report = self._engraving_recipe_toolpath_snapshot(
            assignments, draft_hash, recipe, recipe_hash, document_id, expected_revision,
        )
        return self._page_design_toolpath(operation, report, offset, limit, model_hash)

    def _engraving_recipe_toolpath_snapshot(self, assignments, draft_hash, recipe, recipe_hash,
                                            document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        review, spec, setup = engraving_recipe.review(doc, assignments, draft_hash, recipe)
        if type(recipe_hash) is not str or recipe_hash != review["recipe_hash"]:
            raise WorkbenchError("STALE_ENGRAVING_RECIPE", "配置已改变，请重新核对全部字段。")
        if review["missing_fields"]:
            raise WorkbenchError("ENGRAVING_RECIPE_INCOMPLETE", "几何试算必需字段尚缺：" + "、".join(review["missing_fields"]))
        operation, report = self._design_toolpath_model(doc, review["entity_ids"], spec, setup, "trace",
                                                         source_kind=toolpath_model.OFFLINE_RECIPE_SOURCE)
        self._write_guard(document_id, expected_revision)
        context = {"draft_hash": draft_hash, "recipe_hash": recipe_hash, "machine_parameters": review["machine_parameters"]}
        bound_hash = cam.canonical_digest(context | {"s14_model_hash": report["model_hash"]})
        return operation, report | context | {
            "scope": "offline_engraving_recipe_toolpath", "model_hash": bound_hash,
            "s14_model_hash": report["model_hash"], "machine_ready": False,
        }

    def inspect_engraving_region_recipe(self, assignments: list[dict], draft_hash: str, pocket_id: str,
                                        island_ids: list[str], region_hash: str, recipe: dict,
                                        document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        report, _, _ = engraving_recipe.review_region(doc, assignments, draft_hash, pocket_id, island_ids,
                                                       region_hash, recipe)
        self._write_guard(document_id, expected_revision)
        return report

    def preview_engraving_region_toolpath(self, assignments: list[dict], draft_hash: str, pocket_id: str,
                                          island_ids: list[str], region_hash: str, recipe: dict, recipe_hash: str,
                                          document_id: str, expected_revision: int, *,
                                          offset=0, limit=50, model_hash: str | None = None) -> dict:
        self._write_guard(document_id, expected_revision)
        self._guard_design_toolpath_page(offset, limit, model_hash)
        operation, report = self._engraving_region_toolpath_snapshot(
            assignments, draft_hash, pocket_id, island_ids, region_hash, recipe, recipe_hash,
            document_id, expected_revision, _single_pass_multispan=True,
        )
        return self._page_design_toolpath(operation, report, offset, limit, model_hash)

    def _engraving_region_toolpath_snapshot(self, assignments, draft_hash, pocket_id, island_ids, region_hash,
                                            recipe, recipe_hash, document_id, expected_revision, *,
                                            _single_pass_multispan=False):
        """The legacy shared model; only the public single-pass caller may try the wider proof."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        review, spec, setup = engraving_recipe.review_region(doc, assignments, draft_hash, pocket_id, island_ids,
                                                             region_hash, recipe)
        if type(recipe_hash) is not str or recipe_hash != review["recipe_hash"]:
            raise WorkbenchError("STALE_ENGRAVING_RECIPE", "当前区域配方已改变，请重新核对全部字段。")
        if review["missing_fields"]:
            raise WorkbenchError("ENGRAVING_RECIPE_INCOMPLETE", "几何试算必需字段尚缺：" + "、".join(review["missing_fields"]))
        mode = spec["mode"]
        parameters = cam.parameters(spec, allow_offline_recipe=mode in cam.OFFLINE_ISLAND_RECIPE_MODES)
        try:
            declared = machining_setup.normalize(setup, parameters, allow_offline_trial=True)
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_MACHINING_SETUP", str(error)) from error
        if not parameters["depth_mm"] < declared["stock"]["thickness_mm"]:
            raise WorkbenchError("INVALID_CONTOUR_DEPTH", "清料试算深度须小于声明的毛坯厚度，不允许切穿。")
        ids = review["entity_ids"]
        entities = self._cam_entities(doc, ids)
        machining_setup.check_geometry(declared, entities)
        multispan = None
        if mode == pocket_convex_island.MODE:
            preview = cam.preview_convex_linear_island_recipe(entities, parameters)
        elif mode == pocket_l_island.MODE:
            preview = cam.preview_orthogonal_l_island_recipe(entities, parameters)
        elif mode == pocket_u_island.MODE:
            preview = cam.preview_orthogonal_u_island_recipe(entities, parameters)
        elif mode in (pocket_l_perimeter.MODE, pocket_l_perimeter.PAIR_MODE):
            preview = cam.preview_orthogonal_l_perimeter_recipe(entities, parameters)
        elif mode == pocket_mixed_islands.MODE:
            preview = cam.preview_mixed_linear_islands_recipe(entities, parameters)
        elif mode in pocket_rectangular_island.OFFLINE_MODES:
            preview = cam.preview_rectangular_island_recipe(entities, parameters)
        else:
            try:
                preview = cam.preview(entities, parameters)
            except pocket_slanted.MultipleSlantedScanBands:
                if not (_single_pass_multispan and mode == pocket_slanted_islands.MODE and len(island_ids) == 1):
                    raise
                if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
                    raise WorkbenchError("STALE_DOCUMENT", "多区间试算前原圆岛或凹外环已变化。")
                preview, multispan = pocket_multispan.preview_polyline_circle(entities, parameters)
        binding = {}
        if multispan is not None:
            witness = cam.canonical_digest({"region_hash": region_hash, "recipe_hash": recipe_hash,
                                            "source_ids": ids, **multispan})
            multispan |= {"scan_witness_hash": witness}
            binding = {"binding": {"scope": pocket_multispan.RIM_CIRCLE_SCOPE, "scan_witness_hash": witness}}
        operation, report = self._package_design_toolpath(doc, ids, entities, parameters, declared, "clear_reviewed_region",
                                                          toolpath_model.OFFLINE_RECIPE_SOURCE, preview, **binding)
        if multispan is not None:
            pocket_multispan.verify_polyline_circle_packaged(operation, multispan, entities, parameters)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "区域试算期间图纸已变化，不返回任何刀路。")
        context = {"draft_hash": draft_hash, "region_hash": region_hash, "recipe_hash": recipe_hash,
                   "machine_parameters": review["machine_parameters"]}
        bound_hash = cam.canonical_digest(context | {"s14_model_hash": report["model_hash"]})
        limits = multispan if multispan is not None else {}
        if mode == pocket_convex_island.MODE:
            limits = {"coverage_verified": False, "residual_material_possible": True,
                      "keepout_buffer": "convex_polygon_minkowski_square"}
        elif mode == pocket_l_island.MODE:
            limits = {"coverage_verified": False, "residual_material_possible": True,
                      "keepout_buffer": pocket_l_island.BUFFER, "concavity_scan_verified": True}
        elif mode == pocket_u_island.MODE:
            limits = {"coverage_verified": False, "residual_material_possible": True,
                      "keepout_buffer": pocket_u_island.BUFFER, "channel_scan_verified": True}
        elif mode == pocket_l_perimeter.MODE:
            limits = {"coverage_verified": False, "residual_material_possible": True,
                      "keepout_buffer": pocket_l_perimeter.BUFFER, "both_outer_arms_scanned": True}
        elif mode == pocket_l_perimeter.PAIR_MODE:
            limits = {"coverage_verified": False, "residual_material_possible": True,
                      "keepout_buffer": pocket_l_perimeter.PAIR_BUFFER, "both_outer_arms_scanned": True,
                      "two_sided_island_scan_verified_ids": list(island_ids)}
        elif mode == pocket_mixed_islands.MODE:
            limits = {"coverage_verified": False, "residual_material_possible": True,
                      "keepout_buffer": pocket_mixed_islands.BUFFER,
                      **{key: preview[key] for key in ("concavity_scan_verified", "rectangular_island_id",
                                                      "orthogonal_l_island_id", "two_sided_island_scan_verified_ids")}}
        return operation, report | context | limits | {
            "scope": "offline_engraving_region_toolpath", "model_hash": bound_hash,
            "s14_model_hash": report["model_hash"], "verification": preview["verification"],
            "pocket_id": pocket_id, "island_ids": list(island_ids), "machine_ready": False,
        }

    def inspect_engraving_region_preview_points(
        self, assignments: list[dict], draft_hash: str, pocket_id: str, island_ids: list[str],
        region_hash: str, recipe: dict, recipe_hash: str, model_hash: str, points_work_xy_mm: list[list[float]],
        document_id: str, expected_revision: int,
    ) -> dict:
        """Nominal S22 probes for one particular eligible current S18 preview, without saving it."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_design_toolpath_page(0, 1, model_hash)
        if model_hash is None:
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前该单道区域刀路预览的模型摘要。")
        mode = recipe.get("mode") if type(recipe) is dict else None
        l_perimeter = mode in (pocket_l_perimeter.MODE, pocket_l_perimeter.PAIR_MODE)
        l_dual = mode == pocket_l_perimeter.PAIR_MODE
        if not l_perimeter and mode != pocket_rectangular_island.PAIR_MODE:
            raise WorkbenchError("UNSUPPORTED_PLANAR_PROBE_RECIPE", "样点复核仅支持原矩形外框双岛或正交 L 外框一至两个矩形岛。")
        if type(island_ids) is not list or len(island_ids) != (1 if mode == pocket_l_perimeter.MODE else 2):
            requirement = ("L 外框样点须明确提供原单个矩形岛 ID。" if mode == pocket_l_perimeter.MODE
                           else "样点复核须明确提供原有序的两个矩形岛 ID。")
            raise WorkbenchError("INVALID_ARGUMENT", requirement)
        if l_perimeter:
            engraving_region._object_ids(pocket_id, island_ids)
        points = planar_playback.probe_coordinates(points_work_xy_mm)
        operation, report = self._engraving_region_toolpath_snapshot(
            assignments, draft_hash, pocket_id, island_ids, region_hash, recipe, recipe_hash, document_id, expected_revision,
        )
        if model_hash != report["model_hash"]:
            raise WorkbenchError("PREVIEW_MISMATCH", "原工件坐标、配方或预览已变化，请先读取当前刀路摘要。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "样点复核期间图纸已变化，不返回任何帧。")
        evidence = {}
        if l_perimeter:
            expected = {"document_id": document_id, "revision": expected_revision, "draft_hash": draft_hash,
                        "region_hash": region_hash, "recipe_hash": recipe_hash, "pocket_id": pocket_id,
                        "island_ids": island_ids, "scope": "offline_engraving_region_toolpath"}
            self._require_l_perimeter_probe_source(mode, expected, operation, report)
            evidence = {"both_outer_arms_scanned": report["both_outer_arms_scanned"],
                        "residual_material_possible": report["residual_material_possible"]}
        if l_dual:
            evidence["two_sided_island_scan_verified_ids"] = list(island_ids)
            self._require_l_dual_probe_setup(recipe, operation, report, "样点")
        stock = report["stock"]
        source = planar_playback.Source(document_id, expected_revision, model_hash, operation,
                                        stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                        report["parameters"]["safety_z_mm"])
        frames = planar_playback.probe_recipe(source, points)
        if l_dual:
            # Let S22 locate a malformed late action before checking the exact
            # frozen bytes, but never return any frames of an inconsistent model.
            self._require_region_probe_digest(operation, report, model_hash, draft_hash, region_hash, recipe_hash, "样点")
        result = {
            "scope": "offline_engraving_region_point_probe", "schema_version": 1, "units": "mm",
            "document_id": document_id, "revision": expected_revision, "operation_id": operation.operation_id,
            "draft_hash": draft_hash, "region_hash": region_hash, "recipe_hash": recipe_hash,
            "source_model_hash": model_hash, "source": report["source"], "verification": report["verification"],
            "pocket_id": pocket_id, "island_ids": list(island_ids), "stock": source.stock(),
            "tool": report["tool"], "frame": report["frame"],
            "safety_z_mm": source.safety_z_mm, "point_count": len(points),
            "model": "conservative_nominal_flat_end_point_samples", "coverage_verified": False,
            "physical_verified": False, "machine_ready": False,
            **evidence, **frames,
        }
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "样点复核期间图纸已变化，不返回任何帧。")
        return result | {"probe_hash": cam.canonical_digest(result)}

    def _guard_dual_l_region_cells(self, pocket_id, island_ids, recipe, model_hash, label):
        self._guard_design_toolpath_page(0, 1, model_hash)
        if model_hash is None:
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前该单道区域刀路预览的模型摘要。")
        if type(recipe) is not dict or recipe.get("mode") != pocket_l_perimeter.PAIR_MODE:
            raise WorkbenchError("UNSUPPORTED_PLANAR_PROBE_RECIPE", f"{label}复核暂只支持正交 L 外框与双矩形岛的单道预览。")
        if type(island_ids) is not list or len(island_ids) != 2:
            raise WorkbenchError("INVALID_ARGUMENT", f"{label}复核须明确提供原有序的两个矩形岛 ID。")
        engraving_region._object_ids(pocket_id, island_ids)

    def _dual_l_region_cell_source(self, assignments, draft_hash, pocket_id, island_ids, region_hash, recipe,
                                   recipe_hash, model_hash, document_id, expected_revision, label):
        operation, report = self._engraving_region_toolpath_snapshot(
            assignments, draft_hash, pocket_id, island_ids, region_hash, recipe, recipe_hash, document_id, expected_revision,
        )
        if model_hash != report["model_hash"]:
            raise WorkbenchError("PREVIEW_MISMATCH", "原工件坐标、配方或预览已变化，请先读取当前刀路摘要。")
        expected = {"document_id": document_id, "revision": expected_revision, "draft_hash": draft_hash,
                    "region_hash": region_hash, "recipe_hash": recipe_hash, "pocket_id": pocket_id,
                    "island_ids": island_ids, "scope": "offline_engraving_region_toolpath"}
        self._require_l_perimeter_probe_source(pocket_l_perimeter.PAIR_MODE, expected, operation, report, label=label)
        self._require_l_dual_probe_setup(recipe, operation, report, label)
        stock = report["stock"]
        source = planar_playback.Source(document_id, expected_revision, model_hash, operation,
                                        stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                        report["parameters"]["safety_z_mm"])
        return source, report

    @staticmethod
    def _dual_l_region_cell_identity(source, report):
        return {
            "schema_version": 1, "units": "mm", "document_id": source.document_id, "revision": source.revision,
            "operation_id": source.operation_id, "draft_hash": report["draft_hash"], "region_hash": report["region_hash"],
            "recipe_hash": report["recipe_hash"], "source_model_hash": source.model_hash,
            "s14_model_hash": report["s14_model_hash"], "source": report["source"], "verification": report["verification"],
            "pocket_id": report["pocket_id"], "island_ids": list(report["island_ids"]), "both_outer_arms_scanned": True,
            "two_sided_island_scan_verified_ids": list(report["two_sided_island_scan_verified_ids"]),
            "stock": source.stock(), "tool": report["tool"], "frame": report["frame"], "safety_z_mm": source.safety_z_mm,
            "coverage_verified": False, "physical_verified": False, "machine_ready": False,
            "residual_material_possible": True,
        }

    def inspect_engraving_region_preview_cells(
        self, assignments: list[dict], draft_hash: str, pocket_id: str, island_ids: list[str],
        region_hash: str, recipe: dict, recipe_hash: str, model_hash: str, cells_work_xy_mm: list[list[float]],
        document_id: str, expected_revision: int,
    ) -> dict:
        """Certify only whole cells contained by one cut footprint of the current S18 preview."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_dual_l_region_cells(pocket_id, island_ids, recipe, model_hash, "整格")
        cells = planar_playback.probe_cells(cells_work_xy_mm)
        source, report = self._dual_l_region_cell_source(assignments, draft_hash, pocket_id, island_ids, region_hash, recipe,
                                                          recipe_hash, model_hash, document_id, expected_revision, "整格")
        evidence = planar_playback.probe_recipe_cells(source, cells)
        self._require_region_probe_digest(source.operation, report, model_hash, draft_hash, region_hash, recipe_hash, "整格")
        result = self._dual_l_region_cell_identity(source, report) | {
            "scope": "offline_engraving_region_cell_probe", "model": "single_cut_closed_flat_end_capsule", **evidence,
        }
        digest = cam.canonical_digest(result)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "整格复核期间图纸已变化，不返回任何结果。")
        return result | {"cell_probe_hash": digest}

    def inspect_engraving_region_preview_cell_union(
        self, assignments: list[dict], draft_hash: str, pocket_id: str, island_ids: list[str],
        region_hash: str, recipe: dict, recipe_hash: str, model_hash: str, target_z_mm: float,
        cells_work_xy_mm: list[list[float]], document_id: str, expected_revision: int,
    ) -> dict:
        """Certify exact leaf partitions only from one currently verified dual-island trial path."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        label = "联合整格"
        self._guard_dual_l_region_cells(pocket_id, island_ids, recipe, model_hash, label)
        cells = planar_cell_union.request_cells(cells_work_xy_mm)
        target = planar_cell_union.request_depth(target_z_mm)
        source, report = self._dual_l_region_cell_source(assignments, draft_hash, pocket_id, island_ids, region_hash, recipe,
                                                          recipe_hash, model_hash, document_id, expected_revision, label)
        partition = planar_cell_union.prepare(source, cells, target, saved=False)
        self._require_region_probe_digest(source.operation, report, model_hash, draft_hash, region_hash, recipe_hash, label)
        evidence = planar_cell_union.certify(partition)
        result = self._dual_l_region_cell_identity(source, report) | {
            "scope": planar_cell_union.REGION_SCOPE, "model": "exact_dyadic_partition_of_closed_flat_end_capsules", **evidence,
        }
        response = planar_cell_union.bind_report(result)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "联合整格复核期间图纸已变化，不返回任何结果。")
        return response

    @staticmethod
    def _require_l_dual_probe_setup(recipe, operation, report, label):
        declared_frame, declared_stock = recipe["frame"], recipe["stock"]
        normalized_stock = declared_stock | {"bounds_work_mm": list(declared_stock["bounds_work_mm"])}
        if (operation.frame.origin != tuple(declared_frame["origin_drawing_xy_mm"])
                or operation.frame.frame_id != declared_frame["frame_id"]
                or operation.tool.as_dict() != recipe["tool"] or report.get("stock") != normalized_stock
                or report["parameters"].get("safety_z_mm") != recipe["safety_z_mm"]):
            raise WorkbenchError("PREVIEW_MISMATCH", f"L 外框双岛{label}的工件坐标、平底刀、毛坯或安全平面不符。")

    @staticmethod
    def _require_region_probe_digest(operation, report, model_hash, draft_hash, region_hash, recipe_hash, label):
        s14_hash = sha256(toolpath_model.Toolpath((operation,)).to_json().encode("utf-8")).hexdigest()
        wrapped_hash = cam.canonical_digest({
            "s14_model_hash": s14_hash, "draft_hash": draft_hash, "region_hash": region_hash,
            "recipe_hash": recipe_hash, "machine_parameters": report.get("machine_parameters"),
        })
        if s14_hash != report.get("s14_model_hash") or wrapped_hash != model_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", f"L 外框双岛{label}的实际 S14 动作与当前冻结模型摘要不符。")

    @staticmethod
    def _require_l_perimeter_probe_source(mode, expected, operation, report, *, label="样点"):
        """Keep this sampler on the verified, flat-end single-region preview."""
        ids = (expected["pocket_id"], *expected["island_ids"])
        dual = mode == pocket_l_perimeter.PAIR_MODE
        verification = pocket_l_perimeter.PAIR_VERIFICATION if dual else pocket_l_perimeter.VERIFICATION
        parameters = report.get("parameters")
        if (any(report.get(key) != value for key, value in expected.items())
                or not isinstance(operation, toolpath_model.PathOperation)
                or type(parameters) is not dict or parameters.get("mode") != mode
                or operation.operation_id != report.get("operation_id")
                or operation.source.entity_ids != ids or report.get("entity_ids") != list(ids)
                or operation.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE
                or operation.source.as_dict() != report.get("source")
                or operation.frame.as_dict() != report.get("frame") or operation.tool.as_dict() != report.get("tool")
                or len(operation.steps) != report.get("step_count")):
            raise WorkbenchError("PREVIEW_MISMATCH", f"正交 L 外框{label}须对应本次单道已核对的原对象、配方和工件坐标。")
        if (report.get("verification") != verification or report.get("both_outer_arms_scanned") is not True
                or report.get("coverage_verified") is not False or report.get("residual_material_possible") is not True
                or report.get("machine_ready") is not False):
            raise WorkbenchError("INVALID_PLANAR_PLAYBACK_PATH", "没有本次正交 L 外框两条原臂的有效离线切线证据。")
        if dual and report.get("two_sided_island_scan_verified_ids") != list(ids[1:]):
            raise WorkbenchError("INVALID_PLANAR_PLAYBACK_PATH", "没有与原双矩形岛 ID 顺序一致的逐岛两侧切线证据。")
        if any(not isinstance(step, toolpath_model.Motion) or step.arc is not None or step.entity_id != ids[0]
               for step in operation.steps):
            raise WorkbenchError("INVALID_PLANAR_PLAYBACK_PATH", f"正交 L 外框{label}仅核对该原外框对应的单道直线动作。")

    @staticmethod
    def _engraving_recipe_pair_handoff_json(value):
        try:
            result = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            length = len(result.encode("utf-8"))
        except (TypeError, ValueError, RecursionError, UnicodeError):
            raise WorkbenchError("INVALID_ARGUMENT", "两道交接只接受有效 UTF-8 JSON 和有限数值。") from None
        if length > engraving_recipe.MAX_PAIR_HANDOFF_BYTES:
            raise WorkbenchError("ENGRAVING_PAIR_HANDOFF_LIMIT", "两道交接不得超过 256 KiB，不能交给现有复核窗口。")
        return result

    def prepare_engraving_recipe_pair(self, assignments: list[dict], operations: list[dict],
                                      document_id: str, expected_revision: int) -> dict:
        """Compile the existing handoff fields, not a toolpath or a permission."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(assignments) is not list:
            raise WorkbenchError("INVALID_ARGUMENT", "两道配方须明确给出当前图纸的角色列表。")
        self._check_engraving_recipe_pair_requests(operations, prepare=True, allow_mixed=True,
                                                     allow_split_convex=True, allow_round_island=True)
        # Retain one detached JSON copy through both existing read-only reviews.
        declaration = json.loads(self._engraving_recipe_pair_handoff_json(
            {"assignments": assignments, "operations": operations},
        ))
        assignments, operations = declaration["assignments"], declaration["operations"]

        def current():
            if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
                raise WorkbenchError("STALE_DOCUMENT", "准备两道配方期间图纸已变化，不返回交接。")

        guard = {"document_id": document_id, "expected_revision": expected_revision}
        intent = self.preview_engraving_intent(assignments, **guard, limit=1)
        current()
        context = dict(assignments=assignments, draft_hash=intent["draft_hash"], **guard)
        rows, prepared = [], []
        for index, request in enumerate(operations):
            kind, recipe = request["kind"], request["recipe"]
            row = {"operation_index": index, "kind": kind, "status": "blocked",
                   "missing_fields": [], "issues": []}
            updated = dict(request)
            mixed_source = None
            try:
                if kind == "on_line":
                    review = self.inspect_engraving_recipe(**context, recipe=recipe)
                elif kind in (engraving_recipe.SPLIT_CONVEX_PAIR_KIND, pocket_split_convex_round_island.MODE):
                    review, _, _ = engraving_recipe.review_split_convex_region(
                        doc, assignments, intent["draft_hash"], request["edges"], recipe, island_id=request.get("island_id"),
                    )
                    updated["region_hash"] = review["region_hash"]
                    if kind == pocket_split_convex_round_island.MODE:
                        row["island_id"] = review["island_id"]
                else:
                    pocket_id, island_ids = self._engraving_recipe_pair_region_ids(request)
                    region = self.inspect_engraving_region(
                        **context, pocket_id=pocket_id, island_ids=island_ids,
                    )
                    current()
                    candidate = region["s18_candidate_mode"]
                    if region["topology_valid"] is True and candidate is not None and candidate != kind:
                        raise WorkbenchError("ENGRAVING_REGION_MODE_MISMATCH", "区域核对得到另一种形状；不更换所声明的模式。")
                    region_hash = region["region_hash"]
                    updated["region_hash"] = region_hash
                    review = self.inspect_engraving_region_recipe(
                        **context, pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash, recipe=recipe,
                    )
                    if kind == pocket_mixed_islands.MODE and not review["missing_fields"]:
                        # Use the same native geometry proof, never the chooser order,
                        # layer name, or vertex count alone to label either original.
                        shape = pocket_mixed_islands.identify(self._cam_entities(doc, [pocket_id, *island_ids]))
                        mixed_source = {
                            "region_hash": region_hash,
                            "islands": [{"entity_id": key, "shape": "rectangle" if i == shape.rectangle_index else "orthogonal_l"}
                                        for i, key in enumerate(island_ids)],
                        }
            except WorkbenchError as error:
                if error.code in {"STALE_ENGRAVING_INTENT", "STALE_ENGRAVING_REGION", "STALE_ENGRAVING_RECIPE"}:
                    raise
                row["issues"].append({"code": error.code, "message": str(error)})
            else:
                row["missing_fields"] = review["missing_fields"]
                row["entity_ids"] = review["entity_ids"]
                row["status"] = "incomplete" if row["missing_fields"] else "ready_for_preview"
                if row["status"] == "ready_for_preview":
                    if mixed_source is not None:
                        row["mixed_island_source"] = mixed_source
                    prepared.append(updated | {"recipe_hash": review["recipe_hash"]})
            current()
            rows.append(row)

        handoff = handoff_json = None
        if len(prepared) == 2:
            if set(rows[0]["entity_ids"]).intersection(rows[1]["entity_ids"]):
                raise WorkbenchError("INVALID_ENGRAVING_RECIPE", "两道工序不能共用源对象，不返回交接。")
            status = "ready_for_preview"
            handoff = context | {"operations": prepared}
            self._check_engraving_recipe_pair_requests(prepared, allow_mixed=True, allow_split_convex=True,
                                                       allow_round_island=True)
            handoff_json = self._engraving_recipe_pair_handoff_json(handoff)
        else:
            status = "blocked" if any(row["status"] == "blocked" for row in rows) else "incomplete"
        current()
        return {"scope": "offline_engraving_recipe_pair_handoff", "schema_version": 1,
                "document_id": document_id, "revision": expected_revision, "status": status,
                "operations": rows, "handoff": handoff, "handoff_json": handoff_json,
                "toolpath_generated": False, "machine_ready": False, "writes_files": False,
                "supports_save": False, "supports_export": False}

    def capture_engraving_recipe_pair_preset(self, handoff: dict, document_id: str, expected_revision: int) -> dict:
        """Keep reviewed input declarations and original geometry identity, never a plan."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if type(handoff) is not dict or handoff.keys() != {"assignments", "operations", "draft_hash",
                                                           "document_id", "expected_revision"}:
            raise WorkbenchError("INVALID_ARGUMENT", "须提供核对完成的两道五字段交接。")
        if (handoff["document_id"] != document_id or type(handoff["expected_revision"]) is not int
                or handoff["expected_revision"] != expected_revision):
            raise WorkbenchError("STALE_DOCUMENT", "只可从当前工程和修订的两道交接提取预设。")
        frozen = json.loads(self._engraving_recipe_pair_handoff_json(handoff))
        self._check_engraving_recipe_pair_requests(frozen["operations"])
        assignments = frozen["assignments"]
        operations = [{key: value for key, value in row.items() if key not in {"recipe_hash", "region_hash"}}
                      for row in frozen["operations"]]
        current = self.prepare_engraving_recipe_pair(assignments, operations, document_id, expected_revision)
        if (current["handoff"] is None or
                cam.canonical_digest(frozen) != cam.canonical_digest(current["handoff"])):
            raise WorkbenchError("STALE_ENGRAVING_PAIR_PRESET", "原两道交接不完整或已变化，请先重新核对交接。")
        sources = engraving_recipe_pair_preset.source_geometry(doc, assignments, frozen["draft_hash"])
        preset = engraving_recipe_pair_preset.build(assignments, operations, sources)
        preset_json = self._engraving_recipe_pair_handoff_json(preset)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "提取配方预设期间图纸已变化，不返回旧预设。")
        return {"scope": "offline_engraving_recipe_pair_preset", "preset": preset, "preset_json": preset_json,
                "toolpath_generated": False, "machine_ready": False, "writes_files": False,
                "supports_save": False, "supports_export": False}

    def rebind_engraving_recipe_pair_preset(self, preset_json: str, document_id: str, expected_revision: int) -> dict:
        """Explicitly match all original stable IDs and geometry, then review the declarations anew."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        preset = engraving_recipe_pair_preset.read(preset_json)
        assignments, operations = preset["assignments"], preset["operations"]
        self._check_engraving_recipe_pair_requests(operations, prepare=True)
        engraving_recipe_pair_preset.require_no_observations(operations)
        sources = engraving_recipe_pair_preset.source_geometry(doc, assignments)
        if sources != preset["source_geometry"]:
            differ = next((key for key in sources if sources[key] != preset["source_geometry"].get(key)), None)
            suffix = "" if differ is None else f"（原对象 {differ!r}）"
            raise WorkbenchError("ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH",
                                 f"当前原对象范围或几何与预设不符{suffix}，不替换对象或返回部分交接。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "匹配配方预设期间图纸已变化，不返回旧交接。")
        result = self.prepare_engraving_recipe_pair(assignments, operations, document_id, expected_revision)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "复核配方预设期间图纸已变化，不返回旧交接。")
        return result | {"scope": "offline_engraving_recipe_pair_preset_rebind", "preset_hash": preset["preset_hash"]}

    @staticmethod
    def _project_recipe_pair_report(doc):
        draft = doc.drawing.recipe_pair_draft
        row, issues, count = None, [], 0
        if draft is not None:
            row = engraving_recipe_pair_preset.project_draft_row(draft)
            issues, count = engraving_recipe_pair_preset.project_source_issues(doc, row["preset"])
        return {
            "scope": "offline_project_recipe_pair_draft", "schema_version": 1, "document_id": doc.id,
            "revision": doc.revision, "draft": row,
            "status": "empty" if row is None else "stale" if count else "ready_to_rebind",
            "source_issues": issues, "source_issue_count": count, "requires_manual_review": True,
            "toolpath_generated": False, "machine_ready": False, "writes_files": False,
            "active_cam_operation": False, "supports_export": False,
        }

    def inspect_project_recipe_pair_draft(self, document_id: str, expected_revision: int) -> dict:
        """Read the project slot and current source status, never prepare or calculate."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        result = self._project_recipe_pair_report(doc)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "核对离线草稿期间图纸已变化。")
        return result

    @staticmethod
    def _require_project_recipe_pair_draft(drawing, draft_id, record_hash):
        if (not engraving_recipe_pair_preset.valid_draft_id(draft_id)
                or not engraving_recipe_pair_preset.valid_record_hash(record_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供原离线草稿 ID 和记录摘要。")
        draft = drawing.recipe_pair_draft
        if draft is None or draft.id != draft_id or draft.record_hash != record_hash:
            raise WorkbenchError("STALE_PROJECT_RECIPE_DRAFT", "当前草稿不是已核对的那一份，请先重新读取。")
        return draft

    def store_project_recipe_pair_draft(
        self, name: str, handoff: dict, preset_hash: str, document_id: str, expected_revision: int,
        *, expected_draft_id: str | None = None, expected_record_hash: str | None = None,
    ) -> dict:
        """Explicitly place a captured preset in memory, with compare-and-replace only."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_draft_name(name)
        if not engraving_recipe_pair_preset.valid_record_hash(preset_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前明确提取的当前预设摘要。")
        if expected_draft_id is None and expected_record_hash is None:
            if drawing.recipe_pair_draft is not None:
                raise WorkbenchError("PROJECT_RECIPE_DRAFT_EXISTS", "当前已有一份草稿；替换须明确提供原草稿 ID 和摘要。")
            old = None
        else:
            old = self._require_project_recipe_pair_draft(drawing, expected_draft_id, expected_record_hash)
        captured = self.capture_engraving_recipe_pair_preset(handoff, document_id, expected_revision)["preset"]
        if captured["preset_hash"] != preset_hash:
            raise WorkbenchError("STALE_ENGRAVING_PAIR_PRESET", "交接与此前提取的预设摘要不符，未更改草稿。")
        draft = engraving_recipe_pair_preset.new_project_draft(uuid4().hex if old is None else old.id, name, captured)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "准备存入离线草稿期间图纸已变化。")
        changed = draft != old
        if changed:
            doc.edit(replace(drawing, recipe_pair_draft=draft))
        result = self._project_recipe_pair_report(doc) | {"changed": changed}
        if changed:
            self._changed()
        return result

    def remove_project_recipe_pair_draft(self, draft_id: str, record_hash: str,
                                        document_id: str, expected_revision: int) -> dict:
        """Remove only the explicitly identified current inactive draft, in memory."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._require_project_recipe_pair_draft(drawing, draft_id, record_hash)
        doc.edit(replace(drawing, recipe_pair_draft=None))
        result = self._project_recipe_pair_report(doc) | {"changed": True}
        self._changed()
        return result

    def rebind_project_recipe_pair_draft(self, draft_id: str, record_hash: str,
                                        document_id: str, expected_revision: int) -> dict:
        """Rebuild a fresh handoff for separate review and preview, not a saved operation."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        draft = self._require_project_recipe_pair_draft(drawing, draft_id, record_hash)
        row = engraving_recipe_pair_preset.project_draft_row(draft)
        issues, count = engraving_recipe_pair_preset.project_source_issues(doc, row["preset"])
        if count:
            reason = issues[0]
            target = "" if reason["entity_id"] is None else f" 原对象 {reason['entity_id']!r}"
            raise WorkbenchError("STALE_PROJECT_RECIPE_DRAFT_SOURCE", f"草稿来源不可重绑：{reason['code']}。{target}")
        rebound = self.rebind_engraving_recipe_pair_preset(draft.preset_json, document_id, expected_revision)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "重新绑定离线草稿期间图纸已变化。")
        return rebound | {"scope": "offline_project_recipe_pair_draft_rebind", "draft_id": draft.id,
                          "record_hash": draft.record_hash, "requires_manual_review": True,
                          "active_cam_operation": False}

    @staticmethod
    def _project_recipe_pair_plan_metadata(doc, row=None, *, issues=(), count=0):
        return {
            "scope": engraving_recipe_pair_preset.PROJECT_PLAN_SCOPE, "schema_version": 1,
            "document_id": doc.id, "revision": doc.revision, "plan": row,
            "status": "empty" if row is None else "stale" if count else "ready_to_recalculate",
            "source_issues": list(issues), "source_issue_count": count, "toolpath_generated": False,
            "machine_ready": False, "writes_files": False, "active_cam_operation": False,
            "supports_export": False,
        }

    def inspect_project_recipe_pair_plan(self, document_id: str, expected_revision: int) -> dict:
        """Inspect the separately named, verified offline plan and source status without calculating."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        row, issues, count = None, [], 0
        if type(drawing.recipe_pair_plan) is SavedMixedRecipePairPlan:
            # Legacy review and ordered comparisons must not see this as an eligible source.
            return self._project_recipe_pair_plan_metadata(doc) | {"status": "different_variant"}
        if drawing.recipe_pair_plan is not None:
            row = engraving_recipe_pair_preset.project_plan_row(drawing.recipe_pair_plan)
            issues, count = engraving_recipe_pair_preset.project_plan_source_issues(doc, row)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "核对已存离线方案期间图纸已变化。")
        return self._project_recipe_pair_plan_metadata(doc, row, issues=issues, count=count)

    @staticmethod
    def _require_project_recipe_pair_plan(drawing, plan_id, record_hash, *, name=None):
        if (not engraving_recipe_pair_preset.valid_draft_id(plan_id)
                or not engraving_recipe_pair_preset.valid_record_hash(record_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供原离线方案 ID 和记录摘要。")
        plan = drawing.recipe_pair_plan
        if plan is None or plan.id != plan_id or plan.record_hash != record_hash or (name is not None and plan.name != name):
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN", "当前方案与已核对的身份、名称或记录摘要不符。")
        if type(plan) is SavedMixedRecipePairPlan:
            raise WorkbenchError("UNSUPPORTED_PROJECT_RECIPE_PLAN", "混合已核方案不属于原单矩形岛复核或有序对照范围。")
        return plan

    @staticmethod
    def _require_project_pair_paths(snapshot, handoff):
        """Bind both real S14 models to their exact ordered current handoff, before any page."""
        paths, report = snapshot
        requests = handoff["operations"]
        summaries = report["operations"]
        if (len(paths) != len(summaries) or len(paths) != len(requests)
                or report["draft_hash"] != handoff["draft_hash"]
                or report["document_id"] != handoff["document_id"]
                or report["revision"] != handoff["expected_revision"]):
            raise WorkbenchError("PREVIEW_MISMATCH", "并列预览的两道来源不对应当前整组交接。")
        total_bytes = 0
        for index, (request, path, row) in enumerate(zip(requests, paths, summaries)):
            kind = request["kind"]
            ids = (request["recipe"]["entity_ids"] if kind == "on_line"
                   else [request["pocket_id"], request["island_id"]])
            hashes = {"draft_hash": handoff["draft_hash"], "recipe_hash": request["recipe_hash"],
                      "machine_parameters": {"feed_mm_min": None, "spindle_rpm": None}}
            if kind != "on_line":
                hashes["region_hash"] = request["region_hash"]
            recipe = request["recipe"]
            try:
                wire = toolpath_model.Toolpath((path,)).as_dict()
                toolpath_model.parse_toolpath(wire)
                payload = json.dumps(wire, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("utf-8")
            except (WorkbenchError, TypeError, ValueError, OverflowError) as error:
                raise WorkbenchError("INVALID_TOOLPATH", f"第 {index+1} 道离线动作无效：{error}") from error
            total_bytes += len(payload)
            if total_bytes > toolpath_model.MAX_JSON_BYTES:
                raise WorkbenchError("TOOLPATH_LIMIT", "已核方案两道动作合计超过 16 MiB。")
            s14_hash = sha256(payload).hexdigest()
            if (not path.steps or path.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE
                    or tuple(ids) != path.source.entity_ids or row["source"] != path.source.as_dict()
                    or row["operation_index"] != index or row["kind"] != kind or row["entity_ids"] != ids
                    or row["operation_id"] != path.operation_id or row["step_count"] != len(path.steps)
                    or row["tool"] != path.tool.as_dict() or row["tool"] != recipe["tool"]
                    or row["frame"] != path.frame.as_dict() or row["frame"] != recipe["frame"]
                    or row["stock"] != recipe["stock"]
                    or any(row.get(key) != value for key, value in hashes.items())
                    or row["s14_model_hash"] != s14_hash
                    or row["model_hash"] != cam.canonical_digest(hashes | {"s14_model_hash": s14_hash})):
                raise WorkbenchError("PREVIEW_MISMATCH", f"第 {index+1} 道离线动作与实际原对象、声明或模型摘要不匹配。")
        identity = {key: report[key] for key in ("scope", "schema_version", "document_id", "revision", "draft_hash")}
        actual = cam.canonical_digest(identity | {
            "models": [{"kind": row["kind"], "model_hash": row["model_hash"]} for row in summaries]})
        if (actual != report["batch_hash"] or report["step_count"] != sum(len(path.steps) for path in paths)
                or report["machine_ready"] is not False or report["inter_operation_motions_generated"] is not False):
            raise WorkbenchError("PREVIEW_MISMATCH", "整组离线预览的有序摘要或动作总数不匹配。")

    def confirm_project_recipe_pair_plan(
        self, name: str, handoff: dict, batch_hash: str, document_id: str, expected_revision: int, *,
        confirmed: bool, expected_plan_id: str | None = None, expected_record_hash: str | None = None,
    ) -> dict:
        """Confirm the actual current two-lane preview into one undoable, non-CAM project slot."""
        return self._confirm_project_recipe_pair_plan(
            name, handoff, batch_hash, document_id, expected_revision, confirmed=confirmed,
            expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash,
        )

    def _confirm_project_recipe_pair_plan(
        self, name, handoff, batch_hash, document_id, expected_revision, *, confirmed,
        expected_plan_id=None, expected_record_hash=None, view_current=None,
    ):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if confirmed is not True:
            raise WorkbenchError("PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED", "保存已核离线方案前须明确确认，不会自行存入。")
        engraving_recipe_pair_preset.project_plan_name(name)
        if not engraving_recipe_pair_preset.valid_record_hash(batch_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前实际两道预览的完整整组摘要。")
        if expected_plan_id is None and expected_record_hash is None:
            if drawing.recipe_pair_plan is not None:
                raise WorkbenchError("PROJECT_RECIPE_PLAN_EXISTS", "已有已核离线方案；替换须明确提供原方案 ID 和摘要。")
            old = None
        else:
            old = self._require_project_recipe_pair_plan(drawing, expected_plan_id, expected_record_hash)
        if type(handoff) is not dict:
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前两道预览的五字段交接。")
        frozen = json.loads(self._engraving_recipe_pair_handoff_json(handoff))
        operations = frozen.get("operations")
        self._check_engraving_recipe_pair_requests(operations)
        engraving_recipe_pair_preset.check_project_plan_trial(operations)
        captured = self.capture_engraving_recipe_pair_preset(frozen, document_id, expected_revision)["preset"]
        candidate = engraving_recipe_pair_preset.new_project_plan(
            uuid4().hex if old is None else old.id, name, captured, dict(drawing.contour_roles),
        )
        row = engraving_recipe_pair_preset.project_plan_row(candidate)
        issues, count = engraving_recipe_pair_preset.project_plan_source_issues(doc, row)
        if count:
            error = issues[0]
            raise WorkbenchError("UNSUPPORTED_PROJECT_RECIPE_PLAN",
                                 f"已核方案不能存入该原对象：{error['code']}，{error['entity_id']!r}。")
        snapshot = self._engraving_recipe_pair_snapshot(
            frozen["assignments"], frozen["draft_hash"], operations, document_id, expected_revision,
        )
        self._require_project_pair_paths(snapshot, frozen)
        if snapshot[1]["batch_hash"] != batch_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "当前两道刀路与明确复核的整组摘要不同，未存入方案。")
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_CONFIRMATION", "原确认窗口已失效，未存入方案。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "存入已核方案期间图纸已变化。")
        changed = candidate != old
        if changed:
            doc.edit(replace(drawing, recipe_pair_plan=candidate))
        result = self._project_recipe_pair_plan_metadata(doc, row) | {"changed": changed}
        if changed:
            self._changed()
        return result

    def read_project_recipe_pair_plan(
        self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
        operation_index=0, offset=0, limit=50, review_hash: str | None = None,
    ) -> dict:
        """Recalculate both original lanes, including after reopen, before returning either page."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_engraving_recipe_pair_page(operation_index, offset, limit, review_hash)
        frozen = self._project_recipe_pair_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        page = self._page_project_recipe_pair_plan(frozen, operation_index, offset, limit, review_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "重算已核方案期间图纸已变化，不返回部分动作。")
        return page

    def _project_recipe_pair_plan_snapshot(self, plan_id, name, record_hash, document_id, expected_revision):
        """Build the actual current whole-pair source once for one read-only desktop view."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_plan_name(name)
        plan = self._require_project_recipe_pair_plan(drawing, plan_id, record_hash, name=name)
        row = engraving_recipe_pair_preset.project_plan_row(plan)
        issues, count = engraving_recipe_pair_preset.project_plan_source_issues(doc, row)
        if count:
            reason = issues[0]
            source = "" if reason["entity_id"] is None else f" 原对象 {reason['entity_id']!r}"
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE", f"已核方案来源已变化：{reason['code']}。{source}")
        rebound = self.rebind_engraving_recipe_pair_preset(plan.preset_json, document_id, expected_revision)
        handoff = rebound["handoff"]
        if handoff is None:
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE", "原两道声明当前无法绑定，不返回任何动作。")
        snapshot = self._engraving_recipe_pair_snapshot(
            handoff["assignments"], handoff["draft_hash"], handoff["operations"], document_id, expected_revision,
        )
        self._require_project_pair_paths(snapshot, handoff)
        identity = {
            "scope": "offline_project_recipe_pair_plan_review", "schema_version": 1,
            "document_id": doc.id, "revision": doc.revision, "plan_id": plan.id, "name": plan.name,
            "record_hash": plan.record_hash, "current_batch_hash": snapshot[1]["batch_hash"],
        }
        result = identity | {
            "review_hash": cam.canonical_digest(identity), "status": "recalculated", "units": "mm",
            "toolpath_generated": True, "operations": snapshot[1]["operations"], "step_count": snapshot[1]["step_count"],
            "same_declared_context": snapshot[1]["same_declared_context"], "inter_operation_motions_generated": False,
            "machine_ready": False, "writes_files": False, "active_cam_operation": False, "supports_export": False,
        }
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "重算已核方案期间图纸已变化，不返回部分动作。")
        return snapshot, result

    @classmethod
    def _page_project_recipe_pair_plan(cls, frozen, operation_index, offset, limit, review_hash):
        cls._guard_engraving_recipe_pair_page(operation_index, offset, limit, review_hash)
        snapshot, result = frozen
        identity = {key: result[key] for key in ("scope", "schema_version", "document_id", "revision",
                                                 "plan_id", "name", "record_hash", "current_batch_hash")}
        if (result["review_hash"] != cam.canonical_digest(identity)
                or result["current_batch_hash"] != snapshot[1]["batch_hash"]
                or result["operations"] != snapshot[1]["operations"]
                or (review_hash is not None and review_hash != result["review_hash"])):
            raise WorkbenchError("PREVIEW_MISMATCH", "旧页的方案、工程修订或两道动作已变化，请重新读首屏。")
        page = cls._page_engraving_recipe_pair(snapshot, operation_index, offset, limit, result["current_batch_hash"])
        return result | {"page": page["page"]}

    def remove_project_recipe_pair_plan(self, plan_id: str, name: str, record_hash: str,
                                        document_id: str, expected_revision: int) -> dict:
        """Remove only the explicitly verified current plan slot, not its sources or draft."""
        return self._remove_project_recipe_pair_plan(plan_id, name, record_hash, document_id, expected_revision)

    def _remove_project_recipe_pair_plan(self, plan_id, name, record_hash, document_id, expected_revision, *,
                                        view_current=None):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_plan_name(name)
        self._require_project_recipe_pair_plan(drawing, plan_id, record_hash, name=name)
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_CONFIRMATION", "原确认窗口已失效，未移除方案。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "移除已核方案期间图纸已变化。")
        doc.edit(replace(drawing, recipe_pair_plan=None))
        result = self._project_recipe_pair_plan_metadata(doc) | {"changed": True}
        self._changed()
        return result

    @staticmethod
    def _project_mixed_pair_metadata(doc, row=None, *, issues=(), count=0, occupied=False):
        return {
            "scope": mixed_recipe_pair_plan.SCOPE, "schema_version": 1,
            "document_id": doc.id, "revision": doc.revision, "plan": row,
            "status": ("different_variant" if occupied else "empty" if row is None
                       else "stale" if count else "ready_to_recalculate"),
            "source_issues": list(issues), "source_issue_count": count, "toolpath_generated": False,
            "machine_ready": False, "writes_files": False, "active_cam_operation": False,
            "supports_export": False,
        }

    def inspect_project_mixed_recipe_pair_plan(self, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        plan = drawing.recipe_pair_plan
        if type(plan) is not SavedMixedRecipePairPlan:
            return self._project_mixed_pair_metadata(doc, occupied=plan is not None)
        row = mixed_recipe_pair_plan.entry(plan)
        issues, count = mixed_recipe_pair_plan.source_issues(doc, row)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "核对混合已核方案期间原图已变化。")
        return self._project_mixed_pair_metadata(doc, row, issues=issues, count=count)

    @staticmethod
    def _require_project_mixed_pair(drawing, plan_id, record_hash, *, name=None):
        archive = engraving_recipe_pair_preset
        if not archive.valid_draft_id(plan_id) or not archive.valid_record_hash(record_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供原混合方案 ID 和原记录摘要。")
        plan = drawing.recipe_pair_plan
        if plan is None or (plan.id, plan.record_hash) != (plan_id, record_hash) or (name is not None and plan.name != name):
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN", "当前混合方案身份、名称或记录摘要不符。")
        if type(plan) is not SavedMixedRecipePairPlan:
            raise WorkbenchError("UNSUPPORTED_PROJECT_RECIPE_PLAN", "此原方案不是矩形／正交 L 混合双岛方案，不能相互替换。")
        return plan

    def _verified_project_mixed_pair(self, doc, handoff, entities, islands):
        """Verify both real source-bound lanes and reproduce the mixed per-layer witnesses."""
        snapshot = self._engraving_recipe_pair_snapshot(**handoff)
        if type(snapshot) is not tuple or len(snapshot) != 2 or type(snapshot[1]) is not dict:
            raise WorkbenchError("INVALID_TOOLPATH", "混合方案须有真实的两道离线模型。")
        paths, summary = snapshot
        summaries = summary.get("operations")
        identity = {"scope": "offline_engraving_recipe_pair", "schema_version": 1, "document_id": doc.id,
                    "revision": doc.revision, "draft_hash": handoff["draft_hash"]}
        if (type(paths) is not tuple or len(paths) != 2 or any(type(path) is not toolpath_model.PathOperation for path in paths)
                or type(summaries) is not list or len(summaries) != 2 or any(type(row) is not dict for row in summaries)
                or any(summary.get(k) != v for k, v in identity.items())
                or summary.get("step_count") != sum(len(p.steps) for p in paths)
                or summary["step_count"] > toolpath_model.MAX_STEPS
                or any(summary.get(key) is not False for key in ("machine_ready", "inter_operation_motions_generated",
                                                               "supports_save", "supports_export"))):
            raise WorkbenchError("PREVIEW_MISMATCH", "混合已核方案须有完整两道原离线模型。")
        total_bytes = 0
        context = {key: handoff[key] for key in ("draft_hash", "document_id", "expected_revision")}
        for index, (op, path, report) in enumerate(zip(handoff["operations"], paths, summaries, strict=True)):
            recipe, recipe_hash, kind = op["recipe"], op["recipe_hash"], op["kind"]
            if (report.get("operation_index"), report.get("kind")) != (index, kind):
                raise WorkbenchError("PREVIEW_MISMATCH", "混合已核方案的实际原工序顺序不符。")
            if kind == "on_line":
                total_bytes += engraving_recipe.require_trial_pair_model(context, recipe, recipe_hash, kind, path, report)
                continue
            mixed_context = context | {key: op[key] for key in ("pocket_id", "island_ids", "region_hash")}
            roles = {item["entity_id"]: item["shape"] for item in islands}
            total_bytes += engraving_recipe.require_mixed_island_snapshot(mixed_context, recipe, recipe_hash, path, report, roles)
            witness = {
                "scope": "offline_mixed_island_pair_cut_witnesses", "schema_version": 1,
                "source_model_hash": report["model_hash"], "island_ids": op["island_ids"],
                "rectangular_island_id": report["rectangular_island_id"], "orthogonal_l_island_id": report["orthogonal_l_island_id"],
                "layers": pocket_mixed_islands.require_pair_cut_witnesses(
                    entities, path, report["stock"], report["parameters"]["safety_z_mm"]),
            }
            if (report.get("mixed_island_pair_witnesses") != witness
                    or report.get("mixed_island_pair_witness_hash") != cam.canonical_digest(witness)):
                raise WorkbenchError("PREVIEW_MISMATCH", "逐层实际切段已无法证明原同排三段和 L 岛凹角。")
        if total_bytes > toolpath_model.MAX_JSON_BYTES:
            raise WorkbenchError("TOOLPATH_LIMIT", "混合已核方案的完整模型超过 16 MiB。")
        if self._engraving_recipe_pair_batch_digest(identity, summary["operations"]) != summary["batch_hash"]:
            raise WorkbenchError("PREVIEW_MISMATCH", "混合已核方案的真实整组模型摘要不符。")
        return snapshot

    def confirm_project_mixed_recipe_pair_plan(
        self, name: str, handoff: dict, batch_hash: str, document_id: str, expected_revision: int, *,
        confirmed: bool, expected_plan_id: str | None = None, expected_record_hash: str | None = None,
    ) -> dict:
        return self._confirm_project_mixed_recipe_pair_plan(
            name, handoff, batch_hash, document_id, expected_revision, confirmed=confirmed,
            expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash,
        )

    def _confirm_project_mixed_recipe_pair_plan(
        self, name, handoff, batch_hash, document_id, expected_revision, *, confirmed,
        expected_plan_id=None, expected_record_hash=None, view_current=None,
    ):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        archive = engraving_recipe_pair_preset
        if confirmed is not True:
            raise WorkbenchError("PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED", "混合已核方案须对当前两道试算另行明确确认。")
        archive.project_plan_name(name)
        if not archive.valid_record_hash(batch_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供当前完整混合两道试算摘要。")
        if expected_plan_id is None and expected_record_hash is None:
            if drawing.recipe_pair_plan is not None:
                raise WorkbenchError("PROJECT_RECIPE_PLAN_EXISTS", "已核方案槽非空，不能自动覆盖或跨种类替换。")
            old = None
        else:
            old = self._require_project_mixed_pair(drawing, expected_plan_id, expected_record_hash)
        if type(handoff) is not dict or handoff.keys() != {"assignments", "draft_hash", "operations",
                                                            "document_id", "expected_revision"}:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供混合方案的完整原五字段交接。")
        frozen = json.loads(self._engraving_recipe_pair_handoff_json(handoff))
        if (frozen["document_id"] != document_id or type(frozen["expected_revision"]) is not int
                or frozen["expected_revision"] != expected_revision):
            raise WorkbenchError("STALE_DOCUMENT", "原混合交接不属于当前工程或修订。")
        mixed_recipe_pair_plan.check_pair(frozen["operations"])
        op = mixed_recipe_pair_plan.mixed_operation(frozen["operations"])
        entities = self._cam_entities(doc, [op["pocket_id"], *op["island_ids"]])
        islands = mixed_recipe_pair_plan.island_sources(entities)
        sources = archive.source_geometry(doc, frozen["assignments"], frozen["draft_hash"])
        plan = mixed_recipe_pair_plan.build(old.id if old else uuid4().hex, name, frozen, sources,
                                            dict(drawing.contour_roles), islands)
        row = mixed_recipe_pair_plan.entry(plan)
        issues, count = mixed_recipe_pair_plan.source_issues(doc, row)
        if count:
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE", f"混合方案原对象不能存入：{issues[0]['code']}。")
        snapshot = self._verified_project_mixed_pair(doc, frozen, entities, islands)
        if batch_hash != snapshot[1]["batch_hash"]:
            raise WorkbenchError("PREVIEW_MISMATCH", "当前真实两道模型或逐层见证不同，未存入混合方案。")
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_CONFIRMATION", "原混合方案确认窗口已失效，未存入方案。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "确认混合已核方案期间原图已变化。")
        changed = plan != old
        if changed:
            doc.edit(replace(drawing, recipe_pair_plan=plan))
        result = self._project_mixed_pair_metadata(doc, row) | {"changed": changed}
        if changed:
            self._changed()
        return result

    def read_project_mixed_recipe_pair_plan(
        self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
        operation_index=0, offset=0, limit=50, review_hash: str | None = None,
    ) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_engraving_recipe_pair_page(operation_index, offset, limit, review_hash)
        frozen = self._project_mixed_recipe_pair_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        page = self._page_project_mixed_recipe_pair_plan(frozen, operation_index, offset, limit, review_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "分页期间原混合方案的工程已改变，不返回任何一页。")
        return page

    def _project_mixed_recipe_pair_plan_snapshot(self, plan_id, name, record_hash, document_id, expected_revision):
        """One frozen full-pair recalculation for both MCP and the current desktop view."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_plan_name(name)
        plan = self._require_project_mixed_pair(drawing, plan_id, record_hash, name=name)
        row = mixed_recipe_pair_plan.entry(plan)
        issues, count = mixed_recipe_pair_plan.source_issues(doc, row)
        if count:
            error = issues[0]
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE",
                                 f"混合方案原对象 {error['entity_id']!r} 已失效 [{error['code']}]。")
        prepared = self.prepare_engraving_recipe_pair(row["assignments"], row["operations"], document_id, expected_revision)
        handoff = prepared["handoff"]
        if handoff is None:
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE", "当前两道原配置不能重绑，不返回任何一页。")
        if (handoff.get("document_id") != document_id or handoff.get("expected_revision") != expected_revision
                or handoff.get("assignments") != row["assignments"]
                or [{k: v for k, v in op.items() if k not in ("recipe_hash", "region_hash")}
                    for op in handoff["operations"]] != row["operations"]):
            raise WorkbenchError("PREVIEW_MISMATCH", "重绑必须保留已核原对象、两道顺序与配方，未返回任何一页。")
        op = mixed_recipe_pair_plan.mixed_operation(handoff["operations"])
        entities = self._cam_entities(doc, [op["pocket_id"], *op["island_ids"]])
        snapshot = self._verified_project_mixed_pair(doc, handoff, entities, row["islands"])
        _, summary = snapshot
        identity = {"scope": mixed_recipe_pair_plan.REVIEW_SCOPE, "schema_version": 1,
                    "document_id": document_id, "revision": expected_revision, "plan_id": plan_id, "name": name,
                    "record_hash": record_hash, "current_batch_hash": summary["batch_hash"]}
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "复算混合已核方案期间原图已变化，不返回任何一页。")
        result = identity | {
            "review_hash": cam.canonical_digest(identity), "status": "recalculated", "units": "mm", "toolpath_generated": True,
            "operations": summary["operations"], "step_count": summary["step_count"],
            "same_declared_context": summary["same_declared_context"], "inter_operation_motions_generated": False,
            "machine_ready": False, "writes_files": False, "active_cam_operation": False, "supports_export": False,
        }
        return snapshot, result

    @classmethod
    def _page_project_mixed_recipe_pair_plan(cls, frozen, operation_index, offset, limit, review_hash):
        if frozen[1].get("scope") != mixed_recipe_pair_plan.REVIEW_SCOPE:
            raise WorkbenchError("PREVIEW_MISMATCH", "复算快照不是混合已核方案，未显示旧动作。")
        return cls._page_project_recipe_pair_plan(frozen, operation_index, offset, limit, review_hash)

    def inspect_project_mixed_recipe_pair_plan_points(
        self, plan_id: str, name: str, record_hash: str, review_hash: str, lanes: list[dict],
        document_id: str, expected_revision: int,
    ) -> dict:
        """Check nominal cut-only points, independently in both actual stored-plan work frames."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_plan_name(name)
        self._require_project_mixed_pair(drawing, plan_id, record_hash, name=name)
        if not engraving_recipe_pair_preset.valid_record_hash(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供当前完整混合方案的实算复核摘要。")
        queries = mixed_recipe_pair_probe.requests(lanes)
        frozen = self._project_mixed_recipe_pair_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "两道样点复核期间原工程已变化，不返回部分样点。")
        return self._probe_project_mixed_recipe_pair_snapshot(frozen, queries, review_hash)

    def _probe_project_mixed_recipe_pair_snapshot(self, frozen, queries, review_hash):
        """Desktop and MCP judge the same already verified two-lane snapshot."""
        _, summary = frozen
        document_id, expected_revision = summary["document_id"], summary["revision"]
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        plan = self._require_project_mixed_pair(drawing, summary["plan_id"], summary["record_hash"], name=summary["name"])
        # Same complete, ordered batch and current actual lane hashes as the S21 reader.
        self._page_project_mixed_recipe_pair_plan(frozen, 0, 0, 1, review_hash)
        result = mixed_recipe_pair_probe.inspect(plan, frozen, queries, document_id, expected_revision, review_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "两道样点复核期间原工程已变化，不返回部分样点。")
        return result

    def remove_project_mixed_recipe_pair_plan(self, plan_id: str, name: str, record_hash: str,
                                              document_id: str, expected_revision: int) -> dict:
        return self._remove_project_mixed_recipe_pair_plan(plan_id, name, record_hash, document_id, expected_revision)

    def _remove_project_mixed_recipe_pair_plan(self, plan_id, name, record_hash, document_id, expected_revision, *,
                                               view_current=None):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_plan_name(name)
        self._require_project_mixed_pair(drawing, plan_id, record_hash, name=name)
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_CONFIRMATION", "原混合方案移除窗口已失效，未移除记录。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "移除混合已核方案期间原图已变化。")
        doc.edit(replace(drawing, recipe_pair_plan=None))
        result = self._project_mixed_pair_metadata(doc) | {"changed": True}
        self._changed()
        return result

    @staticmethod
    def _split_convex_pair_plan_metadata(doc, row=None, *, issues=(), count=0):
        return {"scope": split_convex_recipe_pair_plan.SCOPE, "schema_version": 1, "document_id": doc.id,
                "revision": doc.revision, "plan": row,
                "status": "empty" if row is None else "stale" if count else "ready_to_recalculate",
                "source_issues": list(issues), "source_issue_count": count, "toolpath_generated": False,
                "machine_ready": False, "writes_files": False, "active_cam_operation": False, "supports_export": False}

    def _split_convex_pair_plan_current(self, doc, drawing, document_id, revision):
        if self._write_guard(document_id, revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "核对斜凸双道方案期间原工程已变化，不返回部分结果。")

    @staticmethod
    def _require_split_convex_pair_plan(drawing, plan_id, record_hash, *, name=None):
        archive = engraving_recipe_pair_preset
        if not archive.valid_draft_id(plan_id) or not archive.valid_record_hash(record_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供斜凸双道方案的原 ID 和原记录摘要。")
        plan = drawing.split_convex_recipe_pair_plan
        if (type(plan) is not SavedSplitConvexRecipePairPlan or (plan.id, plan.record_hash) != (plan_id, record_hash)
                or name is not None and plan.name != name):
            raise WorkbenchError("STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN", "斜凸双道方案的原 ID、名称或记录摘要不符。")
        return plan

    def inspect_project_split_convex_recipe_pair_plan(self, document_id: str, expected_revision: int) -> dict:
        """Read source status, without reconstructing either lane or activating an operation."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        plan = drawing.split_convex_recipe_pair_plan
        if plan is None:
            return self._split_convex_pair_plan_metadata(doc)
        row = split_convex_recipe_pair_plan.entry(plan)
        issues, count = split_convex_recipe_pair_plan.source_issues(doc, row)
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return self._split_convex_pair_plan_metadata(doc, row, issues=issues, count=count)

    def _verify_split_convex_pair_plan_trial(self, handoff, *, batch_hash=None, snapshot=None):
        try:
            if snapshot is None:
                snapshot = self._engraving_recipe_pair_snapshot(**handoff)
            # The temporary whole-pair model/digest verifier checks both
            # complete typed paths, not just the first page.
            self._page_engraving_recipe_pair(snapshot, 0, 0, 1, batch_hash)
            return snapshot, split_convex_recipe_pair_plan.verify_replay_evidence(snapshot, handoff)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, RecursionError) as error:
            raise WorkbenchError("PREVIEW_MISMATCH", "原双道或扫描证据不完整，不返回部分动作或存入方案。") from error

    def confirm_project_split_convex_recipe_pair_plan(
        self, name: str, handoff: dict, batch_hash: str, document_id: str, expected_revision: int, *,
        confirmed: bool, expected_plan_id: str | None = None, expected_record_hash: str | None = None,
    ) -> dict:
        """Explicitly retain one genuine current split-rim pair in an undoable separate slot."""
        return self._confirm_project_split_convex_recipe_pair_plan(
            name, handoff, batch_hash, document_id, expected_revision, confirmed=confirmed,
            expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash,
        )

    def _confirm_project_split_convex_recipe_pair_plan(
        self, name, handoff, batch_hash, document_id, expected_revision, *, confirmed,
        expected_plan_id=None, expected_record_hash=None, view_current=None, offline_snapshot=None, receipt_current=None,
    ):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        archive = engraving_recipe_pair_preset
        if confirmed is not True:
            raise WorkbenchError("PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED", "斜凸双道方案须对真实当前试算另行明确确认。")
        archive.project_plan_name(name)
        if not archive.valid_record_hash(batch_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供之前对照的真实完整双道试算摘要。")
        if expected_plan_id is None and expected_record_hash is None:
            if drawing.split_convex_recipe_pair_plan is not None:
                raise WorkbenchError("PROJECT_RECIPE_PLAN_EXISTS", "专用斜凸双道方案已存在；替换须同原 ID 和记录摘要。")
            old = None
        else:
            old = self._require_split_convex_pair_plan(drawing, expected_plan_id, expected_record_hash)
        if type(handoff) is not dict or handoff.keys() != {"assignments", "draft_hash", "operations",
                                                            "document_id", "expected_revision"}:
            raise WorkbenchError("INVALID_ARGUMENT", "须明确原五字段临时交接。")
        current = json.loads(self._engraving_recipe_pair_handoff_json(handoff))
        if current["document_id"] != document_id or type(current["expected_revision"]) is not int or (
                current["expected_revision"] != expected_revision):
            raise WorkbenchError("STALE_DOCUMENT", "原斜凸双道交接不属于此工程或修订。")
        split_convex_recipe_pair_plan.check_pair(current["operations"])
        sources = archive.source_geometry(doc, current["assignments"], current["draft_hash"])
        _, evidence = self._verify_split_convex_pair_plan_trial(current, batch_hash=batch_hash, snapshot=offline_snapshot)
        candidate = split_convex_recipe_pair_plan.build(
            old.id if old else uuid4().hex, name, current, sources, dict(drawing.contour_roles), evidence,
        )
        row = split_convex_recipe_pair_plan.entry(candidate)
        issues, count = split_convex_recipe_pair_plan.source_issues(doc, row)
        if count:
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE",
                                 f"斜凸双道方案的原对象 {issues[0]['entity_id']!r} 不可用 [{issues[0]['code']}]。")
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_CONFIRMATION", "原斜凸双道确认窗口已失效，未存入方案。")
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        if receipt_current is not None:
            receipt_current()  # Includes the original S30 selection and same-revision receipt identity.
        changed = candidate != old
        if changed:
            doc.edit(replace(drawing, split_convex_recipe_pair_plan=candidate))
        result = self._split_convex_pair_plan_metadata(doc, row) | {"changed": changed}
        if changed:
            self._changed()
        return result

    def read_project_split_convex_recipe_pair_plan(
        self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *,
        operation_index=0, offset=0, limit=50, review_hash: str | None = None,
    ) -> dict:
        """Read only after both independently recalculated lanes match recorded evidence."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_engraving_recipe_pair_page(operation_index, offset, limit, review_hash)
        frozen = self._project_split_convex_recipe_pair_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        result = self._page_project_split_convex_recipe_pair_plan(frozen, operation_index, offset, limit, review_hash)
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return result

    def _project_split_convex_recipe_pair_plan_snapshot(self, plan_id, name, record_hash, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_plan_name(name)
        plan = self._require_split_convex_pair_plan(drawing, plan_id, record_hash, name=name)
        row = split_convex_recipe_pair_plan.entry(plan)
        issues, count = split_convex_recipe_pair_plan.source_issues(doc, row)
        if count:
            problem = issues[0]
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE",
                                 f"斜凸双道方案原对象 {problem['entity_id']!r} 已失效 [{problem['code']}]。")
        preparation = self.prepare_engraving_recipe_pair(row["assignments"], row["operations"], document_id, expected_revision)
        handoff = preparation["handoff"]
        if handoff is None:
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE", "原两道声明不能完整重绑，不返回任何一页。")
        if (handoff.get("document_id") != document_id or handoff.get("expected_revision") != expected_revision
                or handoff.get("assignments") != row["assignments"]
                or split_convex_recipe_pair_plan.declarations(handoff["operations"]) != row["operations"]):
            raise WorkbenchError("PREVIEW_MISMATCH", "重绑必须保留已核原角色、原 LINE、方向、两道顺序与配置。")
        snapshot, digest = self._verify_split_convex_pair_plan_trial(handoff)
        if digest != row["replay_evidence_hash"]:
            raise WorkbenchError("PROJECT_SPLIT_CONVEX_RECIPE_EVIDENCE_CHANGED",
                                 "按原声明复算的真实两道证据已不同，须明确重新核对及确认，未返回动作。")
        summary = snapshot[1]
        identity = {"scope": split_convex_recipe_pair_plan.REVIEW_SCOPE, "schema_version": 1,
                    "document_id": document_id, "revision": expected_revision,
                    "plan_id": plan_id, "name": name, "record_hash": record_hash,
                    "current_batch_hash": summary["batch_hash"], "replay_evidence_hash": digest}
        result = identity | {"review_hash": cam.canonical_digest(identity), "status": "recalculated", "units": "mm",
                             "toolpath_generated": True, "operations": summary["operations"],
                             "step_count": summary["step_count"], "same_declared_context": summary["same_declared_context"],
                             "inter_operation_motions_generated": False, "machine_ready": False, "writes_files": False,
                             "active_cam_operation": False, "supports_export": False}
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return snapshot, result, handoff

    def inspect_project_split_convex_recipe_pair_plan_points(
        self, plan_id: str, name: str, record_hash: str, review_hash: str, lanes: list[dict],
        document_id: str, expected_revision: int,
    ) -> dict:
        """Check only explicitly selected points in the two original frames of one current v19 replay."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if not engraving_recipe_pair_preset.valid_record_hash(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供当前 v19 斜凸双道已核方案的完整复算摘要。")
        queries = recipe_pair_probe.requests(lanes)
        try:
            frozen = self._project_split_convex_recipe_pair_plan_snapshot(
                plan_id, name, record_hash, document_id, expected_revision,
            )
            self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
            result = self._probe_project_split_convex_recipe_pair_snapshot(
                frozen, queries, plan_id=plan_id, name=name, record_hash=record_hash, review_hash=review_hash,
                document_id=document_id, expected_revision=expected_revision,
            )
        except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError, RecursionError) as error:
            raise WorkbenchError("PREVIEW_MISMATCH", "已存 v19 两道样点的完整复算或原动作证据不符。") from error
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return result

    def _require_project_split_convex_recipe_pair_point_source(
        self, frozen, *, plan_id, name, record_hash, review_hash, document_id, expected_revision,
    ):
        """Authenticate the complete current archived replay without solving either lane again."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        engraving_recipe_pair_preset.project_plan_name(name)
        if not engraving_recipe_pair_preset.valid_record_hash(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供当前 v19 斜凸双道已核方案的完整复算摘要。")
        plan = self._require_split_convex_pair_plan(drawing, plan_id, record_hash, name=name)
        row = split_convex_recipe_pair_plan.entry(plan)
        issues, count = split_convex_recipe_pair_plan.source_issues(doc, row)
        if count:
            problem = issues[0]
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_SOURCE",
                                 f"斜凸双道方案原对象 {problem['entity_id']!r} 已失效 [{problem['code']}]。")
        # Even the one-action page verifies both complete typed paths.
        checked = self._page_project_split_convex_recipe_pair_plan(frozen, 0, 0, 1, review_hash)
        if any(checked.get(key) != value for key, value in {
            "plan_id": plan_id, "name": name, "record_hash": record_hash, "review_hash": review_hash,
            "document_id": document_id, "revision": expected_revision, "replay_evidence_hash": row["replay_evidence_hash"],
        }.items()):
            raise WorkbenchError("PREVIEW_MISMATCH", "样点不属于明确指定的当前 v19 已存方案。")
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return checked

    def _probe_project_split_convex_recipe_pair_snapshot(
        self, frozen, queries, *, plan_id, name, record_hash, review_hash, document_id, expected_revision,
    ):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        checked = self._require_project_split_convex_recipe_pair_point_source(
            frozen, plan_id=plan_id, name=name, record_hash=record_hash, review_hash=review_hash,
            document_id=document_id, expected_revision=expected_revision,
        )
        snapshot, _, handoff = frozen
        points = self._probe_engraving_split_convex_recipe_pair_snapshot(
            snapshot, queries, handoff, checked["current_batch_hash"],
        )
        result = split_convex_recipe_pair_probe.bind_saved_report(points, checked)
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return result

    @classmethod
    def _page_project_split_convex_recipe_pair_plan(cls, frozen, operation_index, offset, limit, review_hash):
        cls._guard_engraving_recipe_pair_page(operation_index, offset, limit, review_hash)
        snapshot, result, handoff = frozen
        identity = {key: result[key] for key in ("scope", "schema_version", "document_id", "revision", "plan_id", "name",
                                                 "record_hash", "current_batch_hash", "replay_evidence_hash")}
        if (result.get("scope") != split_convex_recipe_pair_plan.REVIEW_SCOPE
                or result.get("review_hash") != cam.canonical_digest(identity)
                or (review_hash is not None and review_hash != result["review_hash"])
                or result["current_batch_hash"] != snapshot[1]["batch_hash"]
                or any(result[key] != snapshot[1][key] for key in (
                    "document_id", "revision", "operations", "step_count", "same_declared_context"))
                or any(result.get(key) is not False for key in (
                    "inter_operation_motions_generated", "machine_ready", "writes_files", "active_cam_operation", "supports_export"))
                or result["replay_evidence_hash"] != split_convex_recipe_pair_plan.verify_replay_evidence(snapshot, handoff)):
            raise WorkbenchError("PREVIEW_MISMATCH", "旧页、方案或完整两道复算证据不符，请重新读首屏。")
        page = cls._page_engraving_recipe_pair(snapshot, operation_index, offset, limit, result["current_batch_hash"])
        return deepcopy(result | {"page": page["page"]})

    def remove_project_split_convex_recipe_pair_plan(
        self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, *, confirmed: bool,
    ) -> dict:
        """Remove only the exact confirmed slot, including its stale declaration; ordinary Save remains separate."""
        return self._remove_project_split_convex_recipe_pair_plan(
            plan_id, name, record_hash, document_id, expected_revision, confirmed=confirmed,
        )

    def _remove_project_split_convex_recipe_pair_plan(
        self, plan_id, name, record_hash, document_id, expected_revision, *, confirmed, view_current=None,
    ):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if confirmed is not True:
            raise WorkbenchError("PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED", "须明确确认仅移除原斜凸双道方案。")
        engraving_recipe_pair_preset.project_plan_name(name)
        self._require_split_convex_pair_plan(drawing, plan_id, record_hash, name=name)
        if view_current is not None and not view_current():
            raise WorkbenchError("STALE_PROJECT_RECIPE_PLAN_CONFIRMATION", "原斜凸双道确认窗口已失效，未移除方案。")
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        doc.edit(replace(drawing, split_convex_recipe_pair_plan=None))
        result = self._split_convex_pair_plan_metadata(doc) | {"changed": True}
        self._changed()
        return result

    def preview_engraving_recipe_pair(self, assignments: list[dict], draft_hash: str, operations: list[dict],
                                      document_id: str, expected_revision: int, *, operation_index=0,
                                      offset=0, limit=50, batch_hash: str | None = None) -> dict:
        """Review two separately calculated offline recipes from one current drawing."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_engraving_recipe_pair_page(operation_index, offset, limit, batch_hash)
        # Only this temporary public route may opt into the circle variant.
        round_request = type(operations) is list and any(
            type(row) is dict and row.get("kind") == pocket_split_convex_round_island.MODE for row in operations
        )
        snapshot = self._engraving_recipe_pair_snapshot(assignments, draft_hash, operations, document_id,
                                                       expected_revision, **({"allow_round_island": True} if round_request else {}))
        page = self._page_engraving_recipe_pair(snapshot, operation_index, offset, limit, batch_hash)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "两道分页期间工程已变化，不返回部分结果。")
        return page

    def inspect_engraving_recipe_pair_eng_requirements(
        self, assignments: list[dict], draft_hash: str, operations: list[dict], document_id: str,
        expected_revision: int, batch_hash: str,
    ) -> dict:
        """Diagnose the current temporary pair without making it eligible for saved preflight."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._guard_engraving_recipe_pair_page(0, 0, 1, batch_hash)
        if batch_hash is None:
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前两道离线配方预览的整组摘要。")
        self._check_engraving_recipe_pair_requests(operations)
        paths, summary = self._engraving_recipe_pair_snapshot(assignments, draft_hash, operations, document_id,
                                                             expected_revision)
        if batch_hash != summary["batch_hash"]:
            raise WorkbenchError("PREVIEW_MISMATCH", "整组复核的工序、顺序或配方已变化，请先读取当前摘要。")
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "写出缺项复核期间图纸已变化，不返回部分报告。")
        result = eng_write_preflight.describe_trial_pair(document_id, expected_revision, batch_hash, paths,
                                                         summary["operations"])
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "写出缺项复核期间图纸已变化，不返回部分报告。")
        return result

    @classmethod
    def _guard_engraving_recipe_pair_page(cls, operation_index, offset, limit, batch_hash):
        if type(operation_index) is not int or not 0 <= operation_index < 2:
            raise WorkbenchError("INVALID_ARGUMENT", "离线复核工序索引须为 0 或 1。")
        cls._guard_design_toolpath_page(offset, limit, batch_hash)
        if batch_hash is None and operation_index:
            raise WorkbenchError("PREVIEW_MISMATCH", "换道须使用首屏的整组摘要。")

    _check_engraving_recipe_pair_requests = staticmethod(engraving_recipe.check_pair_requests)
    _engraving_recipe_pair_region_ids = staticmethod(engraving_recipe.pair_region_ids)

    @classmethod
    def _engraving_recipe_pair_region_args(cls, request):
        return *cls._engraving_recipe_pair_region_ids(request), request["region_hash"]

    @staticmethod
    def _require_pair_l_perimeter_two_source(request, draft_hash, document_id, revision, operation, report):
        """The two original keepout witnesses belong to this separately calculated region model."""
        ids = [request["pocket_id"], *request["island_ids"]]
        hashes = {"draft_hash": draft_hash, "region_hash": request["region_hash"], "recipe_hash": request["recipe_hash"]}
        expected = hashes | {"scope": "offline_engraving_region_toolpath", "document_id": document_id,
                             "revision": revision, "entity_ids": ids, "pocket_id": ids[0], "island_ids": ids[1:]}
        parameters, frame = report.get("parameters"), request["recipe"]["frame"]
        if (any(report.get(key) != value for key, value in expected.items())
                or not isinstance(operation, toolpath_model.PathOperation)
                or report.get("operation_id") != operation.operation_id or report.get("step_count") != len(operation.steps)
                or operation.source.entity_ids != tuple(ids) or operation.source.kind != toolpath_model.OFFLINE_RECIPE_SOURCE
                or report.get("source") != operation.source.as_dict()
                or report.get("frame") != operation.frame.as_dict() or operation.frame.frame_id != frame["frame_id"]
                or operation.frame.origin != tuple(frame["origin_drawing_xy_mm"])
                or report.get("tool") != operation.tool.as_dict() or operation.tool.as_dict() != request["recipe"]["tool"]
                or type(parameters) is not dict or parameters.get("mode") != pocket_l_perimeter.PAIR_MODE
                or report.get("model_hash") != cam.canonical_digest(
                    hashes | {"machine_parameters": report.get("machine_parameters"),
                              "s14_model_hash": report.get("s14_model_hash")},
                )):
            raise WorkbenchError("PREVIEW_MISMATCH", "正交 L 外框双岛的切线不属于本次原对象、工件坐标或配方摘要。")
        if (report.get("verification") != pocket_l_perimeter.PAIR_VERIFICATION
                or report.get("both_outer_arms_scanned") is not True
                or report.get("two_sided_island_scan_verified_ids") != ids[1:]
                or report.get("coverage_verified") is not False or report.get("residual_material_possible") is not True
                or report.get("machine_ready") is not False):
            raise WorkbenchError("INVALID_TOOLPATH", "未取得两条原臂和两原矩形岛各自两侧、有序 ID 的可靠切线证据。")

    def _split_convex_pair_lane(self, doc, assignments, draft_hash, request, document_id, expected_revision):
        """Reuse the admitted S18 calculation and verify its exact original-edge binding."""
        edges = request["edges"]
        review, spec, setup = engraving_recipe.review_split_convex_region(
            doc, assignments, draft_hash, edges, request["recipe"], region_hash=request["region_hash"],
        )
        if request["recipe_hash"] != review["recipe_hash"]:
            raise WorkbenchError("STALE_ENGRAVING_RECIPE", "无岛斜凸清料的当前声明已变，须重新准备。")
        if review["missing_fields"]:
            raise WorkbenchError("ENGRAVING_RECIPE_INCOMPLETE", "无岛清料缺少明确设置：" + "、".join(review["missing_fields"]))
        parameters, declared = pocket_split_convex.normalize(spec, setup)
        operation, report = self._convex_line_region_toolpath_snapshot(edges, spec, setup, document_id, expected_revision)
        ids = review["entity_ids"]
        if not isinstance(operation, toolpath_model.PathOperation) or not operation.steps:
            raise WorkbenchError("PREVIEW_MISMATCH", "无岛斜凸清料没有完整的 S14 实际动作。")
        roles = dict(doc.drawing.contour_roles)
        binding = {"scope": pocket_split_convex.SCOPE, "source_edges": edges, "source_roles": [roles.get(key) for key in ids],
                   "verification": pocket_split_convex.VERIFICATION, "scan_rows": report.get("scan_rows")}
        intent, kind = "clear_split_convex_region", toolpath_model.OFFLINE_RECIPE_SOURCE
        request_id = self._design_toolpath_request_id(
            doc, review["outer_geometry_hash"], parameters, declared, intent, kind, binding,
        )
        expected = {"scope": pocket_split_convex.SCOPE, "document_id": document_id, "revision": expected_revision,
                    "intent": intent, "operation_id": f"preview:{request_id}", "entity_ids": ids,
                    "source_edges": edges, "island_ids": [], "boundary_path_anchor_id": ids[0],
                    "outer_geometry_hash": review["outer_geometry_hash"], "outer_winding": review["outer_winding"],
                    "parameters": parameters, "frame": declared["frame"], "stock": declared["stock"], "tool": declared["tool"],
                    "source": operation.source.as_dict(), "step_count": len(operation.steps), "machine_ready": False,
                    "unresolved_process_parameters": ["feed", "spindle"]}
        model = toolpath_model.Toolpath((operation,))
        wire = model.as_dict()
        toolpath_model.parse_toolpath(wire)
        s14_hash = cam.canonical_digest(wire)
        if (any(report.get(key) != value for key, value in expected.items())
                or operation.operation_id != expected["operation_id"]
                or operation.source.kind != kind or operation.source.entity_ids != tuple(ids)
                or dict(operation.source.parameter_sources) != declared["sources"]
                or operation.tool.as_dict() != declared["tool"] or operation.frame.as_dict() != declared["frame"]
                or report.get("model_hash") != s14_hash):
            raise WorkbenchError("PREVIEW_MISMATCH", "原 LINE、工件坐标、扫描端来源或完整模型摘要不匹配。")
        engraving_recipe.verify_split_convex_witness(operation, report)
        context = {key: review[key] for key in ("draft_hash", "region_hash", "recipe_hash", "machine_parameters")}
        bound = report | context | {"s14_model_hash": s14_hash,
                                    "model_hash": cam.canonical_digest(context | {"s14_model_hash": s14_hash})}
        bound["split_convex_pair_witness_hash"] = engraving_recipe.split_convex_witness_hash(bound)
        return operation, bound, len(model.to_json().encode("utf-8"))

    def _round_island_pair_lane(self, doc, assignments, draft_hash, request, document_id, expected_revision):
        algorithm = pocket_split_convex_round_island
        edges, island_id = request["edges"], request["island_id"]
        review, spec, setup = engraving_recipe.review_split_convex_region(
            doc, assignments, draft_hash, edges, request["recipe"], region_hash=request["region_hash"], island_id=island_id,
        )
        if request["recipe_hash"] != review["recipe_hash"]:
            raise WorkbenchError("STALE_ENGRAVING_RECIPE", "圆岛清料的当前声明已变，须重新准备。")
        if review["missing_fields"]:
            raise WorkbenchError("ENGRAVING_RECIPE_INCOMPLETE", "圆岛清料缺少明确设置：" + "、".join(review["missing_fields"]))
        parameters, declared = algorithm.normalize(spec, setup)
        operation, report = self._convex_line_round_island_toolpath_snapshot(
            edges, island_id, spec, setup, document_id, expected_revision,
        )
        ids = review["entity_ids"]
        if type(operation) is not toolpath_model.PathOperation:
            raise WorkbenchError("PREVIEW_MISMATCH", "圆岛清料须使用完整单道原 S14 实际动作。")
        entities = self._cam_entities(doc, ids)
        roles = dict(doc.drawing.contour_roles)
        circle = entities[-1].geometry
        raw_island = {"entity_id": island_id, "type": "CIRCLE", "radius_mm": circle.radius,
                      "drawing_center_mm": list(circle.center),
                      "work_center_mm": [c - o for c, o in zip(circle.center, declared["frame"]["origin_drawing_xy_mm"],
                                                              strict=True)]}
        source = toolpath_model.OFFLINE_RECIPE_SOURCE
        intent = "clear_split_convex_round_island_region"
        model = toolpath_model.Toolpath((operation,))
        wire = model.as_dict()
        toolpath_model.parse_toolpath(wire)
        s14_hash = cam.canonical_digest(wire)
        try:
            scan_hash = algorithm.witness_digest(edges, report)
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError) as error:
            raise WorkbenchError("PREVIEW_MISMATCH", "圆岛区域缺少完整逐段扫描见证。") from error
        binding = algorithm.source_binding(edges, [roles.get(key) for key in ids], island_id, scan_hash)
        request_id = self._design_toolpath_request_id(doc, cam.geometry_fingerprint(entities), parameters, declared,
                                                      intent, source, binding)
        expected = {"scope": algorithm.SCOPE, "document_id": document_id, "revision": expected_revision,
                    "intent": intent, "operation_id": f"preview:{request_id}", "entity_ids": ids,
                    "source_edges": edges, "island_ids": [island_id], "island": raw_island, "boundary_path_anchor_id": ids[0],
                    **{key: review[key] for key in ("outer_geometry_hash", "outer_winding", "island_geometry_hash")},
                    **{key: declared[key] for key in ("frame", "stock", "tool")}, "parameters": parameters,
                    "source": operation.source.as_dict(), "step_count": len(operation.steps), "model_hash": s14_hash,
                    "scan_witness_hash": scan_hash, "verification": algorithm.VERIFICATION,
                    "residual_material_possible": True, "unresolved_process_parameters": ["feed", "spindle"]}
        if (any(report.get(key) != value for key, value in expected.items())
                or any(report.get(key) is not False for key in ("coverage_verified", "machine_ready", "writes_files",
                                                              "toolpath_exportable", "supports_save", "supports_export"))
                or operation.operation_id != expected["operation_id"]
                or operation.source.kind != source or operation.source.entity_ids != tuple(ids)
                or dict(operation.source.parameter_sources) != declared["sources"]
                or operation.tool.as_dict() != declared["tool"] or operation.frame.as_dict() != declared["frame"]):
            raise WorkbenchError("PREVIEW_MISMATCH", "原 LINE、原圆、工件设置或完整扫描动作不匹配。")
        try:
            algorithm.verify_packaged(operation, report, ids, parameters["safety_z_mm"])
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_TOOLPATH", "完整圆岛切段与逐层实际动作不符。") from error
        context = {key: review[key] for key in ("draft_hash", "region_hash", "recipe_hash", "machine_parameters")}
        bound = report | context | {"s14_model_hash": s14_hash,
                                    "model_hash": cam.canonical_digest(context | {"s14_model_hash": s14_hash})}
        bound["round_island_pair_witness_hash"] = engraving_recipe.round_island_pair_witness_hash(bound)
        return operation, bound, len(model.to_json().encode("utf-8"))

    def _engraving_recipe_pair_snapshot(self, assignments, draft_hash, operations, document_id, expected_revision, *,
                                        allow_round_island=False):
        """Calculate two typed paths once; no geometry, context or movement is shared across them."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._check_engraving_recipe_pair_requests(operations, allow_mixed=True, allow_split_convex=True,
                                                   allow_round_island=allow_round_island)
        snapshots, reports = [], []
        used_ids = set()
        split_kind = engraving_recipe.SPLIT_CONVEX_PAIR_KIND
        round_kind = pocket_split_convex_round_island.MODE
        verify_both = any(row["kind"] in (pocket_mixed_islands.MODE, split_kind, round_kind) for row in operations)
        if verify_both:
            detached = json.loads(self._engraving_recipe_pair_handoff_json({
                "assignments": assignments, "operations": operations, "draft_hash": draft_hash,
                "document_id": document_id, "expected_revision": expected_revision,
            }))
            assignments, operations = detached["assignments"], detached["operations"]
        total_bytes = 0
        for index, request in enumerate(operations):
            kind = request["kind"]
            tail = request["recipe"], request["recipe_hash"], document_id, expected_revision
            try:
                if kind == "on_line":
                    operation, report = self._engraving_recipe_toolpath_snapshot(assignments, draft_hash, *tail)
                elif kind == split_kind:
                    operation, report, size = self._split_convex_pair_lane(
                        doc, assignments, draft_hash, request, document_id, expected_revision,
                    )
                elif kind == round_kind:
                    operation, report, size = self._round_island_pair_lane(
                        doc, assignments, draft_hash, request, document_id, expected_revision,
                    )
                else:
                    operation, report = self._engraving_region_toolpath_snapshot(
                        assignments, draft_hash, *self._engraving_recipe_pair_region_args(request), *tail,
                    )
                    if kind == pocket_l_island.MODE and (report.get("concavity_scan_verified") is not True
                            or report.get("verification") != pocket_l_island.VERIFICATION):
                        raise WorkbenchError("INVALID_TOOLPATH", "未证实本次正交 L 岛切线进入原凹角。")
                    if kind == pocket_u_island.MODE:
                        context = {"document_id": document_id, "expected_revision": expected_revision,
                                   "draft_hash": draft_hash, "region_hash": request["region_hash"],
                                   "pocket_id": request["pocket_id"], "island_ids": [request["island_id"]]}
                        engraving_recipe.require_u_island_snapshot(
                            context, request["recipe"], request["recipe_hash"], operation, report,
                        )
                        pocket_u_island.require_channel_cut_layers(
                            self._cam_entities(doc, [request["pocket_id"], request["island_id"]]), operation,
                        )
                    if kind == pocket_l_perimeter.MODE:
                        region_ids = [request["pocket_id"], request["island_id"]]
                        if (report.get("region_hash") != request["region_hash"]
                                or report.get("recipe_hash") != request["recipe_hash"] or report.get("draft_hash") != draft_hash
                                or report.get("entity_ids") != region_ids
                                or operation.source.entity_ids != tuple(region_ids)):
                            raise WorkbenchError("PREVIEW_MISMATCH", "正交 L 外框清料的证据不属于本次原对象或区域。")
                        if (report.get("both_outer_arms_scanned") is not True
                                or report.get("verification") != pocket_l_perimeter.VERIFICATION
                                or report.get("coverage_verified") is not False
                                or report.get("residual_material_possible") is not True):
                            raise WorkbenchError("INVALID_TOOLPATH", "未取得本次正交 L 外框两条原臂的可靠离线切线证据。")
                    if kind == pocket_l_perimeter.PAIR_MODE:
                        self._require_pair_l_perimeter_two_source(
                            request, draft_hash, document_id, expected_revision, operation, report,
                        )
                if verify_both:
                    context = {"document_id": document_id, "expected_revision": expected_revision, "draft_hash": draft_hash}
                    if kind in (split_kind, round_kind):
                        total_bytes += size
                    elif kind == pocket_mixed_islands.MODE:
                        ids = [request["pocket_id"], *request["island_ids"]]
                        context |= {key: request[key] for key in ("pocket_id", "island_ids", "region_hash")}
                        entities = self._cam_entities(doc, ids)
                        shape = pocket_mixed_islands.identify(entities)
                        roles = {ids[1 + shape.rectangle_index]: "rectangle", ids[2 - shape.rectangle_index]: "orthogonal_l"}
                        total_bytes += engraving_recipe.require_mixed_island_snapshot(
                            context, request["recipe"], request["recipe_hash"], operation, report, roles,
                        )
                        layers = pocket_mixed_islands.require_pair_cut_witnesses(
                            entities, operation, report["stock"], report["parameters"]["safety_z_mm"],
                        )
                        witness = {"scope": "offline_mixed_island_pair_cut_witnesses", "schema_version": 1,
                                   "source_model_hash": report["model_hash"], "island_ids": ids[1:],
                                   "rectangular_island_id": report["rectangular_island_id"],
                                   "orthogonal_l_island_id": report["orthogonal_l_island_id"], "layers": layers}
                        report = report | {"mixed_island_pair_witnesses": witness,
                                           "mixed_island_pair_witness_hash": cam.canonical_digest(witness)}
                    else:
                        total_bytes += engraving_recipe.require_trial_pair_model(
                            context, request["recipe"], request["recipe_hash"], kind, operation, report,
                        )
                    if total_bytes > toolpath_model.MAX_JSON_BYTES:
                        raise WorkbenchError("TOOLPATH_LIMIT", "两道实际模型合计超过 16 MiB。")
            except WorkbenchError as error:
                raise WorkbenchError(error.code, f"第 {index+1} 道（{kind}）：{error}") from error
            entity_ids = report["entity_ids"]
            if used_ids.intersection(entity_ids):
                raise WorkbenchError("INVALID_ENGRAVING_RECIPE", "两道工序不能共用源对象，不返回部分结果。")
            used_ids.update(entity_ids)
            snapshots.append(operation)
            reports.append({"operation_index": index, "kind": kind, **report})

        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "复核期间图纸已变化，不返回部分结果。")
        step_count = sum(row["step_count"] for row in reports)
        if step_count > toolpath_model.MAX_STEPS:
            raise WorkbenchError("TOOLPATH_LIMIT", "两道复核的动作总数超过离线查看上限，不返回部分结果。")
        identity = {
            "scope": "offline_engraving_recipe_pair", "schema_version": 1, "document_id": doc.id,
            "revision": doc.revision, "draft_hash": draft_hash,
        }
        digest = self._engraving_recipe_pair_batch_digest(identity, reports)
        return tuple(snapshots), identity | {
            "batch_hash": digest, "units": "mm", "step_count": step_count, "operations": reports,
            "same_declared_context": {key: reports[0][key] == reports[1][key] for key in ("stock", "tool", "frame")},
            "machine_ready": False, "supports_save": False, "supports_export": False,
            "inter_operation_motions_generated": False,
        }

    @staticmethod
    def _engraving_recipe_pair_batch_digest(identity, reports):
        models = []
        round_bound = any(row["kind"] == pocket_split_convex_round_island.MODE for row in reports)
        for row in reports:
            lane = {"kind": row["kind"], "model_hash": row["model_hash"]}
            if row["kind"] == pocket_mixed_islands.MODE:
                witness = row.get("mixed_island_pair_witnesses")
                digest = row.get("mixed_island_pair_witness_hash")
                if (not isinstance(witness, dict) or witness.get("source_model_hash") != lane["model_hash"]
                        or cam.canonical_digest(witness) != digest):
                    raise WorkbenchError("PREVIEW_MISMATCH", "混合岛真实切线见证已失效，未返回任何道的动作。")
                lane["mixed_island_pair_witness_hash"] = digest
            elif row["kind"] == engraving_recipe.SPLIT_CONVEX_PAIR_KIND:
                digest = engraving_recipe.split_convex_witness_hash(row)
                if row.get("split_convex_pair_witness_hash") != digest:
                    raise WorkbenchError("PREVIEW_MISMATCH", "无岛斜凸区域的原线或扫描见证已失效。")
                lane["split_convex_pair_witness_hash"] = digest
            elif row["kind"] == pocket_split_convex_round_island.MODE:
                digest = engraving_recipe.round_island_pair_witness_hash(row)
                if row.get("round_island_pair_witness_hash") != digest:
                    raise WorkbenchError("PREVIEW_MISMATCH", "圆岛区域原件及实际扫描见证已失效。")
                lane["round_island_pair_witness_hash"] = digest
            if round_bound:
                # These are the two independent *displayed* declarations and
                # their exact sources. A valid path digest must not authorize
                # replacing either lane's tool/stock/frame or observations.
                keys = ("operation_index", "operation_id", "entity_ids", "source", "scope", "intent", "tool", "stock",
                        "frame", "parameters", "recipe_hash", "machine_parameters", "s14_model_hash")
                if not all(key in row for key in keys):
                    raise WorkbenchError("PREVIEW_MISMATCH", "两道临时复核缺少独立来源或工件设置。")
                lane["context_hash"] = cam.canonical_digest({key: row[key] for key in keys})
            models.append(lane)
        return cam.canonical_digest(identity | {"models": models})

    @classmethod
    def _page_engraving_recipe_pair(cls, snapshot, operation_index, offset, limit, batch_hash):
        cls._guard_engraving_recipe_pair_page(operation_index, offset, limit, batch_hash)
        snapshots, summary = snapshot
        if batch_hash is not None and batch_hash != summary["batch_hash"]:
            raise WorkbenchError("PREVIEW_MISMATCH", "整组复核的工序、顺序或配方已变化，请重新读首屏。")
        split = any(row["kind"] in (engraving_recipe.SPLIT_CONVEX_PAIR_KIND, pocket_split_convex_round_island.MODE)
                    for row in summary["operations"])
        if split or any(row["kind"] == pocket_mixed_islands.MODE for row in summary["operations"]):
            identity = {key: summary[key] for key in ("scope", "schema_version", "document_id", "revision", "draft_hash")}
            if cls._engraving_recipe_pair_batch_digest(identity, summary["operations"]) != summary["batch_hash"]:
                raise WorkbenchError("PREVIEW_MISMATCH", "整组见证或道序已变化，未返回任何动作。")
        if split and (len(snapshots) != 2 or len(summary["operations"]) != 2 or any(
                summary.get(key) is not False for key in ("machine_ready", "supports_save", "supports_export",
                                                          "inter_operation_motions_generated")) or any(
                cam.canonical_digest(toolpath_model.Toolpath((path,)).as_dict()) != row.get("s14_model_hash")
                for path, row in zip(snapshots, summary["operations"], strict=True))):
            raise WorkbenchError("PREVIEW_MISMATCH", "原两道动作与当前完整离线模型不匹配。")
        operation = summary["operations"][operation_index]
        page = cls._page_design_toolpath(snapshots[operation_index], operation, offset, limit, operation["model_hash"])
        result = summary | {
            "page": {key: page[key] for key in ("operation_index", "model_hash", "offset", "next_offset", "steps")},
        }
        return deepcopy(result) if split else result

    def inspect_engraving_split_convex_recipe_pair_points(
        self, assignments: list[dict], draft_hash: str, operations: list[dict], document_id: str,
        expected_revision: int, batch_hash: str, lanes: list[dict],
    ) -> dict:
        """Check explicit points in both original work frames of one temporary split-LINE batch."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if not engraving_recipe_pair_preset.valid_record_hash(batch_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前实际试算的完整当前两道摘要。")
        self._check_engraving_recipe_pair_requests(operations, allow_split_convex=True)
        if not any(row["kind"] == engraving_recipe.SPLIT_CONVEX_PAIR_KIND for row in operations):
            raise WorkbenchError("UNSUPPORTED_PLANAR_PROBE_RECIPE", "此样点入口仅支持真沿线与斜凸原 LINE 无岛清料。")
        queries = recipe_pair_probe.requests(lanes)
        arguments = json.loads(self._engraving_recipe_pair_handoff_json(
            {"assignments": assignments, "draft_hash": draft_hash, "operations": operations,
             "document_id": document_id, "expected_revision": expected_revision},
        ))

        snapshot = self._engraving_recipe_pair_snapshot(**arguments)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "两道样点复核期间原图已变化，不返回部分样点。")
        return self._probe_engraving_split_convex_recipe_pair_snapshot(snapshot, queries, arguments, batch_hash)

    def _probe_engraving_split_convex_recipe_pair_snapshot(self, snapshot, queries, handoff, batch_hash):
        """Review the same full temporary batch from the desktop or MCP, never a stored plan."""
        document_id, expected_revision = handoff["document_id"], handoff["expected_revision"]
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        operations = handoff["operations"]
        self._check_engraving_recipe_pair_requests(operations, allow_split_convex=True)
        if not any(row["kind"] == engraving_recipe.SPLIT_CONVEX_PAIR_KIND for row in operations):
            raise WorkbenchError("UNSUPPORTED_PLANAR_PROBE_RECIPE", "此样点入口仅支持真沿线与斜凸原 LINE 无岛清料。")
        if not engraving_recipe_pair_preset.valid_record_hash(batch_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供此前实际试算的完整当前两道摘要。")

        def current():
            if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
                raise WorkbenchError("STALE_DOCUMENT", "两道样点复核期间原图已变化，不返回部分样点。")

        # Rebind actual roles and exact snapshot identity before accepting any
        # sample; paging checks both complete typed models and the scan digest.
        engraving_intent.snapshot(doc, handoff["assignments"], handoff["draft_hash"])
        current()
        self._page_engraving_recipe_pair(snapshot, 0, 0, 1, batch_hash)
        result = split_convex_recipe_pair_probe.inspect(
            snapshot, queries, operations, document_id=document_id, revision=expected_revision,
            draft_hash=handoff["draft_hash"], batch_hash=batch_hash,
        )
        current()
        return result

    def _offline_toolpath_model(self, operation_ids: list[str], document_id: str, expected_revision: int):
        doc = self._write_guard(document_id, expected_revision)
        if (type(operation_ids) is not list or not 1 <= len(operation_ids) <= toolpath_model.MAX_OPERATIONS
                or any(type(key) is not str or not key for key in operation_ids)
                or len(set(operation_ids)) != len(operation_ids)):
            raise WorkbenchError("INVALID_ARGUMENT", "请明确给出不重复的完整工序 ID。")
        wanted = set(operation_ids)
        ordered = [item for item in doc.drawing.cam_operations if item.id in wanted]
        if len(ordered) != len(wanted):
            raise WorkbenchError("UNKNOWN_OPERATION", "有工序 ID 不存在，不返回部分路径。")
        if any(not isinstance(row, CamOperation) for row in ordered):
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "统一二维工序模型不能消费浮雕配方，不返回部分路径。")
        index = {item.id: item for item in doc.drawing.entities}
        roles = dict(doc.drawing.contour_roles)
        entries = []
        for op in ordered:
            info, entities = self._cam_entry(doc, op, index=index, roles=roles)
            if not info["enabled"]:
                raise WorkbenchError("DISABLED_OPERATION", f"工序 {op.id} 已停用；不返回部分刀路。")
            if info["stale"]:
                raise WorkbenchError("STALE_OPERATION", f"工序 {op.id} 已过期；不能使用保存的旧结果。")
            if op.machining_setup_json is None:
                raise WorkbenchError("TOOLPATH_SETUP_REQUIRED", f"工序 {op.id} 尚未声明 S13 刀具与工件坐标。")
            if info["dependency_status"] == "unknown":
                raise WorkbenchError("UNKNOWN_OPERATION_DEPENDENCIES",
                                     f"工序 {op.id} 未绑定历史依赖；请明确重算预览并确认。")
            setup = json.loads(op.machining_setup_json)
            machining_setup.check_geometry(setup, entities)
            entries.append((op, entities, setup, info["parameters"]))

        records = ((op.id, op.entity_ids, setup, cam.preview(entities, params))
                   for op, entities, setup, params in entries)
        model = toolpath_preview.from_previews(records)
        model_hash = self._offline_toolpath_hash(model, doc.id, doc.revision)
        request = {"document_id": doc.id, "revision": doc.revision, "model_hash": model_hash,
                   "scope": toolpath_model.SCOPE, "units": "mm", "schema_version": toolpath_model.VERSION}
        return model, request

    @staticmethod
    def _offline_toolpath_hash(model, document_id, revision):
        encoded = model.to_json().encode("utf-8")
        if len(encoded) > toolpath_model.MAX_JSON_BYTES:
            raise WorkbenchError("TOOLPATH_LIMIT", "统一模型超过 16 MiB，请减少工序。")
        return cam.canonical_digest({"document_id": document_id, "revision": revision,
                                     "content_sha256": sha256(encoded).hexdigest()})

    def inspect_toolpath_model(self, operation_ids: list[str], document_id: str, expected_revision: int) -> dict:
        model, context = self._offline_toolpath_model(operation_ids, document_id, expected_revision)
        operations = []
        for op in model.operations:
            counts = Counter(step.motion if isinstance(step, toolpath_model.Motion) else step.event
                             for step in op.steps)
            arcs = sum(isinstance(step, toolpath_model.Motion) and step.arc is not None for step in op.steps)
            operations.append({"operation_id": op.operation_id, "tool": op.tool.as_dict(),
                               "frame": op.frame.as_dict(), "source": op.source.as_dict(),
                               "step_count": len(op.steps), "arc_count": arcs, "action_counts": dict(counts)})
        return {**context, "operation_count": len(operations), "operations": operations}

    def read_toolpath_model_steps(self, operation_ids: list[str], operation_id: str, model_hash: str,
                                  document_id: str, expected_revision: int, *, offset=0, limit=50) -> dict:
        if (type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100
                or type(model_hash) is not str or len(model_hash) != 64
                or any(c not in "0123456789abcdef" for c in model_hash)):
            raise WorkbenchError("INVALID_ARGUMENT", "请给出有效模型摘要和页范围。")
        model, context = self._offline_toolpath_model(operation_ids, document_id, expected_revision)
        if context["model_hash"] != model_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "模型或工序选区已变化，请先重新读取摘要。")
        op = next((row for row in model.operations if row.operation_id == operation_id), None)
        if op is None:
            raise WorkbenchError("UNKNOWN_OPERATION", "该工序不在所选模型中。")
        end = offset + limit
        return {**context, "operation_id": op.operation_id, "offset": offset, "step_count": len(op.steps),
                "next_offset": end if end < len(op.steps) else None,
                "steps": [{"index": i, **row.as_dict()} for i, row in enumerate(op.steps[offset:end], offset)]}

    def _ordered_job_planar(self, operation_id, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        matches = [entry for entry in doc.drawing.cam_operations if entry.id == operation_id]
        if len(matches) > 1:
            raise WorkbenchError("INVALID_ORDERED_JOB_SOURCE", "原工程存在重复二维工序 ID。")
        model, context = self._offline_toolpath_model([operation_id], document_id, expected_revision)
        saved, = matches
        path, = model.operations
        parameters = json.loads(saved.settings_json)
        setup = machining_setup.normalize(json.loads(saved.machining_setup_json), parameters)
        sha = cam.canonical_digest(model.as_dict())
        expected = {"document_id": document_id, "revision": expected_revision, "scope": toolpath_model.SCOPE,
                    "schema_version": toolpath_model.VERSION, "units": "mm",
                    "model_hash": cam.canonical_digest({"document_id": document_id, "revision": expected_revision,
                                                        "content_sha256": sha})}
        if (context != expected or path.operation_id != saved.id or path.source.entity_ids != saved.entity_ids
                or dict(path.source.parameter_sources) != setup["sources"]
                or path.tool.as_dict() != setup["tool"] or path.frame.as_dict() != setup["frame"]
                or not all(ordered_job_review.valid_digest(hash_) for hash_ in (saved.source_hash, saved.dependency_hash))):
            raise WorkbenchError("INVALID_ORDERED_JOB_SOURCE", "二维刀路与确切工序、设置或模型摘要不符。")
        warnings = machining_setup.describe(setup, parameters)["warning_codes"]
        lane = ordered_job_review.Lane(path, parameters["mode"], toolpath_model.SCOPE, context["model_hash"],
                                       sha, setup["stock"], parameters, tuple(warnings))
        return ordered_job_review.Group(
            ordered_job_review.PLANAR, saved.id, context["scope"], context["model_hash"],
            {"geometry_sha256": saved.source_hash, "dependencies_sha256": saved.dependency_hash, "model_sha256": sha},
            (lane,),
        )

    def _ordered_job_pair(self, plan_id, name, record_hash, document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        plan = self._require_project_recipe_pair_plan(doc.drawing, plan_id, record_hash, name=name)
        row = engraving_recipe_pair_preset.project_plan_row(plan)
        frozen = self._project_recipe_pair_plan_snapshot(plan_id, name, record_hash, document_id, expected_revision)
        raw, report = frozen
        paths, batch = raw
        requests = row["preset"]["operations"]
        summaries = report["operations"]
        identity = {key: report[key] for key in ("scope", "schema_version", "document_id", "revision",
                                                 "plan_id", "name", "record_hash", "current_batch_hash")}
        known = {"scope": "offline_project_recipe_pair_plan_review", "schema_version": 1,
                 "document_id": document_id, "revision": expected_revision, "plan_id": plan_id, "name": name,
                 "record_hash": record_hash, "current_batch_hash": batch["batch_hash"]}
        if (identity != known or report["review_hash"] != cam.canonical_digest(known)
                or report["status"] != "recalculated" or report["units"] != "mm"
                or report["active_cam_operation"] is not False or report["machine_ready"] is not False
                or report["inter_operation_motions_generated"] is not False or summaries != batch["operations"]
                or len(paths) != 2 or len(summaries) != 2 or len(requests) != 2):
            raise WorkbenchError("INVALID_ORDERED_JOB_SOURCE", "两道复算不是当前指定的已核方案与整组快照。")
        handoff = {"document_id": document_id, "expected_revision": expected_revision, "draft_hash": batch["draft_hash"],
                   "operations": [request | {"recipe_hash": original["recipe_hash"]} |
                                  ({"region_hash": original["region_hash"]} if request["kind"] != "on_line" else {})
                                  for request, original in zip(requests, summaries, strict=True)]}
        self._require_project_pair_paths(raw, handoff)
        lanes = []
        for index, (path, original) in enumerate(zip(paths, summaries, strict=True)):
            scope = "offline_engraving_recipe_toolpath" if requests[index]["kind"] == "on_line" else "offline_engraving_region_toolpath"
            if (original["scope"] != scope or original["model_scope"] != toolpath_model.SCOPE
                    or original["units"] != "mm" or original["machine_ready"] is not False):
                raise WorkbenchError("INVALID_ORDERED_JOB_SOURCE", f"第 {index+1} 道的原独立离线范围未保留。")
            lanes.append(ordered_job_review.Lane(path, original["kind"], scope, original["model_hash"],
                                                original["s14_model_hash"], original["stock"], original["parameters"]))
        return ordered_job_review.Group(
            ordered_job_review.PAIR, plan_id, report["scope"], report["review_hash"],
            {"name": name, "record_hash": record_hash, "preset_hash": row["preset"]["preset_hash"],
             "current_batch_hash": report["current_batch_hash"]},
            tuple(lanes),
        )

    def _ordered_offline_job(self, planar_operation_id, plan_id, name, record_hash, source_order,
                             document_id, expected_revision):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        order = ordered_job_review.order_of(source_order)
        if not ordered_job_review.valid_id(planar_operation_id):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供真实已存二维工序 ID。")
        engraving_recipe_pair_preset.project_plan_name(name)
        self._require_project_recipe_pair_plan(drawing, plan_id, record_hash, name=name)
        if planar_operation_id == plan_id:
            raise WorkbenchError("INVALID_ORDERED_JOB_SOURCE", "两个来源不能使用同一记录身份。")
        sources = []
        for kind in order:
            try:
                source = (self._ordered_job_planar(planar_operation_id, document_id, expected_revision)
                          if kind == ordered_job_review.PLANAR else
                          self._ordered_job_pair(plan_id, name, record_hash, document_id, expected_revision))
            except WorkbenchError as error:
                label = planar_operation_id if kind == ordered_job_review.PLANAR else plan_id
                raise WorkbenchError(error.code, f"来源 {kind} {label!r}：{error}") from error
            except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
                raise WorkbenchError("INVALID_ORDERED_JOB_SOURCE", f"来源 {kind} 不含完整原工序和离线声明。") from error
            sources.append(source)
        report = ordered_job_review.build(document_id, expected_revision, sources)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "整组复核期间原工程已变化，不返回部分来源。")
        return report

    def inspect_ordered_offline_job(
        self, planar_operation_id: str, plan_id: str, name: str, record_hash: str, source_order: list[str],
        document_id: str, expected_revision: int,
    ) -> dict:
        """Review the full ordered group without combining its independent actions."""
        return self._ordered_offline_job(planar_operation_id, plan_id, name, record_hash, source_order,
                                         document_id, expected_revision).summary()

    def read_ordered_offline_job_steps(
        self, planar_operation_id: str, plan_id: str, name: str, record_hash: str, source_order: list[str],
        document_id: str, expected_revision: int, operation_id: str, review_hash: str, *, offset=0, limit=50,
    ) -> dict:
        """Read one original lane after revalidating all three and the ordered whole-review digest."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        ordered_job_review.guard_page(operation_id, review_hash, offset, limit)
        report = self._ordered_offline_job(planar_operation_id, plan_id, name, record_hash, source_order,
                                           document_id, expected_revision)
        page = report.page(operation_id, review_hash, offset, limit)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "动作页形成期间原工程已变化，不返回旧页。")
        return page

    def inspect_ordered_offline_job_eng_requirements(
        self, planar_operation_id: str, plan_id: str, name: str, record_hash: str, source_order: list[str],
        document_id: str, expected_revision: int, review_hash: str,
    ) -> dict:
        """Describe missing evidence for three real lanes, not a writable CAM or ENG selection."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if not ordered_job_review.valid_digest(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供当前 S14 三道顺序复核的完整摘要。")
        frozen = self._ordered_offline_job(planar_operation_id, plan_id, name, record_hash, source_order,
                                           document_id, expected_revision)
        result = eng_write_preflight.describe_ordered_job(document_id, expected_revision, review_hash, frozen)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "三道证据诊断期间原工程已变化，不返回旧报告。")
        return result

    def inspect_project_split_convex_recipe_pair_eng_requirements(
        self, plan_id: str, name: str, record_hash: str, document_id: str, expected_revision: int, review_hash: str,
    ) -> dict:
        """Locate actual v19 evidence and export prerequisites without accessing a reference or writer."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if not engraving_recipe_pair_preset.valid_record_hash(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须使用当前 S21 斜凸双道已核方案的复算摘要。")
        try:
            frozen = self._project_split_convex_recipe_pair_plan_snapshot(
                plan_id, name, record_hash, document_id, expected_revision,
            )
            # This verifies both whole models, not only the selected page.
            checked = self._page_project_split_convex_recipe_pair_plan(frozen, 0, 0, 1, review_hash)
        except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError, RecursionError) as error:
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "斜凸双道的原动作或完整复算证据不符。") from error
        result = eng_write_preflight.describe_split_convex_recipe_pair(document_id, expected_revision, review_hash,
                                                                      frozen, checked)
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return result

    def inspect_relief_process_rough_ball_finish_eng_requirements(
        self, operation_id: str, source_plan_hash: str, preview_plan_hash: str,
        document_id: str, expected_revision: int,
    ) -> dict:
        """Report why this confirmed independent v20 review is not a controller program."""
        return self._rough_ball_eng_requirements(operation_id, source_plan_hash, preview_plan_hash,
                                                 document_id, expected_revision)

    def _rough_ball_eng_requirements(self, operation_id, source_plan_hash, preview_plan_hash,
                                     document_id, expected_revision, *, reviewed=None):
        """An in-process saved window may reuse its exact already calculated group."""
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._require_relief_hash(source_plan_hash)
        self._require_relief_hash(preview_plan_hash)
        if not eng_write_preflight.valid_id(operation_id):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供一个当前已存 v20 工序 ID。")
        found = [i for i, row in enumerate(drawing.cam_operations) if row.id == operation_id]
        if len(found) > 1:
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "工程记录身份重复，不能绑定唯一 v20 来源。")
        loc = eng_write_preflight.Location(operation_id, found[0] if found else None)
        try:
            _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                     expected_type=RoughBallReliefOperation)
            if info["stale"]:
                raise WorkbenchError("STALE_OPERATION", "v20 平底粗与球刀精已过期，不能核对写出缺项。")
            saved = (reviewed if reviewed is not None else
                     self._read_saved_rough_ball_relief(operation_id, document_id, expected_revision))
            if (type(saved) is not relief_job.SavedRoughBallReliefSnapshot
                    or saved.scope != relief_job.ROUGH_BALL_SAVED_SCOPE or saved.operation_id != operation.id
                    or type(saved.preview) is not relief_rough_ball.RoughBallReview
                    or saved.plan_hash != source_plan_hash or saved.preview.plan_hash != preview_plan_hash
                    or saved.plan_hash != relief_job.saved_plan_identity(operation, preview_plan_hash, saved.scope)):
                raise WorkbenchError("PREVIEW_MISMATCH", "须提供同一当前已存 v20 的组摘要和实际复算摘要；不接受试算或刷新候选。")
            result = eng_write_preflight.describe_saved_rough_ball(document_id, expected_revision, loc.operation_index,
                                                                  saved, grid, info["parameters"])
        except eng_write_preflight.EngPreflightError:
            raise
        except WorkbenchError as error:
            raise eng_write_preflight.EngPreflightError(error.code, str(error), loc) from error
        except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError, RecursionError) as error:
            raise eng_write_preflight.EngPreflightError("INVALID_ENG_PREFLIGHT_SOURCE",
                                                       "未能完整读取原 v20 来源。", loc) from error
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "v20 缺项核对期间原工程已变化，不返回部分报告。")
        return result

    def _eng_write_preflight(self, operation_ids: list[str], document_id: str,
                              expected_revision: int) -> eng_write_preflight.Snapshot:
        doc = self._write_guard(document_id, expected_revision)
        wanted = eng_write_preflight.selection(operation_ids)
        ordered = [(i, op) for i, op in enumerate(doc.drawing.cam_operations) if op.id in wanted]
        found = {op.id for _, op in ordered}
        for key in operation_ids:
            if key not in found:
                raise eng_write_preflight.EngPreflightError("UNKNOWN_OPERATION", "已选工序不存在，整次拒绝。",
                                                           eng_write_preflight.Location(key, None))
        if len(ordered) != len(found):
            raise WorkbenchError("INVALID_ENG_PREFLIGHT_SOURCE", "工程工序 ID 重复，不能分配唯一来源位置。")

        def sources():
            for index, op in ordered:
                location = eng_write_preflight.Location(op.id, index)
                try:
                    if isinstance(op, CamOperation):
                        # Use the actual singleton S14 model; never unify
                        # work frames or give the whole selection a tool ID.
                        model, context = self._offline_toolpath_model([op.id], document_id, expected_revision)
                        row, = model.operations
                        yield eng_write_preflight.planar(index, op.id, row, context,
                                                        json.loads(op.machining_setup_json), json.loads(op.settings_json))
                    elif isinstance(op, LReliefOperation):
                        raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "已存 L 形浮雕仅供专用离线复核，不用于 ENG 核对。")
                    elif isinstance(op, KeepoutReliefOperation):
                        raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "已存矩形保留框仅供专用离线复核，不用于 ENG 核对。")
                    elif isinstance(op, (TwoToolReliefOperation, RoughBallReliefOperation)):
                        raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "双刀条目仅供离线复核，不是设备路径来源。")
                    elif isinstance(op, ReliefOperation):
                        saved = self._read_saved_relief_snapshot(op.id, document_id, expected_revision)
                        yield eng_write_preflight.relief(index, op.id, saved)
                    else:
                        raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "此工序不是 S14 或已保存的 S20 浮雕。")
                except eng_write_preflight.EngPreflightError:
                    raise
                except WorkbenchError as error:
                    raise eng_write_preflight.EngPreflightError(error.code, str(error), location) from error
                except (TypeError, ValueError, AttributeError, KeyError, OverflowError) as error:
                    raise eng_write_preflight.EngPreflightError(
                        "INVALID_ENG_PREFLIGHT_SOURCE", "工序不包含可核的原生路径和声明设置。", location) from error

        report = eng_write_preflight.build(document_id, expected_revision, sources())
        self._write_guard(document_id, expected_revision)
        return report

    def inspect_eng_write_preflight(self, operation_ids: list[str], document_id: str, expected_revision: int) -> dict:
        """Report unresolved ENG write requirements. Cannot write or approve a machine program."""
        return self._eng_write_preflight(operation_ids, document_id, expected_revision).summary()

    def read_eng_write_preflight_steps(self, operation_ids: list[str], operation_id: str, preflight_hash: str,
                                       document_id: str, expected_revision: int, *, offset=0, limit=50) -> dict:
        self._write_guard(document_id, expected_revision)
        if (not eng_write_preflight.valid_id(operation_id)
                or type(preflight_hash) is not str or len(preflight_hash) != 64
                or any(c not in "0123456789abcdef" for c in preflight_hash)
                or type(offset) is not int or not 0 <= offset <= eng_write_preflight.MAX_ACTIONS
                or type(limit) is not int or not 1 <= limit <= eng_write_preflight.MAX_PAGE):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定有效工序、预检摘要和每页动作数（1 至 100）。")
        snapshot = self._eng_write_preflight(operation_ids, document_id, expected_revision)
        if snapshot.preflight_hash != preflight_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "工序选区、工程版本或来源已变化，请重新读预检摘要。")
        return snapshot.page(operation_id, offset, limit)

    def _eng_comparison(self, path: Path | str, spec: dict, document_id: str, expected_revision: int,
                        *, workspace: Path) -> eng_reference_compare.Snapshot:
        doc = self._write_guard(document_id, expected_revision)
        configuration = eng_reference_compare.parameters(spec)
        if any(isinstance(row, (TwoToolReliefOperation, RoughBallReliefOperation)) and row.id in configuration.operation_ids
               for row in doc.drawing.cam_operations):
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "双刀离线复核项不是原设备对照的路径来源。")
        reference = eng_reference_compare.read_reference(workspace, path)
        source = self._eng_write_preflight(configuration.operation_ids, document_id, expected_revision)
        comparison = eng_reference_compare.build(reference, source, configuration)
        self._write_guard(document_id, expected_revision)
        return comparison

    def compare_eng_reference(self, path: Path | str, spec: dict, document_id: str, expected_revision: int,
                              *, workspace: Path) -> dict:
        """Only read explicitly ordered S15 reference and saved path observations."""
        return self._eng_comparison(path, spec, document_id, expected_revision, workspace=workspace).summary()

    def read_eng_comparison_rows(self, path: Path | str, spec: dict, comparison_hash: str,
                                 document_id: str, expected_revision: int, *, workspace: Path,
                                 offset: int = 0, limit: int = 50) -> dict:
        self._write_guard(document_id, expected_revision)
        if (not eng_reference_compare.hash_value(comparison_hash)
                or type(offset) is not int or not 0 <= offset <= eng_reference_compare.MAX_ROWS
                or type(limit) is not int or not 1 <= limit <= eng_reference_compare.MAX_PAGE):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定有效比较摘要、行偏移和每页行数（1 至 100）。")
        comparison = self._eng_comparison(path, spec, document_id, expected_revision, workspace=workspace)
        if comparison.comparison_hash != comparison_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "参考文件、工序/工程或明确映射已变化，请重新读取摘要。")
        return comparison.page(offset, limit)

    def _project_r12_trace_eng_comparison_snapshot(
        self, path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash, *,
        workspace, view_current=None,
    ) -> eng_reference_compare.Snapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing

        def current():
            r12_trace_plan._current(self, doc, drawing, expected_revision)
            if view_current is not None:
                if not view_current():
                    raise WorkbenchError("STALE_R12_TRACE_COMPARE_VIEW", "原序对照窗口、选择或明确映射已变化。")
                r12_trace_plan._current(self, doc, drawing, expected_revision)

        current()
        if not eng_reference_compare.hash_value(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供当前原序沿线声明的完整复算摘要。")
        mapping = eng_reference_compare.parameters(spec)
        try:
            operation, report, record, identity, digest = r12_trace_plan._recalculated_snapshot(
                self, doc, drawing, plan_id, name, record_hash, expected_revision, review_hash,
            )
            source = eng_reference_compare.bind_r12_trace_source(operation, report, record, identity, digest, mapping)
        except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError, RecursionError) as error:
            raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", "未能完整核对当前原序沿线原件及动作。") from error
        current()
        reference = eng_reference_compare.read_reference(workspace, path)
        current()
        comparison = eng_reference_compare.build_r12_trace(reference, source, mapping)
        current()
        return comparison

    def _project_r12_trace_eng_comparison(
        self, path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash, *,
        workspace, pagination=None,
    ) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        comparison = self._project_r12_trace_eng_comparison_snapshot(
            path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash, workspace=workspace,
        )
        if pagination is None:
            response = comparison.summary()
        else:
            comparison_hash, offset, limit = pagination
            if comparison.comparison_hash != comparison_hash:
                raise WorkbenchError("PREVIEW_MISMATCH", "参考文件、原序沿线复算或明确映射已变化，请重新比较。")
            response = comparison.page(offset, limit)
        comparison.assert_current()
        r12_trace_plan._current(self, doc, drawing, expected_revision)
        return response

    def compare_eng_reference_to_project_r12_trace_plan(
        self, path: Path | str, spec: dict, plan_id: str, name: str, record_hash: str, document_id: str,
        expected_revision: int, review_hash: str, *, workspace: Path,
    ) -> dict:
        """Compare explicit reference slices to the current named R12 trace, without writing."""
        return self._project_r12_trace_eng_comparison(
            path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash, workspace=workspace,
        )

    def read_project_r12_trace_eng_comparison_rows(
        self, path: Path | str, spec: dict, plan_id: str, name: str, record_hash: str, document_id: str,
        expected_revision: int, review_hash: str, comparison_hash: str, *, workspace: Path,
        offset: int = 0, limit: int = 50,
    ) -> dict:
        """Page the exact named comparison only after recomputing its source and re-reading the reference."""
        if (not eng_reference_compare.hash_value(comparison_hash)
                or type(offset) is not int or not 0 <= offset <= eng_reference_compare.MAX_ROWS
                or type(limit) is not int or not 1 <= limit <= eng_reference_compare.MAX_PAGE):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供原序沿线比较摘要、合法行偏移和每页 1 至 100 行。")
        return self._project_r12_trace_eng_comparison(
            path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash,
            workspace=workspace, pagination=(comparison_hash, offset, limit),
        )

    def _ordered_job_eng_comparison(
        self, path, spec, planar_operation_id, plan_id, name, record_hash, source_order,
        document_id, expected_revision, review_hash, *, workspace,
    ) -> eng_reference_compare.Snapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if not eng_reference_compare.hash_value(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须使用当前 S14 三道顺序复核摘要。")
        configuration = eng_reference_compare.ordered_parameters(spec)
        frozen = self._ordered_offline_job(planar_operation_id, plan_id, name, record_hash, source_order,
                                           document_id, expected_revision)
        source = eng_reference_compare.bind_ordered_source(
            frozen, configuration, document_id, expected_revision, review_hash,
        )
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "对照原工序期间原工程已变化。")
        reference = eng_reference_compare.read_reference(workspace, path)
        result = eng_reference_compare.build_ordered(reference, source, configuration)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "对照期间原工程已变化，不返回任何结果。")
        result.assert_current()
        return result

    def compare_eng_reference_to_ordered_job(
        self, path: Path | str, spec: dict, planar_operation_id: str, plan_id: str, name: str, record_hash: str,
        source_order: list[str], document_id: str, expected_revision: int, review_hash: str, *, workspace: Path,
    ) -> dict:
        """Compare only explicitly chosen supported records to the three original neutral lanes."""
        comparison = self._ordered_job_eng_comparison(
            path, spec, planar_operation_id, plan_id, name, record_hash, source_order,
            document_id, expected_revision, review_hash, workspace=workspace,
        )
        return comparison.summary()

    def read_ordered_job_eng_comparison_rows(
        self, path: Path | str, spec: dict, planar_operation_id: str, plan_id: str, name: str, record_hash: str,
        source_order: list[str], document_id: str, expected_revision: int, review_hash: str, comparison_hash: str,
        *, workspace: Path, offset: int = 0, limit: int = 50,
    ) -> dict:
        """Page the exact complete comparison without reusing prior identities or results."""
        if (not eng_reference_compare.hash_value(comparison_hash)
                or type(offset) is not int or not 0 <= offset <= eng_reference_compare.MAX_ROWS
                or type(limit) is not int or not 1 <= limit <= eng_reference_compare.MAX_PAGE):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定三道比较摘要、合法行偏移和每页 1 至 100 行。")
        comparison = self._ordered_job_eng_comparison(
            path, spec, planar_operation_id, plan_id, name, record_hash, source_order,
            document_id, expected_revision, review_hash, workspace=workspace,
        )
        if comparison.comparison_hash != comparison_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "参考文件、原三道顺序或明确映射已变化，请重新读取摘要。")
        return comparison.page(offset, limit)

    def _split_convex_recipe_pair_eng_comparison(
        self, path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash, *, workspace,
    ) -> eng_reference_compare.Snapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if not eng_reference_compare.hash_value(review_hash):
            raise WorkbenchError("INVALID_ARGUMENT", "须使用当前 S21 斜凸双道已核方案的复算摘要。")
        configuration = eng_reference_compare.split_convex_parameters(spec)
        try:
            frozen = self._project_split_convex_recipe_pair_plan_snapshot(
                plan_id, name, record_hash, document_id, expected_revision,
            )
            # This existing S21 verifier checks both whole typed models, even
            # though we request just one row. The reference is still unopened.
            checked = self._page_project_split_convex_recipe_pair_plan(frozen, 0, 0, 1, review_hash)
            source = eng_reference_compare.bind_split_convex_source(
                frozen, checked, configuration, document_id, expected_revision, review_hash,
            )
        except (AttributeError, KeyError, IndexError, ValueError, TypeError, OverflowError, RecursionError) as error:
            raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", "斜凸双道的原动作或复算出处不完整。") from error
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        reference = eng_reference_compare.read_reference(workspace, path)
        result = eng_reference_compare.build_split_convex(reference, source, configuration)
        result.assert_current()
        self._split_convex_pair_plan_current(doc, drawing, document_id, expected_revision)
        return result

    def compare_eng_reference_to_split_convex_recipe_pair(
        self, path: Path | str, spec: dict, plan_id: str, name: str, record_hash: str, document_id: str,
        expected_revision: int, review_hash: str, *, workspace: Path,
    ) -> dict:
        """Read-only comparison of two disjoint slices against current confirmed v19 geometry."""
        return self._split_convex_recipe_pair_eng_comparison(
            path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash, workspace=workspace,
        ).summary()

    def read_split_convex_recipe_pair_eng_comparison_rows(
        self, path: Path | str, spec: dict, plan_id: str, name: str, record_hash: str, document_id: str,
        expected_revision: int, review_hash: str, comparison_hash: str, *, workspace: Path, offset: int = 0, limit: int = 50,
    ) -> dict:
        """Read only rows of a revalidated current v19 source and unchanged reference and mapping."""
        if (not eng_reference_compare.hash_value(comparison_hash)
                or type(offset) is not int or not 0 <= offset <= eng_reference_compare.MAX_ROWS
                or type(limit) is not int or not 1 <= limit <= eng_reference_compare.MAX_PAGE):
            raise WorkbenchError("INVALID_ARGUMENT", "请指定斜凸双道比较摘要、合法行偏移和每页 1 至 100 行。")
        comparison = self._split_convex_recipe_pair_eng_comparison(
            path, spec, plan_id, name, record_hash, document_id, expected_revision, review_hash, workspace=workspace,
        )
        if comparison.comparison_hash != comparison_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "参考文件、已核双道复算或明确映射已变化，请重新读取摘要。")
        return comparison.page(offset, limit)

    def _rough_ball_relief_eng_comparison(
        self, path, spec, operation_id, source_plan_hash, preview_plan_hash, document_id, expected_revision, *, workspace, reviewed=None,
    ) -> eng_reference_compare.Snapshot:
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        self._require_relief_hash(source_plan_hash)
        self._require_relief_hash(preview_plan_hash)
        if not eng_write_preflight.valid_id(operation_id):
            raise WorkbenchError("INVALID_ARGUMENT", "须明确提供当前已存混刀工序 ID。")
        mapping = eng_reference_compare.rough_ball_parameters(spec)
        found = [i for i, item in enumerate(drawing.cam_operations) if item.id == operation_id]
        if len(found) > 1:
            raise WorkbenchError("INVALID_ENG_COMPARE_SOURCE", "工程工序身份重复，不能绑定已存混刀组。")
        _, operation, grid, info = self._saved_relief_operation(operation_id, document_id, expected_revision,
                                                                 expected_type=RoughBallReliefOperation)
        if info["stale"]:
            raise WorkbenchError("STALE_OPERATION", "平底粗与球刀精复核项已过期，不能对照参考。")
        # A saved desktop view may reuse its exact frozen group; it still
        # passes the same native ownership, hashes and complete source verifier.
        saved = (reviewed if reviewed is not None else
                 self._read_saved_rough_ball_relief(operation_id, document_id, expected_revision))
        source = eng_reference_compare.bind_rough_ball_source(
            saved, operation, found[0], grid, info["parameters"], mapping, document_id, expected_revision,
            source_plan_hash, preview_plan_hash,
        )
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "原工程已变化，不打开参考文件。")
        reference = eng_reference_compare.read_reference(workspace, path)
        result = eng_reference_compare.build_rough_ball(reference, source, mapping)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "混刀参考对照期间原工程已变化，不返回部分报告。")
        return result

    def compare_eng_reference_to_relief_process_rough_ball_finish(
        self, path: Path | str, spec: dict, operation_id: str, source_plan_hash: str, preview_plan_hash: str,
        document_id: str, expected_revision: int, *, workspace: Path,
    ) -> dict:
        """Read-only selected reference records vs two current native-v20 action intervals."""
        return self._rough_ball_relief_eng_comparison(
            path, spec, operation_id, source_plan_hash, preview_plan_hash, document_id, expected_revision,
            workspace=workspace,
        ).summary()

    def read_rough_ball_relief_eng_comparison_rows(
        self, path: Path | str, spec: dict, operation_id: str, source_plan_hash: str, preview_plan_hash: str,
        document_id: str, expected_revision: int, comparison_hash: str, *, workspace: Path,
        offset: int = 0, limit: int = 50,
    ) -> dict:
        """Read original rows only after revalidating the native two phases, mapping and reference."""
        if (not eng_reference_compare.hash_value(comparison_hash)
                or type(offset) is not int or not 0 <= offset <= eng_reference_compare.MAX_ROWS
                or type(limit) is not int or not 1 <= limit <= eng_reference_compare.MAX_PAGE):
            raise WorkbenchError("INVALID_ARGUMENT", "须提供混刀参考对照摘要、合法行偏移和每页 1 至 100 行。")
        comparison = self._rough_ball_relief_eng_comparison(
            path, spec, operation_id, source_plan_hash, preview_plan_hash, document_id, expected_revision,
            workspace=workspace,
        )
        if comparison.comparison_hash != comparison_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "参考文件、两相原动作或明确映射已变化，请重新读取摘要。")
        return comparison.page(offset, limit)

    def cam_check_setup(self, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        operations = doc.drawing.cam_operations
        if len(operations) > MAX_SAVED_CAM_OPERATIONS:
            raise WorkbenchError("TOO_COMPLEX", "无法完整核查超过 100 道预览工序。")
        fields = (
            ("work_origin_mm", "WORK_ORIGIN_MISMATCH"),
            ("stock_bounds_mm", "STOCK_BOUNDS_MISMATCH"),
            ("safety_z_mm", "VIRTUAL_SAFETY_Z_MISMATCH"),
        )
        index = {e.id: e for e in doc.drawing.entities} if operations else {}
        entries = []
        roles = dict(doc.drawing.contour_roles)
        grids = {grid.id: grid for grid in doc.drawing.height_grids}
        grid_sources = {}
        reference = reference_id = None
        for operation in operations:
            if isinstance(operation, ReliefOperation):
                info, _ = self._relief_entry(doc, operation, grids=grids, sources=grid_sources)
                entries.append({"operation_id": operation.id, "kind": info["kind"], "mode": info["kind"],
                                "setup": None, "mismatch_codes": [], "warning_codes": [],
                                **{key: info[key] for key in ("enabled", "stale", "stale_reasons", "dependency_status")}})
                continue
            info, _ = self._cam_entry(doc, operation, index=index, roles=roles)
            parameters = info["parameters"]
            setup = {key: parameters[key] for key, _ in fields}
            setup["tool_diameter_mm"] = parameters["tool_diameter_mm"]
            if reference is None:
                reference, reference_id = setup, operation.id
            # Compare stored millimetres without merging frames or generating a path.
            mismatch_codes = [code for key, code in fields if setup[key] != reference[key]]
            warning_codes = (["TOOL_DIAMETER_DIFFERS"]
                             if setup["tool_diameter_mm"] != reference["tool_diameter_mm"] else [])
            entries.append({"operation_id": operation.id, "kind": relief_job.PLANAR, "mode": parameters["mode"],
                            "setup": setup, "mismatch_codes": mismatch_codes, "warning_codes": warning_codes,
                            **{key: info[key] for key in ("enabled", "stale", "stale_reasons", "dependency_status")}})

        # Fixed order, independent of which operation first exhibits an issue.
        blockers = []
        if not entries:
            blockers.append("NO_SAVED_OPERATIONS")
        if any(row["stale"] for row in entries):
            blockers.append("STALE_OPERATION")
        if any(not row["enabled"] for row in entries):
            blockers.append("DISABLED_OPERATION")
        if any(row["dependency_status"] == "unknown" for row in entries):
            blockers.append("UNKNOWN_OPERATION_DEPENDENCIES")
        if any(row["kind"] != relief_job.PLANAR for row in entries):
            blockers.append("UNSUPPORTED_OPERATION_TYPE")
        blockers.extend(code for _, code in fields if any(code in row["mismatch_codes"] for row in entries))
        warnings = ["TOOL_DIAMETER_DIFFERS"] if any(row["warning_codes"] for row in entries) else []
        return {"scope": "offline_setup_check_only", "document_id": doc.id, "revision": doc.revision,
                "reference_operation_id": reference_id,
                "operation_count": len(entries), "operations": entries, "ready_for_offline_review": not blockers,
                "blocker_codes": blockers, "warning_codes": warnings}

    def cam_reorder(self, operation_ids: list[str], *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        previous = doc.drawing.cam_operations
        by_id = {item.id: item for item in previous}
        if (not isinstance(operation_ids, list) or len(operation_ids) != len(previous)
                or any(not isinstance(identifier, str) for identifier in operation_ids)
                or set(operation_ids) != by_id.keys()):
            raise WorkbenchError("INVALID_OPERATION_ORDER", "排序必须包含当前工程的全部工序 ID，各恰好一次。")
        ordered = tuple(by_id[identifier] for identifier in operation_ids)
        changed = ordered != previous
        if changed:
            doc.edit(replace(doc.drawing, cam_operations=ordered))
            self._changed()
        return {"revision": doc.revision, "operation_ids": list(operation_ids), "changed": changed}

    def cam_set_enabled(self, operation_id: str, enabled: bool, *,
                        document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if type(operation_id) is not str or not operation_id or type(enabled) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "请输入完整工序 ID 以及明确的启用布尔值。")
        rows = doc.drawing.cam_operations
        old = next((operation for operation in rows if operation.id == operation_id), None)
        if old is None:
            raise WorkbenchError("UNKNOWN_OPERATION", "找不到加工预览工序。")
        changed = old.enabled != enabled
        if changed:
            doc.edit(replace(doc.drawing, cam_operations=tuple(
                replace(row, enabled=enabled) if row.id == operation_id else row for row in rows)))
            self._changed()
        return {"operation_id": operation_id, "revision": doc.revision, "changed": changed, "enabled": enabled}

    def cam_delete(self, operation_id: str, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if not isinstance(operation_id, str) or not operation_id:
            raise WorkbenchError("INVALID_ARGUMENT", "删除工序需要完整的工序 ID。")
        previous = doc.drawing.cam_operations
        remaining = tuple(operation for operation in previous if operation.id != operation_id)
        if len(remaining) == len(previous):
            raise WorkbenchError("UNKNOWN_OPERATION", "找不到加工预览工序。")
        doc.edit(replace(doc.drawing, cam_operations=remaining))
        self._changed()
        return {"revision": doc.revision, "operation_id": operation_id, "deleted": True}

    def _cam_refresh(self, operation_id: str, document_id: str, expected_revision: int):
        doc = self._write_guard(document_id, expected_revision)
        drawing = doc.drawing
        if not isinstance(operation_id, str) or not operation_id:
            raise WorkbenchError("INVALID_ARGUMENT", "重算工序需要完整的工序 ID。")
        operation = next((entry for entry in drawing.cam_operations if entry.id == operation_id), None)
        if operation is None:
            raise WorkbenchError("UNKNOWN_OPERATION", "找不到加工预览工序。")
        if not isinstance(operation, CamOperation):
            raise WorkbenchError("UNSUPPORTED_OPERATION_TYPE", "请使用浮雕工序的重算入口。")
        info, entities = self._cam_entry(doc, operation)
        if not info["enabled"]:
            raise WorkbenchError("DISABLED_OPERATION", "工序已停用；请先明确重新启用再重算。")
        if len(entities) != len(operation.entity_ids):
            raise WorkbenchError("MISSING_OPERATION_GEOMETRY", "原工序引用的对象已删除，不能以其他对象替代。")
        parameters = info["parameters"]
        self._require_nested_roles(doc, parameters.get("mode"), entities, parameters.get("window_ids"))
        self._require_unignored_cam_sources(doc, operation.entity_ids)
        if operation.machining_setup_json is not None:
            machining_setup.check_geometry(json.loads(operation.machining_setup_json), entities)
        preview = cam.preview(entities, parameters, drawing=drawing)
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "重算期间工程已变化，请重新读取工序。")
        source_hash = cam.geometry_fingerprint(entities)
        dependency_hash = self._cam_dependency_hash(doc, operation)
        refresh_hash = cam.canonical_digest({
            "action": "refresh_saved_cam", "operation_id": operation.id,
            "document_id": document_id, "revision": expected_revision,
            "source_hash": source_hash, "dependency_hash": dependency_hash, "preview": preview,
        })
        if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not drawing:
            raise WorkbenchError("STALE_DOCUMENT", "重算期间工程已变化，请重新读取工序。")
        return doc, operation, source_hash, dependency_hash, {
            **info, "document_id": document_id, "revision": expected_revision,
            "refresh_hash": refresh_hash, "preview": preview,
        }

    def cam_refresh_preview(self, operation_id: str, *, document_id: str, expected_revision: int) -> dict:
        return self._cam_refresh(operation_id, document_id, expected_revision)[4]

    def cam_refresh_commit(self, operation_id: str, *, document_id: str, expected_revision: int,
                           refresh_hash: str) -> dict:
        if not isinstance(refresh_hash, str) or len(refresh_hash) != 64:
            raise WorkbenchError("INVALID_ARGUMENT", "需要当前重算预览的哈希。")
        doc, operation, source_hash, dependency_hash, result = self._cam_refresh(operation_id, document_id, expected_revision)
        if json.loads(operation.settings_json).get("mode") in JOB_REVIEW:
            raise WorkbenchError("DESKTOP_CONFIRMATION_REQUIRED", "请从工艺树预览、复核工序重算。")
        if result["refresh_hash"] != refresh_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "工序或重算预览已变化，请重新计算。")
        if (self._write_guard(document_id, expected_revision) is not doc
                or not any(item is operation for item in doc.drawing.cam_operations)):
            raise WorkbenchError("STALE_DOCUMENT", "确认重算期间原工程或工序已变化。")
        revision = expected_revision
        changed = operation.source_hash != source_hash or operation.dependency_hash != dependency_hash
        if changed:
            # The original plan and request ID still identify its creation for replay.
            refreshed = replace(operation, source_hash=source_hash, dependency_hash=dependency_hash)
            operations = tuple(refreshed if item.id == operation.id else item for item in doc.drawing.cam_operations)
            doc.edit(replace(doc.drawing, cam_operations=operations))
            revision = doc.revision
            self._changed()
        return {"operation_id": operation.id, "revision": revision, "changed": changed}

    def cam_get(self, document_id: str, operation_id: str) -> dict:
        doc = self._check(document_id)
        for operation in doc.drawing.cam_operations:
            if operation.id == operation_id:
                if isinstance(operation, ReliefOperation):
                    info, _ = self._relief_entry(doc, operation)
                    return {**info, "revision": doc.revision, "preview": None}
                info, entities = self._cam_entry(doc, operation)
                reviewable = info["enabled"] and not info["stale"] and info["dependency_status"] == "current"
                result = cam.preview(entities, info["parameters"], drawing=doc.drawing) if reviewable else None
                return {**info, "revision": doc.revision, "preview": result}
        raise WorkbenchError("UNKNOWN_OPERATION", "找不到加工预览工序。")

    def join_contours(self, entity_ids: list[str], tolerance_mm=0.01, *, document_id: str, expected_revision: int,
                      preview: bool = False, allow_close: bool = True) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if type(allow_close) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "允许拼接闭合需要布尔值。")
        selected = self._entities(doc, entity_ids)
        self._require_editable(doc, selected)
        roles = dict(doc.drawing.contour_roles)
        # The composite retains the first input ID, so all inputs must have
        # the same explicit role (or all be unassigned). Neither inherit
        # from the first input nor silently drop the other inputs' intent.
        if len({roles.get(item.id) for item in selected}) > 1:
            raise WorkbenchError("ROLE_CONFLICT", "待拼接原件的加工角色不一致（含未分配）。"
                                 "请先为全部原件指定同一角色，或清除所选原件的角色。")

        def join():
            tolerance = number(tolerance_mm)
            if tolerance < 0:
                raise ValueError("拼接容差不能小于零。")
            return contours.join_paths([item.geometry for item in selected], tolerance)

        joined = self._calculate(join)
        if joined.closed and not allow_close:
            raise WorkbenchError("CLOSE_NOT_APPROVED", "该拼接会形成闭合轮廓，请明确启用允许闭合再预览。")
        return self._edit_paths(doc, [(selected[0], (joined,)), *((item, ()) for item in selected[1:])],
                                preview=preview)

    def _edit_one_path(self, entity_id: str, make_pieces, *, document_id: str, expected_revision: int,
                       preview: bool, preserve_fragment_exclusion: bool = False) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        items = self._entities(doc, [entity_id])
        self._require_editable(doc, items)
        item = items[0]
        pieces = self._calculate(lambda: make_pieces(item.geometry))
        return self._edit_paths(doc, [(item, pieces)], preview=preview,
                                preserve_fragment_exclusion=preserve_fragment_exclusion)

    def close_contour(self, entity_id: str, *, document_id: str, expected_revision: int, preview=False) -> dict:
        return self._edit_one_path(entity_id, lambda geometry: (contours.close_path(geometry),),
                                   document_id=document_id, expected_revision=expected_revision, preview=preview)

    def edit_entity_geometry(self, entity_id: str, geometry: dict, *, document_id: str, expected_revision: int,
                             preview: bool = True) -> dict:
        """Edit only numeric geometry, preserving ID, style, sources and group membership."""
        def edited(old):
            shape = replacement_geometry(old, geometry)
            geometry_review.require_new_shape(shape)
            return (shape,)
        return self._edit_one_path(entity_id, edited,
                                   document_id=document_id, expected_revision=expected_revision, preview=preview)

    def review_design_region(self, entity_ids: list[str], selection_epoch: int, *, document_id: str,
                             expected_revision: int, operation=None, subject_ids=None) -> dict:
        """Inspect current selected boundaries or a Boolean result; neither prepares nor consumes a ticket."""
        from . import region_topology
        doc = self._write_guard(document_id, expected_revision)
        base = doc.drawing
        if (type(entity_ids) is not list or not 1 <= len(entity_ids) <= region_topology.MAX_RINGS
                or any(type(i) is not str or not i or len(i) > 128 for i in entity_ids)
                or len(set(entity_ids)) != len(entity_ids)):
            raise WorkbenchError("INVALID_ARGUMENT", "需要不重复、有序的 1 至 32 个轮廓 ID。")
        def current():
            return (self.document is doc and doc.drawing is base and doc.revision == expected_revision
                    and doc.selection == tuple(entity_ids) and type(selection_epoch) is int
                    and doc.selection_epoch == selection_epoch)
        if not current():
            raise WorkbenchError("STALE_SELECTION", "工程或有序选区已变化，请重新选取。")
        items = self._entities(doc, entity_ids)
        visible = {l.name.casefold() for l in base.layers if l.visible}
        if any(e.layer.casefold() not in visible for e in items):
            raise WorkbenchError("INVALID_ARGUMENT", "不能以隐藏边界代替可见选区。")
        if (operation is None) != (subject_ids is None):
            raise WorkbenchError("INVALID_ARGUMENT", "要核对布尔结果，须同时给出方式和主体。")
        result = self._calculate(lambda: region_topology.inspect(items) if operation is None else
                                 region_topology.boolean_review(items, subject_ids, operation)[0])
        if not current():
            raise WorkbenchError("STALE_SELECTION", "诊断期间工程、修订或选区已变化。")
        return {"document_id": doc.id, "revision": expected_revision, "selection_epoch": selection_epoch,
                "read_only": True, **result}

    def review_design_measurement(self, entity_ids: list[str], kind: str, anchors: list[str],
                                  selection_epoch: int, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        base = doc.drawing
        self._calculate(lambda: dimension_workflow.selection(base, doc, entity_ids, selection_epoch))
        items = self._entities(doc, entity_ids)
        if any(not self._find_layer(doc, e.layer).visible for e in items):
            raise WorkbenchError("LAYER_NOT_EDITABLE", "测量引用必须可见；锁定图层仅可只读测量。")
        if type(anchors) is not list:
            raise WorkbenchError("INVALID_ARGUMENT", "锚点须为有序列表。")
        report = self._calculate(lambda: dimension_workflow.dimension_measure.measure(items, kind, anchors))
        self._write_guard(document_id, expected_revision)
        self._calculate(lambda: dimension_workflow.selection(base, doc, entity_ids, selection_epoch))
        return {"document_id": doc.id, "revision": expected_revision, "selection_epoch": selection_epoch,
                "entity_ids": list(entity_ids), "measurement": report, "read_only": True, "changes_machining": False}

    def list_design_dimensions(self, document_id: str, expected_revision: int, *, offset: int = 0,
                               limit: int = 16) -> dict:
        """List live or dangling annotations, including ones with no surviving selected geometry."""
        doc = self._write_guard(document_id, expected_revision)
        base = doc.drawing
        result = self._calculate(lambda: dimension_workflow.review_page(base, offset, limit))
        if self.document is not doc or doc.drawing is not base or doc.revision != expected_revision:
            raise WorkbenchError("STALE_DOCUMENT", "工程已改变，请重新读取。")
        return {"document_id": document_id, "revision": expected_revision, "read_only": True, **result}

    def preview_design_dimension(self, entity_ids: list[str], action: str, specification: dict,
                                 selection_epoch: int, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        self._calculate(lambda: dimension_workflow.selection(doc.drawing, doc, entity_ids, selection_epoch,
                                                             allow_empty=action == "remove"))
        items = self._entities(doc, entity_ids)
        self._require_editable(doc, items)
        ticket = self._calculate(lambda: dimension_workflow.stage(doc, items, action, specification, selection_epoch))
        if not ticket.current(self.document):
            raise WorkbenchError("STALE_PREVIEW", "标注预览期间工程或选区已改变。")
        self._dimension_ticket = ticket
        return ticket.report()

    def _pending_design_dimension(self, token=None):
        ticket = self._dimension_ticket
        if ticket is None or not ticket.current(self.document) or (token is not None and token != ticket.token):
            raise WorkbenchError("STALE_PREVIEW", "请先针对当前工程和选区重新预览标注。")
        return ticket

    def review_design_dimension_preview(self):
        return self._pending_design_dimension().report()

    def review_design_dimension_drawing(self, token):
        return self._pending_design_dimension(token).staged

    def _drop_design_dimension(self, token):
        if self._dimension_ticket is not None and self._dimension_ticket.token == token:
            self._dimension_ticket = None

    def _confirm_design_dimension(self, token):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW", "需要在本机确认已展示的标注提案。")
        ticket = self._pending_design_dimension(token)
        self._drop_design_dimension(token)
        self.document.edit(ticket.staged)
        self._changed()
        return {**self.guard(), "entity_ids": list(ticket.ids), "dimension_id": ticket.dim_id}

    def preview_design_paint(self, entity_ids: list[str], action: str, specification: dict | None,
                             selection_epoch: int, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if (type(entity_ids) is not list or not 1 <= len(entity_ids) <= 32
                or any(type(k) is not str or not 1 <= len(k) <= 128 for k in entity_ids)
                or len(set(entity_ids)) != len(entity_ids) or action not in ("apply","clear","front","back")):
            raise WorkbenchError("INVALID_ARGUMENT", "需要明确的外观操作和 1 到 32 个不重复的选区成员。")
        items = self._entities(doc,entity_ids)
        self._require_editable(doc,items)
        t = self._calculate(lambda: design_paint_workflow.stage(doc,items,action,specification,selection_epoch))
        if not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW", "外观预览时工程或选区发生变化。")
        self._paint_ticket = t
        return t.report()

    def _pending_design_paint(self, token=None):
        t = self._paint_ticket
        if t is None or not t.current(self.document) or (token is not None and t.token != token):
            raise WorkbenchError("STALE_PREVIEW", "当前外观提案已失效，请重新预览。")
        return t

    def review_design_paint_preview(self):
        return self._pending_design_paint().report()

    def review_design_paint_drawing(self, token):
        return self._pending_design_paint(token).staged

    def _drop_design_paint(self, token):
        if self._paint_ticket is not None and self._paint_ticket.token == token:
            self._paint_ticket = None

    def _confirm_design_paint(self, token):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW", "请先在桌面核对该外观提案。")
        t = self._pending_design_paint(token)
        self._drop_design_paint(token)
        self.document.edit(t.staged)
        self._changed()
        return {**self.guard(), "entity_ids":list(t.results)}

    def preview_path_text(self, entity_ids: list[str], action: str, layout: dict | None, selection_epoch: int, *,
                          document_id: str, expected_revision: int) -> dict:
        """Preview only. An outline copy needs a separate, local rights acknowledgement."""
        doc = self._write_guard(document_id, expected_revision)
        if action not in ("bind", "outlines", "detach"):
            raise WorkbenchError("INVALID_ARGUMENT", "文字操作须为 bind、outlines 或 detach。")
        count = 2 if action == "bind" else 1
        if (type(entity_ids) is not list or len(entity_ids) != count
                or any(type(k) is not str or not 1 <= len(k) <= 128 for k in entity_ids)
                or len(set(entity_ids)) != count or (type(layout) is not dict if action == "bind" else layout is not None)):
            raise WorkbenchError("INVALID_ARGUMENT", "操作、有序对象 ID 数量或排版参数不匹配。")
        items = self._entities(doc, entity_ids)
        self._require_editable(doc, [items[0]])
        if action == "bind" and not self._find_layer(doc, items[1].layer).visible:
            raise WorkbenchError("LAYER_NOT_EDITABLE", "基线须可见；仅作引用时可以锁定。")
        t = self._calculate(lambda: path_text_workflow.stage(doc, items, action, layout, selection_epoch))
        self._verify_extent(e.geometry for e in t.staged.entities)
        if not t.current(self.document):
            raise WorkbenchError("STALE_PREVIEW", "试排期间工程或有序选区已改变。")
        self._path_text_ticket = t
        return t.report()

    def _pending_path_text(self, token=None):
        t = self._path_text_ticket
        if t is None or not t.current(self.document) or (token is not None and token != t.token):
            raise WorkbenchError("STALE_PREVIEW", "没有当前沿线排版提案，请重新预览。")
        return t

    def review_path_text_preview(self):
        return self._pending_path_text().report()

    def _drop_path_text(self, token):
        if self._path_text_ticket is not None and token == self._path_text_ticket.token:
            self._path_text_ticket = None

    def _confirm_path_text(self, token, *, outline_rights_confirmed=False):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW", "必须先在桌面复核当前排版预览。")
        t = self._pending_path_text(token)
        if t.action == "outlines" and outline_rights_confirmed is not True:
            raise WorkbenchError("FONT_RIGHTS_REQUIRED", "须在本机确认所用字体允许转出轮廓副本。")
        try:
            self._calculate(t.verify_display)
        except WorkbenchError:
            self._drop_path_text(token)
            raise
        if self._pending_path_text(token) is not t:
            raise WorkbenchError("STALE_PREVIEW", "排版提案已替换。")
        self._drop_path_text(token)
        self.document.edit(t.staged)
        self.document.selection = t.results
        self._changed()
        return {**self.guard(), "entity_ids": list(t.results)}

    def preview_editable_text(self, entity_ids: list[str], specification: dict, selection_epoch: int, *,
                              document_id: str, expected_revision: int, layer: str | None = None) -> dict:
        """Create on an explicit layer or edit one selected native object without changing its ID."""
        doc = self._write_guard(document_id, expected_revision)
        if (type(entity_ids) is not list or len(entity_ids) > 1 or
                any(type(k) is not str or not 1 <= len(k) <= 128 for k in entity_ids)):
            raise WorkbenchError("INVALID_ARGUMENT", "请传空列表新建，或单个已选文字对象 ID 编辑。")
        target = self._entities(doc, entity_ids)[0] if entity_ids else None
        if target is not None and layer is not None:
            raise WorkbenchError("INVALID_ARGUMENT", "编辑原文字请保留其图层，不传新图层。")
        selected_layer = self._target_layer(doc, target.layer if target is not None else ("0" if layer is None else layer))
        t = self._calculate(lambda: editable_text_workflow.stage(doc, target, specification, selection_epoch, selected_layer))
        self._verify_extent(e.geometry for e in t.staged.entities)
        if not t.current(self.document):
            raise WorkbenchError("STALE_DOCUMENT", "文字预览期间，工程或选区已经改变。")
        self._text_ticket = t
        return t.report()

    def _pending_editable_text(self, token=None):
        t = self._text_ticket
        if t is None or not t.current(self.document) or token is not None and token != t.token:
            raise WorkbenchError("STALE_PREVIEW", "没有当前有效的文字提案，请重新预览。")
        return t

    def review_editable_text_preview(self):
        return self._pending_editable_text().report()

    def _drop_editable_text(self, token):
        if self._text_ticket is not None and self._text_ticket.token == token:
            self._text_ticket = None

    def _confirm_editable_text(self, token):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW", "需要桌面复核当前文字提案。")
        t = self._pending_editable_text(token)
        # Recheck the actual local font choice before recording the reviewed layout.
        from .editable_text_display import font_report
        entity = next(e for e in t.staged.entities if e.id == t.results[0])
        evidence = self._calculate(lambda: font_report(entity.geometry))
        if evidence != json.loads(t.font_evidence_json):
            self._drop_editable_text(token)
            raise WorkbenchError("STALE_PREVIEW", "本机字体显示条件已变化，请重新核对文字。")
        if self._pending_editable_text(token) is not t:
            raise WorkbenchError("STALE_PREVIEW", "文字提案发生变化，请重新核对。")
        self._drop_editable_text(token)
        self.document.edit(t.staged)
        self.document.selection = t.results
        self._changed()
        return {**self.guard(), "entity_ids": list(t.results)}

    def preview_design_repair(self, entity_ids: list[str], specification: dict, selection_epoch: int, *,
                              document_id: str, expected_revision: int) -> dict:
        """Read-only trial. Ordered selection: boundaries first and target last; corners first/second."""
        doc = self._write_guard(document_id, expected_revision)
        if (type(entity_ids) is not list or not 1 <= len(entity_ids) <= 32 or
                any(type(i) is not str or not i or len(i)>128 for i in entity_ids) or
                len(set(entity_ids)) != len(entity_ids) or type(specification) is not dict):
            raise WorkbenchError("INVALID_ARGUMENT","需要不重复、按顺序的有限对象 ID 列表及修整参数。")
        items = self._entities(doc,entity_ids)
        mode = specification.get("operation")
        # A visible, locked boundary may be consulted, but never modified.
        layers = {l.name.casefold():l for l in doc.drawing.layers}
        if any(not layers[e.layer.casefold()].visible for e in items):
            raise WorkbenchError("LAYER_NOT_EDITABLE","选区包含不可见对象。")
        editable = items[-1:] if mode in ("trim", "extend") else items
        if mode == "transform" and specification.get("mode") == "along":
            editable = items[:-1]  # the visible guide is read-only, not copied/edited
        if mode == "layout" and specification.get("mode") in ("align", "match_size"):
            from . import design_layout
            # A complete visible reference unit is read-only. Only selected target
            # units can be moved; no hidden or unselected group member is added.
            units = self._calculate(lambda: design_layout._units(doc.drawing, items))
            ref = specification.get("reference_id")
            excluded = {e.id for unit in units if any(i.id == ref for i in unit) for e in unit}
            editable = [e for e in items if e.id not in excluded]
        self._require_editable(doc, editable)
        t = self._calculate(lambda: design_repair.stage(doc,items,specification,selection_epoch))
        self._verify_extent(e.geometry for e in t.staged.entities)
        if not t.current(self.document):
            raise WorkbenchError("STALE_DOCUMENT","修整试算期间工程或选区已变化。")
        self._repair_proposal = t
        return t.report()

    def _pending_design_repair(self, token=None):
        t = self._repair_proposal
        if t is None or not t.current(self.document) or (token is not None and token!=t.token):
            raise WorkbenchError("STALE_PREVIEW","没有当前有效的修整提案，请重新预览。")
        return t

    def _drop_design_repair(self, token):
        if self._repair_proposal is not None and token == self._repair_proposal.token:
            self._repair_proposal = None

    def _confirm_design_repair(self, token):
        if type(token) is not str or not token:
            raise WorkbenchError("STALE_PREVIEW","需要在桌面预览后明确确认。")
        t = self._pending_design_repair(token)
        self._drop_design_repair(token)
        self.document.edit(t.staged)
        self.document.selection = t.results
        self._changed()
        return {**self.guard(),"entity_ids":list(t.results)}

    def preview_node_edit(self, entity_ids: list[str], specification: dict, selection_epoch: int, *,
                          document_id: str, expected_revision: int) -> dict:
        """Stage a bounded, selection-bound native node change. Only desktop can apply the ticket."""
        doc = self._write_guard(document_id, expected_revision)
        if (type(entity_ids) is not list or len(entity_ids) not in (1, 2)
                or any(type(k) is not str or not k or len(k)>128 for k in entity_ids)
                or len(set(entity_ids))!=len(entity_ids)):
            raise WorkbenchError("INVALID_ARGUMENT", "请明确一至两个不重复的对象 ID。")
        items = self._entities(doc, entity_ids)
        self._require_editable(doc, items)
        candidate = self._calculate(lambda: node_workflow.stage(doc,items,specification,selection_epoch))
        self._verify_extent(e.geometry for e in candidate.staged.entities)
        if not candidate.current(self.document):
            raise WorkbenchError("STALE_DOCUMENT", "核对期间工程或选区已变化。")
        self._node_ticket = candidate
        return candidate.report()

    def _pending_node_edit(self, token=None):
        t = self._node_ticket
        if t is None or not t.current(self.document) or (token is not None and token != t.token):
            raise WorkbenchError("STALE_PREVIEW", "没有可接回的当前节点预览，请重新试算。")
        return t

    def _drop_node_edit(self, token):
        if self._node_ticket is not None and self._node_ticket.token == token:
            self._node_ticket = None

    def _confirm_node_edit(self, token):
        if not isinstance(token,str) or not token:
            raise WorkbenchError("STALE_PREVIEW", "需要当前桌面的明确确认。")
        t = self._pending_node_edit(token)
        self._node_ticket = None
        self.document.edit(t.staged)
        self.document.selection = t.results
        self._changed()
        return {**self.guard(), "entity_ids":list(t.results)}

    def edit_node(self, entity_id: str, operation: str, index: int, point_mm=None, *, document_id: str,
                  expected_revision: int, preview=False) -> dict:
        def edit(geometry):
            return (contours.edit_path_node(geometry, operation, index, None if point_mm is None else point(point_mm)),)

        return self._edit_one_path(entity_id, edit, document_id=document_id,
                                   expected_revision=expected_revision, preview=preview)

    def break_contour(self, entity_id: str, point_mm, *, document_id: str, expected_revision: int,
                      preview=False) -> dict:
        return self._edit_one_path(entity_id, lambda geometry: contours.break_path(geometry, point(point_mm)),
                                   document_id=document_id, expected_revision=expected_revision, preview=preview)

    def explode_contours(self, entity_ids: list[str], *, document_id: str, expected_revision: int,
                         preview=False) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        self._require_editable(doc, selected)
        if not selected or any(not isinstance(item.geometry, Polyline) for item in selected):
            raise WorkbenchError("INVALID_ARGUMENT", "请选择要分解的多段线。")

        def explode():
            return [(item, tuple(piece.as_geometry() for piece in contours.require_segments(item.geometry)))
                    for item in selected]

        return self._edit_paths(doc, self._calculate(explode), preview=preview)

    def _edit_with_boundary(self, entity_id, boundary_ids, make_pieces, *, document_id, expected_revision,
                            preview, preserve_fragment_exclusion=False):
        doc = self._write_guard(document_id, expected_revision)
        boundaries = self._entities(doc, boundary_ids)
        if not boundaries or any(item.id == entity_id for item in boundaries):
            raise WorkbenchError("INVALID_ARGUMENT", "请选择独立的边界对象。")
        geometries = [item.geometry for item in boundaries]
        return self._edit_one_path(entity_id, lambda geometry: make_pieces(geometry, geometries),
                                   document_id=document_id, expected_revision=expected_revision, preview=preview,
                                   preserve_fragment_exclusion=preserve_fragment_exclusion)

    def trim_contour(self, entity_id: str, boundary_ids: list[str], point_mm, *, document_id: str,
                     expected_revision: int, preview=False) -> dict:
        return self._edit_with_boundary(entity_id, boundary_ids,
                                        lambda geometry, edges: contours.trim_path(geometry, edges, point(point_mm)),
                                        document_id=document_id, expected_revision=expected_revision, preview=preview,
                                        preserve_fragment_exclusion=True)

    def extend_contour(self, entity_id: str, boundary_ids: list[str], endpoint: str, *, document_id: str,
                       expected_revision: int, preview=False) -> dict:
        return self._edit_with_boundary(entity_id, boundary_ids,
                                        lambda geometry, edges: (contours.extend_path(geometry, edges, endpoint),),
                                        document_id=document_id, expected_revision=expected_revision, preview=preview)

    def edit_corner(self, first_id: str, second_id: str, point_mm, *, radius_mm=None, distances_mm=None,
                    document_id: str, expected_revision: int, preview=False) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, [first_id, second_id])
        self._require_editable(doc, selected)
        first, last = selected[0], selected[-1]

        def make_corner():
            if (radius_mm is None) == (distances_mm is None):
                raise ValueError("圆角半径与倒角双边长度应选择一种。")
            radius = None if radius_mm is None else positive_radius(radius_mm)
            distances = None if distances_mm is None else point(distances_mm)
            picked = point(point_mm)
            if first.id == last.id and isinstance(first.geometry, Polyline):
                return [(first, (contours.polyline_corner(first.geometry, picked, radius, distances),))]
            if first.id != last.id and isinstance(first.geometry, Line) and isinstance(last.geometry, Line):
                a, b, cap = contours.line_corner(first.geometry, last.geometry, picked, radius, distances)
                return [(first, (a,)), (last, (b, cap))]
            raise ValueError("角部编辑需要一条多段线或两条相邻直线。")

        return self._edit_paths(doc, self._calculate(make_corner), preview=preview)

    def offset_contours(self, entity_ids: list[str], distance_mm, side: str, *, side_point_mm=None,
                        join="miter", keep_original=True, preview=False, document_id: str,
                        expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        self._require_editable(doc, selected)
        if not selected:
            raise WorkbenchError("INVALID_ARGUMENT", "请选择要偏移的轮廓。")

        def offset():
            distance = positive_radius(distance_mm)
            side_point = None if side_point_mm is None else point(side_point_mm)
            return [(item, regions.offset_contour(item.geometry, distance_mm=distance, side=side,
                                                  side_point_mm=side_point, join=join)) for item in selected]

        edits = self._calculate(offset)
        if any(not pieces for _, pieces in edits):
            raise WorkbenchError("EMPTY_RESULT", "偏移后的轮廓为空，请调整偏移距离。")
        return self._edit_paths(doc, edits, preview=preview, keep_original=keep_original)

    def boolean_contours(self, subject_ids: list[str], tool_ids: list[str], operation: str, *,
                         keep_original=True, preview=False, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        if type(preview) is not bool or type(keep_original) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "预览及保留原件选项需要布尔值。")
        subjects = self._entities(doc, subject_ids)
        tools = self._entities(doc, tool_ids)
        if not subjects or not tools or set(subject_ids) & set(tool_ids):
            raise WorkbenchError("INVALID_ARGUMENT", "主体和工具各需至少一个独立的闭合轮廓。")
        self._require_editable(doc, subjects if keep_original else [*subjects, *tools])
        results = self._calculate(lambda: regions.boolean_contours(
            (item.geometry for item in subjects), (item.geometry for item in tools), operation
        ))
        if not results:
            return {**self.get_document(), ("preview" if preview else "entity_ids"): [],
                    "notice": "布尔结果为空，图形已保留。"}
        edits = [(subjects[0], results), *((item, ()) for item in [*subjects[1:], *tools])]
        return self._edit_paths(doc, edits, preview=preview, keep_original=keep_original, fresh_ids=True)

    def list_layers(self, document_id: str) -> dict:
        doc = self._check(document_id)
        return {"document_id": doc.id, "revision": doc.revision,
                "layers": [layer.as_dict() for layer in doc.drawing.layers]}

    @staticmethod
    def _valid_layer_name(name):
        if not isinstance(name, str) or not name.strip() or not is_valid_layer_name(name):
            raise WorkbenchError("INVALID_ARGUMENT", "请输入可用于 DXF 的图层名。")
        return name

    @staticmethod
    def _valid_aci(color, *, minimum, maximum):
        if type(color) is not int or not minimum <= color <= maximum:
            raise WorkbenchError("INVALID_ARGUMENT", f"ACI 色号须为 {minimum} 至 {maximum} 的整数。")
        return color

    def _update_drawing(self, doc, drawing) -> None:
        if drawing != doc.drawing:
            doc.edit(drawing)
            self._changed()

    def create_layer(self, name: str, color: int = 7, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        self._valid_layer_name(name)
        self._valid_aci(color, minimum=1, maximum=255)
        if any(layer.name.casefold() == name.casefold() for layer in doc.drawing.layers):
            raise WorkbenchError("LAYER_EXISTS", f"已有图层 {name}。")
        layers = doc.drawing.layers + (Layer(name, color),)
        self._update_drawing(doc, replace(doc.drawing, layers=layers))
        return self.list_layers(doc.id)

    def update_layer(self, name: str, *, new_name: str | None = None, color=None, off=None, frozen=None, locked=None,
                     document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        layer = self._find_layer(doc, name)
        changes = {}
        if new_name is not None and new_name != layer.name:
            self._valid_layer_name(new_name)
            if layer.name == "0":
                raise WorkbenchError("INVALID_ARGUMENT", "默认图层 0 的名称固定。")
            if any(row is not layer and row.name.casefold() == new_name.casefold() for row in doc.drawing.layers):
                raise WorkbenchError("LAYER_EXISTS", f"已有图层 {new_name}。")
            changes["name"] = new_name
        if color is not None:
            changes["color"] = self._valid_aci(color, minimum=1, maximum=255)
        for key, value in (("off", off), ("frozen", frozen), ("locked", locked)):
            if value is not None:
                if type(value) is not bool:
                    raise WorkbenchError("INVALID_ARGUMENT", "图层状态需要布尔值。")
                changes[key] = value
        modified = replace(layer, **changes)
        layers = tuple(modified if row is layer else row for row in doc.drawing.layers)
        entities = doc.drawing.entities
        if modified.name != layer.name:
            entities = tuple(replace(item, layer=modified.name) if item.layer.casefold() == layer.name.casefold()
                             else item for item in entities)
        self._update_drawing(doc, replace(doc.drawing, layers=layers, entities=entities))
        return self.list_layers(doc.id)

    def delete_layer(self, name: str, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        layer = self._find_layer(doc, name)
        if (layer.name.casefold() in {"0", "defpoints"}
                or any(item.layer.casefold() == layer.name.casefold() for item in doc.drawing.entities)):
            raise WorkbenchError("LAYER_IN_USE", "只能删除空的自定义图层。")
        layers = tuple(row for row in doc.drawing.layers if row is not layer)
        self._update_drawing(doc, replace(doc.drawing, layers=layers))
        return self.list_layers(doc.id)

    def set_entity_style(self, entity_ids: list[str], *, layer=None, color=None, document_id: str,
                         expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        self._require_editable(doc, selected)
        if not selected:
            raise WorkbenchError("INVALID_ARGUMENT", "请选择要调整的对象。")
        changes = {}
        if layer is not None:
            changes["layer"] = self._target_layer(doc, layer).name
        if color is not None:
            changes["color"] = self._valid_aci(color, minimum=0, maximum=256)
        updates = {item.id: replace(item, **changes) for item in selected}
        entities = tuple(updates.get(item.id, item) for item in doc.drawing.entities)
        return self._publish(doc, entities, list(updates))

    def measure_geometry(self, document_id: str, entity_ids: list[str] | None = None, *, points_mm=None) -> dict:
        doc = self._check(document_id)

        def measure():
            context = {"document_id": doc.id, "revision": doc.revision, "units": "mm"}
            if points_mm is not None:
                if not isinstance(points_mm, (list, tuple)) or len(points_mm) != 2:
                    raise ValueError("两点距离需要两个坐标。")
                return {**context, "distance_mm": number(dist(point(points_mm[0]), point(points_mm[1])))}
            entities = doc.drawing.entities if entity_ids is None else self._entities(doc, entity_ids)
            lengths = (edge.length for item in entities for edge in segments_of(item.geometry))
            area = None
            if entities and all(is_closed(item.geometry) for item in entities):
                area = regions.net_area(item.geometry for item in entities)
            return {**context, "count": len(entities), "length_mm": number(fsum(lengths)), "area_mm2": area}

        return self._calculate(measure)

    def check_layout_frame(self, document_id: str, entity_ids: list[str] | None, minimum_mm, maximum_mm) -> dict:
        doc = self._check(document_id)

        def check():
            xmin, ymin = point(minimum_mm)
            xmax, ymax = point(maximum_mm)
            if xmin >= xmax or ymin >= ymax:
                raise ValueError("工件框需要两个对角及正的边长。")
            entities = doc.drawing.entities if entity_ids is None else self._entities(doc, entity_ids)
            outside = []
            for item in entities:
                bounds = bounds_of(item.geometry)
                if bounds.min_x < xmin or bounds.min_y < ymin or bounds.max_x > xmax or bounds.max_y > ymax:
                    outside.append(item.id)
            return {"document_id": doc.id, "revision": doc.revision, "count": len(entities),
                    "within_frame": not outside, "outside_entity_ids": outside}

        return self._calculate(check)

    def create_text_outlines(self, text: str, font_family: str, height_mm, baseline_mm, *, layer="0",
                             alignment="left", letter_spacing_mm=0, preview=False,
                             document_id: str, expected_revision: int) -> dict:
        from .glyphs import text_contours

        doc = self._write_guard(document_id, expected_revision)
        destination = self._target_layer(doc, layer)
        shapes = self._calculate(lambda: text_contours(text, font_family, height_mm, baseline_mm,
                                                        alignment=alignment, letter_spacing_mm=letter_spacing_mm))
        template = Entity("", shapes[0], destination.name)
        return self._edit_paths(doc, [(template, shapes)], preview=preview, keep_original=True)

    def create_arc_text_outlines(self, text: str, font_family: str, height_mm, arc_entity_id: str, *,
                                 layer="0", alignment="left", letter_spacing_mm=0, reverse=False,
                                 preview=False, document_id: str, expected_revision: int) -> dict:
        from .glyphs import text_contours

        doc = self._write_guard(document_id, expected_revision)
        if type(reverse) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "反向布字选项需要布尔值。")
        guide = self._entities(doc, [arc_entity_id])[0].geometry
        if not isinstance(guide, Arc):
            raise WorkbenchError("INVALID_TEXT_GUIDE", "请选择一条圆弧作为文字基线。")
        destination = self._target_layer(doc, layer)
        shapes = self._calculate(lambda: text_contours(text, font_family, height_mm, (0, 0), arc=guide,
                                                        alignment=alignment, letter_spacing_mm=letter_spacing_mm,
                                                        reverse=reverse))
        return self._edit_paths(doc, [(Entity("", shapes[0], destination.name), shapes)],
                                preview=preview, keep_original=True)

    @staticmethod
    def _checked_translation(shape, delta):
        moved = translate(shape, delta)
        validate_extents(moved)
        if any(delta):
            try:
                edit_transaction.verify_translation(shape, moved, delta, allow_existing_straight_repeats=True)
            except (TypeError, ValueError, OverflowError) as exc:
                raise WorkbenchError("UNREPRESENTABLE_EDIT", str(exc)) from exc
        return moved

    def move_entities(self, entity_ids: list[str], delta_mm, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        if not selected:
            raise WorkbenchError("INVALID_ARGUMENT", "请选择要移动的对象。")
        self._require_editable(doc, selected)
        try:
            delta = point(delta_mm)
            moved = {}
            for item in selected:
                geometry = self._checked_translation(item.geometry, delta)
                moved[item.id] = replace(item, geometry=geometry)
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        entities = tuple(moved.get(item.id, item) for item in doc.drawing.entities)
        self._publish(doc, entities, list(moved), selection=doc.selection)
        return self.get_document()

    def _transform_entities(self, entity_ids: list[str], transform: Callable[[Geometry], Geometry], *,
                            keep_original: bool, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        if not selected:
            raise WorkbenchError("INVALID_ARGUMENT", "请选择要变换的对象。")
        self._require_editable(doc, selected)
        if not isinstance(keep_original, bool):
            raise WorkbenchError("INVALID_ARGUMENT", "保留原件需要布尔值。")
        results = []
        try:
            for entity in selected:
                geometry = transform(entity.geometry)
                validate_extents(geometry)
                geometry_review.check_similarity(entity.geometry, geometry)
                if keep_original or geometry != entity.geometry:
                    results.append(replace(entity, id=uuid4().hex if keep_original else entity.id, geometry=geometry))
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        return self._commit_entities(doc, results, append=keep_original)

    def _commit_entities(self, doc: Document, results: list[Entity], *, append: bool,
                         selection: tuple[str, ...] | None = None) -> dict:
        if not results:
            return {**self.get_document(), "entity_ids": []}
        if append:
            entities = doc.drawing.entities + tuple(results)
        else:
            updated = {item.id: item for item in results}
            entities = tuple(updated.get(item.id, item) for item in doc.drawing.entities)
        return self._publish(doc, entities, [entity.id for entity in results], selection=selection)

    def copy_entities(self, entity_ids: list[str], delta_mm, *, document_id: str, expected_revision: int) -> dict:
        return self._transform_entities(entity_ids, lambda geometry: self._checked_translation(geometry, point(delta_mm)),
                                        keep_original=True, document_id=document_id, expected_revision=expected_revision)

    def rotate_entities(self, entity_ids: list[str], pivot_mm, angle_deg, *, document_id: str,
                        expected_revision: int, keep_original: bool = False) -> dict:
        return self._transform_entities(entity_ids, lambda geometry: rotate(geometry, point(pivot_mm), angle_deg),
                                        keep_original=keep_original, document_id=document_id,
                                        expected_revision=expected_revision)

    def mirror_entities(self, entity_ids: list[str], axis_start_mm, axis_end_mm, *, document_id: str,
                        expected_revision: int, keep_original: bool = False) -> dict:
        return self._transform_entities(
            entity_ids, lambda geometry: mirror(geometry, point(axis_start_mm), point(axis_end_mm)),
            keep_original=keep_original, document_id=document_id, expected_revision=expected_revision,
        )

    def scale_entities(self, entity_ids: list[str], pivot_mm, factor, *, document_id: str,
                       expected_revision: int, keep_original: bool = False) -> dict:
        return self._transform_entities(entity_ids, lambda geometry: scale_uniform(geometry, point(pivot_mm), factor),
                                        keep_original=keep_original, document_id=document_id,
                                        expected_revision=expected_revision)

    def align_entities(self, entity_ids: list[str], reference_id: str, mode: str, *,
                       document_id: str, expected_revision: int, as_group: bool = False) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        reference = next((item for item in selected if item.id == reference_id), None)
        if len(selected) < 2 or reference is None:
            raise WorkbenchError("INVALID_ARGUMENT", "至少选择两个对象，并从选区中指定基准。")
        self._require_editable(doc, [item for item in selected if item is not reference])
        if type(as_group) is not bool:
            raise WorkbenchError("INVALID_ARGUMENT", "整体对齐选项需要布尔值。")
        ref_bounds = bounds_of(reference.geometry)
        group_bounds = combined_bounds(item.geometry for item in selected if item is not reference) if as_group else None
        moved = []
        try:
            for item in selected:
                if item is reference:
                    continue
                delta = alignment_delta(ref_bounds, group_bounds or bounds_of(item.geometry), mode)
                if delta != (0, 0):
                    geometry = translate(item.geometry, delta)
                    if geometry != item.geometry:
                        validate_extents(geometry)
                        moved.append(replace(item, geometry=geometry))
        except (ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        return self._commit_entities(doc, moved, append=False, selection=tuple(item.id for item in selected))

    def array_rectangular(self, entity_ids: list[str], rows: int, columns: int, step_x_mm, step_y_mm, *,
                          document_id: str, expected_revision: int, spacing_mode: str = "step") -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        if not selected:
            raise WorkbenchError("INVALID_ARGUMENT", "请选择阵列原件。")
        self._require_editable(doc, selected)
        try:
            count = array_copy_count(rows, columns, len(selected))
            if count > ARRAY_LIMIT:
                raise ValueError(f"预计新增 {count:,} 个对象，单次上限为 {ARRAY_LIMIT:,}。")
            dx, dy = point((step_x_mm, step_y_mm))
            if spacing_mode == "gap":
                if dx < 0 or dy < 0:
                    raise ValueError("净间隙不能为负数。")
                bounds = combined_bounds(item.geometry for item in selected)
                dx, dy = number(bounds.width + dx), number(bounds.height + dy)
            elif spacing_mode != "step":
                raise ValueError("阵列间距类型应为步距或净间隙。")
            copies = []
            for delta in rectangular_offsets(rows, columns, len(selected), dx, dy, ARRAY_LIMIT):
                for item in selected:
                    geometry = translate(item.geometry, delta)
                    validate_extents(geometry)
                    copies.append(replace(item, id=uuid4().hex, geometry=geometry))
        except (ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_ARGUMENT", str(error)) from error
        return self._commit_entities(doc, copies, append=True)

    def array_polar(self, entity_ids: list[str], center_mm, count: int, sweep_deg=360, *, rotate_items=True,
                    document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        self._require_editable(doc, selected)

        def copies():
            if type(rotate_items) is not bool:
                raise ValueError("随阵列旋转选项需要布尔值。")
            center = point(center_mm)
            angles = polar_angles(count, len(selected), sweep_deg, ARRAY_LIMIT)
            limits = combined_bounds(item.geometry for item in selected)
            anchor = (limits.min_x / 2 + limits.max_x / 2, limits.min_y / 2 + limits.max_y / 2)
            items = []
            for angle in angles:
                if not rotate_items:
                    destination = rotate(Line(anchor, anchor), center, angle).start
                    delta = destination[0] - anchor[0], destination[1] - anchor[1]
                for item in selected:
                    geometry = rotate(item.geometry, center, angle) if rotate_items else translate(item.geometry, delta)
                    validate_extents(geometry)
                    items.append(replace(item, id=uuid4().hex, geometry=geometry))
            return items

        return self._commit_entities(doc, self._calculate(copies), append=True)

    def distribute_entities(self, entity_ids: list[str], axis: str, *, document_id: str,
                            expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        selected = self._entities(doc, entity_ids)
        self._require_editable(doc, selected)

        def distribute():
            if len(selected) < 3 or axis not in {"x", "y"}:
                raise ValueError("等净距分布需要至少三个对象和一个方向。")
            rows = []
            for item in selected:
                limits = bounds_of(item.geometry)
                start, end = (limits.min_x, limits.max_x) if axis == "x" else (limits.min_y, limits.max_y)
                rows.append((start, end, item))
            rows.sort(key=lambda row: (row[0], row[1]))
            leading, trailing = rows[0][1], rows[-1][0]
            middle = rows[1:-1]
            gap = (trailing - leading - fsum(end - start for start, end, _ in middle)) / (len(rows) - 1)
            if gap < 0:
                raise ValueError("两端对象之间的空间不足以做等净距分布。")
            moved = []
            position = leading
            for start, end, item in middle:
                position += gap
                delta = position - start
                updated = translate(item.geometry, (delta, 0) if axis == "x" else (0, delta))
                if updated != item.geometry:
                    validate_extents(updated)
                    moved.append(replace(item, geometry=updated))
                position += end - start
            return moved

        return self._commit_entities(doc, self._calculate(distribute), append=False,
                                     selection=tuple(item.id for item in selected))

    def undo(self, *, document_id: str, expected_revision: int) -> dict:
        self._write_guard(document_id, expected_revision).undo()
        self._changed()
        return self.get_document()

    def redo(self, *, document_id: str, expected_revision: int) -> dict:
        self._write_guard(document_id, expected_revision).redo()
        self._changed()
        return self.get_document()

    @staticmethod
    def _written(doc: Document, path: Path, size: int) -> dict:
        return {"path": str(path), "bytes": size, "document_id": doc.id,
                "revision": doc.revision, "units": "mm", "entity_count": len(doc.drawing.entities)}

    def _save_snapshot(self, doc, path, *, overwrite):
        drawing, revision, previous_path = doc.drawing, doc.revision, doc.project_path

        def still_current():
            if (self._write_guard(doc.id, revision) is not doc or doc.drawing is not drawing
                    or doc.project_path != previous_path):
                raise WorkbenchError("STALE_DOCUMENT", "写入期间工程或保存路径已变化，请重新保存。")

        size = storage.save_project(drawing, path, overwrite=overwrite, before_publish=still_current)
        # Mark only the exact state written; never mark intervening edits as saved.
        still_current()
        doc.saved(path)
        self._changed()
        if self.document is not doc or doc.revision != revision or doc.project_path != path:
            raise WorkbenchError("STALE_DOCUMENT", "文件已保存，但当前工程随后发生了变化，请重新核对。")
        return self._written(doc, path, size)

    def save_project_as(self, path: Path | str, *, document_id: str, expected_revision: int) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        return self._save_snapshot(doc, Path(path).resolve(), overwrite=False)

    def save_current_project(self) -> dict:
        doc = self.document
        if doc.project_path is None:
            raise WorkbenchError("MISSING_PROJECT_PATH", "请先另存为工程文件。")
        return self._save_snapshot(doc, doc.project_path, overwrite=True)

    def _exchange_scope(self, doc: Document, layer_names) -> Drawing:
        drawing = doc.drawing
        if layer_names is not None:
            if not isinstance(layer_names, Sequence) or isinstance(layer_names, (str, bytes)):
                raise WorkbenchError("INVALID_ARGUMENT", "导出范围需要一组图层名。")
            if not layer_names:
                raise WorkbenchError("INVALID_ARGUMENT", "请至少选择一个图层。")
            selected = {self._find_layer(doc, name).name.casefold() for name in layer_names}
            entities = tuple(entity for entity in drawing.entities if entity.layer.casefold() in selected)
            if not entities:
                raise WorkbenchError("INVALID_ARGUMENT", "所选图层没有可导出的对象。")
            referenced = {"0"} | selected
            layers = tuple(layer for layer in drawing.layers if layer.name.casefold() in referenced)
            drawing = Drawing(layers, entities)
        return drawing

    def _exchange_review(self, doc, drawing, scoped):
        details = file_exchange.r12_review(doc.drawing, drawing, scoped=scoped)
        # Bind the chosen layers, not just identical counts/types in two different ranges.
        identity = [doc.id, doc.revision, details, [layer.name for layer in drawing.layers]]
        stamp = sha256(json.dumps(identity, ensure_ascii=True, sort_keys=True,
                                  separators=(",", ":")).encode("ascii")).hexdigest()
        return {**details, "document_id": doc.id, "revision": doc.revision, "review_key": stamp}

    def review_file_exchange(self, *, document_id: str, expected_revision: int,
                             layer_names: Sequence[str] | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        drawing = self._exchange_scope(doc, layer_names)
        return {"formats": file_exchange.capabilities(),
                "r12": self._exchange_review(doc, drawing, layer_names is not None)}

    def export_dxf(self, path: Path | str, *, document_id: str, expected_revision: int,
                   layer_names: Sequence[str] | None = None, expected_exchange_review: str | None = None) -> dict:
        doc = self._write_guard(document_id, expected_revision)
        original = doc.drawing
        drawing = self._exchange_scope(doc, layer_names)
        review = self._exchange_review(doc, drawing, layer_names is not None)
        if expected_exchange_review is not None and expected_exchange_review != review["review_key"]:
            raise WorkbenchError("STALE_EXCHANGE_REVIEW", "图层范围或复核版本已变化，请重新预检。")
        if review["blockers"]:
            row = review["blockers"][0]
            raise WorkbenchError("IO_ERROR" if row["code"] == "LAYER_ENCODING" else "UNSUPPORTED_GEOMETRY",
                                 row["reason"])

        def still_current():
            if self._write_guard(document_id, expected_revision) is not doc or doc.drawing is not original:
                raise WorkbenchError("STALE_DOCUMENT", "写出期间工程已变化，未发布交换文件。")

        path = Path(path).resolve()
        size = storage.export_dxf(drawing, path, before_publish=still_current)
        return {**self._written(doc, path, size), "entity_count": len(drawing.entities),
                "exchange": {**review, "write_performed": True, "readback_verified": True}}

    def call_local(self, name: str, arguments: dict, workspace: Path) -> dict:
        if name not in PUBLIC_TOOLS:
            raise WorkbenchError("UNKNOWN_TOOL", "命令不在二维工作台的工具列表中。")
        try:
            params = arguments.copy()
            if name == "confirm_height_grid_design_datum":
                # No client-supplied flag can turn an IPC call into a desktop event.
                return self._consume_grid_datum(remote=True, **params)
            if name == "get_document":
                # The workspace is supplied by the same-user dispatcher, not the caller.
                return self._local_document(workspace, **params)
            if name == "preview_path_text":
                report = self.preview_path_text(**params)
                if report["parameters"]["action"] == "outlines":
                    # Outline coordinates stay local until the user checks the actual face
                    # and explicitly authorizes making design copies. A token is not a grant.
                    return {**report, "preview": [], "preview_geometry": "desktop_only"}
                return report
            if name in {"get_bridge_status", "validate_edit_intent", "preview_edit_transaction"}:
                return getattr(self, name)(workspace=workspace, **params)
            if name in RAW_WORKSPACE_FILE_TOOLS | {"inspect_rounded_reference_evidence", "verify_rounded_reference_toolpath",
                        "verify_open_chain_source_audit", "save_mixed_trace_depth_recipe",
                        "inspect_saved_mixed_trace_depth_recipe"}:
                return getattr(self, name)(workspace=workspace, **params)
            if name in FILE_TOOLS:
                # Compare paths in the same canonical form, including Windows directory aliases.
                workspace = workspace.resolve()
                fields = (("jdp_path", "dxf_path") if name in DUAL_FILE_TOOLS
                          else ("path",))
                for field in fields:
                    supplied = params[field]
                    if not isinstance(supplied, str) or not supplied.strip():
                        raise WorkbenchError("INVALID_ARGUMENT", "文件路径必须为非空文字。")
                    if name == "compare_jdp_dxf_open_line_arc_chain" and (
                        Path(supplied).anchor or PureWindowsPath(supplied).anchor
                    ):
                        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "请使用当前工作区内的相对路径。")
                    path = (workspace / supplied).resolve()
                    if not path.is_relative_to(workspace):
                        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "请选择当前项目中的路径。")
                    params[field] = path
            if name == "edit_height_grid" and params.get("mask_path") is not None:
                supplied = params["mask_path"]
                if not isinstance(supplied, str) or not supplied.strip():
                    raise WorkbenchError("INVALID_ARGUMENT", "掩膜文件路径须为非空文字。")
                root = workspace.resolve()
                mask = (root / supplied).resolve()
                if not mask.is_relative_to(root):
                    raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "掩膜须在当前项目内。")
                params["mask_path"] = mask
            if name in {"relief_export_obj", "relief_crop_png", "relief_export_level_dxf",
                        "relief_export_batch_dxf", "cam_export_audit_json", "save_part_measurement_report"}:
                workspace = workspace.resolve()
                supplied = params["output_path"]
                if not isinstance(supplied, str) or not supplied.strip():
                    raise WorkbenchError("INVALID_ARGUMENT", "导出路径必须为非空文字。")
                destination = workspace / supplied
                parent = destination.parent.resolve()
                if not parent.is_relative_to(workspace):
                    raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "请选择当前项目中的导出路径。")
                # Keep the last component unresolved: an existing link is not a new file.
                params["output_path"] = parent / destination.name
            if name in TRACE_TOOLS:
                if self.trace_session is None:
                    raise WorkbenchError("TRACE_UNAVAILABLE", "当前工作台没有图片描线会话。")
                return getattr(self.trace_session, name)(**params)
            return getattr(self, name)(**params)
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            # Runtime exceptions may contain untrusted argument keys/values or private paths.
            raise WorkbenchError("INVALID_ARGUMENT", "工具参数无效，请核对必填字段、类型和工作区。") from None

