"""Read-only desktop overlay of S19's conservative gap estimates."""

from dataclasses import dataclass
from math import hypot

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .document import WorkbenchError
from .relief_finishing import ReliefSnapshot, ReliefStep

MENU_TITLE = "浮雕精加工与余量上界…"
DIALOG_TITLE = "浮雕精加工与余量上界（只读）"
_NEUTRAL = "#e9edf0"
_BANDS = ((0.05, "#376aae", "≤ 0.05 mm"), (0.25, "#14806c", "0.05 < 间隙 ≤ 0.25 mm"),
          (1.0, "#aa690c", "0.25 < 间隙 ≤ 1 mm"), (float("inf"), "#a33547", "> 1 mm"))
_FIELDS = (
    (("Left", "左界 X"), ("Bottom", "下界 Y"), ("Right", "右界 X"), ("Top", "上界 Y")),
    (("ToolId", "平底刀 ID"), ("Diameter", "刀径")),
    (("FrameId", "工件坐标 ID"), ("OriginX", "原点图纸 X"), ("OriginY", "原点图纸 Y")),
    (("StockTop", "料顶设计 Z"), ("Thickness", "毛坯厚度")),
    (("Stepover", "最大行距"), ("MaxSpan", "最大切段长"), ("SafetyZ", "虚拟安全 Z")),
)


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
        self._bounds = ()

    def sizeHint(self):
        return QSize(570, 245)

    def set_snapshot(self, snapshot: ReliefSnapshot | None):
        self.snapshot = snapshot
        if snapshot is None:
            self._cuts, self._bounds, self._radius = (), (), 0.
        else:
            params = snapshot.parameters
            self._bounds = tuple(params["bounds_work_mm"])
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
            painter.fillRect(self.rect(), QColor("#f6f8fa"))
            view = self._view()
            if view is None:
                return
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(view.frame, QColor(_NEUTRAL))
            painter.save()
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
            hit = self._step_at(*view.from_pixels(event.position()))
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



def _settings(fields):
    values = {key: control.text().strip() for key, control in fields.items()}
    for group in _FIELDS:
        for key, label in group:
            if not values[key]:
                raise ValueError(f"请明确填写{label}。")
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
    guard = commands.guard()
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
    fields = {}
    for group in _FIELDS:
        row = QHBoxLayout()
        for key, title in group:
            entry = QLineEdit(objectName=f"reliefFinishing{key}")
            caption = QLabel(title)
            caption.setBuddy(entry)
            entry.setAccessibleName(title)
            row.addWidget(caption)
            row.addWidget(entry, 1)
            fields[key] = entry
        form.addRow(row)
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

    def clear(*_):
        plot.set_snapshot(None)
        summary.clear()
        details.clear()
        error.clear()

    def is_active():
        return (window._form_is_current(dialog) and dialog.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def calculate():
        if not is_active():
            return
        clear()
        try:
            if picker.currentData() is None:
                raise ValueError("请明确选择一个原生高度网格。")
            snapshot = commands._relief_finishing_snapshot(picker.currentData(), _settings(fields), **guard)
        except WorkbenchError as issue:
            error.setText(f"{issue.code}：{issue}")
            return
        except (ValueError, OverflowError) as issue:
            error.setText(str(issue))
            return
        if not is_active():
            return
        plot.set_snapshot(snapshot)
        summary.setText(f"{snapshot.cut_span_count} 个切段 · 最大离面间隙上界 "
                        f"{snapshot.residual_max_upper_mm} mm · 仅供离线复核")
        details.setText("点击着色区，可看动作和工件 XYZ。")

    def show_detail(text):
        if is_active() and plot.snapshot is not None:
            details.setText(text)

    dialog._repair_reset = clear
    dialog.preview_hidden.connect(clear)
    dialog._relief_visibility = _FormVisibility(dialog, window, clear)
    picker.currentIndexChanged.connect(clear)
    for entry in fields.values():
        entry.textChanged.connect(clear)
    plot.probed.connect(show_detail)
    preview.clicked.connect(calculate)
    dialog.open()
