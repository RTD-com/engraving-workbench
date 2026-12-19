"""Preview and explicitly retain a frozen independent flat/ball relief declaration."""

from dataclasses import dataclass, replace
import json
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QPlainTextEdit, QPushButton, QStackedWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import relief_job, relief_rough_ball
from .cam_operation_panel import operation_status_text
from .document import Document, Drawing, RoughBallReliefOperation, WorkbenchError
from .height_grid import HeightGrid
from .relief_finishing_panel import _text
from .relief_process_panel import ProcessReview, _button, _ownership
from .relief_rough_ball_eng_panel import failure_text, report_text
from .relief_rough_ball_probe_panel import RoughBallProbePanel
from .relief_rough_ball_reference_panel import RoughBallReferencePanel
from .relief_two_tool_panel import _close_buttons, _declare, _setup_controls, _window_guard

MENU_TITLE = "平底粗与球头精独立预览…"
DIALOG_TITLE = "平底粗与球头精独立预览"
SAVED_DIALOG_TITLE = "已存平底粗与球头精离线复核"
_PREFIX = "reliefRoughBall"
_LABELS = {"rough": "平底粗相", "finish": "球头精相"}
_TOOLS = {"rough": "平底刀", "finish": "球头刀"}
_MOTIONS = {"approach": "竖直进刀（非扫描）", "cut": "真实扫描切段",
            "connect": "虚拟横移（非切削）", "retract": "竖直退刀（非切削）"}
_SAVED_REASONS = {"MISSING_OPERATION_GRID": "原高度网格缺失，不能替换网格。",
                  "OPERATION_GRID_CHANGED": "原网格已变化，需另行复核完整两相。",
                  "OPERATION_DEPENDENCIES_CHANGED": "配方绑定不符，不能重算。"}
_EXTRA = ("原 S19 动作号", "平底间隙上界 (mm)", "球尖下界 (mm)", "名义球面间隙上界 (mm)")


@dataclass(frozen=True, slots=True)
class _PhasePage:
    group: relief_rough_ball.RoughBallReview
    phase: str
    saved: relief_job.SavedRoughBallReliefSnapshot | None = None

    @property
    def operand(self):
        return self.group.operands[relief_rough_ball.PHASES.index(self.phase)]

    @property
    def source(self):
        return self.operand.source

    @property
    def steps(self):
        return self.source.steps if self.phase == "finish" else self.operand.process.steps

    def page(self, offset, limit):
        if self.saved is None:
            report = self.group.page(self.phase, offset, limit)
            self.group.require_page(report, self.phase, offset, limit)
        else:
            report = self.saved.page(self.phase, offset, limit)
            binding = {"scope": self.saved.scope, "operation_id": self.saved.operation_id,
                       "review_only": True, "preview_plan_hash": self.group.plan_hash,
                       "plan_hash": self.saved.plan_hash}
            if type(report) is not dict or any(report.get(key) != value for key, value in binding.items()):
                raise WorkbenchError("PREVIEW_MISMATCH", "动作页不属于本次选择的已存或重算复核组。")
            # Check the actual rows, not just the persisted wrapper's hash.
            source = {key: value for key, value in report.items() if key not in binding}
            self.group.require_page(source | {"scope": relief_rough_ball.SCOPE, "plan_hash": self.group.plan_hash},
                                    self.phase, offset, limit)
        return report | {"stages": [self.operand.stage.report()]}


