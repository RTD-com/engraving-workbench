"""Human input and read-only paging for one frozen rectangular two-tool review."""

from dataclasses import dataclass, replace
import json
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialogButtonBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import relief_finishing, relief_job, relief_process, relief_two_tools
from .cam_operation_panel import operation_status_text
from .document import TwoToolReliefOperation, WorkbenchError
from .relief_finishing_panel import _FIELDS, _settings, _strict_mm, _text
from .relief_process_panel import ProcessReview, _SAVED_REASONS, _button, _labelled, _ownership
from .relief_two_tool_probe_panel import TwoToolProbePanel

MENU_TITLE = "浮雕双刀独立试算…"
DIALOG_TITLE = "浮雕双刀独立试算（只读）"
SAVED_DIALOG_TITLE = "已存浮雕双刀离线复核（只读）"
_PREFIX = "reliefTwoTool"
_PHASE_LABELS = {"rough": "粗加工", "finish": "精加工"}
_TOOL_FIELDS = {"ToolId", "Diameter", "Stepover", "MaxSpan", "SafetyZ"}


def _row(form, entries, prefix):
    row = QHBoxLayout()
    fields = {key: _labelled(row, key, title, prefix=prefix) for key, title in entries}
    form.addRow(row)
    return fields


def _stage(fields, phase):
    stage_id = fields["StageId"].text().strip()
    if not stage_id:
        raise ValueError(f"请明确填写{_PHASE_LABELS[phase]}阶段 ID。")
    step = _strict_mm(fields["Stepdown"].text().strip(), "单层最大下切")
    result = {"kind": phase, "stage_id": stage_id, "enabled": True, "max_stepdown_mm": step}
    if phase == "rough":
        result["allowance_mm"] = _strict_mm(fields["Allowance"].text().strip(), "粗加工留量")
    return result


def _declare(common, phase_fields, *, tool_kinds=("flat_end", "flat_end")):
    label = {}
    for key, name in (("StockId", "毛坯 ID"), ("MaterialId", "材质 ID")):
        label[key] = common[key].text().strip()
        if not label[key]:
            raise ValueError(f"请明确填写{name}。")
    setup_fields = {key: value for key, value in common.items() if key not in label}
    phases = []
    for phase, fields, kind in zip(relief_two_tools.PHASES, phase_fields, tool_kinds, strict=True):
        scoped = {key: fields[key] for key in _TOOL_FIELDS}
        try:
            setup = _settings(setup_fields | scoped, strict_mm=True, tool_kind=kind)
            phases.append({"setup": setup, "stage": _stage(fields, phase)})
        except ValueError as issue:
            raise ValueError(f"{_PHASE_LABELS[phase]}：{issue}") from issue
    return {"stock_id": label["StockId"], "material_id": label["MaterialId"], "phases": phases}


def _check_snapshot(snapshot, grid_id, spec, guard):
    stock, material, inputs = relief_two_tools.parameters(spec)
    if (not isinstance(snapshot, relief_two_tools.TwoToolPreview) or len(snapshot.phases) != len(inputs)
            or (snapshot.stock_id, snapshot.material_id) != (stock, material)):
        raise WorkbenchError("PREVIEW_MISMATCH", "双刀结果不属于所选毛坯和本次明确声明。")
    for phase, (setup, stage) in zip(snapshot.phases, inputs, strict=True):
        path = phase.snapshot
        source = path.source
        if ((source.document_id, source.revision, source.grid_id) != (guard["document_id"], guard["expected_revision"], grid_id)
                or source.scope != relief_finishing.SCOPE or source.parameters != setup
                or len(path.stages) != 1 or path.stages[0].stage != stage
                or source.boundary_id != relief_finishing.boundary_identity(setup)
                or path.plan_hash != relief_process.plan_identity(source, path.stages, path.steps)
                or phase.phase_hash != relief_two_tools.phase_identity(path)):
            raise WorkbenchError("PREVIEW_MISMATCH", "双刀分相结果与本次刀具、网格、阶段或真实动作不符。")
    if snapshot.plan_hash != relief_two_tools.assemble(stock, material, *snapshot.phases).plan_hash:
        raise WorkbenchError("PREVIEW_MISMATCH", "双刀结果的复核组摘要不符。")


