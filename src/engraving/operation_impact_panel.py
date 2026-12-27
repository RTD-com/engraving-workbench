"""A-114 passive current-status review and exact-ID navigation to existing recalculation."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .document import WorkbenchError
from .help_panel import FeedbackLabel

MENU_TITLE = "工序影响复核…"
_TRANSITIONS = {
    "newly_stale": "本次新增过期", "already_stale": "原来已过期",
    "unknown_dependency": "历史依赖未知，非已核新增", "restored_current": "原来源/依赖重新匹配，未重算",
    "related_no_new_stale": "有关联，未新增过期", "unchanged": "不变",
}
_ACTIONS = {
    "enable_first": "停用：须先明确启用",
    "inspect_typed_relief": "使用已存浮雕工序的对应入口，不走二维重算",
    "repair_sources_first": "原件缺失或角色冲突，先明确修复",
    "recalculate_preview": "可另行打开原工序重算预览",
    "inspect_current": "依赖匹配，未证明已计算或可上机",
    "inspect_named_sources": "来源失效，先修复原件或重新审阅声明",
    "inspect_named_plan": "可按原声明另行复算，不是活动工序",
}
_PLAN_ROUTES = {
    "recipe_pair": "两道离线配方复核 → 工程已核方案",
    "mixed_recipe_pair": "两道离线配方复核 → 混合双岛已核方案",
    "split_convex_recipe_pair": "两道离线配方复核 → 斜凸双道已核方案",
    "capsule_contour": "查看四件长圆离线方案…",
    "convex_line_contour": "查看斜边凸闭环离线方案…",
    "rectangle_contour": "已存四线矩形：样点复核…（或既有 read_project_rectangle_contour_plan）",
    "r12_trace": "已存 R12 原序沿线声明…",
}
_PLAN_INSPECTORS = {
    "recipe_pair": "inspect_project_recipe_pair_plan",
    "mixed_recipe_pair": "inspect_project_mixed_recipe_pair_plan",
    "split_convex_recipe_pair": "inspect_project_split_convex_recipe_pair_plan",
    "capsule_contour": "inspect_project_capsule_contour_plan",
    "convex_line_contour": "inspect_project_convex_line_contour_plan",
    "rectangle_contour": "inspect_project_rectangle_contour_plan",
    "r12_trace": "inspect_project_r12_trace_plan",
}


def dependency_text(row):
    dep = {"current": "依赖匹配", "unknown": "历史依赖未知", "changed": "依赖改变"}[row["dependency_status"]]
    return ("已过期" if row["stale"] else "未报过期") + " · " + dep + (
        " · " + "、".join(row["stale_reasons"]) if row["stale_reasons"] else "")


def _plan_state_text(state):
    result = "来源已失效" if state["status"] == "stale" else "来源匹配，可明确复算"
    return f"{result} · 原件问题 {state['source_issue_count']} 项"


def _issues(state):
    details = []
    for issue in state["source_issues"]:
        serial = (f" · 原序 {issue['ordinal']}" if "ordinal" in issue else
                  f" · 边序 {issue['edge_index']}" if "edge_index" in issue else "")
        details.append(f"    {issue.get('entity_id') or '整组'}{serial} · {issue['code']}")
    if len(state["source_issues"]) < state["source_issue_count"]:
        details.append(f"    仅列前 {len(state['source_issues'])} 项；完整数量见上方。")
    return details


def staged_impact_lines(snapshot):
    """Render the very report hashed/frozen by S29/A113, not a second read or trial."""
    report = snapshot.get("operation_impact")
    if report is None:
        return []
    lines = ["全部已存活动工序影响（按工程顺序；启停独立，不重算）"]
    if not report["operations"]:
        lines.append("没有已存活动工序。")
    for row in report["operations"]:
        relation = "实际变化关联" if row["relationship"] == "related" else "与本次净编辑无关"
        lines.extend((f"  工序 {row['operation_id']} · {'启用' if row['enabled'] else '停用'} · {relation}"
                      f" · {_TRANSITIONS[row['transition']]}",
                      "    原状态：" + dependency_text(row["before"]),
                      "    拟改后：" + dependency_text(row["after"]),
                      "    下一步：" + _ACTIONS[row["next_action"]]))
    lines.append("具名离线方案（非活动工序、草稿不计；不自动复算或替换）")
    if not report["project_plans"]:
        lines.append("没有已核具名方案。")
    for row in report["project_plans"]:
        relation = "实际变化关联" if row["relationship"] == "related" else "与本次净编辑无关"
        lines.extend((f"  {row['name']} · {row['kind']} · {row['plan_id']} · {relation} · {_TRANSITIONS[row['transition']]}",
                      "    原状态：" + _plan_state_text(row["before"]),
                      *_issues(row["before"]), "    拟改后：" + _plan_state_text(row["after"]),
                      *_issues(row["after"]), "    下一步：" + _ACTIONS[row["next_action"]]))
    lines.append("当前仅是依赖影响证据：未计算刀路、未输出，也不证明设备就绪。")
    return lines


def _button(caption, name):
    result = QPushButton(caption, objectName=name)
    result.setAutoDefault(False)
    return result


class OperationImpactReview(QDialog):
    """Explicit bounded read of current status, never a history receipt."""

    def __init__(self, window):
        super().__init__(window, objectName="operationImpactReview")
        self._window = window
        self.setWindowTitle("工序影响复核（当前状态 · 只读）")
        self.setModal(False)
        self.resize(900, 570)
        self.snapshot, self.context = None, None
        self.generation = 0
        self.rows = QTableWidget(objectName="operationImpactRows")
        self.rows.setColumnCount(5)
        self.rows.setHorizontalHeaderLabels(("独立入口", "序号 / 类型", "原工序 ID", "当前状态及原因", "下一步"))
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.verticalHeader().hide()
        header = self.rows.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(3, 205)
        self.plans = QPlainTextEdit(objectName="operationImpactPlans")
        self.plans.setReadOnly(True)
        self.plans.setTabChangesFocus(True)
        self.refresh_button = _button("重新读取当前状态", "operationImpactRefresh")
        close = _button("关闭", "operationImpactClose")
        layout = QVBoxLayout(self)
        self.summary = FeedbackLabel(layout, name="operationImpactSummary", prefix="impactSummary")
        layout.addWidget(self.rows, 2)
        layout.addWidget(QLabel("具名离线方案（非活动工序，不自动试算）"))
        layout.addWidget(self.plans, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.refresh_button)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.refresh_button.clicked.connect(self.refresh)
        close.clicked.connect(self.close)
        window._document_refreshed.connect(self.context_changed)
        self.invalidate("请重新读取当前工序及具名方案。")

    def _current(self):
        return (self.context is not None and self.snapshot is not None and self.isVisible()
                and not self.isMinimized() and self._window.isVisible() and not self._window.isMinimized()
                and not self._window._switching_command and self._window._impact_context_current(self.context))

    def invalidate(self, message="工程、选区或命令已改变，请重新读取。"):
        self.generation += 1
        self.context = self.snapshot = None
        self.rows.clearContents()
        self.rows.setRowCount(0)
        self.plans.clear()
        self.summary.setText(message)

    def context_changed(self):
        if self.snapshot is not None and not self._current():
            self.invalidate()

    def hideEvent(self, event):
        self.invalidate("已关闭，需重新读取。")
        super().hideEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and hasattr(self, "rows"):
            self.invalidate("已最小化，需重新读取。")
        super().changeEvent(event)

    def refresh(self):
        w = self._window
        if not self.isVisible() or self.isMinimized() or w._switching_command:
            return
        self.invalidate("正在读取当前状态…")
        context, generation = w._impact_context(), self.generation
        doc_id, revision, epoch = context[2]
        try:
            snapshot = w.commands.read_operation_impact(doc_id, revision, epoch)
        except WorkbenchError as error:
            if generation == self.generation:
                self.invalidate()
                stamp, observed = self.generation, w._impact_context()
                self.summary.present(error, "impact", lambda: self.generation == stamp
                                     and self.isVisible() and not self.isMinimized()
                                     and w.isVisible() and w._impact_context_current(observed))
            return
        if (generation != self.generation or not self.isVisible() or self.isMinimized()
                or not w._impact_context_current(context)):
            return
        self.context, self.snapshot = context, snapshot
        self.summary.setText(f"工程 {doc_id} · 修订 {revision} · 选区代数 {epoch}\n"
                             "这里只读当前状态，不判断是哪次编辑造成，也不会计算、启用或导出。")
        self.rows.setRowCount(len(snapshot["operations"]))
        for i, row in enumerate(snapshot["operations"]):
            button = _button("打开重算", "operationImpactRecalculate")
            button.setProperty("operation_id", row["operation_id"])
            button.setEnabled(row["next_action"] == "recalculate_preview")
            button.clicked.connect(lambda checked=False, key=row["operation_id"], mark=generation:
                                   self.open_recalculate(key, mark))
            self.rows.setCellWidget(i, 0, button)
            values = (f"{i+1} · {row['kind']}", row["operation_id"],
                      ("启用" if row["enabled"] else "停用") + " · " + dependency_text(row),
                      _ACTIONS[row["next_action"]])
            for column, value in enumerate(values, 1):
                item = QTableWidgetItem(value)
                self.rows.setItem(i, column, item)
        lines = []
        for row in snapshot["project_plans"]:
            lines.extend((f"{row['name']} · {row['kind']} · {row['plan_id']}",
                          f"原记录摘要：{row['record_hash']}", _plan_state_text(row), *_issues(row),
                          "桌面：" + _PLAN_ROUTES[row["kind"]],
                          "只读 MCP：" + _PLAN_INSPECTORS[row["kind"]] + "（先核对当前记录）",
                          ""))
        self.plans.setPlainText("\n".join(lines) if lines else "没有已核具名方案。")

    def open_recalculate(self, operation_id, generation):
        if generation != self.generation:
            return
        if not self._current():
            self.invalidate()
            return
        row = next((row for row in self.snapshot["operations"] if row["operation_id"] == operation_id), None)
        if row is None or row["next_action"] != "recalculate_preview":
            return
        context = self.context
        if self._window.open_impact_recalculate(operation_id, context,
                                                view_current=lambda: generation == self.generation and self._current()):
            self.hide()


def open_operation_impact(window):
    panel = window._operation_impact_review
    if panel is None:
        panel = window._operation_impact_review = OperationImpactReview(window)
    panel.showNormal()
    panel.raise_()
    panel.refresh()
