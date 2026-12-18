"""Desktop view of the existing, explicitly ordered S17 R12 trace preview."""

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import r12_source_index, r12_trace_plan, toolpath_model
from .capsule_contour_panel import _PlanChange, _Setup, _shown
from .commands import MAX_R12_ROLE_PROPOSALS
from .document import WorkbenchError
from .machining_setup_panel import SOURCE_LABELS
from .r12_source_panel import _Context, _ORDINAL, _SHA256, _button, _buttons, _error
from .relief_finishing_panel import _text

MENU_TITLE = "R12 原序沿线试算…"
_PREFIX = "r12Trace"
_PAGE = 8
_MOTIONS = {"cut": "刀心沿线切段", "approach": "垂直进刀（单列）", "retract": "垂直退刀（单列）",
            "connect": "虚拟安全面空移（非切削）"}


def _ordinals(text):
    cap = MAX_R12_ROLE_PROPOSALS
    words = text.replace("，", ",").split(",") if len(text) <= cap * 8 else ()
    words = [item.strip() for item in words]
    if not 1 <= len(words) <= cap or any(not _ORDINAL.fullmatch(item) for item in words):
        raise WorkbenchError("INVALID_ARGUMENT", f"请按试算顺序输入 1–{cap} 个不同原序号，用逗号分隔，不填写区间。")
    result = list(map(int, words))
    if len(set(result)) != len(result) or any(item > r12_source_index.MAX_ROWS for item in result):
        raise WorkbenchError("INVALID_ARGUMENT", "原序号不能重复或超过原 R12 索引范围。")
    return result


def _action_text(row, ordinals):
    motion = row["motion"]
    if (row["type"] not in ("line", "arc") or row["path_closed"] is not False or row["entity_id"] not in ordinals
            or (row["type"] == "arc" and motion != "cut")):
        raise ValueError("不是当前开放原件的离线动作。")
    result = f"动作 {row['index']} · {_MOTIONS[motion]}"
    if motion == "cut":
        result += f" · 原 #{ordinals[row['entity_id']]}"
        if row["type"] == "arc":
            sweep = row["sweep_deg"]
            direction = "顺时针" if sweep < 0 else "逆时针"
            result += f" · 真圆弧 {sweep:+}°（{direction}）"
        else:
            result += " · 直线"
    result += f"\n工件 XYZ (mm)：{tuple(row['start_mm'])} → {tuple(row['end_mm'])}"
    if row["type"] == "arc":
        result += (f"\n圆心 {tuple(row['center_mm'])} mm · 半径 {row['radius_mm']} mm"
                   f" · 起角 {row['start_angle_deg']}°")
    return result


def _review_page(page, args, guard, offset, prior):
    """Check page identity and display binding, not the shared S17 geometry."""
    try:
        origin, source = page["r12_source"], page["source"]
        members, setup = origin["members"], args["setup"]
        pairs = {row["entity_id"]: row["ordinal"] for row in members}
        keys = [row["entity_id"] for row in members]
        digest, total = page["model_hash"], page["step_count"]
        steps = page["steps"]
        end = min(offset + _PAGE, total)
        if (page["scope"] != "offline_r12_trace_toolpath"
                or page["model_scope"] != toolpath_model.SCOPE or page["schema_version"] != toolpath_model.VERSION
                or page["units"] != "mm" or page["intent"] != "trace" or page["parameters"] != args["spec"]
                or (page["document_id"], page["revision"]) != (guard["document_id"], guard["expected_revision"])
                or any(page[field] != setup[field] for field in ("tool", "stock", "frame"))
                or any(origin[k] != args[k] for k in ("source_id", "source_sha256"))
                or origin["authenticated"] is not False or origin["ordinal_basis"] != "original_modelspace_1based"
                or not _SHA256.fullmatch(origin["index_sha256"]) or not _SHA256.fullmatch(digest)
                or [r["ordinal"] for r in members] != args["ordinals"] or len(pairs) != len(keys)
                or any(r["original_type"] not in ("LINE", "ARC", "POLYLINE")
                       or not _SHA256.fullmatch(r["geometry_sha256"]) for r in members)
                or page["entity_ids"] != keys or source["entity_ids"] != keys
                or source["kind"] != "computed_offline_preview" or source["record_id"] != page["operation_id"]
                or source["parameter_sources"] != setup["sources"]
                or not (type(total) is int and offset < end <= total <= toolpath_model.MAX_STEPS)
                or page["offset"] != offset or [row["index"] for row in steps] != list(range(offset, end))
                or page["next_offset"] != (end if end < total else None)
                or (prior is not None and any(page[k] != prior[k] for k in
                                              ("model_hash", "operation_id", "r12_source", "step_count")))):
            raise ValueError("预览不属于当前原件和设置。")
        frame, tool, stock, p = page["frame"], page["tool"], page["stock"], page["parameters"]
        evidence = [
            f"图纸修订 {page['revision']} · 记录的导入实例 {origin['source_id']}",
            f"原 DXF SHA-256：{origin['source_sha256']}",
            f"沿线原件（按输入顺序，共 {len(members)} 件）：",
            *(f"原 #{row['ordinal']} · {row['original_type']} · ID {row['entity_id']}" for row in members),
            f"毛坯 {stock['stock_id']} · 厚 {stock['thickness_mm']} mm · 工件 XY 边界 {stock['bounds_work_mm']} mm",
            f"工件系 {frame['frame_id']} · 图纸原点 {frame['origin_drawing_xy_mm']} mm · XY 同向／毛坯顶面 Z=0",
            f"平底刀 {tool['tool_id']} · Ø{tool['diameter_mm']} mm · 总深 {p['depth_mm']} mm · "
            f"每层上限 {p['max_stepdown_mm']} mm · 虚拟安全 Z {p['safety_z_mm']} mm",
            f"参数来源：{SOURCE_LABELS[setup['sources']['stock']]} · 沿线、不补偿、不切穿",
        ]
        actions = [f"动作索引 {offset}–{end - 1}（从 0 起） · 共 {total} 个动作",
                   f"模型 SHA-256：{digest}", *(_action_text(row, pairs) for row in steps)]
        return "\n".join(evidence), "\n\n".join(actions)
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "动作页与当前原序、工件设置或分页摘要不一致，不显示旧页。") from error


