"""Review the bounded S20 snapshot on desktop without building a second plan."""

from dataclasses import dataclass, replace
import json
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import relief_job
from .cam_operation_panel import operation_status_text
from .document import KeepoutReliefOperation, LReliefOperation, ReliefOperation, WorkbenchError
from .relief_finishing import (
    KEEP_OUT_SCOPE as KEEP_OUT_FINISHING_SCOPE, KEEP_OUT_VERIFICATION, KEEP_OUT_WITNESS_NAMES,
    L_SCOPE as L_FINISHING_SCOPE, SCOPE as RECTANGULAR_FINISHING_SCOPE,
)
from .relief_finishing_panel import (
    ResidualPlot, _CUTOUT_FIELDS, _FIELDS, _KEEPOUT_FIELDS, _KEEPOUT_HINT, _KEEPOUT_TITLE, _ORTHOGONAL_L, _RECTANGLE,
    _RECTANGULAR_KEEPOUT, _FormVisibility, _WITNESS_LABELS, _cut_info, _keepout_inputs, _require_current_snapshot,
    _settings, _strict_mm, _text, _update_witness_picker,
)
from .relief_job import KIND, SavedReliefSnapshot
from .relief_process import CONNECTION, KEEP_OUT_SCOPE, L_SCOPE, ProcessSnapshot, keepout_layer_layout, parameters, plan_identity

MENU_TITLE = "浮雕粗精分层预览…"
DIALOG_TITLE = "浮雕粗精分层预览"
SAVED_TITLE = "保存的浮雕工序（只读）"
SAVED_L_TITLE = "保存的 L 形浮雕工序（只读）"
SAVED_KEEPOUT_TITLE = "保存的矩形保留框浮雕工序（只读）"
PAGE_SIZE = 25
_PHASES = {"rough": "粗加工", "finish": "精加工"}
_MOTIONS = {"approach": "垂直进入", "cut": "切削预览", "retract": "虚拟抬刀", "connect": "虚拟横移"}


def _xyz(values):
    return ", ".join(map(str, values))


