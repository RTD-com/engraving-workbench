"""Original-edge S17 profiles, S18 region review and separate S21 archives."""

from copy import deepcopy
from hashlib import sha256
from html import escape
from itertools import groupby

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import (
    cam, capsule_contour_plan, capsule_contour_toolpath, convex_line_contour_plan, convex_line_contour_toolpath,
    pocket, pocket_split_convex, pocket_split_convex_round_island, rectangle_contour_plan, rectangle_contour_toolpath,
    toolpath_model,
)
from .capsule_contour_probe_panel import CapsuleContourProbePanel
from .document import WorkbenchError
from .engraving_region_panel import _chosen, _id_text, _picker
from .geometry import Arc, Circle, Line
from .machining_setup_panel import SOURCE_LABELS
from .relief_finishing_panel import _FormVisibility, _strict_mm, _text

MENU_TITLE = "四件长圆刀路预览…"
SAVED_MENU_TITLE = "查看四件长圆离线方案…"
SAVED_DIALOG_TITLE = "四件长圆离线方案（工程记录）"
DIALOG_TITLE = "四件长圆刀路预览（只读）"
RECTANGLE_MENU_TITLE = "四线矩形刀路预览…"
RECTANGLE_DIALOG_TITLE = "四线矩形刀路预览（只读）"
CONVEX_LINE_MENU_TITLE = "斜边凸闭环刀路预览…"
CONVEX_LINE_DIALOG_TITLE = "斜边凸闭环刀路预览（只读）"
CONVEX_LINE_SAVED_MENU_TITLE = "查看斜边凸闭环离线方案…"
CONVEX_LINE_SAVED_DIALOG_TITLE = "斜边凸闭环离线方案（工程记录）"
CONVEX_LINE_REGION_MENU_TITLE = "斜边凸外域清料预览（无岛）…"
CONVEX_LINE_REGION_DIALOG_TITLE = "斜边凸外域清料（无岛，只读）"
CONVEX_LINE_ROUND_ISLAND_REGION_MENU_TITLE = "斜边凸外域清料预览（一个圆形保留区）…"
CONVEX_LINE_ROUND_ISLAND_REGION_DIALOG_TITLE = "斜边凸外域清料（一个圆形保留区，只读）"
_REGION_PAGE_SIZE = 64
_PREFIX = "capsuleContour"
_MOTIONS = {"approach": "垂直进入", "cut": "刀心切段", "retract": "垂直退出",
            "connect": "虚拟安全面空移（非切削）"}
_FRAGMENTS = {"whole": "整段", "left_of_island": "圆岛左侧切段", "right_of_island": "圆岛右侧切段"}


def _named(cls, key, *args, prefix=_PREFIX):
    return cls(*args, objectName=prefix + key)


def _button(key, caption, *, prefix=_PREFIX):
    button = _named(QPushButton, key, caption, prefix=prefix)
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


def _combo(key, hint, entries=(), *, prefix=_PREFIX):
    box = _named(QComboBox, key, prefix=prefix)
    box.addItem(hint, None)
    for caption, value in entries:
        box.addItem(caption, value)
    return box


