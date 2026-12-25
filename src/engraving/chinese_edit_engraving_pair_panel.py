"""Current S30 receipt, independent S18 review and explicit v19 desktop confirmation."""

import json

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import chinese_edit_engraving_pair as link, selection_candidates, split_convex_recipe_pair_plan
from .convex_line_contour_toolpath import MAX_EDGES
from .document import WorkbenchError
from .engraving_recipe import SPLIT_CONVEX_PAIR_KIND
from .engraving_recipe_pair_panel import PAGE_SIZE, _NAMES, _PairReview, _button, _checked_pair_page
from .engraving_recipe_pair_preset import project_plan_name
from .engraving_region_panel import _chosen, _id_text, _picker
from .offline_recipe_fields import TrialRecipeFields, missing_field_label
from .relief_finishing_panel import _text

PREFIX = "chineseTaskEngraving"
TAB_TITLE = "4. 双道离线复核"
_TRACE = "on_line"
_STATES = {"ready_for_preview": "可另行试算", "incomplete": "缺项", "blocked": "受阻"}
_LIMIT = 16
_BINDINGS = ("result_id", "result_hash", "document_id", "revision", "selection_epoch")
_HANDOFF_FLAGS = ("toolpath_generated", "machine_ready", "writes_files", "supports_save", "supports_export")


def _choices(suffix, prompt, rows):
    box = QComboBox(objectName=PREFIX + suffix)
    box.setPlaceholderText(prompt)
    for title, data in rows:
        box.addItem(title, data)
    box.setCurrentIndex(-1)
    return box


def _source_picker(suffix, accessible):
    box = _picker(suffix, (), prefix=PREFIX)
    box.setAccessibleName(accessible)
    box.lineEdit().setPlaceholderText("选择结果行，或手填其它原对象完整 ID")
    return box


def _selected_ref(picker):
    value = _chosen(picker)
    if type(value) is dict:
        return value
    if selection_candidates.valid_id(value):
        return {"entity_id": value}
    return None


