"""A414. All playback is local to a frozen, guarded calculation; never drives a device."""
from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFormLayout,QHBoxLayout,QLabel,
                               QLineEdit,QPushButton,QSpinBox,QTableWidget,QTableWidgetItem,QVBoxLayout,QWidget)

from . import material_frame
from .document import WorkbenchError


def pick_source(w):
    from .process_sequence_panel import open_process_sequence
    from .relief_finish_zones_panel import open_finish_zones
    d=QDialog(w);d.setWindowTitle("逐段材料与干涉：选择来源")
    d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose);d.setModal(True)
    lay=QVBoxLayout(d);lay.addWidget(QLabel("先指定工序与衔接，或指定球刀精加工参数，再点「逐段材料与干涉」。"))
    for title,func in (("工艺树：钻孔、轮廓、区域",open_process_sequence),("设计网格：球刀精加工",open_finish_zones)):
        b=QPushButton(title);lay.addWidget(b)
        def open_panel(_=False,fn=func):
            d.accept();fn(w)
        b.clicked.connect(open_panel)
    d.open()
    return d


class StockSection(QWidget):
    """A full strip in Y, not a sampled boundary. Upper/lower limits are distinct."""
    def __init__(self):
        super().__init__();self.page=None;self.row=0;self.setMinimumHeight(104)
        self.setAccessibleName("料底、确定保留材料、未确定材料及目标面的工件 XZ 分格截面")

    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.fillRect(self.rect(),QColor("#f7f8fa"))
            if not self.page:return
            f=self.page;xs=f["x_edges_mm"];floor=f["stock_bottom_z_mm"]
            width=self.width()-12;height=self.height()-18
            def x(v):return 6+width*(v-xs[0])/(xs[-1]-xs[0])
            def y(v):return 6+height*v/floor
            p.setPen(Qt.PenStyle.NoPen)
            for cell in f["cells"]:
                if cell["iy"]!=self.row:continue
                i=cell["ix"];lo,hi=cell["top_z_mm"];l=x(xs[i]);sw=x(xs[i+1])-l
                for top,bot,color in ((hi,lo,"#edcb83"),(lo,floor,"#4f7e83")):
                    p.fillRect(QRectF(l,y(top),sw,max(0,y(bot)-y(top))),QColor(color))
            pen=QPen(QColor("#852852"));pen.setStyle(Qt.PenStyle.DashLine);p.setPen(pen)
            level=round(y(f["reference_z_mm"]));p.drawLine(5,level,self.width()-5,level)
        finally:p.end()


class FrameDialog(QDialog):
    def hideEvent(self,event):
        if hasattr(self,"invalidate"):self.invalidate()
        super().hideEvent(event)

    def changeEvent(self,event):
        if event.type()==QEvent.Type.WindowStateChange and self.isMinimized() and hasattr(self,"invalidate"):
            self.invalidate()
        super().changeEvent(event)


