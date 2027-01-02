"""A413 mouse/keyboard path-edit intentions. Final confirmation stays on the desktop."""
import json
from PySide6.QtWidgets import (QComboBox,QLabel,QLineEdit,QListWidget,QPlainTextEdit,
                               QPushButton,QHBoxLayout,QCheckBox,QSpinBox)
from .document import WorkbenchError


def open_path_edit(w, *, review=False):
    c=w.commands
    external=c._path_edit_ticket[3] if review and c._path_edit_ticket else None
    bundle=w._command_form("复核路径编辑候选" if review else "路径编辑与模板")
    if not bundle: return
    dlg,layout,form=bundle; guard=c.guard()
    caps=dlg.screen().availableGeometry()
    dlg.resize(min(850,caps.width()),min(790,caps.height()))
    form.addRow(QLabel("只编辑独立试算后的离线切段。不会生成抬刀、连接、切削授权或机器文件。"))
    token=None; loaded=None
    if not review:
        catalog=c.path_edit_catalog(**guard)
        action=QComboBox(); action.setObjectName("path_edit_action")
        for title,id_ in (("保存新模板","template"),("应用 / 替换编辑","apply"),
                          ("明确重绑过期修改","rebind"),("丢弃已保存的人工编辑","discard")):
            action.addItem(title,id_)
        form.addRow("动作",action)
        op=QComboBox();op.setObjectName("path_edit_operation")
        for row in c.read_process_tree(**guard)["operations"]:
            op.addItem(f'{row["order"]}. {row["settings"].get("mode",row["kind"])} · {row["operation_id"]}',row["operation_id"])
        for row in catalog["edits"]:
            if op.findData(row["operation"])<0: op.addItem("已移除工序 · "+row["operation"],row["operation"])
        form.addRow("来源工序",op)
        rest=QComboBox();rest.addItem("普通轮廓 / 区域",None)
        refs=sorted({r.identity for r in c.document.drawing.process_catalog if r.kind=="tool" and not r.archived}|
                    {r["rest_tool"] for r in catalog["edits"] if r["rest_tool"]})
        for k in refs: rest.addItem(k,k)
        form.addRow("或选 A411 补角刀",rest)
        template=QComboBox();template.addItem("无继承",None)
        for t in catalog["templates"]: template.addItem(t["name"],t["name"])
        form.addRow("父模板 / 使用模板",template)
        name=QLineEdit(); form.addRow("新模板名称",name)
        pieces=QSpinBox();pieces.setRange(0,32);pieces.setSpecialValueText("继承（无声明则不分段）")
        form.addRow("每切段等分",pieces)
        sort=QComboBox();sort.addItem("继承",None);sort.addItem("层内保持原路径顺序","source")
        sort.addItem("层内倒排路径，保留每段方向","reverse_paths");form.addRow("排序策略",sort)
        depth,step=QLineEdit(),QLineEdit();form.addRow("深度 mm（空白不覆盖）",depth)
        form.addRow("最大层深 mm（空白不覆盖）",step)
        load=QPushButton("读取当前设计与人工编辑");load.setAutoDefault(False);form.addRow(load)
        custom=QCheckBox("使用下列手工路径顺序（不改变分层先后）");form.addRow(custom)
        paths=QListWidget();paths.setMaximumHeight(94);form.addRow("每层路径号",paths)
        moves=QHBoxLayout()
        def move(step):
            i=paths.currentRow(); j=i+step
            if i>=0 and 0<=j<paths.count():
                item=paths.takeItem(i);paths.insertItem(j,item);paths.setCurrentRow(j)
                w._clear_form_preview(dlg)
        for title,step_ in (("提前",-1),("延后",1)):
            btn=QPushButton(title);btn.setAutoDefault(False)
            btn.clicked.connect(lambda _,n=step_:move(n));moves.addWidget(btn)
        form.addRow(moves)
        def clear_source(*_):
            nonlocal loaded
            loaded=None;paths.clear();w._clear_form_preview(dlg)
        op.currentIndexChanged.connect(clear_source);rest.currentIndexChanged.connect(clear_source)
        def fetch():
            nonlocal loaded
            w._clear_form_preview(dlg);loaded=None;paths.clear()
            try:
                r=c.read_path_edit(op.currentData(),**guard,rest_tool=rest.currentData(),limit=1)
                for p in r["layers"][0]["edited_order"]: paths.addItem(str(p))
                e=r["saved_edit"];fields=e["fields"] if e else {}
                template.setCurrentIndex(max(0,template.findData(e["template"])) if e else 0)
                sort.setCurrentIndex(max(0,sort.findData(fields.get("sort"))))
                pieces.setValue(fields.get("pieces",0))
                for widget,k in ((depth,"depth_mm"),(step,"max_stepdown_mm")):
                    widget.setText(str(fields[k]) if k in fields else "")
                if e and e["order"] and not r["conflict"]:
                    paths.clear(); paths.addItems([str(i) for i in e["order"]])
                custom.setChecked(bool(e and e["order"] and not r["conflict"]))
                loaded=r
                detail.setPlainText(("人工修改已过期。先核对新顺序，再明确重绑。\n" if r["conflict"] else "")+
                                     json.dumps({k:r[k] for k in ("scope","layers","saved_edit","count")},ensure_ascii=False,indent=2))
            except (ValueError,WorkbenchError) as exc: detail.setPlainText(str(exc))
        load.clicked.connect(fetch)
        def proposal():
            k=action.currentData()
            fields={}
            if pieces.value():fields["pieces"]=pieces.value()
            if sort.currentData() is not None:fields["sort"]=sort.currentData()
            for widget,key in ((depth,"depth_mm"),(step,"max_stepdown_mm")):
                if widget.text().strip():fields[key]=float(widget.text().strip())
            if k=="template":
                spec=dict(action=k,name=name.text(),parent=template.currentData(),fields=fields)
            else:
                target=op.currentData(); tool=rest.currentData()
                saved=next((e for e in catalog["edits"] if (e["operation"],e["rest_tool"])==(target,tool)),None)
                spec=dict(action=k,operation=target,rest_tool=tool,previous_edit=saved["edit_hash"] if saved else None)
                if k!="discard":
                    if loaded is None:raise ValueError("请先读取当前来源及人工编辑。")
                    spec.update(current_base=loaded["current_base"],template=template.currentData(),fields=fields,
                                order=[int(paths.item(i).text()) for i in range(paths.count())] if custom.isChecked() else [])
            return c.preview_path_edit(spec,**guard)
    detail=QPlainTextEdit();detail.setReadOnly(True);detail.setObjectName("path_edit_detail")
    detail.setProperty("refreshesPreview",True);form.addRow("复核内容",detail)
    def reset():
        nonlocal token
        if token and not review:c._drop_path_edit(token)
        token=None;detail.clear()
    def show():
        nonlocal token
        report=c._review_path_edit(external) if review else proposal()
        token=report["path_edit_preview_id"]
        detail.setPlainText(json.dumps({k:v for k,v in report.items() if k!="path_edit_preview_id"},ensure_ascii=False,indent=2))
        return {"preview":[],"notice":"请核对参数和来源；仅保存编辑意图，不保存轨迹。"}
    def commit():
        c._commit_path_edit(token);return {"notice":"已确认路径编辑意图，可撤销。"}
    def close(*_):
        for key in (token,external):
            if key:c._drop_path_edit(key)
    dlg.finished.connect(close);dlg._repair_reset=reset
    w._command_buttons(dlg,layout,commit,preview=show,preview_required=True,guard=guard,preserve_detail=True)
    dlg.open()
    return dlg
