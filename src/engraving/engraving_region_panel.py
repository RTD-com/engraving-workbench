"""Small desktop entry for the existing strictly read-only region review."""

from fractions import Fraction
from html import escape
from json import dumps

from PySide6.QtCore import QSignalBlocker

from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .cam import canonical_digest
from .document import WorkbenchError
from .engraving_region import MAX_ISLANDS
from .geometry import positive_radius
from .pocket_channel_review import SCOPE as CHANNEL_SCOPE
from .pocket_convex_island import MODE as CONVEX_LINEAR_ISLAND
from .pocket_l_island import MODE as ORTHOGONAL_L_ISLAND
from .pocket_l_perimeter import MODE as ORTHOGONAL_L_PERIMETER, PAIR_MODE as ORTHOGONAL_L_PERIMETER_PAIR
from .pocket_mixed_islands import MODE as MIXED_ISLANDS
from .pocket_rectangular_island import MODE as RECTANGULAR_ISLAND_MODE, PAIR_MODE as TWO_RECTANGULAR_ISLANDS
from .pocket_slanted_islands import MODE as SLANTED_ROUND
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
    MIXED_ISLANDS: "矩形外框与一个矩形岛、一个正交 L 岛（仅限离线试算）",
}
_REGION_RECIPES = {
    SLANTED_ROUND: (1, "单圆岛多区间：单道复核…"),
    RECTANGULAR_ISLAND_MODE: (1, "矩形岛离线配方…"),
    TWO_RECTANGULAR_ISLANDS: (2, "双矩形岛离线配方…"),
    CONVEX_LINEAR_ISLAND: (1, "凸直边岛离线配方…"),
    ORTHOGONAL_L_ISLAND: (1, "正交 L 岛离线配方…"),
    ORTHOGONAL_U_ISLAND: (1, "正交 U 岛离线配方…"),
    ORTHOGONAL_L_PERIMETER: (1, "正交 L 外框与矩形岛离线配方…"),
    ORTHOGONAL_L_PERIMETER_PAIR: (2, "正交 L 外框与双矩形岛离线配方…"),
    MIXED_ISLANDS: (2, "矩形与正交 L 混合岛离线配方…"),
}
_L_PERIMETER_MODES = (ORTHOGONAL_L_PERIMETER, ORTHOGONAL_L_PERIMETER_PAIR)
_BOUND_RECIPE_MODES = (*_L_PERIMETER_MODES, ORTHOGONAL_U_ISLAND, MIXED_ISLANDS)
_MIXED_ROLE_NAMES = {"rectangle": "矩形保留岛", "orthogonal_l": "正交 L 保留岛"}
_TYPES = {"ELLIPSE": "解析椭圆", "POINT": "设计点", "CIRCLE": "圆", "POLYLINE": "多段线", "LINE": "直线", "ARC": "圆弧", "BEZIERPATH": "贝塞尔线", "CURVECHAIN": "原生多义曲线"}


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


def _multiple_details(report, mixed_roles=None):
    ids = {}
    for i, row in enumerate(report["islands"], 1):
        entity_id = row["entity_id"]
        name = _MIXED_ROLE_NAMES[mixed_roles[entity_id]] if mixed_roles is not None else "保留岛"
        ids[entity_id] = f"{name} {i} ID {_id_text(entity_id)}"
    rim_name = "矩形外框" if mixed_roles is not None else "外框"
    lines = [f"{rim_name} ID {_id_text(report['perimeter']['entity_id'])}", "保留岛与外框"]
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


def _reviewed_mixed_roles(commands, document_id, island_ids):
    # The core already proved this candidate is a native rectangle and native
    # orthogonal L. Original vertex counts distinguish the two confirmed
    # shapes for display; this is not a geometry or role inference engine.
    roles = {}
    for key in island_ids:
        item = commands.get_entity(document_id, key)
        if item.get("id") == key and item.get("type") == "POLYLINE" and item.get("closed") is True:
            vertices = item.get("vertices")
            kind = {4: "rectangle", 6: "orthogonal_l"}.get(len(vertices)) if type(vertices) is list else None
            if kind is not None:
                roles[key] = kind
    if list(roles) != island_ids or set(roles.values()) != set(_MIXED_ROLE_NAMES):
        raise WorkbenchError("STALE_ENGRAVING_REGION", "无法对应当前明确的原矩形岛与原正交 L 岛。")
    return roles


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


