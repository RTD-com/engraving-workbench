"""Read-only S11 review and distinct handoff to the ordinary S29 window."""

from dataclasses import dataclass

from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit
from shiboken6 import isValid

from .commands import MAX_R12_ROLE_PROPOSALS
from .document import CONTOUR_ROLES, WorkbenchError
from .edit_transaction_panel import open_edit_transaction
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
            return "", _UNKNOWN, ()
        raise mismatch()
    if (data.get("source_id") != source_id or data.get("source_sha256") != digest or not isinstance(rows, list)
            or len(rows) != len(proposals)):
        raise mismatch()
    lines, additions = [], []
    ready = 0
    try:
        for row, proposal in zip(rows, proposals, strict=True):
            if (type(row["ordinal"]) is not int or row["ordinal"] != proposal["ordinal"]
                    or row["proposed_role"] != proposal["role"] or type(row["blockers"]) is not list
                    or row["reviewable"] is not (not row["blockers"])):
                raise mismatch()
            ready += row["reviewable"]
            role, next_role = row["current_role"], row["proposed_role"]
            if row["reviewable"]:
                entity_id = row["current_id"]
                if (type(entity_id) is not str or entity_id != row["original_id"]
                        or row["geometry_status"] != "unchanged" or row["layer_visible"] is not True
                        or row["layer_locked"] is not False or (role is not None and role != next_role)):
                    raise mismatch()
                if role is None and next_role in CONTOUR_ROLES:
                    additions.append((row["ordinal"], entity_id, next_role))
            former = "未知（原对象已移除）" if row["role_comparison"] == "unknown" else (
                _ROLES[role] if role is not None else "未指定")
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
    return "\n".join(lines), summary, tuple(additions) if all_ready else ()


@dataclass(frozen=True, slots=True)
class _ReviewedInput:
    source_id: str
    source_sha256: str
    proposals: tuple[tuple[int, str | None], ...]
    additions: tuple[tuple[int, str, str], ...]

    def parameters(self):
        return {"source_id": self.source_id, "source_sha256": self.source_sha256,
                "proposals": [{"ordinal": number, "role": role} for number, role in self.proposals]}


