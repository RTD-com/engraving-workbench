"""Desktop view of the public, single-operation polyline/circle multispan command."""

from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton
from shiboken6 import isValid

from .cam import canonical_digest
from .document import WorkbenchError
from .engraving_region_panel import _id_text
from .geometry import Line
from .offline_recipe_fields import TrialRecipeFields, missing_field_label
from .pocket_multispan import RIM_CIRCLE_SCOPE, RIM_CIRCLE_VERIFICATION
from .pocket_slanted_islands import MODE
from .relief_finishing_panel import _FormVisibility, _text
from .toolpath_model import OFFLINE_RECIPE_SOURCE

PREFIX = "singlePolylineCircle"
PAGE = 48
_MACHINE = {"feed_mm_min": None, "spindle_rpm": None}
_EVIDENCE = (
    "verification", "cutter_clearance_proof", "all_nonadjacent_pairs_checked_per_frame", "outer_winding",
    "outer_geometry_hash", "scanline_axis", "sampled_row_count", "empty_scan_rows", "scan_rows", "scan_spans",
    "depths_mm", "coverage_verified", "residual_material_possible", "machine_ready", "toolpath_exportable",
    "writes_files", "raster_variant", "outer_id", "rim_edge_count", "outer_multispan_scan_rows",
    "original_circle_split_scan_rows", "keepout_buffer", "circle_source", "supports_save", "supports_export",
)
_MOTIONS = {"cut": "切削", "approach": "垂直进刀", "retract": "垂直退刀", "connect": "虚拟空移（非切削）"}


def _require(condition):
    if not condition:
        raise WorkbenchError("PREVIEW_MISMATCH", "返回的证据、工件坐标或分页不属于这次单道复核。")


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _view(context, recipe, recipe_hash, page, offset, prior):
    """Check bindings before presenting the atomic public response; never calculate routes in the widget."""
    if page.get("raster_variant") != RIM_CIRCLE_SCOPE:
        raise WorkbenchError("NOT_MULTISPAN", "此入口只显示经证实的多区间结果。普通单带请使用二维刀路预览；这里未显示切段。")
    rim, island = context["pocket_id"], context["island_ids"][0]
    ids = [rim, island]
    hashes = {k: context[k] for k in ("draft_hash", "region_hash")} | {"recipe_hash": recipe_hash}
    _require(all(page.get(k) == v for k, v in hashes.items())
             and page["document_id"] == context["document_id"] and page["revision"] == context["expected_revision"]
             and page["scope"] == "offline_engraving_region_toolpath" and page["units"] == "mm"
             and page["entity_ids"] == page["source"]["entity_ids"] == ids
             and page["pocket_id"] == page["outer_id"] == rim and page["island_ids"] == [island]
             and page["circle_source"]["entity_id"] == island and page["verification"] == RIM_CIRCLE_VERIFICATION
             and page["source"]["kind"] == OFFLINE_RECIPE_SOURCE and page["intent"] == "clear_reviewed_region"
             and all(page[k] == recipe[k] for k in ("frame", "tool", "stock"))
             and all(page["parameters"][k] == recipe[k] for k in ("mode", "depth_mm", "max_stepdown_mm",
                                                                    "stepover_mm", "safety_z_mm"))
             and page["machine_parameters"] == _MACHINE
             and page["residual_material_possible"] is True and page["outer_multispan_scan_rows"]
             and page["original_circle_split_scan_rows"]
             and all(page[k] is False for k in ("coverage_verified", "machine_ready", "supports_export",
                                                 "supports_save", "toolpath_exportable", "writes_files")))
    model, witness = page["model_hash"], page["scan_witness_hash"]
    _require(_digest(page["s14_model_hash"]) and model == canonical_digest(
        hashes | {"machine_parameters": _MACHINE, "s14_model_hash": page["s14_model_hash"]}))
    _require(witness == canonical_digest({"region_hash": hashes["region_hash"], "recipe_hash": recipe_hash,
                                          "source_ids": ids, **{k: page[k] for k in _EVIDENCE}}))
    total = page["step_count"]
    key = (model, witness, total)
    _require((prior is None or key == prior) and type(total) is int and 0 <= offset < total
             and page["offset"] == offset and len(page["steps"]) == min(PAGE, total-offset)
             and page["next_offset"] == (offset+PAGE if offset+PAGE < total else None))
    ox, oy = recipe["frame"]["origin_drawing_xy_mm"]
    lines, notes = [], []
    depths, spans = page["depths_mm"], page["scan_spans"]

    def sources(labels):
        _require(labels)
        names = []
        for item in labels:
            source, edge = item["entity_id"], item["edge_index"]
            if source == island and edge is None:
                names.append("原圆")
            else:
                _require(source == rim and type(edge) is int and 0 <= edge < page["rim_edge_count"])
                names.append(f"外框边{edge+1}")
        return "、".join(names)

    for i, step in enumerate(page["steps"], offset):
        layer, path = step["path_ref"]
        motion, a, b = step["motion"], step["start_mm"], step["end_mm"]
        _require(step["index"] == i and step["type"] == "line" and step["entity_id"] == rim
                 and step["path_closed"] is False and motion in _MOTIONS and len(a) == len(b) == 3
                 and type(layer) is int and 0 <= layer < len(depths)
                 and type(path) is int and 0 <= path < len(spans))
        src = ""
        if motion == "cut":
            span = spans[path]
            _require(span["path_index"] == path and a[:2] == span["start_work_xy_mm"]
                     and b[:2] == span["end_work_xy_mm"] and a[2] == b[2] == depths[layer])
            src = (f" · 扫描行 {span['scan_row']+1} 第 {span['span_in_travel_order']+1} 段 · "
                   f"{sources(span['start_sources'])} → {sources(span['end_sources'])}")
            lines.append(Line((ox+a[0], oy+a[1]), (ox+b[0], oy+b[1])))
        elif motion == "connect":
            _require(a[2] == b[2] == recipe["safety_z_mm"])
        else:
            _require(a[:2] == b[:2])
        notes.append(f"{i+1} · 层 {layer+1} · {_MOTIONS[motion]} · {tuple(a)} → {tuple(b)}{src}")
    return key, lines, "\n".join(notes)


