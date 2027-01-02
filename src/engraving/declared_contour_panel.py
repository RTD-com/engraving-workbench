"""Mouse entry for A406. Desktop and model proposals use one process-tree ticket."""
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPlainTextEdit

from . import declared_contour as contour
from .geometry import geometry_dict, geometry_from_dict, geometry_type, translate


def open_contour_job(w):
    c = w.commands
    bundle = w._command_form("定向沿线与闭合轮廓")
    if not bundle:
        return
    dlg, layout, form = bundle
    guard = c.guard()
    ids = list(c.document.selection)
    label = QLabel("选一个设计原件。开放刻线的左右相对于实际走向；闭环起点参考使用工件毫米，取最近现有节点。")
    label.setWordWrap(True); form.addRow(label)
    form.addRow("本次原件",QLabel("、".join(ids) or "未选；请关闭并从画布选择。"))

    def combo(name, title, options):
        box = QComboBox()
        box.setObjectName("contour_job_"+name)
        for caption, value in options:
            box.addItem(caption,value)
        form.addRow(title,box)
        return box

    tools = [("请选择刀具版本",None)]
    rows = c.document.drawing.process_catalog
    archived = {r.key for r in rows if r.kind=="tool" and r.archived}
    for r in rows:
        if r.kind=="tool" and r.key not in archived and r.wire()["value"]["fields"]["shape"]=="flat_end":
            tools.append((r.identity,r.identity))
    tool = combo("tool","平底刀具版本",tools)
    intent = combo("intent","用途",[("请选择",None),("开放刻线","trace"),("闭合浅轮廓","profile"),("闭合到料底","through_cut")])
    direction = combo("direction","起步／走向",[])
    side = combo("side","补偿侧",[])

    def field(name,title):
        edit = QLineEdit(); edit.setObjectName("contour_job_"+name); form.addRow(title,edit)
        return edit
    hx = field("start_x","闭合起点参考 X (mm)"); hy = field("start_y","闭合起点参考 Y (mm)")
    fields = {k:field(k,label+" (mm)") for k,label in (("depth_mm","深度"),("max_stepdown_mm","每层上限"),("safety_z_mm","抬刀高度"))}
    detail = QPlainTextEdit(); detail.setReadOnly(True); detail.setProperty("refreshesPreview",True); form.addRow("复核",detail)
    ticket = None

    def choices(*_):
        value = intent.currentData()
        closed = value in ("profile","through_cut")
        for box in (side,direction):
            box.clear(); box.addItem("请选择",None)
        if value is not None:
            for label,key in ([("顺时针","clockwise"),("逆时针","counterclockwise")] if closed else
                              [("从原起端","from_start"),("从原末端","from_end")]):
                direction.addItem(label,key)
            for label,key in ([("无补偿","none"),("内侧","inside"),("外侧","outside")] if closed else
                              [("线上","none"),("左侧","left"),("右侧","right")]):
                side.addItem(label,key)
        for edit in (hx,hy):
            edit.setEnabled(closed); edit.clear()
    choices()
    intent.currentIndexChanged.connect(choices)

    def reset():
        nonlocal ticket
        if ticket:
            c._drop_tree(ticket)
        ticket = None; detail.clear()

    def propose():
        nonlocal ticket
        if len(ids)!=1 or list(c.document.selection)!=ids:
            raise ValueError("请从当前画布只选择一个设计原件，重新打开。")
        d = c.document.drawing
        _, origin, stock = contour.frame(d)
        ref = tool.currentData()
        spec = dict(mode=contour.MODE, intent=intent.currentData(), tool_id=ref,
                    tool_diameter_mm=contour.tool_diameter(d,ref), compensation=side.currentData(),
                    direction=direction.currentData(), stock_bounds_mm=stock,work_origin_mm=origin,
                    **{k:float(v.text()) for k,v in fields.items()})
        if spec["intent"] in ("profile","through_cut"):
            spec["start_near_mm"] = [float(hx.text()),float(hy.text())]
        out = c.preview_process_tree(dict(action="create_planar",entity_ids=ids,parameters=spec),**guard)
        ticket = out["tree_preview_id"]
        review = out["contour_job_review"]
        detail.setPlainText(f"工件起点 {review['start_work_mm']} → 终点 {review['end_work_mm']} mm\n"
                            f"总段 {review['segment_count']}；真圆弧 {review['arc_count']}；工件 Z {review['levels_work_z_mm']} mm。"
                            "\n仅离线名义包络；未验证实际加工。")
        wire = review["centerline_work"]
        geom = translate(geometry_from_dict(wire["type"],wire),tuple(origin))
        return {"preview":[{"type":geometry_type(geom),**geometry_dict(geom)}],"notice":"叠画为名义刀心，非机床输出。"}

    def commit():
        c._commit_tree(ticket)
        return {"notice":"定向轮廓工序已加入工程。"}

    dlg._repair_reset = reset; dlg.finished.connect(lambda *_:reset())
    w._command_buttons(dlg,layout,commit,preview=propose,preview_required=True,guard=guard,preserve_detail=True)
    dlg.open()
    return dlg
