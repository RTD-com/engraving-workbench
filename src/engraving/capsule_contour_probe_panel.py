"""Explicit work-XY samples and original-cut detail for a frozen S21 contour review."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import cam, capsule_contour_probe
from .document import WorkbenchError
from .rectangular_island_probe_panel import _points
from .relief_finishing_panel import _text

_PREFIX = "capsuleContourSavedProbe"
_NOMINAL_STATES = {"unreached": "未获名义触达证据", "contact_only": "仅接触", "lowered": "名义高度降低"}


class CapsuleContourProbePanel(QWidget):
    def __init__(self, commands, active, format_action, parent):
        super().__init__(parent, objectName=_PREFIX + "Panel")
        self._commands, self._active, self._format_action = commands, active, format_action
        self._snapshot = self._result = None
        self._epoch = 0
        self._busy = False
        layout = QVBoxLayout(self)
        self.source = _text(_PREFIX + "Source")
        self.source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.source)
        layout.addWidget(_text(_PREFIX + "Scope", "仅核实际切段的名义样点，不计进退或虚拟动作。"
                                                   "不表示点间覆盖、实际去料或可上机。"))
        self.input = QPlainTextEdit(objectName=_PREFIX + "Input")
        self.input.setAccessibleName("明确的工件样点，单位毫米，每行 X, Y")
        self.input.setPlaceholderText("手填工件 X, Y，每行一点（毫米），最多 16 点；无默认。")
        self.input.setTabChangesFocus(True)
        self.input.setMaximumHeight(74)
        layout.addWidget(self.input)
        self.inspect = QPushButton("复核已填样点", objectName=_PREFIX + "Inspect")
        self.inspect.setAutoDefault(False)
        self.inspect.setDefault(False)
        layout.addWidget(self.inspect, alignment=Qt.AlignmentFlag.AlignLeft)
        self.status = _text(_PREFIX + "Status")
        layout.addWidget(self.status)
        self.frame = QComboBox(objectName=_PREFIX + "Frame")
        self.frame.setAccessibleName("明确选择原料顶或某层结束后的样点帧")
        layout.addWidget(self.frame)
        self.table = QTableWidget(0, 7, objectName=_PREFIX + "Table")
        self.table.setAccessibleName("名义样点状态、工件坐标和对应原切段索引")
        self.table.setHorizontalHeaderLabels(("样点", "X (mm)", "Y (mm)", "名义状态", "Z (mm)",
                                              "首触动作", "末降动作"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)
        self.detail = _text(_PREFIX + "Detail")
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)
        self.input.textChanged.connect(self.clear_result)
        self.inspect.clicked.connect(self.compute)
        self.frame.currentIndexChanged.connect(self.show_frame)
        self.table.currentCellChanged.connect(self.locate)
        self.clear_binding()

    def current(self):
        return isValid(self) and self.isVisible() and self._snapshot is not None and self._active(self._snapshot)

    def sync(self):
        if isValid(self):
            ready = self.current() and not self._busy and bool(self.input.toPlainText().strip())
            self.inspect.setEnabled(ready)

    def install(self, snapshot):
        self.clear_binding()
        self._snapshot = snapshot
        (_, report, _), summary, _, _ = snapshot
        frame = report["frame"]
        x, y = frame["origin_drawing_xy_mm"]
        self.source.setText(f"工件系 {frame['frame_id']} · 工件原点位于图纸 ({x}, {y}) mm"
                            f"\n本次长圆复算摘要：{summary['review_hash']}")
        self.status.setText("尚未复核样点。请明确填写工件坐标再复核。")
        self.sync()

    def clear_binding(self):
        self._snapshot = None
        if isValid(self):
            with QSignalBlocker(self.input):
                self.input.clear()
            self.source.clear()
        self.clear_result()

    def _clear_rows(self):
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        self.detail.clear()

    def clear_result(self):
        self._epoch += 1
        self._result = None
        if isValid(self):
            self._clear_rows()
            with QSignalBlocker(self.frame):
                self.frame.clear()
                self.frame.addItem("请选择已复核的帧", None)
            self.frame.setEnabled(False)
            self.status.setText("尚未复核样点。" if self._snapshot is not None else "请先复算当前已核长圆。")
            self.sync()

    def compute(self):
        if self._busy or not self.inspect.isEnabled() or not self.current():
            return
        self.clear_result()
        frozen, epoch = self._snapshot, self._epoch
        (operation, _, bindings), summary, _, _ = frozen

        def current():
            return self._epoch == epoch and self._snapshot is frozen and self.current()

        self._busy = True
        self.sync()
        try:
            points = capsule_contour_probe.coordinates(_points(
                self.input.toPlainText(), max_count=capsule_contour_probe.MAX_POINTS, exact_integers=True,
            ))
            result = self._commands._probe_project_capsule_contour_snapshot(frozen, points, summary["review_hash"])
            if not current():
                return
            expected = {key: summary[key] for key in ("document_id", "revision", "plan_id", "name", "record_hash")}
            expected |= {"scope": capsule_contour_probe.SCOPE, "source_review_hash": summary["review_hash"],
                         "source_model_hash": summary["current_model_hash"], "operation_id": operation.operation_id,
                         "cut_sources": bindings, "point_count": len(points), "evaluated_motion": "cut_only"}
            if (any(result.get(key) != value for key, value in expected.items())
                    or result.get("probe_hash") != cam.canonical_digest({k: v for k, v in result.items() if k != "probe_hash"})):
                raise WorkbenchError("PREVIEW_MISMATCH", "样点结果不属于当前已核长圆和复算摘要。")
            self._result = result
            with QSignalBlocker(self.frame):
                for frame in result["frames"]:
                    layer = frame["layer_index"]
                    if layer is None:
                        label = "原料顶（切削前）"
                    else:
                        depth = operation.steps[frame["first_action_index"]].end[2]
                        label = f"第 {layer + 1} 层结束 · Z {depth} mm"
                    self.frame.addItem(label, frame["frame_index"])
            self.frame.setEnabled(True)
            self.status.setText("样点复核完成，但尚未选择帧。")
        except (ValueError, WorkbenchError) as error:
            if current():
                hint = f"[{error.code}] " if isinstance(error, WorkbenchError) else ""
                self.status.setText(f"未复核样点：{hint}{error}")
        finally:
            self._busy = False
            self.sync()

    def _shown_frame(self):
        if not self.current() or self._result is None:
            return None
        index = self.frame.currentData()
        return None if index is None else self._result["frames"][index]

    def show_frame(self, *_):
        frame = self._shown_frame()
        self._clear_rows()
        if frame is None:
            if self.current() and self._result is not None:
                self.status.setText("样点复核完成，但尚未选择帧。")
            return
        self.status.setText(f"{self.frame.currentText()} · {frame['lowered_count']} 点名义降低，"
                            f"{frame['unreached_count']} 点未获名义触达证据。选择一行可定位实际切段。")
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(frame["samples"]))
            for row, sample in enumerate(frame["samples"]):
                values = (row + 1, *sample["xy_mm"], _NOMINAL_STATES[sample["status"]], sample["z_mm"],
                          sample["first_contact_action_index"], sample["last_lowering_action_index"])
                for col, value in enumerate(values):
                    item = QTableWidgetItem("—" if value is None else str(value))
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, sample)
                    self.table.setItem(row, col, item)
            self.table.setCurrentCell(-1, -1)

    def locate(self, row, *_):
        self.detail.clear()
        frame = self._shown_frame()
        if frame is None or not 0 <= row < len(frame["samples"]):
            return
        point = frame["samples"][row]
        first, last = point["first_contact_action_index"], point["last_lowering_action_index"]
        if first is None:
            self.detail.setText("本帧该样点没有可定位的实际切段。不是实物未切的证明。")
            return
        (operation, _, sources), *_ = self._snapshot
        by_index = {source["action_index"]: source for source in sources}
        descriptions = []
        actions = (("首次接触及最后降低", first),) if first == last else (("首次接触", first), ("最后降低", last))
        for title, index in actions:
            if index is not None and index in by_index:
                real_step = operation.steps[index]
                descriptions.append(f"{title} · 原第 {real_step.path_ref[0] + 1} 层\n"
                                    + self._format_action({"index": index, **real_step.as_dict()}, by_index[index]))
        self.detail.setText("\n\n".join(descriptions))
