"""Desktop review of one common S24 comparison snapshot, with no output."""

from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import ordered_job_review
from .cam_operation_panel import operation_mode_text, operation_status_text
from .document import WorkbenchError
from .eng_reference_compare import ALIGNMENT, MAX_PAIRS
from .relief_finishing_panel import _FormVisibility, _text
from .relief_job import PLANAR

MENU_TITLE = "对照 ENG 参考记录…"
DIALOG_TITLE = "对照 ENG 参考记录（只读）"
ORDERED_MENU_TITLE = "三道顺序复核 · 对照 ENG 参考…"
ORDERED_DIALOG_TITLE = "三道顺序复核 · 对照 ENG 参考（只读）"
_PREFIX = "engComparison"
_PAGE = 12
_WATCH_MS = 300
_STATUSES = {"match": "几何在容差内", "difference": "有差异", "reference_only": "仅参考有记录",
             "plan_only": "仅计划有动作", "not_comparable": "不可比"}
_CHECKS = {"start": "起点", "end": "末点", "arc_kind": "真弧类型", "repeated_position": "原地重复",
           "arc_center": "圆心", "arc_start_radius": "起半径", "arc_end_radius": "末半径",
           "arc_start_angle": "起角", "arc_sweep": "扫角", "arc_direction": "弧方向", "arc_turn_class": "扫角类型"}
_TOOLS = {"diameter_mm": "刀径 (mm)", "tip_diameter_mm": "尖端直径 (mm)", "included_angle_deg": "夹角 (°)"}
_INDEX_FIELDS = (("BlockIndex", "block_index"), ("RecordStart", "record_start"), ("RecordCount", "record_count"),
                 ("ActionStart", "action_start"), ("ActionCount", "action_count"))
_AXES = ("TranslateX", "TranslateY", "TranslateZ")
_TOLERANCES = (("PositionTolerance", "position_tolerance_mm"), ("AngleTolerance", "angle_tolerance_deg"))
_ORDER_LABELS = {ordered_job_review.PLANAR: "已存二维", ordered_job_review.PAIR: "已核两道方案"}


def _named(cls, name, *args, **kwargs):
    return cls(*args, objectName=_PREFIX + name, **kwargs)


def _button(name, caption):
    button = _named(QPushButton, name, caption)
    button.setAutoDefault(False)
    return button


def _readout(name, height):
    widget = _named(QPlainTextEdit, name)
    widget.setReadOnly(True)
    widget.setMinimumHeight(height)
    return widget


def _coords(values):
    return "(" + ", ".join(map(str, values)) + ")"


def _hex(value):
    return f"0x{value:X}"


def _angle(value):
    return f"{value:+}°（{'逆时针' if value > 0 else '顺时针'}）"


def _grade(check):
    return "容差内" if check["within_tolerance"] else "有差异"


def _boundary_text(label, boundary):
    if boundary["status"] != "position_only":
        return f"{label}：未配到可核的块边界"
    check = boundary["check"]
    return (f"{label} {_hex(boundary['reference_offset'])} → 动作 {boundary['action_index']} "
            f"({_grade(check)}) · 参考 {_coords(boundary['reference_xyz_mm'])} · "
            f"工件参考 {_coords(check['reference_work_mm'])} · 计划 {_coords(boundary['plan_xyz_mm'])} · "
            f"差 {_coords(check['delta_mm'])}")


