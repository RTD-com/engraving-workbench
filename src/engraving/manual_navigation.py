"""Desktop navigation only. Stable entry IDs, never translated captions, own placement.

An entry stays the same window-owned QAction; a menu path confers no authority.
Grouped routes follow manual subject families, not unverified original shortcuts.
"""

from collections import defaultdict


# (breadcrumb, registered entry IDs in display order). Unlisted optional/new entries
# remain visible at their source path until given a deliberate placement.
MENU_GROUPS = (
    ("文件",
     "file.new file.open file.save file.save_as".split()),
    ("文件/输入 · 二维与图像",
     "file.import_dxf file.preflight_dxf file.r12_source_import file.r12_source_lookup file.r12_role_review file.image_trace".split()),
    ("文件/输入 · 精雕工程",
     "file.import_jdp file.jdp_design_bundle file.import_jdp_design file.import_jdp_single_layer file.jdp_height_grid_import file.preflight_jdp file.inspect_jdp_design_layer file.jdp_sections file.jdp_project_sources edit.jdp_bundle.review".split()),
    ("文件/输出与交换",
     "file.export_dxf file.export_dxf_layers file.scan_mesh.export file.exchange_review".split()),
    ("文件/用户图库",
     "file.artwork.capture file.artwork.insert file.artwork.serial file.artwork.import file.artwork.export edit.artwork.review".split()),
    ("文件/校样与恢复",
     "file.paper.preview file.recovery_review".split()),
    ("文件",
     "file.close_window".split()),
    ("编辑",
     "history.undo history.redo".split()),
    ("编辑/选择",
     "selection.all selection.cancel_or_clear selection.candidates".split()),
    ("编辑/轮廓",
     "contour.join.form contour.join.mouse contour.close.form contour.close.mouse contour.break contour.explode contour.trim.form contour.trim.mouse contour.extend contour.fillet contour.chamfer contour.offset".split()),
    ("编辑/节点与数值",
     "contour.edit_node node.native.edit node.native.review edit.geometry".split()),
    ("编辑/检查与修整",
     "contour.inspect contour.locate_unassigned contour.set_roles contour.design.repair contour.design.review view.sheet.inventory edit.sheet.review".split()),
    ("编辑/区域与布尔",
     "contour.boolean region.design.review region.design.boolean".split()),
    ("编辑/图层",
     "layer.create layer.attributes layer.entity_style layer.delete_empty".split()),
    ("编辑/外观与填充",
     "edit.design_paint.style edit.design_paint.review".split()),
    ("视图/观察",
     "view.window view.fit view.fit_selection view.previous view.zoom_in view.zoom_out view.redraw view.spatial.inspect".split()),
    ("视图/量测与工件框",
     "measure.distance measure.contours measure.associative.read view.layout_frame.set view.layout_frame.clear".split()),
    ("视图/工作面板",
     "view.inspector view.workspace_properties view.workspace_layers view.workspace_operations view.workspace_reset".split()),
    ("绘图/点与线",
     "draw.points.mouse draw.line.mouse draw.line.form draw.constrained_line draw.double_line".split()),
    ("绘图/圆与圆弧",
     "draw.circle.mouse draw.circle.form draw.arc.mouse draw.arc.form draw.constrained_arc".split()),
    ("绘图/矩形与多边形",
     "draw.rectangle.mouse draw.rectangle.form draw.rounded_rectangle draw.polygon draw.basic".split()),
    ("绘图/多义线与样条",
     "draw.polyline.mouse draw.polyline.form draw.closed_polyline.mouse draw.segmented_polyline draw.native_chain draw.native_spline draw.spline".split()),
    ("绘图/文字与排字",
     "draw.text.editable edit.text.editable draw.text_outline draw.arc_text draw.path_text.bind edit.path_text.detach edit.path_text.outlines edit.text.review edit.path_text.review".split()),
    ("绘图/批量文字",
     "edit.artwork.number_selection edit.artwork.replace".split()),
    ("绘图/尺寸标注",
     "draw.dimension.create edit.dimension.update edit.dimension.remove edit.dimension.review".split()),
    ("变换/位置与形状",
     "transform.move transform.copy transform.rotate transform.mirror transform.scale transform.design.review".split()),
    ("变换/对齐与阵列",
     "transform.align transform.distribute.x transform.distribute.y transform.array transform.polar_array transform.layout.review".split()),
    ("变换/分组",
     "group.create group.select group.rename group.ungroup".split()),
    ("变换/行业排样",
     "view.industry.routes draw.industry.circle_fill edit.industry.review".split()),
    ("艺术/浮雕与纹理",
     "draw.section_relief edit.section_relief.review draw.art_surface edit.art_surface.review".split()),
    ("艺术/灰度转高度",
     "draw.image_height edit.image_height.review cam.gray_grid_import cam.gray_relief_crop cam.gray_relief_preview".split()),
    ("艺术/高度网格与剖面",
     "file.grid_datum file.grid_inspect cam.grid_edit cam.grid_view cam.gray_relief_section cam.gray_relief_measure cam.gray_relief_level cam.gray_relief_batch cam.gray_relief_obj".split()),
    ("曲面/线框与截面",
     "draw.spatial_curve edit.spatial_curve.review view.spatial_curve.history".split()),
    ("曲面/曲面构造与修补",
     "draw.basic_surface edit.basic_surface.review view.basic_surface.history".split()),
    ("曲面/扫描网格",
     "draw.scan_mesh edit.scan_mesh.review view.scan_mesh".split()),
    ("虚拟雕塑/模型与分层",
     "draw.sculpt.layers view.sculpt.layers edit.sculpt.review edit.sculpt.handoff".split()),
    ("虚拟雕塑/雕刻与检查",
     "draw.sculpt.brush draw.sculpt.deform draw.sculpt.effect view.sculpt.section".split()),
    ("刀具路径/加工准备",
     "cam.process_catalog cam.process_catalog.review cam.fixture_setup cam.fixture_setup.review cam.machining_setup".split()),
    ("刀具路径/点与二维路径",
     "cam.declared_drill cam.declared_contour cam.declared_region cam.contour_preview cam.r12_trace cam.r12_trace_plan cam.region_review".split()),
    ("刀具路径/曲面与浮雕加工",
     "cam.relief_rough_stock cam.relief_finish_zones cam.rest_cleanup cam.surface_paths cam.relief_process cam.relief_finishing cam.relief_ball cam.relief_two_tool cam.relief_rough_ball".split()),
    ("刀具路径/工序管理",
     "cam.process_tree cam.process_tree.review cam.saved_operation cam.operation_reorder cam.operation_enabled cam.operation_delete view.operation_impact".split()),
    ("刀具路径/路径编辑与衔接",
     "cam.path_edit cam.path_edit.review cam.process_sequence cam.toolpath_model".split()),
    ("刀具路径/模拟与复核",
     "cam.planar_playback cam.relief_playback cam.material_frame cam.process_review".split()),
    ("刀具路径/参考对照（只读）",
     "file.eng_reference file.eng_block_motion cam.eng_compare cam.ordered_eng_compare cam.split_convex_eng_compare".split()),
    ("刀具路径/专用流程/矩形与胶囊轮廓",
     "cam.rectangle_contour cam.rectangle_points cam.rectangle_plan_remove cam.capsule_contour cam.saved_capsule_plan".split()),
    ("刀具路径/专用流程/凸边与保留岛",
     "cam.convex_line_contour cam.saved_convex_line_plan cam.convex_line_region cam.convex_line_round_island".split()),
    ("刀具路径/专用流程/板件与配方",
     "cam.rounded_board cam.rounded_board_engrave cam.capsule_plate cam.capsule_by_role_layers cam.recipe_pair cam.paired_plaque_author cam.paired_plaque_review cam.paired_plaque_check".split()),
    ("助手/设计协作",
     "view.builtin_assistant draw.chinese edit.chinese edit.transaction view.handoff_review".split()),
    ("帮助",
     "view.catalog view.help".split()),
)


