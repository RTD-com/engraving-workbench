"""Desktop presentation of the read-only rounded-board previews."""

from contextlib import nullcontext
from decimal import Decimal, ROUND_FLOOR
from html import escape
from math import isfinite

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QPushButton

from .document import WorkbenchError
from .geometry import Circle, Line, Polyline


MENU_TITLE = "真圆角双孔木板预览…"
DOCK_NAME = "roundedBoardPreviewDock"
ENGRAVE_MENU_TITLE = "真圆角双孔木板刻线预览…"
ENGRAVE_DOCK_NAME = "roundedBoardEngravePreviewDock"
_STAGE_LABELS = ("浅刻线", "两孔与外形")
_STAGE_KINDS = ("engraving_line", "holes_and_outer_profile")
_SELECT = "请选择一个闭合真圆角外框和两个圆孔。"
_READY = "请确认参数，再计算离线预览。"
_PROFILE = ("tool_diameter_mm", "depth_mm", "max_stepdown_mm")
_REGIONS = {
    "bottom_left_corner":"左下圆角", "bottom_right_corner":"右下圆角",
    "top_left_corner":"左上圆角", "top_right_corner":"右上圆角",
    "left_side":"左直边", "right_side":"右直边", "bottom_side":"下直边", "top_side":"上直边",
}


def _selected_roles(doc, with_engraving=False):
    if len(doc.selection) != (4 if with_engraving else 3):
        return None
    selected = set(doc.selection)
    visible = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
    parts = [e for e in doc.drawing.entities if e.id in selected and e.layer.casefold() in visible]
    outlines = [e for e in parts if isinstance(e.geometry, Polyline) and e.geometry.closed]
    holes = sorted((e for e in parts if isinstance(e.geometry, Circle)),
                   key=lambda e: (*e.geometry.center, e.id))
    marks = [e for e in parts if isinstance(e.geometry, Line)]
    if (len(outlines), len(holes), len(marks)) != (1, 2, int(with_engraving)):
        return None
    return outlines[0], holes, marks[0] if with_engraving else None


def _mm(value):
    return str(value).removesuffix(".0")


def _wall_mm(value):
    # Keep the on-screen value conservative. The underlying decision always
    # uses 139's full precision; a rounded display cannot make it pass.
    shown = Decimal.from_float(value).quantize(Decimal("0.001"), rounding=ROUND_FLOOR)
    return format(shown, "f").rstrip("0").rstrip(".")


def _diagnostic(error):
    message = str(error)
    if isinstance(error, WorkbenchError) and error.code in (
            "ROUNDED_BOARD_WALL_INSUFFICIENT", "ROUNDED_BOARD_MARK_CLEARANCE_INSUFFICIENT"):
        for key, name in _REGIONS.items():
            message = message.replace(key, name)
    return message


def _read(fields, with_engraving=False):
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
    if with_engraving:
        args["engraving"] = {key:args.pop(f"engraving_{key}") for key in _PROFILE}
    return args


def _proof_text(result, with_engraving):
    wall = result["mounting_wall_check"] if with_engraving else result["clearance"]
    rows = []
    for key, title in (("drawing_coordinates", "图纸"), ("work_coordinates", "工件")):
        row = wall[key]
        a,b = (_wall_mm(h["wall_lower_bound_mm"]) for h in row["holes"])
        between = _wall_mm(row["between_holes_wall_lower_bound_mm"])
        rows.append(f"{title}净壁下界：孔 1 ≥{a}，孔 2 ≥{b}，孔间 ≥{between} mm")
        if with_engraving:
            mark = result["mark_clearance"][key]
            edge = _wall_mm(mark["outer_clearance_lower_bound_mm"])
            a,b = (_wall_mm(h["clearance_lower_bound_mm"]) for h in mark["holes"])
            rows.append(f"{title}刻线净距下界：到外壁 ≥{edge}，到孔 1 ≥{a}，到孔 2 ≥{b} mm")
    return "\n".join(rows)