def _nonexecuting(reply):
    return all(reply.get(key) is False for key in
               ("active_cam_operation", "supports_export", "machine_ready", "writes_files"))


def _checked_metadata(reply, commands, guard):
    """Bind the display to the actual stored declaration, not just its caption."""
    doc = commands.document
    try:
        record, issues = reply["plan"], reply["source_issues"]
        stored = doc.drawing.r12_trace_plan
        state = "empty" if stored is None else "stale" if issues else "ready_to_recalculate"
        if (commands.guard() != guard
                or (reply["document_id"], reply["revision"], reply["scope"], reply["schema_version"]) !=
                (guard["document_id"], guard["expected_revision"], r12_trace_plan.SCOPE, r12_trace_plan.VERSION)
                or not _nonexecuting(reply) or reply["toolpath_generated"] is not False or reply["status"] != state
                or type(issues) is not list):
            raise ValueError("声明状态或工程版本不一致。")
        if stored is None:
            if record is not None or issues:
                raise ValueError("当前工程没有该声明。")
        elif r12_trace_plan.read(record) != stored:
            raise ValueError("声明身份与当前工程不符。")
    except (WorkbenchError, KeyError, TypeError, ValueError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "声明或状态不属于当前工程，不显示或确认。") from error
    return record


def _checked_write(context, result, before, same_lifetime, notice, expected):
    """Independent readback after the exact intended in-memory revision change."""
    changed = result.get("changed") if isinstance(result, dict) else None
    if type(changed) is not bool or (expected is None and not changed):
        raise WorkbenchError("PREVIEW_MISMATCH", "操作结果未核实；请查看已存声明，不要重复确认。")
    window, dialog, commands = context.window, context.dialog, context.commands
    expected_stamp = (before[0], before[1] + int(changed), before[2])
    guard = {"document_id": expected_stamp[0], "expected_revision": expected_stamp[1]}

    def current():
        return _shown(window, dialog) and window._context_stamp() == expected_stamp and same_lifetime(int(changed))

    if not current():
        raise WorkbenchError("STALE_R12_TRACE_PLAN_VIEW", "工程或窗口已变化，不显示旧的操作结果。")
    try:
        actual = commands.inspect_project_r12_trace_plan(**guard)
        record = _checked_metadata(actual, commands, guard)
        matches = (record is None if expected is None else
                   record is not None and actual["status"] == "ready_to_recalculate"
                   and all(record.get(key) == value for key, value in expected.items()))
        if not matches or result != (actual | {"changed": changed}):
            raise WorkbenchError("PREVIEW_MISMATCH", "未能从当前工程核对该声明。")
    except WorkbenchError as error:
        if changed and current():
            notice.setText(f"工程已变化，但本次声明操作未能复核 [{error.code}]。请重开此窗口查看，不要重复确认。")
        raise
    if not current():
        raise WorkbenchError("STALE_R12_TRACE_PLAN_VIEW", "复读时工程或窗口已变化。")
    if changed:
        action = "移除" if expected is None else "存入"
        window.status.setText(f"已在工程内存{action} R12 原序沿线声明；未写盘。可用普通保存或另存为保留。")
        if current():
            dialog.accept()
    return result


