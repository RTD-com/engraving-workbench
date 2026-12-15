"""Manually assemble one trace and one rectangular-island handoff, without path work."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFormLayout, QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .document import WorkbenchError
from .engraving_recipe import MAX_PAIR_HANDOFF_BYTES, load_pair_json
from .engraving_region_panel import _chosen, _fill_picker, _id_text, _picker
from .offline_recipe_fields import TrialRecipeFields, missing_field_label
from .pocket_rectangular_island import MODE
from .relief_finishing_panel import _text

_PREFIX = "engravingPairBuilder"
_TRACE = "on_line"
_TRACE_TYPES = {"LINE", "ARC", "POLYLINE"}
_TRACE_LIMIT = 16
_INVENTORY_LIMIT = 100
_TITLES = {_TRACE: "沿线", MODE: "矩形外框与单矩形岛清料"}
_STATES = {"blocked": "受阻", "incomplete": "缺项", "ready_for_preview": "可供人工复核"}


def _button(name, text):
    button = QPushButton(text, objectName=_PREFIX + name)
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


class PairRecipeBuilder(QWidget):
    def __init__(self, commands, guard, active, load):
        super().__init__(objectName=_PREFIX + "Panel")
        self._commands, self._guard, self._active, self._load = commands, guard, active, load
        self._epoch, self._busy, self._ready = 0, False, None
        self._choices_loaded = False
        page = QVBoxLayout(self)
        page.addWidget(_text(_PREFIX + "Scope",
            "仅准备一道有向沿线与一道矩形外框内的单矩形岛清料。按角色主动选原对象，不读取画布选区。"
            "两道各自填写毫米、平底刀、同向工件 XY 与毛坯顶面 Z=0；沿线不偏置。进给与转速不填写，保持未知。"))
        scroll = QScrollArea(widgetResizable=True)
        content = QWidget()
        fields = QVBoxLayout(content)
        target = QFormLayout()
        fields.addLayout(target)
        self._order = QComboBox(objectName=_PREFIX + "Order")
        self._order.setPlaceholderText("请选择两道顺序（不会预选模式）")
        self._order.addItem("先沿线，后矩形外框与单矩形岛清料", _TRACE)
        self._order.addItem("先矩形外框与单矩形岛清料，后沿线", MODE)
        self._order.setCurrentIndex(-1)
        target.addRow("配方组合顺序", self._order)
        self._trace_picker = _picker("TracePicker", (), prefix=_PREFIX)
        self._outer = _picker("Outer", (), prefix=_PREFIX)
        self._island = _picker("Island", (), prefix=_PREFIX)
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
        target.addRow("保留岛角色", self._island)
        for widget, label in ((self._order, "配方组合顺序"), (self._trace_picker, "沿线原对象"),
                              (self._outer, "口袋外框原对象"), (self._island, "保留岛原对象")):
            widget.setAccessibleName(label)
        self._inventory_note = _text(_PREFIX + "Inventory")
        fields.addWidget(self._inventory_note)
        parameters = QTabWidget(objectName=_PREFIX + "ParameterTabs")
        self._recipes = {}
        for mode in (_TRACE, MODE):
            form_view = QWidget()
            form = QFormLayout(form_view)
            prefix = _PREFIX + ("Trace" if mode == _TRACE else "Region")
            self._recipes[mode] = TrialRecipeFields(form, prefix, trace=mode == _TRACE)
            self._recipes[mode].connect_changed(self.invalidate)
            parameters.addTab(form_view, _TITLES[mode] + "参数")
        fields.addWidget(parameters)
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
        self._order.currentIndexChanged.connect(self.invalidate)
        for picker in (self._trace_picker, self._outer, self._island):
            picker.editTextChanged.connect(self.invalidate)
            picker.currentIndexChanged.connect(self.invalidate)
        self.invalidate()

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
        for picker, types in ((self._trace_picker, _TRACE_TYPES), (self._outer, {"POLYLINE"}),
                              (self._island, {"POLYLINE"})):
            with QSignalBlocker(picker):
                _fill_picker(picker, (row for row in sources if row["type"] in types))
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
            self.invalidate()
            self._tracing.takeItem(index)

    def _prepare_checked(self):
        if not self._current() or self._busy:
            return
        self.invalidate()
        first = self._order.currentData()
        outer, island, tracing = _chosen(self._outer), _chosen(self._island), self._trace_ids()
        missing = [label for value, label in ((first in _TITLES, "配方组合顺序"), (tracing, "至少一个沿线原 ID"),
                                              (outer, "外框原 ID"), (island, "保留岛原 ID")) if not value]
        if missing:
            self._status.setText("交接未齐全：" + "、".join(missing) + "。未计算刀路。")
            return
        keys = [outer, island, *tracing]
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
            assignments = [{"entity_id": outer, "role": "pocket"}, {"entity_id": island, "role": "island"},
                           *({"entity_id": key, "role": "on_line"} for key in tracing)]
            recipes = {}
            for mode in (_TRACE, MODE):
                try:
                    recipes[mode] = self._recipes[mode].recipe(mode, entity_ids=tracing)
                except ValueError as error:
                    raise ValueError(f"{_TITLES[mode]}：{error}") from None
            operations = [{"kind": _TRACE, "recipe": recipes[_TRACE]},
                          {"kind": MODE, "pocket_id": outer, "island_id": island, "recipe": recipes[MODE]}]
            if first == MODE:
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
        handoff_text = None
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
        for i, row in enumerate(rows, 1):
            detail = [f"第 {i} 道（{_TITLES[row['kind']]}）：{_STATES[row['status']]}。"]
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
