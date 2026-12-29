"""A117 passive help navigation and local error feedback controls."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
                               QVBoxLayout)
from shiboken6 import isValid

from .desktop_actions import entry_location, locate_entry
from .document import WorkbenchError
from .help_topics import TOPICS, FieldProblem, feedback


def _button(text, name):
    button = QPushButton(text, objectName=name)
    button.setAutoDefault(False)
    button.setDefault(False)
    return button


def current_form(window, dialog):
    # Read-only ownership check. Never call a helper that might invalidate or
    # retire a transaction, and never use a stale widget as a correction target.
    return (isValid(window) and isValid(dialog) and window._operation_form is dialog
            and window._operation_context == window._context_stamp()
            and window.isVisible() and dialog.isVisible()
            and not window.isMinimized() and not dialog.isMinimized())


class FeedbackLabel(QLabel):
    """A scoped in-form error. Static legacy notices may still use setText()."""
    def __init__(self, layout, *, name="error", prefix=""):
        super().__init__("", objectName=name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        layout.addWidget(self)
        self.report = None
        self._locate = self._current = None
        self.copy = _button("复制诊断", prefix + "copyFeedbackDiagnostic")
        self.correct = _button("定位错误位置", prefix + "locateFeedbackField")
        row = QHBoxLayout()
        row.addWidget(self.copy)
        row.addWidget(self.correct)
        row.addStretch()
        layout.addLayout(row)
        self.copy.clicked.connect(self._copy)
        self.correct.clicked.connect(self._correct)
        self._reset()

    def _reset(self):
        self.report = self._locate = self._current = None
        self.copy.setEnabled(False)
        self.correct.setEnabled(False)
        self.copy.hide()
        self.correct.hide()

    def setText(self, text):
        if hasattr(self, "copy"):
            self._reset()
        super().setText(text)

    def clear(self):
        self.setText("")

    def present(self, error, stage, current, *, target=None, field=None, locator=None,
                readback_unknown=False, show_detail=False):
        self._reset()
        self.report = feedback(error, stage, field=field, readback_unknown=readback_unknown)
        self._current = current
        if locator is not None:
            self._locate = locator
        elif target is not None:
            self._locate = lambda: focus_field(target)
        elif isinstance(error, FieldProblem):
            self._locate = lambda widget=error.widget: focus_field(widget)
        detail = str(error).strip() if show_detail is True and type(error) is WorkbenchError else ""
        super().setText(f"{self.report.text()}\n明细：{detail}" if detail else self.report.text())
        self.copy.show()
        self.copy.setEnabled(True)
        self.correct.setVisible(self._locate is not None)
        self.correct.setEnabled(self._locate is not None)

    def _valid(self):
        if self.report is not None and self._current is not None and self._current():
            return True
        self._reset()
        return False

    def _copy(self):
        if self._valid():
            QApplication.clipboard().setText(self.report.diagnostic())

    def _correct(self):
        if self._valid() and self._locate is not None:
            self._locate()


def focus_field(widget):
    # Explicitly supplied local input only; no field-value reads or text changes.
    if isValid(widget) and widget.isEnabled() and widget.isVisible():
        widget.setFocus(Qt.FocusReason.OtherFocusReason)


def show_error(window, error, stage="general"):
    data = feedback(error, stage, field="point" if stage == "point" else None)
    window.status.setText(data.text().splitlines()[0])
    box = QMessageBox(window)
    box.setWindowTitle("无法完成操作")
    box.setIcon(QMessageBox.Icon.Warning)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(data.text())
    close = box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
    copy = box.addButton("复制诊断", QMessageBox.ButtonRole.ActionRole)
    box.setDefaultButton(close)
    copy.setAutoDefault(False)
    copy.clicked.connect(lambda: QApplication.clipboard().setText(data.diagnostic()))
    box.exec()


def show_help(window):
    previous = window.findChild(QDialog, "workbenchHelpDialog")
    if previous is not None and isValid(previous) and previous.isVisible():
        previous.raise_()
        previous.activateWindow()
        return
    dialog = QDialog(window)
    dialog.setObjectName("workbenchHelpDialog")
    dialog.setWindowTitle("操作与故障帮助（只读）")
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.resize(710, 540)
    layout = QVBoxLayout(dialog)
    title = QLabel("这些说明只描述当前工作台已有入口；原版 5.21 的未核对键位和设备能力不作推定。")
    title.setWordWrap(True)
    layout.addWidget(title)
    topics = QListWidget(objectName="helpTopics")
    for item in TOPICS.values():
        topics.addItem(item.title)
    layout.addWidget(topics, 1)
    details = QPlainTextEdit(objectName="helpDetails")
    details.setReadOnly(True)
    layout.addWidget(details, 2)
    entries = QListWidget(objectName="helpEntries")
    layout.addWidget(entries, 1)
    note = QLabel("", objectName="helpNotice")
    note.setTextFormat(Qt.TextFormat.PlainText)
    note.setWordWrap(True)
    layout.addWidget(note)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    locate = _button("定位当前菜单入口", "helpLocateMenu")
    reload = _button("刷新现有入口", "helpRefresh")
    for item in (locate, reload):
        box.addButton(item, QDialogButtonBox.ButtonRole.ActionRole)
    for item in box.buttons():
        item.setAutoDefault(False)
        item.setDefault(False)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)

    def fill():
        index = topics.currentRow()
        entries.clear()
        locate.setEnabled(False)
        if not 0 <= index < len(TOPICS):
            details.clear()
            return
        topic = tuple(TOPICS.values())[index]
        details.setPlainText(topic.advice)
        data = window.command_catalog()
        for key in topic.entries:
            row = data["desktop"].get(key)
            if row is None:
                continue
            menu = "；".join(row["menu_paths"])
            shortcut = " / ".join(row["shortcuts"])
            reason = row["availability"]["reason"] or "目录条件已满足；实际执行仍须校验"
            entries.addItem(f"{menu or row['title']}" + (f" · {shortcut}" if shortcut else "") + f" · {reason}")
            entries.item(entries.count()-1).setData(Qt.ItemDataRole.UserRole, key)
        note.setText("定位只打开真实菜单或聚焦入口，不执行命令，不更改工程。")

    def current_entry(*_):
        item = entries.currentItem()
        key = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        location = entry_location(window, key, "menu") if key else None
        locate.setEnabled(bool(location and location[0].isEnabled()))
        return key

    def navigate():
        key = current_entry()
        location = entry_location(window, key, "menu") if key else None
        if location is None or not location[0].isEnabled() or QApplication.activeModalWidget() is not None:
            note.setText("当前入口不可定位，请刷新或先结束活动对话框。")
            return
        dialog.hide()
        if locate_entry(window, key, "menu"):
            dialog.close()
        else:
            dialog.show()
            note.setText("当前入口不可定位，请刷新后再核对。")

    topics.currentRowChanged.connect(fill)
    entries.currentRowChanged.connect(current_entry)
    reload.clicked.connect(fill)
    locate.clicked.connect(navigate)
    topics.setCurrentRow(0)
    dialog.show()
