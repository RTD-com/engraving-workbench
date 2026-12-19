"""Explicit desktop controls for the saved CAM operation's undoable state."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QListWidget, QListWidgetItem

from .document import WorkbenchError
from .relief_job import KEEP_OUT_KIND, KIND, L_KIND, ROUGH_BALL_KIND, TWO_TOOL_KIND

MENU_TITLE = "启用或停用工序…"
DIALOG_TITLE = "启用或停用工序"


def operation_mode_text(row):
    if row["kind"] == ROUGH_BALL_KIND:
        return "平底粗与球刀精离线复核"
    if row["kind"] == TWO_TOOL_KIND:
        return "浮雕双刀离线复核"
    if row["kind"] == L_KIND:
        return "L 形浮雕粗精配方"
    if row["kind"] == KEEP_OUT_KIND:
        return "矩形保留框浮雕粗精配方"
    return "浮雕粗精配方" if row["kind"] == KIND else row["parameters"]["mode"]


def operation_status_text(row):
    labels = ["已启用" if row["enabled"] else "已停用"]
    if row["stale"]:
        labels.append("已过期")
    if row["dependency_status"] == "unknown":
        labels.append("历史依赖未知")
    return " · ".join(labels)


def open_cam_operation_state(window):
    commands = window.commands
    guard = commands.guard()
    rows = commands.cam_list(guard["document_id"])["operations"]
    if not rows:
        window.status.setText("当前工程没有保存的加工工序。")
        return
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setMinimumWidth(520)
    info = QLabel("先选工序，再明确启用或停用。操作可撤销；启用不会自动重算或清除过期状态。")
    info.setWordWrap(True)
    form.addRow(info)
    choices = QListWidget(objectName="camEnabledOperations")
    for i, row in enumerate(rows, 1):
        name = f"{i}. {operation_mode_text(row)} · {row['operation_id'][:8]} · {operation_status_text(row)}"
        item = QListWidgetItem(name)
        item.setData(Qt.ItemDataRole.UserRole, row["operation_id"])
        item.setToolTip(row["operation_id"])
        choices.addItem(item)
    form.addRow("已保存工序", choices)
    error = QLabel(objectName="error")
    error.setWordWrap(True)
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    enable = buttons.addButton("启用所选工序", QDialogButtonBox.ButtonRole.ActionRole)
    disable = buttons.addButton("停用所选工序", QDialogButtonBox.ButtonRole.ActionRole)
    enable.setObjectName("camOperationEnable")
    disable.setObjectName("camOperationDisable")
    for button in (enable, disable):
        button.setAutoDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def selected(index):
        current = (window._form_is_current(dialog) and not dialog.isHidden()
                   and not dialog.isMinimized() and not window.isMinimized())
        enable.setEnabled(current and 0 <= index < len(rows) and not rows[index]["enabled"])
        disable.setEnabled(current and 0 <= index < len(rows) and rows[index]["enabled"])

    def apply(enabled):
        if (not window._form_is_current(dialog) or dialog.isHidden()
                or dialog.isMinimized() or window.isMinimized()):
            return
        item = choices.currentItem()
        if item is None:
            return
        try:
            outcome = commands.cam_set_enabled(item.data(Qt.ItemDataRole.UserRole), enabled, **guard)
        except WorkbenchError as issue:
            error.setText(f"{issue.code}：{issue}")
            return
        if not outcome["changed"]:
            return
        dialog.accept()
        window.status.setText("已启用工序，可撤销；不会自动重算。" if enabled else "已停用工序，可撤销。")

    def retire():
        enable.setEnabled(False)
        disable.setEnabled(False)

    dialog._repair_reset = retire
    choices.currentRowChanged.connect(selected)
    enable.clicked.connect(lambda: apply(True))
    disable.clicked.connect(lambda: apply(False))
    retire()
    dialog.open()
    # Qt can otherwise select the first row on delivering the initial focus.
    buttons.button(QDialogButtonBox.StandardButton.Close).setFocus()
    choices.clearSelection()
    choices.setCurrentRow(-1)
