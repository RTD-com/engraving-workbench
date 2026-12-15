"""Review an explicit offline recipe pair on desktop, with no edit or output action."""

import json
from math import isfinite

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QPlainTextEdit, QPushButton, QTabWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from .document import WorkbenchError
from .engraving_recipe import MAX_PAIR_HANDOFF_BYTES as MAX_INPUT_BYTES
from .pocket_l_island import MODE as ORTHOGONAL_L_ISLAND
from .pocket_rectangular_island import MODE, PAIR_MODE
from .relief_finishing_panel import _FormVisibility, _text

MENU_TITLE = "两道离线配方复核…"
_PREFIX = "engravingRecipePair"
PAGE_SIZE = 24
_INPUT_FIELDS = ("assignments", "draft_hash", "operations", "document_id", "expected_revision")
_NAMES = {"on_line": "沿线", MODE: "矩形岛清料", PAIR_MODE: "双矩形岛清料", ORTHOGONAL_L_ISLAND: "正交 L 岛清料"}
_MOTIONS = {"approach": "垂直进入", "cut": "切削预览", "retract": "虚拟抬刀", "connect": "虚拟横移"}


def _request(text):
    def distinct(pairs):
        parsed = dict(pairs)
        if len(parsed) != len(pairs):
            raise ValueError("JSON 字段不能重复。")
        return parsed

    def finite(spelling):
        value = float(spelling)
        digits = spelling.lower().partition("e")[0]
        if not isfinite(value) or (value == 0 and any(ch in "123456789" for ch in digits)):
            raise ValueError("JSON 数值须有限且能表示，非零值不能变成零。")
        return value

    try:
        if len(text.encode("utf-8")) > MAX_INPUT_BYTES:
            raise ValueError("交接 JSON 不得超过 256 KiB。")
    except UnicodeError:
        raise ValueError("交接须为有效 UTF-8 文本。") from None
    try:
        parsed = json.loads(text, object_pairs_hook=distinct, parse_float=finite, parse_constant=finite)
        json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (json.JSONDecodeError, RecursionError, UnicodeError):
        raise ValueError("请粘贴一个完整、有效的 JSON 对象。") from None
    if type(parsed) is not dict or parsed.keys() != set(_INPUT_FIELDS):
        raise ValueError("交接只接受明确的 assignments、draft_hash、operations、document_id、expected_revision。")
    if type(parsed["document_id"]) is not str or type(parsed["expected_revision"]) is not int:
        raise ValueError("工程 ID 须为文字，修订须为整数。")
    return parsed


def _json(value):
    # Escaped representations keep line breaks, bidi markers and rich text out of cells.
    return json.dumps(value, ensure_ascii=True, separators=(", ", ": "))


def _coords(values):
    return "，".join(str(x) for x in values)


def _button(name, text):
    item = QPushButton(text, objectName=_PREFIX + name)
    item.setAutoDefault(False)
    item.setDefault(False)
    return item


def _eng_report_text(report, pair):
    """Present shared terminology and real locations, without deciding any requirement."""
    lines = [
        "整组预览摘要：" + report["batch_hash"],
        "写出缺项诊断摘要：" + report["diagnostic_hash"],
        "",
        "按配方声明的复核顺序（不是机床顺序）",
    ]
    common_codes = set()
    action_codes = set()
    for operation in report["operations"]:
        index = operation["operation_index"]
        source = operation["source_blocker"]
        lines.extend((
            f"第 {index+1} 道 · {_NAMES[pair['operations'][index]['kind']]}：已有离线设计预览，{operation['step_count']} 个动作。",
            f"  来源不可用于写出 [{source['code']}]：{source['reason']}",
        ))
        common_codes.update(operation["common_unverified_codes"])
        conditions = operation["action_requirements"]
        if not conditions:
            lines.append("  本道无另列动作缺项；以下通用缺项仍适用。")
        for row in conditions:
            action_codes.add(row["code"])
            count, locations = row["affected_count"], row["locations"]
            lines.append(f"  [{row['code']}] {row['reason']} 涉及 {count} 个动作，列出 {len(locations)} 处。")
            for loc in locations:
                # Match the existing desktop page's one-based display, not the MCP index.
                lines.append(f"    道内动作 {loc['action_index']+1}，原对象 {_json(loc['entity_id'])}，"
                             f"工件 XYZ ({_coords(loc['start_mm'])}) → ({_coords(loc['end_mm'])}) mm")
        lines.append("")

    lines.append("通用文件格式及控制器缺项（适用于两道）")
    for row in report["requirements"]:
        if row["code"] in common_codes:
            lines.append(f"  [{row['code']}] {row['reason']}")
    lines.extend(("", "跨道声明及过渡缺项"))
    for row in report["requirements"]:
        if row["code"] not in common_codes and row["code"] not in action_codes:
            operations = "、".join(f"第 {loc['operation_index']+1} 道" for loc in row["locations"])
            lines.append(f"  [{row['code']}] {row['reason']} {operations}".rstrip())
    return "\n".join(lines)


