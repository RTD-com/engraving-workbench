"""Read-only command catalogue with search and explicit navigation to existing actions."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSplitter,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from .desktop_actions import entry_location, locate_entry


_EFFECT = {"read": "读取", "view": "视图", "preview": "试算", "selection": "更改选区",
           "document": "可写工程", "file": "可写文件", "workflow": "多阶段", "unknown": "未分类"}
_NO_MCP = {"VIEW_ONLY": "仅桌面视图", "DESKTOP_ONLY": "桌面专属",
           "LOCAL_FILE_OR_DIALOG": "文件选择或路径权限与桥接不同",
           "COMPOSITE_WORKFLOW": "分步工作流，不是一个远程命令",
           "NO_DIRECT_EQUIVALENT": "没有完整对应的单一工具",
           "MCP_BINDING_UNAVAILABLE": "登记与允许范围不一致"}


def show_catalog(window):
    old = window.findChild(QDialog, "commandCatalogDialog")
    if old is not None and not old.isHidden():
        old.raise_()
        old.activateWindow()
        return
    dialog = QDialog(window)
    dialog.setObjectName("commandCatalogDialog")
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle("命令清单（只读）")
    dialog.resize(850, 570)
    layout = QVBoxLayout(dialog)
    caption = QLabel("这是当前工程的入口快照。定位只打开实际菜单或聚焦工具栏，不执行命令；工具登记不代表客户端已连接。")
    caption.setWordWrap(True)
    layout.addWidget(caption)
    search = QLineEdit(objectName="catalogSearch")
    search.setAccessibleName("搜索命令")
    search.setPlaceholderText("搜索名称、命令 ID、入口、键位或 MCP 名称")
    layout.addWidget(search)
    panes = QSplitter(Qt.Orientation.Vertical)
    tree = QTreeWidget()
    tree.setObjectName("catalogEntries")
    tree.setHeaderLabels(["名称", "语义", "当前条件"])
    tree.setColumnWidth(0, 340)
    tree.setColumnWidth(1, 105)
    detail = QPlainTextEdit()
    detail.setReadOnly(True)
    detail.setObjectName("catalogDetails")
    panes.addWidget(tree)
    panes.addWidget(detail)
    panes.setStretchFactor(0, 2)
    panes.setStretchFactor(1, 1)
    layout.addWidget(panes, 1)
    controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    refresh = QPushButton("刷新快照")
    controls.addButton(refresh, QDialogButtonBox.ButtonRole.ActionRole)
    menu_link = QPushButton("定位菜单", objectName="catalogLocateMenu")
    bar_link = QPushButton("定位工具栏", objectName="catalogLocateToolbar")
    for button in (menu_link, bar_link):
        controls.addButton(button, QDialogButtonBox.ButtonRole.ActionRole)
    for button in controls.buttons():
        button.setAutoDefault(False)
        button.setDefault(False)
    controls.rejected.connect(dialog.reject)
    layout.addWidget(controls)

    role = Qt.ItemDataRole.UserRole
    entry_role = role.value + 1
    paths_role = role.value + 2

    def selected_entry():
        item = tree.currentItem()
        return item.data(0, entry_role) if item is not None and not item.isHidden() else None

    def display(item, previous):
        detail.setPlainText((item.data(0, role) or "") if item is not None else "")
        entry = selected_entry()
        paths = item.data(0, paths_role) if entry else None
        menu_link.setEnabled(bool(paths and paths[0]))
        bar_link.setEnabled(bool(paths and paths[1]))

    def filter_rows(*_):
        terms = search.text().casefold().split()
        for i in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(i)
            visible = False
            for j in range(group.childCount()):
                row = group.child(j)
                contents = " ".join([row.text(k) for k in range(tree.columnCount())]
                                    + [row.data(0, role) or ""]).casefold()
                match = all(term in contents for term in terms)
                row.setHidden(not match)
                visible |= match
            group.setHidden(not visible and bool(terms))
            if terms and visible:
                group.setExpanded(True)
        current = tree.currentItem()
        if current is not None and (current.isHidden() or (current.parent() and current.parent().isHidden())):
            tree.setCurrentItem(None)
            display(None, None)

    def locate(source):
        entry = selected_entry()
        # Recheck the current identity and visibility; a snapshot may be old.
        if not entry or entry_location(window, entry, source) is None:
            caption.setText("当前入口不可定位，请刷新快照或选择其他入口。")
            return
        dialog.hide()
        if locate_entry(window, entry, source):
            dialog.close()
        else:
            dialog.show()
            caption.setText("当前有其他对话框，请关闭后再定位。")

    def fill():
        data = window.command_catalog()
        tree.clear()
        detail.clear()
        desktop = QTreeWidgetItem(tree, ["桌面命令"])
        for command_id, entry_ids in data["commands"].items():
            for entry_id in entry_ids:
                row = data["desktop"][entry_id]
                condition = row["availability"]
                summary = condition["reason"] or "已满足目录所列条件（提交时仍会校验）"
                item = QTreeWidgetItem(desktop, [row["title"], _EFFECT[row["effect"]], summary])
                item.setData(0, entry_role, entry_id)
                item.setData(0, paths_role, [bool(row["menu_paths"]), bool(row["toolbar_paths"])])
                item.setData(0, role, "\n".join((
                    f"命令：{command_id}   入口：{entry_id}", "菜单：" + "；".join(row["menu_paths"]),
                    "工具栏：" + ("；".join(row["toolbar_paths"]) or "无"),
                    "快捷键：" + (", ".join(row["shortcuts"]) or "无"),
                    "参数/单位：" + ("；".join(f"{p['name']} [{p['unit']}]" for p in row["parameters"]) or "无"),
                    "业务步骤：" + (", ".join(row["business"]) or "无独立工程命令"),
                    "MCP：" + (", ".join(row["mcp"]) or _NO_MCP[row["mcp_reason"]]),
                    "Qt 入口：" + ("已启用" if row["qt_enabled"] else "已禁用"), f"业务前提：{summary}",
                )))
        ai = QTreeWidgetItem(tree, ["MCP 工具登记（不执行）"])
        for name, tool in data["mcp_tools"].items():
            item = QTreeWidgetItem(ai, [name, _EFFECT.get(tool["effect"], "未分类"),
                                        "不应公开" if tool["policy_conflict"] else
                                        "已登记" if tool["admitted"] else tool["reason"]])
            item.setData(0, role, "\n".join((
                name, tool["description"], "参数：" + "；".join(
                    f"{p['name']} ({p['unit'] or p['annotation'] or '未声明单位'}"
                    f"，{'必填' if p['required'] else '可选'})" for p in tool["parameters"]),
                "桌面对应入口：" + (", ".join(tool["desktop_entries"]) or "无直接对应"),
                "用作桌面业务步骤：" + (", ".join(tool["desktop_business_steps"]) or "无"),
            )))
        if data["problems"]:
            issues = QTreeWidgetItem(tree, ["登记诊断"])
            for p in data["problems"]:
                QTreeWidgetItem(issues, [p["code"], "", p["detail"]])
            issues.setExpanded(True)
        desktop.setExpanded(True)
        display(None, None)
        filter_rows()

    tree.currentItemChanged.connect(display)
    search.textChanged.connect(filter_rows)
    menu_link.clicked.connect(lambda: locate("menu"))
    bar_link.clicked.connect(lambda: locate("toolbar"))
    refresh.clicked.connect(fill)
    fill()
    dialog.show()
    search.setFocus()
