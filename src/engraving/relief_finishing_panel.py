"""Read-only desktop overlay of S19's conservative gap estimates."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from math import hypot

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from shiboken6 import isValid

from .document import WorkbenchError
from .geometry import number
from .relief_finishing import L_SCOPE, SCOPE, ReliefSnapshot, ReliefStep, boundary_identity

MENU_TITLE = "浮雕精加工与余量上界…"
DIALOG_TITLE = "浮雕精加工与余量上界（只读）"
_NEUTRAL = "#e9edf0"
_BACKGROUND = "#f6f8fa"
_RECTANGLE, _ORTHOGONAL_L = "rectangle", "orthogonal_l"
_BANDS = ((0.05, "#376aae", "≤ 0.05 mm"), (0.25, "#14806c", "0.05 < 间隙 ≤ 0.25 mm"),
          (1.0, "#aa690c", "0.25 < 间隙 ≤ 1 mm"), (float("inf"), "#a33547", "> 1 mm"))
_FIELDS = (
    (("Left", "左界 X"), ("Bottom", "下界 Y"), ("Right", "右界 X"), ("Top", "上界 Y")),
    (("ToolId", "平底刀 ID"), ("Diameter", "刀径")),
    (("FrameId", "工件坐标 ID"), ("OriginX", "原点图纸 X"), ("OriginY", "原点图纸 Y")),
    (("StockTop", "料顶设计 Z"), ("Thickness", "毛坯厚度")),
    (("Stepover", "最大行距"), ("MaxSpan", "最大切段长"), ("SafetyZ", "虚拟安全 Z")),
)
_CUTOUT_FIELDS = (("CutoutLeft", "缺角左界 X"), ("CutoutBottom", "缺角下界 Y"),
                  ("CutoutRight", "缺角右界 X"), ("CutoutTop", "缺角上界 Y"))


@dataclass(frozen=True, slots=True)
class _View:
    frame: QRectF
    scale: float
    left: float
    top: float

    def to_pixels(self, x, y):
        return QPointF(self.frame.left() + (x - self.left) * self.scale,
                       self.frame.top() + (self.top - y) * self.scale)

    def from_pixels(self, point):
        return (self.left + (point.x() - self.frame.left()) / self.scale,
                self.top - (point.y() - self.frame.top()) / self.scale)


class ResidualPlot(QWidget):
    """Draw nominal swept capsules, not the larger square used to certify their bounds."""

    probed = Signal(str)

    def __init__(self):
        super().__init__(objectName="reliefFinishingPlot")
        self.setMinimumHeight(170)
        self.setAccessibleName("工件 XY：平底刀扫掠段离面间隙上界")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.snapshot: ReliefSnapshot | None = None
        self._cuts: tuple[tuple[int, ReliefStep], ...] = ()
        self._radius = 0.
        self._bounds = self._cutout = ()

    def sizeHint(self):
        return QSize(570, 245)

    def set_snapshot(self, snapshot: ReliefSnapshot | None):
        self.snapshot = snapshot
        if snapshot is None:
            self._cuts, self._bounds, self._cutout, self._radius = (), (), (), 0.
        else:
            params = snapshot.parameters
            self._bounds = tuple(params["bounds_work_mm"])
            self._cutout = tuple(params["corner_cutout_work_mm"]) if snapshot.scope == L_SCOPE else ()
            self._radius = params["tool"]["diameter_mm"] / 2
            self._cuts = tuple(sorted(((i, step) for i, step in enumerate(snapshot.steps) if step.motion == "cut"),
                                      key=lambda cut: (cut[1].residual_upper_mm, cut[0])))
        self.update()

    def _view(self):
        if not self._bounds:
            return None
        left, bottom, right, top = self._bounds
        surface = QRectF(self.rect()).adjusted(14, 14, -14, -14)
        if surface.isEmpty():
            return None
        width, height = right - left, top - bottom
        scale = min(surface.width() / width, surface.height() / height)
        frame = QRectF(0., 0., width * scale, height * scale)
        frame.moveCenter(surface.center())
        return _View(frame, scale, left, top)

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(_BACKGROUND))
            view = self._view()
            if view is None:
                return
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(view.frame, QColor(_NEUTRAL))
            painter.save()
            absent = None
            if self._cutout:
                a, b, c, d = self._cutout
                absent = QRectF(view.to_pixels(a, d), view.to_pixels(c, b))
                painter.fillRect(absent, QColor(_BACKGROUND))
                # A display mask, not a second path computation. The frozen
                # solver already verifies every whole cut and its footprint.
                mask = QPainterPath()
                mask.addRect(view.frame)
                mask.addRect(absent)
                mask.setFillRule(Qt.FillRule.OddEvenFill)
                painter.setClipPath(mask)
            else:
                painter.setClipRect(view.frame)
            for _, step in self._cuts:
                color = next(color for upper, color, _ in _BANDS if step.residual_upper_mm <= upper)
                pen = QPen(QColor(color))
                # The displayed XY patch is a real radius around this nominal segment.
                pen.setWidthF(2 * self._radius * view.scale)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawLine(view.to_pixels(*step.start_mm[:2]), view.to_pixels(*step.end_mm[:2]))
            painter.restore()
            if absent is not None:
                painter.setPen(QPen(QColor("#68737d"), 1., Qt.PenStyle.DashLine))
                painter.drawRect(absent)
            painter.setPen(QPen(QColor("#5e6b76"), 1.))
            painter.drawRect(view.frame)
        finally:
            painter.end()

    def _step_at(self, x, y):
        for index, step in reversed(self._cuts):
            start, end = step.start_mm, step.end_mm
            low, high = sorted((start[0], end[0]))
            if hypot(x - max(low, min(x, high)), y - start[1]) <= self._radius:
                return index, step
        return None

    def mousePressEvent(self, event):
        view = self._view()
        if (event.button() == Qt.MouseButton.LeftButton and view is not None
                and view.frame.contains(event.position())):
            x, y = view.from_pixels(event.position())
            if self._cutout:
                a, b, c, d = self._cutout
                if a <= x <= c and b <= y <= d:
                    self.probed.emit("缺角不在声明的 L 加工域内，未评估；没有余量数据。")
                    return
            hit = self._step_at(x, y)
            if hit is None:
                self.probed.emit("未评估区：没有该位置的精加工扫掠段。")
                return
            index, step = hit
            a, b = (", ".join(map(str, point)) for point in (step.start_mm, step.end_mm))
            self.probed.emit(f"动作 {index + 1} · 行 {step.row_index + 1} · 切段 {step.span_index + 1}"
                             f" · 离面间隙上界 {step.residual_upper_mm} mm\n"
                             f"工件 XYZ (mm)：({a}) → ({b})")
        else:
            super().mousePressEvent(event)



class _FormVisibility(QObject):
    """Also retire on a spontaneous hide/minimize; don't alter shared form rules."""

    def __init__(self, dialog, window, clear):
        super().__init__(dialog)
        self._clear = clear
        dialog.installEventFilter(self)
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Hide
                or event.type() == QEvent.Type.WindowStateChange and watched.isMinimized()):
            self._clear()
        return False



