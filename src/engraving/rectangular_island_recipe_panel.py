"""Explicit desktop handoff from a verified region to its shared offline island recipe."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QTabWidget, QVBoxLayout, QWidget
from shiboken6 import isValid

from .cam import canonical_digest
from .document import WorkbenchError
from .engraving_recipe import require_u_island_snapshot
from .geometry import Line
from .offline_recipe_fields import TrialRecipeFields, missing_field_label
from .pocket_convex_island import MODE as CONVEX_LINEAR_ISLAND
from .pocket_l_island import MODE as ORTHOGONAL_L_ISLAND
from .pocket_l_perimeter import (
    MODE as ORTHOGONAL_L_PERIMETER, PAIR_MODE as ORTHOGONAL_L_PERIMETER_PAIR,
    PAIR_VERIFICATION as L_PERIMETER_PAIR_VERIFICATION, VERIFICATION as L_PERIMETER_VERIFICATION,
)
from .pocket_mixed_islands import BUFFER as MIXED_BUFFER, MODE as MIXED_ISLANDS, VERIFICATION as MIXED_VERIFICATION
from .pocket_rectangular_island import MODE, PAIR_MODE
from .pocket_u_island import MODE as ORTHOGONAL_U_ISLAND
from .relief_finishing_panel import _FormVisibility, _text
from .toolpath_model import Motion, OFFLINE_RECIPE_SOURCE, PathOperation, Toolpath

_PREFIX = "rectangularIslandRecipe"
_L_PERIMETER_VERIFICATIONS = {
    ORTHOGONAL_L_PERIMETER: L_PERIMETER_VERIFICATION,
    ORTHOGONAL_L_PERIMETER_PAIR: L_PERIMETER_PAIR_VERIFICATION,
}


def _require_l_perimeter_snapshot(mode, context, recipe, recipe_hash, operation, report):
    hashes = {key: context[key] for key in ("draft_hash", "region_hash")} | {"recipe_hash": recipe_hash}
    expected = {key: context[key] for key in ("document_id", "pocket_id", "island_ids")} | hashes
    expected |= {"revision": context["expected_revision"],
                 "scope": "offline_engraving_region_toolpath", "operation_id": operation.operation_id}
    ids = (context["pocket_id"], *context["island_ids"])
    dual = mode == ORTHOGONAL_L_PERIMETER_PAIR
    digest, parameters = report.get("model_hash"), report.get("parameters")
    if (any(report.get(key) != value for key, value in expected.items())
            or type(parameters) is not dict or parameters.get("mode") != mode
            or len(ids) != (3 if dual else 2) or operation.source.entity_ids != ids
            or report.get("step_count") != len(operation.steps)
            or operation.source.kind != OFFLINE_RECIPE_SOURCE or operation.frame.as_dict() != recipe["frame"]
            or type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)):
        raise WorkbenchError("PREVIEW_MISMATCH", "L 外框切线不属于当前已核对的原对象、坐标系或配方。")
    if dual and (report.get("entity_ids") != list(ids) or operation.source.as_dict() != report.get("source")
                 or operation.frame.as_dict() != report.get("frame") or operation.tool.as_dict() != recipe["tool"]
                 or operation.tool.as_dict() != report.get("tool")
                 or digest != canonical_digest(hashes | {"machine_parameters": report.get("machine_parameters"),
                                                         "s14_model_hash": report.get("s14_model_hash")})):
        raise WorkbenchError("PREVIEW_MISMATCH", "L 外框双岛切线的原对象、刀具、工件坐标或预览摘要不符。")
    if (report.get("verification") != _L_PERIMETER_VERIFICATIONS[mode]
            or report.get("both_outer_arms_scanned") is not True
            or report.get("coverage_verified") is not False or report.get("residual_material_possible") is not True
            or report.get("machine_ready") is not False):
        raise WorkbenchError("INVALID_TOOLPATH", "未取得正交 L 外框两条原臂的可靠离线切线证据。")
    if dual and report.get("two_sided_island_scan_verified_ids") != context["island_ids"]:
        raise WorkbenchError("INVALID_TOOLPATH", "未取得当前两个原矩形岛各自两侧、按指定 ID 顺序的切线证据。")


def _require_mixed_snapshot(context, recipe, recipe_hash, operation, report, roles):
    hashes = {key: context[key] for key in ("draft_hash", "region_hash")} | {"recipe_hash": recipe_hash}
    islands = context["island_ids"]
    ids = (context["pocket_id"], *islands)
    if not isinstance(operation, PathOperation):
        raise WorkbenchError("PREVIEW_MISMATCH", "混合岛必须使用当前单道 S14 离线模型。")
    expected = {key: context[key] for key in ("document_id", "pocket_id", "island_ids")} | hashes
    expected |= {"scope": "offline_engraving_region_toolpath", "revision": context["expected_revision"],
                 "operation_id": operation.operation_id, "entity_ids": list(ids), "step_count": len(operation.steps),
                 "units": "mm", "intent": "clear_reviewed_region", "stock": recipe["stock"], "tool": recipe["tool"],
                 "frame": recipe["frame"], "source": operation.source.as_dict(),
                 "machine_parameters": {"feed_mm_min": None, "spindle_rpm": None}}
    parameters = {"mode": MIXED_ISLANDS, "compensation": "none", "tool_diameter_mm": recipe["tool"]["diameter_mm"],
                  "work_origin_mm": recipe["frame"]["origin_drawing_xy_mm"], "stock_bounds_mm": recipe["stock"]["bounds_work_mm"],
                  **{key: recipe[key] for key in ("stepover_mm", "depth_mm", "max_stepdown_mm", "safety_z_mm")}}
    typed_hash = canonical_digest(Toolpath((operation,)).as_dict())
    model_hash = canonical_digest(hashes | {"machine_parameters": expected["machine_parameters"],
                                           "s14_model_hash": typed_hash})
    if (any(report.get(key) != value for key, value in expected.items())
            or report.get("s14_model_hash") != typed_hash or report.get("model_hash") != model_hash
            or report.get("parameters") != parameters or operation.source.entity_ids != ids
            or operation.source.kind != OFFLINE_RECIPE_SOURCE or operation.frame.as_dict() != recipe["frame"]
            or operation.tool.as_dict() != recipe["tool"]):
        raise WorkbenchError("PREVIEW_MISMATCH", "混合岛切线不属于当前已核的原对象、配置或完整离线模型。")
    if (report.get("verification") != MIXED_VERIFICATION or report.get("keepout_buffer") != MIXED_BUFFER
            or report.get("two_sided_island_scan_verified_ids") != islands
            or roles.get(report.get("rectangular_island_id")) != "rectangle"
            or roles.get(report.get("orthogonal_l_island_id")) != "orthogonal_l"
            or report.get("concavity_scan_verified") is not True or report.get("coverage_verified") is not False
            or report.get("residual_material_possible") is not True or report.get("machine_ready") is not False):
        raise WorkbenchError("INVALID_TOOLPATH", "未证实本次原矩形岛与正交 L 岛两侧及原凹角的实际切线。")


def open_recipe_panel(window, context, caption, *, mode, mixed_roles=None):
    names = {MODE: "矩形岛", PAIR_MODE: "双矩形岛",
             CONVEX_LINEAR_ISLAND: "凸直边岛", ORTHOGONAL_L_ISLAND: "正交 L 岛",
             ORTHOGONAL_U_ISLAND: "正交 U 岛",
             ORTHOGONAL_L_PERIMETER: "正交 L 外框与矩形岛",
             ORTHOGONAL_L_PERIMETER_PAIR: "正交 L 外框与双矩形岛", MIXED_ISLANDS: "矩形与正交 L 混合岛"}
    name = names[mode]
    commands = window.commands
    guard = {key: context[key] for key in ("document_id", "expected_revision")}
    if commands.guard() != guard or (mode == MIXED_ISLANDS and (
            type(mixed_roles) is not dict or list(mixed_roles) != context["island_ids"]
            or set(mixed_roles.values()) != {"rectangle", "orthogonal_l"})):
        return
    widgets = window._command_form(f"{name}离线配方（只读）")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(610, 530)
    tabs = None
    if mode in (PAIR_MODE, ORTHOGONAL_L_PERIMETER, ORTHOGONAL_L_PERIMETER_PAIR):
        outer_layout = layout
        outer_layout.removeItem(form)
        tabs = QTabWidget(objectName="rectangularIslandProbeTabs")
        outer_layout.addWidget(tabs, 1)
        recipe_page = QWidget(tabs)
        layout = QVBoxLayout(recipe_page)
        layout.addLayout(form)
        tabs.addTab(recipe_page, "配方与分层刀路")
    layout.insertWidget(0, _text(_PREFIX + "Targets", caption))
    limits = {
        CONVEX_LINEAR_ISLAND: "沿原斜边作保守方形外扩，可能留余料，不保证完整覆盖或清料。",
        ORTHOGONAL_L_ISLAND: "外框按刀具内缩，岛的两条原臂分别作保守方形外扩，可能留余料，不保证完整覆盖。",
        ORTHOGONAL_U_ISLAND: "U 岛底部和两条原臂各作保守方形外扩，保留真实凹道。可能留余料，不保证完整覆盖。",
        ORTHOGONAL_L_PERIMETER: "真实 L 外框的缺角与原矩形岛都留保守方角缓冲，可能留余料，不保证完整覆盖。",
        ORTHOGONAL_L_PERIMETER_PAIR: "真实 L 外框的缺角与两个原矩形岛都留保守方角缓冲，可能留余料，不保证完整覆盖。",
        MIXED_ISLANDS: "矩形岛和 L 岛两条原臂各留方角缓冲，不用外接矩形封住真实凹角。可能留余料，不保证完整覆盖。",
    }.get(mode, "方角避让会留余料，不保证完整清料。")
    layout.insertWidget(1, _text(_PREFIX + "Scope", "仅离线预览，未验证可加工。" + limits +
                                 "单位 mm，平底刀，图纸与工件 XY 同向，毛坯顶面 Z=0。进给和转速未知。"))
    inputs = TrialRecipeFields(form, _PREFIX)
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    layer = QComboBox(objectName=_PREFIX + "Layer")
    layer.setAccessibleName("要显示的离线深度层")
    layer.setEnabled(False)
    form.addRow("画布切线层", layer)
    cut_row = row_detail = None
    if mode == MIXED_ISLANDS:
        cut_row = QComboBox(objectName=_PREFIX + "CutRow")
        cut_row.setAccessibleName("所选深度层的一行实际切线")
        cut_row.setEnabled(False)
        form.addRow("实际切线行", cut_row)
        form.labelForField(cut_row).setBuddy(cut_row)
        row_detail = _text(_PREFIX + "CutRowDetail")
        layout.addWidget(row_detail)
    buttons = QHBoxLayout()
    buttons.addStretch()

    def button(name, label, row=buttons, *, prefix=_PREFIX):
        item = QPushButton(label, objectName=prefix + name)
        item.setAutoDefault(False)
        item.setDefault(False)
        row.addWidget(item)
        return item

    inspect = button("Inspect", "核对配方")
    preview = button("Preview", "试算并显示刀路")
    if tabs is None:
        close = button("Close", "关闭")
    else:
        probe_button = button("Toggle", "样点复核…", prefix="rectangularIslandProbe")
        probe_button.setEnabled(False)
        if mode == ORTHOGONAL_L_PERIMETER_PAIR:
            cell_button = button("Toggle", "整格复核…", prefix="rectangularIslandCell")
            cell_button.setEnabled(False)
        footer = QHBoxLayout()
        footer.addStretch()
        close = button("Close", "关闭", footer)
        outer_layout.addLayout(footer)
    preview.setEnabled(False)
    layout.addLayout(buttons)
    generation = 0
    running = False
    prepared = None
    layers = ()
    rows_by_layer = ()

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.guard() == guard and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    probes = cells = None
    if tabs is not None:
        from .rectangular_island_probe_panel import RectangularIslandProbePanel

        probes = RectangularIslandProbePanel(commands, context, active, tabs)
        tabs.addTab(probes, "样点复核")
        tabs.setTabEnabled(1, False)
        tabs.currentChanged.connect(lambda _: probes.view_changed())

        def open_probes():
            if not running and active() and probes.has_preview:
                tabs.setCurrentIndex(1)

        probe_button.clicked.connect(open_probes)

        if mode == ORTHOGONAL_L_PERIMETER_PAIR:
            from .rectangular_island_cell_panel import RectangularIslandCellPanel

            cells = RectangularIslandCellPanel(commands, context, active, tabs)
            cell_tab = tabs.addTab(cells, "整格复核")
            tabs.setTabEnabled(cell_tab, False)
            tabs.currentChanged.connect(lambda _: cells.view_changed())

            def open_cells():
                if not running and active() and cells.has_preview:
                    tabs.setCurrentIndex(cell_tab)

            cell_button.clicked.connect(open_cells)

    def clear_overlay():
        if isValid(window) and window._operation_form is dialog:
            window.canvas.set_preview()

    def clear_layer():
        nonlocal layers, rows_by_layer
        layers = rows_by_layer = ()
        if cut_row is not None and isValid(cut_row):
            with QSignalBlocker(cut_row):
                cut_row.clear()
            cut_row.setEnabled(False)
            row_detail.clear()
        if probes is not None:
            probes.clear_preview()
            if isValid(tabs):
                tabs.setTabEnabled(1, False)
                probe_button.setEnabled(False)
        if cells is not None:
            cells.clear_preview()
            if isValid(tabs):
                tabs.setTabEnabled(cell_tab, False)
                cell_button.setEnabled(False)
        if isValid(layer):
            with QSignalBlocker(layer):
                layer.clear()
            layer.setEnabled(False)
        clear_overlay()

    def invalidate(*_):
        nonlocal prepared, generation
        generation += 1
        prepared = None
        clear_layer()
        if isValid(status):
            status.clear()
        if isValid(preview):
            preview.setEnabled(False)

    def retire():
        invalidate()
        if isValid(inspect):
            inspect.setEnabled(False)

    def sync():
        if not isValid(dialog):
            return
        ok = active() and not running
        inspect.setEnabled(ok)
        preview.setEnabled(ok and prepared is not None)
        if probes is not None:
            eligible = ok and probes.has_preview
            tabs.setTabEnabled(1, eligible)
            probe_button.setEnabled(eligible)
            probes.sync()
        if cells is not None:
            eligible = ok and cells.has_preview
            tabs.setTabEnabled(cell_tab, eligible)
            cell_button.setEnabled(eligible)
            cells.sync()

    def check_recipe():
        nonlocal prepared, running
        if running or not active():
            return
        invalidate()
        expected = generation
        running = True
        sync()
        try:
            recipe = inputs.recipe(mode)
            result = commands.inspect_engraving_region_recipe(**context, recipe=recipe)
            if generation != expected or not active():
                return
            if (mode in _L_PERIMETER_VERIFICATIONS or mode in (ORTHOGONAL_U_ISLAND, MIXED_ISLANDS)) and (
                result.get("s18_candidate_mode") != mode or result.get("region_hash") != context["region_hash"]
                or result.get("document_id") != guard["document_id"] or result.get("revision") != guard["expected_revision"]
                or result.get("draft_hash") != context["draft_hash"]
                or result.get("entity_ids") != [context["pocket_id"], *context["island_ids"]]
            ):
                raise WorkbenchError("STALE_ENGRAVING_RECIPE", "配方核对不属于当前已复核的原外框和保留岛。")
            if mode in (ORTHOGONAL_U_ISLAND, MIXED_ISLANDS) and (
                result.get("scope") != "offline_engraving_region_recipe_review"
                or result.get("toolpath_generated") is not False or result.get("machine_ready") is not False
                or result.get("recipe_hash") != canonical_digest(
                    {key: value for key, value in result.items() if key != "recipe_hash"})
            ):
                hint = "U 岛" if mode == ORTHOGONAL_U_ISLAND else "混合岛"
                raise WorkbenchError("STALE_ENGRAVING_RECIPE", f"{hint}配方摘要与当前核对不符。")
            if mode == MIXED_ISLANDS and not result["missing_fields"] and (
                    result.get("configuration") != recipe or result.get("configuration_complete") is not True
                    or result.get("machine_parameters") != {"feed_mm_min": None, "spindle_rpm": None}):
                raise WorkbenchError("STALE_ENGRAVING_RECIPE", "混合岛配方核对未绑定本次明确填写的值。")
            missing = list(dict.fromkeys(
                missing_field_label(key) for key in result["missing_fields"]
            ))
            if missing:
                status.setText("缺少：" + "、".join(missing) + "。未计算刀路。")
            else:
                prepared = recipe, result["recipe_hash"]
                status.setText("配方字段齐全，尚未计算刀路。请另点「试算并显示刀路」。")
        except (ValueError, WorkbenchError) as error:
            if generation == expected and active():
                status.setText(f"未核对配方：{error}")
        finally:
            running = False
            sync()

    def show_row(*_):
        if not active() or not 0 <= layer.currentIndex() < len(rows_by_layer):
            clear_overlay()
            return
        rows = rows_by_layer[layer.currentIndex()]
        row = cut_row.currentData()
        if row is not None and (type(row) is not int or not 0 <= row < len(rows)):
            row_detail.clear()
            clear_overlay()
            return
        if row is None:
            lines = layers[layer.currentIndex()][1]
            count = sum(len(cuts) == 3 for _, cuts in rows)
            row_detail.setText(f"本层共有 {len(rows)} 行，其中 {count} 行有三段实际切线；可单独选一行核对。")
        else:
            y, lines = rows[row]
            row_detail.setText(f"工件 Y {y} mm：{len(lines)} 段实际切线。段与段之间不是切削。")
        window._set_form_preview(dialog, lines)

    def show_layer(index):
        if not active() or not 0 <= index < len(layers):
            clear_overlay()
            return
        if cut_row is None:
            window._set_form_preview(dialog, layers[index][1])  # Never changes the viewport transform.
            return
        with QSignalBlocker(cut_row):
            cut_row.clear()
            cut_row.addItem("全部本层切线", None)
            for i, (y, lines) in enumerate(rows_by_layer[index]):
                cut_row.addItem(f"第 {i+1} 行 · 工件 Y {y} mm · {len(lines)} 段", i)
            cut_row.setCurrentIndex(0)
        cut_row.setEnabled(True)
        show_row()

    def render_preview():
        nonlocal prepared, running, layers, rows_by_layer
        if running or prepared is None or not active():
            return
        recipe, recipe_hash = prepared
        expected = generation
        running = True
        clear_layer()
        sync()
        try:
            operation, report = commands._engraving_region_toolpath_snapshot(
                **context, recipe=recipe, recipe_hash=recipe_hash,
            )
            if generation != expected or not active():
                return
            if mode == ORTHOGONAL_L_ISLAND and report.get("concavity_scan_verified") is not True:
                raise WorkbenchError("INVALID_TOOLPATH", "未证实有离线切线进入原凹角。")
            if mode in _L_PERIMETER_VERIFICATIONS:
                _require_l_perimeter_snapshot(mode, context, recipe, recipe_hash, operation, report)
            if mode == ORTHOGONAL_U_ISLAND:
                require_u_island_snapshot(context, recipe, recipe_hash, operation, report)
            if mode == MIXED_ISLANDS:
                _require_mixed_snapshot(context, recipe, recipe_hash, operation, report, mixed_roles)
            groups, grouped_rows = {}, {}
            ox, oy = operation.frame.origin
            for step in operation.steps:
                if not isinstance(step, Motion) or step.motion != "cut":
                    continue
                if step.arc is not None or step.path_ref is None or step.start[2] != step.end[2]:
                    raise WorkbenchError("INVALID_TOOLPATH", f"{name}预览应只显示固定深度的直线。")
                if mode in _L_PERIMETER_VERIFICATIONS and step.entity_id != context["pocket_id"]:
                    raise WorkbenchError("INVALID_TOOLPATH", "L 外框分层切线不属于当前指定外框。")
                if mode in (ORTHOGONAL_U_ISLAND, MIXED_ISLANDS) and (
                    step.entity_id != context["pocket_id"] or step.path_closed is not False or step.start[2] >= 0
                    or step.start[1] != step.end[1] or step.start[0] == step.end[0]
                ):
                    raise WorkbenchError("INVALID_TOOLPATH", f"{name}分层切线须是当前外框内同深度的有限水平扫描段。")
                z, lines = groups.setdefault(step.path_ref[0], (step.start[2], []))
                if z != step.start[2]:
                    raise WorkbenchError("INVALID_TOOLPATH", f"同一{name}层的深度不一致。")
                line = Line((step.start[0] + ox, step.start[1] + oy), (step.end[0] + ox, step.end[1] + oy))
                lines.append(line)
                if mode == MIXED_ISLANDS:
                    grouped_rows.setdefault(step.path_ref[0], {}).setdefault(step.start[1], []).append(line)
            if not groups:
                raise WorkbenchError("INVALID_TOOLPATH", f"没有可显示的{name}切线。")
            layers = tuple((z, tuple(lines)) for z, lines in groups.values())
            rows_by_layer = tuple(tuple((y, tuple(lines)) for y, lines in rows.items())
                                  for rows in grouped_rows.values())
            with QSignalBlocker(layer):
                for i, (z, _) in enumerate(layers, 1):
                    layer.addItem(f"第 {i} 层 · Z {z:g} mm")
                layer.setCurrentIndex(0)
            layer.setEnabled(True)
            witness = {
                ORTHOGONAL_L_ISLAND: "本次有切线进入原凹角，不代表完整覆盖。",
                ORTHOGONAL_U_ISLAND: "本次有实际切线进入 U 岛原凹道，不代表完整覆盖。",
                ORTHOGONAL_L_PERIMETER: "已验证两条原臂延伸区各有切线，不代表完整覆盖。",
                ORTHOGONAL_L_PERIMETER_PAIR: "已验证两条原臂延伸区和每个原矩形岛的两侧均有实际切线，不代表完整覆盖。",
                MIXED_ISLANDS: "两岛各有两侧实际切线，且有切线进入原 L 岛凹角，不代表完整覆盖。",
            }.get(mode, "")
            status.setText(f"已离线试算 {len(layers)} 层、{report['step_count']} 个动作。"
                           "画布只显示所选层的切线，不显示虚拟连接。" + witness
                           + (f"\n当前试算摘要：{report['model_hash']}" if mode == MIXED_ISLANDS else ""))
            show_layer(0)
            if probes is not None and generation == expected and active():
                probes.set_preview(recipe, recipe_hash, report)
            if cells is not None and generation == expected and active():
                cells.set_preview(recipe, recipe_hash, report)
        except WorkbenchError as error:
            if generation == expected and active():
                prepared = None
                status.setText(f"未生成刀路：{error} 请重新核对配方。")
        finally:
            running = False
            sync()

    dialog._repair_reset = retire
    dialog.preview_hidden.connect(invalidate)
    watcher = _FormVisibility(dialog, window, invalidate)

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    inputs.connect_changed(invalidate)
    inspect.clicked.connect(check_recipe)
    preview.clicked.connect(render_preview)
    layer.currentIndexChanged.connect(show_layer)
    if cut_row is not None:
        cut_row.currentIndexChanged.connect(show_row)
    close.clicked.connect(dialog.reject)
    dialog.open()
    sync()