class ProcessReview(QWidget):
    keepout_invalidated = Signal()
    page_rejected = Signal(str)

    def __init__(self, is_current):
        super().__init__(objectName="reliefProcessReview")
        self._is_current = is_current
        self.snapshot: ProcessSnapshot | SavedReliefSnapshot | None = None
        self.offset: int | None = None
        self._generation = 0
        self._keepout_layers = {}
        self._keepout_actions = {}
        self.summary = _text("reliefProcessSummary")
        self.layers = QComboBox(objectName="reliefProcessLayers")
        self.layers.setAccessibleName("跳转到已计算的工序层")
        self.layers.currentIndexChanged.connect(self._jump)
        self.table = QTableWidget(0, 7, objectName="reliefProcessSteps")
        self.table.setHorizontalHeaderLabels(("动作 / 序号", "工序 / 层", "行 / 切段", "起点工件 XYZ (mm)",
                                              "末点工件 XYZ (mm)", "前层名义 Z (mm)", "名义下切上界 / 上限 (mm)"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        for col, width in enumerate((92, 140, 80, 220, 220, 120, 185)):
            self.table.setColumnWidth(col, width)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(145)
        self.page_text = _text("reliefProcessPage")
        self.previous = QPushButton("上一页", objectName="reliefProcessPrevious")
        self.next = QPushButton("下一页", objectName="reliefProcessNext")
        for delta, button in ((-PAGE_SIZE, self.previous), (PAGE_SIZE, self.next)):
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, step=delta: self._move(step))
        navigation = QHBoxLayout()
        navigation.addWidget(self.page_text, 1)
        navigation.addWidget(self.previous)
        navigation.addWidget(self.next)
        view = QVBoxLayout(self)
        view.setContentsMargins(0, 0, 0, 0)
        view.addWidget(self.summary)
        view.addWidget(self.layers)
        body = QHBoxLayout()
        body.addWidget(self.table, 3)
        self.keepout_panel = QWidget(objectName="reliefProcessKeepoutReview")
        keepout = QVBoxLayout(self.keepout_panel)
        keepout.setContentsMargins(0, 0, 0, 0)
        self.keepout_plot = ResidualPlot("reliefProcessKeepoutPlot")
        self.keepout_plot.setMinimumHeight(130)
        self.keepout_witness = QComboBox(objectName="reliefProcessKeepoutWitness")
        self.keepout_witness.setAccessibleName("本粗精工序层的保留框四侧实际切段")
        self.keepout_detail = _text("reliefProcessKeepoutDetail")
        for widget in (self.keepout_plot, self.keepout_witness, self.keepout_detail):
            keepout.addWidget(widget)
        self.keepout_plot.probed.connect(self._keepout_picked)
        self.keepout_witness.currentIndexChanged.connect(self._locate_keepout)
        body.addWidget(self.keepout_panel, 2)
        view.addLayout(body, 1)
        view.addLayout(navigation)
        self.clear()

    def clear(self):
        self._generation += 1
        self.snapshot = None
        self.offset = None
        self._keepout_layers = {}
        self._keepout_actions = {}
        self.keepout_plot.set_snapshot(None)
        _update_witness_picker(self.keepout_witness)
        self.keepout_detail.clear()
        self.keepout_panel.hide()
        self.summary.clear()
        self.summary.setToolTip("")
        self.page_text.clear()
        self.table.setRowCount(0)
        with QSignalBlocker(self.layers):
            self.layers.clear()
            self.layers.addItem("跳转到工序层…", None)
        for control in (self.layers, self.previous, self.next):
            control.setEnabled(False)

    def show_snapshot(self, snapshot: ProcessSnapshot | SavedReliefSnapshot, *, keepout_layers=None,
                      keepout_refresh=False):
        if not self._is_current():
            return
        self.clear()
        self.snapshot = snapshot
        first = self._current_page(snapshot, 0)
        if first is None:
            return
        self._keepout_layers = keepout_layers or {}
        summaries = []
        with QSignalBlocker(self.layers):
            for stage in first["stages"]:
                info = f"{_PHASES[stage['kind']]} {stage['stage_id']}"
                limit = f"下切上限 {stage['max_stepdown_mm']} mm"
                allowance = f"，余量 {stage['allowance_mm']} mm" if stage["kind"] == "rough" else ""
                summaries.append(f"{info}：{stage['layer_count']} 层，{limit}{allowance}")
                for layer in stage["layers"]:
                    level = (f"层 Z={layer['floor_z_mm']} mm" if layer["floor_z_mm"] is not None
                             else "浮雕精加工表面")
                    self.layers.addItem(f"{info} · 第 {layer['layer_index'] + 1} 层 · {level}",
                                        layer["first_step_index"])
        self.layers.setEnabled(self.layers.count() > 1)
        l_trial = first["scope"] == L_SCOPE
        l_saved = first["scope"] == relief_job.L_SAVED_SCOPE
        keepout_review = bool(self._keepout_layers) and first["scope"] in (KEEP_OUT_SCOPE, relief_job.KEEP_OUT_SAVED_SCOPE)
        keepout_saved = first["scope"] == relief_job.KEEP_OUT_SAVED_SCOPE
        prefix = ("L 形加工域只读试算 · " if l_trial else "已存 L 形工序只读复核 · " if l_saved else "")
        if prefix:
            prefix += "两条原臂均有已核的实际切段。缺角未评估。"
        if keepout_review:
            title = ("已存矩形保留框工序只读复核" if keepout_saved else "原矩形保留框重算候选（尚未更新）"
                     if keepout_refresh else "矩形保留框粗精试算")
            prefix = f"{title} · 保留框已排除、未评估 · "
        self.summary.setText(prefix + " → ".join(summaries) + f"。共 {first['step_count']} 个动作。")
        if l_trial or l_saved or keepout_review:
            saved_identity = f"\n已存工序读取摘要 {first['plan_hash']}" if l_saved or keepout_saved else ""
            self.summary.setToolTip(f"修订 {first['revision']} · 网格 {first['grid_id']}\n"
                                    f"边界 {first['boundary_id']}\n"
                                    f"S19 来源摘要 {first['source_plan_hash']}\n"
                                    f"S20 分层摘要 {first.get('preview_plan_hash', first['plan_hash'])}{saved_identity}")
        self._draw(first)
        if keepout_review:
            self._show_keepout_layer()
            self.keepout_panel.show()

    def _current_page(self, snapshot, offset):
        self._generation += 1
        generation = self._generation
        try:
            page = snapshot.page(offset, PAGE_SIZE)
        except WorkbenchError as issue:
            if (isValid(self) and generation == self._generation
                    and self.snapshot is snapshot and self._is_current()):
                self.clear()
                self.page_rejected.emit(f"{issue.code}：{issue}")
            return None
        if (not isValid(self) or generation != self._generation
                or self.snapshot is not snapshot or not self._is_current()):
            return None
        process = snapshot.preview if isinstance(snapshot, SavedReliefSnapshot) else snapshot
        if process.source.scope == KEEP_OUT_FINISHING_SCOPE:
            source = process.source
            limit = offset + PAGE_SIZE
            expected = {"scope": KEEP_OUT_SCOPE, "units": "mm", "document_id": source.document_id,
                        "revision": source.revision,
                        "grid_id": source.grid_id, "boundary_id": source.boundary_id,
                        "source_plan_hash": source.plan_hash, "plan_hash": process.plan_hash, "offset": offset,
                        "setup": source.parameters, "source_scope": source.scope, "connection": CONNECTION,
                        "boundary_verification": KEEP_OUT_VERIFICATION, "physical_verified": False,
                        "coverage_verified": False, "machine_ready": False, "writes_files": False,
                        "source_keepout_witness_action_indices": dict(zip(
                            KEEP_OUT_WITNESS_NAMES, source.keepout_witnesses, strict=True)),
                        "stages": [stage.report() for stage in process.stages], "step_count": len(process.steps),
                        "next_offset": limit if limit < len(snapshot.steps) else None,
                        "steps": [row.report(i, source.grid_id, source.boundary_id)
                                  for i, row in enumerate(process.steps[offset:limit], offset)]}
            if isinstance(snapshot, SavedReliefSnapshot):
                expected.update(scope=relief_job.KEEP_OUT_SAVED_SCOPE, operation_id=snapshot.operation_id,
                                preview_plan_hash=process.plan_hash, plan_hash=snapshot.plan_hash)
            if not isinstance(page, dict) or any(page.get(key) != value for key, value in expected.items()):
                self.clear()
                self.summary.setText("PREVIEW_MISMATCH：保留框动作页不属于本次冻结的真实层与动作。")
                self.keepout_invalidated.emit()
                return None
        return page

    def _show_keepout_layer(self, start=None):
        if not self._keepout_layers or self.snapshot is None:
            return
        snapshot = self.snapshot.preview if isinstance(self.snapshot, SavedReliefSnapshot) else self.snapshot
        self._keepout_actions = {}
        details = "淡紫色虚线框为保留区，已排除、未评估。明确选择工序层才绘制该层切段。"
        rows = ()
        if start is not None:
            plan, layer, lead = self._keepout_layers[start]
            rows = tuple((index, step.line) for index, step in
                         enumerate(snapshot.steps[start:start + layer.step_count], start))
            self._keepout_actions = {
                start + lead + index: (name, index)
                for name, index in zip(KEEP_OUT_WITNESS_NAMES, snapshot.source.keepout_witnesses, strict=True)
            }
            details = (f"{plan.stage.stage_id} · 第 {layer.layer_index + 1} 层 · 只画实际切段。"
                       "颜色为保守离面间隙上界；保留区未评估，进退及虚拟横移只在表里。")
        self.keepout_plot.set_snapshot(snapshot.source, indexed_steps=rows)
        _update_witness_picker(self.keepout_witness, ((key, index) for index, (key, _) in self._keepout_actions.items()))
        self.keepout_detail.setText(details)

    def _keepout_picked(self, text):
        if self._is_current() and self.snapshot is not None and self._keepout_layers:
            with QSignalBlocker(self.keepout_witness):
                self.keepout_witness.setCurrentIndex(0)
            self.keepout_detail.setText(text)

    def _locate_keepout(self):
        index = self.keepout_witness.currentData()
        if self._is_current() and self.snapshot is not None and index in self._keepout_actions:
            key, source_index = self._keepout_actions[index]
            snapshot = self.snapshot
            offset = index // PAGE_SIZE * PAGE_SIZE
            if offset != self.offset:
                page = self._current_page(snapshot, offset)
                if page is None:
                    return
                self._draw(page)
            row = index - offset
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))
            actual = snapshot.steps[index]
            self.keepout_detail.setText(
                f"{_WITNESS_LABELS[key]} · {actual.stage.stage_id} 第 {actual.layer_index + 1} 层 · "
                f"对应 S19 来源动作 {source_index + 1}\n" + _cut_info(index, actual.line)
            )

    def _draw(self, page):
        self.offset = page["offset"]
        rows = page["steps"]
        stage_limits = {stage["stage_id"]: stage["max_stepdown_mm"] for stage in page["stages"]}
        self.table.clearSelection()
        self.table.setRowCount(len(rows))
        for table_row, step in enumerate(rows):
            prior = step["previous_nominal_z_mm"]
            drop = step["nominal_engaged_drop_upper_mm"]
            cells = (
                f"{_MOTIONS[step['motion']]} · {step['index'] + 1}",
                f"{step['stage_id']} · {step['layer_index'] + 1} 层",
                f"{step['row_index'] + 1} / {step['span_index'] + 1 if step['span_index'] is not None else '—'}",
                _xyz(step["start_mm"]), _xyz(step["end_mm"]),
                _xyz(prior) if prior is not None else "—",
                f"{drop} / {stage_limits[step['stage_id']]}" if drop is not None else "虚拟空行程（不计下切）",
            )
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, step["index"])
                self.table.setItem(table_row, column, item)
        self.table.scrollToTop()
        self.page_text.setText(f"动作 {self.offset + 1}–{self.offset + len(rows)} / {page['step_count']}")
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(page["next_offset"] is not None)

    def _move(self, delta):
        if not self._is_current() or self.snapshot is None or self.offset is None:
            return
        offset = self.offset + delta
        if 0 <= offset < len(self.snapshot.steps):
            with QSignalBlocker(self.layers):
                self.layers.setCurrentIndex(0)
            page = self._current_page(self.snapshot, offset)
            if page is not None:
                self._show_keepout_layer()
                self._draw(page)

    def _jump(self, _index):
        if not self._is_current() or self.snapshot is None:
            return
        start = self.layers.currentData()
        if start is None:
            self._show_keepout_layer()
            return
        offset = start // PAGE_SIZE * PAGE_SIZE
        page = self._current_page(self.snapshot, offset)
        if page is None:
            return
        self._draw(page)
        self._show_keepout_layer(start)
        row = start - offset
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, 0))


