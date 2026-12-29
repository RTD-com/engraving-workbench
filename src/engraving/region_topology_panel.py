"""Mouse-driven review of the current selection, never a commit through MCP."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton

from .document import WorkbenchError
from .region_topology import describe, status_text


def open_form(editor, *, boolean):
    ids = editor._selection(2 if boolean else 1, 32)
    if not ids:
        return
    commands, window = editor.commands, editor.window
    stamp = window._context_stamp()
    epoch = commands.document.selection_epoch

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        listed = mode = None
        if boolean:
            mode = editor._choice(form, "运算", (("合并", "union"), ("求交", "intersection"), ("相减", "difference")))
            listed = QListWidget(objectName="regionOperands")
            for i, (name, key) in enumerate(editor._selected_options(ids)):
                item = QListWidgetItem(name, listed)
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setCheckState(Qt.CheckState.Checked if i == 0 else Qt.CheckState.Unchecked)
            form.addRow("勾选主体，其余为工具；保留所有原件", listed)
        details = QPlainTextEdit(objectName="regionTopologyReport")
        details.setReadOnly(True)
        # Updating a read-only report is not a parameter edit or an invalidated ticket.
        details.setProperty("refreshesPreview", True)
        form.addRow("边界和诊断", details)
        def operands():
            chosen = {listed.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listed.count())
                      if listed.item(i).checkState() == Qt.CheckState.Checked}
            return [k for k in ids if k in chosen]
        def report():
            extra = {"operation": mode.currentData(), "subject_ids": operands()} if boolean else {}
            r = commands.review_design_region(ids, epoch, **extra, **guard)
            if not boolean:
                details.setPlainText(describe(r))
            else:
                rows = [status_text(r), "主体：" + describe(r["subject"]), "工具：" + describe(r["tool"])]
                if r["result"] is not None:
                    rows.append("结果：" + describe(r["result"]))
                details.setPlainText("\n".join(rows))
            return r
        if not boolean:
            try:
                report()
            except WorkbenchError as error:
                details.setPlainText(str(error))
            return lambda _: {"notice": "已关闭只读区域诊断。"}
        inspect = QPushButton("只读核对（不建提案）", objectName="regionCheck")
        inspect.setAutoDefault(False)
        def check():
            try:
                report()
            except WorkbenchError as error:
                details.setPlainText(str(error))
        inspect.clicked.connect(check)
        form.addRow(inspect)
        listed.itemChanged.connect(lambda *_: details.clear())
        mode.currentIndexChanged.connect(lambda *_: details.clear())
        token = None
        def clear():
            nonlocal token
            if token:
                commands._drop_design_repair(token)
            token = None
        def action(preview):
            nonlocal token
            if not preview:
                return commands._confirm_design_repair(token)
            result = commands.preview_design_repair(ids, {"operation": "region_boolean",
                            "mode": mode.currentData(), "subject_ids": operands()}, epoch, **guard)
            token = result["repair_preview_id"]
            audited = result["region_diagnostics"]
            details.setPlainText("主体：" + describe(audited["subject"]) + "\n工具：" + describe(audited["tool"])
                                 + "\n结果：" + describe(audited["result"]))
            return result
        action.clear = clear
        dialog.finished.connect(lambda *_: clear())
        return action
    editor._show("区域布尔提案" if boolean else "二维区域诊断", configure,
                 preview=boolean, preview_required=boolean, expected_context=stamp)
