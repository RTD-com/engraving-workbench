"""Desktop selection of one original JDP relief, independent of design Z and machining."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QSplitter
from shiboken6 import isValid

from . import cam, jdp_relief_selection
from .document import WorkbenchError
from .height_grid import HEIGHT_GRID_NAME_LIMIT, SOURCE_Z
from .relief_finishing_panel import _FormVisibility, _text

DIALOG_TITLE = "核对 JDP 浮雕来源并明确追加"
_PREFIX = "jdpReliefSource"


def _xy(values):
    return "(" + ", ".join(map(str, values)) + ")"


def _candidate_text(row):
    return (f"原序 {row['index']+1} · {row['layer']} · {row['nx']} × {row['ny']} · "
            f"原点 {_xy(row['origin_xy_mm'])} mm · 间距 {_xy(row['pitch_xy_mm'])} mm")


def _catalog_view(report, identity, guard, workspace, path):
    if (report["scope"] != jdp_relief_selection.CATALOG_SCOPE or report["units"] != "mm"
            or (report["document_id"], report["revision"]) != (guard["document_id"], guard["expected_revision"])
            or not jdp_relief_selection._id(report["source_hash"]) or not jdp_relief_selection._id(report["source_file_sha256"])
            or report["changes_project"] is not False or report["writes_files"] is not False
            or report["relief_count"] != len(report["reliefs"]) or len(report["reliefs"]) > jdp_relief_selection.MAX_RELIEFS
            or not isinstance(identity, jdp_relief_selection.jdp_rounded_evidence._Snapshot)
            or identity.original != workspace / path or identity.data != b""):
        raise ValueError("目录或来源身份不符。")
    rows = report["reliefs"]
    for i, row in enumerate(rows):
        if row["index"] != i or not jdp_relief_selection._id(row["record_sha256"]):
            raise ValueError("原件顺序或摘要不符。")
    lines = [f"原 JDP SHA-256：{report['source_file_sha256']}",
             *(_candidate_text(row) + f" · 原记录 0x{row['record_start']:X}" for row in rows)]
    if not rows:
        lines.append("原文件没有可追加的浮雕。")
    return rows, "\n".join(lines)


def _preview_view(report, catalog, row, name, guard, selection_epoch):
    grid = report["height_grid"]
    if (report["scope"] != jdp_relief_selection.IMPORT_SCOPE or report["status"] != "preview"
            or (report["document_id"], report["revision"], report["selection_epoch"])
                != (guard["document_id"], guard["expected_revision"], selection_epoch)
            or report["source_hash"] != catalog["source_hash"] or report["source_file_sha256"] != catalog["source_file_sha256"]
            or report["source"] != row or grid["name"] != name or grid["z_basis"] != SOURCE_Z or grid["z_datum_mm"] is not None
            or any(grid[k] != row[k] for k in ("nx", "ny", "sample_count", "origin_xy_mm", "last_xy_mm",
                                                "pitch_xy_mm", "color_marker_raw"))
            or not jdp_relief_selection._id(report["preview_id"], 32)
            or cam.canonical_digest({k: v for k, v in report.items() if k != "plan_hash"}) != report["plan_hash"]
            or any(report[key] is not False for key in ("changes_project", "writes_files", "work_zero_changed",
                                                        "imports_recorded_paths"))):
        raise ValueError("预览不属于当前明确选件或工程。")
    samples = report["samples"]
    if not 1 <= len(samples) <= jdp_relief_selection.MAX_PREVIEW_SAMPLES:
        raise ValueError("原样点预览不完整。")
    text = [_candidate_text(row), f"待追加名称：{name}；原记录 SHA-256：{row['record_sha256']}",
            "设计 Z 基准未声明，料顶/工件 Z=0 另定；行列沿原件顺序，从 1 开始。"]
    text += [f"行 {value['row']+1} · 列 {value['column']+1} · 原 Z {value['z_mm']} mm · 原色样 {value['color_bytes']}"
             for value in samples]
    return "\n".join(text)


def _button(name, text):
    return QPushButton(text, objectName=_PREFIX+name, autoDefault=False, default=False)


def open_jdp_relief_selection(window):
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    commands, workspace = window.commands, window.workspace
    doc, context, guard = commands.document, window._operation_context, commands.guard()
    dialog.setObjectName(_PREFIX+"Dialog")
    dialog.resize(750, 535)
    path = QLineEdit(objectName=_PREFIX+"Path", placeholderText="工作区内的已有 JDP 相对路径（用 / 分隔）")
    path.setAccessibleName("已有 JDP 原文件相对路径")
    choose = _button("Pick", "选择 JDP…")
    inspect = _button("Inspect", "核对原文件目录")
    file_line = QHBoxLayout()
    file_line.addWidget(path, 1)
    file_line.addWidget(choose)
    file_line.addWidget(inspect)
    form.addRow("① 明确文件", file_line)
    picker = QComboBox(objectName=_PREFIX+"Grid")
    picker.setAccessibleName("明确按原序选择一个浮雕")
    form.addRow("② 选择原浮雕", picker)
    name = QLineEdit(objectName=_PREFIX+"Name", placeholderText="明确填写项目内名称")
    name.setMaxLength(HEIGHT_GRID_NAME_LIMIT)
    form.addRow("追加名称", name)
    scope = _text(_PREFIX+"Scope",
                  "只追加所选原网格，可撤销；普通保存才写盘。不导入已有刀路。"
                  "设计 Z 基准未声明，工件料顶仍须另行指定。")
    layout.addWidget(scope)
    panes = QSplitter()
    catalog_text = QPlainTextEdit(objectName=_PREFIX+"Catalog", readOnly=True,
                                  placeholderText="核对文件后显示原序、来源、尺寸及 XY。")
    detail = QPlainTextEdit(objectName=_PREFIX+"Samples", readOnly=True,
                            placeholderText="选择原浮雕和名称后，点击预览查看原样点。")
    panes.addWidget(catalog_text)
    panes.addWidget(detail)
    panes.setStretchFactor(0, 1)
    panes.setStretchFactor(1, 1)
    layout.addWidget(panes, 1)
    status = _text(_PREFIX+"Status")
    layout.addWidget(status)
    preview = _button("Preview", "预览所选原样点")
    confirm = _button("Confirm", "③ 明确确认追加")
    cancel = _button("Cancel", "取消预览")
    close = _button("Close", "关闭")
    buttons = QHBoxLayout()
    for button in (preview, confirm, cancel, close):
        buttons.addWidget(button)
    layout.addLayout(buttons)
    timer = QTimer(dialog, interval=300, objectName=_PREFIX+"Watch")
    alive = (window, dialog, path, choose, inspect, picker, name, catalog_text, detail, status,
             preview, confirm, cancel, close, timer)
    catalog = identity = ticket = owner = None
    generation = 0
    busy = False

    def owns():
        return (all(isValid(widget) for widget in alive) and window._operation_form is dialog
                and window._operation_context == context and commands.document is doc and commands.guard() == guard)

    def active():
        return (owns() and window._form_is_current(dialog) and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def still(mark):
        return generation == mark and active()

    def sync():
        if not all(isValid(widget) for widget in alive):
            return
        available = owns() and not busy
        choose.setEnabled(available)
        inspect.setEnabled(available and bool(path.text()))
        picker.setEnabled(available and catalog is not None and bool(catalog["reliefs"]))
        name.setEnabled(available and picker.currentData() is not None)
        preview.setEnabled(available and catalog is not None and picker.currentData() is not None
                           and bool(name.text().strip()))
        confirm.setEnabled(available and ticket is not None)
        cancel.setEnabled(available and ticket is not None)

    def reset_preview(*_):
        nonlocal generation, owner, ticket
        generation += 1
        if owner is not None:
            commands._dismiss_jdp_height_grid_import_owned(owner)
        owner = ticket = None
        if all(isValid(widget) for widget in alive):
            detail.clear()
            status.clear()
            sync()

    def clear(*_):
        nonlocal catalog, identity
        catalog = identity = None
        if all(isValid(widget) for widget in alive):
            timer.stop()
            with QSignalBlocker(picker), QSignalBlocker(name):
                picker.clear()
                picker.addItem("未选择原浮雕", None)
                name.clear()
            catalog_text.clear()
        reset_preview()
        if not owns() and all(isValid(widget) for widget in alive) and window._operation_form is dialog:
            status.setText("工程、版本或选区已变化，请关闭并重新打开此命令。")

    def failure(issue, *, clear_source=False):
        if clear_source or getattr(issue, "code", None) in {"JDP_RELIEF_SOURCE_CHANGED", "REFERENCE_FILE_CHANGED"}:
            clear()
        else:
            reset_preview()
        if isValid(status):
            code = issue.code if isinstance(issue, WorkbenchError) else "PREVIEW_MISMATCH"
            status.setText(f"未追加 [{code}]：{issue}")

    def check_visible_source():
        identity.check_current(workspace)

    def owns_ticket(lease, report):
        return commands._jdp_height_grid_import_owned_current(lease, report["preview_id"], report["plan_hash"])

    def watch():
        if not active():
            clear()
            return
        if catalog is None:
            return
        try:
            check_visible_source()
        except WorkbenchError as issue:
            failure(issue, clear_source=True)
            return
        if ticket is not None and not owns_ticket(owner, ticket):
            reset_preview()
            status.setText("本窗预览已过期或被新的预览替换；请重新明确预览。")

    def pick_path():
        if not active() or busy:
            return
        mark = generation
        file, _ = QFileDialog.getOpenFileName(dialog, "选择已有工作区 JDP", str(workspace), "JDP (*.jdp *.JDP)")
        if not file or not still(mark):
            return
        try:
            relative = Path(file).relative_to(workspace).as_posix()
        except ValueError:
            clear()
            status.setText("所选文件不在当前工作区内。")
            return
        clear()
        path.setText(relative)

    def read_catalog():
        nonlocal catalog, identity, busy
        if busy or not active() or not inspect.isEnabled():
            return
        clear()
        mark, path_text = generation, path.text()
        busy = True
        sync()
        try:
            report, observed = commands._inspect_jdp_relief_sources_with_identity(path_text, **guard, workspace=workspace)
            if not still(mark):
                return
            rows, text = _catalog_view(report, observed, guard, workspace, path_text)
            observed.check_current(workspace)
            if not still(mark):
                return
            catalog, identity = report, observed
            with QSignalBlocker(picker):
                for row in rows:
                    picker.addItem(_candidate_text(row), row)
                picker.setCurrentIndex(0)
            catalog_text.setPlainText(text)
            timer.start()
        except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError) as issue:
            if still(mark):
                failure(issue, clear_source=True)
        finally:
            busy = False
            sync()

    def read_preview():
        nonlocal owner, ticket, busy
        if busy or not active() or not preview.isEnabled():
            return
        reset_preview()
        lease, mark, row, display_name = object(), generation, picker.currentData(), name.text()
        owner = lease
        busy = True
        sync()
        try:
            check_visible_source()
            report = commands._preview_jdp_height_grid_import_owned(
                path.text(), catalog["source_hash"], row["index"], display_name, **guard, workspace=workspace, owner=lease)
            if not still(mark):
                return
            text = _preview_view(report, catalog, row, display_name, guard, context[2])
            check_visible_source()
            if not still(mark):
                return
            if not owns_ticket(lease, report):
                raise WorkbenchError("JDP_RELIEF_PREVIEW_REQUIRED", "本窗返回的预览已被替换或不是同一原选件。")
            ticket = report
            detail.setPlainText(text)
            status.setText("请核对选件；另行确认才追加到工程内存。")
        except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError) as issue:
            if still(mark):
                failure(issue)
        finally:
            if ticket is None or owner is not lease:
                commands._dismiss_jdp_height_grid_import_owned(lease)
            busy = False
            sync()

    def append():
        nonlocal busy
        if busy or not active() or ticket is None or not confirm.isEnabled():
            return
        mark, selected, lease = generation, ticket, owner
        busy = True
        sync()
        try:
            check_visible_source()
            if not owns_ticket(lease, selected):
                raise WorkbenchError("JDP_RELIEF_PREVIEW_REQUIRED", "本窗预览已经替换或已过期。")
            keys = {k: selected[k] for k in ("preview_id", "plan_hash")}
            result = commands.confirm_jdp_height_grid_import(**keys, **guard, confirmed=True, workspace=workspace)
            if (result["scope"] != jdp_relief_selection.IMPORT_SCOPE or result["status"] != "appended"
                    or any(result[k] != val for k, val in keys.items())
                    or result["document_id"] != guard["document_id"] or result["revision"] != guard["expected_revision"]+1
                    or result["source_hash"] != selected["source_hash"] or result["source_index"] != selected["source"]["index"]
                    or result["height_grid"] != selected["height_grid"] or result["writes_files"] is not False):
                raise ValueError("未能确认选件追加结果，请查看当前工程网格。")
            if (isValid(window) and isValid(dialog) and window._operation_form is dialog and dialog.isVisible()
                    and commands.document is doc and doc.revision == result["revision"]):
                window.status.setText("已在工程内存追加所选原浮雕，可撤销；设计 Z 基准未声明，请另行保存工程。")
                dialog.accept()
        except (WorkbenchError, AttributeError, KeyError, TypeError, ValueError) as issue:
            if still(mark):
                failure(issue)
        finally:
            commands._dismiss_jdp_height_grid_import_owned(lease)
            if owner is lease:
                reset_preview()
            busy = False
            sync()

    dialog._repair_reset = clear
    dialog.preview_hidden.connect(clear)
    visibility = _FormVisibility(dialog, window, clear)

    def detach(*_):
        if isValid(window):
            window.removeEventFilter(visibility)
        if isValid(dialog):
            dialog.removeEventFilter(visibility)

    dialog.finished.connect(detach)
    path.textChanged.connect(clear)
    picker.currentIndexChanged.connect(reset_preview)
    name.textChanged.connect(reset_preview)
    choose.clicked.connect(pick_path)
    inspect.clicked.connect(read_catalog)
    preview.clicked.connect(read_preview)
    confirm.clicked.connect(append)
    cancel.clicked.connect(reset_preview)
    close.clicked.connect(dialog.reject)
    timer.timeout.connect(watch)
    clear()
    dialog.open()
