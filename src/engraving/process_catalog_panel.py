"""Project inventory and detached proposal review. Desktop alone can append a revision."""
import json

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QFormLayout, QScrollArea, QWidget)

from .process_catalog import MATERIAL_FIELDS, TOOL_FIELDS


def open_catalog(w, *, review=False):
    c = w.commands
    guard = c.guard()
    seen = c._catalog_ticket[3] if review and c._catalog_ticket else None
    bundle = w._command_form("复核刀具与材料库候选" if review else "工程刀具与材料库")
    if not bundle:
        return
    dlg, layout, form = bundle
    dlg.setMinimumWidth(510)
    if not review:
        # Leave confirmation buttons reachable on a small Windows screen.
        container = QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(container)
        form.addRow(scroll)
        form = QFormLayout(container)
        available = dlg.screen().availableGeometry()
        dlg.resize(min(620, available.width()), min(710, max(300, available.height()-100)))
    note = QLabel("仅登记当前工程中的声明。空白为未知；不会计算刀路或改写已有工序。")
    note.setWordWrap(True)
    form.addRow(note)

    def choices(label, pairs):
        box = QComboBox()
        for title, data in pairs:
            box.addItem(title, data)
        form.addRow(label, box)
        return box

    def line(label):
        field = QLineEdit()
        form.addRow(label, field)
        return field

    token = None
    if not review:
        kind = choices("库类", [("刀具", "tool"), ("材料", "material")])
        search = line("搜索 ID / 名称 / 分类")
        history = QCheckBox("同时查看历史版本及归档项")
        form.addRow(history)
        entries = choices("检索结果", [])
        nav = QHBoxLayout()
        prev, following = QPushButton("上一页"), QPushButton("下一页")
        page = QLabel()
        nav.addWidget(prev); nav.addWidget(page); nav.addWidget(following)
        form.addRow(nav)
        action = choices("操作", [("新建","add"), ("修订所选版本","revise"),
                                 ("复制所选版本","copy"), ("归档所选版本","archive")])
        key = line("新建 ID")
        new_key = line("复制目标 ID")
        name, group = line("名称"), line("分类（可留空）")
        unit = choices("原始长度单位", [("请选择",None), ("毫米 mm","mm"), ("英寸 in","in")])
        shape = choices("刀形", [("未知",None),("平底","flat_end"),("球头","ball_end"),("V 形","v_bit"),("钻头（名义直径）","drill")])
        labels = {"diameter":"刀具标称直径", "tip_diameter":"V 刀尖直径", "included_angle_deg":"V 刀夹角（度）",
                  "max_depth":"材料声明：最大切深", "max_slot_depth":"材料声明：最大槽深",
                  "lateral_ratio":"材料声明：横向比（无量纲）"}
        fields = {k:line(label) for k,label in labels.items()}
        for ident, control in {"kind":kind,"search":search,"entries":entries,"action":action,"key":key,
                               "copyKey":new_key,"name":name,"group":group,"unit":unit,"shape":shape,**fields}.items():
            control.setObjectName("processCatalog_" + ident)
        offset = 0

        def pick():
            selected = entries.currentData()
            if not selected:
                return
            v = selected["value"]
            name.setText(v["name"]); group.setText(v["group"])
            unit.setCurrentIndex(max(0, unit.findData(v["unit"])))
            shape.setCurrentIndex(max(0, shape.findData(v["fields"].get("shape"))))
            for k, widget in fields.items():
                n = v["fields"].get(k)
                widget.setText("" if n is None else str(n))

        def refresh(move=0):
            nonlocal offset
            if guard != c.guard():
                return
            offset = max(0, offset+move) if move else 0
            result = c.query_process_catalog(**guard, kind=kind.currentData(), search=search.text(),
                                             include_history=history.isChecked(), offset=offset, limit=25)
            with QSignalBlocker(entries):
                entries.clear()
                for e in result["entries"]:
                    suffix = " · 已归档" if e["archived"] else ""
                    entries.addItem(f"{e['key']} v{e['version']} · {e['value']['name']}{suffix}", e)
            n = result["total"]
            page.setText(f"{min(offset+1,n)}–{min(offset+25,n)} / {n}")
            prev.setEnabled(offset > 0)
            following.setEnabled(offset+25 < n)
            if action.currentData() != "add":
                pick()
            # Paging can change the selected revision without a Qt field signal.
            w._clear_form_preview(dlg)

        def edit_mode(*_):
            op, cls = action.currentData(), kind.currentData()
            adding = op=="add"; writing = op in ("add","revise")
            key.setEnabled(adding); new_key.setEnabled(op=="copy")
            for field in (name, group, unit):
                field.setEnabled(writing)
            shape.setEnabled(writing and cls=="tool")
            for k, widget in fields.items():
                widget.setEnabled(writing and k in (TOOL_FIELDS if cls=="tool" else MATERIAL_FIELDS))
            if not adding:
                pick()

        search.setMaxLength(96)
        search.textChanged.connect(lambda *_:refresh())
        history.toggled.connect(lambda *_:refresh())
        kind.currentIndexChanged.connect(lambda *_:(refresh(), edit_mode()))
        entries.currentIndexChanged.connect(lambda *_:pick() if action.currentData()!="add" else None)
        action.currentIndexChanged.connect(edit_mode)
        prev.clicked.connect(lambda *_:refresh(-25)); following.clicked.connect(lambda *_:refresh(25))
        refresh(); edit_mode()

        def propose():
            op = action.currentData()
            e = entries.currentData() if op!="add" else None
            if op!="add" and not e:
                raise ValueError("请先选择明确的库项和版本。")
            body = None
            if op in ("add","revise"):
                f = {k:float(widget.text()) if widget.text().strip() else None for k,widget in fields.items()
                     if k in (TOOL_FIELDS if kind.currentData()=="tool" else MATERIAL_FIELDS)}
                if kind.currentData()=="tool":
                    f["shape"] = shape.currentData()
                body = {"name":name.text(), "group":group.text(), "unit":unit.currentData(), "fields":f}
            return c.preview_process_catalog(kind.currentData(), e["key"] if e else key.text(), op, **guard,
                                             base_version=e["version"] if e else None, value=body,
                                             new_key=new_key.text() if op=="copy" else None)

    detail = QPlainTextEdit()
    detail.setReadOnly(True); detail.setProperty("refreshesPreview", True)
    detail.setMaximumHeight(175); detail.setObjectName("processCatalogReport")
    form.addRow("待确认变更", detail)

    def invalidate():
        nonlocal token
        if not review and token:
            c._drop_catalog(token)
        token = None
        detail.clear()

    def show():
        nonlocal token
        r = c._review_catalog(seen) if review else propose()
        token = r["catalog_preview_id"]
        detail.setPlainText(json.dumps({k:r[k] for k in ("action","before","after")}, ensure_ascii=False, indent=2))
        return {"preview":[], "notice":"核对原值、新值和单位；确认后可一步撤销。"}

    def apply():
        c._commit_catalog(token)
        return {"notice":"已更新工程库，不更改任何已存工序。"}

    dlg._repair_reset = invalidate
    def close(*_):
        for k in (token, seen):
            if k:
                c._drop_catalog(k)

    dlg.finished.connect(close)
    w._command_buttons(dlg, layout, apply, preview=show, preview_required=True, guard=guard, preserve_detail=True)
    dlg.open()
    return dlg
