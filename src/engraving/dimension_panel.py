"""Read drawing dimensions, or propose a separate, locally confirmed project annotation."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QLineEdit

from .canvas import Canvas
from .dimension_records import MAX_DECIMALS, MAX_PREFIX, project
from .document import WorkbenchError
from .geometry import geometry_type


KINDS = {"coordinate": "点坐标", "length": "曲线长度", "distance": "两点斜距",
         "horizontal": "水平距离", "vertical": "竖直距离", "line_angle": "两直线夹角",
         "three_point_angle": "三点角（第二点为顶点）", "arc_sweep": "弧扫角",
         "curve_length_estimate": "三次样条长度（估算）",
         "radius": "半径", "diameter": "直径", "bounds": "选择集外包框"}
TITLES = {"measure": "临时测量选中对象", "create": "创建关联尺寸标注",
          "update": "更新关联尺寸标注", "remove": "移除关联尺寸标注", "external": "接回外部标注提案"}
_FEATURES = {"LINE": (("请选择特征", None), ("起点", "start"), ("中点", "midpoint"), ("终点", "end")),
             "CIRCLE": (("圆心", "center"),), "ARC": (("圆心", "center"),),
             "ELLIPSE": (("中心", "center"),), "POINT": (("点位", "point"),)}
_POINT_KINDS = {"coordinate", "distance", "horizontal", "vertical", "three_point_angle"}


def _label(text, name):
    w = QLabel(text, objectName=name)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return w


def _kinds(types, persistent):
    n = len(types)
    kinds = []
    if n == 1:
        t = types[0]
        if t in ("CIRCLE", "ARC"):
            kinds += ["radius", "diameter"]
        if t == "ARC":
            kinds.append("arc_sweep")
        if t in ("LINE", "ARC", "CIRCLE", "CURVECHAIN", "POLYLINE"):
            kinds.append("length")
        if not persistent and t in ("BEZIERPATH", "CURVECHAIN"):
            kinds.append("curve_length_estimate")
        if not persistent and t in _FEATURES:
            kinds.append("coordinate")
    elif n == 2:
        if types == ["LINE", "LINE"]:
            kinds.append("line_angle")
        if all(t in _FEATURES for t in types):
            kinds += ["distance", "horizontal", "vertical"]
    elif n == 3 and all(t in _FEATURES for t in types):
        kinds.append("three_point_angle")
    if not persistent:
        kinds.append("bounds")
    return kinds


def _set_name(widget, name):
    widget.setObjectName(name)
    return widget


def _measurement_inputs(editor, form, items, options):
    kind = _set_name(editor._choice(form, "量值", [(KINDS[k], k) for k in options]), "dimensionKind")
    selectors = []
    if any(k in _POINT_KINDS for k in options):
        for index, item in enumerate(items):
            choices = _FEATURES.get(geometry_type(item.geometry), (("不可作为点特征", None),))
            w = editor._choice(form, f"第 {index+1} 个对象特征", choices)
            w.setObjectName("dimensionAnchor" + str(index+1))
            selectors.append(w)

    def sync(*_):
        for w in selectors:
            form.setRowVisible(w, kind.currentData() in _POINT_KINDS)

    kind.currentIndexChanged.connect(sync)
    sync()

    def get():
        k = kind.currentData()
        values = [w.currentData() for w in selectors] if k in _POINT_KINDS else []
        if any(v is None for v in values):
            raise ValueError("请显式选择每一条直线上的起点、中点或终点。")
        return k, values
    return get


def _describe(measurement):
    k, value = measurement["kind"], measurement["value"]
    v = ", ".join(str(x) for x in value) if isinstance(value, (list, tuple)) else str(value)
    if k == "bounds":
        v = "(最小 X、最小 Y、最大 X、最大 Y) = " + v
    elif k == "coordinate":
        v = "(X、Y) = " + v
    if k == "curve_length_estimate":
        return (f"三次样条长度（估算）：{v} mm；数值估算区间 "
                f"[{measurement['lower_estimate_mm']}, {measurement['upper_estimate_mm']}] mm。"
                "非加工精度证明，不可作为持久标注。")
    return f"{KINDS.get(k, k)}：{v} {measurement['unit']}"


def _new_measurement(editor, ids, epoch, stamp, by_id, options):
    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        form.addRow(_label("只读当前图形。不增加工程标注或撤销记录。选择顺序：" +
                           " → ".join(ids), "measurementScope"))
        parameters = _measurement_inputs(editor, form, [by_id[k] for k in ids], options)
        result = _label("", "measurementResult")
        form.addRow(result)

        def read(_):
            kind, anchors = parameters()
            response = editor.commands.review_design_measurement(ids, kind, anchors, epoch, **guard)
            note = _describe(response["measurement"])
            result.setText(note)
            return {"notice": note, "preview_status": "临时测量 · 未写入工程", "preview": []}

        # Replacing inputs must never leave a previous value displayed as current.
        dialog._repair_reset = result.clear
        return read
    editor._show(TITLES["measure"], configure, preview=True, expected_context=stamp)


def open_form(editor, mode):
    window, commands = editor.window, editor.commands
    doc = commands.document
    drawing, ids, epoch, stamp = doc.drawing, list(doc.selection), doc.selection_epoch, window._context_stamp()
    by_id = {e.id: e for e in drawing.entities}
    if len(ids) > 32 or any(k not in by_id for k in ids):
        window.status.setText("请重新选择至多 32 个当前对象。")
        return
    if mode in ("create", "measure") and not ids:
        window.status.setText("请先在画布上选择要测量的对象。")
        return
    types = [geometry_type(by_id[k].geometry) for k in ids]
    options = _kinds(types, mode == "create")
    if mode == "measure":
        return _new_measurement(editor, ids, epoch, stamp, by_id, options)
    if mode == "create" and not options:
        window.status.setText("该选区没有可创建的标量标注。请重新选一条曲线、两个或三个有特征点的对象。")
        return
    matches = [d for d in drawing.dimensions if
               (tuple(k for k in d.ids if k in by_id) if mode == "remove" else d.ids) == tuple(ids)]
    attached_id = None
    if mode == "external":
        try:
            attached = commands.review_design_dimension_preview()
        except WorkbenchError as error:
            window.status.setText(str(error))
            return
        if attached["entity_ids"] != ids or attached["parameters"]["action"] not in ("create", "update", "remove"):
            window.status.setText("提案与当前选区不符，请重新接回。")
            return
        attached_id = attached["dimension_preview_id"]
    if mode in ("update", "remove") and not matches:
        window.status.setText("无匹配标注。请按原顺序选齐关联对象；移除失联标注时，只选尚存的关联对象。")
        return

    def configure(dialog, form, guard):
        dialog._close_on_context_change = True
        dialog.setMinimumWidth(425)
        form.addRow(_label("标注是工程显示信息，不会成为图形或刀路。选区（从前到后）：" +
                           (" → ".join(ids) or "空：仅可移除所有引用均已缺失的标注"), "dimensionScope"))
        choice = None
        if mode in ("update", "remove"):
            variants = []
            for dim in matches:
                row = project(dim, by_id)
                value = row["text"] if row["state"] == "current" else "失联：" + str(row.get("reason") or row["state"])
                variants.append((f"{KINDS[dim.kind]} · {value} · {dim.id}", dim.id))
            choice = _set_name(editor._choice(form, "已有标注", variants), "dimensionTarget")

        parameters = _measurement_inputs(editor, form, [by_id[k] for k in ids], options) if mode == "create" else None
        if mode in ("create", "update"):
            get_point = editor._point(dialog, form, guard, "标注位置", initial=("", ""))
            fields = [next(w for w in dialog.findChildren(QLineEdit)
                           if w.accessibleName() == f"标注位置 {axis} (mm)") for axis in "XY"]
            prefix = _set_name(editor._line(form, "文字前缀"), "dimensionPrefix")
            prefix.setMaxLength(MAX_PREFIX * 2)  # QLineEdit counts UTF-16 pairs, model validates code points
            decimals = _set_name(editor._integer(form, "显示小数位", 2, 0, MAX_DECIMALS), "dimensionDecimals")

            def load_style(*_):
                d = matches[choice.currentIndex()]
                for field, number in zip(fields, d.placement_mm):
                    field.setText(str(number))
                prefix.setText(d.prefix)
                decimals.setValue(d.decimals)
            if mode == "update":
                choice.currentIndexChanged.connect(load_style)
                load_style()

        report = _label("请先预览；确认前不改当前工程。", "dimensionReport")
        form.addRow(report)
        mini = Canvas()
        mini.setObjectName("dimensionProof")
        mini.setAccessibleName("待确认的尺寸标注在设计图上的显示")
        mini.setMinimumHeight(130)
        mini.setMaximumHeight(190)
        mini.setInteractive(False)
        mini.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        mini.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        form.addRow(mini)
        form.setRowVisible(mini, False)
        token = None

        def clear():
            nonlocal token
            if token is not None and attached_id is None:
                commands._drop_design_dimension(token)
            token = None
            report.setText("请先预览；确认前不改当前工程。")
            form.setRowVisible(mini, False)

        def request():
            if mode == "external":
                current = commands.review_design_dimension_preview()
                if current["dimension_preview_id"] != attached_id:
                    raise WorkbenchError("STALE_PREVIEW", "外部提案已被替换，请关闭后重新接回。")
                return current
            spec = {}
            if mode in ("create", "update"):
                xy = list(get_point())
                spec.update(placement_mm=xy, decimals=decimals.value(), prefix=prefix.text())
            if mode == "create":
                kind, anchors = parameters()
                spec.update(kind=kind, anchors=anchors)
            else:
                spec["dimension_id"] = choice.currentData()
            return commands.preview_design_dimension(ids, mode, spec, epoch, **guard)

        def handle(preview):
            nonlocal token
            if not preview:
                if not token:
                    raise WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", "请先核对这一次标注预览。")
                try:
                    return commands._confirm_design_dimension(token)
                except WorkbenchError:
                    window._clear_form_preview(dialog)
                    raise
            proposed = request()
            key = proposed["dimension_preview_id"]
            try:
                stage = commands.review_design_dimension_drawing(key)
                action = proposed["parameters"]["action"]
                target_id = proposed["review"]["dimension_id"]
                original = next((d for d in drawing.dimensions if d.id == target_id), None)
                updated = next((d for d in stage.dimensions if d.id == target_id), None)
                rows = []
                for label, dim in (("原标注", original), ("预览", updated)):
                    if dim is None:
                        rows.append(label + "：无")
                        continue
                    row = project(dim, by_id)
                    text = row["text"] if row["state"] == "current" else f"失联（{row.get('reason') or row['state']}）"
                    rows.append(f"{label}：{text}；位置 {dim.placement_mm} mm；显示 {dim.decimals} 位小数")
                report.setText(TITLES[action] + "（未提交） · " + target_id + "\n" + "\n".join(rows))
                form.setRowVisible(mini, True)
                mini.render(stage, (), fit=True)
                if updated is not None and not mini.fit_dimension_review(updated.id, updated.ids):
                    report.setText(report.text() + "\n位置超出当前显示比例；请核对坐标，不把漏显示当作已验证。")
            except Exception:
                form.setRowVisible(mini, False)
                if attached_id is None:
                    commands._drop_design_dimension(key)
                raise
            token = key
            return {"preview": [], "preview_status": "待本地确认的工程标注；未改变几何或加工。"}

        handle.clear = clear
        if attached_id is None:
            dialog.finished.connect(lambda *_: clear())
        else:
            dialog.finished.connect(lambda *_: commands._drop_design_dimension(attached_id))
        return handle

    editor._show(TITLES[mode], configure, preview=True, preview_required=True, expected_context=stamp)
