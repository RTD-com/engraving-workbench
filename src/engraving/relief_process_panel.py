"""Review the bounded S20 snapshot on desktop without building a second plan."""

from dataclasses import dataclass
import json
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .cam_operation_panel import operation_status_text
from .document import WorkbenchError
from .relief_finishing_panel import _FIELDS, _FormVisibility, _settings, _text
from .relief_job import KIND, SavedReliefSnapshot
from .relief_process import CONNECTION, ProcessSnapshot

MENU_TITLE = "浮雕粗精分层预览…"
DIALOG_TITLE = "浮雕粗精分层预览"
SAVED_TITLE = "保存的浮雕工序（只读）"
PAGE_SIZE = 25
_PHASES = {"rough": "粗加工", "finish": "精加工"}
_MOTIONS = {"approach": "垂直进入", "cut": "切削预览", "retract": "虚拟抬刀", "connect": "虚拟横移"}


def _xyz(values):
    return ", ".join(map(str, values))


class ProcessReview(QWidget):
    def __init__(self, is_current):
        super().__init__(objectName="reliefProcessReview")
        self._is_current = is_current
        self.snapshot: ProcessSnapshot | SavedReliefSnapshot | None = None
        self.offset: int | None = None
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
        view.addWidget(self.table)
        view.addLayout(navigation)
        self.clear()

    def clear(self):
        self.snapshot = None
        self.offset = None
        self.summary.clear()
        self.page_text.clear()
        self.table.setRowCount(0)
        with QSignalBlocker(self.layers):
            self.layers.clear()
            self.layers.addItem("跳转到工序层…", None)
        for control in (self.layers, self.previous, self.next):
            control.setEnabled(False)

    def show_snapshot(self, snapshot: ProcessSnapshot | SavedReliefSnapshot):
        if not self._is_current():
            return
        self.clear()
        self.snapshot = snapshot
        first = snapshot.page(0, PAGE_SIZE)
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
        self.summary.setText(" → ".join(summaries) + f"。共 {first['step_count']} 个动作。")
        self._draw(first)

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
            self._draw(self.snapshot.page(offset, PAGE_SIZE))

    def _jump(self, _index):
        if not self._is_current() or self.snapshot is None:
            return
        start = self.layers.currentData()
        if start is None:
            return
        offset = start // PAGE_SIZE * PAGE_SIZE
        self._draw(self.snapshot.page(offset, PAGE_SIZE))
        row = start - offset
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, 0))


def _labelled(row, field_name, caption_text):
    entry = QLineEdit(objectName=f"reliefProcess{field_name}")
    caption = QLabel(caption_text)
    caption.setBuddy(entry)
    entry.setAccessibleName(caption_text)
    row.addWidget(caption)
    row.addWidget(entry, 1)
    return entry


def _stage_value(choice, identifier, limit, allowance):
    if not choice.isChecked():
        return None
    kind = "rough" if allowance is not None else "finish"
    label = _PHASES[kind]
    if not identifier.text().strip() or not limit.text().strip() or (allowance is not None and not allowance.text().strip()):
        raise ValueError(f"请明确填写{label}工序标识、最大下切" + ("和余量。" if allowance is not None else "。"))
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


def _active(window, dialog):
    return (window._form_is_current(dialog) and dialog.isVisible()
            and not dialog.isMinimized() and not window.isMinimized())


def _ownership(window, dialog, clear, review, *controls):
    widgets = (dialog, review, review.table, review.summary, review.page_text, review.layers,
               review.previous, review.next, *controls)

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


