"""Render and navigate one frozen offline relief point playback, without recomputation."""

from math import hypot

from PySide6.QtCore import QRectF, QSize, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .cam_operation_panel import operation_status_text
from .document import WorkbenchError
from .relief_finishing_panel import _FormVisibility, _View, _text
from .relief_job import KIND
from .relief_playback import PlaybackError, PlaybackLocation, PlaybackSnapshot

MENU_TITLE = "浮雕分层播放…"
DIALOG_TITLE = "浮雕分层播放（只读）"
_FRAME_INTERVAL_MS = 360
_PHASES = {"rough": "粗加工", "finish": "精加工"}
_MOTIONS = {"approach": "垂直进入", "cut": "切削预览"}
_STYLES = {"unreached": ("未到达", "#637586"), "contact_only": ("仅接触", "#cc780c"),
           "lowered": ("已降低", "#007d68")}


def _location_text(location):
    labels = [f"工序 {location.operation_id}"]
    if location.stage_id is not None:
        labels.append(f"阶段 {location.stage_id}")
    if location.layer_index is not None:
        labels.append(f"层 {location.layer_index}")
    if location.action_index is not None:
        labels.append(f"动作 {location.action_index}")
    coordinates = []
    for term, point in (("起点", location.start_mm), ("末点", location.end_mm)):
        if point is not None:
            coordinates.append(f"{term} ({', '.join(map(str, point))})")
    if coordinates:
        labels.append("工件 XYZ (mm)：" + " → ".join(coordinates))
    return " · ".join(labels)


class PlaybackPlot(QWidget):
    """Plot only sample dots, not colored cells or inferred coverage between dots."""

    probed = Signal(int)

    def __init__(self):
        super().__init__(objectName="reliefPlaybackPlot")
        self.snapshot: PlaybackSnapshot | None = None
        self.frame_index: int | None = None
        self.selected_index: int | None = None
        self.setAccessibleName("名义工件 XY 等比样点状态")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumHeight(180)

    def sizeHint(self):
        return QSize(555, 265)

    def set_frame(self, snapshot, index):
        self.snapshot, self.frame_index, self.selected_index = snapshot, index, None
        self.update()

    def _view(self):
        if self.snapshot is None:
            return None
        left, bottom, right, top = self.snapshot.bounds
        canvas = QRectF(self.rect()).adjusted(13, 13, -13, -13)
        if canvas.isEmpty():
            return None
        width, height = right - left, top - bottom
        scale = min(canvas.width() / width, canvas.height() / height)
        frame = QRectF(0., 0., width * scale, height * scale)
        frame.moveCenter(canvas.center())
        return _View(frame, scale, left, top)

    def _dot_radius(self, view):
        spacing = min((float(b - a) for axis in (self.snapshot.x_axis, self.snapshot.y_axis)
                       for a, b in zip(axis, axis[1:])), default=float("inf"))
        return min(3.5, spacing * view.scale * .31)

    def _projected(self, view):
        snapshot = self.snapshot
        x = tuple(float(value) for value in snapshot.x_axis)
        return (view.to_pixels(xx, float(yy)) for yy in snapshot.y_axis for xx in x)

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor("#f6f8fa"))
            view = self._view()
            if view is None or self.frame_index is None:
                return
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor("#5e6b76"), 1.))
            painter.drawRect(view.frame)
            painter.setClipRect(view.frame)
            painter.setPen(Qt.PenStyle.NoPen)
            colors = {status: QColor(color) for status, (_, color) in _STYLES.items()}
            radius = self._dot_radius(view)
            marked = None
            points = self.snapshot.frames[self.frame_index].points
            for i, (center, point) in enumerate(zip(self._projected(view), points, strict=True)):
                painter.setBrush(colors[point.status])
                painter.drawEllipse(center, radius, radius)
                if i == self.selected_index:
                    marked = center
            if marked is not None:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#202d38"), 1.))
                painter.drawEllipse(marked, radius + 2, radius + 2)
        finally:
            painter.end()

    def mousePressEvent(self, event):
        view = self._view()
        if event.button() != Qt.MouseButton.LeftButton or view is None or not view.frame.contains(event.position()):
            super().mousePressEvent(event)
            return
        x, y = event.position().x(), event.position().y()
        preferred = min(((hypot(p.x() - x, p.y() - y), i) for i, p in enumerate(self._projected(view))),
                        default=(float("inf"), -1))
        self.probed.emit(preferred[1] if preferred[0] <= self._dot_radius(view) + .35 else -1)


