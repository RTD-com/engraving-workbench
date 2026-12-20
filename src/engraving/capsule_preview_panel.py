"""Desktop-only presentation of the shared two-stage offline plaque preview."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QPushButton

from .cam_display import lower_bound_text
from .document import WorkbenchError
from .geometry import Arc, Circle, Polyline


MENU_TITLE = "真半圆木牌整件预览…"
_STAGES = ("1 · 半圆刻纹", "2 · 两孔与外形")
_SELECTION = "请选择一个水平长圆外框、两个圆孔和一条横弦半圆。"


def _selected_parts(doc):
    if len(doc.selection) != 4:
        return None
    selected = set(doc.selection)
    visible = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
    parts = [e for e in doc.drawing.entities if e.id in selected and e.layer.casefold() in visible]
    outlines = [e for e in parts if isinstance(e.geometry, Polyline) and e.geometry.closed]
    holes = sorted((e for e in parts if isinstance(e.geometry, Circle)),
                   key=lambda e: (*e.geometry.center, e.id))
    arcs = [e for e in parts if isinstance(e.geometry, Arc)]
    if (len(outlines), len(holes), len(arcs)) != (1, 2, 1):
        return None
    return outlines[0], holes, arcs[0]


def open_capsule_preview(window):
    dock, layout, form, depth = window._make_cam_panel(scroll_settings=True)
    dock.setWindowTitle("加工 · 木牌整件预览")
    dock.setMinimumWidth(238)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    dock.setObjectName("capsuleSemicirclePreviewDock")
    source = QLabel()
    source.setTextFormat(Qt.TextFormat.PlainText)
    source.setWordWrap(True)
    source.setObjectName("capsulePreviewSelection")
    layout.insertWidget(0, source)

    doc = window.commands.document
    box = window.commands.measure_bounds(doc.id, list(doc.selection))["bounds"] if doc.selection else None
    stock = ""
    if box:
        edges = (("min_x", -5), ("min_y", -5), ("max_x", 5), ("max_y", 5))
        stock = ", ".join(f"{box[key]+pad:.12g}" for key, pad in edges)
    fields = {}

    def field(key, title, initial, hint="", *, wide=False):
        entry = QLineEdit(str(initial))
        entry.setObjectName(key)
        entry.setAccessibleName(title)
        if hint:
            entry.setPlaceholderText(hint)
        fields[key] = entry
        entry.setCursorPosition(0)
        if wide:
            caption = QLabel(title)
            caption.setBuddy(entry)
            form.addRow(caption)
            form.addRow(entry)
        else:
            form.addRow(title, entry)

    field("work_origin_mm", "工件原点 (mm)", "0, 0", "X, Y")
    field("stock_bounds_mm", "毛坯边界 (mm)", stock, "左, 下, 右, 上（工件坐标）", wide=True)
    field("safety_z_mm", "安全 Z (mm)", 5)
    field("minimum_wall_mm", "最小孔壁 (mm)", 5)
    field("minimum_mark_clearance_mm", "最小刻纹净距 (mm)", 5)
    for phase, title, defaults in (("engraving", "刻纹", (2,.5,.5)), ("profile", "轮廓", (4,2.5,1))):
        for key, name, initial in zip(("tool_diameter_mm","depth_mm","max_stepdown_mm"),
                                      ("刀径","终深","单层上限"),defaults,strict=True):
            field(f"{phase}_{key}", f"{title}{name} (mm)", initial)

    picks = QFormLayout()
    stage = QComboBox()
    stage.setObjectName("capsulePreviewStage")
    stage.setAccessibleName("木牌预览阶段")
    stage.addItems(_STAGES)
    picks.addRow("显示阶段", stage)
    picks.addRow("预览深度", depth)
    layout.addLayout(picks)
    run = QPushButton("计算整件预览")
    run.setObjectName("capsulePreviewCalculate")
    layout.addWidget(run)
    status = window._cam_status
    status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(status)

    clear_canvas = window._cam_invalidate
    selection_stamp = None
    pending = None

    def invalidate():
        nonlocal pending
        pending = None
        with QSignalBlocker(stage), QSignalBlocker(depth):
            stage.setCurrentIndex(-1)
            stage.setEnabled(False)
            depth.setEnabled(False)
            clear_canvas()
        status.setText("请计算离线预览。绿实线为刀心，紫虚线为空移。")

    def selection_refresh():
        nonlocal selection_stamp
        current = window.commands.document
        stamp = (current.id, current.revision, frozenset(current.selection))
        if selection_stamp == stamp:
            return
        selection_stamp = stamp
        invalidate()
        parts = _selected_parts(current)
        run.setEnabled(parts is not None)
        if parts is None:
            source.setText(_SELECTION)
            return
        _, holes, _ = parts
        centers = [f"孔 {i} ({e.geometry.center[0]:.6g}, {e.geometry.center[1]:.6g})"
                   for i,e in enumerate(holes,1)]
        source.setText(f"{'  ·  '.join(centers)} mm\n已选外框、双孔、刻纹。轮廓先孔后外形。")
        status.setText("选区或图纸已更新，请计算整件预览。")

    def redraw(index):
        if pending is None or not 0 <= index < len(_STAGES):
            return
        result = pending["stages"][index]["preview"]
        window._render_cam_level(result, depth)
        depth.setEnabled(True)
        outer = pending["clearance"]["outer_clearance_lower_bound_mm"]
        status.setText(f"{_STAGES[index]} · {len(result['levels'])} 层\n刻纹到外壁 ≥ {lower_bound_text(outer)} mm。\n"
                       "绿：刀心；紫虚线：空移。仅离线。")

    def calculate():
        nonlocal pending
        invalidate()
        parts = _selected_parts(window.commands.document)
        if parts is None:
            status.setText(_SELECTION)
            return
        outline, holes, arc = parts
        try:
            args = {}
            for key, entry in fields.items():
                raw = entry.text().replace("，", ",")
                try:
                    if key in ("work_origin_mm", "stock_bounds_mm"):
                        values = [float(value) for value in raw.split(",")]
                        if len(values) != (2 if key == "work_origin_mm" else 4):
                            raise ValueError()
                        args[key] = values
                    else:
                        args[key] = float(raw)
                except (ValueError, OverflowError) as error:
                    raise ValueError(f"请检查{entry.accessibleName()}的数值。") from error
            for name in ("engraving", "profile"):
                args[name] = {key: args.pop(f"{name}_{key}")
                              for key in ("tool_diameter_mm","depth_mm","max_stepdown_mm")}
            pending = window.commands.preview_capsule_plate_semicircle_then_profile(
                outline_entity_id=outline.id, hole_entity_ids=[hole.id for hole in holes],
                engraving_entity_id=arc.id, **args, **window.commands.guard())
        except (ValueError, OverflowError, WorkbenchError) as error:
            status.setText(str(error))
            return
        stage.setEnabled(True)
        stage.setCurrentIndex(0)

    window._cam_invalidate = invalidate
    window._cam_selection_refresh = selection_refresh
    stage.currentIndexChanged.connect(redraw)
    run.clicked.connect(calculate)
    for entry in fields.values():
        entry.textChanged.connect(invalidate)
    selection_refresh()
    dock.show()
