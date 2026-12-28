"""Desktop authoring and human review for the shared S29 transaction."""

import json
from math import isfinite

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)
from shiboken6 import isValid

from .document import WorkbenchError
from .help_panel import FeedbackLabel, current_form, focus_field
from .help_topics import FieldProblem, feedback
from .edit_transaction import AssignRoles, MAX_STEPS, MAX_STEP_TARGETS, Move, net_effects
from .operation_impact_panel import staged_impact_lines
from .relief_finishing_panel import _FormVisibility, _text
from .selection_candidates import MAX_ID_CHARS

MENU_TITLE = "预览并确认整批编辑…"
DIALOG_TITLE = "预览并确认整批编辑"
_PREFIX = "editTransaction"
_WATCH_MS = 250
_ACTIONS = {Move.operation: "毫米平移", AssignRoles.operation: "设置轮廓角色"}
_ROLE_NAMES = {"on_line": "沿线", "region": "区域", "outline": "外框", "ignore": "忽略", "clear": "明确清除角色"}
_REASONS = {"OPERATION_GEOMETRY_CHANGED": "引用的实际图形改变",
            "OPERATION_DEPENDENCIES_CHANGED": "工序所依赖的角色/配置改变",
            "POCKET_ROLE_CONFLICT": "角色与该嵌套区域冲突",
            "MISSING_OPERATION_GEOMETRY": "原工序缺少引用图形",
            "OPERATION_SOURCE_IGNORED": "原件标为忽略"}


def _named(cls, suffix, *args):
    return cls(*args, objectName=_PREFIX + suffix)


def _button(suffix, caption):
    button = _named(QPushButton, suffix, caption)
    button.setAutoDefault(False)
    return button


def _combo(suffix, prompt, options):
    widget = _named(QComboBox, suffix)
    widget.addItem(prompt, None)
    for data, caption in options.items():
        widget.addItem(caption, data)
    return widget


class StepForm(QWidget):
    def __init__(self, load, edit):
        super().__init__(objectName=_PREFIX + "Step")
        self.operation = _combo("Operation", "请选择动作", _ACTIONS)
        self.ids = _named(QPlainTextEdit, "EntityIds")
        self.ids.setPlaceholderText("每行一个完整对象 ID，不自动使用选区")
        self.ids.setMinimumHeight(52)
        self.ids.setMaximumHeight(85)
        self.ids.setTabChangesFocus(True)
        load_selection = _button("LoadSelection", "填入当前选区的 ID")
        load_selection.clicked.connect(lambda: load(self))
        self.dx, self.dy = _named(QLineEdit, "DeltaX"), _named(QLineEdit, "DeltaY")
        for field, axis in ((self.dx, "X"), (self.dy, "Y")):
            field.setAccessibleName(f"{axis} 轴位移，单位毫米")
            field.setPlaceholderText(axis + "（必填）")
            field.setMaxLength(64)
        self.role = _combo("Role", "请选择角色", _ROLE_NAMES)
        offsets = QHBoxLayout()
        offsets.addWidget(self.dx)
        offsets.addWidget(self.dy)
        form = QFormLayout(self)
        form.addRow("动作", self.operation)
        form.addRow("指定对象", self.ids)
        form.addRow("", load_selection)
        form.addRow("图纸 XY 位移 (mm)", offsets)
        form.addRow("同一轮廓角色", self.role)
        self._mode()
        self.operation.currentIndexChanged.connect(self._mode)
        for field in (self.operation, self.ids, self.dx, self.dy, self.role):
            signal = field.currentIndexChanged if isinstance(field, QComboBox) else field.textChanged
            signal.connect(lambda *_: edit(self))

    def _mode(self):
        operation = self.operation.currentData()
        self.dx.setEnabled(operation == Move.operation)
        self.dy.setEnabled(operation == Move.operation)
        self.role.setEnabled(operation == AssignRoles.operation)

    def ready(self):
        if not self.ids.toPlainText().strip():
            return False
        if self.operation.currentData() == Move.operation:
            return bool(self.dx.text().strip()) and bool(self.dy.text().strip())
        return self.operation.currentData() == AssignRoles.operation and self.role.currentData() is not None

    def specification(self, index):
        text = self.ids.toPlainText()
        if len(text) > MAX_STEP_TARGETS * (MAX_ID_CHARS + 1):
            raise WorkbenchError("EDIT_PLAN_LIMIT", f"步骤 {index + 1}：对象 ID 文本超过整步上限。")
        ids = [value for value in text.split("\n") if value]  # Do not strip or alias an exact ID.
        op = self.operation.currentData()
        if op == Move.operation:
            deltas = []
            for field, name in ((self.dx, "delta_x"), (self.dy, "delta_y")):
                try:
                    value = float(field.text())
                    if not isfinite(value):
                        raise ValueError("nonfinite")
                except (ValueError, OverflowError):
                    raise FieldProblem("INVALID_EDIT_PLAN", f"步骤 {index + 1}：请填写两个有限毫米数（小数用点）。",
                                       field, name, step=index + 1) from None
                deltas.append(value)
            return {"operation": op, "entity_ids": ids, "delta_mm": deltas}
        if op == AssignRoles.operation and self.role.currentData() is not None:
            role = self.role.currentData()
            return {"operation": op, "assignments": [{"entity_id": key, "role": None if role == "clear" else role}
                                                      for key in ids]}
        raise WorkbenchError("INVALID_EDIT_PLAN", f"步骤 {index + 1}：缺少明确动作或角色。")


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def _plan_count(snapshot):
    count = len(snapshot.get("newly_stale_project_plans", ()))
    return f" · {count} 项离线方案失效" if count else ""