class _Table(ProcessReview):
    """Keep the ordinary layer jump/action table; append source-specific evidence."""

    def __init__(self, current):
        super().__init__(current)
        self.table.setColumnCount(11)
        self.table.horizontalHeaderItem(5).setText("下切参考 Z (mm)")
        for column, (header, width) in enumerate(zip(_EXTRA, (125, 145, 125, 175), strict=True), 7):
            self.table.setHorizontalHeaderItem(column, QTableWidgetItem(header))
            self.table.setColumnWidth(column, width)
        self.table.setColumnWidth(0, 167)

    def _draw(self, page):
        with QSignalBlocker(self.table):
            super()._draw(page)
            for row, step in enumerate(page["steps"]):
                source_index = step["source_s19_action_index"]
                evidence = (None if source_index is None else source_index+1, step.get("residual_upper_mm"),
                            step.get("ball_tip_floor_mm"), step.get("nominal_ball_gap_upper_mm"))
                motion = self.table.item(row, 0)
                motion.setText(f"{_MOTIONS[step['motion']]} · {step['index']+1}")
                motion.setToolTip(motion.text())
                for col, value in enumerate(evidence, 7):
                    text = "—" if value is None else str(value)
                    cell = QTableWidgetItem(text)
                    cell.setToolTip(text)
                    self.table.setItem(row, col, cell)


def _summarize(label, data):
    phase = data["phase"]
    spec, stage = data["setup"], data["stage"]
    tool = spec["tool"]
    note = (f"粗留量 {stage['allowance_mm']} mm" if phase == "rough" else
            f"从原料顶核下切 · 名义球面间隙上界 {data['residual']['max_upper_mm']} mm")
    label.setText(f"{_LABELS[phase]} · {stage['stage_id']} · {_TOOLS[phase]} {tool['tool_id']} / Ø{tool['diameter_mm']} mm\n"
                  f"行距 ≤ {spec['stepover_mm']}、段长 ≤ {spec['max_span_mm']}、虚拟安全 Z {spec['safety_z_mm']} mm\n"
                  f"{stage['layer_count']} 层 / {data['step_count']} 动作 · 下切 ≤ {stage['max_stepdown_mm']} mm · {note}")
    label.setToolTip(f"S19 来源摘要 {data['source_plan_hash']}\n专用相摘要 {data['phase_hash']}")


class _Review(QWidget):
    def __init__(self, current):
        super().__init__(objectName=f"{_PREFIX}Review")
        self.current = current
        self.group = self.saved = None
        layout = QVBoxLayout(self)
        layout.addWidget(_text(f"{_PREFIX}Scope",
            "两相独立复核；球头精相从原料顶核下切，不借粗相去料。不计算跨相连接或换刀。"
            "名义间隙不是实际剩料、覆盖或设备验证，不输出刀路。"))
        labels = QHBoxLayout()
        self.summaries = tuple(_text(f"{_PREFIX}{phase.title()}Summary") for phase in relief_rough_ball.PHASES)
        for summary in self.summaries:
            labels.addWidget(summary, 1)
        layout.addLayout(labels)
        self.binding = _text(f"{_PREFIX}Binding")
        layout.addWidget(self.binding)
        self.phase = QComboBox(objectName=f"{_PREFIX}Phase")
        self.phase.addItem("请选择已核阶段", None)
        for key, name in _LABELS.items():
            self.phase.addItem(name, key)
        layout.addWidget(self.phase)
        self.table = _Table(lambda: current() and self.group is not None
                            and self.phase.currentData() in relief_rough_ball.PHASES)
        layout.addWidget(self.table, 1)
        self.phase.currentIndexChanged.connect(self._select_phase)
        self.clear()

    def deselect(self):
        with QSignalBlocker(self.phase):
            self.phase.setCurrentIndex(0)
        self.table.clear()

    def clear(self):
        self.group = self.saved = None
        self.deselect()
        self.phase.setEnabled(False)
        for key, caption in _LABELS.items():
            self.phase.setItemText(self.phase.findData(key), caption)
        for label in (self.binding, *self.summaries):
            label.clear()
            label.setToolTip("")

    def bind(self, group, *, owns, saved=None):
        reports = tuple(operand.report() for operand in group.operands)
        if not owns():
            return
        self.clear()
        self.group, self.saved = group, saved
        for key, label, data in zip(_LABELS, self.summaries, reports, strict=True):
            _summarize(label, data)
            tool_id = data["setup"]["tool"]["tool_id"]
            self.phase.setItemText(self.phase.findData(key), f"{_LABELS[key]} · {tool_id}")
        source = group.operands[0].source
        spec, frame = source.parameters, source.parameters["frame"]
        title = ("当前已存配方完整复算 · " if saved is not None and saved.scope == relief_job.ROUGH_BALL_SAVED_SCOPE
                 else "重算候选 · 尚未更新原配方\n" if saved is not None else "")
        self.binding.setText(title + f"共同工件框 {frame['frame_id']} · 原点图纸 XY {frame['origin_drawing_xy_mm']} mm"
                             f" · 料顶设计 Z {frame['design_height_at_stock_top_mm']} mm"
                             f" · 毛坯 {group.stock_id} / {group.material_id}\n"
                             f"工件矩形 {spec['bounds_work_mm']} mm · 厚度 {spec['stock_thickness_mm']} mm")
        tag = ("" if saved is None else f"\n已选工序 {saved.operation_id}\n"
               f"{'重算确认' if saved.scope == relief_job.ROUGH_BALL_REFRESH_SCOPE else '已存复核'}摘要 {saved.plan_hash}")
        self.binding.setToolTip(f"网格 {source.grid_id}\n工程修订 {source.revision}\n完整组摘要 {group.plan_hash}" + tag)
        self.phase.setEnabled(True)

    def _select_phase(self, _index):
        choice = self.phase.currentData()
        if self.group is not None and self.current() and choice in relief_rough_ball.PHASES:
            self.table.show_snapshot(_PhasePage(self.group, choice, self.saved))
        else:
            self.table.clear()

    def owned_widgets(self):
        return self, self.phase, self.binding, *self.summaries


