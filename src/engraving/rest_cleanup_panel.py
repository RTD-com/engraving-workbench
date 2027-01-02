"""A411. Explicit selection of predecessor and next tool; review only."""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)
from .declared_contour import tool_diameter
from .document import WorkbenchError
from .relief_finish_zones import ball_tool


def open_rest_cleanup(w):
    c=w.commands;guard=c.guard()
    dlg=QDialog(w);dlg.setWindowTitle("清角与残料补加工")
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose);dlg.setModal(True)
    layout=QVBoxLayout(dlg)
    note=QLabel("在同一工程依前序计算有依据的局部候选；不会把旧文件、预览或未证明的部位当作实际去料。"
                "不连接孤立切段，不导出机床文件。")
    note.setWordWrap(True);layout.addWidget(note)
    form=QFormLayout();layout.addLayout(form)
    source=QComboBox();source.setObjectName("rest_source");form.addRow("前序工序",source)
    for row in c.read_process_tree(**guard)["operations"]:
        if row["state"]!="current":
            continue
        settings=row["settings"]
        if settings.get("mode")=="declared_region":
            mode="corner"
        elif (row["kind"] in ("relief_process","relief_process_rectangular_keepout") and
              len(settings.get("stages",[]))==1 and settings["stages"][0]["kind"]=="rough"
              and settings["stages"][0]["enabled"]):
            mode="relief"
        else:
            continue
        old=(settings["tool_diameter_mm"] if mode=="corner" else settings["setup"]["tool"]["diameter_mm"])
        source.addItem(("二维清角" if mode=="corner" else "浮雕余料")+" · "+row["operation_id"],
                       [mode,row["operation_id"],old])
    tool=QComboBox();tool.setObjectName("rest_tool");form.addRow("较小工程刀具",tool)
    inputs=[]
    for key,label in (("nx","残料格 X 数"),("ny","残料格 Y 数"),("step","横向步距 mm"),
                      ("span","沿行段长 mm"),("safe","虚拟安全面 Z mm")):
        field=QLineEdit();field.setObjectName("rest_"+key);form.addRow(label,field);inputs.append(field)
    go=QPushButton("复核");go.setObjectName("rest_read");more=QPushButton("下一页")
    layout.addWidget(go);layout.addWidget(more)
    status=QLabel();status.setWordWrap(True);layout.addWidget(status)
    out=QPlainTextEdit();out.setReadOnly(True);out.setObjectName("rest_result");layout.addWidget(out)
    state={}
    def reset(*_):
        state.clear();status.clear();out.clear();more.setEnabled(False)
    def configure(*_):
        reset();tool.clear();s=source.currentData();mode=s[0] if s else None
        for e in c.document.drawing.process_catalog:
            if e.kind!="tool" or mode is None:
                continue
            try:
                diameter=(tool_diameter(c.document.drawing,e.identity) if mode=="corner" else
                          ball_tool(c.document.drawing,e.identity)["diameter_mm"])
            except WorkbenchError:
                continue
            if diameter<s[2]:
                tool.addItem(f"{e.identity} · Ø{diameter} mm",e.identity)
        for field in inputs:
            field.setEnabled(mode=="relief")
        go.setEnabled(bool(s and tool.count() and c.guard()==guard))
    def show_page(advance):
        try:
            mode,oid,_=source.currentData()
            if mode=="corner":
                page=c.read_corner_rest(oid,tool.currentData(),**guard)
                msg=f'有证角部 {len(page["items"])} 处。'+" ".join(page["unresolved"])
            else:
                nx,ny=(int(q.text()) for q in inputs[:2]);step,span,safe=(float(q.text()) for q in inputs[2:])
                page=c.read_relief_rest(oid,tool.currentData(),nx,ny,step,span,safe,**guard,
                      offset=state["next"] if advance else 0,model_hash=state["digest"] if advance else None)
                counts=page["counts"]
                msg=(f'名义有余料 {counts["nominal_rest_candidate"]} 段；'
                     f'名义无增益 {counts["nominal_no_gain"]} 段；未证明 {counts["unresolved"]} 段；'
                     f'保护框排除 {page["protected_skipped"]} 段。未覆盖处不作结论。')
            state.update(digest=page["model_hash"],next=page.get("next_offset"))
            more.setEnabled(state["next"] is not None)
            status.setText(msg)
            out.setPlainText(json.dumps({"levels_work_z_mm":page.get("levels_work_z_mm"),
                "items":page["items"]},ensure_ascii=False,indent=2))
        except (ValueError,TypeError,OverflowError,WorkbenchError) as exc:
            reset();status.setText(str(exc))
    source.currentIndexChanged.connect(configure);tool.currentIndexChanged.connect(reset)
    for q in inputs:q.textChanged.connect(reset)
    go.clicked.connect(lambda:show_page(False));more.clicked.connect(lambda:show_page(True))
    def changed():
        if c.guard()!=guard:
            reset();go.setEnabled(False);status.setText("工程已变化，请重新打开。")
    w._document_refreshed.connect(changed)
    dlg.finished.connect(lambda _:w._document_refreshed.disconnect(changed))
    close=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);close.rejected.connect(dlg.reject);layout.addWidget(close)
    configure();dlg.resize(720,540);dlg.open()
    return dlg
