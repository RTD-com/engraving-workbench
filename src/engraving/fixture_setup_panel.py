"""Mouse-editable offline fixture declarations and desktop-only confirmation."""
import json
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QScrollArea, QWidget)

from .fixture_setup import FRAMES


def open_fixture(w, *, review=False):
    c, guard = w.commands, w.commands.guard()
    seen = c._fixture_ticket[3] if review and c._fixture_ticket else None
    bundle = w._command_form("复核装夹候选" if review else "工件坐标与装夹")
    if not bundle:
        return
    dlg, layout, form = bundle
    available = dlg.screen().availableGeometry()
    dlg.resize(min(670, available.width()), min(740, max(320, available.height()-100)))
    container = QWidget()
    scroll = QScrollArea()
    scroll.setWidgetResizable(True); scroll.setWidget(container)
    form.addRow(scroll)
    form = QFormLayout(container)
    note = QLabel("所有坐标均为毫米。变换顺序：源 X 翻面 → 绕目标 Z 正转 → 平移。未填写不等于零。仅核对点、直线及声明范围，不授权加工。")
    note.setWordWrap(True); form.addRow(note)
    token = None

    def values(text, n):
        parts = text.replace("，", ",").split(",")
        if len(parts) != n:
            raise ValueError(f"每行应有 {n} 项，使用逗号分隔。")
        return [float(p.strip()) for p in parts]

    def field(label, key, v=None):
        widget = QLineEdit()
        widget.setObjectName("fixture_"+key)
        if v is not None:
            widget.setText(",".join(map(str, v)) if type(v) is list else str(v))
        form.addRow(label, widget)
        return widget

    def area(label, key, initial=()):
        widget = QPlainTextEdit()
        widget.setObjectName("fixture_"+key)
        widget.setMaximumHeight(78)
        widget.setPlainText("\n".join(",".join(map(str, row)) for row in initial))
        form.addRow(label, widget)
        return widget

    def grid(area, n):
        return [values(s, n) for s in area.toPlainText().splitlines() if s.strip()]

    if not review:
        saved = c.read_fixture_setup(**guard)["specification"]
        poses = {}
        for key, label in zip(FRAMES, ("模型 → 工件", "毛坯 → 工件", "工件 → 设备（声明）")):
            current = saved[key]
            row = QHBoxLayout()
            pos, turn, flip = QLineEdit(), QComboBox(), QComboBox()
            pos.setObjectName("fixture_"+key)
            pos.setPlaceholderText("原点 X,Y,Z")
            turn.addItem("未知转角", None)
            for q in (0,90,180,270):
                turn.addItem(f"{q}°",q)
            for label2, val in (("未知翻面","unknown"),("不翻面","none"),("翻面待确认","pending"),("确认翻面","yes")):
                flip.addItem(label2,val)
            if current:
                pos.setText(",".join(map(str,current["offset"])))
                turn.setCurrentIndex(turn.findData(current["turn"]))
                flip.setCurrentIndex(flip.findData("yes" if current["flip_confirmed"] else "pending" if current["flip_x"] else "none"))
            for wid in (pos, turn, flip):
                row.addWidget(wid)
            form.addRow(label,row)
            poses[key]=(pos, turn, flip)
        bounds = {key:field(label, key, saved[key]) for key,label in
                  (("stock_bounds","毛坯范围（毛坯系）"),("device_bounds","模拟行程（设备系）"))}
        form.addRow(QLabel("范围格式：xmin,ymin,zmin,xmax,ymax,zmax"))
        known = QCheckBox("夹具配置已声明（勾选且无条目＝明确无禁入盒）")
        known.setChecked(saved["clamps_stock"] is not None); form.addRow(known)
        clamps = area("毛坯系夹具禁入盒，每行一个","clamps",saved["clamps_stock"] or ())
        material = field("材料库版本 ID（选填）","material",saved["material_ref"])
        points = area("检查点（模型 X,Y,Z，每行一个）","points")

        def propose():
            d = {"unit":"mm"}
            for k, (pos, turn, flip) in poses.items():
                q, mode, txt = turn.currentData(), flip.currentData(), pos.text().strip()
                if not txt and q is None and mode=="unknown":
                    d[k]=None
                elif not txt or q is None or mode=="unknown":
                    raise ValueError("每个已填写变换都要指定平移、转角及翻面状态。")
                else:
                    d[k]=dict(offset=values(txt,3),turn=q,flip_x=mode!="none",flip_confirmed=mode=="yes")
            for k,b in bounds.items():
                d[k]=values(b.text(),6) if b.text().strip() else None
            if not known.isChecked() and clamps.toPlainText().strip():
                raise ValueError("已填写禁入盒，请明确勾选已声明。")
            d["clamps_stock"]=grid(clamps,6) if known.isChecked() else None
            d["material_ref"]=material.text().strip() or None
            return c.preview_fixture_setup(d, **guard, points_model_mm=grid(points,3))

    detail = QPlainTextEdit(); detail.setReadOnly(True)
    detail.setProperty("refreshesPreview",True); detail.setObjectName("fixture_report")
    form.addRow("核对输入、四系坐标与阻断原因",detail)

    def invalidate():
        nonlocal token
        if not review and token:
            c._drop_fixture(token)
        token=None; detail.clear()

    def show():
        nonlocal token
        r=c._review_fixture(seen) if review else propose()
        token=r["fixture_preview_id"]
        detail.setPlainText(json.dumps({k:r[k] for k in ("issues","frames_mm","before","after")}, ensure_ascii=False, indent=2))
        status="点列通过声明范围检查。" if r["offline_probe_passed"] else "未通过点列检查，仍可保存为离线声明。"
        return {"preview":[],"notice":status+" 不授权加工。"}

    def apply():
        c._commit_fixture(token)
        return {"notice":"装夹声明已核对；历史工序保持原样。"}

    def close(*_):
        for key in (token,seen):
            if key:
                c._drop_fixture(key)
    dlg.finished.connect(close)
    dlg._repair_reset=invalidate
    w._command_buttons(dlg,layout,apply,preview=show,preview_required=True,guard=guard,preserve_detail=True)
    dlg.open()
    return dlg
