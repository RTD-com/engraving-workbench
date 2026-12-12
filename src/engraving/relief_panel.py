"""A read-only overhead relief height preview; no drawing or machine changes."""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap, qRgb
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QLabel, QLineEdit, QPushButton, QSpinBox

from .document import WorkbenchError
from .relief import MAX_BATCH_LEVELS, MAX_SECTION_SAMPLES, MAX_SIDE


def _height_image(data: dict) -> QImage:
    image = QImage(data["columns"], data["rows"], QImage.Format.Format_RGB32)
    lo, hi = data["z_min_mm"], data["z_max_mm"]
    for y, row in enumerate(data["z_mm"]):
        for x, z in enumerate(row):
            level = max(0, min(255, round(255 * (z - lo) / (hi - lo))))
            image.setPixel(x, y, qRgb(level, level, level))
    return image


def _section_plot(data: dict) -> QPixmap:
    graph = QPixmap(290, 155)
    graph.fill(QColor("#f4f7fa"))
    painter = QPainter(graph)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#778493"))
        painter.drawLine(16, 12, 16, 138)
        painter.drawLine(16, 138, 276, 138)
        low, high = data["z_min_mm"], data["z_max_mm"]
        if low == high:
            normalized = lambda z: 0.5
        else:
            normalized = lambda z: (z - low) / (high - low)
        points = [QPointF(16 + 260 * (p["distance_mm"] / data["length_mm"]),
                          138 - 126 * normalized(p["z_mm"])) for p in data["samples"]]
        trace = QPainterPath(points[0])
        for point in points[1:]:
            trace.lineTo(point)
        painter.setPen(QPen(QColor("#28669a"), 2))
        painter.drawPath(trace)
    finally:
        painter.end()
    return graph


def _level_plot(data: dict) -> QPixmap:
    graph = QPixmap(290, 215)
    graph.fill(QColor("#f4f7fa"))
    width, height = data["width_mm"], data["height_mm"]
    scale = min(262 / width, 187 / height)
    left = (290 - width * scale) / 2
    bottom = (215 + height * scale) / 2

    def xy(p):
        return QPointF(left + p[0] * scale, bottom - p[1] * scale)

    painter = QPainter(graph)
    try:
        painter.setPen(QColor("#778493"))
        painter.drawRect(QRectF(left, bottom - height * scale, width * scale, height * scale))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#28669a"), 2))
        for a, b in data.get("segments_mm", ()):
            painter.drawLine(xy(a), xy(b))
        if "paths" in data:
            for item in data["paths"]:
                points = item["points_mm"]
                path = QPainterPath(xy(points[0]))
                for p in points[1:]:
                    path.lineTo(xy(p))
                painter.drawPath(path)
            painter.setBrush(QColor("#ed9e4d"))
            painter.setPen(Qt.PenStyle.NoPen)
            for node in data["junctions"]:
                painter.drawEllipse(xy(node["xy_mm"]), 4, 4)
    finally:
        painter.end()
    return graph


