"""Desktop-only presentation of the registered read-only S11 role review."""

from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit
from shiboken6 import isValid

from .commands import MAX_R12_ROLE_PROPOSALS
from .document import CONTOUR_ROLES, WorkbenchError
from .r12_source_panel import _Context, _ORDINAL, _SHA256, _STATE, _button, _buttons, _error
from .relief_finishing_panel import _text

MENU_TITLE = "核对 R12 角色提议…"
_PREFIX = "r12RoleReview"
_UNKNOWN = "来源未知：当前工程没有原序索引，不按行号、相似几何或图层名猜测。"
_ROLES = {"on_line": "沿线（on_line）", "region": "区域（region）",
          "outline": "外框（outline）", "ignore": "忽略（ignore）"}
_BLOCKERS = {"ORIGINAL_GEOMETRY_MODIFIED": "原几何已改", "ORIGINAL_OBJECT_MISSING": "原对象已移除",
             "LAYER_HIDDEN": "图层隐藏或冻结", "LAYER_LOCKED": "图层已锁定", "ROLE_CONFLICT": "已有角色冲突"}


def _proposals(text):
    lines = text.splitlines() if len(text) <= MAX_R12_ROLE_PROPOSALS * 40 else ()
    if not 1 <= len(lines) <= MAX_R12_ROLE_PROPOSALS:
        raise WorkbenchError("INVALID_ARGUMENT", f"请输入 1–{MAX_R12_ROLE_PROPOSALS} 条外部提议，每行一个原序号和角色。")
    result, used = [], set()
    for index, line in enumerate(lines, 1):
        fields = line.split()
        if (len(fields) != 2 or not _ORDINAL.fullmatch(fields[0])
                or fields[1] not in (*CONTOUR_ROLES, "null")):
            raise WorkbenchError("INVALID_ARGUMENT", f"第 {index} 行须输入「原序号 角色」；提议清除要明确输入 null。")
        ordinal = int(fields[0])
        if ordinal in used:
            raise WorkbenchError("INVALID_ARGUMENT", f"原序号 #{ordinal} 重复，未核对任何提议。")
        used.add(ordinal)
        result.append({"ordinal": ordinal, "role": None if fields[1] == "null" else fields[1]})
    return result


def _checked_report(data, guard, source_id, digest, proposals):
    def mismatch():
        return WorkbenchError("PREVIEW_MISMATCH", "返回的工程、来源或角色提议与本次核对不符。")

    if (not isinstance(data, dict) or data.get("scope") != "r12_contour_role_review"
            or data.get("document_id") != guard["document_id"] or data.get("revision") != guard["expected_revision"]
            or data.get("read_only") is not True or data.get("can_apply") is not False):
        raise mismatch()
    rows = data.get("rows")
    if data.get("status") == "unknown":
        if rows == [] and data.get("all_reviewable") is False and data.get("reason") == "no_recorded_source_index":
            return "", _UNKNOWN
        raise mismatch()
    if (data.get("source_id") != source_id or data.get("source_sha256") != digest or not isinstance(rows, list)
            or len(rows) != len(proposals)):
        raise mismatch()
    lines = []
    ready = 0
    try:
        for row, proposal in zip(rows, proposals, strict=True):
            if (type(row["ordinal"]) is not int or row["ordinal"] != proposal["ordinal"]
                    or row["proposed_role"] != proposal["role"] or type(row["blockers"]) is not list
                    or row["reviewable"] is not (not row["blockers"])):
                raise mismatch()
            ready += row["reviewable"]
            role = row["current_role"]
            former = "未知（原对象已移除）" if row["role_comparison"] == "unknown" else (
                _ROLES[role] if role is not None else "未指定")
            next_role = row["proposed_role"]
            proposed = _ROLES[next_role] if next_role is not None else "清除（null）"
            status = "可复核" if row["reviewable"] else "待处理"
            lines.append(f"#{row['ordinal']}  {row['original_type']}  {_STATE[row['geometry_status']]}  ·  {status}")
            lines.append(f"原对象 ID：{row['original_id']}；当前 ID：{row['current_id'] or '无'}")
            layer = f"；图层：{row['layer']}" if row["layer"] is not None else ""
            lines.append(f"当前角色：{former}；提议：{proposed}{layer}")
            if row["blockers"]:
                lines.append("原因：" + "、".join(_BLOCKERS[code] for code in row["blockers"]))
            lines.append("")
    except (TypeError, KeyError, ValueError):
        raise mismatch() from None
    all_ready = ready == len(rows)
    if data.get("all_reviewable") is not all_ready or data.get("status") != ("reviewable" if all_ready else "blocked"):
        raise mismatch()
    summary = f"本批 {len(rows)} 条 · {ready} 条可复核 · {len(rows) - ready} 条待处理"
    summary += "。只读核对，不应用角色。" if all_ready else "。整批尚不可复核，不应用角色。"
    return "\n".join(lines), summary


