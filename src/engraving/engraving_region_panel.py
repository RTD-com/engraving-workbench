"""Small desktop entry for the existing strictly read-only region review."""

from json import dumps

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton
from shiboken6 import isValid

from .document import WorkbenchError
from .engraving_region import MAX_ISLANDS
from .geometry import positive_radius
from .pocket_convex_island import MODE as CONVEX_LINEAR_ISLAND
from .pocket_l_island import MODE as ORTHOGONAL_L_ISLAND
from .pocket_l_perimeter import MODE as ORTHOGONAL_L_PERIMETER, PAIR_MODE as ORTHOGONAL_L_PERIMETER_PAIR
from .pocket_rectangular_island import MODE as RECTANGULAR_ISLAND_MODE, PAIR_MODE as TWO_RECTANGULAR_ISLANDS
from .pocket_u_island import MODE as ORTHOGONAL_U_ISLAND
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
_PAIR_RELATIONS = {"separate": "相离", "touching": "相切", "overlap_or_nested": "重叠或套叠"}
_STATUS = {"verified": "已核对", "invalid": "核对未通过", "unsupported": "暂不可核对"}
_SHAPES = {
    CONVEX_LINEAR_ISLAND: "矩形外框与单个凸直边岛（仅限离线试算）",
    ORTHOGONAL_L_ISLAND: "矩形外框与单个正交 L 岛（仅限离线试算）",
    ORTHOGONAL_U_ISLAND: "矩形外框与单个正交 U 岛（仅限离线试算）",
    ORTHOGONAL_L_PERIMETER: "正交 L 外框与单个矩形岛（仅限离线试算）",
    ORTHOGONAL_L_PERIMETER_PAIR: "正交 L 外框与两个矩形岛（仅限离线试算）",
    "pocket_raster": "矩形外框与圆岛",
    "cutout_island_pocket": "缺口外框与圆岛",
    "slanted_island_pocket": "斜边凹外框与圆岛",
    "annular_pocket": "同心圆环",
    "eccentric_pocket": "偏心圆岛",
    RECTANGULAR_ISLAND_MODE: "矩形外框与矩形岛（仅限离线试算）",
    TWO_RECTANGULAR_ISLANDS: "矩形外框与两个矩形岛（仅限离线试算）",
}
_REGION_RECIPES = {
    RECTANGULAR_ISLAND_MODE: (1, "矩形岛离线配方…"),
    TWO_RECTANGULAR_ISLANDS: (2, "双矩形岛离线配方…"),
    CONVEX_LINEAR_ISLAND: (1, "凸直边岛离线配方…"),
    ORTHOGONAL_L_ISLAND: (1, "正交 L 岛离线配方…"),
    ORTHOGONAL_U_ISLAND: (1, "正交 U 岛离线配方…"),
    ORTHOGONAL_L_PERIMETER: (1, "正交 L 外框与矩形岛离线配方…"),
    ORTHOGONAL_L_PERIMETER_PAIR: (2, "正交 L 外框与双矩形岛离线配方…"),
}
_L_PERIMETER_MODES = (ORTHOGONAL_L_PERIMETER, ORTHOGONAL_L_PERIMETER_PAIR)
_BOUND_RECIPE_MODES = (*_L_PERIMETER_MODES, ORTHOGONAL_U_ISLAND)
_TYPES = {"CIRCLE": "圆", "POLYLINE": "多段线", "LINE": "直线", "ARC": "圆弧", "BEZIERPATH": "贝塞尔线"}


def _picker(name, entries, *, prefix=_PREFIX):
    box = QComboBox(objectName=prefix + name)
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    box.setCompleter(None)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(18)
    _fill_picker(box, entries)
    box.lineEdit().setPlaceholderText("请主动选择对象，或粘贴完整 ID")
    return box