def open_relief_preview(window, *, section=False, export=False, measure=False, level=False) -> None:
    path, _ = QFileDialog.getOpenFileName(window, "打开灰度高度图", str(window.workspace), "PNG (*.png)")
    if not path:
        return
    title = "灰度浮雕剖面" if section else "灰度浮雕导出 OBJ" if export else "灰度浮雕高度预览"
    widgets = window._command_form("灰度浮雕等高线" if level else "灰度浮雕网格量测" if measure else title)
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

    endpoints = {}
    if section:
        for key, caption, default in (("x_start", "起点 X (mm)", "0"), ("y_start", "起点 Y (mm)", "0"),
                                      ("x_end", "终点 X (mm)", "50"), ("y_end", "终点 Y (mm)", "50")):
            field = QLineEdit(default, objectName=key)
            form.addRow(caption, field)
            endpoints[key] = field
        count = QSpinBox(objectName="sample_count")
        count.setRange(2, MAX_SECTION_SAMPLES)
        count.setValue(51)
        form.addRow("采样点数（含两端）", count)
    preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="reliefHeightMap")
    summary = QLabel("黑低白高；图中向右为 +X，向上为 +Y。", objectName="reliefHeightSummary")
    summary.setWordWrap(True)
    layout.addWidget(preview)
    layout.addWidget(summary)

    def clear():
        preview.clear()
        summary.setText("参数已修改，请重新计算。")

    if level:
        level_field = QLineEdit("1.5", objectName="level_z_mm")
        form.addRow("等高面 Z (mm)", level_field)
        level_field.textChanged.connect(clear)
        joined = QCheckBox("拼接线段，标出分岔", objectName="levelJoined")
        form.addRow(joined)
        joined.toggled.connect(clear)

    if export or measure:
        base_field = QLineEdit(objectName="base_z_mm")
        base_field.setPlaceholderText("留空保留开放表面")
        form.addRow("底面 Z (mm)", base_field)
        base_field.textChanged.connect(clear)

    def options():
        scale = {key: float(field.text()) for key, field in fields.items()}
        if (export or measure) and base_field.text().strip():
            scale["base_z_mm"] = float(base_field.text())
        return scale

    def render():
        preview.clear()
        try:
            scale = options() if measure else {key: float(field.text()) for key, field in fields.items()}
            if level:
                action = window.commands.relief_level_paths if joined.isChecked() else window.commands.relief_level_preview
                data = action(path, **scale, level_z_mm=float(level_field.text()))
            elif measure:
                data = window.commands.relief_measure(path, **scale)
            elif section:
                xy = {key: float(field.text()) for key, field in endpoints.items()}
                data = window.commands.relief_section(path, **scale,
                                                      start_mm=(xy["x_start"], xy["y_start"]),
                                                      end_mm=(xy["x_end"], xy["y_end"]), sample_count=count.value())
            else:
                data = window.commands.relief_preview(path, **scale)
        except (ValueError, WorkbenchError) as exc:
            summary.setText(str(exc))
            return
        if level:
            preview.setPixmap(_level_plot(data))
            segment_count = data["segment_count"]
            line_text = f"{segment_count} 条线段" if segment_count else "没有线段"
            if "paths" in data:
                closed = sum(item["closed"] for item in data["paths"])
                line_text += f" · {data['path_count']} 条路径 / {closed} 个闭环 / {len(data['junctions'])} 个分岔"
            summary.setText(f"Z = {data['level_z_mm']:.8g} mm · {line_text}\n"
                            f"共面三角形 {data['coplanar_triangle_count']} 个（只画边界，不填充）。仅预览。")
            return
        if measure:
            _, _, bottom = data["bounds_mm"]["min"]
            width, height, top = data["bounds_mm"]["max"]
            low, high = data["top_z_range_mm"]
            volume = "开放表面，无体积" if data["volume_mm3"] is None else f"体积 {data['volume_mm3']:.8g} mm³"
            summary.setText(f"X 0 至 {width:.8g} mm / Y 0 至 {height:.8g} mm / Z {bottom:.8g} 至 {top:.8g} mm\n"
                            f"上表面 Z {low:.8g} 至 {high:.8g} mm · 上表面积 {data['top_area_mm2']:.8g} mm²\n"
                            f"{volume}。只读，不导出文件。")
            return
        if section:
            first, last = data["samples"][0], data["samples"][-1]
            preview.setPixmap(_section_plot(data))
            summary.setText(
                f"距离 0 → {data['length_mm']:.6g} mm · {len(data['samples'])} 个采样点\n"
                f"起点 Z {first['z_mm']:.6g} mm / 终点 Z {last['z_mm']:.6g} mm\n"
                f"采样 Z {data['z_min_mm']:.6g} 至 {data['z_max_mm']:.6g} mm（纵轴自动缩放）。仅预览。"
            )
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

    for field in (*fields.values(), *endpoints.values()):
        field.textChanged.connect(clear)
    if section:
        count.valueChanged.connect(clear)
        summary.setText("在工件 XY 范围内选定起终点，按距离读取 Z。")
    if measure:
        summary.setText("按 OBJ 相同的三角网格量测；填底面 Z 才计算体积。")
    if level:
        summary.setText("按 OBJ 三角剖分与指定 Z 求交，不修改工程。")
    button = QPushButton("计算等高线" if level else "量测网格" if measure else "计算剖面" if section else "计算高度预览")
    button.clicked.connect(render)
    layout.addWidget(button)
    if level:
        def save_level():
            try:
                scale = options()
                z = float(level_field.text())
                target, _ = QFileDialog.getSaveFileName(dialog, "将等高线投影到 XY，另存 R12 DXF",
                                                        str(window.workspace), "R12 DXF (*.dxf)",
                                                        options=QFileDialog.Option.DontConfirmOverwrite)
                if not target:
                    return
                result = window.commands.relief_export_level_dxf(path, target, **scale, level_z_mm=z)
                preview.clear()
                summary.setText(f"Z = {result['level_z_mm']:.8g} mm：已导出 {result['path_count']} 条二维路径"
                                f"（{result['closed_count']} 个闭环）。DXF 位于 XY 平面，请以毫米导入。")
            except (ValueError, WorkbenchError) as exc:
                summary.setText(str(exc))

        dxf = QPushButton("导出二维 DXF")
        dxf.clicked.connect(save_level)
        layout.addWidget(dxf)
    if export:
        def save_obj():
            try:
                scale = options()
                target, _ = QFileDialog.getSaveFileName(dialog, "导出到新的 OBJ 文件", str(window.workspace),
                                                        "Wavefront OBJ (*.obj)",
                                                        options=QFileDialog.Option.DontConfirmOverwrite)
                if not target:
                    return
                result = window.commands.relief_export_obj(path, target, **scale)
                surface = "封闭" if result["surface"] == "closed" else "开放"
                summary.setText(f"已导出{surface}网格：{result['vertex_count']} 顶点 / {result['triangle_count']} 三角面。")
            except (ValueError, WorkbenchError) as exc:
                summary.setText(str(exc))

        summary.setText("填底面 Z 可封底和侧壁，留空则开放。请选择新的 .obj 文件名。")
        save = QPushButton("导出 OBJ")
        save.clicked.connect(save_obj)
        layout.addWidget(save)
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.open()


