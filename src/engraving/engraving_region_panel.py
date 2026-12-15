"""Small desktop entry for the existing strictly read-only region review."""

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton
from shiboken6 import isValid

from .document import WorkbenchError
from .geometry import positive_radius
from .relief_finishing_panel import _FormVisibility, _text

MENU_TITLE = "区域边界复核…"
_PREFIX = "engravingRegionReview"
_RELATIONS = {
    "strict_inside": "保留岛严格位于外框内，边界不接触。",
    "crosses_boundary": "保留岛与外框有边内交叉。",
    "boundary_contact": "保留岛与外框共点或共边。",
    "touching": "保留岛与外框相切。",
    "not_contained": "保留岛不完全位于外框内。",
    "outside": "保留岛完全外离，边界不接触。",
    "encloses_perimeter": "保留岛反包外框。",
    "coincident": "保留岛与外框重合。",
}
_REGION_DIAGNOSTICS = {
    "PERIMETER_NOT_NATIVE_CLOSED": "外框没有原生闭合；不会自动闭合。",
    "UNSUPPORTED_PERIMETER_GEOMETRY": "外框几何不在本次支持范围。",
    "ISLAND_NOT_NATIVE_CLOSED": "保留岛没有原生闭合；不会自动闭合。",
    "ISLAND_NOT_NATIVE_CIRCLE": "该保留岛形状或外框组合不在本次支持范围。",
    "DEGENERATE_PERIMETER": "外框有重复或退化顶点。",
    "ADJACENT_BACKTRACK": "外框相邻边回折。",
    "SELF_CONTACT_OR_CROSSING": "外框自交或自接触。",
    "ANALYTIC_RING_NOT_VERIFIED": "外框无法可靠核对。",
    "ISLAND_DEGENERATE_PERIMETER": "保留岛有重复或退化顶点。",
    "ISLAND_ADJACENT_BACKTRACK": "保留岛相邻边回折。",
    "ISLAND_SELF_CONTACT_OR_CROSSING": "保留岛自交或自接触。",
    "ISLAND_ANALYTIC_RING_NOT_VERIFIED": "保留岛无法可靠核对。",
}
_SHAPES = {
    "pocket_raster": "矩形外框与圆岛",
    "cutout_island_pocket": "缺口外框与圆岛",
    "slanted_island_pocket": "斜边凹外框与圆岛",
    "annular_pocket": "同心圆环",
    "eccentric_pocket": "偏心圆岛",
}
_TYPES = {"CIRCLE": "圆", "POLYLINE": "多段线", "LINE": "直线", "ARC": "圆弧", "BEZIERPATH": "贝塞尔线"}


def _picker(name, entries):
    box = QComboBox(objectName=_PREFIX + name)
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    box.setCompleter(None)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(18)
    for row in entries:
        box.addItem(f"{row['layer']} · {_TYPES.get(row['type'], row['type'])} · {row['id']}", row["id"])
    box.setCurrentIndex(-1)
    box.clearEditText()
    box.lineEdit().setPlaceholderText("请主动选择对象，或粘贴完整 ID")
    return box


def _chosen(box):
    text = box.currentText()
    index = box.currentIndex()
    return box.itemData(index) if index >= 0 and text == box.itemText(index) else text.strip()


def _button(name, text):
    item = QPushButton(text, objectName=_PREFIX + name)
    item.setAutoDefault(False)
    item.setDefault(False)
    return item


def _result_text(report):
    island, = report["islands"]
    detail = _RELATIONS.get(island["relation"])
    if detail is None:
        detail = " ".join(_REGION_DIAGNOSTICS.get(row["code"], row["code"]) for row in report["diagnostics"])
    status = {"verified": "已核对", "invalid": "核对未通过", "unsupported": "暂不可核对"}[report["status"]]
    if island.get("perimeter_edge_index") is not None and island.get("island_edge_index") is not None:
        detail += f"\n外框第 {island['perimeter_edge_index'] + 1} 边 · 保留岛第 {island['island_edge_index'] + 1} 边（原图顺序）"
    elif island["nearest_edge_index"] is not None:
        detail += f"\n最近的外框边：第 {island['nearest_edge_index'] + 1} 边（原图顺序）"
    return f"{status}：{detail}"


def _clearance_text(report):
    sign = {"less": "小于", "equal": "等于", "greater": "大于"}.get(report["gap_vs_cutter"])
    comparison = (f"间距{sign}声明刀径 {report['cutter_diameter_mm']} mm。"
                  if sign else "未声明刀径，未比较。")
    return (f"图纸最小边距：约 {report['minimum_gap_mm_approx']} mm\n"
            f"最近原边：外框第 {report['perimeter_edge_index'] + 1} 边 · "
            f"保留岛第 {report['island_edge_index'] + 1} 边（原图顺序）\n"
            f"{comparison}")