@dataclass(frozen=True, slots=True)
class _ConfirmDeclaration:
    grid_id: str
    settings_json: str
    group: relief_rough_ball.RoughBallReview
    request_id: str


@dataclass(frozen=True, slots=True)
class _SavedSetupDraft:
    document: Document
    drawing: Drawing
    context: tuple[str, int, int]
    grid: HeightGrid
    settings_json: str

    def current(self, window):
        return (isValid(window) and window.isVisible() and not window.isMinimized()
                and window.commands.document is self.document and self.document.drawing is self.drawing
                and window._context_stamp() == self.context
                and any(grid is self.grid for grid in self.drawing.height_grids))


def _fill_saved_setup(draft, picker, common, phase_fields):
    spec = json.loads(draft.settings_json)
    first = spec["phases"][0]["setup"]
    frame = first["frame"]
    fields = {"StockId": spec["stock_id"], "MaterialId": spec["material_id"],
              "FrameId": frame["frame_id"], "StockTop": frame["design_height_at_stock_top_mm"],
              "Thickness": first["stock_thickness_mm"],
              **dict(zip(("Left", "Bottom", "Right", "Top"), first["bounds_work_mm"], strict=True)),
              **dict(zip(("OriginX", "OriginY"), frame["origin_drawing_xy_mm"], strict=True))}

    def write(controls, values):
        if controls.keys() != values.keys():
            raise ValueError("新草稿不能保留原设置的全部字段。")
        for key, value in values.items():
            controls[key].setText(str(value))

    index = picker.findData(draft.grid.id)
    if index < 0:
        raise ValueError("新草稿找不到同一原高度网格。")
    write(common, fields)
    for values, declared in zip(phase_fields, spec["phases"], strict=True):
        setup, stage = declared["setup"], declared["stage"]
        tool = setup["tool"]
        phase = {"StageId": stage["stage_id"], "Stepdown": stage["max_stepdown_mm"],
                 "ToolId": tool["tool_id"], "Diameter": tool["diameter_mm"],
                 "Stepover": setup["stepover_mm"], "MaxSpan": setup["max_span_mm"],
                 "SafetyZ": setup["safety_z_mm"]}
        if stage["kind"] == "rough":
            phase["Allowance"] = stage["allowance_mm"]
        write(values, phase)
    check = _declare(common, phase_fields, tool_kinds=("flat_end", "ball_end"))
    if relief_job.rough_ball_settings_json(check) != draft.settings_json:
        raise ValueError("新草稿未能精确保留原设置。")
    picker.setCurrentIndex(index)


