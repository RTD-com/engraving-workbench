"""Discover existing 2D workflows and review bounded circle proposals on the desktop."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPushButton, QTextBrowser

from .command_catalog import tag_entry
from .desktop_actions import entry_location
from .document import WorkbenchError
from .geometry import Circle, Polyline, geometry_dict
from .path_text_panel import _mm


# A directory entry can only open these design forms, not arbitrary commands.
_DESIGN_ENTRIES = frozenset({
    "draw.path_text.bind", "transform.layout.review", "file.artwork.capture", "file.artwork.insert",
    "draw.industry.circle_fill", "transform.design.review", "draw.dimension.create",
})


def setup_menus(editor, draw, edit, view):
    for menu, label, key, function in (
        (view, "行业设计工具…", "view.industry.routes", lambda: open_routes(editor)),
        (draw, "边界内规则排圆…", "draw.industry.circle_fill", lambda: open_circles(editor)),
        (edit, "接回外部排圆提案…", "edit.industry.review", lambda: open_circles(editor, external=True)),
    ):
        editor.window._action(menu, label, tag_entry(key, function))


def _label(text):
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    return label


def _details(form, name):
    box = QTextBrowser(objectName=name)
    box.setOpenLinks(False)
    box.setOpenExternalLinks(False)
    box.setAccessibleName("范围与核对明细")
    form.addRow(box)
    return box


def open_routes(editor):
    w = editor.window
    parts = w._command_form("行业设计工具")
    if not parts:
        return
    dialog, layout, form = parts
    dialog._close_on_context_change = True
    dialog.setMinimumWidth(420)
    form.addRow(_label("可复用的是本工作台自己的二维命令；不代表已安装、兼容或获得原版行业插件授权。"))
    families = editor.commands.list_industry_routes()["families"]
    family_box = editor._choice(form, "设计领域", [(f["label"], i) for i, f in enumerate(families)])
    family_box.setObjectName("industryFamily")
    routes = QComboBox(objectName="industryRoute")
    routes.setAccessibleName("查看可复用命令或扩展范围")
    form.addRow("设计功能", routes)
    details = _details(form, "industryRouteDetails")
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    open_button = buttons.addButton("打开工作台命令", QDialogButtonBox.ButtonRole.ActionRole)
    open_button.setObjectName("industryOpenCommand")
    open_button.setAutoDefault(False)
    layout.addWidget(buttons)
    items = []

    def current():
        idx = routes.currentData()
        return items[idx] if type(idx) is int and 0 <= idx < len(items) else (None, None)

    def native(entry):
        # Only a pre-declared GUI route from our read-only product map is reachable;
        # selectors are explanatory only. No method names or user scripts are executed.
        if not entry or entry["command_id"] not in _DESIGN_ENTRIES:
            return None
        target = entry_location(w, entry["command_id"], "menu")
        return target[0] if target and target[0].isEnabled() else None

    def render(*_):
        kind, item = current()
        text = ""
        if kind == "route":
            text = f"{item['label']}\n{item['scope']}\n选择：{item['selection']}\n打开原命令后仍需核对参数并预览；这里不提交操作。"
        elif kind == "extension":
            text = f"{item['label']}\n{item['reason']}\n此项没有可执行入口，不会加载其他插件或改动图形。"
        details.setPlainText(text)
        open_button.setEnabled(kind == "route" and native(item) is not None)

    def populate(*_):
        family = families[family_box.currentData()]
        routes.blockSignals(True)
        routes.clear()
        items[:] = [("route", row) for row in family["routes"]] + [("extension", row) for row in family["extensions"]]
        for idx, (kind, row) in enumerate(items):
            prefix = "二维命令" if kind == "route" else "扩展边界"
            routes.addItem(f"{prefix} · {row['label']}", idx)
        routes.blockSignals(False)
        render()

    def launch(*_):
        if not w._form_is_current(dialog) or dialog.isHidden():
            return
        kind, row = current()
        target = native(row) if kind == "route" else None
        if target is None:
            return
        stamp = w._context_stamp()
        dialog.accept()
        if w._operation_form is None and w._context_stamp() == stamp and target.isEnabled():
            target.trigger()
            # Preselect the identified mode in the real form, never press Preview/OK.
            name = {"transform.layout.review": "designLayoutMode",
                    "transform.design.review": "designTransformMode"}.get(row["command_id"])
            form = w._operation_form
            if name and form is not None:
                field = form.findChild(QComboBox, name)
                wanted = row["selector"]["specification"]["mode"]
                index = field.findData(wanted) if field is not None else -1
                if index < 0:
                    form.reject()
                    w.status.setText(f"当前选区不能执行“{row['label']}”。{row['selection']}")
                else:
                    field.setCurrentIndex(index)

    routes.currentIndexChanged.connect(render)
    family_box.currentIndexChanged.connect(populate)
    open_button.clicked.connect(launch)
    populate()
    dialog.open()


def _pick_boundary(editor):
    w, c = editor.window, editor.commands
    if not w._switch_command():
        return
    doc, stamp, guard, serial = c.document, w._context_stamp(), c.guard(), w._command_serial
    keys = frozenset(e.id for e in doc.drawing.entities if e.id in w.canvas.items_by_id and
                     (isinstance(e.geometry, Circle) or isinstance(e.geometry, Polyline) and e.geometry.closed))
    if not keys:
        w.status.setText("先绘制一个完整圆或一条轴对齐的闭合矩形多段线作为排圆边界。")
        return
    buttons, _ = w._show_drawing_buttons(cancel_caption="取消拾取边界", cancel_name="cancelIndustryBoundary")
    w._pick_guard = guard

    def done(key):
        if not w._retire_drawing_buttons(buttons):
            return
        w._pick_guard = None
        if w._command_serial != serial or c.document is not doc or w._context_stamp() != stamp:
            return
        if key is None:
            w.status.setText("已取消排圆边界拾取；工程未改动。")
            return
        if key in keys:
            c.select_entities([key])
            if w._command_serial == serial and c.document is doc and c.guard() == guard and doc.selection == (key,):
                open_circles(editor)

    w.status.setText("单击一个圆或闭合矩形边界；Esc 取消。")
    w.canvas.begin_pick(done, reference_ids=keys, reference_ambiguous=lambda:
                        w.status.setText("命中多个边界，请放大或换个位置。"))


def open_circles(editor, *, external=False):
    window, commands = editor.window, editor.commands
    doc = commands.document
    ids, epoch, stamp = list(doc.selection), doc.selection_epoch, window._context_stamp()
    attached = None
    if external:
        try:
            attached = commands.review_industry_circle_preview()["token"]
        except WorkbenchError as exc:
            window.status.setText(str(exc))
            return
    elif not ids:
        return _pick_boundary(editor)
    elif len(ids) != 1:
        window.status.setText("排圆只处理一个明确的边界；请在画布单选一个圆或闭合矩形。")
        return

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        form.addRow(_label("在所选边界内新建独立设计圆。不按其他图形自动避让，不创建孔或刀路。"
                           + ("先预览并核对外部请求；只能在本机确认。" if external else
                              "中心距是圆心到圆心；边界净距指圆外缘与边界的最小距离。")))
        if not external:
            def number(caption, suffix):
                field = editor._line(form, caption)
                field.setObjectName("industry" + suffix)
                return field
            radius = number("设计圆半径 (mm)", "Radius")
            pitch_x = number("横向中心距 (mm)", "PitchX")
            pitch_y = number("纵向中心距 (mm)", "PitchY")
            gap = number("边界净距 (mm)", "EdgeGap")
            editor._point(dialog, form, guard, "网格锚点", initial=("", ""))
            point_row = form.itemAt(form.rowCount() - 1, QFormLayout.ItemRole.FieldRole).widget()
            anchors = point_row.findChildren(QLineEdit)
            for fld, axis in zip(anchors, ("X", "Y"), strict=True):
                fld.setObjectName("industryAnchor" + axis)

            def inputs():
                return {"radius_mm": _mm(radius), "pitch_mm": [_mm(pitch_x), _mm(pitch_y)],
                        "edge_gap_mm": _mm(gap), "anchor_mm": [_mm(a) for a in anchors]}

        details = _details(form, "industryCircleResults")
        details.setMaximumHeight(105)
        token = None

        def clear():
            nonlocal token
            if token is not None and attached is None:
                commands._drop_industry_circles(token)
            token = None
            details.clear()

        def handle(preview):
            nonlocal token
            if not preview:
                if token is None:
                    raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "请先逐项核对当前的排圆方案。")
                try:
                    return commands._confirm_industry_circles(token)
                except WorkbenchError:
                    window._clear_form_preview(dialog)
                    raise
            if external:
                report = commands.review_industry_circle_preview()
                if report["token"] != attached:
                    raise WorkbenchError("STALE_PREVIEW", "外部排圆提案已更换；请关闭后重新接回。")
            else:
                report = commands.preview_industry_circles(ids, inputs(), epoch, **guard)
            candidate = report["token"]
            try:
                stage = commands._review_industry_circles(candidate)
                by_id = {e.id: e for e in stage.entities}
                overlays = [{"type": "CIRCLE", **geometry_dict(by_id[k].geometry)} for k in report["result_ids"]]
                p = report["preview"]
                spec = p["specification"]
                details.setPlainText(f"边界：{p['boundary_id']}；将新增 {p['count']} 个圆，原边界保留。\n"
                    f"半径 {spec['radius_mm']} mm；横纵中心距 {spec['pitch_mm']} mm；"
                    f"网格锚点 {spec['anchor_mm']} mm；边界净距 {spec['edge_gap_mm']} mm。\n"
                    "按设计方法确定规则网格，不调整已有圆，不作最密填充或全图干涉判断。")
            except Exception:
                if not external:
                    commands._drop_industry_circles(candidate)
                clear()
                raise
            token = candidate
            return {"preview": overlays, "preview_status": "排圆方案已叠加在图上；核对后才能提交。"}

        handle.clear = clear
        if external:
            dialog.finished.connect(lambda *_: commands._drop_industry_circles(attached))
        else:
            dialog.finished.connect(lambda *_: clear())
        return handle
    editor._show("接回外部排圆提案" if external else "边界内规则排圆", configure, preview=True,
                 preview_required=True, expected_context=stamp)
