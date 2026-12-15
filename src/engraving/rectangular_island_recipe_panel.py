"""Explicit desktop handoff from a verified region to its shared offline island recipe."""

from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget
from shiboken6 import isValid

from .cam import canonical_digest
from .document import WorkbenchError
from .engraving_recipe import _REGION_SOURCE_KEYS
from .geometry import Line, number
from .machining_setup import OFFLINE_TRIAL_SOURCE
from .pocket_convex_island import MODE as CONVEX_LINEAR_ISLAND
from .pocket_l_island import MODE as ORTHOGONAL_L_ISLAND
from .pocket_l_perimeter import (
    MODE as ORTHOGONAL_L_PERIMETER, PAIR_MODE as ORTHOGONAL_L_PERIMETER_PAIR,
    PAIR_VERIFICATION as L_PERIMETER_PAIR_VERIFICATION, VERIFICATION as L_PERIMETER_VERIFICATION,
)
from .pocket_rectangular_island import MODE, PAIR_MODE
from .pocket_u_island import BUFFER as U_ISLAND_BUFFER, MODE as ORTHOGONAL_U_ISLAND, VERIFICATION as U_ISLAND_VERIFICATION
from .relief_finishing_panel import _FormVisibility, _text
from .toolpath_model import Motion, OFFLINE_RECIPE_SOURCE, Toolpath