def _plan_details(snapshot):
    plans = snapshot.get("newly_stale_project_plans", ())
    lines = ["本次新增失效的具名离线方案（非活动工序）"] if plans else []
    for plan in plans:
        lines.append(f"方案 {_json(plan['name'])} · {plan['plan_id']} · 来源问题 {plan['source_issue_count']} 项")
        for issue in plan["source_issues"]:
            code = issue["code"]
            cause = ("原件角色改变" if code.endswith("_ROLE_CHANGED") else
                     "原件几何改变" if code.endswith("_SOURCE_CHANGED") else "来源失效")
            lines.append(f"  {issue['entity_id'] or '整组'} · {cause} [{code}]")
        if len(plan["source_issues"]) < plan["source_issue_count"]:
            lines.append(f"  仅列前 {len(plan['source_issues'])} 项。")
    return lines


def _state_lines(state, label):
    keys = ("min_x", "min_y", "max_x", "max_y")
    bounds = [state["bounds_mm"][key] for key in keys]
    role = state["role"]
    caption = "未指定" if role is None else f"{_ROLE_NAMES[role]} ({role})"
    return [f"    {label}角色：{caption} · XY 外框 (mm)：{_json(bounds)}",
            f"    {label}几何 (mm / °)：{_json(state['geometry'])}"]


def _dependency_text(state):
    dependency = {"current": "依赖已绑定且匹配", "unknown": "历史依赖未知",
                  "changed": "依赖已改变"}.get(state["dependency_status"], "依赖状态未核实")
    causes = "、".join(f"{_REASONS.get(code, code)} [{code}]" for code in state["stale_reasons"])
    return ("过期" if state["stale"] else "未报告过期") + f" · {dependency}" + (f" · {causes}" if causes else "")


def _related_details(snapshot):
    rows = snapshot.get("related_operation_reviews", ())
    if not rows:
        return []
    lines = ["涉及的已存二维工序：依赖前后核对（不重算）"]
    for row in rows:
        result = ("本次新增过期" if row["newly_stale"] else
                  "原来已过期" if row["before"]["stale"] else
                  "原历史依赖未知" if row["before"]["dependency_status"] == "unknown" else "未计入本次新增过期")
        lines.append(f"工序 {row['operation_id']} · {'启用' if row['enabled'] else '停用'} · {result}")
        lines.append("  实际变化引用：" + "、".join(row["affected_entity_ids"]))
        lines.append("  编辑前：" + _dependency_text(row["before"]))
        lines.append("  拟编辑后：" + _dependency_text(row["after"]))
    return lines