def _labelled(row, field_name, caption_text, *, prefix="reliefProcess"):
    entry = QLineEdit(objectName=f"{prefix}{field_name}")
    caption = QLabel(caption_text)
    caption.setBuddy(entry)
    entry.setAccessibleName(caption_text)
    row.addWidget(caption)
    row.addWidget(entry, 1)
    return entry


def _stage_value(choice, identifier, limit, allowance, *, strict_mm=False):
    if not choice.isChecked():
        return None
    kind = "rough" if allowance is not None else "finish"
    label = _PHASES[kind]
    if not identifier.text().strip() or not limit.text().strip() or (allowance is not None and not allowance.text().strip()):
        raise ValueError(f"请明确填写{label}工序标识、最大下切" + ("和余量。" if allowance is not None else "。"))
    if strict_mm:
        values = {"stage_id": identifier.text().strip(), "kind": kind, "enabled": True,
                  "max_stepdown_mm": _strict_mm(limit.text().strip(), limit.accessibleName())}
        if allowance is not None:
            values["allowance_mm"] = _strict_mm(allowance.text().strip(), allowance.accessibleName())
        return values
    try:
        values = {"stage_id": identifier.text().strip(), "kind": kind, "enabled": True,
                  "max_stepdown_mm": float(limit.text().strip())}
        if allowance is not None:
            values["allowance_mm"] = float(allowance.text().strip())
    except ValueError as issue:
        raise ValueError(f"请输入{label}的毫米数值（小数使用点号）。") from issue
    return values