def _pair_text(view):
    tool = view["tool"]
    ref, plan = tool["reference"], tool["plan"]
    lines = [
        f"映射 {view['pair_index']} · 工序 {view['operation_id']}（工程序号 {view['operation_index']}）"
        f" · 工件坐标 {view['work_frame_id']}",
        f"块 {view['block_index']}（模式 {view['coding_mode']}）"
        f" · 块头 {_hex(view['block_offset'])} · 载荷 {_hex(view['block_data_offset'])}"
        f"–{_hex(view['block_end_offset'])}（末端不含）",
        f"记录从 {view['record_start']} 取 {view['record_count']} 条 · "
        f"动作从 {view['action_start']} 取 {view['action_count']} 条 · "
        f"参考→工件平移 (mm) {_coords(view['reference_to_work_mm'])}",
        f"参考刀表 {ref['index']} · {ref['name']} · 字节 {_hex(ref['offset'])}；"
        f"计划刀具 {plan['tool_id']}（{plan['kind']}）",
    ]
    if "source_kind" in view:
        lines.append(f"来源 {_ORDER_LABELS[view['source_kind']]} · 原记录 {view['source_record_id']} · "
                     f"本道容差 {view['position_tolerance_mm']} mm / {view['angle_tolerance_deg']}°")
    lines += [f"{_TOOLS[key]}：参考 {value['reference']}，计划 {value['plan']}，"
              f"差 {value['delta']} · {_grade(value)}" for key, value in tool["checks"].items()]
    lines.extend((_boundary_text("块起点", view["boundary_start"]),
                  _boundary_text("块末点", view["boundary_end"]),
                  "刀具字段和块头/尾位置只是观测，不证明换刀、暂停或块间连续运动。"))
    return "\n".join(lines)


def _row_text(row, pair):
    ref, plan = row["reference"], row["plan"]
    lines = [f"行 {row['index']} · 映射 {row['pair_index']} · {_STATUSES[row['status']]}",
             f"工序 {pair['operation_id']} · 工件坐标 {pair['work_frame_id']}"]
    if ref is None:
        lines.append("参考：本区间无对应记录。")
    else:
        kind = "真 XY 圆弧" if ref["kind"] == "arc" else "位置记录"
        repeat = " · 原地重复" if ref["repeated_position"] else ""
        lines.append(f"参考块 {pair['block_index']} · 记录 {row['record_index']} · 字节 {_hex(ref['offset'])}"
                     f" · 操作码 {ref['opcode']:#04x} · {kind}{repeat}")
        lines.append(f"参考 XYZ (mm) {_coords(ref['start_xyz_mm'])} → {_coords(ref['xyz_mm'])}")
        if ref["kind"] == "arc":
            lines.append(f"参考圆心 XY (mm) {_coords(ref['center_xy_mm'])} · 起角 {ref['start_angle_deg']}°"
                         f" · 扫角 {_angle(ref['sweep_deg'])}")
    if plan is None:
        lines.append("计划：本区间无对应动作。")
    elif plan["type"] == "event":
        lines.append(f"计划动作 {row['action_index']} · 注记 {plan['event']} · 工件 XYZ (mm) {_coords(plan['at_mm'])}")
    else:
        evidence = []
        if plan.get("path_ref") is not None:
            level, path = plan["path_ref"]
            evidence.append(f"层 {level} · 路径 {path} · 图形 {plan['entity_id']}")
        elif "stage_id" in plan:
            evidence.append(f"阶段 {plan['stage_id']} · 层 {plan['layer_index']} · 行 {plan['row_index']}")
        lines.append(" · ".join((f"计划动作 {row['action_index']}", plan["motion"], *evidence)))
        lines.append(f"计划工件 XYZ (mm) {_coords(plan['start_mm'])} → {_coords(plan['end_mm'])}")
        if plan["type"] == "arc":
            lines.append(f"计划圆心 XYZ (mm) {_coords(plan['center_mm'])} · 半径 {plan['radius_mm']} mm"
                         f" · 起角 {plan['start_angle_deg']}° · 扫角 {_angle(plan['sweep_deg'])}")
    for key, check in row["checks"].items():
        if key == "reason":
            lines.append("参考位置记录不能辨认计划的辅助事件。")
            continue
        text = f"{_CHECKS[key]}：{_grade(check)}"
        if "reference_work_mm" in check:
            text += f" · 参考映入工件 {_coords(check['reference_work_mm'])} · 差 (mm) {_coords(check['delta_mm'])}"
        elif "delta" in check:
            text += f" · 参考 {check['reference']}，计划 {check['plan']}，差 {check['delta']}"
        lines.append(text)
    lines.append("不核参考运动分类、进给、暂停、跨块动作或整文件完整性。")
    return "\n".join(lines)


