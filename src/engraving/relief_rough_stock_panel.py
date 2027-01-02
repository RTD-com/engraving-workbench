"""Mouse entry for A409. No workpiece changes, trial sends or physical controls."""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFormLayout,QHBoxLayout,
                               QLabel,QPlainTextEdit,QPushButton,QSpinBox,QVBoxLayout)

from .document import WorkbenchError


def open_rough_stock(w):
    c=w.commands; guard=c.guard()
    dlg=QDialog(w)
    dlg.setWindowTitle("浮雕定高开粗与残料")
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dlg.setModal(True)
    lay=QVBoxLayout(dlg)
    hint=QLabel("选工艺树中已保存的单阶段平底粗加工配方；当前装夹和工程刀具版本须一致。"
                "只对完整可达切段在固定 Z 分层试算。残料数值是整格名义料顶区间，不是实际去料。")
    hint.setWordWrap(True);lay.addWidget(hint)
    form=QFormLayout();lay.addLayout(form)
    selected=QComboBox();selected.setObjectName("rough_stock_source")
    for row in c.read_process_tree(**guard)["operations"]:
        stages=row["settings"].get("stages",[])
        if (row["kind"] in ("relief_process","relief_process_rectangular_keepout")
                and len(stages)==1 and stages[0].get("kind")=="rough" and stages[0].get("enabled")
                and row["state"]=="current"):
            selected.addItem(f'{row["order"]} · {row["operation_id"]}',row["operation_id"])
    form.addRow("已存纯粗加工配方",selected)
    boxes=[]
    for key,label in (("nx","毛坯横向分格"),("ny","毛坯纵向分格")):
        box=QSpinBox();box.setRange(1,64);box.setValue(8);box.setObjectName("rough_stock_"+key)
        form.addRow(label,box);boxes.append(box)
    mode=QComboBox();mode.addItem("名义剩余料顶（按行自下向上）","cells");mode.addItem("离线动作","moves")
    form.addRow("显示",mode)
    ctl=QHBoxLayout();lay.addLayout(ctl)
    first,more=QPushButton("从头计算"),QPushButton("下一页")
    first.setObjectName("rough_stock_read");more.setObjectName("rough_stock_more")
    for btn in (first,more):
        btn.setAutoDefault(False);ctl.addWidget(btn)
    note=QLabel();note.setWordWrap(True);lay.addWidget(note)
    out=QPlainTextEdit();out.setReadOnly(True);out.setObjectName("rough_stock_page");lay.addWidget(out)
    state={}
    def reset(*_):
        out.clear();note.clear();state.clear();more.setEnabled(False)
    def read(advance):
        try:
            p=c.read_relief_rough_stock(selected.currentData(),boxes[0].value(),boxes[1].value(),mode.currentData(),
                    **guard,offset=state["next"] if advance else 0,model_hash=state["digest"] if advance else None)
        except (ValueError,WorkbenchError) as e:
            reset();note.setText(str(e));return
        state.update(next=p["next_offset"],digest=p["model_hash"]);more.setEnabled(state["next"] is not None)
        note.setText(f'垂直余量 {p["vertical_allowance_mm"]} mm，料底 Z={p["stock_bottom_z_mm"]} mm；'
                     f'{len(p["layers"])} 层，{p["move_count"]} 个动作，{p["cell_count"]} 个残料格。'
                     f'保护框：{p["keepout_work_mm"]}；名义剩余料体积界 {p["nominal_stock_volume_interval_mm3"]} mm³。未证整面清除。')
        lines=[]
        for row in p["items"]:
            if "ix" in row:
                i,j=row["ix"],row["iy"];x=p["work_x_edges_mm"];y=p["work_y_edges_mm"]
                lines.append(f'({i},{j}) X[{x[i]}, {x[i+1]}] Y[{y[j]}, {y[j+1]}] '
                             f'→ Z{row["top_z_interval_mm"]} mm · {row["status"]}')
            else:
                lines.append(json.dumps(row,ensure_ascii=False))
        out.setPlainText("\n".join(lines))
    selected.currentIndexChanged.connect(reset);mode.currentIndexChanged.connect(reset)
    for box in boxes:
        box.valueChanged.connect(reset)
    first.clicked.connect(lambda:read(False));more.clicked.connect(lambda:read(True))
    def changed():
        if c.guard()!=guard:
            reset();first.setEnabled(False);note.setText("工程已变化，请关闭并重新选择工序。")
    w._document_refreshed.connect(changed)
    dlg.finished.connect(lambda _:w._document_refreshed.disconnect(changed))
    close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);close.rejected.connect(dlg.reject);lay.addWidget(close)
    reset();first.setEnabled(selected.count()>0);dlg.resize(640,500);dlg.open()
    return dlg