def _fill_picker(box, entries):
    """Fill the literal-ID choices without adopting one as a selection."""
    for row in entries:
        layer, entity_id = (_id_text(row[key])[1:-1] for key in ("layer", "id"))
        box.addItem(f"{layer} · {_TYPES.get(row['type'], row['type'])} · {entity_id}", row["id"])
    box.setCurrentIndex(-1)
    box.clearEditText()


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
    status = _STATUS[report["status"]]
    if len(report["islands"]) > 1:
        return f"{status}：{len(report['islands'])} 个指定保留岛，参见外框与岛对明细。"
    island, = report["islands"]
    detail = _RELATIONS.get(island["relation"])
    if detail is None:
        detail = " ".join(_REGION_DIAGNOSTICS.get(row["code"], row["code"]) for row in report["diagnostics"])
    if island.get("perimeter_edge_index") is not None and island.get("island_edge_index") is not None:
        detail += f"\n外框第 {island['perimeter_edge_index'] + 1} 边 · 保留岛第 {island['island_edge_index'] + 1} 边（原图顺序）"
    elif island["nearest_edge_index"] is not None:
        detail += f"\n最近的外框边：第 {island['nearest_edge_index'] + 1} 边（原图顺序）"
    return f"{status}：{detail}"


def _id_text(entity_id):
    # Quote different IDs literally and escape line breaks/control marks so they cannot imitate report rows.
    quoted = dumps(entity_id, ensure_ascii=False)
    return "".join(ch if ch.isprintable() else
                   (f"\\u{ord(ch):04x}" if ord(ch) <= 0xffff else f"\\U{ord(ch):08x}") for ch in quoted)


def _multiple_details(report):
    ids = {row["entity_id"]: f"保留岛 {i} ID {_id_text(row['entity_id'])}"
           for i, row in enumerate(report["islands"], 1)}
    lines = [f"外框 ID {_id_text(report['perimeter']['entity_id'])}", "保留岛与外框"]
    for row in report["islands"]:
        relation = _RELATIONS.get(row["relation"], "未核对与外框的关系。")
        edge = row["nearest_edge_index"]
        rim_edge, island_edge = row.get("perimeter_edge_index"), row.get("island_edge_index")
        if rim_edge is not None and island_edge is not None:
            nearest = f"外框第 {rim_edge + 1} 边 · 保留岛第 {island_edge + 1} 边（原图顺序）。"
        else:
            nearest = f"最近的外框边：第 {edge + 1} 边（原图顺序）。" if edge is not None else ""
        lines.append(f"{ids[row['entity_id']]}：{relation}{nearest}")
    lines.append("岛对关系")
    for pair in report["pairs"]:
        a, b = pair["island_ids"]
        relation = _PAIR_RELATIONS.get(pair["relation"], "未核对")
        lines.append(f"{ids[a]} 与 {ids[b]}：{relation}。")
    if not report["pairs"]:
        lines.append("没有已核对的岛对；不推定岛之间相离。")
        for issue in report["diagnostics"]:
            targets = "、".join(_id_text(key) for key in issue["entity_ids"])
            reason = _REGION_DIAGNOSTICS.get(issue["code"], issue["code"])
            lines.append(f"{targets}：{reason}")
    return "\n".join(lines)


def _clearance_reader(commands, region):
    if len(region["islands"]) != 1 or region["status"] != "verified":
        return None
    island, = region["islands"]
    if island["relation"] != "strict_inside":
        return None
    # Route from the shared verified topology, never from picker captions or sketch geometry.
    if "island_edge_index" in island:
        return commands.inspect_engraving_linear_island_clearance
    if island["entity_type"] == "CIRCLE" and region["perimeter"]["entity_type"] in ("POLYLINE", "CIRCLE"):
        return commands.inspect_engraving_round_island_clearance
    return None


