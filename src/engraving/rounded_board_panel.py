"""Desktop presentation of the read-only 139 rounded-board preview."""

from decimal import Decimal, ROUND_FLOOR
from html import escape
from math import isfinite

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QPushButton

from .document import WorkbenchError
from .geometry import Circle, Polyline


MENU_TITLE = "真圆角双孔木板预览…"
DOCK_NAME = "roundedBoardPreviewDock"
_SELECT = "请选择一个闭合真圆角外框和两个圆孔。"
_READY = "请确认参数，再计算离线预览。"
_PROFILE = ("tool_diameter_mm", "depth_mm", "max_stepdown_mm")
_REGIONS = {
    "bottom_left_corner":"左下圆角", "bottom_right_corner":"右下圆角",
    "top_left_corner":"左上圆角", "top_right_corner":"右上圆角",
    "left_side":"左直边", "right_side":"右直边", "bottom_side":"下直边", "top_side":"上直边",
}


def _selected_roles(doc):
    if len(doc.selection) != 3:
        return None
    selected = set(doc.selection)
    visible = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
    parts = [e for e in doc.drawing.entities if e.id in selected and e.layer.casefold() in visible]
    outlines = [e for e in parts if isinstance(e.geometry, Polyline) and e.geometry.closed]
    holes = sorted((e for e in parts if isinstance(e.geometry, Circle)),
                   key=lambda e: (*e.geometry.center, e.id))
    if (len(outlines), len(holes)) != (1, 2):
        return None
    return outlines[0], holes


def _mm(value):
    return str(value).removesuffix(".0")


def _wall_mm(value):
    # Keep the on-screen value conservative. The underlying decision always
    # uses 139's full precision; a rounded display cannot make it pass.
    shown = Decimal.from_float(value).quantize(Decimal("0.001"), rounding=ROUND_FLOOR)
    return format(shown, "f").rstrip("0").rstrip(".")


def _diagnostic(error):
    message = str(error)
    if isinstance(error, WorkbenchError) and error.code == "ROUNDED_BOARD_WALL_INSUFFICIENT":
        for key, name in _REGIONS.items():
            message = message.replace(key, name)
    return message


def _read(fields):
    args = {}
    for key, field in fields.items():
        raw = field.text().replace("，", ",")
        size = {"work_origin_mm":2,"stock_bounds_mm":4}.get(key)
        try:
            values = list(map(float, raw.split(","))) if size else [float(raw)]
            if len(values) != (size or 1) or not all(map(isfinite, values)):
                raise ValueError
        except (ValueError, OverflowError) as error:
            raise ValueError(f"请检查{field.accessibleName()}的数值。") from error
        args[key] = values if size else values[0]
    args["profile"] = {key:args.pop(key) for key in _PROFILE}
    return args


