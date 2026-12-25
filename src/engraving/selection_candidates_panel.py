"""Explicit, disposable desktop review of the shared S28 candidate snapshot."""

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialogButtonBox, QHBoxLayout,
    QHeaderView, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .document import WorkbenchError
from .relief_finishing_panel import _FormVisibility, _text
from .selection_candidates import ENTITY_TYPES, ROLES

MENU_TITLE = "查找和确认候选对象…"
DIALOG_TITLE = "查找和确认候选对象"
_PREFIX = "selectionCandidates"
_PAGE = 12
_STATUSES = {"not_found": "没有命中", "unique": "唯一候选", "ambiguous": "多个候选，需要明确选择"}
_REASONS = {"LAYER_LOCKED": "图层锁定 · 不可确认", "LAYER_HIDDEN": "图层隐藏或冻结 · 不可确认"}
_ROLES = {"on_line": "沿线", "region": "区域", "outline": "外框", "ignore": "忽略", "unassigned": "未指定"}


def _named(cls, suffix, *args):
    return cls(*args, objectName=_PREFIX + suffix)


def _combo(suffix, pairs):
    widget = _named(QComboBox, suffix)
    for item, caption in pairs:
        widget.addItem(caption, item)
    return widget


def _button(suffix, title):
    button = _named(QPushButton, suffix, title)
    button.setAutoDefault(False)
    return button


class CandidateReview(QWidget):
    def __init__(self, canvas, active, confirm):
        super().__init__(objectName=_PREFIX + "Review")
        self._canvas, self._active, self._confirm = canvas, active, confirm
        self.snapshot, self.page, self.offset = None, None, 0
        self._choices = ()
        self._page_epoch = 0
        self.summary = _text(_PREFIX + "Summary")
        self.rows = _named(QTableWidget, "Rows")
        self.rows.setColumnCount(5)
        self.rows.setHorizontalHeaderLabels(("确认", "图纸位置 / 类型", "图层 / 用途", "稳定对象 ID", "状态"))
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.setAlternatingRowColors(True)
        self.rows.verticalHeader().hide()
        header = self.rows.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.rows.setMinimumHeight(145)
        self.previous, self.next = _button("Previous", "上一页"), _button("Next", "下一页")
        self.confirm = _button("Confirm", "确认勾选并替换选区")
        links = QHBoxLayout()
        links.addWidget(self.previous)
        links.addWidget(self.next)
        links.addStretch()
        links.addWidget(self.confirm)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.summary)
        layout.addWidget(self.rows, 1)
        layout.addLayout(links)
        self.previous.clicked.connect(lambda: self._navigate(-1))
        self.next.clicked.connect(lambda: self._navigate(1))
        self.confirm.clicked.connect(self._apply)
        self.clear()

    def _clear_page(self):
        self._page_epoch += 1  # Deferred callbacks from an old checkbox cannot change confirmation.
        self._choices = ()
        self.rows.clearContents()
        self.rows.setRowCount(0)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.confirm.setEnabled(False)
        self._canvas.set_selection_candidate_marks()

    def clear(self):
        self.snapshot, self.page, self.offset = None, None, 0
        self._clear_page()
        self.summary.setText("请查找候选。不会自动更改选区。")

    def show_snapshot(self, snapshot):
        self.snapshot = snapshot
        self._render(0)

    def _render(self, offset):
        if not self._active() or self.snapshot is None:
            return
        self._clear_page()
        page = self.snapshot.page(offset, _PAGE)
        self.page, self.offset = page, offset
        self.rows.setRowCount(len(page["candidates"]))
        epoch = self._page_epoch
        choices, marks = [], []
        for i, row in enumerate(page["candidates"]):
            key, drawing_index = row["entity_id"], row["drawing_index"]
            choice = QCheckBox(objectName="selectionCandidateChoice")
            choice.setProperty("entity_id", key)
            choice.setAccessibleName(f"勾选图纸对象 {drawing_index + 1}，{key}")
            choice.setEnabled(row["selectable"])
            self.rows.setCellWidget(i, 0, choice)
            status = _REASONS[row["blocked_reason"]] if not row["selectable"] else "可确认"
            if row["selected"]:
                status += " · 已在当前选区"
            columns = (f"{drawing_index + 1} · {row['type']}",
                       f"{row['layer']} · {_ROLES[row['role'] or 'unassigned']}", key, status)
            for column, value in enumerate(columns, 1):
                item = QTableWidgetItem(value)
                item.setToolTip(f"<qt>{escape(value)}</qt>")
                self.rows.setItem(i, column, item)
            if row["selectable"]:
                box = row["bounds_mm"]
                marks.append((key, drawing_index, tuple(box[name] for name in ("min_x", "min_y", "max_x", "max_y"))))
                choices.append(choice)
                choice.toggled.connect(lambda _checked, mark=epoch: self._check(mark))
        self._choices = tuple(choices)
        count = len(page["candidates"])
        self.summary.setText(f"{_STATUSES[page['status']]} · 命中 {page['total']} · 可确认 {page['selectable_count']}"
                             + (f" · 候选 {offset + 1}–{offset + count}" if count else "")
                             + "\n画布橙色编号是本页可选对象的临时外框，并非选区。翻页不保留勾选。")
        self.rows.scrollToTop()
        self._canvas.set_selection_candidate_marks(marks)
        self.previous.setEnabled(offset > 0)
        self.next.setEnabled(page["next_offset"] is not None)

    def _navigate(self, direction):
        if self.page is None or not self._active():
            return
        offset = self.page["next_offset"] if direction > 0 else max(0, self.offset - _PAGE)
        if offset is not None and offset != self.offset:
            self._render(offset)

    def _check(self, epoch):
        if epoch == self._page_epoch and self.page is not None and self._active():
            self.confirm.setEnabled(any(box.isChecked() for box in self._choices))

    def _apply(self):
        if self.page is not None and self._active() and self.confirm.isEnabled():
            ids = [box.property("entity_id") for box in self._choices if box.isChecked()]
            if ids:
                self._confirm(self.snapshot, ids)