def open_engraving_region_review(window):
    widgets = window._command_form("区域边界复核（只读）")
    if widgets is None:
        return
    dialog, layout, form = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(575, 300)
    commands = window.commands
    guard = commands.guard()
    inventory = commands.list_entities(**guard, limit=100)
    outer = _picker("Outer", inventory["entities"])
    island = _picker("Island", inventory["entities"])
    for field, title in ((outer, "口袋外框"), (island, "保留岛")):
        form.addRow(title, field)
        field.setAccessibleName(title)
        form.labelForField(field).setBuddy(field)
    diameter = QLineEdit(objectName=_PREFIX + "Diameter")
    diameter.setPlaceholderText("留空仅测直边间距")
    diameter.setAccessibleName("比较刀径（mm，可选）")
    form.addRow(diameter.accessibleName(), diameter)
    form.labelForField(diameter).setBuddy(diameter)
    if inventory["next_offset"] is not None:
        layout.addWidget(_text(_PREFIX + "Inventory", "列表显示当前图纸前 100 个对象；可粘贴其它对象的完整 ID。"))
    layout.addWidget(_text(_PREFIX + "Scope", "仅核图纸拓扑与直边间距，不生成刀路、未验证可加工。不会补线或修改原图。"))
    result = _text(_PREFIX + "Result")
    candidate = _text(_PREFIX + "Candidate")
    clearance = _text(_PREFIX + "Clearance")
    for label in (result, candidate, clearance):
        layout.addWidget(label)
    buttons = QHBoxLayout()
    check = _button("Check", "核对边界")
    close = _button("Close", "关闭")
    buttons.addStretch()
    buttons.addWidget(check)
    buttons.addWidget(close)
    layout.addLayout(buttons)
    generation = 0
    running = False

    def current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.guard() == guard)

    def active():
        return (current() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def clear():
        nonlocal generation
        generation += 1
        for label in (result, candidate, clearance):
            if isValid(label):
                label.clear()

    def retire():
        clear()
        if isValid(check):
            check.setEnabled(False)

    def sync():
        if isValid(check) and isValid(outer) and isValid(island):
            a, b = _chosen(outer), _chosen(island)
            check.setEnabled(bool(a and b and a != b and not running and current()))

    def changed(*_):
        clear()
        sync()

    def run():
        nonlocal running
        if running or not active() or not check.isEnabled():
            return
        a, b = _chosen(outer), _chosen(island)
        if not a or not b or a == b:
            return
        diameter_text = diameter.text().strip()
        clear()
        expected = generation
        running = True
        sync()
        try:
            assignments = [{"entity_id": a, "role": "pocket"}, {"entity_id": b, "role": "island"}]
            intent = commands.preview_engraving_intent(assignments, **guard)
            if generation != expected or not active():
                return
            review = commands.inspect_engraving_region(assignments, intent["draft_hash"], a, [b], **guard)
            if generation != expected or not active():
                return
            island_review, = review["islands"]
            gap_text = ""
            # Only the existing native closed straight-ring branch exposes original island edge indices.
            if (review["status"] == "verified" and island_review["relation"] == "strict_inside"
                    and "island_edge_index" in island_review):
                try:
                    value = positive_radius(float(diameter_text)) if diameter_text else None
                except ValueError:
                    gap_text = "暂未测量：比较刀径须为有限正毫米数；可清空后仅测间距。"
                else:
                    try:
                        gap = commands.inspect_engraving_linear_island_clearance(
                            assignments, intent["draft_hash"], a, b, review["region_hash"], **guard,
                            cutter_diameter_mm=value,
                        )
                        gap_text = _clearance_text(gap)
                    except WorkbenchError as error:
                        gap_text = f"暂未测量：{error}"
            elif diameter_text:
                gap_text = "未比较刀径：仅支持复核通过的一对原生闭合直边环。"
            if generation != expected or not active():
                return
            result.setText(_result_text(review))
            shape = _SHAPES.get(review["s18_candidate_mode"])
            candidate.setText(f"S18 形状候选：{shape}。仍需另行复核工艺。" if shape else "S18 形状候选：无。")
            clearance.setText(gap_text)
        except WorkbenchError as error:
            if generation == expected and active():
                result.setText(f"暂不可核对：{error}")
        finally:
            running = False
            sync()

    dialog._repair_reset = retire
    dialog.preview_hidden.connect(clear)
    watcher = _FormVisibility(dialog, window, clear)
    dialog._engraving_region_review_visibility = watcher

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    for field in (outer, island):
        field.editTextChanged.connect(changed)
        field.currentIndexChanged.connect(changed)
    diameter.textChanged.connect(changed)
    check.clicked.connect(run)
    close.clicked.connect(dialog.reject)
    dialog.open()
    sync()
