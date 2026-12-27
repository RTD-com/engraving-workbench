"""Read-only presentation for A-101. No row is an executable action."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QSplitter,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)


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
    caption = QLabel("这是当前工程的入口快照。选择一行查看详情，不会执行命令；工具登记不代表客户端已连接。")
    caption.setWordWrap(True)
    layout.addWidget(caption)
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
    controls.rejected.connect(dialog.reject)
    layout.addWidget(controls)

    role = Qt.ItemDataRole.UserRole
    def display(item, previous):
        detail.setPlainText((item.data(0, role) or "") if item is not None else "")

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

    tree.currentItemChanged.connect(display)
    refresh.clicked.connect(fill)
    fill()
    dialog.show()
