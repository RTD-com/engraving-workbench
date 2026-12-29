"""A form for mouse, numeric or reviewed external design repair requests."""
from math import dist
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton
from .document import WorkbenchError
from .segments import segments_of


def _picker(editor, dialog, form, guard, key, label, object_name, *, project=True):
    """On-geometry mouse witnesses project to a unique analytic edge, never a chord."""
    x=editor._line(form,label+" X (mm)"); y=editor._line(form,label+" Y (mm)")
    button=QPushButton("在画布拾取"+label,objectName=object_name)
    button.setAutoDefault(False);form.addRow(button)
    w=editor.window
    def start():
        if project:
            try:
                obj,=editor.commands._entities(editor.commands.document,[key])
                parts=segments_of(obj.geometry)
            except (WorkbenchError, ValueError) as error:
                w.status.setText(str(error));return
            def candidate(p,tol):
                hits=[]
                for s in parts:
                    hit=s.at(s.closest_parameter(p))
                    if dist(p,hit)<=tol: hits.append(hit)
                return hits
            def allowed(i,p,tol):
                ok=i==key and len(candidate(p,tol))==1
                if not ok:w.status.setText("请放大并拾取指定对象上的唯一段。")
                return ok
            def done(hit):
                i,p,tol=hit
                hits=candidate(p,tol)
                if i==key and len(hits)==1:fill(hits[0])
            w._start_form_pick(dialog,guard,label+"：点指定对象上的一段，Esc 取消",done,
                               reference_ids=frozenset([key]),reference_points=True,reference_filter=allowed)
        else:
            w._start_form_pick(dialog,guard,label+"：在轮廓一侧点取，Esc 取消",fill,raw_point=True)
    def fill(p):
        x.setText(str(p[0]));y.setText(str(p[1]))
    button.clicked.connect(start)
    return lambda:(float(x.text()),float(y.text())),(x,y,button)


def open_repair(editor, *, external=False):
    w,c=editor.window,editor.commands
    ids=editor._selection(1,32)
    if not ids:return
    stamp=w._context_stamp();epoch=c.document.selection_epoch
    try:
        attached=c._pending_design_repair() if external else None
    except WorkbenchError as error:
        w.status.setText(str(error));return

    def configure(dialog,form,guard):
        dialog._close_on_context_change=True
        token=None
        info=QLabel("有序选区："+" → ".join(ids))
        info.setTextFormat(Qt.TextFormat.PlainText);info.setWordWrap(True);form.addRow(info)
        if external:
            spec=QLabel("来自外部的修整提案（未应用）\n"+attached.request_json)
            spec.setTextFormat(Qt.TextFormat.PlainText);spec.setWordWrap(True);form.addRow(spec)
        else:
            ops=[("选择操作",None)]
            if len(ids)>=2:
                ops.extend((("先边界后目标：修剪拾取的段","trim"),("先边界后目标：延伸近端","extend"),("端点拼接","join")))
            if len(ids)==2:
                ops.extend((("两直线：保留侧倒圆角","fillet"),("两直线：保留侧倒斜角","chamfer")))
            if len(ids)==1:ops.append(("设计线等距复制（保留原件）","offset"))
            mode=editor._choice(form,"方式",ops);mode.setObjectName("designRepairMode")
            pick,pw=_picker(editor,dialog,form,guard,ids[-1],"目标段或近端","repairTarget")
            first,fw=_picker(editor,dialog,form,guard,ids[0],"第一线保留侧","repairFirst")
            second,sw=_picker(editor,dialog,form,guard,ids[-1],"第二线保留侧","repairSecond")
            size=editor._line(form,"半径 / 第一边长 / 偏移距 (mm)")
            size2=editor._line(form,"第二边长 (mm)")
            tol=editor._line(form,"允许的端点间距 (mm)","0")
            trim=QCheckBox("同时裁剪两条输入线（不选则只新增过渡）")
            bridge=QCheckBox("允许实际间隙加直线")
            close=QCheckBox("允许结果闭合")
            for box in (trim,bridge,close):form.addRow(box)
            side=editor._choice(form,"相对原方向的偏移侧",[("请选择",None),("左","left"),("右","right"),
                            ("闭合轮廓内","inside"),("闭合轮廓外","outside"),("在画布指定一侧","point")])
            loc,lw=_picker(editor,dialog,form,guard,ids[0],"轮廓一侧的点","repairSide",project=False)
            joint=editor._choice(form,"偏移连接",[("尖角","miter"),("圆角","round")])
            def show(*_):
                op=mode.currentData();corner=op in ("fillet","chamfer")
                for widgets,on in ((pw,op in ("trim","extend")),(fw+sw,corner),((size,),corner or op=="offset"),
                                   ((size2,),op=="chamfer"),((trim,),corner),((tol,bridge,close),op=="join"),
                                   ((side,joint),op=="offset"),(lw,op=="offset" and side.currentData()=="point")):
                    for widget in widgets:form.setRowVisible(widget,on)
            mode.currentIndexChanged.connect(show);side.currentIndexChanged.connect(show);show()
            def request():
                op=mode.currentData()
                if op in ("trim","extend"):return dict(operation=op,pick_mm=pick())
                if op in ("fillet","chamfer"):
                    p=dict(operation=op,first_keep_mm=first(),second_keep_mm=second(),trim_inputs=trim.isChecked())
                    if op=="fillet": p["radius_mm"]=float(size.text())
                    else:p["distances_mm"]=[float(size.text()),float(size2.text())]
                    return p
                if op=="join":return dict(operation=op,tolerance_mm=float(tol.text()),allow_bridge=bridge.isChecked(),allow_close=close.isChecked())
                if op=="offset":
                    p=dict(operation=op,distance_mm=float(size.text()),side=side.currentData(),join=joint.currentData())
                    if p["side"]=="point":p["pick_mm"]=loc()
                    return p
                raise WorkbenchError("INVALID_ARGUMENT","请先选择操作。")
        def apply(preview):
            nonlocal token
            if preview:
                report=(c._pending_design_repair(attached.token).report() if external else
                        c.preview_design_repair(ids,request(),epoch,**guard))
                token=report["repair_preview_id"]
                return report
            return c._confirm_design_repair(token)
        def clear():
            nonlocal token
            if token and not external:c._drop_design_repair(token)
            token=None
        apply.clear=clear
        dialog.finished.connect(lambda *_:c._drop_design_repair(attached.token) if external else clear())
        return apply
    editor._show("接回几何修整" if external else "二维几何修整",configure,
                 preview=True,preview_required=True,expected_context=stamp)