@dataclass(frozen=True, slots=True)
class _PhasePage:
    group: relief_two_tools.TwoToolPreview
    phase: str
    saved: relief_job.SavedTwoToolReliefSnapshot | None = None
    refresh: tuple[str, str] | None = None

    @property
    def _operand(self):
        return self.group.phases[relief_two_tools.PHASES.index(self.phase)].snapshot

    @property
    def source(self):
        return self._operand.source

    @property
    def steps(self):
        return self._operand.steps

    def page(self, offset, limit):
        if self.saved is not None:
            report = self.saved.page(self.phase, offset, limit)
        elif self.refresh is not None:
            report = relief_job.two_tool_refresh_page(self.group, *self.refresh, self.phase, offset, limit)
        else:
            report = self.group.page(self.phase, offset, limit)
        actual = self._operand.page(offset, limit)
        expected = {key: actual[key] for key in ("document_id", "revision", "grid_id", "boundary_id",
                                                 "step_count", "offset", "next_offset", "steps")}
        expected.update(scope=relief_two_tools.SCOPE, plan_hash=self.group.plan_hash, phase=self.phase,
                        phases=[lane.report() for lane in self.group.phases], inter_phase_connection=None,
                        phase_order=list(relief_two_tools.PHASES), stock_id=self.group.stock_id,
                        material_id=self.group.material_id, units="mm", schema_version=1,
                        stock_transition_verified=False, tool_change_planned=False, writes_files=False,
                        coverage_verified=False, machine_ready=False, physical_verified=False)
        if self.saved is not None:
            expected.update(scope=relief_job.TWO_TOOL_SAVED_SCOPE, operation_id=self.saved.operation_id,
                            review_only=True, preview_plan_hash=self.group.plan_hash, plan_hash=self.saved.plan_hash)
        elif self.refresh is not None:
            operation_id, digest = self.refresh
            expected.update(scope=relief_job.TWO_TOOL_REFRESH_SCOPE, operation_id=operation_id,
                            review_only=True, plan_hash=digest)
        if not isinstance(report, dict) or any(k not in report or report[k] != v for k, v in expected.items()):
            raise WorkbenchError("PREVIEW_MISMATCH", "动作页不属于本次已核的双刀阶段，已清除结果。")
        return report | {"stages": actual["stages"]}


def _compare(label, phase):
    info = phase.report()
    stage, setup = info["stage"], info["setup"]
    tool = setup["tool"]
    cuts = [point for step in phase.snapshot.source.steps if step.motion == "cut"
            for point in (step.start_mm, step.end_mm)]
    xmin, xmax = min(p[0] for p in cuts), max(p[0] for p in cuts)
    ymin, ymax = min(p[1] for p in cuts), max(p[1] for p in cuts)
    allowance = (f" · 留量 {stage['allowance_mm']} mm" if stage["kind"] == "rough"
                 else " · 下切从原料顶核对")
    label.setText(
        f"{_PHASE_LABELS[stage['kind']]} {stage['stage_id']} · 平底刀 {tool['tool_id']} / 直径 {tool['diameter_mm']} mm\n"
        f"实际切削刀心 X {xmin} 至 {xmax}、Y {ymin} 至 {ymax} mm\n"
        f"行距 ≤ {setup['stepover_mm']} mm · 段长 ≤ {setup['max_span_mm']} mm · 虚拟安全 Z {setup['safety_z_mm']} mm\n"
        f"{stage['layer_count']} 层 · {info['step_count']} 动作 · 层下切 ≤ {stage['max_stepdown_mm']} mm{allowance}"
    )
    label.setToolTip(f"本道 S19 来源摘要 {info['s19_source_hash']}\n本道独立阶段摘要 {info['phase_hash']}")


