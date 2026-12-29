"""Desktop view of the actual local S30 Chinese edit workflow."""

from html import escape
import json

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialogButtonBox, QHeaderView, QHBoxLayout,
                               QPlainTextEdit, QPushButton, QRadioButton, QTabWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)
from shiboken6 import isValid

from .chinese_edit_dxf_panel import ChineseDxfPanel
from .chinese_edit_engraving_pair_panel import ChineseEngravingPairPanel, TAB_TITLE as ENGRAVING_TAB
from .document import WorkbenchError
from .help_panel import FeedbackLabel, current_form
from .edit_transaction_panel import EditReview, _REASONS, _plan_details
from .model_suggestion_panel import ModelSuggestionPanel
from .relief_finishing_panel import _FormVisibility, _text

MENU_TITLE = "中文任务向导…"
DIALOG_TITLE = "中文任务向导"
_PREFIX = "chineseTask"
_WATCH_MS = 250
_RESULTS = {"ready": "每步目标均唯一；仍须人工确认编辑", "needs_selection": "请逐步明确选择歧义目标",
            "blocked": "有不能试算的步骤，请核对标记后改写原句"}
_MATCHES = {"unique": "唯一候选", "ambiguous": "需明确选择", "missing": "没有匹配对象", "missing_layer": "没有此图层",
            "hidden": "隐藏或冻结", "locked": "图层锁定", "too_many": "候选超限（仅展示前部）", "not_selectable": "无可编辑对象"}
_REASON = {"LAYER_HIDDEN": "隐藏或冻结 · 不可选", "LAYER_LOCKED": "锁定 · 不可选", None: "可编辑"}


def _button(suffix, text):
    result = QPushButton(text, objectName=_PREFIX + suffix)
    result.setAutoDefault(False)
    return result


def _json(data):
    return json.dumps(data, ensure_ascii=False, separators=(", ", ": "))


def _args(snapshot, *fields):
    return {"document_id": snapshot["document_id"], "expected_revision": snapshot["revision"],
            "expected_selection_epoch": snapshot["selection_epoch"], **{key: snapshot[key] for key in fields}}


class CandidateTable(QTableWidget):
    def __init__(self, choose):
        super().__init__(objectName=_PREFIX + "Candidates")
        self._choose = choose
        self._generation = 0
        self._groups = {}
        self.setColumnCount(5)
        self.setHorizontalHeaderLabels(("指定", "步骤及状态", "稳定对象 ID", "类型 / 图层 / 权限", "图纸 XY 外框 (mm)"))
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setAlternatingRowColors(True)
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.setMinimumHeight(118)

    def clear_report(self):
        self._generation += 1
        groups, self._groups = self._groups, {}
        self.clearContents()
        self.setRowCount(0)
        for group in groups.values():
            group.deleteLater()

    def show_report(self, resolution):
        self.clear_report()
        clauses = resolution["clauses"]
        self.setRowCount(sum(max(1, len(row["candidates"])) for row in clauses))
        generation = self._generation
        index = 0
        for row in clauses:
            step = row["clause_index"]
            status = f"{step+1} · {_MATCHES[row['status']]} ({row['candidate_count']})"
            if row["status"] == "ambiguous" and resolution["status"] != "blocked":
                self._groups[step] = QButtonGroup(self)  # Each group starts completely unset.
            for candidate in row["candidates"] or (None,):
                if candidate is None:
                    cells = (status, "—", "—", "—")
                else:
                    entity = candidate["entity_id"]
                    available = _REASON[candidate["blocked_reason"]]
                    box = candidate["bounds_mm"]
                    cells = (status, entity, f"{candidate['type']} · {candidate['layer']} · {available}",
                             "—" if box is None else _json([box[k] for k in ("min_x", "min_y", "max_x", "max_y")]))
                    if step in self._groups and candidate["selectable"]:
                        choice = QRadioButton(objectName=_PREFIX + "Choice")
                        choice.setProperty("entity_id", entity)
                        choice.setProperty("clause_index", step)
                        choice.setAccessibleName(f"为步骤 {step+1} 指定 {entity}")
                        self._groups[step].addButton(choice)
                        self.setCellWidget(index, 0, choice)
                        choice.toggled.connect(lambda checked, marker=generation: self._changed(checked, marker))
                for column, text in enumerate(cells, 1):
                    item = QTableWidgetItem(text)
                    item.setToolTip(f"<qt>{escape(text)}</qt>")
                    self.setItem(index, column, item)
                index += 1
        self.scrollToTop()

    def _changed(self, checked, marker):
        if checked and marker == self._generation:
            self._choose()

    def choices(self):
        picked = []
        for step, group in self._groups.items():
            choice = group.checkedButton()
            if choice is None:
                return None
            picked.append({"clause_index": step, "entity_id": choice.property("entity_id")})
        return picked


