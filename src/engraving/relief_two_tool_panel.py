"""Human input and read-only paging for one frozen rectangular two-tool review."""

from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialogButtonBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import relief_finishing, relief_process, relief_two_tools
from .document import WorkbenchError
from .relief_finishing_panel import _FIELDS, _settings, _strict_mm, _text
from .relief_process_panel import ProcessReview, _button, _labelled, _ownership

MENU_TITLE = "浮雕双刀独立试算…"
DIALOG_TITLE = "浮雕双刀独立试算（只读）"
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


def _declare(common, phase_fields):
    label = {}
    for key, name in (("StockId", "毛坯 ID"), ("MaterialId", "材质 ID")):
        label[key] = common[key].text().strip()
        if not label[key]:
            raise ValueError(f"请明确填写{name}。")
    setup_fields = {key: value for key, value in common.items() if key not in label}
    phases = []
    for phase, fields in zip(relief_two_tools.PHASES, phase_fields, strict=True):
        scoped = {key: fields[key] for key in _TOOL_FIELDS}
        try:
            phases.append({"setup": _settings(setup_fields | scoped, strict_mm=True), "stage": _stage(fields, phase)})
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
        report = self.group.page(self.phase, offset, limit)
        actual = self._operand.page(offset, limit)
        expected = {key: actual[key] for key in ("document_id", "revision", "grid_id", "boundary_id",
                                                 "step_count", "offset", "next_offset", "steps")}
        expected.update(scope=relief_two_tools.SCOPE, plan_hash=self.group.plan_hash, phase=self.phase,
                        phases=[lane.report() for lane in self.group.phases], inter_phase_connection=None,
                        stock_transition_verified=False, tool_change_planned=False, writes_files=False,
                        machine_ready=False, physical_verified=False)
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
    scroll = QScrollArea(objectName=f"{_PREFIX}SetupScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    settings_page = QWidget(scroll)
    settings_layout = QVBoxLayout(settings_page)
    form = QFormLayout()
    settings_layout.addLayout(form)
    picker = QComboBox(objectName=f"{_PREFIX}Grid")
    picker.addItem("请选择原生高度网格", None)
    for grid in grids:
        picker.addItem(f"{grid['name']} · {grid['nx']} × {grid['ny']}", grid["id"])
    form.addRow("共同高度网格", picker)
    common = _row(form, (("StockId", "毛坯 ID"), ("MaterialId", "材质 ID")), _PREFIX)
    for group in _FIELDS:
        shared = [(key, title) for key, title in group if key not in _TOOL_FIELDS]
        if shared:
            common.update(_row(form, shared, _PREFIX))
    settings_layout.addWidget(_text(f"{_PREFIX}InputScope",
        "同一原网格、矩形毛坯和同向工件 XY；工件 Z=0 对应明确填写的料顶设计 Z。"
        "毫米，不填默认值；两阶段固定先粗后精。材质 ID 只是标签，不代表已设定进给、转速或设备参数。"))

    parallel = QHBoxLayout()
    phase_fields = []
    for phase in relief_two_tools.PHASES:
        prefix = _PREFIX + phase.title()
        box = QGroupBox(_PHASE_LABELS[phase], objectName=f"{prefix}Fields")
        phase_form = QFormLayout(box)
        entries = {key: title for group in _FIELDS for key, title in group if key in _TOOL_FIELDS}
        entries = {"StageId": "阶段 ID", **entries, "Stepdown": "单层最大下切"}
        if phase == "rough":
            entries["Allowance"] = "粗加工留量"
        controls = {}
        for key, title in entries.items():
            controls.update(_row(phase_form, ((key, title),), prefix))
        phase_fields.append(controls)
        parallel.addWidget(box, 1)
    settings_layout.addLayout(parallel)
    settings_layout.addStretch(1)
    scroll.setWidget(settings_page)
    tabs.addTab(scroll, "明确设置")

    results = QWidget(tabs)
    display = QVBoxLayout(results)
    display.addWidget(_text(f"{_PREFIX}Scope", "两把刀各自试算。精相不借粗相已去料；没有跨刀连接或换刀，"
                            "不证明真实去料、整域覆盖或设备安全，也不保存工序或输出。"))
    pair = QHBoxLayout()
    summaries = tuple(_text(f"{_PREFIX}{phase.title()}Summary") for phase in relief_two_tools.PHASES)
    for summary in summaries:
        pair.addWidget(summary, 1, Qt.AlignmentFlag.AlignTop)
    display.addLayout(pair)
    phases = QComboBox(objectName=f"{_PREFIX}Phase")
    phases.setAccessibleName("明确选择要翻阅的独立阶段")
    phases.addItem("请选择要查看的阶段", None)
    for phase in relief_two_tools.PHASES:
        phases.addItem(_PHASE_LABELS[phase], phase)
    display.addWidget(phases)
    tabs.addTab(results, "双刀对照与动作")
    tabs.setTabEnabled(1, False)
    error = _text("error")
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close = buttons.button(QDialogButtonBox.StandardButton.Close)
    close.setAutoDefault(False)
    close.setDefault(False)
    prepare = _button(buttons, f"{_PREFIX}Prepare", "计算双刀离线试算")
    prepare.setDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    generation, running = 0, False
    group = None

    def current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.document is doc and doc.drawing is drawing and commands.guard() == guard)

    def active():
        return current() and dialog.isVisible() and window.isVisible() and not (dialog.isMinimized() or window.isMinimized())

    def result_active():
        return active() and group is not None and tabs.currentIndex() == 1 and phases.currentData() is not None

    review = ProcessReview(result_active)
    display.addWidget(review, 1)

    def clear():
        nonlocal generation, group
        generation += 1
        group = None
        review.clear()
        with QSignalBlocker(phases):
            phases.setCurrentIndex(0)
        phases.setEnabled(False)
        for summary in summaries:
            summary.clear()
            summary.setToolTip("")
        tabs.setTabEnabled(1, False)
        error.clear()
        prepare.setEnabled(not running and current())

    def rejected_page(message):
        clear()
        error.setText(message)

    def show_phase(_):
        if not result_active():
            review.clear()
            return
        chosen = phases.currentData()
        ticket = generation
        lane = _PhasePage(group, chosen)
        review.show_snapshot(lane)
        if (isValid(review) and review.snapshot is lane
                and (ticket != generation or not result_active() or phases.currentData() != chosen)):
            review.clear()

    def tab_changed(index):
        if index != 1:
            review.clear()
            with QSignalBlocker(phases):
                phases.setCurrentIndex(0)

    def compute():
        nonlocal group, running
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
            prepare.setEnabled(False)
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
            group = snapshot
            for label, phase in zip(summaries, group.phases, strict=True):
                _compare(label, phase)
            if owns():
                phases.setEnabled(True)
                tabs.setTabEnabled(1, True)
                tabs.setCurrentIndex(1)
        except (WorkbenchError, ValueError) as issue:
            if owns():
                clear()
                error.setText(f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue))
        finally:
            running = False
            if isValid(prepare):
                prepare.setEnabled(current())

    fields = (*common.values(), *phase_fields[0].values(), *phase_fields[1].values())
    _ownership(window, dialog, clear, review, picker, error, prepare, tabs, phases, *summaries, *fields)
    prepare.clicked.connect(compute)
    for field in fields:
        field.textChanged.connect(clear)
    picker.currentIndexChanged.connect(clear)
    phases.currentIndexChanged.connect(show_phase)
    tabs.currentChanged.connect(tab_changed)
    review.page_rejected.connect(rejected_page)
    phases.setEnabled(False)
    dialog.open()
