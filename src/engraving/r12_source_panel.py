"""Deliberate native R12 import and read-only check of recorded source numbering."""

from pathlib import Path
import re

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QLineEdit, QPlainTextEdit,
)
from shiboken6 import isValid

from . import r12_source_index, storage
from .document import WorkbenchError
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QLabel


class _FormVisibility(QObject):
    """Also retire on a spontaneous hide/minimize; don't alter shared form rules."""

    def __init__(self, dialog, window, clear):
        super().__init__(dialog)
        self._clear = clear
        dialog.installEventFilter(self)
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Hide
                or event.type() == QEvent.Type.WindowStateChange and watched.isMinimized()):
            self._clear()
        return False


def _text(name, content=""):
    label = QLabel(content, objectName=name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label

IMPORT_TITLE = "导入 R12 并记录原序号…"
LOOKUP_TITLE = "核对 R12 原序号…"
_STATE = {"unchanged": "几何未变", "modified": "几何已改", "missing": "原对象已移除"}
_SHA256 = re.compile(r"[0-9A-Fa-f]{64}")
_ORDINAL = re.compile(r"[1-9][0-9]{0,4}")


class _Context:
    def __init__(self, window, dialog):
        self.window, self.dialog = window, dialog
        self.commands = window.commands
        self.guard = self.commands.guard()

    def bound(self):
        return (isValid(self.window) and isValid(self.dialog)
                and self.window._operation_form is self.dialog
                and self.window._operation_context == self.window._context_stamp()
                and self.commands.guard() == self.guard)

    def active(self):
        return (self.bound() and self.window.isVisible() and self.dialog.isVisible()
                and not self.window.isMinimized() and not self.dialog.isMinimized())

    def watch(self, reset):
        def clear():
            reset("" if self.bound() else "工程、版本或选区已变化，请关闭后重新打开。")

        self.dialog._repair_reset = clear
        watcher = _FormVisibility(self.dialog, self.window, clear)
        self.dialog._r12_source_visibility = watcher

        def detach(_):
            if isValid(self.window):
                self.window.removeEventFilter(watcher)

        self.dialog.finished.connect(detach)


def _buttons(dialog, layout):
    bar = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    bar.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    bar.rejected.connect(dialog.reject)
    layout.addWidget(bar)
    return bar


def _button(bar, text, name):
    button = bar.addButton(text, QDialogButtonBox.ButtonRole.ActionRole)
    button.setObjectName(name)
    button.setAutoDefault(False)
    return button


def _error(err):
    return f"{err.code}：{err}"


def open_r12_source_import(window):
    stamp, serial = window._context_stamp(), window._command_serial
    name, _ = QFileDialog.getOpenFileName(window, "选择需记录原序号的 R12", str(window.workspace), "DXF (*.dxf)")
    if not name or window._command_serial != serial:
        return
    if window._context_stamp() != stamp:
        window.status.setText("选择文件期间工程或选区已变化，请重新打开导入。")
        return
    widgets = window._command_form(IMPORT_TITLE.rstrip("…"))
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName("r12SourceImportDialog")
    dialog.resize(640, 320)
    context = _Context(window, dialog)
    path = Path(name)
    form.addRow("原文件", _text("r12SourceImportFile", path.name))
    mm = QCheckBox("我确认原图的单位是毫米（mm）", objectName="r12SourceImportMm")
    form.addRow("来源单位", mm)
    layout.addWidget(_text("r12SourceImportScope", "只接受无单位声明的文本 R12：直线、圆、圆弧、普通二维多段线。"
                           "保留图层状态，不展开图块，不接受纸空间或近似几何。"
                           "最多 32 MiB、16,384 个原对象。普通「导入 DXF」不记录原序号。"))
    report = QPlainTextEdit(objectName="r12SourceImportReport")
    report.setReadOnly(True)
    layout.addWidget(report)
    bar = _buttons(dialog, layout)
    inspect = _button(bar, "预检原序号", "r12SourceImportInspect")
    confirm = _button(bar, "确认导入并记录", "r12SourceImportConfirm")
    opts = dict(source_unit="mm", preserve_layer_state=True, track_r12_source_ordinals=True)
    approval, epoch, busy = None, 0, False

    def sync():
        if isValid(inspect):
            ready = context.bound() and mm.isChecked() and not busy
            inspect.setEnabled(ready)
            confirm.setEnabled(ready and approval is not None)

    def reset(message=""):
        nonlocal approval, epoch
        approval = None
        epoch += 1
        if isValid(report):
            report.setPlainText(message or "请确认原图确实以毫米计，再进行只读预检。")
        sync()

    def preview():
        nonlocal approval, busy
        if busy or not context.active() or not mm.isChecked():
            return
        busy = True
        reset()
        started = epoch
        try:
            index = storage.read_dxf(path, **opts).r12_source_index
            if context.active() and epoch == started:
                approval = (index.source_sha256, started)
                report.setPlainText(f"可完整导入 {len(index.entries)} 个原模型空间对象。"
                                    f"\n原文件 SHA-256：{index.source_sha256}"
                                    "\n仅预检，当前工程未修改。确认后将按现有规则替换当前工程。")
        except WorkbenchError as err:
            if context.active() and epoch == started:
                reset(f"未通过原序号预检：{_error(err)}")
        finally:
            busy = False
            sync()

    def commit():
        nonlocal busy
        planned = approval
        if busy or planned is None or not mm.isChecked() or not context.active():
            return

        def current():
            return context.active() and approval is planned and epoch == planned[1] and mm.isChecked()

        busy = True
        sync()
        try:
            storage.require_dxf_source(path, planned[0], max_bytes=r12_source_index.MAX_BYTES)
            # A dirty project must go through the existing save/cancel prompt.
            # The nested event loop can replace the form, change the inputs or advance the document.
            if not current() or not window._permit_replace() or not current():
                return
            context.commands.import_dxf(path, **context.guard, **opts, _previewed_source_sha256=planned[0])
            if isValid(window) and isValid(dialog) and window._operation_form is dialog:
                window.status.setText(f"已导入 {path.name} · 保存工程以保留原序号")
                dialog.accept()
        except WorkbenchError as err:
            if current():
                reset(f"未导入：{_error(err)}")
        finally:
            busy = False
            sync()

    context.watch(reset)
    mm.toggled.connect(lambda _: reset())
    inspect.clicked.connect(preview)
    confirm.clicked.connect(commit)
    reset()
    dialog.open()


def _parse_ordinals(text):
    fields = text.replace("，", ",").split(",") if len(text) <= r12_source_index.MAX_QUERY * 8 else ()
    choices = [field.strip() for field in fields]
    if not 1 <= len(choices) <= r12_source_index.MAX_QUERY or any(not _ORDINAL.fullmatch(n) for n in choices):
        raise WorkbenchError("INVALID_ARGUMENT", "请输入 1–32 个以逗号分隔的正整数原序号，不接受范围。")
    return list(map(int, choices))


def open_r12_source_lookup(window):
    widgets = window._command_form(LOOKUP_TITLE.rstrip("…"))
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName("r12SourceLookupDialog")
    dialog.resize(705, 455)
    context = _Context(window, dialog)
    select = QComboBox(objectName="r12SourceLookupInstance")
    select.addItem("请明确选择此工程的导入实例", None)
    form.addRow("导入实例", select)
    sha = QLineEdit(objectName="r12SourceLookupSha")
    sha.setPlaceholderText("粘贴独立核对的 SHA-256（64 个十六进制字符）")
    form.addRow("原文件 SHA-256", sha)
    numbers = QLineEdit(objectName="r12SourceLookupOrdinals")
    numbers.setPlaceholderText("例如 3, 4（1–32 个不同原序号）")
    form.addRow("原序号（从 1 起）", numbers)
    layout.addWidget(_text("r12SourceLookupScope", "核对编辑前的模型空间序号，不是当前列表行号。"
                           "结果只比较几何，不会选中或修改对象，也不是来源认证或加工许可。"))
    report = QPlainTextEdit(objectName="r12SourceLookupReport")
    report.setReadOnly(True)
    layout.addWidget(report)
    status = _text("r12SourceLookupStatus")
    layout.addWidget(status)
    bar = _buttons(dialog, layout)
    submit = _button(bar, "查原件（只读）", "r12SourceLookupQuery")
    initial = "请使用从原 DXF 独立计算或核对过的 SHA-256，不会自动代填。"
    epoch, busy, has_index = 0, False, False

    def sync():
        if isValid(submit):
            available = context.bound() and has_index and not busy
            chosen = available and select.currentData() is not None
            select.setEnabled(available)
            sha.setEnabled(chosen)
            numbers.setEnabled(chosen)
            submit.setEnabled(chosen and bool(sha.text()) and bool(numbers.text()))

    def reset(message=""):
        nonlocal epoch
        epoch += 1
        if isValid(report):
            report.clear()
            status.setText(message or initial)
        sync()

    def read():
        nonlocal busy
        if busy or not context.active() or not submit.isEnabled():
            return
        busy = True
        reset()
        started = epoch

        def current():
            return context.active() and epoch == started

        try:
            if not current():
                return
            source_id, digest, ordinal_text = select.currentData(), sha.text(), numbers.text()
            if not _SHA256.fullmatch(digest):
                raise WorkbenchError("INVALID_ARGUMENT", "SHA-256 必须包含完整的 64 个十六进制字符，不含空格。")
            order = _parse_ordinals(ordinal_text)
            result = context.commands.inspect_r12_source_index(
                **context.guard, source_id=source_id, source_sha256=digest.lower(), ordinals=order)
            if not current():
                return
            rows = result["rows"]
            expected = (context.guard["document_id"], context.guard["expected_revision"], source_id, digest.lower(), order)
            actual = (result.get("document_id"), result.get("revision"), result.get("source_id"),
                      result.get("source_sha256"), [row["ordinal"] for row in rows])
            if result.get("status") != "recorded" or actual != expected:
                raise WorkbenchError("PREVIEW_MISMATCH", "返回的工程、原文件或原序号不符。")
            report.setPlainText("\n".join(f"#{row['ordinal']}  {row['original_type']}  {_STATE[row['status']]}"
                                          f"\n原对象 ID：{row['original_id']}\n" for row in rows))
            if current():
                status.setText(f"已核对 {len(rows)} 个原序号。仅当原对象 ID 仍在图中才比较几何。")
        except WorkbenchError as err:
            if current():
                status.setText(f"未返回原件：{_error(err)}")
        finally:
            busy = False
            sync()

    context.watch(reset)
    select.currentIndexChanged.connect(lambda _: reset())
    sha.textChanged.connect(lambda _: reset())
    numbers.textChanged.connect(lambda _: reset())
    submit.clicked.connect(read)
    try:
        origin = context.commands.inspect_r12_source_index(**context.guard)
        if context.bound():
            if origin["status"] == "recorded":
                has_index = True
                select.addItem(f"{origin['source_id']} · 原始 {origin['original_count']} 件", origin["source_id"])
            else:
                initial = "原序号未知：当前工程未记录原序索引，不会按行号或相似几何猜测。"
    except WorkbenchError as err:
        initial = f"未读取导入实例：{_error(err)}"
    if context.bound():
        reset()
        dialog.open()