_PREFIX = "rectangularIslandRecipe"
_L_PERIMETER_VERIFICATIONS = {
    ORTHOGONAL_L_PERIMETER: L_PERIMETER_VERIFICATION,
    ORTHOGONAL_L_PERIMETER_PAIR: L_PERIMETER_PAIR_VERIFICATION,
}
_MISSING = {
    "stock.stock_id": "毛坯 ID", "stock.bounds_work_mm": "毛坯四边",
    "stock.thickness_mm": "料厚", "tool.tool_id": "刀具 ID", "tool.diameter_mm": "刀径",
    "frame.frame_id": "坐标系 ID", "frame.origin_drawing_xy_mm": "图纸工件原点 X/Y",
    "stepover_mm": "扫描步距", "depth_mm": "总深度", "max_stepdown_mm": "每层上限", "safety_z_mm": "虚拟安全 Z",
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


def _require_u_island_snapshot(context, recipe, recipe_hash, operation, report):
    ids = (context["pocket_id"], *context["island_ids"])
    hashes = {key: context[key] for key in ("draft_hash", "region_hash")} | {"recipe_hash": recipe_hash}
    expected = {key: context[key] for key in ("document_id", "pocket_id", "island_ids")} | hashes
    expected |= {"revision": context["expected_revision"], "scope": "offline_engraving_region_toolpath",
                 "operation_id": operation.operation_id, "entity_ids": list(ids), "step_count": len(operation.steps),
                 "units": "mm", "intent": "clear_reviewed_region", "tool": recipe["tool"], "frame": recipe["frame"],
                 "stock": recipe["stock"], "source": operation.source.as_dict()}
    parameters = report.get("parameters")
    if (any(report.get(key) != value for key, value in expected.items())
            or type(parameters) is not dict or parameters.get("mode") != ORTHOGONAL_U_ISLAND
            or len(ids) != 2 or operation.source.entity_ids != ids or operation.source.kind != OFFLINE_RECIPE_SOURCE
            or operation.frame.as_dict() != recipe["frame"] or operation.tool.as_dict() != recipe["tool"]):
        raise WorkbenchError("PREVIEW_MISMATCH", "U 岛切线不属于当前已核对的原对象、工件坐标或配方。")
    model_hash = canonical_digest(Toolpath((operation,)).as_dict())
    if (report.get("s14_model_hash") != model_hash or report.get("model_hash") != canonical_digest(
            hashes | {"machine_parameters": report.get("machine_parameters"), "s14_model_hash": model_hash})):
        raise WorkbenchError("PREVIEW_MISMATCH", "U 岛切线与当前离线模型摘要不符。")
    if (report.get("verification") != U_ISLAND_VERIFICATION or report.get("keepout_buffer") != U_ISLAND_BUFFER
            or report.get("channel_scan_verified") is not True or report.get("coverage_verified") is not False
            or report.get("residual_material_possible") is not True or report.get("machine_ready") is not False):
        raise WorkbenchError("INVALID_TOOLPATH", "未取得进入 U 岛原凹道的可靠离线切线证据。")


def open_recipe_panel(window, context, caption, *, mode):
    names = {MODE: "矩形岛", PAIR_MODE: "双矩形岛",
             CONVEX_LINEAR_ISLAND: "凸直边岛", ORTHOGONAL_L_ISLAND: "正交 L 岛",
             ORTHOGONAL_U_ISLAND: "正交 U 岛",
             ORTHOGONAL_L_PERIMETER: "正交 L 外框与矩形岛",
             ORTHOGONAL_L_PERIMETER_PAIR: "正交 L 外框与双矩形岛"}
    name = names[mode]
    commands = window.commands
    guard = {key: context[key] for key in ("document_id", "expected_revision")}
    if commands.guard() != guard:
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
    }.get(mode, "方角避让会留余料，不保证完整清料。")
    layout.insertWidget(1, _text(_PREFIX + "Scope", "仅离线预览，未验证可加工。" + limits +
                                 "单位 mm，平底刀，图纸与工件 XY 同向，毛坯顶面 Z=0。进给和转速未知。"))
    fields = {}

    def row(title, items):
        inputs = QHBoxLayout()
        for name, label in items:
            field = QLineEdit(objectName=_PREFIX + name)
            field.setAccessibleName(label)
            field.setPlaceholderText(label)
            inputs.addWidget(field, 1)
            fields[name] = field
        form.addRow(title, inputs)

    row("标识", (("StockId", "毛坯 ID"), ("ToolId", "刀具 ID"), ("FrameId", "坐标系 ID")))
    row("毛坯边界（工件 mm）", (("Left", "左"), ("Bottom", "下"), ("Right", "右"), ("Top", "上")))
    row("原点（图纸 mm）", (("OriginX", "工件 X 原点"), ("OriginY", "工件 Y 原点")))
    row("毛坯和刀具（mm）", (("Thickness", "料厚"), ("Diameter", "刀径")))
    row("分层（mm）", (("Depth", "总深度"), ("Stepdown", "每层上限")))
    row("扫描（mm）", (("Stepover", "扫描步距"), ("SafeZ", "虚拟安全 Z")))
    source = QCheckBox("本次输入仅为离线试算值，不是已批准工艺。", objectName=_PREFIX + "TrialSource")
    form.addRow(source)
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    layer = QComboBox(objectName=_PREFIX + "Layer")
    layer.setAccessibleName("要显示的离线深度层")
    layer.setEnabled(False)
    form.addRow("画布切线层", layer)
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
        nonlocal layers
        layers = ()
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

    def use_inputs():
        def text(key):
            return fields[key].text().strip() or None

        def mm(key):
            value = text(key)
            if value is None:
                return None
            try:
                parsed = number(float(value))
                if parsed == 0.0 and not Decimal(value).is_zero():
                    raise ValueError("非零输入不能舍成零")
                return parsed
            except (InvalidOperation, ValueError):
                raise ValueError(f"{fields[key].accessibleName()}须为可表示的有限毫米数值。") from None

        def coords(*keys):
            values = [mm(key) for key in keys]
            return values if None not in values else None

        return {
            "mode": mode, "units": "mm", "stepover_mm": mm("Stepover"), "depth_mm": mm("Depth"),
            "max_stepdown_mm": mm("Stepdown"), "safety_z_mm": mm("SafeZ"),
            "stock": {"stock_id": text("StockId"), "bounds_work_mm": coords("Left", "Bottom", "Right", "Top"),
                      "thickness_mm": mm("Thickness")},
            "tool": {"tool_id": text("ToolId"), "kind": "flat_end", "diameter_mm": mm("Diameter")},
            "frame": {"frame_id": text("FrameId"), "origin_drawing_xy_mm": coords("OriginX", "OriginY"),
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
            "sources": dict.fromkeys(_REGION_SOURCE_KEYS, OFFLINE_TRIAL_SOURCE) if source.isChecked() else {},
        }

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
            recipe = use_inputs()
            result = commands.inspect_engraving_region_recipe(**context, recipe=recipe)
            if generation != expected or not active():
                return
            if (mode in _L_PERIMETER_VERIFICATIONS or mode == ORTHOGONAL_U_ISLAND) and (
                result.get("s18_candidate_mode") != mode or result.get("region_hash") != context["region_hash"]
                or result.get("document_id") != guard["document_id"] or result.get("revision") != guard["expected_revision"]
                or result.get("draft_hash") != context["draft_hash"]
                or result.get("entity_ids") != [context["pocket_id"], *context["island_ids"]]
            ):
                raise WorkbenchError("STALE_ENGRAVING_RECIPE", "配方核对不属于当前已复核的原外框和保留岛。")
            if mode == ORTHOGONAL_U_ISLAND and (
                result.get("scope") != "offline_engraving_region_recipe_review"
                or result.get("toolpath_generated") is not False or result.get("machine_ready") is not False
                or result.get("recipe_hash") != canonical_digest(
                    {key: value for key, value in result.items() if key != "recipe_hash"})
            ):
                raise WorkbenchError("STALE_ENGRAVING_RECIPE", "U 岛配方摘要与当前核对不符。")
            missing = list(dict.fromkeys(
                "离线试算值声明" if key.startswith("sources.") else _MISSING.get(key, key)
                for key in result["missing_fields"]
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

    def show_layer(index):
        if active() and 0 <= index < len(layers):
            window._set_form_preview(dialog, layers[index][1])  # Never changes the viewport transform.
        else:
            clear_overlay()

    def render_preview():
        nonlocal prepared, running, layers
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
                _require_u_island_snapshot(context, recipe, recipe_hash, operation, report)
            groups = {}
            ox, oy = operation.frame.origin
            for step in operation.steps:
                if not isinstance(step, Motion) or step.motion != "cut":
                    continue
                if step.arc is not None or step.path_ref is None or step.start[2] != step.end[2]:
                    raise WorkbenchError("INVALID_TOOLPATH", f"{name}预览应只显示固定深度的直线。")
                if mode in _L_PERIMETER_VERIFICATIONS and step.entity_id != context["pocket_id"]:
                    raise WorkbenchError("INVALID_TOOLPATH", "L 外框分层切线不属于当前指定外框。")
                if mode == ORTHOGONAL_U_ISLAND and (
                    step.entity_id != context["pocket_id"] or step.path_closed is not False or step.start[2] >= 0
                    or step.start[1] != step.end[1] or step.start[0] == step.end[0]
                ):
                    raise WorkbenchError("INVALID_TOOLPATH", "U 岛分层切线须是当前外框内同深度的有限水平扫描段。")
                z, lines = groups.setdefault(step.path_ref[0], (step.start[2], []))
                if z != step.start[2]:
                    raise WorkbenchError("INVALID_TOOLPATH", f"同一{name}层的深度不一致。")
                lines.append(Line((step.start[0] + ox, step.start[1] + oy), (step.end[0] + ox, step.end[1] + oy)))
            if not groups:
                raise WorkbenchError("INVALID_TOOLPATH", f"没有可显示的{name}切线。")
            layers = tuple((z, tuple(lines)) for z, lines in groups.values())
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
            }.get(mode, "")
            status.setText(f"已离线试算 {len(layers)} 层、{report['step_count']} 个动作。"
                           "画布只显示所选层的切线，不显示虚拟连接。" + witness)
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
    for field in fields.values():
        field.textChanged.connect(invalidate)
    source.toggled.connect(invalidate)
    inspect.clicked.connect(check_recipe)
    preview.clicked.connect(render_preview)
    layer.currentIndexChanged.connect(show_layer)
    close.clicked.connect(dialog.reject)
    dialog.open()
    sync()
