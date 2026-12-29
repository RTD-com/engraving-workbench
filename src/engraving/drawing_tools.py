"""Numeric and canvas-pick forms for CAD drawing constructions."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QStackedWidget, QWidget,
)

from .constructions import reference_segment_at
from .document import WorkbenchError
from .geometry import geometry_from_dict, point


def _pick(key, title):
    return (key + "_mm", title + " (mm)", "point", "")


_CENTER = _pick("center", "中心")
_A, _B = _pick("first", "第一点"), _pick("second", "第二点")
_TOL = ("tolerance_mm", "留空保存解析椭圆；填写容差 (mm) 则生成折线", "optional_number", "")
_SIDES = ("sides", "边数", "count", "")
BASIC_FORMS = (
    ("point", "设计点（非钻孔）", (_pick("position", "点位置"),)),
    ("circle_diameter", "圆 · 中心与直径", (_CENTER, ("diameter_mm", "直径 (mm)", "number", ""))),
    ("circle_diameter_ends", "圆 · 直径两端", (_A, _B)),
    ("circle_three_points", "圆 · 圆周三点", (_A, _B, _pick("third", "第三点"))),
    ("ellipse_box", "椭圆 · 对角点", (_A, _B, _TOL)),
    ("ellipse_axes", "椭圆 · 中心与轴半径",
     (_CENTER, ("x_radius_mm", "X 半径 (mm)", "number", ""), ("y_radius_mm", "Y 半径 (mm)", "number", ""), _TOL)),
    ("ellipse_directed", "椭圆 · 拾取倾斜轴", (_CENTER, _pick("axis_point", "第一半轴端点"),
     _pick("width_point", "宽度点（到第一轴的垂距）"), _TOL)),
    ("rectangle_corners", "矩形 · 对角点与圆角", (_A, _B, ("corner_radius_mm", "圆角半径 (0 即直角)", "number", 0))),
    ("polygon_inscribed", "正多边形 · 内接", (_CENTER, _pick("radial", "首顶点"), _SIDES)),
    ("polygon_circumscribed", "正多边形 · 外切", (_CENTER, _pick("radial", "第一条边的切点"), _SIDES)),
    ("star_two_radii", "直边星形 · 双半径", (_CENTER, _pick("tip", "第一尖端"),
     ("inner_radius_mm", "凹顶点半径 (mm)", "number", ""), ("sides", "尖数", "count", ""))),
    ("polygon_edge", "正多边形 · 指定一边", (_A, _B, _SIDES,
     ("side", "从第一点看向第二点，多边形在", "choice", (("左侧", "left"), ("右侧", "right"))))),
)


LINE_FORMS = (
    ("angle", "角度直线", (("start_mm", "起点 (mm)", "point", "0, 0"),
                          ("angle_deg", "相对 +X 的角度 (°)", "number", 30),
                          ("length_mm", "有向长度 (mm)", "number", 10))),
    ("bisector", "角平分线", (("first", "第一条直线", "ref:line", None),
                              ("second", "第二条直线", "ref:line", None),
                              ("length_mm", "长度 (mm)", "number", 10))),
    ("parallel_distance", "平行线 · 距离", (("line", "参照直线", "ref:line", None),
                                             ("distance_mm", "左正右负的距离 (mm)", "number", 5))),
    ("parallel_point", "平行线 · 过点", (("line", "参照直线", "ref:line", None),
                                          ("point_mm", "通过点 (mm)", "point", "0, 5"))),
    ("common_tangent", "圆弧圆弧切线", (("first", "第一个圆或圆弧", "ref:curve", None),
                                        ("second", "第二个圆或圆弧", "ref:curve", None))),
    ("arc_perpendicular", "圆弧直线垂线", (("curve", "圆或圆弧", "ref:curve", None),
                                            ("line", "垂足所在直线", "ref:line", None))),
    ("parallel_arc", "平行线 · 圆弧", (("line", "参照直线", "ref:line", None),
                                        ("curve", "切触圆或圆弧", "ref:curve", None))),
)

SEGMENT_FORMS = (
    ("line", "直线", (("end_mm", "末点 (mm)", "point", "20, 0"),)),
    ("three_point", "三点弧", (("through_mm", "弧中点 (mm)", "point", "24, 1"),
                               ("end_mm", "末点 (mm)", "point", "30, 10"))),
    ("center_sweep", "起点圆心角度弧", (("center_mm", "圆心 (mm)", "point", "20, 10"),
                                      ("sweep_deg", "扫角 (°)", "number", 90))),
    ("chord_sweep", "首末点角度弧", (("end_mm", "末点 (mm)", "point", "30, 10"),
                                     ("sweep_deg", "扫角 (°)", "number", 90))),
    ("chord_radius", "首末点半径弧", (("end_mm", "末点 (mm)", "point", "30, 10"),
                                      ("radius_mm", "半径 (mm)", "number", 10),
                                      ("direction", "方向", "choice",
                                       (("逆时针", "counterclockwise"), ("顺时针", "clockwise"))),
                                      ("major", "长弧", "flag", False))),
    ("spline", "样条曲线", (("points_mm", "后续通过点", "points", "30, 10\n40, 0"),)),
)

ARC_FORMS = (
    ("two_point", "两点圆弧", (("start_mm", "起点 (mm)", "point", "0, 0"),
                              ("end_mm", "末点 (mm)", "point", "10, 0"),
                              ("radius_mm", "半径 (mm)", "number", 10))),
    ("center_angles", "圆心半径角度", (("center_mm", "圆心 (mm)", "point", "0, 0"),
                                      ("radius_mm", "半径 (mm)", "number", 10),
                                      ("start_deg", "起始极角 (°)", "number", 0),
                                      ("end_deg", "终止极角 (°)", "number", 90))),
    ("center_length", "圆心半径弧长", (("center_mm", "圆心 (mm)", "point", "0, 0"),
                                      ("radius_mm", "半径 (mm)", "number", 10),
                                      ("length_mm", "有向弧长 (mm)", "number", 15),
                                      ("start_mm", "起点方向 (mm)", "point", "10, 0"),
                                      ("direction_point_mm", "方向参考点（可空）", "optional_point", ""))),
    ("tangent_one", "与 1 图形相切", (("first", "相切参照", "ref:any", None),
                                     ("point_mm", "参照曲线上的切点 (mm)", "point", "0, 0"),
                                     ("radius_mm", "半径 (mm)", "number", 10),
                                     ("circle", "整圆", "flag", False))),
    ("tangent_two", "与 2 图形相切", (("first", "第一条参照", "ref:any", None),
                                     ("second", "第二条参照", "ref:any", None),
                                     ("radius_mm", "半径 (mm)", "number", 10),
                                     ("circle", "整圆", "flag", False))),
    ("tangent_three", "与 3 图形相切", (("first", "第一条参照", "ref:any", None),
                                       ("second", "第二条参照", "ref:any", None),
                                       ("third", "第三条参照", "ref:any", None),
                                       ("circle", "整圆", "flag", False))),
    ("two_lines", "两直线圆弧", (("first", "相切直线", "ref:line", None),
                                ("second", "圆心所在直线", "ref:line", None),
                                ("radius_mm", "半径 (mm)", "number", 10))),
)


def point_text(text: str):
    text = text.replace("，", ",").strip()
    tokens = text.split(",") if "," in text else text.split()
    return point([float(token) for token in tokens])


class DrawingTools:
    def __init__(self, editor):
        self.editor = editor
        self.window = editor.window
        self.commands = editor.commands

    def _reference(self, dialog, form, guard, key, label, kind):
        chosen = None
        button = QPushButton(f"拾取{label}")
        button.setObjectName(key)
        button.setAutoDefault(False)
        form.addRow(label, button)

        def picked(hit):
            nonlocal chosen
            entity_id, position, tolerance = hit
            item = next(entity for entity in self.commands.document.drawing.entities if entity.id == entity_id)
            try:
                index = reference_segment_at(item.geometry, position, kind, tolerance)
            except ValueError as error:
                chosen = None
                button.setText(str(error))
                return
            chosen = {"entity_id": entity_id, "pick_mm": position}
            if index is not None:
                chosen["segment_index"] = index
            button.setText("已拾取" if index is None else f"已拾取第 {index + 1} 段")
            self.window._clear_form_preview(dialog)

        def pick():
            visible = frozenset(self.window.canvas.items_by_id)
            geometries = {item.id: item.geometry for item in self.commands.document.drawing.entities
                          if item.id in visible}

            def match(entity_id, position, tolerance):
                try:
                    reference_segment_at(geometries[entity_id], position, kind, tolerance)
                except ValueError:
                    return False
                return True

            self.window._start_form_pick(dialog, guard, f"在画布拾取{label} · Esc 取消", picked,
                                         reference_ids=visible, reference_points=True, reference_filter=match)

        def read():
            if chosen is None:
                raise WorkbenchError("INVALID_ARGUMENT", f"请先拾取{label}。")
            return chosen

        button.clicked.connect(pick)
        return read

    def _field(self, dialog, form, guard, key, label, kind, default):
        if kind.startswith("ref:"):
            return self._reference(dialog, form, guard, key, label, kind.split(":")[1])
        if kind == "choice":
            field = self.editor._choice(form, label, default)
            field.setObjectName(key)
            return field.currentData
        if kind == "flag":
            field = QCheckBox(label, objectName=key)
            field.setChecked(default)
            form.addRow(field)
            return field.isChecked
        if kind == "picked_points":
            field = QPlainTextEdit(objectName=key)
            field.setAccessibleName(label)
            field.setMaximumHeight(85)
            form.addRow(label, field)
            pick = QPushButton("拾取后续通过点", objectName=key+"_pick")
            pick.setAutoDefault(False)
            form.addRow(pick)
            pick.clicked.connect(lambda: self.window._start_form_pick(
                dialog, guard, "拾取样条后续通过点 · Esc 取消",
                lambda xy: field.appendPlainText(f"{xy[0]}, {xy[1]}")))
            return lambda: [point_text(line) for line in field.toPlainText().splitlines() if line.strip()]
        if kind == "points":
            field = QPlainTextEdit(str(default), objectName=key)
            field.setAccessibleName(label)
            field.setTabChangesFocus(True)
            form.addRow(label, field)
            return lambda: [point_text(line) for line in field.toPlainText().splitlines() if line.strip()]
        field = QLineEdit(str(default), objectName=key)
        field.setAccessibleName(label)
        if kind in ("point", "optional_point"):
            row = QWidget()
            fields = QHBoxLayout(row)
            fields.setContentsMargins(0, 0, 0, 0)
            fields.addWidget(field, 1)
            picker = QPushButton("拾取")
            picker.setObjectName(f"{key}_pick")
            picker.setAccessibleName(f"拾取{label}")
            picker.setAutoDefault(False)
            fields.addWidget(picker)
            form.addRow(label, row)
            picker.clicked.connect(lambda: self.window._start_form_pick(
                dialog, guard, f"在画布拾取{label} · Esc 取消",
                lambda position: field.setText(f"{position[0]}, {position[1]}")
            ))
            return lambda: None if kind == "optional_point" and not field.text().strip() else point_text(field.text())
        form.addRow(label, field)
        if kind == "text":
            return field.text
        if kind == "optional_number":
            return lambda: float(field.text()) if field.text().strip() else None
        return (lambda: int(field.text())) if kind == "count" else (lambda: float(field.text()))

    def _mode_pages(self, dialog, form, guard, definitions, *, prefix=False):
        modes = QComboBox(objectName="constructionMode")
        modes.setAccessibleName("绘制方式")
        pages = QStackedWidget()
        readers = {}
        for code, title, fields in definitions:
            modes.addItem(title, code)
            page = QWidget()
            controls = QFormLayout(page)
            controls.setContentsMargins(0, 0, 0, 0)
            readers[code] = {
                key: self._field(dialog, controls, guard, f"{code}_{key}" if prefix else key, label, kind, default)
                for key, label, kind, default in fields
            }
            pages.addWidget(page)
        form.addRow("绘制方式", modes)
        form.addRow(pages)
        modes.currentIndexChanged.connect(pages.setCurrentIndex)

        def read():
            mode = modes.currentData()
            return {"mode": mode, **{key: value() for key, value in readers[mode].items()}}
        return read

    def _constructor(self, title, definitions, command):
        def configure(dialog, form, guard):
            read = self._mode_pages(dialog, form, guard, definitions)
            choices = QComboBox(objectName="constructionSolution")
            choices.setAccessibleName("候选")
            choices.setProperty("refreshesPreview", True)
            choices.setEnabled(False)
            form.addRow("候选", choices)
            last_spec = None
            last_epoch = None
            previews = []

            def show_choice(index):
                if last_epoch == self.window._form_preview_epoch and 0 <= index < len(previews):
                    item = previews[index]
                    self.window._set_form_preview(dialog, [geometry_from_dict(item["type"], item)], fit=True)

            choices.activated.connect(show_choice)

            def apply(preview):
                nonlocal last_spec, last_epoch, previews
                spec = read()
                if preview:
                    epoch = self.window._form_preview_epoch
                    result = command(spec, preview=True, layer=self.window.active_layer(), **guard)
                    if not self.window._form_is_current(dialog) or epoch != self.window._form_preview_epoch:
                        return result
                    previews = result["preview"]
                    last_spec, last_epoch = spec, epoch
                    with QSignalBlocker(choices):
                        choices.clear()
                        for index in range(len(previews)):
                            choices.addItem(f"候选 {index + 1}", index)
                    choices.setEnabled(len(previews) > 1)
                    return {**result, "preview": previews[:1]}
                if (spec == last_spec and last_epoch == self.window._form_preview_epoch
                        and choices.currentIndex() >= 0):
                    spec["solution"] = choices.currentData()
                return command(spec, layer=self.window.active_layer(), **guard)

            return apply

        self.editor._show(title, configure, preview=True, fit_preview=True)

    def _batch_ticket(self, dialog, guard, kind, read):
        ticket = None

        def clear(*_):
            nonlocal ticket
            if ticket is not None:
                self.commands.dismiss_local_drawing_preview(ticket["preview_id"], ticket["plan_hash"])
                ticket = None

        def apply(preview):
            nonlocal ticket
            if preview:
                clear()
                epoch = self.window._form_preview_epoch
                spec = read()
                if kind == "basic" and spec.get("tolerance_mm", False) is None:
                    del spec["tolerance_mm"]
                result = self.commands.preview_drawing_batch(
                    [{"kind": kind, "spec": spec, "layer": self.window.active_layer()}], **guard)
                if not self.window._form_is_current(dialog) or epoch != self.window._form_preview_epoch:
                    self.commands.dismiss_local_drawing_preview(result["preview_id"], result["plan_hash"])
                    return {"preview": []}
                ticket = result
                return {"preview": result["entities"], "notice": "只预览，确认后添加为一个对象。"}
            if ticket is None:
                raise WorkbenchError("PREVIEW_REQUIRED", "请先预览当前参数。")
            return self.commands.confirm_drawing_batch(ticket["preview_id"], ticket["plan_hash"],
                         **guard, expected_selection_epoch=ticket["selection_epoch"], confirmed=True)

        apply.clear = clear
        dialog.finished.connect(clear)
        return apply

    def native_spline(self):
        def configure(dialog, form, guard):
            read = self._point_chain(dialog, form, guard)
            closed = QCheckBox("周期闭合（不重复首点）", objectName="curveClosed")
            tangent = QCheckBox("指定开放端点切矢方向", objectName="curveTangents")
            form.addRow(closed)
            form.addRow(tangent)
            fields = [QLineEdit("1, 0", objectName=key) for key in ("startDirection", "endDirection")]
            for field, label in zip(fields, ("起点切矢 X, Y", "末点切矢 X, Y")):
                form.addRow(label, field)
                field.setEnabled(False)
                tangent.toggled.connect(field.setEnabled)
            closed.toggled.connect(lambda checked: tangent.setChecked(False) if checked else None)
            closed.toggled.connect(tangent.setDisabled)
            form.addRow(QLabel("输入通过点，保留原生三次控制柄；不折线化。"))

            def spec():
                row = {"mode": "fit", "points_mm": read(), "closed": closed.isChecked()}
                if tangent.isChecked():
                    row["directions"] = [point_text(field.text()) for field in fields]
                return row

            return self._batch_ticket(dialog, guard, "curve", spec)
        self.editor._show("原生通过点样条", configure, preview=True, fit_preview=True, preview_required=True)

    def native_chain(self):
        from .native_curves import construct

        def configure(dialog, form, guard):
            origin = self._field(dialog, form, guard, "curveOrigin", "第一锚点 (mm)", "point", "")
            end = ("end", "本段末锚点 (mm)", "point", "")
            read = self._mode_pages(dialog, form, guard, (
                ("line", "直线", (end,)),
                ("arc", "有向圆弧", (end, ("bulge", "有向凸度（逆时针正）", "number", "1"))),
                ("three_point", "三点真弧", (("through", "弧上通过点 (mm)", "point", ""), end)),
                ("chord_sweep", "端点与有向扫角", (end, ("sweep_deg", "扫角 (°)", "number", "90"))),
                ("fit", "通过点样条段", (("through", "后续通过点（不重复本段起点）", "picked_points", ""),)),
                ("cubic", "三次 Bézier", (("out_control", "起点出控制柄 (mm)", "point", ""),
                                          ("in_control", "末点入控制柄 (mm)", "point", ""), end)),
            ), prefix=True)
            closure = self._field(dialog, form, guard, "curveClosure", "结束方式", "choice",
                                  (("保持开放", "open"), ("用已输入的精确接缝闭合", "joined"),
                                   ("用直线返回首锚点并闭合", "line")))
            draft = []
            count = QLabel("未添加任何段。", objectName="curveStepCount")
            add = QPushButton("添加本段", objectName="curveAdd")
            remove = QPushButton("撤回上一段", objectName="curveUndoStep")
            for btn in (add, remove):
                btn.setAutoDefault(False)
            form.addRow(add, remove)
            form.addRow(count)

            def spec(rows, seam):
                return {"mode": "segments", "start_mm": origin(), "steps": list(rows), "closure": seam}

            def update(append):
                if not self.window._form_is_current(dialog):
                    return
                self.window._clear_form_preview(dialog)
                error = dialog.findChild(QLabel, "error")
                try:
                    if append:
                        row = read()
                        row["kind"] = row.pop("mode")
                        rows = [*draft, row]
                    else:
                        rows = draft[:-1]
                    geom = construct(spec(rows, "open")) if rows else None
                    if geom is not None:
                        from .drawing_batch import _validate_geometry
                        _validate_geometry(geom)  # same numeric/extent bounds as the final ticket
                except (TypeError, ValueError, OverflowError) as exc:
                    error.setText(str(exc))
                    return
                draft[:] = rows
                error.clear()
                count.setText(f"已添加 {len(rows)} 段；只有已添加的段才会写入。")
                dialog.findChild(QLineEdit, "curveOrigin").setReadOnly(bool(rows))
                dialog.findChild(QPushButton, "curveOrigin_pick").setDisabled(bool(rows))
                remove.setEnabled(bool(rows))
                if geom is not None:
                    self.window._set_form_preview(dialog, [geom], fit=True)

            remove.setEnabled(False)
            add.clicked.connect(lambda: update(True))
            remove.clicked.connect(lambda: update(False))
            return self._batch_ticket(dialog, guard, "curve", lambda: spec(draft, closure()))

        self.editor._show("原生混合多义线", configure, preview=True, fit_preview=True, preview_required=True)

    def basic(self):
        def configure(dialog, form, guard):
            read = self._mode_pages(dialog, form, guard, BASIC_FORMS, prefix=True)
            return self._batch_ticket(dialog, guard, "basic", read)

        self.editor._show("基础图形构造", configure, preview=True, fit_preview=True, preview_required=True)

    def line(self):
        self._constructor("约束直线", LINE_FORMS, self.commands.construct_line)

    def arc(self):
        self._constructor("约束圆弧", ARC_FORMS, self.commands.construct_arc)

    def polyline(self):
        def configure(dialog, form, guard):
            origin = self._field(dialog, form, guard, "origin_mm", "起点 (mm)", "point", "0, 0")
            count = QLabel("已添加 0 段")
            form.addRow(count)
            controls = QWidget()
            row = QHBoxLayout(controls)
            row.setContentsMargins(0, 0, 0, 0)
            step = QPushButton("添加当前段", objectName="appendSegment")
            show_step = QPushButton("预览当前段", objectName="previewSegment")
            undo = QPushButton("撤回上一段", objectName="undoSegment")
            for button in (step, show_step, undo):
                button.setAutoDefault(False)
                row.addWidget(button)
            form.addRow(controls)
            undo.setEnabled(False)
            closed = QCheckBox("闭合结束")
            smooth = QCheckBox("平滑连接")
            automatic = QCheckBox("自动连接")
            for option in (smooth, automatic):
                option.setProperty("refreshesPreview", True)
            options = QWidget()
            option_row = QHBoxLayout(options)
            option_row.setContentsMargins(0, 0, 0, 0)
            for box in (closed, smooth, automatic):
                option_row.addWidget(box)
            form.addRow(options)
            read = self._mode_pages(dialog, form, guard, SEGMENT_FORMS, prefix=True)
            draft = []

            def validate(segments, *, finish=False, closed_path=False):
                return self.commands.create_polyline_from_segments(
                    origin(), segments, closed_path, preview=not finish, layer=self.window.active_layer(),
                    smooth=smooth.isChecked(), auto_connect=automatic.isChecked(), **guard
                )

            def show_state(result):
                items = result["preview"] if result else []
                self.window._set_form_preview(dialog, [geometry_from_dict(item["type"], item) for item in items],
                                              fit=True)
                text = f"已添加 {len(draft)} 段"
                if items:
                    x, y, _ = items[0]["vertices"][-1]
                    text += f" · 末点 {x:.6g}, {y:.6g} mm"
                    if result["consumed_entity_ids"]:
                        text += f" · 连接 {len(result['consumed_entity_ids'])} 条多义线"
                count.setText(text)
                undo.setEnabled(bool(draft))
                dialog.findChild(QLineEdit, "origin_mm").setReadOnly(bool(draft))
                dialog.findChild(QPushButton, "origin_mm_pick").setEnabled(not draft)

            def update(append):
                if not self.window._form_is_current(dialog):
                    return
                error_label = dialog.findChild(QLabel, "error")
                try:
                    candidates = [*draft, read()] if append else draft[:-1]
                    result = validate(candidates) if candidates else None
                except (ValueError, OverflowError, WorkbenchError) as error:
                    error_label.setText(str(error))
                    return
                draft[:] = candidates
                error_label.clear()
                show_state(result)

            def preview_current():
                if not self.window._form_is_current(dialog):
                    return
                error_label = dialog.findChild(QLabel, "error")
                try:
                    result = validate([*draft, read()])
                    item, = result["preview"]
                    self.window._set_form_preview(dialog, [geometry_from_dict(item["type"], item)], fit=True)
                    error_label.setText("当前段尚待添加。")
                except (ValueError, OverflowError, WorkbenchError) as error:
                    error_label.setText(str(error))

            step.clicked.connect(lambda: update(True))
            show_step.clicked.connect(preview_current)
            undo.clicked.connect(lambda: update(False))
            # A change to either connection option replays the draft without an edit.
            def refresh_draft(_):
                if draft and self.window._form_is_current(dialog):
                    try:
                        show_state(validate(draft))
                        dialog.findChild(QLabel, "error").clear()
                    except (ValueError, OverflowError, WorkbenchError) as error:
                        self.window._clear_form_preview(dialog)
                        dialog.findChild(QLabel, "error").setText(str(error))

            smooth.toggled.connect(refresh_draft)
            automatic.toggled.connect(refresh_draft)
            return lambda preview: validate(draft, finish=not preview, closed_path=closed.isChecked())

        self.editor._show("逐段多义线", configure, preview=True, fit_preview=True)

    def _point_chain(self, dialog, form, guard):
        field = QPlainTextEdit(objectName="drawingPoints")
        field.setAccessibleName("通过点坐标")
        field.setPlaceholderText("每行输入 X, Y (mm)，也可从画布添加。")
        field.setTabChangesFocus(True)
        field.setMaximumHeight(140)
        form.addRow("通过点", field)
        controls = QWidget()
        row = QHBoxLayout(controls)
        row.setContentsMargins(0, 0, 0, 0)
        pick = QPushButton("添加画布点")
        undo = QPushButton("撤回上一点")
        for button in (pick, undo):
            button.setAutoDefault(False)
            row.addWidget(button)
        form.addRow(controls)
        pick.clicked.connect(lambda: self.window._start_form_pick(dialog, guard, "拾取通过点 · Esc 取消",
            lambda position: field.appendPlainText(f"{position[0]}, {position[1]}")))
        undo.clicked.connect(lambda: field.setPlainText("\n".join(field.toPlainText().rstrip().splitlines()[:-1])))
        return lambda: [point_text(line) for line in field.toPlainText().splitlines() if line.strip()]

    def spline(self):
        def configure(dialog, form, guard):
            read = self._point_chain(dialog, form, guard)
            closed = QCheckBox("闭合曲线")
            tangent = QCheckBox("指定端点切矢")
            form.addRow(closed)
            form.addRow(tangent)
            first = QLineEdit("1, 0")
            last = QLineEdit("1, 0")
            form.addRow("起点切矢 X, Y", first)
            form.addRow("末点切矢 X, Y", last)
            for field in (first, last):
                field.setEnabled(False)
                tangent.toggled.connect(field.setEnabled)
            closed.toggled.connect(lambda checked: tangent.setChecked(False) if checked else None)
            closed.toggled.connect(tangent.setDisabled)
            form.addRow(QLabel("以 0.005 mm 弦差生成可编辑多段线。"))
            return lambda preview: self.commands.create_spline(
                read(), closed=closed.isChecked(), start_tangent_mm=point_text(first.text()) if tangent.isChecked() else None,
                end_tangent_mm=point_text(last.text()) if tangent.isChecked() else None, preview=preview,
                layer=self.window.active_layer(), **guard)
        self.editor._show("样条曲线", configure, preview=True, fit_preview=True)

    def double_line(self):
        def configure(dialog, form, guard):
            name = self._field(dialog, form, guard, "group_name", "组名（留空保留两条独立线）", "text", "双线")
            read_width = self._field(dialog, form, guard, "width_mm", "两边线间距 (mm)", "number", 2)
            read = self._point_chain(dialog, form, guard)
            return lambda preview: self.commands.create_double_line(
                read(), read_width(), group_name=name() or None, preview=preview, layer=self.window.active_layer(), **guard)
        self.editor._show("双线", configure, preview=True, fit_preview=True)
