"""Explicit rectangular ball-end review, backed by one frozen S19 result."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QWidget,
)
from shiboken6 import isValid

from .document import WorkbenchError
from .relief_finishing_panel import _FIELDS, _FormVisibility, _settings, _text

MENU_TITLE = "矩形域球头刀精加工预览…"
DIALOG_TITLE = "矩形域球头刀精加工（只读）"
PAGE_SIZE = 24
_PREFIX = "reliefBall"
_HEADINGS = ("动作号", "动作性质", "行 / 切段", "起点工件 XYZ (mm)", "终点工件 XYZ (mm)",
             "球尖下界 (mm)", "名义球面间隙上界 (mm)")
_MOTIONS = {"approach": "竖直进刀（非扫描切段）", "cut": "实际扫描切段",
            "retract": "竖直退刀（非切削）", "connect": "虚拟横移（非切削）"}


def _coords(point):
    return ", ".join(map(str, point))


def _input_area(layout, grids):
    scroll = QScrollArea(objectName=f"{_PREFIX}Inputs")
    scroll.setWidgetResizable(True)
    scroll.setMinimumHeight(96)
    content = QWidget()
    fields_layout = QFormLayout(content)
    picker = QComboBox(objectName=f"{_PREFIX}Grid")
    picker.addItem("请选择原生高度网格", None)
    for grid in grids:
        picker.addItem(f"{grid['name']} · {grid['nx']} × {grid['ny']}", grid["id"])
    fields_layout.addRow("原生高度网格", picker)
    fields = {}
    for group in _FIELDS:
        for key, label in group:
            caption = "球头刀 ID" if key == "ToolId" else label
            entry = QLineEdit(objectName=f"{_PREFIX}{key}")
            entry.setAccessibleName(caption)
            buddy = QLabel(caption)
            buddy.setBuddy(entry)
            fields_layout.addRow(buddy, entry)
            fields[key] = entry
    scroll.setWidget(content)
    layout.addWidget(scroll, 1)
    return picker, fields


def _plain_button(caption, name):
    button = QPushButton(caption, objectName=f"{_PREFIX}{name}")
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


def open_relief_ball(window):
    commands = window.commands
    guard, doc = commands.guard(), commands.document
    drawing = doc.drawing
    grids = commands.list_height_grids(guard["document_id"])["height_grids"]
    opened = window._command_form(DIALOG_TITLE)
    if opened is None:
        return
    dialog, layout, _ = opened
    dialog.setObjectName(f"{_PREFIX}Dialog")
    dialog.resize(790, 650)
    layout.addWidget(_text(f"{_PREFIX}Scope",
        "仅限明确矩形和一把球头刀。边界为工件 XY，Z=0 是手填的料顶设计高度；XYZ 的 Z 为球尖。"
        "球面间隙为已评估切段的名义上界，不是实际剩料、连续覆盖或设备安全证明。"))
    picker, fields = _input_area(layout, grids)
    summary = _text(f"{_PREFIX}Summary")
    layout.addWidget(summary)
    table = QTableWidget(0, len(_HEADINGS), objectName=f"{_PREFIX}Actions")
    table.setHorizontalHeaderLabels(_HEADINGS)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setMinimumHeight(85)
    table.verticalHeader().hide()
    layout.addWidget(table, 2)
    navigation = QHBoxLayout()
    prev = _plain_button("上一页", "Previous")
    following = _plain_button("下一页", "Next")
    marker = _text(f"{_PREFIX}Page")
    navigation.addWidget(prev)
    navigation.addWidget(marker, 1)
    navigation.addWidget(following)
    layout.addLayout(navigation)
    issue = _text("error")
    layout.addWidget(issue)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    preview = buttons.addButton("计算球刀离线预览", QDialogButtonBox.ButtonRole.ActionRole)
    preview.setObjectName(f"{_PREFIX}Preview")
    preview.setAutoDefault(False)
    preview.setDefault(False)
    close = buttons.button(QDialogButtonBox.StandardButton.Close)
    close.setAutoDefault(False)
    close.setDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    generation = 0
    running = False
    context = None
    offset = next_offset = None

    def clear(*_):
        nonlocal generation, context, offset, next_offset
        generation += 1
        context = offset = next_offset = None
        if all(isValid(control) for control in (summary, table, marker, prev, following, issue)):
            summary.clear()
            summary.setToolTip("")
            table.setRowCount(0)
            marker.clear()
            prev.setEnabled(False)
            following.setEnabled(False)
            issue.clear()

    def current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.document is doc and doc.drawing is drawing and commands.guard() == guard)

    def active():
        return (current() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def report_error(error, ticket):
        if ticket == generation and active():
            clear()
            issue.setText(f"{error.code}：{error}" if isinstance(error, WorkbenchError) else str(error))

    def draw(page):
        nonlocal offset, next_offset
        offset, next_offset = page["offset"], page["next_offset"]
        rows = page["steps"]
        blocked = QSignalBlocker(table)
        table.clearSelection()
        table.setRowCount(len(rows))
        for ui_row, step in enumerate(rows):
            motion = step["motion"]
            segment = step["span_index"]
            cells = (str(step["index"]+1), _MOTIONS[motion],
                     f"{step['row_index']+1} / {segment+1 if segment is not None else '—'}",
                     _coords(step["start_mm"]), _coords(step["end_mm"]),
                     str(step["ball_tip_floor_mm"]) if motion == "cut" else "—",
                     str(step["nominal_ball_gap_upper_mm"]) if motion == "cut" else "—")
            for col, value in enumerate(cells):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                table.setItem(ui_row, col, cell)
        table.resizeColumnsToContents()
        blocked.unblock()
        marker.setText(f"动作 {offset+1}–{offset+len(rows)} / {page['step_count']}")
        prev.setEnabled(offset > 0)
        following.setEnabled(next_offset is not None)
        summary.setText(f"球头刀 Ø{page['parameters']['tool']['diameter_mm']} mm · {page['cut_span_count']} 个实际扫描切段"
                        f" · 最大名义球面间隙上界 {page['residual']['max_upper_mm']} mm")
        summary.setToolTip(f"修订 {page['revision']} · 网格 {page['grid_id']}\n"
                           f"边界 {page['boundary_id']}\n球刀预览摘要 {page['plan_hash']}")

    def show(which, target, ticket):
        snapshot, grid_id, spec = which
        commands._require_relief_ball_view_plan(snapshot, grid_id, spec, **guard)
        page = snapshot.page(target, PAGE_SIZE)
        if ticket != generation or not active():
            return False
        snapshot.require_page(page, target, PAGE_SIZE)
        if ticket != generation or not active():
            return False
        draw(page)
        if ticket != generation or not active():
            clear()
            return False
        return True

    def calculate():
        nonlocal running, context
        if running or not active():
            return
        clear()
        ticket = generation
        running = True
        preview.setEnabled(False)
        try:
            grid_id = picker.currentData()
            if grid_id is None:
                raise ValueError("请明确选择原生高度网格。")
            spec = _settings(fields, strict_mm=True, tool_kind="ball_end")
            snapshot = commands._relief_finishing_ball_snapshot(grid_id, spec, **guard)
            if ticket == generation and active():
                candidate = (snapshot, grid_id, spec)
                if show(candidate, 0, ticket):
                    context = candidate
        except (WorkbenchError, ValueError, OverflowError) as error:
            report_error(error, ticket)
        finally:
            running = False
            if isValid(preview):
                preview.setEnabled(current())

    def move(target):
        nonlocal running
        if running or target is None or context is None or not active():
            return
        ticket = generation
        running = True
        try:
            show(context, target, ticket)
        except (WorkbenchError, ValueError, OverflowError) as error:
            report_error(error, ticket)
        finally:
            running = False

    dialog._repair_reset = clear
    dialog.preview_hidden.connect(clear)
    dialog._relief_ball_visibility = _FormVisibility(dialog, window, clear)
    preview.clicked.connect(calculate)
    prev.clicked.connect(lambda: move(max(0, offset-PAGE_SIZE) if offset is not None else None))
    following.clicked.connect(lambda: move(next_offset))
    picker.currentIndexChanged.connect(clear)
    for entry in fields.values():
        entry.textChanged.connect(clear)
    clear()
    dialog.open()
