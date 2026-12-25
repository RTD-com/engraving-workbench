"""Assemble one explicit paired recipe handoff, without path work."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFormLayout, QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .convex_line_contour_toolpath import MAX_EDGES
from .document import WorkbenchError
from .engraving_recipe import MAX_PAIR_HANDOFF_BYTES, SPLIT_CONVEX_PAIR_KIND, load_pair_json, pair_region_ids
from .engraving_region_panel import _chosen, _fill_picker, _id_text, _picker
from .offline_recipe_fields import TrialRecipeFields, missing_field_label
from .pocket_l_island import MODE as L_ISLAND
from .pocket_l_perimeter import MODE as L_PERIMETER, PAIR_MODE as L_PERIMETER_TWO
from .pocket_mixed_islands import MODE as MIXED_ISLANDS
from .pocket_rectangular_island import MODE as RECTANGLE, PAIR_MODE as RECTANGLE_TWO
from .pocket_u_island import MODE as U_ISLAND
from .relief_finishing_panel import _text

_PREFIX = "engravingPairBuilder"
_TRACE = "on_line"
_REGION_FIRST = "region"
_TRACE_TYPES = {"LINE", "ARC", "POLYLINE"}
_TRACE_LIMIT = 16
_INVENTORY_LIMIT = 100
_REGIONS = {
    RECTANGLE: ("矩形外框与单矩形岛", 1),
    RECTANGLE_TWO: ("矩形外框与双矩形岛", 2),
    L_ISLAND: ("矩形外框与单正交 L 岛", 1),
    U_ISLAND: ("矩形外框与单正交 U 岛", 1),
    L_PERIMETER: ("正交 L 外框与单矩形岛", 1),
    L_PERIMETER_TWO: ("正交 L 外框与双矩形岛", 2),
    MIXED_ISLANDS: ("矩形外框与矩形／正交 L 混合岛", 2),
    SPLIT_CONVEX_PAIR_KIND: ("斜凸原 LINE 外域（无岛）", 0),
}
_MIXED_SHAPES = {"rectangle": "原矩形岛", "orthogonal_l": "原正交 L 岛"}
_TITLES = {_TRACE: "沿线", **{mode: label + "清料" for mode, (label, _) in _REGIONS.items()}}
_STATES = {"blocked": "受阻", "incomplete": "缺项", "ready_for_preview": "可供人工复核"}


def _button(name, text):
    button = QPushButton(text, objectName=_PREFIX + name)
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


class PairRecipeBuilder(QWidget):
    def __init__(self, commands, guard, active, load, inputs_changed):
        super().__init__(objectName=_PREFIX + "Panel")
        self._commands, self._guard, self._active, self._load = commands, guard, active, load
        self._epoch, self._busy, self._ready = 0, False, None
        self._inputs_changed = inputs_changed
        self._choices_loaded = False
        page = QVBoxLayout(self)
        page.addWidget(_text(_PREFIX + "Scope",
            "仅准备一道有向沿线与一道明确选定的清料配方。主动填原对象，不读取画布选区。"
            "两道各自填写毫米、平底刀、同向工件 XY 与毛坯顶面 Z=0；沿线不偏置。进给与转速不填写，保持未知。"))
        scroll = QScrollArea(objectName=_PREFIX + "Scroll", widgetResizable=True)
        content = QWidget()
        fields = QVBoxLayout(content)
        target = QFormLayout()
        fields.addLayout(target)
        self._order = QComboBox(objectName=_PREFIX + "Order")
        self._order.setPlaceholderText("请选择两道顺序")
        self._order.addItem("先沿线，后清料", _TRACE)
        self._order.addItem("先清料，后沿线", _REGION_FIRST)
        self._order.setCurrentIndex(-1)
        target.addRow("配方组合顺序", self._order)
        self._mode = QComboBox(objectName=_PREFIX + "Mode")
        self._mode.setPlaceholderText("请选择原外框与保留岛组合（或无岛）")
        for mode, (label, _) in _REGIONS.items():
            self._mode.addItem(label, mode)
        self._mode.setCurrentIndex(-1)
        target.addRow("清料模式", self._mode)
        self._trace_picker = _picker("TracePicker", (), prefix=_PREFIX)
        self._outer = _picker("Outer", (), prefix=_PREFIX)
        self._island = _picker("Island", (), prefix=_PREFIX)
        self._island2 = _picker("Island2", (), prefix=_PREFIX)
        self._islands = (self._island, self._island2)
        trace_row = QHBoxLayout()
        trace_row.addWidget(self._trace_picker, 1)
        add = _button("TraceAdd", "加入沿线对象")
        trace_row.addWidget(add)
        target.addRow("沿线角色", trace_row)
        self._tracing = QListWidget(objectName=_PREFIX + "TraceList")
        self._tracing.setAccessibleName("按添加顺序列出沿线原对象 ID")
        self._tracing.setMaximumHeight(86)
        target.addRow(f"沿线原 ID（最多 {_TRACE_LIMIT} 个）", self._tracing)
        remove = _button("TraceRemove", "移除选中的原 ID")
        target.addRow(remove)
        target.addRow("口袋外框角色", self._outer)
        target.addRow("保留岛 1 原 ID", self._island)
        target.addRow("保留岛 2 原 ID", self._island2)
        self._edge_count = QComboBox(objectName=_PREFIX + "EdgeCount")
        self._edge_count.setAccessibleName("清料闭环原线数量")
        self._edge_count.setPlaceholderText("请选择原 LINE 数量")
        for count in range(3, MAX_EDGES + 1):
            self._edge_count.addItem(str(count), count)
        self._edge_count.setCurrentIndex(-1)
        target.addRow("清料闭环原线数量", self._edge_count)
        self._edge_rows = []
        for index in range(1, MAX_EDGES + 1):
            picker = _picker(f"Edge{index}", (), prefix=_PREFIX)
            picker.setAccessibleName(f"第 {index} 条外域原 LINE")
            direction = QComboBox(objectName=f"{_PREFIX}Reverse{index}")
            direction.setAccessibleName(f"第 {index} 条原 LINE 的方向")
            direction.setPlaceholderText("请选择方向")
            direction.addItem("沿原方向", False)
            direction.addItem("反向", True)
            direction.setCurrentIndex(-1)
            row = QHBoxLayout()
            row.addWidget(picker, 1)
            row.addWidget(direction)
            target.addRow(f"口袋原边 {index}", row)
            self._edge_rows.append((row, picker, direction))
        self._target_form = target
        for widget, label in ((self._order, "配方组合顺序"), (self._mode, "清料模式"),
                              (self._trace_picker, "沿线原对象"), (self._outer, "口袋外框原对象"),
                              (self._island, "第一个原保留岛"), (self._island2, "第二个原保留岛")):
            widget.setAccessibleName(label)
        self._mode_note = _text(_PREFIX + "ModeNote")
        fields.addWidget(self._mode_note)
        self._inventory_note = _text(_PREFIX + "Inventory")
        fields.addWidget(self._inventory_note)
        self._parameters = QTabWidget(objectName=_PREFIX + "ParameterTabs")
        for key, trace in (("Trace", True), ("Region", False)):
            form_view = QWidget()
            form = QFormLayout(form_view)
            inputs = TrialRecipeFields(form, _PREFIX + key, trace=trace)
            inputs.connect_changed(self._changed)
            if trace:
                self._trace_recipe = inputs
            else:
                self._region_recipe = inputs
            self._parameters.addTab(form_view, "沿线参数" if trace else "清料参数")
        fields.addWidget(self._parameters)
        scroll.setWidget(content)
        page.addWidget(scroll, 1)
        self._status = _text(_PREFIX + "Status")
        page.addWidget(self._status)
        self._report = QPlainTextEdit(objectName=_PREFIX + "Report", readOnly=True)
        self._report.setAccessibleName("依次说明两道配方的阻塞原因及缺项")
        self._report.setMaximumHeight(130)
        self._report.hide()
        page.addWidget(self._report)
        actions = QHBoxLayout()
        self._prepare = _button("Prepare", "准备两道交接")
        self._copy = _button("Copy", "复制已准备的交接")
        self._use = _button("Use", "载入交接（替换原文本）")
        for button in (self._prepare, self._copy, self._use):
            actions.addWidget(button)
        actions.addStretch()
        page.addLayout(actions)
        add.clicked.connect(self._add_trace)
        remove.clicked.connect(self._remove_trace)
        self._prepare.clicked.connect(self._prepare_checked)
        self._copy.clicked.connect(self._copy_checked)
        self._use.clicked.connect(self._use_checked)
        self._order.currentIndexChanged.connect(self._changed)
        self._mode.currentIndexChanged.connect(self._change_mode)
        self._edge_count.currentIndexChanged.connect(self._change_edge_count)
        for picker in (self._trace_picker, self._outer, *self._islands, *(p for _, p, _ in self._edge_rows)):
            picker.editTextChanged.connect(self._changed)
            picker.currentIndexChanged.connect(self._changed)
        for _, _, direction in self._edge_rows:
            direction.currentIndexChanged.connect(self._changed)
        self._change_mode()

    def _changed(self, *_):
        self.invalidate()
        self._inputs_changed()

    def _clear_edge(self, picker, direction):
        with QSignalBlocker(picker), QSignalBlocker(direction):
            picker.setCurrentIndex(-1)
            picker.clearEditText()
            direction.setCurrentIndex(-1)

    def _show_edge_rows(self):
        count = (self._edge_count.currentData() or 0) if self._mode.currentData() == SPLIT_CONVEX_PAIR_KIND else 0
        for index, (row, picker, direction) in enumerate(self._edge_rows):
            enabled = index < count
            self._target_form.setRowVisible(row, enabled)
            picker.setEnabled(enabled)
            direction.setEnabled(enabled)
            if not enabled:
                self._clear_edge(picker, direction)

    def _change_edge_count(self, *_):
        self._changed()
        self._show_edge_rows()

    def _change_mode(self, *_):
        self._changed()
        mode = self._mode.currentData()
        label, count = _REGIONS.get(mode, ("", 0))
        split = mode == SPLIT_CONVEX_PAIR_KIND
        with QSignalBlocker(self._edge_count):
            self._edge_count.setCurrentIndex(-1)
        self._target_form.setRowVisible(self._edge_count, split)
        self._edge_count.setEnabled(split)
        self._show_edge_rows()
        for picker in (self._outer, *self._islands):
            with QSignalBlocker(picker):
                picker.setCurrentIndex(-1)
                picker.clearEditText()
        self._region_recipe.clear()
        for picker in (self._outer, self._island):
            self._target_form.setRowVisible(picker, not split)
            picker.setEnabled(count > 0)
        self._target_form.setRowVisible(self._island2, count == 2)
        self._island2.setEnabled(count == 2)
        self._parameters.setTabEnabled(1, mode in _REGIONS)
        if split:
            reason = ("以下原 LINE 逐行明确声明为口袋原边；须按闭环顺序逐件选方向、保留原端点。"
                      "不接受保留岛，不从原图选区推定或拼接。")
        elif mode == MIXED_ISLANDS:
            reason = "请按第 1、2 项明确指定一个原矩形岛和一个原正交 L 岛，任一顺序均可；交接不会重排。"
        else:
            reason = ("请按第 1、2 项明确指定两个保留岛，交接保留这个顺序。" if count == 2 else
                      "请明确指定一个保留岛。" if count == 1 else "请先明确选择清料模式。")
        self._mode_note.setText((f"{label}。" if label else "") + reason +
                               "更换模式会清空外框、所有岛、原线顺序和清料参数及其离线声明；沿线不变。")

    def _current(self):
        return isValid(self) and self._active(self)

    def sync(self):
        if not isValid(self):
            return
        enabled = self._current() and not self._busy
        self._prepare.setEnabled(enabled)
        self._copy.setEnabled(enabled and self._ready is not None)
        self._use.setEnabled(enabled and self._ready is not None)

    def invalidate(self, *_):
        self._epoch += 1
        self._ready = None
        if isValid(self):
            self._status.clear()
            self._report.clear()
            self._report.hide()
            self._copy.setEnabled(False)
            self._use.setEnabled(False)

    def retire(self):
        self.invalidate()
        if isValid(self):
            self._prepare.setEnabled(False)
            self._status.setText("当前工程、修订或选区已变化。请关闭并重新打开此命令。")

    def enter(self):
        if not self._current() or self._choices_loaded:
            self.sync()
            return
        ticket = self._epoch
        try:
            inventory = self._commands.list_entities(**self._guard, limit=_INVENTORY_LIMIT)
            if ticket != self._epoch or not self._current():
                return
            layers = self._commands.list_layers(self._guard["document_id"])
            if ticket != self._epoch or not self._current():
                return
            if any(row.get("document_id") != self._guard["document_id"]
                   or row.get("revision") != self._guard["expected_revision"] for row in (inventory, layers)):
                raise WorkbenchError("STALE_DOCUMENT", "原对象候选不属于当前工程修订。")
        except WorkbenchError as error:
            if ticket == self._epoch and self._current():
                self._inventory_note.setText(f"候选列表未就绪 [{error.code}]：{error} 可手填完整原 ID。")
                self.sync()
            return
        allowed = {layer["name"].casefold() for layer in layers["layers"]
                   if not (layer["off"] or layer["frozen"] or layer["locked"])}
        sources = [row for row in inventory["entities"] if row["layer"].casefold() in allowed]
        for picker in (self._trace_picker, self._outer, *self._islands):
            types = _TRACE_TYPES if picker is self._trace_picker else {"POLYLINE"}
            with QSignalBlocker(picker):
                _fill_picker(picker, (row for row in sources if row["type"] in types))
        for _, picker, _ in self._edge_rows:
            with QSignalBlocker(picker):
                _fill_picker(picker, (row for row in sources if row["type"] == "LINE"))
        self._choices_loaded = True
        self._inventory_note.setText(
            "列表只列可选图层的图纸前 100 个对象；其余可填完整 ID。" if inventory["next_offset"] is not None else
            "列表仅列可选图层的候选；仍需核对对象类型、原角色与外框/岛关系。")
        self.sync()

    def _trace_ids(self):
        return [self._tracing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self._tracing.count())]

    def _add_trace(self):
        if not self._current() or self._busy:
            return
        self.invalidate()
        key = _chosen(self._trace_picker)
        if not key or len(key) > 128 or self._tracing.count() >= _TRACE_LIMIT or key in self._trace_ids():
            self._status.setText(f"未添加：请指定完整且不同的原对象 ID；最多 {_TRACE_LIMIT} 个沿线对象。")
            return
        item = QListWidgetItem(_id_text(key))
        item.setData(Qt.ItemDataRole.UserRole, key)
        self._tracing.addItem(item)
        self._trace_picker.setCurrentIndex(-1)
        self._trace_picker.clearEditText()

    def _remove_trace(self):
        if not self._current() or self._busy:
            return
        index = self._tracing.currentRow()
        if index >= 0:
            self._changed()
            self._tracing.takeItem(index)

    def _prepare_checked(self):
        if not self._current() or self._busy:
            return
        self.invalidate()
        first, mode = self._order.currentData(), self._mode.currentData()
        count = _REGIONS.get(mode, ("", 0))[1]
        tracing = self._trace_ids()
        outer = None
        islands, edges = [], []
        required = [(first in (_TRACE, _REGION_FIRST), "配方组合顺序"), (mode in _REGIONS, "清料模式"),
                    (tracing, "至少一个沿线原 ID")]
        if mode == SPLIT_CONVEX_PAIR_KIND:
            edge_count = self._edge_count.currentData()
            required.append((edge_count, "口袋原线数量"))
            for index, (_, picker, direction) in enumerate(self._edge_rows[:edge_count or 0], 1):
                key, reverse = _chosen(picker), direction.currentData()
                required.extend(((key, f"口袋原边 {index} ID"), (type(reverse) is bool, f"口袋原边 {index} 方向")))
                edges.append({"entity_id": key, "reverse": reverse})
        else:
            outer = _chosen(self._outer)
            islands = [_chosen(picker) for picker in self._islands[:count]]
            required.append((outer, "外框原 ID"))
            required.extend((key, f"保留岛 {i} 原 ID") for i, key in enumerate(islands, 1))
        missing = [label for value, label in required if not value]
        if missing:
            self._status.setText("交接未齐全：" + "、".join(missing) + "。未计算刀路。")
            return
        region_ids = [edge["entity_id"] for edge in edges] if edges else [outer, *islands]
        keys = region_ids + tracing
        if len(keys) != len(set(keys)) or any(len(key) > 128 for key in keys):
            self._status.setText("交接受阻：同一原对象不能重复或同时承担沿线、外框或保留岛角色。未计算刀路。")
            return
        self._busy = True
        ticket = self._epoch
        self.sync()
        try:
            for key in tracing:
                source = self._commands.get_entity(self._guard["document_id"], key)
                if (source["type"] not in _TRACE_TYPES
                        or (source["type"] == "POLYLINE" and source["closed"] is not False)):
                    raise ValueError(f"沿线对象 {_id_text(key)} 须为原直线、真圆弧或开放直弧多段线。")
            assignments = [{"entity_id": key, "role": "pocket"} for key in ([outer] if outer else region_ids)] + [
                           *({"entity_id": key, "role": "island"} for key in islands),
                           *({"entity_id": key, "role": "on_line"} for key in tracing)]
            recipes = {}
            for kind, inputs in ((_TRACE, self._trace_recipe), (mode, self._region_recipe)):
                try:
                    recipes[kind] = inputs.recipe(kind, entity_ids=tracing)
                except ValueError as error:
                    raise ValueError(f"{_TITLES[kind]}：{error}") from None
            if mode == SPLIT_CONVEX_PAIR_KIND:
                selector = {"edges": edges}
            else:
                selector = {"pocket_id": outer, **({"island_ids": islands} if count == 2 else {"island_id": islands[0]})}
            operations = [{"kind": _TRACE, "recipe": recipes[_TRACE]},
                          {"kind": mode, "recipe": recipes[mode], **selector}]
            if first == _REGION_FIRST:
                operations.reverse()
            if ticket != self._epoch or not self._current():
                return
            result = self._commands.prepare_engraving_recipe_pair(assignments, operations, **self._guard)
            if ticket != self._epoch or not self._current():
                return
            self._receive(result, assignments, operations)
        except (ValueError, WorkbenchError) as error:
            if ticket == self._epoch and self._current():
                code = f" [{error.code}]" if isinstance(error, WorkbenchError) else ""
                self._status.setText(f"交接受阻{code}：{error} 未计算刀路。")
        finally:
            self._busy = False
            self.sync()

    def _receive(self, result, assignments, operations):
        state, rows = result["status"], result["operations"]
        if (result.get("scope") != "offline_engraving_recipe_pair_handoff"
                or result.get("document_id") != self._guard["document_id"]
                or result.get("revision") != self._guard["expected_revision"]
                or [row["kind"] for row in rows] != [row["kind"] for row in operations]
                or any(result.get(key) is not False for key in ("toolpath_generated", "writes_files", "machine_ready"))):
            raise WorkbenchError("PREVIEW_MISMATCH", "交接不是当前工程、顺序的未试算结果。")
        handoff_text = handoff = None
        if state == "ready_for_preview":
            handoff_text = result["handoff_json"]
            handoff = load_pair_json(handoff_text, max_bytes=MAX_PAIR_HANDOFF_BYTES)
            if (type(handoff) is not dict or handoff != result["handoff"] or handoff.get("assignments") != assignments
                    or [{key: value for key, value in row.items() if key not in {"region_hash", "recipe_hash"}}
                        for row in handoff["operations"]] != operations
                    or any(handoff.get(key) != value for key, value in self._guard.items())
                    or any(row["status"] != "ready_for_preview" for row in rows)):
                raise WorkbenchError("PREVIEW_MISMATCH", "已准备的交接与表单指定的原对象或离线参数不符。")
        lines = []
        for i, (row, request) in enumerate(zip(rows, operations, strict=True), 1):
            detail = [f"第 {i} 道（{_TITLES[row['kind']]}）：{_STATES[row['status']]}。"]
            if row["status"] == "ready_for_preview":
                if row["kind"] == _TRACE:
                    expected = request["recipe"]["entity_ids"]
                elif row["kind"] == SPLIT_CONVEX_PAIR_KIND:
                    expected = [edge["entity_id"] for edge in request["edges"]]
                    detail.append("以下口袋原边已保留原端点、原顺序和方向；无保留岛。")
                    detail.extend(f"原边 {index} · {_id_text(edge['entity_id'])} · "
                                  + ("反向" if edge["reverse"] else "沿原方向")
                                  for index, edge in enumerate(request["edges"], 1))
                else:
                    outer, islands = pair_region_ids(request)
                    expected = [outer, *islands]
                    labels = [""] * len(islands)
                    if row["kind"] == MIXED_ISLANDS:
                        source = row.get("mixed_island_source")
                        if (type(source) is not dict or source.keys() != {"region_hash", "islands"}
                                or type(source["islands"]) is not list or len(source["islands"]) != len(islands)
                                or any(type(item) is not dict or item.keys() != {"entity_id", "shape"}
                                       or type(item["shape"]) is not str for item in source["islands"])
                                or [item["entity_id"] for item in source["islands"]] != islands
                                or {item["shape"] for item in source["islands"]} != _MIXED_SHAPES.keys()
                                or row["operation_index"] != i-1
                                or handoff is not None and source["region_hash"] != handoff["operations"][i-1]["region_hash"]):
                            raise WorkbenchError("PREVIEW_MISMATCH", "未取得与当前区域摘要及岛序相符的两种原岛形状。")
                        labels = [f"（{_MIXED_SHAPES[item['shape']]}）" for item in source["islands"]]
                    detail.append(f"外框原 ID {_id_text(outer)}；" + "；".join(
                        f"保留岛 {index} 原 ID {_id_text(key)}{label}"
                        for index, (key, label) in enumerate(zip(islands, labels, strict=True), 1)) + "。")
                if row.get("entity_ids") != expected:
                    raise WorkbenchError("PREVIEW_MISMATCH", "原对象核对结果不属于本次表单指定的 ID 顺序。")
            if row["missing_fields"]:
                detail.append("缺少：" + "、".join(dict.fromkeys(map(missing_field_label, row["missing_fields"]))) + "。")
            detail.extend(f"[{issue['code']}] {issue['message']}" for issue in row["issues"])
            lines.extend(detail)
        self._report.setPlainText("\n".join(lines))
        self._report.show()
        if state == "ready_for_preview":
            self._ready = handoff_text
            self._status.setText("两道交接已准备，尚未计算刀路。可复制或载入；载入后仍要另点核对和试算。")
        elif state == "blocked":
            self._status.setText("交接受阻，无可载入的部分结果。未计算刀路。")
        else:
            self._status.setText("两道交接尚有缺项，填写后请重新准备。未计算刀路。")

    def _copy_checked(self):
        if not self._current() or self._busy or self._ready is None:
            return
        text, ticket = self._ready, self._epoch
        clipboard = QApplication.clipboard()
        if ticket == self._epoch and self._current():
            if clipboard is None:
                self._status.setText("未复制：剪贴板不可用；仍可明确载入交接。")
            else:
                clipboard.setText(text)
                if ticket == self._epoch and self._current():
                    self._status.setText("已复制两道交接参数，不包含刀路或设备输出。")

    def _use_checked(self):
        if self._current() and not self._busy and self._ready is not None:
            self._load(self._ready)