def open_selection_candidates(window):
    result = window._command_form(DIALOG_TITLE)
    if result is None:
        return
    dialog, layout, form = result
    dialog.resize(710, 520)
    scopes = ((None, "请选择查找范围"), ("drawing", "当前图纸"), ("selected", "仅当前选区"))
    states = (("visible", "可见（含锁定）"), ("selectable", "仅可选"), ("all", "含隐藏和冻结"))
    fields = {
        "scope": _combo("Scope", scopes),
        "layer_state": _combo("LayerState", states),
        "layer": _named(QLineEdit, "Layer"),
        "entity_type": _combo("EntityType", [(None, "不限类型"), *((kind, kind) for kind in ENTITY_TYPES)]),
        "role": _combo("Role", [(None, "不限用途"), *((role, _ROLES[role]) for role in ROLES)]),
        "group_id": _named(QLineEdit, "GroupId"),
        "entity_id": _named(QLineEdit, "EntityId"),
    }
    for name, title in zip(fields, ("查找范围", "图层状态", "确切图层名", "对象类型", "用途",
                                    "确切组 ID（含子组）", "确切对象 ID"), strict=True):
        field = fields[name]
        if isinstance(field, QLineEdit):
            field.setPlaceholderText("留空则不限")
        form.addRow(title, field)

    commands = window.commands
    generation = 0
    error = _text("error")
    prepare = _button("Prepare", "查找候选")

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and window.isVisible() and dialog.isVisible() and not window.isMinimized() and not dialog.isMinimized())

    def clear(*_):
        nonlocal generation
        generation += 1
        if isValid(review) and isValid(window) and window._operation_form is dialog:
            review.clear()
            error.clear()
            prepare.setEnabled(window._operation_context == window._context_stamp()
                               and fields["scope"].currentData() is not None)

    def failed(issue):
        clear()
        if active():
            error.setText(f"{issue.code}：{issue}")

    def confirm(snapshot, ids):
        # Consume the exact visible review before invoking an operation that can refresh Qt.
        clear()
        context = snapshot.context
        try:
            answer = commands.confirm_selection_candidates(snapshot.query.report(), ids, snapshot.candidate_hash,
                                                           context.document_id, context.revision, context.selection_epoch)
        except WorkbenchError as issue:
            failed(issue)
            return
        if isValid(dialog) and window._operation_form is dialog:
            window.status.setText(f"已确认选区 · {len(answer['entity_ids'])} 个对象")
            dialog.accept()

    review = CandidateReview(window.canvas, active, confirm)
    layout.addWidget(review, 1)
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    buttons.addButton(prepare, QDialogButtonBox.ButtonRole.ActionRole)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def query():
        if not active() or not prepare.isEnabled():
            return
        clear()
        stamp = generation
        filters = {}
        for key, field in fields.items():
            value = field.currentData() if isinstance(field, QComboBox) else field.text() or None
            if value is not None:
                filters[key] = value
        try:
            snapshot = commands._selection_candidates_snapshot(filters, **commands.guard())
        except WorkbenchError as issue:
            if active() and generation == stamp:
                failed(issue)
            return
        if active() and generation == stamp:
            review.show_snapshot(snapshot)

    dialog._repair_reset = clear
    watcher = _FormVisibility(dialog, window, clear)

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    prepare.clicked.connect(query)
    for field in fields.values():
        signal = field.currentIndexChanged if isinstance(field, QComboBox) else field.textChanged
        signal.connect(clear)
    clear()
    # Keep the canvas visible/usable while the evidence is open; a manual
    # selection or an edit still retires the bound snapshot before any confirm.
    dialog.show()
