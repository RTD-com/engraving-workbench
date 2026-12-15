"""Explicit human review of the unchanged four-original-edge S17 preview."""

from html import escape

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import cam, capsule_contour_toolpath
from .document import WorkbenchError
from .engraving_region_panel import _chosen, _id_text, _picker
from .geometry import Arc, Line
from .machining_setup_panel import SOURCE_LABELS
from .relief_finishing_panel import _FormVisibility, _strict_mm, _text

MENU_TITLE = "四件长圆刀路预览…"
DIALOG_TITLE = "四件长圆刀路预览（只读）"
_PREFIX = "capsuleContour"
_MOTIONS = {"approach": "垂直进入", "cut": "刀心切段", "retract": "垂直退出"}


def _named(cls, key, *args):
    return cls(*args, objectName=_PREFIX + key)


def _button(key, caption):
    button = _named(QPushButton, key, caption)
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


def _combo(key, hint, entries=()):
    box = _named(QComboBox, key)
    box.addItem(hint, None)
    for caption, value in entries:
        box.addItem(caption, value)
    return box


class _Setup:
    def __init__(self, form):
        self.fields = {}

        def row(title, entries):
            layout = QHBoxLayout()
            for key, caption in entries:
                field = _named(QLineEdit, key)
                field.setAccessibleName(caption)
                field.setPlaceholderText(caption)
                self.fields[key] = field
                layout.addWidget(field, 1)
            form.addRow(title, layout)

        row("标识", (("StockId", "毛坯 ID"), ("ToolId", "刀具 ID"), ("FrameId", "坐标系 ID")))
        row("毛坯边界（工件 mm）", (("Left", "左"), ("Bottom", "下"), ("Right", "右"), ("Top", "上")))
        row("工件原点（图纸 mm）", (("OriginX", "X"), ("OriginY", "Y")))
        row("毛坯与刀具（mm）", (("Thickness", "料厚"), ("Diameter", "平底刀直径")))
        row("分层（mm）", (("Depth", "总深"), ("Stepdown", "每层上限"), ("SafeZ", "虚拟安全 Z")))
        self.sources = _combo("Sources", "请选择全部所填参数的来源",
                              [(label, code) for code, label in SOURCE_LABELS.items()])
        self.axes = _named(QCheckBox, "Axes", "确认平底刀、XY 同向、毛坯顶面为工件 Z=0")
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
        spec = {"mode": "closed_profile", "compensation": compensation, "work_origin_mm": origin,
                "stock_bounds_mm": box, "tool_diameter_mm": diameter, "depth_mm": mm("Depth"),
                "max_stepdown_mm": mm("Stepdown"), "safety_z_mm": mm("SafeZ")}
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
    direction = "反向" if source["reverse"] else "原向"
    return f"第 {source['edge_index'] + 1} 件 · {_id_text(source['entity_id'])} · {direction}"


def _row_label(row):
    if row["type"] == "arc":
        direction = "顺时针" if row["sweep_deg"] < 0 else "逆时针"
        return f"真半圆 {row['sweep_deg']:+g}° · {direction}"
    return "直线" if row["motion"] == "cut" else _MOTIONS[row["motion"]]


def _detail(row, source):
    coords = f"工件 XYZ (mm)：{tuple(row['start_mm'])} → {tuple(row['end_mm'])}"
    label = f"动作 {row['index']} · {_row_label(row)} · {_source_text(source)}\n{coords}"
    if row["type"] == "arc":
        label += (f"\n工件圆心 XYZ (mm) {tuple(row['center_mm'])} · 半径 {row['radius_mm']} mm"
                  f" · 起角 {row['start_angle_deg']}° · 有向扫角 {row['sweep_deg']:+g}°")
    return label