class PairForm(QWidget):
    """One explicitly filled comparison mapping; no automatic alignment."""

    def __init__(self, operations, declaration, changed, *, lane=None):
        super().__init__()
        self.lines = {name: _named(QLineEdit, name) for name, _ in _INDEX_FIELDS}
        self.lines.update({name: _named(QLineEdit, name) for name in _AXES})
        self.lane = lane
        self.operation = None
        if lane is None:
            self.operation = _named(QComboBox, "Operation")
            self.operation.addItem("请选择已存工序", None)
            for row in operations:
                self.operation.addItem(
                    f"{row['operation_id']} · {operation_mode_text(row)} · {operation_status_text(row)}", row)
        else:
            self.lines.update({name: _named(QLineEdit, name) for name, _ in _TOLERANCES})
        self.frame = _named(QComboBox, "WorkFrame")
        self.note = _text(_PREFIX + "OperationNote")
        self.aligned = _named(QCheckBox, "Aligned", "确认参考与这一工件同手性、同向 XYZ；只平移")
        form = QFormLayout(self)

        def fields(entries):
            row = QHBoxLayout()
            for name, title in entries:
                field = self.lines[name]
                field.setAccessibleName(title)
                caption = QLabel(title)
                caption.setBuddy(field)
                row.addWidget(caption)
                row.addWidget(field)
                field.textChanged.connect(changed)
            return row

        form.addRow("参考区间（零基）", fields(
            (("BlockIndex", "块"), ("RecordStart", "首记录"), ("RecordCount", "条数"))))
        if lane is None:
            form.addRow("已存工序", self.operation)
        else:
            form.addRow("原工序", _text(_PREFIX + "OperationId", lane["operation_id"]))
        form.addRow("工件坐标", self.frame)
        form.addRow(self.note)
        form.addRow("计划区间（零基）", fields((("ActionStart", "首动作"), ("ActionCount", "条数"))))
        form.addRow("参考→工件平移 (mm)", fields(tuple(zip(_AXES, "XYZ", strict=True))))
        if lane is not None:
            form.addRow("本道容差", fields((("PositionTolerance", "位置 (mm)"), ("AngleTolerance", "角度 (°)"))))
        form.addRow(self.aligned)

        def selected(*_):
            row = lane if self.operation is None else self.operation.currentData()
            if self.operation is None:
                frame = lane["frame"]
                notice = (f"坐标 {frame['frame_id']} · 图纸 XY 原点 (mm) {_coords(frame['origin_drawing_xy_mm'])}"
                          f" · Z 零点 {frame['z_zero']}\n"
                          f"{_ORDER_LABELS[lane['source_kind']]} · 原记录 {lane['source_record_id']} · "
                          f"{lane['step_count']} 个原动作（零基）")
            else:
                frame, notice = declaration(row) if row is not None else (None, "")
            with QSignalBlocker(self.frame):
                self.frame.clear()
                self.frame.addItem("请明确选择这道工序的工件坐标", None)
                if frame is not None:
                    self.frame.addItem(f"{frame['frame_id']} · 图纸 XY 原点 (mm) {_coords(frame['origin_drawing_xy_mm'])}",
                                       frame["frame_id"])
            self.note.setText(notice)
            with QSignalBlocker(self.aligned):
                self.aligned.setChecked(False)
            if self.operation is not None:
                changed()

        # The fixed lane's construction must not re-enter the still-being-built mapping tab.
        selected()
        if self.operation is not None:
            self.operation.currentIndexChanged.connect(selected)
        self.frame.currentIndexChanged.connect(changed)
        self.aligned.toggled.connect(changed)

    def ready(self):
        return ((self.lane is not None or self.operation.currentData() is not None) and self.frame.currentData() is not None
                and self.aligned.isChecked() and all(field.text().strip() for field in self.lines.values()))

    def spec(self):
        row = self.lane if self.operation is None else self.operation.currentData()
        mapping = {key: int(self.lines[field].text()) for field, key in _INDEX_FIELDS} | {
            "operation_id": row["operation_id"], "work_frame_id": self.frame.currentData(),
            "alignment": ALIGNMENT, "reference_to_work_mm": [float(self.lines[field].text()) for field in _AXES],
        }
        if self.lane is not None:
            mapping.update({key: float(self.lines[field].text()) for field, key in _TOLERANCES})
        return mapping


