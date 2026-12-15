"""Read-only point tables for an already previewed eligible region recipe."""

from decimal import Decimal, InvalidOperation
from math import isfinite
import re

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .document import WorkbenchError
from .planar_playback import MAX_PROBE_POINTS
from .relief_finishing_panel import _text

_PREFIX = "rectangularIslandProbe"
_MAX_TEXT = 8192
_MM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_STATES = {"unreached": "未到达", "contact_only": "仅接触", "lowered": "名义高度降低"}


def _mm_values(text, width):
    values = [value.strip() for value in text.replace("，", ",").split(",")]
    if len(values) != width or not all(_MM.fullmatch(value) for value in values):
        return None
    numbers = [float(value) for value in values]
    if not all(isfinite(n) and (n != 0.0 or Decimal(value).is_zero()) for n, value in zip(numbers, values, strict=True)):
        raise ValueError
    return numbers


def _points(raw, *, max_count=MAX_PROBE_POINTS, exact_integers=False):
    if len(raw) > _MAX_TEXT:
        raise ValueError("样点输入过长，请减少粘贴内容。")
    rows = [(i, line) for i, line in enumerate(raw.splitlines(), 1) if line.strip()]
    if not 1 <= len(rows) <= max_count:
        raise ValueError(f"请明确输入 1 至 {max_count} 个工件 XY 样点。")
    points = []
    for line, text in rows:
        try:
            xy = _mm_values(text, 2)
            if xy is not None and exact_integers:
                decimals = [Decimal(token.strip()) for token in text.replace("，", ",").split(",")]
                if any(value == value.to_integral_value() and Decimal(float_xy) != value
                       for value, float_xy in zip(decimals, xy, strict=True)):
                    raise ValueError
        except (ValueError, OverflowError, InvalidOperation):
            raise ValueError(f"第 {line} 行需要可表示的有限毫米数值。") from None
        if xy is None:
            raise ValueError(f"第 {line} 行须明确输入工件 X, Y（毫米）。")
        points.append(xy)
    return points


class RectangularIslandProbePanel(QWidget):
    def __init__(self, commands, context, is_active, parent):
        super().__init__(parent, objectName=_PREFIX + "Panel")
        self._commands, self._context, self._is_active = commands, context, is_active
        self._preview = self._report = None
        self._generation = 0
        self._running = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.source = _text(_PREFIX + "Source")
        self.source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.source)
        layout.addWidget(_text(_PREFIX + "Scope",
                             "仅判定平底刀名义足迹内的明确样点。虚拟空移与抬刀不计；"
                             "不代表完整覆盖、实际去料或可上机。"))
        self.input = QPlainTextEdit(objectName=_PREFIX + "Input")
        self.input.setAccessibleName("明确的工件坐标样点，每行 X, Y，单位毫米")
        self.input.setPlaceholderText("填工件 X, Y，每行一个样点（毫米），没有默认点。")
        self.input.setTabChangesFocus(True)
        self.input.setMaximumHeight(82)
        layout.addWidget(self.input)
        self.inspect = QPushButton("复核已填样点", objectName=_PREFIX + "Inspect")
        self.inspect.setAutoDefault(False)
        self.inspect.setDefault(False)
        self.inspect.setEnabled(False)
        layout.addWidget(self.inspect, alignment=Qt.AlignmentFlag.AlignLeft)
        self.status = _text(_PREFIX + "Status")
        layout.addWidget(self.status)
        self.frame = QComboBox(objectName=_PREFIX + "Frame")
        self.frame.setAccessibleName("原料顶或加工层结束后的样点")
        self.frame.setEnabled(False)
        layout.addWidget(self.frame)
        self.table = QTableWidget(0, 7, objectName=_PREFIX + "Table")
        self.table.setAccessibleName("逐层名义样点结果与零基动作索引")
        self.table.setHorizontalHeaderLabels(("样点", "工件 X (mm)", "工件 Y (mm)", "状态", "名义 Z (mm)",
                                              "首次接触动作", "最后降低动作"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setMinimumHeight(105)
        layout.addWidget(self.table)
        self.input.textChanged.connect(self.view_changed)
        self.inspect.clicked.connect(self._compute)
        self.frame.currentIndexChanged.connect(self._show_frame)

    def set_preview(self, recipe, recipe_hash, report):
        self.clear_preview()
        if not self._is_active():
            return
        self._preview = dict(recipe=recipe, recipe_hash=recipe_hash, model_hash=report["model_hash"])
        frame = report["frame"]
        x, y = frame["origin_drawing_xy_mm"]
        self.source.setText(f"工件坐标系 {frame['frame_id']!r}；工件原点在图纸 ({x}, {y}) mm。"
                            f"\n同一预览摘要：{report['model_hash']}")
        self.sync()

    def clear_preview(self):
        self._preview = None
        self._clear_result()
        if isValid(self):
            with QSignalBlocker(self.input):
                self.input.clear()
            self.source.clear()
            self.inspect.setEnabled(False)

    def _clear_result(self):
        self._generation += 1
        self._report = None
        if isValid(self):
            with QSignalBlocker(self.frame):
                self.frame.clear()
            self.frame.setEnabled(False)
            self.table.setRowCount(0)
            self.status.clear()

    @property
    def has_preview(self):
        return self._preview is not None

    def _current(self):
        return isValid(self) and self.has_preview and self.isVisible() and self._is_active()

    def sync(self):
        if isValid(self):
            self.inspect.setEnabled(self._current() and not self._running and bool(self.input.toPlainText().strip()))

    def view_changed(self):
        self._clear_result()
        self.sync()

    def _compute(self):
        if self._running or not self.inspect.isEnabled() or not self._current():
            return
        self._clear_result()
        ticket, preview = self._generation, self._preview
        self._running = True
        self.sync()
        try:
            points = _points(self.input.toPlainText())
            result = self._commands.inspect_engraving_region_preview_points(
                **self._context, **preview, points_work_xy_mm=points,
            )
            if self._generation != ticket or not self._current():
                return
            if result["source_model_hash"] != preview["model_hash"]:
                raise WorkbenchError("PREVIEW_MISMATCH", "样点结果与当前预览摘要不符。")
            self._report = result
            with QSignalBlocker(self.frame):
                for row in result["frames"]:
                    layer = row["layer_index"]
                    self.frame.addItem("原料顶（试算前）" if layer is None else f"第 {layer+1} 层结束")
                self.frame.setCurrentIndex(self.frame.count()-1)
            self.frame.setEnabled(True)
            self._show_frame(self.frame.currentIndex())
        except (ValueError, WorkbenchError) as error:
            if self._generation == ticket and self._current():
                self.status.setText(f"未复核样点：{error}")
        finally:
            self._running = False
            self.sync()

    def _show_frame(self, index):
        if not self._current() or self._report is None or not 0 <= index < self.frame.count():
            return
        frame = self._report["frames"][index]
        self.status.setText(f"{self.frame.itemText(index)}：未到达 {frame['unreached_count']}，"
                            f"仅接触 {frame['contact_only_count']}，名义高度降低 {frame['lowered_count']}。"
                            "\n动作编号按当前预览，从 0 起。")
        self.table.setRowCount(len(frame["samples"]))
        for row, state in enumerate(frame["samples"]):
            fields = (state["index"] + 1, *state["xy_mm"], _STATES[state["status"]], state["z_mm"],
                      state["first_contact_action_index"], state["last_lowering_action_index"])
            for column, value in enumerate(fields):
                item = QTableWidgetItem("—" if value is None else str(value))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, state)
                self.table.setItem(row, column, item)
