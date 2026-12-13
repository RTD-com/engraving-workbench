"""A read-only overhead relief height preview; no drawing or machine changes."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap, qRgb
from PySide6.QtWidgets import QDialogButtonBox, QFileDialog, QLabel, QLineEdit, QPushButton

from .document import WorkbenchError


def _height_image(data: dict) -> QImage:
    image = QImage(data["columns"], data["rows"], QImage.Format.Format_RGB32)
    lo, hi = data["z_min_mm"], data["z_max_mm"]
    for y, row in enumerate(data["z_mm"]):
        for x, z in enumerate(row):
            level = max(0, min(255, round(255 * (z - lo) / (hi - lo))))
            image.setPixel(x, y, qRgb(level, level, level))
    return image


def open_relief_preview(window) -> None:
    path, _ = QFileDialog.getOpenFileName(window, "打开灰度高度图", str(window.workspace), "PNG (*.png)")
    if not path:
        return
    widgets = window._command_form("灰度浮雕高度预览")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setMinimumWidth(365)
    filename = QLabel(Path(path).name)
    filename.setTextFormat(Qt.TextFormat.PlainText)
    form.addRow("图片", filename)
    fields = {}
    for key, name, default in (("width_mm", "宽 X (mm)", "50"), ("height_mm", "高 Y (mm)", "50"),
                               ("z_min_mm", "黑色 Z (mm)", "0"), ("z_max_mm", "白色 Z (mm)", "3")):
        widget = QLineEdit(default)
        widget.setObjectName(key)
        form.addRow(name, widget)
        fields[key] = widget

    preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="reliefHeightMap")
    summary = QLabel("黑低白高；图中向右为 +X，向上为 +Y。", objectName="reliefHeightSummary")
    summary.setWordWrap(True)
    layout.addWidget(preview)
    layout.addWidget(summary)

    def clear():
        preview.clear()
        summary.setText("参数已修改，请重新计算。")

    def render():
        preview.clear()
        try:
            data = window.commands.relief_preview(path, **{key: float(field.text()) for key, field in fields.items()})
        except (ValueError, WorkbenchError) as exc:
            summary.setText(str(exc))
            return
        image = _height_image(data)
        # Use a schematic grid display, not a claim of physically scaled raster pixels.
        pixmap = QPixmap.fromImage(image).scaled(290, 215, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.FastTransformation)
        preview.setPixmap(pixmap)
        corners = data["z_mm"]
        summary.setText(
            f"{data['columns']} × {data['rows']} 采样点 · +X 向右，+Y 向上\n"
            f"左上 {corners[0][0]:g} / 右上 {corners[0][-1]:g} mm\n"
            f"左下 {corners[-1][0]:g} / 右下 {corners[-1][-1]:g} mm\n"
            f"黑色 {data['z_min_mm']:g} mm；白色 {data['z_max_mm']:g} mm。仅预览。"
        )

    for field in fields.values():
        field.textChanged.connect(clear)
    button = QPushButton("计算高度预览")
    button.clicked.connect(render)
    layout.addWidget(button)
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.open()