def _settings(fields, *, strict_mm=False):
    values = {key: control.text().strip() for key, control in fields.items()}
    for group in _FIELDS:
        for key, label in group:
            if not values[key]:
                raise ValueError(f"请明确填写{label}。")
    if strict_mm:
        numeric = {key: _strict_mm(text, fields[key].accessibleName())
                   for key, text in values.items() if key not in {"ToolId", "FrameId"}}
    else:
        try:
            numeric = {key: float(text) for key, text in values.items() if key not in {"ToolId", "FrameId"}}
        except ValueError as error:
            raise ValueError("请输入毫米数值（小数使用点号）。") from error
    return {"units": "mm", "bounds_work_mm": [numeric[key] for key in ("Left", "Bottom", "Right", "Top")],
            "tool": {"tool_id": values["ToolId"], "kind": "flat_end", "diameter_mm": numeric["Diameter"]},
            "frame": {"frame_id": values["FrameId"], "origin_drawing_xy_mm": [numeric["OriginX"], numeric["OriginY"]],
                      "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top",
                      "design_height_at_stock_top_mm": numeric["StockTop"]},
            "stock_thickness_mm": numeric["Thickness"], "stepover_mm": numeric["Stepover"],
            "max_span_mm": numeric["MaxSpan"], "safety_z_mm": numeric["SafetyZ"]}