def open_relief_crop(window) -> None:
    path, _ = QFileDialog.getOpenFileName(window, "打开灰度高度图", str(window.workspace), "PNG (*.png)")
    if not path:
        return
    widgets = window._command_form("灰度浮雕裁剪 PNG")
    if widgets is None:
        return
    dialog, layout, form = widgets
    filename = QLabel(Path(path).name)
    filename.setTextFormat(Qt.TextFormat.PlainText)
    form.addRow("原图", filename)
    fields = {}
    for name, title, minimum, maximum in (("left_px", "左列（从 0 起）", 0, MAX_SIDE - 2),
                                         ("top_px", "顶行（从 0 起）", 0, MAX_SIDE - 2),
                                         ("width_px", "宽（像素）", 2, MAX_SIDE),
                                         ("height_px", "高（像素）", 2, MAX_SIDE)):
        field = QSpinBox(objectName=name)
        field.setRange(minimum, maximum)
        form.addRow(title, field)
        fields[name] = field
    help_text = "不缩放、不修改原图。若需保留原采样间距，新物理尺寸 =（新点数 − 1）× 原步距。"
    summary = QLabel(help_text, objectName="reliefCropSummary")
    summary.setWordWrap(True)
    for field in fields.values():
        field.valueChanged.connect(lambda: summary.setText(help_text))
    layout.addWidget(summary)

    def save():
        target, _ = QFileDialog.getSaveFileName(dialog, "裁剪到新的 PNG 文件", str(window.workspace),
                                                "PNG (*.png)", options=QFileDialog.Option.DontConfirmOverwrite)
        if not target:
            return
        try:
            result = window.commands.relief_crop_png(path, target, **{k: f.value() for k, f in fields.items()})
        except WorkbenchError as exc:
            summary.setText(str(exc))
            return
        box = result["crop_pixels"]
        summary.setText(f"已裁剪：左列 {box['left']} / 顶行 {box['top']}，{box['width']}×{box['height']} 像素。\n"
                        f"{help_text}")

    button = QPushButton("导出裁剪 PNG")
    button.clicked.connect(save)
    layout.addWidget(button)
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.open()