def open_r12_role_review(window):
    widgets = window._command_form(MENU_TITLE.rstrip("…"))
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(740, 580)
    context = _Context(window, dialog)
    instance = QComboBox(objectName=_PREFIX + "Instance")
    instance.addItem("请明确选择此工程的导入实例", None)
    form.addRow("导入实例", instance)
    sha = QLineEdit(objectName=_PREFIX + "Sha")
    sha.setPlaceholderText("粘贴从原 DXF 独立核对的完整 SHA-256（64 个十六进制字符）")
    form.addRow("原文件 SHA-256", sha)
    entries = QPlainTextEdit(objectName=_PREFIX + "Proposals")
    entries.setPlaceholderText("例如：4 outline\n3 ignore\n7 null")
    entries.setAccessibleName("外部角色提议，每行原序号和 S11 角色")
    entries.setFixedHeight(110)
    form.addRow("角色提议（逐行输入）", entries)
    layout.addWidget(_text(_PREFIX + "Scope", "每行填原序号和一个角色：on_line（沿线）、region（区域）、"
                           "outline（外框）、ignore（忽略）或 null（明确提议清除）。最多 12 条。"
                           "只核对，不选中对象、不修改图纸，也不是加工许可。"))
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    report = QPlainTextEdit(objectName=_PREFIX + "Report")
    report.setReadOnly(True)
    layout.addWidget(report, 1)
    bar = _buttons(dialog, layout)
    submit = _button(bar, "核对提议（只读）", _PREFIX + "Query")
    initial = "请粘贴对照文件独立核对的 SHA-256；不会自动代填。"
    epoch, busy, known = 0, False, False

    def sync():
        if isValid(submit):
            available = context.bound() and known and not busy
            chosen = available and instance.currentData() is not None
            instance.setEnabled(available)
            sha.setEnabled(chosen)
            entries.setEnabled(chosen)
            submit.setEnabled(chosen and bool(sha.text()) and bool(entries.toPlainText().strip()))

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
            source_id, digest, text = instance.currentData(), sha.text(), entries.toPlainText()
            if not _SHA256.fullmatch(digest):
                raise WorkbenchError("INVALID_ARGUMENT", "SHA-256 须是完整 64 个十六进制字符，不含空格。")
            proposals = _proposals(text)
            digest = digest.lower()
            data = context.commands.review_r12_contour_roles(
                **context.guard, source_id=source_id, source_sha256=digest, proposals=proposals)
            if current():
                proposed_report, summary = _checked_report(data, context.guard, source_id, digest, proposals)
                report.setPlainText(proposed_report)
                if current():
                    status.setText(summary)
        except WorkbenchError as err:
            if current():
                status.setText(f"未返回核对结果：{_error(err)}")
        finally:
            busy = False
            sync()

    context.watch(reset)
    instance.currentIndexChanged.connect(lambda _: reset())
    sha.textChanged.connect(lambda _: reset())
    entries.textChanged.connect(reset)
    submit.clicked.connect(read)
    try:
        origin = context.commands.inspect_r12_source_index(**context.guard)
        if context.bound():
            if origin["status"] == "recorded":
                known = True
                instance.addItem(f"{origin['source_id']} · 原始 {origin['original_count']} 件", origin["source_id"])
            else:
                initial = _UNKNOWN
    except WorkbenchError as err:
        initial = f"未读取导入实例：{_error(err)}"
    if context.bound():
        reset()
        dialog.open()
