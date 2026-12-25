"""Read-only view of the existing saved-operation cell-union command."""

from math import isfinite

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QFormLayout, QLineEdit, QPlainTextEdit, QTableWidgetItem
from shiboken6 import isValid

from .cam import canonical_digest
from .document import WorkbenchError
from .planar_cell_union import DYADIC_DENOMINATOR, MAX_CELLS, MAX_NODES_PER_CELL, SCOPE
from .rectangular_island_cell_panel import CellProbePanel, _UNKNOWN
from .relief_finishing_panel import _strict_mm


_REASONS = {
    "NO_CUT_AT_TARGET_DEPTH": "此工序没有达到目标深度的切线",
    "NO_OVERLAPPING_CUT_BOUNDS": "未找到覆盖某子格的实切范围",
    "SUBDIVISION_LIMIT": "达到子格划分深度上限",
    "NODE_LIMIT": "达到单格检查数量上限",
    "CHECK_LIMIT": "达到本次候选切段检查上限",
}


def _require(ok):
    if not ok:
        raise WorkbenchError("PREVIEW_MISMATCH", "联合证据不对应当前模型、目标深度或所填矩形。")


def _vector(value, size, predicate):
    return type(value) is list and len(value) == size and all(predicate(v) for v in value)


def _ordinal(v):
    return type(v) is int and v >= 0


def _finite(v):
    return (type(v) is float and isfinite(v)) or (type(v) is int and v.bit_length() < 1024)


def _items(result, boxes, target):
    # Validate the response envelope and references, not the CAM geometry a second time.
    try:
        digest = canonical_digest({k: v for k, v in result.items() if k != "union_probe_hash"})
    except (TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "联合复核不是有效的有界数值报告。") from error
    _require(result.get("model") == "exact_dyadic_partition_of_closed_flat_end_capsules"
             and result.get("units") == "mm" and result.get("schema_version") == 1
             and result.get("cell_count") == len(boxes) and result.get("target_z_mm") == target
             and all(result.get(k) is False for k in ("coverage_verified", "physical_verified", "machine_ready"))
             and result.get("dyadic_denominator") == DYADIC_DENOMINATOR
             and result.get("union_probe_hash") == digest)
    cells = result.get("cells")
    _require(type(cells) is list and len(cells) == len(boxes))
    for index, (cell, box) in enumerate(zip(cells, boxes, strict=True)):
        _require(type(cell) is dict and _ordinal(cell.get("index")) and cell["index"] == index
                 and cell.get("bounds_work_xy_mm") == box)
        leaves = cell.get("leaves")
        if cell.get("status") == "unknown":
            _require(leaves == [] and isinstance(cell.get("unknown_reason"), str) and cell["unknown_reason"] in _REASONS)
            continue
        _require(cell.get("status") == "proven_nominal" and cell.get("unknown_reason") is None
                 and type(leaves) is list and 1 <= len(leaves) <= MAX_NODES_PER_CELL)
        for leaf in leaves:
            _require(type(leaf) is dict and _vector(leaf.get("dyadic_bounds"), 4, _ordinal))
            u, v, s, t = leaf["dyadic_bounds"]
            w = leaf.get("witness")
            _require(u < s <= DYADIC_DENOMINATOR and v < t <= DYADIC_DENOMINATOR and type(w) is dict
                     and _ordinal(w.get("action_index")) and _vector(w.get("path_ref"), 2, _ordinal)
                     and _ordinal(w.get("layer_index")) and w["layer_index"] == w["path_ref"][0]
                     and _vector(w.get("start_work_xyz_mm"), 3, _finite)
                     and _vector(w.get("end_work_xyz_mm"), 3, _finite)
                     and w["start_work_xyz_mm"][2] == w["end_work_xyz_mm"][2] <= target)
    return cells