def open_relief_batch(window) -> None:
    source, _ = QFileDialog.getOpenFileName(window, "打开灰度高度图", str(window.workspace), "PNG (*.png)")
    if not source:
        return
    widgets = window._command_form("灰度浮雕多高度等高线")
    if widgets is None:
        return
    dialog, layout, form = widgets
    fields = {}
    for key, caption, value in (("width_mm", "宽 X (mm)", "50"), ("height_mm", "高 Y (mm)", "50"),
                                ("z_min_mm", "黑色 Z (mm)", "0"), ("z_max_mm", "白色 Z (mm)", "3")):
        field = QLineEdit(value, objectName=key)
        form.addRow(caption, field)
        fields[key] = field
    heights = QLineEdit("0.5, 1.5, 2.5", objectName="levels_z_mm")
    heights.setMaxLength(512)
    form.addRow("等高面 Z (mm，逗号分隔)", heights)
    selector = QComboBox(objectName="reliefBatchLevel")
    selector.setEnabled(False)
    form.addRow("显示层", selector)
    preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="reliefBatchMap")
    summary = QLabel(f"按输入顺序预览，最多 {MAX_BATCH_LEVELS} 个不重复的高度。", objectName="reliefBatchSummary")
    summary.setWordWrap(True)
    layout.addWidget(preview)
    layout.addWidget(summary)
    rows = []

    def clear():
        rows.clear()
        selector.clear()
        selector.setEnabled(False)
        preview.clear()
        summary.setText("参数已修改，请重新计算。")

    def show(index):
        if not 0 <= index < len(rows):
            return
        layer = rows[index]
        preview.setPixmap(_level_plot(layer))
        paths = f"{layer['path_count']} 条路径" if layer["path_count"] else "无等高线"
        summary.setText(f"第 {index + 1}/{len(rows)} 层 · Z = {layer['level_z_mm']!r} mm · {paths}"
                        f" · {len(layer['junctions'])} 个分岔 · 共面三角形 {layer['coplanar_triangle_count']} 个。")

    def options():
        values = [float(part.strip()) for part in heights.text().replace("，", ",").split(",")]
        return {key: float(field.text()) for key, field in fields.items()} | {"levels_z_mm": values}

    def compute():
        clear()
        try:
            result = window.commands.relief_level_batch(source, **options())
        except (ValueError, WorkbenchError) as exc:
            summary.setText(str(exc) if isinstance(exc, WorkbenchError) else "请输入有效的数字和逗号。")
            return
        rows.extend(result["levels"])
        selector.addItems([f"Z = {layer['level_z_mm']!r} mm" for layer in rows])
        selector.setEnabled(True)

    def save_dxf():
        try:
            params = options()
            target, _ = QFileDialog.getSaveFileName(dialog, "导出到新的分层 DXF", str(window.workspace),
                                                    "DXF (*.dxf)", options=QFileDialog.Option.DontConfirmOverwrite)
            if not target:
                return
            result = window.commands.relief_export_batch_dxf(source, target, **params)
        except (ValueError, WorkbenchError) as exc:
            summary.setText(str(exc) if isinstance(exc, WorkbenchError) else "请输入有效的数字和逗号。")
            return
        lines = [f"Z = {row['level_z_mm']!r} mm → {row['layer'] or '无等高线'}" for row in result["levels"]]
        summary.setText("已导出二维 R12 DXF；请以毫米导入。\n" + "\n".join(lines))

    selector.currentIndexChanged.connect(show)
    for field in (*fields.values(), heights):
        field.textChanged.connect(clear)
    button = QPushButton("计算多高度")
    button.clicked.connect(compute)
    layout.addWidget(button)
    export = QPushButton("导出分层二维 DXF")
    export.clicked.connect(save_dxf)
    layout.addWidget(export)
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.open()
