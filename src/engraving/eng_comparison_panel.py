"""Desktop review of one common S24 comparison snapshot, with no output."""

from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from . import ordered_job_review, split_convex_recipe_pair_plan
from .cam_operation_panel import operation_mode_text, operation_status_text
from .document import WorkbenchError
from .eng_reference_compare import (
    ALIGNMENT, MAX_PAIRS, R12_TRACE_KIND, R12_TRACE_SCOPE, ROUGH_BALL_SCOPE, SPLIT_CONVEX_SCOPE, hash_value,
)
from .engraving_recipe import SPLIT_CONVEX_PAIR_KIND
from .relief_finishing_panel import _FormVisibility, _strict_mm, _text
from .relief_job import PLANAR

MENU_TITLE = "对照 ENG 参考记录…"
DIALOG_TITLE = "对照 ENG 参考记录（只读）"
ORDERED_MENU_TITLE = "三道顺序复核 · 对照 ENG 参考…"
ORDERED_DIALOG_TITLE = "三道顺序复核 · 对照 ENG 参考（只读）"
SPLIT_CONVEX_MENU_TITLE = "斜凸双道方案 · 对照 ENG 参考…"
SPLIT_CONVEX_DIALOG_TITLE = "斜凸双道方案 · 对照 ENG 参考（只读）"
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
_SPLIT_LABELS = {"on_line": "沿线", SPLIT_CONVEX_PAIR_KIND: "斜凸原 LINE 无岛清料"}
_ROUGH_BALL_LABELS = {"rough": "平底粗相", "finish": "球头精相"}
_RELIEF_MOTIONS = {"cut": "真实扫描切段", "approach": "进刀（非扫描切段）",
                   "retract": "退刀（非切削）", "connect": "虚拟安全横移（非切削）"}
_TRACE_MOTIONS = {"cut": "实际切段", "approach": "进刀（非比较切段）",
                  "retract": "退刀（非比较切段）", "connect": "虚拟横移（非切削）"}
_ROW_REASONS = {"reference_motion_record_does_not_identify_events": "参考位置记录不能辨认计划的辅助事件。",
                "plan_motion_is_not_a_cut": "计划是虚拟横移或进退等非切段；保留位置，不与参考判定匹配。"}

