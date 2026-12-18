"""Shared read-only whole-cell form for a bound offline planar source."""

from decimal import InvalidOperation
from math import isfinite

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .document import WorkbenchError
from .planar_playback import MAX_PROBE_CELLS
from .rectangular_island_probe_panel import _MAX_TEXT, _mm_values
from .relief_finishing_panel import _text

_PREFIX = "rectangularIslandCell"
_UNKNOWN = "未知（不等于未切）"
_SOURCE_KEYS = ("pocket_id", "island_ids", "region_hash", "draft_hash", "recipe_hash", "document_id", "revision",
                "verification", "operation_id", "s14_model_hash", "frame")


def _cells(raw, max_count=MAX_PROBE_CELLS):
    if len(raw) > _MAX_TEXT:
        raise ValueError("整格输入过长，请减少粘贴内容。")
    rows = [(i, line) for i, line in enumerate(raw.splitlines(), 1) if line.strip()]
    if not 1 <= len(rows) <= max_count:
        raise ValueError(f"请明确输入 1 至 {max_count} 个工件 XY 矩形。")
    boxes = []
    for line, text in rows:
        try:
            box = _mm_values(text, 4)
        except (ValueError, OverflowError, InvalidOperation):
            raise ValueError(f"第 {line} 行需要可表示的有限毫米数值。") from None
        if box is None:
            raise ValueError(f"第 {line} 行须明确输入工件 左, 下, 右, 上（毫米）。")
        boxes.append(box)
    return boxes


def _bind_rows(result, boxes):
    rows = result.get("cells")
    if type(rows) is not list or len(rows) != len(boxes):
        return False
    for index, (row, box) in enumerate(zip(rows, boxes, strict=True)):
        if type(row) is not dict or row.get("index") != index or row.get("bounds_work_xy_mm") != box:
            return False
        z, witness = row.get("z_mm"), row.get("witness")
        if row.get("status") == "unknown" and z is None and witness is None:
            continue
        if (row.get("status") != "proven_nominal" or type(z) not in (int, float) or not isfinite(z) or z >= 0
                or type(witness) is not dict
                or any(type(witness.get(k)) is not int or witness[k] < 0 for k in ("layer_index", "action_index"))):
            return False
    return True


