"""Windows desktop entry point for the engraving workbench."""

import argparse
from math import isfinite
from collections import Counter
from pathlib import Path
from uuid import uuid4
import sys

from PySide6.QtCore import QPoint, QSignalBlocker, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QFont, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from . import file_exchange, storage
from .cam import POCKET_MODES
from .operation_impact import next_action as impact_next_action
from .operation_impact_panel import MENU_TITLE as OPERATION_IMPACT_TITLE, open_operation_impact
from .cam_display import depth_text
from .cam_operation_panel import MENU_TITLE as CAM_OPERATION_TITLE, open_cam_operation_state, operation_mode_text, operation_status_text
from .canvas import Canvas
from .builtin_assistant import BuiltinAssistantDock, TITLE as ASSISTANT_TITLE
from .rounded_board_panel import (
    ENGRAVE_MENU_TITLE as ROUNDED_BOARD_ENGRAVE_TITLE, MENU_TITLE as ROUNDED_BOARD_TITLE,
    open_rounded_board_preview,
)
from .rectangle_contour_remove_panel import MENU_TITLE as REMOVE_RECTANGLE_PLAN, open_rectangle_contour_remove
from .rectangle_contour_points_panel import MENU_TITLE as SAVED_RECTANGLE_POINTS, open_rectangle_contour_points
from .capsule_contour_panel import (
    CONVEX_LINE_MENU_TITLE, CONVEX_LINE_REGION_MENU_TITLE, CONVEX_LINE_ROUND_ISLAND_REGION_MENU_TITLE,
    CONVEX_LINE_SAVED_MENU_TITLE,
    MENU_TITLE as CAPSULE_CONTOUR_TITLE, RECTANGLE_MENU_TITLE,
    SAVED_MENU_TITLE as SAVED_CAPSULE_CONTOUR_TITLE, open_capsule_contour_preview, open_convex_line_contour_preview,
    open_convex_line_region_preview, open_convex_line_round_island_region_preview,
    open_rectangle_contour_preview, open_saved_capsule_contour_plan, open_saved_convex_line_contour_plan,
)
from .capsule_preview_panel import LAYER_MENU_TITLE, MENU_TITLE as CAPSULE_PREVIEW_TITLE, open_capsule_preview
from .commands import Commands
from .bridge_diagnostics import safe_activity, safe_session, session_text
from .handoff_context import workspace_key
from .command_catalog import bind_action, snapshot, tag_entry
from .desktop_actions import ShortcutGuard, modal_blocks
from .help_panel import FeedbackLabel, current_form, show_help, show_error as show_feedback_error
from .help_topics import FieldProblem
from .chinese_drawing_panel import MENU_TITLE as CHINESE_DRAWING_TITLE, open_chinese_drawing_task
from .chinese_edit_panel import MENU_TITLE as CHINESE_TASK_TITLE, open_chinese_edit_task
from .desktop_layout import InspectorDock, LayerRowsModel, StoredOperations, WorkspaceLayout, user_layout_path
from .document import WorkbenchError
from .recovery import RecoveryStore
from .recovery_panel import MENU_TITLE as RECOVERY_TITLE, RecoveryController
from .workspace_layout import Layout, PAGES
from .handoff_review_panel import MENU_TITLE as HANDOFF_REVIEW_TITLE, open_handoff_review
from .workspace_properties import aci_text, group_title, layer_rows, mixed_text, selection_properties, size_text
from .view_geometry import coordinate_text
from .eng_comparison_panel import (
    MENU_TITLE as ENG_COMPARISON_TITLE, ORDERED_MENU_TITLE as ORDERED_ENG_COMPARISON_TITLE,
    SPLIT_CONVEX_MENU_TITLE as SPLIT_CONVEX_ENG_COMPARISON_TITLE, open_eng_comparison, open_ordered_eng_comparison,
    open_split_convex_eng_comparison,
)
from .eng_reference import ENG_PAGE
from .engraving_recipe_pair_panel import MENU_TITLE as ENGRAVING_RECIPE_PAIR_TITLE, open_engraving_recipe_pair
from .engraving_region_panel import MENU_TITLE as ENGRAVING_REGION_REVIEW_TITLE, open_engraving_region_review
from .editor_tools import EditorTools
from .edit_transaction_panel import MENU_TITLE as EDIT_TRANSACTION_TITLE, open_edit_transaction
from .geometry import Line, geometry_from_dict, translate
from .machining_setup_panel import MENU_TITLE as MACHINING_SETUP_TITLE, open_machining_setup
from .model_suggestion import HTTPSChatTransport
from .height_design_panel import EDIT_TITLE as HEIGHT_EDIT_TITLE, GRAY_TITLE as HEIGHT_GRAY_TITLE, VIEW_TITLE as HEIGHT_VIEW_TITLE
from .height_design_panel import open_gray_grid, open_grid_edit, open_grid_view
from .section_relief_panel import open_section_relief
from .art_surface_panel import open_art_surface
from .scan_mesh_panel import open_scan, open_inspection, export_scan
from .sculpt_brush_panel import open_brush
from .sculpt_effect_panel import open_effect, open_section
from .sculpt_handoff_panel import open_handoff as open_sculpt_handoff
from .jdp_bundle_panel import open_bundle
from .path_edit_panel import open_path_edit
from .process_catalog_panel import open_catalog
from .process_tree_panel import open_process_tree
from .declared_region_panel import open_region_job
from .process_sequence_panel import open_process_sequence
from .material_frame_panel import pick_source as pick_material_frame
from .process_review_panel import open_review as open_process_review
from .rest_cleanup_panel import open_rest_cleanup
from .surface_paths_panel import open_surface_paths
from .relief_finish_zones_panel import open_finish_zones
from .relief_rough_stock_panel import open_rough_stock
from .declared_contour_panel import open_contour_job
from .declared_drill_panel import open_point_job
from .fixture_setup_panel import open_fixture
from .sculpt_deform_panel import open_deform
from .sculpt_layer_panel import open_sculpt, open_inspection as open_sculpt_inspection
from .basic_surface_panel import open_surface, open_surface_history
from .spatial_curve_panel import open_curve, open_curve_history
from .image_height_panel import open_image_height
from .height_grid_datum_panel import MENU_TITLE as HEIGHT_GRID_DATUM_TITLE, open_height_grid_datum
from .height_grid_picker import grid_caption, grid_evidence
from .jdp_relief_selection_panel import open_jdp_relief_selection
from .jdp_design_layer_panel import browse_design_layers, import_design_layer
from .jdp_project_source_panel import MENU_TITLE as JDP_PROJECT_SOURCE_TITLE, open_jdp_project_sources
from .paired_plaque_author import MENU_TITLE as PAIRED_PLAQUE_AUTHOR_TITLE, open_paired_plaque_author
from .paired_plaque_check_panel import MENU_TITLE as PAIRED_PLAQUE_CHECK_TITLE, open_paired_plaque_check
from .paired_plaque_panel import MENU_TITLE as PAIRED_PLAQUE_REVIEW_TITLE, open_paired_plaque_review
from .precision import (ARRAY_LIMIT, DEFAULT_SNAP_KINDS, SNAP_ORDER, array_copy_count,
                        parse_point_entry, resolve_mouse_snap)
from .r12_role_review_panel import MENU_TITLE as R12_ROLE_REVIEW, open_r12_role_review
from .r12_source_panel import IMPORT_TITLE as R12_SOURCE_IMPORT, LOOKUP_TITLE as R12_SOURCE_LOOKUP
from .r12_source_panel import open_r12_source_import, open_r12_source_lookup
from .r12_trace_panel import MENU_TITLE as R12_TRACE_TITLE, open_r12_trace_preview
from .r12_trace_plan_panel import MENU_TITLE as R12_TRACE_PLAN_TITLE, open_r12_trace_plan
from .relief_ball_panel import MENU_TITLE as RELIEF_BALL_TITLE, open_relief_ball
from .relief_finishing_panel import MENU_TITLE as RELIEF_FINISHING_TITLE, open_relief_finishing
from .relief_job import KEEP_OUT_KIND as KEEP_OUT_RELIEF_OPERATION_KIND
from .relief_job import KIND as RELIEF_OPERATION_KIND
from .relief_job import L_KIND as L_RELIEF_OPERATION_KIND
from .relief_job import ROUGH_BALL_KIND as ROUGH_BALL_RELIEF_OPERATION_KIND
from .relief_job import TWO_TOOL_KIND as TWO_TOOL_RELIEF_OPERATION_KIND
from .relief_panel import open_relief_batch, open_relief_crop, open_relief_preview
from .relief_playback_panel import (MENU_TITLE as RELIEF_PLAYBACK_TITLE, PLANAR_MENU_TITLE as PLANAR_PLAYBACK_TITLE,
                                    open_planar_playback, open_relief_playback)
from .relief_process_panel import (
    MENU_TITLE as RELIEF_PROCESS_TITLE, open_relief_process, open_saved_keepout_relief_process,
    open_saved_l_relief_process, open_saved_relief_process,
)
from .relief_rough_ball_panel import MENU_TITLE as RELIEF_ROUGH_BALL_TITLE, open_relief_rough_ball, open_saved_rough_ball_relief
from .relief_two_tool_panel import MENU_TITLE as RELIEF_TWO_TOOL_TITLE, open_relief_two_tool, open_saved_two_tool_relief
from .selection_candidates_panel import MENU_TITLE as SELECTION_CANDIDATES_TITLE, open_selection_candidates
from . import PRODUCT_NAME
from .manual_navigation import MenuSource, install_menus, tool_families
from .theme import STYLE, WorkbenchBackdrop, toolbar_icon
from .toolpath_panel import MENU_TITLE as TOOLPATH_TITLE, open_toolpath_panel
from .trace_panel import TracePanel
from .trace_session import TraceSession

_DEFAULT_MODEL_TRANSPORT = object()


def label(text: str, style: str = "") -> QLabel:
    result = QLabel(text)
    if style:
        result.setObjectName(style)
    return result


def rule() -> QFrame:
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


def _dxf_preflight_text(data: dict) -> str:
    units = data["units"]
    lines = ["可按当前设置导入。" if data["ready_to_import"] else "当前设置不能导入。",
             f"DXF {data['dxf_version']} · 模型空间 {data['modelspace_count']} 个对象",
             f"可导入 {data['accepted_count']}，不支持 {data['rejected_count']}，"
             f"单位待确认、未核对几何 {data['unchecked_count']}"]
    if data.get("paperspace_count"):
        lines.append(f"R12 图纸空间另有 {data['paperspace_count']} 个对象；不会只导入模型空间。")
    if units["error"]:
        lines.append(f"{units['error']['code']}：{units['error']['message']}")
    else:
        origin = "文件标注" if units["source"] == "header" else "手动指定"
        lines.append(f"单位来源：{origin}；1 图纸单位 = {units['scale_to_mm']:g} mm")
    choice = data.get("exchange_units", {})
    if choice.get("explicit_choice"):
        lines.append(f"明确选择：{choice['explicit_choice']}；目标工程单位：mm。")
    effects = data.get("exchange_effects", {})
    if effects:
        lines.append("范围：二维模型空间，不是整个 DXF 的无损往返。")
        if not effects["paperspace_checked"]:
            lines.append("此版本未核对图纸空间，不能据此判断布局或打印图也会保留。")
    if "translated_blocks" in data:
        block_info = data["translated_blocks"]
        lines.append(f"已核对的展开结果：{data['output_entity_count']} 个图形"
                     f"（其中 {block_info['count']} 个源图块引用展开为 {block_info['entity_count']} 个图形）")
        for item in block_info["examples"]:
            x, y = item["insert_mm"]
            angle = f" · 旋转 {item['rotation_deg']}°" if "rotation_deg" in item else ""
            factor = str(item["scale_factor"]).removesuffix(".0") if "scale_factor" in item else None
            scaling = f" · 倍率 ×{factor}" if factor is not None else ""
            lines.append(f"#{item['modelspace_index']} {item['block_name']} · {item['layer']}"
                         f" · 插入 ({x:g}, {y:g}) mm{angle}{scaling}")
        if block_info["unlisted_count"]:
            lines.append(f"另有 {block_info['unlisted_count']} 个图块引用未逐条列出。")
    lines.append("\n实体类型")
    lines.extend(f"{row['type']}：{row['count']}" for row in data["types"])
    lines.append("\n图层")
    for row in data["layers"]:
        flags = "、".join(label for flag, label in (
            ("off", "隐藏"), ("frozen", "冻结"), ("locked", "锁定")) if row[flag])
        lines.append(f"{row['name']}：{row['count']}" + (f"（{flags}）" if flags else ""))
    if data["unlisted_layer_entities"] or data["unlisted_type_entities"]:
        lines.append(f"清单截断：另有 {data['unlisted_layer_entities']} 个对象的图层、"
                     f"{data['unlisted_type_entities']} 个对象的类型未列出。")
    if data["issues"]:
        lines.append("\n不能导入的示例")
        lines.extend(f"#{row['modelspace_index']} {row['type']} · {row['layer']}：{row['message']}"
                     for row in data["issues"])
    if data["unlisted_issue_count"]:
        lines.append(f"另有 {data['unlisted_issue_count']} 个问题未逐条列出。")
    return "\n".join(lines)

class CommandDialog(QDialog):
    preview_hidden = Signal()

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous() and not self.parentWidget().isMinimized():
            self.preview_hidden.emit()


class CommandTab(QToolButton):
    """Toolbar tool group with deliberate hover and standard keyboard/click access."""

    def __init__(self, title, groups):
        super().__init__()
        self.setObjectName("commandTab")
        self.setText(title)
        self.setAccessibleName(title)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolTip("停留或点击展开工具")
        menu = QMenu(self)
        menu.setAccessibleName(title)
        for family, group in groups:
            submenu = menu.addMenu(family)
            for action in group:
                submenu.addAction(action)
        self.setMenu(menu)
        self._hover = QTimer(self)
        self._hover.setSingleShot(True)
        self._hover.setInterval(200)
        self._hover.timeout.connect(self._open_on_hover)
        menu.aboutToShow.connect(self._hover.stop)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._hover.start()

    def leaveEvent(self, event):
        self._hover.stop()
        super().leaveEvent(event)

    def _open_on_hover(self):
        if (self.isVisible() and self.isEnabled() and self.underMouse()
                and QApplication.activePopupWidget() is None
                and not modal_blocks(self.window())):
            self.menu().popup(self.mapToGlobal(QPoint(0, self.height())))


def _jdp_preflight_text(data: dict) -> str:
    lines = [
        "当前版本可完整导入此二维图纸。" if data["importable"] else "当前版本不能完整导入；不会跳过对象。",
        f"JDP {data['jdp_version']} · 单位 {data['units']}（毫米）",
        f"顶层对象 {data['object_count']} · 可读 {data['readable_count']} · 阻塞 {data['blocked_count']}",
        f"图层 {data['layer_count']}（文件声明 {data['declared_layer_count']} 个图层槽）",
    ]
    lines.extend(f"{row['name']}：对象 {row['object_count']}，可读 {row['readable_count']}，阻塞 {row['blocked_count']}"
                 for row in data["layers"])
    if data["omitted_layer_count"]:
        lines.append(f"另有 {data['omitted_layer_count']} 个图层未列出。")

    def type_key(row):
        return row["category"], row["object_type"], row.get("segment_type")

    def issue_type(row):
        child = row.get("segment_type")
        return f"对象类型 {row['object_type']}" + (f" / 子段类型 {child}" if child is not None else "")

    def context(row):
        return (f"图层 {row['layer']}" if row["category"] == "blocked_object"
                else f"文件自报数量 {row['declared_count']}")

    if data["issue_count"]:
        lines.append(f"\n诊断共 {data['issue_count']} 条（不等于阻塞的顶层对象数）")
    first_by_type = {type_key(row): row for row in data["issue_type_first_examples"]}
    for category, heading in (("blocked_object", "阻塞的二维对象"), ("declared_extra_objects", "尾部声明（非图元、未回读）")):
        counts = [row for row in data["issue_type_counts"] if row["category"] == category]
        issues = [row for row in data["issues"] if row["category"] == category]
        if not counts and not issues:
            continue
        lines.append(f"\n{heading}")
        for row in counts:
            first = first_by_type[type_key(row)]
            lines.append(f"{issue_type(row)}：{row['issue_count']} 条诊断 · 首个位置（扫描顺序）"
                         f" · {context(first)} · 偏移 {first['offset']} 字节")
        for row in issues:
            lines.append(f"{context(row)} · {issue_type(row)} · 字节偏移 {row['offset']}：{row['message']}")
    if data["omitted_issue_count"]:
        lines.append(f"另有 {data['omitted_issue_count']} 条诊断未逐条列出。")
    if data["unlisted_type_issue_count"]:
        lines.append(f"另有 {data['unlisted_type_issue_count']} 条诊断未按类型列出。")
    return "\n".join(lines)


