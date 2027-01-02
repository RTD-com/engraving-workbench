"""Read-only surface path review. Do not connect separate cutting rows."""
import json
from fractions import Fraction as F

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainterPath, QPen, QColor
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGraphicsScene,
                               QGraphicsView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)
from .document import WorkbenchError
from .geometry import Line, Polyline


def open_surface_paths(w):
    c = w.commands
    guard = c.guard()
    drawing = c.document.drawing
    dlg = QDialog(w)
    dlg.setWindowTitle("曲面投影、旋转与包裹（离线）")
    dlg.setModal(True)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    layout = QVBoxLayout(dlg)
    note = QLabel("这里显示设计毫米中的理想刻线。各行间没有连接、进退或回转轴指令。"
                  "未计算刀具半径补偿、材料余量或装夹可达性。")
    note.setWordWrap(True)
    layout.addWidget(note)
    form = QFormLayout()
    layout.addLayout(form)

    def combo(key, label):
        box = QComboBox()
        box.setObjectName("surface_path_"+key)
        form.addRow(label, box)
        return box

    mode = combo("mode", "方法")
    for title, key in (("沿设计 Z 投影", "project"), ("展开线包裹圆柱", "wrap"), ("圆柱轴向分行", "rotate")):
        mode.addItem(title, key)
    target = combo("target", "原生母面")
    source = combo("source", "二维设计线")
    visible = {g.name.casefold() for g in drawing.layers if g.visible}
    ignored = dict(drawing.contour_roles)
    for e in drawing.entities:
        if (e.layer.casefold() in visible and ignored.get(e.id) != "ignore" and
                (type(e.geometry) is Line or type(e.geometry) is Polyline and not any(v.bulge for v in e.geometry.vertices))):
            source.addItem(e.id, e.id)
    entries = {}
    for key, label in (("depth", "刻深 mm（可为 0）"), ("tol", "弦差上限 mm"), ("face", "网格面号（从 0 计）"),
                       ("origin", "展开原点 X,Y mm"), ("axial", "距母线起点的起止距离 mm"),
                       ("angle", "起止设计角 °"), ("rows", "独立母线行数")):
        ent = QLineEdit()
        ent.setObjectName("surface_path_"+key)
        form.addRow(label, ent)
        entries[key] = ent
    alternate = combo("alternate", "分行方向")
    alternate.addItem("各行同向", False)
    alternate.addItem("逐行反向", True)
    go = QPushButton("计算并复核")
    go.setObjectName("surface_path_read")
    layout.addWidget(go)
    axes = combo("view", "投影视图 · 非机床坐标")
    for lab, dims in (("XY", (0, 1)), ("XZ", (0, 2)), ("YZ", (1, 2))):
        axes.addItem(lab, list(dims))
    scene = QGraphicsScene(dlg)
    view = QGraphicsView(scene)
    view.setMinimumHeight(125)
    layout.addWidget(view)
    status = QLabel()
    status.setWordWrap(True)
    layout.addWidget(status)
    out = QPlainTextEdit()
    out.setObjectName("surface_path_result")
    out.setReadOnly(True)
    layout.addWidget(out)
    cache = []

    def render(*_):
        scene.clear()
        if not cache:
            return
        i, j = axes.currentData()
        x = [F(p[i]) for row in cache for p in row]
        y = [F(p[j]) for row in cache for p in row]
        x0, y0 = min(x), min(y)
        scale = max(max(x)-x0, max(y)-y0) or 1
        path = QPainterPath()
        for row in cache:
            for k, p in enumerate(row):
                fn = path.lineTo if k else path.moveTo
                fn(float((F(p[i])-x0)/scale)*240, -float((F(p[j])-y0)/scale)*240)
        pen = QPen(QColor("#236e83"))
        pen.setCosmetic(True)
        scene.addPath(path, pen)
        view.fitInView(scene.itemsBoundingRect().adjusted(-3,-3,3,3), Qt.AspectRatioMode.KeepAspectRatio)

    def reset(*_):
        cache.clear()
        scene.clear()
        out.clear()
        status.clear()

    def controls(*_):
        reset()
        m = mode.currentData()
        s = target.currentData()
        circ = m == "rotate"
        source.setEnabled(not circ)
        alternate.setEnabled(circ)
        for k in ("axial", "angle", "rows"):
            entries[k].setEnabled(circ)
        entries["origin"].setEnabled(m == "wrap")
        entries["face"].setEnabled(bool(m == "project" and s and s[1] == "triangle_mesh"))
        go.setEnabled(bool(s and (circ or source.count()) and c.guard() == guard))

    def configure(*_):
        target.clear()
        recipes = {r.result_id:r for r in drawing.surface_recipes}
        for o in drawing.spatial_objects:
            r = recipes.get(o.id)
            if mode.currentData() == "project":
                if o.kind != "bilinear_patch" and not (o.kind == "triangle_mesh" and r is None):
                    continue
            elif r is None or r.mode != "revolve":
                continue
            target.addItem(o.id, [o.id, o.kind])
        controls()

    def two(key):
        parts = entries[key].text().replace("，", ",").split(",")
        if len(parts) != 2:
            raise ValueError("此项须填两个数值，用逗号分隔。")
        return [float(x.strip()) for x in parts]

    def calculate():
        reset()
        try:
            m = mode.currentData()
            sid, kind = target.currentData()
            spec = dict(mode=m, surface_id=sid, depth_mm=float(entries["depth"].text()),
                        chord_tol_mm=float(entries["tol"].text()))
            if m == "rotate":
                spec.update(axial_range_mm=two("axial"), angle_range_deg=two("angle"),
                            row_count=int(entries["rows"].text()), alternating=alternate.currentData())
            else:
                spec["entity_id"] = source.currentData()
                if m == "wrap":
                    spec["flat_origin_mm"] = two("origin")
                else:
                    spec["face_index"] = int(entries["face"].text()) if kind == "triangle_mesh" else None
            result = c.read_surface_paths(spec, **guard)
            cache.extend(result["paths_design_xyz_mm"])
            render()
            out.setPlainText(json.dumps(result, indent=2, ensure_ascii=False))
            status.setText(f"独立设计轨迹 {len(cache)} 条；未核实设备可达性。")
        except (TypeError, ValueError, OverflowError, WorkbenchError) as e:
            reset()
            status.setText(str(e))

    def changed():
        if c.guard() != guard:
            reset()
            go.setEnabled(False)
            status.setText("工程已变，请重开复核。")

    mode.currentIndexChanged.connect(configure)
    target.currentIndexChanged.connect(controls)
    source.currentIndexChanged.connect(reset)
    alternate.currentIndexChanged.connect(reset)
    axes.currentIndexChanged.connect(render)
    for inp in entries.values():
        inp.textChanged.connect(reset)
    go.clicked.connect(calculate)
    w._document_refreshed.connect(changed)
    # The child guard is disconnected also on direct window destruction.
    def disconnect(*_):
        try:
            w._document_refreshed.disconnect(changed)
        except (RuntimeError, TypeError):
            pass
    dlg.destroyed.connect(disconnect)
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.rejected.connect(dlg.reject)
    layout.addWidget(close)
    configure()
    dlg.resize(740, 720)
    dlg.open()
    return dlg
