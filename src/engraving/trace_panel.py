"""Image trace controls and a nonselectable drawing overlay."""

from math import ceil, dist, floor

from PySide6.QtCore import QPointF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QImage, QPainterPath, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QInputDialog, QLabel, QListWidget,
    QListWidgetItem, QProgressBar, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from .document import WorkbenchError


ROLE_NAMES = {"body": "主体", "annotation": "标注", "ignored": "排除"}
ROLE_COLORS = {"body": "#088071", "annotation": "#864bb5", "ignored": "#8b8990"}
STATUS_TEXT = {
    "processing": "正在读取图片并提取中心线",
    "loaded": "底图已加载，可限定范围或调整阈值",
    "review": "复核中心线和图层",
    "applying": "正在拟合几何",
    "applied": "线稿已应用，可按图层导出",
    "failed": "描线失败",
    "cancelled": "作业已取消",
    "stale": "工程已变更，请重新生成描线",
}


def image_transform(job):
    x0, y0 = job.world((0, 0))
    x1, y1 = job.world((1, 0))
    x2, y2 = job.world((0, 1))
    ux, uy = x1 - x0, y0 - y1
    vx, vy = x2 - x0, y0 - y2
    return QTransform(ux, uy, vx, vy, x0 - (ux + vx) / 2, -y0 - (uy + vy) / 2)