def open_relief_process(window):
    commands = window.commands
    guard = commands.guard()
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

    fields = {}
    for group in _FIELDS:  # Both forms take exactly the same explicit setup.
        row = QHBoxLayout()
        for key, title in group:
            fields[key] = _labelled(row, key, title)
        form.addRow(row)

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

    review = ProcessReview(lambda: _active(window, dialog))
    layout.addWidget(review, 1)
    error = _text("error")
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    preview = _button(buttons, "reliefProcessPreview", "计算离线分层预览")
    save = _button(buttons, "reliefProcessSave", "保存为浮雕工序")
    save.setToolTip("确认当前预览并添加到工程；不写盘，仍可撤销。")
    save.setEnabled(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    pending: _ReliefDraft | None = None

    def clear(*_):
        nonlocal pending
        pending = None
        review.clear()
        error.clear()
        save.setEnabled(False)

    def calculate():
        nonlocal pending
        if not _active(window, dialog):
            return
        clear()
        try:
            grid_id = picker.currentData()
            if grid_id is None:
                raise ValueError("请明确选择一个原生高度网格。")
            enabled = [stage for controls in stages if (stage := _stage_value(*controls)) is not None]
            if not enabled:
                raise ValueError("请明确勾选至少一道粗加工或精加工工序。")
            spec = {"setup": _settings(fields), "connection": CONNECTION, "stages": enabled}
            snapshot = commands._relief_process_snapshot(grid_id, spec, **guard)
        except WorkbenchError as issue:
            error.setText(f"{issue.code}：{issue}")
            return
        except (ValueError, OverflowError) as issue:
            error.setText(str(issue))
            return
        if _active(window, dialog):
            review.show_snapshot(snapshot)
            pending = _ReliefDraft(grid_id, json.dumps(spec, allow_nan=False), snapshot, uuid4().hex)
            save.setEnabled(True)

    def save_confirmed():
        if not _active(window, dialog) or pending is None or review.snapshot is not pending.snapshot:
            return
        draft = pending
        clear()  # Consume the offer before any callback can issue another confirmation.
        try:
            commands.cam_commit_relief_process(draft.grid_id, json.loads(draft.parameters_json), **guard,
                                               plan_hash=draft.snapshot.plan_hash, request_id=draft.request_id)
        except WorkbenchError as issue:
            error.setText(f"{issue.code}：{issue}")
            return
        if window._operation_form is dialog:
            dialog.accept()
            window.status.setText("已将浮雕配方加入当前工程，可撤销；请另行保存工程文件。")

    _ownership(window, dialog, clear, review, error, save)
    picker.currentIndexChanged.connect(clear)
    for entry in fields.values():
        entry.textChanged.connect(clear)
    for flag, *entries in stages:
        flag.toggled.connect(clear)
        for entry in entries:
            if entry is not None:
                entry.textChanged.connect(clear)
    preview.clicked.connect(calculate)
    save.clicked.connect(save_confirmed)
    dialog.open()

_SAVED_REASONS = {
    "MISSING_OPERATION_GRID": "原高度网格缺失，不能使用另一网格代替。",
    "OPERATION_GRID_CHANGED": "已引用的网格采样或基准已变化。",
    "OPERATION_DEPENDENCIES_CHANGED": "保存的配置与原配方摘要不一致。",
}


def open_saved_relief_process(window, row, guard):
    """Open the selected stored relief row, never a saved planar overlay."""
    commands = window.commands
    if row["kind"] != KIND or commands.guard() != guard:
        return
    widgets = window._command_form(SAVED_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(940, 460)
    operation_id = row["operation_id"]
    form.addRow("浮雕工序 ID", _text("reliefProcessOperationId", operation_id))
    form.addRow("原高度网格 ID", _text("reliefProcessSavedGrid", row["grid_id"]))
    initial = operation_status_text(row)
    if not row["enabled"]:
        initial += "。请先在工序列表中明确启用；不会自动重算。"
    for reason in row["stale_reasons"]:
        initial += " " + _SAVED_REASONS.get(reason, "保存的工序依赖已变化。")
    status = _text("reliefProcessSavedStatus", initial)
    layout.addWidget(status)
    layout.addWidget(_text("reliefProcessScope", "只读分层复核。不模拟去料，不写设备文件。"))
    review = ProcessReview(lambda: _active(window, dialog))
    layout.addWidget(review, 1)
    error = _text("error")
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    load = _button(buttons, "reliefProcessLoadSaved", "读取已存预览")
    recalc = _button(buttons, "reliefProcessRefresh", "重算预览")
    apply = _button(buttons, "reliefProcessApply", "确认更新原工序")
    can_load = row["enabled"] and not row["stale"]
    can_recalc = row["enabled"] and row["stale"] and "MISSING_OPERATION_GRID" not in row["stale_reasons"]
    load.setEnabled(can_load)
    recalc.setEnabled(can_recalc)
    apply.setEnabled(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    pending: tuple[ProcessSnapshot, str] | None = None

    def clear(*_):
        nonlocal pending
        pending = None
        review.clear()
        error.clear()
        status.setText(initial)
        apply.setEnabled(False)

    def read():
        if not can_load or not _active(window, dialog):
            return
        clear()
        try:
            snapshot = commands._read_saved_relief_snapshot(operation_id, **guard)
        except WorkbenchError as issue:
            error.setText(f"{issue.code}：{issue}")
            return
        if _active(window, dialog):
            review.show_snapshot(snapshot)

    def refresh():
        nonlocal pending
        if not can_recalc or not _active(window, dialog):
            return
        clear()
        try:
            _, old, updated, _, snapshot, digest = commands._refresh_saved_relief(operation_id, None, **guard)
        except WorkbenchError as issue:
            error.setText(f"{issue.code}：{issue}")
            return
        if _active(window, dialog):
            review.show_snapshot(snapshot)
            if updated != old:
                pending = snapshot, digest
                apply.setEnabled(True)
                status.setText("原配方已重算供核对，尚未更新工序。")

    def confirm():
        if not _active(window, dialog) or pending is None or review.snapshot is not pending[0]:
            return
        _, token = pending
        clear()
        try:
            commands.cam_refresh_relief_process_commit(operation_id, **guard, refresh_hash=token)
        except WorkbenchError as issue:
            error.setText(f"{issue.code}：{issue}")
            return
        if window._operation_form is dialog:
            dialog.accept()
            window.status.setText("已更新原浮雕工序，可撤销；重新打开可查看已存预览。")

    _ownership(window, dialog, clear, review, error, status, apply)
    load.clicked.connect(read)
    recalc.clicked.connect(refresh)
    apply.clicked.connect(confirm)
    dialog.open()
    if can_load:
        read()
