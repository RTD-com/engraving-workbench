"""Explicit, non-persistent Qt view of a frozen independent flat/ball group."""

from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget
from shiboken6 import isValid

from . import relief_rough_ball
from .document import WorkbenchError
from .relief_finishing_panel import _text
from .relief_process_panel import ProcessReview, _button, _ownership
from .relief_two_tool_panel import _close_buttons, _declare, _setup_controls, _window_guard

MENU_TITLE = "平底粗与球头精独立预览…"
DIALOG_TITLE = "平底粗与球头精独立预览（只读）"
_PREFIX = "reliefRoughBall"
_LABELS = {"rough": "平底粗相", "finish": "球头精相"}
_TOOLS = {"rough": "平底刀", "finish": "球头刀"}
_MOTIONS = {"approach": "竖直进刀（非扫描）", "cut": "真实扫描切段",
            "connect": "虚拟横移（非切削）", "retract": "竖直退刀（非切削）"}
_EXTRA = ("原 S19 动作号", "平底间隙上界 (mm)", "球尖下界 (mm)", "名义球面间隙上界 (mm)")


@dataclass(frozen=True, slots=True)
class _PhasePage:
    group: relief_rough_ball.RoughBallReview
    phase: str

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
        report = self.group.page(self.phase, offset, limit)
        self.group.require_page(report, self.phase, offset, limit)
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


def _summarize(label, operand):
    data = operand.report()
    phase = data["phase"]
    spec, stage = data["setup"], data["stage"]
    tool = spec["tool"]
    note = (f"粗留量 {stage['allowance_mm']} mm" if phase == "rough" else
            f"从原料顶核下切 · 名义球面间隙上界 {data['residual']['max_upper_mm']} mm")
    label.setText(f"{_LABELS[phase]} · {stage['stage_id']} · {_TOOLS[phase]} {tool['tool_id']} / Ø{tool['diameter_mm']} mm\n"
                  f"行距 ≤ {spec['stepover_mm']}、段长 ≤ {spec['max_span_mm']}、虚拟安全 Z {spec['safety_z_mm']} mm\n"
                  f"{stage['layer_count']} 层 / {data['step_count']} 动作 · 下切 ≤ {stage['max_stepdown_mm']} mm · {note}")
    label.setToolTip(f"S19 来源摘要 {data['source_plan_hash']}\n专用相摘要 {data['phase_hash']}")