@dataclass(frozen=True, slots=True)
class _ReliefDraft:
    grid_id: str
    parameters_json: str
    snapshot: ProcessSnapshot
    request_id: str
    corner: tuple[float, float, float, float] | None
    keepout: tuple[float, float, float, float] | None


def _ownership(window, dialog, clear, review, *controls):
    widgets = (dialog, review, review.table, review.summary, review.page_text, review.layers,
               review.previous, review.next, review.keepout_panel, review.keepout_plot,
               review.keepout_detail, review.keepout_witness, *controls)

    def clear_live():
        # While a parent window is being destroyed Qt can send its final
        # hide event after it has already deleted one of this form's widgets.
        if all(isValid(widget) for widget in widgets):
            clear()

    dialog._repair_reset = clear_live
    dialog.preview_hidden.connect(clear_live)
    visibility = _FormVisibility(dialog, window, clear_live)
    dialog._relief_process_visibility = visibility

    def detach(_):
        if isValid(window):
            window.removeEventFilter(visibility)
        dialog.removeEventFilter(visibility)

    dialog.finished.connect(detach)


def _button(box, name, caption):
    control = box.addButton(caption, QDialogButtonBox.ButtonRole.ActionRole)
    control.setObjectName(name)
    control.setAutoDefault(False)
    return control


def _require_l_snapshot(commands, snapshot, grid_id, spec, corner, guard):
    if not isinstance(snapshot, ProcessSnapshot):
        raise WorkbenchError("PREVIEW_MISMATCH", "L 加工域需要当前独立粗精分层快照。")
    setup, stages = parameters(spec)
    _require_current_snapshot(snapshot.source, grid_id, setup, corner, guard)
    commands._require_relief_l_view_plan(snapshot.source, **guard)
    if (tuple(plan.stage for plan in snapshot.stages) != stages
            or snapshot.plan_hash != plan_identity(snapshot.source, snapshot.stages, snapshot.steps)):
        raise WorkbenchError("PREVIEW_MISMATCH", "L 加工域的工序声明或实际分层动作摘要不一致。")


def _require_keepout_snapshot(commands, snapshot, grid_id, spec, keepout, guard):
    if not isinstance(snapshot, ProcessSnapshot):
        raise WorkbenchError("PREVIEW_MISMATCH", "保留框需要当前独立粗精分层快照。")
    setup, stages = parameters(spec)
    _require_current_snapshot(snapshot.source, grid_id, setup, None, guard, keepout=keepout)
    commands._require_relief_keepout_view_plan(snapshot.source, **guard)
    if (tuple(plan.stage for plan in snapshot.stages) != stages
            or snapshot.plan_hash != plan_identity(snapshot.source, snapshot.stages, snapshot.steps)):
        raise WorkbenchError("PREVIEW_MISMATCH", "保留框阶段声明或实际分层动作摘要不一致。")
    return keepout_layer_layout(snapshot)


