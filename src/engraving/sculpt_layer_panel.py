"""Sculpt layer tools; switching the visible layer is not a document edit."""
from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QLabel,QLineEdit,QProgressDialog,QPushButton,QVBoxLayout)
from .document import WorkbenchError
from .sculpt_layers import F

ACTIONS={"initialize":"从网格创建雕塑副本","configure":"设置保护规则","mark_color":"给允许区标色",
         "set_sample":"指定单点设计高度","solidify":"固化允许区","liquefy":"流化允许区","erase_flow":"清除允许区流动量"}
LAYER_NAMES={"solid":"固化层","flow":"流动层","composite":"复合层"}


def _combo(values):
    box=QComboBox()
    for key,label in values.items():box.addItem(label,key)
    return box


def _numbers(widget,fn):
    s=widget.text().strip()
    return [fn(x.strip()) for x in s.replace("，",",").split(",")] if s else None


def image(grid,model,layer):
    """Nearest-sample design view; top is +Y, muted blue denotes protected sampling positions."""
    data=model.bytes_for(layer);vals=[v for (v,) in F.iter_unpack(data)]
    lo,hi=min(vals),max(vals)
    w,h=min(grid.nx,120),min(grid.ny,100)
    im=QImage(w,h,QImage.Format.Format_RGB32)
    for y in range(h):
        row=round((h-1-y)*(grid.ny-1)/max(1,h-1))
        for x in range(w):
            col=round(x*(grid.nx-1)/max(1,w-1));i=row*grid.nx+col
            gray=125 if hi==lo else int(30+190*(vals[i]-lo)/(hi-lo))
            q=QColor(gray,gray,gray) if model.policy.allows(grid,model.labels,i) else QColor(gray//2,gray//2,min(255,gray+35))
            im.setPixelColor(x,y,q)
    return QPixmap.fromImage(im).scaled(300,200,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.FastTransformation)


def _review_text(o):
    a=o["after"];p=a["policy"]
    if o["mode"]=="handoff":
        from .sculpt_handoff_panel import summary
        return summary(o)
    if o["mode"]=="effect":
        from .sculpt_effect_panel import NAMES
        channel = "只改原始色样，高度不变" if o["changed_channel"]=="raw_swatch" else "只改流动高度，色样不变"
        return (f"{NAMES[o['effect_mode']]} · {a['grid_id']} · {channel}。\n"
                f"参数 {o['parameters']}；改变 {o['changed_points']} 点，列行范围 {o['changed_cells_xy']}；"
                f"最大高度变化 {o['max_height_change_mm']:g} mm。")
    if o["mode"]=="deform":
        from .sculpt_deform_panel import NAMES
        return (f"{NAMES[o['deform_mode']]} · {a['grid_id']}；参数 {o['parameters']}。\n"
                f"覆盖 {o['covered_points']}；改变 {o['changed_points']}；列行范围 {o['changed_cells_xy']}；"
                f"最大高度变化 {o['max_change_mm']:g} mm。因边界或保护无法插值而保留 {o.get('skipped_source_stencils',0)} 点。\n"
                f"框 {p['box']} · 颜色 {p['color_mode']} {p['color']} · 升降 {p['height_mode']}；青色为实际改变位置。")
    if o["mode"]=="brush":
        label={"raise":"增高","lower":"降低","smooth":"平滑"}[o["brush_mode"]]
        return (f"一笔{label} · 模型 {a['grid_id']}；{len(o['path_xy_mm'])} 个轨迹点。\n"
                f"半径 {o['radius_mm']:g} mm；强度 {o['strength']:g}；请求高度 {o['height_mm']} mm。\n"
                f"包络内 {o['covered_points']} 个采样，实际改变 {o['changed_points']} 个；"
                f"列行范围 {o['changed_cells_xy']}；最大变化 {o['max_change_mm']:g} mm。\n"
                f"保护框 {p['box']}；颜色 {p['color_mode']} {p['color']}；升降 {p['height_mode']}。"
                "橙色为笔迹；青色为实际改变采样；复核后整笔可撤销。")
    return (f"{ACTIONS[o['mode']]}；模型 {a['grid_id']}；来源 {a['source_id']}\n"
            f"操作范围：{p['box'] or '全模型'}；颜色 {p['color_mode']} {p['color']}；升降 {p['height_mode']}\n"
            f"允许 {a['allowed_points']}/{a['total_points']} 个采样；实际变化 {o['changed_points']} 个。"
            f"复合高度范围 {a['composite_range_mm']} mm。\n"
            +(f"行列 {o['cell']}；{o['target_layer']} → {o['requested_height_mm']} mm。" if o['cell'] is not None else "")
            +(f"写入色样 {o['assigned_swatch']}。" if o['assigned_swatch'] is not None else "")
            +"灰度显示相对高度；蓝色为保护区。")


def open_sculpt(w,*,review=False):
    c=w.commands;guard=c.guard();d=c.document.drawing
    form=w._command_form("复核雕塑分层候选" if review else "雕塑分层与保护")
    if not form:return
    dlg,layout,rows=form
    detail=QLabel();detail.setWordWrap(True);detail.setTextFormat(Qt.TextFormat.PlainText)
    # Bind cancellation to the candidate seen when the review opens. A later
    # reply must not replace what this dialog approves, or be cancelled by it.
    pic=QLabel()
    from PySide6.QtWidgets import QPlainTextEdit
    section_table=QPlainTextEdit();section_table.setReadOnly(True);section_table.setMaximumHeight(130)
    section_table.hide()
    section_table.setProperty("refreshesPreview",True)
    review_key=c._sculpt_ticket.key if review and c._sculpt_ticket is not None else None
    key=review_key
    def clear(*_):
        nonlocal key
        if key is not None:c._drop_sculpt(key)
        key=None
        if getattr(dlg,"_preview_confirm",None) is not None:dlg._preview_confirm.setEnabled(False)
        detail.clear();pic.clear()
        section_table.clear();section_table.hide()
    if not review:
        op=_combo(ACTIONS);grid=QComboBox()
        limit=QLineEdit();limit.setPlaceholderText("留空为全模型，或 x最小,y最小,x最大,y最大 (mm)")
        ref=QComboBox();ref.addItem("不用对象包围盒",None)
        visible={a.name.casefold() for a in d.layers if a.visible}
        pick_ids={e.id for e in d.entities if e.layer.casefold() in visible}
        for e in d.entities:
            if e.id in pick_ids:ref.addItem(e.id,e.id)
        pick=QPushButton("在画布拾取工作框对象…")
        def picked(k):
            index=ref.findData(k)
            if index>0:
                limit.clear();ref.setCurrentIndex(index)
        def pick_box():
            clear()
            w._start_form_pick(dlg,guard,"拾取二维对象以采用其包围盒（Esc 取消）",picked,
                               reference_ids=pick_ids,mouse_cancel=True)
        pick.clicked.connect(pick_box)
        cm=_combo({"off":"不限制","inside":"当前色内","outside":"当前色外"})
        hm=_combo({"both":"升降不限","raise":"仅升高","lower":"仅降低"})
        color=QLineEdit();color.setPlaceholderText("三个原始色样字节，例如 1,2,3")
        cell=QLineEdit();cell.setPlaceholderText("行,列（从 0 开始）")
        z=QLineEdit();z.setPlaceholderText("设计采样毫米，不是机床 Z")
        target=_combo({"composite":"复合高度","flow":"流动量"})
        for k,v in (("操作",op),("网格 / 模型",grid),("设计 XY 工作框",limit),("从二维对象取框",ref),("",pick),
                    ("颜色模板",cm),("当前色样 / 标记色",color),("高度限制",hm),("单点行列",cell),("写入层",target),("高度 mm",z)):
            rows.addRow(k,v)
        def state(*_):
            clear()
            mode=op.currentData();cfg=mode=="configure";sample=mode=="set_sample"
            for widget,on in ((limit,cfg),(ref,cfg),(pick,cfg and bool(pick_ids)),(cm,cfg),(hm,cfg),(color,mode=="mark_color" or cfg and cm.currentData()!="off"),
                              (cell,sample),(target,sample),(z,sample)):
                widget.setEnabled(on)
        def change(*_):
            grid.clear();ids={r.grid_id for r in d.sculpt_layers}
            for g in d.height_grids:
                if (g.id in ids)!=(op.currentData()=="initialize"):grid.addItem(g.name+" · "+g.id,g.id)
            state()
        for cb in (grid,ref,hm,target):cb.currentIndexChanged.connect(clear)
        for line in (limit,color,cell,z):line.textChanged.connect(clear)
        op.currentIndexChanged.connect(change);cm.currentIndexChanged.connect(state);change()
    rows.addRow(detail);rows.addRow(pic);rows.addRow(section_table)
    def prepare():
        nonlocal key
        if review:
            if review_key is None:raise ValueError("打开时没有待复核候选；请重开复核。")
            r=c._review_sculpt(review_key)
        else:
            mode=op.currentData();args={}
            if mode=="configure":
                args=dict(box=_numbers(limit,float),range_entity_id=ref.currentData(),color_mode=cm.currentData(),
                          color=_numbers(color,int) if cm.currentData()!="off" else None,height_mode=hm.currentData())
            elif mode=="mark_color":args=dict(swatch=_numbers(color,int))
            elif mode=="set_sample":args=dict(cell=_numbers(cell,int),height_mm=float(z.text()),target=target.currentData())
            source = next((g for g in d.height_grids if g.id == grid.currentData()), None)
            if mode == "initialize" and source is not None and source.count > 65536:
                bar = QProgressDialog("正在建立雕塑副本…", "取消", 0, source.count, dlg)
                bar.setWindowModality(Qt.WindowModality.WindowModal)
                bar.setAutoReset(False)
                bar.setMinimumDuration(0)
                epoch = w._form_preview_epoch
                def progress(done, total):
                    # A modal setValue can process incoming desk/IPC events.
                    bar.setValue(done)
                    if bar.wasCanceled() or w._form_preview_epoch != epoch or not w._form_is_current(dlg):
                        raise ValueError("已停止创建副本，未修改工程。")
                try:
                    bar.show()
                    r = c._layer_preview(mode, source.id, progress=progress, **guard)
                finally:
                    bar.hide()
                    bar.deleteLater()
            else:
                r=c.preview_sculpt_layers(mode,grid.currentData(),**args,**guard)
        key=r["sculpt_preview_id"];detail.setText(_review_text(r))
        q=c._sculpt_ticket.candidate;g=next(g for g in q.height_grids if g.id==r["result_id"])
        model=next(m for m in q.sculpt_layers if m.grid_id==g.id)
        section_table.clear();section_table.hide()
        if r["mode"]=="handoff":
            from .sculpt_handoff_panel import detail as section_detail
            from .sculpt_brush_panel import brush_pixmap
            base=next(x for x in c._sculpt_ticket.base.height_grids if x.id==g.id)
            pic.setPixmap(brush_pixmap(g,model,base))
            section_table.setPlainText(section_detail(r));section_table.show()
        elif r["mode"]=="effect":
            from .sculpt_effect_panel import difference_image
            base=c._sculpt_ticket.base
            previous=next(z for z in base.sculpt_layers if z.grid_id==g.id)
            pic.setPixmap(difference_image(g,previous,model,r["changed_channel"]))
        elif r["mode"] in ("brush","deform"):
            from .sculpt_brush_panel import brush_pixmap
            old=next(x for x in c._sculpt_ticket.base.height_grids if x.id==g.id)
            pic.setPixmap(brush_pixmap(g,model,old,r.get("path_xy_mm",())))
        else:
            pic.setPixmap(image(g,model,"composite"))
        return {"preview":[],"preview_status":"仅为设计模型候选；原始网格保留。"}
    def confirm():
        c._commit_sculpt(key)
        return {"notice":"已确认分层修改，可一步撤销。"}
    w._command_buttons(dlg,layout,confirm,preview=prepare,preview_required=True,guard=guard)
    dlg.finished.connect(clear);dlg.open();return dlg


class Inspection(QDialog):
    def __init__(self,w):
        super().__init__(w);self.c=w.commands;self.doc=self.c.document;self.rev=self.doc.revision
        self.setWindowTitle("查看雕塑分层");self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box=QVBoxLayout(self);self.grid=QComboBox();self.layer=_combo(LAYER_NAMES)
        self.layer.setCurrentIndex(2)
        self.grid.addItems([r.grid_id for r in self.doc.drawing.sculpt_layers]);self.info=QLabel();self.picture=QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText);self.info.setWordWrap(True)
        for v in (self.grid,self.layer,self.info,self.picture):box.addWidget(v)
        self.grid.currentIndexChanged.connect(self.refresh);self.layer.currentIndexChanged.connect(self.refresh)
        self.conn=w._document_refreshed.connect(self.refresh);self.finished.connect(self.detach)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Close,self)
        buttons.rejected.connect(self.reject);box.addWidget(buttons);self.refresh()

    @Slot(int)
    def detach(self,_):
        conn,self.conn=self.conn,None
        if conn is not None:QObject.disconnect(conn)

    @Slot()
    def refresh(self):
        self.picture.clear()
        if self.c.document is not self.doc or self.doc.revision!=self.rev:
            self.info.setText("工程已改变，请重开检查。");return
        if not self.grid.count():self.info.setText("工程没有雕塑模型。");return
        k=self.grid.currentText();which=self.layer.currentData();d=self.doc.drawing
        try:
            info=self.c.inspect_sculpt_layers(self.doc.id,k,layer=which,limit=1)
            g=next(g for g in d.height_grids if g.id==k);r=next(r for r in d.sculpt_layers if r.grid_id==k)
            buf=r.bytes_for(which);lo=min(v for (v,) in F.iter_unpack(buf));hi=max(v for (v,) in F.iter_unpack(buf))
            self.info.setText(f"{LAYER_NAMES[which]}：{lo:g} 至 {hi:g} mm；{info['allowed_points']}/{g.count} 点可修改。"
                              f"原件状态：{info['source_state']}。切换图层不会修改工程。")
            self.picture.setPixmap(image(g,r,which))
        except (ValueError,WorkbenchError) as exc:self.info.setText(str(exc))


def open_inspection(w):
    dlg=Inspection(w);dlg.open();return dlg