def open_rounded_board_preview(window):
    dock, layout, form, depth = window._make_cam_panel(scroll_settings=True)
    dock.setObjectName(DOCK_NAME)
    dock.setWindowTitle("加工 · 真圆角双孔木板")
    dock.setMinimumWidth(238)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

    def plain(key):
        widget = QLabel()
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setWordWrap(True)
        widget.setObjectName(key)
        return widget

    source = plain("roundedBoardSelection")
    proof = plain("roundedBoardClearance")
    form.addRow(source)
    doc = window.commands.document
    base = _selected_roles(doc)
    stock = ""
    if base is not None:
        box = window.commands.measure_bounds(doc.id, [base[0].id])["bounds"]
        stock = ", ".join(_mm(box[key]+pad) for key,pad in
                          (("min_x",-5),("min_y",-5),("max_x",5),("max_y",5)))
    fields = {}
    for key, title, value in (
        ("minimum_wall_mm","最小净壁 (mm)",3),
        ("tool_diameter_mm","刀径 (mm)",2),
        ("depth_mm","总深 (mm)",2.5),
        ("max_stepdown_mm","单层上限 (mm)",1),
        ("safety_z_mm","安全 Z (mm)",6),
        ("work_origin_mm","工件原点 X,Y (mm)","0, 0"),
        ("stock_bounds_mm","毛坯框：左、下、右、上 (工件 mm)",stock),
    ):
        field = fields[key] = QLineEdit(str(value))
        field.setObjectName(key)
        field.setAccessibleName(title)
        field.setCursorPosition(0)
        if key == "stock_bounds_mm":
            label = plain("roundedBoardStockLabel")
            label.setText(title)
            label.setBuddy(field)
            form.addRow(label)
            form.addRow(field)
        else:
            form.addRow(title, field)

    picks = QFormLayout()
    picks.addRow("预览深度", depth)
    layout.addLayout(picks)
    depth.setObjectName("roundedBoardDepth")
    run = QPushButton("计算离线预览")
    run.setObjectName("roundedBoardCalculate")
    layout.addWidget(run)
    status = window._cam_status
    status.setObjectName("roundedBoardStatus")
    status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(status)
    layout.addWidget(proof)
    proof.hide()

    clear = window._cam_invalidate
    pending = None
    selection_stamp = None
    epoch = 0
    busy = False

    def invalidate():
        nonlocal pending, epoch
        pending = None
        epoch += 1
        old = getattr(depth, "_cam_show_level", None)
        if old is not None:
            depth.currentIndexChanged.disconnect(old)
            depth._cam_show_level = None
        with QSignalBlocker(depth):
            clear()
            depth.setEnabled(False)
        proof.clear()
        proof.hide()
        status.setText(_READY if _selected_roles(window.commands.document) is not None else _SELECT)

    def refresh_selection():
        nonlocal selection_stamp
        current = window.commands.document
        stamp = (current.id,current.revision,frozenset(current.selection))
        if stamp == selection_stamp:
            return
        selection_stamp = stamp
        invalidate()
        roles = _selected_roles(current)
        run.setEnabled(roles is not None and not busy)
        if roles is None:
            source.setText(_SELECT)
            source.setToolTip("")
            return
        outline, holes = roles
        rows = [f"外框 · {outline.id[:8]}"]
        for i,hole in enumerate(holes,1):
            x,y = hole.geometry.center
            rows.append(f"孔 {i} ({_mm(x)}, {_mm(y)}) mm · {hole.id[:8]}")
        source.setText("\n".join(rows))
        source.setToolTip("<pre>" + escape("\n".join([outline.id, *(h.id for h in holes)])) + "</pre>")

    def show_depth(index):
        if pending is not None and 0 <= index < len(pending["preview"]["levels"]):
            z = pending["preview"]["levels"][index]["z_mm"]
            status.setText(f"第 {index+1} 层 · Z={_mm(z)} mm\n先两孔，后外形。仅离线，未上机验证。")

    def calculate():
        nonlocal pending, busy
        if busy or window._cam_dock is not dock or dock.isHidden():
            return
        refresh_selection()
        invalidate()
        roles = _selected_roles(window.commands.document)
        if roles is None:
            return
        outline, holes = roles
        guard = window.commands.guard()
        start = epoch
        ids = [h.id for h in holes]

        def current():
            return (window._cam_dock is dock and not dock.isHidden()
                    and start == epoch and window.commands.guard() == guard)

        busy = True
        run.setEnabled(False)
        try:
            result = window.commands.preview_rounded_board_holes_then_profile(
                **guard, outline_entity_id=outline.id, hole_entity_ids=ids, **_read(fields))
        except (ValueError, OverflowError, WorkbenchError) as error:
            if current():
                status.setText(_diagnostic(error))
            return
        finally:
            busy = False
            if window._cam_dock is dock:
                run.setEnabled(_selected_roles(window.commands.document) is not None)
        if not current():
            return
        if (result["document_id"],result["revision"],result["outline_entity_id"],result["hole_entity_ids"]) != (
                guard["document_id"],guard["expected_revision"],outline.id,ids):
            status.setText("预览与当前选区或工程不一致，请重新计算。")
            return
        pending = result
        window._render_cam_level(result["preview"], depth)
        depth.setEnabled(True)
        rows = []
        for key,title in (("drawing_coordinates","图纸"),("work_coordinates","工件")):
            row = result["clearance"][key]
            wall = [_wall_mm(h["wall_lower_bound_mm"]) for h in row["holes"]]
            between = _wall_mm(row["between_holes_wall_lower_bound_mm"])
            rows.append(f"{title}净壁下界：孔 1 ≥{wall[0]}，孔 2 ≥{wall[1]}，孔间 ≥{between} mm")
        proof.setText("\n".join(rows))
        proof.show()
        show_depth(depth.currentIndex())

    window._cam_invalidate = invalidate
    window._cam_selection_refresh = refresh_selection
    depth.currentIndexChanged.connect(show_depth)
    run.clicked.connect(calculate)
    for field in fields.values():
        field.textChanged.connect(invalidate)
    refresh_selection()
    dock.show()
