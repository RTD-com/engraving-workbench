"""Desktop authoring and explicit confirmation of the exact frozen AI/manual candidate."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidget
from .section_relief_panel import _map

METHODS = (("X 向行截面放样","loft_x"),("Y 向列截面放样","loft_y"),
           ("纹理：端点对齐拉伸","texture_fit"),("纹理：逐格重复","texture_tile"),
           ("合成：基面 + 叠放面","sum"),("合成：叠放面 − 基面","overlay_minus_base"),
           ("合成：取高","higher"),("合成：取低","lower"),("合成：重叠处替换","replace"))


def open_art_surface(window, *, review=False):
    c=window.commands
    guard=c.guard()
    form=window._command_form("复核艺术曲面候选" if review else "艺术曲面与纹理")
    if form is None:
        return
    dialog,layout,rows=form
    shown=None
    detail,image=QLabel(),QLabel()
    detail.setTextFormat(Qt.TextFormat.PlainText)
    detail.setWordWrap(True)

    def clear(*_):
        nonlocal shown
        if shown is not None:
            c._drop_art_surface(shown)
        shown=None
        # Added/removed table rows can appear after the generic form wired its fields.
        confirm=getattr(dialog,"_preview_confirm",None)
        if confirm is not None:
            confirm.setEnabled(False)
        detail.clear()
        image.clear()

    if not review:
        method=QComboBox()
        for label,value in METHODS:
            method.addItem(label,value)
        rows.addRow("设计方法",method)
        rows.addRow(QLabel("按实际顺序添加来源。放样读取指定行/列；纹理、合成只用两项：基面在前。"))
        table=QTableWidget(0,3)
        table.setHorizontalHeaderLabels(["来源网格（ID）","行/列（从 0）","翻转截面"])
        table.setMinimumHeight(130)
        table.setColumnWidth(0,220)
        rows.addRow(table)
        add,remove=QPushButton("添加来源"),QPushButton("移除选中行")
        rows.addRow(add,remove)
        pitch,zero,gain,name=QLineEdit(),QLineEdit(),QLineEdit(),QLineEdit("艺术设计曲面")
        ux,vy=QCheckBox("翻转 X"),QCheckBox("翻转 Y")
        rows.addRow("放样：站间采样间距 mm",pitch)
        rows.addRow("纹理：零升量对应样值 mm",zero)
        rows.addRow("纹理：增益（无量纲）",gain)
        rows.addRow(ux,vy)
        rows.addRow("新网格名",name)
        def refresh(*_):
            clear()
            loft=method.currentData().startswith("loft_")
            texture=method.currentData().startswith("texture_")
            table.setColumnHidden(1,not loft)
            table.setColumnHidden(2,not loft)
            pitch.setEnabled(loft)
            for w in (zero,gain,ux,vy):
                w.setEnabled(texture)
        def add_row(*_):
            clear()
            n=table.rowCount()
            if n>=16:
                return
            table.insertRow(n)
            source,k,flip=QComboBox(),QSpinBox(),QCheckBox("反向")
            source.addItem("请选择来源…",None)
            for g in c.document.drawing.height_grids:
                source.addItem(f"{g.name} [{g.id}]",g.id)
            k.setRange(0,3_999_999)
            for j,w in enumerate((source,k,flip)):
                table.setCellWidget(n,j,w)
            source.currentIndexChanged.connect(clear)
            k.valueChanged.connect(clear)
            flip.toggled.connect(clear)
        def remove_row(*_):
            if table.currentRow()>=0:
                clear()
                table.removeRow(table.currentRow())
        add.clicked.connect(add_row)
        remove.clicked.connect(remove_row)
        method.currentIndexChanged.connect(refresh)
        for w in (name,pitch,zero,gain):
            w.textChanged.connect(clear)
        for w in (ux,vy):
            w.toggled.connect(clear)
        add_row()
        add_row()
        refresh()
    rows.addRow(detail)
    rows.addRow(image)

    def prepare():
        nonlocal shown
        if review:
            report=c._review_art_surface()
        else:
            mode=method.currentData()
            ids=[table.cellWidget(i,0).currentData() for i in range(table.rowCount())]
            args={}
            if mode.startswith("loft_"):
                args=dict(indices=[table.cellWidget(i,1).value() for i in range(len(ids))],
                          reverse=[table.cellWidget(i,2).isChecked() for i in range(len(ids))],
                          station_pitch_mm=float(pitch.text()))
            elif mode.startswith("texture_"):
                args=dict(reverse=[ux.isChecked(),vy.isChecked()],zero_mm=float(zero.text()),gain=float(gain.text()))
            report=c.preview_art_surface(mode,ids,name=name.text(),**args,**guard)
        shown=report["art_surface_preview_id"]
        g=report["height_grid"]
        r=g["art_recipe"]
        label=next(t for t,m in METHODS if m==r["mode"])
        lines=[f"{label}｜新建 {g['name']}，{g['nx']} × {g['ny']} 点",
               f"有序来源：{' → '.join(r['grid_ids'])}",
               f"输出原点 {g['origin_xy_mm']}，实际间距 {g['pitch_xy_mm']} mm",
               f"高度范围 {g['z_range_mm']} mm，设计基准 {g['z_datum_mm'] if g['z_datum_mm'] is not None else '未知'}"]
        if r["mode"].startswith("loft_"):
            lines.append(f"有序截面 {r['indices']}，反向 {r['reverse']}；站间步距 {r['station_pitch_mm']} mm")
        elif r["mode"].startswith("texture_"):
            lines.append(f"XY 翻转 {r['reverse']}；纹理参考 {r['zero_mm']} mm；增益 {r['gain']}")
        lines.extend(f"行 {p['row']} 列 {p['column']}：{p['z_mm']:.7g} mm" for p in report["samples"])
        detail.setText("\n".join(lines))
        image.setPixmap(_map(c._art_surface_ticket.grid))
        return {"preview":[],"preview_status":"艺术曲面设计预览，原始数据未改变"}
    def commit():
        c._commit_art_surface(shown)
        return {"notice":"已添加艺术高度场；源模型保留，可一次撤销。"}
    window._command_buttons(dialog,layout,commit,preview=prepare,preview_required=True,guard=guard)
    dialog.finished.connect(clear)
    dialog.open()
