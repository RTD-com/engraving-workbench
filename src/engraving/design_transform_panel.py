"""One ordinary command form for mouse or numerical transform witnesses."""
from PySide6.QtWidgets import QCheckBox, QFormLayout
from .design_transform import MAX_RESULTS


def open_form(editor):
    ids=editor._selection(1,32)
    if not ids:return
    c=editor.commands; epoch=c.document.selection_epoch; stamp=editor.window._context_stamp()
    def config(dialog, layout, guard):
        dialog._close_on_context_change=True
        mode=editor._choice(layout,"变换方式",(("两点平移","move"),("绕基点旋转","rotate"),("两点镜像轴","mirror"),
                           ("沿参考方向倾斜","shear"),("横纵比例缩放","scale"),("矩形阵列","rectangular"),
                           ("圆形阵列","polar"),("沿导线按弧长放置（最后选导线）","along")))
        mode.setObjectName("designTransformMode")
        keep=QCheckBox("保留原图，生成副本",objectName="transformKeep");keep.setChecked(True);layout.addRow(keep)
        rows={}
        def picked(key,caption):
            read=editor._point(dialog,layout,guard,caption,initial=("",""))
            rows[key]=layout.itemAt(layout.rowCount()-1,QFormLayout.ItemRole.FieldRole).widget()
            return read
        base=picked("base","基点 / 中心");ref=picked("ref","参考点")
        target=picked("target","目标点 / 轴上第二点");anchor=picked("anchor","副本定位基准点")
        angular=editor._choice(layout,"角度输入",(("输入有符号角度","number"),("在画布拾取目标方向","pick")))
        rows["angular"]=angular
        def field(key,title,initial):
            rows[key]=editor._line(layout,title,initial);return rows[key]
        angle=field("angle","逆时针为正 (°)","")
        x=field("x","横向倍率 / X 步距 (mm 仅阵列)","")
        y=field("y","纵向倍率 / Y 步距 (mm 仅阵列)","")
        nr=editor._integer(layout,"行数",1,1,MAX_RESULTS+1);rows["nr"]=nr
        nc=editor._integer(layout,"列数",2,1,MAX_RESULTS+1);rows["nc"]=nc
        n=editor._integer(layout,"位置数（圆阵列含原位；沿线为新增数）",2,1,MAX_RESULTS+1);rows["count"]=n
        start=field("start","从导线起端量起 (mm)","0");spacing=field("spacing","沿导线的弧长间距 (mm)","")
        spin=QCheckBox("副本随圆周旋转 / 沿路径切向（局部 X 正方向）");spin.setChecked(True)
        rev=QCheckBox("反向使用导线");layout.addRow(spin);layout.addRow(rev);rows.update(spin=spin,reverse=rev)
        def vis(*_):
            op=mode.currentData()
            if op=="polar":
                n.setRange(2, 1 + MAX_RESULTS // len(ids))
            elif op=="along":
                n.setRange(1, MAX_RESULTS // max(1, len(ids) - 1))
            on={"move":{"base","target"},"mirror":{"base","target"},"scale":{"base","x","y"},
                "rectangular":{"nr","nc","x","y"},"along":{"anchor","start","spacing","count","reverse","spin"},
                "polar":{"base","count","angle","spin"}|({"anchor"} if not spin.isChecked() else set())}.get(op)
            if on is None:on={"base","ref","angular","target" if angular.currentData()=="pick" else "angle"}
            keep.setEnabled(op not in ("along","rectangular","polar"))
            if not keep.isEnabled():keep.setChecked(True)
            for k,w in rows.items():layout.setRowVisible(w,k in on)
        mode.currentIndexChanged.connect(vis);angular.currentIndexChanged.connect(vis);spin.toggled.connect(vis);vis()
        def spec():
            op=mode.currentData();kw=dict(operation="transform",mode=op,keep_original=keep.isChecked())
            if op in ("move","mirror"):kw.update(base_mm=base(),target_mm=target())
            elif op in ("rotate","shear"):
                kw.update(base_mm=base(),reference_mm=ref())
                if angular.currentData()=="pick":kw["target_mm"]=target()
                else:kw["angle_deg"]=float(angle.text())
            elif op=="scale":kw.update(base_mm=base(),factors=[float(x.text()),float(y.text())])
            elif op=="rectangular":kw.update(rows=nr.value(),columns=nc.value(),step_mm=[float(x.text()),float(y.text())])
            elif op=="polar":
                kw.update(base_mm=base(),count=n.value(),sweep_deg=float(angle.text()),rotate_items=spin.isChecked())
                if not spin.isChecked():kw["anchor_mm"]=anchor()
            else:kw.update(anchor_mm=anchor(),start_mm=float(start.text()),spacing_mm=float(spacing.text()),
                           count=n.value(),reverse=rev.isChecked(),rotate_items=spin.isChecked())
            return kw
        token=None
        def clear():
            nonlocal token
            if token:c._drop_design_repair(token)
            token=None
        def action(preview):
            nonlocal token
            if not preview:return c._confirm_design_repair(token)
            result=c.preview_design_repair(ids,spec(),epoch,**guard)
            token=result["repair_preview_id"]
            return result
        action.clear=clear
        dialog.finished.connect(lambda *_:clear())
        return action
    editor._show("精确变换与阵列",config,preview=True,preview_required=True,expected_context=stamp)
