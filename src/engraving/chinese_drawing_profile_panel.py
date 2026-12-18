"""Read-only handoff from this form's current Chinese drawing receipt to S17."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QFormLayout, QHBoxLayout, QPlainTextEdit, QScrollArea, QSplitter, QVBoxLayout, QWidget

from shiboken6 import isValid

from . import cam, chinese_drawing_rectangle_profile as profile, rectangle_contour_toolpath
from .capsule_contour_panel import _Setup, _button, _combo, _detail, _drawable
from .chinese_edit_panel import _args
from .document import WorkbenchError
from .machining_setup_panel import SOURCE_LABELS
from .relief_finishing_panel import _text

_PREFIX = "chineseDrawingProfile"
_PAGE = 10  # Limit only the display, never truncate the underlying reviewed model.
_SIDES = (("向内补偿", "inside"), ("向外补偿", "outside"))
_TURNS = (("顺时针", "clockwise"), ("逆时针", "counterclockwise"))
_INTENTS = (("普通闭环轮廓", "profile"), ("到声明料底", "through_cut"))
_LIMITS = "仅离线审阅名义刀心；不钻孔、不存工序、不输出文件，不代表机床可运行。"


def _description(review):
    p, s = review["parameters"], review["machining_setup"]
    stock, tool, frame = s["stock"], s["tool"], s["frame"]
    labels = dict((v, k) for k, v in (*_SIDES, *_TURNS, *_INTENTS))
    result = [f"图纸版本 {review['revision']} · 定稿 {review['result_id']}",
              f"{labels[p['compensation']]} · {labels[p['direction']]} · {labels[review['intent']]}"]
    for i, edge in enumerate(review["profile_sources"], 1):
        a, b = edge["start"], edge["end"]
        if edge["reverse"]:
            a, b = b, a
        result.append(f"{i}. LINE {edge['entity_id']} · {'反向' if edge['reverse'] else '原向'} · 图纸 {a} → {b} mm")
    excluded = review["excluded_entities"]
    result.extend([f"未选、不计算（{len(excluded)} 件）：" + "；".join(f"{e['type']} {e['id']}" for e in excluded),
                   f"图纸外框 {review['source_bounds_drawing_xy_mm']} mm",
                   f"毛坯 {stock['stock_id']} · 工件 XY 范围 {stock['bounds_work_mm']} mm · 厚 {stock['thickness_mm']} mm",
                   f"坐标系 {frame['frame_id']} · 工件 XY 原点在图纸 {frame['origin_drawing_xy_mm']} mm，同向；毛坯顶 Z=0",
                   f"平底刀 {tool['tool_id']} · Ø{tool['diameter_mm']} mm · 深 {p['depth_mm']} mm · "
                   f"每层上限 {p['max_stepdown_mm']} mm · 虚拟安全 Z {p['safety_z_mm']} mm",
                   "所有声明来源：" + SOURCE_LABELS[s["sources"]["stock"]], f"审阅摘要 {review['review_hash']}"])
    return "\n".join(result)


class ChineseDrawingProfilePanel(QWidget):
    def __init__(self, host):
        super().__init__(objectName=_PREFIX + "Panel")
        self.host, self.commands = host, host.commands
        self.source = self.review = self.page = None
        self.epoch, self.running = 0, False
        layout = QVBoxLayout(self)
        self.scope = _text(_PREFIX+"Scope")
        layout.addWidget(self.scope)
        panes = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(panes, 1)
        self.input = QWidget()
        form = QFormLayout(self.input)
        self.picks, self.directions = [], []
        for i in range(4):
            pick = _combo(f"Edge{i+1}", "请选择定稿原线", prefix=_PREFIX)
            rev = _combo(f"Reverse{i+1}", "请选择方向", (("原向", False), ("反向", True)), prefix=_PREFIX)
            pick.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            pick.setMinimumContentsLength(13)
            pick.setAccessibleName(f"第 {i+1} 条原线")
            rev.setAccessibleName(f"第 {i+1} 条原线方向")
            row = QHBoxLayout()
            row.addWidget(pick, 1)
            row.addWidget(rev)
            form.addRow(f"闭环第 {i+1} 边", row)
            self.picks.append(pick)
            self.directions.append(rev)
        self.options = [_combo(key, "请选择", choices, prefix=_PREFIX) for key, choices in
                        (("Side", _SIDES), ("Winding", _TURNS), ("Intent", _INTENTS))]
        for label, cb in zip(("补偿侧", "闭环方向", "工艺意图"), self.options, strict=True):
            form.addRow(label, cb)
        self.setup = _Setup(form, prefix=_PREFIX)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.input)
        panes.addWidget(scroll)
        report = QWidget()
        report_layout = QVBoxLayout(report)
        self.review_text, self.steps_text = (QPlainTextEdit(objectName=_PREFIX+suffix) for suffix in ("Review", "Steps"))
        for title, view in (("定稿范围与工件声明（先审阅）", self.review_text),
                            ("只读试算：本页动作与工件坐标", self.steps_text)):
            view.setReadOnly(True)
            view.setTabChangesFocus(True)
            report_layout.addWidget(_text(_PREFIX+"Heading", title))
            report_layout.addWidget(view, 1)
        panes.addWidget(report)
        panes.setSizes([410, 350])
        buttons = QHBoxLayout()
        (self.review_button, self.compute_button, self.prev_button, self.next_button, self.cancel_button) = [
            _button(key, label, prefix=_PREFIX) for key, label in
            (("Prepare", "审阅原边和参数"), ("Compute", "按审阅试算"), ("Prev", "上一页"), ("Next", "下一页"), ("Cancel", "取消试算"))]
        for b in (self.review_button, self.compute_button, self.prev_button, self.next_button, self.cancel_button):
            buttons.addWidget(b)
        layout.addLayout(buttons)
        self.status = _text(_PREFIX+"Status")
        layout.addWidget(self.status)
        layout.addWidget(_text(_PREFIX+"Limits", _LIMITS))
        for cb in self.picks + self.directions + self.options:
            cb.currentIndexChanged.connect(self.retire)
        self.setup.connect(self.retire)
        self.review_button.clicked.connect(self.prepare)
        self.compute_button.clicked.connect(lambda: self.compute(0))
        self.next_button.clicked.connect(lambda: self.turn(True))
        self.prev_button.clicked.connect(lambda: self.turn(False))
        self.cancel_button.clicked.connect(self.retire)
        self.sync(None)

    def active(self):
        return (isValid(self) and self.host.owned() and self.source is not None and self.source is self.host.result
                and self.host.tabs.currentWidget() is self and self.host.ready())

    def controls(self):
        if not isValid(self) or not self.host.owned():
            return
        usable = self.active() and not self.running and not self.host.busy
        self.input.setEnabled(usable)
        ids = [w.currentData() for w in self.picks]
        complete = (all(ids) and len(set(ids)) == 4 and self.setup.ready()
                    and all(c.currentData() is not None for c in self.options + self.directions))
        self.review_button.setEnabled(usable and bool(complete))
        self.compute_button.setEnabled(usable and self.review is not None and self.page is None)
        self.cancel_button.setEnabled(usable and self.review is not None)
        self.next_button.setEnabled(usable and self.page is not None and self.page["next_offset"] is not None)
        self.prev_button.setEnabled(usable and self.page is not None and self.page["offset"] > 0)

    def retire(self, *_):
        self.epoch += 1
        had_page = self.page is not None
        self.page = self.review = None
        self.steps_text.clear()
        self.review_text.clear()
        self.status.clear()
        if had_page and self.host.owned():
            self.host.window.canvas.set_preview()
        self.controls()

    def sync(self, receipt):
        if self.source is not receipt:
            self.source = receipt
            self.retire()
            rows = [] if receipt is None else receipt["entities"]
            for pick in self.picks:
                with QSignalBlocker(pick):
                    while pick.count() > 1:
                        pick.removeItem(pick.count()-1)
                    for e in rows:
                        if e["type"] == "LINE":
                            label = f"#{e['index']+1} {e['layer']} · {e['start']} → {e['end']} · {e['id']}"
                            pick.addItem(label, e["id"])
                            pick.setItemData(pick.count()-1, label, Qt.ItemDataRole.ToolTipRole)
                    pick.setCurrentIndex(0)
            for cb in self.directions + self.options + [self.setup.sources]:
                cb.setCurrentIndex(0)
            self.setup.axes.setChecked(False)
            for field in self.setup.fields.values():
                field.clear()
        self.scope.setText("先在首页明确确认中文批绘制，再来此选取四条定稿原线；不需要 DXF。"
                           if receipt is None else
                           f"本次定稿共 {receipt['entity_count']} 件，其中 {sum(e['type']=='LINE' for e in receipt['entities'])} 条 LINE。"
                           "只从本批选四条轴向直线并逐边指定方向；圆和未选对象不加工。")
        self.controls()

    def args(self):
        spec, setup = self.setup.values(self.options[0].currentData())
        spec["direction"] = self.options[1].currentData()
        setup["sources"]["direction"] = self.setup.sources.currentData()
        return _args(self.source, "result_id", "result_hash") | {
            "edges": [{"entity_id": p.currentData(), "reverse": r.currentData()}
                      for p, r in zip(self.picks, self.directions, strict=True)],
            "spec": spec, "setup": setup, "intent": self.options[2].currentData(),
        }

    def current(self, epoch, receipt):
        return (self.epoch == epoch and self.active() and self.source is receipt
                and self.host.result_is_current() and self.epoch == epoch)

    def prepare(self):
        if not self.review_button.isEnabled() or not self.active() or not self.host.result_is_current():
            return
        self.retire()
        epoch, receipt = self.epoch, self.source
        self.running = True
        self.controls()
        try:
            args = self.args()
            r = self.commands.prepare_chinese_drawing_rectangle_profile(**args)
            if not self.current(epoch, receipt):
                return
            if (r["scope"] != profile.REVIEW_SCOPE or r["toolpath_generated"] is not False
                    or r["source_edges"] != args["edges"] or r["result_hash"] != receipt["result_hash"]
                    or not self._intact(r)):
                raise WorkbenchError("PREVIEW_MISMATCH", "本次定稿或审阅不符。")
            self.review_text.setPlainText(_description(r))
            self.review = r
        except (WorkbenchError, ValueError) as e:
            self.fail(epoch, receipt, e)
        finally:
            self.running = False
            self.controls()

    @staticmethod
    def _intact(review):
        return (all(review[k] is False for k in ("machine_ready", "toolpath_exportable", "writes_files"))
                and cam.canonical_digest({k: v for k, v in review.items() if k != "review_hash"}) == review["review_hash"])

    def fail(self, epoch, receipt, error):
        if self.epoch == epoch and self.active() and self.source is receipt:
            self.retire()
            self.status.setText(f"{getattr(error, 'code', 'INVALID_ARGUMENT')}：{error}")

    def turn(self, forward):
        button = self.next_button if forward else self.prev_button
        if button.isEnabled() and self.page is not None:
            self.compute(self.page["next_offset"] if forward else max(0, self.page["offset"]-_PAGE), turning=True)

    def compute(self, offset, *, turning=False):
        if (self.running or self.review is None or not self.active() or not self.host.result_is_current()
                or not turning and not self.compute_button.isEnabled()):
            return
        epoch, receipt, r = self.epoch, self.source, self.review
        prior = self.page["model_hash"] if turning else None
        self.running = True
        self.controls()
        try:
            if not self._intact(r) or self.review_text.toPlainText() != _description(r):
                raise WorkbenchError("PREVIEW_MISMATCH", "屏幕审阅与定稿不一致，请重新审阅。")
            p = self.commands.preview_chinese_drawing_rectangle_profile(**self.args(), review_hash=r["review_hash"],
                                                                        offset=offset, limit=_PAGE, model_hash=prior)
            if not self.current(epoch, receipt) or self.review is not r:
                return
            digest = cam.canonical_digest({"scope": profile.PREVIEW_SCOPE, "review_hash": r["review_hash"],
                                           "s17_model_hash": p["s17_model_hash"]})
            steps = p["steps"]
            end = min(offset + _PAGE, p["step_count"])
            if (p["scope"] != profile.PREVIEW_SCOPE or p["engine_scope"] != rectangle_contour_toolpath.SCOPE
                    or p["verification"] != rectangle_contour_toolpath.VERIFICATION or p["toolpath_generated"] is not True
                    or any(p[k] is not False for k in ("machine_ready", "toolpath_exportable", "writes_files"))
                    or p["model_hash"] != digest or prior is not None and digest != prior
                    or any(p[k] != r[k] for k in ("result_id", "result_hash", "review_hash", "document_id", "revision",
                                                  "selection_epoch", "source_edges", "profile_sources", "excluded_entities"))
                    or p["frame"]["origin_drawing_xy_mm"] != r["machining_setup"]["frame"]["origin_drawing_xy_mm"]
                    or p["offset"] != offset or [s["index"] for s in steps] != list(range(offset, end))
                    or p["next_offset"] != (end if end < p["step_count"] else None)
                    or not steps):
                raise WorkbenchError("PREVIEW_MISMATCH", "动作页不属于这次完整审阅，不显示部分结果。")
            first, last = steps[0]["index"], steps[-1]["index"]
            cuts = {c["action_index"]: c for c in p["cut_sources"]}
            details = [f"第 {first+1}–{last+1} 个动作，共 {p['step_count']} 个 · 画布只标本页切段。",
                       f"名义模型 {digest}"] + [_detail(s, cuts.get(s["index"])) for s in steps]
            origin = p["frame"]["origin_drawing_xy_mm"]
            shapes = [_drawable(s, origin) for s in steps if s["motion"] == "cut"]
            self.page = p
            self.steps_text.setPlainText("\n".join(details))
            self.host.window._set_form_preview(self.host.dialog, shapes)
        except (WorkbenchError, ValueError) as e:
            self.fail(epoch, receipt, e)
        finally:
            self.running = False
            self.controls()
