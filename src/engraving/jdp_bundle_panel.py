"""Review the exact design snapshot; never offer an external confirmation command."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFileDialog, QLabel, QPlainTextEdit

from .document import WorkbenchError


def open_bundle(w,*,review=False):
    c=w.commands;guard=c.guard()
    seen=c._jdp_bundle.key if review and c._jdp_bundle is not None else None
    source=None
    if not review:
        chosen,_=QFileDialog.getOpenFileName(w,"选择设计原件",str(w.workspace),"JDP (*.jdp)")
        if not chosen:return
        source=Path(chosen)
        if guard!=c.guard():return
    form=w._command_form("复核混合 JDP 的二维设计与浮雕")
    if not form:return
    dlg,layout,rows=form
    hint=QLabel("仅向空白工程载入受支持的设计记录，不采用已有路径。");hint.setWordWrap(True)
    hint.setTextFormat(Qt.TextFormat.PlainText);rows.addRow(hint)
    detail=QPlainTextEdit();detail.setReadOnly(True);detail.setProperty("refreshesPreview",True)
    detail.setObjectName("jdpBundleReport");rows.addRow(detail)
    if not review:
        sections=QCheckBox("扩展分段复核（允许以直线补接 ≤ 0.01 mm 的微隙）")
        sections.setObjectName("reviewCurveSections")
        rows.addRow(sections)
    key=seen
    if not review:
        def invalidate():
            nonlocal key
            if key:
                c._drop_jdp_bundle(key)
                key=None
            detail.clear()
        sections.toggled.connect(invalidate)
    def show():
        nonlocal key
        if review:
            r=c._review_jdp_bundle(seen)
        else:
            r=c.preview_jdp_design_bundle(source.name,workspace=source.parent,
                                          review_curve_sections=sections.isChecked(),**guard)
        key=r["jdp_bundle_preview_id"]
        gridrows=[f"  {g['layer']} [{g['index_path'][0]}]  行列 {g['shape_yx']}，原点 {g['origin_xy_mm']}，"
                  f"步距 {g['pitch_xy_mm']} mm；Z 基准未定。" for g in r['relief_grids']]
        detail.setPlainText(f"文件 SHA-256：{r['source_sha256']}\n"
            f"源图层 {r['source_layer_count']}，组 {r['groups']}，二维图元 {r['planar_entities']}；"
            f"浮雕 {len(gridrows)}，共 {r['height_samples']} 个采样。\n"
            f"排除已有路径 {r['excluded_stored_paths']}；不导入加工附属段、尾表或刀路。\n"+"\n".join(gridrows))
        audit = r["section_review"]
        if audit:
            detail.appendPlainText(f"扩展复核 {audit['objects']} 个对象，原始段 {audit['source_spans']}；"
                                   f"补接直线 {audit['links']} 条，最大间隙 {audit['max_gap_mm']:.8g} mm。"
                                   "保留端点与手柄，不导入原节点编辑约束。")
            for entry in audit["examples"]:
                detail.appendPlainText(f"记录 0x{entry['object_offset']:X} · 第 {entry['step']+1} 段补接 "
                                       f"{entry['gap_mm']:.8g} mm")
            if audit["examples_truncated"]:
                detail.appendPlainText("仅列出前 16 条补接。")
            detail.verticalScrollBar().setValue(0)
        # Counts and grid sources cover the whole supported import. Draw only small visible
        # geometry rows, to avoid serializing an enormous UI preview or implying hidden lines are visible.
        drawing=c._jdp_bundle.candidate
        visible={l.name.casefold() for l in drawing.layers if l.visible}
        preview=[]
        for e in drawing.entities:
            if e.layer.casefold() not in visible:continue
            v=e.geometry
            if len(getattr(v,"vertices",()))>96 or len(getattr(v,"points",()))>96:continue
            preview.append(e.as_dict())
            if len(preview)==32:break
        return {"preview":preview,"preview_status":"视口最多示意 32 个可见小图元；以完整导入报告为准。"}
    def apply():
        c._commit_jdp_bundle(key);return {"notice":"已载入设计，未载入已有路径；可一步撤销。"}
    def dismissed(*_):
        if key:c._drop_jdp_bundle(key)
    w._command_buttons(dlg,layout,apply,preview=show,preview_required=True,guard=guard,preserve_detail=True)
    dlg.finished.connect(dismissed);dlg.open();return dlg