class WorkbenchWindow(QMainWindow):
    _document_refreshed = Signal()

    def __init__(self, workspace: Path, *, model_suggestion_transport=_DEFAULT_MODEL_TRANSPORT,
                 layout_path: Path | None = None, installed_version: str | None = None):
        super().__init__()
        self.setWindowIcon(QIcon(str(Path(__file__).with_name("senxincraft.ico"))))
        self._installed_version = installed_version
        self.workspace = workspace.resolve()
        if model_suggestion_transport is _DEFAULT_MODEL_TRANSPORT:
            model_suggestion_transport = HTTPSChatTransport()  # No I/O before explicit, one-time local approval.
        self.commands = Commands(self.refresh, model_suggestion_transport=model_suggestion_transport)
        self.canvas = Canvas()
        self.canvas.selection_updated.connect(self.commands.select_entities)
        self.canvas.position_updated.connect(self.show_position)
        self._rendered_id = None
        self._inspector_preference = None
        self._trace_hides_inspector = False
        self._operation_form = None
        self._operation_context = None
        self._form_preview_epoch = 0
        self._switching_command = False
        self._command_serial = 0
        self._handoff_review = None
        self._operation_impact_review = None
        self._bridge_ready = False
        self._bridge_activity = ""
        self._bridge_session = "LISTENER_STOPPED"
        self._new_project_pending = False
        self._closing_project = False
        self._recovery = None
        self._cam_dock = None
        self._cam_stamp = None
        self._cam_selection_refresh = None
        self._cam_epoch = 0
        self._paired_plaque_dialog = None
        self._paired_plaque_author = None
        self._paired_plaque_check_dialog = None
        self._pick_guard = None
        self._form_pick_owner = None
        self._active_layer_serial = 0
        self._drawing_buttons = None
        self.editor = EditorTools(self)
        self.trace = TraceSession(self.commands, self)
        self.commands.trace_session = self.trace
        self._presented_trace_id = None
        self.setMinimumSize(820, 460)
        self.setStyleSheet(STYLE)
        self._build()
        self.canvas.position_cleared.connect(self.clear_position)
        self.canvas.view_changed.connect(self.update_view_status)
        self.canvas.view_message.connect(self.status.setText)
        self.shortcut_guard = ShortcutGuard(self)
        self.trace_panel = TracePanel(self, self.trace)
        trace_scroll = QScrollArea()
        trace_scroll.setWidgetResizable(True)
        trace_scroll.setFrameShape(QFrame.Shape.NoFrame)
        trace_scroll.setWidget(self.trace_panel)
        self.trace_dock = QDockWidget("图片逆向描线", self)
        self.trace_dock.setObjectName("imageTraceDock")
        self.trace_dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.trace_dock.setWidget(trace_scroll)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.trace_dock)
        self.trace_dock.hide()
        self.trace_dock.visibilityChanged.connect(self._trace_panel_visibility)
        self.trace.changed.connect(self._trace_changed)
        self.assistant_dock = BuiltinAssistantDock(self)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.assistant_dock)
        self.assistant_dock.hide()
        self.assistant_dock.visibilityChanged.connect(self.assistant_action.setChecked)
        self.resize(1380, 880)
        self.workspace_layout = WorkspaceLayout(self, layout_path)
        self.workspace_layout.load()
        self.refresh()

    def _action(self, menu, title, callback, shortcut=None, *, icon=None, switch=True):
        action = QAction(title, self)
        bind_action(action, callback)
        if icon:
            action.setIcon(toolbar_icon(icon))
        def dispatch(checked=False):
            if action.isEnabled() and not self._switching_command and (not switch or self._switch_command()):
                if action.isCheckable():
                    callback(checked)
                else:
                    callback()

        action.triggered.connect(dispatch)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setToolTip(f"{title} · {shortcut}")
        self.addAction(action)
        menu.addAction(action)
        return action

    def _button(self, action, *, primary=False):
        button = QToolButton()
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setAccessibleName(action.text())
        if primary:
            button.setObjectName("primary")
        return button

    def _build(self):
        registrations = []
        file_menu, edit_menu, self.transform_menu, draw_menu, view_menu = (
            MenuSource((title,), registrations) for title in ("文件", "编辑", "变换", "绘制", "视图")
        )
        cam_menu = MenuSource(("刀具路径",), registrations)
        self._action(cam_menu, "二维刀路预览…", self.open_cam_preview)
        self._action(cam_menu, R12_TRACE_TITLE, tag_entry("cam.r12_trace", lambda: open_r12_trace_preview(self)))
        self._action(cam_menu, R12_TRACE_PLAN_TITLE, tag_entry("cam.r12_trace_plan", lambda: open_r12_trace_plan(self)))
        self._action(cam_menu, CAPSULE_CONTOUR_TITLE, tag_entry("cam.capsule_contour", lambda: open_capsule_contour_preview(self)))
        self._action(cam_menu, RECTANGLE_MENU_TITLE, tag_entry("cam.rectangle_contour", lambda: open_rectangle_contour_preview(self)))
        self._action(cam_menu, SAVED_RECTANGLE_POINTS, tag_entry("cam.rectangle_points", lambda: open_rectangle_contour_points(self)))
        self._action(cam_menu, REMOVE_RECTANGLE_PLAN, tag_entry("cam.rectangle_plan_remove", lambda: open_rectangle_contour_remove(self)))
        self._action(cam_menu, CONVEX_LINE_MENU_TITLE, tag_entry("cam.convex_line_contour", lambda: open_convex_line_contour_preview(self)))
        self._action(cam_menu, CONVEX_LINE_REGION_MENU_TITLE, tag_entry("cam.convex_line_region", lambda: open_convex_line_region_preview(self)))
        self._action(cam_menu, CONVEX_LINE_ROUND_ISLAND_REGION_MENU_TITLE,
                     tag_entry("cam.convex_line_round_island", lambda: open_convex_line_round_island_region_preview(self)))
        self._action(cam_menu, SAVED_CAPSULE_CONTOUR_TITLE, tag_entry("cam.saved_capsule_plan", lambda: open_saved_capsule_contour_plan(self)))
        self._action(cam_menu, CONVEX_LINE_SAVED_MENU_TITLE, tag_entry("cam.saved_convex_line_plan", lambda: open_saved_convex_line_contour_plan(self)))
        self._action(cam_menu, ENGRAVING_REGION_REVIEW_TITLE, tag_entry("cam.region_review", lambda: open_engraving_region_review(self)))
        self._action(cam_menu, ENGRAVING_RECIPE_PAIR_TITLE, tag_entry("cam.recipe_pair", lambda: open_engraving_recipe_pair(self)))
        self._action(cam_menu, ROUNDED_BOARD_TITLE, tag_entry("cam.rounded_board", lambda: open_rounded_board_preview(self)))
        self._action(cam_menu, ROUNDED_BOARD_ENGRAVE_TITLE,
                     tag_entry("cam.rounded_board_engrave", lambda: open_rounded_board_preview(self, with_engraving=True)))
        self._action(cam_menu, CAPSULE_PREVIEW_TITLE, tag_entry("cam.capsule_plate", lambda: open_capsule_preview(self)))
        self._action(cam_menu, LAYER_MENU_TITLE, tag_entry("cam.capsule_by_role_layers", lambda: open_capsule_preview(self, by_layer=True)))
        self._action(cam_menu, PAIRED_PLAQUE_AUTHOR_TITLE, tag_entry("cam.paired_plaque_author", lambda: open_paired_plaque_author(self)))
        self._action(cam_menu, PAIRED_PLAQUE_REVIEW_TITLE, tag_entry("cam.paired_plaque_review", lambda: open_paired_plaque_review(self)))
        self._action(cam_menu, PAIRED_PLAQUE_CHECK_TITLE, tag_entry("cam.paired_plaque_check", lambda: open_paired_plaque_check(self)))
        self._action(cam_menu, "灰度浮雕高度预览…", tag_entry("cam.gray_relief_preview", lambda: open_relief_preview(self)))
        self._action(cam_menu, "灰度浮雕剖面…", tag_entry("cam.gray_relief_section", lambda: open_relief_preview(self, section=True)))
        self._action(cam_menu, "灰度浮雕导出 OBJ…", tag_entry("cam.gray_relief_obj", lambda: open_relief_preview(self, export=True)))
        self._action(cam_menu, "灰度浮雕网格量测…", tag_entry("cam.gray_relief_measure", lambda: open_relief_preview(self, measure=True)))
        self._action(cam_menu, "灰度浮雕等高线…", tag_entry("cam.gray_relief_level", lambda: open_relief_preview(self, level=True)))
        self._action(cam_menu, "灰度浮雕多高度等高线…", tag_entry("cam.gray_relief_batch", lambda: open_relief_batch(self)))
        self._action(cam_menu, "灰度浮雕裁剪 PNG…", tag_entry("cam.gray_relief_crop", lambda: open_relief_crop(self)))
        self._action(cam_menu, HEIGHT_GRAY_TITLE, tag_entry("cam.gray_grid_import", lambda: open_gray_grid(self)))
        self._action(cam_menu, HEIGHT_EDIT_TITLE, tag_entry("cam.grid_edit", lambda: open_grid_edit(self)))
        self._action(cam_menu, HEIGHT_VIEW_TITLE, tag_entry("cam.grid_view", lambda: open_grid_view(self)))
        self._action(cam_menu, RELIEF_FINISHING_TITLE, tag_entry("cam.relief_finishing", lambda: open_relief_finishing(self)))
        self._action(cam_menu, RELIEF_BALL_TITLE, tag_entry("cam.relief_ball", lambda: open_relief_ball(self)))
        self._action(cam_menu, RELIEF_PROCESS_TITLE, tag_entry("cam.relief_process", lambda: open_relief_process(self)))
        self._action(cam_menu, RELIEF_TWO_TOOL_TITLE, tag_entry("cam.relief_two_tool", lambda: open_relief_two_tool(self)))
        self._action(cam_menu, RELIEF_ROUGH_BALL_TITLE, tag_entry("cam.relief_rough_ball", lambda: open_relief_rough_ball(self)))
        self._action(cam_menu, RELIEF_PLAYBACK_TITLE, tag_entry("cam.relief_playback", lambda: open_relief_playback(self)))
        self._action(cam_menu, PLANAR_PLAYBACK_TITLE, tag_entry("cam.planar_playback", lambda: open_planar_playback(self)))
        self._action(cam_menu, OPERATION_IMPACT_TITLE,
                     tag_entry("view.operation_impact", lambda: open_operation_impact(self)), switch=False)
        self._action(cam_menu, "查看保存的工序…", self.open_saved_cam_preview)
        self._action(cam_menu, "定向沿线与闭合轮廓…", tag_entry("cam.declared_contour", lambda: open_contour_job(self)), switch=False)
        self._action(cam_menu, "区域、保留岛与清边…", tag_entry("cam.declared_region", lambda: open_region_job(self)), switch=False)
        self._action(cam_menu, "有序钻孔和点加工…", tag_entry("cam.declared_drill", lambda: open_point_job(self)), switch=False)
        self._action(cam_menu, "曲面投影、旋转与包裹…", tag_entry("cam.surface_paths", lambda: open_surface_paths(self)), switch=False)
        self._action(cam_menu, "清角与残料补加工…", tag_entry("cam.rest_cleanup", lambda: open_rest_cleanup(self)), switch=False)
        self._action(cam_menu, "浮雕球刀精加工分区…", tag_entry("cam.relief_finish_zones", lambda: open_finish_zones(self)), switch=False)
        self._action(cam_menu, "浮雕定高开粗与残料…", tag_entry("cam.relief_rough_stock", lambda: open_rough_stock(self)), switch=False)
        self._action(cam_menu, "路径编辑与模板…", tag_entry("cam.path_edit", lambda: open_path_edit(self)), switch=False)
        self._action(cam_menu, "复核 AI 路径编辑候选…", tag_entry("cam.path_edit.review", lambda: open_path_edit(self, review=True)), switch=False)
        self._action(cam_menu, "AI 工艺复核…", tag_entry("cam.process_review", lambda: open_process_review(self)), switch=False)
        self._action(cam_menu, "逐段材料与干涉…", tag_entry("cam.material_frame", lambda: pick_material_frame(self)), switch=False)
        self._action(cam_menu, "进退刀与工序衔接复核…", tag_entry("cam.process_sequence", lambda: open_process_sequence(self)), switch=False)
        self._action(cam_menu, "工艺树…", tag_entry("cam.process_tree", lambda: open_process_tree(self)), switch=False)
        self._action(cam_menu, "复核工艺树候选…", tag_entry("cam.process_tree.review", lambda: open_process_tree(self, review=True)), switch=False)
        self._action(cam_menu, "工件坐标与装夹…", tag_entry("cam.fixture_setup", lambda: open_fixture(self)), switch=False)
        self._action(cam_menu, "复核装夹候选…", tag_entry("cam.fixture_setup.review", lambda: open_fixture(self, review=True)), switch=False)
        self._action(cam_menu, "工程刀具与材料库…", tag_entry("cam.process_catalog", lambda: open_catalog(self)), switch=False)
        self._action(cam_menu, "复核工程库候选…", tag_entry("cam.process_catalog.review", lambda: open_catalog(self, review=True)), switch=False)
        self._action(cam_menu, MACHINING_SETUP_TITLE, tag_entry("cam.machining_setup", lambda: open_machining_setup(self)))
        self._action(cam_menu, TOOLPATH_TITLE, tag_entry("cam.toolpath_model", lambda: open_toolpath_panel(self)))
        self._action(cam_menu, ENG_COMPARISON_TITLE, tag_entry("cam.eng_compare", lambda: open_eng_comparison(self)))
        self._action(cam_menu, ORDERED_ENG_COMPARISON_TITLE, tag_entry("cam.ordered_eng_compare", lambda: open_ordered_eng_comparison(self)))
        self._action(cam_menu, SPLIT_CONVEX_ENG_COMPARISON_TITLE, tag_entry("cam.split_convex_eng_compare", lambda: open_split_convex_eng_comparison(self)))
        self._action(cam_menu, "调整工序顺序…", self.open_cam_reorder)
        self._action(cam_menu, CAM_OPERATION_TITLE, tag_entry("cam.operation_enabled", lambda: open_cam_operation_state(self)))
        self._action(cam_menu, "删除保存的工序…", self.delete_saved_cam_operation)
        self._action(file_menu, "新建工程", self.new_project, "Ctrl+N", switch=False)
        open_project = self._action(file_menu, "打开工程", self.open_project, "Ctrl+O", icon="open", switch=False)
        save = self._action(file_menu, "保存", self.save, "Ctrl+S", icon="save", switch=False)
        self._action(file_menu, "另存为", self.save_as, "Ctrl+Shift+S", switch=False)
        from . import artwork_library_panel
        artwork_library_panel.setup_menus(self.editor, file_menu, edit_menu)
        from . import industry_ui
        industry_ui.setup_menus(self.editor, draw_menu, edit_menu, view_menu)
        self._action(draw_menu, "雕塑笔刷…", tag_entry("draw.sculpt.brush",lambda: open_brush(self)))
        self._action(draw_menu, "雕塑着色与磨光…", tag_entry("draw.sculpt.effect",lambda: open_effect(self)))
        self._action(draw_menu, "几何雕塑与变形…", tag_entry("draw.sculpt.deform",lambda: open_deform(self)))
        self._action(draw_menu, "雕塑分层与保护…", tag_entry("draw.sculpt.layers",lambda: open_sculpt(self)))
        self._action(edit_menu, "三维模型交接…", tag_entry("edit.sculpt.handoff",lambda: open_sculpt_handoff(self)))
        self._action(edit_menu, "复核雕塑分层候选…", tag_entry("edit.sculpt.review",lambda: open_sculpt(self,review=True)))
        self._action(view_menu, "雕塑截面与属性…", tag_entry("view.sculpt.section",lambda: open_section(self)),switch=False)
        self._action(view_menu, "查看雕塑分层…", tag_entry("view.sculpt.layers",lambda: open_sculpt_inspection(self)),switch=False)
        self._action(draw_menu, "扫描网格交换与修复…", tag_entry("draw.scan_mesh",lambda: open_scan(self)))
        self._action(edit_menu, "复核网格候选…", tag_entry("edit.scan_mesh.review",lambda: open_scan(self,review=True)))
        self._action(view_menu, "检查三角网格…", tag_entry("view.scan_mesh",lambda: open_inspection(self)),switch=False)
        self._action(file_menu, "导出设计网格 OBJ…", tag_entry("file.scan_mesh.export",lambda: export_scan(self)),switch=False)
        self._action(draw_menu, "构造基础曲面…", tag_entry("draw.basic_surface",lambda: open_surface(self)))
        self._action(edit_menu, "复核基础曲面候选…", tag_entry("edit.basic_surface.review",lambda: open_surface(self,review=True)))
        self._action(view_menu, "基础曲面来源…", tag_entry("view.basic_surface.history",lambda: open_surface_history(self)),switch=False)
        self._action(draw_menu, "空间投影与截面线…", tag_entry("draw.spatial_curve", lambda: open_curve(self)))
        self._action(edit_menu, "复核空间曲线候选…", tag_entry("edit.spatial_curve.review", lambda: open_curve(self, review=True)))
        self._action(view_menu, "空间曲线来源…", tag_entry("view.spatial_curve.history", lambda: open_curve_history(self)), switch=False)
        self._action(draw_menu, "艺术曲面与纹理…", tag_entry("draw.art_surface", lambda: open_art_surface(self)))
        self._action(draw_menu, "区域与单线浮雕…", tag_entry("draw.section_relief", lambda: open_section_relief(self)))
        self._action(edit_menu, "复核艺术曲面候选…", tag_entry("edit.art_surface.review", lambda: open_art_surface(self, review=True)))
        self._action(edit_menu, "复核截面浮雕候选…", tag_entry("edit.section_relief.review", lambda: open_section_relief(self, review=True)))
        self._action(draw_menu, "图像转设计高度…", tag_entry("draw.image_height", lambda: open_image_height(self)))
        self._action(edit_menu, "复核图像高度候选…", tag_entry("edit.image_height.review", lambda: open_image_height(self, review=True)))
        from . import sheet_inventory_panel
        sheet_inventory_panel.setup_menus(self, view_menu, edit_menu)
        from .spatial_view_panel import open_spatial_view
        self._action(view_menu, "三维设计观察…", tag_entry("view.spatial.inspect", lambda: open_spatial_view(self)), switch=False)
        self._action(file_menu, RECOVERY_TITLE, tag_entry("file.recovery_review", lambda: self.open_recovery_review()),
                     switch=False)
        file_menu.addSeparator()
        import_dxf = self._action(file_menu, "导入 DXF", self.import_dxf, "Ctrl+I", icon="import", switch=False)
        self._action(file_menu, "预检 DXF…", self.preflight_dxf)
        self._action(file_menu, R12_SOURCE_IMPORT, tag_entry("file.r12_source_import", lambda: open_r12_source_import(self)))
        self._action(file_menu, R12_SOURCE_LOOKUP, tag_entry("file.r12_source_lookup", lambda: open_r12_source_lookup(self)))
        self._action(file_menu, R12_ROLE_REVIEW, tag_entry("file.r12_role_review", lambda: open_r12_role_review(self)))
        self._action(file_menu, "导入 JDP 5.21", self.import_jdp, switch=False)
        self._action(file_menu, "将 JDP 二维设计与浮雕载入空白工程…",
                     tag_entry("file.jdp_design_bundle",lambda:open_bundle(self)),switch=False)
        self._action(edit_menu, "复核 JDP 设计载入候选…",
                     tag_entry("edit.jdp_bundle.review",lambda:open_bundle(self,review=True)),switch=False)
        self._action(file_menu, "JDP 5.21：仅导入二维设计…", self.import_jdp_design_only, switch=False)
        self._action(file_menu, "JDP 5.21：只导入一个设计层…",
                     tag_entry("file.import_jdp_single_layer", lambda: import_design_layer(self)), switch=False)
        self._action(file_menu, "按层核对 JDP 原始对象…",
                     tag_entry("file.inspect_jdp_design_layer", lambda: browse_design_layers(self)), switch=False)
        self._action(file_menu, JDP_PROJECT_SOURCE_TITLE, tag_entry("file.jdp_project_sources", lambda: open_jdp_project_sources(self)), switch=False)
        self._action(file_menu, "JDP 5.21：追加浮雕网格…", self.import_jdp_height_grid)
        self._action(file_menu, "查看工程高度网格…", self.inspect_height_grids, switch=False)
        self._action(file_menu, HEIGHT_GRID_DATUM_TITLE, tag_entry("file.grid_datum", lambda: open_height_grid_datum(self)))
        self._action(file_menu, "预检 JDP 5.21…", self.preflight_jdp, switch=False)
        self._action(file_menu, "检查 JDP 图层与参考区段…", self.inspect_jdp_sections, switch=False)
        self._action(file_menu, "检查 ENG 参考结构…", self.inspect_eng_reference, switch=False)
        self._action(file_menu, "检查 ENG 块参考动作…", self.inspect_eng_block_motion, switch=False)
        self._action(file_menu, "文件交换能力与损失预检…",
                     tag_entry("file.exchange_review", lambda: self.review_file_exchange()), switch=False)
        export_dxf = self._action(file_menu, "导出 DXF", self.export, "Ctrl+E", icon="export")
        self._action(file_menu, "按图层导出 DXF", tag_entry("file.export_dxf_layers", lambda: self.export_layers()))
        self._action(file_menu, "导入图片描线…", self.open_trace_image)
        file_menu.addSeparator()
        self._action(file_menu, "退出工作台", tag_entry("file.close_window", lambda: self.close()), switch=False)
        self.undo_action = self._action(edit_menu, "撤销", tag_entry("history.undo", lambda: self.history(self.commands.undo)),
                                        "Ctrl+Z", icon="undo")
        self.redo_action = self._action(edit_menu, "重做", tag_entry("history.redo", lambda: self.history(self.commands.redo)),
                                        "Ctrl+Shift+Z", icon="redo")
        select_all = self._action(edit_menu, "全选", self.canvas.select_all, "Ctrl+A", switch=False)
        clear = self._action(edit_menu, "清空选区", self._cancel_pick_or_clear, "Esc", switch=False)
        candidates = self._action(edit_menu, SELECTION_CANDIDATES_TITLE, tag_entry("selection.candidates", lambda: open_selection_candidates(self)))
        self._action(edit_menu, EDIT_TRANSACTION_TITLE, tag_entry("edit.transaction", lambda: open_edit_transaction(self)))
        self._action(edit_menu, CHINESE_TASK_TITLE, tag_entry("edit.chinese", lambda: open_chinese_edit_task(self)))
        self.move_action = self._action(self.transform_menu, "移动所选", self.move)
        copy = self._action(self.transform_menu, "定距复制", self.copy_selection)
        self.align_action = self._action(self.transform_menu, "对齐", self.align_selection)
        array_action = self._action(self.transform_menu, "矩形阵列", self.array_selection)
        self.transform_actions = (
            self.move_action,
            copy,
            self._action(self.transform_menu, "旋转", self.rotate_selection),
            self._action(self.transform_menu, "镜像", self.mirror_selection),
            self._action(self.transform_menu, "等比缩放", self.scale_selection),
            array_action,
        )
        drawing = [
            self._action(draw_menu, title, callback)
            for title, callback in (("直线", self.add_line), ("鼠标画直线", self.editor.draw_line_on_canvas),
                                    ("圆", self.add_circle),
                                    ("鼠标画圆", self.editor.draw_circle_on_canvas),
                                    ("矩形", self.add_rectangle), ("鼠标画矩形", self.editor.draw_rectangle_on_canvas),
                                    ("圆角矩形", self.add_rounded_rectangle))
        ]
        drawing.append(self._action(draw_menu, CHINESE_DRAWING_TITLE, tag_entry("draw.chinese", lambda: open_chinese_drawing_task(self))))
        drawing.extend(self.editor.setup_menus(edit_menu, self.transform_menu, draw_menu, view_menu))
        fit = self._action(view_menu, "适合窗口", self.canvas.fit_all, "F", switch=False)
        zoom_in = self._action(view_menu, "放大", tag_entry("view.zoom_in", lambda: self.canvas.zoom(1.2)), switch=False)
        zoom_out = self._action(view_menu, "缩小", tag_entry("view.zoom_out", lambda: self.canvas.zoom(1 / 1.2)), switch=False)
        self.fit_selection_action = self._action(view_menu, "选择观察", tag_entry("view.fit_selection", lambda: self.fit_selected_view()), switch=False)
        self.window_view_action = self._action(view_menu, "窗口观察…", tag_entry("view.window", lambda: self.start_window_observation()), switch=False)
        self.previous_view_action = self._action(view_menu, "上次观察", tag_entry("view.previous", lambda: self.canvas.previous_view()), switch=False)
        redraw = self._action(view_menu, "重画", tag_entry("view.redraw", lambda: self.canvas.redraw_view()), switch=False)
        self.fit_selection_action.setEnabled(False)
        self.previous_view_action.setEnabled(False)
        self.inspector_action = self._action(view_menu, "显示属性面板", self._toggle_inspector, switch=False)
        self.assistant_action = self._action(
            view_menu, ASSISTANT_TITLE,
            tag_entry("view.builtin_assistant", lambda checked: self.assistant_dock.show_from_menu(checked)),
            switch=False)
        self.assistant_action.setCheckable(True)
        workspace_menu = view_menu.addMenu("工作面板")
        for page, title in zip(PAGES, ("对象属性", "图层与绘制图层", "已保存工序"), strict=True):
            self._action(workspace_menu, title,
                         tag_entry("view.workspace_" + page, lambda page=page: self.show_workspace_page(page)),
                         switch=False)
        self._action(workspace_menu, "重置窗口布局", self.reset_workspace_layout, switch=False)
        self._action(view_menu, HANDOFF_REVIEW_TITLE,
                     tag_entry("view.handoff_review", lambda: open_handoff_review(self)), switch=False)
        catalog = self._action(view_menu, "命令清单…", self.show_command_catalog, switch=False)
        help_menu = MenuSource(("帮助",), registrations)
        self._action(help_menu, "操作与故障帮助…", tag_entry("view.help", lambda: show_help(self)), switch=False)
        self.inspector_action.setCheckable(True)
        self.inspector_action.setChecked(True)

        menus = install_menus(self.menuBar(), registrations)
        self.transform_menu = menus[("变换",)]

        shell = WorkbenchBackdrop()
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(8, 4, 8, 8)
        layout.setSpacing(7)
        self.setCentralWidget(shell)

        header = QFrame(objectName="header")
        header.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 7, 14, 7)
        row.setSpacing(5)
        self.file_name = label("", "documentName")
        self.file_name.setTextFormat(Qt.TextFormat.PlainText)
        self.file_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(CommandTab("绘制与编辑", tool_families(
            [*drawing, self.move_action, copy, self.align_action, array_action])))
        row.addWidget(CommandTab("视图与选择", (("观察", (fit, self.fit_selection_action, self.window_view_action,
                       zoom_in, zoom_out, self.previous_view_action, redraw)), ("选择", (select_all, clear, candidates)),
                       ("查找命令", (catalog,)))))
        row.addSpacing(6)
        row.addWidget(self.file_name, 1)
        for group in ((open_project, save), (self.undo_action, self.redo_action), (export_dxf, import_dxf)):
            if group[0] is not open_project:
                row.addSpacing(5)
            for action in group:
                row.addWidget(self._button(action, primary=action is import_dxf))
        layout.addWidget(header)

        layout.addWidget(self.canvas, 1)

        self.inspector_dock = InspectorDock("工作面板", self)
        self.inspector_dock.setObjectName("workspaceInspectorDock")
        self.inspector_dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.inspector = QFrame(objectName="inspector")
        self.inspector.setAccessibleName("工程属性、图层与工序")
        container = QVBoxLayout(self.inspector)
        container.setContentsMargins(0, 0, 0, 0)
        self.workspace_tabs = QTabWidget(objectName="workspacePages")
        container.addWidget(self.workspace_tabs)
        properties = QWidget()
        properties_scroll = QScrollArea(objectName="workspacePropertiesScroll")
        properties_scroll.setWidgetResizable(True)
        properties_scroll.setFrameShape(QFrame.Shape.NoFrame)
        properties_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        panel = QVBoxLayout(properties)
        panel.setContentsMargins(16, 16, 16, 14)
        panel.setSpacing(8)
        panel.addWidget(label("工程统计", "section"))
        self.entity_label = label("", "count")
        panel.addWidget(self.entity_label)
        self.type_label = label("", "caption")
        self.type_label.setWordWrap(True)
        panel.addWidget(self.type_label)
        panel.addSpacing(11)
        panel.addWidget(rule())
        panel.addWidget(label("选区", "section"))
        self.selection_label = label("", "count")
        panel.addWidget(self.selection_label)
        self.selection_details = label("", "caption")
        self.selection_details.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_details.setWordWrap(True)
        self.selection_details.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        panel.addWidget(self.selection_details)
        self.geometry_review_button = QPushButton("查看二维几何精度", objectName="workspaceGeometryReview")
        self.geometry_review_button.clicked.connect(self._show_geometry_review)
        panel.addWidget(self.geometry_review_button)
        self.geometry_review_text = label("", "caption")
        self.geometry_review_text.setTextFormat(Qt.TextFormat.PlainText)
        self.geometry_review_text.setWordWrap(True)
        self.geometry_review_text.setVisible(False)
        panel.addWidget(self.geometry_review_text)
        self.workspace_style = QPushButton("编辑选区图层与色号…", objectName="workspaceSelectionStyle")
        self.workspace_style.clicked.connect(self._workspace_edit_style)
        panel.addWidget(self.workspace_style)
        self.workspace_group = QPushButton("定位分组…", objectName="workspaceLocateGroup")
        self.workspace_group.clicked.connect(self._workspace_locate_group)
        panel.addWidget(self.workspace_group)
        self.measure_title = label("", "caption")
        panel.addWidget(self.measure_title)
        self.measure_label = label("", "dimensions")
        panel.addWidget(self.measure_label)
        panel.addStretch()
        panel.addWidget(label("单位  毫米", "caption"))
        properties_scroll.setWidget(properties)
        self.workspace_tabs.addTab(properties_scroll, "属性")

        layers_page = QWidget()
        self.workspace_tabs.addTab(layers_page, "图层")
        panel = QVBoxLayout(layers_page)
        panel.setContentsMargins(14, 14, 14, 12)
        panel.addWidget(label("全部图层", "section"))
        self.layers_label = label("", "caption")
        self.layers_label.setTextFormat(Qt.TextFormat.PlainText)
        self.layers_label.setWordWrap(True)
        panel.addWidget(self.layers_label)
        self.layer_rows_model = LayerRowsModel(self)
        self.layer_list = QListView(objectName="workspaceLayerList")
        self.layer_list.setAccessibleName("全部图层：可见性、冻结、锁定、对象数量")
        self.layer_list.setModel(self.layer_rows_model)
        self.layer_list.setMinimumHeight(90)
        self.layer_list.setWordWrap(True)
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        panel.addWidget(self.layer_list, 1)
        self.workspace_layer_edit = QPushButton("编辑所选图层…", objectName="workspaceLayerEdit")
        self.workspace_layer_edit.clicked.connect(self._workspace_edit_layer)
        panel.addWidget(self.workspace_layer_edit)
        self.workspace_layer_activate = QPushButton("设为绘制图层", objectName="workspaceLayerActivate")
        self.workspace_layer_activate.clicked.connect(self._workspace_activate_layer)
        panel.addWidget(self.workspace_layer_activate)
        self.active_layer_box = QComboBox()
        self.active_layer_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.active_layer_box.setMinimumContentsLength(8)
        self.active_layer_box.currentTextChanged.connect(self._active_layer_changed)
        self.active_layer_box.setAccessibleName("绘制图层")
        panel.addWidget(label("绘制图层", "caption"))
        panel.addWidget(self.active_layer_box)
        self.active_layer_note = label("", "caption")
        self.active_layer_note.setTextFormat(Qt.TextFormat.PlainText)
        self.active_layer_note.setWordWrap(True)
        panel.addWidget(self.active_layer_note)
        self.layer_list.selectionModel().currentChanged.connect(self._update_layer_buttons)
        operations = QWidget()
        self.workspace_tabs.addTab(operations, "工序")
        op_layout = QVBoxLayout(operations)
        self.saved_count = label("", "section")
        op_layout.addWidget(self.saved_count)
        self.stored_operations = StoredOperations(self)
        saved_list = QListView(objectName="savedWorkspaceOperations")
        saved_list.setAccessibleName("已保存工序，按工程顺序，只读")
        saved_list.setModel(self.stored_operations)
        op_layout.addWidget(saved_list, 1)
        note = label("仅列出已保存工序；不检查过期状态，不计算或确认刀路。", "caption")
        note.setWordWrap(True)
        op_layout.addWidget(note)
        self.inspector.setMinimumWidth(195)
        self.inspector_dock.setWidget(self.inspector)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.inspector_dock)
        self.inspector_dock.user_closed.connect(lambda: self._toggle_inspector(False))
        self.inspector_dock.toggleViewAction().triggered.connect(self._toggle_inspector)

        status_frame = QFrame(objectName="status")
        status_frame.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        status_rows = QVBoxLayout(status_frame)
        status_rows.setContentsMargins(14, 6, 14, 6)
        status_rows.setSpacing(3)
        status_box = QHBoxLayout()
        status_rows.addLayout(status_box)
        self.status = label("就绪", "caption")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.bridge = label("Codex MCP  未启动", "caption")
        self.bridge.setAccessibleName("本地 MCP 桥接状态")
        self._update_bridge_feedback()
        self.coordinates = label("X —     Y —    mm", "caption")
        self.coordinates.setTextFormat(Qt.TextFormat.PlainText)
        self.coordinates.setAccessibleName("当前绘图坐标（毫米）")
        self.coordinates.setMinimumWidth(173)
        self.coordinates.setToolTip("中键拖动平移，滚轮以光标为锚点缩放。坐标单位毫米。")
        self.snap_enabled = QCheckBox("捕捉", objectName="snap")
        self.snap_enabled.setChecked(True)
        self.snap_enabled.setToolTip("拾取时寻找端点、中点和圆心")
        self.snap_enabled.toggled.connect(self._snap_options_changed)
        self.intersection_enabled = QCheckBox("交点", objectName="intersectionSnap")
        self.intersection_enabled.setToolTip("捕捉图线的交点")
        self.intersection_enabled.toggled.connect(self._snap_options_changed)
        self.snap_enabled.toggled.connect(self.intersection_enabled.setEnabled)
        status_box.addWidget(self.status, 1)
        status_box.addWidget(self.snap_enabled)
        status_box.addWidget(self.intersection_enabled)
        status_box.addWidget(self.bridge)
        status_box.addSpacing(16)
        status_box.addWidget(self.coordinates)

        # Keep one stable feedback row even while idle. It must not resize the
        # viewport between a mouse press and release or squeeze drawing buttons.
        capture_row = QHBoxLayout()
        status_rows.addLayout(capture_row)
        self.capture_label = label("拾取反馈：—", "caption")
        self.capture_label.setObjectName("captureFeedback")
        self.capture_label.setTextFormat(Qt.TextFormat.PlainText)
        self.capture_label.setAccessibleName("拾取类型与参考对象")
        self.capture_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        capture_row.addWidget(self.capture_label, 1)
        self.orthogonal_enabled = QCheckBox("正交", objectName="orthogonalSnap")
        self.orthogonal_enabled.setToolTip("仅约束鼠标画直线、多段线的下一点；显式键入坐标不受约束。")
        self.orthogonal_enabled.toggled.connect(self._snap_options_changed)
        capture_row.addWidget(self.orthogonal_enabled)
        self._drawing_button_row = QHBoxLayout()
        capture_row.addLayout(self._drawing_button_row)
        self.canvas.capture_feedback_changed.connect(self._update_capture_feedback)
        layout.addWidget(status_frame)

    def command_catalog(self):
        """Inspect the current entries without dispatching a command or changing the project."""
        return snapshot(self)

    def show_command_catalog(self):
        from .command_catalog_view import show_catalog
        show_catalog(self)

    def _toggle_inspector(self, visible: bool):
        self._inspector_preference = visible
        self._trace_hides_inspector = False  # explicit menu choice while tracing
        self._sync_inspector()

    def _sync_inspector(self):
        auto_visible = self.width() >= 1050 and not (hasattr(self, "trace_dock") and self.trace_dock.isVisible())
        visible = auto_visible if self._inspector_preference is None else self._inspector_preference
        visible = bool(visible and not self._trace_hides_inspector)
        self.inspector_dock.setVisible(visible)
        self.inspector_action.setChecked(visible)

    def show_workspace_page(self, page):
        self.workspace_tabs.setCurrentIndex(PAGES.index(page))
        self._toggle_inspector(True)
        self.inspector_dock.raise_()

    def reset_workspace_layout(self):
        self.workspace_layout.apply(Layout())
        self.status.setText("已恢复工作面板默认布局；工程、选区与当前命令不变。")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "inspector_dock") and self._inspector_preference is None:
            self._sync_inspector()

    def _trace_panel_visibility(self, visible):
        self._trace_hides_inspector = visible
        self.trace_panel.set_active(visible)
        self._sync_inspector()

    def _trace_changed(self):
        job = self.trace.job
        if job and job.id != self._presented_trace_id and job.guard["document_id"] == self.commands.document.id:
            self._presented_trace_id = job.id
            self.trace_dock.show()
        if job and job.applied:
            self.status.setText(f"已应用 {len(job.applied['entity_ids'])} 个线稿对象")

    def refresh(self):
        state = self.commands.get_document()
        document = self.commands.document
        new_document = document.id != self._rendered_id
        self._rendered_id = document.id
        context = document.id, document.revision, document.selection_epoch
        drawing = document.drawing
        selection = document.selection
        name = Path(state["path"]).name if state["path"] else "未命名工程"
        suffix = " · 未保存" if state["dirty"] else ""
        self.file_name.setText(f"{name}{suffix}    版本 {state['revision']}")
        self.file_name.setToolTip(self.file_name.text())
        installed = f" · {self._installed_version}" if self._installed_version else ""
        self.setWindowTitle(f"{name} | {PRODUCT_NAME}{installed}")
        if new_document:
            self.canvas.set_layout_frame()
        self.canvas.render(document.drawing, selection, fit=new_document)
        active_stamp = self._cam_stamp
        if active_stamp and active_stamp != (document.id, document.revision):
            self._cam_invalidate()
            if self._cam_dock is not None and self._cam_dock.isVisible():
                self._cam_status.setText("工程已变化，请重新计算预览。")
        if selection_refresh := self._cam_selection_refresh:
            selection_refresh()
        self.entity_label.setText(f"{state['entity_count']} 个对象")
        names = {"PATH_TEXT": "沿线文字", "EDITABLE_TEXT": "可编辑文字", "ELLIPSE": "解析椭圆", "POINT": "设计点", "LINE": "直线", "ARC": "圆弧", "CIRCLE": "圆", "POLYLINE": "多段线", "BEZIERPATH": "Bézier 路径", "CURVECHAIN": "原生多义曲线"}
        summary = "  ·  ".join(f"{count} {names[kind]}" for kind, count in state["entity_counts"].items())
        self.type_label.setText(summary)
        properties = selection_properties(drawing, selection)
        self._properties_snapshot = properties
        if getattr(self, "_properties_context", None) != context:
            self.geometry_review_text.clear()
            self.geometry_review_text.hide()
        self.geometry_review_button.setEnabled(properties.count == 1 and not properties.missing)
        self._properties_context = context
        self.selection_label.setText(f"{len(selection)} 个对象")
        self.selection_details.setVisible(bool(selection))
        if selection:
            type_text = mixed_text(properties.types, lambda kind: names.get(kind, kind))
            size_note = "（文字为排版字格，不是实测字形）" if {"EDITABLE_TEXT", "PATH_TEXT"}.intersection(properties.types.values) else ""
            group_text = mixed_text(properties.groups, lambda key: group_title(drawing, key))
            self.selection_details.setText(
                f"类型：{type_text}\n图层：{mixed_text(properties.layers)}" +
                f"\n自身 ACI：{mixed_text(properties.colors, aci_text)}" +
                f"\n直接分组：{group_text}" +
                f"\n单件外框{size_note}：{mixed_text(properties.sizes, size_text)}" +
                f"\n可编辑：{properties.editable_count}/{properties.count}" +
                (f" · 锁定 {properties.locked_count}" if properties.locked_count else "") +
                (f" · 不可见 {properties.hidden_count}" if properties.hidden_count else "") +
                (f" · 已失效 {properties.missing}" if properties.missing else ""))
            first_ids = properties.ids[:8]
            def distinct(field, format_value=str):
                values = "、".join(format_value(value) for value in field.values[:8])
                return values + ("… 其余未列出" if len(field.values) > 8 else "")
            details = ("有序选区 ID：\n" + "\n".join(first_ids) +
                ("\n… 其余未列出" if len(properties.ids) > len(first_ids) else "") +
                "\n图层：" + distinct(properties.layers) +
                "\n自身 ACI：" + distinct(properties.colors, aci_text) +
                "\n直接分组：" + distinct(properties.groups, lambda key: group_title(drawing, key)))
            from html import escape
            self.selection_details.setToolTip("<qt>" + escape(details).replace("\n", "<br>") + "</qt>")
        else:
            self.selection_details.clear()
            self.selection_details.setToolTip("")
        self.workspace_style.setEnabled(bool(properties.count and not properties.missing
                                               and properties.editable_count == properties.count))
        self.workspace_style.setToolTip("锁定或隐藏对象只读；整个不可写选区不会被部分修改。")
        self.workspace_group.setEnabled(bool(drawing.groups))
        title = "选区整体外框" if selection else "全图外框"
        measured_types = properties.types.values if selection else state["entity_counts"]
        self.measure_title.setText(title + ("（文字按字格）" if {"EDITABLE_TEXT", "PATH_TEXT"}.intersection(measured_types) else ""))
        if selection:
            dimensions = properties.overall_size
        else:
            bounds = self.commands.measure_bounds(document.id, list(self.canvas.items_by_id))["bounds"]
            dimensions = (bounds["width"], bounds["height"]) if bounds is not None else None
        self.measure_label.setText(size_text(dimensions) if dimensions is not None else
                                   ("无法表示" if selection else "—"))
        rows = layer_rows(drawing)
        self.layers_label.setText(f"{len(rows)} 层 · {sum(row.visible for row in rows)} 层可见")
        self.layers_label.setToolTip("层列表保留隐藏、冻结、锁定与未使用图层。")
        operations = document.drawing.cam_operations
        self.stored_operations.set_rows(operations)
        self.saved_count.setText(f"已保存工序：{len(operations)}")
        editable = [row.name for row in rows if row.editable]
        previous = self.active_layer_box.currentText()
        if new_document or editable != [self.active_layer_box.itemText(index)
                                        for index in range(self.active_layer_box.count())]:
            chosen = "0" if new_document else previous
            canonical = next((name for name in editable if name.casefold() == chosen.casefold()), None)
            with QSignalBlocker(self.active_layer_box):
                self.active_layer_box.clear()
                self.active_layer_box.addItems(editable)
                if canonical is not None:
                    self.active_layer_box.setCurrentText(canonical)
        self.active_layer_box.setEnabled(bool(editable))
        active = self.active_layer_box.currentText()
        self._set_active_layer_note(previous if not new_document else "")
        self.layer_rows_model.set_rows(rows, context[:2], active)
        self._update_layer_buttons()
        for action in self.transform_actions:
            action.setEnabled(bool(selection))
        self.align_action.setEnabled(len(selection) >= 2)
        self.undo_action.setEnabled(state["can_undo"])
        self.redo_action.setEnabled(state["can_redo"])
        history = document.history_status
        self.undo_action.setToolTip(f"撤销 · Ctrl+Z · 可撤销 {history['undo_steps']} 步")
        self.redo_action.setToolTip(f"重做 · Ctrl+Shift+Z · 可重做 {history['redo_steps']} 步")
        if self._operation_form is not None:
            self._form_is_current(self._operation_form)
        if self._pick_guard is not None and self._pick_guard != self.commands.guard():
            self.canvas.cancel_pick()
        self.trace.refresh_document()
        if new_document:
            self.trace_panel.refresh()
        self.update_view_status()
        self._document_refreshed.emit()

    def _set_active_layer_note(self, previous=""):
        active = self.active_layer_box.currentText()
        if not active:
            text = "没有可编辑绘制图层；需先显示或解锁一层。"
        elif previous and previous.casefold() != active.casefold():
            text = f"原绘制层不可用，已切换到 {active}。"
        else:
            text = f"当前绘制层：{active}"
        self.active_layer_note.setText(text)

    def _chosen_layer_row(self):
        doc = self.commands.document
        return self.layer_rows_model.row_at(self.layer_list.currentIndex(), (doc.id, doc.revision))

    def _update_layer_buttons(self, *_):
        row = self._chosen_layer_row()
        self.workspace_layer_edit.setEnabled(row is not None)
        self.workspace_layer_activate.setEnabled(bool(row and row.editable
                                                     and row.name != self.active_layer_box.currentText()))

    def _workspace_edit_layer(self):
        row = self._chosen_layer_row()
        if row is not None:
            self.editor.edit_layer(initial_name=row.name, expected_context=self._context_stamp())

    def _workspace_activate_layer(self):
        row = self._chosen_layer_row()
        if row is None or not row.editable:
            self.status.setText("请选择可见且未锁定的图层。")
            return
        index = self.active_layer_box.findText(row.name)
        if index >= 0:
            self.active_layer_box.setCurrentIndex(index)

    def _show_geometry_review(self):
        from .geometry_review import display_review
        current = self._context_stamp()
        ids = self._properties_snapshot.ids
        if self._properties_context != current or len(ids) != 1:
            return
        try:
            result = self.commands.get_entity(current[0], ids[0], review_precision=True, expected_revision=current[1])
        except WorkbenchError as error:
            self.status.setText(str(error))
            return
        if self._context_stamp() == current:
            self.geometry_review_text.setText(display_review(result["geometry_review"]))
            self.geometry_review_text.show()

    def _workspace_edit_style(self):
        if self._properties_context == self._context_stamp() and self.workspace_style.isEnabled():
            self.editor.set_style()

    def _workspace_locate_group(self):
        if self._properties_context != self._context_stamp():
            self.status.setText("选区已变化，请重新定位分组。")
            return
        group = self._properties_snapshot.groups
        self.editor.group_action("选择分组", initial_group=group.value if group.kind == "same" else None,
                                 explicit=True, expected_context=self._context_stamp())

    def _context_stamp(self):
        doc = self.commands.document
        return doc.id, doc.revision, doc.selection_epoch

    def _retire_cam_panel(self):
        dock = self._cam_dock
        if dock is not None:
            self._cam_invalidate()
            self._cam_dock = None
            self._cam_selection_refresh = None
            self._cam_invalidate = None
            dock.hide()
            self.removeDockWidget(dock)
            dock.deleteLater()

    def _switch_command(self):
        """Move ownership before callbacks can reopen or repaint the outgoing tool."""
        if self._switching_command:
            return False
        self._switching_command = True
        self.commands.cancel_pending_preview()
        self._command_serial += 1
        try:
            if self._handoff_review is not None:
                self._handoff_review.invalidate()
            if self._operation_impact_review is not None:
                self._operation_impact_review.invalidate()
            dialog = self._operation_form
            if dialog is not None:
                self._clear_form_preview(dialog)
            self._operation_form = None
            self._operation_context = None
            self.canvas.cancel_pick()
            self._pick_guard = None
            self._form_pick_owner = None
            if dialog is not None:
                dialog.reject()
            self._retire_cam_panel()
            self.canvas.clear_command_preview()
        finally:
            self._switching_command = False
        return True

    def _cancel_pick_or_clear(self):
        if self.canvas.cancel_window_observation():
            self.status.setText("已退出窗口观察")
            return
        if self.canvas.cancel_pick():
            return
        if self._operation_form is not None or (self._cam_dock is not None and not self._cam_dock.isHidden()):
            self._switch_command()
            self.status.setText("已取消当前命令")
        else:
            self.canvas.clear_command_preview()
            self.commands.select_entities([])

    def _show_drawing_buttons(self, finish_caption=None, *,
                              cancel_caption="取消绘制", cancel_name="cancelCanvasDrawing", coordinate_anchor=None):
        # Give each draft its own controls. An old click must not act on a new picker.
        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)

        def add(caption, name, callback):
            button = QPushButton(caption, objectName=name)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.setAutoDefault(False)
            row.addWidget(button)
            button.clicked.connect(lambda: self._drawing_buttons is buttons and callback())
            return button

        finish = None
        if finish_caption is not None:
            finish = add(finish_caption, "finishCanvasDrawing", self.canvas.accept_pick)
            finish.setEnabled(False)
        if coordinate_anchor is not None:
            entry = add("输入坐标…", "enterCanvasPoint",
                        lambda: self._enter_drawing_point(buttons, coordinate_anchor()))
            entry.setToolTip("输入绝对坐标、相对坐标或极坐标；不会再捕捉或正交投影。")
        add(cancel_caption, cancel_name, self.canvas.cancel_pick)
        self._drawing_buttons = buttons
        self._drawing_button_row.addWidget(buttons)
        return buttons, finish

    def _enter_drawing_point(self, buttons, anchor):
        if self._drawing_buttons is not buttons or not self.canvas.point_picking:
            return
        generation = self.canvas.pick_generation
        before = self._context_stamp(), self._command_serial, self._active_layer_serial

        def current():
            return (self._drawing_buttons is buttons and self.canvas.point_picking
                    and self.canvas.pick_generation == generation
                    and before == (self._context_stamp(), self._command_serial, self._active_layer_serial))

        base = "尚无上一点，只能输入绝对坐标。" if anchor is None else f"上一点：{anchor[0]}, {anchor[1]} mm"
        text, accepted = QInputDialog.getText(
            self, "输入精确点", f"绝对 X,Y；相对 @dX,dY；极坐标 ~长度,角度（mm/度）\n{base}")
        if not accepted or not current():
            return
        try:
            value = parse_point_entry(text, anchor)
        except ValueError as error:
            if current():
                self.show_error(WorkbenchError("INVALID_ARGUMENT", "精确点输入无效。"), stage="point")
            return
        if current():
            self.canvas.submit_point(value, generation)

    def _retire_drawing_buttons(self, buttons):
        if self._drawing_buttons is not buttons:
            return False
        self._drawing_buttons = None
        self._drawing_button_row.removeWidget(buttons)
        buttons.hide()
        buttons.deleteLater()
        return True

    def _active_layer_changed(self, _):
        self._active_layer_serial += 1
        generation = self.canvas.pick_generation
        if (dialog := self._operation_form) is not None:
            if getattr(dialog, "_diagnostic_marks", False):
                self._invalidate_form(dialog, "当前绘制图层已变化，请关闭并重新打开此命令。")
            else:
                self._clear_form_preview(dialog)
                # Numeric forms can be retained, but a pending point and prior
                # preview must not silently move to a newly chosen drawing layer.
                if self._operation_form is dialog and self.canvas.pick_generation == generation:
                    self.canvas.cancel_pick()
        elif self._drawing_buttons is not None:
            self.canvas.cancel_pick()
        self._set_active_layer_note()
        self.layer_rows_model.set_active(self.active_layer_box.currentText())
        self._update_layer_buttons()

    def active_layer(self) -> str:
        return self.active_layer_box.currentText() or "0"

    def _snap_options_changed(self, _checked):
        self.canvas.invalidate_pick_feedback()
        self._update_capture_feedback()

    def _update_capture_feedback(self):
        hit = self.canvas.capture_feedback()
        if hit is None:
            waiting = "等待点" if self.canvas.point_picking else "等待对象" if self.canvas.picking else "—"
            self.capture_label.setText(f"拾取反馈：{waiting}")
            self.capture_label.setToolTip("仅显示当前拾取，不写入工程。")
            return

        label_text = {"endpoint": "端点", "midpoint": "中点", "center": "圆心",
                      "intersection": "交点", "orthogonal": "正交", "free": "自由落点"}[hit["kind"]]
        if axis := hit.get("orthogonal_axis"):
            label_text += " · 水平" if axis == "horizontal" else " · 竖直"
        refs = hit.get("entity_ids") or ([hit["entity_id"]] if hit.get("entity_id") else [])
        short_refs = "、".join(key[:8] + ("…" if len(key) > 8 else "") for key in refs)
        x, y = hit["point_mm"]
        detail = f"拾取反馈：{label_text}"
        if refs:
            detail += f" · 参考 {short_refs}"
        self.capture_label.setText(detail)
        self.capture_label.setToolTip(f"{label_text}\n精确坐标：{x!r}, {y!r} mm" +
                                      ("\n参考对象 ID：" + "、".join(refs) if refs else ""))

    def snap(self, guard, position, tolerance, *, anchor=None):
        hit = None
        if self.snap_enabled.isChecked():
            kinds = tuple(SNAP_ORDER) if self.intersection_enabled.isChecked() else DEFAULT_SNAP_KINDS
            hit = self.commands.snap_point(guard["document_id"], position, tolerance, kinds)["hit"]
        return resolve_mouse_snap(position, hit, anchor if self.orthogonal_enabled.isChecked() else None)

    def fit_selected_view(self):
        self.canvas.fit_selection()

    def start_window_observation(self):
        if self._operation_form is not None or self._cam_dock is not None or self.canvas.picking:
            self.status.setText("先完成或取消当前命令，再进入窗口观察；中键平移、滚轮缩放仍可使用。")
            return
        self.canvas.begin_window_observation()

    def clear_position(self):
        self.coordinates.setText("X —     Y —    mm")

    def show_position(self, x: float, y: float):
        scale = self.canvas.transform().m11()
        self.coordinates.setText(f"X {coordinate_text(x, scale)}    Y {coordinate_text(y, scale)}    mm")

    def update_view_status(self):
        view = self.canvas.view_summary()
        document = self.commands.document
        self.fit_selection_action.setEnabled(any(key in self.canvas.items_by_id for key in document.selection))
        self.previous_view_action.setEnabled(bool(view and view["can_previous"]))
        terms = "中键拖动平移，滚轮以光标为锚点缩放；菜单放大/缩小以中心为锚点。"
        if view is None:
            self.clear_position()
            self.coordinates.setToolTip(terms + "\n视口暂不可表达该坐标。")
        else:
            factor = view["logical_pixels_per_mm"]
            left, bottom, right, top = view["visible_bounds_mm"]
            self.coordinates.setToolTip(terms +
                f"\nX [{coordinate_text(left, factor)}, {coordinate_text(right, factor)}] mm" +
                f"\nY [{coordinate_text(bottom, factor)}, {coordinate_text(top, factor)}] mm" +
                f"\n{factor:.6g} 逻辑像素/mm（非屏幕物理 1:1）")

    def show_error(self, error, *, stage="general"):
        show_feedback_error(self, error, stage)

    def set_bridge_ready(self, ready=True):
        # A listening socket is not proof an external client is attached or authorized.
        was_ready = self._bridge_ready
        self._bridge_ready = ready
        if not ready:
            self._bridge_activity = ""
            self._bridge_session = "LISTENER_STOPPED"
        elif not was_ready:
            self._bridge_session = "NO_REQUEST"
        self.bridge.setObjectName("ready" if ready else "caption")
        self.bridge.style().unpolish(self.bridge)
        self.bridge.style().polish(self.bridge)
        self.bridge.setText("Codex MCP  可连接" if ready else "Codex MCP  未启动")
        self._update_bridge_feedback()

    def set_bridge_activity(self, code):
        self._bridge_activity = safe_activity(code) if self._bridge_ready else ""
        self._update_bridge_feedback()

    def set_bridge_session(self, state):
        self._bridge_session = safe_session(state) if self._bridge_ready else "LISTENER_STOPPED"
        self._update_bridge_feedback()

    def _update_bridge_feedback(self):
        activity = self._bridge_activity
        recent = ("；最近一次本地请求已处理" if activity == "OK" else
                  f"；最近一次本地处理结果：{activity}" if activity else "；尚无本次监听处理记录")
        self.bridge.setToolTip("工作台窗口已启动；" +
                               ("本地监听已启动" if self._bridge_ready else "本地监听未启动") + recent +
                               "；" + session_text(self._bridge_session) +
                               "；工作区键：" + workspace_key(self.workspace) +
                               "；没有确认外部客户端连接身份，持久会话状态未知，不代表已获得模型或写入授权。")
        if self._handoff_review is not None:
            self._handoff_review.update_connection()

    def _replacement_choice(self, *, allow_discard_for_new=False):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("新建工程" if allow_discard_for_new else "保存修改")
        dialog.setText("当前工程有未保存的编辑。")
        save = dialog.addButton("保存", QMessageBox.ButtonRole.AcceptRole)
        discard = None
        if allow_discard_for_new:
            discard = dialog.addButton("不保存并新建", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        choice = dialog.clickedButton()
        if choice is save:
            return "save"
        if discard is not None and choice is discard:
            return "discard"
        return "cancel"

    def _file_context(self):
        return self._context_stamp(), self._command_serial, self.commands.document.project_path

    def _check_file_context(self, before, *, allow_first_save=False):
        current = self._file_context()
        if (current[:2] != before[:2] or
                (current[2] != before[2] and not (allow_first_save and before[2] is None))):
            raise WorkbenchError("STALE_DOCUMENT", "工程、选区、命令或保存路径已变化，请重新操作。")

    def _unsaved_decision(self, *, for_new=False):
        if not self.commands.document.dirty:
            return "clean"
        before = self._file_context()
        choice = self._replacement_choice(allow_discard_for_new=for_new)
        if choice not in (("save", "discard") if for_new else ("save",)):
            return None
        self._check_file_context(before)
        if choice == "save":
            if not self.save():
                return None
            self._check_file_context(before, allow_first_save=True)
            if self.commands.document.dirty:
                raise WorkbenchError("UNSAVED_CHANGES", "当前工程仍有未保存的修改。")
        return choice

    def _permit_replace(self) -> bool:
        try:
            return self._unsaved_decision() is not None
        except WorkbenchError as error:
            self.show_error(error)
            return False

    def _choose_replacement(self, title, file_filter):
        if not self._permit_replace():
            return None
        guard, before = self.commands.guard(), self._file_context()
        filename, _ = QFileDialog.getOpenFileName(self, title, str(self.workspace), file_filter)
        if not filename:
            return None
        try:
            self._check_file_context(before)
        except WorkbenchError as error:
            self.show_error(error)
            return None
        return filename, guard

    def _apply_file_read(self, reader, filename, guard, **options):
        # Keep the outgoing tool intact on cancel, parse failure or stale input.
        # A refresh callback may already have started a command in the new drawing.
        owner = self._command_serial
        result = reader(filename, **guard, **options)
        if self.commands.document.id == result["document_id"] and owner == self._command_serial:
            self._switch_command()
        return result

    def enable_recovery(self, root, *, offer_startup=False):
        # Called only by real startup after the workspace lock, or a local test
        # with an explicitly injected temporary directory. No MCP entry.
        if self._recovery is not None or root is None:
            return
        try:
            self._recovery = RecoveryController(self, RecoveryStore(self.workspace, Path(root)))
        except (OSError, WorkbenchError, RuntimeError):
            self.status.setText("本机恢复目录不可用；仍可正常手工保存。")
            return
        if offer_startup:
            QTimer.singleShot(0, self._recovery.startup_offer)

    def open_recovery_review(self):
        if self._recovery is None:
            self.status.setText("本机恢复仓尚未启用；正常保存和另存为不受影响。")
            return
        self._recovery.open_review()

    def new_project(self):
        if self._new_project_pending:
            return
        self._new_project_pending = True
        guard = self.commands.guard()
        stamp = self._context_stamp()
        owner = self._command_serial

        def recheck(expected_owner):
            if self._context_stamp() != stamp or self._command_serial != expected_owner:
                raise WorkbenchError("STALE_DOCUMENT", "新建期间工程、选区或命令已变化，请重新操作。")

        try:
            choice = self._unsaved_decision(for_new=True)
            if choice is None:
                return
            recheck(owner)
            if self._switch_command():
                recheck(owner + 1)
                self.commands.new_blank_project(discard_unsaved=(choice == "discard"), **guard)
                if choice == "discard" and self._recovery is not None:
                    self._recovery.discard_document(guard["document_id"])
                self.status.setText("已新建空白工程")
        except WorkbenchError as error:
            self.show_error(error)
        finally:
            self._new_project_pending = False

    def import_dxf(self):
        if source := self._choose_replacement("导入 DXF", "DXF (*.dxf)"):
            self.load_dxf(*source)

    def preflight_dxf(self):
        filename, _ = QFileDialog.getOpenFileName(self, "预检 DXF", str(self.workspace), "DXF (*.dxf)")
        if not filename:
            return
        widgets = self._command_form("DXF 导入预检")
        if widgets is None:
            return
        dialog, layout, form = widgets
        source = Path(filename)
        dialog.resize(590, 560)
        name = QLabel(source.name)
        name.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow("文件", name)
        unit = QComboBox(objectName="dxfPreflightUnit")
        for text, value in (("自动识别", None), ("毫米 (mm)", "mm"), ("厘米 (cm)", "cm"),
                            ("米 (m)", "m"), ("英寸 (in)", "in"), ("英尺 (ft)", "ft")):
            unit.addItem(text, value)
        form.addRow("来源单位", unit)
        state = QCheckBox("保留隐藏、冻结和锁定状态", objectName="dxfPreflightPreserve")
        state.setChecked(True)
        form.addRow("图层", state)
        blocks = QCheckBox("展开内部二维图块（默认仅平移）", objectName="dxfPreflightBlocks")
        turns = QCheckBox("允许图块旋转 90°、180°、270°", objectName="dxfPreflightQuarterTurns")
        scaling = QCheckBox("接受文件中的正等比缩放", objectName="dxfPreflightUniformScale")
        scaling.setToolTip("仅使用 DXF 里已写入的倍率，不修改源文件，不接受镜像或非等比缩放。")
        extensions = (turns, scaling)
        form.addRow("图块", blocks)
        for extension in extensions:
            extension.setEnabled(False)
            form.addRow("", extension)
        report = QPlainTextEdit(objectName="dxfPreflightReport")
        report.setReadOnly(True)
        layout.addWidget(report)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        inspect_button = buttons.addButton("重新预检", QDialogButtonBox.ButtonRole.ActionRole)
        inspect_button.setObjectName("dxfPreflightInspect")
        confirm = buttons.addButton("按本次预检设置导入", QDialogButtonBox.ButtonRole.ActionRole)
        confirm.setObjectName("dxfPreflightImport")
        confirm.setAutoDefault(False)
        confirm.setEnabled(False)
        layout.addWidget(buttons)
        approval = None

        def settings():
            return dict(source_unit=unit.currentData(), preserve_layer_state=state.isChecked(),
                        flatten_translated_blocks=blocks.isChecked(), allow_quarter_turn_blocks=turns.isChecked(),
                        allow_uniform_scale_blocks=scaling.isChecked())

        def reset(message=None):
            nonlocal approval
            approval = None
            confirm.setEnabled(False)
            if message:
                report.setPlainText(message)

        def inspect():
            nonlocal approval
            reset()
            opts = settings()
            guard = self.commands.guard()
            try:
                digest = storage.dxf_source_sha256(source)
                data = self.commands.preflight_dxf(source, **opts)
                storage.require_dxf_source(source, digest)
            except WorkbenchError as error:
                reset(f"{error.code}：{error}")
                return
            report.setPlainText(_dxf_preflight_text(data))
            if data["ready_to_import"]:
                approval = (opts, guard, digest)
                confirm.setEnabled(True)

        def options_changed():
            reset("预检选项已改，请重新预检。")

        def blocks_changed(checked):
            for extension in extensions:
                extension.setEnabled(checked)
                if not checked:
                    with QSignalBlocker(extension):
                        extension.setChecked(False)
            options_changed()

        def document_changed():
            if approval is not None and self.commands.guard() != approval[1]:
                reset("当前工程已变化，请重新预检。")

        def apply():
            ready = approval
            if ready is None:
                return
            opts, guard, digest = ready
            if settings() != opts:
                options_changed()
                return
            if self.commands.guard() != guard:
                document_changed()
                return
            try:
                storage.require_dxf_source(source, digest)
                if not self._permit_replace():
                    return
                # The save prompt can dispatch events (including MCP), so recheck after it.
                if approval is not ready or self._operation_form is not dialog:
                    return
                if settings() != opts:
                    options_changed()
                    return
                if self.commands.guard() != guard:
                    document_changed()
                    return
                reset()
                self.commands.import_dxf(source, **guard, **opts, _previewed_source_sha256=digest)
            except WorkbenchError as error:
                reset(f"{error.code}：{error}")
                return
            self.status.setText(f"已导入 {source.name}")
            dialog.accept()

        unit.currentIndexChanged.connect(options_changed)
        state.toggled.connect(options_changed)
        blocks.toggled.connect(blocks_changed)
        for extension in extensions:
            extension.toggled.connect(options_changed)
        buttons.rejected.connect(dialog.reject)
        inspect_button.clicked.connect(inspect)
        confirm.clicked.connect(apply)
        self._document_refreshed.connect(document_changed)
        dialog.finished.connect(lambda _: self._document_refreshed.disconnect(document_changed))
        inspect()
        dialog.open()

    def load_dxf(self, filename: Path | str, guard: dict, source_unit: str | None = None):
        try:
            try:
                self._apply_file_read(self.commands.import_dxf, filename, guard,
                                      source_unit=source_unit, preserve_layer_state=True)
            except WorkbenchError as error:
                if error.code != "UNIT_REQUIRED" or source_unit is not None:
                    raise
                options = {"毫米 (mm)": "mm", "厘米 (cm)": "cm", "米 (m)": "m",
                           "英寸 (in)": "in", "英尺 (ft)": "ft"}
                before = self._file_context()
                unit, chosen = QInputDialog.getItem(self, "DXF 来源单位",
                                                  "请指定图纸的来源单位", list(options), editable=False)
                if not chosen:
                    return
                self._check_file_context(before)
                self._apply_file_read(self.commands.import_dxf, filename, guard,
                                      source_unit=options[unit], preserve_layer_state=True)
            self.status.setText(f"已导入 {Path(filename).name}")
        except WorkbenchError as error:
            self.show_error(error)

    def preflight_jdp(self):
        filename, _ = QFileDialog.getOpenFileName(self, "预检 JDP 5.21", str(self.workspace), "JDP (*.jdp)")
        if not filename:
            return
        source = Path(filename)
        try:
            text = _jdp_preflight_text(self.commands.preflight_jdp(source))
        except WorkbenchError as error:
            text = f"预检未完成，未导入。\n{error.code}：{error}"
        self._jdp_read_only_report(source, "JDP 5.21 导入预检", text, prefix="jdpPreflight")

    def inspect_jdp_sections(self):
        filename, _ = QFileDialog.getOpenFileName(self, "检查 JDP 图层与参考区段",
                                                   str(self.workspace), "JDP (*.jdp)")
        if not filename:
            return
        source = Path(filename)
        try:
            report = self.commands.inspect_jdp_sections(source, limit=512)
            rows = [f"二维对象 {report['planar_count']} · 分组 {report['group_count']}",
                    f"浮雕 {report['relief_count']} · 已有路径 {report['reference_path_count']}",
                    "检查区段边界和二维对象，不引入已有路径，不表示整份图纸可导入。", ""]
            rows.extend(f"{row['name']}：{row['top_level_objects']} 个顶层记录" for row in report["layers"])
            rows.append(f"二维阻塞对象 {report['design_blocker_count']} 个（最多显示前 512 个，序号从 0 开始）")
            for item in report["design_blockers"]:
                location = "/".join(map(str, item["index_path"]))
                rows.append(f"{item['layer']} [{location}] 0x{item['object_offset']:X} {item['message']}")
            text = "\n".join(rows)
        except WorkbenchError as error:
            text = f"检查未完成，未导入。\n{error.code}：{error}"
        self._jdp_read_only_report(source, "JDP 图层与参考区段", text, prefix="jdpSections")

    def inspect_eng_reference(self):
        filename, _ = QFileDialog.getOpenFileName(self, "检查 ENG 参考结构", str(self.workspace), "ENG (*.eng *.ENG)")
        if not filename:
            return
        source = Path(filename)
        try:
            snapshot = self.commands.read_eng_reference_snapshot(source)
        except WorkbenchError as error:
            text = f"检查未完成，未导入。\n{error.code}：{error}"
            self._jdp_read_only_report(source, "ENG 参考结构", text, prefix="engReference")
            return

        page_count = (len(snapshot.blocks) + ENG_PAGE - 1) // ENG_PAGE

        def render_page(page):
            offset = page * ENG_PAGE
            report = snapshot.report(offset=offset)
            rows = [
                "只读参考：未解码有序刀路、圆弧或事件，不导入工程，不生成加工文件。",
                "翻页使用打开时的结构快照；如需查看最新文件，请关闭报告后重新检查。",
                f"JDP-ENG {report['version']} · 刀具 {len(report['tools'])} · 数据块 {report['block_count']}",
                f"首段未解码数据：0x{report['first_undecoded_offset']:X}",
                "查看已证实的单块动作，请使用「检查 ENG 块参考动作」。",
                "", "刀表：",
            ]
            # Up to nine significant digits are enough to distinguish binary32 values.
            rows.extend(f"[{row['index']}] {row['name']} · 刀径 {row['diameter_mm']:.9g} mm"
                        for row in report["tools"])
            rows.extend(["", f"块（文件顺序，命令数量仅为声明） · 第 {page + 1}/{page_count} 页："])
            rows.extend(f"[{row['index']}] 0x{row['offset']:X} · 刀 {row['tool_index']} · "
                        f"编码 {row['coding_mode']} · {row['encoded_command_count']} 条申报命令"
                        for row in report["blocks"])
            return "\n".join(rows)

        self._jdp_read_only_report(source, "ENG 参考结构", render_page(0), prefix="engReference",
                                   page_count=page_count, render_page=render_page)

    def inspect_eng_block_motion(self):
        title = "ENG 块参考动作（只读）"
        filename, _ = QFileDialog.getOpenFileName(self, title, str(self.workspace), "ENG (*.eng *.ENG)")
        if not filename:
            return
        source = Path(filename)
        try:
            envelope = self.commands.read_eng_reference_snapshot(source)
            index, chosen = QInputDialog.getInt(self, title, "选择零基块索引（第一块为 0）",
                                                0, 0, len(envelope.blocks) - 1, 1)
            if not chosen:
                return
            snapshot = self.commands.read_eng_motion_snapshot(source, index, snapshot_id=envelope.snapshot_id)
        except WorkbenchError as error:
            self._jdp_read_only_report(source, title, f"检查未完成，未导入。\n{error.code}：{error}",
                                       prefix="engBlockMotion")
            return

        page_count = (len(snapshot.records) + ENG_PAGE - 1) // ENG_PAGE

        def values(positions):
            return "(" + ", ".join(f"{value:.9g}" for value in positions) + ")"

        def render(page):
            report = snapshot.report(offset=page * ENG_PAGE)
            anchor = report["block_start"]
            rows = [
                "仅此块参考动作。没有导入、生成或执行加工路径；不连接不同数据块。",
                "翻页使用打开时的动作快照，如需最新文件，请关闭后重新检查。",
                f"块 {index} · 刀索引 {report['tool']['index']} · {report['record_count']} 条可读记录",
                f"块起点 0x{anchor['offset']:X} · {values(anchor['xyz_mm'])} mm（参考坐标）",
            ]
            change = report["tool_index_change"]
            if change:
                rows.append(f"块头刀索引改变：{change['previous_tool_index']} → {change['tool_index']}（不是换刀指令）。")
            rows.extend(["", f"记录 · 第 {page + 1}/{page_count} 页："])
            for row in report["records"]:
                coords = values(row["start_xyz_mm"]) + " → " + values(row["xyz_mm"])
                if row["kind"] == "arc":
                    summary = (f"XY 圆弧 · {coords} · 圆心 {values(row['center_xy_mm'])}"
                               f" · 扫角 {row['sweep_deg']:+.9g}°")
                else:
                    summary = "直线 · " + coords
                rows.append(f"0x{row['offset']:X} · {summary}")
            return "\n".join(rows)

        self._jdp_read_only_report(source, title, render(0), prefix="engBlockMotion",
                                   page_count=page_count, render_page=render)

    def _jdp_read_only_report(self, source, title, text, *, prefix, page_count=1, render_page=None):
        # A read-only report must not cancel a pending canvas pick or clear its preview.
        dialog = QDialog(self, objectName=prefix + "Dialog")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.setWindowTitle(title)
        dialog.resize(660, 500)
        layout = QVBoxLayout(dialog)
        name = QLabel(source.name, objectName=prefix + "File")
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setWordWrap(True)
        layout.addWidget(name)
        report = QPlainTextEdit(objectName=prefix + "Report")
        report.setReadOnly(True)
        report.setPlainText(text)
        layout.addWidget(report)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        if page_count > 1:
            previous = buttons.addButton("上一页", QDialogButtonBox.ButtonRole.ActionRole)
            previous.setObjectName(prefix + "PreviousPage")
            following = buttons.addButton("下一页", QDialogButtonBox.ButtonRole.ActionRole)
            following.setObjectName(prefix + "NextPage")
            current = 0
            previous.setEnabled(False)

            def move_page(step):
                nonlocal current
                target = current + step
                if 0 <= target < page_count:
                    report.setPlainText(render_page(target))
                    current = target
                    previous.setEnabled(current > 0)
                    following.setEnabled(current + 1 < page_count)

            previous.clicked.connect(lambda: move_page(-1))
            following.clicked.connect(lambda: move_page(1))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.open()

    def import_jdp(self):
        if source := self._choose_replacement("导入 JDP 5.21", "JDP (*.jdp)"):
            self.load_jdp(*source)

    def import_jdp_design_only(self):
        source = self._choose_replacement("JDP 5.21：仅导入二维设计", "JDP (*.jdp)")
        if not source:
            return
        try:
            result = self._apply_file_read(self.commands.import_jdp_design_only, *source)["jdp_import"]
            self.status.setText(f"已导入 {result['imported_planar_count']} 个二维对象；"
                                f"未导入 {result['omitted_relief_count']} 个浮雕、"
                                f"{result['omitted_recorded_path_count']} 条已有路径。")
        except WorkbenchError as error:
            self.show_error(error)

    def import_jdp_height_grid(self):
        open_jdp_relief_selection(self)

    def inspect_height_grids(self):
        rows = self.commands.list_height_grids(self.commands.document.id)["height_grids"]
        text = []
        for index, row in enumerate(rows, 1):
            text.extend((grid_caption(index, row), grid_evidence(row), ""))
        self._jdp_read_only_report(Path("当前工程"), "工程高度网格",
                                   "\n".join(text) if text else "当前工程没有高度网格。",
                                   prefix="heightGrids")

    def load_jdp(self, filename, guard, source_unit=None):
        try:
            self._apply_file_read(self.commands.import_jdp, filename, guard, source_unit=source_unit)
            self.status.setText(f"已读入 {Path(filename).name} · 可另存为工作台工程")
        except WorkbenchError as error:
            self.show_error(error)

    def open_project(self):
        source = self._choose_replacement("打开工程", "工作台工程 (*.cad.json)")
        if source:
            try:
                self._apply_file_read(self.commands.open_project, *source)
                self.status.setText(f"已打开 {Path(source[0]).name}")
            except WorkbenchError as error:
                self.show_error(error)

    def _target(self, title: str, suffix: str, filter_: str) -> Path | None:
        source = self.commands.document.project_path or self.commands.document.source_path
        stem = source.name.removesuffix(".cad.json") if source and source.name.endswith(".cad.json") else (
            source.stem if source else "我的工程"
        )
        name, _ = QFileDialog.getSaveFileName(
            self, title, str(self.workspace / f"{stem}{suffix}"), filter_,
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not name:
            return None
        return Path(name if name.lower().endswith(suffix) else name + suffix)

    def save_as(self) -> bool:
        guard, before = self.commands.guard(), self._file_context()
        target = self._target("另存工程", ".cad.json", "工作台工程 (*.cad.json)")
        if target is None:
            return False
        try:
            self._check_file_context(before)
            self.commands.save_project_as(target, **guard)
            self.status.setText(f"已保存 {target.name}")
            return True
        except WorkbenchError as error:
            self.show_error(error)
            return False

    def save(self) -> bool:
        if self.commands.document.project_path is None:
            return self.save_as()
        try:
            result = self.commands.save_current_project()
            self.status.setText(f"已保存 {Path(result['path']).name}")
            return True
        except WorkbenchError as error:
            self.show_error(error)
            return False

    def review_file_exchange(self):
        data = self.commands.review_file_exchange(**self.commands.guard())
        dialog = QDialog(self)
        dialog.setWindowTitle("文件交换能力与损失预检")
        dialog.resize(690, 560)
        layout = QVBoxLayout(dialog)
        report = QPlainTextEdit(objectName="exchangeReviewText")
        report.setReadOnly(True)
        text = ["当前工程的只读快照，不打开、不另存文件。", ""]
        for row in data["formats"]:
            text.append(f"{row['name']} {row['suffix']}（读：{row['read_label']}；写：{row['write_label']}）\n{row['limits']}")
        text += ["", file_exchange.summary(data["r12"])]
        report.setPlainText("\n".join(text))
        layout.addWidget(report)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _reviewed_r12_output(self, target, guard, layer_names=None):
        report = self.commands.review_file_exchange(**guard, layer_names=layer_names)["r12"]
        text = file_exchange.summary(report)
        if not report["representable"]:
            self.show_error(WorkbenchError("EXCHANGE_BLOCKED", text))
            return None
        if QMessageBox.question(self, "确认 DXF 交换范围与毫米单位", text + "\n按此范围写入新 DXF？",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return None
        return self.commands.export_dxf(target, **guard, layer_names=layer_names,
                                        expected_exchange_review=report["review_key"])

    def export(self):
        guard = self.commands.guard()
        target = self._target("导出 DXF R12", ".dxf", "DXF (*.dxf)")
        if target is not None:
            try:
                if self._reviewed_r12_output(target, guard):
                    self.status.setText(f"已导出 {target.name} · 坐标单位为毫米")
            except WorkbenchError as error:
                self.show_error(error)

    def open_trace_image(self):
        guard = self.commands.guard()
        filename, _ = QFileDialog.getOpenFileName(
            self, "导入图片描线", str(self.workspace), "图纸图片 (*.png *.jpg *.jpeg *.bmp)",
        )
        if filename:
            try:
                self.load_trace_image(filename, guard=guard)
            except WorkbenchError as error:
                self.show_error(error)

    def load_trace_image(self, filename, *, settings=None, guard=None):
        return self.trace.start_image_trace(
            filename, **(self.commands.guard() if guard is None else guard), settings=settings,
        )

    def export_layers(self, default_layer=None):
        doc = self.commands.document
        guard = self.commands.guard()
        counts = Counter(entity.layer.casefold() for entity in doc.drawing.entities)
        if not counts:
            self.show_error(WorkbenchError("EMPTY_EXPORT", "当前工程没有可导出的对象。"))
            return
        job = self.trace.job
        if default_layer is None and job and job.applied and job.guard["document_id"] == doc.id:
            default_layer = job.applied["layer_names"].get("body")
        requested = default_layer.casefold() if default_layer else None
        if requested not in counts:
            requested = None

        dialog = QDialog(self)
        dialog.setWindowTitle("按图层导出 DXF R12")
        dialog.resize(380, 305)
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        group = QWidget()
        group_layout = QVBoxLayout(group)
        checkboxes = {}
        for layer in doc.drawing.layers:
            key = layer.name.casefold()
            if key not in counts:
                continue
            states = (["冻结"] if layer.frozen else ["隐藏"] if layer.off else [])
            if layer.locked:
                states.append("锁定")
            detail = f" · {'、'.join(states)}" if states else ""
            box = QCheckBox(f"{layer.name} · {counts[key]} 个对象{detail}")
            box.setChecked(key == requested if requested else layer.visible)
            checkboxes[layer.name] = box
            group_layout.addWidget(box)
        group_layout.addStretch()
        scroll.setWidget(group)
        layout.addWidget(scroll, 1)
        total = QLabel()
        layout.addWidget(total)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        submit = buttons.button(QDialogButtonBox.StandardButton.Ok)
        submit.setText("导出所选图层")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def update_count():
            count = sum(counts[name.casefold()] for name, box in checkboxes.items() if box.isChecked())
            total.setText(f"将写入 {count} 个对象 · 毫米")
            submit.setEnabled(count > 0)

        for box in checkboxes.values():
            box.toggled.connect(update_count)
        update_count()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected = [name for name, box in checkboxes.items() if box.isChecked()]
        target = self._target("按图层导出 DXF R12", ".dxf", "DXF (*.dxf)")
        if target:
            try:
                result = self._reviewed_r12_output(target, guard, selected)
                if result:
                    self.status.setText(f"已导出 {target.name} · {result['entity_count']} 个对象 · 毫米")
            except WorkbenchError as error:
                self.show_error(error)

    def _impact_context(self):
        doc = self.commands.document
        return doc, doc.drawing, self._context_stamp(), self._command_serial

    def _impact_context_current(self, context, *, switched=False):
        here = self._impact_context()
        return (here[0] is context[0] and here[1] is context[1] and here[2] == context[2]
                and here[3] == context[3] + int(switched))

    def _make_cam_panel(self, *, scroll_settings=False, impact_context=None):
        if impact_context is not None and not self._impact_context_current(impact_context):
            return None
        if not self._switch_command():
            return None
        if impact_context is not None and not self._impact_context_current(impact_context, switched=True):
            self.status.setText("打开重算入口期间工程已变化，请重新核对。")
            return None
        dock = self._cam_dock = QDockWidget("加工 · 离线刀路预览", self)
        dock.setObjectName("camPreviewDock")
        dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea)
        panel = QWidget(dock)
        layout = QVBoxLayout(panel)
        form = QFormLayout()
        if scroll_settings:
            settings = QWidget()
            settings.setLayout(form)
            scroll = QScrollArea(panel)
            scroll.setObjectName("camSettingsScroll")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(settings)
            layout.addWidget(scroll, 1)
        else:
            layout.addLayout(form)
        depth = QComboBox()
        depth.setAccessibleName("刀路深度")
        self._cam_status = label("绿实线：刀心；紫虚线：安全平面空移。不是碰撞验证。")
        self._cam_status.setWordWrap(True)
        dock.setWidget(panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)

        def clear_preview():
            if self._cam_dock is not dock:
                return
            self._cam_stamp = None
            self._cam_epoch += 1
            level = getattr(depth, "_cam_show_level", None)
            if level is not None:
                depth.currentIndexChanged.disconnect(level)
                depth._cam_show_level = None
            self.canvas.set_cam_preview()
            depth.clear()

        def clear_on_hide(visible):
            if not visible and dock.isHidden() and self._cam_dock is dock:
                self._cam_invalidate()

        self._cam_invalidate = clear_preview
        dock.visibilityChanged.connect(clear_on_hide)
        return dock, layout, form, depth

    def _cam_context(self, dock, epoch, guard):
        return (self._cam_dock is dock and not dock.isHidden()
                and self._cam_epoch == epoch and self.commands.guard() == guard)

    def _render_cam_level(self, result, depth: QComboBox, *, level_index=0):
        dock = self._cam_dock
        if dock is None or not dock.isAncestorOf(depth):
            return
        guard = self.commands.guard()
        self._cam_stamp = (guard["document_id"], guard["expected_revision"])
        self._cam_epoch += 1
        epoch = self._cam_epoch

        def show_level(index):
            # Initial painting can happen before the saved-operations dock is shown.
            if (self._cam_dock is not dock or self._cam_epoch != epoch
                    or self.commands.guard() != guard):
                return
            if not 0 <= index < len(result["levels"]):
                return
            offset = tuple(result["parameters"]["work_origin_mm"])
            paths, travel = [], []
            for item in result["levels"][index]["paths"]:
                row = item.get("footprint") or item["centerline"]
                paths.append(translate(geometry_from_dict(row["type"], row), offset))
                for motion in item["motions"]:
                    if motion["kind"] == "travel":
                        travel.append(translate(Line(tuple(motion["from_mm"][:2]),
                                                     tuple(motion["to_mm"][:2])), offset))
            self.canvas.set_cam_preview(paths, travel)

        with QSignalBlocker(depth):
            depth.clear()
            depth.addItems([f"{depth_text(level['z_mm'])} mm" for level in result["levels"]])
            depth.setCurrentIndex(level_index)
        # Only one preview callback may own the same layer picker.
        old = getattr(depth, "_cam_show_level", None)
        if old is not None:
            depth.currentIndexChanged.disconnect(old)
        depth._cam_show_level = show_level
        depth.currentIndexChanged.connect(show_level)
        show_level(level_index)
        solid = "钻孔投影" if result["parameters"]["mode"] in ("drill_points","declared_drill") else "刀心"
        self._cam_status.setText(f"{len(result['levels'])} 层 · 绿实线{solid}，紫虚线空移。仅离线预览。")

    def open_cam_preview(self):
        doc = self.commands.document
        ids = list(doc.selection)
        if not ids:
            self.status.setText("先选中要预览的轮廓。")
            return
        box = self.commands.measure_bounds(doc.id, ids)["bounds"]
        panel = self._make_cam_panel()
        if panel is None:
            return
        dock, layout, form, depth = panel
        guard = self.commands.guard()
        opened_selection = tuple(ids)
        mode = QComboBox()
        mode.setAccessibleName("刀路方式")
        for title, value in (
            ("闭环：外边外补偿、孔内补偿", ("closed_profile", "auto")),
            ("闭环：全部向内补偿", ("closed_profile", "inside")),
            ("闭环：全部向外补偿", ("closed_profile", "outside")),
            ("闭环：不补偿", ("closed_profile", "none")),
            ("线上：单线 / 曲线", ("on_line", "none")),
            ("口袋：矩形外框（可选圆岛）", ("pocket_raster", "none")),
            ("圆形口袋：无岛", ("round_pocket", "none")),
            ("圆环口袋：同心圆", ("annular_pocket", "none")),
            ("圆形口袋：偏心圆岛", ("eccentric_pocket", "none")),
            ("凸多边形口袋：无岛", ("convex_pocket", "none")),
            ("口袋：单矩形凹口（无岛）", ("notched_pocket", "none")),
            ("口袋：L 形角缺口（无岛）", ("corner_pocket", "none")),
            ("钻孔：等直径圆心", ("drill_points", "none")),
            ("口袋：L 形 / 单凹口（指定圆岛）", ("cutout_island_pocket", "none")),
            ("口袋：斜边凹区（无岛）", ("slanted_pocket", "none")),
            ("口袋：斜边凹区（指定圆岛）", ("slanted_island_pocket", "none")),
        ):
            mode.addItem(title, value)
        form.addRow("方式", mode)
        direction = QComboBox()
        direction.setAccessibleName("闭环刀路走向")
        for label, key in (("沿用原走向", "preserve"), ("顺时针", "clockwise"), ("逆时针", "counterclockwise")):
            direction.addItem(label, key)
        form.addRow("走向（仅闭环）", direction)
        start_hint = QLineEdit()
        start_hint.setAccessibleName("闭环起点参考 X,Y (mm)")
        start_hint.setPlaceholderText("工件坐标；留空沿用原起点")
        form.addRow("起点参考 X,Y (mm)", start_hint)
        fields = {}
        for key, title, initial in (
                ("tool_diameter_mm", "刀径 (mm)", 4),
                ("depth_mm", "总深度 (mm)", 2.5),
                ("max_stepdown_mm", "单层上限 (mm)", 1),
                ("safety_z_mm", "安全 Z (mm)", 5),
                ("stepover_mm", "步距 (mm，仅口袋)", 2),
                ("work_origin_mm", "工件原点 X,Y (mm)", "0, 0"),
                ("stock_bounds_mm", "毛坯左,下,右,上 (mm)",
                 ", ".join(f"{box[k]+d:.9g}" for k,d in
                           (("min_x",-5),("min_y",-5),("max_x",5),("max_y",5))))):
            field = fields[key] = QLineEdit(str(initial))
            field.setAccessibleName(title)
            form.addRow(title, field)
        form.addRow("预览深度", depth)
        preview_button, commit_button = QPushButton("计算预览"), QPushButton("保存工序")
        layout.addWidget(preview_button)
        layout.addWidget(commit_button)
        status = self._cam_status
        layout.addWidget(status)
        layout.addStretch(1)
        commit_button.setEnabled(False)
        pending = {}
        clear_preview = self._cam_invalidate

        def invalidate():
            pending.clear()
            commit_button.setEnabled(False)
            clear_preview()
            status.setText("请计算离线预览。")

        self._cam_invalidate = invalidate
        invalid_source = False

        def refresh_selection():
            nonlocal invalid_source
            doc = self.commands.document
            if not invalid_source and (doc.id != guard["document_id"]
                                       or doc.selection != opened_selection):
                invalid_source = True
                invalidate()
                preview_button.setEnabled(False)
                status.setText("工程或选区已变化，请重新打开二维刀路预览。")

        self._cam_selection_refresh = refresh_selection

        def calculate():
            if self._cam_dock is not dock or dock.isHidden() or invalid_source:
                return
            invalidate()
            current, epoch = self.commands.guard(), self._cam_epoch
            selected_mode = mode.currentData()
            if selected_mode is None:
                status.setText("请选择刀路方式。")
                return
            try:
                spec = {key: ([float(v) for v in f.text().replace("，", ",").split(",")]
                              if key in ("work_origin_mm", "stock_bounds_mm") else float(f.text()))
                        for key, f in fields.items()
                        if key != "stepover_mm" or selected_mode[0] in POCKET_MODES}
                spec["mode"], spec["compensation"] = selected_mode
                if spec["mode"] == "closed_profile":
                    spec["direction"] = direction.currentData()
                    if start_hint.text().strip():
                        spec["start_near_mm"] = [float(v) for v in start_hint.text().replace("，", ",").split(",")]
                result = self.commands.cam_preview(ids, spec, **current)
            except (ValueError, OverflowError, WorkbenchError) as error:
                if self._cam_context(dock, epoch, current):
                    status.setText(str(error))
                return
            if not self._cam_context(dock, epoch, current):
                return
            pending.update(spec=spec, result=result, guard=current)
            self._render_cam_level(result, depth)
            solid = "钻孔投影" if spec["mode"] == "drill_points" else "刀心"
            travel_order = f" · {direction.currentText()}" if spec["mode"] == "closed_profile" else ""
            if "start_near_mm" in spec:
                start = next(m["from_mm"] for m in result["levels"][0]["paths"][0]["motions"]
                             if m["kind"] == "approach")
                travel_order += f" · 首条起点 ({start[0]:.6g}, {start[1]:.6g}) mm"
            status.setText(f"{len(result['levels'])} 层{travel_order} · 绿实线{solid}，紫虚线空移。仅离线预览。")
            commit_button.setEnabled(True)

        def commit():
            if not pending or invalid_source or self._cam_dock is not dock or dock.isHidden():
                return
            previous = pending["result"]
            try:
                result = self.commands.cam_commit(ids, pending["spec"], **pending["guard"],
                                                  plan_hash=previous["plan_hash"],
                                                  request_id=uuid4().hex)
            except WorkbenchError as error:
                if self._cam_dock is dock and not dock.isHidden():
                    invalidate()
                    status.setText(str(error))
                return
            if self._cam_dock is not dock or dock.isHidden() or invalid_source:
                return
            invalidate()
            self._render_cam_level(previous, depth)
            status.setText(f"工序已加入工程：{result['operation_id'][:8]}。请保存工程。")

        preview_button.clicked.connect(calculate)
        commit_button.clicked.connect(commit)
        for field in fields.values():
            field.textChanged.connect(invalidate)
        def mode_changed():
            selected_mode = mode.currentData()
            kind = selected_mode[0] if selected_mode is not None else None
            closed_profile = kind == "closed_profile"
            direction.setEnabled(closed_profile)
            start_hint.setEnabled(closed_profile)
            fields["stepover_mm"].setEnabled(kind in POCKET_MODES)
            invalidate()

        direction.currentIndexChanged.connect(invalidate)
        start_hint.textChanged.connect(invalidate)
        mode.currentIndexChanged.connect(mode_changed)
        mode_changed()
        dock.show()

    def open_saved_cam_preview(self):
        guard, serial = self.commands.guard(), self._command_serial
        doc = self.commands.document
        chooser_context = self._context_stamp()
        entries = self.commands.cam_list(doc.id)["operations"]
        if not entries:
            self.status.setText("当前工程没有保存的加工工序。")
            return
        choices = {f"{i}. {row['operation_id'][:8]} · {operation_status_text(row)}"
                   + (f" · {operation_mode_text(row)}" if row["kind"] in (L_RELIEF_OPERATION_KIND,
                                                                         KEEP_OUT_RELIEF_OPERATION_KIND,
                                                                         TWO_TOOL_RELIEF_OPERATION_KIND,
                                                                         ROUGH_BALL_RELIEF_OPERATION_KIND) else ""):
                   row["operation_id"] for i, row in enumerate(entries, 1)}
        chosen, accepted = QInputDialog.getItem(self, "保存的加工工序", "选择工序", list(choices), editable=False)
        if not accepted or chosen not in choices or serial != self._command_serial or self.commands.guard() != guard:
            return
        try:
            row = self.commands.cam_get(doc.id, choices[chosen])
        except WorkbenchError as error:
            self.show_error(error)
            return
        if row["kind"] == RELIEF_OPERATION_KIND:
            open_saved_relief_process(self, row, guard)
            return
        if row["kind"] == L_RELIEF_OPERATION_KIND:
            open_saved_l_relief_process(self, row, guard)
            return
        if row["kind"] == KEEP_OUT_RELIEF_OPERATION_KIND:
            if self.commands.document is doc and self._context_stamp() == chooser_context:
                open_saved_keepout_relief_process(self, row, guard)
            return
        if row["kind"] == ROUGH_BALL_RELIEF_OPERATION_KIND:
            if self.commands.document is doc and self._context_stamp() == chooser_context:
                open_saved_rough_ball_relief(self, row, guard)
            return
        if row["kind"] == TWO_TOOL_RELIEF_OPERATION_KIND:
            if self.commands.document is doc and self._context_stamp() == chooser_context:
                open_saved_two_tool_relief(self, row, guard)
            return
        panel = self._make_cam_panel()
        if panel is None:
            return
        dock, layout, form, depth = panel
        form.addRow("预览深度", depth)
        layout.addWidget(self._cam_status)
        layout.addStretch(1)
        if not row["enabled"]:
            self._cam_status.setText(operation_status_text(row) + "。先明确启用，停用期间不显示刀路。")
        elif row["preview"] is None:
            self._add_cam_refresh_controls(row["operation_id"], doc.id, dock, layout, depth)
        else:
            self._render_cam_level(row["preview"], depth)
            direction = row["parameters"].get("direction")
            if direction is not None:
                label = "顺时针" if direction == "clockwise" else "逆时针"
                self._cam_status.setText(f"{label} · 仅离线预览。")
        dock.show()

    def open_impact_recalculate(self, operation_id, context, *, view_current):
        """Explicit local navigation to the existing saved operation controls only."""
        if not view_current() or not self._impact_context_current(context):
            return False
        doc, drawing, stamp, _ = context
        try:
            rows = self.commands.cam_list(doc.id)["operations"]
        except WorkbenchError as error:
            if view_current():
                self.status.setText(str(error))
            return False
        if not view_current() or not self._impact_context_current(context):
            return False
        row = next((row for row in rows if row["operation_id"] == operation_id), None)
        if row is None or impact_next_action(row) != "recalculate_preview":
            self.status.setText("此工序当前不适用二维重算入口，请核对原件及状态。")
            return False
        panel = self._make_cam_panel(impact_context=context)
        if panel is None:
            return False
        dock, layout, form, depth = panel
        if self._cam_dock is not dock or not self._impact_context_current(context, switched=True):
            if self._cam_dock is dock:
                self._retire_cam_panel()
            self.status.setText("打开重算入口期间工程已变化，请重新核对。")
            return False
        target = label(operation_id)
        target.setTextFormat(Qt.TextFormat.PlainText)
        target.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        target.setWordWrap(True)
        form.addRow("原工序 ID", target)
        form.addRow("预览深度", depth)
        layout.addWidget(self._cam_status)
        layout.addStretch(1)
        self._add_cam_refresh_controls(operation_id, doc.id, dock, layout, depth,
                                       bound_context=(doc, drawing, stamp[1]))
        if self._cam_dock is not dock or not self._impact_context_current(context, switched=True):
            if self._cam_dock is dock:
                self._retire_cam_panel()
            self.status.setText("打开重算入口期间工程已变化，请重新核对。")
            return False
        dock.show()
        return True

    def _add_cam_refresh_controls(self, operation_id, document_id, dock, layout, depth, *, bound_context=None):
        status = self._cam_status
        status.setText("几何、角色或设置已变化，或历史依赖未知。重算只预览，确认后才更新。")
        calculate = QPushButton("重算预览", objectName="savedCamRecalculate")
        apply = QPushButton("确认更新原工序", objectName="savedCamConfirmRefresh")
        layout.insertWidget(1, calculate)
        layout.insertWidget(2, apply)
        apply.setEnabled(False)
        pending = None
        clear_canvas = self._cam_invalidate

        def clear():
            nonlocal pending
            pending = None
            apply.setEnabled(False)
            clear_canvas()

        self._cam_invalidate = clear

        def preview():
            nonlocal pending
            if self._cam_dock is not dock or dock.isHidden():
                return
            clear()
            guard, epoch = self.commands.guard(), self._cam_epoch
            doc = self.commands.document
            if (guard["document_id"] != document_id or
                    (bound_context is not None and (doc is not bound_context[0]
                     or doc.drawing is not bound_context[1] or doc.revision != bound_context[2]))):
                status.setText("当前工程或原工序状态已变化，请重新打开保存的工序。")
                return
            try:
                result = self.commands.cam_refresh_preview(operation_id, **guard)
            except WorkbenchError as error:
                if self._cam_context(dock, epoch, guard):
                    status.setText(str(error))
                return
            if not self._cam_context(dock, epoch, guard):
                return
            self._render_cam_level(result["preview"], depth)
            pending = (guard, result)
            requires_confirmation = result["stale"] or result["dependency_status"] == "unknown"
            apply.setEnabled(requires_confirmation)
            status.setText("预览已重算，确认后才会更新原工序。" if requires_confirmation else "工序已是最新。")

        def commit():
            if pending is None or self._cam_dock is not dock or dock.isHidden():
                return
            guard, result = pending
            doc = self.commands.document
            try:
                outcome = self.commands.cam_refresh_commit(operation_id, **guard, refresh_hash=result["refresh_hash"])
            except WorkbenchError as error:
                if self._cam_dock is dock and not dock.isHidden():
                    clear()
                    status.setText(str(error))
                return
            if self._cam_dock is not dock or dock.isHidden():
                return
            clear()
            if self.commands.document is not doc or doc.revision != outcome["revision"]:
                status.setText("重算确认后工程已变化，请重新读取；不显示旧刀路。")
                return
            self._render_cam_level(result["preview"], depth)
            status.setText("原工序已更新，可撤销；请保存工程。" if outcome["changed"] else "原工序已是最新。")

        calculate.clicked.connect(preview)
        apply.clicked.connect(commit)

    def delete_saved_cam_operation(self):
        guard, serial = self.commands.guard(), self._command_serial
        entries = self.commands.cam_list(guard["document_id"])["operations"]
        if not entries:
            self.status.setText("当前工程没有保存的加工工序。")
            return
        choices = {f"{i}. {operation_mode_text(row)} · {row['operation_id']} · {operation_status_text(row)}":
                   row["operation_id"]
                   for i, row in enumerate(entries, 1)}
        choice, selected = QInputDialog.getItem(self, "删除加工工序", "选择工序", list(choices), editable=False)
        if not selected or serial != self._command_serial or self.commands.guard() != guard:
            return
        response = QMessageBox.question(
            self, "删除加工工序", f"删除工序「{choice}」？只删除预览工序，不改变图纸。此操作可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if response != QMessageBox.StandardButton.Yes or serial != self._command_serial:
            return
        try:
            self.commands.cam_delete(choices[choice], **guard)
        except WorkbenchError as error:
            self.show_error(error)
            return
        self.status.setText("已删除一条加工工序，可撤销。")

    def open_cam_reorder(self):
        guard = self.commands.guard()
        entries = self.commands.cam_list(guard["document_id"])["operations"]
        if len(entries) < 2:
            self.status.setText("至少保存两道加工工序才能重排。")
            return
        widgets = self._command_form("调整工序顺序")
        if widgets is None:
            return
        dialog, layout, form = widgets
        dialog.setMinimumWidth(420)
        operations = QListWidget(dialog)
        operations.setAccessibleName("工序顺序")
        modes = {"on_line": "线上", "closed_profile": "闭环", "pocket_raster": "口袋",
                 "round_pocket": "圆形口袋", "annular_pocket": "圆环口袋",
                 "eccentric_pocket": "偏心圆岛", "convex_pocket": "凸多边形口袋", "drill_points": "钻孔", "declared_drill":"有序钻孔",
                 "cutout_island_pocket": "凹区域圆岛口袋", "nested_cutout_pocket": "嵌套凹区口袋",
                 "slanted_pocket": "斜边凹区无岛口袋", "slanted_island_pocket": "斜边凹区圆岛口袋"}
        for original, row in enumerate(entries, 1):
            operation_id = row["operation_id"]
            mode = operation_mode_text(row)
            state = operation_status_text(row)
            item = QListWidgetItem(f"原第 {original} 道 · {modes.get(mode, mode)} · {operation_id[:8]} · {state}")
            item.setToolTip(operation_id)
            item.setData(Qt.ItemDataRole.UserRole, operation_id)
            operations.addItem(item)
        form.addRow("从上到下", operations)
        buttons = QHBoxLayout()
        up, down = QPushButton("上移"), QPushButton("下移")
        buttons.addWidget(up)
        buttons.addWidget(down)
        layout.addLayout(buttons)

        def update_buttons():
            index = operations.currentRow()
            up.setEnabled(index > 0)
            down.setEnabled(0 <= index < operations.count() - 1)

        def move(delta):
            index = operations.currentRow()
            if 0 <= index < operations.count() and 0 <= index + delta < operations.count():
                item = operations.takeItem(index)
                operations.insertItem(index + delta, item)
                operations.setCurrentRow(index + delta)

        operations.currentRowChanged.connect(update_buttons)
        up.clicked.connect(lambda: move(-1))
        down.clicked.connect(lambda: move(1))
        operations.setCurrentRow(0)

        def apply():
            ids = [operations.item(i).data(Qt.ItemDataRole.UserRole) for i in range(operations.count())]
            result = self.commands.cam_reorder(ids, **guard)
            return {"notice": "已调整工序顺序，请保存工程。" if result["changed"] else "工序顺序未变化。"}

        self._command_buttons(dialog, layout, apply, guard=guard)
        dialog.open()

    def _command_form(self, title):
        if not self._switch_command():
            return None
        dialog = CommandDialog(self)
        dialog.setWindowTitle(title)
        dialog.setMinimumWidth(300)
        self._operation_form = dialog
        self._operation_context = self._context_stamp()

        def finished(_):
            if self._operation_form is dialog:
                self._clear_form_preview(dialog)
                if self._operation_form is dialog:
                    self._operation_form = None
                    self._operation_context = None
                    self.canvas.cancel_pick()
                    self._form_pick_owner = None
            dialog.deleteLater()

        dialog.finished.connect(finished)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        form = QFormLayout()
        layout.addLayout(form)
        return dialog, layout, form

    def _clear_form_preview(self, dialog):
        if self._operation_form is dialog:
            self._form_preview_epoch += 1
            epoch = self._form_preview_epoch
            self.canvas.set_preview()
            if reset := getattr(dialog, "_repair_reset", None):
                reset()
            if self._operation_form is not dialog or self._form_preview_epoch != epoch:
                return
            if button := getattr(dialog, "_preview_confirm", None):
                button.setEnabled(False)
            if getattr(dialog, "_diagnostic_marks", False):
                self.canvas.mark_positions()

    def _form_is_current(self, dialog):
        if self._operation_form is not dialog:
            return False
        if self._operation_context != self._context_stamp():
            self._invalidate_form(dialog)
            return False
        return True

    def _set_form_preview(self, dialog, geometries, *, fit=False, references=()):
        if self._form_is_current(dialog):
            self.canvas.set_preview(geometries, fit=fit, references=references)

    def _command_buttons(self, dialog, layout, operation, *, preview=None, fit_preview=False, guard=None,
                         preview_required=False, preserve_detail=False):
        error_label = FeedbackLabel(layout)
        feedback_generation = 0

        def changed_feedback(*_):
            nonlocal feedback_generation
            feedback_generation += 1
            error_label.clear()

        def indicate(error):
            context, epoch, generation = self._operation_context, self._form_preview_epoch, feedback_generation
            error_label.present(error, "form", lambda: current_form(self, dialog)
                                and self._operation_context == context and self._form_preview_epoch == epoch
                                and feedback_generation == generation,
                                show_detail=preserve_detail)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        confirm.setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        layout.addWidget(buttons)
        if preview_required:
            dialog._preview_confirm = confirm
            confirm.setEnabled(False)
            dialog.preview_hidden.connect(lambda: self._clear_form_preview(dialog))
        executing = False

        def execute():
            nonlocal executing
            if (executing or not self._form_is_current(dialog)
                    or (preview_required and (not confirm.isEnabled() or dialog.isHidden()))):
                return
            if guard is not None and self.commands.guard() != guard:
                self._invalidate_form(dialog)
                return
            executing = True
            generation = feedback_generation
            try:
                result = operation()
            except (ValueError, OverflowError, WorkbenchError) as error:
                if self._form_is_current(dialog) and generation == feedback_generation:
                    indicate(error)
            else:
                if self._operation_form is dialog:
                    self.status.setText((result or {}).get("notice", f"已完成{dialog.windowTitle()}"))
                    dialog.accept()
            finally:
                executing = False

        buttons.accepted.connect(execute)
        buttons.rejected.connect(dialog.reject)
        for kind, signal in ((QLineEdit, "textChanged"), (QPlainTextEdit, "textChanged"),
                             (QSpinBox, "valueChanged"), (QComboBox, "currentIndexChanged"),
                             (QCheckBox, "toggled")):
            for field in dialog.findChildren(kind):
                getattr(field, signal).connect(changed_feedback)
        if preview is not None:
            def show_preview():
                if executing or not self._form_is_current(dialog) or (preview_required and dialog.isHidden()):
                    return
                self._clear_form_preview(dialog)
                epoch, generation = self._form_preview_epoch, feedback_generation
                try:
                    result = preview()
                    geometries = [geometry_from_dict(row["type"], row) for row in result["preview"]]
                except (ValueError, OverflowError, WorkbenchError) as error:
                    if (self._form_is_current(dialog) and self._form_preview_epoch == epoch
                            and generation == feedback_generation):
                        indicate(error)
                    return
                if self._form_is_current(dialog) and self._form_preview_epoch == epoch:
                    self._set_form_preview(dialog, geometries, fit=fit_preview)
                    if preview_required:
                        confirm.setEnabled(True)
                    error_label.setText(result.get("notice", ""))
                    self.status.setText(result.get("preview_status", f"预览 · {len(geometries)} 个轮廓"))

            preview_button = buttons.addButton("预览", QDialogButtonBox.ButtonRole.ActionRole)
            preview_button.setObjectName("commandPreview")
            preview_button.setAutoDefault(False)
            preview_button.clicked.connect(show_preview)
            for kind, signal in ((QLineEdit, "textChanged"), (QPlainTextEdit, "textChanged"),
                                 (QComboBox, "currentIndexChanged"), (QCheckBox, "toggled"),
                                 (QSpinBox, "valueChanged"), (QListWidget, "itemChanged")):
                for field in dialog.findChildren(kind):
                    if not field.property("refreshesPreview"):
                        getattr(field, signal).connect(lambda *_: self._clear_form_preview(dialog))
        return buttons.button(QDialogButtonBox.StandardButton.Ok)

    def _invalidate_form(self, dialog, message="工程、版本或选区已变化，请关闭并重新打开此命令。"):
        if self._operation_form is not dialog or self._operation_context is None:
            return
        generation = self.canvas.pick_generation
        self._operation_context = None  # An ABA selection change cannot reactivate a stale form.
        if getattr(dialog, "_close_on_context_change", False):
            dialog.reject()
            return
        self._clear_form_preview(dialog)
        if self._operation_form is not dialog:
            return
        error = dialog.findChild(QLabel, "error")
        if isinstance(error, FeedbackLabel) and message == "工程、版本或选区已变化，请关闭并重新打开此命令。":
            observed = self._context_stamp()
            error.present(WorkbenchError("STALE_DOCUMENT", ""), "form",
                          lambda: self._operation_form is dialog and dialog.isVisible()
                          and self._context_stamp() == observed)
        elif error is not None:
            error.setText(message)
        buttons = dialog.findChild(QDialogButtonBox)
        if buttons is not None:
            if confirm := buttons.button(QDialogButtonBox.StandardButton.Ok):
                confirm.setEnabled(False)
            if preview := buttons.findChild(QPushButton, "commandPreview"):
                preview.setEnabled(False)
        if self._operation_form is dialog and self.canvas.pick_generation == generation:
            self.canvas.cancel_pick()

    def _start_form_pick(self, dialog, guard, prompt, apply, *, reference_ids=None, reference_points=False,
                         reference_filter=None, reference_ambiguous=None, reference_hits=False, mouse_cancel=False, raw_point=False, raw_drag=False):
        if not self._form_is_current(dialog) or self.canvas.picking or self._form_pick_owner is not None:
            return
        if self.commands.guard() != guard:
            self._invalidate_form(dialog)
            return

        controls = None
        owner = object()
        self._form_pick_owner = owner
        serial, layer_serial = self._command_serial, self._active_layer_serial
        generation = self.canvas.pick_generation

        def owns_form():
            return self._operation_form is dialog and self._command_serial == serial

        def finished(value):
            if self._form_pick_owner is owner and raw_point:
                self.canvas.node_guides = ()
                self.canvas.viewport().update()
            if controls is not None:
                self._retire_drawing_buttons(controls)
            if self._form_pick_owner is not owner:
                return
            self._form_pick_owner = None
            self._pick_guard = None
            if not owns_form():
                return
            if not self._form_is_current(dialog):
                if owns_form():
                    self.status.setText("工程、版本或选区已变化")
            elif value is None:
                self.status.setText("已取消拾取")
            else:
                apply(value)
                if owns_form() and self._form_pick_owner is None:
                    self.status.setText("已完成拾取")
            if owns_form() and self._form_pick_owner is None:
                dialog.open()

        dialog.hide()
        # Hiding can synchronously emit preview-reset callbacks. Do not allow
        # the outgoing form to acquire the picker after one of them changes tools.
        if (not owns_form() or self._form_pick_owner is not owner
                or self.canvas.pick_generation != generation or self.canvas.picking
                or self._active_layer_serial != layer_serial
                or self.commands.guard() != guard or not self._form_is_current(dialog)):
            if self._form_pick_owner is owner:
                self._form_pick_owner = None
                if owns_form() and not self.canvas.picking:
                    dialog.open()
            return
        self._pick_guard = guard
        self.status.setText(prompt)
        if mouse_cancel:
            controls, _ = self._show_drawing_buttons(cancel_caption="取消拾取", cancel_name="cancelFormPick")
        self.canvas.begin_pick(finished, snap_query=(lambda point, tolerance: self.snap(guard, point, tolerance))
                               if reference_ids is None and not raw_point else None,
                               reference_ids=reference_ids, reference_points=reference_points,
                               reference_filter=reference_filter, reference_ambiguous=reference_ambiguous,
                               reference_hits=reference_hits, drag_pair=raw_drag)

    def parameters(self, title, fields, operation, *, allow_copy=False, pick_pairs=None, preview=False):
        widgets = self._command_form(title)
        if widgets is None:
            return
        dialog, layout, form = widgets
        guard = self.commands.guard()
        inputs = []
        pick_pairs = {} if pick_pairs is None else pick_pairs
        for index, (name, value, *units) in enumerate(fields):
            unit = units[0] if units else "mm"
            caption = f"{name} ({unit})" if unit else name
            field = QLineEdit(str(value))
            field.setAccessibleName(caption)
            inputs.append(field)
            pick_name = pick_pairs.get(index - 1)
            if pick_name is None:
                form.addRow(caption, field)
                continue
            coordinate_row = QWidget()
            row = QHBoxLayout(coordinate_row)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(field, 1)
            picker = QPushButton("拾取")
            picker.setAccessibleName(f"拾取{pick_name}")
            picker.setAutoDefault(False)
            row.addWidget(picker)
            form.addRow(caption, coordinate_row)

            def pick(_, name=pick_name, x_field=inputs[index - 1], y_field=field):
                def refill(position):
                    x_field.setText(str(position[0]))
                    y_field.setText(str(position[1]))

                self._start_form_pick(dialog, guard, f"点击画布拾取{name} · Esc 取消", refill)

            picker.clicked.connect(pick)

        keep_original = None
        if allow_copy:
            keep_original = QCheckBox("保留原件")
            layout.addWidget(keep_original)

        def apply(show_preview=False):
            options = {} if keep_original is None else {"keep_original": keep_original.isChecked()}
            if preview:
                options["preview"] = show_preview
            values = []
            for field in inputs:
                try:
                    value = float(field.text())
                    if not isfinite(value):
                        raise ValueError("nonfinite")
                except (ValueError, OverflowError):
                    raise FieldProblem("INVALID_ARGUMENT", "请输入有限数字。", field, "number") from None
                values.append(value)
            return operation(values, guard, **options)

        self._command_buttons(dialog, layout, apply, preview=(lambda: apply(True)) if preview else None)
        inputs[0].selectAll()
        dialog.open()

    def add_line(self):
        self.parameters("绘制直线", [("起点 X", 0), ("起点 Y", 0), ("终点 X", 20), ("终点 Y", 0)],
                        lambda values, guard: self.commands.create_line(values[:2], values[2:],
                                                                         layer=self.active_layer(), **guard),
                        pick_pairs={0: "起点", 2: "终点"})

    def add_circle(self):
        self.parameters("绘制圆", [("圆心 X", 0), ("圆心 Y", 0), ("直径", 10)],
                        lambda values, guard: self.commands.create_circle(values[:2], values[2] / 2,
                                                                           layer=self.active_layer(), **guard),
                        pick_pairs={0: "圆心"})

    def add_rectangle(self):
        def draw(values, guard):
            x, y, width, height = values
            if width <= 0 or height <= 0:
                raise WorkbenchError("INVALID_ARGUMENT", "矩形宽度和高度必须大于零。")
            self.commands.create_polyline([(x, y), (x + width, y),
                                           (x + width, y + height), (x, y + height)],
                                          closed=True, layer=self.active_layer(), **guard)

        self.parameters("绘制矩形", [("左下角 X", 0), ("左下角 Y", 0), ("宽度", 20), ("高度", 10)], draw,
                        pick_pairs={0: "左下角"})

    def add_rounded_rectangle(self):
        self.parameters("绘制圆角矩形", [("左下角 X", 0), ("左下角 Y", 0), ("宽度", 40), ("高度", 20), ("圆角半径", 4)],
                        lambda values, guard, **options: self.commands.create_rounded_rectangle(
                            values[:2], *values[2:], layer=self.active_layer(), **guard, **options),
                        pick_pairs={0: "左下角"}, preview=True)

    def move(self):
        selection = list(self.commands.document.selection)
        self.parameters("移动选区", [("X 位移", 0), ("Y 位移", 0)],
                        lambda values, guard: self.commands.move_entities(selection, values, **guard))

    def copy_selection(self):
        selection = list(self.commands.document.selection)
        self.parameters("定距复制", [("X 位移", 0), ("Y 位移", 0)],
                        lambda values, guard: self.commands.copy_entities(selection, values, **guard))

    def _selection_center(self, selection):
        bounds = self.commands.measure_bounds(self.commands.document.id, selection)["bounds"]
        if bounds is None:
            return (0, 0)
        return ((bounds["min_x"] + bounds["max_x"]) / 2, (bounds["min_y"] + bounds["max_y"]) / 2)

    def rotate_selection(self):
        selection = list(self.commands.document.selection)
        x, y = self._selection_center(selection)
        self.parameters(
            "旋转", [("基点 X", x), ("基点 Y", y), ("逆时针角度", 90, "°")],
            lambda values, guard, **options: self.commands.rotate_entities(
                selection, values[:2], values[2], **guard, **options),
            allow_copy=True, pick_pairs={0: "基点"},
        )

    def mirror_selection(self):
        selection = list(self.commands.document.selection)
        x, y = self._selection_center(selection)
        self.parameters(
            "镜像", [("轴线起点 X", x), ("轴线起点 Y", y), ("轴线终点 X", x), ("轴线终点 Y", y + 1)],
            lambda values, guard, **options: self.commands.mirror_entities(
                selection, values[:2], values[2:], **guard, **options),
            allow_copy=True, pick_pairs={0: "轴线起点", 2: "轴线终点"},
        )

    def scale_selection(self):
        selection = list(self.commands.document.selection)
        x, y = self._selection_center(selection)
        self.parameters(
            "等比缩放", [("基点 X", x), ("基点 Y", y), ("倍率（2 = 200%）", 1, "")],
            lambda values, guard, **options: self.commands.scale_entities(
                selection, values[:2], values[2], **guard, **options),
            allow_copy=True, pick_pairs={0: "基点"},
        )

    def align_selection(self):
        widgets = self._command_form("对齐")
        if widgets is None:
            return
        dialog, layout, form = widgets
        guard = self.commands.guard()
        selection = list(self.commands.document.selection)
        direction = QComboBox()
        direction.setAccessibleName("对齐方向")
        for title, mode in (("靠左", "left"), ("水平居中", "center_x"), ("靠右", "right"),
                            ("底部", "bottom"), ("垂直居中", "center_y"), ("顶部", "top")):
            direction.addItem(title, mode)
        form.addRow("方向", direction)
        group = QCheckBox("作为整体移动")
        form.addRow(group)
        reference = label("在选区中指定固定对象", "caption")
        reference.setWordWrap(True)
        picker = QPushButton("点选基准")
        picker.setAutoDefault(False)
        form.addRow(reference, picker)
        reference_id = None

        def apply():
            self.commands.align_entities(selection, reference_id, direction.currentData(),
                                         as_group=group.isChecked(), **guard)

        accept = self._command_buttons(dialog, layout, apply)
        accept.setEnabled(False)

        def set_reference(entity_id):
            nonlocal reference_id
            reference_id = entity_id
            reference.setText(f"已选基准 · 选区第 {selection.index(entity_id) + 1} 个对象")
            accept.setEnabled(True)

        picker.clicked.connect(lambda: self._start_form_pick(
            dialog, guard, "在选区中点选固定基准 · Esc 取消", set_reference, reference_ids=frozenset(selection)
        ))
        dialog.open()

    def array_selection(self):
        widgets = self._command_form("矩形阵列")
        if widgets is None:
            return
        dialog, layout, form = widgets
        guard = self.commands.guard()
        selection = list(self.commands.document.selection)
        rows, columns, step_x, step_y = (QLineEdit(value) for value in ("2", "2", "", ""))
        for title, field in (("行数", rows), ("列数", columns), ("X 步距 (mm)", step_x), ("Y 步距 (mm)", step_y)):
            field.setAccessibleName(title)
            form.addRow(title, field)
        spacing = QComboBox()
        spacing.setAccessibleName("间距类型")
        spacing.addItem("按步距", "step")
        spacing.addItem("按净间隙", "gap")
        form.insertRow(2, "间距类型", spacing)

        def change_spacing():
            word = "净间隙" if spacing.currentData() == "gap" else "步距"
            for axis, field in (("X", step_x), ("Y", step_y)):
                caption = f"{axis} {word} (mm)"
                form.labelForField(field).setText(caption)
                field.setAccessibleName(caption)

        spacing.currentIndexChanged.connect(change_spacing)
        preview = label("", "arrayCount")
        layout.addWidget(preview)

        def apply():
            self.commands.array_rectangular(selection, int(rows.text()), int(columns.text()),
                                            float(step_x.text() or 0), float(step_y.text() or 0),
                                            spacing_mode=spacing.currentData(), **guard)

        accept = self._command_buttons(dialog, layout, apply)

        def update_preview():
            try:
                count = array_copy_count(int(rows.text()), int(columns.text()), len(selection))
                message = f"预计新增 {count:,} 个对象"
            except ValueError:
                preview.setText("行数和列数需要正整数")
                accept.setEnabled(False)
                return
            if count > ARRAY_LIMIT:
                message += f" · 单次上限 {ARRAY_LIMIT:,}"
            preview.setText(message)
            accept.setEnabled(count <= ARRAY_LIMIT and self._form_is_current(dialog))

        rows.textChanged.connect(update_preview)
        columns.textChanged.connect(update_preview)
        update_preview()
        dialog.open()

    def history(self, operation):
        try:
            operation(**self.commands.guard())
        except WorkbenchError as error:
            self.show_error(error)

    def closeEvent(self, event):
        event.ignore()
        if self._closing_project or self._switching_command:
            return
        self._closing_project = True
        try:
            if not self._permit_replace():
                return
            guard = self.commands.guard()
            if not self._switch_command():
                return
            if self._paired_plaque_dialog is not None:
                self._paired_plaque_dialog.reject()
            if self._paired_plaque_author is not None:
                self._paired_plaque_author.reject()
            if self._paired_plaque_check_dialog is not None:
                self._paired_plaque_check_dialog.reject()
            # Dialog rejection and trace cleanup can dispatch a nested edit.
            self.commands._replace_guard(**guard)
            self.trace.close()
            self.commands._replace_guard(**guard)
            # Preferences do not save the drawing, grant access or veto an accepted close.
            self.workspace_layout.save()
            if self._recovery is not None:
                self._recovery.stop()
            event.accept()
        except WorkbenchError as error:
            self.show_error(error)
        finally:
            self._closing_project = False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--open", type=Path, help="Open a DXF, JDP or workbench project on startup.")
    parser.add_argument("--source-unit", default=None, help="Source unit for an imported drawing.")
    parser.add_argument("--announce-ready", action="store_true", help="Print the local bridge's initial document ID.")
    args = parser.parse_args()
    from .local_ipc import BRIDGE_READY, LocalCommandServer

    app = QApplication([])
    # Keep the original AppLocalDataLocation for layouts and recovery.
    app.setApplicationName("Engraving Workbench")
    app.setApplicationDisplayName(PRODUCT_NAME)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("senxincraft.ico"))))
    app.setFont(QFont("Microsoft YaHei UI", 10))
    layout_path = user_layout_path()
    installed_version = None
    # A119 launcher sets this after binding the actual installed source and
    # runtime. Compare against that source's own metadata, not an arbitrary
    # OS environment string, before showing the installed version.
    import os
    import tomllib
    declared = os.environ.get("ENGRAVING_INSTALLED_VERSION")
    if declared:
        try:
            actual = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        except (OSError, KeyError, ValueError, TypeError):
            actual = None
        if actual == declared and isinstance(actual, str):
            installed_version = actual
    # A509: independently recheck Qt's actual chosen user data directory in
    # the installed layout. The native manager reserves the standard roots;
    # do not assume a platform-specific Qt location can be guessed exactly.
    if installed_version and layout_path is not None:
        source = Path(__file__).resolve().parents[2]
        if source.parent.name == "versions" and source.parent.parent.name == "managed":
            try:
                program = source.parent.parent.parent.resolve()
                data = layout_path.parent.resolve()
                workspace = args.workspace.resolve()
                separated = all(not a.is_relative_to(b) and not b.is_relative_to(a)
                                for a, b in ((program, data), (workspace, data), (program, workspace)))
            except (OSError, RuntimeError, ValueError):
                separated = False
            if not separated:
                QMessageBox.critical(None, "用户数据位置冲突",
                                     "程序、工程和实际用户配置/恢复目录必须独立。请保留原文件并由本地负责人核对。")
                raise SystemExit(1)
    window = WorkbenchWindow(args.workspace, layout_path=layout_path, installed_version=installed_version)
    try:
        bridge = LocalCommandServer(window.commands, args.workspace, parent=window)
    except WorkbenchError as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
    app.aboutToQuit.connect(bridge.close)
    bridge.listening_changed.connect(window.set_bridge_ready)
    bridge.activity_changed.connect(window.set_bridge_activity)
    bridge.session_changed.connect(window.set_bridge_session)
    window.set_bridge_ready(bridge.server.isListening())
    window.show()
    if args.open:
        if args.open.suffix.lower() == ".dxf":
            window.load_dxf(args.open, window.commands.guard(), source_unit=args.source_unit)
        elif args.open.suffix.lower() == ".jdp":
            window.load_jdp(args.open, window.commands.guard(), source_unit=args.source_unit)
        else:
            try:
                window.commands.open_project(args.open, **window.commands.guard())
            except WorkbenchError as error:
                window.show_error(error)
    if args.announce_ready:
        print(BRIDGE_READY + window.commands.document.id, flush=True)
    # Lock is held and an explicitly requested startup project is already
    # loaded. Recovery review is separate; it can never replace that project.
    if layout_path is not None:
        window.enable_recovery(layout_path.parent / "recovery", offer_startup=True)
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()

