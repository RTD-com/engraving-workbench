"""A separate desktop review of S30's fixed Chinese blank-drawing command."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialogButtonBox, QHBoxLayout, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget
from shiboken6 import isValid

from .cam import canonical_digest
from .capsule_contour_panel import _shown, _watch
from .chinese_drawing_profile_panel import ChineseDrawingProfilePanel
from .chinese_drawing_task import SCOPE
from .chinese_edit_dxf_panel import ChineseDxfPanel
from .chinese_edit_panel import _args
from .document import WorkbenchError
from .help_panel import FeedbackLabel, current_form
from .relief_finishing_panel import _text

MENU_TITLE = "空白图纸：中文批绘制…"
DIALOG_TITLE = "空白图纸：中文批绘制"
_EXAMPLE = "在图层「0」画直线，起点 X0毫米，Y0毫米，终点 X10毫米，Y5毫米"


def _stamp(row):
    return (row["document_id"], row["revision"], row["selection_epoch"])


def _review(row, *, current=False):
    what = "实际图元" if current else "待建图元"
    lines = [f"原句：{row['source_task']}", f"工程 {row['document_id']} · 版本 {row['revision']} · 选区代数 {row['selection_epoch']}",
             f"{what} {row['entity_count']} 个 · 图纸坐标（毫米）"]
    for e in row["entities"]:
        geom = (f"起点 {e['start']} → 终点 {e['end']}" if e["type"] == "LINE"
                else f"圆心 {e['center']} · 半径 {e['radius']}")
        bounds = e["bounds_mm"]
        lines.extend([f"{e['index']+1}. {e['type']} · 图层「{e['layer']}」 · ID {e['id']}", f"    {geom}",
                      f"    外框 ({bounds['min_x']}, {bounds['min_y']}) 至 ({bounds['max_x']}, {bounds['max_y']})"])
    return "\n".join(lines)


def _intact(p):
    body = {k: v for k, v in p.items() if k not in ("plan_hash", "confirmation_required", "expires_in_seconds")}
    return (p["scope"] == SCOPE and p["units"] == "mm" and p["confirmation_required"] is True
            and not any(p[k] for k in ("selection_changed", "existing_entities_changed", "writes_files"))
            and canonical_digest(body) == p["plan_hash"])


def _button(title):
    b = QPushButton(title)
    b.setAutoDefault(False)
    b.setDefault(False)
    return b


class ChineseDrawingPanel(QWidget):
    def __init__(self, window, dialog):
        super().__init__(objectName="chineseBlankDrawingPanel")
        self.window, self.dialog, self.c = window, dialog, window.commands
        self.preview = self.result = self.pending = None
        self.serial = 0
        self.busy = False
        self.task = QPlainTextEdit(objectName="chineseBlankDrawingText")
        self.task.setTabChangesFocus(True)
        self.task.setMaximumHeight(78)
        self.task.setPlaceholderText(_EXAMPLE)
        self.details = QPlainTextEdit(objectName="chineseBlankDrawingDetails")
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("预览不改图。这里将逐项显示图层、几何、外框及待建 ID。")
        self.details.setTabChangesFocus(True)
        self.preview_button, self.confirm_button, self.read_button = map(_button, ("预览待建图元", "确认整批绘制", "复核当前图元"))
        self.revoke_button = _button("撤销预览")
        self.draw_page = QWidget()
        layout = QVBoxLayout(self.draw_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_text("chineseBlankDrawingIntro",
                               "只在空白图纸上绘制直线、圆。请写明已有图层和毫米值；多步以中文分号隔开，最多 12 步。"))
        layout.addWidget(self.task)
        row = QHBoxLayout()
        for b in (self.preview_button, self.revoke_button, self.confirm_button, self.read_button):
            row.addWidget(b)
        layout.addLayout(row)
        layout.addWidget(self.details, 1)
        self.error = FeedbackLabel(layout)
        self.tabs = QTabWidget(objectName="chineseBlankDrawingTabs")
        self.dxf = ChineseDxfPanel(self, whole_drawing=True)
        self.tabs.addTab(self.draw_page, "1. 中文批绘制")
        self.tabs.addTab(self.dxf, "2. 另行交接整批 DXF")
        self.profile = ChineseDrawingProfilePanel(self)
        self.tabs.addTab(self.profile, "3. 定稿四线轮廓试算")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.tabs)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.poll)
        self.task.textChanged.connect(self.retire)
        self.revoke_button.clicked.connect(self.retire)
        self.preview_button.clicked.connect(self.stage)
        self.confirm_button.clicked.connect(self.apply)
        self.read_button.clicked.connect(self.review)
        self.update_controls()

    def owned(self):
        return isValid(self.dialog) and isValid(self.window) and self.window._operation_form is self.dialog

    @property
    def commands(self):
        return self.c

    @property
    def edit_running(self):
        return self.busy

    def visible(self):
        return _shown(self.window, self.dialog)

    def ready(self):
        return self.visible() and self.window._form_is_current(self.dialog)

    # The shared file-handoff panel reuses the same active-command/visibility checks as the edit task.
    active = ready

    def result_is_current(self):
        result = self.result
        if result is None or not self.ready() or _stamp(result) != self.window._context_stamp():
            return False
        try:
            actual = self.c.read_chinese_drawing_result(**_args(result, "result_id", "result_hash"))
        except WorkbenchError:
            actual = None
        if actual == result and self.result is result and self.ready():
            return True
        if self.result is result:
            self.retire()
            where = self.profile.status if self.tabs.currentWidget() is self.profile else self.dxf.error
            where.setText("本批绘制定稿已不能从当前工程复核，不能继续交接或试算。")
        return False

    def _tab_changed(self, _index):
        target = self.tabs.currentWidget()
        if target is not self.profile:
            self.profile.retire()
        if target is not self.dxf:
            self.dxf.retire()
        if target is not self.draw_page:
            if self.preview is not None or self.pending is not None:
                self.retire()
            if self.result is not None:
                self.result_is_current()
        self.update_controls()

    def update_controls(self):
        if not self.owned():
            return
        live = (not self.busy and not self.dxf.running
                and self.window._operation_context == self.window._context_stamp())
        draw = live and self.tabs.currentWidget() is self.draw_page
        self.preview_button.setEnabled(draw and bool(self.task.toPlainText().strip()) and self.result is None)
        self.revoke_button.setEnabled(draw and self.preview is not None)
        self.confirm_button.setEnabled(draw and self.preview is not None)
        self.read_button.setEnabled(draw and self.result is not None)
        if (self.preview is not None or self.result is not None) and live:
            # Restarting an active QTimer postpones the cross-caller check.
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        self.dxf.sync(self.result)
        self.profile.sync(self.result)

    _update = update_controls

    def retire(self):
        self.serial += 1
        self.profile.retire()
        self.dxf.retire()
        for row in (self.preview, self.pending):
            if row is not None:
                self.c._dismiss_chinese_drawing_preview(row)
        self.preview = self.result = None
        self.details.clear()
        self.error.clear()
        self.update_controls()

    def model_reset(self):
        if self.profile.expects_keep_reset():
            return  # One possible S21 self-edit; do not adopt it as a new S30 drawing receipt.
        p = self.pending
        if (p and _shown(self.window, self.dialog) and not self.window._switching_command
                and self.window._operation_context is None
                and self.window._context_stamp() == (p["document_id"], p["revision"]+1, p["selection_epoch"])):
            return  # Possible self-commit. Do not adopt this revision until we read the actual result.
        self.retire()

    def poll(self):
        if not self.ready():
            return
        if self.preview is not None and not self.c._chinese_drawing_preview_current(self.preview):
            self.retire()
            self.error.setText("绘制预览已过期、已使用或已被替换。请重新预览。")
        if self.tabs.currentWidget() is self.dxf:
            self.dxf.poll()
        elif self.tabs.currentWidget() is self.profile and self.result is not None and not self.profile.running:
            self.result_is_current()

    def _indicate(self, issue, *, correcting=False, readback=False):
        serial, context, observed = self.serial, self.window._operation_context, self.window._context_stamp()
        self.error.present(issue, "chinese" if correcting else "confirm",
                           lambda: (self.visible() if readback else current_form(self.window, self.dialog))
                           and self.serial == serial and self.window._operation_context == context
                           and self.window._context_stamp() == observed
                           and self.tabs.currentWidget() is self.draw_page,
                           target=self.task if correcting else None, field="task" if correcting else None,
                           readback_unknown=readback)

    def stage(self):
        if not self.ready() or not self.preview_button.isEnabled():
            return
        self.retire()
        version = self.serial
        task = self.task.toPlainText()
        self.busy = True
        self.update_controls()
        try:
            p = self.c.preview_chinese_drawing_task(task, **self.c.guard())
            if (version != self.serial or not self.ready() or _stamp(p) != self.window._context_stamp()
                    or p["source_task"] != task or not self.c._chinese_drawing_preview_current(p) or not _intact(p)):
                self.c._dismiss_chinese_drawing_preview(p)
                return
            self.preview = p
            self.details.setPlainText(_review(p))
        except WorkbenchError as err:
            if self.ready() and version == self.serial:
                self._indicate(err, correcting=True)
        finally:
            self.busy = False
            self.update_controls()

    def apply(self):
        if not self.ready() or not self.confirm_button.isEnabled():
            return
        self.poll()
        p = self.preview
        if p is None:
            return
        if not _intact(p) or p["source_task"] != self.task.toPlainText() or self.details.toPlainText() != _review(p):
            self.retire()
            self.error.setText("预览内容已变，请重新核对。")
            return
        self.pending, self.preview, self.busy = p, None, True
        version = self.serial
        self.details.clear()
        self.update_controls()
        committed = False
        try:
            r = self.c.confirm_chinese_drawing_task(**_args(p, "preview_id", "plan_hash"), confirmed=True)
            if (self.serial != version or not _shown(self.window, self.dialog)):
                return
            committed = r.get("applied") is True
            if not committed:
                self.error.setText("当前绘制未提交，请重新预览。")
                return
            self.window.status.setText("绘制已提交到工程内存，未写文件。")
            if (r.get("readback_status") != "current" or r.get("scope") != SCOPE
                    or _stamp(r) != (p["document_id"], p["revision"]+1, p["selection_epoch"])
                    or r.get("plan_hash") != p["plan_hash"] or _stamp(r) != self.window._context_stamp()):
                self.error.setText("绘制已提交，但当前图元无法复核；不要重复提交。")
                return
            actual = self.c.read_chinese_drawing_result(**_args(r, "result_id", "result_hash"))
            if (self.serial != version or not _shown(self.window, self.dialog)):
                return
            if (actual != r or _stamp(actual) != self.window._context_stamp()
                    or actual["source_task"] != p["source_task"] or actual["entities"] != p["entities"]):
                self.error.setText("已提交结果与本次审阅不符，未显示为当前图元。")
                return
            self.result = actual
            self.window._operation_context = _stamp(actual)
            self.details.setPlainText(_review(actual, current=True))
            self.error.clear()
        except WorkbenchError as err:
            if self.owned() and version == self.serial:
                self._indicate(err, readback=committed)
        finally:
            self.c._dismiss_chinese_drawing_preview(p)
            self.busy, self.pending = False, None
            self.update_controls()

    def review(self):
        if not self.ready() or not self.read_button.isEnabled():
            return
        r = self.result
        try:
            actual = self.c.read_chinese_drawing_result(**_args(r, "result_id", "result_hash"))
        except WorkbenchError as err:
            self.retire()
            self._indicate(err, readback=True)
        else:
            if self.ready() and self.result is r:
                if actual == r:
                    self.details.setPlainText(_review(actual, current=True))
                else:
                    self.retire()
                    self.error.setText("读回与本次实际定稿不符，不显示为当前图元。")


def open_chinese_drawing_task(window):
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.resize(740, 590)
    panel = ChineseDrawingPanel(window, dialog)
    layout.addWidget(panel, 1)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close = box.button(QDialogButtonBox.StandardButton.Close)
    close.setText("关闭")
    close.setAutoDefault(False)
    close.setDefault(False)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    _watch(window, dialog, panel.model_reset, panel.retire)
    dialog.show()