def open_capsule_contour_preview(window):
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(1040, 615)
    commands = window.commands
    guard = commands.guard()
    inventory = commands.list_entities(**guard, limit=100)
    source_entries = [entry for entry in inventory["entities"] if entry["type"] in ("LINE", "ARC")]
    heading = ("按闭环顺序逐一指定四个原件及方向。第 1 件的定向起端对应预览起点；不从选区取值，不拼接原图。")
    if inventory["next_offset"] is not None:
        heading += "列表只取当前图纸前 100 件中的直线和圆弧，可贴完整 ID。"
    layout.addWidget(_text(_PREFIX + "Scope", heading))
    panes = QSplitter()
    layout.addWidget(panes, 1)
    form_widget = QWidget()
    form = QFormLayout(form_widget)
    scroller = QScrollArea()
    scroller.setWidget(form_widget)
    scroller.setWidgetResizable(True)
    panes.addWidget(scroller)
    picks, reversals = [], []
    for index in range(1, 5):
        picker = _picker(f"Edge{index}", source_entries, prefix=_PREFIX)
        picker.setAccessibleName(f"第 {index} 件原实体")
        reverse = _combo(f"Reverse{index}", "请选择方向", (("沿原方向", False), ("反向", True)))
        reverse.setAccessibleName(f"第 {index} 件方向")
        row = QHBoxLayout()
        row.addWidget(picker, 1)
        row.addWidget(reverse)
        form.addRow(f"第 {index} 件", row)
        picks.append(picker)
        reversals.append(reverse)
    compensation = _combo("Compensation", "请选择", (("向内补偿", "inside"), ("向外补偿", "outside")))
    intent = _combo("Intent", "请选择", (("普通闭环轮廓", "profile"), ("到声明料底", "through_cut")))
    for name, control in (("补偿方式", compensation), ("工艺意图", intent)):
        form.addRow(name, control)
        form.labelForField(control).setBuddy(control)
    fields = _Setup(form)
    review = QWidget()
    contents = QVBoxLayout(review)
    panes.addWidget(review)
    panes.setSizes([535, 440])
    summary = _text(_PREFIX + "Summary")
    summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layer = _combo("Layer", "请选择一个实际深度层")
    layer.setAccessibleName("查看实际深度层")
    rows = _named(QTableWidget, "Rows")
    rows.setColumnCount(3)
    rows.setHorizontalHeaderLabels(("动作索引", "类型和方向", "原切段来源"))
    rows.verticalHeader().hide()
    rows.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    rows.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    rows.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    detail = _text(_PREFIX + "Detail")
    detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    for widget in (summary, layer, rows, detail):
        contents.addWidget(widget)
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    layout.addWidget(_text(_PREFIX + "Limits", "仅核工件边界内的刀心，不验证完整刀具占料、夹持、进给或设备；不保存、合并或导出。"))
    buttons = QHBoxLayout()
    buttons.addStretch()
    prepare = _button("Prepare", "计算只读预览")
    close = _button("Close", "关闭")
    buttons.addWidget(prepare)
    buttons.addWidget(close)
    layout.addLayout(buttons)

    generation = 0
    busy = False
    snapshot = page = None

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.guard() == guard and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def clear_page():
        nonlocal page
        page = None
        if isValid(window) and window._operation_form is dialog:
            window.canvas.set_preview()
        if isValid(rows):
            with QSignalBlocker(rows):
                rows.setRowCount(0)
            detail.clear()

    def clear():
        nonlocal generation, snapshot
        generation += 1
        snapshot = None
        clear_page()
        if isValid(layer):
            with QSignalBlocker(layer):
                while layer.count() > 1:
                    layer.removeItem(layer.count()-1)
                layer.setCurrentIndex(0)
            layer.setEnabled(False)
            summary.clear()
            summary.setToolTip("")
            status.clear()

    def retire():
        clear()
        if isValid(prepare):
            prepare.setEnabled(False)

    def sync():
        if not isValid(prepare):
            return
        ids = [_chosen(pick) for pick in picks]
        distinct = len(set(ids)) == 4
        required = (*reversals, compensation, intent)
        prepare.setEnabled(active() and not busy and distinct and all(ids) and fields.ready()
                           and all(item.currentData() is not None for item in required))
        if len([x for x in ids if x]) != len({x for x in ids if x}) and active():
            status.setText("四件原实体 ID 须各不相同。")

    def changed(*_):
        clear()
        sync()

    def show_layer(*_):
        nonlocal page, generation
        generation += 1
        stamp = generation
        if not active() or snapshot is None:
            return
        clear_page()
        level = layer.currentData()
        if level is None:
            return
        frozen = snapshot
        try:
            rendered = commands._page_capsule_contour_toolpath(frozen, 6*level, 6, frozen[1]["model_hash"])
        except WorkbenchError as error:
            if generation == stamp and active():
                status.setText(f"{error.code}：{error}")
            return
        if generation != stamp or snapshot is not frozen or not active():
            return
        status.clear()
        page = rendered
        sources = {row["action_index"]: row for row in page["cut_sources"]}
        with QSignalBlocker(rows):
            rows.setRowCount(len(page["steps"]))
            for i, row in enumerate(page["steps"]):
                for col, value in enumerate((str(row["index"]), _row_label(row), _source_text(sources.get(row["index"])))):
                    item = QTableWidgetItem(value)
                    item.setToolTip(f"<qt>{escape(value)}</qt>")
                    rows.setItem(i, col, item)
            rows.setCurrentCell(-1, -1)
        origin = page["frame"]["origin_drawing_xy_mm"]
        window.canvas.set_preview([_drawable(row, origin) for row in page["steps"] if row["motion"] == "cut"])

    def locate(index, *_):
        if not active() or page is None:
            return
        detail.clear()
        if 0 <= index < len(page["steps"]):
            row = page["steps"][index]
            source = next((s for s in page["cut_sources"] if s["action_index"] == row["index"]), None)
            detail.setText(_detail(row, source))

    def run():
        nonlocal busy, snapshot
        if not active() or busy or not prepare.isEnabled():
            return
        clear()
        stamp = generation
        edges = [{"entity_id": _chosen(pick), "reverse": direction.currentData()}
                 for pick, direction in zip(picks, reversals, strict=True)]
        chosen_intent = intent.currentData()
        busy = True
        sync()
        try:
            spec, setup = fields.values(compensation.currentData())
            new = commands._capsule_contour_toolpath_snapshot(
                edges=edges, spec=spec, setup=setup, intent=chosen_intent, **guard,
            )
            if generation != stamp or not active():
                return
            op, report, _ = new
            expected = {"scope": capsule_contour_toolpath.SCOPE, "document_id": guard["document_id"],
                        "revision": guard["expected_revision"], "source_edges": edges, "intent": chosen_intent,
                        "stock": setup["stock"], "tool": setup["tool"], "frame": setup["frame"],
                        "parameters": cam.parameters(spec), "step_count": len(op.steps),
                        "entity_ids": [edge["entity_id"] for edge in edges], "source": op.source.as_dict()}
            if any(report.get(key) != value for key, value in expected.items()) or not op.steps or len(op.steps) % 6:
                raise WorkbenchError("PREVIEW_MISMATCH", "返回的闭环预览不属于当前四件、声明或工程。")
            snapshot = new
            direction = "顺时针" if report["winding"] == "clockwise" else "逆时针"
            side = "向内" if report["parameters"]["compensation"] == "inside" else "向外"
            depth = "到声明料底" if report["intent"] == "through_cut" else "普通轮廓"
            summary.setText(f"{side} · {direction} · {depth} · 刀心端弧半径 {report['centerline_radius_mm']} mm\n"
                            f"{report['step_count']} 个实际动作 · 请选择深度层查看两真弧与两直线。\n"
                            f"模型摘要：{report['model_hash']}")
            summary.setToolTip(report["model_hash"])
            with QSignalBlocker(layer):
                for i, step in enumerate(op.steps[::6]):
                    layer.addItem(f"第 {i + 1} 层 · Z {step.end[2]} mm", i)
            layer.setEnabled(True)
        except (WorkbenchError, ValueError) as error:
            if generation == stamp and active():
                status.setText(f"{error.code}：{error}" if isinstance(error, WorkbenchError) else str(error))
        finally:
            busy = False
            sync()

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
    for pick in picks:
        pick.editTextChanged.connect(changed)
        pick.currentIndexChanged.connect(changed)
    for choice in (*reversals, compensation, intent):
        choice.currentIndexChanged.connect(changed)
    fields.connect(changed)
    layer.currentIndexChanged.connect(show_layer)
    rows.currentCellChanged.connect(locate)
    prepare.clicked.connect(run)
    close.clicked.connect(dialog.reject)
    clear()
    dialog.open()
    sync()
