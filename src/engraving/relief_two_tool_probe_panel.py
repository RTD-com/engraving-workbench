"""Read-only desktop comparison of two independent v17 nominal histories."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHeaderView, QHBoxLayout, QPlainTextEdit, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .document import WorkbenchError
from .rectangular_island_probe_panel import _points, _STATES
from .relief_finishing_panel import _text
from .relief_job import SavedTwoToolReliefSnapshot
from .relief_playback import PlaybackError
from .relief_playback_panel import _location_text, _push
from .relief_two_tool_playback import MAX_POINTS, TwoToolPlaybackSnapshot
from .relief_two_tools import PHASES

_PREFIX = "reliefTwoToolProbe"
_PHASE = {"rough": "粗相", "finish": "精相"}
_SELECT_FRAMES = "已核对两相；请分别明确选择粗相与精相的帧。层与动作编号从 0 开始。"
_REFERENCES = (("首次接触", "first_contact_action_index"), ("最后降低", "last_lowering_action_index"))


def _coordinate(values):
    return "(" + ", ".join(map(str, values)) + ")"


def _action_detail(point, page):
    phase = _PHASE[page["phase"]]
    actions = {row["index"]: row for row in page["cited_actions"]}
    paragraphs = []
    for caption, key in _REFERENCES:
        index = point[key]
        if index is None:
            continue
        row = actions[index]
        motion = "入刀（料顶及以下）" if row["motion"] == "approach" else "切段"
        paragraphs.append(
            f"{caption} · {motion} · 阶段 {row['stage_id']} · 层 {row['layer_index']} · S20 动作 {index}"
            f"／S19 来源 {row['source_s19_action_index']}\n"
            f"工件 XYZ (mm)：{_coordinate(row['start_mm'])} → {_coordinate(row['end_mm'])}"
        )
    return f"{phase}：\n" + ("\n".join(paragraphs) if paragraphs else "该样点在所选帧无可定位动作。")


class TwoToolProbePanel(QWidget):
    def __init__(self, commands, guard, active, parent):
        super().__init__(parent, objectName=f"{_PREFIX}Panel")
        self._commands, self._guard, self._active = commands, guard, active
        self._source = self.snapshot = self._pages = None
        self._generation = 0
        self._computing = self._reading = False
        layout = QVBoxLayout(self)
        self.source = _text(f"{_PREFIX}Source")
        self.input = QPlainTextEdit(objectName=f"{_PREFIX}Input")
        self.input.setAccessibleName("每行明确输入两刀共用的工件 X, Y，单位毫米")
        self.input.setPlaceholderText("每行填一个共用工件 X, Y（mm），没有预填样点。")
        self.input.setTabChangesFocus(True)
        self.input.setMaximumHeight(73)
        self.prepare = _push(f"{_PREFIX}Prepare", "复核两刀共用的已填样点")
        self.prepare.setDefault(False)
        self.status = _text(f"{_PREFIX}Status")
        for control in (self.source, self.input, self.prepare, self.status):
            layout.addWidget(control)

        self.frames = tuple(QComboBox(objectName=f"{_PREFIX}{phase.title()}Frame") for phase in PHASES)
        self.tools = tuple(_text(f"{_PREFIX}{phase.title()}Tool") for phase in PHASES)
        choices = QHBoxLayout()
        for widget, tool, phase in zip(self.frames, self.tools, PHASES, strict=True):
            column = QVBoxLayout()
            widget.setAccessibleName(f"{_PHASE[phase]}：明确选择原料顶或结束层")
            column.addWidget(tool)
            column.addWidget(widget)
            choices.addLayout(column, 1)
            widget.currentIndexChanged.connect(self._choose_frames)
        layout.addLayout(choices)

        self.table = QTableWidget(0, 5, objectName=f"{_PREFIX}Table")
        self.table.setAccessibleName("同一工件 XY 下两相独立的名义 Z 和原动作")
        self.table.setMinimumHeight(120)
        self.table.setHorizontalHeaderLabels(("工件 XY (mm)", "粗相 · 状态 / 名义 Z (mm)", "粗相 · 首触 / 末降",
                                              "精相 · 状态 / 名义 Z (mm)", "精相 · 首触 / 末降"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        self.details = tuple(_text(f"{_PREFIX}{phase.title()}Action") for phase in PHASES)
        self.detail_scrollers = tuple(QScrollArea(objectName=f"{_PREFIX}{phase.title()}ActionScroll") for phase in PHASES)
        detail_row = QHBoxLayout()
        for scroll, detail, phase in zip(self.detail_scrollers, self.details, PHASES, strict=True):
            detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            scroll.setAccessibleName(f"{_PHASE[phase]}所选样点的原动作详情，可滚动")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setFixedHeight(96)
            scroll.setWidget(detail)
            detail_row.addWidget(scroll, 1)
        layout.addLayout(detail_row)
        self.input.textChanged.connect(self.retire)
        self.prepare.clicked.connect(self.compute)
        self.table.currentCellChanged.connect(self._pick_point)
        self.bind(None)

    def controls(self):
        return (self, self.source, self.input, self.prepare, self.status, self.table, *self.frames,
                *self.tools, *self.detail_scrollers, *self.details)

    def current(self):
        return isValid(self) and self._source is not None and self._active(self._source)

    def _sync(self):
        if isValid(self.prepare):
            self.prepare.setEnabled(self.current() and not self._computing and not self._reading
                                    and bool(self.input.toPlainText().strip()))

    def bind(self, saved):
        self._source = saved if isinstance(saved, SavedTwoToolReliefSnapshot) else None
        self.input.setEnabled(self._source is not None)
        if self._source is None:
            self.source.setText("只有当前已读的双刀复核项可以比较样点；试算和待确认重算不能作为来源。")
            self.source.setToolTip("")
        else:
            native = saved.preview.phases[0].snapshot.source
            frame = native.parameters["frame"]
            self.source.setText(
                f"工件坐标 {frame['frame_id']} · 工件原点在图纸 XY {_coordinate(frame['origin_drawing_xy_mm'])} mm，"
                f"工件 Z=0 对应设计 Z={frame['design_height_at_stock_top_mm']} mm。\n"
                "两相各从原料顶起算，不合并去料。虚拟横移和抬刀不计；不是连续覆盖、实料仿真或设备验证。"
            )
            self.source.setToolTip(f"已存双刀来源摘要 {saved.plan_hash}")
        self.retire()

    def _clear_rows(self):
        self._pages = None
        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setRowCount(0)
        for scroll, detail in zip(self.detail_scrollers, self.details, strict=True):
            detail.clear()
            scroll.verticalScrollBar().setValue(0)

    def retire(self):
        self._generation += 1
        self.snapshot = None
        if all(isValid(widget) for widget in self.controls()):
            self._clear_rows()
            self.status.clear()
            self.status.setToolTip("")
            for combo, label, kind in zip(self.frames, self.tools, PHASES, strict=True):
                with QSignalBlocker(combo):
                    combo.clear()
                    combo.addItem(f"明确选择{_PHASE[kind]}帧…", None)
                combo.setEnabled(False)
                label.setText(_PHASE[kind])
            self._sync()

    def compute(self):
        if self._computing or self._reading or not self.current() or not self.prepare.isEnabled():
            return
        saved = self._source
        self._computing = True
        ticket = self._generation + 1

        def owns():
            return ticket == self._generation and self._source is saved and self.current()

        try:
            self.retire()
            if not owns():
                return
            points = _points(self.input.toPlainText(), max_count=MAX_POINTS, exact_integers=True)
            snapshot = self._commands._relief_playback_two_tools_snapshot(
                saved.operation_id, {"points_work_mm": points}, reviewed=saved, **self._guard)
            if (not isinstance(snapshot, TwoToolPlaybackSnapshot) or snapshot.source is not saved
                    or snapshot.points_work_mm != tuple(map(tuple, points))):
                raise WorkbenchError("PREVIEW_MISMATCH", "双刀样点不属于当前已存来源和明确工件坐标。")
            if owns():
                self.snapshot = snapshot
                self._bind_frames(snapshot)
        except (WorkbenchError, ValueError) as issue:
            if owns():
                self._error(issue)
        finally:
            self._computing = False
            self._sync()

    def _bind_frames(self, snapshot):
        for combo, operand, label, phase in zip(self.frames, snapshot.phases, self.tools, PHASES, strict=True):
            tool = operand.source.preview.source.parameters["tool"]
            label.setText(f"{_PHASE[phase]} · {tool['tool_id']} · Ø{tool['diameter_mm']} mm")
            with QSignalBlocker(combo):
                combo.addItem("帧 0 · 本道原料顶（未加工）", 0)
                for frame in operand.frames[1:]:
                    combo.addItem(f"帧 {frame.frame_index} · {frame.stage_id} · 层 {frame.layer_index}", frame.frame_index)
            combo.setEnabled(True)
        self.status.setText(_SELECT_FRAMES)
        self.status.setToolTip(f"同点样点摘要 {snapshot.playback_hash}")

    def _choose_frames(self, _):
        if not self.current() or self.snapshot is None:
            return
        if self._reading:
            # A frame change while pages are returning invalidates the pair,
            # even when the widget is immediately switched back.
            self.retire()
            return
        self._clear_rows()
        snapshot, ticket = self.snapshot, self._generation
        indices = tuple(combo.currentData() for combo in self.frames)
        if None in indices:
            self.status.setText(_SELECT_FRAMES)
            return

        def owns():
            return (ticket == self._generation and self.current() and self.snapshot is snapshot
                    and tuple(combo.currentData() for combo in self.frames) == indices)

        self._reading = True
        self._sync()
        try:
            pages = []
            for phase, index in zip(PHASES, indices, strict=True):
                page = snapshot.page(phase, index, 0, MAX_POINTS)
                if not owns():
                    return
                snapshot.require_frozen_page(page, phase, index, 0, MAX_POINTS)
                pages.append(page)
            if owns():
                self._show_pages(*pages)
        except WorkbenchError as issue:
            if owns():
                self.retire()
                self._error(issue)
        finally:
            self._reading = False
            self._sync()

    def _show_pages(self, rough, finish):
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(rough["samples"]))
            for i, (r, f) in enumerate(zip(rough["samples"], finish["samples"], strict=True)):
                values = [_coordinate(r["xy_mm"])]
                for point in (r, f):
                    pair = (point[key] for _, key in _REFERENCES)
                    values.extend((f"{_STATES[point['status']]} / {point['z_mm']}",
                                   " / ".join("无" if n is None else str(n) for n in pair)))
                for j, value in enumerate(values):
                    self.table.setItem(i, j, QTableWidgetItem(value))
        self._pages = rough, finish
        self.status.setText("两相按各自所选帧独立复核。选一行查看真实命中动作及原 S19 位置。")

    def _pick_point(self, row, *_):
        for scroll, label in zip(self.detail_scrollers, self.details, strict=True):
            label.clear()
            scroll.verticalScrollBar().setValue(0)
        if not self.current() or self._pages is None or not 0 <= row < self.table.rowCount():
            return
        for label, page in zip(self.details, self._pages, strict=True):
            label.setText(_action_detail(page["samples"][row], page))

    def _error(self, issue):
        text = f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue)
        if isinstance(issue, PlaybackError):
            text = f"{issue.code}：{issue.reason}\n{_location_text(issue.location)}"
        self.status.setText(text)
