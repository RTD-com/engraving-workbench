"""Manual proposal and external-proposal review share the same frozen pixel grid."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QLabel, QLineEdit


def open_image_height(window, *, review=False):
    commands = window.commands
    guard = commands.guard()
    if not review:
        path, _ = QFileDialog.getOpenFileName(window, "选择设计图像", str(window.workspace), "图像 (*.png *.bmp)")
        if not path or guard != commands.guard():
            return
    widget = window._command_form("复核图像高度候选" if review else "图像转设计高度")
    if widget is None:
        return
    dialog, layout, form = widget
    shown = None
    if not review:
        name = QLineEdit("图像高度")
        anchor = QComboBox()
        for text,val in (("左下","bottom_left"),("左上","top_left"),("右下","bottom_right"),("右上","top_right")):
            anchor.addItem(text,val)
        form.addRow("网格名称",name)
        form.addRow("工程定位角（不旋转图像）",anchor)
        fields = [QLineEdit() for _ in range(7)]
        for label,w in zip(("定位 X (mm)","定位 Y (mm)","列间距 X (mm)","行间距 Y (mm)",
                            "黑色设计高度 (mm)","白色设计高度 (mm)","独立设计 Z 基准（可留空）"),fields,strict=True):
            form.addRow(label,w)
    detail = QLabel("先预览，核对黑白高度、原图/网格行号与角点，再确认。")
    detail.setWordWrap(True)
    detail.setTextFormat(Qt.TextFormat.PlainText)
    form.addRow(detail)

    def prepare():
        nonlocal shown
        if review:
            r = commands._review_image_height()
        else:
            x,y,dx,dy,black,white = (float(w.text()) for w in fields[:6])
            datum = fields[6].text().strip()
            r = commands.preview_image_height(path, anchor.currentData(), [x,y], [dx,dy], black, white,
                                              name=name.text(), z_datum_mm=float(datum) if datum else None, **guard)
        shown = r["image_height_preview_id"]
        g = r["height_grid"]
        m = g["image_mapping"]
        datum = "未知" if g["z_datum_mm"] is None else f"{g['z_datum_mm']} mm"
        info = [f"{g['name']}  {g['nx']} 列 × {g['ny']} 行 · 仅设计高度，不是机床 Z",
                f"定位 {m['anchor']} {m['anchor_xy_mm']} mm；间距 {g['pitch_xy_mm']} mm",
                f"黑 {m['black_z_mm']} mm → 白 {m['white_z_mm']} mm；独立设计 Z 基准：{datum}",
                f"原始像素 {m['source_mode']} · {m['source_pixel_id'][-12:]}，原图行自上而下"]
        for p in r["corners"]:
            info.append(f"图像行 {p['image_row']} / 列 {p['image_column']} → 网格行 {p['row']} / 列 {p['column']}："
                        f" XY {p['xy_mm']}，高度 {p['design_height_mm']:.7g} mm")
        detail.setText("\n".join(info))
        return {"preview": [], "preview_status": "图像高度预览（未写入）"}

    def commit():
        commands._commit_image_height(shown)
        return {"notice":"已追加图像设计高度，原始像素随工程保存；可一次撤销。"}

    def dismiss(*_):
        if shown is not None:
            commands._drop_image_height(shown)

    window._command_buttons(dialog, layout, commit, preview=prepare, preview_required=True, guard=guard)
    dialog.finished.connect(dismiss)
    if not review:
        for w in (*fields,name):
            w.textChanged.connect(dismiss)
        anchor.currentIndexChanged.connect(dismiss)
    dialog.open()