def open_frame(w,parent,source,tool_ids):
    c=w.commands;guard=c.guard()
    d=FrameDialog(parent);d.setWindowTitle("逐段材料与干涉");d.setModal(True)
    d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose);lay=QVBoxLayout(d)
    hint=QLabel("原始矩形料；实际走完的动作数 = 帧号。仅审核理想几何。料面整格上下界不是实测表面。"
                "夹头选填，空白表示未知；填写正毫米尺寸以检查有限圆柱与夹具/名义材料。")
    hint.setWordWrap(True);lay.addWidget(hint)
    form=QFormLayout();lay.addLayout(form)
    def spin(key,high):
        q=QSpinBox();q.setObjectName(key);q.setRange(1,high);q.setValue(1);return q
    nx,ny=spin("frame_nx",48),spin("frame_ny",48);nx.setValue(8);ny.setValue(8)
    target=QLineEdit();target.setObjectName("frame_target")
    form.addRow("毛坯 X 分格",nx);form.addRow("毛坯 Y 分格",ny);form.addRow("比较平面工件 Z（mm，必填）",target)
    table=QTableWidget(len(tool_ids),4);table.setMaximumHeight(115)
    table.setHorizontalHeaderLabels(["刀具版本","夹头底至刀尖 mm","柱体高度 mm","柱体直径 mm"])
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);lay.addWidget(table)
    edits=[]
    for i,key in enumerate(tool_ids):
        table.setItem(i,0,QTableWidgetItem(key));fields=[]
        for j in range(3):
            q=QLineEdit();table.setCellWidget(i,j+1,q);fields.append(q)
        edits.append((key,fields))
    table.resizeColumnsToContents()
    action=QHBoxLayout();lay.addLayout(action)
    def button(text,key):
        q=QPushButton(text);q.setObjectName(key);q.setAutoDefault(False);action.addWidget(q);return q
    calc=button("重新计算","frame_calc");prev=button("上一步","frame_prev");nxt=button("下一步","frame_next")
    play=button("播放/暂停","frame_play");play.setCheckable(True)
    anomaly=QComboBox();anomaly.setObjectName("frame_alerts");form.addRow("定位疑点动作",anomaly)
    section=spin("frame_strip",1);column=spin("frame_column",1);form.addRow("Y 带行号",section);form.addRow("点查 X 列号",column)
    trace=button("定位格子变化","frame_trace")
    image=StockSection();lay.addWidget(image)
    legend=QLabel("青色：确定保留；黄色：未确定；空白：确定去除；虚线：所填比较面。各轴按窗口缩放。")
    lay.addWidget(legend)
    note=QLabel();note.setWordWrap(True);note.setObjectName("frame_status");lay.addWidget(note)
    info=QLabel();info.setWordWrap(True);info.setTextFormat(Qt.TextFormat.PlainText);lay.addWidget(info)
    timer=QTimer(d);timer.setInterval(500);state={}
    def pause():
        timer.stop();play.setChecked(False)
    def reset(*_):
        pause();state.clear();image.page=None;image.update();anomaly.clear();note.clear();info.clear()
        for q in (prev,nxt,play,anomaly,trace):q.setEnabled(False)
    d.invalidate=reset
    def show(index):
        try:
            f=state["render"](index)
        except (WorkbenchError,ValueError) as e:
            reset();note.setText(str(e));return
        state["cursor"]=index;image.page=f;image.row=section.value()-1;image.update()
        prev.setEnabled(index>0);nxt.setEnabled(index<f["actions"]);play.setEnabled(index<f["actions"])
        if index>=f["actions"]:pause()
        span=f["y_edges_mm"][image.row:image.row+2];v=f["removed_volume_mm3"]
        note.setText(f'完成 {index}/{f["actions"]}；Y 带 {span} mm；名义去料体积 {v} mm³。'
                     f'夹具命中/可能项 {f["holder_clamp_hit_count"]}；材料涉及格次 {f["holder_stock_cell_incidents"]}；'
                     f'夹头未知：{f["holder_unknown_tools"] or "无"}。')
        r=f["current_action"]
        desc=(f'{r.get("operation_id",r.get("from_id",""))} → {r.get("to_id","")} · '
              f'{r.get("motion",r.get("event",""))} · {r.get("start_mm",r.get("at_mm"))} → '
              f'{r.get("end_mm",r.get("at_mm"))} mm' if r else "原始毛坯")
        selected=f["cells"][image.row*(len(f["x_edges_mm"])-1)+column.value()-1]
        state["last"]=selected["last_bounds_change_action"];trace.setEnabled(state["last"] is not None)
        desc+=(f' · 所选格料面 Z {selected["top_z_mm"]}；减比较面 {selected["excess_z_mm"]} mm；'
               f'减目标浮雕 {selected["design_excess_z_mm"] if selected["design_excess_z_mm"] is not None else "未评估"}。')
        alerts=f["current_holder_hits"]+f["current_stock_hits"]
        info.setText(desc+(" · "+str(alerts[:4]) if alerts else "")+
                     (f'（本段共 {len(alerts)} 项，完整位置可用同一只读接口查看）' if len(alerts)>4 else ""))
    def compute():
        reset()
        try:
            hs={}
            for key,qs in edits:
                values=[q.text().strip() for q in qs]
                if any(values):
                    hs[key]=dict(zip(("bottom_above_tip_mm","height_mm","diameter_mm"),map(float,values),strict=True))
            render=material_frame.prepare(c,source,nx.value(),ny.value(),float(target.text()),hs,**guard)
            frame=render(0)
        except (ValueError,OverflowError,WorkbenchError) as e:
            note.setText(str(e));return
        section.setMaximum(ny.value());column.setMaximum(nx.value());state.update(render=render,cursor=0)
        anomaly.addItem("选择疑点",None)
        for idx in frame["flagged_action_indices"]:anomaly.addItem(f"动作 {idx}",idx)
        anomaly.setEnabled(bool(frame["flagged_action_indices"]));show(0)
    def advance(delta):
        if state:show(state["cursor"]+delta)
    def jump(_):
        idx=anomaly.currentData()
        if state and idx is not None:pause();show(idx+1)
    def on_timer():
        if not state or not d.isVisible() or d.isMinimized() or w.isMinimized():pause();return
        advance(1)
    def changed():
        if guard!=c.guard():
            reset();calc.setEnabled(False);note.setText("工程已改变；请重选来源。")
    calc.clicked.connect(compute);prev.clicked.connect(lambda:(pause(),advance(-1)))
    nxt.clicked.connect(lambda:(pause(),advance(1)));play.clicked.connect(lambda on:timer.start() if on else timer.stop())
    anomaly.currentIndexChanged.connect(jump);timer.timeout.connect(on_timer)
    trace.clicked.connect(lambda:(pause(),show(state["last"]+1)) if state.get("last") is not None else None)
    for field in (section,column):field.valueChanged.connect(lambda _:show(state["cursor"]) if state else None)
    nx.valueChanged.connect(reset);ny.valueChanged.connect(reset);target.textChanged.connect(reset)
    for _,qs in edits:
        for q in qs:q.textChanged.connect(reset)
    w._document_refreshed.connect(changed)
    def closed(_):
        reset();w._document_refreshed.disconnect(changed)
    d.finished.connect(closed)
    close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);close.rejected.connect(d.reject);lay.addWidget(close)
    reset();d.resize(720,630);d.open();return d
