"""Read-only desktop entry to the public v21 four-LINE declaration and S22 probes."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QPlainTextEdit
from shiboken6 import isValid

from . import cam, rectangle_contour_plan as plan, rectangle_contour_toolpath
from .capsule_contour_panel import _button, _combo, _shown, _watch
from .document import WorkbenchError
from .nominal_point_table import fill_point_table, point_table
from .rectangular_island_probe_panel import _points
from .relief_finishing_panel import _text

MENU_TITLE = "已存四线矩形：样点复核…"
_PREFIX = "rectangleContourPoints"
_LIMITS = ("active_cam_operation", "supports_export", "writes_files", "machine_ready")


def _bind_review(page, record, guard):
    recipe = record["recipe"]
    identity = {"scope": plan.REVIEW_SCOPE, "record_schema_version": plan.VERSION,
                "document_id": guard["document_id"], "revision": guard["expected_revision"],
                "plan_id": record["id"], "name": record["name"], "record_hash": record["record_hash"],
                "current_model_hash": page.get("current_model_hash")}
    expected = identity | {"status": "recalculated", "units": "mm", "source_preview_scope": rectangle_contour_toolpath.SCOPE,
                           "source_edges": recipe["edges"], "frame": recipe["setup"]["frame"],
                           "tool": recipe["setup"]["tool"], "stock": recipe["setup"]["stock"], "parameters": recipe["spec"]}
    if (page.get("review_hash") != cam.canonical_digest(identity) or any(page.get(k) != v for k, v in expected.items())
            or any(page.get(k) is not False for k in _LIMITS)):
        raise WorkbenchError("PREVIEW_MISMATCH", "复算不属于选定声明、工件坐标系或当前工程修订。")


def _bind_points(result, page, points):
    expected = {k: page[k] for k in ("document_id", "revision", "plan_id", "name", "record_hash", "operation_id",
                                      "source_edges", "frame", "tool", "source_preview_scope")}
    expected.update(scope=plan.PROBE_SCOPE, source_review_hash=page["review_hash"],
                    source_model_hash=page["current_model_hash"], evaluated_motion="cut_only",
                    stock={k: page["stock"][k] for k in ("stock_id", "bounds_work_mm", "thickness_mm")},
                    safety_z_mm=page["parameters"]["safety_z_mm"], point_count=len(points), units="mm")
    if (any(result.get(k) != v for k, v in expected.items())
            or any(result.get(k) is not False for k in (*_LIMITS, "coverage_verified", "physical_verified"))
            or result.get("probe_hash") != cam.canonical_digest({k: v for k, v in result.items() if k != "probe_hash"})
            or not result.get("frames") or any([s["xy_mm"] for s in f["samples"]] != points for f in result["frames"])):
        raise WorkbenchError("PREVIEW_MISMATCH", "样点报告与选定声明、复算或所填坐标不符。")


def open_rectangle_contour_points(window):
    widgets = window._command_form("已存四线矩形 · 离线样点复核")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(815, 535)
    c, guard = window.commands, window.commands.guard()
    records = _combo("Plan", "请选择工程内已存的四线矩形方案", prefix=_PREFIX)
    reload = _button("Reload", "读取已存声明", prefix=_PREFIX)
    records.setAccessibleName("明确选择本工程内已存的四线矩形方案")
    form.addRow("具名方案", records)
    form.addRow("", reload)
    source = _text(_PREFIX + "Source")
    source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(source)
    points = QPlainTextEdit(objectName=_PREFIX + "Input")
    points.setPlaceholderText("每行一个工件 X, Y（单位 mm），最多 16 点；没有默认点。")
    points.setAccessibleName("明确的工件 XY 样点，每行一点，毫米")
    points.setMaximumHeight(74)
    points.setTabChangesFocus(True)
    layout.addWidget(points)
    inspect = _button("Inspect", "复算声明并复核已填样点", prefix=_PREFIX)
    layout.addWidget(inspect, alignment=Qt.AlignmentFlag.AlignLeft)
    status = _text(_PREFIX + "Status")
    layout.addWidget(status)
    frame = _combo("Frame", "请选择复核帧", prefix=_PREFIX)
    frame.setAccessibleName("原料顶或指定层结束后的已核样点")
    layout.addWidget(frame)
    table = point_table(_PREFIX + "Table")
    layout.addWidget(table, 1)
    detail = _text(_PREFIX + "Detail")
    detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(detail)
    layout.addWidget(_text(_PREFIX + "Scope", "只核实际切段在明确样点处的名义高度；不计进退刀或虚拟空移。"
                           "不证明点间覆盖、真实去料或上机安全，不生成文件。"))
    layout.addWidget(_text("error"))
    close = _button("Close", "关闭", prefix=_PREFIX)
    layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    meta = report = None
    epoch, busy = 0, False

    def bound():
        return (isValid(window) and isValid(dialog) and window._operation_form is dialog
                and window._operation_context == window._context_stamp() and c.guard() == guard)

    def selected():
        return meta and meta["status"] == "ready_to_recalculate" and records.currentData() == meta["plan"]["id"]

    def sync():
        if isValid(inspect):
            available = bound() and not busy
            reload.setEnabled(available)
            records.setEnabled(available and meta is not None and meta["status"] == "ready_to_recalculate")
            points.setEnabled(bool(available and selected()))
            inspect.setEnabled(bool(available and selected() and points.toPlainText().strip()))

    def clear_points(*_):
        nonlocal epoch, report
        epoch += 1
        report = None
        if isValid(table):
            with QSignalBlocker(frame):
                while frame.count() > 1:
                    frame.removeItem(frame.count()-1)
                frame.setCurrentIndex(0)
            frame.setEnabled(False)
            fill_point_table(table, [])
            detail.clear()
            status.clear()
            sync()

    def select(*_):
        with QSignalBlocker(points):
            points.clear()
        clear_points()
        source.clear()
        if selected():
            rec = meta["plan"]
            f = rec["recipe"]["setup"]["frame"]
            x, y = f["origin_drawing_xy_mm"]
            source.setText(f"方案：{rec['name']} · {rec['id']}\n工件系 {f['frame_id']}：工件原点位于图纸 ({x}, {y}) mm，"
                           f"XY 与图纸同向，工件 Z=0 为毛坯顶。声明的虚拟安全 Z={rec['recipe']['spec']['safety_z_mm']} mm。")
        sync()

    def reset(*_):
        nonlocal meta
        meta = None
        if isValid(records):
            with QSignalBlocker(records):
                while records.count() > 1:
                    records.removeItem(records.count()-1)
                records.setCurrentIndex(0)
            select()

    def active(token):
        return token == epoch and bound() and _shown(window, dialog)

    def load():
        nonlocal meta, busy
        if busy or not active(epoch):
            return
        reset()
        token = epoch
        busy = True
        sync()
        try:
            result = c.inspect_project_rectangle_contour_plan(**guard)
            if not active(token):
                return
            if (result.get("scope"), result.get("document_id"), result.get("revision")) != (
                    plan.SCOPE, guard["document_id"], guard["expected_revision"]):
                raise WorkbenchError("PREVIEW_MISMATCH", "已存声明不属于当前工程修订。")
            meta = result
            if result["status"] == "ready_to_recalculate":
                rec = result["plan"]
                records.addItem(f"{rec['name']} · {rec['id']}", rec["id"])
                status.setText("已读取声明；请明确选择方案并填写样点。")
            elif result["status"] == "stale":
                issues = "；".join(f"{i['entity_id']} [{i['code']}]" for i in result["source_issues"])
                status.setText(f"方案 {result['plan']['name']} 的原件已失效，不复算：{issues}")
            else:
                status.setText("本工程未保存四线矩形方案，不使用当前选区或其他方案代替。")
        except WorkbenchError as e:
            if active(token):
                status.setText(f"未读取声明 [{e.code}]：{e}")
        finally:
            busy = False
            sync()

    def compute():
        nonlocal busy, report
        if busy or not active(epoch) or not inspect.isEnabled() or not selected():
            return
        clear_points()
        token, record = epoch, meta["plan"]
        busy = True
        sync()
        try:
            xy = _points(points.toPlainText(), max_count=plan.MAX_PROBE_POINTS, exact_integers=True)
            args = dict(**guard, plan_id=record["id"], name=record["name"], record_hash=record["record_hash"])
            page = c.read_project_rectangle_contour_plan(**args, limit=1)
            if not active(token):
                return
            _bind_review(page, record, guard)
            result = c.inspect_project_rectangle_contour_plan_points(**args, review_hash=page["review_hash"],
                                                                     points_work_xy_mm=xy)
            if not active(token):
                return
            _bind_points(result, page, xy)
            report = result
            with QSignalBlocker(frame):
                for f in result["frames"]:
                    layer = f["layer_index"]
                    frame.addItem("原料顶（切削前）" if layer is None else f"第 {layer+1} 层结束", f["frame_index"])
            frame.setEnabled(True)
            status.setText(f"已复核 {len(xy)} 个明确样点。请选择原料顶或某层结束后的帧。")
        except (ValueError, WorkbenchError) as e:
            if active(token):
                code = f" [{e.code}]" if isinstance(e, WorkbenchError) else ""
                status.setText(f"未复核样点{code}：{e}")
        finally:
            busy = False
            sync()

    def current_frame():
        index = frame.currentData()
        return report["frames"][index] if report and index is not None and active(epoch) else None

    def show_frame(*_):
        f = current_frame()
        detail.clear()
        fill_point_table(table, f["samples"] if f else [])
        if f:
            status.setText(f"{frame.currentText()}：{f['lowered_count']} 点名义降低，{f['contact_only_count']} 点仅接触，"
                           f"{f['unreached_count']} 点未获名义触达证据。选一行可查看原边。")
        elif report:
            status.setText("请选择已复核的帧。")

    def locate(row, *_):
        f = current_frame()
        detail.clear()
        if not f or not 0 <= row < len(f["samples"]):
            return
        sample = f["samples"][row]
        by_index = {cut["action_index"]: cut for cut in report["cut_sources"]}
        lines = []
        for caption, key in (("首触", "first_contact_action_index"), ("末降", "last_lowering_action_index")):
            ix = sample[key]
            if ix is not None:
                cut = by_index[ix]
                refs = "、".join(f"{key}（{'反向' if rev else '原向'}）"
                                for key, rev in zip(cut["entity_ids"], cut["reversals"], strict=True))
                kind = "真四分之一圆弧" if cut["source_kind"] == "rounded_corner" else "平行直线"
                lines.append(f"{caption}：动作 {ix} · {kind} · {refs}")
        detail.setText("\n".join(lines) or "本帧未查到该样点的切段，不代表实物未切。")

    _watch(window, dialog, reset, reset)
    records.currentIndexChanged.connect(select)
    points.textChanged.connect(clear_points)
    frame.currentIndexChanged.connect(show_frame)
    table.currentCellChanged.connect(locate)
    reload.clicked.connect(load)
    inspect.clicked.connect(compute)
    close.clicked.connect(dialog.reject)
    dialog.open()
    reset()
    load()