class ChineseTaskPanel(QWidget):
    def __init__(self, window, dialog):
        super().__init__(objectName=_PREFIX + "Panel")
        self.window, self.dialog, self.commands = window, dialog, window.commands
        self.resolution = self.preview = self.result = None
        self._in_flight = None
        self._running = False
        self._generation = 0
        self._live_result = False
        self._watch = QTimer(self, objectName=_PREFIX + "Watch")
        self._watch.setInterval(_WATCH_MS)
        self._watch.timeout.connect(self._poll)
        self.task = QPlainTextEdit(objectName=_PREFIX + "Text")
        self.task.setTabChangesFocus(True)
        self.task.setPlaceholderText("一行固定句式，例如：把图层「内框」的圆弧平移 X0毫米，Y2毫米")
        self.task.setMaximumHeight(74)
        self.resolve_button, self.preview_button = _button("Resolve", "查找任务对象"), _button("Preview", "预览中文任务")
        self.confirm_button, self.read_button = _button("Confirm", "明确确认并执行编辑"), _button("ReadResult", "复核已提交结果")
        self.engraving_button = _button("OpenEngraving", "从定稿复核双道配方…")
        self.candidate_summary = _text(_PREFIX + "ResolutionSummary", "还未查找任务对象。")
        self.candidates = CandidateTable(self._choice_changed)
        self.edit_review = EditReview(prefix=_PREFIX + "Edit")
        self.result_text = QPlainTextEdit(objectName=_PREFIX + "Result")
        self.result_text.setReadOnly(True)
        self.result_text.setTabChangesFocus(True)
        self.result_text.setMinimumHeight(112)

        row = QHBoxLayout()
        for button in (self.resolve_button, self.preview_button, self.confirm_button, self.read_button, self.engraving_button):
            row.addWidget(button)
        row.addStretch()
        self.edit_page = QWidget(objectName=_PREFIX + "EditorPage")
        layout = QVBoxLayout(self.edit_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_text(_PREFIX + "Intro", "明确对象、动作和毫米量或角色。查找不会改变原生选区；编辑确认不会保存文件。"))
        layout.addWidget(self.task)
        layout.addWidget(self.candidate_summary)
        layout.addWidget(self.candidates)
        layout.addLayout(row)
        layout.addWidget(self.edit_review, 1)
        layout.addWidget(self.result_text, 1)
        self.error = FeedbackLabel(layout)
        self.tabs = QTabWidget(objectName=_PREFIX + "Tabs")
        self.dxf = ChineseDxfPanel(self)
        self.suggestion = ModelSuggestionPanel(self)
        self.engraving = ChineseEngravingPairPanel(self.commands, self._engraving_active, self._engraving_stored)
        self.tabs.addTab(self.edit_page, "1. 中文编辑")
        self.tabs.addTab(self.dxf, "2. 另行交接 DXF")
        self.tabs.addTab(self.suggestion, "3. 可选模型建议")
        self.tabs.addTab(self.engraving, ENGRAVING_TAB)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.tabs)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.task.textChanged.connect(self.retire)
        self.resolve_button.clicked.connect(self._resolve)
        self.preview_button.clicked.connect(self._preview)
        self.confirm_button.clicked.connect(self._confirm)
        self.read_button.clicked.connect(self._read)
        self.engraving_button.clicked.connect(self._open_engraving)
        self._show_result()
        self._update()

    def owned(self):
        return isValid(self.window) and isValid(self.dialog) and self.window._operation_form is self.dialog

    def visible(self):
        return self.owned() and self.window.isVisible() and self.dialog.isVisible() and not (
            self.window.isMinimized() or self.dialog.isMinimized())

    def active(self):
        return self.visible() and self.window._form_is_current(self.dialog)

    def _context_matches(self, result):
        return self.window._context_stamp() == (result["document_id"], result["revision"], result["selection_epoch"])

    def result_is_current(self):
        return (self.result is not None and self.result["readback_status"] == "current"
                and self._context_matches(self.result) and self.commands._chinese_edit_result_is_current(
                    self.result["result_id"], self.result["result_hash"]))

    @property
    def edit_running(self):
        return self._running or self._in_flight is not None

    def _engraving_active(self):
        return (self.visible() and self.tabs.currentWidget() is self.engraving and self.result_is_current()
                and self.window._operation_context == self.window._context_stamp()
                and not self.edit_running and not self.dxf.running)

    def _engraving_stored(self, result):
        if not self.visible():
            return
        doc = self.commands.document
        plan = doc.drawing.split_convex_recipe_pair_plan
        row = result["plan"]
        if ((doc.id, doc.revision) == (result["document_id"], result["revision"])
                and plan is not None and (plan.id, plan.record_hash) == (row["id"], row["record_hash"])):
            self.error.clear()
            self.window.status.setText("已将双道离线方案存入工程内存，未写文件。"
                                       "请用普通保存；重开后到「加工 → 两道离线配方复核…」查看。")

    def _open_engraving(self):
        if self.active() and self.engraving_button.isEnabled() and self.result_is_current():
            self.tabs.setCurrentWidget(self.engraving)

    def _tab_changed(self, _):
        current = self.tabs.currentWidget()
        if current is not self.edit_page:
            self.error.clear()
        if current is not self.engraving:
            self.engraving.invalidate()
        if current is self.dxf:
            self.retire()  # A completed edit survives; an edit still awaiting review does not.
        else:
            if current is not self.suggestion:
                self.suggestion.retire()
            self.dxf.retire()
            self._update()
            if current is self.edit_page:
                self._poll()

    def _update(self):
        if not self.owned():
            return
        ready = (not self.edit_running and not self.dxf.running
                 and self.window._operation_context == self.window._context_stamp())
        edit_ready = ready and self.tabs.currentWidget() is self.edit_page
        self.resolve_button.setEnabled(edit_ready and bool(self.task.toPlainText().strip()))
        self.preview_button.setEnabled(edit_ready and self.resolution is not None and self.resolution["status"] != "blocked"
                                       and self.candidates.choices() is not None)
        self.confirm_button.setEnabled(edit_ready and self.preview is not None)
        self.read_button.setEnabled(edit_ready and self._live_result)
        if ready and self.visible() and (self.resolution is not None or self.preview is not None or self._live_result):
            if not self._watch.isActive():
                self._watch.start()
        else:
            self._watch.stop()
        self.dxf.sync(self.result if self._live_result else None)
        self.suggestion.update_controls()
        receipt = (self.result if ready and self._live_result and self.result_is_current()
                   and self.engraving.eligible(self.result) else None)
        self.engraving.sync(receipt)
        self.engraving_button.setEnabled(edit_ready and receipt is not None)
        if receipt is None and self.tabs.currentWidget() is self.engraving:
            self.tabs.setCurrentWidget(self.edit_page)
        self.tabs.setTabEnabled(self.tabs.indexOf(self.engraving), receipt is not None)

    def _show_result(self):
        if self.result is None:
            self._live_result = False
            self.result_text.setPlainText("没有已提交的中文任务结果。")
            return
        row = self.result
        self._live_result = self.result_is_current()
        label = "已执行" if row["changed"] else "整批无净变化"
        lines = [f"{label} · 定稿版本 {row['revision']} · 选区代数 {row['selection_epoch']} · 未写文件"]
        if self._live_result:
            lines.append(f"已核实图纸结果 · 摘要 {row['result_hash']}")
            for entity in row["entities"]:
                lines.append(f"对象 {entity['entity_id']} · {entity['layer']} · 角色 {_json(entity['role'])}")
                lines.append(f"  几何 (mm / °) {_json(entity['geometry'])} · 外框 (mm) {_json(entity['bounds_mm'])}")
            lines.append("新过期工序：")
            for operation in row["newly_stale_operations"]:
                reasons = "、".join(f"{_REASONS.get(code, code)} [{code}]" for code in operation["stale_reasons"])
                lines.append(f"  {operation['operation_id']} · {'启用' if operation['enabled'] else '停用'} · {reasons}")
            if not row["newly_stale_operations"]:
                lines.append("  无新失效的已核实工序。")
            lines.extend(_plan_details(row))
        else:
            lines.append("这是历史提交状态，当前已不能复核，不可当作当前结果。")
            if row.get("readback_error"):
                fault = row["readback_error"]
                lines.append(f"{fault['code']}：{fault['message']}")
        self.result_text.setPlainText("\n".join(lines))

    def _dismiss(self, preview):
        if preview is not None:
            self.commands._dismiss_chinese_edit_task_preview(preview["task_preview_id"], preview["task_hash"])

    def _clear_preview(self):
        self._dismiss(self.preview)
        self.preview = None
        self.edit_review.clear()

    def retire(self, *_):
        self._generation += 1
        self.dxf.retire(reset_inputs=True)
        self.engraving.invalidate()
        self.suggestion.retire()
        self._dismiss(self._in_flight)
        self._clear_preview()
        self.resolution = None
        self.candidates.clear_report()
        self.candidate_summary.setText("还未查找任务对象。")
        self.error.clear()
        self._show_result()
        self._update()

    def model_reset(self):
        pending = self._in_flight
        if (pending is not None and self.visible() and not self.window._switching_command
                and self.window._operation_context is None
                and self.window._context_stamp() == (pending["document_id"], pending["revision"]+1, pending["selection_epoch"])):
            # Native refresh has observed a possible self-commit. Do not rebind
            # the form here: only an actual, current S30 answer can adopt it.
            self.resolution = None
            self.candidates.clear_report()
            self.candidate_summary.setText("正在核对本次编辑提交。")
            self._update()
        else:
            self.retire()

    def _choice_changed(self):
        if self.owned():
            self._generation += 1
            self._dismiss(self._in_flight)
            self._clear_preview()
            self.error.clear()
            self._update()

    def _poll(self):
        if not self.active():
            return
        if self.tabs.currentWidget() is self.edit_page:
            if self.resolution is not None and not self.commands._chinese_edit_resolution_is_current(self.resolution["resolution_hash"]):
                self.retire()
                self.error.setText("候选报告已过期或被替换，请重新查找。")
            elif self.preview is not None and not self.commands._chinese_edit_task_preview_is_current(
                    self.preview["task_preview_id"], self.preview["task_hash"]):
                self._choice_changed()
                self.error.setText("编辑预览已过期、被替换或已使用，请重新预览。")
        if self._live_result and not self.result_is_current():
            self._show_result()
        self._update()
        self.dxf.poll()

    def _indicate(self, issue, *, correcting=False, readback=False):
        generation, context, observed = self._generation, self.window._operation_context, self.window._context_stamp()
        choice = correcting and issue.code in {"INVALID_TASK_CHOICE", "TASK_CHOICE_REQUIRED", "NOT_TASK_CANDIDATE"}
        target = (self.candidates if choice else self.task) if correcting else None
        self.error.present(issue, "chinese" if correcting else "confirm",
                           lambda: (self.visible() if readback else current_form(self.window, self.dialog))
                           and self._generation == generation and self.window._operation_context == context
                           and self.window._context_stamp() == observed
                           and self.tabs.currentWidget() is self.edit_page,
                           target=target, field=("candidate" if choice else "task") if correcting else None,
                           readback_unknown=readback)

    def _resolve(self):
        if not self.active() or not self.resolve_button.isEnabled():
            return
        self.retire()
        stamp = self._generation
        self._running = True
        self._update()
        try:
            answer = self.commands.resolve_chinese_edit_task(self.task.toPlainText(), **self.commands.guard())
        except WorkbenchError as error:
            if self.active() and stamp == self._generation:
                self._indicate(error, correcting=True)
        else:
            if (self.active() and stamp == self._generation
                    and self.commands._chinese_edit_resolution_is_current(answer["resolution_hash"])):
                self.resolution = answer
                self.candidate_summary.setText(_RESULTS[answer["status"]])
                self.candidates.show_report(answer)
        finally:
            self._running = False
            self._update()

    def _preview(self):
        if not self.active() or not self.preview_button.isEnabled() or self.resolution is None:
            return
        self._poll()
        if self.resolution is None:
            return
        resolution = self.resolution
        choices = self.candidates.choices()
        if choices is None:
            return
        self._choice_changed()
        stamp = self._generation
        self._running = True
        self._update()
        try:
            answer = self.commands.preview_chinese_edit_task(resolution["task"], **_args(resolution, "resolution_hash"),
                                                              choices=choices)
        except WorkbenchError as error:
            if self.active() and stamp == self._generation:
                self._indicate(error, correcting=True)
        else:
            if (self.active() and stamp == self._generation and self.commands._chinese_edit_task_preview_is_current(
                    answer["task_preview_id"], answer["task_hash"])):
                self.preview = answer
                self.edit_review.show_snapshot(answer["edit_preview"])
            else:
                self._dismiss(answer)
        finally:
            self._running = False
            self._update()

    def _confirm(self):
        if not self.active() or not self.confirm_button.isEnabled() or self._in_flight is not None:
            return
        self._poll()
        if self.preview is None:
            return
        pending, self.preview = self.preview, None
        self._in_flight = pending
        stamp = self._generation
        self.edit_review.clear()
        self._update()
        try:
            answer = self.commands.confirm_chinese_edit_task(**_args(pending, "task_preview_id", "task_hash"), confirmed=True)
        except WorkbenchError as error:
            self._dismiss(pending)
            if self.active() and stamp == self._generation:
                self._indicate(error)
        else:
            if self.owned():
                self.result = answer
                self.resolution = None
                self.candidates.clear_report()
                self.candidate_summary.setText("如要开始另一项编辑，请重新查找任务对象。")
                if (stamp == self._generation and self.result_is_current()
                        and answer["document_id"] == pending["document_id"]
                        and answer["selection_epoch"] == pending["selection_epoch"]
                        and answer["revision"] == pending["revision"] + int(answer["changed"])):
                    self.window._operation_context = self.window._context_stamp()
                    self.error.clear()
                self._show_result()
                self.window.status.setText("中文任务已执行，未写文件。" if answer["changed"] else "中文任务整批无净变化。")
        finally:
            self._in_flight = None
            self._update()

    def _read(self):
        if not self.active() or not self.read_button.isEnabled() or self.result is None:
            return
        original = self.result
        try:
            actual = self.commands.read_chinese_edit_result(**_args(original, "result_id", "result_hash"))
        except WorkbenchError as error:
            if self.owned():
                self._show_result()
                self._indicate(error, readback=True)
        else:
            if self.active() and self.result is original and self._context_matches(actual):
                self.result = actual
                self._show_result()
                self.error.clear()
        self._update()


class _TaskVisibility(_FormVisibility):
    def __init__(self, panel):
        super().__init__(panel.dialog, panel.window, panel.retire)
        self._panel = panel

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.WindowStateChange) and not watched.isMinimized():
            QTimer.singleShot(0, self._resume)
        return super().eventFilter(watched, event)

    def _resume(self):
        if isValid(self._panel) and self._panel.owned():
            self._panel._poll()


def open_chinese_edit_task(window):
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.resize(970, 770)
    panel = ChineseTaskPanel(window, dialog)
    layout.addWidget(panel, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close = buttons.button(QDialogButtonBox.StandardButton.Close)
    close.setText("关闭")
    close.setAutoDefault(False)
    close.setDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog._repair_reset = panel.model_reset
    watcher = _TaskVisibility(panel)

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    dialog.show()
    return panel