class EngComparisonReview(QWidget):
    """Page and locate once-computed rows; only recheck the reference stamp."""

    def __init__(self, active, failed):
        super().__init__(objectName=_PREFIX + "Review")
        self._active, self._failed = active, failed
        self.timer = _named(QTimer, "Watch", self)
        self.timer.setInterval(_WATCH_MS)
        self.timer.timeout.connect(self._usable)
        self.summary = _text(_PREFIX + "Summary")
        self.pairs = _named(QComboBox, "Pairs")
        self.pairs.setAccessibleName("从第一行查看指定映射")
        self.pair_detail = _readout("PairDetail", 67)
        self.rows = _named(QTableWidget, "Rows")
        self.rows.setColumnCount(5)
        self.rows.setHorizontalHeaderLabels(("行 / 映射", "对照状态", "参考记录 / 字节", "计划动作", "未通过项"))
        self.rows.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.verticalHeader().hide()
        self.rows.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rows.setMinimumHeight(144)
        self.detail = _readout("Detail", 79)
        self.previous, self.next = _button("Previous", "上一页"), _button("Next", "下一页")
        self.progress = _text(_PREFIX + "Progress")
        self.snapshot = self.page = self.offset = self.selected_index = None
        self._pair_rows = ()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.summary)
        layout.addWidget(self.pairs)
        panes = QSplitter(Qt.Orientation.Vertical)
        for widget in (self.pair_detail, self.rows, self.detail):
            panes.addWidget(widget)
        panes.setStretchFactor(1, 2)
        layout.addWidget(panes, 1)
        pager = QHBoxLayout()
        pager.addWidget(self.previous)
        pager.addWidget(self.progress, 1)
        pager.addWidget(self.next)
        layout.addLayout(pager)
        self.previous.clicked.connect(lambda: self._navigate(-1))
        self.next.clicked.connect(lambda: self._navigate(1))
        self.pairs.currentIndexChanged.connect(self._jump)
        self.rows.currentCellChanged.connect(self._select)
        self.clear()

    def controls(self):
        return (self, self.timer, self.summary, self.pairs, self.pair_detail, self.rows, self.detail,
                self.previous, self.next, self.progress)

    def clear(self):
        self.timer.stop()
        self.snapshot = self.page = self.offset = self.selected_index = None
        self._pair_rows = ()
        self.summary.clear()
        self.pair_detail.clear()
        self.detail.clear()
        self.progress.clear()
        with QSignalBlocker(self.pairs), QSignalBlocker(self.rows):
            self.pairs.clear()
            self.rows.clearContents()
            self.rows.setRowCount(0)
        self.pairs.setEnabled(False)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)

    def _usable(self):
        if not self._active() or self.snapshot is None:
            return False
        try:
            self.snapshot.assert_current()
        except WorkbenchError as error:
            self._failed(error)
            return False
        return True

    def show_snapshot(self, snapshot):
        self.clear()
        self.snapshot = snapshot
        if not self._usable():
            return
        report = snapshot.summary()
        self._pair_rows = tuple(report["pairs"])
        counts = "，".join(f"{label} {report['counts'].get(key, 0)}" for key, label in _STATUSES.items())
        self.summary.setText(f"{report['pair_count']} 对 · {report['row_count']} 行 · {counts}\n"
                             "仅比所选位置和真弧。未验证运动分类、设备或整文件完整性。")
        with QSignalBlocker(self.pairs):
            for pair in self._pair_rows:
                self.pairs.addItem(f"映射 {pair['pair_index']} · 块 {pair['block_index']} · "
                                   f"工序 {pair['operation_id']}", pair["first_row_index"])
        self.pairs.setEnabled(True)
        if self._render(0):
            self.timer.start()

    def _render(self, offset):
        if not self._usable():
            return False
        page = self.snapshot.page(offset, _PAGE)
        rows = page["rows"]
        self.page, self.offset, self.selected_index = page, offset, None
        self.detail.clear()
        with QSignalBlocker(self.rows):
            self.rows.clearContents()
            self.rows.setRowCount(len(rows))
            for i, row in enumerate(rows):
                ref, action = row["reference"], row["action_index"]
                failed = "、".join(_CHECKS[key] for key, check in row["checks"].items()
                                  if key in _CHECKS and not check["within_tolerance"])
                cells = (f"{row['index']} / {row['pair_index']}", _STATUSES[row["status"]],
                         f"{row['record_index']} / {_hex(ref['offset'])}" if ref is not None else "—",
                         str(action) if action is not None else "—", failed or "—")
                for j, text in enumerate(cells):
                    self.rows.setItem(i, j, QTableWidgetItem(text))
            self.rows.setCurrentCell(-1, -1)
        if rows:
            self._show_pair(rows[0]["pair_index"])
        self.progress.setText(f"行 {offset}–{offset + len(rows) - 1} / {page['row_count']} 行")
        self.previous.setEnabled(offset > 0)
        self.next.setEnabled(page["next_offset"] is not None)
        return True

    def _show_pair(self, index):
        with QSignalBlocker(self.pairs):
            self.pairs.setCurrentIndex(index)
        self.pair_detail.setPlainText(_pair_text(self._pair_rows[index]))

    def _navigate(self, direction):
        if self.page is None:
            return
        offset = self.page["next_offset"] if direction > 0 else max(0, self.offset - _PAGE)
        if offset is not None and offset != self.offset:
            self._render(offset)

    def _jump(self, index):
        if 0 <= index < len(self._pair_rows):
            self._render(self._pair_rows[index]["first_row_index"])

    def _select(self, current, *_):
        if not self._usable() or self.page is None:
            return
        self.selected_index = None
        self.detail.clear()
        if 0 <= current < len(self.page["rows"]):
            row = self.page["rows"][current]
            self.selected_index = row["index"]
            pair = self._pair_rows[row["pair_index"]]
            self._show_pair(row["pair_index"])
            self.detail.setPlainText(_row_text(row, pair))


