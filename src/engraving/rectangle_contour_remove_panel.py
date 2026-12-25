"""Manage the one v21 declaration independently of S22's read-only point review."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QHBoxLayout
from shiboken6 import isValid

from . import rectangle_contour_plan as plan
from .capsule_contour_panel import _PlanChange, _button, _combo, _shown, _watch
from .document import WorkbenchError
from .relief_finishing_panel import _text

MENU_TITLE = "已存四线矩形：移除声明…"
_PREFIX = "rectangleContourRemove"


def _checked(result, drawing, guard):
    """A result for a different same-name object or stale state is not a selectable row."""
    stored = drawing.rectangle_contour_plan
    issues = plan.source_issues(drawing, stored) if stored is not None else []
    expected = {"scope": plan.SCOPE, "schema_version": plan.VERSION, "document_id": guard["document_id"],
                "revision": guard["expected_revision"], "source_issues": issues,
                "plan": plan.entry(stored) if stored is not None else None,
                "status": "empty" if stored is None else "stale" if issues else "ready_to_recalculate"}
    if (not isinstance(result, dict) or any(k not in result or result[k] != v for k, v in expected.items())
            or any(result.get(k) is not False for k in ("toolpath_generated", "active_cam_operation",
                                                         "supports_export", "machine_ready", "writes_files"))):
        raise WorkbenchError("PREVIEW_MISMATCH", "返回的声明、原线状态或工程版本与当前工程不符。")


def open_rectangle_contour_remove(window):
    widgets = window._command_form("已存四线矩形 · 移除离线声明")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(600, 330)
    c, doc = window.commands, window.commands.document
    guard = c.guard()
    select = _combo("Plan", "请选择要管理的四线矩形声明", prefix=_PREFIX)
    select.setAccessibleName("明确选择要管理的具名四线矩形声明")
    form.addRow("工程声明", select)
    detail = _text(_PREFIX + "Detail")
    detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(detail)
    layout.addWidget(_text(_PREFIX + "Scope", "只移除选中声明，不删除原图、其它工序或磁盘文件。"
                           "可撤销；只有另行保存工程才会写盘。"))
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    bar = QHBoxLayout()
    layout.addLayout(bar)
    reload = _button("Reload", "重新读取", prefix=_PREFIX)
    prepare = _button("Prepare", "准备移除选中声明", prefix=_PREFIX)
    bar.addWidget(reload)
    bar.addWidget(prepare)
    metadata, epoch, visibility_epoch, busy = None, 0, 0, False

    acknowledged_at = None

    def bound():
        return (isValid(window) and isValid(dialog) and window._operation_form is dialog
                and c.document is doc and c.guard() == guard and window._operation_context == window._context_stamp())

    def active():
        return _shown(window, dialog) and bound()

    def selected():
        record = metadata and metadata["plan"]
        return record if record and select.currentData() == record["id"] else None

    def sync():
        if not isValid(prepare):
            return
        available = bound() and not busy and not change.busy and change.pending is None
        select.setEnabled(bool(available and metadata and metadata["plan"]))
        reload.setEnabled(available)
        prepare.setEnabled(bool(available and selected()))
        change.sync()

    change = _PlanChange(_PREFIX, active, lambda: _shown(window, dialog), c, bar, sync, status, scope=plan.SCOPE)
    close = _button("Close", "关闭", prefix=_PREFIX)
    bar.addWidget(close)
    layout.addWidget(_text("error"))

    def changed_selection(*_):
        nonlocal epoch
        epoch += 1
        change.clear()
        detail.clear()
        if rec := selected():
            why = "、".join(f"{issue['entity_id']} [{issue['code']}]" for issue in metadata["source_issues"])
            state = f"已失效：{why}" if why else "原线当前匹配（未复算刀路）"
            detail.setText(f"名称：{rec['name']}\nID：{rec['id']}\n记录摘要：{rec['record_hash']}\n状态：{state}")
        sync()

    def clear(*_):
        nonlocal metadata
        metadata = None
        if isValid(select):
            with QSignalBlocker(select):
                while select.count() > 1:
                    select.removeItem(select.count() - 1)
                select.setCurrentIndex(0)
            changed_selection()

    def hidden(*_):
        nonlocal visibility_epoch
        visibility_epoch += 1
        clear()

    def read():
        nonlocal metadata, busy
        if busy or not active() or change.pending is not None or change.busy:
            return
        clear()
        stamp = epoch
        busy = True
        sync()
        try:
            result = c.inspect_project_rectangle_contour_plan(**guard)
            if stamp != epoch or not active():
                return
            _checked(result, doc.drawing, guard)
            if stamp != epoch or not active():
                return
            metadata = result
            if rec := result["plan"]:
                select.addItem(f"{rec['name']} · {rec['id']}", rec["id"])
                status.setText("请选择声明，核对身份和原线状态。")
            else:
                status.setText("本工程未保存四线矩形声明。")
        except WorkbenchError as error:
            if stamp == epoch and active():
                status.setText(f"未读取声明 [{error.code}]：{error}")
        finally:
            busy = False
            sync()

    def stage():
        if not active() or not prepare.isEnabled() or not (rec := selected()):
            return
        stamp, visibility, selection_epoch = epoch, visibility_epoch, doc.selection_epoch
        identity = dict(plan_id=rec["id"], name=rec["name"], record_hash=rec["record_hash"])

        def write(current):
            nonlocal acknowledged_at

            def reviewed():
                return current() and epoch == stamp and selected() is rec

            result = c._remove_project_rectangle_contour_plan(**identity, **guard, confirmed=True, view_current=reviewed)
            after = dict(document_id=doc.id, expected_revision=guard["expected_revision"] + 1)

            def same_edit():
                return (_shown(window, dialog) and c.document is doc and c.guard() == after
                        and visibility_epoch == visibility and doc.selection_epoch == selection_epoch)

            if not same_edit():
                raise WorkbenchError("STALE_DOCUMENT", "工程或窗口已变化，不显示旧的移除结果。")
            try:
                actual = c.inspect_project_rectangle_contour_plan(**after)
                _checked(actual, doc.drawing, after)
                if actual["status"] != "empty" or result != (actual | {"changed": True}):
                    raise WorkbenchError("PREVIEW_MISMATCH", "未从当前工程核实选中声明已移除。")
            except WorkbenchError as error:
                if same_edit():
                    acknowledged_at = window._context_stamp()
                    status.setText(f"工程已变化，未核实移除结果 [{error.code}]。请重开此窗口查看，不要重复确认。")
                raise
            if not same_edit():
                raise WorkbenchError("STALE_DOCUMENT", "复读时工程或窗口已变化。")
            acknowledged_at = window._context_stamp()
            return result

        change.stage("移除此声明", f"待移除「{rec['name']}」。请核对上方 ID、记录摘要和原线状态，再单独确认。", write)

    def forget_receipt():
        nonlocal acknowledged_at
        if acknowledged_at is not None and acknowledged_at != window._context_stamp():
            acknowledged_at = None
            status.clear()

    window._document_refreshed.connect(forget_receipt)
    dialog.finished.connect(lambda _: window._document_refreshed.disconnect(forget_receipt))
    _watch(window, dialog, clear, hidden)
    select.currentIndexChanged.connect(changed_selection)
    prepare.clicked.connect(stage)
    reload.clicked.connect(read)
    close.clicked.connect(dialog.reject)
    dialog.open()
    read()