def _push(name, title):
    button = QPushButton(title, objectName=f"reliefPlayback{name}")
    button.setAutoDefault(False)
    return button


class PlaybackReview(QWidget):
    def __init__(self, active):
        super().__init__(objectName="reliefPlaybackReview")
        self._active = active
        self.snapshot: PlaybackSnapshot | None = None
        self.frame_index: int | None = None
        self.point_index: int | None = None
        self.action_index: int | None = None
        self.plot = PlaybackPlot()
        self.frames = QComboBox(objectName="reliefPlaybackFrames")
        self.frames.setAccessibleName("跳至已计算的工序层")
        self.summary = _text("reliefPlaybackSummary")
        self.detail = _text("reliefPlaybackDetail")
        self.action_detail = _text("reliefPlaybackAction")
        self.previous = _push("Previous", "上一帧")
        self.next = _push("Next", "下一帧")
        self.play = _push("Play", "播放")
        self.pause = _push("Pause", "暂停")
        self.first = _push("FirstContact", "定位首次接触")
        self.last = _push("LastLowering", "定位最后降低")
        self.timer = QTimer(self, objectName="reliefPlaybackTimer")
        self.timer.setInterval(_FRAME_INTERVAL_MS)
        self.timer.timeout.connect(self._advance)
        self.frames.currentIndexChanged.connect(self._jump)
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self.play.clicked.connect(self._start)
        self.pause.clicked.connect(self._stop)
        self.plot.probed.connect(self._point)
        self.first.clicked.connect(lambda: self._locate(False))
        self.last.clicked.connect(lambda: self._locate(True))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        navigation = QHBoxLayout()
        navigation.addWidget(self.frames, 1)
        for button in (self.previous, self.next, self.play, self.pause):
            navigation.addWidget(button)
        layout.addLayout(navigation)
        layout.addWidget(self.summary)
        layout.addWidget(_text("reliefPlaybackLegend",
                               "工件 XY 等比：灰点未到达，橙点仅接触，绿点已降低；无点的背景未采样。"))
        layout.addWidget(self.plot, 1)
        layout.addWidget(self.detail)
        link = QHBoxLayout()
        link.addWidget(self.first)
        link.addWidget(self.last)
        link.addStretch()
        layout.addLayout(link)
        layout.addWidget(self.action_detail)
        self.clear()

    def controls(self):
        return (self, self.frames, self.summary, self.detail, self.action_detail, self.plot, self.timer,
                self.previous, self.next, self.play, self.pause, self.first, self.last)

    def clear(self):
        self.timer.stop()
        self.snapshot, self.frame_index = None, None
        self.plot.set_frame(None, None)
        self.summary.clear()
        with QSignalBlocker(self.frames):
            self.frames.clear()
        self.frames.setEnabled(False)
        self._clear_point()
        self._update_navigation()

    def show_snapshot(self, snapshot):
        self.clear()
        self.snapshot = snapshot
        with QSignalBlocker(self.frames):
            for frame in snapshot.frames:
                label = f"帧 {frame.frame_index} · 原料顶"
                if frame.layer_index is not None:
                    label = (f"帧 {frame.frame_index} · {_PHASES[frame.stage_kind]}"
                             f" {frame.stage_id} · 层 {frame.layer_index}")
                self.frames.addItem(label, frame.frame_index)
        self.frames.setEnabled(True)
        self._show_frame(0)

    def _clear_point(self):
        self.point_index, self.action_index = None, None
        self.detail.clear()
        self.action_detail.clear()
        self.first.setEnabled(False)
        self.last.setEnabled(False)

    def _update_navigation(self):
        has_next = (self.snapshot is not None and self.frame_index is not None
                    and self.frame_index + 1 < len(self.snapshot.frames))
        running = self.timer.isActive()
        self.previous.setEnabled(self.frame_index is not None and self.frame_index > 0)
        self.next.setEnabled(has_next)
        self.play.setEnabled(has_next and not running)
        self.pause.setEnabled(running)

    def _show_frame(self, index):
        frame = self.snapshot.frames[index]
        self.frame_index = index
        if index + 1 == len(self.snapshot.frames):
            self.timer.stop()
        with QSignalBlocker(self.frames):
            self.frames.setCurrentIndex(index)
        self._clear_point()
        self.plot.set_frame(self.snapshot, index)
        info = frame.report()
        progress = (f"{frame.stage_id} · 层 {frame.layer_index} · 动作 {frame.first_action_index}–{frame.last_action_index}"
                    if frame.layer_index is not None else "原料顶 · 未播放动作")
        self.summary.setText(f"{progress} | 未到达 {info['unreached_count']}，仅接触 {info['contact_only_count']}，"
                             f"已降低 {info['lowered_count']} · 最低样点 Z {info['min_z_mm']} mm")
        self._update_navigation()

    def _jump(self, index):
        if self._active() and self.snapshot is not None and 0 <= index < len(self.snapshot.frames):
            self._stop()
            self._show_frame(index)

    def _move(self, change):
        if self._active() and self.frame_index is not None:
            self._jump(self.frame_index + change)

    def _start(self):
        if (self._active() and self.snapshot is not None and self.frame_index is not None
                and self.frame_index + 1 < len(self.snapshot.frames)):
            self.timer.start()
            self._update_navigation()

    def _stop(self):
        self.timer.stop()
        self._update_navigation()

    def _advance(self):
        if not self._active() or self.snapshot is None or self.frame_index is None:
            self._stop()
            return
        if not self.timer.isActive():
            return
        if self.frame_index + 1 < len(self.snapshot.frames):
            self._show_frame(self.frame_index + 1)
        else:
            self._stop()

    def _point(self, index):
        if not self._active() or self.snapshot is None or self.frame_index is None:
            return
        self._stop()
        self._clear_point()
        frame = self.snapshot.frames[self.frame_index]
        self.plot.selected_index = None
        self.plot.update()
        if not 0 <= index < len(frame.points):
            self.detail.setText("未采样背景：没有此处的名义高度或对应动作。")
            return
        self.point_index = self.plot.selected_index = index
        self.plot.update()
        point = frame.points[index]
        report = point.report(index, self.snapshot.x_axis, self.snapshot.y_axis)
        x, y = report["xy_mm"]
        self.detail.setText(f"样点 {index} · {_STYLES[report['status']][0]} · 工件 "
                            f"XYZ (mm) ({x}, {y}, {point.z_mm})。")
        self.first.setEnabled(point.first_contact_action_index is not None)
        self.last.setEnabled(point.last_lowering_action_index is not None)
        self._locate(point.last_lowering_action_index is not None)

    def _locate(self, lower):
        if (not self._active() or self.snapshot is None or self.frame_index is None or self.point_index is None):
            return
        self.action_index = None
        self.action_detail.clear()
        frame = self.snapshot.frames[self.frame_index]
        point = frame.points[self.point_index]
        index = point.last_lowering_action_index if lower else point.first_contact_action_index
        source = self.snapshot.source
        if index is None or frame.last_action_index is None or not 0 <= index <= frame.last_action_index:
            return
        step = source.steps[index]
        if step.line.motion not in _MOTIONS:
            return
        self.action_index = index
        location = PlaybackLocation(source.operation_id, step.stage.stage_id, step.layer_index, index,
                                    step.line.start_mm, step.line.end_mm)
        prefix = "最后降低" if lower else "首次接触"
        self.action_detail.setText(f"{prefix} · {_MOTIONS[step.line.motion]} | {_location_text(location)}")