class _PairReview(QWidget):
    def __init__(self, is_current, page):
        super().__init__()
        self._is_current, self._page = is_current, page
        view = QVBoxLayout(self)
        self.summary = QPlainTextEdit(objectName=_PREFIX + "Summary", readOnly=True)
        self.summary.setAccessibleName("有序工序与整组摘要")
        self.summary.setMaximumHeight(110)
        view.addWidget(self.summary)
        self.operation = QComboBox(objectName=_PREFIX + "Operation")
        self.operation.setAccessibleName("要查看的独立工序")
        view.addWidget(self.operation)
        self.info = _text(_PREFIX + "OperationInfo")
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        view.addWidget(self.info)
        self.table = QTableWidget(0, 7, objectName=_PREFIX + "Table")
        self.table.setHorizontalHeaderLabels(("道内序号", "动作", "类型", "源对象 ID",
                                              "起点 XYZ (mm)", "末点 XYZ (mm)", "有向圆弧"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        for col, width in enumerate((64, 91, 62, 155, 150, 150, 94)):
            self.table.setColumnWidth(col, width)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(145)
        view.addWidget(self.table, 1)
        self.detail = QPlainTextEdit(objectName=_PREFIX + "Detail", readOnly=True)
        self.detail.setAccessibleName("选中动作的原始字段")
        self.detail.setMaximumHeight(108)
        view.addWidget(self.detail)
        nav = QHBoxLayout()
        self.page_label = _text(_PREFIX + "Page")
        self.previous = _button("Previous", "上一页")
        self.next = _button("Next", "下一页")
        nav.addWidget(self.page_label, 1)
        nav.addWidget(self.previous)
        nav.addWidget(self.next)
        view.addLayout(nav)
        self.operation.currentIndexChanged.connect(lambda index: self._draw(index, 0))
        self.table.itemSelectionChanged.connect(self._select)
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self.clear()

    def clear(self):
        self.snapshot = self.offset = self.next_offset = None
        with QSignalBlocker(self.operation):
            self.operation.clear()
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        for field in (self.summary, self.info, self.detail, self.page_label):
            field.clear()
        self.info.setAccessibleDescription("")
        for control in (self.operation, self.previous, self.next):
            control.setEnabled(False)

    def install(self, snapshot):
        self.clear()
        self.snapshot = snapshot
        report = snapshot[1]
        lines = []
        with QSignalBlocker(self.operation):
            for row in report["operations"]:
                title = f"第 {row['operation_index']+1} 道 · {_NAMES[row['kind']]}"
                self.operation.addItem(title)
                lines.append(f"{title}：{row['step_count']} 动作，{len(row['entity_ids'])} 个原对象。")
            self.operation.setCurrentIndex(0)
        context = report["same_declared_context"]
        differences = "、".join(label for key, label in (("stock", "毛坯"), ("tool", "刀具"), ("frame", "坐标系"))
                               if not context[key])
        lines.append(f"两道声明不同：{differences}；各自读取。" if differences else
                     "两道设置声明相同，仍保留两道独立的动作与坐标记录。")
        lines.append(f"整组摘要：{report['batch_hash']}")
        self.summary.setPlainText("\n".join(lines))
        self.operation.setEnabled(True)
        self._draw(0, 0)

    def _draw(self, index, offset):
        if self.snapshot is None or index not in (0, 1) or not self._is_current():
            return
        snapshot = self.snapshot
        result = self._page(snapshot, index, offset, PAGE_SIZE, snapshot[1]["batch_hash"])
        if self.snapshot is not snapshot or not self._is_current():
            return
        summary, page = result["operations"][index], result["page"]
        frame, tool, stock = (summary[key] for key in ("frame", "tool", "stock"))
        ids = ", ".join(_json(key) for key in summary["entity_ids"][:8])
        if len(summary["entity_ids"]) > 8:
            ids += f"（共 {len(summary['entity_ids'])} 个；各动作可查原 ID）"
        feed, spindle = (summary["machine_parameters"][key] for key in ("feed_mm_min", "spindle_rpm"))
        feed = f"{feed} mm/min" if feed is not None else "未知"
        spindle = f"{spindle} r/min" if spindle is not None else "未知"
        limits = ("\n有离线切线进入原凹角；方形外扩可能留余料，不代表完整覆盖。"
                  if summary["kind"] == ORTHOGONAL_L_ISLAND else "")
        self.info.setText(
            f"原对象：{ids}\n"
            f"坐标系 {_json(frame['frame_id'])}，原点在图纸 ({_coords(frame['origin_drawing_xy_mm'])}) mm；"
            f"刀具 {_json(tool['tool_id'])} Ø{tool['diameter_mm']} mm，毛坯 {_json(stock['stock_id'])}；"
            f"虚拟安全 Z {summary['parameters']['safety_z_mm']} mm。\n"
            f"进给 {feed}，转速 {spindle}（仅记载，不写入动作）。来源：本工序离线配方。" + limits
        )
        self.info.setAccessibleDescription(f"来自 {summary['source']['kind']}；配方摘要 {summary['recipe_hash']}")
        self.detail.clear()
        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            self.table.setRowCount(len(page["steps"]))
            for row, step in enumerate(page["steps"]):
                sweep = step.get("sweep_deg")
                angle = "—" if sweep is None else f"{'+' if sweep > 0 else ''}{sweep}°"
                cells = (str(step["index"]+1), _MOTIONS[step["motion"]], "圆弧" if step["type"] == "arc" else "直线",
                         _json(step.get("entity_id")), _coords(step["start_mm"]), _coords(step["end_mm"]), angle)
                for col, value in enumerate(cells):
                    item = QTableWidgetItem(value)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, step)
                    self.table.setItem(row, col, item)
        self.table.scrollToTop()
        self.offset, self.next_offset = page["offset"], page["next_offset"]
        self.page_label.setText(f"道内动作 {self.offset+1}–{self.offset+len(page['steps'])} / {summary['step_count']}")
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(self.next_offset is not None)

    def _move(self, delta):
        if self.snapshot is None or self.offset is None or not self._is_current():
            return
        offset = self.offset - PAGE_SIZE if delta < 0 and self.offset else self.next_offset if delta > 0 else None
        if offset is not None:
            self._draw(self.operation.currentIndex(), offset)

    def _select(self):
        if self.snapshot is None or not self._is_current():
            return
        item = self.table.item(self.table.currentRow(), 0)
        if item is None or not self.table.selectedItems():
            self.detail.clear()
            return
        self.detail.setPlainText("工件 XYZ 按本工序坐标系；Z 为离线设计值。\n" +
                                json.dumps(item.data(Qt.ItemDataRole.UserRole), ensure_ascii=True, indent=2))


def open_engraving_recipe_pair(window):
    commands = window.commands
    doc, guard = commands.document, commands.guard()
    drawing = doc.drawing
    widgets = window._command_form("两道离线配方复核（只读）")
    if widgets is None:
        return
    dialog, layout, _ = widgets
    dialog.setObjectName(_PREFIX + "Dialog")
    dialog.resize(790, 610)
    scope = _text(_PREFIX + "Scope",
                  "同一图纸中并列复核一道沿线与一道清料（单矩形岛、双矩形岛或单正交 L 岛）。"
                  "每道独立坐标系；不拼接、不保存、不导出，未验证可加工。")
    layout.addWidget(scope)
    tabs = QTabWidget(objectName=_PREFIX + "Tabs")
    layout.addWidget(tabs, 1)
    intake = QWidget()
    fields = QVBoxLayout(intake)
    context = _text(_PREFIX + "Context", f"当前工程 ID {guard['document_id']} · 修订 {guard['expected_revision']}")
    context.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    fields.addWidget(context)
    instructions = _text(_PREFIX + "Instructions",
                         "粘贴已核对的两道配方参数 JSON。可先由 MCP 的 prepare_engraving_recipe_pair 准备，再粘贴返回的 handoff_json。"
                         "不读取文件或替你选对象，不补参数。")
    fields.addWidget(instructions)
    payload = QPlainTextEdit(objectName=_PREFIX + "Input")
    payload.setAccessibleName("两道明确离线配方的交接 JSON")
    payload.setPlaceholderText("仅粘贴参数 JSON，不粘贴工具名、路径或翻页字段。")
    fields.addWidget(payload, 1)
    status = _text(_PREFIX + "Status")
    fields.addWidget(status)
    buttons = QHBoxLayout()
    inspect = _button("Inspect", "核对交接")
    calculate = _button("Calculate", "试算并查看两道刀路")
    buttons.addWidget(inspect)
    buttons.addWidget(calculate)
    buttons.addStretch(1)
    fields.addLayout(buttons)
    tabs.addTab(intake, "配方交接")
    close = _button("Close", "关闭")
    layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
    generation, prepared, running = 0, None, False

    def owned():
        return (isValid(window) and isValid(dialog) and window._form_is_current(dialog)
                and commands.document is doc and doc.drawing is drawing and commands.guard() == guard)

    def current():
        return (owned() and dialog.isVisible() and window.isVisible()
                and not dialog.isMinimized() and not window.isMinimized())

    review = _PairReview(current, commands._page_engraving_recipe_pair)
    check_eng = _button("EngInspect", "查看 ENG 写出缺项…")
    review.layout().addWidget(check_eng, alignment=Qt.AlignmentFlag.AlignLeft)
    tabs.addTab(review, "逐道复核")
    eng_view = QWidget()
    eng_layout = QVBoxLayout(eng_view)
    eng_status = _text(_PREFIX + "EngStatus")
    eng_layout.addWidget(eng_status)
    eng_report = QPlainTextEdit(objectName=_PREFIX + "EngReport", readOnly=True)
    eng_report.setAccessibleName("写出缺项、两道原来源与动作示例")
    eng_layout.addWidget(eng_report, 1)
    tabs.addTab(eng_view, "ENG 缺项（只读）")

    def clear_eng():
        check_eng.setEnabled(False)
        eng_status.clear()
        eng_report.clear()
        tabs.setTabEnabled(2, False)

    def invalidate(*_):
        nonlocal generation, prepared
        generation += 1
        prepared = None
        if isValid(dialog):
            clear_eng()
            review.clear()
            tabs.setTabEnabled(1, False)
            status.clear()
            calculate.setEnabled(False)

    def retire():
        invalidate()
        if isValid(inspect):
            inspect.setEnabled(False)
            status.setText("当前工程、修订或选区已变化。请关闭并重新打开此命令。")

    def refresh():
        if isValid(dialog):
            enabled = owned() and not running
            inspect.setEnabled(enabled)
            calculate.setEnabled(enabled and prepared is not None)
            check_eng.setEnabled(enabled and prepared is not None and review.snapshot is not None)

    def inspect_request():
        nonlocal prepared, running
        if running or not current():
            return
        invalidate()
        ticket = generation
        running = True
        refresh()
        try:
            settings = _request(payload.toPlainText())
            if any(settings[key] != value for key, value in guard.items()):
                raise ValueError("JSON 的工程 ID 或修订不是该窗口的当前值。")
            requests = settings["operations"]
            commands._check_engraving_recipe_pair_requests(requests)
            base = {k: settings[k] for k in _INPUT_FIELDS if k != "operations"}
            messages = []
            for index, row in enumerate(requests):
                if ticket != generation or not current():
                    return
                prefix = f"第 {index+1} 道（{_NAMES[row['kind']]}）"
                try:
                    common = base | {"recipe": row["recipe"]}
                    if row["kind"] == "on_line":
                        info = commands.inspect_engraving_recipe(**common)
                    else:
                        pocket_id, island_ids, region_hash = commands._engraving_recipe_pair_region_args(row)
                        info = commands.inspect_engraving_region_recipe(
                            **common, pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash,
                        )
                    if info["missing_fields"]:
                        messages.append(prefix + "缺少：" + "、".join(info["missing_fields"]))
                    elif row["recipe_hash"] != info["recipe_hash"]:
                        messages.append(prefix + "配方摘要不符，请重新核对当前配方。")
                except WorkbenchError as error:
                    messages.append(prefix + f"：{error}")
            if ticket != generation or not current():
                return
            if messages:
                status.setText("\n".join(messages) + "\n未计算任何刀路。")
            else:
                prepared = settings
                status.setText("两份配方及摘要已核对，尚未计算刀路。请另点试算。")
        except (ValueError, WorkbenchError) as error:
            if ticket == generation and current():
                status.setText(f"未核对交接：{error}")
        finally:
            running = False
            refresh()

    def compute():
        nonlocal running, prepared
        if running or prepared is None or not current():
            return
        ticket = generation
        running = True
        refresh()
        clear_eng()
        review.clear()
        tabs.setTabEnabled(1, False)
        try:
            snapshot = commands._engraving_recipe_pair_snapshot(**prepared)
            if ticket != generation or not current():
                return
            review.install(snapshot)
            if ticket != generation or review.snapshot is not snapshot or not current():
                return
            tabs.setTabEnabled(1, True)
            tabs.setCurrentIndex(1)
        except WorkbenchError as error:
            if ticket == generation and current():
                prepared = None
                review.clear()
                status.setText(f"整组未生成：{error} 请重新核对交接。")
        finally:
            running = False
            refresh()

    def diagnose_eng():
        nonlocal running
        snapshot, settings = review.snapshot, prepared
        if running or snapshot is None or settings is None or not current() or tabs.currentIndex() != 1:
            return
        ticket = generation

        def still_reviewing():
            return (ticket == generation and review.snapshot is snapshot and prepared is settings
                    and current() and tabs.currentIndex() == 1)

        running = True
        refresh()
        clear_eng()
        try:
            try:
                report = commands.inspect_engraving_recipe_pair_eng_requirements(
                    **settings, batch_hash=snapshot[1]["batch_hash"],
                )
                if not still_reviewing():
                    return
                report_text = _eng_report_text(report, snapshot[1])
                message = "ENG 写出仍受阻。此页只列缺项，不写文件、未验证可加工。"
            except WorkbenchError as error:
                report_text = ""
                message = f"未取得整组缺项报告 [{error.code}]：{error}"
            if still_reviewing():
                eng_status.setText(message)
                with QSignalBlocker(eng_report):
                    eng_report.setPlainText(report_text)
                tabs.setTabEnabled(2, True)
                if still_reviewing():
                    tabs.setCurrentIndex(2)
        finally:
            running = False
            refresh()

    dialog._repair_reset = retire
    dialog.preview_hidden.connect(invalidate)
    watcher = _FormVisibility(dialog, window, invalidate)

    def detach(_):
        if isValid(window):
            window.removeEventFilter(watcher)
        if isValid(dialog):
            dialog.removeEventFilter(watcher)

    dialog.finished.connect(detach)
    payload.textChanged.connect(invalidate)
    inspect.clicked.connect(inspect_request)
    calculate.clicked.connect(compute)
    check_eng.clicked.connect(diagnose_eng)
    close.clicked.connect(dialog.reject)
    invalidate()
    dialog.open()
    refresh()