def open_relief_process(window):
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
    dialog, layout, form = widgets
    dialog.resize(940, 660)
    picker = QComboBox(objectName="reliefProcessGrid")
    picker.addItem("请选择高度网格", None)
    for grid in grids:
        picker.addItem(f"{grid['name']} · {grid['nx']} × {grid['ny']}", grid["id"])
    form.addRow("原生高度网格", picker)
    mode = QComboBox(objectName="reliefProcessBoundaryMode")
    mode.setAccessibleName("加工边界模式")
    mode.addItem("矩形加工域", _RECTANGLE)
    mode.addItem("L 形加工域（明确缺角）", _ORTHOGONAL_L)
    mode.addItem(_KEEPOUT_TITLE, _RECTANGULAR_KEEPOUT)
    form.addRow("加工边界", mode)

    cutout_widgets = QWidget(objectName="reliefProcessCutoutFields")
    cutout_layout = QVBoxLayout(cutout_widgets)
    cutout_layout.setContentsMargins(0, 0, 0, 0)
    cutout_row = QHBoxLayout()
    cutout = {key: _labelled(cutout_row, key, title) for key, title in _CUTOUT_FIELDS}
    cutout_layout.addLayout(cutout_row)
    cutout_layout.addWidget(_text("reliefProcessCutoutHint",
        "缺角用同一工件坐标（毫米），须贴合外框的两条相邻边。先试算；确认也只存配方，不存刀路。"))

    keepout_widgets = QWidget(objectName="reliefProcessKeepoutFields")
    keepout_layout = QVBoxLayout(keepout_widgets)
    keepout_layout.setContentsMargins(0, 0, 0, 0)
    keepout_row = QHBoxLayout()
    keepout_fields = {key: _labelled(keepout_row, key, title) for key, title in _KEEPOUT_FIELDS}
    keepout_layout.addLayout(keepout_row)
    keepout_layout.addWidget(_text("reliefProcessKeepoutHint", _KEEPOUT_HINT))

    fields = {}
    for index, group in enumerate(_FIELDS):  # Same explicit workpiece setup in all domains.
        row = QHBoxLayout()
        for key, title in group:
            fields[key] = _labelled(row, key, title)
        form.addRow(row)
        if index == 0:
            form.addRow(cutout_widgets)
            form.addRow(keepout_widgets)
    cutout_widgets.hide()
    keepout_widgets.hide()

    stages = []
    for kind in ("rough", "finish"):
        prefix = kind.title()
        name = _PHASES[kind]
        flag = QCheckBox(f"启用{name}", objectName=f"reliefProcess{prefix}")
        row = QHBoxLayout()
        row.addWidget(flag)
        identifier = _labelled(row, f"{prefix}StageId", f"{name}工序 ID")
        stepdown = _labelled(row, f"{prefix}Stepdown", f"{name}最大下切")
        allowance = _labelled(row, "Allowance", "粗加工余量") if kind == "rough" else None
        entries = tuple(entry for entry in (identifier, stepdown, allowance) if entry is not None)
        for entry in entries:
            entry.setEnabled(False)
            flag.toggled.connect(entry.setEnabled)
        stages.append((flag, identifier, stepdown, allowance))
        form.addRow(row)

    layout.addWidget(_text("reliefProcessUnits", "以下均为毫米。XY 与图纸同向；工件 Z=0 为填写的料顶设计 Z。"
                           "只生成已勾选工序，先粗后精；空移只在声明的虚拟安全平面。"))
    layout.addWidget(_text("reliefProcessScope", "名义下切是相对同足迹上一层（或原料顶）的下降上界。"
                           "垂直进入的坐标包含空气行程，此段空气不计下切。预览不是实际去料或运行安全证明。"))

    def is_current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.document is doc and doc.drawing is drawing and commands.guard() == guard)

    def is_active():
        return (is_current() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    review = ProcessReview(is_active)
    layout.addWidget(review, 1)
    error = _text("error")
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    preview = _button(buttons, "reliefProcessPreview", "计算离线分层预览")
    save = _button(buttons, "reliefProcessSave", "保存为浮雕工序")
    save.setToolTip("确认当前预览并添加到工程；不写盘，仍可撤销。")
    save.setEnabled(False)
    save_l = _button(buttons, "reliefProcessSaveL", "保存为 L 形浮雕工序")
    save_l.setToolTip("仅确认当前 L 形配方，加入工程内存。可撤销；请另行保存工程文件。")
    save_l.setEnabled(False)
    save_l.hide()
    save_keepout = _button(buttons, "reliefProcessSaveKeepout", "保存为矩形保留框浮雕工序")
    save_keepout.setToolTip("仅确认当前保留框与粗精配方，加入工程内存。可撤销；请另行保存工程文件。")
    save_keepout.setEnabled(False)
    save_keepout.hide()
    saves = {_RECTANGLE: save, _ORTHOGONAL_L: save_l, _RECTANGULAR_KEEPOUT: save_keepout}
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    pending: _ReliefDraft | None = None
    generation = 0
    running = False

    def cancel_save():
        nonlocal pending
        pending = None
        for button in saves.values():
            button.setEnabled(False)

    def clear(*_):
        nonlocal generation
        generation += 1
        cancel_save()
        review.clear()
        error.clear()

    def change_boundary():
        clear()
        for entry in (*cutout.values(), *keepout_fields.values()):
            with QSignalBlocker(entry):
                entry.clear()
        cutout_widgets.setVisible(mode.currentData() == _ORTHOGONAL_L)
        keepout_widgets.setVisible(mode.currentData() == _RECTANGULAR_KEEPOUT)
        for key, button in saves.items():
            button.setVisible(mode.currentData() == key)

    def calculate():
        nonlocal pending, running
        if running or not is_active():
            return
        running = True
        ticket = generation + 1  # Starting one explicit preview retires exactly one old generation.

        def may_show():
            return ticket == generation and is_active()

        try:
            clear()
            if not may_show():
                return
            preview.setEnabled(False)
            grid_id = picker.currentData()
            if grid_id is None:
                raise ValueError("请明确选择一个原生高度网格。")
            domain = mode.currentData()
            if domain not in (_RECTANGLE, _ORTHOGONAL_L, _RECTANGULAR_KEEPOUT):
                raise ValueError("请选择加工边界模式。")
            l_trial = domain == _ORTHOGONAL_L
            keepout_trial = domain == _RECTANGULAR_KEEPOUT
            enabled = [stage for row in stages if (stage := _stage_value(*row, strict_mm=domain != _RECTANGLE)) is not None]
            if not enabled:
                raise ValueError("请明确勾选至少一道粗加工或精加工工序。")
            spec = {"setup": _settings(fields, strict_mm=domain != _RECTANGLE), "connection": CONNECTION, "stages": enabled}
            corner = keepout = keepout_layers = None
            if keepout_trial:
                keepout = _keepout_inputs(keepout_fields)
                snapshot = commands._relief_process_keepout_snapshot(grid_id, spec, keepout, **guard)
                if not may_show():
                    return
                keepout_layers = _require_keepout_snapshot(commands, snapshot, grid_id, spec, keepout, guard)
            elif l_trial:
                corner = [_strict_mm(cutout[key].text().strip(), title) for key, title in _CUTOUT_FIELDS]
                snapshot = commands._relief_process_l_snapshot(grid_id, spec, corner, **guard)
                if not may_show():
                    return
                _require_l_snapshot(commands, snapshot, grid_id, spec, corner, guard)
            else:
                snapshot = commands._relief_process_snapshot(grid_id, spec, **guard)
                if snapshot.source.scope != RECTANGULAR_FINISHING_SCOPE:
                    raise WorkbenchError("PREVIEW_MISMATCH", "原矩形入口不能保存不同边界的试算。")
            if not may_show():
                return
            review.show_snapshot(snapshot, keepout_layers=keepout_layers)
            if may_show() and review.snapshot is snapshot:
                pending = _ReliefDraft(grid_id, json.dumps(spec, allow_nan=False), snapshot, uuid4().hex,
                                       None if corner is None else tuple(corner),
                                       None if keepout is None else tuple(keepout))
                saves[domain].setEnabled(True)
            elif not may_show() and isValid(review):
                review.clear()
        except (WorkbenchError, ValueError, OverflowError) as issue:
            if may_show():
                error.setText(f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue))
        finally:
            running = False
            if isValid(preview):
                preview.setEnabled(is_current())

    def save_confirmed(domain):
        nonlocal running
        is_l = domain == _ORTHOGONAL_L
        is_keepout = domain == _RECTANGULAR_KEEPOUT
        button = saves[domain]
        source_scope = (KEEP_OUT_FINISHING_SCOPE if is_keepout else
                        L_FINISHING_SCOPE if is_l else RECTANGULAR_FINISHING_SCOPE)
        if (running or not is_active() or mode.currentData() != domain or pending is None
                or not button.isEnabled() or not button.isVisible() or review.snapshot is not pending.snapshot
                or pending.snapshot.source.scope != source_scope or (pending.corner is not None) != is_l
                or (pending.keepout is not None) != is_keepout):
            return
        draft = pending
        ticket = generation + 1
        running = True

        def may_confirm():
            return ticket == generation and is_active() and mode.currentData() == domain

        try:
            clear()  # Consume the offer before any callback can issue another confirmation.
            if not may_confirm():
                return
            spec = json.loads(draft.parameters_json)
            key = {"plan_hash": draft.snapshot.plan_hash, "request_id": draft.request_id}
            if is_keepout:
                keepout = list(draft.keepout)
                _require_keepout_snapshot(commands, draft.snapshot, draft.grid_id, spec, keepout, guard)
                if not may_confirm():
                    return
                commands._confirm_keepout_relief_recipe(draft.grid_id, spec, keepout, **guard, **key,
                                                        still_current=may_confirm)
            elif is_l:
                corner = list(draft.corner)
                _require_l_snapshot(commands, draft.snapshot, draft.grid_id, spec, corner, guard)
                if not may_confirm():
                    return
                commands.cam_commit_relief_process_l_boundary(draft.grid_id, spec, corner, **guard, **key)
            else:
                commands.cam_commit_relief_process(draft.grid_id, spec, **guard, **key)
        except WorkbenchError as issue:
            if may_confirm():
                error.setText(f"{issue.code}：{issue}")
            return
        finally:
            running = False
        if window._operation_form is dialog:
            dialog.accept()
            title = "矩形保留框浮雕配方" if is_keepout else "L 形浮雕配方" if is_l else "浮雕配方"
            window.status.setText(f"已将{title}加入当前工程，可撤销；请另行保存工程文件。")

    _ownership(window, dialog, clear, review, error, preview, *saves.values())
    review.keepout_invalidated.connect(cancel_save)
    picker.currentIndexChanged.connect(clear)
    mode.currentIndexChanged.connect(change_boundary)
    for entry in (*fields.values(), *cutout.values(), *keepout_fields.values()):
        entry.textChanged.connect(clear)
    for flag, *entries in stages:
        flag.toggled.connect(clear)
        for entry in entries:
            if entry is not None:
                entry.textChanged.connect(clear)
    preview.clicked.connect(calculate)
    for key, button in saves.items():
        button.clicked.connect(lambda checked=False, domain=key: save_confirmed(domain))
    dialog.open()