class CellProbePanel(QWidget):
    max_cells = MAX_PROBE_CELLS

    def __init__(self, inspect_cells, scope, is_active, parent, prefix):
        super().__init__(parent, objectName=prefix + "Panel")
        self._inspect_cells, self._scope, self._is_active = inspect_cells, scope, is_active
        self._preview = self._source = None
        self._generation = 0
        self._running = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.source = _text(prefix + "Source")
        self.source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.source)
        self.explanation = _text(prefix + "Scope",
                                 "只核一条真切线的名义刀具足迹能否包住整个矩形，不拼切线或样点。"
                                 "未知不等于未切，不代表整件覆盖、实际去料或可上机。")
        layout.addWidget(self.explanation)
        self.input = QPlainTextEdit(objectName=prefix + "Input")
        self.input.setAccessibleName("明确的工件矩形边界，每行左、下、右、上，单位毫米")
        self.input.setPlaceholderText("每行填一个工件矩形：左, 下, 右, 上（毫米）；没有默认矩形。")
        self.input.setTabChangesFocus(True)
        self.input.setMaximumHeight(88)
        layout.addWidget(self.input)
        self.inspect = QPushButton("复核已填整格", objectName=prefix + "Inspect")
        self.inspect.setAutoDefault(False)
        self.inspect.setDefault(False)
        self.inspect.setEnabled(False)
        layout.addWidget(self.inspect, alignment=Qt.AlignmentFlag.AlignLeft)
        self.status = _text(prefix + "Status")
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 6, objectName=prefix + "Table")
        self.table.setAccessibleName("整格名义证据、最深已证明高度与原零基层和动作索引")
        self.table.setHorizontalHeaderLabels(("格", "工件左、下、右、上 (mm)", "结果", "名义 Z (mm)", "原层号", "原动作号"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setMinimumHeight(105)
        layout.addWidget(self.table)
        self.input.textChanged.connect(self.view_changed)
        self.inspect.clicked.connect(self._compute)

    @property
    def has_preview(self):
        return self._preview is not None

    def bind_source(self, request, source, digest_label):
        self.clear_preview()
        if not self._is_active():
            return
        self._preview, self._source = request, source
        frame = source["frame"]
        x, y = frame["origin_drawing_xy_mm"]
        self.source.setText(f"工件坐标系 {frame['frame_id']!r}；工件原点在图纸 ({x}, {y}) mm。"
                            f"\n{digest_label}：{request['model_hash']}")
        self.sync()

    def clear_preview(self):
        self._preview = self._source = None
        self._clear_result()
        if isValid(self):
            with QSignalBlocker(self.input):
                self.input.clear()
            self.source.clear()
            self.inspect.setEnabled(False)

    def _clear_result(self):
        self._generation += 1
        if isValid(self):
            self.table.setRowCount(0)
            self.status.clear()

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
        ticket, preview, source = self._generation, self._preview, self._source
        self._running = True
        self.sync()
        try:
            boxes = _cells(self.input.toPlainText(), self.max_cells)
            extra = self._extra_parameters()
            result = self._inspect_cells(**preview, cells_work_xy_mm=boxes, **extra)
            if self._generation != ticket or not self._current():
                return
            if (not isinstance(result, dict) or result.get("scope") != self._scope
                    or result.get("source_model_hash") != preview["model_hash"]
                    or any(result.get(key) != value for key, value in source.items())):
                raise WorkbenchError("PREVIEW_MISMATCH", "整格结果不属于当前预览和已填矩形。")
            self._render(result, boxes, extra)
        except (ValueError, WorkbenchError) as error:
            if self._generation == ticket and self._current():
                self.status.setText(f"未复核整格：{error}")
        finally:
            self._running = False
            self.sync()

    def _extra_parameters(self):
        return {}

    def _render(self, result, boxes, extra):
        if not _bind_rows(result, boxes):
            raise WorkbenchError("PREVIEW_MISMATCH", "整格结果与已填矩形不符。")
        self._show_rows(result["cells"])

    def _show_rows(self, cells):
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(cells))
            for row, cell in enumerate(cells):
                witness = cell.get("witness")
                fields = (cell["index"] + 1, ", ".join(map(str, cell["bounds_work_xy_mm"])),
                          "单切线整格已证" if witness else _UNKNOWN, cell.get("z_mm"),
                          witness["layer_index"] if witness else None, witness["action_index"] if witness else None)
                for column, value in enumerate(fields):
                    item = QTableWidgetItem("—" if value is None else str(value))
                    if column == 0:
                        item.setData(Qt.ItemDataRole.UserRole, cell)
                    self.table.setItem(row, column, item)
        proven = sum(cell["status"] == "proven_nominal" for cell in cells)
        self.status.setText(f"共 {len(cells)} 格：单切线整格已证 {proven} 格，未知 {len(cells)-proven} 格。"
                            "层与动作编号均从 0 起；未改动原分层切线。")


class RectangularIslandCellPanel(CellProbePanel):
    def __init__(self, commands, context, is_active, parent):
        # Resolve the command at click time, just as the saved-planar adapter does.
        super().__init__(lambda **args: commands.inspect_engraving_region_preview_cells(**args),
                         "offline_engraving_region_cell_probe", is_active, parent, _PREFIX)
        self._context = context

    def set_preview(self, recipe, recipe_hash, report):
        request = self._context | dict(recipe=recipe, recipe_hash=recipe_hash, model_hash=report["model_hash"])
        self.bind_source(request, {key: report[key] for key in _SOURCE_KEYS}, "同一预览摘要")