def _details(snapshot):
    lines = ["本次新增失效工序（按当前工序顺序）"]
    for row in snapshot["newly_stale_operations"]:
        causes = "、".join(f"{_REASONS.get(code, code)} [{code}]" for code in row["stale_reasons"])
        lines.append(f"工序 {row['operation_id']} · {'启用' if row['enabled'] else '停用'} · {causes}")
    if not snapshot["newly_stale_operations"]:
        lines.append("无新失效的已核实工序。")
    lines.extend(_related_details(snapshot))
    lines.extend(_plan_details(snapshot))
    lines.extend(staged_impact_lines(snapshot))
    lines.append("最终实际变化对象 ID：" + ("、".join(snapshot["affected_entity_ids"]) or "无"))
    lines.append("全批初值与末值（按首次指定对象顺序）")
    for row in net_effects(snapshot):
        result = ("有净变化" if row["changed"] else
                  "中间变化最终抵消" if row["intermediate_changed"] else "始终无变化")
        lines.append(f"  对象 {row['entity_id']} · {result}")
        lines.extend(_state_lines(row["before"], "全批初值"))
        lines.extend(_state_lines(row["after"], "全批末值"))
    lines.append("以下为全部逐步原值与拟改值")
    for step in snapshot["steps"]:
        effects = step["effects"]
        lines.append(f"\n步骤 {step['index'] + 1} · {_ACTIONS[step['operation']]} · {len(effects)} 个对象")
        if step["operation"] == Move.operation:
            lines.append(f"  声明 XY (mm)：{_json(step['parameters']['delta_mm'])}")
        else:
            roles = {row["role"] for row in step["parameters"]["assignments"]}
            if len(roles) == 1:
                lines.append(f"  明确角色：{_json(next(iter(roles)))}（null 表示清除）")
            else:
                lines.append("  各对象的明确角色见下方拟改值。")
        for effect in effects:
            lines.append(f"  对象 {effect['entity_id']} · {'本步有变化' if effect['changed'] else '本步不变'}")
            for side, label in (("before", "原值"), ("after", "拟改")):
                lines.extend(_state_lines(effect[side], label))
    return "\n".join(lines)


class EditReview(QWidget):
    def __init__(self, prefix=_PREFIX):
        super().__init__(objectName=prefix + "Review")
        self.snapshot = None
        self.summary = _text(prefix + "Summary")
        self.details = QPlainTextEdit(objectName=prefix + "Details")
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setMinimumHeight(185)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.summary)
        layout.addWidget(self.details, 1)
        self.clear()

    def clear(self):
        self.snapshot = None
        self.summary.setText("先预览全部步骤。未确认不会更改工程。")
        self.details.clear()

    def show_snapshot(self, snapshot):
        self.snapshot = snapshot
        count = sum(len(step["effects"]) for step in snapshot["steps"])
        self.summary.setText(f"{len(snapshot['steps'])} 步 · {count} 条逐步对象明细（全量）"
                             f" · 最终改 {len(snapshot['affected_entity_ids'])} 个对象"
                             f" · 新过期 {len(snapshot['newly_stale_operations'])} 道工序{_plan_count(snapshot)}\n"
                             f"版本 {snapshot['revision']} · 选区代数 {snapshot['selection_epoch']}\n"
                             f"计划摘要：{snapshot['plan_hash']}")
        self.details.setPlainText(_details(snapshot))