def _clearance_text(report):
    sign = {"less": "小于", "equal": "等于", "greater": "大于"}.get(report["gap_vs_cutter"])
    comparison = (f"间距{sign}声明刀径 {report['cutter_diameter_mm']} mm。"
                  if sign else "未声明刀径，未比较。")
    perimeter_edge = report["perimeter_edge_index"]
    if perimeter_edge is None:
        nearest = "圆形外框没有直边编号。"
    else:
        nearest = f"最近原边：外框第 {perimeter_edge + 1} 边"
        if (island_edge := report.get("island_edge_index")) is not None:
            nearest += f" · 保留岛第 {island_edge + 1} 边"
        nearest += "（原图顺序）"
    return (f"图纸最小边距：约 {report['minimum_gap_mm_approx']} mm\n"
            f"{nearest}\n{comparison}")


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
    islands = [_picker("Island", inventory["entities"])]

    def label_picker(field, title):
        field.setAccessibleName(title)
        form.labelForField(field).setBuddy(field)

    for field, title in ((outer, "口袋外框"), (islands[0], "保留岛")):
        form.addRow(title, field)
        label_picker(field, title)
    add = _button("AddIsland", "添加保留岛")
    remove = _button("RemoveIsland", "移除末项")
    island_buttons = QHBoxLayout()
    island_buttons.addWidget(add)
    island_buttons.addWidget(remove)
    island_buttons.addStretch()
    form.addRow(island_buttons)
    diameter = QLineEdit(objectName=_PREFIX + "Diameter")
    diameter.setPlaceholderText("留空仅测最小边距")
    diameter.setAccessibleName("比较刀径（mm，可选）")
    form.addRow(diameter.accessibleName(), diameter)
    form.labelForField(diameter).setBuddy(diameter)
    if inventory["next_offset"] is not None:
        layout.addWidget(_text(_PREFIX + "Inventory", "列表显示当前图纸前 100 个对象；可粘贴其它对象的完整 ID。"))
    hint = _text(_PREFIX + "SelectionHint")
    layout.addWidget(hint)
    layout.addWidget(_text(_PREFIX + "Scope", "仅核图纸拓扑与边界间距，不生成刀路、未验证可加工。不会补线或修改原图。"))
    result = _text(_PREFIX + "Result")
    candidate = _text(_PREFIX + "Candidate")
    clearance = _text(_PREFIX + "Clearance")
    for label in (result, candidate, clearance):
        layout.addWidget(label)
    details = QPlainTextEdit(objectName=_PREFIX + "PairDetails")
    details.setAccessibleName("外框与岛对明细")
    details.setReadOnly(True)
    details.setMinimumHeight(110)
    details.setMaximumHeight(170)
    details.hide()
    layout.addWidget(details)
    buttons = QHBoxLayout()
    check = _button("Check", "核对边界")
    recipe_button = _button("OpenRecipe", "矩形岛离线配方…")
    recipe_button.hide()
    close = _button("Close", "关闭")
    buttons.addStretch()
    buttons.addWidget(check)
    buttons.addWidget(recipe_button)
    buttons.addWidget(close)
    layout.addLayout(buttons)
    generation = 0
    running = False
    recipe_context = None

    def current():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.guard() == guard)

    def active():
        return (current() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    def clear():
        nonlocal generation, recipe_context
        generation += 1
        recipe_context = None
        if isValid(recipe_button):
            recipe_button.hide()
        for label in (result, candidate, clearance):
            if isValid(label):
                label.clear()
        if isValid(details):
            details.clear()
            details.hide()

    def retire():
        clear()
        for button in (check, add, remove):
            if isValid(button):
                button.setEnabled(False)

    def targets():
        return [_chosen(outer), *map(_chosen, islands)]

    def sync():
        if not isValid(dialog):
            return
        ids = targets()
        named = [key for key in ids if key]
        duplicate = len(set(named)) != len(named)
        available = current() and not running
        check.setEnabled(available and not duplicate and all(ids))
        add.setEnabled(available and len(islands) < MAX_ISLANDS)
        remove.setEnabled(available and len(islands) > 1)
        diameter.setEnabled(len(islands) == 1)
        hint.setText("外框与每个保留岛的 ID 都须不同。" if duplicate else
                     f"请逐项指定；多个保留岛限最多 {MAX_ISLANDS} 个原生圆，或矩形／正交 L 外框内两个原生矩形。")

    def changed(*_):
        clear()
        sync()

    def connect_picker(field):
        field.editTextChanged.connect(changed)
        field.currentIndexChanged.connect(changed)

    def add_island():
        if not active() or running or len(islands) >= MAX_ISLANDS:
            return
        number = len(islands) + 1
        field = _picker(f"Island{number}", inventory["entities"])
        title = f"保留岛 {number}"
        form.insertRow(number, title, field)
        label_picker(field, title)
        islands.append(field)
        connect_picker(field)
        changed()
        field.lineEdit().setFocus()

    def remove_island():
        if not active() or running or len(islands) <= 1:
            return
        form.removeRow(islands.pop())
        changed()

    def run():
        nonlocal running, recipe_context
        if running or not active() or not check.isEnabled():
            return
        ids = targets()
        if not all(ids) or len(set(ids)) != len(ids):
            return
        a, *island_ids = ids
        diameter_text = diameter.text().strip()
        clear()
        expected = generation
        running = True
        sync()
        try:
            assignments = [{"entity_id": a, "role": "pocket"}]
            assignments += [{"entity_id": key, "role": "island"} for key in island_ids]
            intent = commands.preview_engraving_intent(assignments, **guard)
            if generation != expected or not active():
                return
            review = commands.inspect_engraving_region(assignments, intent["draft_hash"], a, island_ids, **guard)
            if generation != expected or not active():
                return
            gap_text = ""
            if reader := _clearance_reader(commands, review):
                try:
                    value = positive_radius(float(diameter_text)) if diameter_text else None
                except ValueError:
                    gap_text = "暂未测量：比较刀径须为有限正毫米数；可清空后仅测间距。"
                else:
                    try:
                        gap = reader(
                            assignments, intent["draft_hash"], a, island_ids[0], review["region_hash"], **guard,
                            cutter_diameter_mm=value,
                        )
                        gap_text = _clearance_text(gap)
                    except WorkbenchError as error:
                        gap_text = f"暂未测量：{error}"
            elif diameter_text:
                gap_text = "未比较刀径：须为支持测距且复核通过的单个保留岛。"
            if generation != expected or not active():
                return
            mode = review["s18_candidate_mode"]
            if mode in _BOUND_RECIPE_MODES and (
                review["topology_valid"] is not True or review["perimeter"]["entity_id"] != a
                or [row["entity_id"] for row in review["islands"]] != island_ids
                or any(row["relation"] != "strict_inside" for row in review["islands"])
                or review["draft_hash"] != intent["draft_hash"] or review["document_id"] != guard["document_id"]
                or review["revision"] != guard["expected_revision"]
                or (mode == ORTHOGONAL_U_ISLAND and len(island_ids) != 1)
            ):
                raise WorkbenchError("STALE_ENGRAVING_REGION", "区域复核不属于当前明确指定的原外框和保留岛。")
            if mode == ORTHOGONAL_L_PERIMETER_PAIR and review["pairs"] != [
                {"island_ids": island_ids, "relation": "separate"},
            ]:
                raise WorkbenchError("STALE_ENGRAVING_REGION", "未取得当前两原矩形岛按指定顺序核对的相离结果。")
            result.setText(_result_text(review))
            shape = _SHAPES.get(mode)
            candidate.setText(f"S18 形状候选：{shape}。仍需另行复核工艺。" if shape else "S18 形状候选：无。")
            clearance.setText(gap_text)
            entry = _REGION_RECIPES.get(mode)
            if review["status"] == "verified" and entry is not None and len(island_ids) == entry[0]:
                recipe_context = mode, dict(assignments=assignments, draft_hash=intent["draft_hash"], pocket_id=a,
                                            island_ids=island_ids, region_hash=review["region_hash"], **guard)
                recipe_button.setText(entry[1])
                recipe_button.show()
            if len(island_ids) > 1:
                details.setPlainText(_multiple_details(review))
                details.show()
        except WorkbenchError as error:
            if generation == expected and active():
                result.setText(f"暂不可核对：{error}")
        finally:
            running = False
            sync()

    def open_recipe():
        if running or not active() or recipe_context is None:
            return
        mode, context = recipe_context
        if mode in _BOUND_RECIPE_MODES and targets() != [context["pocket_id"], *context["island_ids"]]:
            clear()
            sync()
            return
        from .rectangular_island_recipe_panel import open_recipe_panel
        rim_name = "正交 L 外框" if mode in _L_PERIMETER_MODES else "外框"
        island_name = "矩形保留岛" if mode in _L_PERIMETER_MODES else "保留岛"
        if mode == ORTHOGONAL_U_ISLAND:
            rim_name, island_name = "矩形外框", "正交 U 保留岛"
        labels = [f"{rim_name} ID {_id_text(context['pocket_id'])}"]
        for index, island_id in enumerate(context["island_ids"], 1):
            suffix = f" {index}" if mode in (TWO_RECTANGULAR_ISLANDS, ORTHOGONAL_L_PERIMETER_PAIR) else ""
            labels.append(f"{island_name}{suffix} ID {_id_text(island_id)}")
        open_recipe_panel(window, context, "\n".join(labels), mode=mode)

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
    for field in (outer, islands[0]):
        connect_picker(field)
    add.clicked.connect(add_island)
    remove.clicked.connect(remove_island)
    diameter.textChanged.connect(changed)
    check.clicked.connect(run)
    recipe_button.clicked.connect(open_recipe)
    close.clicked.connect(dialog.reject)
    dialog.open()
    sync()