_SAVED_REASONS = {
    "MISSING_OPERATION_GRID": "原高度网格缺失，不能使用另一网格代替。",
    "OPERATION_GRID_CHANGED": "已引用的网格采样或基准已变化。",
    "OPERATION_DEPENDENCIES_CHANGED": "保存的配置与原配方摘要不一致。",
}


def open_saved_relief_process(window, row, guard):
    """Open the selected stored rectangular relief, never an L or planar overlay."""
    return _open_saved_process(window, row, guard, operation_type=ReliefOperation)


def open_saved_l_relief_process(window, row, guard):
    """The explicit L action shares the table and the original typed S21 solver."""
    return _open_saved_process(window, row, guard, operation_type=LReliefOperation)


def open_saved_keepout_relief_process(window, row, guard):
    """Review a saved closed keepout with the same frozen process, not a planar preview."""
    return _open_saved_process(window, row, guard, operation_type=KeepoutReliefOperation)


def _open_saved_process(window, row, guard, *, operation_type):
    commands = window.commands
    l_boundary = operation_type is LReliefOperation
    keepout = operation_type is KeepoutReliefOperation
    explicit = operation_type is ReliefOperation
    expected_kind = relief_job.KEEP_OUT_KIND if keepout else relief_job.L_KIND if l_boundary else KIND
    if row["kind"] != expected_kind or commands.guard() != guard:
        return
    doc = commands.document
    drawing = doc.drawing
    operation_id = row["operation_id"]
    operation = next((item for item in drawing.cam_operations if item.id == operation_id), None)
    if type(operation) is not operation_type or operation.grid_id != row["grid_id"]:
        return
    if l_boundary and list(operation.corner_cutout_work_mm) != row["corner_cutout_work_mm"]:
        return
    if keepout and (list(operation.keepout_work_mm) != row["keepout_work_mm"]
                    or json.loads(operation.settings_json) != row["parameters"] or operation.enabled != row["enabled"]):
        return
    title = SAVED_KEEPOUT_TITLE if keepout else SAVED_L_TITLE if l_boundary else SAVED_TITLE
    widgets = window._command_form(title)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(940, 460)
    form.addRow("浮雕工序 ID", _text("reliefProcessOperationId", operation_id))
    form.addRow("原高度网格 ID", _text("reliefProcessSavedGrid", row["grid_id"]))
    if l_boundary:
        form.addRow("原工件缺角 (mm)", _text("reliefProcessSavedCorner", _xyz(row["corner_cutout_work_mm"])))
    if keepout:
        form.addRow("原闭保留框 (左, 下, 右, 上 · 工件 mm)",
                    _text("reliefProcessSavedKeepout", _xyz(row["keepout_work_mm"])))
    initial = operation_status_text(row)
    if not row["enabled"]:
        initial += "。请先在工序列表中明确启用；不会自动重算。"
    for reason in row["stale_reasons"]:
        initial += " " + _SAVED_REASONS.get(reason, "保存的工序依赖已变化。")
    if (l_boundary or keepout) and row["dependency_status"] != "current":
        initial += " 原配方绑定不一致，不能重算。"
    status = _text("reliefProcessSavedStatus", initial)
    layout.addWidget(status)
    boundary_note = ("重算只沿用原闭保留框、原网格和原阶段；保留区未评估。确认更新不写盘。"
                     if keepout else "重算仅沿用原 L 边界和原配方；确认更新不写盘。" if l_boundary else "")
    layout.addWidget(_text("reliefProcessScope", "只读分层复核。不模拟去料，不写设备文件。" + boundary_note))

    def is_current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.document is doc and doc.drawing is drawing and commands.guard() == guard)

    def is_active():
        return (is_current() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    tabs = probes = None

    def process_tab_active():
        return tabs is None or tabs.currentIndex() == 0

    review = ProcessReview(lambda: is_active() and process_tab_active())
    if keepout or explicit:
        from .relief_keepout_probe_panel import ExplicitReliefProbePanel, KeepoutProbePanel

        tabs = QTabWidget(objectName="reliefProcessSavedTabs")
        tabs.addTab(review, "粗精分层")

        def points_active(saved):
            return is_active() and tabs.currentIndex() == 1 and review.snapshot is saved

        panel = KeepoutProbePanel if keepout else ExplicitReliefProbePanel
        probes = panel(commands, guard, points_active, tabs)
        point_page = probes
        if explicit:
            # Keep the manual input, frame controls and action details
            # reachable even when the saved dialog is shorter than the plot.
            point_page = QScrollArea(tabs, objectName="reliefExplicitPlaybackScroll")
            point_page.setWidgetResizable(True)
            point_page.setWidget(probes)
        tabs.addTab(point_page, "工件 XY 样点")
        tabs.setTabEnabled(1, False)
        layout.addWidget(tabs, 1)
    else:
        layout.addWidget(review, 1)
    error = _text("error")
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    load = _button(buttons, "reliefProcessLoadSaved", "读取已存预览")
    recalc = _button(buttons, "reliefProcessRefresh", "重算预览")
    apply = _button(buttons, "reliefProcessApply", "确认更新原工序")
    can_load = row["enabled"] and not row["stale"]
    can_recalc = row["enabled"] and row["stale"] and "MISSING_OPERATION_GRID" not in row["stale_reasons"]
    if l_boundary or keepout:
        can_recalc = can_recalc and row["dependency_status"] == "current"
    load.setEnabled(can_load)
    recalc.setEnabled(can_recalc)
    apply.setEnabled(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    pending: tuple[ProcessSnapshot, str] | None = None
    generation = 0
    running = False
    typed = {"expected_type": operation_type} if l_boundary or keepout else {}

    def sync_read_buttons():
        if isValid(load) and isValid(recalc):
            current = not running and is_current() and process_tab_active()
            load.setEnabled(current and can_load)
            recalc.setEnabled(current and can_recalc)

    def cancel_refresh():
        nonlocal pending
        pending = None
        apply.setEnabled(False)
        status.setText(initial)
        status.setToolTip("")

    def clear(*_):
        nonlocal generation
        generation += 1
        cancel_refresh()
        bind_probes(None)
        review.clear()
        error.clear()
        sync_read_buttons()

    def load_view(refreshing):
        nonlocal pending, running
        if running or not (can_recalc if refreshing else can_load) or not is_active() or not process_tab_active():
            return
        running = True
        ticket = generation + 1

        def may_show():
            return ticket == generation and is_active() and process_tab_active()

        try:
            clear()
            if not may_show():
                return
            if refreshing:
                resolved, old, updated, _, snapshot, digest = commands._refresh_saved_relief(
                    operation_id, None, **guard, **typed)
            else:
                snapshot = commands._read_saved_relief_snapshot(operation_id, **guard, **typed)
            if not may_show():
                return
            keepout_layers = None
            if l_boundary or keepout:
                saved_scope = relief_job.KEEP_OUT_SAVED_SCOPE if keepout else relief_job.L_SAVED_SCOPE
                refresh_scope = relief_job.KEEP_OUT_REFRESH_SCOPE if keepout else relief_job.L_REFRESH_SCOPE
                if refreshing:
                    grid = commands._height_grid(doc, operation.grid_id)
                    expected = replace(operation, source_hash=relief_job.source_hash(grid))
                    if (resolved is not doc or old is not operation or updated != expected
                            or not isinstance(snapshot, ProcessSnapshot)
                            or digest != relief_job.refresh_identity(operation, expected, doc.id, doc.revision,
                                                                     snapshot.plan_hash, refresh_scope)):
                        raise WorkbenchError("PREVIEW_MISMATCH", "重算确认不属于当前原工序或当前来源。")
                    process = snapshot
                else:
                    if (not isinstance(snapshot, SavedReliefSnapshot) or snapshot.scope != saved_scope
                            or snapshot.operation_id != operation_id or not isinstance(snapshot.preview, ProcessSnapshot)
                            or snapshot.plan_hash != relief_job.saved_plan_identity(
                                operation, snapshot.preview.plan_hash, saved_scope)):
                        raise WorkbenchError("PREVIEW_MISMATCH", "已存分层摘要不属于当前所选工序。")
                    process = snapshot.preview
                if keepout:
                    keepout_layers = _require_keepout_snapshot(commands, process, row["grid_id"], row["parameters"],
                                                               row["keepout_work_mm"], guard)
                else:
                    _require_l_snapshot(commands, process, row["grid_id"], row["parameters"],
                                        row["corner_cutout_work_mm"], guard)
            if not may_show():
                return
            review.show_snapshot(snapshot, keepout_layers=keepout_layers, keepout_refresh=keepout and refreshing)
            if not may_show():
                if isValid(review):
                    review.clear()
                return
            if review.snapshot is not snapshot:
                return
            if probes is not None and not refreshing:
                bind_probes(snapshot)
            if refreshing and updated != old:
                pending = snapshot, digest
                apply.setEnabled(True)
                if l_boundary or keepout:
                    status.setText("原矩形保留框配方已重算供核对，尚未更新工序。" if keepout
                                   else "原 L 配方已重算供核对，尚未更新工序。")
                    status.setToolTip(f"工序 {operation_id}\n重算确认摘要 {digest}")
                else:
                    status.setText("原配方已重算供核对，尚未更新工序。")
        except WorkbenchError as issue:
            if may_show():
                error.setText(f"{issue.code}：{issue}")
        finally:
            running = False
            sync_read_buttons()

    def confirm():
        nonlocal running
        if (running or not is_active() or not process_tab_active() or pending is None
                or review.snapshot is not pending[0] or not apply.isEnabled()):
            return
        snapshot, token = pending
        ticket = generation + 1
        running = True

        def may_confirm():
            return ticket == generation and is_active() and process_tab_active()

        try:
            clear()
            if not may_confirm():
                return
            if keepout:
                _require_keepout_snapshot(commands, snapshot, row["grid_id"], row["parameters"],
                                          row["keepout_work_mm"], guard)
                if not may_confirm():
                    return
                commands._confirm_keepout_relief_refresh(operation_id, **guard, refresh_hash=token,
                                                         still_current=may_confirm)
            elif l_boundary:
                _require_l_snapshot(commands, snapshot, row["grid_id"], row["parameters"],
                                    row["corner_cutout_work_mm"], guard)
                if not may_confirm():
                    return
                commands.cam_refresh_relief_process_l_boundary_commit(operation_id, **guard, refresh_hash=token)
            else:
                commands.cam_refresh_relief_process_commit(operation_id, **guard, refresh_hash=token)
        except WorkbenchError as issue:
            if may_confirm():
                error.setText(f"{issue.code}：{issue}")
            return
        finally:
            running = False
            sync_read_buttons()
        if window._operation_form is dialog:
            dialog.accept()
            if keepout:
                window.status.setText("已更新原矩形保留框浮雕工序，可撤销；请另行保存工程文件。")
            elif l_boundary:
                window.status.setText("已更新原 L 形浮雕工序，可撤销；请另行保存工程文件。")
            else:
                window.status.setText("已更新原浮雕工序，可撤销；重新打开可查看已存预览。")

    def bind_probes(saved):
        if probes is not None:
            probes.bind(saved)
            tabs.setTabEnabled(1, saved is not None)

    def tab_changed(_):
        probes.retire()
        sync_read_buttons()

    def retire_bad_page(message=None):
        cancel_refresh()
        bind_probes(None)
        if message is not None:
            error.setText(message)

    _ownership(window, dialog, clear, review, error, status, load, recalc, apply,
               *((tabs, *probes.controls()) if probes is not None else ()))
    if tabs is not None:
        tabs.currentChanged.connect(tab_changed)
        review.keepout_invalidated.connect(retire_bad_page)
        if explicit:
            review.page_rejected.connect(retire_bad_page)
    else:
        review.keepout_invalidated.connect(cancel_refresh)
    load.clicked.connect(lambda checked=False: load_view(False))
    recalc.clicked.connect(lambda checked=False: load_view(True))
    apply.clicked.connect(confirm)
    dialog.open()
    if can_load:
        load_view(False)
