"""A407 mouse form. A form edit or close withdraws only its own process-tree ticket."""
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPlainTextEdit

from . import declared_region as region
from .geometry import geometry_dict, geometry_from_dict, geometry_type, translate


def open_region_job(w):
    c = w.commands
    bundle = w._command_form("区域、保留岛与清边")
    if not bundle:
        return
    dlg,layout,form = bundle
    guard,ids = c.guard(),list(c.document.selection)
    if not 1<=len(ids)<=1+2*region.MAX_ISLANDS:
        form.addRow(QLabel("先从画布选择一个外框和要参与的岛／回开区。"))
        dlg.open()
        return dlg

    def combo(key,label,opts):
        box = QComboBox(); box.setObjectName("region_job_"+key)
        box.addItem("请选择",None)
        for caption,val in opts:
            box.addItem(caption,val)
        form.addRow(label,box)
        return box

    role = {key:combo("role_"+key,key,[("加工外框","boundary"),("保留岛","island"),("岛内回开","window")]) for key in ids}
    rows = c.document.drawing.process_catalog
    archived = {r.key for r in rows if r.archived and r.kind=="tool"}
    tool = combo("tool","版本平底刀",[(r.identity,r.identity) for r in rows if r.kind=="tool" and
            r.key not in archived and r.wire()["value"]["fields"]["shape"]=="flat_end"])
    strategy = combo("strategy","走刀",[("水平行切","raster"),("同心环切","rings"),
                                        ("连续平面螺旋","spiral"),("圆边清理","edge")])
    order = combo("order","径向顺序",[("由外向内","inward"),("由内向外","outward")])
    fields = {}
    for k,title in (("depth_mm","盲区深度 mm"),("max_stepdown_mm","每层上限 mm"),("safety_z_mm","抬刀高度 mm"),
                    ("stepover_mm","步距 mm"),("chord_tolerance_mm","螺旋最大弦差 mm"),
                    ("edge_passes","清边次数"),("edge_allowance_mm","首末清边刀心间距 mm")):
        edit = QLineEdit(); edit.setObjectName("region_job_"+k); form.addRow(title,edit); fields[k]=edit

    def choices(*_):
        choice = strategy.currentData()
        order.setEnabled(choice in ("rings","spiral"))
        fields["stepover_mm"].setEnabled(choice in ("raster","rings","spiral"))
        fields["chord_tolerance_mm"].setEnabled(choice=="spiral")
        for k in ("edge_passes","edge_allowance_mm"):
            fields[k].setEnabled(choice=="edge")
    choices(); strategy.currentIndexChanged.connect(choices)
    detail = QPlainTextEdit(); detail.setReadOnly(True); detail.setProperty("refreshesPreview",True)
    form.addRow("离线复核",detail)
    ticket = None

    def reset():
        nonlocal ticket
        if ticket:
            c._drop_tree(ticket)
        ticket = None; detail.clear()

    def propose():
        nonlocal ticket
        if list(c.document.selection)!=ids:
            raise ValueError("画布选区已变化；请重新打开。")
        choice = strategy.currentData()
        groups = {name:[k for k,v in role.items() if v.currentData()==name] for name in ("boundary","island","window")}
        if len(groups["boundary"])!=1 or sum(map(len,groups.values()))!=len(ids):
            raise ValueError("必须逐一指定角色且恰有一个外框。")
        d = c.document.drawing
        _,origin,stock = region.frame(d)
        ref = tool.currentData()
        s = dict(mode=region.MODE,strategy=choice,tool_id=ref,tool_diameter_mm=region.tool_diameter(d,ref),
                 boundary_id=groups["boundary"][0],island_ids=groups["island"],window_ids=groups["window"],
                 work_origin_mm=origin,stock_bounds_mm=stock)
        if order.isEnabled():
            s["radial_order"] = order.currentData()
        for k,edit in fields.items():
            if edit.isEnabled():
                s[k] = int(edit.text()) if k=="edge_passes" else float(edit.text())
        report = c.preview_process_tree(dict(action="create_planar",entity_ids=ids,parameters=s),**guard)
        ticket = report["tree_preview_id"]; review=report["region_job_review"]
        warnings = review["unreachable_witnesses"]
        marks = []
        for item in warnings:
            x,y = item["point_work_mm"]
            marks.append({"type":"POINT","location":[x+origin[0],y+origin[1]]})
        detail.setPlainText("\n".join([*(f"{r['boundary_id']}：每层 {r['paths_per_level']} 条，保留岛 {r['keep_island_ids']}，"
                                        f"所在岛 {r['parent_island_id']}" for r in review["regions"]),
                f"工件 Z 层 {review['levels_work_z_mm']} mm；尖角不可达点 {len(marks)}（点标记）。",
                "未验证整面覆盖或实际残料体积；不输出设备程序。"]))
        curves = []
        for wire in review["centerlines_work"]:
            geom=translate(geometry_from_dict(wire["type"],wire),tuple(origin))
            curves.append({"type":geometry_type(geom),**geometry_dict(geom)})
        return {"preview":curves+marks,"notice":"仅显示本次候选刀心和可证明不可达点。"}

    def commit():
        c._commit_tree(ticket)
        return {"notice":"区域工序已加入工程；尚未进行现场验证。"}

    dlg._repair_reset=reset; dlg.finished.connect(lambda *_:reset())
    w._command_buttons(dlg,layout,commit,preview=propose,preview_required=True,guard=guard,preserve_detail=True)
    dlg.open()
    return dlg
