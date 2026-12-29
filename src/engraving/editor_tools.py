"""Desktop controls for contour editing and layout."""

from math import dist, isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFontComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QSpinBox, QWidget,
)

from .contour_diagnostics import ISSUE_LIMIT
from .document import CONTOUR_ROLES, WorkbenchError
from .help_topics import FieldProblem
from .drawing_batch import MAX_ITEMS as MAX_DRAWING_POINTS
from .drawing_tools import DrawingTools
from .geometry import MAX_EDIT_VERTICES, DesignPoint, Polyline, Vertex, geometry_from_dict, geometry_type
from .segments import is_closed, segments_of
from .command_catalog import tag_entry


class EditorTools:
    def __init__(self, window):
        self.window = window
        self.commands = window.commands
        self.drawing_tools = DrawingTools(self)

    def setup_menus(self, edit, transform, draw, view):
        self.window._action(draw, "鼠标画点列", self.draw_points_on_canvas)
        self.window._action(draw, "基础图形构造…", self.drawing_tools.basic)
        self.window._action(draw, "约束直线", self.drawing_tools.line)
        self.window._action(draw, "逐段多义线", self.drawing_tools.polyline)
        self.window._action(draw, "约束圆弧", self.drawing_tools.arc)
        self.window._action(draw, "原生通过点样条…", self.drawing_tools.native_spline)
        self.window._action(draw, "原生混合多义线…", self.drawing_tools.native_chain)
        self.window._action(draw, "样条曲线", self.drawing_tools.spline)
        self.window._action(draw, "双线", self.drawing_tools.double_line)
        arc = self.window._action(draw, "三点圆弧", self.add_arc)
        mouse_arc = self.window._action(draw, "鼠标画三点圆弧", self.draw_arc_on_canvas)
        continuous = self.window._action(draw, "连续多段线", tag_entry("draw.polyline.mouse", lambda: self.draw_polyline(False)))
        self.window._action(draw, "精确多段线", self.add_precise_polyline)
        self.window._action(draw, "连续闭合轮廓", tag_entry("draw.closed_polyline.mouse", lambda: self.draw_polyline(True)))
        self.window._action(draw, "正多边形", self.add_polygon)
        from . import editable_text_panel
        for menu, label, mode, key in (
            (draw, "新建可编辑文字…", "create", "draw.text.editable"),
            (edit, "编辑选中文字…", "edit", "edit.text.editable"),
            (edit, "接回外部文字提案…", "external", "edit.text.review"),
        ):
            self.window._action(menu, label, tag_entry(key, lambda m=mode: editable_text_panel.open_text(self, m)))
        from . import path_text_panel
        for menu, label, mode, key in (
            (draw, "沿基线排字…", "bind", "draw.path_text.bind"),
            (edit, "解除文字基线关联…", "detach", "edit.path_text.detach"),
            (edit, "制作沿线文字轮廓副本…", "outlines", "edit.path_text.outlines"),
            (edit, "接回外部沿线排字提案…", "external", "edit.path_text.review"),
        ):
            self.window._action(menu, label, tag_entry(key, lambda m=mode: path_text_panel.open_form(self, m)))
        from . import design_paint_panel
        self.window._action(edit, "绘制外观与填充…", tag_entry("edit.design_paint.style",
                            lambda: design_paint_panel.open_form(self)))
        self.window._action(edit, "接回外部外观提案…", tag_entry("edit.design_paint.review",
                            lambda: design_paint_panel.open_form(self, external=True)))
        self.window._action(draw, "文字转轮廓", self.add_text)
        self.window._action(draw, "沿圆弧布字", self.add_arc_text)
        from . import node_panel, design_repair_panel, region_topology_panel
        self.window._action(edit, "二维区域诊断…", tag_entry("region.design.review",
                                                        lambda: region_topology_panel.open_form(self, boolean=False)))
        self.window._action(edit, "区域布尔提案…", tag_entry("region.design.boolean",
                                                        lambda: region_topology_panel.open_form(self, boolean=True)))
        self.window._action(edit,"二维几何修整…",tag_entry("contour.design.repair",lambda: design_repair_panel.open_repair(self)))
        self.window._action(edit,"接回几何修整提案…",tag_entry("contour.design.review",lambda: design_repair_panel.open_repair(self,external=True)))
        self.window._action(edit, "原生节点编辑…", tag_entry("node.native.edit", lambda: node_panel.open_native(self)))
        self.window._action(edit, "接回外部节点提议…", tag_entry("node.native.review", lambda: node_panel.open_proposal(self)))
        contours = edit.addMenu("轮廓")
        for title, callback in (
            ("拼接", self.join), ("鼠标拼接…", self.mouse_join), ("闭合", self.close),
            ("鼠标闭合…", self.mouse_close), ("断口检查", self.inspect), ("定位未分类轮廓…", self.locate_unassigned),
            ("设置加工角色…", self.set_roles),
            ("编辑节点", self.edit_node),
            ("打断", self.break_path), ("分解", self.explode), ("修剪", tag_entry("contour.trim.form", lambda: self.cut(False))),
            ("鼠标修剪…", self.mouse_trim), ("延伸", tag_entry("contour.extend", lambda: self.cut(True))), ("圆角", tag_entry("contour.fillet", lambda: self.corner(True))),
            ("倒角", tag_entry("contour.chamfer", lambda: self.corner(False))), ("偏移", self.offset), ("布尔运算", self.boolean),
        ):
            self.window._action(contours, title, callback)
        numeric = self.window._action(edit, "数值编辑对象…", self.edit_geometry)
        groups = edit.addMenu("分组")
        self.window._action(groups, "将选区成组…", self.create_group)
        self.window._action(groups, "选择分组…", tag_entry("group.select", lambda: self.group_action("选择分组")))
        self.window._action(groups, "重命名分组…", tag_entry("group.rename", lambda: self.group_action("重命名分组")))
        self.window._action(groups, "解散分组…", tag_entry("group.ungroup", lambda: self.group_action("解散分组")))
        layers = edit.addMenu("图层")
        self.window._action(layers, "新建图层", self.add_layer)
        self.window._action(layers, "图层属性", self.edit_layer)
        self.window._action(layers, "删除空图层", self.remove_layer)
        self.window._action(layers, "选区图层与色号", self.set_style)
        from . import design_transform_panel, design_layout_panel
        self.window._action(transform, "分组、对齐与排样…", tag_entry("transform.layout.review",
                            lambda: design_layout_panel.open_form(self)))
        self.window._action(transform, "精确变换与阵列…", tag_entry("transform.design.review",
                            lambda: design_transform_panel.open_form(self)))
        self.window._action(transform, "环形阵列", self.polar)
        self.window._action(transform, "水平等净距", tag_entry("transform.distribute.x", lambda: self.distribute("x")))
        self.window._action(transform, "垂直等净距", tag_entry("transform.distribute.y", lambda: self.distribute("y")))
        from . import dimension_panel
        for menu, title, mode, key in (
            (view, "临时测量选中对象…", "measure", "measure.associative.read"),
            (draw, "创建关联尺寸标注…", "create", "draw.dimension.create"),
            (edit, "更新关联尺寸标注…", "update", "edit.dimension.update"),
            (edit, "移除关联尺寸标注…", "remove", "edit.dimension.remove"),
            (edit, "接回外部标注提案…", "external", "edit.dimension.review"),
        ):
            self.window._action(menu, title, tag_entry(key, lambda m=mode: dimension_panel.open_form(self, m)))
        self.window._action(view, "两点距离", self.distance)
        self.window._action(view, "测量轮廓", self.measure, switch=False)
        self.window._action(view, "设置并检查工件框", self.layout_frame)
        self.window._action(view, "清除工件框", tag_entry("view.layout_frame.clear", lambda: self.window.canvas.set_layout_frame()), switch=False)
        return [arc, mouse_arc, continuous, numeric]

    def _selection(self, minimum=1, maximum=None):
        selected = list(self.commands.document.selection)
        if len(selected) < minimum or (maximum is not None and len(selected) > maximum):
            count = (str(minimum) if maximum == minimum else
                     f"{minimum} 至 {maximum}" if maximum is not None else f"至少 {minimum}")
            self.window.status.setText(f"请先选择 {count} 个对象")
            return []
        return selected

    def _show(self, title, configure, *, preview=False, fit_preview=False, preview_required=False,
              expected_context=None):
        widgets = self.window._command_form(title)
        if widgets is None:
            return
        dialog, layout, form = widgets
        if expected_context is not None and self.window._context_stamp() != expected_context:
            dialog.reject()
            self.window.status.setText("选择目标期间工程或选区已变化，请重新选择。")
            return
        action = configure(dialog, form, self.commands.guard())
        if preview_required:
            dialog._repair_reset = action.clear
        self.window._command_buttons(dialog, layout, lambda: action(False),
                                     preview=(lambda: action(True)) if preview else None, fit_preview=fit_preview,
                                     preview_required=preview_required, preserve_detail=preview_required)
        dialog.open()

    @staticmethod
    def _choice(form, caption, options):
        field = QComboBox()
        field.setAccessibleName(caption)
        for text, value in options:
            field.addItem(text, value)
        form.addRow(caption, field)
        return field

    @staticmethod
    def _line(form, caption, initial=""):
        field = QLineEdit(str(initial))
        field.setAccessibleName(caption)
        form.addRow(caption, field)
        return field

    @staticmethod
    def _integer(form, caption, initial, minimum, maximum):
        field = QSpinBox()
        field.setRange(minimum, maximum)
        field.setValue(initial)
        field.setAccessibleName(caption)
        form.addRow(caption, field)
        return field

    def _point(self, dialog, form, guard, caption, initial=(0, 0), *, trim_target=None):
        row = QWidget()
        fields = QHBoxLayout(row)
        fields.setContentsMargins(0, 0, 0, 0)
        x, y = (QLineEdit(str(value)) for value in initial)
        for field, axis in ((x, "X"), (y, "Y")):
            field.setAccessibleName(f"{caption} {axis} (mm)")
            fields.addWidget(field)
        picker = QPushButton("拾取")
        picker.setAccessibleName(f"拾取{caption}")
        picker.setAutoDefault(False)
        fields.addWidget(picker)
        form.addRow(f"{caption} (mm)", row)

        def refill(point):
            x.setText(str(point[0]))
            y.setText(str(point[1]))

        if trim_target is None:
            picker.clicked.connect(lambda: self.window._start_form_pick(
                dialog, guard, f"在画布拾取{caption} · Esc 取消", refill
            ))
        else:
            self._bind_trim_pick(dialog, guard, trim_target, picker, (x, y), refill)
        return lambda: (float(x.text()), float(y.text()))

    def _bind_trim_pick(self, dialog, guard, target, picker, fields, refill):
        window = self.window
        picked_for = None

        def unbind(*_):
            nonlocal picked_for
            picked_for = None

        def changed_target(_):
            picker.setEnabled(target.currentData() is not None)
            if picked_for is not None and picked_for != target.currentData():
                unbind()
                for field in fields:
                    field.clear()
            if window._operation_form is dialog and dialog.isHidden():
                window.canvas.cancel_pick()

        def choose():
            if not window._form_is_current(dialog) or window.canvas.picking:
                return
            entity_id = target.currentData()
            if entity_id not in window.canvas.items_by_id:
                window.status.setText("当前目标不可见，请重新选择目标")
                return
            entity = self.commands.get_entity(guard["document_id"], entity_id)
            parts = segments_of(geometry_from_dict(entity["type"], entity))

            def match(key, position, tolerance):
                if key != target.currentData():
                    return False
                # The existing viewport pick aperture only identifies a unique target segment.
                # S11 still decides whether the raw click is inside a removable interval.
                nearby = False
                for part in parts:
                    closest = part.at(part.closest_parameter(position))
                    if dist(position, closest) <= tolerance:
                        if nearby:
                            window.status.setText("命中目标上的多个子段 · 请放大或点选唯一段内的位置")
                            return False
                        nearby = True
                return nearby

            def accept(hit):
                nonlocal picked_for
                key, position, _ = hit
                if key == target.currentData():
                    picked_for = key
                    refill(position)

            window._start_form_pick(dialog, guard, "在当前目标上点选要移除的段 · Esc 取消", accept,
                                    reference_ids=frozenset((entity_id,)), reference_points=True,
                                    reference_filter=match)

        for field in fields:
            field.textEdited.connect(unbind)
        target.currentIndexChanged.connect(changed_target)
        picker.setText("点选待移除段")
        picker.setEnabled(target.currentData() is not None)
        picker.clicked.connect(choose)

    def add_arc(self):
        self.window.parameters(
            "三点圆弧", [("起点 X", 0), ("起点 Y", 0), ("经过点 X", 10), ("经过点 Y", 5),
                        ("终点 X", 20), ("终点 Y", 0)],
            lambda values, guard: self.commands.create_arc(values[:2], values[2:4], values[4:],
                                                            layer=self.window.active_layer(), **guard),
            pick_pairs={0: "起点", 2: "经过点", 4: "终点"},
        )

    def add_polygon(self):
        def configure(dialog, form, guard):
            center = self._point(dialog, form, guard, "圆心")
            radius = self._line(form, "外接圆半径 (mm)", 10)
            sides = self._integer(form, "边数", 6, 3, 10000)
            angle = self._line(form, "首顶点角度 (°)", 0)
            return lambda _: self.commands.create_polygon(center(), float(radius.text()), sides.value(),
                                                            float(angle.text()), layer=self.window.active_layer(),
                                                            **guard)
        self._show("正多边形", configure)

    @staticmethod
    def _polyline_fields(form, initial=(), is_closed=False):
        instructions = QLabel("每行输入 X, Y, 凸度。坐标单位为毫米，直段可省略凸度。"
                              "正负凸度分别表示逆时针和顺时针圆弧。")
        instructions.setWordWrap(True)
        form.addRow(instructions)
        editor = QPlainTextEdit(objectName="polylineVertices")
        editor.setAccessibleName("多段线顶点")
        editor.setPlaceholderText("0, 0\n20, 0, 0.25\n20, 10")
        editor.setTabChangesFocus(True)
        editor.setPlainText("\n".join(", ".join(str(value) for value in vertex) for vertex in initial))
        form.addRow(editor)
        closed = QCheckBox("闭合")
        closed.setChecked(is_closed)
        closed.setToolTip("闭合时末顶点的凸度用于从末点返回起点的段。")
        form.addRow(closed)

        def read(limit=None):
            vertices = []
            for row, line in enumerate(editor.toPlainText().splitlines(), start=1):
                line = line.strip().replace("，", ",")
                if not line:
                    continue
                if limit is not None and len(vertices) >= limit:
                    raise WorkbenchError("INVALID_ARGUMENT", f"数值编辑最多支持 {limit:,} 个顶点。")
                tokens = line.split(",") if "," in line else line.split()
                try:
                    values = [float(value) for value in tokens]
                except ValueError as error:
                    raise FieldProblem("INVALID_ARGUMENT", f"第 {row} 行含无效数字。", editor, "vertices", row=row) from error
                if len(values) not in (2, 3) or not all(map(isfinite, values)):
                    raise FieldProblem("INVALID_ARGUMENT", f"第 {row} 行需要 X、Y 和可选的有限凸度。", editor, "vertices", row=row)
                vertices.append(values)
            return {"vertices": vertices, "closed": closed.isChecked()}

        return read

    def add_precise_polyline(self):
        def configure(dialog, form, guard):
            dialog.setMinimumWidth(430)
            read = self._polyline_fields(form)

            def apply(preview):
                payload = read()
                return self.commands.create_polyline(payload["vertices"], payload["closed"],
                                                     layer=self.window.active_layer(), preview=preview, **guard)
            return apply

        self._show("精确多段线", configure, preview=True, fit_preview=True)

    def edit_geometry(self):
        selected = self._selection(1, 1)
        if not selected:
            return
        entity_id, = selected
        entity = self.commands.get_entity(self.commands.document.id, entity_id)
        kind = entity["type"]
        if kind in {"EDITABLE_TEXT", "PATH_TEXT"}:
            from . import editable_text_panel
            return editable_text_panel.open_text(self, "edit")
        if kind in {"CURVECHAIN", "BEZIERPATH"}:
            self.window.status.setText("暂不支持 Bézier 节点的数值编辑。")
            return
        if kind == "POLYLINE" and len(entity["vertices"]) > MAX_EDIT_VERTICES:
            self.window.status.setText(f"对象超过 {MAX_EDIT_VERTICES:,} 个顶点，请使用节点编辑。")
            return

        def configure(dialog, form, guard):
            if kind == "POLYLINE":
                dialog.setMinimumWidth(430)
                read = self._polyline_fields(form, entity["vertices"], entity["closed"])
                read_payload = lambda: read(MAX_EDIT_VERTICES)
            elif kind == "ELLIPSE":
                fields = {"center": self._point(dialog, form, guard, "中心", entity["center"])}
                axis = self._line(form, "长半轴向量 X,Y (mm)", ", ".join(map(str, entity["major_axis"])))
                ratio = self._line(form, "短长半径比", entity["ratio"])
                from .drawing_tools import point_text
                fields.update(major_axis=lambda: point_text(axis.text()), ratio=lambda: float(ratio.text()))
            elif kind == "POINT":
                fields = {"location": self._point(dialog, form, guard, "位置", entity["location"])}
            elif kind == "LINE":
                fields = {key: self._point(dialog, form, guard, caption, entity[key])
                          for key, caption in (("start", "起点"), ("end", "终点"))}
            else:
                fields = {"center": self._point(dialog, form, guard, "圆心", entity["center"])}
                numeric = [("radius", "半径 (mm)")]
                if kind == "ARC":
                    form.addRow(QLabel("沿逆时针从起始角到终止角，允许跨 0°。"))
                    numeric += [("start_angle", "起始角 (°)"), ("end_angle", "终止角 (°)")]
                for key, caption in numeric:
                    field = self._line(form, caption, entity[key])
                    fields[key] = lambda field=field: float(field.text())

            if kind != "POLYLINE":
                read_payload = lambda: {key: value() for key, value in fields.items()}

            def apply(preview):
                payload = read_payload()
                return self.commands.edit_entity_geometry(entity_id, {"type": kind, **payload},
                                                          preview=preview, **guard)
            return apply

        self._show("数值编辑对象", configure, preview=True, fit_preview=True)

    def _group_picker(self, form, caption, *, allow_root=False):
        groups = self.commands.document.drawing.groups
        parents = {row.id: row for row in groups}
        options = [("（顶层）", None)] if allow_root else []
        def short(name):
            return name if len(name) <= 16 else name[:15] + "…"

        for index, group in enumerate(groups, 1):
            parent = parents.get(group.parent_id)
            context = f" · 父组 {short(parent.name)}" if parent else ""
            options.append((f"{index}. {short(group.name)} · {len(group.entity_ids)} 个直接成员{context}", group.id))
        picker = self._choice(form, caption, options)
        picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        picker.setMinimumContentsLength(16)
        for index, (_, key) in enumerate(options):
            if key is not None:
                group = parents[key]
                note = f"{group.name} · {group.id}"
                if group.parent_id is not None:
                    note += f" · 父组 {group.parent_id}"
                picker.setItemData(index, note, Qt.ItemDataRole.ToolTipRole)
        return picker, parents

    def create_group(self):
        expected = self.window._context_stamp()
        members = self._selection()
        if not members:
            return

        def configure(_dialog, form, guard):
            name = self._line(form, "分组名", "新分组")
            parent, _ = self._group_picker(form, "父组", allow_root=True)
            form.addRow(QLabel("只加入未归组的选中对象，不改几何。"))

            def apply(_preview):
                self.commands.create_drawing_group(name.text().strip(), members, parent_id=parent.currentData(),
                                                   **guard)
                return {"notice": f"已成组 · {len(members)} 个对象"}
            return apply

        self._show("将选区成组", configure, expected_context=expected)

    def group_action(self, title, *, initial_group=None, explicit=False, expected_context=None):
        if not self.commands.document.drawing.groups:
            self.window.status.setText("当前工程没有分组。")
            return

        def configure(_dialog, form, guard):
            picker, groups = self._group_picker(form, "分组")
            if initial_group is not None:
                picker.setCurrentIndex(picker.findData(initial_group))
            elif explicit:
                picker.setCurrentIndex(-1)
            if title == "重命名分组":
                name = self._line(form, "分组名")
                def refill():
                    name.setText(groups[picker.currentData()].name)
                picker.currentIndexChanged.connect(refill)
                refill()

                def apply(_preview):
                    result = self.commands.rename_drawing_group(picker.currentData(), name.text().strip(), **guard)
                    return {"notice": "已重命名分组" if result["changed"] else "分组名未变化"}
                return apply
            if title == "选择分组":
                form.addRow(QLabel("选中该组和子组中可见的对象，不修改工程。"))
                def apply(_preview):
                    if picker.currentData() is None:
                        raise WorkbenchError("INVALID_ARGUMENT", "请选择明确的分组。")
                    result = self.commands.select_drawing_group(picker.currentData(), **guard)
                    return {"notice": f"已选择 {result['selected_count']} 个对象，跳过 "
                                      f"{result['hidden_count']} 个隐藏对象"}
                return apply
            form.addRow(QLabel("只解散这一组，不删图形；保留子组并接到原父组。"))

            def apply(_preview):
                result = self.commands.ungroup_drawing_group(picker.currentData(), **guard)
                return {"notice": f"已解散分组 · 释放 {result['released_count']} 个直接成员"}
            return apply

        self._show(title, configure, expected_context=expected_context)

    def draw_line_on_canvas(self):
        def create(start, end, **options):
            if start == end:
                raise WorkbenchError("INVALID_ARGUMENT", "直线起点与终点不能重合。")
            return self.commands.create_line(start, end, **options)

        self._draw_two_points("直线 · 单击起点", "直线 · 单击终点完成", "已绘制直线", create, orthogonal=True)

    def draw_circle_on_canvas(self):
        self._draw_two_points(
            "圆 · 单击圆心", "圆 · 单击圆周点完成", "已绘制圆",
            lambda center, edge, **options: self.commands.create_circle(center, dist(center, edge), **options),
        )

    def draw_rectangle_on_canvas(self):
        def create(first, second, **options):
            left, right = sorted((first[0], second[0]))
            bottom, top = sorted((first[1], second[1]))
            if left == right or bottom == top:
                raise WorkbenchError("INVALID_ARGUMENT", "矩形的两个对角点必须有不同的 X 和 Y 坐标。")
            return self.commands.create_polyline(
                [(left, bottom), (right, bottom), (right, top), (left, top)], closed=True, **options,
            )

        self._draw_two_points("矩形 · 单击第一个角点", "矩形 · 单击对角点完成", "已绘制矩形", create)

    def draw_arc_on_canvas(self):
        self._draw_fixed_points(
            ("圆弧 · 单击起点", "圆弧 · 单击经过点", "圆弧 · 单击终点完成"),
            "已绘制三点圆弧",
            self.commands.create_arc,
        )

    def _draw_two_points(self, first_prompt, second_prompt, success, create, *, orthogonal=False):
        self._draw_fixed_points((first_prompt, second_prompt), success, create, orthogonal=orthogonal)

    def _draw_fixed_points(self, prompts, success, create, *, orthogonal=False):
        window = self.window
        if not window._switch_command():
            return
        guard = self.commands.guard()
        layer = window.active_layer()
        window._pick_guard = guard
        anchors = []
        buttons, _ = window._show_drawing_buttons(coordinate_anchor=lambda: anchors[-1] if anchors else None)
        last_stage = len(prompts) - 1

        def current():
            return (window._drawing_buttons is buttons and self.commands.guard() == guard
                    and window.active_layer() == layer)

        def retire():
            if not window._retire_drawing_buttons(buttons):
                return False
            window._pick_guard = None
            window.canvas.set_preview()
            return True

        def cancel():
            if retire():
                window.status.setText("已取消绘制")

        def preview(position):
            if not current():
                return
            geometries = ()
            if position is not None:
                try:
                    result = create(*anchors, position, preview=True, layer=layer, **guard)
                except WorkbenchError:
                    pass
                else:
                    geometries = tuple(geometry_from_dict(item["type"], item) for item in result["preview"])
            if current():
                window.canvas.set_preview(geometries)

        def arm():
            stage = len(anchors)
            window.status.setText(prompts[stage])
            anchor = anchors[-1] if orthogonal and anchors else None
            window.canvas.begin_pick(picked, hover=preview if stage == last_stage else None,
                                     snap_query=lambda p, t: window.snap(guard, p, t, anchor=anchor))

        def picked(position):
            if position is None or not current():
                cancel()
                return
            if len(anchors) < last_stage:
                if position in anchors:
                    arm()
                    window.status.setText(f"请拾取不同的点 · {prompts[len(anchors)]}")
                    return
                anchors.append(position)
                arm()
                return
            try:
                create(*anchors, position, layer=layer, **guard)
            except WorkbenchError as error:
                if current():
                    window.canvas.set_preview()
                    arm()
                    window.status.setText(f"{error} · {prompts[-1]}")
                else:
                    cancel()
                return
            if retire():
                window.status.setText(success)

        arm()

    def draw_points_on_canvas(self):
        return self.draw_polyline(False, points_only=True)

    def draw_polyline(self, closed, *, points_only=False):
        window = self.window
        if not window._switch_command():
            return
        guard = self.commands.guard()
        layer = window.active_layer()
        window._pick_guard = guard
        points = []
        buttons, finish_button = window._show_drawing_buttons(
            "确认点列" if points_only else "闭合轮廓" if closed else "完成绘制", coordinate_anchor=lambda: points[-1] if points else None)
        minimum = 1 if points_only else 3 if closed else 2

        def current():
            return (window._drawing_buttons is buttons and self.commands.guard() == guard
                    and window.active_layer() == layer)

        def retire():
            if not window._retire_drawing_buttons(buttons):
                return False
            window._pick_guard = None
            window.canvas.set_preview()
            return True

        def cancel():
            if retire():
                window.status.setText("已取消绘制")

        def pick_again():
            finish_button.setEnabled(len(set(points)) >= minimum)
            window.status.setText(f"已拾取 {len(points)} 点 · 点击加点 · 至少 {minimum} 个不同点")
            anchor = points[-1] if points else None
            window.canvas.begin_pick(picked, accept=finish,
                                     snap_query=lambda p, t: window.snap(guard, p, t, anchor=anchor))

        def picked(value):
            if value is None or not current():
                cancel()
                return
            if points_only and len(points) >= MAX_DRAWING_POINTS:
                pick_again()
                window.status.setText(f"每次最多 {MAX_DRAWING_POINTS} 个设计点；请先确认或取消。")
                return
            if not points or value != points[-1]:
                points.append(value)
                if points_only:
                    window.canvas.set_preview(tuple(DesignPoint(p) for p in points))
                elif len(points) >= 2:
                    window.canvas.set_preview((Polyline(tuple(Vertex(*position) for position in points)),))
            pick_again()

        def finish():
            if not current():
                cancel()
                return
            if len(set(points)) < minimum:
                pick_again()
                window.status.setText(f"请继续拾取不同的点 · 至少 {minimum} 个")
                return
            vertices = points[:-1] if closed and points[0] == points[-1] else points
            if not retire():
                return
            try:
                if points_only:
                    packet = self.commands.preview_drawing_batch(
                        [{"kind": "basic", "layer": layer, "spec": {"mode": "point", "position_mm": p}}
                         for p in points], **guard)
                    self.commands.confirm_drawing_batch(packet["preview_id"], packet["plan_hash"], **guard,
                                                       expected_selection_epoch=packet["selection_epoch"], confirmed=True)
                    window.status.setText(f"已绘制 {len(points)} 个独立设计点")
                else:
                    self.commands.create_polyline(vertices, closed, layer=layer, **guard)
                    window.status.setText("已绘制闭合轮廓" if closed else "已绘制多段线")
            except WorkbenchError as error:
                window.show_error(error)

        pick_again()

    def _repair_action(self, make_spec, guard):
        token = None

        def clear():
            nonlocal token
            if token is not None:
                self.commands.cancel_pending_preview(token)
            token = None

        def invoke(preview):
            nonlocal token
            spec = make_spec()
            if preview:
                result = self.commands.preview_contour_repair(spec, **guard)
                token = result["confirmation_token"]
                return result
            if token is None:
                raise WorkbenchError("PREVIEW_MISMATCH", "先预览并确认。")
            return self.commands.confirm_contour_repair(spec, token, **guard)

        invoke.clear = clear
        return invoke

    def join(self):
        selected = self._selection(2)
        if not selected:
            return

        def configure(_dialog, form, guard):
            tolerance = self._line(form, "端点容差 (mm)", 0.01)
            close = QCheckBox("明确允许形成闭合轮廓")
            form.addRow(close)
            return self._repair_action(lambda: {
                "operation": "join", "entity_ids": selected,
                "tolerance_mm": float(tolerance.text()), "allow_close": close.isChecked(),
            }, guard)
        self._show("拼接", configure, preview=True, preview_required=True)

    def mouse_join(self):
        """Explicitly pick a set of open sources; S11 still decides whether it can be joined."""
        window = self.window

        def configure(dialog, form, guard):
            sources = QListWidget(objectName="mouseJoinSources")
            sources.setMinimumHeight(92)
            form.addRow("待拼接原件", sources)
            add = QPushButton("在画布添加曲线", objectName="mouseJoinAddSource")
            remove = QPushButton("移除所选曲线", objectName="mouseJoinRemoveSource")
            add.setAutoDefault(False)
            remove.setAutoDefault(False)
            remove.setEnabled(False)
            form.addRow(add, remove)
            guidance = QLabel("点不同的开放曲线；遇到分叉，只添加要接的支路。")
            guidance.setWordWrap(True)
            form.addRow(guidance)
            tolerance = self._line(form, "端点容差 (mm)", 0.01)
            tolerance.setObjectName("mouseJoinTolerance")
            close = QCheckBox("明确允许形成闭合轮廓", objectName="mouseJoinAllowClose")
            form.addRow(close)
            drawing = self.commands.document.drawing
            visible = frozenset(window.canvas.items_by_id)
            entities = {item.id: (index, item) for index, item in enumerate(drawing.entities, 1)
                        if item.id in visible}
            layers = {layer.name.casefold(): layer for layer in drawing.layers}
            labels = {"LINE": "直线", "ARC": "圆弧", "POLYLINE": "多段线"}

            def ids():
                return [sources.item(index).data(Qt.ItemDataRole.UserRole)
                        for index in range(sources.count())]

            def sources_changed():
                window._clear_form_preview(dialog)
                if error := dialog.findChild(QLabel, "error"):
                    error.clear()

            def remove_source():
                if dialog.isVisible() and window._form_is_current(dialog):
                    index = sources.currentRow()
                    if index >= 0:
                        sources.takeItem(index)
                        sources_changed()

            def choose():
                if not dialog.isVisible() or not window._form_is_current(dialog):
                    return
                already = ids()

                def current():
                    return window._form_is_current(dialog) and ids() == already

                def allowed(key, _point, _tolerance):
                    if not current():
                        return False
                    _, entity = entities[key]
                    layer = layers[entity.layer.casefold()]
                    if not layer.visible or layer.locked:
                        window.status.setText("图层已锁定或隐藏，不能用该对象拼接")
                        return False
                    if geometry_type(entity.geometry) not in labels or is_closed(entity.geometry):
                        window.status.setText("请选择开放的直线、圆弧或多段线")
                        return False
                    if key in already:
                        window.status.setText("不能重复添加同一条曲线")
                        return False
                    return True

                def chosen(key):
                    if not current():
                        return
                    index, entity = entities[key]
                    row = QListWidgetItem(f"图元 {index} · {labels[geometry_type(entity.geometry)]} · {entity.layer}")
                    row.setData(Qt.ItemDataRole.UserRole, key)
                    sources.addItem(row)
                    sources.setCurrentRow(sources.count() - 1)
                    sources_changed()

                def ambiguous():
                    if current():
                        window.status.setText("同时命中多个可见对象 · 请放大或改点无重叠的段内")

                window._start_form_pick(
                    dialog, guard, "单击一条待拼接的开放曲线 · 底栏取消拾取或 Esc", chosen,
                    reference_ids=visible, reference_filter=allowed, reference_ambiguous=ambiguous,
                    mouse_cancel=True,
                )

            sources.currentRowChanged.connect(lambda index: remove.setEnabled(index >= 0))
            add.clicked.connect(choose)
            remove.clicked.connect(remove_source)

            def spec():
                selected = ids()
                if len(selected) < 2:
                    raise WorkbenchError("INVALID_ARGUMENT", "请先在画布添加至少两条开放曲线。")
                return {"operation": "join", "entity_ids": selected,
                        "tolerance_mm": float(tolerance.text()), "allow_close": close.isChecked()}

            return self._repair_action(spec, guard)

        self._show("鼠标拼接", configure, preview=True, preview_required=True)

    def close(self):
        selected = self._selection(1, 1)
        if selected:
            def configure(_dialog, form, guard):
                form.addRow(QLabel("首尾以直边相接。"))
                return lambda preview: self.commands.close_contour(selected[0], preview=preview, **guard)
            self._show("闭合", configure, preview=True)

    def mouse_close(self):
        """Preview an explicitly picked straight-edge closure of one existing contour."""
        window = self.window

        def configure(dialog, form, guard):
            target = self._choice(form, "待闭合对象", [("尚未点选", None)])
            target.setObjectName("mouseCloseTarget")
            pick = QPushButton("在画布点选开放轮廓", objectName="mouseClosePickTarget")
            pick.setAutoDefault(False)
            form.addRow(pick)
            guidance = QLabel("只用直边连接首尾；不吸合、移动端点或添加圆弧。")
            guidance.setWordWrap(True)
            form.addRow(guidance)

            drawing = self.commands.document.drawing
            visible = frozenset(window.canvas.items_by_id)
            entities = {item.id: (index, item) for index, item in enumerate(drawing.entities, 1)
                        if item.id in visible}
            layers = {layer.name.casefold(): layer for layer in drawing.layers}
            labels = {"LINE": "直线", "ARC": "圆弧", "POLYLINE": "多段线"}
            previewed = None

            def clear():
                nonlocal previewed
                previewed = None

            def choose():
                if not dialog.isVisible() or not window._form_is_current(dialog):
                    return

                def allowed(key, _point, _tolerance):
                    if not window._form_is_current(dialog):
                        return False
                    _, item = entities[key]
                    layer = layers[item.layer.casefold()]
                    if not layer.visible or layer.locked:
                        window.status.setText("图层已锁定或隐藏，不能闭合该对象")
                        return False
                    if geometry_type(item.geometry) not in labels or is_closed(item.geometry):
                        window.status.setText("请选择一个受支持的开放轮廓")
                        return False
                    return True

                def chosen(key):
                    index, item = entities[key]
                    target.clear()
                    target.addItem(f"图元 {index} · {labels[geometry_type(item.geometry)]} · {item.layer}", key)
                    if error := dialog.findChild(QLabel, "error"):
                        error.clear()

                def ambiguous():
                    if window._form_is_current(dialog):
                        window.status.setText("同时命中多个可见对象 · 请放大或改点无重叠的段内")

                window._start_form_pick(
                    dialog, guard, "单击一个待闭合的开放轮廓 · 底栏取消拾取或 Esc", chosen,
                    reference_ids=visible, reference_filter=allowed, reference_ambiguous=ambiguous,
                    mouse_cancel=True,
                )

            pick.clicked.connect(choose)

            def apply(preview):
                nonlocal previewed
                key = target.currentData()
                if key is None:
                    raise WorkbenchError("INVALID_ARGUMENT", "请先在画布点选一个开放轮廓。")
                stamp = (key, window._context_stamp())
                if preview:
                    result = self.commands.close_contour(key, preview=True, **guard)
                    if window._form_is_current(dialog) and stamp == (target.currentData(), window._context_stamp()):
                        previewed = stamp
                    return result
                if previewed != stamp:
                    raise WorkbenchError("PREVIEW_MISMATCH", "目标或工程已变化，请重新预览并确认。")
                return self.commands.close_contour(key, **guard)

            apply.clear = clear
            return apply

        self._show("鼠标闭合", configure, preview=True, preview_required=True)

    def inspect(self):
        window = self.window
        doc = self.commands.document
        context = window._context_stamp()
        owner = window._command_serial
        layer = window.active_layer()

        def current():
            return (self.commands.document is doc and window._context_stamp() == context
                    and window.active_layer() == layer)

        selected = list(doc.selection or window.canvas.items_by_id)
        try:
            result = self.commands.inspect_contours(doc.id, selected)
        except WorkbenchError as error:
            if owner == window._command_serial and current():
                window.show_error(error)
            return
        if owner != window._command_serial:
            return
        if not current() or (result["document_id"], result["revision"]) != context[:2]:
            window.status.setText("检查期间工程、选区或图层已变化，请重新检查。")
            return

        widgets = window._command_form("轮廓诊断")
        if widgets is None:
            return
        dialog, layout, form = widgets
        if not current():
            dialog.reject()
            return
        dialog.resize(620, 410)
        dialog._diagnostic_marks = True
        dialog.preview_hidden.connect(lambda: window._clear_form_preview(dialog))
        labels = {"gap": "断口", "duplicate": "重复", "overlap": "重叠", "intersection": "相交或接触",
                  "coincident_endpoint": "重合端点", "degenerate": "退化段"}
        totals = "、".join(f"{labels[key]} {count}" for key, count in result["issue_counts"].items())
        form.addRow(QLabel(f"开放轮廓 {len(result['open_entity_ids'])}    {totals}"))
        category = QComboBox(objectName="diagnosticCategory")
        groups = (("线弧提示", "issues", sum(result["issue_counts"].values())),
                  ("未配对端点", "unpaired_endpoints", result["unpaired_endpoint_count"]),
                  ("分叉端点", "branches", result["branch_count"]))
        for title, key, count in groups:
            category.addItem(f"{title} {count}", (key, count))
        category.setCurrentIndex(next((i for i, (_, _, n) in enumerate(groups) if n), 0))
        form.addRow("查看", category)
        rows = QListWidget(objectName="contourIssues")
        help_text = QLabel("点选问题，以橙色点线核对涉及的原图对象；不改变选区。")
        help_text.setWordWrap(True)
        form.addRow(help_text)
        error = QLabel("", objectName="error")
        error.setWordWrap(True)
        form.addRow(error)
        sources = {e.id: e.geometry for e in doc.drawing.entities}
        row_ids = []
        layout.addWidget(rows)
        controls = QHBoxLayout()
        previous = QPushButton("上一页", objectName="contourIssuesPrevious")
        following = QPushButton("下一页", objectName="contourIssuesNext")
        page_label = QLabel()
        controls.addWidget(previous)
        controls.addWidget(page_label)
        controls.addWidget(following)
        layout.addLayout(controls)
        offset = 0
        points = []

        def mark():
            if not window._form_is_current(dialog) or dialog.isHidden():
                return
            indexes = rows.selectedIndexes()
            if indexes:
                index = indexes[0].row()
                visible = points[index]
                references = tuple(sources[key] for key in dict.fromkeys(row_ids[index])
                                   if key in sources and key in window.canvas.items_by_id)
            else:
                visible = [point for group in points for point in group]
                references = ()
            window._set_form_preview(dialog, (), references=references)
            window.canvas.mark_positions(visible)

        def show_page(start):
            nonlocal offset
            if not self.window._form_is_current(dialog):
                return
            key, count = category.currentData()
            page = result if not start else self.commands.inspect_contours(
                result["document_id"], selected, issue_offset=start, expected_revision=result["revision"])
            offset = start
            rows.clear()
            points.clear()
            row_ids.clear()
            for row in page[key]:
                if key == "issues":
                    where = " / ".join(f"{eid} 第 {i} 段" for eid, i in zip(row["entity_ids"], row["segments"]))
                    kind = labels[row["kind"]]
                    coords = row["points_mm"]
                else:
                    where = row["entity_id"]
                    kind = "未配对" if key == "unpaired_endpoints" else "分叉"
                    coords = [row["point_mm"]]
                row_ids.append(row["entity_ids"] if key == "issues" else [row["entity_id"]])
                points.append(coords)
                position = " → ".join(f"({x:.9g}, {y:.9g})" for x, y in coords)
                item = QListWidgetItem(f"{kind} · {position} mm · {where}", rows)
                item.setToolTip(where)
            end = offset + rows.count()
            page_label.setText(f"{offset+1}–{end} / {count}" if count else "此类没有记录")
            previous.setEnabled(offset > 0)
            following.setEnabled(end < count)
            overview.setEnabled(bool(points))
            mark()

        category.currentIndexChanged.connect(lambda: show_page(0))
        previous.clicked.connect(lambda: show_page(offset - ISSUE_LIMIT))
        following.clicked.connect(lambda: show_page(offset + ISSUE_LIMIT))
        rows.itemSelectionChanged.connect(mark)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        overview = buttons.addButton("全部问题点", QDialogButtonBox.ButtonRole.ActionRole)
        overview.setObjectName("contourIssueOverview")
        overview.setAutoDefault(False)
        overview.clicked.connect(rows.clearSelection)
        layout.addWidget(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Close).setFocus()
        show_page(0)
        dialog.open()
        mark()

    def locate_unassigned(self):
        widgets = self.window._command_form("定位未分类轮廓")
        if widgets is None:
            return
        dialog, layout, form = widgets
        dialog.resize(560, 420)
        dialog._close_on_context_change = True
        guard = self.commands.guard()
        drawing = self.commands.document.drawing
        objects = {e.id: e for e in drawing.entities}
        layers = {layer.name.casefold(): layer for layer in drawing.layers}
        summary = QLabel()
        form.addRow(summary)
        rows = QListWidget(objectName="unassignedContours")
        layout.addWidget(rows)
        controls = QHBoxLayout()
        previous = QPushButton("上一页")
        following = QPushButton("下一页", objectName="unassignedNext")
        close = QPushButton("关闭")
        for button in (previous, following, close):
            button.setAutoDefault(False)
            controls.addWidget(button)
        layout.addLayout(controls)
        offset, limit = 0, 50

        def show_page(start):
            nonlocal offset
            if not self.window._form_is_current(dialog):
                return
            result = self.commands.list_contour_roles(**guard, unassigned_only=True, offset=start, limit=limit)
            offset = start
            rows.clear()
            count = result["count"]
            end = offset + len(result["roles"])
            summary.setText(f"未分类 {count} 项，显示 {offset + 1}–{end}。点击一行定位并选中。"
                            if count else "没有未分类轮廓。")
            for number, row in enumerate(result["roles"], start=offset + 1):
                entity = objects[row["entity_id"]]
                layer = layers[entity.layer.casefold()]
                status = "（隐藏）" if not layer.visible else "（锁定）" if layer.locked else ""
                item = QListWidgetItem(f"{number}. {entity.layer}{status}  ·  {entity.id}", rows)
                item.setData(Qt.ItemDataRole.UserRole, entity.id)
                if not layer.visible:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
            previous.setEnabled(offset > 0)
            following.setEnabled(result["next_offset"] is not None)

        def locate(item):
            if not self.window._form_is_current(dialog):
                return
            key = item.data(Qt.ItemDataRole.UserRole)
            canvas = self.window.canvas
            if key in canvas.items_by_id:
                dialog.accept()
                self.commands.select_entities([key])
                canvas.fitInView(canvas._fit_bounds(canvas.items_by_id[key].sceneBoundingRect()),
                                 Qt.AspectRatioMode.KeepAspectRatio)

        previous.clicked.connect(lambda: show_page(offset - limit))
        following.clicked.connect(lambda: show_page(offset + limit))
        close.clicked.connect(dialog.reject)
        rows.itemClicked.connect(locate)
        rows.itemActivated.connect(locate)
        show_page(0)
        dialog.open()

    def set_roles(self):
        selected = self._selection()
        if not selected:
            return
        labels = dict(zip(CONTOUR_ROLES, ("沿线", "区域", "外框", "忽略")))

        def configure(_dialog, form, guard):
            old = dict(self.commands.document.drawing.contour_roles)
            previous = "、".join(f"{labels.get(role, '未分配')} {sum(old.get(e) == role for e in selected)}"
                               for role in (None, *CONTOUR_ROLES) if any(old.get(e) == role for e in selected))
            form.addRow("选区原角色", QLabel(previous))
            role = self._choice(form, "指定角色", [("先选择角色", ""), *[(label, key) for key, label in labels.items()],
                                                      ("清除角色", None)])

            def apply(_preview):
                if role.currentData() == "":
                    raise WorkbenchError("INVALID_ARGUMENT", "请选择一种角色或明确清除。")
                return self.commands.set_contour_roles(
                    [{"entity_id": e, "role": role.currentData()} for e in selected], **guard)
            return apply

        self._show("设置轮廓加工角色", configure)

    def edit_node(self):
        selected = self._selection(1, 1)
        if not selected:
            return
        entity = self.commands.get_entity(self.commands.document.id, selected[0])
        if entity["type"] != "POLYLINE":
            self.window.status.setText("请选择一条多段线")
            return

        def configure(dialog, form, guard):
            mode = self._choice(form, "操作", (("移动节点", "move"), ("在后续段插入", "insert"), ("删除节点", "delete")))
            node = self._choice(form, "节点", ((f"{index + 1} · {x:.4g}, {y:.4g}", index)
                                                for index, (x, y, _) in enumerate(entity["vertices"])))
            position = self._point(dialog, form, guard, "新位置", ("", ""))
            return lambda preview: self.commands.edit_node(
                selected[0], mode.currentData(), node.currentData(),
                None if mode.currentData() == "delete" else position(), preview=preview, **guard
            )
        self._show("编辑节点", configure, preview=True)

    def break_path(self):
        selected = self._selection(1, 1)
        if selected:
            self.window.parameters("打断", [("打断点 X", 0), ("打断点 Y", 0)],
                                   lambda values, guard, **options: self.commands.break_contour(
                                       selected[0], values, **guard, **options
                                   ), pick_pairs={0: "打断点"}, preview=True)

    def explode(self):
        selected = self._selection()
        if selected:
            def configure(_dialog, form, guard):
                form.addRow(QLabel(f"将 {len(selected)} 条多段线拆为直线和圆弧。"))
                return lambda preview: self.commands.explode_contours(selected, preview=preview, **guard)
            self._show("分解", configure, preview=True)

    def _selected_options(self, selected):
        doc = self.commands.document.id
        for index, key in enumerate(selected, 1):
            entity = self.commands.get_entity(doc, key)
            label = {"PATH_TEXT": "沿基线文字", "EDITABLE_TEXT": "可编辑文字", "ELLIPSE": "解析椭圆", "POINT": "设计点", "LINE": "直线", "ARC": "圆弧", "CIRCLE": "圆", "POLYLINE": "多段线",
                     "BEZIERPATH": "Bézier 路径", "CURVECHAIN": "原生多义曲线"}[entity["type"]]
            yield f"{index} · {label} · {entity['layer']}", key

    def cut(self, extend):
        selected = self._selection(2)
        if not selected:
            return
        if any(self.commands.get_entity(self.commands.document.id, key)["type"] in {"POINT", "ELLIPSE", "BEZIERPATH", "CURVECHAIN", "EDITABLE_TEXT", "PATH_TEXT"} for key in selected):
            self.window.status.setText("修剪或延伸只支持线弧轮廓；文字不自动转曲。")
            return

        def configure(dialog, form, guard):
            target = self._choice(form, "目标（其余选中对象作为边界）", self._selected_options(selected))
            chooser = QPushButton("在画布点选目标")
            chooser.setAutoDefault(False)
            form.addRow(chooser)
            chooser.clicked.connect(lambda: self.window._start_form_pick(
                dialog, guard, "点选要编辑的对象 · Esc 取消", lambda key: target.setCurrentIndex(target.findData(key)),
                reference_ids=frozenset(selected),
            ))
            if extend:
                endpoint = self._choice(form, "延伸端", ())
                pick_endpoint = QPushButton("在画布拾取端点")
                pick_endpoint.setAutoDefault(False)
                form.addRow(pick_endpoint)

                def ends():
                    row = self.commands.get_entity(guard["document_id"], target.currentData())
                    geometry = geometry_from_dict(row["type"], row)
                    pieces = segments_of(geometry)
                    if not pieces or is_closed(geometry):
                        return ()
                    return (pieces[0].start, pieces[-1].end)

                def update_ends():
                    endpoint.clear()
                    positions = ends()
                    for (text, key), (x, y) in zip((("起点", "start"), ("终点", "end")), positions):
                        endpoint.addItem(f"{text} · {x:.6g}, {y:.6g}", key)
                    pick_endpoint.setEnabled(bool(positions))

                def choose_end():
                    positions = ends()
                    self.window._start_form_pick(dialog, guard, "拾取靠近要延伸的端点 · Esc 取消",
                                                 lambda p: endpoint.setCurrentIndex(
                                                     min(range(len(positions)), key=lambda i: dist(p, positions[i]))
                                                 ))

                target.currentIndexChanged.connect(update_ends)
                pick_endpoint.clicked.connect(choose_end)
                update_ends()
            else:
                position = self._point(dialog, form, guard, "移除段内一点", ("", ""), trim_target=target)

            def args():
                key = target.currentData()
                return key, [candidate for candidate in selected if candidate != key]

            if extend:
                return lambda preview: self.commands.extend_contour(
                    *args(), endpoint.currentData(), preview=preview, **guard)

            def spec():
                target_id, edges = args()
                return dict(operation="trim", entity_id=target_id, boundary_ids=edges, point_mm=position())

            return self._repair_action(spec, guard)
        self._show("延伸" if extend else "修剪", configure, preview=True, preview_required=not extend)

    def mouse_trim(self):
        """Build the S11 spec by mouse without modifying the normal selection."""
        window = self.window

        def configure(dialog, form, guard):
            boundaries = QListWidget(objectName="mouseTrimBoundaries")
            boundaries.setMinimumHeight(90)
            form.addRow("边界（不改动）", boundaries)
            add = QPushButton("在画布添加边界", objectName="mouseTrimAddBoundary")
            remove = QPushButton("移除所选边界", objectName="mouseTrimRemoveBoundary")
            form.addRow(add, remove)
            target = self._choice(form, "目标", [("先添加边界，再点选目标", None)])
            target.setObjectName("mouseTrimTarget")
            choose_target = QPushButton("在画布点选目标", objectName="mouseTrimPickTarget")
            form.addRow(choose_target)
            for button in (add, remove, choose_target):
                button.setAutoDefault(False)
            remove.setEnabled(False)
            choose_target.setEnabled(False)
            position = self._point(dialog, form, guard, "移除段内一点", ("", ""), trim_target=target)
            point_fields = dialog.findChildren(QLineEdit)

            def boundary_ids():
                return [boundaries.item(i).data(Qt.ItemDataRole.UserRole) for i in range(boundaries.count())]

            def clear_target():
                target.clear()
                target.addItem("尚未选定目标" if boundaries.count() else "先添加边界，再点选目标", None)
                for field in point_fields:
                    field.clear()
                window._clear_form_preview(dialog)
                choose_target.setEnabled(bool(boundaries.count()))

            def remove_boundary():
                index = boundaries.currentRow()
                if index >= 0:
                    boundaries.takeItem(index)
                    clear_target()

            def choose(for_target):
                visible = frozenset(window.canvas.items_by_id)
                picking_boundaries = boundary_ids()
                previous_target = target.currentData()
                layers = {layer.name.casefold(): layer for layer in self.commands.document.drawing.layers}

                def stage_is_current():
                    return (window._form_is_current(dialog) and boundary_ids() == picking_boundaries
                            and target.currentData() == previous_target)

                def allowed(key, _point, _tolerance):
                    if not stage_is_current():
                        return False
                    entity = self.commands.get_entity(guard["document_id"], key)
                    layer = layers.get(entity["layer"].casefold())
                    if (layer is None or not layer.visible
                            or entity["type"] not in {"LINE", "ARC", "CIRCLE", "POLYLINE"}):
                        window.status.setText("请选择可见的直线、圆弧、圆或多段线")
                        return False
                    if for_target:
                        if key in picking_boundaries:
                            window.status.setText("已选边界不能同时作为目标")
                            return False
                        if layer.locked:
                            window.status.setText("锁定对象只能作为只读边界，不能修剪")
                            return False
                    elif key in picking_boundaries or key == previous_target:
                        window.status.setText("不能重复添加边界，也不能把当前目标当作边界")
                        return False
                    return True

                def chosen(key):
                    if not stage_is_current():
                        return
                    label, _ = next(self._selected_options([key]))
                    ordinal = next(index for index, item in enumerate(self.commands.document.drawing.entities, 1)
                                   if item.id == key)
                    label = f"图元 {ordinal} · {label.partition(' · ')[2]}"
                    if for_target:
                        clear_target()
                        target.addItem(label, key)
                        target.setCurrentIndex(1)
                    else:
                        row = QListWidgetItem(label)
                        row.setData(Qt.ItemDataRole.UserRole, key)
                        boundaries.addItem(row)
                        boundaries.setCurrentRow(boundaries.count() - 1)
                        clear_target()

                def ambiguous():
                    if stage_is_current():
                        window.status.setText("同时命中多个可见对象 · 请放大或另选位置")

                prompt = "单击要修剪的目标 · Esc 取消拾取" if for_target else "单击一条修剪边界 · Esc 取消拾取"
                window._start_form_pick(dialog, guard, prompt, chosen, reference_ids=visible,
                                        reference_filter=allowed, reference_ambiguous=ambiguous)

            boundaries.currentRowChanged.connect(lambda index: remove.setEnabled(index >= 0))
            add.clicked.connect(lambda: choose(False))
            remove.clicked.connect(remove_boundary)
            choose_target.clicked.connect(lambda: choose(True))

            def spec():
                edges = boundary_ids()
                key = target.currentData()
                if not edges or key is None:
                    raise WorkbenchError("INVALID_ARGUMENT", "请先添加边界，再明确选择要修剪的目标。")
                if any(not field.text().strip() for field in point_fields):
                    raise WorkbenchError("INVALID_ARGUMENT", "请在当前目标上点选要移除的段内一点。")
                return dict(operation="trim", entity_id=key, boundary_ids=edges, point_mm=position())

            return self._repair_action(spec, guard)

        self._show("鼠标修剪", configure, preview=True, preview_required=True)

    def corner(self, rounded):
        selected = self._selection(1, 2)
        if not selected:
            return

        def configure(dialog, form, guard):
            point = self._point(dialog, form, guard, "角点", self.window._selection_center(selected))
            first = self._line(form, "圆角半径 (mm)" if rounded else "第一边长度 (mm)", 2)
            second = None if rounded else self._line(form, "第二边长度 (mm)", 2)

            def apply(preview):
                size = ({"radius_mm": float(first.text())} if second is None
                        else {"distances_mm": (float(first.text()), float(second.text()))})
                return self.commands.edit_corner(selected[0], selected[-1], point(), preview=preview, **guard, **size)

            return apply
        self._show("圆角" if rounded else "倒角", configure, preview=True)

    def offset(self):
        selected = self._selection()
        if not selected:
            return
        requested = set(selected)
        closed_states = {is_closed(item.geometry) for item in self.commands.document.drawing.entities
                         if item.id in requested}
        if len(closed_states) != 1:
            self.window.status.setText("请分别选择开放轮廓和闭合轮廓")
            return
        closed = closed_states.pop()

        def configure(dialog, form, guard):
            distance = self._line(form, "偏移距离 (mm)", 2)
            choices = (("向外", "outside"), ("向内", "inside")) if closed else (
                ("向左", "left"), ("向右", "right"), ("拾取侧", "point")
            )
            side = self._choice(form, "偏移方向", choices)
            picked = None if closed else self._point(dialog, form, guard, "侧向参考点", ("", ""))
            join = self._choice(form, "转角", (("尖角", "miter"), ("圆角", "round")))
            keep = QCheckBox("保留原件")
            keep.setChecked(True)
            form.addRow(keep)
            return self._repair_action(lambda: {
                "operation": "offset", "entity_ids": selected, "distance_mm": float(distance.text()),
                "side": side.currentData(), "join": join.currentData(),
                "side_point_mm": picked() if side.currentData() == "point" else None,
                "keep_original": keep.isChecked(),
            }, guard)
        self._show("偏移", configure, preview=True, preview_required=True)

    def boolean(self):
        selected = self._selection(2)
        if not selected:
            return

        def configure(_dialog, form, guard):
            mode = self._choice(form, "运算", (("合并", "union"), ("求交", "intersection"), ("相减", "difference")))
            objects = QListWidget()
            objects.setAccessibleName("勾选主体轮廓")
            for index, (name, key) in enumerate(self._selected_options(selected)):
                item = QListWidgetItem(name, objects)
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setCheckState(Qt.CheckState.Checked if index == 0 else Qt.CheckState.Unchecked)
            form.addRow("勾选主体（其余为工具）", objects)
            keep = QCheckBox("保留原件")
            keep.setChecked(True)
            form.addRow(keep)

            def apply(preview):
                subjects = [objects.item(index).data(Qt.ItemDataRole.UserRole) for index in range(objects.count())
                            if objects.item(index).checkState() == Qt.CheckState.Checked]
                tools = [key for key in selected if key not in subjects]
                return self.commands.boolean_contours(subjects, tools, mode.currentData(),
                                                       keep_original=keep.isChecked(), preview=preview, **guard)

            return apply
        self._show("布尔运算", configure, preview=True)

    def add_layer(self):
        def configure(_dialog, form, guard):
            name = self._line(form, "图层名")
            color = self._integer(form, "ACI 色号", 7, 1, 255)
            return lambda _: self.commands.create_layer(name.text().strip(), color.value(), **guard)
        self._show("新建图层", configure)

    def edit_layer(self, *, initial_name=None, expected_context=None):
        def configure(_dialog, form, guard):
            layers = self.commands.document.drawing.layers
            choice = self._choice(form, "图层", ((layer.name, index) for index, layer in enumerate(layers)))
            if initial_name is not None:
                index = next((i for i, row in enumerate(layers) if row.name == initial_name), -1)
                choice.setCurrentIndex(index)
                if index < 0:
                    raise WorkbenchError("UNKNOWN_LAYER", "该图层已不在当前工程中。")
            name = self._line(form, "图层名")
            color = self._integer(form, "ACI 色号", 7, 1, 255)
            hidden, frozen, locked = (QCheckBox(title) for title in ("隐藏", "冻结", "锁定"))
            for box in (hidden, frozen, locked):
                form.addRow(box)

            def populate():
                layer = layers[choice.currentData()]
                name.setText(layer.name)
                name.setEnabled(layer.name != "0")
                color.setValue(layer.color)
                hidden.setChecked(layer.off)
                frozen.setChecked(layer.frozen)
                locked.setChecked(layer.locked)

            choice.currentIndexChanged.connect(populate)
            populate()
            return lambda _: self.commands.update_layer(
                layers[choice.currentData()].name, new_name=name.text().strip(), color=color.value(),
                off=hidden.isChecked(), frozen=frozen.isChecked(), locked=locked.isChecked(), **guard
            )
        # The explicit panel target belongs to the document/revision/selection before any
        # outgoing command callback can run. Ordinary menu calls still pick a layer in the form.
        if initial_name is not None and (expected_context != self.window._context_stamp()
                or not any(row.name == initial_name for row in self.commands.document.drawing.layers)):
            self.window.status.setText("图层列表已变化，请重新选择。")
            return
        self._show("图层属性", configure, expected_context=expected_context)

    def remove_layer(self):
        expected = self.window._context_stamp()
        used = {item.layer.casefold() for item in self.commands.document.drawing.entities}
        options = [(layer.name, layer.name) for layer in self.commands.document.drawing.layers
                   if layer.name.casefold() not in used | {"0", "defpoints"}]
        if not options:
            self.window.status.setText("当前工程没有可删除的空图层")
            return

        def configure(_dialog, form, guard):
            names = self._choice(form, "图层", options)
            return lambda _: self.commands.delete_layer(names.currentData(), **guard)
        self._show("删除空图层", configure, expected_context=expected)

    def set_style(self):
        selected = self._selection()
        if not selected:
            return
        from .workspace_properties import aci_text, mixed_text, selection_properties
        expected = self.window._context_stamp()
        summary = selection_properties(self.commands.document.drawing, tuple(selected))

        def configure(_dialog, form, guard):
            keep = "保持每个原图层（混合）" if summary.layers.kind == "mixed" else "保持原图层"
            options = [(keep, None), *((layer.name, layer.name)
                       for layer in self.commands.document.drawing.layers if layer.visible and not layer.locked)]
            layers = self._choice(form, "目标图层", options)
            note = QLabel("原色号：" + mixed_text(summary.colors, aci_text))
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.setWordWrap(True)
            form.addRow(note)
            if summary.editable_count != len(selected):
                blocked = QLabel(f"选区有 {len(selected) - summary.editable_count} 个不可编辑对象；整批修改将被拒绝。")
                blocked.setWordWrap(True)
                form.addRow(blocked)
            change_color = QCheckBox("修改色号")
            change_color.setObjectName("changeSelectionColor")
            form.addRow(change_color)
            initial = summary.colors.value if summary.colors.kind == "same" else -1
            color = self._integer(form, "ACI 色号（256 随图层）", initial, -1, 256)
            color.setObjectName("selectionColor")
            color.setSpecialValueText("请选择明确色号")
            color.setEnabled(False)
            change_color.toggled.connect(color.setEnabled)

            def apply(_preview):
                if change_color.isChecked() and color.value() < 0:
                    raise WorkbenchError("INVALID_ARGUMENT", "选区色号混合，请明确指定新色号，或取消修改色号。")
                return self.commands.set_entity_style(
                    selected, layer=layers.currentData(), color=color.value() if change_color.isChecked() else None,
                    **guard
                )
            return apply

        self._show("选区图层与色号", configure, expected_context=expected)

    def add_text(self):
        def configure(dialog, form, guard):
            content = self._line(form, "单行文字")
            font = QFontComboBox()
            font.setAccessibleName("本机字体")
            form.addRow("本机字体", font)
            height = self._line(form, "字高 (mm)", 10)
            spacing = self._line(form, "附加字距 (mm)", 0)
            alignment = self._choice(form, "基线对齐", [("左对齐", "left"), ("居中", "center"), ("右对齐", "right")])
            origin = self._point(dialog, form, guard, "基线锚点")
            return lambda preview: self.commands.create_text_outlines(
                content.text(), font.currentFont().family(), float(height.text()), origin(),
                alignment=alignment.currentData(), letter_spacing_mm=float(spacing.text()),
                layer=self.window.active_layer(), preview=preview, **guard
            )
        self._show("文字转轮廓", configure, preview=True)

    def add_arc_text(self):
        selected = self._selection()
        if not selected:
            return
        guide_id = selected[0]
        if self.commands.get_entity(self.commands.document.id, guide_id)["type"] != "ARC":
            self.window.status.setText("请选择一条圆弧作为文字基线。")
            return

        def configure(_dialog, form, guard):
            content = self._line(form, "单行文字")
            font = QFontComboBox()
            font.setAccessibleName("本机字体")
            form.addRow("本机字体", font)
            height = self._line(form, "字高 (mm)", 10)
            spacing = self._line(form, "附加字距 (mm)", 0)
            alignment = self._choice(form, "圆弧对齐", [("沿起点", "left"), ("居中", "center"), ("沿终点", "right")])
            reverse = QCheckBox("反向沿弧布字")
            form.addRow(reverse)
            return lambda preview: self.commands.create_arc_text_outlines(
                content.text(), font.currentFont().family(), float(height.text()), guide_id,
                alignment=alignment.currentData(), letter_spacing_mm=float(spacing.text()),
                reverse=reverse.isChecked(), layer=self.window.active_layer(), preview=preview, **guard
            )
        self._show("沿圆弧布字", configure, preview=True, fit_preview=True)

    def polar(self):
        selected = self._selection()
        if not selected:
            return

        def configure(dialog, form, guard):
            center = self._point(dialog, form, guard, "阵列中心")
            count = self._integer(form, "位置数（含原件）", 4, 2, 10001)
            sweep = self._line(form, "总角度 (°)", 360)
            rotate = QCheckBox("轮廓随阵列旋转")
            rotate.setChecked(True)
            form.addRow(rotate)
            return lambda _: self.commands.array_polar(
                selected, center(), count.value(), float(sweep.text()), rotate_items=rotate.isChecked(), **guard
            )
        self._show("环形阵列", configure)

    def distribute(self, axis):
        selected = self._selection(3)
        if selected:
            self.window.history(lambda **guard: self.commands.distribute_entities(selected, axis, **guard))

    def distance(self):
        def configure(dialog, form, guard):
            first = self._point(dialog, form, guard, "起点")
            second = self._point(dialog, form, guard, "终点")

            def apply(_preview):
                measurement = self.commands.measure_geometry(guard["document_id"], points_mm=(first(), second()))
                return {"notice": f"两点距离 {measurement['distance_mm']:.6g} mm"}

            return apply
        self._show("两点距离", configure)

    def measure(self):
        selected = list(self.commands.document.selection or self.window.canvas.items_by_id)
        try:
            result = self.commands.measure_geometry(self.commands.document.id, selected)
            area = result["area_mm2"]
            message = f"{result['count']} 个对象 · 总长 {result['length_mm']:.6g} mm"
            if area is not None:
                message += f" · 净面积 {area:.6g} mm²"
            self.window.status.setText(message)
        except WorkbenchError as error:
            self.window.show_error(error)

    def layout_frame(self):
        selected = list(self.commands.document.selection or self.window.canvas.items_by_id)

        def configure(dialog, form, guard):
            minimum = self._point(dialog, form, guard, "左下角")
            maximum = self._point(dialog, form, guard, "右上角", (300, 250))

            def apply(_preview):
                low, high = minimum(), maximum()
                result = self.commands.check_layout_frame(guard["document_id"], selected, low, high)
                self.window.canvas.set_layout_frame(low, high)
                return {"notice": f"已核对 {result['count']} 个对象 · {len(result['outside_entity_ids'])} 个越界"}

            return apply
        self._show("设置并检查工件框", configure)