class _Setup:
    def __init__(self, form, *, prefix, region_mode=None):
        self.fields = {}
        self.region_mode = region_mode

        def row(title, entries):
            layout = QHBoxLayout()
            for key, caption in entries:
                field = _named(QLineEdit, key, prefix=prefix)
                field.setAccessibleName(caption)
                field.setPlaceholderText(caption)
                self.fields[key] = field
                layout.addWidget(field, 1)
            form.addRow(title, layout)

        row("标识", (("StockId", "毛坯 ID"), ("ToolId", "刀具 ID"), ("FrameId", "坐标系 ID")))
        row("毛坯边界（工件 mm）", (("Left", "左"), ("Bottom", "下"), ("Right", "右"), ("Top", "上")))
        row("工件原点（图纸 mm）", (("OriginX", "X"), ("OriginY", "Y")))
        row("毛坯与刀具（mm）", (("Thickness", "料厚"), ("Diameter", "平底刀直径")))
        if region_mode is not None:
            row("平行扫描（mm）", (("Stepover", "行间最大步距"),))
        row("分层（mm）", (("Depth", "总深"), ("Stepdown", "每层上限"), ("SafeZ", "虚拟安全 Z")))
        self.sources = _combo("Sources", "请选择全部所填参数的来源",
                              [(label, code) for code, label in SOURCE_LABELS.items()], prefix=prefix)
        self.axes = _named(QCheckBox, "Axes", "确认平底刀、XY 同向、毛坯顶面为工件 Z=0", prefix=prefix)
        form.addRow("统一声明本次参数来源", self.sources)
        form.addRow(self.axes)

    def ready(self):
        return self.sources.currentData() is not None and self.axes.isChecked() and all(
            field.text().strip() for field in self.fields.values())

    def connect(self, handler):
        for field in self.fields.values():
            field.textChanged.connect(handler)
        self.sources.currentIndexChanged.connect(handler)
        self.axes.toggled.connect(handler)

    def values(self, compensation):
        def text(key):
            return self.fields[key].text().strip()

        def mm(key):
            return _strict_mm(text(key), self.fields[key].accessibleName())

        box = [mm(k) for k in ("Left", "Bottom", "Right", "Top")]
        origin = [mm(k) for k in ("OriginX", "OriginY")]
        diameter = mm("Diameter")
        spec = {"mode": self.region_mode or "closed_profile",
                "compensation": "none" if self.region_mode else compensation, "work_origin_mm": origin,
                "stock_bounds_mm": box, "tool_diameter_mm": diameter, "depth_mm": mm("Depth"),
                "max_stepdown_mm": mm("Stepdown"), "safety_z_mm": mm("SafeZ")}
        if self.region_mode is not None:
            spec["stepover_mm"] = mm("Stepover")
        setup = {"units": "mm", "stock": {"stock_id": text("StockId"), "bounds_work_mm": box,
                                        "thickness_mm": mm("Thickness")},
                 "tool": {"tool_id": text("ToolId"), "kind": "flat_end", "diameter_mm": diameter},
                 "frame": {"frame_id": text("FrameId"), "origin_drawing_xy_mm": origin,
                           "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
                 "sources": dict.fromkeys(("stock", "tool", "frame", *spec), self.sources.currentData())}
        return spec, setup


def _drawable(row, origin):
    """Map already verified work coordinates to the same drawing-plane locus."""
    def drawing(xyz):
        return xyz[0] + origin[0], xyz[1] + origin[1]

    if row["type"] == "line":
        return Line(drawing(row["start_mm"]), drawing(row["end_mm"]))
    start, end = row["start_angle_deg"], row["start_angle_deg"] + row["sweep_deg"]
    # Drawing Arc stores positive sweeps; swapping the angle endpoints of
    # a negative sweep preserves its locus, not the physical traversal.
    if row["sweep_deg"] < 0:
        start, end = end, start
    return Arc(drawing(row["center_mm"]), row["radius_mm"], start, end)


def _source_text(source):
    if source is None:
        return "—（非切段）"

    def item(index, key, reverse):
        direction = "反向" if reverse else "原向"
        return f"第 {index + 1} 件 · {_id_text(key)} · {direction}"

    if "fragment" in source:
        def endpoint(which):
            return "；".join(f"原圆形保留区 · {_id_text(e['entity_id'])}" if e["kind"] == "island"
                            else item(e["edge_index"], e["entity_id"], e["reverse"]) for e in source[which])

        return (f"扫描第 {source['scan_row'] + 1} 行 · {_FRAGMENTS[source['fragment']]}"
                f"\n起点限制：{endpoint('start_limits')}\n终点限制：{endpoint('end_limits')}")
    if "start_edge_indices" in source:
        original = source["source_edges"]

        def endpoint(which):
            return "；".join(item(i, original[i]["entity_id"], original[i]["reverse"]) for i in source[which])

        return (f"扫描第 {source['scan_row'] + 1} 行"
                f"\n起点限边：{endpoint('start_edge_indices')}\n终点限边：{endpoint('end_edge_indices')}")
    if "source_kind" in source:
        items = (item(*row) for row in zip(source["edge_indices"], source["entity_ids"], source["reversals"], strict=True))
        return "\n".join(items)
    return item(source["edge_index"], source["entity_id"], source["reverse"])


def _row_label(row):
    if row["type"] == "arc":
        direction = "顺时针" if row["sweep_deg"] < 0 else "逆时针"
        arc = {90.: "外补偿真四分之一圆弧", 180.: "真半圆"}.get(abs(row["sweep_deg"]), "外补偿真圆弧")
        return f"{arc} {row['sweep_deg']:+g}° · {direction}"
    return "直线" if row["motion"] == "cut" else _MOTIONS[row["motion"]]


def _detail(row, source):
    coords = f"工件 XYZ (mm)：{tuple(row['start_mm'])} → {tuple(row['end_mm'])}"
    label = f"动作 {row['index']} · {_row_label(row)} · {_source_text(source)}\n{coords}"
    if row["type"] == "arc":
        label += (f"\n工件圆心 XYZ (mm) {tuple(row['center_mm'])} · 半径 {row['radius_mm']} mm"
                  f" · 起角 {row['start_angle_deg']}° · 有向扫角 {row['sweep_deg']:+g}°")
    return label


class _ContourReview(QWidget):
    """Project one frozen source into the original directed action and canvas view."""

    def __init__(self, window, dialog, active, page_reader, status, *, prefix, kind="capsule"):
        super().__init__()
        self.window, self.dialog, self.active = window, dialog, active
        self.page_reader, self.status, self.kind = page_reader, status, kind
        self.epoch = 0
        self.snapshot = self.page = self.digest = None
        self.invalidate = self.clear
        contents = QVBoxLayout(self)
        self.summary = _text(prefix + "Summary")
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.layer = _combo("Layer", "请选择一个实际深度层", prefix=prefix)
        self.layer.setAccessibleName("查看实际深度层")
        self.rows = _named(QTableWidget, "Rows", prefix=prefix)
        self.rows.setColumnCount(3)
        self.rows.setHorizontalHeaderLabels(("动作索引", "类型和方向", "原切段来源"))
        self.rows.verticalHeader().hide()
        header = self.rows.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        if self.kind != "capsule":
            for column, width in ((0, 68), (1, 176)):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                header.resizeSection(column, width)
        self.rows.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.detail = _text(prefix + "Detail")
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        contents.addWidget(self.summary)
        if self.kind == "region":
            choose = QHBoxLayout()
            choose.addWidget(self.layer)
            self.part = _combo("Page", "先选实际深度层", prefix=prefix)
            self.part.setAccessibleName("所选深度层的动作分页")
            choose.addWidget(self.part)
            contents.addLayout(choose)
            self.part.currentIndexChanged.connect(self.show_part)
        else:
            contents.addWidget(self.layer)
        contents.addWidget(self.rows)
        if self.kind in ("convex", "region"):
            scroll = _named(QScrollArea, "DetailScroll", prefix=prefix)
            scroll.setAccessibleName("实际动作、原边与工件坐标详情，可滚动")
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(88)
            self.detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            scroll.setWidget(self.detail)
            contents.addWidget(scroll)
        else:
            contents.addWidget(self.detail)
        self.layer.currentIndexChanged.connect(self.show_layer)
        self.rows.currentCellChanged.connect(self.locate)
        self.clear()

    def clear_page(self):
        self.page = None
        if isValid(self.window) and self.window._operation_form is self.dialog:
            self.window.canvas.set_preview()
        with QSignalBlocker(self.rows):
            self.rows.setRowCount(0)
        self.detail.clear()

    def clear(self):
        if not isValid(self):
            return
        self.epoch += 1
        self.snapshot = self.digest = self.stride = self.saved_summary = None
        self.clear_page()
        with QSignalBlocker(self.layer):
            while self.layer.count() > 1:
                self.layer.removeItem(self.layer.count()-1)
            self.layer.setCurrentIndex(0)
        self.layer.setEnabled(False)
        self.summary.clear()
        self.summary.setToolTip("")

    def install(self, snapshot, operation, report, digest, *, saved=False):
        outside = report["parameters"]["compensation"] == "outside"
        polygon = self.kind != "capsule"
        n = len(report["source_edges"]) if polygon else 4
        stride = (n * (2 if outside else 1) + 2) if polygon else 6
        shape = {"rectangle": "四线矩形", "convex": "斜边凸闭环", "capsule": "四件长圆"}[self.kind]
        if (not operation.steps or len(operation.steps) % stride
                or self.kind == "rectangle" and n != 4
                or self.kind == "convex" and (not 3 <= n <= convex_line_contour_toolpath.MAX_EDGES
                                              or report["verification"] != convex_line_contour_toolpath.VERIFICATION
                                              or report["winding"] not in ("clockwise", "counterclockwise"))):
            raise WorkbenchError("PREVIEW_MISMATCH", f"{shape}的真实深度层动作不完整，不显示部分结果。")
        if polygon:
            _check_polygon_layers(operation, report, (snapshot[0] if saved else snapshot)[2], stride, shape,
                                  self.kind == "rectangle")
        self.clear()
        self.snapshot, self.digest, self.stride = snapshot, digest, stride
        if saved and polygon:
            self.saved_summary = dict(snapshot[1])
        direction = "顺时针" if report["winding"] == "clockwise" else "逆时针"
        side = "向外" if outside else "向内"
        depth = "到声明料底" if report["intent"] == "through_cut" else "普通轮廓"
        if self.kind == "rectangle":
            geometry = "四条真实平移线 + 四个真四分之一圆弧" if outside else "四条真实内移线按交点转角"
            lines = [f"{side} · {direction} · {depth} · {geometry}",
                     f"{report['step_count']} 个实际动作 · 请选择深度层 · 试算不会自动存入声明。"]
        elif self.kind == "convex":
            geometry = f"{n} 条真实平移线 + {n} 个真圆弧" if outside else f"{n} 条真实内移线在交点相接"
            lines = [f"{side} · {direction} · {depth} · {geometry}",
                     f"{report['step_count']} 个实际动作 · 每层 {stride} 动作 · 请选择深度层。"]
        else:
            lines = [f"{side} · {direction} · {depth} · 刀心端弧半径 {report['centerline_radius_mm']} mm",
                     f"{report['step_count']} 个实际动作 · 请选择深度层查看两真弧与两直线。"]
        if saved:
            lines += ["按已存原声明本次重算，非历史刀路。", f"复算摘要：{digest}"]
        else:
            lines.append(f"模型摘要：{digest}")
        self.summary.setText("\n".join(lines))
        self.summary.setToolTip(digest)
        with QSignalBlocker(self.layer):
            for i, step in enumerate(operation.steps[::stride]):
                self.layer.addItem(f"第 {i + 1} 层 · Z {step.end[2]} mm", i)
        self.layer.setEnabled(True)

    def hide_layer(self):
        self.epoch += 1
        self.clear_page()

    def show_layer(self, *_):
        self.epoch += 1
        stamp, frozen = self.epoch, self.snapshot
        if not self.active() or frozen is None:
            return
        self.clear_page()
        level = self.layer.currentData()
        if level is None:
            return
        try:
            offset, count, summary = self.stride * level, self.stride, self.saved_summary
            rendered = self.page_reader(frozen, offset, count, self.digest)
            if not isValid(self) or self.epoch != stamp or self.snapshot is not frozen or not self.active():
                return
            if self.kind != "capsule":
                _check_polygon_page(frozen[0] if summary is not None else frozen, rendered, offset, count, summary)
        except WorkbenchError as error:
            if isValid(self) and self.epoch == stamp and self.active():
                if self.kind in ("convex", "rectangle"):
                    self.invalidate()
                self.status.setText(f"{error.code}：{error}")
            return
        if not isValid(self) or self.epoch != stamp or self.snapshot is not frozen or not self.active():
            return
        self.render_page(rendered)

    def source(self, row):
        return next((s for s in self.page["cut_sources"] if s["action_index"] == row["index"]), None)

    def render_page(self, rendered, *, overlay=None, references=()):
        self.status.clear()
        self.page = rendered
        with QSignalBlocker(self.rows):
            self.rows.setRowCount(len(rendered["steps"]))
            for i, row in enumerate(rendered["steps"]):
                values = (str(row["index"]), _row_label(row), _source_text(self.source(row)))
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(f"<qt>{escape(value)}</qt>")
                    self.rows.setItem(i, col, item)
            self.rows.setCurrentCell(-1, -1)
            if self.kind != "capsule":
                self.rows.resizeRowsToContents()
        origin = rendered["frame"]["origin_drawing_xy_mm"]
        rows = rendered["steps"] if overlay is None else overlay
        self.window._set_form_preview(self.dialog, [_drawable(row, origin) for row in rows if row["motion"] == "cut"],
                                      references=references)

    def locate(self, index, *_):
        if not self.active() or self.page is None:
            return
        self.detail.clear()
        if 0 <= index < len(self.page["steps"]):
            row = self.page["steps"][index]
            self.detail.setText(_detail(row, self.source(row)))


def _check_region_layout(operation, report):
    """Validate the complete typed source before exposing a layer or an action page."""
    rows, n = report.get("scan_rows"), report.get("row_count")
    ids = report["entity_ids"]
    if (type(n) is not int or not 1 <= n <= pocket.MAX_SCAN_ROWS or type(rows) is not list or len(rows) != n
            or report.get("verification") != pocket_split_convex.VERIFICATION
            or report.get("boundary_path_anchor_id") != ids[0] or report.get("island_ids") != []
            or report.get("coverage_verified") is not False or report.get("residual_material_possible") is not True
            or any(report.get(key) is not False for key in ("machine_ready", "toolpath_exportable", "writes_files"))
            or any(not isinstance(step, toolpath_model.Motion) or step.arc is not None
                   or step.entity_id != ids[0] or step.path_closed is not False
                   or type(step.path_ref) is not tuple or len(step.path_ref) != 2 for step in operation.steps)):
        raise WorkbenchError("PREVIEW_MISMATCH", "不是完整的原线无岛扫描模型。")
    for index, row in enumerate(rows):
        if (type(row) is not dict or row.keys() != {"scan_row", "start_edge_indices", "end_edge_indices"}
                or type(row["scan_row"]) is not int or row["scan_row"] != index):
            raise WorkbenchError("PREVIEW_MISMATCH", "原边证据的扫描索引不符。")
        for tag in ("start_edge_indices", "end_edge_indices"):
            indices = row[tag]
            if (type(indices) is not list or not 1 <= len(indices) <= 2
                    or any(type(k) is not int or not 0 <= k < len(ids) for k in indices)
                    or indices != sorted(set(indices))):
                raise WorkbenchError("PREVIEW_MISMATCH", "原边证据不属于本次确切原线。")
    plan = []
    offset, previous, previous_z = 0, None, 0.
    safe = report["parameters"]["safety_z_mm"]
    for layer, (level_index, level_group) in enumerate(groupby(operation.steps, key=lambda step: step.path_ref[0])):
        start = offset
        cuts = []
        for row_number, (ref, group) in enumerate(groupby(level_group, key=lambda step: step.path_ref)):
            part = tuple(group)
            motions = tuple(step.motion for step in part)
            if (ref != (layer, row_number)
                    or motions not in (("approach", "cut", "retract"), ("connect", "approach", "cut", "retract"))
                    or any(a.end != b.start for a, b in zip(part, part[1:]))
                    or previous is not None and previous != part[0].start
                    or motions[0] == "connect" and (previous is None or part[0].start[2] != safe
                                                     or part[0].end[2] != safe or part[0].start == part[0].end)):
                raise WorkbenchError("PREVIEW_MISMATCH", "扫描行、虚拟空移或动作接续不符。")
            approach, cut, retract = part[-3:]
            if (approach.start[:2] != approach.end[:2] or retract.start[:2] != retract.end[:2]
                    or approach.start[2] != safe or retract.end[2] != safe
                    or cut.start[1:] != cut.end[1:] or cut.start[0] == cut.end[0]
                    or (cut.start[0] < cut.end[0]) != (row_number % 2 == 0)
                    or cuts and cut.start[2] != cuts[0]["start_mm"][2]):
                raise WorkbenchError("PREVIEW_MISMATCH", "真实扫描切段或垂直进退与当前层不符。")
            cuts.append(cut.as_dict())
            previous = part[-1].end
            offset += len(part)
        if len(cuts) != n or level_index != layer or not cuts[0]["start_mm"][2] < previous_z:
            raise WorkbenchError("PREVIEW_MISMATCH", "计算模型缺少扫描行或真实层。")
        previous_z = cuts[0]["start_mm"][2]
        plan.append((start, offset, previous_z, tuple(cuts)))
    if not plan or previous_z != -report["parameters"]["depth_mm"]:
        raise WorkbenchError("PREVIEW_MISMATCH", "计算模型没有到达声明的最后一层。")
    return tuple(plan)


def _check_round_island_layout(operation, report):
    """Review the actual packaged actions and their original ends, without recomputing CAM."""
    algorithm = pocket_split_convex_round_island
    ids, edges = report["entity_ids"], report["source_edges"]
    rows, spans, depths = report["row_count"], report["scan_spans"], report["depths_mm"]
    reject = WorkbenchError("PREVIEW_MISMATCH", "圆岛扫描、原件证据或动作与冻结模型不符。")
    if (report["verification"] != algorithm.VERIFICATION or report["boundary_path_anchor_id"] != ids[0]
            or report["island_ids"] != ids[-1:] or report["island"]["entity_id"] != ids[-1]
            or type(rows) is not int or not 1 <= rows <= pocket.MAX_SCAN_ROWS
            or type(spans) is not list or report["span_count_per_layer"] != len(spans)
            or not rows < len(spans) <= 2 * rows or not depths
            or depths[-1] != -report["parameters"]["depth_mm"]
            or not all(a > b for a, b in zip([0., *depths], depths))
            or report["residual_material_possible"] is not True
            or any(report.get(key) is not False for key in ("coverage_verified", "machine_ready", "toolpath_exportable",
                                                           "writes_files", "supports_save", "supports_export"))
            or report["scan_witness_hash"] != algorithm.witness_digest(edges, report)
            or report["model_hash"] != sha256(toolpath_model.Toolpath((operation,)).to_json().encode("utf-8")).hexdigest()):
        raise reject
    split_rows = []
    span_index = 0
    for number, (row, group) in enumerate(groupby(spans, key=lambda span: span["scan_row"])):
        if type(row) is not int or row != number:
            raise reject
        parts = tuple(group)
        expected = ("left_of_island", "right_of_island") if row % 2 == 0 else ("right_of_island", "left_of_island")
        fragments = tuple(span["fragment"] for span in parts)
        if fragments not in (("whole",), expected):
            raise reject
        if len(parts) == 2:
            split_rows.append(row)
        for part, span in enumerate(parts):
            if span["path_index"] != span_index:
                raise reject
            for j, key in enumerate(("start_limits", "end_limits")):
                limits = span[key]
                if len(parts) == 2 and part != j:
                    if limits != [{"kind": "island", "entity_id": ids[-1]}]:
                        raise reject
                    continue
                indices = []
                for limit in limits:
                    i = limit.get("edge_index")
                    if (type(i) is not int or not 0 <= i < len(edges) or
                            limit != {"kind": "outer_edge", "edge_index": i, **edges[i]}):
                        raise reject
                    indices.append(i)
                if not 1 <= len(indices) <= 2 or indices != sorted(set(indices)):
                    raise reject
            span_index += 1
    witnessed = report["both_sides_of_original_island_scan_rows"]
    if number + 1 != rows or not witnessed or witnessed != sorted(set(witnessed)) or not set(witnessed) <= set(split_rows):
        raise reject
    algorithm.verify_packaged(operation, report, ids, report["parameters"]["safety_z_mm"])
    offset = 0
    plan = []
    for layer, actions in groupby(operation.steps, key=lambda step: step.path_ref[0]):
        part = tuple(actions)
        stop = offset + len(part)
        plan.append((offset, stop, depths[layer], tuple(step.as_dict() for step in part if step.motion == "cut")))
        offset = stop
    return tuple(plan)


class _RegionReview(_ContourReview):
    """Use the shared source form, action table and evidence pane, with real bounded layer pages."""

    def clear(self):
        super().clear()
        if isValid(self):
            self.plan = self.region_report = None
            self.references = ()
            with QSignalBlocker(self.part):
                self.part.clear()
                self.part.addItem("先选实际深度层", None)
            self.part.setEnabled(False)

    def install(self, snapshot, operation, report, digest, *, original_circle=None):
        plan = (_check_region_layout(operation, report) if original_circle is None
                else _check_round_island_layout(operation, report))
        self.clear()
        self.plan, self.region_report = plan, deepcopy(report)
        self.snapshot, self.digest = snapshot, digest
        if original_circle is None:
            summary = (f"无岛区域清料 · {report['row_count']} 行 × {len(plan)} 层 · 共 {report['step_count']} 个动作。"
                       "\n画布只画所选层实际扫描切段；表格分页。进给、转速未声明。")
        else:
            circle = report["island"]
            self.references = (original_circle,)
            summary = (f"原圆形保留区 {_id_text(circle['entity_id'])} · 工件圆心 {tuple(circle['work_center_mm'])} mm"
                       f" · 半径 {circle['radius_mm']} mm。"
                       f"\n{report['row_count']} 行／每层 {report['span_count_per_layer']} 条切段 × {len(plan)} 层"
                       f" · {len(report['both_sides_of_original_island_scan_rows'])} 行核到原圆两侧。"
                       "\n进给、转速未声明。")
        self.summary.setText(f"{summary}\n模型摘要：{digest}")
        self.summary.setToolTip(digest)
        with QSignalBlocker(self.layer):
            for i, (_, _, z, _) in enumerate(plan):
                self.layer.addItem(f"第 {i+1} 层 · Z {z} mm", i)
        self.layer.setEnabled(True)

    def show_layer(self, *_):
        if not self.active() or self.snapshot is None:
            return
        level = self.layer.currentData()
        with QSignalBlocker(self.part):
            self.part.clear()
            if level is None:
                self.part.addItem("先选实际深度层", None)
            else:
                start, stop, _, _ = self.plan[level]
                pages = tuple(range(start, stop, _REGION_PAGE_SIZE))
                for i, offset in enumerate(pages):
                    self.part.addItem(f"第 {i+1}/{len(pages)} 页（动作 {offset}–{min(offset+_REGION_PAGE_SIZE,stop)-1}）", offset)
                self.part.setCurrentIndex(0)
        self.part.setEnabled(level is not None)
        self.show_part()

    def show_part(self, *_):
        self.epoch += 1
        stamp, frozen = self.epoch, self.snapshot
        if not self.active() or frozen is None:
            return
        self.clear_page()
        level, offset = self.layer.currentData(), self.part.currentData()
        if level is None or offset is None:
            return
        _, stop, _, cuts = self.plan[level]
        n = min(_REGION_PAGE_SIZE, stop-offset)
        operation, _ = frozen
        summary = self.region_report
        try:
            page = self.page_reader(frozen, offset, n, self.digest)
            if not isValid(self) or self.epoch != stamp or self.snapshot is not frozen or not self.active():
                return
            end = offset+n
            expected = summary | {"offset": offset, "next_offset": end if end < len(operation.steps) else None,
                                  "steps": [{"index": i, **step.as_dict()}
                                            for i, step in enumerate(operation.steps[offset:end], offset)]}
            if page != expected:
                raise WorkbenchError("PREVIEW_MISMATCH", "区域动作页与冻结模型或原边来源不符。")
        except WorkbenchError as error:
            if isValid(self) and self.epoch == stamp and self.active():
                self.invalidate()
                self.status.setText(f"{error.code}：{error}")
            return
        self.render_page(page, overlay=cuts, references=self.references)

    def source(self, row):
        if row["motion"] != "cut":
            return None
        if self.references:
            return self.region_report["scan_spans"][row["path_ref"][1]]
        return self.region_report["scan_rows"][row["path_ref"][1]] | {"source_edges": self.region_report["source_edges"]}


def _check_polygon_layers(operation, report, cuts, stride, shape, rectangle):
    """Check only the frozen review's layer layout and original-edge ownership."""
    if any(not isinstance(step, toolpath_model.Motion) for step in operation.steps):
        raise WorkbenchError("PREVIEW_MISMATCH", f"{shape}预览不接受附加事件。")
    outside = report["parameters"]["compensation"] == "outside"
    if rectangle:
        policy = "round_quarter_arc" if outside else "exact_inset_intersection"
    else:
        policy = "rounded_convex_vertex" if outside else "inset_line_intersection"
    sign = -1 if report["winding"] == "clockwise" else 1
    source = report["source_edges"]
    expected = []
    for offset in range(0, len(operation.steps), stride):
        rows = operation.steps[offset:offset + stride]
        enter, *layer, leave = rows
        if ((enter.motion, leave.motion) != ("approach", "retract")
                or any(step.path_ref != (offset // stride, 0) or step.path_closed is not True
                       or step.entity_id != source[0]["entity_id"] for step in rows)
                or enter.end != leave.start or enter.start != leave.end
                or any(a.end != b.start for a, b in zip(rows, rows[1:]))):
            raise WorkbenchError("PREVIEW_MISMATCH", f"{shape}的真实进退、原件路径锚点或层边界不符。")
        for j, motion in enumerate(layer):
            index = j // 2 if outside else j
            corner = outside and j % 2 == 1
            ids = [index, (index + 1) % len(source)] if corner else [index]
            if (motion.motion != "cut" or not motion.start[2] == motion.end[2] == enter.end[2]
                    or (motion.arc is not None) != corner
                    or (corner and (not 0 < motion.arc.sweep * sign < 180
                                    or motion.arc.radius != report["tool"]["diameter_mm"] / 2
                                    or rectangle and motion.arc.sweep != sign * 90.))):
                raise WorkbenchError("PREVIEW_MISMATCH", f"{shape}的真实直切或有向圆角不符。")
            expected.append({"action_index": offset + j + 1, "edge_indices": ids,
                             "source_kind": "rounded_corner" if corner else "parallel_edge",
                             "entity_ids": [source[i]["entity_id"] for i in ids],
                             "reversals": [source[i]["reverse"] for i in ids]})
    if report["corner_policy"] != policy or cuts != expected:
        raise WorkbenchError("PREVIEW_MISMATCH", f"{shape}的角策略或切段原件不符。")


def _check_polygon_page(snapshot, page, offset, count, saved_summary=None):
    operation, report, labels = snapshot
    end = offset + count
    expected = report | {
        "offset": offset, "next_offset": end if end < len(operation.steps) else None,
        "steps": [{"index": i, **row.as_dict()} for i, row in enumerate(operation.steps[offset:end], offset)],
        "cut_sources": [row for row in labels if offset <= row["action_index"] < end],
    }
    if saved_summary is not None:
        del expected["model_hash"]
        expected |= saved_summary
    if page != expected:
        raise WorkbenchError("PREVIEW_MISMATCH", "层页与现有冻结刀路、复算摘要或原件来源不符。")


def _shown(window, dialog):
    return (isValid(window) and isValid(dialog) and window._operation_form is dialog
            and dialog.isVisible() and window.isVisible() and not dialog.isMinimized() and not window.isMinimized())


def _watch(window, dialog, retire, clear):
    dialog._repair_reset = retire
    dialog.preview_hidden.connect(clear)
    watcher = _FormVisibility(dialog, window, clear)
    dialog._capsule_contour_visibility = watcher

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)


def _same_context(report, guard, scope):
    return (report.get("document_id"), report.get("revision"), report.get("scope")) == (
        guard["document_id"], guard["expected_revision"], scope)


class _PlanChange:
    """Retire this form's pending write before any late nested event can confirm."""

    def __init__(self, prefix, active, shown, commands, section, refresh, status, *, scope):
        self.active, self.shown, self.commands, self.refresh, self.status = active, shown, commands, refresh, status
        self.scope = scope
        self.pending, self.busy, self.epoch = None, False, 0
        self.confirm = _button("Confirm", "确认", prefix=prefix)
        self.cancel = _button("Cancel", "取消待确认动作", prefix=prefix)
        section.addWidget(self.confirm)
        section.addWidget(self.cancel)
        self.confirm.clicked.connect(self.apply)
        self.cancel.clicked.connect(self.reset)
        self.sync()

    def sync(self):
        if not isValid(self.confirm):
            return
        for widget in (self.confirm, self.cancel):
            widget.setVisible(self.pending is not None)
            widget.setEnabled(self.pending is not None and not self.busy and self.active())

    def clear(self):
        self.epoch += 1
        self.pending = None
        if isValid(self.status):
            self.status.clear()
        self.sync()

    def reset(self):
        self.clear()
        self.refresh()

    def stage(self, caption, explanation, write):
        self.pending = (caption, write, self.epoch)
        self.confirm.setText(f"确认在工程内存{caption}")
        self.status.setText(explanation)
        self.refresh()

    def apply(self):
        pending = self.pending
        if self.busy or pending is None or not self.confirm.isEnabled():
            return
        caption, write, epoch = pending

        def current():
            return self.active() and self.pending is pending and self.epoch == epoch

        if not current():
            return
        self.busy = True
        self.refresh()
        try:
            result = write(current)
            # A successful edit retires the old project guard synchronously;
            # only acknowledge its own result in the still-visible form.
            if result["changed"] and self.shown() and _same_context(
                    result, self.commands.guard(), self.scope):
                self.status.setText(f"已在工程内存{caption}，未写盘。需要保留请用普通保存或另存为，继续操作请重开窗口。")
            elif current():
                self.clear()
                self.status.setText("名称与声明均未变化，没有新增历史或写盘。")
        except WorkbenchError as error:
            if current():
                self.clear()
                self.status.setText(f"未{caption} [{error.code}]：{error}")
        finally:
            self.busy = False
            self.refresh()


def open_capsule_contour_preview(window):
    return _open_split_contour_preview(window, kind="capsule")


def open_rectangle_contour_preview(window):
    return _open_split_contour_preview(window, kind="rectangle")


def open_convex_line_contour_preview(window):
    return _open_split_contour_preview(window, kind="convex")


def open_convex_line_region_preview(window):
    return _open_split_contour_preview(window, kind="region")


def open_convex_line_round_island_region_preview(window):
    return _open_split_contour_preview(window, kind="round_island")


def _open_split_contour_preview(window, *, kind):
    convex, rectangle, round_island = kind == "convex", kind == "rectangle", kind == "round_island"
    region = kind in ("region", "round_island")
    region_mode = (pocket_split_convex_round_island.MODE if round_island
                   else pocket_split_convex.MODE if region else None)
    variable_lines = convex or region
    prefix, scope, title = {
        "capsule": (_PREFIX, capsule_contour_toolpath.SCOPE, DIALOG_TITLE),
        "rectangle": ("rectangleContour", rectangle_contour_toolpath.SCOPE, RECTANGLE_DIALOG_TITLE),
        "convex": ("convexLineContour", convex_line_contour_toolpath.SCOPE, CONVEX_LINE_DIALOG_TITLE),
        "region": ("convexLineRegion", pocket_split_convex.SCOPE, CONVEX_LINE_REGION_DIALOG_TITLE),
        "round_island": ("convexLineRoundIslandRegion", pocket_split_convex_round_island.SCOPE,
                         CONVEX_LINE_ROUND_ISLAND_REGION_DIALOG_TITLE),
    }[kind]
    widgets = window._command_form(title)
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.setObjectName(prefix + "Dialog")
    dialog.resize(1040, 615)
    commands = window.commands
    guard = commands.guard()
    inventory = commands.list_entities(**guard, limit=100)
    kinds = ("LINE", "ARC") if kind == "capsule" else ("LINE",)
    source_entries = [entry for entry in inventory["entities"] if entry["type"] in kinds]
    heading = "按闭环顺序逐一指定四个原件及方向。第 1 件的定向起端对应预览起点；不从选区取值，不拼接原图。"
    if rectangle:
        heading += "仅接受四条原生轴向直线围成的矩形。"
    elif round_island:
        heading = ("S18 区域清料，不是沿边轮廓。明确选择一个原生 CIRCLE 保留区，并按闭环顺序逐件指定 "
                   "3–16 条原 LINE 和各自方向。只核严格凸斜边外框，不从选区取值、不拼图。")
    elif region:
        heading = ("S18 区域清料，不是沿边轮廓。按闭环顺序逐件指定 3–16 条原 LINE 和方向。"
                   "只核严格凸斜边无岛外框；若有保留岛，不可用本入口。不从选区取值，不拼图。")
    elif convex:
        heading = ("明确选择 3–16 条原生直线，按行填写闭环顺序及逐条方向；第一行决定起点。"
                   "只接受至少一条斜边的严格凸环，不从选区取值、不补缝或拼接原图。")
    if inventory["next_offset"] is not None:
        kind_text = "直线和圆" if round_island else "直线和圆弧" if kind == "capsule" else "直线"
        heading += f"列表只取当前图纸前 100 件中的{kind_text}，可贴完整 ID。"
    layout.addWidget(_text(prefix + "Scope", heading))
    panes = _named(QSplitter, "Panes", prefix=prefix)
    layout.addWidget(panes, 1)
    form_widget = QWidget()
    form = QFormLayout(form_widget)
    scroller = _named(QScrollArea, "SetupScroll", prefix=prefix)
    scroller.setWidget(form_widget)
    scroller.setWidgetResizable(True)
    panes.addWidget(scroller)
    picks, reversals, source_rows = [], [], []
    island = None
    if round_island:
        island = _picker("Island", [e for e in inventory["entities"] if e["type"] == "CIRCLE"], prefix=prefix)
        island.setAccessibleName("明确选择一个原生 CIRCLE 保留区")
        form.addRow("一个圆形保留区", island)
        form.labelForField(island).setBuddy(island)
    count = None
    if variable_lines:
        count = _combo("EdgeCount", "请选择原线数量",
                       tuple((str(i), i) for i in range(3, convex_line_contour_toolpath.MAX_EDGES + 1)), prefix=prefix)
        count.setAccessibleName("明确选择闭环原线数量")
        form.addRow("原线数量", count)
        form.labelForField(count).setBuddy(count)
    max_rows = convex_line_contour_toolpath.MAX_EDGES if variable_lines else 4
    for index in range(1, max_rows + 1):
        picker = _picker(f"Edge{index}", source_entries, prefix=prefix)
        picker.setAccessibleName(f"第 {index} 件原实体")
        reverse = _combo(f"Reverse{index}", "请选择方向", (("沿原方向", False), ("反向", True)), prefix=prefix)
        reverse.setAccessibleName(f"第 {index} 件方向")
        row = QHBoxLayout()
        row.addWidget(picker, 1)
        row.addWidget(reverse)
        form.addRow(f"第 {index} 件", row)
        picks.append(picker)
        reversals.append(reverse)
        source_rows.append(row)
    options = ()
    if not region:
        compensation = _combo("Compensation", "请选择", (("向内补偿", "inside"), ("向外补偿", "outside")), prefix=prefix)
        intent = _combo("Intent", "请选择", (("普通闭环轮廓", "profile"), ("到声明料底", "through_cut")), prefix=prefix)
        options = (compensation, intent)
        for title, control in zip(("补偿方式", "工艺意图"), options, strict=True):
            form.addRow(title, control)
            form.labelForField(control).setBuddy(control)
    fields = _Setup(form, prefix=prefix, region_mode=region_mode)

    def bound_form():
        return isValid(dialog) and isValid(window) and window._form_is_current(dialog) and commands.guard() == guard

    def active():
        return _shown(window, dialog) and bound_form()

    status = _text(prefix + "Status")

    def page_reader(*args):
        method = {
            "rectangle": commands._page_rectangle_contour_toolpath,
            "convex": commands._page_convex_line_contour_toolpath,
            "region": commands._page_convex_line_region_toolpath,
            "round_island": commands._page_convex_line_region_toolpath,
            "capsule": commands._page_capsule_contour_toolpath,
        }[kind]
        return method(*args)

    viewer = _RegionReview if region else _ContourReview
    review = viewer(window, dialog, active, page_reader, status, prefix=prefix, kind="region" if region else kind)
    panes.addWidget(review)
    panes.setSizes([535, 440])
    layout.addWidget(status)
    limits = ("虚拟安全面空移不算切削，不保证完整去料或设备安全；只读，不保存或输出。" if region else
              "仅核工件边界内的刀心，不验证完整刀具占料、夹持、进给或设备；预览不改图或导出。")
    if round_island:
        limits = "选层后：橙色点线标出原圆（非刀路）；绿色虚线是本层的实际切段。" + limits
    layout.addWidget(_text(prefix + "Limits", limits))
    change = None
    if not region:
        record_type = (rectangle_contour_plan if rectangle else
                       convex_line_contour_plan if convex else capsule_contour_plan)
        plan_status = _text(prefix + "PlanStatus")
        layout.addWidget(plan_status)
        archive = QHBoxLayout()
        name = _named(QLineEdit, "PlanName", prefix=prefix)
        name.setMaxLength(record_type.NAME_LIMIT)
        name.setPlaceholderText("手填离线方案名称（不是文件名）")
        name.setAccessibleName("离线方案名称")
        stage = _button("PlanPrepare", "准备在工程内存存入方案", prefix=prefix)
        archive.addWidget(name, 1)
        archive.addWidget(stage)
        change = _PlanChange(prefix + "Plan", active, lambda: _shown(window, dialog), commands, archive,
                             lambda: sync(), plan_status, scope=record_type.SCOPE)
        layout.addLayout(archive)
    buttons = QHBoxLayout()
    buttons.addStretch()
    prepare = _button("Prepare", "计算只读预览", prefix=prefix)
    close = _button("Close", "关闭", prefix=prefix)
    buttons.addWidget(prepare)
    buttons.addWidget(close)
    layout.addLayout(buttons)

    generation = 0
    busy = False
    trial = None

    def clear():
        nonlocal generation, trial
        generation += 1
        trial = None
        review.clear()
        if change is not None:
            change.clear()
        if isValid(status):
            status.clear()

    def retire():
        clear()
        if isValid(prepare):
            prepare.setEnabled(False)
            if change is not None:
                stage.setEnabled(False)
        if round_island and isValid(status):
            status.setText("工程、版本或选区已变化，请关闭并重开此命令。")

    def n_sources():
        return (count.currentData() or 0) if variable_lines else 4

    def sync():
        if not isValid(prepare):
            return
        current = bound_form()
        n = n_sources()
        ids = [_chosen(pick) for pick in picks[:n]]
        island_id = _chosen(island) if island is not None else None
        distinct = len(set(ids)) == n
        required = (*reversals[:n], *options)
        archive_busy = change is not None and (change.busy or change.pending is not None)
        prepare.setEnabled(current and not busy and not archive_busy and n > 0 and distinct and all(ids)
                           and (not round_island or bool(island_id) and island_id not in ids)
                           and fields.ready() and all(item.currentData() is not None for item in required))
        if change is not None:
            if convex:
                stage.setVisible(change.pending is None)
            stage.setEnabled(current and not busy and not archive_busy and trial is not None
                             and review.snapshot is not None and bool(name.text())
                             and (not rectangle or review.page is not None))
            change.sync()
        if len([x for x in ids if x]) != len({x for x in ids if x}) and current:
            status.setText("原 LINE ID 须各不相同。" if variable_lines else "四件原实体 ID 须各不相同。")
        elif round_island and island_id and island_id in ids and current:
            status.setText("圆形保留区须有独立的原生 CIRCLE ID，不得使用原外边 ID。")

    def changed(*_):
        clear()
        sync()

    def size_changed(*_):
        n = n_sources()
        for i, (row, pick, reverse) in enumerate(zip(source_rows, picks, reversals, strict=True)):
            if i >= n:
                with QSignalBlocker(pick), QSignalBlocker(reverse):
                    pick.setCurrentIndex(-1)
                    pick.clearEditText()
                    reverse.setCurrentIndex(0)
            form.setRowVisible(row, i < n)
        changed()

    def prepare_archive():
        bound = trial
        if bound is None or not active() or not stage.isEnabled():
            return
        epoch, new_name = change.epoch, name.text()
        frozen, viewed, layer_epoch = review.snapshot, review.page, review.epoch
        level = review.layer.currentData()
        stamp = window._context_stamp()
        seal = None

        def same_rectangle_view():
            try:
                return (trial is bound and review.snapshot is frozen and review.page is viewed
                        and review.epoch == layer_epoch and review.layer.currentData() == level and name.text() == new_name
                        and review.digest == bound["model_hash"]
                        and cam.canonical_digest({"inputs": bound, "layer": viewed}) == seal)
            except (TypeError, ValueError):
                return False

        try:
            if rectangle:
                if frozen is None or viewed is None or level is None:
                    return
                _check_polygon_page(frozen, viewed, review.stride * level, review.stride)
                seal = cam.canonical_digest({"inputs": bound, "layer": viewed})
                rectangle_contour_plan._name(new_name)
                inspect_slot = commands.inspect_project_rectangle_contour_plan
            else:
                record_type.plan_name(new_name)
                inspect_slot = (commands.inspect_project_convex_line_contour_plan if convex
                                else commands.inspect_project_capsule_contour_plan)
            meta = inspect_slot(**guard)
            if not active() or change.epoch != epoch or bound is not trial or change.pending is not None:
                return
            if rectangle and not same_rectangle_view():
                raise WorkbenchError("PREVIEW_MISMATCH", "原输入或已看动作层发生变化，请重新审阅。")
            if not _same_context(meta, guard, record_type.SCOPE):
                raise WorkbenchError("STALE_DOCUMENT", "当前方案信息不属于此工程修订。")
            record = meta["plan"]
            if rectangle and record is not None:
                raise WorkbenchError("PROJECT_RECTANGLE_PLAN_EXISTS",
                                     "已有四线矩形声明，不覆盖；需要另建时请先明确移除原声明。")
            replace_guard = {} if record is None else {
                "expected_plan_id": record["id"], "expected_record_hash": record["record_hash"],
            }
            caption = "存入方案" if record is None else "替换方案"
            explanation = f"确认后{caption}「{new_name}」，只改工程内存，不写盘、不加入加工工序。"
            if record is not None:
                explanation += f"\n将替换「{record['name']}」 · 原 ID {record['id']} · 原摘要 {record['record_hash']}"
            elif rectangle:
                explanation += f"\n已看第 {level + 1} 层；完整 S17 模型 {bound['model_hash']}。仅存原四件及工件声明。"

            def confirm(current):
                if rectangle:
                    if not current() or not same_rectangle_view():
                        raise WorkbenchError("STALE_RECTANGLE_PLAN_VIEW", "确认时原输入或已看动作层已变化。")
                    result = commands._confirm_project_rectangle_contour_plan(
                        new_name, **bound, **guard, confirmed=True,
                        view_current=lambda: current() and same_rectangle_view())
                    expected = (stamp[0], stamp[1] + 1, stamp[2])

                    def shown_at_commit():
                        return _shown(window, dialog) and window._context_stamp() == expected

                    if result.get("changed") is not True or not shown_at_commit():
                        raise WorkbenchError("STALE_RECTANGLE_PLAN_VIEW", "原窗口已变化，未能复核存入结果。")
                    try:
                        actual = commands.inspect_project_rectangle_contour_plan(expected[0], expected[1])
                        if (not shown_at_commit() or actual != {k: v for k, v in result.items() if k != "changed"}
                                or actual["status"] != "ready_to_recalculate" or actual["plan"] is None
                                or actual["plan"]["name"] != new_name
                                or actual["plan"]["recipe"]["edges"] != bound["edges"]):
                            raise WorkbenchError("PREVIEW_MISMATCH", "未能核对已存四线矩形声明。")
                    except WorkbenchError:
                        if shown_at_commit():
                            plan_status.setText("存入后未能独立复核，请核对工程记录，不要重复确认。")
                        raise
                    return actual | {"changed": True}
                write = (commands._confirm_project_convex_line_contour_plan if convex
                         else commands._confirm_project_capsule_contour_plan)
                return write(new_name, **bound, **guard, confirmed=True, view_current=current, **replace_guard)

            change.stage(caption, explanation, confirm)
        except WorkbenchError as error:
            if active() and change.epoch == epoch:
                plan_status.setText(f"尚未准备存入 [{error.code}]：{error}")

    def run():
        nonlocal busy, trial
        if not active() or busy or not prepare.isEnabled():
            return
        clear()
        stamp = generation
        n = n_sources()
        edges = [{"entity_id": _chosen(pick), "reverse": direction.currentData()}
                 for pick, direction in zip(picks[:n], reversals[:n], strict=True)]
        chosen_intent = ("clear_split_convex_round_island_region" if round_island
                         else "clear_split_convex_region" if region else intent.currentData())
        busy = True
        sync()
        try:
            spec, setup = fields.values(None if region else compensation.currentData())
            compute = {
                "rectangle": commands._rectangle_contour_toolpath_snapshot,
                "convex": commands._convex_line_contour_toolpath_snapshot,
                "region": commands._convex_line_region_toolpath_snapshot,
                "round_island": commands._convex_line_round_island_toolpath_snapshot,
                "capsule": commands._capsule_contour_toolpath_snapshot,
            }[kind]
            extra = ({"island_id": _chosen(island)} if round_island
                     else {} if region else {"intent": chosen_intent})
            new = compute(edges=edges, spec=spec, setup=setup, **extra, **guard)
            if generation != stamp or not active():
                return
            op, report = new[:2]
            if round_island:
                parameters = cam.parameters(spec | {"mode": pocket_split_convex.MODE}) | {"mode": region_mode}
            else:
                parameters = cam.parameters(spec)
            ids = [edge["entity_id"] for edge in edges]
            expected = {"scope": scope, "document_id": guard["document_id"],
                        "revision": guard["expected_revision"], "source_edges": edges, "intent": chosen_intent,
                        "stock": setup["stock"], "tool": setup["tool"], "frame": setup["frame"],
                        "parameters": parameters, "step_count": len(op.steps),
                        "entity_ids": ids + ([extra["island_id"]] if round_island else []), "source": op.source.as_dict()}
            if any(report.get(key) != value for key, value in expected.items()):
                raise WorkbenchError("PREVIEW_MISMATCH", "返回的闭环预览不属于本次明确原件、声明或工程。")
            if round_island:
                original = commands.get_entity(guard["document_id"], extra["island_id"])
                if generation != stamp or not active():
                    return
                circle = report["island"]
                if ((original["type"], circle["type"], circle["entity_id"]) != ("CIRCLE", "CIRCLE", original["id"])
                        or circle["drawing_center_mm"] != original["center"] or circle["radius_mm"] != original["radius"]):
                    raise WorkbenchError("PREVIEW_MISMATCH", "圆岛证据不是这次明确选择的原 CIRCLE。")
                review.install(new, op, report, report["model_hash"],
                               original_circle=Circle(tuple(original["center"]), original["radius"]))
            else:
                review.install(new, op, report, report["model_hash"])
            if change is not None:
                trial = {"edges": edges, "spec": spec, "setup": setup, "intent": chosen_intent, "model_hash": report["model_hash"]}
        except (WorkbenchError, ValueError) as error:
            if generation == stamp and active():
                status.setText(f"{error.code}：{error}" if isinstance(error, WorkbenchError) else str(error))
        except (KeyError, TypeError, IndexError, AttributeError):
            if not round_island:
                raise
            if generation == stamp and active():
                status.setText("PREVIEW_MISMATCH：圆岛预览缺少完整模型或原件证据。")
        finally:
            busy = False
            sync()

    if variable_lines or rectangle:
        review.invalidate = changed
    _watch(window, dialog, retire, changed)
    for pick in (*picks, *([island] if island is not None else [])):
        pick.editTextChanged.connect(changed)
        pick.currentIndexChanged.connect(changed)
    for choice in (*reversals, *options):
        choice.currentIndexChanged.connect(changed)
    fields.connect(changed)
    if count is not None:
        count.currentIndexChanged.connect(size_changed)
        size_changed()
    if change is not None:
        name.textChanged.connect(change.reset)
        stage.clicked.connect(prepare_archive)
        if rectangle:
            review.layer.currentIndexChanged.connect(change.reset)
    prepare.clicked.connect(run)
    close.clicked.connect(dialog.reject)
    clear()
    dialog.open()
    sync()


_SOURCE_ISSUES = {
    "MISSING": "已删除", "CHANGED": "几何已变化", "ROLE_CHANGED": "角色已变化",
    "HIDDEN": "图层已隐藏", "LOCKED": "图层已锁定", "LAYER_MISSING": "原图层已缺失", "AMBIGUOUS": "原 ID 不唯一",
}


def _saved_description(meta, *, convex):
    if meta["plan"] is None:
        return "本工程没有已核斜边凸闭环离线方案。" if convex else "本工程没有已核四件长圆离线方案。"
    record = meta["plan"]
    issues = {issue["entity_id"]: issue["code"] for issue in meta["source_issues"]}
    issue_prefix = "CONVEX_LINE_PLAN_SOURCE_" if convex else "CAPSULE_PLAN_SOURCE_"
    recipe = record["recipe"]
    spec, setup = recipe["spec"], recipe["setup"]
    stock, tool, frame = setup["stock"], setup["tool"], setup["frame"]
    lines = [f"名称：{record['name']}", f"原 ID：{record['id']}", f"记录摘要：{record['record_hash']}",
             "来源过期，不能复算。" if meta["status"] == "stale" else
             ("原 LINE 当前可供明确复算，尚未计算。" if convex else "四个原件当前可供明确复算，尚未计算。"),
             "",
             f"{'向内补偿' if spec['compensation'] == 'inside' else '向外补偿'} · "
             f"{'到声明料底' if recipe['intent'] == 'through_cut' else '普通闭环轮廓'}",
             f"毛坯 {stock['stock_id']} · 厚 {stock['thickness_mm']} mm · 平底刀 {tool['tool_id']} Ø{tool['diameter_mm']} mm",
             f"工件系 {frame['frame_id']} · 图纸原点 {tuple(frame['origin_drawing_xy_mm'])} mm · 毛坯顶面 Z=0",
             f"总深 {spec['depth_mm']} mm · 每层上限 {spec['max_stepdown_mm']} mm · 虚拟安全 Z {spec['safety_z_mm']} mm", ""]
    for index, edge in enumerate(recipe["edges"]):
        key = edge["entity_id"]
        source = _source_text(edge | {"edge_index": index})
        role = "外框" if record["stored_roles"][key] == "outline" else "未分配"
        issue = issues.get(key)
        problem = "当前" if issue is None else f"{_SOURCE_ISSUES.get(issue.removeprefix(issue_prefix), '不可用')} [{issue}]"
        lines.append(f"{source} · 原角色 {role} · {problem}")
    return "\n".join(lines)


def open_saved_capsule_contour_plan(window):
    return _open_saved_contour_plan(window, convex=False)


def open_saved_convex_line_contour_plan(window):
    return _open_saved_contour_plan(window, convex=True)


def _open_saved_contour_plan(window, *, convex):
    widgets = window._command_form(CONVEX_LINE_SAVED_DIALOG_TITLE if convex else SAVED_DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, _ = widgets
    prefix = "convexLineContourSaved" if convex else _PREFIX + "Saved"
    dialog.setObjectName(prefix + "Dialog")
    dialog.resize(1040, 585)
    commands, guard = window.commands, window.commands.guard()
    record_type = convex_line_contour_plan if convex else capsule_contour_plan
    preview_scope = convex_line_contour_toolpath.SCOPE if convex else capsule_contour_toolpath.SCOPE

    def bound_form():
        return isValid(dialog) and isValid(window) and window._form_is_current(dialog) and commands.guard() == guard

    def active():
        return _shown(window, dialog) and bound_form()

    layout.addWidget(_text(prefix + "Scope", "先读取已核声明和原件状态，另行点击才复算。只改工程内存的移除不会写盘；方案不属于普通加工工序或设备输出。"))
    panes = QSplitter()
    layout.addWidget(panes, 1)
    meta = _named(QPlainTextEdit, "Metadata", prefix=prefix)
    meta.setReadOnly(True)
    meta.setAccessibleName("原方案身份、原件方向和来源状态")
    panes.addWidget(meta)
    status = _text(prefix + "Status")
    tabs = probes = None
    if convex:
        review = _ContourReview(window, dialog, active, lambda *args: commands._page_project_convex_line_contour_plan(*args),
                                status, prefix=prefix, kind="convex")
        panes.addWidget(review)
    else:
        tabs = _named(QTabWidget, "Tabs", prefix=prefix)
        review = _ContourReview(window, dialog, lambda: active() and tabs.currentIndex() == 0,
                                lambda *args: commands._page_project_capsule_contour_plan(*args), status, prefix=prefix)
        probes = CapsuleContourProbePanel(
            commands, lambda snapshot: active() and tabs.currentIndex() == 1 and review.snapshot is snapshot, _detail, tabs,
        )
        tabs.addTab(review, "分层动作")
        tabs.addTab(probes, "样点复核")
        tabs.setTabEnabled(1, False)
        panes.addWidget(tabs)
    panes.setSizes([450, 560])
    layout.addWidget(status)
    bar = QHBoxLayout()
    inspect = _button("Inspect", "读取工程方案", prefix=prefix)
    recalc = _button("Recalculate", "按原声明重算并查看", prefix=prefix)
    remove = _button("PrepareRemove", "准备在工程内存移除方案", prefix=prefix)
    for button in (inspect, recalc, remove):
        bar.addWidget(button)
    change = _PlanChange(prefix, active, lambda: _shown(window, dialog), commands, bar, lambda: sync(), status,
                         scope=record_type.SCOPE)
    bar.addStretch(1)
    close = _button("Close", "关闭", prefix=prefix)
    bar.addWidget(close)
    layout.addLayout(bar)
    seen = None
    epoch = 0
    busy = False

    def drop_samples():
        if probes is None:
            return
        probes.clear_binding()
        if isValid(tabs):
            with QSignalBlocker(tabs):
                tabs.setCurrentIndex(0)
                tabs.setTabEnabled(1, False)

    def clear(*_):
        nonlocal seen, epoch
        epoch += 1
        seen = None
        review.clear()
        drop_samples()
        change.clear()
        if isValid(meta):
            meta.clear()
            sync()

    def sync():
        if not isValid(inspect):
            return
        available = (bound_form() and (tabs is None or tabs.currentIndex() == 0)
                     and not busy and not change.busy and change.pending is None)
        if convex:
            for button in (inspect, recalc, remove):
                button.setVisible(change.pending is None)
        inspect.setEnabled(available)
        filled = seen is not None and seen["plan"] is not None
        recalc.setEnabled(available and filled and seen["status"] == "ready_to_recalculate")
        remove.setEnabled(available and filled)
        change.sync()

    def read_slot():
        nonlocal seen, busy
        if not active() or not inspect.isEnabled():
            return
        clear()
        stamp = epoch
        busy = True
        sync()
        try:
            inspect_slot = commands.inspect_project_convex_line_contour_plan if convex else commands.inspect_project_capsule_contour_plan
            result = inspect_slot(**guard)
            if stamp != epoch or not active():
                return
            if not _same_context(result, guard, record_type.SCOPE):
                raise WorkbenchError("STALE_DOCUMENT", "当前方案信息不属于此工程修订。")
            meta.setPlainText(_saved_description(result, convex=convex))
            seen = result
        except WorkbenchError as error:
            if stamp == epoch and active():
                status.setText(f"未读取已核声明 [{error.code}]：{error}")
        finally:
            busy = False
            sync()

    def recompute():
        nonlocal busy
        if not active() or not recalc.isEnabled():
            return
        stamp, record = epoch, seen["plan"]
        identity = {"plan_id": record["id"], "name": record["name"], "record_hash": record["record_hash"]}
        review.clear()
        drop_samples()
        status.clear()
        busy = True
        sync()
        try:
            read_slot_snapshot = (commands._project_convex_line_contour_plan_snapshot if convex
                                  else commands._project_capsule_contour_plan_snapshot)
            frozen = read_slot_snapshot(**identity, **guard)
            if stamp != epoch or not active():
                return
            model, summary, _, _ = frozen
            op, report, _ = model
            if (not _same_context(summary, guard, record_type.REVIEW_SCOPE)
                    or any(summary.get(k) != value for k, value in identity.items())
                    or summary.get("source_preview_scope") != preview_scope
                    or summary.get("current_model_hash") != report.get("model_hash")
                    or not record_type.valid_hash(summary.get("review_hash"))):
                raise WorkbenchError("PREVIEW_MISMATCH", "复算结果不属于当前原方案。")
            if convex:
                recipe = record["recipe"]
                want = {**identity, "scope": record_type.REVIEW_SCOPE, "record_schema_version": record_type.VERSION,
                        "document_id": guard["document_id"], "revision": guard["expected_revision"],
                        "current_model_hash": report["model_hash"]}
                expected = {"document_id": want["document_id"], "revision": want["revision"],
                            "scope": preview_scope, "source_edges": recipe["edges"], "parameters": recipe["spec"],
                            "intent": recipe["intent"], "step_count": len(op.steps),
                            "stock": recipe["setup"]["stock"], "tool": recipe["setup"]["tool"],
                            "frame": recipe["setup"]["frame"], "source": op.source.as_dict()}
                if (summary["review_hash"] != cam.canonical_digest(want)
                        or any(report.get(k) != value for k, value in expected.items())
                        or op.source.as_dict()["parameter_sources"] != recipe["setup"]["sources"]):
                    raise WorkbenchError("PREVIEW_MISMATCH", "完整复算身份、原 LINE 或原声明不符。")
            review.install(frozen, op, report, summary["review_hash"], saved=True)
            if probes is not None:
                probes.install(frozen)
                tabs.setTabEnabled(1, True)
        except WorkbenchError as error:
            if stamp == epoch and active():
                status.setText(f"未得到完整层动作 [{error.code}]：{error}")
        finally:
            busy = False
            sync()

    def prepare_remove():
        if not active() or not remove.isEnabled():
            return
        record = seen["plan"]

        def remove_current(current):
            remove_slot = (commands._remove_project_convex_line_contour_plan if convex
                           else commands._remove_project_capsule_contour_plan)
            return remove_slot(record["id"], record["name"], record["record_hash"],
                               **guard, confirmed=True, view_current=current)

        change.stage("移除方案",
                     f"将移除「{record['name']}」 · 原 ID {record['id']} · 原摘要 {record['record_hash']}。"
                     "\n保留原件与其他方案，不写盘。", remove_current)

    def switch_view(index):
        if index == 1:
            review.hide_layer()
            change.clear()
            probes.sync()
        else:
            probes.clear_result()
            review.show_layer()
        sync()

    if convex:
        review.invalidate = clear
    if tabs is not None:
        tabs.currentChanged.connect(switch_view)
    _watch(window, dialog, clear, clear)
    inspect.clicked.connect(read_slot)
    recalc.clicked.connect(recompute)
    remove.clicked.connect(prepare_remove)
    close.clicked.connect(dialog.reject)
    dialog.open()
    sync()