def _strict_mm(text, title):
    if not text:
        raise ValueError(f"请明确填写{title}。")
    try:
        value = number(float(text))
        if value == 0 and not Decimal(text).is_zero():
            raise ValueError("非零坐标不能舍成零")
        return value
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError(f"{title}须为有限、可表示的毫米数值。") from None


def _require_current_snapshot(snapshot, grid_id, spec, corner, guard):
    expected = spec if corner is None else spec | {"corner_cutout_work_mm": corner}
    scope = SCOPE if corner is None else L_SCOPE
    if (not isinstance(snapshot, ReliefSnapshot)
            or (snapshot.document_id, snapshot.revision, snapshot.grid_id, snapshot.scope)
            != (guard["document_id"], guard["expected_revision"], grid_id, scope)
            or snapshot.parameters != expected or snapshot.boundary_id != boundary_identity(expected)
            or type(snapshot.plan_hash) is not str or len(snapshot.plan_hash) != 64
            or any(c not in "0123456789abcdef" for c in snapshot.plan_hash)):
        raise WorkbenchError("PREVIEW_MISMATCH", "精加工快照不属于当前工程、网格、加工边界或参数。")


def _text(name, content=""):
    label = QLabel(content, objectName=name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _legend():
    block = QWidget(objectName="reliefFinishingLegend")
    vertical = QVBoxLayout(block)
    vertical.setContentsMargins(0, 0, 0, 0)
    vertical.addWidget(_text("reliefFinishingLegendTitle",
                             "工件 XY 等比图 · 离面间隙上界 · 重叠扫掠用较高上界着色"))
    row = QHBoxLayout()
    for _, color, description in _BANDS + ((None, _NEUTRAL, "未评估"),):
        label = QLabel(description)
        label.setStyleSheet(f"background: {color}; color: {'#283440' if color == _NEUTRAL else 'white'};"
                            "padding: 3px; border-radius: 2px;")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(label)
    vertical.addLayout(row)
    vertical.addWidget(_text("reliefFinishingLegendScope", "不是实际残料厚度、覆盖证明或去料模拟。"))
    return block


def open_relief_finishing(window):
    commands = window.commands
    guard, doc = commands.guard(), commands.document
    drawing = doc.drawing
    grids = commands.list_height_grids(guard["document_id"])["height_grids"]
    if not grids:
        window.status.setText("请先创建或追加原生浮雕高度网格。")
        return
    setup = window._command_form(DIALOG_TITLE)
    if setup is None:
        return
    dialog, layout, form = setup
    dialog.resize(690, 590)
    picker = QComboBox(objectName="reliefFinishingGrid")
    picker.addItem("请选择高度网格", None)
    for grid in grids:
        picker.addItem(f"{grid['name']} · {grid['nx']} × {grid['ny']}", grid["id"])
    form.addRow("原生高度网格", picker)
    mode = QComboBox(objectName="reliefFinishingBoundaryMode")
    mode.setAccessibleName("加工边界模式")
    mode.addItem("矩形加工域", _RECTANGLE)
    mode.addItem("L 形加工域（明确缺角）", _ORTHOGONAL_L)
    form.addRow("加工边界", mode)

    def build_row(group):
        row = QHBoxLayout()
        entries = {}
        for key, title in group:
            entry = QLineEdit(objectName=f"reliefFinishing{key}")
            caption = QLabel(title)
            caption.setBuddy(entry)
            entry.setAccessibleName(title)
            row.addWidget(caption)
            row.addWidget(entry, 1)
            entries[key] = entry
        return row, entries

    fields = {}
    cutout_widgets = QWidget(objectName="reliefFinishingCutoutFields")
    cutout_layout = QVBoxLayout(cutout_widgets)
    cutout_layout.setContentsMargins(0, 0, 0, 0)
    cutout_row, cutout = build_row(_CUTOUT_FIELDS)
    cutout_layout.addLayout(cutout_row)
    cutout_layout.addWidget(_text("reliefFinishingCutoutHint",
        "缺角是同一工件坐标下的矩形，须贴合外框的两条相邻边。缺角不会参与试算。"))
    for index, group in enumerate(_FIELDS):
        row, entries = build_row(group)
        form.addRow(row)
        fields.update(entries)
        if index == 0:
            form.addRow(cutout_widgets)
    cutout_widgets.hide()
    layout.addWidget(_text("reliefFinishingUnits",
                           "数值均为毫米，边界为工件 XY；XY 与图纸同向，工件 Z=0 采用填写的料顶设计 Z。"))
    plot = ResidualPlot()
    layout.addWidget(_legend())
    layout.addWidget(plot, 1)
    summary = _text("reliefFinishingSummary")
    details = _text("reliefFinishingDetail")
    error = _text("error")
    for item in (summary, details, error):
        layout.addWidget(item)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    preview = buttons.addButton("计算离线预览", QDialogButtonBox.ButtonRole.ActionRole)
    preview.setObjectName("reliefFinishingPreview")
    preview.setAutoDefault(False)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    generation = 0
    running = False

    def clear(*_):
        nonlocal generation
        generation += 1
        if isValid(plot):
            plot.set_snapshot(None)
            summary.clear()
            summary.setToolTip("")
            details.clear()
            error.clear()

    def change_boundary():
        clear()
        for entry in cutout.values():
            with QSignalBlocker(entry):
                entry.clear()
        cutout_widgets.setVisible(mode.currentData() == _ORTHOGONAL_L)

    def is_current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.document is doc and doc.drawing is drawing and commands.guard() == guard)

    def is_active():
        return (is_current() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def calculate():
        nonlocal running
        if running or not is_active():
            return
        clear()
        ticket = generation
        running = True
        preview.setEnabled(False)
        try:
            grid_id = picker.currentData()
            if grid_id is None:
                raise ValueError("请明确选择一个原生高度网格。")
            selected = mode.currentData()
            if selected not in (_RECTANGLE, _ORTHOGONAL_L):
                raise ValueError("请选择加工边界模式。")
            spec = _settings(fields, strict_mm=selected == _ORTHOGONAL_L)
            corner = None
            if selected == _ORTHOGONAL_L:
                corner = [_strict_mm(cutout[key].text().strip(), caption) for key, caption in _CUTOUT_FIELDS]
                snapshot = commands._relief_finishing_l_snapshot(grid_id, spec, corner, **guard)
            else:
                snapshot = commands._relief_finishing_snapshot(grid_id, spec, **guard)
            if ticket != generation or not is_active():
                return
            _require_current_snapshot(snapshot, grid_id, spec, corner, guard)
            if corner is not None:
                commands._require_relief_l_view_plan(snapshot, **guard)
            if ticket != generation or not is_active():
                return
            plot.set_snapshot(snapshot)
            summary.setText(("L 形加工域 · 已核对两条原臂的实际切段 · " if corner is not None else "") +
                            f"{snapshot.cut_span_count} 个切段 · 最大离面间隙上界 "
                            f"{snapshot.residual_max_upper_mm} mm · 仅供离线复核")
            summary.setToolTip(f"修订 {snapshot.revision} · 网格 {snapshot.grid_id}\n"
                               f"边界 {snapshot.boundary_id}\n预览摘要 {snapshot.plan_hash}")
            details.setText("点击着色区，可看动作和工件 XYZ。" +
                            ("虚线框内是缺角，未评估。" if corner is not None else ""))
        except (WorkbenchError, ValueError, OverflowError) as issue:
            if ticket == generation and is_active():
                error.setText(f"{issue.code}：{issue}" if isinstance(issue, WorkbenchError) else str(issue))
        finally:
            running = False
            if isValid(preview):
                preview.setEnabled(is_current())

    def show_detail(text):
        if is_active() and plot.snapshot is not None:
            details.setText(text)

    dialog._repair_reset = clear
    dialog.preview_hidden.connect(clear)
    dialog._relief_visibility = _FormVisibility(dialog, window, clear)
    picker.currentIndexChanged.connect(clear)
    mode.currentIndexChanged.connect(change_boundary)
    for entry in (*fields.values(), *cutout.values()):
        entry.textChanged.connect(clear)
    plot.probed.connect(show_detail)
    preview.clicked.connect(calculate)
    dialog.open()
