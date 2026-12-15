"""Shared blank desktop fields for explicitly declared planar trial recipes."""

from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit

from .engraving_recipe import _REGION_SOURCE_KEYS, _SOURCE_KEYS
from .geometry import number
from .machining_setup import OFFLINE_TRIAL_SOURCE

_MISSING = {
    "stock.stock_id": "毛坯 ID", "stock.bounds_work_mm": "毛坯四边",
    "stock.thickness_mm": "料厚", "tool.tool_id": "刀具 ID", "tool.diameter_mm": "刀径",
    "frame.frame_id": "坐标系 ID", "frame.origin_drawing_xy_mm": "图纸工件原点 X/Y",
    "stepover_mm": "扫描步距", "depth_mm": "总深度", "max_stepdown_mm": "每层上限", "safety_z_mm": "虚拟安全 Z",
    "entity_ids": "沿线对象", "mode": "配方模式", "units": "单位", "compensation": "沿线补偿",
}


def missing_field_label(key):
    return "离线试算值声明" if key.startswith("sources.") else _MISSING.get(key, key)


class TrialRecipeFields:
    def __init__(self, form, prefix, *, trace=False):
        self.trace = trace
        self.fields = {}
        self.source = QCheckBox("本次输入仅为离线试算值，不是已批准工艺。", objectName=prefix + "TrialSource")

        def row(title, items):
            inputs = QHBoxLayout()
            for name, label in items:
                field = QLineEdit(objectName=prefix + name)
                field.setAccessibleName(label)
                field.setPlaceholderText(label)
                inputs.addWidget(field, 1)
                self.fields[name] = field
            form.addRow(title, inputs)

        row("标识", (("StockId", "毛坯 ID"), ("ToolId", "刀具 ID"), ("FrameId", "坐标系 ID")))
        row("毛坯边界（工件 mm）", (("Left", "左"), ("Bottom", "下"), ("Right", "右"), ("Top", "上")))
        row("原点（图纸 mm）", (("OriginX", "工件 X 原点"), ("OriginY", "工件 Y 原点")))
        row("毛坯和刀具（mm）", (("Thickness", "料厚"), ("Diameter", "刀径")))
        row("分层（mm）", (("Depth", "总深度"), ("Stepdown", "每层上限")))
        safe = (("SafeZ", "虚拟安全 Z"),)
        if trace:
            row("安全平面（mm）", safe)
        else:
            row("扫描（mm）", (("Stepover", "扫描步距"), *safe))
        form.addRow(self.source)

    def connect_changed(self, listener):
        for field in self.fields.values():
            field.textChanged.connect(listener)
        self.source.toggled.connect(listener)

    def clear(self):
        for field in self.fields.values():
            with QSignalBlocker(field):
                field.clear()
        with QSignalBlocker(self.source):
            self.source.setChecked(False)

    def recipe(self, mode, *, entity_ids=None):
        def text(key):
            return self.fields[key].text().strip() or None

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
                raise ValueError(f"{self.fields[key].accessibleName()}须为可表示的有限毫米数值。") from None

        def coords(*keys):
            values = [mm(key) for key in keys]
            return values if None not in values else None

        fields = {
            "mode": mode, "units": "mm", "depth_mm": mm("Depth"), "max_stepdown_mm": mm("Stepdown"),
            "safety_z_mm": mm("SafeZ"),
            "stock": {"stock_id": text("StockId"), "bounds_work_mm": coords("Left", "Bottom", "Right", "Top"),
                      "thickness_mm": mm("Thickness")},
            "tool": {"tool_id": text("ToolId"), "kind": "flat_end", "diameter_mm": mm("Diameter")},
            "frame": {"frame_id": text("FrameId"), "origin_drawing_xy_mm": coords("OriginX", "OriginY"),
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
        }
        if self.trace:
            fields |= {"entity_ids": entity_ids, "compensation": "none"}
        else:
            fields["stepover_mm"] = mm("Stepover")
        fields["sources"] = (dict.fromkeys(_SOURCE_KEYS if self.trace else _REGION_SOURCE_KEYS, OFFLINE_TRIAL_SOURCE)
                             if self.source.isChecked() else {})
        return fields
