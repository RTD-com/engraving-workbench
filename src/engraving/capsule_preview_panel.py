"""Desktop-only presentation of the shared two-stage offline plaque preview."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QFormLayout, QLabel, QLineEdit, QPushButton

from . import storage
from .cam_display import depth_text, lower_bound_text
from .document import WorkbenchError
from .geometry import Arc, Circle, Polyline


MENU_TITLE = "真半圆木牌整件预览…"
LAYER_MENU_TITLE = "按图层预览木牌…"
_LAYER_ROLES = (("outline", "外框"), ("holes", "圆孔"), ("line", "直刻线"), ("arc", "半圆刻纹"))
_LAYER_INSTRUCTION = "请选择外框、圆孔、直刻线和半圆刻纹各自所在的可见图层，无需点选图元。"
_STAGES = ("1 · 半圆刻纹", "2 · 两孔与外形")
_SELECTION = "请选择一个水平长圆外框、两个圆孔和一条横弦半圆。"


def _selected_parts(doc):
    if len(doc.selection) != 4:
        return None
    selected = set(doc.selection)
    visible = {layer.name.casefold() for layer in doc.drawing.layers if layer.visible}
    parts = [e for e in doc.drawing.entities if e.id in selected and e.layer.casefold() in visible]
    outlines = [e for e in parts if isinstance(e.geometry, Polyline) and e.geometry.closed]
    holes = sorted((e for e in parts if isinstance(e.geometry, Circle)),
                   key=lambda e: (*e.geometry.center, e.id))
    arcs = [e for e in parts if isinstance(e.geometry, Arc)]
    if (len(outlines), len(holes), len(arcs)) != (1, 2, 1):
        return None
    return outlines[0], holes, arcs[0]


def open_capsule_preview(window, *, by_layer=False):
    panel = window._make_cam_panel(scroll_settings=True)
    if panel is None:
        return
    dock, layout, form, depth = panel
    stages = ("1 · 横直线与真半圆", _STAGES[1]) if by_layer else _STAGES
    dock.setWindowTitle("加工 · 按图层预览木牌" if by_layer else "加工 · 木牌整件预览")
    dock.setMinimumWidth(238)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    dock.setObjectName("capsuleLayerPreviewDock" if by_layer else "capsuleSemicirclePreviewDock")
    source = QLabel()
    source.setTextFormat(Qt.TextFormat.PlainText)
    source.setWordWrap(True)
    source.setObjectName("capsulePreviewRoles" if by_layer else "capsulePreviewSelection")
    # Keep the potentially long layer summary within the compact settings
    # scroller, leaving the stage, depth, and calculate controls reachable.
    if by_layer:
        form.addRow(source)
    else:
        layout.insertWidget(0, source)

    doc = window.commands.document
    roles = {}
    if by_layer:
        for key, label in _LAYER_ROLES:
            role = roles[key] = QComboBox()
            role.setObjectName(f"capsuleRole_{key}")
            role.setAccessibleName(f"{label}图层")
            role.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            role.setMinimumContentsLength(8)
            form.addRow(f"{label}图层", role)
        source.setText(_LAYER_INSTRUCTION)
    box = (window.commands.measure_bounds(doc.id, list(doc.selection))["bounds"]
           if doc.selection and not by_layer else None)
    stock = ""
    if box:
        edges = (("min_x", -5), ("min_y", -5), ("max_x", 5), ("max_y", 5))
        stock = ", ".join(f"{box[key]+pad:.12g}" for key, pad in edges)
    fields = {}

    def field(key, title, initial, hint="", *, wide=False):
        entry = QLineEdit(str(initial))
        entry.setObjectName(key)
        entry.setAccessibleName(title)
        if hint:
            entry.setPlaceholderText(hint)
        fields[key] = entry
        entry.setCursorPosition(0)
        if wide:
            caption = QLabel(title)
            caption.setBuddy(entry)
            form.addRow(caption)
            form.addRow(entry)
        else:
            form.addRow(title, entry)

    field("work_origin_mm", "工件原点 (mm)", "0, 0", "X, Y")
    field("stock_bounds_mm", "毛坯边界 (mm)", stock, "左, 下, 右, 上（工件坐标）", wide=True)
    field("safety_z_mm", "安全 Z (mm)", 5)
    field("minimum_wall_mm", "最小孔壁 (mm)", 5)
    field("minimum_mark_clearance_mm", "最小刻纹净距 (mm)", 5)
    if by_layer:
        field("minimum_between_marks_mm", "两条刻纹最小净距 (mm)", 1)
    for phase, title, defaults in (("engraving", "刻纹", (2,.5,.5)), ("profile", "轮廓", (4,2.5,1))):
        for key, name, initial in zip(("tool_diameter_mm","depth_mm","max_stepdown_mm"),
                                      ("刀径","终深","单层上限"),defaults,strict=True):
            field(f"{phase}_{key}", f"{title}{name} (mm)", initial)

    picks = QFormLayout()
    stage = QComboBox()
    stage.setObjectName("capsulePreviewStage")
    stage.setAccessibleName("木牌预览阶段")
    stage.addItems(stages)
    picks.addRow("显示阶段", stage)
    picks.addRow("预览深度", depth)
    layout.addLayout(picks)
    run = QPushButton("计算整件预览")
    run.setObjectName("capsulePreviewCalculate")
    layout.addWidget(run)
    save = None
    if by_layer:
        save = QPushButton("另存审图 SVG…")
        save.setObjectName("capsuleReviewSave")
        save.setToolTip("把两个阶段各自选择的深度存成同一张离线审图。不能上机。")
        layout.addWidget(save)
    status = window._cam_status
    status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(status)

    clear_canvas = window._cam_invalidate
    source_stamp = None
    visible_roles = []
    pending = None
    review_args = None
    levels = [0, 0]
    review_epoch = 0
    saving = False
    calculating = False

    def invalidate():
        nonlocal pending, review_args, review_epoch
        pending = review_args = None
        if save is not None:
            levels[:] = [0, 0]
            review_epoch += 1
            save.setEnabled(False)
        with QSignalBlocker(stage), QSignalBlocker(depth):
            stage.setCurrentIndex(-1)
            stage.setEnabled(False)
            depth.setEnabled(False)
            clear_canvas()
        status.setText("请计算离线预览。绿实线为刀心，紫虚线为空移。")
        if by_layer:
            source.setText(_LAYER_INSTRUCTION)

    def chosen_roles():
        return {key: box.currentData() for key, box in roles.items()}

    def check_role_choices():
        chosen = chosen_roles()
        all_set = all(chosen.values())
        unique = all_set and len({name.casefold() for name in chosen.values()}) == len(roles)
        run.setEnabled(unique)
        if not all_set:
            status.setText("请先指定四个可见图层。")
        elif not unique:
            status.setText("四个角色须指定不同图层。")
        return chosen if unique else None

    def role_changed():
        invalidate()
        check_role_choices()

    def refresh_roles(current, same_document):
        nonlocal visible_roles
        visible = sorted((layer.name for layer in current.drawing.layers if layer.visible), key=str.casefold)
        if not same_document or visible != visible_roles:
            previous = chosen_roles() if same_document else {}
            for key, box in roles.items():
                with QSignalBlocker(box):
                    box.clear()
                    box.addItem("请选择图层")
                    for name in visible:
                        box.addItem(name, name)
                        box.setItemData(box.count() - 1, name, Qt.ItemDataRole.ToolTipRole)
                    index = box.findData(previous[key]) if previous.get(key) else -1
                    box.setCurrentIndex(max(0, index))
            visible_roles = visible
        check_role_choices()

    def selection_refresh():
        nonlocal source_stamp
        current = window.commands.document
        stamp = (current.id, current.revision)
        if not by_layer:
            stamp += (frozenset(current.selection),)
        if source_stamp == stamp:
            return
        same_document = source_stamp is not None and source_stamp[0] == current.id
        source_stamp = stamp
        invalidate()
        if by_layer:
            refresh_roles(current, same_document)
            return
        parts = _selected_parts(current)
        run.setEnabled(parts is not None)
        if parts is None:
            source.setText(_SELECTION)
            return
        _, holes, _ = parts
        centers = [f"孔 {i} ({e.geometry.center[0]:.6g}, {e.geometry.center[1]:.6g})"
                   for i,e in enumerate(holes,1)]
        source.setText(f"{'  ·  '.join(centers)} mm\n已选外框、双孔、刻纹。轮廓先孔后外形。")
        status.setText("选区或图纸已更新，请计算整件预览。")

    def redraw(index):
        if pending is None or not 0 <= index < len(stages):
            return
        result = pending["stages"][index]["preview"]
        window._render_cam_level(result, depth, level_index=levels[index])
        depth.setEnabled(True)
        if save is not None:
            save.setEnabled(not saving)
            show_save_depths()
        proof = pending["clearance"]
        limit = "outer_clearance_lower_bound_mm"
        outer = min(proof["line"][limit], proof["semicircle"][limit]) if by_layer else proof[limit]
        clearance = f"刻纹到外壁 ≥ {lower_bound_text(outer)} mm。"
        if by_layer:
            gap = proof["between_marks"]["clearance_lower_bound_mm"]
            clearance += f"\n两条刻纹净距 ≥ {lower_bound_text(gap)} mm。"
        status.setText(f"{stages[index]} · {len(result['levels'])} 层\n{clearance}\n"
                       "绿：刀心；紫虚线：空移。仅离线。")

    def display_roles(result):
        matches = result["roles"]
        types = {"POLYLINE": "闭合外框", "CIRCLE": "圆孔", "LINE": "直线", "ARC": "圆弧"}
        notes = [f"{label}：{matches[key]['layer']} · {len(matches[key]['entities'])} "
                 f"{types[matches[key]['entities'][0]['type']]}" for key, label in _LAYER_ROLES]
        for i, item in enumerate(matches["holes"]["entities"], 1):
            xy = window.commands.get_entity(result["document_id"], item["entity_id"])["center"]
            notes.append(f"孔 {i} ({xy[0]:.6g}, {xy[1]:.6g}) mm")
        source.setText("\n".join(notes))

    def show_save_depths():
        z = [s["preview"]["levels"][i]["z_mm"] for s, i in zip(pending["stages"], levels, strict=True)]
        save.setToolTip(f"另存：刻纹 {depth_text(z[0])} mm，轮廓 {depth_text(z[1])} mm。仅供离线审图。")

    def remember_depth(index):
        nonlocal review_epoch
        phase = stage.currentIndex()
        if pending is None or not 0 <= phase < len(levels):
            return
        if 0 <= index < len(pending["stages"][phase]["preview"]["levels"]) and levels[phase] != index:
            levels[phase] = index
            review_epoch += 1
            show_save_depths()

    def save_review():
        nonlocal saving
        if pending is None or review_args is None or saving:
            return
        shown, args, indexes, epoch = pending, review_args, tuple(levels), review_epoch
        guard = {key: args[key] for key in ("document_id", "expected_revision")}

        def still_current():
            return (window._cam_dock is dock and not dock.isHidden() and pending is shown
                    and review_epoch == epoch and window.commands.guard() == guard)

        if not still_current():
            return
        saving = True
        save.setEnabled(False)
        try:
            filename, _ = QFileDialog.getSaveFileName(
                window, "另存木牌离线审图", str(window.workspace / "木牌-离线审图.svg"), "SVG 审图 (*.svg)",
                options=QFileDialog.Option.DontConfirmOverwrite,
            )
            if not filename:
                return
            if not still_current():
                raise WorkbenchError("STALE_PREVIEW", "预览或深度已变化，请确认后再另存。")
            report = window.commands.render_capsule_plate_layer_review(
                **args, engraving_level_index=indexes[0], profile_level_index=indexes[1])
            expected = [(s["preview"]["plan_hash"], i, s["preview"]["levels"][i]["z_mm"])
                        for s, i in zip(shown["stages"], indexes, strict=True)]
            actual = [(s["plan_hash"], s["level_index"], s["z_mm"]) for s in report["stages"]]
            if (not still_current() or report["document_id"] != guard["document_id"]
                    or report["revision"] != guard["expected_revision"] or actual != expected):
                raise WorkbenchError("STALE_PREVIEW", "审图与当前预览不一致，请重新计算。")
            target = storage.write_capsule_review_svg(report, Path(filename), window.workspace)
            status.setText(f"已另存 {target.name}。仅供离线审图，不能上机。")
        except WorkbenchError as error:
            if window._cam_dock is dock and not dock.isHidden():
                status.setText(str(error))
        finally:
            saving = False
            if window._cam_dock is dock:
                save.setEnabled(pending is not None and not dock.isHidden())

    def calculate():
        nonlocal pending, review_args, calculating
        if calculating or window._cam_dock is not dock or dock.isHidden():
            return
        invalidate()
        guard, epoch = window.commands.guard(), window._cam_epoch
        if by_layer:
            chosen = check_role_choices()
            if chosen is None:
                return
        else:
            parts = _selected_parts(window.commands.document)
            if parts is None:
                status.setText(_SELECTION)
                return
            outline, holes, arc = parts
        calculating = True
        try:
            args = {}
            for key, entry in fields.items():
                raw = entry.text().replace("，", ",")
                try:
                    if key in ("work_origin_mm", "stock_bounds_mm"):
                        values = [float(value) for value in raw.split(",")]
                        if len(values) != (2 if key == "work_origin_mm" else 4):
                            raise ValueError()
                        args[key] = values
                    else:
                        args[key] = float(raw)
                except (ValueError, OverflowError) as error:
                    raise ValueError(f"请检查{entry.accessibleName()}的数值。") from error
            for name in ("engraving", "profile"):
                args[name] = {key: args.pop(f"{name}_{key}")
                              for key in ("tool_diameter_mm","depth_mm","max_stepdown_mm")}
            if by_layer:
                args = dict(role_layers=chosen, **args, **guard)
                result = window.commands.preview_capsule_plate_by_role_layers(**args)
            else:
                result = window.commands.preview_capsule_plate_semicircle_then_profile(
                    outline_entity_id=outline.id, hole_entity_ids=[hole.id for hole in holes],
                    engraving_entity_id=arc.id, **args, **guard)
        except (ValueError, OverflowError, WorkbenchError) as error:
            if window._cam_context(dock, epoch, guard):
                status.setText(str(error))
            return
        finally:
            calculating = False
        if not window._cam_context(dock, epoch, guard):
            return
        if by_layer:
            display_roles(result)
            review_args = args
        pending = result
        stage.setEnabled(True)
        stage.setCurrentIndex(0)

    window._cam_invalidate = invalidate
    window._cam_selection_refresh = selection_refresh
    stage.currentIndexChanged.connect(redraw)
    run.clicked.connect(calculate)
    if save is not None:
        depth.currentIndexChanged.connect(remember_depth)
        save.clicked.connect(save_review)
    for entry in fields.values():
        entry.textChanged.connect(role_changed if by_layer else invalidate)
    for box in roles.values():
        box.currentIndexChanged.connect(role_changed)
    selection_refresh()
    dock.show()
