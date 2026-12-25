"""Inspect, freshly review, or explicitly remove a saved R12 offline declaration."""

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QSplitter, QTabWidget
from shiboken6 import isValid

from . import cam, r12_trace_plan as plan
from .capsule_contour_panel import _PlanChange, _shown
from .document import WorkbenchError
from .r12_source_panel import _Context, _button, _buttons, _error
from .r12_trace_panel import _PAGE, _checked_metadata, _checked_write, _nonexecuting, _review_page
from .r12_trace_point_panel import R12TracePointsPanel
from .r12_trace_reference_panel import R12TraceReferencePanel
from .relief_finishing_panel import _text

MENU_TITLE = "已存 R12 原序沿线声明…"
_PREFIX = "r12SavedTrace"
_ISSUES = {
    "ORIGINAL_OBJECT_MISSING": "原件已删除",
    "ORIGINAL_GEOMETRY_MODIFIED": "原件几何已变",
    "ROLE_NOT_ON_LINE": "当前角色不是沿线",
    "LAYER_HIDDEN": "图层已隐藏或冻结",
    "LAYER_LOCKED": "图层已锁定",
    "R12_TRACE_PLAN_ORIGIN_MISMATCH": "原序索引与所存声明不符",
}


def _identity(record):
    return {"plan_id": record["id"], "name": record["name"], "record_hash": record["record_hash"]}


def _summary(metadata):
    record = metadata["plan"]
    if record is None:
        return "本工程未存入 R12 原序沿线声明。"
    origin, setup = record["r12_source"], record["recipe"]["setup"]
    frame, stock, tool = (setup[k] for k in ("frame", "stock", "tool"))
    s = record["recipe"]["spec"]
    lines = [
        f"名称：{record['name']}",
        f"声明 ID：{record['id']}",
        f"声明 SHA-256：{record['record_hash']}",
        f"导入实例：{origin['source_id']}",
        f"原 DXF SHA-256：{origin['source_sha256']}",
        "原件（按已存试算顺序）：",
        *(f"原 #{row['ordinal']} · {row['original_type']} · ID {row['entity_id']}" for row in origin["members"]),
        f"工件原点：{frame['origin_drawing_xy_mm']} mm · 工件边界：{stock['bounds_work_mm']} mm",
        f"毛坯 {stock['stock_id']} · 厚 {stock['thickness_mm']} mm · 平底刀 {tool['tool_id']} Ø{tool['diameter_mm']} mm",
        f"总深 {s['depth_mm']} mm · 分层上限 {s['max_stepdown_mm']} mm · 虚拟安全 Z {s['safety_z_mm']} mm",
        "状态：来源已失效，不可复算。" if metadata["source_issues"] else "状态：原件当前匹配。此栏只核对声明。",
    ]
    for issue in metadata["source_issues"]:
        code = issue["code"]
        member = f"原 #{issue['ordinal']} · {issue['entity_id']}" if issue["entity_id"] is not None else "导入来源"
        lines.append(f"{member} · {_ISSUES.get(code, code)} [{code}]")
    return "\n".join(lines)


def _fresh_page(result, record, guard, offset, previous):
    # Adapt only the display protocol. Computation and original-membership checks happen in Commands.
    def display(page):
        return page | {"scope": page["source_preview_scope"], "model_hash": page["s17_model_hash"]}

    try:
        identity = _identity(record) | {"scope": plan.REVIEW_SCOPE, "document_id": guard["document_id"],
                                        "revision": guard["expected_revision"],
                                        "s17_model_hash": result["s17_model_hash"]}
        if (any(result[k] != v for k, v in identity.items())
                or result["review_hash"] != cam.canonical_digest(identity)
                or result["status"] != "recalculated" or not _nonexecuting(result)
                or result["toolpath_generated"] is not True
                or result["r12_source"] != record["r12_source"]
                or previous is not None and result["review_hash"] != previous["review_hash"]):
            raise ValueError("不是当前具名声明和修订的复算页。")
        args = plan._inputs(record) | record["recipe"]
        _, actions = _review_page(display(result), args, guard, offset, display(previous) if previous else None)
        return f"本次复算 SHA-256：{result['review_hash']}\n\n{actions}"
    except (KeyError, TypeError, ValueError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "声明身份、工件或复算页不一致，不显示。") from error