def open_multispan_review(window, context):
    c = window.commands
    guard = {k: context[k] for k in ("document_id", "expected_revision")}
    if c.guard() != guard or len(context["island_ids"]) != 1:
        return
    source_doc, source_drawing = c.document, c.document.drawing
    widgets = window._command_form("原多段线与单圆岛：多区间单道复核")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(PREFIX+"Dialog")
    dialog.resize(700, 590)
    labels = f"原多段线外框 {_id_text(context['pocket_id'])}　原圆保留区 {_id_text(context['island_ids'][0])}"
    layout.insertWidget(0, _text(PREFIX+"Targets", labels))
    layout.insertWidget(1, _text(PREFIX+"Scope", "只读单道。平底刀、毫米、XY 同向、毛坯顶面 Z=0。"
                                  "图中只标当前页实际切段；虚拟空移不是切削。可能留料，未验证可上机。"))
    inputs = TrialRecipeFields(form, PREFIX)
    status = _text(PREFIX+"Status")
    layout.addWidget(status)
    details = QPlainTextEdit(objectName=PREFIX+"Page")
    details.setReadOnly(True)
    details.setAccessibleName("当前页实际动作、工件 XYZ（mm）及约束两端的原边或原圆")
    layout.addWidget(details, 1)
    row = QHBoxLayout()
    layout.addLayout(row)

    def button(name, caption):
        obj = QPushButton(caption, objectName=PREFIX+name)
        obj.setAutoDefault(False)
        obj.setDefault(False)
        row.addWidget(obj)
        return obj

    check = button("Check", "核对配方")
    trial = button("Preview", "查看多区间切段")
    prev, following = button("Previous", "上一页"), button("Next", "下一页")
    close = button("Close", "关闭")
    serial, busy, ready, bound, pos, next_pos = 0, False, None, None, 0, None

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and c.document is source_doc and c.document.drawing is source_drawing and c.guard() == guard
                and window.isVisible() and dialog.isVisible() and not window.isMinimized() and not dialog.isMinimized())

    def invalidate(*_):
        nonlocal serial, ready, bound, pos, next_pos
        serial += 1
        ready, bound, pos, next_pos = None, None, 0, None
        if isValid(window) and window._operation_form is dialog:
            window.canvas.set_preview()
        if isValid(details):
            details.clear()
            status.clear()
            for obj in (trial, prev, following):
                obj.setEnabled(False)

    def sync():
        if isValid(dialog):
            ok = active() and not busy
            check.setEnabled(ok)
            trial.setEnabled(ok and ready is not None)
            prev.setEnabled(ok and bound is not None and pos > 0)
            following.setEnabled(ok and bound is not None and next_pos is not None)

    def run(kind):
        nonlocal busy, ready, bound, pos, next_pos
        if busy or not active() or (kind != "check" and ready is None):
            return
        if kind == "check":
            invalidate()
        elif kind in ("next", "prev") and (bound is None or (next_pos is None if kind == "next" else pos == 0)):
            return
        generation = serial
        busy = True
        sync()
        try:
            if kind == "check":
                recipe = inputs.recipe(MODE)
                report = c.inspect_engraving_region_recipe(**context, recipe=recipe)
                if generation != serial or not active():
                    return
                _require(report["scope"] == "offline_engraving_region_recipe_review" and report["machine_ready"] is False
                         and report["toolpath_generated"] is False and report["s18_candidate_mode"] == MODE
                         and report["document_id"] == guard["document_id"] and report["revision"] == guard["expected_revision"]
                         and report["entity_ids"] == [context["pocket_id"], *context["island_ids"]]
                         and all(report[k] == context[k] for k in ("draft_hash", "region_hash"))
                         and report["recipe_hash"] == canonical_digest({k: v for k, v in report.items() if k != "recipe_hash"}))
                if report["missing_fields"]:
                    missing = dict.fromkeys(missing_field_label(k) for k in report["missing_fields"])
                    status.setText("缺少：" + "、".join(missing) + "。未试算。")
                else:
                    _require(report["configuration_complete"] is True and report["configuration"] == recipe
                             and report["machine_parameters"] == _MACHINE)
                    ready = recipe, report["recipe_hash"]
                    status.setText("已核对配方，尚未试算。")
                return
            recipe, recipe_hash = ready
            start = next_pos if kind == "next" else max(0, pos-PAGE) if kind == "prev" else 0
            old = None if kind == "first" else bound
            page = c.preview_engraving_region_toolpath(**context, recipe=recipe, recipe_hash=recipe_hash,
                                                       offset=start, limit=PAGE, model_hash=old[0] if old else None)
            if generation != serial or not active():
                return
            key, lines, notes = _view(context, recipe, recipe_hash, page, start, old)
            bound, pos, next_pos = key, start, page["next_offset"]
            details.setPlainText(notes)
            status.setText(f"工件 {recipe['frame']['frame_id']}，原点 {tuple(recipe['frame']['origin_drawing_xy_mm'])} mm。"
                           f"动作 {start+1}–{start+len(page['steps'])}/{key[2]}，共 {len(page['depths_mm'])} 层；"
                           f"原外框多区间 {len(page['outer_multispan_scan_rows'])} 行，原圆两侧有切段 "
                           f"{len(page['original_circle_split_scan_rows'])} 行。本页显示 {len(lines)} 条切段。")
            window._set_form_preview(dialog, lines)
        except (WorkbenchError, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
            if generation == serial and active():
                invalidate()
                reason = str(exc) if isinstance(exc, (WorkbenchError, ValueError)) else "返回结果不完整。"
                status.setText(f"未显示切段：{reason}")
        finally:
            busy = False
            sync()

    def retire():
        invalidate()
        if isValid(check):
            check.setEnabled(False)
            status.setText("工程或选区已变化。请重新打开区域边界复核。")

    dialog._repair_reset = retire
    dialog.preview_hidden.connect(invalidate)
    watcher = _FormVisibility(dialog, window, invalidate)

    def detach(_):
        for obj in (dialog, window):
            if isValid(obj):
                obj.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    inputs.connect_changed(invalidate)
    for obj, kind in ((check, "check"), (trial, "first"), (prev, "prev"), (following, "next")):
        obj.clicked.connect(lambda _=False, k=kind: run(k))
    close.clicked.connect(dialog.reject)
    dialog.open()
    sync()