class SavedCellUnionPanel(CellProbePanel):
    max_cells = MAX_CELLS

    def __init__(self, inspect, is_active, parent, prefix):
        super().__init__(inspect, SCOPE, is_active, parent, prefix)
        self.explanation.setText("检查该工序全部实切结束后，所填矩形是否整格有达到目标 Z 的名义证据。"
                                 "不同定深切段可以分别作证；空移不算切削。未知不等于未切，不是实物去料证明。")
        self.target = QLineEdit(objectName=prefix + "Target")
        self.target.setPlaceholderText("手填低于料顶的工件 Z，例如 -1.5")
        self.target.setMaxLength(80)
        self.target.setEnabled(False)
        target_form = QFormLayout()
        target_form.addRow("目标工件 Z (mm)", self.target)
        self.layout().insertLayout(2, target_form)
        self.input.setPlaceholderText("最多 8 个不同的工件矩形；每行：左, 下, 右, 上（毫米）")
        self.inspect.setText("复核目标深度整格")
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(("格", "工件左、下、右、上 (mm)", "局部证据", "子格数", "证据说明"))
        self.table.setAccessibleName("目标深度整格联合证据；选择行查看各子格的原切段")
        self.detail = QPlainTextEdit(objectName=prefix + "Detail", readOnly=True)
        self.detail.setAccessibleName("当前整格的子格和对应原层、路径、动作及切段工件坐标")
        self.detail.setPlaceholderText("选择一个已复核矩形，查看对应的原切段或未知原因。")
        self.layout().addWidget(self.detail)
        self.target.textChanged.connect(self.view_changed)
        self.table.currentCellChanged.connect(self._show_detail)

    def sync(self):
        super().sync()
        if isValid(self) and isValid(self.target):
            self.target.setEnabled(self._current())
            if not self.target.text().strip():
                self.inspect.setEnabled(False)

    def clear_preview(self):
        super().clear_preview()
        if isValid(self):
            with QSignalBlocker(self.target):
                self.target.clear()
            self.target.setEnabled(False)

    def _clear_result(self):
        super()._clear_result()
        if isValid(self):
            self.detail.clear()

    def _extra_parameters(self):
        return {"target_z_mm": _strict_mm(self.target.text().strip(), "目标工件 Z")}

    def _render(self, result, boxes, extra):
        cells = _items(result, boxes, extra["target_z_mm"])
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(cells))
            for i, cell in enumerate(cells):
                count = len(cell["leaves"])
                reason = _REASONS.get(cell["unknown_reason"], "")
                fields = (str(i + 1), ", ".join(map(str, cell["bounds_work_xy_mm"])),
                          "整格名义已证" if count else _UNKNOWN, str(count) if count else "—",
                          "一条原切线" if count == 1 else "多个有证子格" if count else reason)
                for col, text in enumerate(fields):
                    item = QTableWidgetItem(text)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, cell)
                    self.table.setItem(i, col, item)
        self.table.setCurrentCell(0, 0)
        self._show_detail(0)
        n = sum(c["status"] == "proven_nominal" for c in cells)
        self.status.setText(f"工件目标 Z {result['target_z_mm']} mm：{n} 格名义已证，{len(cells)-n} 格未知。"
                            "结果针对工序结束时，而非当前播放帧。")

    def _show_detail(self, row, *_):
        self.detail.clear()
        item = self.table.item(row, 0) if self._current() and row >= 0 else None
        if item is None:
            return
        cell = item.data(Qt.ItemDataRole.UserRole)
        if cell["status"] == "unknown":
            reason = cell["unknown_reason"]
            self.detail.setPlainText(f"{_UNKNOWN}：{_REASONS[reason]}（{reason}）；无完整证明，不列部分切段。")
            return
        lines = [f"子格坐标为本格各边的 {DYADIC_DENOMINATOR} 等分；层、路径、动作号从 0 起。"]
        for leaf in cell["leaves"]:
            w = leaf["witness"]
            lines.append(f"子格 {leaf['dyadic_bounds']}：层 {w['layer_index']} · 路径 {w['path_ref'][1]} · "
                         f"动作 {w['action_index']} · 工件 XYZ (mm) {w['start_work_xyz_mm']} → {w['end_work_xyz_mm']}")
        self.detail.setPlainText("\n".join(lines))
