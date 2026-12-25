"""Render and navigate one frozen offline point playback, without recomputation."""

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
from .relief_job import KIND, PLANAR
from .relief_playback import PlaybackError, PlaybackFrames, PlaybackLocation, PlaybackSnapshot
from .relief_process import ProcessStep
from .toolpath_model import Motion

MENU_TITLE = "浮雕分层播放…"
DIALOG_TITLE = "浮雕分层播放（只读）"
PLANAR_MENU_TITLE = "二维工序分层播放…"
PLANAR_DIALOG_TITLE = "二维工序分层播放（只读）"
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
    ref = location.path_ref
    if type(ref) is tuple and len(ref) == 2 and all(type(value) is int and value >= 0 for value in ref):
        labels.append(f"路径 {ref[1]}")
    if location.action_index is not None:
        labels.append(f"动作 {location.action_index}")
    coordinates = []
    for term, point in (("起点", location.start_mm), ("末点", location.end_mm)):
        if point is not None:
            coordinates.append(f"{term} ({', '.join(map(str, point))})")
    if coordinates:
        labels.append("工件 XYZ (mm)：" + " → ".join(coordinates))
    return " · ".join(labels)


def _action_text(source, index, step):
    if isinstance(step, Motion):
        if step.motion not in _MOTIONS or step.path_ref is None:
            return None
        location = PlaybackLocation(source.operation_id, None, step.path_ref[0], index,
                                    step.start, step.end, step.path_ref)
        result = (f"{_MOTIONS[step.motion]} | {_location_text(location)}"
                  f" · 图形 {step.entity_id} · 工件坐标 {source.operation.frame.frame_id}")
        if (arc := step.arc) is not None:
            direction = "逆时针" if arc.sweep > 0 else "顺时针"
            center = ", ".join(map(str, arc.center))
            result += (f"\n真圆弧 · 圆心工件 XYZ (mm) ({center}) · 半径 {arc.radius} mm"
                       f" · 起角 {arc.start_angle}° · 扫角 {arc.sweep:+}°（{direction}）")
        return result
    if isinstance(step, ProcessStep) and step.line.motion in _MOTIONS:
        location = PlaybackLocation(source.operation_id, step.stage.stage_id, step.layer_index, index,
                                    step.line.start_mm, step.line.end_mm)
        return f"{_MOTIONS[step.line.motion]} | {_location_text(location)}"
    return None


class PlaybackPlot(QWidget):
    """Plot only sample dots, not colored cells or inferred coverage between dots."""

    probed = Signal(int)

    def __init__(self, name="reliefPlaybackPlot"):
        super().__init__(objectName=name)
        self.snapshot: PlaybackFrames | None = None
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
    button = QPushButton(title, objectName=name)
    button.setAutoDefault(False)
    return button