def open_relief_playback(window):
    commands = window.commands
    guard = commands.guard()
    rows = [row for row in commands.cam_list(guard["document_id"])["operations"] if row["kind"] == KIND]
    if not rows:
        window.status.setText("请先确认保存一个浮雕工序。")
        return
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(745, 610)
    picked = QComboBox(objectName="reliefPlaybackOperation")
    picked.addItem("请选择已存浮雕工序", None)
    for row in rows:
        picked.addItem(f"{row['operation_id'][:8]} · {row['grid_id']} · {operation_status_text(row)}", row)
    form.addRow("已存浮雕工序", picked)
    sx = QLineEdit(objectName="reliefPlaybackSpacingX")
    sy = QLineEdit(objectName="reliefPlaybackSpacingY")
    form.addRow("X 采样间距上限 (mm)", sx)
    form.addRow("Y 采样间距上限 (mm)", sy)
    warning = _text("reliefPlaybackScope", "名义样点不代表全覆盖、实际去料或设备安全。"
                    "播放只翻阅已核对的数据，不执行任何设备动作。层和动作从 0 编号。")
    layout.addWidget(warning)

    def active():
        return (window._form_is_current(dialog) and dialog.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    review = PlaybackReview(active)
    layout.addWidget(review, 1)
    diagnostic = _text("reliefPlaybackDiagnostic")
    error = _text("error")
    layout.addWidget(diagnostic)
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    prepare = buttons.addButton("计算离线播放", QDialogButtonBox.ButtonRole.ActionRole)
    prepare.setObjectName("reliefPlaybackPrepare")
    prepare.setAutoDefault(False)
    prepare.setEnabled(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    form_controls = (dialog, diagnostic, error, prepare, *review.controls())

    def clear_live():
        if all(isValid(widget) for widget in form_controls):
            review.clear()
            diagnostic.clear()
            error.clear()

    def retire():
        clear_live()
        if isValid(prepare):
            prepare.setEnabled(False)

    def inputs(*_):
        clear_live()
        row = picked.currentData()
        if not active() or row is None:
            prepare.setEnabled(False)
            return
        if not row["enabled"] or row["stale"]:
            missing = " 原高度网格缺失。" if "MISSING_OPERATION_GRID" in row["stale_reasons"] else ""
            diagnostic.setText(f"工序 {row['operation_id']} · {operation_status_text(row)}。{missing}"
                               "请先在工序管理处理，不生成播放帧。")
        prepare.setEnabled(row["enabled"] and not row["stale"])

    def calculate():
        if not active():
            return
        row = picked.currentData()
        if row is None or not row["enabled"] or row["stale"]:
            inputs()
            return
        clear_live()
        try:
            if not sx.text().strip() or not sy.text().strip():
                raise ValueError("请明确填写 X、Y 采样间距。")
            spec = {"sample_spacing_mm": [float(sx.text().strip()), float(sy.text().strip())]}
            snapshot = commands._relief_playback_snapshot(row["operation_id"], spec, **guard)
        except PlaybackError as issue:
            error.setText(f"{issue.code}：未生成任何帧。")
            diagnostic.setText(_location_text(issue.location) + "\n" + issue.reason)
            return
        except WorkbenchError as issue:
            diagnostic.setText(f"{issue.code}：{issue}")
            return
        except (ValueError, OverflowError) as issue:
            error.setText(str(issue))
            return
        if active():
            review.show_snapshot(snapshot)

    dialog._repair_reset = retire
    dialog.preview_hidden.connect(clear_live)
    filter_ = _FormVisibility(dialog, window, clear_live)
    dialog._playback_visibility = filter_

    def detach(_):
        if isValid(window):
            window.removeEventFilter(filter_)
        dialog.removeEventFilter(filter_)

    dialog.finished.connect(detach)
    picked.currentIndexChanged.connect(inputs)
    for entry in (sx, sy):
        entry.textChanged.connect(inputs)
    prepare.clicked.connect(calculate)
    dialog.open()
