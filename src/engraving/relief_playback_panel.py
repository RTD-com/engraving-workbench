"""Render and navigate one frozen offline point playback, without recomputation."""

from math import hypot

from PySide6.QtCore import QEvent, QRectF, QSize, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .cam_operation_panel import operation_status_text
from .document import WorkbenchError
from .planar_playback import SAVED_CELL_SCOPE
from .relief_finishing_panel import _FormVisibility, _View, _strict_mm, _text
from .relief_job import KIND, L_KIND, PLANAR
from .relief_playback import (
    ExplicitPlaybackSnapshot, KeepoutPlaybackSnapshot, LPlaybackSnapshot, PlaybackError, PlaybackFrames,
    PlaybackLocation, PlaybackSnapshot, PointState,
)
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
_LEGEND = "工件 XY 等比：灰点未到达，橙点仅接触，绿点已降低；无点的背景未采样。"
_CUTOUT_COLOR = "#e9edf0"
_KEEPOUT_COLOR = "#e8e0ee"
_CUTOUT_CLICK = -2
_EXPLICIT_FRAMES = (ExplicitPlaybackSnapshot, KeepoutPlaybackSnapshot)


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
        self.snapshot: PlaybackFrames | ExplicitPlaybackSnapshot | KeepoutPlaybackSnapshot | None = None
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
        if isinstance(self.snapshot, _EXPLICIT_FRAMES):
            return 3.5  # Explicit points have no lattice step; their coordinates can also be picked from the list.
        spacing = min((float(b - a) for axis in (self.snapshot.x_axis, self.snapshot.y_axis)
                       for a, b in zip(axis, axis[1:])), default=float("inf"))
        return min(3.5, spacing * view.scale * .31)

    def _projected(self, view):
        snapshot = self.snapshot
        if isinstance(snapshot, _EXPLICIT_FRAMES):
            return (view.to_pixels(x, y) for x, y in snapshot.points_work_mm)
        x = tuple(float(value) for value in snapshot.x_axis)
        return (view.to_pixels(xx, float(yy)) for yy in snapshot.y_axis for xx in x)

    def _cutout_rect(self, view):
        if isinstance(self.snapshot, KeepoutPlaybackSnapshot):
            a, b, c, d = self.snapshot.keepout
        elif isinstance(self.snapshot, LPlaybackSnapshot):
            a, b, c, d = self.snapshot.corner
        else:
            return None
        return QRectF(view.to_pixels(a, d), view.to_pixels(c, b))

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
            absent = self._cutout_rect(view)
            painter.save()
            if absent is None:
                painter.setClipRect(view.frame)
            else:
                color = _KEEPOUT_COLOR if isinstance(self.snapshot, KeepoutPlaybackSnapshot) else _CUTOUT_COLOR
                painter.fillRect(absent, QColor(color))
                clip = QPainterPath()
                clip.addRect(view.frame)
                clip.addRect(absent)
                clip.setFillRule(Qt.FillRule.OddEvenFill)
                painter.setClipPath(clip)
            painter.setPen(Qt.PenStyle.NoPen)
            colors = {status: QColor(color) for status, (_, color) in _STYLES.items()}
            radius = self._dot_radius(view)
            marked = None
            points = self.snapshot.frames[self.frame_index].points
            for i, (center, point) in enumerate(zip(self._projected(view), points, strict=True)):
                if not isinstance(point, PointState):
                    continue
                painter.setBrush(colors[point.status])
                painter.drawEllipse(center, radius, radius)
                if i == self.selected_index:
                    marked = center
            if marked is not None:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#202d38"), 1.))
                painter.drawEllipse(marked, radius + 2, radius + 2)
            painter.restore()
            if absent is not None:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#68737d"), 1., Qt.PenStyle.DashLine))
                painter.drawRect(absent)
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
        index = preferred[1] if preferred[0] <= self._dot_radius(view) + .35 else -1
        absent = self._cutout_rect(view)
        if absent is not None and absent.contains(event.position()):
            point = self.snapshot.frames[self.frame_index].points[index] if index >= 0 else None
            # A rounded display position cannot select a nearby evaluated dot
            # from the closed missing corner. Exact excluded slots remain addressable.
            if point is None or isinstance(point, PointState):
                index = _CUTOUT_CLICK
        self.probed.emit(index)


