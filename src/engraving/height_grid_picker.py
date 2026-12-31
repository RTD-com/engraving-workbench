"""Show which stored relief a desktop command is about to use."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QSizePolicy


def grid_caption(index, grid):
    return f"{index}. {grid['name']} · {grid['nx']} × {grid['ny']}"


def grid_evidence(grid):
    x, y = grid["origin_xy_mm"]
    dx, dy = grid["pitch_xy_mm"]
    lo, hi = grid["z_range_mm"]
    datum = grid["z_datum_mm"]
    basis = "来源未确认" if datum is None else f"{datum} mm"
    source = grid.get("design_origin") or {}
    evidence = ("未记录" if not source else
                "工程内创作" if source["kind"] == "authored" else f"导入快照 {source['import_id']}")
    return (f"网格 ID：{grid['id']} · 来源：{evidence}\n"
            f"图纸原点 ({x}, {y}) · 间距 ({dx}, {dy}) mm\n"
            f"原高度 {lo} 至 {hi} mm · 设计 Z 基准：{basis}")


def add_grid_picker(form, caption, picker, grids, *, id_only=True):
    """Preserve existing item data, prompt and order; evidence never supplies a parameter."""
    start = picker.count()
    for index, grid in enumerate(grids, 1):
        picker.addItem(grid_caption(index, grid), grid["id"] if id_only else grid)
        picker.setItemData(picker.count() - 1, grid_evidence(grid), Qt.ItemDataRole.ToolTipRole)
    form.addRow(caption, picker)
    picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    picker.setMinimumContentsLength(24)
    evidence = QLabel(objectName=picker.objectName() + "Evidence")
    evidence.setTextFormat(Qt.TextFormat.PlainText)
    evidence.setAccessibleName("已选网格原件信息")
    evidence.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
    evidence.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    evidence.setWordWrap(True)
    form.addRow(evidence)

    def display(index):
        text = grid_evidence(grids[index - start]) if start <= index < start + len(grids) else ""
        evidence.setText(text)
        picker.setToolTip(text)

    picker.currentIndexChanged.connect(display)
    display(picker.currentIndex())
