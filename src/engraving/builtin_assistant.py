"""A-219: a local-only front door to the existing reviewed Chinese task workflow."""

import re

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QComboBox, QDockWidget, QFormLayout, QFrame, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .chinese_edit_panel import open_chinese_edit_task
from .chinese_edit_task import MAX_CLAUSES, parse
from .desktop_actions import modal_blocks
from .document import WorkbenchError
from .handoff_context import context_arguments

TITLE = "内置助手"
_PREFIX = "a219Assistant"
_ROLES = {"on_line": "沿线", "region": "区域", "outline": "外框", "ignore": "忽略", "clear": "明确清除"}


def _button(suffix, caption):
    button = QPushButton(caption, objectName=_PREFIX + suffix)
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


def _label(suffix, caption):
    label = QLabel(caption, objectName=_PREFIX + suffix)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _draft_text(page, kind, inputs):
    # Never interpret an axis field as part of the task grammar. Delegate numeric
    # limits/precision and the final exact object grammar to S30 itself.
    if kind == "move":
        dx, dy = inputs
        if not all(re.fullmatch(r"[+0-9.\-]{1,27}", value) for value in (dx, dy)):
            raise WorkbenchError("INVALID_CHINESE_TASK", "请明确填写两轴毫米数，小数用点；不移动的轴填 0。")
        operation, suffix = "move_entities", f"平移 X{dx}毫米，Y{dy}毫米"
    elif kind == "role" and inputs in _ROLES:
        operation = "set_contour_roles"
        suffix = "的轮廓角色清除" if inputs == "clear" else f"的轮廓角色设为{_ROLES[inputs]}"
    else:
        raise WorkbenchError("INVALID_CHINESE_TASK", "请明确选择要设置的角色或清除角色。")
    ids = [row["id"] for row in page["entities"]]
    task = "；".join(f"把对象「{key}」{suffix}" for key in ids)
    clauses = parse(task)
    if (len(clauses) != len(ids) or any(clause.operation != operation or
            clause.query_parts != (("entity_id", key),) for key, clause in zip(ids, clauses))):
        raise WorkbenchError("INVALID_CHINESE_TASK", "对象 ID 无法按中文任务的完整 ID 句式表达。")
    return task