_CHANNEL_STATES = {
    "locally_closed": "局部无严格刀具余量",
    "candidate": "候选：只证一个中心",
    "unknown": "未知",
}
_CHANNEL_REASONS = {
    "positive_width_at_most_declared_diameter": "原图有正宽，但两侧真边之间没有严格大于刀具半径的中心。",
    "single_center_strictly_clear": "只核实一个静态中心；不证明可驶入、可穿过或整带可加工。",
    "frame_coordinate_order_lost": "工件平移或回映有坐标合并，未判定可通过或封闭。",
    "represented_width_crosses_diameter_threshold": "不同坐标表示跨过刀径阈值，未判定可通过或封闭。",
    "midpoint_clearance_not_proven": "未证实单个中心对全部原有限边的严格净距。",
}


def _fraction(value):
    return Fraction(int(value["numerator"]), int(value["denominator"]))


class _OrthogonalChannelPanel(QWidget):
    """A transient table/foreground view of the exact existing Commands report."""

    def __init__(self, window, active, targets):
        super().__init__(objectName=_PREFIX + "ChannelPanel")
        self.window, self.active, self.targets = window, active, targets
        self.owner = object()
        self.context = self.drawing = self.report = None
        self.marks = ()
        self.generation = 0
        self.running = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        fields = QGridLayout()
        layout.addLayout(fields)
        self.units = QComboBox(objectName=_PREFIX + "ChannelUnits")
        self.units.addItem("请选择", None)
        self.units.addItem("毫米 (mm)", "mm")
        self.axis = QComboBox(objectName=_PREFIX + "ChannelAxis")
        self.axis.addItem("请选择", None)
        self.axis.addItem("X（两壁沿 Y）", "x")
        self.axis.addItem("Y（两壁沿 X）", "y")
        self.frame, self.x, self.y, self.diameter = [
            QLineEdit(objectName=_PREFIX + "Channel" + name) for name in ("Frame", "OriginX", "OriginY", "Diameter")
        ]
        self.edits = (self.frame, self.x, self.y, self.diameter)
        inputs = (("单位", self.units), ("宽度轴", self.axis), ("工件坐标 ID", self.frame),
                  ("诊断刀径 (mm)", self.diameter), ("图纸原点 X (mm)", self.x), ("图纸原点 Y (mm)", self.y))
        for i, (name, widget) in enumerate(inputs):
            row, col = divmod(i, 2)
            label = QLabel(name)
            label.setBuddy(widget)
            fields.addWidget(label, row, 2 * col)
            fields.addWidget(widget, row, 2 * col + 1)
            widget.setAccessibleName(name)
        fields.setColumnStretch(1, 1)
        fields.setColumnStretch(3, 1)
        self.run_button = _button("RunChannels", "核查局部窄带")
        fields.addWidget(self.run_button, 3, 0, 1, 4)
        self.status = _text(_PREFIX + "ChannelStatus")
        self.rows = QTableWidget(objectName=_PREFIX + "ChannelRows")
        self.rows.setColumnCount(3)
        self.rows.setHorizontalHeaderLabels(("条带与状态", "原图正交宽度", "两侧原墙（边号从 1 起）"))
        self.rows.verticalHeader().hide()
        self.rows.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rows.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rows.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.setMinimumHeight(126)
        self.rows.setMaximumHeight(190)
        self.detail = _text(_PREFIX + "ChannelDetail")
        layout.addWidget(_text(_PREFIX + "ChannelScope", "仅核原正交直边的局部；未判定整区可达、去料或可实切。"
                               "点一条结果只高亮原边与条带，不改变选区或取景。"))
        for widget in (self.status, self.rows, self.detail):
            layout.addWidget(widget)
        self.rows.hide()
        self.hide()
        for widget in self.edits:
            widget.textChanged.connect(self.changed)
        for widget in (self.units, self.axis):
            widget.currentIndexChanged.connect(self.changed)
        self.rows.currentCellChanged.connect(self.locate)
        self.run_button.clicked.connect(self.run)

    def _current(self):
        context = self.context
        return (context is not None and isValid(self.window) and self.isVisible() and self.active()
                and context is self.context and self.drawing is self.window.commands.document.drawing
                and self.targets() == [context["pocket_id"], *context["island_ids"]])

    def sync(self):
        if isValid(self):
            self.run_button.setEnabled(not self.running and self._current() and self.units.currentData() is not None
                                       and self.axis.currentData() is not None and all(w.text().strip() for w in self.edits))

    def clear(self):
        self.generation += 1
        self.report, self.marks = None, ()
        if isValid(self.window.canvas):
            self.window.canvas.clear_orthogonal_channel_mark(self.owner)
        if isValid(self.rows):
            with QSignalBlocker(self.rows):
                self.rows.setRowCount(0)
            self.rows.hide()
            self.status.clear()
            self.detail.clear()

    def unbind(self):
        self.context = self.drawing = None
        self.clear()
        self.hide()
        for widget in (self.units, self.axis, *self.edits):
            with QSignalBlocker(widget):
                widget.clear() if isinstance(widget, QLineEdit) else widget.setCurrentIndex(0)
        self.run_button.setEnabled(False)

    def bind(self, context):
        self.context = context
        self.drawing = self.window.commands.document.drawing

    def toggle(self):
        if self.isVisible():
            self.hide()
        elif self.context is not None and self.active():
            self.show()
            self.sync()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.clear()
        self.run_button.setEnabled(False)

    def changed(self):
        self.clear()
        self.sync()

    def _read_marks(self, report, context):
        allowed = (context["pocket_id"], *context["island_ids"])
        vertices = {}
        for entity_id in allowed:
            shape = self.window.commands.get_entity(context["document_id"], entity_id)
            if shape["id"] != entity_id or shape["type"] != "POLYLINE" or shape["closed"] is not True:
                raise WorkbenchError("STALE_ENGRAVING_REGION", "当前原墙不是同一闭合直边边界。")
            vertices[entity_id] = shape["vertices"]
        marks = []
        for row in report["bands"]:
            walls = []
            for wall in row["walls"]:
                points = vertices[wall["entity_id"]]
                index = wall["edge_index"]
                if not 0 <= index < len(points) or points[index][2]:
                    raise WorkbenchError("STALE_ENGRAVING_REGION", "报告的原有限边已不能定位。")
                walls.append((tuple(points[index][:2]), tuple(points[(index+1) % len(points)][:2])))
            box = tuple(float(_fraction(v)) for v in row["open_bounds_xy_mm"]["drawing"])
            witness = row["nominal_center_witness"]
            center = (tuple(float(_fraction(v)) for v in witness["drawing_roundtrip_xy_mm"])
                      if witness is not None and row["status"] == "candidate" else None)
            marks.append((row["status"], box, tuple(walls), center))
        return tuple(marks)

    @staticmethod
    def wall_text(row):
        return "；".join(f"第 {wall['edge_index'] + 1} 边 ID {_id_text(wall['entity_id'])}" for wall in row["walls"])

    def _present(self, report, marks):
        self.report, self.marks = report, marks
        totals = "，".join(f"{label} {report['counts'].get(code, 0)}" for code, label in _CHANNEL_STATES.items())
        self.status.setText(f"{report['band_count']} 个开条带：{totals}。")
        with QSignalBlocker(self.rows):
            self.rows.setRowCount(len(marks))
            for i, row in enumerate(report["bands"]):
                width = _fraction(row["width_mm"]["drawing"])
                texts = (f"{i + 1} · {_CHANNEL_STATES[row['status']]}", f"约 {float(width):.12g} mm", self.wall_text(row))
                for j, value in enumerate(texts):
                    cell = QTableWidgetItem(value)
                    tooltip = (f"原图准确值 {width} mm" if j == 1 else
                               _CHANNEL_REASONS[row["reason"]] if j == 0 else value)
                    cell.setToolTip(f"<qt>{escape(tooltip)}</qt>")
                    self.rows.setItem(i, j, cell)
            self.rows.setCurrentCell(-1, -1)
        self.rows.show()

    def run(self):
        if self.running or not self._current() or not self.run_button.isEnabled():
            return
        self.clear()
        stamp = self.generation
        try:
            config = {"units": self.units.currentData(), "width_axis": self.axis.currentData(),
                      "frame_id": self.frame.text(), "origin_drawing_xy_mm": [float(self.x.text()), float(self.y.text())],
                      "cutter_diameter_mm": float(self.diameter.text())}
        except (ValueError, OverflowError):
            self.status.setText("原点和刀径须明确填写有限毫米数；小数使用点号。")
            return
        context = self.context
        self.running = True
        self.sync()
        try:
            report = self.window.commands.inspect_engraving_orthogonal_channels(**context, **config)
            if self.generation != stamp or not self._current():
                return
            keys = ("document_id", "draft_hash", "region_hash", "pocket_id", "island_ids")
            if (report["scope"] != CHANNEL_SCOPE or report["revision"] != context["expected_revision"]
                    or any(report[k] != context[k] for k in keys) or any(report[k] != v for k, v in config.items())):
                raise WorkbenchError("STALE_ENGRAVING_REGION", "窄带报告不属于当前明确复核的原区、坐标与刀径。")
            marks = self._read_marks(report, context)
            if self.generation == stamp and self._current():
                self._present(report, marks)
        except (WorkbenchError, KeyError, ValueError, TypeError, IndexError, OverflowError, ZeroDivisionError) as error:
            if self.generation == stamp and self._current():
                self.status.setText(f"未诊断：{error}" if isinstance(error, WorkbenchError)
                                    else "未诊断：不能定位已核结果的原边和条带。")
        finally:
            self.running = False
            self.sync()

    def locate(self, selected, *_):
        self.window.canvas.clear_orthogonal_channel_mark(self.owner)
        self.detail.clear()
        if self._current() and self.report is not None and 0 <= selected < len(self.marks):
            row = self.report["bands"][selected]
            self.detail.setText(f"{self.wall_text(row)}\n{_CHANNEL_REASONS[row['reason']]}")
            self.window.canvas.set_orthogonal_channel_mark(self.owner, self.marks[selected])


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
    channel_button = _button("OpenChannels", "正交窄带诊断…")
    channel_button.hide()
    close = _button("Close", "关闭")
    buttons.addStretch()
    buttons.addWidget(check)
    buttons.addWidget(recipe_button)
    buttons.addWidget(channel_button)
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
        if isValid(channel_button):
            channel_button.hide()
        if isValid(channels):
            channels.unbind()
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

    channels = _OrthogonalChannelPanel(window, active, targets)
    layout.insertWidget(layout.count() - 1, channels)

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
                     f"请逐项指定；支持最多 {MAX_ISLANDS} 个原生圆，还可核矩形／L 外框内双矩形岛，"
                     "或矩形外框内一矩形与一正交 L 岛。")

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
            exact_targets = (review["topology_valid"] is True and review["perimeter"]["entity_id"] == a
                             and [row["entity_id"] for row in review["islands"]] == island_ids
                             and all(row["relation"] == "strict_inside" for row in review["islands"])
                             and review["draft_hash"] == intent["draft_hash"] and review["document_id"] == guard["document_id"]
                             and review["revision"] == guard["expected_revision"])
            if mode in _BOUND_RECIPE_MODES and (not exact_targets or (mode == ORTHOGONAL_U_ISLAND and len(island_ids) != 1)):
                raise WorkbenchError("STALE_ENGRAVING_REGION", "区域复核不属于当前明确指定的原外框和保留岛。")
            if mode in (ORTHOGONAL_L_PERIMETER_PAIR, MIXED_ISLANDS) and review["pairs"] != [
                {"island_ids": island_ids, "relation": "separate"},
            ]:
                raise WorkbenchError("STALE_ENGRAVING_REGION", "未取得当前两原保留岛按指定顺序核对的相离结果。")
            mixed_roles = None
            if mode == MIXED_ISLANDS:
                if (review.get("scope") != "offline_engraving_region_review" or review.get("status") != "verified"
                        or review.get("region_hash") != canonical_digest(
                            {key: value for key, value in review.items() if key != "region_hash"})):
                    raise WorkbenchError("STALE_ENGRAVING_REGION", "混合岛复核摘要不属于当前已核原边界。")
                mixed_roles = _reviewed_mixed_roles(commands, guard["document_id"], island_ids)
                if generation != expected or not active():
                    return
            result.setText(_result_text(review))
            shape = _SHAPES.get(mode)
            candidate.setText(f"S18 形状候选：{shape}。仍需另行复核工艺。" if shape else "S18 形状候选：无。")
            clearance.setText(gap_text)
            context = dict(assignments=assignments, draft_hash=intent["draft_hash"], pocket_id=a, island_ids=island_ids,
                           region_hash=review["region_hash"], **guard)
            if (mode != MIXED_ISLANDS and exact_targets and 1 <= len(island_ids) <= 2
                    and review["perimeter"]["entity_type"] == "POLYLINE"
                    and all(row["entity_type"] == "POLYLINE" for row in review["islands"])):
                channels.bind(context)
                channel_button.show()
            entry = _REGION_RECIPES.get(mode)
            if mode == SLANTED_ROUND and (
                not exact_targets or review.get("scope") != "offline_engraving_region_review"
                or review["perimeter"]["entity_type"] != "POLYLINE" or not review["perimeter"]["source_closed"]
                or len(island_ids) != 1 or review["islands"][0]["entity_type"] != "CIRCLE"
                or review["region_hash"] != canonical_digest({k: v for k, v in review.items() if k != "region_hash"})
            ):
                entry = None
            if review["status"] == "verified" and entry is not None and len(island_ids) == entry[0]:
                recipe_context = mode, context, mixed_roles
                recipe_button.setText(entry[1])
                recipe_button.show()
            if len(island_ids) > 1:
                details.setPlainText(_multiple_details(review, mixed_roles))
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
        mode, context, mixed_roles = recipe_context
        check_targets = mode in _BOUND_RECIPE_MODES or mode == SLANTED_ROUND
        if check_targets and targets() != [context["pocket_id"], *context["island_ids"]]:
            clear()
            sync()
            return
        if mode == SLANTED_ROUND:
            from .single_polyline_circle_review import open_multispan_review
            open_multispan_review(window, context)
            return
        from .rectangular_island_recipe_panel import open_recipe_panel
        rim_name = "正交 L 外框" if mode in _L_PERIMETER_MODES else "外框"
        island_name = "矩形保留岛" if mode in _L_PERIMETER_MODES else "保留岛"
        if mode == ORTHOGONAL_U_ISLAND:
            rim_name, island_name = "矩形外框", "正交 U 保留岛"
        if mode == MIXED_ISLANDS:
            labels = [f"矩形外框 ID {_id_text(context['pocket_id'])}",
                      *(f"{_MIXED_ROLE_NAMES[mixed_roles[key]]} {i} ID {_id_text(key)}"
                        for i, key in enumerate(context["island_ids"], 1))]
            open_recipe_panel(window, context, "\n".join(labels), mode=mode, mixed_roles=mixed_roles)
            return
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
    channel_button.clicked.connect(channels.toggle)
    close.clicked.connect(dialog.reject)
    dialog.open()
    sync()