def segment_distance(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    squared = dx * dx + dy * dy
    if not squared:
        return dist(point, start)
    fraction = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / squared
    fraction = max(0.0, min(1.0, fraction))
    return dist(point, (start[0] + fraction * dx, start[1] + fraction * dy))


class TracePanel(QWidget):
    def __init__(self, window, session):
        super().__init__(window)
        self.window = window
        self.session = session
        self.canvas = window.canvas
        self.active = False
        self._picking = False
        self._list_key = None
        self._frame_key = None
        self._source = self._image = None
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.source_label = QLabel("用「文件 → 导入图片描线」选择线稿。")
        self.source_label.setWordWrap(True)
        layout.addWidget(self.source_label)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setAccessibleName("描线进度")
        layout.addWidget(self.progress)

        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(55)
        self.opacity.setAccessibleName("原图透明度")
        self.opacity.valueChanged.connect(self._overlay)
        transparency = QLabel("底图透明度")
        transparency.setBuddy(self.opacity)
        self._row(layout, transparency, self.opacity)
        self.align_axis = QCheckBox("标定线对齐 X 轴")
        layout.addWidget(self.align_axis)
        self.calibrate_button = self._button("两点标定", self.pick_calibration)
        self.check_button = self._button("复核尺寸", self.pick_check)
        self._row(layout, self.calibrate_button, self.check_button)
        self.roi_button = self._button("限定范围", self.pick_roi)
        self.full_button = self._button("恢复全图", lambda: self._restart(roi=None))
        self._row(layout, self.roi_button, self.full_button)

        self.threshold = QSpinBox()
        self.threshold.setRange(0, 255)
        self.threshold.setSpecialValueText("自动")
        self.threshold.setAccessibleName("二值阈值")
        threshold_label = QLabel("阈值")
        threshold_label.setBuddy(self.threshold)
        self.invert = QCheckBox("反色")
        self._row(layout, threshold_label, self.threshold, self.invert)
        self.restart_button = self._button("重算中心线", self._restart)
        self.cancel_button = self._button("取消作业", session.cancel)
        self._row(layout, self.restart_button, self.cancel_button)

        self.paths = QListWidget()
        self.paths.setAccessibleName("中心线候选路径")
        self.paths.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.paths.setMinimumHeight(116)
        self.paths.itemSelectionChanged.connect(self._overlay)
        layout.addWidget(self.paths, 1)
        self.pick_button = self._button("在图中选线", self.pick_path)
        self.note_area = self._button("框内设为标注", self.pick_annotation_area)
        self._row(layout, self.pick_button, self.note_area)
        self.split_button = self._button("分段", self.pick_split)
        self.connect_button = self._button("补接两端", self.pick_connection)
        self._row(layout, self.split_button, self.connect_button)
        role_buttons = [self._button(name, lambda role=role: self._set_role(role))
                        for role, name in ROLE_NAMES.items()]
        self._row(layout, *role_buttons)
        self.issue_panel = QWidget()
        issue_layout = QVBoxLayout(self.issue_panel)
        issue_layout.setContentsMargins(0, 0, 0, 0)
        self.issue_number = QSpinBox()
        self.issue_number.setAccessibleName("描线提示编号")
        self.issue_number.valueChanged.connect(self._show_issue)
        self.issue_count = QLabel()
        self.locate_button = self._button("定位提示", self._focus_issue)
        self._row(issue_layout, self.issue_number, self.issue_count, self.locate_button)
        self.issue_text = QLabel()
        self.issue_text.setWordWrap(True)
        issue_layout.addWidget(self.issue_text)
        layout.addWidget(self.issue_panel)
        self.confirm_issues = QCheckBox("已对照原图复核提示")
        self.confirm_issues.toggled.connect(self._apply_enabled)
        layout.addWidget(self.confirm_issues)
        self.apply_button = self._button("应用线稿", self.apply)
        self.apply_button.setObjectName("primary")
        self.export_button = self._button("导出图层", self._export)
        self._row(layout, self.apply_button, self.export_button)
        self.review_controls = (
            self.paths, self.pick_button, self.note_area, self.split_button, self.connect_button, *role_buttons,
        )
        session.changed.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _row(layout, *widgets):
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        layout.addLayout(row)

    @staticmethod
    def _button(text, action):
        button = QPushButton(text)
        button.clicked.connect(lambda: action())
        return button

    def set_active(self, visible):
        self.active = visible
        if not visible and self._picking:
            self.canvas.cancel_pick()
        self._overlay()

    def _available_job(self):
        job = self.session.job
        if job and job.guard["document_id"] == self.window.commands.document.id:
            return job
        return None

    def refresh(self):
        job = self._available_job()
        reviewing = bool(job and job.status == "review")
        can_pick_source = bool(job and job.status in {"loaded", "review"} and job.source)
        running = bool(job and job.status in ("processing", "applying"))
        for control in self.review_controls:
            control.setEnabled(reviewing)
        self.calibrate_button.setEnabled(can_pick_source)
        self.roi_button.setEnabled(can_pick_source)
        self.full_button.setEnabled(can_pick_source and job.settings.roi is not None)
        self.check_button.setEnabled(can_pick_source and job.calibration is not None)
        self.restart_button.setEnabled(job is not None and not running)
        self.cancel_button.setEnabled(can_pick_source or running)
        self.progress.setVisible(running)
        self.confirm_issues.setVisible(bool(reviewing and job.issues))
        self.export_button.setEnabled(bool(job and job.applied))
        self.source_label.setText(job.path.name if job else "用「文件 → 导入图片描线」选择线稿。")
        self.source_label.setToolTip(str(job.path) if job else "")

        key = (job.id, job.review_revision, bool(job.paths)) if job else None
        if key != self._list_key:
            previous = self._list_key
            selection = self._selected_ids() if job and previous and previous[0] == job.id else set()
            if not previous or not job or previous[0] != job.id:
                self.confirm_issues.setChecked(False)
                self.threshold.setValue((job.settings.threshold or 0) if job else 0)
                self.invert.setChecked(job.settings.invert if job else False)
                with QSignalBlocker(self.issue_number):
                    self.issue_number.setValue(1)
            self._list_key = key
            with QSignalBlocker(self.paths):
                self.paths.clear()
                if job:
                    for index, path in enumerate(job.paths.values(), 1):
                        role = job.roles[path.id]
                        state = "闭合" if path.closed else "开放"
                        item = QListWidgetItem(f"{index} · {ROLE_NAMES[role]} · {state}", self.paths)
                        item.setData(Qt.ItemDataRole.UserRole, path.id)
                        item.setForeground(QColor(ROLE_COLORS[role]))
                        item.setSelected(path.id in selection)

        lines = []
        if job:
            lines.append(STATUS_TEXT[job.status])
            if job.source:
                lines.append(f"{job.source.width} × {job.source.height} px · {len(job.paths)} 条路径")
            if job.calibration:
                unit = f"{job.calibration.mm_per_px:.8g} mm/px"
                lines.append(unit if job.checks else f"{unit} · 已标定，待复核")
            lines.extend(f"{check['label']} · 实测 {check['measured_mm']:.4f} mm · "
                         f"偏差 {check['error_mm']:.4f} mm" for check in job.checks)
            if job.error:
                lines.append(str(job.error))
        self.status_label.setText("\n".join(lines))
        count = len(job.issues) if reviewing else 0
        self.issue_panel.setVisible(count > 0)
        with QSignalBlocker(self.issue_number):
            self.issue_number.setRange(1, max(1, count))
        self.issue_count.setText(f"/ {count} 处提示")
        self._apply_enabled()
        self._show_issue()

    def _apply_enabled(self):
        job = self._available_job()
        enabled = (job is not None and job.status == "review" and job.calibration is not None
                   and any(role != "ignored" for role in job.roles.values())
                   and (not job.issues or self.confirm_issues.isChecked()))
        self.apply_button.setEnabled(enabled)

    def _selected_ids(self):
        return {item.data(Qt.ItemDataRole.UserRole) for item in self.paths.selectedItems()}

    def located_issue(self):
        job = self._available_job()
        index = self.issue_number.value() - 1
        if job and job.status == "review" and 0 <= index < len(job.issues):
            return job.issues[index]
        return None

    def _show_issue(self):
        issue = self.located_issue()
        self.issue_text.setText(
            f"{issue.message} （{issue.location_px[0]:.1f}, {issue.location_px[1]:.1f} px）" if issue else ""
        )
        self._overlay()

    def _focus_issue(self):
        issue = self.located_issue()
        job = self._available_job()
        if issue and job:
            x, y = job.world(issue.location_px)
            self.canvas.centerOn(x, -y)

    def _overlay(self):
        job = self._available_job()
        if not self.active or not job or not job.source:
            if self._frame_key is not None:
                self.canvas.set_trace_image()
                self.canvas.set_trace_paths()
                self._frame_key = None
            self._source = self._image = None
            return
        if job.source is not self._source:
            self._source = job.source
            self._image = QImage(job.source.rgba, job.source.width, job.source.height,
                                 job.source.width * 4, QImage.Format.Format_RGBA8888)
        frame = (job.id, job.calibration)
        self.canvas.set_trace_image(self._image, image_transform(job),
                                    opacity=self.opacity.value() / 100, fit=frame != self._frame_key)
        self._frame_key = frame
        drawn = {}
        selected = self._selected_ids()
        if job.status in {"review", "applying"}:
            for path in job.paths.values():
                role = job.roles[path.id]
                is_selected = path.id in selected
                if role == "ignored" and not is_selected:
                    continue
                style = ("#bd4b20", 2.5) if is_selected else (ROLE_COLORS[role], 1.35)
                trace_path = drawn.setdefault(style, QPainterPath())
                x, y = job.world(path.points_px[0])
                trace_path.moveTo(x, -y)
                for pixel in path.points_px[1:]:
                    x, y = job.world(pixel)
                    trace_path.lineTo(x, -y)
                if path.closed:
                    trace_path.closeSubpath()
        markers = QPainterPath()
        radius = 4.0 / self.canvas.transform().m11()
        issue = self.located_issue()
        if issue is not None and issue.location_px is not None:
            x, y = job.world(issue.location_px)
            markers.addEllipse(QPointF(x, -y), radius, radius)
        drawn[("#bf8423", 1.2)] = markers
        self.canvas.set_trace_paths((path, QColor(color), width) for (color, width), path in drawn.items())

    def _attempt(self, action):
        try:
            return action()
        except WorkbenchError as error:
            self.window.show_error(error)
            return None

    def _pick(self, count, label, action, *, allow_loaded=False):
        job = self._available_job()
        accepted_states = {"review", "loaded"} if allow_loaded else {"review"}
        if not job or job.status not in accepted_states:
            return
        self.canvas.cancel_pick()
        points = []

        def picked(value):
            if value is None or job is not self._available_job() or job.status not in accepted_states:
                self._picking = False
                self.window.status.setText("已退出描线拾点")
                return
            pixel = job.pixel(value)
            if not (-0.5 <= pixel[0] <= job.source.width - 0.5 and
                    -0.5 <= pixel[1] <= job.source.height - 0.5):
                self.window.status.setText("请在底图内取点")
                self.canvas.begin_pick(picked)
                return
            points.append(pixel)
            if len(points) < count:
                self.window.status.setText(f"{label} · 取第 {len(points) + 1} 点")
                self.canvas.begin_pick(picked)
            else:
                self._picking = False
                self.window.status.setText(label)
                self._attempt(lambda: action(job, points))

        self._picking = True
        self.window.status.setText(f"{label} · 取第 1 点 · Esc 取消")
        self.canvas.begin_pick(picked)

    def pick_calibration(self):
        def calibrate(job, points):
            length, ok = QInputDialog.getDouble(self, "尺寸标定", "两点的实际长度（mm）", 0, 0, 1e9, 6)
            if ok:
                angle = 0.0 if self.align_axis.isChecked() else None
                self.session.calibrate(*points, length, target_angle_deg=angle)

        self._pick(2, "标定尺寸", calibrate, allow_loaded=True)

    def pick_check(self):
        def check(job, points):
            length, ok = QInputDialog.getDouble(self, "独立尺寸复核", "两点的参考长度（mm）", 0, 0, 1e9, 6)
            if ok:
                self.session.add_check(*points, length)

        self._pick(2, "独立尺寸复核", check, allow_loaded=True)

    @staticmethod
    def _box(points):
        xs, ys = zip(*points)
        return min(xs), min(ys), max(xs), max(ys)

    def pick_roi(self):
        def set_roi(job, points):
            x0, y0, x1, y1 = self._box(points)
            self._restart(roi=(max(0, floor(x0)), max(0, floor(y0)),
                               min(job.source.width, ceil(x1) + 1), min(job.source.height, ceil(y1) + 1)))

        self._pick(2, "描线范围的两个对角", set_roi, allow_loaded=True)

    def pick_annotation_area(self):
        def mark(job, points):
            x0, y0, x1, y1 = self._box(points)
            roles = {}
            for path in job.paths.values():
                a, b, c, d = self.session.path_info(path, job.roles[path.id])["bbox_px"]
                if x0 <= a <= c <= x1 and y0 <= b <= d <= y1:
                    roles[path.id] = "annotation"
            if not roles:
                raise WorkbenchError("NO_TRACE_PATH", "框内没有完整路径。可逐条选线或先分段。")
            self.session.change_roles(roles)

        self._pick(2, "标注区域的两个对角", mark)

    def _nearest_path(self, job, pixel, *, endpoint=False):
        scale = (job.calibration.mm_per_px if job.calibration else 1.0) * self.canvas.transform().m11()
        best = 10.0 / scale
        found = None
        for path in job.paths.values():
            if job.roles[path.id] == "ignored":
                continue
            points = path.points_px
            if endpoint:
                if path.closed:
                    continue
                for at_start in (True, False):
                    distance = dist(pixel, points[0 if at_start else -1])
                    if distance < best:
                        found, best = (path.id, at_start), distance
            else:
                tail = points[1:] + points[:1] if path.closed else points[1:]
                for a, b in zip(points, tail):
                    distance = segment_distance(pixel, a, b)
                    if distance < best:
                        found, best = path.id, distance
        if found is None:
            raise WorkbenchError("NO_TRACE_PATH", "这里没有可选路径。请放大并靠近线条或端点。")
        return found

    def pick_path(self):
        def select(job, points):
            path_id = self._nearest_path(job, points[0])
            self.paths.clearSelection()
            for row in range(self.paths.count()):
                item = self.paths.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == path_id:
                    item.setSelected(True)
                    self.paths.scrollToItem(item)
                    break

        self._pick(1, "在画布选中心线", select)

    def pick_split(self):
        self._pick(1, "取分段位置", lambda job, points: self.session.split(
            self._nearest_path(job, points[0]), points[0],
        ))

    def pick_connection(self):
        self._pick(2, "取两个开放端点", lambda job, points: self.session.connect_ends(
            self._nearest_path(job, points[0], endpoint=True),
            self._nearest_path(job, points[1], endpoint=True),
        ))

    def _set_role(self, role):
        ids = self._selected_ids()
        if ids:
            self._attempt(lambda: self.session.change_roles(dict.fromkeys(ids, role)))
        else:
            self.window.status.setText("请选择中心线路径")

    def _restart(self, **changes):
        job = self._available_job()
        if job:
            options = {**job.options, "threshold": self.threshold.value() or None,
                       "invert": self.invert.isChecked(), **changes}
            self._attempt(lambda: self.window.load_trace_image(job.path, settings=options))

    def apply(self):
        job = self._available_job()
        if job:
            self._attempt(lambda: self.session.apply_image_trace(
                job.id, **self.window.commands.guard(), expected_review_revision=job.review_revision,
                confirm_issues=self.confirm_issues.isChecked(),
            ))

    def _export(self):
        job = self._available_job()
        if job and job.applied:
            self.window.export_layers(job.applied["layer_names"].get("body"))