def _push(name, title):
    button = QPushButton(title, objectName=name)
    button.setAutoDefault(False)
    return button


class PlaybackReview(QWidget):
    def __init__(self, active, name="reliefPlayback", *, explicit_points=False):
        super().__init__(objectName=f"{name}Review")
        self._active = active
        self.snapshot: PlaybackFrames | ExplicitPlaybackSnapshot | KeepoutPlaybackSnapshot | None = None
        self.frame_index: int | None = None
        self.point_index: int | None = None
        self.action_index: int | None = None
        self.plot = PlaybackPlot(f"{name}Plot")
        self.frames = QComboBox(objectName=f"{name}Frames")
        self.frames.setAccessibleName("跳至已计算的工序层")
        self.summary = _text(f"{name}Summary")
        self.work_frame = _text(f"{name}WorkFrame")
        self.legend = _text(f"{name}Legend", _LEGEND)
        self.detail = _text(f"{name}Detail")
        self.action_detail = _text(f"{name}Action")
        self.points = QComboBox(objectName=f"{name}Points") if explicit_points else None
        if self.points is not None:
            self.points.setAccessibleName("按实际工件坐标选择一个已填样点")
            self.points.currentIndexChanged.connect(self._pick_from_list)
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
        layout.addWidget(self.legend)
        layout.addWidget(self.plot, 1)
        if self.points is not None:
            layout.addWidget(self.points)
        layout.addWidget(self.detail)
        link = QHBoxLayout()
        link.addWidget(self.first)
        link.addWidget(self.last)
        link.addStretch()
        layout.addLayout(link)
        layout.addWidget(self.action_detail)
        self.clear()

    def controls(self):
        return (self, self.frames, self.summary, self.work_frame, self.legend, self.detail, self.action_detail, self.plot, self.timer,
                self.previous, self.next, self.play, self.pause, self.first, self.last,
                *((self.points,) if self.points is not None else ()))

    def clear(self):
        self.timer.stop()
        self.snapshot, self.frame_index = None, None
        self.plot.set_frame(None, None)
        self.summary.clear()
        self.summary.setToolTip("")
        self.work_frame.clear()
        self.work_frame.hide()
        self.legend.setText(_LEGEND)
        with QSignalBlocker(self.frames):
            self.frames.clear()
        self.frames.setEnabled(False)
        if self.points is not None:
            with QSignalBlocker(self.points):
                self.points.clear()
                self.points.addItem("按工件 XY 选择明确样点…", None)
            self.points.setEnabled(False)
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
        if isinstance(snapshot, (LPlaybackSnapshot, *_EXPLICIT_FRAMES)):
            if isinstance(snapshot, KeepoutPlaybackSnapshot):
                self.legend.setText(_LEGEND + " 淡紫闭框内含边界不评估，不绘制样点。")
            elif isinstance(snapshot, LPlaybackSnapshot):
                self.legend.setText(_LEGEND + " 虚线内的闭缺角不评估，不绘制样点。")
            source = snapshot.source
            native = source.preview.source
            self.summary.setToolTip(f"工序 {source.operation_id} · 修订 {native.revision} · 网格 {native.grid_id}\n"
                                    f"边界 {native.boundary_id}\n"
                                    f"S19 来源摘要 {native.plan_hash}\nS20 分层摘要 {source.preview.plan_hash}\n"
                                    f"已存来源摘要 {source.plan_hash}\n播放摘要 {snapshot.playback_hash}")
            if isinstance(snapshot, _EXPLICIT_FRAMES) and self.points is not None:
                with QSignalBlocker(self.points):
                    for index, (x, y) in enumerate(snapshot.points_work_mm):
                        suffix = " · 排除" if not isinstance(snapshot.frames[0].points[index], PointState) else ""
                        self.points.addItem(f"样点 {index} · 工件 XY ({x}, {y}) mm{suffix}", index)
                self.points.setEnabled(True)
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
        if self.points is not None:
            with QSignalBlocker(self.points):
                self.points.setCurrentIndex(0)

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
        counts = f"未到达 {info['unreached_count']}，仅接触 {info['contact_only_count']}，已降低 {info['lowered_count']}"
        minimum = f"最低样点 Z {info['min_z_mm']} mm"
        if isinstance(self.snapshot, LPlaybackSnapshot):
            progress = "L 形工件 · " + progress
            counts += f"，闭缺角未评估 {info['excluded_count']}"
            if info["min_z_mm"] is None:
                minimum = "无已评估样点"
        elif isinstance(self.snapshot, KeepoutPlaybackSnapshot):
            progress = "矩形保留框 · " + progress
            counts += f"，闭框未评估 {info['excluded_count']}"
            if info["min_z_mm"] is None:
                minimum = "无已评估样点"
        self.summary.setText(f"{progress} | {counts} · {minimum}")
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

    def _pick_from_list(self, _):
        index = self.points.currentData()
        self._point(-1 if index is None else index)

    def _point(self, index):
        if not self._active() or self.snapshot is None or self.frame_index is None:
            return
        self._stop()
        self._clear_point()
        frame = self.snapshot.frames[self.frame_index]
        self.plot.selected_index = None
        self.plot.update()
        keepout = isinstance(self.snapshot, KeepoutPlaybackSnapshot)
        excluded = "闭保留框未评估" if keepout else "闭缺角未评估"
        if index == _CUTOUT_CLICK:
            self.detail.setText(f"{excluded}：没有名义高度或对应动作。")
            return
        if not 0 <= index < len(frame.points):
            self.detail.setText("未采样背景：没有此处的名义高度或对应动作。")
            return
        point = frame.points[index]
        if isinstance(self.snapshot, _EXPLICIT_FRAMES):
            x, y = self.snapshot.points_work_mm[index]
        else:
            x, y = point.report(index, self.snapshot.x_axis, self.snapshot.y_axis)["xy_mm"]
        if self.points is not None:
            with QSignalBlocker(self.points):
                self.points.setCurrentIndex(self.points.findData(index))
        if not isinstance(point, PointState):
            self.detail.setText(f"工件 XY (mm) ({x}, {y}) · {excluded}：没有名义高度或对应动作。")
            return
        self.point_index = self.plot.selected_index = index
        self.plot.update()
        self.detail.setText(f"样点 {index} · {_STYLES[point.status][0]} · 工件 "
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
        if not isinstance(point, PointState):
            return
        index = point.last_lowering_action_index if lower else point.first_contact_action_index
        source = self.snapshot.source
        if (index is None or frame.last_action_index is None or not 0 <= index < len(source.steps)
                or index > frame.last_action_index):
            return
        if (details := _action_text(source, index, source.steps[index])) is not None:
            if isinstance(self.snapshot, _EXPLICIT_FRAMES):
                original = self.snapshot.source_action_indices[index]
                if original is None:
                    return
                details += f" · S19 来源动作 {original}"
            self.action_index = index
            prefix = "最后降低" if lower else "首次接触"
            self.action_detail.setText(f"{prefix} · {details}")


class _SavedPlanarVisibility(_FormVisibility):
    """Re-enable explicit reading after restore. Never restore a proof or compute a model."""

    def __init__(self, dialog, window, clear, resumed):
        super().__init__(dialog, window, clear)
        self._resumed = resumed

    def eventFilter(self, watched, event):
        super().eventFilter(watched, event)
        if event.type() == QEvent.Type.Show or (event.type() == QEvent.Type.WindowStateChange
                                                and not watched.isMinimized()):
            QTimer.singleShot(0, self, self._resumed)
        return False


def open_relief_playback(window):
    _open_playback(window, planar=False)


def open_planar_playback(window):
    _open_playback(window, planar=True)


def _open_playback(window, *, planar):
    commands = window.commands
    guard = commands.guard()
    name = "planarPlayback" if planar else "reliefPlayback"
    kinds = (PLANAR,) if planar else (KIND, L_KIND)
    scope_name = "二维" if planar else "浮雕"
    rows = [row for row in commands.cam_list(guard["document_id"])["operations"] if row["kind"] in kinds]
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
        if row["kind"] == L_KIND:
            detail += " · L 形浮雕"
        picked.addItem(f"{detail} · {operation_status_text(row)}", row)
        picked.setItemData(picked.count() - 1, operation, Qt.ItemDataRole.ToolTipRole)
    form.addRow(f"已存{scope_name}工序", picked)
    tabs = cell_toggle = None
    cell_pages = {}
    point_layout, point_form = layout, form
    if planar:
        tabs = QTabWidget(objectName=f"{name}Tabs")
        layout.addWidget(tabs, 1)
        point_page = QWidget(tabs)
        point_layout = QVBoxLayout(point_page)
        point_form = QFormLayout()
        point_layout.addLayout(point_form)
        tabs.addTab(point_page, "分层样点")
    sx = QLineEdit(objectName=f"{name}SpacingX")
    sy = QLineEdit(objectName=f"{name}SpacingY")
    point_form.addRow("X 采样间距上限 (mm)", sx)
    point_form.addRow("Y 采样间距上限 (mm)", sy)
    warning = _text(f"{name}Scope", "名义样点不代表全覆盖、实际去料或设备安全。"
                    "播放只翻阅已核对的数据，不执行任何设备动作。"
                    + ("层、路径和动作从 0 编号。" if planar else "层和动作从 0 编号。"))
    point_layout.addWidget(warning)

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog) and dialog.isVisible()
                and window.isVisible() and not dialog.isMinimized() and not window.isMinimized())

    def point_active():
        return active() and (tabs is None or tabs.currentIndex() == 0)

    def cell_active(index):
        return active() and tabs.currentIndex() == index

    review = PlaybackReview(point_active, name)
    point_layout.addWidget(review, 1)
    diagnostic = _text(f"{name}Diagnostic")
    error = _text("error")
    point_layout.addWidget(diagnostic)
    point_layout.addWidget(error)
    if planar:
        from .rectangular_island_cell_panel import CellProbePanel
        from .saved_cell_union_panel import SavedCellUnionPanel

        for index, key, title in ((1, "Cell", "整格复核"), (2, "CellUnion", "目标深度联合整格")):
            cell_page = QWidget(tabs)
            cells_layout = QVBoxLayout(cell_page)
            lock_cells = _push(f"{name}{key}Bind", "读取当前工序模型")
            lock_cells.setDefault(False)
            lock_cells.setEnabled(False)
            cells_layout.addWidget(lock_cells, alignment=Qt.AlignmentFlag.AlignLeft)
            cells_binding = _text(f"{name}{key}Binding")
            cells_layout.addWidget(cells_binding)

            def is_active(i=index):
                return cell_active(i)

            if index == 1:
                cell_review = CellProbePanel(lambda **args: commands.inspect_planar_playback_cells(**args),
                                             SAVED_CELL_SCOPE, is_active, cell_page, name + key)
            else:
                cell_review = SavedCellUnionPanel(lambda **args: commands.inspect_planar_playback_cell_union(**args),
                                                  is_active, cell_page, name + key)
            cell_review.input.setEnabled(False)
            cells_layout.addWidget(cell_review, 1)
            cell_pages[index] = cell_review, lock_cells, cells_binding
            tabs.addTab(cell_page, title)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    prepare = buttons.addButton("计算离线播放", QDialogButtonBox.ButtonRole.ActionRole)
    prepare.setObjectName(f"{name}Prepare")
    prepare.setAutoDefault(False)
    prepare.setEnabled(False)
    if planar:
        cell_toggle = buttons.addButton("整格复核…", QDialogButtonBox.ButtonRole.ActionRole)
        cell_toggle.setObjectName(f"{name}CellToggle")
        cell_toggle.setAutoDefault(False)
        cell_toggle.setDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    form_controls = (dialog, diagnostic, error, prepare, *review.controls())
    cell_generation = point_generation = 0
    cell_loading = False
    point_loading = False
    blocked, selected_setup = None, None

    def clear_points():
        nonlocal point_generation
        point_generation += 1
        if all(isValid(widget) for widget in form_controls):
            review.clear()
            diagnostic.clear()
            error.clear()

    def clear_cells():
        nonlocal cell_generation
        cell_generation += 1
        for cell_review, lock_cells, cells_binding in cell_pages.values():
            if isValid(cell_review):
                cell_review.clear_preview()
                cell_review.input.setEnabled(False)
                cells_binding.clear()
                lock_cells.setEnabled(False)

    def clear_live():
        clear_points()
        clear_cells()

    def retire():
        clear_live()
        if isValid(prepare):
            prepare.setEnabled(False)

    def sync_cells(*, explain=False):
        for index, (cell_review, lock_cells, cells_binding) in cell_pages.items():
            if not isValid(cell_review):
                continue
            usable = cell_active(index)
            row = picked.currentData()
            lock_cells.setEnabled(usable and row is not None and blocked is None and not cell_loading)
            cell_review.input.setEnabled(usable and cell_review.has_preview and not cell_loading)
            if explain and usable:
                if row is None:
                    cells_binding.setText("请先明确选择一个已存二维工序。")
                elif blocked is not None:
                    cells_binding.setText(f"工序 {row['operation_id']} · {blocked}")
                else:
                    cells_binding.setText("请先读取当前工序模型；不需要填写样点间距。")
            cell_review.sync()

    def sync_points():
        usable = point_active()
        row = picked.currentData()
        if usable and row is not None and blocked is not None:
            diagnostic.setText(f"工序 {row['operation_id']} · {blocked}")
        prepare.setVisible(tabs is None or tabs.currentIndex() == 0)
        prepare.setEnabled(usable and row is not None and blocked is None and not point_loading)

    def inputs(*_):
        clear_points()
        sync_points()

    def operation_changed(*_):
        nonlocal blocked, selected_setup
        blocked, selected_setup = None, None
        clear_cells()
        row = picked.currentData()
        if active() and row is not None:
            if row["kind"] not in kinds:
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
                    else:
                        selected_setup = info["setup"]
                except WorkbenchError as issue:
                    blocked = f"{issue.code}：{issue}"
        inputs()
        sync_cells(explain=True)

    def change_page(index):
        nonlocal point_generation
        point_generation += 1  # Cancel a pending point calculation without discarding displayed frames.
        clear_cells()
        if index == 0:
            review._update_navigation()
        else:
            review._stop()
        sync_points()
        sync_cells(explain=True)

    def enter_cells():
        if active():
            if tabs.currentIndex() != 1:
                tabs.setCurrentIndex(1)
            else:
                sync_cells(explain=not cell_pages[1][0].has_preview)

    def bind_cells(index):
        nonlocal cell_loading
        cell_review, lock_cells, cells_binding = cell_pages[index]
        if cell_loading or not cell_active(index) or not lock_cells.isEnabled():
            return
        row, setup = picked.currentData(), selected_setup
        if row is None or setup is None or blocked is not None:
            return
        clear_cells()
        ticket = cell_generation
        cell_loading = True
        sync_cells()
        oid = row["operation_id"]
        try:
            summary = commands.inspect_toolpath_model([oid], **guard)
            if cell_generation != ticket or not cell_active(index):
                return
            operations, digest = summary.get("operations"), summary.get("model_hash")
            if (summary.get("document_id") != guard["document_id"] or summary.get("revision") != guard["expected_revision"]
                    or type(operations) is not list or len(operations) != 1 or type(operations[0]) is not dict
                    or operations[0].get("operation_id") != oid or type(operations[0].get("source")) is not dict
                    or type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)
                    or operations[0].get("frame") != setup["frame"] or operations[0].get("tool") != setup["tool"]
                    or type(operations[0].get("arc_count")) is not int or operations[0]["arc_count"] < 0
                    or (review.snapshot is not None and (review.snapshot.source.operation_id != oid
                                                         or review.snapshot.source.model_hash != digest))):
                raise WorkbenchError("PREVIEW_MISMATCH", "S14 摘要不对应当前已存工序、工件声明或已生成的样点。")
            if operations[0]["arc_count"]:
                raise WorkbenchError("UNSUPPORTED_PLANAR_CELL_MOTION", "工序含真圆弧，不用弦替代；可返回原分层样点查看真弧。")
            request = {"operation_id": oid, "model_hash": digest, **guard}
            identity = {key: operations[0][key] for key in ("operation_id", "source", "tool", "frame")}
            identity |= {"document_id": guard["document_id"], "revision": guard["expected_revision"],
                         "stock": setup["stock"], "safety_z_mm": row["parameters"]["safety_z_mm"]}
            cell_review.bind_source(request, identity, "当前 S14 模型摘要")
            cells_binding.setText("已读取当前单工序模型。请明确填矩形，再另点「复核已填整格」。" if index == 1
                                  else "已读取当前单工序模型。请明确填目标工件 Z 和矩形，再另点复核。")
        except WorkbenchError as issue:
            if cell_generation == ticket and cell_active(index):
                cells_binding.setText(f"{issue.code}：{issue}")
        finally:
            cell_loading = False
            sync_cells()

    def calculate():
        nonlocal point_loading
        if point_loading or not point_active():
            return
        row = picked.currentData()
        if row is None or blocked is not None:
            inputs()
            return
        ticket = point_generation + 1
        point_loading = True
        is_l = row["kind"] == L_KIND

        def may_show():
            return ticket == point_generation and point_active()

        try:
            clear_points()
            if not may_show():
                return
            sync_points()
            if not sx.text().strip() or not sy.text().strip():
                raise ValueError("请明确填写 X、Y 采样间距。")
            if is_l:
                spec = {"sample_spacing_mm": [_strict_mm(sx.text().strip(), "X 采样间距"),
                                              _strict_mm(sy.text().strip(), "Y 采样间距")]}
                build = commands._relief_playback_l_boundary_snapshot
            else:
                spec = {"sample_spacing_mm": [float(sx.text().strip()), float(sy.text().strip())]}
                build = commands._planar_playback_snapshot if planar else commands._relief_playback_snapshot
            snapshot = build(row["operation_id"], spec, **guard)
            if not may_show():
                return
            if is_l:
                commands._require_l_playback_view(snapshot, row["operation_id"], spec, **guard)
            elif isinstance(snapshot, LPlaybackSnapshot):
                raise WorkbenchError("PREVIEW_MISMATCH", "原矩形或二维工序不能显示 L 形浮雕播放。")
            if may_show():
                review.show_snapshot(snapshot)
                if not may_show() and isValid(review):
                    review.clear()
        except PlaybackError as issue:
            if may_show():
                error.setText(f"{issue.code}：未生成任何帧。")
                diagnostic.setText(_location_text(issue.location) + "\n" + issue.reason)
        except WorkbenchError as issue:
            if may_show():
                diagnostic.setText(f"{issue.code}：{issue}")
        except (ValueError, OverflowError) as issue:
            if may_show():
                error.setText(str(issue))
        finally:
            point_loading = False
            if isValid(prepare) and isValid(picked) and isValid(diagnostic):
                sync_points()

    dialog._repair_reset = retire
    dialog.preview_hidden.connect(clear_live)
    def resume_union():
        if cell_active(2) and not cell_pages[2][0].has_preview and not cell_loading:
            sync_cells(explain=True)

    filter_ = (_SavedPlanarVisibility(dialog, window, clear_live, resume_union) if planar
               else _FormVisibility(dialog, window, clear_live))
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
    if planar:
        tabs.currentChanged.connect(change_page)
        for index, (_, bind_button, _) in cell_pages.items():
            bind_button.clicked.connect(lambda _checked=False, i=index: bind_cells(i))
        cell_toggle.clicked.connect(enter_cells)
    dialog.open()