class ChineseEngravingPairPanel(QWidget):
    def __init__(self, commands, is_active, report_stored):
        super().__init__(objectName=PREFIX + "Panel")
        self._commands, self._is_active, self._report_stored = commands, is_active, report_stored
        self._receipt = None
        self._epoch = 0
        self._running = False
        self._handoff = self._frozen = self._first_page = self._store_ticket = None
        self._name_epoch = self._view_epoch = 0

        layout = QVBoxLayout(self)
        layout.addWidget(_text(PREFIX + "Scope",
            "本次中文编辑定稿 → 有向沿线 + 斜凸原 LINE 无岛清料。至少选一条实际变化的结果行。"
            "两道独立声明平底刀、毫米、工件原点与毛坯顶面 Z=0。仅离线复核，不生成道间动作，不会自动保存或输出；进给与转速未知。"))
        self.receipt_text = _text(PREFIX + "Receipt")
        layout.addWidget(self.receipt_text)
        self.views = QTabWidget(objectName=PREFIX + "Views")
        layout.addWidget(self.views, 1)

        entry = QWidget()
        content = QVBoxLayout(entry)
        form = QFormLayout()
        content.addLayout(form)
        self.order = _choices("Order", "明确指定两道顺序", (("先沿线，后清料", _TRACE),
                                                      ("先清料，后沿线", SPLIT_CONVEX_PAIR_KIND)))
        form.addRow("复核道序", self.order)
        self.trace_picker = _source_picker("TracePicker", "沿线来源")
        add = _button("TraceAdd", "按顺序加入沿线来源", prefix=PREFIX)
        trace_entry = QHBoxLayout()
        trace_entry.addWidget(self.trace_picker, 1)
        trace_entry.addWidget(add)
        form.addRow("沿线来源", trace_entry)
        self.tracing = QListWidget(objectName=PREFIX + "TraceList")
        self.tracing.setAccessibleName("按添加顺序列出的沿线结果行或补充 ID")
        self.tracing.setMaximumHeight(77)
        form.addRow(f"沿线顺序（最多 {_LIMIT} 个）", self.tracing)
        remove = _button("TraceRemove", "移除选中的沿线来源", prefix=PREFIX)
        form.addRow(remove)
        self.edge_count = _choices("EdgeCount", "明确指定原 LINE 数量", ((str(i), i) for i in range(3, MAX_EDGES + 1)))
        form.addRow("斜凸闭环原线数", self.edge_count)
        self.edges = []
        for i in range(1, MAX_EDGES + 1):
            picker = _source_picker(f"Edge{i}", f"第 {i} 条清料原 LINE 来源")
            direction = _choices(f"Reverse{i}", "明确方向", (("沿原方向", False), ("反向", True)))
            direction.setAccessibleName(f"第 {i} 条清料原 LINE 方向")
            edge = QHBoxLayout()
            edge.addWidget(picker, 1)
            edge.addWidget(direction)
            form.addRow(f"清料原线 {i}", edge)
            self.edges.append((edge, picker, direction))
            picker.editTextChanged.connect(self.invalidate)
            picker.currentIndexChanged.connect(self.invalidate)
            direction.currentIndexChanged.connect(self.invalidate)
        self.form = form
        recipes = QTabWidget(objectName=PREFIX + "Recipes")
        self.recipes = {}
        for kind, section, caption in ((_TRACE, "Trace", "沿线工艺"),
                                        (SPLIT_CONVEX_PAIR_KIND, "Region", "清料工艺")):
            widget = QWidget()
            recipe = TrialRecipeFields(QFormLayout(widget), PREFIX + section, trace=kind == _TRACE)
            recipe.connect_changed(self.invalidate)
            self.recipes[kind] = recipe
            recipes.addTab(widget, caption)
        content.addWidget(recipes)
        scroll = QScrollArea(objectName=PREFIX + "Scroll", widgetResizable=True)
        scroll.setWidget(entry)
        self.views.addTab(scroll, "明确来源和工艺")

        self.report = QPlainTextEdit(objectName=PREFIX + "Report", readOnly=True)
        self.report.setAccessibleName("配方核对结果：每道实际来源、角色及缺项")
        self.views.addTab(self.report, "配方核对")
        self.review = _PairReview(self._review_current, self._page, prefix=PREFIX,
                                  digest_key="review_hash", digest_label="当前 S30 双道复核摘要")
        self.views.addTab(self.review, "真实动作")
        self.store_page = QWidget(objectName=PREFIX + "StorePage")
        store = QVBoxLayout(self.store_page)
        self.store_context = _text(PREFIX + "StoreContext")
        store.addWidget(self.store_context)
        form = QFormLayout()
        self.store_name = QLineEdit(objectName=PREFIX + "StoreName")
        self.store_name.setAccessibleName("已核两道离线方案名称")
        self.store_name.setPlaceholderText("输入新的已核方案名称")
        form.addRow("方案名称", self.store_name)
        store.addLayout(form)
        store_buttons = QHBoxLayout()
        self.store_confirm = _button("StoreConfirm", "明确确认存入工程内存", prefix=PREFIX)
        self.store_cancel = _button("StoreCancel", "取消存入", prefix=PREFIX)
        store_buttons.addWidget(self.store_confirm)
        store_buttons.addWidget(self.store_cancel)
        store_buttons.addStretch()
        store.addLayout(store_buttons)
        store.addStretch()
        self._store_tab = self.views.addTab(self.store_page, "存入工程")
        self.views.setTabEnabled(self._store_tab, False)

        self.status = _text(PREFIX + "Status")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.prepare = _button("Prepare", "核对两道配方（不计算）", prefix=PREFIX)
        self.calculate = _button("Calculate", "另行试算完整两道", prefix=PREFIX)
        self.cancel = _button("Cancel", "清除本次复核", prefix=PREFIX)
        self.store_stage = _button("StoreStage", "准备存入 v19 工程…", prefix=PREFIX)
        for button in (self.prepare, self.calculate, self.cancel, self.store_stage):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        add.clicked.connect(self._add_trace)
        remove.clicked.connect(self._remove_trace)
        self.order.currentIndexChanged.connect(self.invalidate)
        self.edge_count.currentIndexChanged.connect(self._show_edges)
        self.trace_picker.editTextChanged.connect(self.invalidate)
        self.trace_picker.currentIndexChanged.connect(self.invalidate)
        self.prepare.clicked.connect(self._prepare)
        self.calculate.clicked.connect(self._calculate)
        self.cancel.clicked.connect(self.invalidate)
        self.store_stage.clicked.connect(self._stage_store)
        self.store_name.textChanged.connect(self._store_name_changed)
        self.store_confirm.clicked.connect(self._confirm_store)
        self.store_cancel.clicked.connect(self._cancel_store)
        self.views.currentChanged.connect(self._view_changed)
        self._show_edges()

    @staticmethod
    def eligible(row):
        return (row is not None and row.get("status") == "applied" and row.get("changed") is True
                and row.get("readback_status") == "current" and bool(row.get("affected_entity_ids")))

    def sync(self, row):
        old, new = (tuple(item[k] for k in _BINDINGS) if item is not None else None for item in (self._receipt, row))
        if old != new:
            self._receipt = row
            self.invalidate()
            self.tracing.clear()
            for box in (self.order, self.edge_count):
                with QSignalBlocker(box):
                    box.setCurrentIndex(-1)
            for fields in self.recipes.values():
                fields.clear()
            for picker, allowed in ((self.trace_picker, {"LINE", "ARC", "POLYLINE"}),
                                    *((picker, {"LINE"}) for _, picker, _ in self.edges)):
                with QSignalBlocker(picker):
                    picker.clear()
                    if row is not None:
                        for i, entity in enumerate(row["entities"]):
                            geom, key = entity["geometry"], entity["entity_id"]
                            if geom["type"] not in allowed or geom.get("closed") is True:
                                continue
                            label = "实际变化" if key in row["affected_entity_ids"] else "未变化"
                            picker.addItem(f"结果第 {i+1} 行 · {label} · {geom['type']} · {_id_text(key)}",
                                           {"result_entity_index": i})
                    self._clear_combo(picker)
            self._show_edges()
            self.receipt_text.setText("" if row is None else
                f"当前定稿修订 {row['revision']}，实际变化 {len(row['affected_entity_ids'])} 个对象。"
                "结果行不用手抄 ID；只有本收据之外的补充原对象手填 ID。道内顺序由下方声明。")
        self._update()

    @staticmethod
    def _clear_combo(box):
        with QSignalBlocker(box):
            box.setCurrentIndex(-1)
            if box.isEditable():
                box.clearEditText()

    def _active(self):
        return isValid(self) and self._receipt is not None and self._is_active()

    def _update(self):
        active = self._active() and not self._running
        self.prepare.setEnabled(active)
        self.calculate.setEnabled(active and self._handoff is not None)
        self.cancel.setEnabled(active and (self._handoff is not None or self.views.isTabEnabled(1)
                                           or self.views.isTabEnabled(2)))
        self.store_stage.setEnabled(active and self._frozen is not None and self.review.snapshot is not None
                                    and self.views.currentWidget() is self.review)
        staged = self._store_ticket is not None and self.views.currentWidget() is self.store_page
        self.store_confirm.setEnabled(active and staged and bool(self.store_name.text()))
        self.store_cancel.setEnabled(staged and self._active())

    def _clear_actions(self):
        self._clear_store()
        self._frozen = self._first_page = None
        self.review.clear()
        self.views.setTabEnabled(2, False)

    def invalidate(self, *_):
        self._epoch += 1
        self._handoff = None
        self._clear_actions()
        self.report.clear()
        self.views.setCurrentIndex(0)
        self.views.setTabEnabled(1, False)
        self.status.clear()
        self._update()

    def _show_edges(self, *_):
        for i, (layout, picker, direction) in enumerate(self.edges):
            visible = i < (self.edge_count.currentData() or 0)
            self.form.setRowVisible(layout, visible)
            if not visible:
                self._clear_combo(picker)
                self._clear_combo(direction)
        self.invalidate()

    def _add_trace(self):
        if not self._active() or self._running:
            return
        ref = _selected_ref(self.trace_picker)
        self.invalidate()
        if ref is None or self.tracing.count() >= _LIMIT or ref in self._trace_refs():
            self.status.setText(f"请明确加入不同的结果行或补充原 ID，最多 {_LIMIT} 个沿线来源。")
            return
        item = QListWidgetItem(self.trace_picker.currentText() if "result_entity_index" in ref else _id_text(ref["entity_id"]))
        item.setData(Qt.ItemDataRole.UserRole, ref)
        self.tracing.addItem(item)
        self._clear_combo(self.trace_picker)

    def _remove_trace(self):
        if self._active() and not self._running and self.tracing.currentRow() >= 0:
            self.tracing.takeItem(self.tracing.currentRow())
            self.invalidate()

    def _trace_refs(self):
        return [self.tracing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.tracing.count())]

    def _inputs(self):
        row = self._receipt
        first, edge_count, traces = self.order.currentData(), self.edge_count.currentData(), self._trace_refs()
        if first is None or edge_count is None or not traces:
            raise ValueError("请明确道序、清料原线数和至少一个沿线来源。")
        edges = []
        for i, (_, picker, direction) in enumerate(self.edges[:edge_count], 1):
            ref, reverse = _selected_ref(picker), direction.currentData()
            if ref is None or type(reverse) is not bool:
                raise ValueError(f"请明确第 {i} 条清料原线的来源及方向。")
            edges.append(ref | {"reverse": reverse})
        args = {key: row[key] for key in _BINDINGS[:3]}
        args.update(expected_revision=row["revision"], expected_selection_epoch=row["selection_epoch"])
        trace_recipe = self.recipes[_TRACE].recipe(_TRACE)
        del trace_recipe["entity_ids"]
        region_recipe = self.recipes[SPLIT_CONVEX_PAIR_KIND].recipe(SPLIT_CONVEX_PAIR_KIND)
        lanes = [{"kind": _TRACE, "sources": traces, "recipe": trace_recipe},
                 {"kind": SPLIT_CONVEX_PAIR_KIND, "edges": edges, "recipe": region_recipe}]
        if first != _TRACE:
            lanes.reverse()
        return args | {"spec": {"operations": lanes}}

    def _still(self, mark):
        if not isValid(self) or mark != self._epoch:
            return False
        if self._active():
            return True
        self.invalidate()  # Even a receipt-only change can happen without a native document refresh.
        return False

    def _prepare(self):
        if not self._active() or self._running:
            return
        self.invalidate()
        mark = self._epoch
        self._running = True
        self._update()
        try:
            args = self._inputs()
            result = self._commands.prepare_chinese_edit_engraving_pair(**args)
            if not self._still(mark):
                return
            status, operations = self._checked_handoff(result, args["spec"]["operations"])
            lines = [_STATES[status] + "。尚未计算刀路。", ""]
            for n, lane in enumerate(operations, 1):
                lines.append(f"第 {n} 道 · {_NAMES[lane['kind']]} · {_STATES[lane['status']]}")
                for source in lane["sources"]:
                    index = source["result_entity_index"]
                    label = f"结果第 {index+1} 行" if index is not None else "补充原 ID"
                    changed = " · 实际变化" if source["changed_in_result"] else ""
                    orientation = (" · 反向" if source["reverse"] else " · 沿原方向") if "reverse" in source else ""
                    lines.append(f"  {label}{changed} {_id_text(source['entity_id'])} · "
                                 f"本次复核角色 {source['draft_role']} · 原角色 {source['stored_contour_role'] or '未声明'}{orientation}")
                recipe = lane["recipe"]
                frame, tool, stock = (recipe[k] for k in ("frame", "tool", "stock"))
                settings = (("工件系", frame["frame_id"]), ("图纸原点 (mm)", frame["origin_drawing_xy_mm"]),
                            ("刀具", tool["tool_id"]), ("直径 (mm)", tool["diameter_mm"]),
                            ("毛坯", stock["stock_id"]), ("毛坯边界／厚度 (mm)", [stock["bounds_work_mm"], stock["thickness_mm"]]),
                            ("总深／层深上限／虚拟安全 Z (mm)", [recipe[k] for k in ("depth_mm", "max_stepdown_mm", "safety_z_mm")]))
                if lane["kind"] == SPLIT_CONVEX_PAIR_KIND:
                    settings += (("步距 (mm)", recipe["stepover_mm"]),)
                lines.append("  " + " · ".join(f"{label} {json.dumps(value, ensure_ascii=True) if value is not None else '未填'}"
                                               for label, value in settings))
                if lane["missing_fields"]:
                    lines.append("  缺项：" + "、".join(dict.fromkeys(map(missing_field_label, lane["missing_fields"]))))
                lines.extend(f"  [{issue['code']}] {issue['message']}" for issue in lane["issues"])
            self.report.setPlainText("\n".join(lines))
            self.views.setTabEnabled(1, True)
            self.views.setCurrentIndex(1)
            if not self._still(mark):
                return
            self.status.setText(_STATES[status] + "；尚未生成刀路。")
            if status == "ready_for_preview":
                self._handoff = args | {"handoff_hash": result["handoff_hash"]}
        except (ValueError, WorkbenchError) as fault:
            if self._still(mark):
                self._error(fault)
        finally:
            self._running = False
            if isValid(self):
                self._update()

    def _checked_handoff(self, result, declarations):
        status = result.get("status")
        operations = result.get("operations", ())
        digest = result.get("handoff_hash")
        expected_digest = selection_candidates.valid_hash(digest) if status == "ready_for_preview" else digest is None
        fault = WorkbenchError("PREVIEW_MISMATCH", "配方核对不是当前 S30 定稿的完整两道声明。")
        if (result.get("scope") != link.HANDOFF_SCOPE or status not in _STATES or not expected_digest
                or any(result.get(k) != self._receipt[k] for k in _BINDINGS)
                or any(result.get(k) is not False for k in _HANDOFF_FLAGS)
                or type(operations) is not list or len(operations) != len(declarations)):
            raise fault
        for index, (lane, declared) in enumerate(zip(operations, declarations, strict=True)):
            split = declared["kind"] == SPLIT_CONVEX_PAIR_KIND
            refs, sources = declared["edges" if split else "sources"], lane.get("sources", ())
            if (lane.get("kind") != declared["kind"] or lane.get("operation_index") != index
                    or lane.get("recipe") != declared["recipe"] or len(sources) != len(refs)
                    or lane.get("status") not in _STATES
                    or status == "ready_for_preview" and lane["status"] != status):
                raise fault
            for source, ref in zip(sources, refs, strict=True):
                row = ref.get("result_entity_index")
                key = self._receipt["entities"][row]["entity_id"] if row is not None else ref["entity_id"]
                binding = {"result_entity_index": row, "entity_id": key,
                           "changed_in_result": key in self._receipt["affected_entity_ids"],
                           "draft_role": "pocket" if split else "on_line", "endpoint_intent": "keep"}
                if split:
                    binding["reverse"] = ref["reverse"]
                if any(source.get(k) != value for k, value in binding.items()):
                    raise fault
        return status, operations

    def _error(self, fault):
        code = f"[{fault.code}] " if isinstance(fault, WorkbenchError) else ""
        self.status.setText(f"{code}{fault}。未展示任何道的动作。")

    def _calculate(self):
        if not self._active() or self._running or self._handoff is None:
            return
        mark = self._epoch
        self._clear_actions()
        self._running = True
        self._update()
        try:
            frozen = link.snapshot(self._commands, **self._handoff)
            head = frozen.page(0, 0, PAGE_SIZE, None)
            if not self._still(mark):
                return
            summary = {k: v for k, v in head.items() if k != "page"}
            paths, _ = frozen.pair
            _checked_pair_page(head, summary, paths[0], 0, 0, PAGE_SIZE)
            self._frozen, self._first_page = frozen, head
            self.review.install((paths, summary), heading="当前中文编辑的两道独立离线预览；不含跨道运动。")
            if self._still(mark) and self._frozen is frozen:
                self.views.setTabEnabled(2, True)
                self.views.setCurrentIndex(2)
                if self._still(mark):
                    self.status.setText("两道完整通过。分页只读本次冻结动作，不保存或输出。")
        except (ValueError, WorkbenchError) as fault:
            if self._still(mark):
                self.invalidate()
                self._error(fault)
        finally:
            self._running = False
            if isValid(self):
                self._update()

    def _clear_store(self):
        self._store_ticket = None
        self._name_epoch += 1
        with QSignalBlocker(self.store_name):
            self.store_name.clear()
        self.store_context.clear()
        self.views.setTabEnabled(self._store_tab, False)

    def _view_changed(self, *_):
        self._view_epoch += 1
        if self.views.currentWidget() is not self.store_page and self._store_ticket is not None:
            self._clear_store()
        self._update()

    def _cancel_store(self):
        if self._store_ticket is not None:
            self._clear_store()
            if self._review_current():
                self.views.setCurrentWidget(self.review)
                self.status.setText("已取消存入；只保留当前只读试算。")
            self._update()

    def _store_name_changed(self, *_):
        self._name_epoch += 1
        if self._running and self._store_ticket is not None:
            self._cancel_store()
        self._update()

    def _stage_store(self):
        if not self.store_stage.isEnabled() or self._running or not self._review_current():
            return
        mark, view_mark, frozen, handoff = self._epoch, self._view_epoch, self._frozen, self._handoff
        self._running = True
        self._update()
        try:
            guard = frozen.current.guard
            seen = self._commands.inspect_project_split_convex_recipe_pair_plan(**guard)
            if not self._still(mark) or self._view_epoch != view_mark or self.views.currentWidget() is not self.review:
                return
            if (seen.get("scope") != split_convex_recipe_pair_plan.SCOPE
                    or (seen.get("document_id"), seen.get("revision")) != (guard["document_id"], guard["expected_revision"])
                    or seen.get("status") not in {"empty", "stale", "ready_to_recalculate"}
                    or any(seen.get(k) is not False for k in ("toolpath_generated", "active_cam_operation", "writes_files"))):
                raise WorkbenchError("PREVIEW_MISMATCH", "已核槽状态不属于本次当前工程。")
            if seen["plan"] is not None:
                self.status.setText(f"工程已有斜凸方案 {_id_text(seen['plan']['name'])}，本页不会替换。"
                                    "请到「加工 → 两道离线配方复核… → 斜凸双道已核方案」处理。")
                return
            if seen["status"] != "empty":
                raise WorkbenchError("PREVIEW_MISMATCH", "专用槽未能核为空。")
            self._store_ticket = (mark, frozen, handoff)
            self.store_context.setText(f"当前专用双道复核摘要：{frozen.digest}。\n"
                                       "只存两道原配方与来源声明，不存动作、不进入加工工序。"
                                       "这次确认只改工程内存；普通保存才写盘。已有记录一律不覆盖。")
            self.views.setTabEnabled(self._store_tab, True)
            self.views.setCurrentWidget(self.store_page)
            if self._still(mark) and self._store_ticket is not None:
                self.store_name.setFocus()
        except WorkbenchError as fault:
            if self._still(mark):
                self.invalidate()
                self._error(fault)
        finally:
            self._running = False
            if isValid(self):
                self._update()

    def _confirm_store(self):
        pending = self._store_ticket
        if pending is None or self._running or not self.store_confirm.isEnabled():
            return
        mark, frozen, handoff = pending
        name, name_epoch = self.store_name.text(), self._name_epoch

        def current():
            return (self._still(mark) and self._store_ticket is pending and self._handoff is handoff
                    and self._frozen is frozen and self.review.snapshot is not None
                    and self.views.currentWidget() is self.store_page
                    and self._name_epoch == name_epoch and self.store_name.text() == name)

        if not current():
            return
        try:
            project_plan_name(name)
        except WorkbenchError as fault:
            self.status.setText(f"名称无效 [{fault.code}]：{fault}")
            return

        self._running = True
        self._update()
        try:
            result = link.confirm_plan(self._commands, name, **handoff, review_hash=frozen.digest, confirmed=True,
                                       expected_plan_id=None, expected_record_hash=None, view_current=current)
            # A real commit invalidates the old S30 receipt. Never rebind it
            # or revive pages just because this reply arrived successfully.
            if (isValid(self) and result.get("changed") is True and result.get("confirmation_scope") == link.CONFIRM_SCOPE
                    and result.get("source_result_id") == handoff["result_id"]
                    and result.get("confirmed_review_hash") == frozen.digest
                    and result.get("source_revision") == handoff["expected_revision"]
                    and result.get("revision") == handoff["expected_revision"]+1
                    and result.get("document_id") == handoff["document_id"] and result.get("writes_files") is False):
                if mark == self._epoch:
                    self.invalidate()
                self._report_stored(result)
        except WorkbenchError as fault:
            if current():
                self.invalidate()
                self.status.setText(f"未存入 [{fault.code}]：{fault}")
        finally:
            self._running = False
            if isValid(self):
                self._update()

    def _review_current(self):
        return self._frozen is not None and self._still(self._epoch)

    def _page(self, view, index, offset, limit, digest):
        mark, frozen = self._epoch, self._frozen
        if frozen is None or not self._still(mark):
            return None
        try:
            head, self._first_page = self._first_page, None
            result = head if head is not None else frozen.page(index, offset, limit, digest)
            if self._still(mark) and self._frozen is frozen:
                return _checked_pair_page(result, view[1], view[0][index], index, offset, limit)
        except (ValueError, WorkbenchError) as fault:
            if self._still(mark):
                self.invalidate()
                self._error(fault)
        return None