def open_eng_comparison(window):
    commands = window.commands
    guard = commands.guard()
    operations = commands.cam_list(guard["document_id"])["operations"]
    if not operations:
        window.status.setText("请先保存要对照的工序。")
        return
    widgets = window._command_form(DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.resize(950, 765)
    path = _named(QLineEdit, "Path")
    path.setPlaceholderText("例如 对照资料/参考.ENG")
    browse = _button("Browse", "选择工作区文件…")
    path_line = QHBoxLayout()
    path_line.addWidget(path, 1)
    path_line.addWidget(browse)
    form.addRow("参考 ENG 相对路径", path_line)
    position = _named(QLineEdit, "PositionTolerance")
    angle = _named(QLineEdit, "AngleTolerance")
    tolerances = QHBoxLayout()
    tolerances.addWidget(QLabel("位置 (mm)"))
    tolerances.addWidget(position)
    tolerances.addWidget(QLabel("角度 (°)"))
    tolerances.addWidget(angle)
    form.addRow("显式容差", tolerances)
    mappings = _named(QTabWidget, "Mappings")
    mappings.setMovable(True)
    layout.addWidget(mappings)
    add, remove = _button("AddMapping", "添加映射"), _button("RemoveMapping", "删除当前映射")
    changes = QHBoxLayout()
    changes.addWidget(add)
    changes.addWidget(remove)
    changes.addStretch()
    layout.addLayout(changes)
    error = _text("error")
    generation = 0

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and dialog.isVisible() and not dialog.isMinimized() and not window.isMinimized())

    def failed(issue):
        clear()
        if isValid(error):
            error.setText(f"{issue.code}：{issue}")

    review = EngComparisonReview(active, failed)
    layout.addWidget(review, 1)
    layout.addWidget(error)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    prepare = _button("Prepare", "计算只读对照")
    buttons.addButton(prepare, QDialogButtonBox.ButtonRole.ActionRole)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    controls = (dialog, error, prepare, *review.controls())

    def clear():
        nonlocal generation
        generation += 1
        if all(isValid(widget) for widget in controls):
            review.clear()
            error.clear()

    def retire():
        clear()
        if isValid(prepare):
            prepare.setEnabled(False)

    def refresh(*_):
        clear()
        ready = (path.text() and position.text().strip() and angle.text().strip()
                 and all(mappings.widget(i).ready() for i in range(mappings.count())))
        prepare.setEnabled(bool(ready) and active())

    def declaration(row):
        if not active():
            return None, ""
        try:
            if row["kind"] == PLANAR:
                setup = commands.get_machining_setup(row["operation_id"], **guard)["setup"]
                frame = None if setup is None else setup["frame"]
            else:
                frame = row["parameters"]["setup"]["frame"]
        except WorkbenchError as issue:
            return None, f"{issue.code}：{issue}"
        if frame is None:
            return None, "此工序尚未声明毛坯、刀具与工件坐标（S13）。"
        return frame, operation_status_text(row)

    def reindex():
        for i in range(mappings.count()):
            mappings.setTabText(i, f"映射 {i}")
        remove.setEnabled(mappings.count() > 1)
        add.setEnabled(mappings.count() < MAX_PAIRS)
        refresh()

    def add_mapping():
        if mappings.count() < MAX_PAIRS:
            page = PairForm(operations, declaration, refresh)
            mappings.addTab(page, "")
            mappings.setCurrentWidget(page)
            reindex()

    def remove_mapping():
        if mappings.count() > 1:
            current = mappings.currentIndex()
            page = mappings.widget(current)
            mappings.removeTab(current)
            page.deleteLater()
            reindex()

    def pick():
        start_generation = generation
        selected, _ = QFileDialog.getOpenFileName(dialog, "选工作区参考 ENG", str(window.workspace), "ENG (*.eng *.ENG)")
        if not selected or not active() or generation != start_generation:
            return
        try:
            path.setText(Path(selected).relative_to(window.workspace).as_posix())
        except ValueError:
            path.clear()
            error.setText("所选参考不在当前工作区内。")

    def run():
        if not active() or not prepare.isEnabled():
            return
        clear()
        stamp = generation
        try:
            spec = {"units": "mm", "position_tolerance_mm": float(position.text()),
                    "angle_tolerance_deg": float(angle.text()),
                    "pairs": [mappings.widget(i).spec() for i in range(mappings.count())]}
        except (ValueError, OverflowError):
            error.setText("请填写有效数字；块/动作/记录请填整数，毫米和角度小数使用点号。")
            return
        try:
            snapshot = commands._eng_comparison(path.text(), spec, **guard, workspace=window.workspace)
        except WorkbenchError as issue:
            if active() and generation == stamp:
                failed(issue)
            return
        if active() and generation == stamp:
            review.show_snapshot(snapshot)

    dialog._repair_reset = retire
    dialog.preview_hidden.connect(clear)
    watcher = _FormVisibility(dialog, window, clear)
    dialog._eng_comparison_visibility = watcher

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    for edit in (path, position, angle):
        edit.textChanged.connect(refresh)
    mappings.tabBar().tabMoved.connect(lambda *_: reindex())
    prepare.clicked.connect(run)
    browse.clicked.connect(pick)
    add.clicked.connect(add_mapping)
    remove.clicked.connect(remove_mapping)
    add_mapping()
    dialog.open()


