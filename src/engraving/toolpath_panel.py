"""Desktop read-only summary of the shared offline path object."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit

from .cam_operation_panel import operation_mode_text, operation_status_text
from .document import WorkbenchError

MENU_TITLE = "查看统一离线刀路…"


def open_toolpath_panel(window):
    commands = window.commands
    guard = commands.guard()
    stored = commands.cam_list(guard["document_id"])["operations"]
    if not stored:
        window.status.setText("请先保存工序并声明毛坯、刀具和坐标。")
        return
    widgets = window._command_form("统一离线刀路模型")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(690, 490)
    label = QLabel("勾选已保存的工序，按现有工序顺序只读核对；不会连接独立工序，也不会发往机器。")
    label.setWordWrap(True)
    form.addRow(label)
    choices = QListWidget(objectName="toolpathOperationChoices")
    for i, row in enumerate(stored, 1):
        op = row["operation_id"]
        item = QListWidgetItem(f"{i} · {operation_mode_text(row)} · {op} · {operation_status_text(row)}")
        item.setToolTip(op)
        item.setData(Qt.ItemDataRole.UserRole, op)
        item.setCheckState(Qt.CheckState.Unchecked)
        choices.addItem(item)
    layout.addWidget(choices)
    report = QPlainTextEdit(objectName="toolpathSummary")
    report.setReadOnly(True)
    layout.addWidget(report)
    choices.itemChanged.connect(lambda *_: report.clear())
    dialog._repair_reset = report.clear
    dialog.preview_hidden.connect(report.clear)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    review = buttons.addButton("查看摘要", QDialogButtonBox.ButtonRole.ActionRole)
    review.setObjectName("toolpathReview")
    review.setAutoDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def run():
        if not window._form_is_current(dialog) or dialog.isHidden():
            return
        selected = [choices.item(i).data(Qt.ItemDataRole.UserRole) for i in range(choices.count())
                    if choices.item(i).checkState() == Qt.CheckState.Checked]
        try:
            result = commands.inspect_toolpath_model(selected, **guard)
        except WorkbenchError as error:
            report.setPlainText(f"{error.code}：{error}")
            return
        if not window._form_is_current(dialog):
            return
        lines = [
            f"离线模型 v{result['schema_version']} · 毫米 · {result['operation_count']} 道工序",
            "工序彼此独立，不表示机床可以执行。",
        ]
        for row in result["operations"]:
            tool, frame = row["tool"], row["frame"]
            lines.append(f"{row['operation_id']} · 刀具 {tool['tool_id']} · {frame['frame_id']}"
                         f" · {row['step_count']} 个动作（{row['arc_count']} 段真圆弧）")
            limits = "    ".join(f"{axis} {lo:.3f} ～ {hi:.3f}" for axis, lo, hi in
                                 zip("XYZ", row["min_mm"], row["max_mm"], strict=True))
            lines.append(f"工件范围 (mm)    {limits}")
            lines.append(f"直线 {row['line_count']} 段    运动长度 {row['length_mm']:.3f} mm")
        report.setPlainText("\n".join(lines))

    review.clicked.connect(run)
    dialog.open()