class MenuSource:
    """Collect registrations from existing panel builders without constructing legacy menus."""

    def __init__(self, path, entries):
        self.path = path
        self.entries = entries

    def addMenu(self, title):
        return MenuSource((*self.path, title), self.entries)

    def addAction(self, action):
        self.entries.append((self.path, action))

    def addSeparator(self):
        # Separators in the old flat menus are replaced by labelled submenus.
        pass


def install_menus(bar, entries):
    menus = {}

    def ensure(path):
        if path not in menus:
            parent = ensure(path[:-1]) if len(path) > 1 else bar
            menus[path] = parent.addMenu(path[-1])
        return menus[path]

    by_id = defaultdict(list)
    for _, action in entries:
        by_id[action.property("catalogEntryId")].append(action)
    placed = set()
    for breadcrumb, keys in MENU_GROUPS:
        path = tuple(breadcrumb.split("/"))
        for key in keys:
            for action in by_id.get(key, ()):
                if action not in placed:
                    ensure(path).addAction(action)
                    placed.add(action)
    for source, action in entries:
        if action not in placed:
            ensure((*source, "其他命令")).addAction(action)
            placed.add(action)
    return menus


def tool_families(actions):
    """Reuse canonical menu categories in the compact drawing/editing hover tab."""
    families = {key: breadcrumb.rsplit("/", 1)[-1]
                for breadcrumb, keys in MENU_GROUPS for key in keys}
    grouped = {}
    for action in actions:
        name = families.get(action.property("catalogEntryId"), "其他命令")
        grouped.setdefault(name, []).append(action)
    return tuple(grouped.items())