class _TwoPhaseReview(QWidget):
    """One table/pager for a complete trial, saved review, or refresh candidate."""

    def __init__(self, active):
        super().__init__()
        self._active = active
        self.group = self.saved = self.refresh = None
        display = QVBoxLayout(self)
        display.addWidget(_text(f"{_PREFIX}Scope",
                                "两把刀各自试算，精相不借粗相已去料；没有跨刀连接或换刀。"
                                "只供离线复核，不证明真实去料、整域覆盖或设备安全，不输出文件。"))
        pair = QHBoxLayout()
        self.summaries = tuple(_text(f"{_PREFIX}{phase.title()}Summary") for phase in relief_two_tools.PHASES)
        for summary in self.summaries:
            pair.addWidget(summary, 1, Qt.AlignmentFlag.AlignTop)
        display.addLayout(pair)
        self.binding = _text(f"{_PREFIX}Binding")
        display.addWidget(self.binding)
        self.phases = QComboBox(objectName=f"{_PREFIX}Phase")
        self.phases.setAccessibleName("明确选择要翻阅的独立阶段")
        self.phases.addItem("请选择要查看的阶段", None)
        for phase in relief_two_tools.PHASES:
            self.phases.addItem(_PHASE_LABELS[phase], phase)
        display.addWidget(self.phases)
        self.review = ProcessReview(lambda: self._active() and self.group is not None
                                   and self.phases.currentData() in relief_two_tools.PHASES)
        display.addWidget(self.review, 1)
        self.phases.currentIndexChanged.connect(self._show_phase)
        self.clear()

    def clear(self):
        self.group = self.saved = self.refresh = None
        self.deselect_phase()
        self.phases.setEnabled(False)
        self.binding.clear()
        self.binding.setToolTip("")
        for summary in self.summaries:
            summary.clear()
            summary.setToolTip("")

    def deselect_phase(self):
        with QSignalBlocker(self.phases):
            self.phases.setCurrentIndex(0)
        self.review.clear()

    def bind(self, group, *, saved=None, refresh=None):
        self.group, self.saved, self.refresh = group, saved, refresh
        for label, phase in zip(self.summaries, group.phases, strict=True):
            _compare(label, phase)
        if saved is not None:
            self.binding.setText("已存配方 · 按当前原网格复核")
            self.binding.setToolTip(f"已存读取摘要 {saved.plan_hash}\n当前完整组摘要 {group.plan_hash}")
        elif refresh is not None:
            self.binding.setText("过期配方重算候选 · 尚未更新原工序")
            self.binding.setToolTip(f"重算确认摘要 {refresh[1]}\n当前完整组摘要 {group.plan_hash}")
        else:
            self.binding.setText("本次离线试算 · 尚未加入工程")
            self.binding.setToolTip(f"完整试算组摘要 {group.plan_hash}")
        self.phases.setEnabled(True)

    def _show_phase(self, _):
        if not self._active() or self.group is None or self.phases.currentData() is None:
            self.review.clear()
            return
        self.review.show_snapshot(_PhasePage(self.group, self.phases.currentData(), self.saved, self.refresh))

    def owned_widgets(self):
        return self.phases, self.binding, *self.summaries


@dataclass(frozen=True, slots=True)
class _Confirmation:
    grid_id: str
    settings_json: str
    group: relief_two_tools.TwoToolPreview
    request_id: str


def _close_buttons(dialog, layout):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close = buttons.button(QDialogButtonBox.StandardButton.Close)
    close.setAutoDefault(False)
    close.setDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return buttons


def _window_guard(window, dialog, doc, drawing, guard):
    def current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and window.commands.document is doc and doc.drawing is drawing and window.commands.guard() == guard)

    def active():
        return (current() and dialog.isVisible() and window.isVisible()
                and not (dialog.isMinimized() or window.isMinimized()))

    return current, active