class PlaybackReview(QWidget):
    def __init__(self, active, name="reliefPlayback"):
        super().__init__(objectName=f"{name}Review")
        self._active = active
        self.snapshot: PlaybackFrames | None = None
        self.frame_index: int | None = None
        self.point_index: int | None = None
        self.action_index: int | None = None
        self.plot = PlaybackPlot(f"{name}Plot")
        self.frames = QComboBox(objectName=f"{name}Frames")
        self.frames.setAccessibleName("跳至已计算的工序层")
        self.summary = _text(f"{name}Summary")
        self.work_frame = _text(f"{name}WorkFrame")
        self.detail = _text(f"{name}Detail")
        self.action_detail = _text(f"{name}Action")
        self.previous = _push(f"{name}Previous", "上一帧")
        self.next = _push(f"{name}Next", "下一帧")
        self.play = _push(f"{name}Play", "播放")
        self.pause = _push(f"{name}Pause", "暂停")
        self.first = _push(f"{name}FirstContact", "定位首次接触")
        self.last = _push(f"{name}LastLowering", "定位最后降低")
        self.timer = QTimer(self, objectName=f"{name}Timer")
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
        layout.addWidget(self.work_frame)
        layout.addWidget(_text(f"{name}Legend",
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
        return (self, self.frames, self.summary, self.work_frame, self.detail, self.action_detail, self.plot, self.timer,
                self.previous, self.next, self.play, self.pause, self.first, self.last)

    def clear(self):
        self.timer.stop()
        self.snapshot, self.frame_index = None, None
        self.plot.set_frame(None, None)
        self.summary.clear()
        self.work_frame.clear()
        self.work_frame.hide()
        with QSignalBlocker(self.frames):
            self.frames.clear()
        self.frames.setEnabled(False)
        self._clear_point()
        self._update_navigation()

    def show_snapshot(self, snapshot):
        self.clear()
        self.snapshot = snapshot
        if isinstance(snapshot, PlaybackSnapshot):
            identity = snapshot.identity()
            frame = identity["work_frame"]
            x, y = frame["origin_drawing_xy_mm"]
            self.work_frame.setText(f"工件坐标 {frame['frame_id']} · 与图纸 XY 同向 · 工件原点在图纸 XY ({x}, {y}) mm。\n"
                                    f"料顶：工件 Z=0 对应设计 Z={frame['design_height_at_stock_top_mm']} mm；"
                                    f"虚拟安全面：工件 Z={identity['safety_z_mm']} mm。")
            self.work_frame.show()
        with QSignalBlocker(self.frames):
            for frame in snapshot.frames:
                label = f"帧 {frame.frame_index} · 原料顶"
                if frame.layer_index is not None:
                    phase = (f"{_PHASES[frame.stage_kind]} {frame.stage_id} · "
                             if frame.stage_kind is not None else "")
                    label = f"帧 {frame.frame_index} · {phase}层 {frame.layer_index}"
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
        stage = f"{frame.stage_id} · " if frame.stage_id is not None else ""
        progress = (f"{stage}层 {frame.layer_index} · 动作 {frame.first_action_index}–{frame.last_action_index}"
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
        if (index is None or frame.last_action_index is None or not 0 <= index < len(source.steps)
                or index > frame.last_action_index):
            return
        if (details := _action_text(source, index, source.steps[index])) is not None:
            self.action_index = index
            prefix = "最后降低" if lower else "首次接触"
            self.action_detail.setText(f"{prefix} · {details}")


def open_relief_playback(window):
    _open_playback(window, planar=False)


def open_planar_playback(window):
    _open_playback(window, planar=True)


def _open_playback(window, *, planar):
    commands = window.commands
    guard = commands.guard()
    name = "planarPlayback" if planar else "reliefPlayback"
    kind = PLANAR if planar else KIND
    scope_name = "二维" if planar else "浮雕"
    rows = [row for row in commands.cam_list(guard["document_id"])["operations"] if row["kind"] == kind]
    if not rows:
        window.status.setText(f"请先确认保存一个{scope_name}工序。")
        return
    widgets = window._command_form(PLANAR_DIALOG_TITLE if planar else DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(745, 610)
    picked = QComboBox(objectName=f"{name}Operation")
    picked.addItem(f"请选择已存{scope_name}工序", None)
    for row in rows:
        operation = row["operation_id"]
        detail = (f"{operation} · {row['parameters']['mode']}" if planar
                  else f"{operation[:8]} · {row['grid_id']}")
        picked.addItem(f"{detail} · {operation_status_text(row)}", row)
        picked.setItemData(picked.count() - 1, operation, Qt.ItemDataRole.ToolTipRole)
    form.addRow(f"已存{scope_name}工序", picked)
    sx = QLineEdit(objectName=f"{name}SpacingX")
    sy = QLineEdit(objectName=f"{name}SpacingY")
    form.addRow("X 采样间距上限 (mm)", sx)
    form.addRow("Y 采样间距上限 (mm)", sy)
    warning = _text(f"{name}Scope", "名义样点不代表全覆盖、实际去料或设备安全。"
                    "播放只翻阅已核对的数据，不执行任何设备动作。"
                    + ("层、路径和动作从 0 编号。" if planar else "层和动作从 0 编号。"))
    layout.addWidget(warning)

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog) and dialog.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    review = PlaybackReview(active, name)
    layout.addWidget(review, 1)
    diagnostic = _text(f"{name}Diagnostic")
    error = _text("error")
    layout.addWidget(diagnostic)
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    prepare = buttons.addButton("计算离线播放", QDialogButtonBox.ButtonRole.ActionRole)
    prepare.setObjectName(f"{name}Prepare")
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

    blocked = None

    def inputs(*_):
        clear_live()
        row = picked.currentData()
        if not active() or row is None:
            prepare.setEnabled(False)
            return
        if blocked is not None:
            diagnostic.setText(f"工序 {row['operation_id']} · {blocked}")
        prepare.setEnabled(blocked is None)

    def operation_changed(*_):
        nonlocal blocked
        blocked = None
        row = picked.currentData()
        if active() and row is not None:
            if row["kind"] != kind:
                blocked = "工序类型与当前播放不符。"
            elif not row["enabled"] or row["stale"]:
                reasons = row["stale_reasons"]
                missing = (" 原高度网格缺失。" if "MISSING_OPERATION_GRID" in reasons
                           else " 原图形缺失。" if "MISSING_OPERATION_GEOMETRY" in reasons else "")
                blocked = (f"{operation_status_text(row)}。{missing}"
                           "请先在工序管理处理，不生成播放帧。")
            elif planar:
                # No playback or preview on input changes. Only inspect the
                # declared S13 metadata for this explicitly chosen operation.
                try:
                    info = commands.get_machining_setup(row["operation_id"], **guard)
                    if info["setup"] is None:
                        blocked = "TOOLPATH_SETUP_REQUIRED：请先声明工序的 S13 毛坯、刀具和工件坐标。"
                    elif info["dependency_status"] == "unknown":
                        blocked = "UNKNOWN_OPERATION_DEPENDENCIES：历史依赖未知，请先重算预览并确认。"
                    elif info["setup"]["tool"]["kind"] != "flat_end":
                        blocked = "UNSUPPORTED_PLANAR_PLAYBACK_SETUP：二维播放仅支持已声明的平底刀。"
                except WorkbenchError as issue:
                    blocked = f"{issue.code}：{issue}"
        inputs()

    def calculate():
        if not active():
            return
        row = picked.currentData()
        if row is None or blocked is not None:
            inputs()
            return
        clear_live()
        try:
            if not sx.text().strip() or not sy.text().strip():
                raise ValueError("请明确填写 X、Y 采样间距。")
            spec = {"sample_spacing_mm": [float(sx.text().strip()), float(sy.text().strip())]}
            build = commands._planar_playback_snapshot if planar else commands._relief_playback_snapshot
            snapshot = build(row["operation_id"], spec, **guard)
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
        if isValid(dialog):
            dialog.removeEventFilter(filter_)

    dialog.finished.connect(detach)
    picked.currentIndexChanged.connect(operation_changed)
    for entry in (sx, sy):
        entry.textChanged.connect(inputs)
    prepare.clicked.connect(calculate)
    dialog.open()
