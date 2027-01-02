"""Mouse operation tree: group displays never mask the actual saved operation order."""
from itertools import groupby
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QTreeWidget, QTreeWidgetItem)


def move_step(order, chosen, upward):
    """Stable one-position movement of selected runs without crossing selected siblings."""
    rows = list(order) if upward else list(reversed(order))
    for i in range(1,len(rows)):
        if rows[i] in chosen and rows[i-1] not in chosen:
            rows[i-1],rows[i] = rows[i],rows[i-1]
    return rows if upward else rows[::-1]


def open_process_tree(w, *, review=False):
    c = w.commands
    external = c._tree_ticket[3] if review and c._tree_ticket else None
    bundle = w._command_form("复核工艺树候选" if review else "工艺树")
    if not bundle:
        return
    guard = c.guard()
    dlg,layout,form = bundle
    area = dlg.screen().availableGeometry()
    dlg.resize(min(760,area.width()),min(670,area.height()))
    note = QLabel("工序序号才是真实顺序；组名只作标记。停用不删除。重算只用绑定的源，不采用上次结果。")
    note.setWordWrap(True); form.addRow(note)
    rows = c.read_process_tree(**guard)["operations"]
    order = [row["operation_id"] for row in rows]
    tree = QTreeWidget()
    tree.setObjectName("process_tree"); tree.setHeaderLabels(["工序 / 组（按序）","状态","来源","过期原因"])
    tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    state = dict(current="当前", stale="已过期", disabled="停用", unknown="依赖未记录")
    role = Qt.ItemDataRole.UserRole
    for group,run in groupby(rows,key=lambda x:x["group"]):
        section = QTreeWidgetItem(tree,[group or "未分组"])
        keys = []
        for r in run:
            k = r["operation_id"]; keys.append(k)
            label = str(r["order"])+". "+r["kind"]+" · "+k[:8]
            child = QTreeWidgetItem(section,[label,state[r["state"]],", ".join(r["source_ids"]),", ".join(r["reasons"])])
            child.setData(0,role,[k]);child.setToolTip(0,k)
        section.setData(0,role,keys);section.setExpanded(True)
    form.addRow(tree)
    token = None
    if not review:
        create = QPushButton("从画布所选轮廓新建二维工序…")
        create.setAutoDefault(False);create.setEnabled(bool(c.document.selection))
        def new_planar():
            dlg.reject()
            w.open_cam_preview()
        create.clicked.connect(new_planar);form.addRow(create)
        action = QComboBox()
        action.setObjectName("tree_action")
        for name,k in (("选择操作",None),("设组名","group"),("取消分组","ungroup"),("上移","up"),
                       ("下移","down"),("启用","enable"),("停用","disable"),("仅重算一个原工序","refresh")):
            action.addItem(name,k)
        form.addRow("操作",action)
        name = QLineEdit();name.setObjectName("tree_group");form.addRow("组名",name)

        def proposal():
            picked = {k for item in tree.selectedItems() for k in (item.data(0,role) or [])}
            ids = [k for k in order if k in picked]
            if not ids:
                raise ValueError("请在树中点选工序或一段分组。")
            verb = action.currentData()
            if verb in ("group","ungroup"):
                spec = dict(action="group",ids=ids,group=name.text() if verb=="group" else None)
            elif verb in ("up","down"):
                spec = dict(action="order",ids=move_step(order,picked,verb=="up"))
            elif verb in ("enable","disable"):
                spec = dict(action="enable",ids=ids,enabled=verb=="enable")
            elif verb == "refresh" and len(ids) == 1:
                spec = dict(action="refresh",operation_id=ids[0])
            else:
                raise ValueError("请指定操作。重算时只选一道已启用工序。")
            return c.preview_process_tree(spec,**guard)

    detail = QPlainTextEdit();detail.setReadOnly(True)
    detail.setObjectName("tree_change");detail.setProperty("refreshesPreview",True)
    form.addRow("确认前核对",detail)
    def reset():
        nonlocal token
        if not review and token:
            c._drop_tree(token)
        token = None;detail.clear()
    def show():
        nonlocal token
        result = c._review_tree(external) if review else proposal()
        token = result["tree_preview_id"]
        detail.setPlainText(json.dumps({k:v for k,v in result.items() if k!="tree_preview_id"},
                                       ensure_ascii=False,indent=2))
        return {"preview":[],"notice":"仅修改离线工程；不会执行或导出。"}
    def commit():
        c._commit_tree(token)
        return {"notice":"工艺树已复核。请保存工程。"}
    def close(*_):
        for key in (token,external):
            if key:
                c._drop_tree(key)
    dlg.finished.connect(close)
    dlg._repair_reset=reset
    w._command_buttons(dlg,layout,commit,preview=show,preview_required=True,guard=guard,preserve_detail=True)
    tree.itemSelectionChanged.connect(lambda: w._clear_form_preview(dlg))
    dlg.open()
    return dlg