def _setup_controls(tabs, grids, prefix, *, phase_labels=_PHASE_LABELS, tool_labels=None):
    """Common blank stock/frame and two explicitly declared stage input groups."""
    scroll = QScrollArea(objectName=f"{prefix}SetupScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    settings_page = QWidget(scroll)
    settings_layout = QVBoxLayout(settings_page)
    form = QFormLayout()
    settings_layout.addLayout(form)
    picker = QComboBox(objectName=f"{prefix}Grid")
    picker.addItem("请选择原生高度网格", None)
    for grid in grids:
        picker.addItem(f"{grid['name']} · {grid['nx']} × {grid['ny']}", grid["id"])
    form.addRow("共同高度网格", picker)
    common = _row(form, (("StockId", "毛坯 ID"), ("MaterialId", "材质 ID")), prefix)
    for group in _FIELDS:
        shared = [(key, title) for key, title in group if key not in _TOOL_FIELDS]
        if shared:
            common.update(_row(form, shared, prefix))
    settings_layout.addWidget(_text(f"{prefix}InputScope",
        "同一原网格、矩形毛坯和同向工件 XY；工件 Z=0 对应明确填写的料顶设计 Z。"
        "毫米，不填默认值；两阶段固定先粗后精。材质 ID 只是标签，不代表已设定进给、转速或设备参数。"))

    parallel = QHBoxLayout()
    phase_fields = []
    for phase in relief_two_tools.PHASES:
        phase_prefix = prefix + phase.title()
        box = QGroupBox(phase_labels[phase], objectName=f"{phase_prefix}Fields")
        phase_form = QFormLayout(box)
        entries = {key: title for group in _FIELDS for key, title in group if key in _TOOL_FIELDS}
        if tool_labels is not None:
            entries["ToolId"] = tool_labels[phase] + " ID"
        entries = {"StageId": "阶段 ID", **entries, "Stepdown": "单层最大下切"}
        if phase == "rough":
            entries["Allowance"] = "粗加工留量"
        controls = {}
        for key, title in entries.items():
            controls.update(_row(phase_form, ((key, title),), phase_prefix))
        phase_fields.append(controls)
        parallel.addWidget(box, 1)
    settings_layout.addLayout(parallel)
    settings_layout.addStretch(1)
    scroll.setWidget(settings_page)
    tabs.addTab(scroll, "明确设置")

    return picker, common, phase_fields


def open_relief_two_tool(window):
    commands = window.commands
    guard, doc = commands.guard(), commands.document
    drawing = doc.drawing
    grids = commands.list_height_grids(guard["document_id"])["height_grids"]
    if not grids:
        window.status.setText("请先创建或追加原生浮雕高度网格。")
        return
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.resize(975, 640)
    tabs = QTabWidget(objectName=f"{_PREFIX}Tabs")
    layout.addWidget(tabs, 1)
    picker, common, phase_fields = _setup_controls(tabs, grids, _PREFIX)

    current, active = _window_guard(window, dialog, doc, drawing, guard)
    results = _TwoPhaseReview(lambda: active() and tabs.currentIndex() == 1)
    tabs.addTab(results, "双刀对照与动作")
    tabs.setTabEnabled(1, False)
    error = _text("error")
    layout.addWidget(error)
    buttons = _close_buttons(dialog, layout)
    prepare = _button(buttons, f"{_PREFIX}Prepare", "计算双刀离线试算")
    save = _button(buttons, f"{_PREFIX}Save", "确认加入工程（仅配方）")
    save.setToolTip("只把本组已核的双刀设置加入工程内存，不保存轨迹或写盘；可撤销。")
    save.setEnabled(False)
    generation, running = 0, False
    pending = None

    def clear():
        nonlocal generation, pending
        generation += 1
        pending = None
        save.setEnabled(False)
        results.clear()
        tabs.setTabEnabled(1, False)
        error.clear()
        prepare.setEnabled(not running and current())

    def rejected_page(message):
        clear()
        error.setText(message)

    def tab_changed(index):
        if index != 1:
            results.deselect_phase()
        save.setEnabled(index == 1 and current() and not running and pending is not None)

    def compute():
        nonlocal pending, running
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
            spec = _declare(common, phase_fields)
            snapshot = commands._relief_two_tool_snapshot(grid_id, spec, **guard)
            if not owns():
                return
            _check_snapshot(snapshot, grid_id, spec, guard)
            if not owns():
                return
            results.bind(snapshot)
            if owns():
                tabs.setTabEnabled(1, True)
                tabs.setCurrentIndex(1)
            if owns() and results.group is snapshot:
                pending = _Confirmation(grid_id, relief_job.two_tool_settings_json(spec), snapshot, uuid4().hex)
        except (WorkbenchError, ValueError) as issue:
            if owns():
                clear()
                error.setText(f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue))
        finally:
            running = False
            if isValid(prepare):
                prepare.setEnabled(current())
                save.setEnabled(owns() and tabs.currentIndex() == 1 and pending is not None)

    def confirm():
        nonlocal running
        if (running or not active() or tabs.currentIndex() != 1 or pending is None
                or not save.isEnabled() or results.group is not pending.group):
            return
        draft = pending
        running = True
        ticket = generation + 1

        def owns():
            return ticket == generation and active()

        try:
            clear()
            if not owns():
                return
            commands._confirm_two_tool_relief_recipe(
                draft.grid_id, json.loads(draft.settings_json), **guard, plan_hash=draft.group.plan_hash,
                request_id=draft.request_id, still_current=owns)
        except WorkbenchError as issue:
            if owns():
                error.setText(f"{issue.code}：{issue}")
            return
        finally:
            running = False
            if isValid(prepare):
                prepare.setEnabled(current())
        if isValid(window) and window._operation_form is dialog:
            dialog.accept()
            window.status.setText("已将双刀离线复核配方加入工程内存，可撤销；请另行保存工程文件。")

    fields = (*common.values(), *phase_fields[0].values(), *phase_fields[1].values())
    _ownership(window, dialog, clear, results.review, picker, error, prepare, save, tabs,
               *results.owned_widgets(), *fields)
    prepare.clicked.connect(compute)
    save.clicked.connect(confirm)
    for field in fields:
        field.textChanged.connect(clear)
    picker.currentIndexChanged.connect(clear)
    tabs.currentChanged.connect(tab_changed)
    results.review.page_rejected.connect(rejected_page)
    dialog.open()