def _checked_handoff(result, snapshot, guard, epoch, reviewed):
    """Adopt only the ordinary preview for the exact additions shown by this read-only form."""
    def mismatch():
        return WorkbenchError("PREVIEW_MISMATCH", "新增角色预览与已核对的原件或当前工程不符。")

    if result["status"] == "no_role_changes" and snapshot is None:
        raise WorkbenchError("R12_NO_ROLE_CHANGES", "现在没有需要新增的角色，未建立预览。")
    if not (result.get("status") == "previewed" and isinstance(snapshot, dict)
            and snapshot.get("scope") == "edit_transaction_preview"
            and snapshot.get("confirmation_required") is True and snapshot.get("changed") is True
            and type(snapshot.get("preview_id")) is str and type(snapshot.get("plan_hash")) is str
            and snapshot.get("document_id") == guard["document_id"]
            and snapshot.get("revision") == guard["expected_revision"]
            and snapshot.get("selection_epoch") == epoch):
        raise mismatch()
    _, _, fresh = _checked_report(result.get("review"), guard, reviewed.source_id, reviewed.source_sha256,
                                   reviewed.parameters()["proposals"])
    ordinals = [number for number, _, _ in reviewed.additions]
    skipped = [number for number, _ in reviewed.proposals if number not in ordinals]
    entities = [key for _, key, _ in reviewed.additions]
    expected = {"assignments": [{"entity_id": key, "role": role} for _, key, role in reviewed.additions]}
    steps = snapshot.get("steps")
    if (fresh != reviewed.additions or result.get("planned_ordinals") != ordinals
            or result.get("skipped_noop_ordinals") != skipped
            or snapshot.get("targeted_entity_ids") != entities or snapshot.get("affected_entity_ids") != entities
            or not isinstance(steps, list) or len(steps) != 1 or not isinstance(steps[0], dict)
            or steps[0].get("operation") != "set_contour_roles" or steps[0].get("parameters") != expected):
        raise mismatch()
    try:
        for effect, (_, entity_id, role) in zip(steps[0]["effects"], reviewed.additions, strict=True):
            before, after = effect["before"], effect["after"]
            if (effect["entity_id"] != entity_id or effect["changed"] is not True
                    or before["role"] is not None or after["role"] != role
                    or before["geometry"] != after["geometry"] or before["bounds_mm"] != after["bounds_mm"]):
                raise mismatch()
    except (TypeError, KeyError, ValueError):
        raise mismatch() from None
    return ordinals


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
    prepare = _button(bar, "准备新增角色预览…", _PREFIX + "PrepareEdit")
    prepare.setToolTip("另开普通整批编辑窗口。只有在那里明确确认，才会新增角色。")
    initial = "请粘贴对照文件独立核对的 SHA-256；不会自动代填。"
    epoch, busy, known, approved = 0, False, False, None

    def sync():
        if isValid(submit):
            available = context.bound() and known and not busy
            chosen = available and instance.currentData() is not None
            instance.setEnabled(available)
            sha.setEnabled(chosen)
            entries.setEnabled(chosen)
            submit.setEnabled(chosen and bool(sha.text()) and bool(entries.toPlainText().strip()))
            prepare.setEnabled(chosen and approved is not None)

    def reset(message=""):
        nonlocal epoch, approved
        approved = None
        epoch += 1
        if isValid(report):
            report.clear()
            status.setText(message or initial)
        sync()

    def read():
        nonlocal busy, approved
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
                proposed_report, summary, additions = _checked_report(data, context.guard, source_id, digest, proposals)
                report.setPlainText(proposed_report)
                if current():
                    if additions:
                        pairs = tuple((row["ordinal"], row["role"]) for row in proposals)
                        approved = _ReviewedInput(source_id, digest, pairs, additions)
                        summary += f" 可另行准备 {len(additions)} 项新增角色。"
                    elif data["all_reviewable"]:
                        summary += " 没有需要新增的角色。"
                    status.setText(summary)
        except WorkbenchError as err:
            if current():
                status.setText(f"未返回核对结果：{_error(err)}")
        finally:
            busy = False
            sync()

    def stage():
        nonlocal busy
        reviewed, started = approved, epoch
        if busy or reviewed is None or not context.active() or not prepare.isEnabled():
            return
        selection_epoch = window._context_stamp()[2]
        snapshot, transferred = None, False
        busy = True
        sync()

        def current():
            return context.active() and epoch == started and approved is reviewed

        try:
            if not current():
                return
            result = context.commands.preview_r12_contour_role_edit(**context.guard, **reviewed.parameters())
            if (not isinstance(result, dict) or result.get("scope") != "r12_contour_role_edit_preview"
                    or result.get("applied") is not False or "status" not in result):
                raise WorkbenchError("PREVIEW_MISMATCH", "未返回独立的新增角色预览。")
            # A late return is not shown; only its own exact ordinary ticket may be retired.
            snapshot = result.get("preview")
            if not current():
                return
            ordinals = _checked_handoff(result, snapshot, context.guard, selection_epoch, reviewed)
            if current():
                transferred = open_edit_transaction(window, r12_preview=snapshot, original_ordinals=ordinals)
                if not transferred and current():
                    reset("编辑预览已失效或被替换，请重新核对 R12。")
        except WorkbenchError as err:
            if current():
                reset(f"未打开新增角色预览：{_error(err)}")
        finally:
            if not transferred and isinstance(snapshot, dict):
                preview_id, plan_hash = snapshot.get("preview_id"), snapshot.get("plan_hash")
                if type(preview_id) is str and type(plan_hash) is str:
                    context.commands._dismiss_edit_transaction_preview(preview_id, plan_hash)
            busy = False
            sync()

    context.watch(reset)
    instance.currentIndexChanged.connect(lambda _: reset())
    sha.textChanged.connect(lambda _: reset())
    entries.textChanged.connect(reset)
    submit.clicked.connect(read)
    prepare.clicked.connect(stage)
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
