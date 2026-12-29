"""A-101 metadata for file/CAM menu entries.

Descriptions refer to existing command methods (including private staged
helpers), not executable instructions. A direct MCP target denotes an
existing equivalent and does not authorize invocation. File dialogs accept
user-selected paths; MCP path guards are narrower, so these entries never
advertise an unrestricted file counterpart. Composite workflow targets are
deliberately omitted: opening a panel is not a remote action.

The IDs are fixed semantic identifiers, independent of captions, translations
or menu position. Parameters describe user input; method-specific guards,
tokens and complete schemas remain the responsibility of Commands/the bridge.
"""


# effect, prerequisite for meaningful use, Commands methods, equivalent MCP
# tools, and input names with units or value kinds.
WORKFLOWS: dict[str, tuple[str, str, tuple[str, ...], tuple[str, ...], tuple[tuple[str, str], ...]]] = {
    "cam.contour_preview": (
        "workflow", "selection", (
            "cam_preview",
            "cam_commit",
        ),
        (),
        (
            ("entity_ids", "id[]"),
            ("mode", "enum"),
            ("compensation", "enum"),
            ("direction", "enum"),
            ("start_near_mm", "mm XY"),
            ("tool_diameter_mm", "mm"),
            ("depth_mm", "mm"),
            ("max_stepdown_mm", "mm"),
            ("safety_z_mm", "mm"),
            ("stepover_mm", "mm"),
            ("work_origin_mm", "mm XY"),
            ("stock_bounds_mm", "mm bounds"),
        ),
    ),
    "cam.r12_trace": (
        "workflow", "r12_source_index", (
            "inspect_r12_source_index",
            "preview_r12_trace_toolpath",
            "_confirm_project_r12_trace_plan",
        ),
        (),
        (
            ("source_id", "id"),
            ("source_sha256", "sha256"),
            ("ordinals", "index[]"),
            ("spec", "mm dimensions"),
            ("setup", "tool stock frame declaration"),
            ("intent", "roles"),
            ("name", "text"),
        ),
    ),
    "cam.r12_trace_plan": (
        "workflow", "r12_trace_plan", (
            "inspect_project_r12_trace_plan",
            "read_project_r12_trace_plan",
            "_remove_project_r12_trace_plan",
        ),
        (),
        (
            ("plan_id", "id"),
            ("name", "text"),
            ("record_hash", "sha256"),
        ),
    ),
    "cam.capsule_contour": (
        "workflow", "geometry", (
            "_capsule_contour_toolpath_snapshot",
            "inspect_project_capsule_contour_plan",
            "_confirm_project_capsule_contour_plan",
        ),
        (),
        (
            ("source_edges", "ordered ids and direction"),
            ("spec", "mm dimensions"),
            ("name", "text"),
        ),
    ),
    "cam.rectangle_contour": (
        "workflow", "geometry", (
            "_rectangle_contour_toolpath_snapshot",
            "inspect_project_rectangle_contour_plan",
            "_confirm_project_rectangle_contour_plan",
        ),
        (),
        (
            ("source_edges", "ordered ids and direction"),
            ("spec", "mm dimensions"),
            ("name", "text"),
        ),
    ),
    "cam.rectangle_points": (
        "read", "rectangle_plan", (
            "inspect_project_rectangle_contour_plan",
            "read_project_rectangle_contour_plan",
            "inspect_project_rectangle_contour_plan_points",
        ),
        ("inspect_project_rectangle_contour_plan_points",),
        (
            ("plan_id", "id"),
            ("name", "text"),
            ("record_hash", "sha256"),
            ("review_hash", "sha256"),
            ("points_work_xy_mm", "mm XY[]"),
        ),
    ),
    "cam.rectangle_plan_remove": (
        "document", "rectangle_plan", (
            "inspect_project_rectangle_contour_plan",
            "_remove_project_rectangle_contour_plan",
        ),
        (),
        (
            ("plan_id", "id"),
            ("name", "text"),
            ("record_hash", "sha256"),
        ),
    ),
    "cam.convex_line_contour": (
        "workflow", "geometry", (
            "_convex_line_contour_toolpath_snapshot",
            "inspect_project_convex_line_contour_plan",
            "_confirm_project_convex_line_contour_plan",
        ),
        (),
        (
            ("source_edges", "ordered ids and direction"),
            ("spec", "mm dimensions"),
            ("name", "text"),
        ),
    ),
    "cam.convex_line_region": (
        "preview", "geometry", (
            "_convex_line_region_toolpath_snapshot",
        ),
        (),
        (
            ("source_edges", "ordered ids and direction"),
            ("spec", "mm dimensions"),
        ),
    ),
    "cam.convex_line_round_island": (
        "preview", "geometry", (
            "_convex_line_round_island_toolpath_snapshot",
        ),
        (),
        (
            ("source_edges", "ordered ids and direction"),
            ("island_id", "id"),
            ("spec", "mm dimensions"),
        ),
    ),
    "cam.saved_capsule_plan": (
        "workflow", "capsule_plan", (
            "inspect_project_capsule_contour_plan",
            "_project_capsule_contour_plan_snapshot",
            "_remove_project_capsule_contour_plan",
        ),
        (),
        (
            ("plan_id", "id"),
            ("name", "text"),
            ("record_hash", "sha256"),
        ),
    ),
    "cam.saved_convex_line_plan": (
        "workflow", "convex_line_plan", (
            "inspect_project_convex_line_contour_plan",
            "_project_convex_line_contour_plan_snapshot",
            "_remove_project_convex_line_contour_plan",
        ),
        (),
        (
            ("plan_id", "id"),
            ("name", "text"),
            ("record_hash", "sha256"),
        ),
    ),
    "cam.region_review": (
        "preview", "geometry", (
            "preview_engraving_intent",
            "inspect_engraving_region",
            "inspect_engraving_linear_island_clearance",
            "inspect_engraving_round_island_clearance",
            "inspect_engraving_orthogonal_channels",
        ),
        (),
        (
            ("assignments", "roles and ids"),
            ("island_ids", "id[]"),
            ("draft_hash", "sha256"),
        ),
    ),
    "cam.recipe_pair": (
        "workflow", "geometry", (
            "prepare_engraving_recipe_pair",
            "inspect_engraving_recipe",
            "inspect_engraving_region_recipe",
            "_engraving_recipe_pair_snapshot",
            "inspect_engraving_recipe_pair_eng_requirements",
            "capture_engraving_recipe_pair_preset",
            "rebind_engraving_recipe_pair_preset",
            "inspect_project_recipe_pair_draft",
            "store_project_recipe_pair_draft",
            "rebind_project_recipe_pair_draft",
            "remove_project_recipe_pair_draft",
        ),
        (),
        (
            ("assignments", "roles and ids"),
            ("operations", "recipes with mm dimensions"),
        ),
    ),
    "cam.rounded_board": (
        "preview", "selection", (
            "preview_rounded_board_holes_then_profile",
        ),
        ("preview_rounded_board_holes_then_profile",),
        (
            ("outline_entity_id", "id"),
            ("hole_entity_ids", "id[]"),
            ("minimum_wall_mm", "mm"),
            ("work_origin_mm", "mm XY"),
            ("stock_bounds_mm", "mm bounds"),
            ("safety_z_mm", "mm"),
            ("profile", "stage with mm dimensions"),
        ),
    ),
    "cam.rounded_board_engrave": (
        "preview", "selection", (
            "preview_rounded_board_engrave_then_profile",
        ),
        ("preview_rounded_board_engrave_then_profile",),
        (
            ("outline_entity_id", "id"),
            ("hole_entity_ids", "id[]"),
            ("minimum_wall_mm", "mm"),
            ("work_origin_mm", "mm XY"),
            ("stock_bounds_mm", "mm bounds"),
            ("safety_z_mm", "mm"),
            ("profile", "stage with mm dimensions"),
            ("engraving_entity_id", "id"),
            ("minimum_mark_clearance_mm", "mm"),
            ("engraving", "stage with mm dimensions"),
        ),
    ),
    "cam.capsule_plate": (
        "preview", "selection", (
            "preview_capsule_plate_semicircle_then_profile",
        ),
        ("preview_capsule_plate_semicircle_then_profile",),
        (
            ("outline_entity_id", "id"),
            ("hole_entity_ids", "id[]"),
            ("minimum_wall_mm", "mm"),
            ("work_origin_mm", "mm XY"),
            ("stock_bounds_mm", "mm bounds"),
            ("safety_z_mm", "mm"),
            ("profile", "stage with mm dimensions"),
            ("engraving_entity_id", "id"),
            ("minimum_mark_clearance_mm", "mm"),
            ("engraving", "stage with mm dimensions"),
        ),
    ),
    "cam.capsule_by_role_layers": (
        "workflow", "geometry", (
            "preview_capsule_plate_by_role_layers",
            "render_capsule_plate_layer_review",
        ),
        (),
        (
            ("role_layers", "layer names"),
            ("work_origin_mm", "mm XY"),
            ("stock_bounds_mm", "mm bounds"),
            ("safety_z_mm", "mm"),
            ("minimum_wall_mm", "mm"),
            ("minimum_mark_clearance_mm", "mm"),
            ("minimum_between_marks_mm", "mm"),
            ("engraving", "stage with mm dimensions"),
            ("profile", "stage with mm dimensions"),
        ),
    ),
    "cam.paired_plaque_author": (
        "file", "geometry", (
            "save_paired_plaque_setup",
        ),
        (),
        (
            ("output_path", "workspace filename"),
            ("jobs", "structured recipes"),
        ),
    ),
    "cam.paired_plaque_review": (
        "read", "geometry", (
            "inspect_saved_paired_plaque_setup",
            "render_paired_plaque_setup_review",
        ),
        (),
        (
            ("path", "workspace filename"),
            ("expected_sha256", "sha256"),
        ),
    ),
    "cam.paired_plaque_check": (
        "read", "geometry", (
            "verify_saved_paired_plaque_check",
        ),
        (),
        (
            ("recipe_path", "workspace filename"),
            ("path", "workspace filename"),
            ("expected_sha256", "sha256"),
            ("expected_recipe_sha256", "sha256"),
        ),
    ),
    "cam.gray_relief_preview": (
        "preview", "none", (
            "relief_preview",
        ),
        (),
        (
            ("path", "PNG file"),
            ("width_mm", "mm"),
            ("height_mm", "mm"),
            ("z_min_mm", "mm"),
            ("z_max_mm", "mm"),
        ),
    ),
    "cam.gray_relief_section": (
        "read", "none", (
            "relief_section",
        ),
        (),
        (
            ("path", "PNG file"),
            ("width_mm", "mm"),
            ("height_mm", "mm"),
            ("z_min_mm", "mm"),
            ("z_max_mm", "mm"),
            ("start_mm", "mm XY"),
            ("end_mm", "mm XY"),
            ("sample_count", "count"),
        ),
    ),
    "cam.gray_relief_obj": (
        "file", "none", (
            "relief_preview",
            "relief_export_obj",
        ),
        (),
        (
            ("path", "PNG file"),
            ("output_path", "OBJ file"),
            ("width_mm", "mm"),
            ("height_mm", "mm"),
            ("z_min_mm", "mm"),
            ("z_max_mm", "mm"),
            ("base_z_mm", "mm"),
        ),
    ),
    "cam.gray_relief_measure": (
        "read", "none", (
            "relief_measure",
        ),
        (),
        (
            ("path", "PNG file"),
            ("width_mm", "mm"),
            ("height_mm", "mm"),
            ("z_min_mm", "mm"),
            ("z_max_mm", "mm"),
            ("base_z_mm", "mm"),
        ),
    ),
    "cam.gray_relief_level": (
        "workflow", "none", (
            "relief_level_preview",
            "relief_level_paths",
            "relief_export_level_dxf",
        ),
        (),
        (
            ("path", "PNG file"),
            ("width_mm", "mm"),
            ("height_mm", "mm"),
            ("z_min_mm", "mm"),
            ("z_max_mm", "mm"),
            ("level_z_mm", "mm"),
            ("output_path", "DXF file"),
        ),
    ),
    "cam.gray_relief_batch": (
        "workflow", "none", (
            "relief_level_batch",
            "relief_export_batch_dxf",
        ),
        (),
        (
            ("path", "PNG file"),
            ("width_mm", "mm"),
            ("height_mm", "mm"),
            ("z_min_mm", "mm"),
            ("z_max_mm", "mm"),
            ("levels_z_mm", "mm[]"),
            ("output_path", "DXF file"),
        ),
    ),
    "cam.gray_relief_crop": (
        "file", "none", (
            "relief_crop_png",
        ),
        (),
        (
            ("path", "PNG file"),
            ("output_path", "PNG file"),
            ("left_px", "px"),
            ("top_px", "px"),
            ("width_px", "px"),
            ("height_px", "px"),
        ),
    ),
    "cam.gray_grid_import": (
        "document", "none", (
            "import_gray_height_grid",
        ),
        (),
        (
            ("path", "PNG file"),
            ("width_mm", "mm"),
            ("height_mm", "mm"),
            ("z_min_mm", "mm"),
            ("z_max_mm", "mm"),
            ("origin_xy_mm", "mm XY"),
        ),
    ),
    "cam.grid_edit": (
        "workflow", "grid", (
            "edit_height_grid",
        ),
        (),
        (
            ("grid_id", "id"),
            ("region", "grid-index bounds"),
            ("operation", "enum"),
            ("amount_mm", "mm"),
            ("strength", "unitless"),
            ("mask_path", "PNG file"),
            ("mask_entity_id", "id"),
        ),
    ),
    "cam.grid_view": (
        "read", "grid", (
            "view_height_grid",
            "height_grid_section",
        ),
        ("view_height_grid", "height_grid_section"),
        (
            ("grid_id", "id"),
            ("yaw_deg", "degree"),
            ("pitch_deg", "degree"),
            ("start_mm", "mm XY"),
            ("end_mm", "mm XY"),
        ),
    ),
    "cam.relief_finishing": (
        "preview", "grid", (
            "_relief_finishing_snapshot",
            "_relief_finishing_l_snapshot",
            "_relief_finishing_keepout_snapshot",
        ),
        (),
        (
            ("grid_id", "id"),
            ("spec", "mm dimensions"),
        ),
    ),
    "cam.relief_ball": (
        "preview", "grid", (
            "_relief_finishing_ball_snapshot",
        ),
        (),
        (
            ("grid_id", "id"),
            ("spec", "mm dimensions"),
        ),
    ),
    "cam.relief_process": (
        "workflow", "grid", (
            "_relief_process_snapshot",
            "_relief_process_l_snapshot",
            "_relief_process_keepout_snapshot",
            "cam_commit_relief_process",
            "cam_commit_relief_process_l_boundary",
            "_confirm_keepout_relief_recipe",
        ),
        (),
        (
            ("grid_id", "id"),
            ("spec", "mm dimensions"),
        ),
    ),
    "cam.relief_two_tool": (
        "workflow", "grid", (
            "_relief_two_tool_snapshot",
            "_confirm_two_tool_relief_recipe",
        ),
        (),
        (
            ("grid_id", "id"),
            ("spec", "mm dimensions"),
        ),
    ),
    "cam.relief_rough_ball": (
        "workflow", "grid", (
            "_relief_rough_ball_snapshot",
            "_confirm_rough_ball_relief_recipe",
        ),
        (),
        (
            ("grid_id", "id"),
            ("spec", "mm dimensions"),
        ),
    ),
    "cam.relief_playback": (
        "read", "relief_playback_operation", (
            "_relief_playback_snapshot",
            "_relief_playback_l_boundary_snapshot",
            "inspect_relief_playback",
            "inspect_relief_playback_l_boundary",
        ),
        (),
        (
            ("operation_id", "id"),
            ("spec", "mm dimensions"),
            ("frame_index", "index"),
        ),
    ),
    "cam.planar_playback": (
        "read", "planar_operation", (
            "_planar_playback_snapshot",
            "inspect_planar_playback_cells",
            "inspect_planar_playback_cell_union",
        ),
        (),
        (
            ("operation_id", "id"),
            ("spec", "mm dimensions"),
            ("frame_index", "index"),
        ),
    ),
    "cam.saved_operation": (
        "workflow", "operation", (
            "cam_list",
            "cam_get",
            "cam_refresh_preview",
            "cam_refresh_commit",
        ),
        (),
        (
            ("operation_id", "id"),
            ("refresh_hash", "sha256"),
        ),
    ),
    "cam.machining_setup": (
        "workflow", "operation", (
            "get_machining_setup",
            "preview_machining_setup",
            "commit_machining_setup",
        ),
        (),
        (
            ("operation_id", "id"),
            ("setup", "tool stock frame declaration with mm dimensions"),
        ),
    ),
    "cam.toolpath_model": (
        "read", "operation", (
            "inspect_toolpath_model",
        ),
        ("inspect_toolpath_model",),
        (
            ("operation_ids", "id[]"),
        ),
    ),
    "cam.eng_compare": (
        "read", "operation", (
            "_eng_comparison",
            "get_machining_setup",
        ),
        (),
        (
            ("path", "ENG file"),
            ("operation_id", "id"),
            ("spec", "comparison settings"),
        ),
    ),
    "cam.ordered_eng_compare": (
        "read", "operation_and_recipe_pair_plan", (
            "_ordered_job_eng_comparison",
            "inspect_ordered_offline_job",
            "inspect_project_recipe_pair_plan",
        ),
        (),
        (
            ("path", "ENG file"),
            ("spec", "comparison settings"),
        ),
    ),
    "cam.split_convex_eng_compare": (
        "read", "split_convex_plan", (
            "_split_convex_recipe_pair_eng_comparison",
            "inspect_project_split_convex_recipe_pair_plan",
            "read_project_split_convex_recipe_pair_plan",
        ),
        (),
        (
            ("path", "ENG file"),
            ("spec", "comparison settings"),
        ),
    ),
    "cam.operation_reorder": (
        "document", "operations_two", (
            "cam_list",
            "cam_reorder",
        ),
        (),
        (
            ("operation_ids", "ordered ids"),
        ),
    ),
    "cam.operation_enabled": (
        "document", "operation", (
            "cam_list",
            "cam_set_enabled",
        ),
        (),
        (
            ("operation_id", "id"),
            ("enabled", "bool"),
        ),
    ),
    "cam.operation_delete": (
        "document", "operation", (
            "cam_list",
            "cam_delete",
        ),
        (),
        (
            ("operation_id", "id"),
        ),
    ),
    "file.close_window": ("workflow", "none", (), (), ()),
    "file.recovery_review": ("workflow", "none", (), (), (("recovery_snapshot", "local ID"), ("new_path", "new file"))),
    "file.new": (
        "document", "none", (
            "new_blank_project",
        ),
        (),
        (
            ("discard_unsaved", "bool"),
        ),
    ),
    "file.open": (
        "document", "none", (
            "open_project",
        ),
        (),
        (
            ("path", "CAD project file"),
        ),
    ),
    "file.save": (
        "file", "none", (
            "save_current_project",
            "save_project_as",
        ),
        (),
        (
            ("path", "current or chosen CAD project file"),
        ),
    ),
    "file.save_as": (
        "file", "none", (
            "save_project_as",
        ),
        (),
        (
            ("path", "CAD project file"),
        ),
    ),
    "file.import_dxf": (
        "document", "none", (
            "import_dxf",
        ),
        (),
        (
            ("path", "DXF file"),
            ("source_unit", "unit enum"),
        ),
    ),
    "file.preflight_dxf": (
        "workflow", "none", (
            "preflight_dxf",
            "import_dxf",
        ),
        (),
        (
            ("path", "DXF file"),
            ("source_unit", "unit enum"),
            ("preserve_layer_state", "bool"),
            ("flatten_translated_blocks", "bool"),
            ("allow_quarter_turn_blocks", "bool"),
            ("allow_uniform_scale_blocks", "bool"),
        ),
    ),
    "file.r12_source_import": (
        "workflow", "none", (
            "preflight_dxf",
            "import_dxf",
        ),
        (),
        (
            ("path", "DXF file"),
            ("source_unit", "mm"),
        ),
    ),
    "file.r12_source_lookup": (
        "read", "r12_source_index", (
            "inspect_r12_source_index",
        ),
        ("inspect_r12_source_index",),
        (
            ("source_id", "id"),
            ("source_sha256", "sha256"),
            ("ordinals", "index[]"),
        ),
    ),
    "file.r12_role_review": (
        "workflow", "r12_source_index", (
            "review_r12_contour_roles",
            "inspect_r12_source_index",
            "preview_r12_contour_role_edit",
            "confirm_edit_transaction",
        ),
        (),
        (
            ("source_id", "id"),
            ("source_sha256", "sha256"),
            ("proposals", "ordinals and roles"),
        ),
    ),
    "file.import_jdp": (
        "document", "none", (
            "import_jdp",
        ),
        (),
        (
            ("path", "JDP file"),
            ("source_unit", "mm"),
        ),
    ),
    "file.import_jdp_single_layer": (
        "document", "none", ("inspect_jdp_sections", "import_jdp_design_only"), (),
        (("path", "JDP file"), ("layer", "exact source name"), ("source_sha256", "sha256")),
    ),
    "file.inspect_jdp_design_layer": (
        "read", "none", ("inspect_jdp_sections",), (),
        (("path", "JDP file"), ("layer", "exact source name"), ("index_path", "source ordinals"),
         ("source_sha256", "sha256")),
    ),
    "file.import_jdp_design": (
        "document", "none", (
            "import_jdp_design_only",
        ),
        (),
        (
            ("path", "JDP file"),
        ),
    ),
    "file.jdp_project_sources": (
        "read", "none", (
            "inspect_project_jdp_sources",
        ),
        ("inspect_project_jdp_sources",),
        (
            ("source_id", "id"),
            ("offset", "index"),
            ("limit", "count"),
        ),
    ),
    "file.jdp_height_grid_import": (
        "workflow", "none", (
            "_inspect_jdp_relief_sources_with_identity",
            "_preview_jdp_height_grid_import_owned",
            "confirm_jdp_height_grid_import",
        ),
        (),
        (
            ("path", "JDP file"),
            ("index", "index"),
            ("name", "text"),
        ),
    ),
    "file.grid_inspect": (
        "read", "none", (
            "list_height_grids",
        ),
        ("list_height_grids",),
        (),
    ),
    "file.grid_datum": (
        "workflow", "grid", (
            "preview_height_grid_design_datum",
            "confirm_height_grid_design_datum",
        ),
        (),
        (
            ("grid_id", "id"),
            ("z_datum_mm", "mm"),
            ("basis", "enum"),
        ),
    ),
    "file.preflight_jdp": (
        "read", "none", (
            "preflight_jdp",
        ),
        (),
        (
            ("path", "JDP file"),
        ),
    ),
    "file.jdp_sections": (
        "read", "none", (
            "inspect_jdp_sections",
        ),
        (),
        (
            ("path", "JDP file"),
            ("offset", "index"),
            ("limit", "count"),
        ),
    ),
    "file.eng_reference": (
        "read", "none", (
            "read_eng_reference_snapshot",
        ),
        (),
        (
            ("path", "ENG file"),
        ),
    ),
    "file.eng_block_motion": (
        "read", "none", (
            "read_eng_reference_snapshot",
            "read_eng_motion_snapshot",
        ),
        (),
        (
            ("path", "ENG file"),
            ("block_index", "index"),
        ),
    ),
    "file.exchange_review": (
        "read", "none", ("review_file_exchange",), (), (),
    ),
    "file.export_dxf": (
        "file", "geometry", (
            "export_dxf",
        ),
        (),
        (
            ("path", "DXF file"),
        ),
    ),
    "file.export_dxf_layers": (
        "file", "geometry", (
            "export_dxf",
        ),
        (),
        (
            ("layers", "layer names"),
            ("path", "DXF file"),
        ),
    ),
    "file.image_trace": (
        "workflow", "none", (
            "start_image_trace",
            "get_image_trace",
            "apply_image_trace",
        ),
        (),
        (
            ("path", "image file"),
        ),
    ),
}