def open_saved_two_tool_relief(window, row, guard):
    commands = window.commands
    if row["kind"] != relief_job.TWO_TOOL_KIND or guard != commands.guard():
        return
    doc, operation_id = commands.document, row["operation_id"]
    drawing = doc.drawing
    operation = next((item for item in drawing.cam_operations if item.id == operation_id), None)
    if (type(operation) is not TwoToolReliefOperation or operation.grid_id != row["grid_id"]
            or operation.enabled != row["enabled"] or json.loads(operation.settings_json) != row["parameters"]):
        return
    widgets = window._command_form(SAVED_DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(975, 570)
    form.addRow("双刀离线复核项 ID", _text(f"{_PREFIX}OperationId", operation_id))
    form.addRow("原高度网格 ID", _text(f"{_PREFIX}SavedGrid", row["grid_id"]))
    form.addRow("原毛坯／材质 ID", _text(f"{_PREFIX}SavedStock",
                                     f"{row['parameters']['stock_id']} / {row['parameters']['material_id']}"))
    initial = operation_status_text(row)
    for reason in row["stale_reasons"]:
        initial += " " + _SAVED_REASONS.get(reason, "保存的配方依赖已变化。")
    if not row["enabled"]:
        initial += "。请先明确启用；停用期间不进行双相计算。"
    if row["dependency_status"] != "current":
        initial += " 原配方绑定不一致，不能重算。"
    status, error = _text(f"{_PREFIX}SavedStatus", initial), _text("error")
    layout.addWidget(status)
    current, active = _window_guard(window, dialog, doc, drawing, guard)
    tabs = QTabWidget(objectName=f"{_PREFIX}SavedTabs")
    results = _TwoPhaseReview(lambda: active() and tabs.currentIndex() == 0)
    probes = TwoToolProbePanel(commands, guard, lambda saved: active() and tabs.currentIndex() == 1
                               and results.saved is saved, tabs)
    tabs.addTab(results, "独立动作对照")
    tabs.addTab(probes, "同点独立名义对照")
    tabs.setTabEnabled(1, False)
    layout.addWidget(tabs, 1)
    layout.addWidget(error)
    buttons = _close_buttons(dialog, layout)
    load = _button(buttons, f"{_PREFIX}LoadSaved", "读取已存双刀复核")
    recalc = _button(buttons, f"{_PREFIX}Refresh", "仅重算并查看两相候选")
    apply = _button(buttons, f"{_PREFIX}ApplyRefresh", "确认更新原双刀复核项")
    can_load = row["enabled"] and not row["stale"]
    can_recalc = (row["enabled"] and row["stale"] and row["dependency_status"] == "current"
                  and "MISSING_OPERATION_GRID" not in row["stale_reasons"])
    generation, running = 0, False
    pending = None

    def sync():
        available = not running and current()
        load.setEnabled(available and can_load)
        recalc.setEnabled(available and can_recalc)
        apply.setEnabled(available and pending is not None and results.refresh == (operation_id, pending))

    def clear():
        nonlocal generation, pending
        generation += 1
        pending = None
        results.clear()
        bind_probes(None)
        status.setText(initial)
        error.clear()
        sync()

    def rejected_page(message):
        clear()
        error.setText(message)

    def load_view(refreshing):
        nonlocal running, pending
        if running or not active() or not (can_recalc if refreshing else can_load):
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
                old, updated, _, group, digest = commands._refresh_saved_two_tool_relief(operation_id, **guard)
                if not owns():
                    return
                grid = commands._height_grid(doc, operation.grid_id)
                expected = replace(operation, source_hash=relief_job.source_hash(grid))
                _check_snapshot(group, operation.grid_id, row["parameters"], guard)
                if (old is not operation or updated != expected
                        or digest != relief_job.refresh_identity(operation, expected, doc.id, doc.revision,
                                                                 group.plan_hash, relief_job.TWO_TOOL_REFRESH_SCOPE)):
                    raise WorkbenchError("PREVIEW_MISMATCH", "重算候选不属于当前所选双刀复核项。")
                if owns():
                    results.bind(group, refresh=(operation_id, digest))
                if owns() and results.group is group:
                    if updated != old:
                        pending = digest
                    else:
                        status.setText("依赖已是最新，无需更新。")
            else:
                saved = commands._read_saved_two_tool_relief(operation_id, **guard)
                if not owns():
                    return
                if not isinstance(saved, relief_job.SavedTwoToolReliefSnapshot):
                    raise WorkbenchError("PREVIEW_MISMATCH", "需要当前正式保存的双刀复核组。")
                _check_snapshot(saved.preview, operation.grid_id, row["parameters"], guard)
                if (saved.operation_id != operation_id
                        or saved.plan_hash != relief_job.saved_plan_identity(operation, saved.preview.plan_hash,
                                                                           relief_job.TWO_TOOL_SAVED_SCOPE)):
                    raise WorkbenchError("PREVIEW_MISMATCH", "已存读取摘要不属于当前所选双刀复核项。")
                if owns():
                    results.bind(saved.preview, saved=saved)
                if owns() and results.saved is saved:
                    bind_probes(saved)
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
        if (running or not active() or pending is None or not apply.isEnabled()
                or results.refresh != (operation_id, pending)):
            return
        digest = pending
        running = True
        ticket = generation + 1

        def owns():
            return ticket == generation and active()

        try:
            clear()
            if not owns():
                return
            result = commands._confirm_two_tool_relief_refresh(operation_id, **guard, refresh_hash=digest,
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
            window.status.setText("已更新原双刀复核项，可撤销；请另行保存工程文件。" if result["changed"]
                                  else "原双刀复核项无变化，不需要更新。")

    def bind_probes(saved):
        probes.bind(saved)
        tabs.setTabEnabled(1, saved is not None)

    def tab_changed(index):
        probes.retire()
        if index != 0:
            results.deselect_phase()

    _ownership(window, dialog, clear, results.review, status, error, load, recalc, apply, tabs,
               *results.owned_widgets(), *probes.controls())
    tabs.currentChanged.connect(tab_changed)
    load.clicked.connect(lambda: load_view(False))
    recalc.clicked.connect(lambda: load_view(True))
    apply.clicked.connect(confirm)
    results.review.page_rejected.connect(rejected_page)
    sync()
    dialog.open()
    if can_load:
        load_view(False)