_RADIUS_RELATIONS = {"below_minimum": "精确半径低于允许下限", "above_maximum": "精确半径高于允许上限"}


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
    origin = (f"本次复算 {view['operation_id']}（非活动工序）" if view.get("operation_kind") == R12_TRACE_KIND else
              f"工序 {view['operation_id']}（工程序号 {view['operation_index']}）")
    lines = [
        f"映射 {view['pair_index']} · {origin} · 工件坐标 {view['work_frame_id']}",
        f"块 {view['block_index']}（模式 {view['coding_mode']}）"
        f" · 块头 {_hex(view['block_offset'])} · 载荷 {_hex(view['block_data_offset'])}"
        f"–{_hex(view['block_end_offset'])}（末端不含）",
        f"记录从 {view['record_start']} 取 {view['record_count']} 条 · "
        f"动作从 {view['action_start']} 取 {view['action_count']} 条 · "
        f"参考→工件平移 (mm) {_coords(view['reference_to_work_mm'])}",
        f"参考刀表 {ref['index']} · {ref['name']} · 字节 {_hex(ref['offset'])}；"
        f"计划刀具 {plan['tool_id']}（{plan['kind']}）",
    ]
    if view.get("phase") in _ROUGH_BALL_LABELS:
        lines.append(f"来源：{_ROUGH_BALL_LABELS[view['phase']]} · 本相位置容差 {view['position_tolerance_mm']} mm"
                     " · 刀表数值不验证刀型或身份。")
    elif "source_record_id" in view:
        lines.append(f"来源 {_ORDER_LABELS[view['source_kind']]} · 原记录 {view['source_record_id']} · "
                     f"本道容差 {view['position_tolerance_mm']} mm / {view['angle_tolerance_deg']}°")
    elif view.get("operation_kind") in _SPLIT_LABELS and "source_kind" in view:
        lines.append(f"来源：本次复算的斜凸双道 · {_SPLIT_LABELS[view['operation_kind']]} · "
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
    phase = _ROUGH_BALL_LABELS.get(row.get("phase"))
    if phase:
        lines.append(phase + " · 相内动作、层、扫描行／跨度和原 S19 动作号均为零基。")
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
        motion = plan["motion"]
        if phase:
            evidence.extend((f"跨度 {plan['span_index'] if plan['span_index'] is not None else '—'}",
                             f"原 S19 动作 {plan['source_s19_action_index'] if plan['source_s19_action_index'] is not None else '—'}",
                             f"网格 {plan['grid_id']}"))
            motion = _RELIEF_MOTIONS[motion]
        elif pair.get("operation_kind") == R12_TRACE_KIND:
            motion = _TRACE_MOTIONS[motion]
        lines.append(" · ".join((f"计划动作 {row['action_index']}", motion, *evidence)))
        lines.append(f"计划工件 XYZ (mm) {_coords(plan['start_mm'])} → {_coords(plan['end_mm'])}")
        if plan["type"] == "arc":
            lines.append(f"计划圆心 XYZ (mm) {_coords(plan['center_mm'])} · 半径 {plan['radius_mm']} mm"
                         f" · 起角 {plan['start_angle_deg']}° · 扫角 {_angle(plan['sweep_deg'])}")
    if witness := row.get("plan_scan_witness"):
        def edges(key):
            return "、".join(f"原边 {edge['edge_index']} {edge['entity_id']}（{'反向' if edge['reverse'] else '沿原方向'}）"
                            for edge in witness[key])
        lines.extend((f"真实清料 · 层 {witness['layer_index']} · 扫描行 {witness['scan_row']}（零基）",
                      f"起点限制原边：{edges('start_edges')}；末点限制原边：{edges('end_edges')}。"
                      "原边见证属于计划，不是参考文件的加工证据。"))
    if witness := row.get("plan_r12_witness"):
        lines.append(f"实际切段见证：R12 原 #{witness['ordinal']} · {witness['original_type']} · ID {witness['entity_id']}"
                     f" · 层 {witness['layer_index']}／路径 {witness['path_index']}（零基）。"
                     "只说明计划原件，不验证参考的运动分类。")
    for key, check in row["checks"].items():
        if key == "reason":
            lines.append(_ROW_REASONS.get(check, "参考记录不能核对计划动作类别。"))
            continue
        text = f"{_CHECKS[key]}：{_grade(check)}"
        if "reference_work_mm" in check:
            text += f" · 参考映入工件 {_coords(check['reference_work_mm'])} · 差 (mm) {_coords(check['delta_mm'])}"
        elif "delta" in check:
            text += f" · 参考 {check['reference']}，计划 {check['plan']}，差 {check['delta']}"
            if key in ("arc_start_radius", "arc_end_radius"):
                text += "（参考半径和差值为近似显示）"
                if relation := _RADIUS_RELATIONS.get(check.get("exact_radius_range_relation")):
                    text += f" · {relation}"
        lines.append(text)
    lines.append("不核参考运动分类、进给、暂停、跨块动作或整文件完整性。")
    if phase:
        lines.append("几何匹配不证明相间换刀、粗后毛坯、目标格式、实机或写出资格。")
    return "\n".join(lines)


class PairForm(QWidget):
    """One explicitly filled comparison mapping; no automatic alignment."""

    def __init__(self, operations, declaration, changed, *, lane=None, split_convex=False, rough_ball=False,
                 r12_trace=False):
        super().__init__()
        self.lines = {name: _named(QLineEdit, name) for name, _ in _INDEX_FIELDS}
        self.lines.update({name: _named(QLineEdit, name) for name in _AXES})
        self.lane = lane
        self._split_convex = split_convex
        self._rough_ball = rough_ball
        self._r12_trace = r12_trace
        self._tolerances = () if r12_trace else _TOLERANCES[:1] if rough_ball else _TOLERANCES
        self.operation = None
        if lane is None:
            self.operation = _named(QComboBox, "Operation")
            self.operation.addItem("请选择已存工序", None)
            for row in operations:
                self.operation.addItem(
                    f"{row['operation_id']} · {operation_mode_text(row)} · {operation_status_text(row)}", row)
        else:
            self.lines.update({name: _named(QLineEdit, name) for name, _ in self._tolerances})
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
        if lane is not None and self._tolerances:
            titles = ("位置 (mm)",) if self._rough_ball else ("位置 (mm)", "角度 (°)")
            form.addRow("本相容差" if self._rough_ball else "本道容差",
                        fields(tuple((key, title) for (key, _), title in zip(self._tolerances, titles, strict=True))))
        form.addRow(self.aligned)

        def selected(*_):
            row = lane if self.operation is None else self.operation.currentData()
            if self.operation is None:
                frame = lane["frame"]
                if self._rough_ball:
                    cutter = lane["tool"]
                    source = f"{_ROUGH_BALL_LABELS[lane['phase']]} · {cutter['tool_id']} · Ø{cutter['diameter_mm']} mm"
                elif self._split_convex:
                    source = f"本次复算 · {_SPLIT_LABELS[lane['kind']]}"
                elif self._r12_trace:
                    source = "当前具名 R12 原序复算"
                else:
                    source = f"{_ORDER_LABELS[lane['source_kind']]} · 原记录 {lane['source_record_id']}"
                notice = (f"坐标 {frame['frame_id']} · 图纸 XY 原点 (mm) {_coords(frame['origin_drawing_xy_mm'])}"
                          f" · Z 零点 {frame['z_zero']}\n{source} · {lane['step_count']} 个原动作（零基）")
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
        def supplied_number(field):
            entry = self.lines[field]
            if self._split_convex or self._rough_ball or self._r12_trace:
                return _strict_mm(entry.text().strip(), entry.accessibleName())
            return float(entry.text())

        row = self.lane if self.operation is None else self.operation.currentData()
        mapping = {key: int(self.lines[field].text()) for field, key in _INDEX_FIELDS} | {
            "operation_id": row["operation_id"], "work_frame_id": self.frame.currentData(),
            "alignment": ALIGNMENT, "reference_to_work_mm": [supplied_number(field) for field in _AXES],
        }
        if self.lane is not None:
            mapping.update({key: supplied_number(field) for field, key in self._tolerances})
        if self._rough_ball:
            mapping["phase"] = row["phase"]
        return mapping


class EngComparisonReview(QWidget):
    """Page and locate once-computed rows; only recheck the reference stamp."""

    def __init__(self, active, failed, *, check_page=None, compact=False):
        super().__init__(objectName=_PREFIX + "Review")
        self._active, self._failed, self._check_page = active, failed, check_page
        self.timer = _named(QTimer, "Watch", self)
        self.timer.setInterval(_WATCH_MS)
        self.timer.timeout.connect(self._usable)
        self.summary = _text(_PREFIX + "Summary")
        self.pairs = _named(QComboBox, "Pairs")
        self.pairs.setAccessibleName("从第一行查看指定映射")
        self.pair_detail = _readout("PairDetail", 56 if compact else 67)
        self.rows = _named(QTableWidget, "Rows")
        self.rows.setColumnCount(5)
        self.rows.setHorizontalHeaderLabels(("行 / 映射", "对照状态", "参考记录 / 字节", "计划动作", "未通过项"))
        self.rows.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.verticalHeader().hide()
        self.rows.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rows.setMinimumHeight(105 if compact else 144)
        self.detail = _readout("Detail", 79)
        self.previous, self.next = _button("Previous", "上一页"), _button("Next", "下一页")
        self.progress = _text(_PREFIX + "Progress")
        self.snapshot = self.page = self.offset = self.selected_index = None
        self._pair_rows = ()
        self._epoch = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.summary)
        layout.addWidget(self.pairs)
        if compact:
            panes = QSplitter(Qt.Orientation.Horizontal)
            table_side = QWidget()
            table_layout = QVBoxLayout(table_side)
            table_layout.setContentsMargins(0, 0, 0, 0)
            table_layout.addWidget(self.rows, 2)
            table_layout.addWidget(self.pair_detail, 1)
            panes.addWidget(table_side)
            panes.addWidget(self.detail)
            panes.setStretchFactor(0, 3)
            panes.setStretchFactor(1, 2)
        else:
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
        self._epoch += 1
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

    def _still_bound(self, ticket, snapshot):
        return (isValid(self) and self._active() and snapshot is self.snapshot and self._epoch == ticket)

    def _usable(self):
        ticket, snapshot = self._epoch, self.snapshot
        if snapshot is None or not self._still_bound(ticket, snapshot):
            return False
        try:
            snapshot.assert_current()
        except WorkbenchError as error:
            if self._still_bound(ticket, snapshot):
                self._failed(error)
            return False
        return self._still_bound(ticket, snapshot)

    def show_snapshot(self, snapshot):
        self.clear()
        self.snapshot = snapshot
        ticket = self._epoch
        if not self._usable():
            return
        report = snapshot.summary()
        if not self._still_bound(ticket, snapshot):
            return
        self._pair_rows = tuple(report["pairs"])
        counts = "，".join(f"{label} {report['counts'].get(key, 0)}" for key, label in _STATUSES.items())
        if report.get("scope") == ROUGH_BALL_SCOPE:
            scope = "仅比两相所选真实直线切段的起末 XYZ；进退与虚拟横移不可比。"
        elif report.get("scope") in (SPLIT_CONVEX_SCOPE, R12_TRACE_SCOPE):
            scope = "仅比所选计划切段的位置和真弧；虚拟横移、进退不判定匹配。"
        else:
            scope = "仅比所选位置和真弧。"
        self.summary.setText(f"{report['pair_count']} 对 · {report['row_count']} 行 · {counts}\n"
                             f"{scope}未验证运动分类、设备或整文件完整性。")
        with QSignalBlocker(self.pairs):
            for pair in self._pair_rows:
                phase = _ROUGH_BALL_LABELS.get(pair.get("phase"))
                name = f"{phase} · " if phase else ""
                self.pairs.addItem(f"{name}映射 {pair['pair_index']} · 块 {pair['block_index']} · "
                                   f"工序 {pair['operation_id']}", pair["first_row_index"])
        self.pairs.setEnabled(True)
        if self._render(0):
            self.timer.start()

    def _render(self, offset):
        if not self._usable():
            return False
        snapshot, ticket = self.snapshot, self._epoch
        try:
            page = snapshot.page(offset, _PAGE)
            if self._check_page is not None:
                self._check_page(snapshot, page, offset, _PAGE)
            rows = page["rows"]
        except (WorkbenchError, IndexError, KeyError, TypeError, ValueError) as issue:
            if self._still_bound(ticket, snapshot):
                self._failed(issue if isinstance(issue, WorkbenchError) else
                             WorkbenchError("PREVIEW_MISMATCH", "当前参考对照页不完整。"))
            return False
        if not self._still_bound(ticket, snapshot) or not self._usable():
            return False
        self.page, self.offset, self.selected_index = page, offset, None
        self.detail.clear()
        with QSignalBlocker(self.rows):
            self.rows.clearContents()
            self.rows.setRowCount(len(rows))
            for i, row in enumerate(rows):
                ref, action = row["reference"], row["action_index"]
                failed = "、".join(_CHECKS[key] for key, check in row["checks"].items()
                                  if key in _CHECKS and not check["within_tolerance"])
                phase = _ROUGH_BALL_LABELS.get(row.get("phase"))
                name = f" · {phase}" if phase else ""
                original = (f" · 原 #{witness['ordinal']}" if (witness := row.get("plan_r12_witness")) else "")
                cells = (f"{row['index']} / {row['pair_index']}{name}", _STATUSES[row["status"]],
                         f"{row['record_index']} / {_hex(ref['offset'])}" if ref is not None else "—",
                         f"{action}{original}" if action is not None else "—", failed or "—")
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
    _open_fixed_eng_comparison(window)