def open_edit_transaction(window, *, r12_preview=None, original_ordinals=(), managed_ticket=None):
    commands = window.commands
    managed = managed_ticket is not None
    if managed:
        if (r12_preview is not None or managed_ticket.handoff is None
                or managed_ticket.report_json is None):
            return False
        initial = json.loads(managed_ticket.report_json)
    else:
        initial = r12_preview

    def key(snapshot):
        return ((managed_ticket.id, managed_ticket.plan_hash) if managed
                else (snapshot["preview_id"], snapshot["plan_hash"]))

    def is_current(snapshot):
        if managed and (commands._edit_transaction_ticket is not managed_ticket
                        or not window._bridge_ready):
            return False
        return commands._edit_transaction_preview_is_current(*key(snapshot), snapshot["document_id"],
                                                             snapshot["revision"], snapshot["selection_epoch"])

    ordinary = initial is None
    if not ordinary and not is_current(initial):
        if managed:
            commands._dismiss_edit_transaction_preview(*key(initial))
        return False
    result = window._command_form(DIALOG_TITLE)
    if result is None:
        if managed:
            commands._dismiss_edit_transaction_preview(*key(initial))
        return False
    dialog, layout, _ = result
    dialog.resize(790, 690)
    generation, in_flight = 0, None
    if ordinary:
        tabs = _named(QTabWidget, "Steps")
        tabs.setMovable(True)
        layout.addWidget(_text(_PREFIX + "Intro", "逐步指定完整对象 ID。选择先在图纸上完成；这个命令不会自动选中、保存或重算刀路。"))
        layout.addWidget(tabs)
        add, remove = _button("AddStep", "添加步骤"), _button("RemoveStep", "删除本步")
        earlier, later = _button("MoveEarlier", "本步前移"), _button("MoveLater", "本步后移")
        step_controls = QHBoxLayout()
        for control in (add, remove, earlier, later):
            step_controls.addWidget(control)
        step_controls.addStretch()
        layout.addLayout(step_controls)
    elif managed:
        dialog.setObjectName(_PREFIX + "HandoffDialog")
        layout.addWidget(_text(_PREFIX + "Intro",
                               "外部试算（只读参数）：核对以下实际 ID、原值、末值及失效工序。"
                               "只有本机此处明确确认才会编辑；不会存盘或重算。修改参数须取消后重新核对。\n"
                               f"工作区：{managed_ticket.handoff.workspace_key}\n"
                               f"工程：{initial['document_id']} · 票据：{managed_ticket.id}\n"
                               f"原指令摘要：{managed_ticket.handoff.intent_hash}"))
    else:
        dialog.setObjectName(_PREFIX + "R12Dialog")
        additions = "、".join(f"#{n}" for n in original_ordinals)
        layout.addWidget(_text(_PREFIX + "Intro", f"R12 原序 {additions}：只新增角色，不覆盖或清除。"
                               "在下方核对实际前后和将过期的工序或方案。修改提议请关闭后重新核对 R12。"))
    review = EditReview()
    layout.addWidget(review, 1)
    history_hint = _text(_PREFIX + "History")
    layout.addWidget(history_hint)
    error = FeedbackLabel(layout)
    confirm, cancel = _button("Confirm", "明确确认并执行整批编辑"), _button("Cancel", "取消")
    confirm.setEnabled(False)
    buttons = QDialogButtonBox()
    if ordinary:
        prepare = _button("Prepare", "预览整批编辑")
        buttons.addButton(prepare, QDialogButtonBox.ButtonRole.ActionRole)
    buttons.addButton(confirm, QDialogButtonBox.ButtonRole.ActionRole)
    buttons.addButton(cancel, QDialogButtonBox.ButtonRole.RejectRole)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    timer = QTimer(dialog, objectName=_PREFIX + "Watch")
    timer.setInterval(_WATCH_MS)

    def owned():
        return isValid(window) and isValid(dialog) and window._operation_form is dialog

    def active():
        return (owned() and window._form_is_current(dialog) and window.isVisible() and dialog.isVisible()
                and not window.isMinimized() and not dialog.isMinimized())

    def update_history():
        if not owned():
            return
        history = commands.document.history_status
        label = (f"当前历史：可撤销 {history['undo_steps']} 步 · 可重做 {history['redo_steps']} 步"
                 f" · {'未保存' if history['dirty'] else '已保存状态'}")
        if review.snapshot is not None:
            if review.snapshot["changed"]:
                label += "；确认后整批新增 1 步撤销"
                if history["redo_steps"]:
                    label += "，替换现有重做分支"
            else:
                label += "；确认后新增 0 步，保留现有重做"
        history_hint.setText(label)

    def discard(snapshot):
        if snapshot is not None:
            commands._dismiss_edit_transaction_preview(*key(snapshot))

    def update_controls():
        if not ordinary:
            return
        current = window._operation_context == window._context_stamp() and in_flight is None
        index = tabs.currentIndex()
        add.setEnabled(current and tabs.count() < MAX_STEPS)
        remove.setEnabled(current and tabs.count() > 1)
        earlier.setEnabled(current and index > 0)
        later.setEnabled(current and 0 <= index < tabs.count() - 1)
        prepare.setEnabled(current and tabs.count() > 0 and all(tabs.widget(i).ready() for i in range(tabs.count())))

    def invalidate(*_):
        nonlocal generation
        generation += 1
        discard(review.snapshot if isValid(review) else None)
        discard(in_flight)
        if owned():
            timer.stop()
            review.clear()
            confirm.setEnabled(False)
            error.clear()
            update_controls()
            update_history()

    def poll():
        if owned() and review.snapshot is not None and (
                (active() and not is_current(review.snapshot)) or (managed and not window._bridge_ready)):
            invalidate()
            error.setText("此编辑预览已过期、被替换或使用，请重新预览。" if ordinary else
                          "此外部试算已失效，请关闭并重新核对。" if managed else
                          "此编辑预览已过期、被替换或使用，请关闭后重新核对 R12。")

    def present(snapshot, stamp):
        if active() and generation == stamp and is_current(snapshot):
            review.show_snapshot(snapshot)
            if active() and generation == stamp and is_current(snapshot):
                confirm.setEnabled(True)
                update_history()
                timer.start()
                return True
        discard(snapshot)
        if owned() and (review.snapshot is snapshot or review.snapshot is None):
            review.clear()
            update_history()
        return False

    def changed(step):
        if owned() and tabs.indexOf(step) != -1:
            invalidate()

    def load_selection(step):
        if in_flight is None and active() and tabs.indexOf(step) != -1:
            invalidate()
            ids = commands.document.selection
            if not ids:
                error.setText("当前选区为空；请先在画布选择，或明确填写对象 ID。")
                return
            if len(ids) > MAX_STEP_TARGETS:
                error.setText(f"当前选区多于每步 {MAX_STEP_TARGETS} 个对象；未填入不完整的 ID。")
                return
            step.ids.setPlainText("\n".join(ids))

    def reindex():
        for index in range(tabs.count()):
            tabs.setTabText(index, f"步骤 {index + 1}")
        invalidate()

    def append_step():
        step = StepForm(load_selection, changed)
        index = tabs.addTab(step, "")
        tabs.setCurrentIndex(index)
        reindex()

    def add_step():
        if active() and in_flight is None and tabs.count() < MAX_STEPS:
            append_step()

    def remove_step():
        if active() and in_flight is None and tabs.count() > 1:
            index = tabs.currentIndex()
            step = tabs.widget(index)
            tabs.removeTab(index)
            step.deleteLater()
            reindex()

    def reorder(delta):
        if not active() or in_flight is not None:
            return
        index = tabs.currentIndex()
        if 0 <= index + delta < tabs.count():
            tabs.tabBar().moveTab(index, index + delta)

    def indicate(issue, stage):
        stamp, context = generation, window._operation_context
        locator = None
        if ordinary and stage == "edit":
            # Select a known step only, or the exact local widget identified by
            # the numeric reader. Do not hunt through arbitrary widget text.
            number = feedback(issue, stage).step
            if number is not None and number <= tabs.count():
                step = tabs.widget(number - 1)
                target = issue.widget if isinstance(issue, FieldProblem) else None
                def locate():
                    if tabs.indexOf(step) != -1:
                        tabs.setCurrentWidget(step)
                        if target is not None:
                            focus_field(target)
                locator = locate
        error.present(issue, stage, lambda: current_form(window, dialog)
                      and generation == stamp and window._operation_context == context,
                      locator=locator)

    def preview():
        if not active() or not prepare.isEnabled() or in_flight is not None:
            return
        invalidate()
        stamp = generation
        try:
            steps = [tabs.widget(i).specification(i) for i in range(tabs.count())]
            snapshot = commands.preview_edit_transaction(steps, **commands.guard())
        except WorkbenchError as issue:
            if active() and generation == stamp:
                indicate(issue, "edit")
            return
        present(snapshot, stamp)

    def apply():
        nonlocal in_flight
        if not active() or not confirm.isEnabled() or in_flight is not None or review.snapshot is None:
            return
        poll()
        if review.snapshot is None:
            return
        in_flight = pending = review.snapshot
        stamp = generation
        timer.stop()
        review.clear()
        confirm.setEnabled(False)
        update_controls()
        update_history()
        try:
            if managed:
                answer = commands._confirm_managed_edit_handoff(managed_ticket, window.workspace)
            else:
                answer = commands.confirm_edit_transaction(*key(pending), pending["document_id"], pending["revision"],
                                                           pending["selection_epoch"], confirmed=True)
        except WorkbenchError as issue:
            discard(pending)
            if active() and generation == stamp:
                indicate(issue, "confirm")
            return
        finally:
            in_flight = None
            if owned():
                update_controls()
        if owned():
            notice = (f"已执行整批编辑 · 改 {len(answer['affected_entity_ids'])} 个对象 · "
                      f"新过期 {len(answer['newly_stale_operations'])} 道工序{_plan_count(answer)} · 未重算刀路"
                      if answer["changed"] else "整批无净变化，未新增撤销记录。")
            window.status.setText(notice)
            dialog.accept()

    dialog._repair_reset = invalidate
    watcher = _FormVisibility(dialog, window, invalidate)

    history_connected = False

    def detach(_):
        nonlocal history_connected
        if isValid(window):
            window.removeEventFilter(watcher)
            if history_connected:
                window._document_refreshed.disconnect(update_history)
        history_connected = False
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    window._document_refreshed.connect(update_history)
    history_connected = True
    dialog.finished.connect(detach)
    update_history()
    confirm.clicked.connect(apply)
    timer.timeout.connect(poll)
    if ordinary:
        tabs.tabBar().tabMoved.connect(lambda *_: reindex())
        tabs.currentChanged.connect(lambda *_: update_controls())
        add.clicked.connect(add_step)
        remove.clicked.connect(remove_step)
        earlier.clicked.connect(lambda: reorder(-1))
        later.clicked.connect(lambda: reorder(1))
        prepare.clicked.connect(preview)
        append_step()
        dialog.show()
        return True
    stamp = generation
    dialog.show()
    accepted = present(initial, stamp)
    if not accepted and owned():
        dialog.reject()
        window.status.setText("此外部试算已失效，请重新核对。" if managed else
                              "此编辑预览已失效，请重新核对 R12。")
    return accepted