def open_r12_trace_preview(window):
    widgets = window._command_form(MENU_TITLE.rstrip("…"))
    if widgets is None:
        return
    dialog, layout, heading = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(970, 585)
    context = _Context(window, dialog)
    heading.addRow(_text(_PREFIX + "Scope", "按指定原序查看当前已标沿线的开放原件。不会采用画布选区、把其他沿线加入本次，"
                         "或改变角色。试算只供离线核对；另行确认可存声明，不保存动作、不输出。"))

    panes = QSplitter(Qt.Orientation.Horizontal)
    layout.addWidget(panes, 1)
    input_scroll = QScrollArea()
    input_scroll.setFrameShape(QFrame.Shape.NoFrame)
    input_scroll.setWidgetResizable(True)
    inputs = QWidget()
    form = QFormLayout(inputs)
    form.setContentsMargins(4, 2, 10, 2)
    input_scroll.setWidget(inputs)
    panes.addWidget(input_scroll)
    instance = QComboBox(objectName=_PREFIX + "Instance")
    instance.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    instance.setMinimumContentsLength(21)
    instance.addItem("请明确选择记录的导入实例", None)
    form.addRow("导入实例", instance)
    sha = QLineEdit(objectName=_PREFIX + "Sha")
    sha.setPlaceholderText("粘贴从原 DXF 独立核过的完整 SHA-256")
    sha.setMaxLength(65)  # Do not truncate extra characters into a valid 64-character digest.
    form.addRow("原文件 SHA-256", sha)
    numbers = QLineEdit(objectName=_PREFIX + "Ordinals")
    numbers.setPlaceholderText(f"例如 3, 1（最多 {MAX_R12_ROLE_PROPOSALS} 件，不自动排序）")
    numbers.setMaxLength(MAX_R12_ROLE_PROPOSALS * 8 + 1)
    form.addRow("原序号（从 1 起）", numbers)
    setup = _Setup(form, prefix=_PREFIX)

    report_panel = QWidget()
    report_layout = QVBoxLayout(report_panel)
    report_layout.setContentsMargins(8, 0, 0, 0)
    evidence, actions = (QPlainTextEdit(objectName=_PREFIX + name) for name in ("Evidence", "Actions"))
    for caption, view, stretch in (("原件与工件声明", evidence, 2), ("本页动作（进退和虚拟空移单列）", actions, 3)):
        view.setReadOnly(True)
        view.setTabChangesFocus(True)
        view.setAccessibleName(caption)
        report_layout.addWidget(_text(_PREFIX + "Heading", caption))
        report_layout.addWidget(view, stretch)
    panes.addWidget(report_panel)
    panes.setSizes([450, 490])
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    bar = _buttons(dialog, layout)
    preview = _button(bar, "计算只读预览", _PREFIX + "Preview")
    back = _button(bar, "上一页", _PREFIX + "Prev")
    forward = _button(bar, "下一页", _PREFIX + "Next")
    plan_bar = QHBoxLayout()
    layout.addLayout(plan_bar)
    plan_name = QLineEdit(objectName=_PREFIX + "PlanName")
    plan_name.setAccessibleName("具名原序沿线声明名称")
    plan_name.setPlaceholderText("填写要留存的方案名")
    plan_name.setMaxLength(r12_trace_plan.NAME_LIMIT + 1)
    plan_bar.addWidget(plan_name, 1)
    prepare = QPushButton("准备存入声明", objectName=_PREFIX + "PreparePlan")
    prepare.setAutoDefault(False)
    prepare.setDefault(False)
    plan_bar.addWidget(prepare)
    notice = _text(_PREFIX + "PlanStatus")
    layout.addWidget(notice)

    initial = "请明确选择记录的实例，粘贴独立核过的原文件摘要，并填全本次毫米设置。"
    known = busy = False
    epoch, name_epoch, request, page = 0, 0, None, None

    def controls():
        if isValid(preview):
            usable = context.bound() and known and not busy and not change.busy
            editing = usable and change.pending is None
            input_scroll.setEnabled(editing)
            preview.setEnabled(bool(editing and instance.currentData() and sha.text() and numbers.text().strip()
                                    and setup.ready()))
            back.setEnabled(editing and page is not None and page["offset"] > 0)
            forward.setEnabled(editing and page is not None and page["next_offset"] is not None)
            plan_name.setEnabled(usable and page is not None)
            prepare.setEnabled(bool(editing and page is not None and plan_name.text().strip()))
            change.sync()

    change = _PlanChange(_PREFIX + "Plan", context.active, lambda: _shown(window, dialog),
                         context.commands, plan_bar, controls, notice, scope=r12_trace_plan.SCOPE)

    def reset(message=""):
        nonlocal epoch, request, page
        epoch += 1
        request = page = None
        change.clear()
        if isValid(actions):
            evidence.clear()
            actions.clear()
            status.setText(message or initial)
        controls()

    def read(direction=0):
        nonlocal busy, request, page
        button = {-1: back, 0: preview, 1: forward}[direction]
        if busy or not context.active() or not button.isEnabled():
            return
        prior, args = (page, request) if direction else (None, None)
        if direction and (prior is None or args is None):
            return
        offset = (prior["next_offset"] if direction > 0 else max(0, prior["offset"] - _PAGE)
                  if direction < 0 else 0)
        busy = True
        started = epoch + 1  # A notification triggered during clearing may itself retire this request.

        def current():
            return context.active() and epoch == started

        try:
            reset()
            if not current():
                return
            if args is None:
                if not _SHA256.fullmatch(sha.text()):
                    raise WorkbenchError("INVALID_ARGUMENT", "SHA-256 须是完整 64 个十六进制字符，不含空格。")
                order = _ordinals(numbers.text())
                spec, declaration = setup.values("none")
                # The blank S13 widget has the same fields; this dedicated operation is only trace.
                spec["mode"] = "on_line"
                args = dict(source_id=instance.currentData(), source_sha256=sha.text().lower(),
                            ordinals=order, spec=spec, setup=declaration, intent="trace")
            answer = context.commands.preview_r12_trace_toolpath(
                **context.guard, **deepcopy(args), offset=offset, limit=_PAGE,
                model_hash=prior["model_hash"] if prior is not None else None)
            if not current():
                return
            upper, lower = _review_page(answer, args, context.guard, offset, prior)
            if current():
                evidence.setPlainText(upper)
                if current():
                    actions.setPlainText(lower)
                    if current():
                        request, page = args, deepcopy(answer)
                        status.setText("当前页仅为离线试算；原件、角色、选区和工序保持不变。")
        except (WorkbenchError, ValueError) as error:
            if current():
                detail = _error(error) if isinstance(error, WorkbenchError) else str(error)
                reset(f"未显示动作：{detail}")
        finally:
            busy = False
            controls()

    def stage_plan():
        if not prepare.isEnabled() or not context.active() or busy or change.busy or change.pending is not None:
            return
        name, args, reviewed = plan_name.text(), request, page
        if args is None or reviewed is None:
            return
        started, named = epoch, name_epoch
        try:
            r12_trace_plan._name(name)
            painted = _review_page(reviewed, args, context.guard, reviewed["offset"], None)
        except WorkbenchError as error:
            notice.setText(_error(error))
            return

        def sealed():
            return (context.active() and epoch == started and name_epoch == named and plan_name.text() == name
                    and request is args and page is reviewed
                    and (evidence.toPlainText(), actions.toPlainText()) == painted)

        if not sealed():
            notice.setText("当前显示的试算页已变，请重新试算。")
            return
        before = window._context_stamp()

        def write(current):
            def at_commit():
                return current() and sealed()

            if not at_commit():
                raise WorkbenchError("STALE_R12_TRACE_PLAN_VIEW", "原试算、显示或名称已经变动，请重新审阅。")
            result = context.commands._confirm_project_r12_trace_plan(
                name, **deepcopy(args), **context.guard, model_hash=reviewed["model_hash"], confirmed=True,
                view_current=at_commit)
            expected = {"name": name, "recipe": {key: args[key] for key in ("spec", "setup", "intent")},
                        "r12_source": reviewed["r12_source"]}
            return _checked_write(context, result, before,
                                  lambda n: epoch == started + n and name_epoch == named, notice, expected)

        change.stage("存入此声明", f"待存入「{name}」。仅保存本页绑定的原件顺序和参数，不保存动作或写盘。", write)

    def rename(*_):
        nonlocal name_epoch
        name_epoch += 1
        change.reset()

    context.watch(reset)
    plan_name.textChanged.connect(rename)
    prepare.clicked.connect(stage_plan)
    for field in (instance.currentIndexChanged, sha.textChanged, numbers.textChanged):
        field.connect(lambda *_: reset())
    setup.connect(lambda *_: reset())
    preview.clicked.connect(lambda: read())
    back.clicked.connect(lambda: read(-1))
    forward.clicked.connect(lambda: read(1))
    try:
        header = context.commands.inspect_r12_source_index(**context.guard)
        if context.bound() and header["status"] == "recorded":
            known = True
            caption = f"{header['source_id']} · 原始 {header['original_count']} 件"
            instance.addItem(caption, header["source_id"])
            instance.setItemData(1, caption, Qt.ItemDataRole.ToolTipRole)
        else:
            initial = "原序号未知：当前工程未记录 R12 原序索引。不会以图层、行号或选区补齐。"
    except WorkbenchError as error:
        initial = f"未读取导入实例：{_error(error)}"
    if context.bound():
        reset()
        dialog.open()