def open_split_convex_eng_comparison(window):
    """Read only the separately identified v19 plan in its actual recorded order."""
    _open_fixed_eng_comparison(window, split_convex=True)


def _require_split_binding(actual, scope):
    try:
        if (actual["scope"] == split_convex_recipe_pair_plan.REVIEW_SCOPE
                and actual["status"] == "recalculated" and actual["units"] == "mm"
                and (actual["document_id"], actual["revision"]) == (scope["document_id"], scope["expected_revision"])
                and all(actual[key] == scope[key] for key in ("plan_id", "name", "record_hash"))
                and hash_value(actual["review_hash"])
                and [row["operation_index"] for row in actual["operations"]] == [0, 1]
                and {row["kind"] for row in actual["operations"]} == set(_SPLIT_LABELS)):
            return
    except (KeyError, TypeError):
        pass
    raise WorkbenchError("PREVIEW_MISMATCH", "当前斜凸双道完整复算不属于所选方案，未建立参考映射。")


def _require_split_report(report, binding, spec):
    try:
        if (report["scope"] == SPLIT_CONVEX_SCOPE and report["source_review_hash"] == binding["review_hash"]
                and (report["document_id"], report["revision"]) == (binding["document_id"], binding["expected_revision"])
                and (report["source_record_id"], report["source_record_name"], report["source_record_hash"]) ==
                    (binding["plan_id"], binding["name"], binding["record_hash"])
                and hash_value(report["comparison_hash"])
                and all(all(actual.get(key) == expected for key, expected in declared.items())
                        for actual, declared in zip(report["pairs"], spec["pairs"], strict=True))):
            return
    except (KeyError, TypeError, ValueError):
        pass
    raise WorkbenchError("PREVIEW_MISMATCH", "返回的对照与当前斜凸双道或明确映射不符，未显示任何动作。")