def open_relief_rough_ball(window):
    commands = window.commands
    guard, doc = commands.guard(), commands.document
    drawing = doc.drawing
    grids = commands.list_height_grids(guard["document_id"])["height_grids"]
    form = window._command_form(DIALOG_TITLE)
    if form is None:
        return
    dialog, layout, _ = form
    dialog.setObjectName(f"{_PREFIX}Dialog")
    dialog.resize(975, 640)
    tabs = QTabWidget(objectName=f"{_PREFIX}Tabs")
    layout.addWidget(tabs, 1)
    picker, common, phase_fields = _setup_controls(tabs, grids, _PREFIX, phase_labels=_LABELS, tool_labels=_TOOLS)
    current, active = _window_guard(window, dialog, doc, drawing, guard)

    result = QWidget()
    result_layout = QVBoxLayout(result)
    result_layout.addWidget(_text(f"{_PREFIX}Scope",
        "两相独立试算；球头精相从原料顶核下切，不借粗相去料。不计算跨相连接或换刀。"
        "名义间隙不是实际剩料、覆盖或设备验证。不保存、不输出。"))
    labels = QHBoxLayout()
    summaries = tuple(_text(f"{_PREFIX}{phase.title()}Summary") for phase in relief_rough_ball.PHASES)
    for summary in summaries:
        labels.addWidget(summary, 1)
    result_layout.addLayout(labels)
    binding = _text(f"{_PREFIX}Binding")
    result_layout.addWidget(binding)
    phase_picker = QComboBox(objectName=f"{_PREFIX}Phase")
    phase_picker.addItem("请选择已核阶段", None)
    for key, name in _LABELS.items():
        phase_picker.addItem(name, key)
    result_layout.addWidget(phase_picker)
    review = _Table(lambda: active() and group is not None and tabs.currentIndex() == 1
                    and phase_picker.currentData() in relief_rough_ball.PHASES)
    result_layout.addWidget(review, 1)
    tabs.addTab(result, "两相对照与动作")
    error = _text("error")
    layout.addWidget(error)
    buttons = _close_buttons(dialog, layout)
    prepare = _button(buttons, f"{_PREFIX}Prepare", "计算独立粗精预览")
    prepare.setDefault(False)

    generation = 0
    running = False
    group = None

    def clear_phase():
        with QSignalBlocker(phase_picker):
            phase_picker.setCurrentIndex(0)
        review.clear()

    def clear():
        nonlocal group, generation
        generation += 1
        group = None
        clear_phase()
        phase_picker.setEnabled(False)
        for key, caption in _LABELS.items():
            phase_picker.setItemText(phase_picker.findData(key), caption)
        for label in (binding, *summaries):
            label.clear()
            label.setToolTip("")
        tabs.setTabEnabled(1, False)
        error.clear()

    def compute():
        nonlocal running, group
        if running or not active():
            return
        clear()
        ticket = generation
        running = True
        prepare.setEnabled(False)
        try:
            grid_id = picker.currentData()
            if grid_id is None:
                raise ValueError("请明确选择同一原生高度网格。")
            spec = _declare(common, phase_fields, tool_kinds=("flat_end", "ball_end"))
            snapshot = commands._relief_rough_ball_snapshot(grid_id, spec, **guard)
            if ticket != generation or not active():
                return
            relief_rough_ball.require_current(snapshot, commands._height_grid(doc, grid_id), spec, doc.id, doc.revision)
            if ticket != generation or not active():
                return
            group = snapshot
            for key, label, operand in zip(_LABELS, summaries, group.operands, strict=True):
                _summarize(label, operand)
                tool_id = operand.source.parameters["tool"]["tool_id"]
                phase_picker.setItemText(phase_picker.findData(key), f"{_LABELS[key]} · {tool_id}")
            setup = group.operands[0].source.parameters
            frame = setup["frame"]
            binding.setText(f"共同工件框 {frame['frame_id']} · 原点图纸 XY {frame['origin_drawing_xy_mm']} mm"
                            f" · 料顶设计 Z {frame['design_height_at_stock_top_mm']} mm"
                            f" · 毛坯 {group.stock_id} / {group.material_id}\n"
                            f"工件矩形 {setup['bounds_work_mm']} mm · 厚度 {setup['stock_thickness_mm']} mm")
            binding.setToolTip(f"网格 {grid_id}\n工程修订 {doc.revision}\n完整组摘要 {group.plan_hash}")
            if ticket == generation and active():
                phase_picker.setEnabled(True)
                tabs.setTabEnabled(1, True)
                tabs.setCurrentIndex(1)
        except (ValueError, WorkbenchError, OverflowError) as issue:
            if ticket == generation and active():
                clear()
                error.setText(f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue))
        finally:
            running = False
            if isValid(prepare):
                prepare.setEnabled(current())

    def select_phase(_index):
        phase = phase_picker.currentData()
        if group is not None and tabs.currentIndex() == 1 and active() and phase in relief_rough_ball.PHASES:
            review.show_snapshot(_PhasePage(group, phase))
        else:
            review.clear()

    def reject_page(message):
        clear()
        error.setText(message)

    fields = (*common.values(), *(field for controls in phase_fields for field in controls.values()))
    _ownership(window, dialog, clear, review, tabs, phase_picker, picker, binding, error, prepare, *summaries, *fields)
    prepare.clicked.connect(compute)
    for field in fields:
        field.textChanged.connect(clear)
    picker.currentIndexChanged.connect(clear)
    tabs.currentChanged.connect(lambda index: clear_phase() if index != 1 else None)
    phase_picker.currentIndexChanged.connect(select_phase)
    review.page_rejected.connect(reject_page)
    clear()
    dialog.open()
