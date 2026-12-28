"""Local-only, modeless A-111 target review; never confirms or edits selection."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .document import WorkbenchError
from .help_panel import FeedbackLabel
from .handoff_context import context_arguments

MENU_TITLE = "Codex 交接复核…"
_PAGE = 12
_REASONS = {"LAYER_HIDDEN": "图层隐藏", "LAYER_LOCKED": "图层锁定"}


def _button(caption, name):
    button = QPushButton(caption, objectName=name)
    button.setAutoDefault(False)
    return button


def _plain_label(name):
    label = QLabel(objectName=name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class HandoffReview(QDialog):
    def __init__(self, window):
        super().__init__(window, objectName="handoffReview")
        self._window = window
        self.setWindowTitle("Codex 交接复核（只读）")
        self.setModal(False)
        self.resize(810, 460)
        self.page = None
        self._stamp = None
        self._generation = 0
        self.connection = _plain_label("handoffConnection")
        self.rows = QTableWidget(objectName="handoffRows")
        self.rows.setColumnCount(5)
        self.rows.setHorizontalHeaderLabels(("复核", "选区顺序 / 类型", "图层", "对象 ID", "编辑条件"))
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.verticalHeader().hide()
        header = self.rows.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.refresh_button = _button("重新读取", "handoffRefresh")
        self.previous = _button("上一页", "handoffPrevious")
        self.next = _button("下一页", "handoffNext")
        self.takeback = _button("接回当前外部试算…", "handoffTakeback")
        close = _button("关闭", "handoffClose")
        row = QHBoxLayout()
        for button in (self.refresh_button, self.previous, self.next, self.takeback):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.connection)
        self.summary = FeedbackLabel(layout, name="handoffSummary", prefix="handoffSummary")
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.rows, 1)
        self.target = FeedbackLabel(layout, name="handoffTarget", prefix="handoffTarget")
        self.target.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addLayout(row)
        self.refresh_button.clicked.connect(self.refresh)
        self.previous.clicked.connect(lambda: self.navigate(-1))
        self.next.clicked.connect(lambda: self.navigate(1))
        self.takeback.clicked.connect(self.takeback_trial)
        close.clicked.connect(self.close)
        window._document_refreshed.connect(self.context_changed)
        self.invalidate("请重新读取当前工程和选区。")

    def _context(self):
        doc = self._window.commands.document
        return (doc, id(doc.drawing), doc.id, doc.revision, doc.selection_epoch,
                doc.project_path, doc.source_path, doc.dirty, self._window._command_serial)

    def _current(self):
        return (self.page is not None and self.isVisible() and not self.isMinimized()
                and self._window.isVisible() and not self._window.isMinimized() and not self._window._switching_command
                and self._stamp == self._context())

    def update_connection(self):
        self.connection.setText(self._window.bridge.toolTip())
        self.takeback.setEnabled(self.page is not None and self._window._bridge_ready)

    def invalidate(self, message="工程、选区或命令已改变，请重新读取。"):
        self._generation += 1
        self.page = self._stamp = None
        self._window.canvas.clear_handoff_mark(self)
        self.rows.clearContents()
        self.rows.setRowCount(0)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.takeback.setEnabled(False)
        self.summary.setText(message)
        self.target.setText("没有高亮目标。复核不会改选区或确认写入。")

    def context_changed(self):
        if self.page is not None and not self._current():
            self.invalidate()

    def hideEvent(self, event):
        self.invalidate("复核已关闭，请重新读取。")
        super().hideEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and hasattr(self, "rows"):
            self.invalidate("复核窗口已最小化，请重新读取。")
        super().changeEvent(event)

    def refresh(self):
        if not self.isVisible() or self.isMinimized() or self._window._switching_command:
            return
        self.update_connection()
        self.invalidate()
        self._read_page(0)

    def _indicate(self, target, error, *, retire=False):
        if retire:
            self.invalidate()
        generation, observed = self._generation, self._context()
        target.present(error, "handoff", lambda: self._generation == generation
                       and self.isVisible() and not self.isMinimized()
                       and self._window.isVisible() and self._context() == observed)

    def _read_page(self, offset, context=None):
        start = self._context()
        generation = self._generation
        try:
            page = self._window.commands.read_handoff_context(self._window.workspace,
                                                             offset=offset, limit=_PAGE,
                                                             **(context or {}))
        except WorkbenchError as error:
            if generation == self._generation:
                self._indicate(self.summary, error, retire=True)
            return
        if (generation != self._generation or not self.isVisible() or self.isMinimized()
                or start != self._context() or self._window._switching_command):
            return
        self.page, self._stamp = page, start
        self.rows.setRowCount(len(page["entities"]))
        for row_number, row in enumerate(page["entities"]):
            button = _button("高亮", "handoffHighlight")
            button.setProperty("entity_id", row["id"])
            button.setEnabled(row["id"] in self._window.canvas.items_by_id)
            button.clicked.connect(lambda checked=False, key=row["id"], mark=generation:
                                   self.highlight(key, mark))
            self.rows.setCellWidget(row_number, 0, button)
            status = "图层可编辑（未确认）" if row["editable"] else " / ".join(
                _REASONS.get(reason, reason) for reason in row["blocked_reasons"])
            values = (f"{row['selection_index'] + 1} · {row['type']}", row["layer"], row["id"], status)
            for column, value in enumerate(values, 1):
                self.rows.setItem(row_number, column, QTableWidgetItem(value))
        count = page["count"]
        status = "无选区" if count == 0 else ("唯一已选对象" if count == 1 else "多个已选对象，须明确目标")
        self.summary.setText(f"工作区键：{page['workspace_key']}\n工程：{page['document_label']}"
                             f" · {page['document_id']}\n修订 {page['revision']} · 选区代数 "
                             f"{page['selection_epoch']} · mm · {status}（{count}）"
                             + (f" · 次序 {offset + 1}–{offset + len(page['entities'])}" if page["entities"] else "")
                             + (" · 未保存" if page["dirty"] else ""))
        self.previous.setEnabled(offset > 0)
        self.next.setEnabled(page["next_offset"] is not None)
        self.takeback.setEnabled(self._window._bridge_ready)

    def takeback_trial(self):
        if not self._current() or not self._window._bridge_ready:
            self.invalidate("请先确认同一工作区已监听，并重新读取。")
            return
        generation = self._generation
        commands = self._window.commands
        try:
            ticket = commands._read_managed_edit_handoff(self._window.workspace, context_arguments(self.page))
        except WorkbenchError as error:
            if generation == self._generation:
                self._indicate(self.target, error)
            return
        if generation != self._generation or not self._current() or not self._window._bridge_ready:
            return
        # Closing this read-only page does not independently approve or rebuild
        # anything. The form opens the exact real in-memory ticket just retrieved.
        self.hide()
        from .edit_transaction_panel import open_edit_transaction
        if not open_edit_transaction(self._window, managed_ticket=ticket):
            self._window.status.setText("外部试算已失效，未执行任何编辑。请重新核对后试算。")

    def navigate(self, direction):
        if not self._current():
            self.invalidate()
            return
        offset = self.page["next_offset"] if direction > 0 else max(0, self.page["offset"] - _PAGE)
        if offset is None or offset == self.page["offset"]:
            return
        context = context_arguments(self.page)
        self.invalidate("正在复核原快照。")
        self._read_page(offset, context)

    def highlight(self, entity_id, generation):
        if generation != self._generation:
            return
        if not self._current():
            self.invalidate()
            return
        # Recheck current page and exact ID before changing just this overlay.
        try:
            review = self._window.commands.read_handoff_context(
                self._window.workspace, **context_arguments(self.page),
                offset=self.page["offset"], limit=_PAGE)
        except WorkbenchError as error:
            if generation == self._generation:
                self._indicate(self.summary, error, retire=True)
            return
        if generation != self._generation or not self._current():
            return
        row = next((row for row in review["entities"] if row["id"] == entity_id), None)
        if row is None or not self._window.canvas.set_handoff_mark(self, entity_id, row["selection_index"]):
            self._window.canvas.clear_handoff_mark(self)
            self.target.setText("该目标不可见，未作高亮。")
            return
        self.target.setText(f"紫色虚线复核目标 {row['selection_index'] + 1}：{entity_id}。"
                            "重叠同形对象可能共享轮廓；按完整 ID 核对，不改变实际选区。")


def open_handoff_review(window):
    panel = window._handoff_review
    if panel is None:
        panel = window._handoff_review = HandoffReview(window)
    panel.showNormal()
    panel.raise_()
    panel.refresh()