def open_r12_trace_plan(window):
    widgets = window._command_form(MENU_TITLE.rstrip("…"))
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(950, 540)
    context = _Context(window, dialog)
    form.addRow(_text(_PREFIX + "Scope", "打开只核对声明。需要时以已存原件和设置重新试算；"
                      "未存动作，不接入活动工序或设备。明确移除仅改工程内存，可撤销。"))
    panes = QSplitter(Qt.Orientation.Horizontal)
    layout.addWidget(panes, 1)
    evidence = QPlainTextEdit(objectName=_PREFIX + "Evidence")
    actions = QPlainTextEdit(objectName=_PREFIX + "Actions")
    for widget, caption in ((evidence, "已存身份与原件状态"), (actions, "本次离线复算动作")):
        widget.setReadOnly(True)
        widget.setTabChangesFocus(True)
        widget.setAccessibleName(caption)
    panes.addWidget(evidence)
    tabs = QTabWidget(objectName=_PREFIX + "ReviewTabs")
    tabs.addTab(actions, "本次复算动作")
    panes.addWidget(tabs)
    panes.setSizes([400, 520])
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    bar = _buttons(dialog, layout)
    inspect = _button(bar, "核对已存声明", _PREFIX + "Inspect")
    recalculate = _button(bar, "重新试算（只读）", _PREFIX + "Recalculate")
    back = _button(bar, "上一页", _PREFIX + "Prev")
    forward = _button(bar, "下一页", _PREFIX + "Next")

    remove_bar = QHBoxLayout()
    layout.addLayout(remove_bar)
    prepare = QPushButton("准备移除此声明", objectName=_PREFIX + "PrepareRemove")
    prepare.setAutoDefault(False)
    prepare.setDefault(False)
    remove_bar.addWidget(prepare)
    remove_notice = _text(_PREFIX + "RemoveStatus")
    layout.addWidget(remove_notice)

    epoch, busy, metadata, page, painted_page = 0, False, None, None, None

    def tab_active(candidate, panel):
        return (page is candidate and not busy and not change.busy and change.pending is None
                and tabs.currentWidget() is panel and actions.toPlainText() == painted_page)

    point_panel = R12TracePointsPanel(context, lambda candidate: tab_active(candidate, point_panel), tabs)
    point_tab = tabs.addTab(point_panel, "工件样点复核")
    tabs.setTabEnabled(point_tab, False)
    tabs.currentChanged.connect(point_panel.clear_view)
    reference_panel = R12TraceReferencePanel(context, lambda candidate: tab_active(candidate, reference_panel), tabs)
    reference_tab = tabs.addTab(reference_panel, "ENG 参考对照（只读）")
    tabs.setTabEnabled(reference_tab, False)
    tabs.currentChanged.connect(reference_panel.clear_view)

    def controls():
        if not isValid(inspect):
            return
        available = context.bound() and not busy and not change.busy and change.pending is None
        ready = bool(available and metadata and metadata["status"] == "ready_to_recalculate")
        inspect.setEnabled(available)
        recalculate.setEnabled(ready)
        back.setEnabled(ready and page is not None and page["offset"] > 0)
        forward.setEnabled(ready and page is not None and page["next_offset"] is not None)
        prepare.setEnabled(bool(available and metadata and metadata["plan"] is not None))
        candidate = page if ready and actions.toPlainText() == painted_page else None
        point_panel.bind(candidate)
        tabs.setTabEnabled(point_tab, candidate is not None)
        point_panel.sync()
        reference_panel.bind(candidate)
        tabs.setTabEnabled(reference_tab, candidate is not None)
        reference_panel.sync()
        change.sync()

    change = _PlanChange(_PREFIX + "Remove", context.active, lambda: _shown(window, dialog), context.commands,
                         remove_bar, controls, remove_notice, scope=plan.SCOPE)

    def clear(message=""):
        nonlocal epoch, metadata, page, painted_page
        epoch += 1
        metadata = page = painted_page = None
        change.clear()
        if isValid(evidence):
            evidence.clear()
            actions.clear()
            status.setText(message or "等待读取已存声明；不会自动试算。")
        controls()

    def load():
        nonlocal busy, metadata
        if not context.active() or not inspect.isEnabled() or busy or change.busy:
            return
        busy = True
        started = epoch + 1

        def current():
            return context.active() and epoch == started

        try:
            clear()
            if not current():
                return
            receipt = context.commands.inspect_project_r12_trace_plan(**context.guard)
            if not current():
                return
            _checked_metadata(receipt, context.commands, context.guard)
            upper = _summary(receipt)
            if current():
                evidence.setPlainText(upper)
                if current():
                    metadata = deepcopy(receipt)
                    status.setText("只核对了声明，未复算；原件匹配时可另行点击重新试算。")
        except (WorkbenchError, KeyError, TypeError) as error:
            if current():
                evidence.clear()
                status.setText(f"未读取声明：{_error(error) if isinstance(error, WorkbenchError) else str(error)}")
        finally:
            busy = False
            controls()

    def read(direction=0):
        nonlocal busy, page, painted_page, epoch
        button = {-1: back, 0: recalculate, 1: forward}[direction]
        snapshot, prior = metadata, page if direction else None
        if (busy or change.busy or not context.active() or not button.isEnabled()
                or snapshot is None or snapshot["status"] != "ready_to_recalculate" or (direction and prior is None)):
            return
        offset = (prior["next_offset"] if direction > 0 else max(0, prior["offset"] - _PAGE)
                  if direction < 0 else 0)
        record = snapshot["plan"]
        busy = True
        epoch += 1
        started = epoch
        page = painted_page = None

        def current():
            return context.active() and epoch == started and metadata is snapshot

        try:
            actions.clear()
            controls()
            if not current():
                return
            result = context.commands.read_project_r12_trace_plan(
                **_identity(record), **context.guard, limit=_PAGE, offset=offset,
                review_hash=prior["review_hash"] if prior is not None else None)
            if not current():
                return
            lower = _fresh_page(result, record, context.guard, offset, prior)
            if current():
                actions.setPlainText(lower)
                if current():
                    page, painted_page = deepcopy(result), lower
                    status.setText("已按当前原件复算；可另行打开工件样点复核或 ENG 参考对照。仅供离线核对。")
        except WorkbenchError as error:
            if current():
                actions.clear()
                status.setText(f"未显示动作：{_error(error)}")
        finally:
            busy = False
            controls()

    def stage_remove():
        if not context.active() or not prepare.isEnabled() or busy or change.busy:
            return
        snapshot = metadata
        if snapshot is None or snapshot["plan"] is None:
            return
        record = snapshot["plan"]
        started, before, identity = epoch, window._context_stamp(), _identity(record)
        painted = _summary(snapshot)
        if evidence.toPlainText() != painted:
            remove_notice.setText("声明显示已变，请重新核对当前记录。")
            return

        def write(current):
            def at_commit():
                return (current() and epoch == started and metadata is snapshot
                        and evidence.toPlainText() == painted)

            if not at_commit():
                raise WorkbenchError("STALE_R12_TRACE_PLAN_VIEW", "显示的原声明已改变，请重新核对。")
            result = context.commands._remove_project_r12_trace_plan(
                **identity, **context.guard, confirmed=True, view_current=at_commit)
            return _checked_write(context, result, before, lambda n: epoch == started + n, remove_notice, None)

        change.stage("移除此声明", f"待移除「{record['name']}」。请核对上方 ID 和声明摘要，再明确确认。", write)

    context.watch(clear)
    actions.textChanged.connect(controls)
    inspect.clicked.connect(load)
    recalculate.clicked.connect(lambda: read())
    back.clicked.connect(lambda: read(-1))
    forward.clicked.connect(lambda: read(1))
    prepare.clicked.connect(stage_remove)
    clear()
    dialog.open()
    load()