def open_rounded_board_preview(window, *, with_engraving=False):
    panel = window._make_cam_panel(scroll_settings=True)
    if panel is None:
        return
    dock, layout, form, depth = panel
    dock.setObjectName(ENGRAVE_DOCK_NAME if with_engraving else DOCK_NAME)
    dock.setWindowTitle("加工 · 真圆角双孔木板刻线" if with_engraving else "加工 · 真圆角双孔木板")
    prefix = "roundedBoardEngrave" if with_engraving else "roundedBoard"
    selection_hint = "请选择一个闭合真圆角外框、两个圆孔和一条直刻线。" if with_engraving else _SELECT

    def selected():
        return _selected_roles(window.commands.document, with_engraving)
    dock.setMinimumWidth(238)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

    def plain(key):
        widget = QLabel()
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setWordWrap(True)
        widget.setObjectName(key)
        return widget

    source = plain(prefix+"Selection")
    proof = plain(prefix+"Clearance")
    form.addRow(source)
    doc = window.commands.document
    base = selected()
    stock = ""
    if base is not None:
        box = window.commands.measure_bounds(doc.id, [base[0].id])["bounds"]
        stock = ", ".join(_mm(box[key]+pad) for key,pad in
                          (("min_x",-5),("min_y",-5),("max_x",5),("max_y",5)))
    fields = {}
    values = (
        ("minimum_wall_mm","最小净壁 (mm)",3),
        ("tool_diameter_mm","刀径 (mm)",2),
        ("depth_mm","总深 (mm)",2.5),
        ("max_stepdown_mm","单层上限 (mm)",1),
        ("safety_z_mm","安全 Z (mm)",6),
        ("work_origin_mm","工件原点 X,Y (mm)","0, 0"),
        ("stock_bounds_mm","毛坯框：左、下、右、上 (工件 mm)",stock),
    )
    if with_engraving:
        values += (
            ("minimum_mark_clearance_mm", "最小刻线净距 (mm)", 3),
            ("engraving_tool_diameter_mm", "浅刻刀径 (mm)", 2),
            ("engraving_depth_mm", "浅刻总深 (mm)", 0.5),
            ("engraving_max_stepdown_mm", "浅刻单层上限 (mm)", 0.5),
        )
    for key, title, value in values:
        if with_engraving and key in _PROFILE:
            title = "孔和外形" + title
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
    stage = None
    if with_engraving:
        stage = QComboBox()
        stage.setObjectName(prefix+"Stage")
        stage.setAccessibleName("预览加工阶段")
        stage.addItems(_STAGE_LABELS)
        stage.setCurrentIndex(-1)
        stage.setEnabled(False)
        picks.addRow("预览阶段", stage)
        form.addRow(proof)
    picks.addRow("预览深度", depth)
    layout.addLayout(picks)
    depth.setObjectName(prefix+"Depth")
    run = QPushButton("计算离线预览")
    run.setObjectName(prefix+"Calculate")
    layout.addWidget(run)
    status = window._cam_status
    status.setObjectName(prefix+"Status")
    status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(status)
    if not with_engraving:
        layout.addWidget(proof)
    proof.hide()

    clear = window._cam_invalidate
    pending = None
    selection_stamp = None
    epoch = 0
    busy = False
    layer_by_stage = [0, 0]

    def invalidate():
        nonlocal pending, epoch
        pending = None
        epoch += 1
        old = getattr(depth, "_cam_show_level", None)
        if old is not None:
            depth.currentIndexChanged.disconnect(old)
            depth._cam_show_level = None
        layer_by_stage[:] = [0, 0]
        with QSignalBlocker(depth), QSignalBlocker(stage) if stage is not None else nullcontext():
            if stage is not None:
                stage.setCurrentIndex(-1)
                stage.setEnabled(False)
            clear()
            depth.setEnabled(False)
        proof.clear()
        proof.hide()
        status.setText(_READY if selected() is not None else selection_hint)

    def refresh_selection():
        nonlocal selection_stamp
        current = window.commands.document
        stamp = (current.id,current.revision,frozenset(current.selection))
        if stamp == selection_stamp:
            return
        selection_stamp = stamp
        invalidate()
        roles = selected()
        run.setEnabled(roles is not None and not busy)
        if roles is None:
            source.setText(selection_hint)
            source.setToolTip("")
            return
        outline, holes, mark = roles
        rows = [f"外框 · {outline.id[:8]}"]
        for i,hole in enumerate(holes,1):
            x,y = hole.geometry.center
            rows.append(f"孔 {i} ({_mm(x)}, {_mm(y)}) mm · {hole.id[:8]}")
        ids = [outline.id, *(h.id for h in holes)]
        if mark is not None:
            rows.append(f"刻线 · {mark.id[:8]}")
            ids.append(mark.id)
        source.setText("\n".join(rows))
        source.setToolTip("<pre>" + escape("\n".join(ids)) + "</pre>")

    def active_preview():
        if pending is None:
            return None
        if stage is None:
            return pending["preview"]
        index = stage.currentIndex()
        return pending["stages"][index]["preview"] if 0 <= index < len(_STAGE_KINDS) else None

    def show_depth(index):
        preview = active_preview()
        if preview is not None and 0 <= index < len(preview["levels"]):
            z = preview["levels"][index]["z_mm"]
            caption = "先两孔，后外形"
            if stage is not None:
                layer_by_stage[stage.currentIndex()] = index
                caption = _STAGE_LABELS[stage.currentIndex()]
            status.setText(f"第 {index+1} 层 · Z={_mm(z)} mm\n{caption}。仅离线，未上机验证。")

    def show_stage(_index):
        preview = active_preview()
        if preview is not None:
            index = stage.currentIndex()
            window._render_cam_level(preview, depth, level_index=layer_by_stage[index])
            depth.setEnabled(True)
            show_depth(depth.currentIndex())

    def calculate():
        nonlocal pending, busy
        if busy or window._cam_dock is not dock or dock.isHidden():
            return
        refresh_selection()
        invalidate()
        roles = selected()
        if roles is None:
            return
        outline, holes, mark = roles
        guard = window.commands.guard()
        start = epoch
        ids = [h.id for h in holes]

        def current():
            return (window._cam_dock is dock and not dock.isHidden()
                    and start == epoch and window.commands.guard() == guard)

        busy = True
        run.setEnabled(False)
        try:
            args = dict(**guard, outline_entity_id=outline.id, hole_entity_ids=ids,
                        **_read(fields, with_engraving))
            if mark is None:
                result = window.commands.preview_rounded_board_holes_then_profile(**args)
            else:
                result = window.commands.preview_rounded_board_engrave_then_profile(
                    engraving_entity_id=mark.id, **args)
        except (ValueError, OverflowError, WorkbenchError) as error:
            if current():
                status.setText(_diagnostic(error))
            return
        finally:
            busy = False
            if window._cam_dock is dock:
                run.setEnabled(selected() is not None)
        if not current():
            return
        if (result["document_id"],result["revision"],result["outline_entity_id"],result["hole_entity_ids"]) != (
                guard["document_id"],guard["expected_revision"],outline.id,ids):
            status.setText("预览与当前选区或工程不一致，请重新计算。")
            return
        if mark is not None:
            stages = result["stages"]
            if (result["engraving_entity_id"] != mark.id
                    or tuple(row["kind"] for row in stages) != _STAGE_KINDS
                    or [row["preview"]["entity_ids"] for row in stages] != [[mark.id], [outline.id, *ids]]):
                status.setText("加工阶段或图元与当前选区不一致，请重新计算。")
                return
        pending = result
        proof.setText(_proof_text(result, with_engraving))
        proof.show()
        if stage is None:
            window._render_cam_level(result["preview"], depth)
            depth.setEnabled(True)
            show_depth(depth.currentIndex())
        else:
            stage.setEnabled(True)
            stage.setCurrentIndex(0)

    window._cam_invalidate = invalidate
    window._cam_selection_refresh = refresh_selection
    depth.currentIndexChanged.connect(show_depth)
    if stage is not None:
        stage.currentIndexChanged.connect(show_stage)
    run.clicked.connect(calculate)
    for field in fields.values():
        field.textChanged.connect(invalidate)
    refresh_selection()
    dock.show()
