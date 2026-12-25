"""Explicit S22 points on one saved rectangle or keepout source already reviewed in this dialog."""

from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget
from shiboken6 import isValid

from .document import WorkbenchError
from .rectangular_island_probe_panel import _points
from .relief_finishing_panel import _text
from .relief_job import KEEP_OUT_SAVED_SCOPE, SAVED_SCOPE, SavedReliefSnapshot
from .relief_playback import (
    MAX_EXPLICIT_POINTS, MAX_KEEP_OUT_POINTS, ExplicitPlaybackSnapshot, KeepoutPlaybackSnapshot, PlaybackError,
)
from .relief_playback_panel import PlaybackReview, _location_text, _push


class _SavedPointProbePanel(QWidget):
    def __init__(self, commands, guard, active, parent, *, keepout):
        prefix = "reliefKeepoutPlayback" if keepout else "reliefExplicitPlayback"
        super().__init__(parent, objectName=f"{prefix}Panel")
        self._commands, self._guard, self._active = commands, guard, active
        self._source = None
        self._keepout = keepout
        self._generation = 0
        self._running = False
        layout = QVBoxLayout(self)
        self.source_label = _text(f"{prefix}Source")
        self.input = QPlainTextEdit(objectName=f"{prefix}Input")
        self.input.setAccessibleName("每行明确输入工件 X, Y，单位毫米")
        self.input.setPlaceholderText("每行填写一个工件 X, Y（mm），没有默认点。")
        self.input.setTabChangesFocus(True)
        self.input.setMaximumHeight(78)
        self.prepare = _push(f"{prefix}Prepare", "计算已填样点")
        self.prepare.setDefault(False)
        self.status = _text(f"{prefix}Status")
        self.review = PlaybackReview(self.current, prefix, explicit_points=True)
        if not keepout:
            self.review.plot.setMinimumHeight(115)
        for control in (self.source_label, self.input, self.prepare, self.status):
            layout.addWidget(control)
        layout.addWidget(self.review, 1)
        self.input.textChanged.connect(self.retire)
        self.prepare.clicked.connect(self.compute)
        self.bind(None)

    def controls(self):
        return (self, self.source_label, self.input, self.prepare, self.status, *self.review.controls())

    def current(self):
        return isValid(self) and self._source is not None and self._active(self._source)

    def _sync(self):
        if isValid(self.prepare):
            self.prepare.setEnabled(self.current() and not self._running and bool(self.input.toPlainText().strip()))

    def retire(self):
        self._generation += 1
        if all(isValid(control) for control in self.controls()):
            self.review.clear()
            self.status.clear()
            self._sync()

    def bind(self, saved):
        scope = KEEP_OUT_SAVED_SCOPE if self._keepout else SAVED_SCOPE
        self._source = saved if type(saved) is SavedReliefSnapshot and saved.scope == scope else None
        if self._source is None:
            kind = "保留框" if self._keepout else "同刀矩形浮雕"
            self.source_label.setText(f"请先读取当前已存{kind}工序；过期预览或重算候选不能用作来源。")
        else:
            source = saved.preview.source
            frame = source.parameters["frame"]
            origin = ", ".join(map(str, frame["origin_drawing_xy_mm"]))
            self.source_label.setText(f"工序 {saved.operation_id} · 原网格 {source.grid_id}\n"
                                      f"工件坐标 {frame['frame_id']} · 与图纸 XY 同向，工件原点在图纸 XY ({origin}) mm；"
                                      f"工件 Z=0 对应设计 Z={frame['design_height_at_stock_top_mm']} mm。\n"
                                      "仅复核明确样点。入刀只计料顶及以下，虚拟横移及抬刀不计。"
                                      "不代表连续覆盖、实际去料或设备安全。"
                                      + ("" if self._keepout else "同一刀具的粗、精帧从原料顶累计。样点、层与动作从 0 编号。"))
            self.source_label.setToolTip(f"已存来源摘要 {saved.plan_hash}")
        if self._source is None:
            self.source_label.setToolTip("")
        self.input.setEnabled(self._source is not None)
        self.retire()

    def compute(self):
        if self._running or not self.current() or not self.prepare.isEnabled():
            return
        saved = self._source
        self._running = True
        ticket = self._generation + 1

        def owns():
            return ticket == self._generation and self._source is saved and self.current()

        try:
            self.retire()
            if not owns():
                return
            maximum = MAX_KEEP_OUT_POINTS if self._keepout else MAX_EXPLICIT_POINTS
            points = _points(self.input.toPlainText(), max_count=maximum, exact_integers=True)
            spec = {"points_work_mm": points}
            if self._keepout:
                expected = KeepoutPlaybackSnapshot
                snapshot = self._commands._relief_playback_keepout_snapshot(
                    saved.operation_id, spec, **self._guard, reviewed=saved)
            else:
                expected = ExplicitPlaybackSnapshot
                snapshot = self._commands._relief_playback_explicit_points_snapshot(
                    saved.operation_id, spec, saved.plan_hash, **self._guard, reviewed=saved)
            if (type(snapshot) is not expected or snapshot.source is not saved
                    or snapshot.points_work_mm != tuple(map(tuple, points))):
                raise WorkbenchError("PREVIEW_MISMATCH", "名义样点快照不属于已读工序或本次明确坐标。")
            if owns():
                self.review.show_snapshot(snapshot)
            if not owns() and isValid(self.review):
                self.review.clear()
        except (WorkbenchError, ValueError) as issue:
            if owns():
                text = f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue)
                if isinstance(issue, PlaybackError):
                    text = f"{issue.code}：{issue.reason}\n{_location_text(issue.location)}"
                self.status.setText(text)
        finally:
            self._running = False
            self._sync()


class KeepoutProbePanel(_SavedPointProbePanel):
    def __init__(self, commands, guard, active, parent):
        super().__init__(commands, guard, active, parent, keepout=True)


class ExplicitReliefProbePanel(_SavedPointProbePanel):
    def __init__(self, commands, guard, active, parent):
        super().__init__(commands, guard, active, parent, keepout=False)