class _OrderedComparisonVisibility(_FormVisibility):
    def __init__(self, dialog, window, retire, resumed):
        super().__init__(dialog, window, retire)
        self._resumed = resumed

    def eventFilter(self, watched, event):
        super().eventFilter(watched, event)
        if event.type() == QEvent.Type.Show or (
            event.type() == QEvent.Type.WindowStateChange and not watched.isMinimized()
        ):
            QTimer.singleShot(0, self, self._resumed)
        return False


def open_ordered_eng_comparison(window):
    """Bind authentic S14 lanes first; use exactly the registered S24 comparison."""
    commands = window.commands
    guard = commands.guard()
    jobs = commands.cam_list(guard["document_id"])["operations"]
    project = commands.inspect_project_recipe_pair_plan(**guard)
    widgets = window._command_form(ORDERED_DIALOG_TITLE)
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.resize(990, 810)
    panes = QSplitter(Qt.Orientation.Vertical)
    layout.addWidget(panes, 1)
    options = QWidget()
    form = QFormLayout(options)
    scroller = QScrollArea()
    scroller.setWidgetResizable(True)
    scroller.setWidget(options)
    panes.addWidget(scroller)

    planar = _named(QComboBox, "PlanarSource")
    planar.addItem("请选择已存二维工序", None)
    for row in jobs:
        if row["kind"] == PLANAR:
            planar.addItem(f"{row['operation_id']} · {operation_mode_text(row)} · {operation_status_text(row)}",
                           row["operation_id"])
    pair_source = _named(QComboBox, "PairSource")
    pair_source.addItem("请选择当前工程的已核两道方案", None)
    if plan := project["plan"]:
        status = "来源已变化" if project["status"] == "stale" else "可明确申请复核"
        pair_source.addItem(f"{plan['name']} · {plan['id']} · {status}", plan)
    order = _named(QComboBox, "SourceOrder")
    order.addItem("请选择两个来源的复核顺序", None)
    for ordered_kinds in (list(ordered_job_review.SOURCE_KINDS), list(reversed(ordered_job_review.SOURCE_KINDS))):
        order.addItem(" → ".join(_ORDER_LABELS[kind] for kind in ordered_kinds), ordered_kinds)
    form.addRow("已存二维", planar)
    form.addRow("已核两道", pair_source)
    form.addRow("复核顺序", order)
    bind = _button("BindSources", "核对并绑定三道原工序")
    form.addRow(bind)
    prompt = ("请先保存一道二维工序与一份已核两道方案。" if planar.count() < 2 or pair_source.count() < 2 else
              "先明确选择两个来源和顺序；不调整已核两道方案内部顺序。")
    source_text = _text(_PREFIX + "SourceSummary", prompt)
    form.addRow(source_text)

    path = _named(QLineEdit, "Path")
    path.setPlaceholderText("例如 对照资料/参考.ENG")
    browse = _button("Browse", "选择工作区文件…")
    path_line = QHBoxLayout()
    path_line.addWidget(path, 1)
    path_line.addWidget(browse)
    form.addRow("参考 ENG 相对路径", path_line)
    mappings = _named(QTabWidget, "Mappings")
    form.addRow(mappings)
    form.addRow(_text(_PREFIX + "Scope", "三道各用一个不同参考块，按块原序；只核毫米位置与真弧，不写文件或推定道间动作。"))
    error = _text("error")
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close = buttons.button(QDialogButtonBox.StandardButton.Close)
    close.setText("关闭")
    close.setAutoDefault(False)
    close.setDefault(False)
    prepare = _button("Prepare", "计算三道只读对照")
    buttons.addButton(prepare, QDialogButtonBox.ButtonRole.ActionRole)
    buttons.rejected.connect(dialog.reject)

    generation = 0
    binding = None
    busy = False

    def active():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and dialog.isVisible() and not dialog.isMinimized() and not window.isMinimized())

    def clear():
        nonlocal generation
        generation += 1
        if isValid(review) and isValid(error):
            review.clear()
            error.clear()

    def failed(issue):
        clear()
        if isValid(error):
            error.setText(f"{issue.code}：{issue}")

    review = EngComparisonReview(active, failed)
    panes.addWidget(review)
    panes.setSizes([400, 310])
    layout.addWidget(error)
    layout.addWidget(buttons)

    def controls():
        if not isValid(dialog):
            return
        current = active() and not busy
        bind.setEnabled(current and all(control.currentData() is not None for control in (planar, pair_source, order)))
        prepare.setEnabled(current and binding is not None and bool(path.text().strip()) and mappings.count() == 3
                           and all(mappings.widget(i).ready() for i in range(3)))

    def retire():
        nonlocal binding
        clear()
        binding = None
        if isValid(mappings):
            with QSignalBlocker(mappings):
                while mappings.count():
                    page = mappings.widget(0)
                    mappings.removeTab(0)
                    page.deleteLater()
            source_text.setText(prompt)

    def reset():
        retire()
        if isValid(dialog):
            bind.setEnabled(False)
            prepare.setEnabled(False)

    def source_changed(*_):
        retire()
        controls()

    def mapping_changed(*_):
        clear()
        controls()

    def bind_sources():
        nonlocal binding, busy
        if busy or not active() or not bind.isEnabled():
            return
        retire()
        plan = pair_source.currentData()
        scope = {"planar_operation_id": planar.currentData(), "plan_id": plan["id"], "name": plan["name"],
                 "record_hash": plan["record_hash"], "source_order": order.currentData(), **guard}
        stamp = generation
        busy = True
        controls()
        try:
            actual = commands.inspect_ordered_offline_job(**scope)
            if active() and generation == stamp:
                for lane in actual["operations"]:
                    title = f"道 {lane['operation_index'] + 1} · {_ORDER_LABELS[lane['source_kind']]}"
                    mappings.addTab(PairForm((), None, mapping_changed, lane=lane), title)
                binding = scope | {"review_hash": actual["review_hash"]}
                source_text.setText(f"已绑当前 S14 · 工程修订 {actual['revision']} · 摘要 {actual['review_hash']}")
        except WorkbenchError as issue:
            if active() and generation == stamp:
                failed(issue)
        finally:
            busy = False
            controls()

    def run():
        nonlocal busy
        if busy or not active() or not prepare.isEnabled() or binding is None:
            return
        clear()
        stamp = generation
        try:
            spec = {"units": "mm", "pairs": [mappings.widget(i).spec() for i in range(3)]}
        except (ValueError, OverflowError):
            error.setText("请填写有效数字；块/动作/记录请填整数，毫米和角度小数使用点号。")
            return
        busy = True
        controls()
        try:
            snapshot = commands._ordered_job_eng_comparison(path.text(), spec, **binding, workspace=window.workspace)
            if active() and generation == stamp:
                review.show_snapshot(snapshot)
        except WorkbenchError as issue:
            if active() and generation == stamp:
                failed(issue)
        finally:
            busy = False
            controls()

    def pick():
        stamp = generation
        selected, _ = QFileDialog.getOpenFileName(dialog, "选工作区参考 ENG", str(window.workspace), "ENG (*.eng *.ENG)")
        if not selected or not active() or stamp != generation:
            return
        try:
            path.setText(Path(selected).relative_to(window.workspace).as_posix())
        except ValueError:
            path.clear()
            error.setText("所选参考不在当前工作区内。")

    dialog._repair_reset = reset
    dialog.preview_hidden.connect(reset)
    watcher = _OrderedComparisonVisibility(dialog, window, reset, controls)
    dialog._eng_comparison_visibility = watcher

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    for selector in (planar, pair_source, order):
        selector.currentIndexChanged.connect(source_changed)
    path.textChanged.connect(mapping_changed)
    browse.clicked.connect(pick)
    bind.clicked.connect(bind_sources)
    prepare.clicked.connect(run)
    dialog.open()
    controls()
