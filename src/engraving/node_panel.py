"""Native node controls; the view only selects addresses, it never mutates a path."""
from math import dist
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QPushButton

from .canvas import SNAP_PIXELS
from .document import WorkbenchError
from .geometry import Circle, DesignPoint, Ellipse
from .node_design import chain, markers


_CAPTIONS={"insert":"在出段内插入（保持段形）","move":"移动锚点","delete":"删除节点",
           "delete_chord":"删节点并将相邻曲段明确替换为直弦","separate":"分离节点","fuse":"融合端点",
           "to_line":"将出段替换为直线","to_arc":"将出段替换为有向圆弧","to_cubic":"将出段替换为显式三次曲线",
           "align_tangent":"三次柄对齐相邻直线/圆弧切向（单次，不改固定段）","handle":"移动单侧控制柄","join":"设置双三次节点连接方式"}


def _key_button(form,text,name,action):
    b=QPushButton(text,objectName=name)
    b.setAutoDefault(False)
    form.addRow(b)
    b.clicked.connect(action)
    return b


def _point_input(editor,dialog,form,guard,label):
    read=editor._point(dialog,form,guard,label,("",""))
    row=form.itemAt(form.rowCount()-1,form.ItemRole.FieldRole).widget()
    return read,row


def _load(editor,external):
    w=editor.window
    commands=editor.commands
    ids=editor._selection(1,2)
    if not ids: return
    epoch=commands.document.selection_epoch
    context=w._context_stamp()
    try:
        objects=commands._entities(commands.document,ids)
        commands._require_editable(commands.document,objects)
        geometries=[o.geometry for o in objects]
        lists=[markers(g) for g in geometries]
        dimensional=any(isinstance(g,(DesignPoint,Circle,Ellipse)) for g in geometries)
        external_ticket=commands._pending_node_edit() if external else None
    except (WorkbenchError,ValueError) as exc:
        w.status.setText(str(exc))
        return

    def configure(dialog,form,guard):
        dialog._close_on_context_change=True
        token=None
        canvas=w.canvas
        if external:
            request=external_ticket.report()
            parameters=request["parameters"]
            info=QLabel("外部提议 · "+_CAPTIONS[parameters["operation"]]+"\n"+
                        external_ticket.request_json+"\n对象（依次）："+"、".join(ids))
            info.setTextFormat(Qt.TextFormat.PlainText)
            info.setWordWrap(True)
            form.addRow(info)
        else:
            caption=QLabel("先选中对象再编修。锚点编号从 0 开始；出段沿原方向。手柄不是实体节点。")
            caption.setWordWrap(True)
            form.addRow(caption)
            mode=editor._choice(form,"操作",[("选择一项操作",None)]+[(v,k) for k,v in _CAPTIONS.items()
                                                                      if (len(ids)==1 or k=="fuse") and (not dimensional or k=="move")])
            mode.setObjectName("nodeMode")
            def node_list(entries):
                return [(f"{i} · {label} · {x:g}, {y:g} mm",i) for i,((x,y),label) in enumerate(entries)]
            node=editor._choice(form,"目标锚点",[("选择锚点",None)]+node_list(lists[0]))
            other=editor._choice(form,"另一端点",[("选择端点",None)]+node_list(lists[-1]))
            node.setObjectName("nodeIndex"); other.setObjectName("nodeOther")
            side=editor._choice(form,"控制柄侧",[("选择一侧",None),("出柄","out"),("入柄","in")])
            rel=editor._choice(form,"连接方式",[("选择连接方式",None),("尖点（解除联动）","corner"),
                                                ("平滑（保留对侧柄长）","smooth"),("对称（等长反向）","symmetric")])
            def pick(g,field,handles=False,drag=False):
                kind=mode.currentData()
                # Handles may sit outside the curve. Guides exist only for this bounded current pick.
                coords=[]
                c=chain(g) if handles else None
                for i,(a,label) in enumerate(markers(g)):
                    if not handles:
                        coords.append((i,None,a,a))
                    else:
                        if (i or c.closed) and (hs:=c.steps[i-1].handles):
                            coords.append((i,"in",a,hs[1]))
                        if i<len(c.steps) and (hs:=c.steps[i].handles):
                            coords.append((i,"out",a,hs[0]))
                def receive(p):
                    if w._context_stamp()!=context or mode.currentData()!=kind:
                        return
                    if drag:
                        p, destination = p
                    # Hit aperture is in display pixels only; never use it to fuse geometry.
                    tol=SNAP_PIXELS / abs(canvas.transform().m11())
                    hits=[(i,s) for i,s,_,xy in coords if dist(xy,p)<=tol]
                    if len(hits)!=1:
                        field.setCurrentIndex(0)
                        caption.setText("未命中唯一"+("控制柄" if handles else "锚点")+"；放大或在列表中明确选择。")
                    else:
                        i,s=hits[0]
                        field.setCurrentIndex(field.findData(i))
                        if s is not None: side.setCurrentIndex(side.findData(s))
                        if drag:
                            for widget,value in zip(pos_widget.findChildren(QLineEdit),destination,strict=True):
                                widget.setText(str(value))
                w._start_form_pick(dialog,guard,"点取方形控制柄或圆形锚点；重叠时用列表 · Esc 取消",
                                   receive,mouse_cancel=True,raw_point=True,raw_drag=drag)
                if canvas.picking:
                    canvas.node_guides=tuple((a,xy,bool(s)) for _,s,a,xy in coords)
                    canvas.viewport().update()
            pick1=_key_button(form,"在画布点选目标锚点","nodePick",lambda:pick(geometries[0],node))
            pick2=_key_button(form,"在画布点选另一端点","nodeOtherPick",lambda:pick(geometries[-1],other))
            pickh=_key_button(form,"在画布点选控制柄","nodeHandlePick",lambda:pick(geometries[0],node,True))
            drag=_key_button(form,"在画布按住并拖动锚点或手柄","nodeDrag",
                             lambda:pick(geometries[0],node,mode.currentData()=="handle",True))
            t=editor._line(form,"出段参数 t (0,1)")
            half=_key_button(form,"选择段中点 (t = 0.5)","nodeHalf",lambda:t.setText("0.5"))
            sweep=editor._line(form,"有向扫角（度，逆时针为正）")
            explicit=QCheckBox("两端不重合时，明确指定融合后坐标")
            form.addRow(explicit)
            position,pos_widget=_point_input(editor,dialog,form,guard,"目标坐标")
            out,out_widget=_point_input(editor,dialog,form,guard,"出控制点")
            inc,in_widget=_point_input(editor,dialog,form,guard,"入控制点")
            def visibility(*_):
                op=mode.currentData()
                for widget,show in ((other,op=="fuse"),(pick2,op=="fuse"),(drag,op in ("move","handle")),
                                    (explicit,op=="fuse"),(t,op=="insert"),(half,op=="insert"),
                                    (side,op in ("handle","join")),(pickh,op in ("handle","join")),
                                    (rel,op=="join"),(sweep,op=="to_arc"),(out_widget,op=="to_cubic"),
                                    (in_widget,op=="to_cubic"),(pos_widget,op in ("move","handle")
                                     or op=="fuse" and explicit.isChecked())):
                    form.setRowVisible(widget,bool(show))
            explicit.toggled.connect(visibility);mode.currentIndexChanged.connect(visibility)
            visibility()
            def spec():
                op=mode.currentData()
                req={"operation":op,"index":node.currentData()}
                if op=="fuse":
                    req["other_index"]=other.currentData()
                    if explicit.isChecked(): req["point_mm"]=position()
                if op=="insert": req["t"]=float(t.text())
                if op=="to_arc": req["sweep_deg"]=float(sweep.text())
                if op in ("move","handle"): req["point_mm"]=position()
                if op=="to_cubic": req.update(out_mm=out(),in_mm=inc())
                if op in ("join","handle"): req["side"]=side.currentData()
                if op=="join": req["mode"]=rel.currentData()
                return req
        def apply(preview):
            nonlocal token
            if preview:
                result=(commands._pending_node_edit(external_ticket.token).report() if external else
                        commands.preview_node_edit(ids,spec(),epoch,**guard))
                token=result["node_preview_id"]
                return result
            return commands._confirm_node_edit(token)
        def reset():
            nonlocal token
            if token is not None and not external:
                commands._drop_node_edit(token)
            token=None
        apply.clear=reset
        dialog.finished.connect(lambda *_:commands._drop_node_edit(external_ticket.token) if external else reset())
        return apply
    editor._show("接回节点编辑" if external else "原生节点编辑",configure,
                 preview=True,preview_required=True,expected_context=context)


def open_native(editor):
    return _load(editor,False)


def open_proposal(editor):
    return _load(editor,True)