def _open_fixed_eng_comparison(window, *, split_convex=False):
    commands = window.commands
    guard = commands.guard()
    count = 2 if split_convex else 3
    if split_convex:
        project = commands.inspect_project_split_convex_recipe_pair_plan(**guard)
        jobs = ()
    else:
        jobs = commands.cam_list(guard["document_id"])["operations"]
        project = commands.inspect_project_recipe_pair_plan(**guard)
    widgets = window._command_form(SPLIT_CONVEX_DIALOG_TITLE if split_convex else ORDERED_DIALOG_TITLE)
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

    pair_source = _named(QComboBox, "PairSource")
    if plan := project["plan"]:
        status = "来源已变化" if project["status"] == "stale" else "可明确申请复核"
        pair_source.addItem(f"{plan['name']} · {plan['id']} · {status}", plan)
    if split_convex:
        pair_source.insertItem(0, "请选择当前工程的已核斜凸双道方案", None)
        selectors = (pair_source,)
        form.addRow("已核斜凸双道", pair_source)
        prompt = ("先在「两道离线配方复核…」明确存入斜凸双道方案。" if pair_source.count() < 2 else
                  "先明确选择已核斜凸双道并完整复算。沿线和清料的原顺序不在此页调整。")
    else:
        pair_source.insertItem(0, "请选择当前工程的已核两道方案", None)
        planar = _named(QComboBox, "PlanarSource")
        planar.addItem("请选择已存二维工序", None)
        for row in jobs:
            if row["kind"] == PLANAR:
                planar.addItem(f"{row['operation_id']} · {operation_mode_text(row)} · {operation_status_text(row)}",
                               row["operation_id"])
        order = _named(QComboBox, "SourceOrder")
        order.addItem("请选择两个来源的复核顺序", None)
        for ordered_kinds in (list(ordered_job_review.SOURCE_KINDS), list(reversed(ordered_job_review.SOURCE_KINDS))):
            order.addItem(" → ".join(_ORDER_LABELS[kind] for kind in ordered_kinds), ordered_kinds)
        selectors = (planar, pair_source, order)
        form.addRow("已存二维", planar)
        form.addRow("已核两道", pair_source)
        form.addRow("复核顺序", order)
        prompt = ("请先保存一道二维工序与一份已核两道方案。" if planar.count() < 2 or pair_source.count() < 2 else
                  "先明确选择两个来源和顺序；不调整已核两道方案内部顺序。")
    pair_source.setCurrentIndex(0)
    bind = _button("BindSources", "核对并绑定斜凸双道" if split_convex else "核对并绑定三道原工序")
    form.addRow(bind)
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
    scope_text = ("两道各用一个不同参考块，按块原序；只核计划切段位置与真弧，不写文件或推定道间动作。"
                  if split_convex else "三道各用一个不同参考块，按块原序；只核毫米位置与真弧，不写文件或推定道间动作。")
    form.addRow(_text(_PREFIX + "Scope", scope_text))
    error = _text("error")
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close = buttons.button(QDialogButtonBox.StandardButton.Close)
    close.setText("关闭")
    close.setAutoDefault(False)
    close.setDefault(False)
    prepare = _button("Prepare", "计算斜凸双道只读对照" if split_convex else "计算三道只读对照")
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
        bind.setEnabled(current and all(control.currentData() is not None for control in selectors))
        prepare.setEnabled(current and binding is not None and bool(path.text().strip()) and mappings.count() == count
                           and all(mappings.widget(i).ready() for i in range(count)))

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
        scope = {"plan_id": plan["id"], "name": plan["name"], "record_hash": plan["record_hash"], **guard}
        if not split_convex:
            scope |= {"planar_operation_id": planar.currentData(), "source_order": order.currentData()}
        stamp = generation
        busy = True
        controls()
        try:
            actual = (commands.read_project_split_convex_recipe_pair_plan(**scope, limit=1) if split_convex
                      else commands.inspect_ordered_offline_job(**scope))
            if active() and generation == stamp:
                if split_convex:
                    _require_split_binding(actual, scope)
                with QSignalBlocker(mappings):
                    for lane in actual["operations"]:
                        kind = _SPLIT_LABELS[lane["kind"]] if split_convex else _ORDER_LABELS[lane["source_kind"]]
                        title = f"道 {lane['operation_index'] + 1} · {kind}"
                        mappings.addTab(PairForm((), None, mapping_changed, lane=lane, split_convex=split_convex), title)
                binding = scope | {"review_hash": actual["review_hash"]}
                label = "已绑当前 S21 斜凸双道复算" if split_convex else "已绑当前 S14"
                source_text.setText(f"{label} · 工程修订 {actual['revision']} · 摘要 {actual['review_hash']}")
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
            spec = {"units": "mm", "pairs": [mappings.widget(i).spec() for i in range(count)]}
        except (ValueError, OverflowError):
            error.setText("请填写有效数字；块/动作/记录请填整数，毫米和角度小数使用点号。")
            return
        busy = True
        controls()
        try:
            compute = (commands._split_convex_recipe_pair_eng_comparison if split_convex
                       else commands._ordered_job_eng_comparison)
            snapshot = compute(path.text(), spec, **binding, workspace=window.workspace)
            if active() and generation == stamp:
                if split_convex:
                    _require_split_report(snapshot.summary(), binding, spec)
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
    for selector in selectors:
        selector.currentIndexChanged.connect(source_changed)
    path.textChanged.connect(mapping_changed)
    browse.clicked.connect(pick)
    bind.clicked.connect(bind_sources)
    prepare.clicked.connect(run)
    dialog.open()
    controls()
