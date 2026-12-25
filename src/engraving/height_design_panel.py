"""Desktop entry points for design-only height edits and views."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QSpinBox

from .document import WorkbenchError
from .height_grid_picker import add_grid_picker
from .relief_panel import _section_plot

GRAY_TITLE = "从灰度 PNG 新建高度网格…"
EDIT_TITLE = "编辑浮雕高度网格…"
VIEW_TITLE = "查看浮雕线框与截面…"


def open_gray_grid(window):
    guard = window.commands.guard()
    path, _ = QFileDialog.getOpenFileName(window, "选择灰度高度图", str(window.workspace), "PNG (*.png)")
    if not path or window.commands.guard() != guard:
        return
    widget = window._command_form("从灰度 PNG 新建高度网格")
    if widget is None:
        return
    dialog, layout, form = widget
    captions = ("原点 X (mm)", "原点 Y (mm)", "宽 (mm)", "高 (mm)", "黑色 Z (mm)", "白色 Z (mm)")
    entries = [QLineEdit() for _ in captions]
    for title, edit in zip(captions, entries, strict=True):
        form.addRow(title, edit)

    def commit():
        x, y, width, height, low, high = (float(edit.text()) for edit in entries)
        grid = window.commands.import_gray_height_grid(
            path, width, height, low, high, [x, y], **guard)["height_grid"]
        return {"notice": f"已追加 {grid['nx']} × {grid['ny']} 高度网格。"}

    window._command_buttons(dialog, layout, commit, guard=guard)
    dialog.open()


def _grid_form(window, title, *, explicit_picker_name=None):
    guard = window.commands.guard()
    grids = window.commands.list_height_grids(guard["document_id"])["height_grids"]
    if not grids:
        window.status.setText("请先追加浮雕或从灰度图创建高度网格。")
        return None
    widget = window._command_form(title)
    if widget is None:
        return None
    dialog, layout, form = widget
    picker = QComboBox(objectName=explicit_picker_name or "heightGridPick")
    add_grid_picker(form, "高度网格", picker, grids, id_only=False)
    if explicit_picker_name is not None:
        picker.setPlaceholderText("请明确选择一个已在工程内的网格")
        picker.setCurrentIndex(-1)
    return guard, dialog, layout, form, picker


def open_grid_edit(window):
    setup = _grid_form(window, "编辑浮雕高度网格")
    if setup is None:
        return
    guard, dialog, layout, form, picker = setup
    kind = QComboBox(objectName="heightGridOperation")
    kind.addItem("局部增减", "add")
    kind.addItem("平滑（原值 3×3 邻域）", "smooth")
    form.addRow("操作", kind)
    coords = [QSpinBox(objectName=f"heightGridCell{i}") for i in range(4)]
    for label, control in zip(("起始列", "起始行", "结束列（不含）", "结束行（不含）"), coords, strict=True):
        form.addRow(label, control)
    amount = QLineEdit("1", objectName="heightGridAmount")
    form.addRow("增减 (mm) 或平滑强度", amount)
    mask = QLineEdit(objectName="heightGridMask")
    mask.setReadOnly(True)
    choose, clear = QPushButton("选择灰度掩膜"), QPushButton("清除掩膜")
    mask_buttons = QHBoxLayout()
    mask_buttons.addWidget(choose)
    mask_buttons.addWidget(clear)
    form.addRow("掩膜", mask)
    form.addRow(mask_buttons)
    vector = QComboBox(objectName="heightGridVectorMask")
    vector.addItem("不使用矢量掩膜", None)
    selection = window.commands.document.selection
    if len(selection) == 1:
        vector.addItem("使用选中对象 · " + selection[0], selection[0])
    else:
        vector.setToolTip("先选中一个圆或闭合直边多段线，再打开编辑。")
    form.addRow("矢量掩膜", vector)
    message = QLabel("", objectName="heightGridEditResult")
    message.setWordWrap(True)
    layout.addWidget(message)
    buttons = QHBoxLayout()
    preview, commit, cancel = QPushButton("预览修改"), QPushButton("应用修改"), QPushButton("取消")
    for button in (preview, commit, cancel):
        button.setAutoDefault(False)
        buttons.addWidget(button)
    layout.addLayout(buttons)
    plan = None

    def invalidate(*_):
        nonlocal plan
        plan = None
        commit.setEnabled(False)
        message.clear()

    def fit_region():
        current = picker.currentData()
        for control, maximum, initial in zip(coords, (current["nx"], current["ny"]) * 2,
                                             (0, 0, current["nx"], current["ny"]), strict=True):
            control.setRange(0, maximum)
            control.setValue(initial)
        invalidate()

    def choose_mask():
        path, _ = QFileDialog.getOpenFileName(dialog, "选择与选区同尺寸的灰度掩膜",
                                               str(window.workspace), "PNG (*.png)")
        if path and window._form_is_current(dialog):
            vector.setCurrentIndex(0)
            mask.setText(path)

    def execute(only_preview):
        nonlocal plan
        if not window._form_is_current(dialog) or (not only_preview and plan is None):
            return
        try:
            op = kind.currentData()
            params = {"amount_mm" if op == "add" else "strength": float(amount.text())}
            result = window.commands.edit_height_grid(picker.currentData()["id"], [v.value() for v in coords],
                op, mask_path=mask.text() or None, mask_entity_id=vector.currentData(),
                preview=only_preview, plan_hash=None if only_preview else plan,
                **guard, **params)
        except (ValueError, WorkbenchError, OverflowError) as error:
            invalidate()
            message.setText(str(error))
            return
        if only_preview:
            plan = result["plan_hash"]
            n = result["changed_cells"]
            low, high = result["z_after_mm"]
            message.setText(f"{n} 个采样将改变 · 新高度范围 {low:g} 至 {high:g} mm")
            commit.setEnabled(n > 0)
        else:
            window.status.setText(f"已更新 {result['changed_cells']} 个浮雕采样，可撤销。")
            if window._operation_form is dialog:
                dialog.accept()

    picker.currentIndexChanged.connect(fit_region)
    kind.currentIndexChanged.connect(invalidate)
    amount.textChanged.connect(invalidate)
    mask.textChanged.connect(invalidate)
    for control in coords:
        control.valueChanged.connect(invalidate)
    choose.clicked.connect(choose_mask)
    vector.currentIndexChanged.connect(invalidate)
    vector.currentIndexChanged.connect(lambda index: mask.clear() if index else None)
    clear.clicked.connect(mask.clear)
    clear.clicked.connect(lambda: vector.setCurrentIndex(0))
    preview.clicked.connect(lambda: execute(True))
    commit.clicked.connect(lambda: execute(False))
    cancel.clicked.connect(dialog.reject)
    fit_region()
    dialog.open()


def _wire_pixmap(data):
    image = QPixmap(360, 205)
    image.fill(QColor("#f4f7fa"))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#32648d"), .85))
        rows = data["projected_rows"]
        for line in (*rows, *zip(*rows, strict=True)):
            points = [QPointF(180 + x * 115, 102 - y * 115) for x, y in line]
            if len(points) == 1:
                painter.drawPoint(points[0])
                continue
            path = QPainterPath(points[0])
            for point in points[1:]:
                path.lineTo(point)
            painter.drawPath(path)
    finally:
        painter.end()
    return image


def open_grid_view(window):
    setup = _grid_form(window, "浮雕线框与截面（仅审图）")
    if setup is None:
        return
    guard, dialog, layout, form, picker = setup
    yaw, pitch = QSlider(Qt.Orientation.Horizontal), QSlider(Qt.Orientation.Horizontal)
    yaw.setObjectName("heightGridYaw")
    pitch.setObjectName("heightGridPitch")
    yaw.setRange(-180, 180)
    pitch.setRange(-90, 90)
    yaw.setValue(-35)
    pitch.setValue(35)
    form.addRow("方位角", yaw)
    form.addRow("俯仰角", pitch)
    axis = QComboBox(objectName="heightGridSectionAxis")
    axis.addItems(["横向中心截面", "纵向中心截面"])
    form.addRow("截面", axis)
    mesh, section = QLabel(objectName="heightGridWireframe"), QLabel(objectName="heightGridSection")
    layout.addWidget(mesh)
    layout.addWidget(section)
    close = QPushButton("关闭")
    close.clicked.connect(dialog.reject)
    layout.addWidget(close)

    def render(*_):
        if not window._form_is_current(dialog):
            return
        grid = picker.currentData()
        doc_id = guard["document_id"]
        mesh.setPixmap(_wire_pixmap(window.commands.view_height_grid(
            grid["id"], doc_id, yaw.value(), pitch.value())))
        section.clear()
        if min(grid["nx"], grid["ny"]) < 2:
            section.setText("至少两行两列才显示中心截面。")
            return
        x0, y0 = grid["origin_xy_mm"]
        x1, y1 = grid["last_xy_mm"]
        x, y = x0 / 2 + x1 / 2, y0 / 2 + y1 / 2
        endpoints = ([x0, y], [x1, y]) if axis.currentIndex() == 0 else ([x, y0], [x, y1])
        try:
            cut = window.commands.height_grid_section(grid["id"], doc_id, *endpoints)
        except WorkbenchError as error:
            section.setText(str(error))
        else:
            section.setPixmap(_section_plot(cut))

    yaw.valueChanged.connect(render)
    pitch.valueChanged.connect(render)
    picker.currentIndexChanged.connect(render)
    axis.currentIndexChanged.connect(render)
    render()
    dialog.open()
