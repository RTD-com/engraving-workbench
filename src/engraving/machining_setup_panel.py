"""Desktop editor for explicit, already-saved operation setup records."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QPlainTextEdit, QScrollArea, QWidget,
)

from .document import WorkbenchError
from .relief_job import PLANAR
from .machining_setup import PARAMETER_SOURCES, TOOL_KINDS

MENU_TITLE = "工序毛坯、刀具与坐标…"
SOURCE_LABELS = dict(zip(PARAMETER_SOURCES, ("操作员确认", "按图纸核对", "已确认工艺单")))
TOOL_LABELS = dict(zip(TOOL_KINDS, ("平底刀", "球头刀", "V 形刀")))
WARNINGS = {
    "DEPTH_EXCEEDS_STOCK_THICKNESS": "存档终深超过申报的毛坯厚度，须另核加工意图。",
    "LEGACY_PREVIEW_DOES_NOT_MODEL_TOOL_PROFILE": "旧二维预览只按标称直径；不模拟此刀型的实际接触面。",
}
FIELD_LABELS = {
    "stock": "毛坯记录", "tool": "刀具记录", "frame": "工件坐标记录", "mode": "工序方式",
    "stock_bounds_mm": "毛坯 XY 边界", "tool_diameter_mm": "标称直径", "work_origin_mm": "XY 工件原点",
    "depth_mm": "终深", "max_stepdown_mm": "层深上限", "safety_z_mm": "虚拟安全高度",
    "stepover_mm": "步距", "compensation": "补偿方式", "direction": "切向", "start_near_mm": "起点参考",
}


def _parameter_text(key, settings):
    label = FIELD_LABELS.get(key, key)
    if key not in settings:
        return label
    unit = " mm" if key.endswith("_mm") else ""
    return f"{label}  {settings[key]}{unit}"


def _combo(name, hint, values):
    box = QComboBox(objectName=name)
    box.addItem(hint, "")
    for value, label in values.items():
        box.addItem(label, value)
    return box


def open_machining_setup(window):
    commands = window.commands
    guard = commands.guard()
    operations = [row for row in commands.cam_list(guard["document_id"])["operations"] if row["kind"] == PLANAR]
    if not operations:
        window.status.setText("请先保存一项离线预览工序。")
        return
    widgets = window._command_form("工序毛坯、刀具与坐标")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(640, 740)
    by_id = {entry["operation_id"]: entry for entry in operations}
    choose = _combo("machiningOperation", "请选择工序",
                    {op_id: f"{i} · {row['parameters']['mode']} · {op_id}" + ("（过期）" if row["stale"] else "")
                     for i, (op_id, row) in enumerate(by_id.items(), 1)})
    form.addRow("工序", choose)
    summary = QLabel("旧工序的数值不代表已确认身份或坐标基准。")
    summary.setTextFormat(Qt.TextFormat.PlainText)
    summary.setWordWrap(True)
    form.addRow("原工序", summary)

    stock, thick, tool, frame, angle, tip = (QLineEdit(objectName=name) for name in (
        "setupStockId", "setupThickness", "setupToolId", "setupFrameId", "setupAngle", "setupTip"))
    kind = _combo("setupToolKind", "请选择刀具形状", TOOL_LABELS)
    axes = QCheckBox("确认图纸与工件 XY 同向，以毛坯上表面为工件 Z=0", objectName="setupAxes")
    for caption, widget in (("毛坯 ID", stock), ("毛坯厚度 (mm)", thick), ("刀具 ID", tool), ("刀形", kind),
                            ("V 形刀夹角 (°)", angle), ("V 形刀尖端直径 (mm)", tip), ("坐标系 ID", frame), ("坐标系", axes)):
        form.addRow(caption, widget)
    all_sources = _combo("setupAllSources", "可分别指定", SOURCE_LABELS)
    form.addRow("统一填入当前项的来源", all_sources)
    group = QWidget()
    inner = QFormLayout(group)
    fields = sorted({"stock", "tool", "frame", *(key for row in operations for key in row["parameters"])})
    sources = {}
    for field in fields:
        entry = _combo("setupSource_" + field, "未声明", SOURCE_LABELS)
        inner.addRow(FIELD_LABELS.get(field, field), entry)
        sources[field] = entry
    scroll = QScrollArea()
    scroll.setWidget(group)
    scroll.setWidgetResizable(True)
    scroll.setMinimumHeight(135)
    layout.addWidget(scroll)
    report = QPlainTextEdit(objectName="machiningSetupReview")
    report.setReadOnly(True)
    report.setProperty("refreshesPreview", True)
    report.setMaximumHeight(115)
    layout.addWidget(report)

    def update_kind():
        for field in (angle, tip):
            field.setEnabled(kind.currentData() == "v_bit")
    kind.currentIndexChanged.connect(update_kind)
    update_kind()

    def apply_all():
        value = all_sources.currentData()
        chosen = by_id.get(choose.currentData())
        if value and chosen:
            relevant = {"stock", "tool", "frame", *chosen["parameters"]}
            for key, entry in sources.items():
                if key in relevant:
                    entry.setCurrentIndex(entry.findData(value))
    all_sources.currentIndexChanged.connect(apply_all)

    def load_operation():
        if not window._form_is_current(dialog):
            return
        op = choose.currentData()
        for field in (stock, thick, tool, frame, angle, tip):
            field.clear()
        kind.setCurrentIndex(0)
        axes.setChecked(False)
        all_sources.setCurrentIndex(0)
        for row in sources.values():
            row.setCurrentIndex(0)
        if not op:
            for key, entry in sources.items():
                inner.labelForField(entry).setText(FIELD_LABELS.get(key, key))
            summary.setText("请明确选择工序。")
            return
        current = commands.get_machining_setup(op, **guard)
        settings = current["parameters"]
        for key, row in sources.items():
            label = inner.labelForField(row)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setText(_parameter_text(key, settings))
            inner.setRowVisible(row, key in current["required_source_fields"])
        text = "工件毛坯 XY " + str(settings["stock_bounds_mm"])
        text += f" mm · 刀径 {settings['tool_diameter_mm']} mm · 图纸原点 {settings['work_origin_mm']} mm"
        if current["stale"]:
            text += " · 工序已过期"
        if not current["setup"]:
            text += " · 来源尚未声明"
        else:
            setup = current["setup"]
            stock.setText(setup["stock"]["stock_id"])
            thick.setText(str(setup["stock"]["thickness_mm"]))
            tool.setText(setup["tool"]["tool_id"])
            kind.setCurrentIndex(kind.findData(setup["tool"]["kind"]))
            angle.setText(str(setup["tool"].get("included_angle_deg", "")))
            tip.setText(str(setup["tool"].get("tip_diameter_mm", "")))
            frame.setText(setup["frame"]["frame_id"])
            axes.setChecked(True)
            for key, value in setup["sources"].items():
                sources[key].setCurrentIndex(sources[key].findData(value))
        summary.setText(text)
    choose.currentIndexChanged.connect(load_operation)

    def spec():
        op = choose.currentData()
        if not op or not axes.isChecked():
            raise WorkbenchError("INVALID_MACHINING_SETUP", "请选择完整工序并确认 XY 与 Z 基准。")
        settings = by_id[op]["parameters"]
        tool_spec = {"tool_id": tool.text().strip(), "kind": kind.currentData(),
                     "diameter_mm": settings["tool_diameter_mm"]}
        if kind.currentData() == "v_bit":
            tool_spec.update(included_angle_deg=float(angle.text()), tip_diameter_mm=float(tip.text()))
        return op, {
            "units": "mm", "stock": {"stock_id": stock.text().strip(), "thickness_mm": float(thick.text()),
                                    "bounds_work_mm": settings["stock_bounds_mm"]},
            "tool": tool_spec, "frame": {"frame_id": frame.text().strip(), "xy_axes": "drawing_xy_aligned",
                                         "z_zero": "stock_top", "origin_drawing_xy_mm": settings["work_origin_mm"]},
            "sources": {key: sources[key].currentData() for key in ("stock", "tool", "frame", *settings)},
        }

    token = None

    def clear():
        nonlocal token
        if token is not None:
            commands.cancel_pending_preview(token)
        token = None
        report.clear()

    def preview():
        nonlocal token
        op, setup = spec()
        result = commands.preview_machining_setup(op, setup, **guard)
        token = result["confirmation_token"]
        settings = by_id[op]["parameters"]
        details = "\n".join(_parameter_text(k, settings) for k in settings)
        report.setPlainText(
            f"图纸→工件平移 {result['drawing_to_work_xy']}\n"
            f"核对了 {result['checked_entity_count']} 个独立对象。仅保存声明，不生成设备指令。"
            + "".join(f"\n{WARNINGS[code]}" for code in result["warning_codes"])
            + "\n" + details)
        return {"preview": [], "notice": "请确认工序设置。",
                "preview_status": f"设置预览 · 已核对 {result['checked_entity_count']} 个对象"}

    def commit():
        op, setup = spec()
        result = commands.commit_machining_setup(op, setup, token, **guard)
        return {"notice": "工序设置已保存至工程，可撤销。" if result["changed"] else "工序设置未变化。"}

    dialog._repair_reset = clear
    window._command_buttons(dialog, layout, commit, preview=preview, guard=guard, preview_required=True)
    dialog.open()