def open_relief_rough_ball(window, *, _draft=None, _source_current=None):
    commands = window.commands
    guard, doc = commands.guard(), commands.document
    drawing = doc.drawing
    grids = commands.list_height_grids(guard["document_id"])["height_grids"]
    if _draft is not None and (not _draft.current(window)
                               or _source_current is None or not _source_current()):
        return
    form = window._command_form(DIALOG_TITLE)
    if form is None:
        return
    dialog, layout, _ = form
    dialog.setObjectName(f"{_PREFIX}Dialog")
    dialog.resize(975, 640)
    if _draft is not None:
        layout.addWidget(_text(f"{_PREFIX}DraftNotice",
            "设置来自已存两相。这里编辑的是新草稿；须另行计算和确认，原复核项不会更改。"))
    tabs = QTabWidget(objectName=f"{_PREFIX}Tabs")
    layout.addWidget(tabs, 1)
    picker, common, phase_fields = _setup_controls(tabs, grids, _PREFIX, phase_labels=_LABELS, tool_labels=_TOOLS)
    current, active = _window_guard(window, dialog, doc, drawing, guard)

    def abandon_copy():
        if isValid(dialog) and isValid(window) and window._operation_form is dialog:
            dialog.reject()
            window.status.setText("未复制原设置，请重新读取当前已存两相。")

    if _draft is not None:
        try:
            # Switching forms retires the saved view; the proof after that
            # switch is the original project, revision, selection and grid.
            if not current() or not _draft.current(window):
                abandon_copy()
                return
            _fill_saved_setup(_draft, picker, common, phase_fields)
        except (KeyError, ValueError, WorkbenchError):
            abandon_copy()
            return
    review = _Review(lambda: active() and tabs.currentIndex() == 1)
    tabs.addTab(review, "两相对照与动作")
    error = _text("error")
    error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(error)
    buttons = _close_buttons(dialog, layout)
    prepare = _button(buttons, f"{_PREFIX}Prepare", "计算独立粗精预览")
    save = _button(buttons, f"{_PREFIX}Save", "确认加入工程（仅配方）")
    save.setToolTip("只将已核的两相声明加入工程内存，不保存轨迹或写盘。请另行保存工程文件。")
    generation, running, pending = 0, False, None

    def sync():
        available = not running and current()
        prepare.setEnabled(available)
        save.setEnabled(available and tabs.currentIndex() == 1 and pending is not None
                        and review.group is pending.group)

    def clear():
        nonlocal pending, generation
        generation += 1
        pending = None
        review.clear()
        tabs.setTabEnabled(1, False)
        error.clear()
        sync()

    def compute():
        nonlocal running, pending
        if running or not active():
            return
        running = True
        ticket = generation + 1

        def owns():
            return ticket == generation and active()

        try:
            clear()
            if not owns():
                return
            grid_id = picker.currentData()
            if grid_id is None:
                raise ValueError("请明确选择同一原生高度网格。")
            spec = _declare(common, phase_fields, tool_kinds=("flat_end", "ball_end"))
            snapshot = commands._relief_rough_ball_snapshot(grid_id, spec, **guard)
            if not owns():
                return
            relief_rough_ball.require_current(snapshot, commands._height_grid(doc, grid_id), spec, doc.id, doc.revision)
            if not owns():
                return
            settings = relief_job.rough_ball_settings_json(spec)
            review.bind(snapshot, owns=owns)
            if owns() and review.group is snapshot:
                tabs.setTabEnabled(1, True)
                tabs.setCurrentIndex(1)
            if owns() and review.group is snapshot:
                pending = _ConfirmDeclaration(grid_id, settings, snapshot, uuid4().hex)
        except (ValueError, WorkbenchError, OverflowError) as issue:
            if owns():
                clear()
                error.setText(f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue))
        finally:
            running = False
            if isValid(prepare):
                sync()

    def confirm():
        nonlocal running
        if (running or not active() or tabs.currentIndex() != 1 or pending is None
                or review.group is not pending.group or not save.isEnabled()):
            return
        request = pending
        running = True
        ticket = generation + 1

        def owns():
            return ticket == generation and active()

        try:
            clear()
            if not owns():
                return
            result = commands._confirm_rough_ball_relief_recipe(
                request.grid_id, json.loads(request.settings_json), **guard, plan_hash=request.group.plan_hash,
                request_id=request.request_id, still_current=owns)
        except WorkbenchError as issue:
            if owns():
                error.setText(f"{issue.code}：{issue}")
            return
        finally:
            running = False
            if isValid(prepare):
                sync()
        if isValid(window) and window._operation_form is dialog:
            dialog.accept()
            window.status.setText("两相配方已在工程内存中；请另行保存工程文件。" if not result["replayed"]
                                  else "本次配方已在工程内存中，没有重复加入。")

    def tab_changed(index):
        if index != 1 and review.group is not None:
            clear()
        else:
            sync()

    def reject_page(message):
        clear()
        error.setText(message)

    fields = (*common.values(), *(field for controls in phase_fields for field in controls.values()))
    _ownership(window, dialog, clear, review.table, tabs, picker, error, prepare, save, *review.owned_widgets(), *fields)
    prepare.clicked.connect(compute)
    save.clicked.connect(confirm)
    for field in fields:
        field.textChanged.connect(clear)
    picker.currentIndexChanged.connect(clear)
    tabs.currentChanged.connect(tab_changed)
    review.table.page_rejected.connect(reject_page)
    clear()
    if _draft is not None and (not current() or not _draft.current(window)
                               or picker.currentData() != _draft.grid.id):
        abandon_copy()
        return
    dialog.open()


