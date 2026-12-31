"""Explicit desktop creation/review of a frozen region/line design field."""
from struct import iter_unpack

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit


def _map(grid):
    lo,hi = grid.z_range_mm
    pixels = bytes(127 if lo == hi else round(255*(v-lo)/(hi-lo)) for v, in iter_unpack("<f",grid.elevations))
    # Positive design Y points upward. Qt source scan lines point down.
    rows = b"".join(pixels[j*grid.nx:(j+1)*grid.nx] for j in reversed(range(grid.ny)))
    image = QImage(rows,grid.nx,grid.ny,grid.nx,QImage.Format.Format_Grayscale8).copy()
    wx,wy = ((n-1)*p for n,p in zip((grid.nx,grid.ny),grid.pitch_xy_mm))
    return QPixmap.fromImage(image).scaled(max(1,round(190*wx/max(wx,wy))),
                                          max(1,round(190*wy/max(wx,wy))),
                                          Qt.AspectRatioMode.IgnoreAspectRatio,
                                          Qt.TransformationMode.FastTransformation)


def open_section_relief(window, *, review=False):
    c = window.commands
    guard = c.guard()
    form = window._command_form("复核截面浮雕候选" if review else "区域与单线浮雕")
    if form is None:
        return
    dialog,layout,rows = form
    shown = None
    ids = list(c.document.selection)
    if not review:
        rows.addRow(QLabel("先在画布选轮廓；以下高度是设计毫米，不是刀路或机床 Z。"))
        def combo(label, entries):
            w = QComboBox()
            for text,val in entries:
                w.addItem(text,val)
            rows.addRow(label,w)
            return w
        mode = combo("范围",[("严格闭合区域（支持孔/岛）","region"),("特征线：包围盒约束","feature_box"),
                          ("特征线：自由边界","feature_free"),("有向单线：独立带状凸/凹脊","directed_ridge")])
        profile = combo("截面",[("线性","triangle"),("四分之一椭圆","ellipse"),
                             ("三次平滑","smooth"),("平台（仅区域）","flat")])
        direction = combo("路径方向",[("不使用","none"),("原始方向","forward"),("反向","reverse")])
        name = QLineEdit("截面设计浮雕")
        rows.addRow("新设计网格名称",name)
        fields = [QLineEdit() for _ in range(7)]
        for label,w in zip(("最大 X 间距","最大 Y 间距","基高","过渡宽度（有向：半宽）","起点升量",
                            "终点升量（非有向须等于起点）","设计 Z 基准（可空）"),fields,strict=True):
            rows.addRow(label+" mm",w)
    detail, image = QLabel(), QLabel()
    detail.setTextFormat(Qt.TextFormat.PlainText)
    detail.setWordWrap(True)
    rows.addRow(detail)
    rows.addRow(image)

    def clear(*_):
        nonlocal shown
        if shown is not None:
            c._drop_section_relief(shown)
        shown = None
        detail.clear()
        image.clear()

    def prepare():
        nonlocal shown
        if review:
            r = c._review_section_relief()
        else:
            x,y,base,width,h0,h1 = (float(w.text()) for w in fields[:6])
            datum = fields[6].text().strip()
            r = c.preview_section_relief(ids,mode.currentData(),profile.currentData(),direction.currentData(),
                [x,y],base,width,h0,h1,name=name.text(),z_datum_mm=float(datum) if datum else None,**guard)
        shown = r["section_relief_preview_id"]
        g,p = r["height_grid"],r["section_recipe"]
        summary = [f"设计高度图：黑=低，白=高；仅设计，不是机床 Z。{g['name']}，范围 {g['z_range_mm']} mm",
                   f"来源 {', '.join(p['entity_ids'])}；范围模式 {p['mode']}；截面 {p['profile']}；方向 {p['direction']}",
                   f"基高 {p['base_mm']}，宽度 {p['width_mm']}，起/终升量 {p['start_lift_mm']} / {p['end_lift_mm']} mm",
                   f"原点 {g['origin_xy_mm']}，实际 XY 间距 {g['pitch_xy_mm']}，{g['nx']} × {g['ny']} 点；设计 Z 基准 {g['z_datum_mm'] if g['z_datum_mm'] is not None else '未知'}"]
        summary.extend(f"XY {s['xy_mm']} → {s['z_mm']:.7g} mm" for s in r["samples"])
        detail.setText("\n".join(summary))
        image.setPixmap(_map(c._section_relief_ticket.grid))
        return {"preview":[],"preview_status":"截面高度预览，原图未改变"}

    def commit():
        c._commit_section_relief(shown)
        return {"notice":"已另建截面浮雕设计网格，原轮廓保留；可一次撤销。"}

    window._command_buttons(dialog,layout,commit,preview=prepare,preview_required=True,guard=guard)
    dialog.finished.connect(clear)
    if not review:
        for w in (*fields,name):
            w.textChanged.connect(clear)
        for w in (mode,profile,direction):
            w.currentIndexChanged.connect(clear)
    dialog.open()
