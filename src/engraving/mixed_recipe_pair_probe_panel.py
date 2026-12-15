"""Explicit two-frame point input and audit for one frozen, verified v15 plan."""

import json

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QHBoxLayout, QPlainTextEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import cam, mixed_recipe_pair_probe as probe, pocket_mixed_islands
from .document import WorkbenchError
from .rectangular_island_probe_panel import _points
from .relief_finishing_panel import _text

_PREFIX = "engravingRecipePairMixedPlanProbe"
_NAMES = {"on_line": "有向沿线", pocket_mixed_islands.MODE: "矩形与正交 L 混合岛清料"}
_STATES = {"unreached": "未获名义触达证据", "contact_only": "仅接触", "lowered": "名义高度降低"}


def _lane_name(row):
    return f"第 {row['operation_index']+1} 道 · {_NAMES[row['kind']]}"


def _quoted(text):
    return json.dumps(text, ensure_ascii=True)


def _coords(values):
    return "，".join(map(str, values))


class MixedRecipePairProbePanel(QWidget):
    def __init__(self, commands, active):
        super().__init__(objectName=_PREFIX + "Panel")
        self._commands, self._active = commands, active
        self._frozen = self._result = None
        self._busy, self._epoch = False, 0
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(_text(_PREFIX + "Scope", "两道各填自己的工件坐标，只计实际切段。"
                                                 "不计进退与空移，不表示点间覆盖、真实去料或可上机。"))
        self.review = _text(_PREFIX + "Review")
        self.review.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.review)
        columns = QHBoxLayout()
        self.sources, self.inputs = [], []
        for i in (1, 2):
            column = QVBoxLayout()
            title = _text(f"{_PREFIX}Source{i}")
            title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            editor = QPlainTextEdit(objectName=f"{_PREFIX}Input{i}")
            editor.setAccessibleName(f"第 {i} 道自己的工件 XY 样点（毫米）")
            editor.setPlaceholderText("手填每行 X, Y（工件 mm），1 至 16 点；无默认。")
            editor.setTabChangesFocus(True)
            editor.setMaximumHeight(75)
            column.addWidget(title)
            column.addWidget(editor)
            columns.addLayout(column, 1)
            editor.textChanged.connect(self.clear_result)
            self.sources.append(title)
            self.inputs.append(editor)
        root.addLayout(columns)
        self.inspect = QPushButton("复核两道已填样点", objectName=_PREFIX + "Inspect")
        self.inspect.setAutoDefault(False)
        self.inspect.setDefault(False)
        root.addWidget(self.inspect, alignment=Qt.AlignmentFlag.AlignLeft)
        self.status = _text(_PREFIX + "Status")
        root.addWidget(self.status)
        picks = QHBoxLayout()
        self.lane = QComboBox(objectName=_PREFIX + "Lane")
        self.lane.setAccessibleName("先明确选择查看哪一道")
        self.lane.setPlaceholderText("请选择本道")
        self.frame = QComboBox(objectName=_PREFIX + "Frame")
        self.frame.setAccessibleName("再明确选择本道的原料顶或实际层")
        self.frame.setPlaceholderText("请选择本道的帧")
        picks.addWidget(self.lane, 1)
        picks.addWidget(self.frame, 1)
        root.addLayout(picks)
        self.table = QTableWidget(0, 7, objectName=_PREFIX + "Table")
        self.table.setAccessibleName("本道逐层名义样点和对应原动作")
        self.table.setHorizontalHeaderLabels(("点", "X (mm)", "Y (mm)", "名义状态", "Z (mm)", "首触动作", "末降动作"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setMinimumHeight(115)
        root.addWidget(self.table, 1)
        self.detail = QPlainTextEdit(objectName=_PREFIX + "Detail", readOnly=True)
        self.detail.setAccessibleName("本道命中的真实原对象、动作号、起末工件 XYZ 和真圆弧")
        self.detail.setMaximumHeight(75)
        root.addWidget(self.detail)
        self.inspect.clicked.connect(self.compute)
        self.lane.currentIndexChanged.connect(self._show_lane)
        self.frame.currentIndexChanged.connect(self._show_frame)
        self.table.currentCellChanged.connect(self._locate)
        self.clear_binding()

    def current(self):
        return isValid(self) and self.isVisible() and self._frozen is not None and self._active(self._frozen)

    def sync(self):
        if isValid(self):
            self.inspect.setEnabled(self.current() and not self._busy
                                    and all(editor.toPlainText().strip() for editor in self.inputs))

    def install(self, frozen):
        self.clear_binding()
        self._frozen = frozen
        review = frozen[1]
        self.review.setText(f"本次两道复算摘要：{review['review_hash']}")
        for label, row in zip(self.sources, review["operations"], strict=True):
            frame = row["frame"]
            label.setText(f"{_lane_name(row)}\n工件系 {_quoted(frame['frame_id'])}，"
                          f"原点在图纸 ({_coords(frame['origin_drawing_xy_mm'])}) mm；"
                          "同向 XY，料顶 Z=0。")
        self.status.setText("请分别填两道的工件坐标，再明确复核。")
        self.sync()

    def clear_binding(self):
        self._frozen = None
        if isValid(self):
            self.review.clear()
            for label in self.sources:
                label.clear()
        self.leave()

    def leave(self):
        if isValid(self):
            for editor in self.inputs:
                with QSignalBlocker(editor):
                    editor.clear()
        self.clear_result()

    def _clear_rows(self):
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        self.detail.clear()

    def clear_result(self, *_):
        self._epoch += 1
        self._result = None
        if isValid(self):
            for picker in (self.lane, self.frame):
                with QSignalBlocker(picker):
                    picker.clear()
                    picker.setCurrentIndex(-1)
                picker.setEnabled(False)
            self._clear_rows()
            self.status.setText("尚未复核样点。" if self._frozen is not None else "请先复算当前已核混合方案。")
            self.sync()

    def compute(self):
        if self._busy or not self.inspect.isEnabled() or not self.current():
            return
        self.clear_result()
        frozen, epoch = self._frozen, self._epoch
        summary = frozen[1]

        def current():
            return self._epoch == epoch and self._frozen is frozen and self.current()

        self._busy = True
        self.sync()
        try:
            raw = []
            for index, (editor, row) in enumerate(zip(self.inputs, summary["operations"], strict=True), 1):
                try:
                    points = _points(editor.toPlainText(), max_count=probe.MAX_POINTS_PER_LANE, exact_integers=True)
                except ValueError as error:
                    raise ValueError(f"第 {index} 道：{error}") from error
                raw.append({key: row[key] for key in probe.LANE_IDENTITY_FIELDS} | {"points_work_xy_mm": points})
            queries = probe.requests(raw)
            result = self._commands._probe_project_mixed_recipe_pair_snapshot(frozen, queries, summary["review_hash"])
            if not current():
                return
            try:
                self._require_bound_result(result, frozen, queries)
            except (AttributeError, IndexError, KeyError, TypeError) as error:
                raise WorkbenchError("PREVIEW_MISMATCH", "两道样点报告不完整，未显示任何点。") from error
            if not current():
                return
            self._result = result
            with QSignalBlocker(self.lane):
                for row in result["lanes"]:
                    self.lane.addItem(_lane_name(row), row["operation_index"])
                self.lane.setCurrentIndex(-1)
            self.lane.setEnabled(True)
            self.status.setText("两道已复核；请明确选择一道及本道的帧。")
        except (ValueError, WorkbenchError) as error:
            if current():
                code = f"[{error.code}] " if isinstance(error, WorkbenchError) else ""
                self.status.setText(f"未复核两道样点：{code}{error}")
        finally:
            self._busy = False
            self.sync()

    @staticmethod
    def _require_bound_result(result, frozen, queries):
        original, summary = frozen[0][0], frozen[1]
        expectation = {k: summary[k] for k in ("document_id", "revision", "plan_id", "name", "record_hash")}
        expectation |= {"scope": probe.SCOPE, "source_review_hash": summary["review_hash"],
                        "source_batch_hash": summary["current_batch_hash"], "evaluated_motion": "cut_only"}
        lanes = result.get("lanes") if type(result) is dict else None
        if (type(lanes) is not list or len(lanes) != 2 or any(result.get(k) != v for k, v in expectation.items())
                or result.get("probe_hash") != cam.canonical_digest({k: v for k, v in result.items() if k != "probe_hash"})):
            raise WorkbenchError("PREVIEW_MISMATCH", "样点结果不属于当次完整双道复算。")
        for report, query, operation, lane in zip(lanes, queries, original, summary["operations"], strict=True):
            requested = [list(point) for point in query["points_work_xy_mm"]]
            frames = report.get("frames")
            if (any(report.get(k) != query[k] for k in probe.LANE_IDENTITY_FIELDS) or report.get("kind") != lane["kind"]
                    or report.get("point_count") != len(requested) or type(frames) is not list or len(frames) < 2
                    or report.get("frame_count") != len(frames)
                    or any([s["xy_mm"] for s in frame["samples"]] != requested for frame in frames)):
                raise WorkbenchError("PREVIEW_MISMATCH", "返回的本道工件坐标或样点顺序不属于本次输入；不显示任一道。")
            actions = set()
            for action in report["cut_actions"]:
                index = action["index"]
                if (type(index) is not int or not 0 <= index < len(operation.steps) or index in actions
                        or action["motion"] != "cut" or action != {"index": index, **operation.steps[index].as_dict()}):
                    raise WorkbenchError("PREVIEW_MISMATCH", "样点动作不是本道中实际已核的真实切段。")
                actions.add(index)
            for i, frame in enumerate(frames):
                if frame["frame_index"] != i or frame["layer_index"] != (i-1 if i else None):
                    raise WorkbenchError("PREVIEW_MISMATCH", "本道报告帧与原层号不符。")
                for sample in frame["samples"]:
                    if (sample["status"] not in _STATES
                            or any(value is not None and (type(value) is not int or value not in actions
                                                          or value >= frame["completed_action_count"])
                                   for value in (sample["first_contact_action_index"], sample["last_lowering_action_index"]))):
                        raise WorkbenchError("PREVIEW_MISMATCH", "样点指向本帧不能定位的动作，未显示任何点。")

    def _shown_lane(self):
        if not self.current() or self._result is None or self.lane.currentData() is None:
            return None
        return self._result["lanes"][self.lane.currentData()]

    def _shown_frame(self):
        lane = self._shown_lane()
        index = self.frame.currentData()
        return (lane, lane["frames"][index]) if lane is not None and index is not None else (lane, None)

    def _show_lane(self, *_):
        self._clear_rows()
        lane = self._shown_lane()
        with QSignalBlocker(self.frame):
            self.frame.clear()
            if lane is not None:
                for frame in lane["frames"]:
                    layer = frame["layer_index"]
                    self.frame.addItem("原料顶（切削前）" if layer is None else f"第 {layer+1} 层结束", frame["frame_index"])
            self.frame.setCurrentIndex(-1)
        self.frame.setEnabled(lane is not None)
        if lane is not None:
            self.status.setText(f"{_lane_name(lane)}：请明确选择本道的帧。")

    def _show_frame(self, *_):
        self._clear_rows()
        lane, frame = self._shown_frame()
        if frame is None:
            return
        self.status.setText(f"{_lane_name(lane)} · {self.frame.currentText()} · "
                            f"{frame['lowered_count']} 点名义降低；"
                            f"{frame['unreached_count']} 点未获名义触达证据。道内动作号从 1 起。")
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(frame["samples"]))
            for row, sample in enumerate(frame["samples"]):
                first, last = (sample[key] for key in ("first_contact_action_index", "last_lowering_action_index"))
                values = (row+1, *sample["xy_mm"], _STATES[sample["status"]], sample["z_mm"],
                          None if first is None else first+1, None if last is None else last+1)
                for column, value in enumerate(values):
                    item = QTableWidgetItem("—" if value is None else str(value))
                    if column == 0:
                        item.setData(Qt.ItemDataRole.UserRole, sample)
                    self.table.setItem(row, column, item)
            self.table.setCurrentCell(-1, -1)

    def _locate(self, row, *_):
        self.detail.clear()
        lane, frame = self._shown_frame()
        if frame is None or not 0 <= row < len(frame["samples"]):
            return
        sample = frame["samples"][row]
        first, last = (sample[key] for key in ("first_contact_action_index", "last_lowering_action_index"))
        if first is None:
            self.detail.setPlainText(f"{_lane_name(lane)}：本样点在此帧无可定位的切段。不是实物未切的证明。")
            return
        steps = {action["index"]: action for action in lane["cut_actions"]}
        roles = (("首触及末降", first),) if first == last else (("首次接触", first), ("最后降低", last))
        lines = [f"{_lane_name(lane)} · 工件系 {_quoted(lane['frame']['frame_id'])}"]
        for title, index in roles:
            if index is None:
                continue
            step = steps[index]
            lines.append(f"{title}：道内动作 {index+1}（零基偏移 {index}）· 原对象 {_quoted(step['entity_id'])}"
                         f" · 层/路径 {step['path_ref']}")
            lines.append(f"工件 XYZ ({_coords(step['start_mm'])}) → ({_coords(step['end_mm'])}) mm")
            if step["type"] == "arc":
                lines.append(f"真弧圆心 ({_coords(step['center_mm'])}) mm · 半径 {step['radius_mm']} mm "
                             f"· 起角 {step['start_angle_deg']}° · 有向扫角 {step['sweep_deg']:+g}°")
        self.detail.setPlainText("\n".join(lines))