def open_saved_rough_ball_relief(window, row, guard):
    """A v20 declaration cannot be opened or refreshed in the v17/flat windows."""
    commands = window.commands
    doc, operation_id = commands.document, row["operation_id"]
    drawing = doc.drawing
    operation = next((item for item in drawing.cam_operations if item.id == operation_id), None)
    if (guard != commands.guard() or row["kind"] != relief_job.ROUGH_BALL_KIND
            or type(operation) is not RoughBallReliefOperation or operation.grid_id != row["grid_id"]
            or operation.enabled != row["enabled"] or json.loads(operation.settings_json) != row["parameters"]):
        return
    widgets = window._command_form(SAVED_DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(f"{_PREFIX}SavedDialog")
    dialog.resize(975, 570)
    form.addRow("平底粗与球头精复核项 ID", _text(f"{_PREFIX}OperationId", operation_id))
    form.addRow("原高度网格 ID", _text(f"{_PREFIX}SavedGrid", row["grid_id"]))
    initial = operation_status_text(row) + "。只含两相声明；普通保存才写工程。"
    for reason in row["stale_reasons"]:
        initial += " " + _SAVED_REASONS.get(reason, "保存的配方依赖已变化。")
    status, error = _text(f"{_PREFIX}SavedStatus", initial), _text("error")
    layout.addWidget(status)
    current, active = _window_guard(window, dialog, doc, drawing, guard)
    views = QStackedWidget(objectName=f"{_PREFIX}SavedViews")
    tabs = QTabWidget(objectName=f"{_PREFIX}SavedTabs")
    views.addWidget(tabs)
    review = _Review(lambda: active() and views.currentWidget() is tabs and tabs.currentIndex() == 0)
    open_reference = QPushButton("对照 ENG 参考记录…", objectName=f"{_PREFIX}ReferenceOpen",
                                 autoDefault=False, default=False)
    copy_draft = QPushButton("复制设置到新草稿…", objectName=f"{_PREFIX}CopyDraft",
                             autoDefault=False, default=False)
    copy_draft.setToolTip("仅复制已核原网格和设置，不计算、保存或替换原复核项。")
    review_layout = review.layout()
    phase_index = review_layout.indexOf(review.phase)
    review_layout.removeWidget(review.phase)
    phase_bar = QHBoxLayout()
    phase_bar.addWidget(review.phase, 1)
    phase_bar.addWidget(copy_draft)
    phase_bar.addWidget(open_reference)
    review_layout.insertLayout(phase_index, phase_bar)
    # This sibling tab's minimum also applies while the point tab is visible.
    review.table.table.setMinimumHeight(123)
    probes = RoughBallProbePanel(commands, guard, lambda saved: active() and tabs.currentIndex() == 1
                                 and review.saved is saved, tabs)
    tabs.addTab(review, "独立动作对照")
    tabs.addTab(probes, "同点独立名义复核")
    tabs.setTabEnabled(1, False)
    diagnostic = QWidget(objectName=f"{_PREFIX}EngView")
    diagnostic_layout = QVBoxLayout(diagnostic)
    diagnostic_layout.addWidget(_text(f"{_PREFIX}EngScope", "ENG 导出缺项 · 写出始终阻断 · 只读原两相证据"))
    eng_text = QPlainTextEdit(objectName=f"{_PREFIX}EngReport", readOnly=True)
    diagnostic_layout.addWidget(eng_text, 1)
    eng_back = QPushButton("返回独立动作对照", objectName=f"{_PREFIX}EngBack")
    eng_back.setAutoDefault(False)
    eng_back.setDefault(False)
    diagnostic_layout.addWidget(eng_back)
    eng_tab = tabs.addTab(diagnostic, "ENG 导出缺项（只读）")
    tabs.setTabEnabled(eng_tab, False)
    reference = RoughBallReferencePanel(
        window, dialog, guard, lambda frozen: active() and views.currentWidget() is reference
        and tabs.currentWidget() is review and saved_source() is frozen, lambda: back_from_reference(),
    )
    views.addWidget(reference)
    layout.addWidget(views, 1)
    layout.addWidget(error)
    buttons = _close_buttons(dialog, layout)
    load = _button(buttons, f"{_PREFIX}LoadSaved", "读取已存两相")
    recalc = _button(buttons, f"{_PREFIX}Refresh", "仅重算并查看两相候选")
    apply = _button(buttons, f"{_PREFIX}ApplyRefresh", "确认更新原复核配方")
    diagnose = _button(buttons, f"{_PREFIX}EngInspect", "查看 ENG 导出缺项…")
    diagnose.setDefault(False)
    apply.setToolTip("按已核两相重新绑定原网格，仅更新工程内存。")
    can_load = row["enabled"] and not row["stale"]
    can_recalc = (row["enabled"] and row["stale"] and row["dependency_status"] == "current"
                  and "MISSING_OPERATION_GRID" not in row["stale_reasons"])
    generation, eng_epoch, running, pending = 0, 0, False, None
    copy_binding = None

    def saved_source():
        saved = review.saved
        if (can_load and type(saved) is relief_job.SavedRoughBallReliefSnapshot
                and saved.scope == relief_job.ROUGH_BALL_SAVED_SCOPE and saved.operation_id == operation_id
                and review.group is saved.preview):
            return saved
        return None

    def copy_source():
        if copy_binding is not None and views.currentWidget() is tabs and tabs.currentWidget() is review:
            saved, draft = copy_binding
            if saved_source() is saved and draft.current(window):
                return draft
        return None

    def sync():
        showing_actions = views.currentWidget() is tabs
        available = showing_actions and not running and current()
        for control in (load, recalc, apply):
            control.setVisible(showing_actions)
        load.setEnabled(available and can_load)
        recalc.setEnabled(available and can_recalc)
        apply.setEnabled(available and pending is not None and review.saved is pending)
        copy_draft.setEnabled(available and copy_source() is not None)
        diagnose.setVisible(showing_actions and tabs.currentWidget() is review and can_load)
        diagnose.setEnabled(available and tabs.currentWidget() is review and saved_source() is not None)
        open_reference.setVisible(showing_actions and tabs.currentWidget() is review and can_load)
        open_reference.setEnabled(available and tabs.currentWidget() is review and saved_source() is not None)
        eng_back.setEnabled(showing_actions and not running and tabs.currentWidget() is diagnostic)

    def retire_diagnostic():
        nonlocal eng_epoch
        eng_epoch += 1
        eng_text.clear()
        with QSignalBlocker(tabs):
            if tabs.currentWidget() is diagnostic:
                tabs.setCurrentWidget(review)
            tabs.setTabEnabled(eng_tab, False)

    def retire_reference():
        reference.retire()
        if views.currentWidget() is reference:
            views.setCurrentWidget(tabs)
        sync()

    def back_from_reference():
        if views.currentWidget() is reference:
            retire_reference()

    def start_reference():
        saved = saved_source()
        if not active() or saved is None or not open_reference.isEnabled():
            return
        retire_diagnostic()
        error.clear()
        views.setCurrentWidget(reference)
        reference.bind(saved)
        sync()

    def start_draft():
        nonlocal running
        if running or not active() or not copy_draft.isEnabled():
            return
        draft = copy_source()
        if draft is None:
            return
        ticket = generation
        running = True
        try:
            open_relief_rough_ball(window, _draft=draft,
                                   _source_current=lambda: ticket == generation and active() and copy_source() is draft)
        finally:
            running = False
            if isValid(dialog) and isValid(window) and window._operation_form is dialog:
                sync()

    def clear():
        nonlocal generation, pending, copy_binding
        generation += 1
        pending = None
        copy_binding = None
        retire_diagnostic()
        retire_reference()
        review.clear()
        probes.bind(None)
        tabs.setTabEnabled(1, False)
        status.setText(initial)
        error.clear()
        sync()

    def reject_page(message):
        clear()
        error.setText(message)

    def load_view(refreshing):
        nonlocal running, pending, copy_binding
        if (running or not active() or views.currentWidget() is not tabs
                or not (can_recalc if refreshing else can_load)):
            return
        running = True
        ticket = generation + 1

        def owns():
            return ticket == generation and active()

        try:
            clear()
            if not owns():
                return
            if refreshing:
                old, updated, _, saved = commands._refresh_saved_rough_ball_relief(operation_id, **guard)
            else:
                saved = commands._read_saved_rough_ball_relief(operation_id, **guard)
            if not owns():
                return
            if type(saved) is not relief_job.SavedRoughBallReliefSnapshot or saved.operation_id != operation_id:
                raise WorkbenchError("PREVIEW_MISMATCH", "结果不属于所选的平底粗与球头精复核项。")
            grid = commands._height_grid(doc, operation.grid_id)
            group = saved.preview
            relief_rough_ball.require_current(group, grid, row["parameters"], doc.id, doc.revision)
            if refreshing:
                scope = relief_job.ROUGH_BALL_REFRESH_SCOPE
                expected = replace(operation, source_hash=relief_job.source_hash(grid))
                if old is not operation or updated != expected:
                    raise WorkbenchError("PREVIEW_MISMATCH", "候选没有绑定同一原配方和当前原网格。")
                digest = relief_job.refresh_identity(operation, expected, doc.id, doc.revision, group.plan_hash, scope)
            else:
                scope = relief_job.ROUGH_BALL_SAVED_SCOPE
                digest = relief_job.saved_plan_identity(operation, group.plan_hash, scope)
            if saved.scope != scope or saved.plan_hash != digest:
                raise WorkbenchError("PREVIEW_MISMATCH", "复核摘要不属于所选工序、方案版本或当前读取方式。")
            if not owns():
                return
            review.bind(group, owns=owns, saved=saved)
            if owns() and review.saved is saved:
                if refreshing:
                    if updated != operation:
                        pending = saved
                    else:
                        status.setText("依赖已是最新，无需更新。")
                else:
                    probes.bind(saved)
                    tabs.setTabEnabled(1, True)
                    if owns() and saved_source() is saved:
                        copy_binding = saved, _SavedSetupDraft(doc, drawing, window._context_stamp(),
                                                              grid, operation.settings_json)
        except WorkbenchError as issue:
            if owns():
                clear()
                error.setText(f"{issue.code}：{issue}")
        finally:
            running = False
            if isValid(load):
                sync()

    def confirm():
        nonlocal running
        if (running or not active() or pending is None or review.saved is not pending
                or not apply.isEnabled()):
            return
        digest = pending.plan_hash
        running = True
        ticket = generation + 1

        def owns():
            return ticket == generation and active()

        try:
            clear()
            if not owns():
                return
            result = commands._confirm_rough_ball_relief_refresh(operation_id, **guard, refresh_hash=digest,
                                                                still_current=owns)
        except WorkbenchError as issue:
            if owns():
                error.setText(f"{issue.code}：{issue}")
            return
        finally:
            running = False
            if isValid(load):
                sync()
        if isValid(window) and window._operation_form is dialog:
            dialog.accept()
            window.status.setText("已在工程内存中更新原配方，可撤销；请另行保存工程文件。"
                                  if result["changed"] else "原配方无变化，不需要更新。")

    def inspect_eng():
        nonlocal running
        saved = saved_source()
        if running or not diagnose.isEnabled() or not active() or saved is None or tabs.currentWidget() is not review:
            return
        retire_diagnostic()
        original, mark = generation, eng_epoch

        def owns(view, when):
            return (isValid(eng_text) and original == generation and when == eng_epoch and active()
                    and saved_source() is saved and tabs.currentWidget() is view)

        running = True
        sync()
        error.clear()
        try:
            result = commands._rough_ball_eng_requirements(operation_id, saved.plan_hash, saved.preview.plan_hash,
                                                           **guard, reviewed=saved)
            if not owns(review, mark):
                return
            text = report_text(result, saved)
            if not owns(review, mark):
                return
            tabs.setTabEnabled(eng_tab, True)
            tabs.setCurrentWidget(diagnostic)
            if owns(diagnostic, mark+1):
                eng_text.setPlainText(text)
        except (WorkbenchError, AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError) as fault:
            if owns(review, mark) or owns(diagnostic, mark+1):
                clear()
                error.setText(failure_text(fault) if isinstance(fault, WorkbenchError) else
                              "未显示任何写出缺项 [PREVIEW_MISMATCH]：当前原两相诊断不完整。")
        finally:
            running = False
            if isValid(load):
                sync()

    def tab_changed(index):
        nonlocal eng_epoch
        if views.currentWidget() is reference:
            retire_reference()
        probes.retire()
        if index != 0:
            review.deselect()
        if index == eng_tab:
            eng_epoch += 1
        else:
            retire_diagnostic()
        sync()

    def back_from_eng():
        if not running and active() and tabs.currentWidget() is diagnostic:
            tabs.setCurrentWidget(review)

    def phase_changed(*_):
        if views.currentWidget() is reference:
            retire_reference()
            review._select_phase(review.phase.currentIndex())
        retire_diagnostic()

    _ownership(window, dialog, clear, review.table, status, error, load, recalc, apply, tabs, views,
               *review.owned_widgets(), *probes.controls(), diagnose, diagnostic, eng_text, eng_back,
               open_reference, copy_draft, *reference.controls())
    tabs.currentChanged.connect(tab_changed)
    review.phase.currentIndexChanged.connect(phase_changed)
    open_reference.clicked.connect(start_reference)
    copy_draft.clicked.connect(start_draft)
    load.clicked.connect(lambda: load_view(False))
    recalc.clicked.connect(lambda: load_view(True))
    apply.clicked.connect(confirm)
    diagnose.clicked.connect(inspect_eng)
    eng_back.clicked.connect(back_from_eng)
    review.table.page_rejected.connect(reject_page)
    sync()
    dialog.open()