class BuiltinAssistantDock(QDockWidget):
    def __init__(self, window):
        super().__init__(TITLE, window, objectName=_PREFIX + "Dock")
        self.host = window
        self._owned_panel = None
        self._sculpt_dialog = None
        self._opening = self._exposed = False
        self._generation = self._input_generation = 0
        self._page = self._stamp = None
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        # All fields, including the local selection snapshot, are transient. No
        # alternate client, credential store, provider discovery or send button.
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(_label("Intro", "不连接模型也能编辑。选区仅在本机查看；打开助手不会读图或发送数据。"))
        refresh = _button("Refresh", "读取当前选区（仅本机）")
        self.snapshot = QPlainTextEdit(objectName=_PREFIX + "Snapshot")
        self.snapshot.setAccessibleName("本地选区快照")
        self.snapshot.setReadOnly(True)
        self.snapshot.setTabChangesFocus(True)
        self.snapshot.setPlaceholderText("点“读取当前选区”，核对目标后再填平移量或选择轮廓角色。")
        self.snapshot.setMinimumHeight(76)
        layout.addWidget(refresh)
        layout.addWidget(self.snapshot, 1)
        form = QFormLayout()
        self.dx, self.dy = (QLineEdit(objectName=_PREFIX + axis) for axis in ("DX", "DY"))
        for axis, field in (("X", self.dx), ("Y", self.dy)):
            caption = f"{axis} 平移 (mm)"
            field.setAccessibleName(caption)
            field.setPlaceholderText("含方向；不移动填 0")
            form.addRow(caption, field)
        layout.addLayout(form)
        self.move_button = _button("Move", "把选区平移带入中文编辑…")
        self.move_button.setEnabled(False)
        edit = _button("Edit", "打开离线中文编辑…")
        model = _button("Model", "可选模型与 API 设置…")
        layout.addWidget(self.move_button)
        self.role = QComboBox(objectName=_PREFIX + "Role")
        self.role.setAccessibleName("选区轮廓角色")
        self.role.addItem("请选择轮廓角色…", None)
        for value, caption in _ROLES.items():
            self.role.addItem(caption, value)
        self.role_button = _button("RoleDraft", "把选区角色带入中文编辑…")
        self.role_button.setEnabled(False)
        layout.addWidget(self.role)
        layout.addWidget(self.role_button)
        sculpt = _button("Sculpt", "三维模型交接（离线）…")
        layout.addWidget(sculpt)
        machining = _button("ProcessReview", "工艺参数、方案与影响（只读）…")
        layout.addWidget(machining)
        machining.clicked.connect(self._show_process_review)
        layout.addWidget(edit)
        layout.addWidget(model)
        self.status = _label("Status", "离线使用无需配置。模型只建议文字，每次外发均须另行审阅、同意。")
        layout.addWidget(self.status)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        self.setWidget(scroll)
        refresh.clicked.connect(self.refresh_selection)
        self.move_button.clicked.connect(lambda: self._prepare("move"))
        self.role_button.clicked.connect(lambda: self._prepare("role"))
        for field in (self.dx, self.dy):
            field.textChanged.connect(self._input_changed)
        self.role.currentIndexChanged.connect(self._input_changed)
        sculpt.clicked.connect(self._show_sculpt)
        edit.clicked.connect(lambda: self._show_wizard(model=False))
        model.clicked.connect(lambda: self._show_wizard(model=True))
        window._document_refreshed.connect(self._context_changed)
        self.visibilityChanged.connect(self._visibility)
        window.installEventFilter(self)

    def _active(self):
        w = self.host
        return (self._exposed and self.isVisible() and not self.isMinimized() and w.isVisible() and not w.isMinimized()
                and not w._closing_project and not w._switching_command and not modal_blocks(w))

    def _context(self):
        w = self.host
        doc = w.commands.document
        return (w.workspace, id(doc), id(doc.drawing), *w._context_stamp(), doc.project_path, doc.source_path)

    def _input_changed(self, *_):
        self._input_generation += 1
        self.role_button.setEnabled(self.move_button.isEnabled() and self.role.currentData() in _ROLES)

    def _clear_snapshot(self):
        self._generation += 1
        self._page = self._stamp = None
        self.snapshot.clear()
        self.move_button.setEnabled(False)
        self.role_button.setEnabled(False)

    def _context_changed(self):
        if self._page is not None and self._stamp != self._context():
            self._clear_snapshot()
            self.status.setText("工程或选区已改变，请重新读取；不会沿用旧目标。")

    def show_from_menu(self, checked):
        self.setVisible(checked)
        if checked:
            self.raise_()  # Also bring a tabified panel to the front.

    def _visibility(self, visible):
        self._exposed = visible  # A tabified dock may be geometrically visible behind another tab.
        if visible:
            self.status.setText("离线使用无需配置。模型只建议文字，每次外发均须另行审阅、同意。")
        else:
            self._retire()

    def eventFilter(self, watched, event):
        if (watched is self.host and (event.type() == QEvent.Type.Hide or
                event.type() == QEvent.Type.WindowStateChange and self.host.isMinimized())):
            self._retire()
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.Type.WindowStateChange and self.isMinimized()
                and hasattr(self, "snapshot")):
            self._retire()

    def _retire(self):
        self._clear_snapshot()
        self.dx.clear()
        self.dy.clear()
        self.role.setCurrentIndex(0)
        self.status.setText("助手已收起。重新打开后可离线使用，或单次审阅模型请求。")
        sd,self._sculpt_dialog=self._sculpt_dialog,None
        if sd is not None and isValid(sd) and self.host._operation_form is sd:sd.reject()
        panel, self._owned_panel = self._owned_panel, None
        if panel is not None and isValid(panel) and panel.owned():
            # Only this dialog: never invoke the global command switch here.
            # Existing S30 cleanup dismisses its exact preview/review, erases
            # its one-time token and ignores an already-sent reply.
            panel.dialog.reject()

    def refresh_selection(self):
        if not self._active():
            return
        self._clear_snapshot()
        generation, stamp = self._generation, self._context()
        try:
            page = self.host.commands.read_handoff_context(self.host.workspace, limit=MAX_CLAUSES)
        except WorkbenchError as error:
            if self._active() and generation == self._generation:
                self.status.setText(f"{error.code}：{error}")
            return
        if not self._active() or generation != self._generation or stamp != self._context():
            return
        rows = page["entities"]
        lines = [f"工作区：{page['workspace_key']}", f"工程 ID：{page['document_id']}",
                 f"版本 {page['revision']} · 选区代数 {page['selection_epoch']} · 共 {page['count']} 个对象"]
        for row in rows:
            permission = "图层可编辑" if row["editable"] else "图层只读"
            lines.append(f"{row['selection_index'] + 1}. {row['id']} · {row['type']} · {row['layer']} · {permission}")
        self._page, self._stamp = page, stamp
        self.snapshot.setPlainText("\n".join(lines))
        if page["next_offset"] is not None:
            self.status.setText(f"只显示前 {MAX_CLAUSES} 个对象，不会用前缀代替整组选区。请缩小选区。")
        elif not rows:
            self.status.setText("当前没有已选对象。可去画布选择后重新读取，也可直接打开中文编辑。")
        elif not all(row["editable"] for row in rows):
            self.status.setText("选区含只读对象，不生成部分任务。请检查图层或调整选区再读取。")
        else:
            self.move_button.setEnabled(True)
            self.role_button.setEnabled(self.role.currentData() in _ROLES)
            self.status.setText("核对上面的对象和顺序。可填两轴毫米量，或选择轮廓角色。带入后仍须查找、预览、确认。")

    def _other_tool_busy(self):
        w = self.host
        # Starting an ordinary command closes other forms, cancels picks and
        # invalidates previews. Never silently do this on a dock shortcut.
        return (w._operation_form is not None or w._cam_dock is not None or w.canvas.picking
                or bool((w.canvas.view_summary() or {}).get("window_observation"))
                or w._new_project_pending or w.commands._preview_ticket is not None
                or any(dialog is not None and isValid(dialog) and dialog.isVisible() for dialog in
                       (w._handoff_review, w._operation_impact_review, w._paired_plaque_dialog,
                        w._paired_plaque_author, w._paired_plaque_check_dialog)))

    def _wizard(self):
        if not self._active() or self._opening:
            return None
        panel = self._owned_panel
        if panel is not None and isValid(panel) and panel.owned():
            if panel.edit_running or panel.dxf.running:
                self.status.setText("原向导正在核对操作，请等待它返回。")
                return None
            if not panel.active():
                self.status.setText("原向导已隐藏或工程已变化；请先关闭原向导再打开。已保留原草稿。")
                return None
            return panel
        self._owned_panel = None
        if self._other_tool_busy():
            self.status.setText("请先完成或取消现有命令、拾取或待审预览，再打开助手向导；原草稿未替换。")
            return None
        self._opening = True
        generation = self._generation
        try:
            panel = open_chinese_edit_task(self.host)
            if panel is None or not isValid(panel) or not panel.owned():
                return None
            if not self._active() or generation != self._generation:
                panel.dialog.reject()
                return None
            self._owned_panel = panel
            panel.dialog.finished.connect(lambda _result: self._release(panel))
            return panel
        finally:
            self._opening = False

    def _release(self, panel):
        if self._owned_panel is panel:
            self._owned_panel = None

    def _show_process_review(self):
        if not self._active() or self._opening:
            return
        if self._other_tool_busy():
            self.status.setText("请先完成或取消当前命令。")
            return
        from .process_review_panel import open_review
        open_review(self.host)

    def _show_sculpt(self):
        if not self._active() or self._opening:return
        sd=self._sculpt_dialog
        if sd is not None and isValid(sd) and self.host._operation_form is sd:
            sd.raise_();sd.activateWindow();return
        if self._other_tool_busy():
            self.status.setText("请先完成或取消当前命令。");return
        from .sculpt_handoff_panel import open_handoff
        self._sculpt_dialog=open_handoff(self.host)
        # Opening the form only inspects the shared selection; it does not
        # send data to a provider or consume a pending external sculpt ticket.

    def _show_wizard(self, *, model):
        panel = self._wizard()
        if panel is not None:
            panel.tabs.setCurrentWidget(panel.suggestion if model else panel.edit_page)
            panel.dialog.raise_()
            panel.dialog.activateWindow()

    def _prepare(self, kind):
        button = self.move_button if kind == "move" else self.role_button
        if not self._active() or not button.isEnabled() or self._page is None:
            return
        page, stamp, input_generation = self._page, self._stamp, self._input_generation
        inputs = (self.dx.text().strip(), self.dy.text().strip()) if kind == "move" else self.role.currentData()
        if stamp != self._context():
            self._context_changed()
            return
        try:
            check = self.host.commands.read_handoff_context(
                self.host.workspace, **context_arguments(page), limit=MAX_CLAUSES)
            if check != page:
                raise WorkbenchError("STALE_SELECTION", "选区或编辑条件已变化，请重新读取。")
            task = _draft_text(page, kind, inputs)
        except WorkbenchError as error:
            if self._page is page:
                if error.code != "INVALID_CHINESE_TASK":
                    self._clear_snapshot()
                self.status.setText(f"{error.code}：{error}")
            return
        if self._page is not page or stamp != self._context() or input_generation != self._input_generation:
            return
        panel = self._wizard()
        if (panel is None or not self._active() or not panel.active() or self._page is not page
                or stamp != self._context() or input_generation != self._input_generation):
            return
        previous = panel.task.toPlainText()
        if previous and previous != task:
            self.status.setText("已有不同的中文编辑草稿，未替换。请先处理或清空原草稿。")
            return
        if not previous:
            panel.task.setPlainText(task)
        if self._active() and isValid(panel) and panel.active() and self._page is page:
            panel.tabs.setCurrentWidget(panel.edit_page)
            panel.dialog.raise_()
            panel.dialog.activateWindow()
            panel.task.setFocus()
            self.status.setText("已带入本地文字，未查找或改图。请在向导中查找、预览，再明确确认。")
